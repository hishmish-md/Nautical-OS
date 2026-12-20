"""Bounded static checks for this kit's little-endian, single-file Qwen2 GGUF exports.

This module never imports a model, a tokenizer, a converter or a GPU library.
The numeric type IDs and block sizes follow the pinned llama.cpp gguf-py constants.
"""

from __future__ import annotations

import hashlib
import math
import struct

from handoff import regular, require


# general.file_type and the expected main matrix storage type.
TYPES = {"F16": (1, 1), "Q8_0": (7, 8), "Q4_K_M": (15, 12), "Q5_K_M": (17, 13), "Q6_K": (18, 14)}
BLOCKS = {0: (1, 4), 1: (1, 2), 8: (32, 34), 12: (256, 144), 13: (256, 176), 14: (256, 210)}
SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
SHAPE = {"qwen2.block_count": "num_hidden_layers", "qwen2.embedding_length": "hidden_size",
         "qwen2.attention.head_count": "num_attention_heads", "qwen2.attention.head_count_kv": "num_key_value_heads"}
MAX_HEADER = 128 * 1024 * 1024


class Header:
    def __init__(self, stream, size):
        self.stream = stream
        self.end = min(size, MAX_HEADER)

    def take(self, size):
        require(0 <= size <= self.end - self.stream.tell(), "GGUF header exceeds its bounds")
        out = self.stream.read(size)
        require(len(out) == size, "Truncated GGUF header")
        return out

    def number(self, kind):
        return struct.unpack("<" + kind, self.take(struct.calcsize("<" + kind)))[0]

    def string(self, cap):
        size = self.number("Q")
        require(size <= cap, "Oversized GGUF string")
        return self.take(size)

    def field(self, kind, key=None):
        if kind in SCALARS:
            return self.number(SCALARS[kind])
        if kind == 8:
            return self.string(4 * 1024 * 1024)
        require(kind == 9, "Unsupported GGUF metadata type")
        element, n = self.number("I"), self.number("Q")
        require(n <= 2_000_000, "Unreasonable GGUF array length")
        if element == 8:
            for index in range(n):
                word = self.string(1024 * 1024)
                if key == "tokenizer.ggml.tokens" and word == b"</s>":
                    require(self.end_marker is None, "Duplicate GGUF control marker")
                    self.end_marker = index
        else:
            require(element in SCALARS, "Unsupported GGUF array type")
            if key == "tokenizer.ggml.token_type":
                self.token_types = (element, n, self.stream.tell())
            self.take(n * struct.calcsize("<" + SCALARS[element]))
        return element, n

    def metadata(self, count):
        self.end_marker = self.token_types = None
        require(0 < count <= 4096, "Invalid GGUF metadata count")
        seen = set()
        result = {}
        needed = set(SHAPE) | {"general.architecture", "general.file_type", "general.alignment",
                               "tokenizer.chat_template", "tokenizer.ggml.tokens"}
        for _ in range(count):
            key = self.string(512).decode("utf-8")
            require(key and key not in seen, "Missing or duplicate GGUF key")
            seen.add(key)
            val = self.field(self.number("I"), key)
            if key in needed:
                result[key] = val
        return result

    def tensors(self, count, precision):
        names, formats, spans = set(), set(), []
        for _ in range(count):
            name = self.string(512).decode("utf-8")
            require(name and name not in names, "Missing or duplicate GGUF tensor")
            names.add(name)
            rank = self.number("I")
            require(1 <= rank <= 4, "Invalid GGUF tensor rank")
            dims = [self.number("Q") for _ in range(rank)]
            require(all(0 < dim <= 2**31 for dim in dims), "Invalid GGUF tensor dimensions")
            kind, offset = self.number("I"), self.number("Q")
            require(kind in BLOCKS and (precision != "F16" or kind in (0, 1)),
                    "Unsupported GGUF tensor format")
            formats.add(kind)
            block, size = BLOCKS[kind]
            require(dims[0] % block == 0, "Misaligned GGUF tensor block")
            spans.append((offset, math.prod(dims) // block * size))
        require(TYPES[precision][1] in formats, "Main GGUF quantization type is absent")
        return names, spans


def normalize_new_export(path):
    """Apply llama.cpp's </s> treatment to new Qwen output before recording its hash."""
    require(path.name == "partial.gguf" and regular(path) and path.stat().st_nlink == 1,
            "Expected a private staging file named partial.gguf with no other hard links")
    with path.open("r+b") as stream:
        header = Header(stream, path.stat().st_size)
        require(header.take(4) == b"GGUF" and header.number("I") == 3, "Expected little-endian GGUF v3")
        header.number("Q")  # tensor count is checked by inspect()
        meta = header.metadata(header.number("Q"))
        require(meta.get("general.architecture") == b"qwen2", "Unexpected GGUF architecture")
        if header.end_marker is None:
            return
        require(header.token_types is not None, "Missing GGUF token types")
        kind, count, offset = header.token_types
        require(kind == 5 and meta.get("tokenizer.ggml.tokens") == (8, count),
                "Expected one int32 type per token")
        offset += 4 * header.end_marker
        stream.seek(offset)
        old = header.number("i")
        require(old in (1, 3), "Unexpected type for </s> in GGUF")
        if old == 1:
            # NORMAL -> CONTROL. Preserve token IDs, Qwen EOS, chat template and tensors.
            stream.seek(offset)
            stream.write(struct.pack("<i", 3))


def inspect(path, precision, config, chat_sha256):
    require(precision in TYPES and regular(path), "Expected a regular GGUF export")
    size = path.stat().st_size
    with path.open("rb") as stream:
        header = Header(stream, size)
        require(header.take(4) == b"GGUF" and header.number("I") == 3, "Expected little-endian GGUF v3")
        tensors, fields = header.number("Q"), header.number("Q")
        require(0 < tensors <= 16384, "Invalid GGUF tensor count")
        meta = header.metadata(fields)
        require(meta.get("general.architecture") == b"qwen2", "Unexpected GGUF architecture")
        require(meta.get("general.file_type") == TYPES[precision][0], "GGUF file type differs from selection")
        for key, attribute in SHAPE.items():
            require(type(meta.get(key)) is int and meta[key] == config[attribute],
                    f"GGUF {key} differs from the merged model")
        require(meta.get("tokenizer.ggml.tokens") == (8, config["vocab_size"]), "Wrong GGUF vocabulary size")
        template = meta.get("tokenizer.chat_template")
        require(isinstance(template, bytes) and hashlib.sha256(template).hexdigest() == chat_sha256,
                "GGUF chat template differs from the export")
        align = meta.get("general.alignment", 32)
        require(type(align) is int and 1 <= align <= 4096 and not align & (align - 1),
                "Invalid GGUF alignment")
        names, spans = header.tensors(tensors, precision)
        require({"token_embd.weight", "output_norm.weight"} <= names, "Missing Qwen embedding or normalization")
        require(0 < config["num_hidden_layers"] <= 256 and
                all(f"blk.{layer}.attn_q.weight" in names for layer in range(config["num_hidden_layers"])),
                "Missing Qwen attention layer")
        data_start = (stream.tell() + align - 1) // align * align
        end = 0
        for offset, length in sorted(spans):
            require(offset == (end + align - 1) // align * align, "Invalid GGUF tensor span or overlap")
            end = offset + length
        require(0 <= size - data_start - end < align, "Truncated or oversized GGUF data")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"bytes": size, "sha256": digest, "precision": precision, "tensors": tensors}
