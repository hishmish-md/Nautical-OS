"""Synthetic export pairs. No trainer, model, converter, Git command or network."""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export_pair as pair
import export_tools
import gguf_check
import handoff
import launch
import verify_export


RUN_CONVERTER = pair.execute
SHAPE = {"hidden_size": 256, "num_hidden_layers": 1, "num_attention_heads": 4,
         "num_key_value_heads": 2, "vocab_size": 2}
CHAT = "A synthetic chat template"
VERSIONS = {"python": "3.12.1", "torch": "2.11.0+cpu", "numpy": "2.2.6", "transformers": "4.57.6",
            "tokenizers": "0.22.1", "sentencepiece": "0.2.1", "protobuf": "4.25.8"}


def raw_string(s):
    data = s.encode()
    return struct.pack("<Q", len(data)) + data


def gguf(precision, *, template=CHAT, architecture="qwen2", overlap=False, marker_type=None):
    """A small but structurally complete GGUF v3 header and aligned matrices."""
    ftype, dtype = gguf_check.TYPES[precision]
    fields = [("general.architecture", 8, raw_string(architecture)),
              ("general.file_type", 4, struct.pack("<I", ftype)),
              ("tokenizer.chat_template", 8, raw_string(template)),
              ("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + raw_string("a") + raw_string("b"))]
    if marker_type is not None:
        fields[-1] = ("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + raw_string("a") + raw_string("</s>"))
        fields.append(("tokenizer.ggml.token_type", 9, struct.pack("<IQii", 5, 2, 1, marker_type)))
    fields.extend((name, 4, struct.pack("<I", SHAPE[attr])) for name, attr in gguf_check.SHAPE.items())
    data = b"GGUF" + struct.pack("<IQQ", 3, 3, len(fields))
    for key, kind, value in fields:
        data += raw_string(key) + struct.pack("<I", kind) + value
    payload = b""
    for name, kind in [("token_embd.weight", dtype), ("output_norm.weight", 0), ("blk.0.attn_q.weight", dtype)]:
        block, size = gguf_check.BLOCKS[kind]
        data += raw_string(name) + struct.pack("<IQIQ", 1, 256, kind, 0 if overlap else len(payload))
        payload += b"\x01" * (256 // block * size)
        payload += bytes(-len(payload) % 32)
    return data + bytes(-len(data) % 32) + payload


def put(path, value):
    path.write_bytes(json.dumps(value, sort_keys=True).encode())


def tensor(*names):
    header = {n: {"dtype": "F16", "shape": [1], "data_offsets": [2*i, 2*i+2]} for i, n in enumerate(names)}
    h = json.dumps(header).encode()
    h += b" " * (-len(h) % 8)
    return struct.pack("<Q", len(h)) + h + bytes(2*len(names))


def sums(folder):
    rows = [f"{handoff.sha(p.read_bytes())}  {p.name}\n" for p in sorted(folder.iterdir()) if p.name != "SHA256SUMS"]
    (folder / "SHA256SUMS").write_bytes("".join(rows).encode())


def model(root, tier, kind, lock):
    folder = root / kind
    folder.mkdir()
    cfg = {"model_type": "qwen2", "architectures": ["Qwen2ForCausalLM"], **SHAPE}
    if kind == "bnb4":
        cfg["quantization_config"] = {"quant_method": "bitsandbytes", "bnb_4bit_quant_type": "nf4"}
    put(folder / "config.json", cfg)
    put(folder / "nautical-model.json", {**handoff.signature(lock, tier), "provider": "vllm",
                                          "precision": verify_export.FORMATS[kind]})
    put(folder / "tokenizer_config.json", {"chat_template": CHAT})
    put(folder / "tokenizer.json", {"fixture": True})
    (folder / "model.safetensors").write_bytes(tensor("model.layers.0.fake.weight"))
    sums(folder)
    return folder


class MetadataTests(unittest.TestCase):
    def test_only_normalize_new_control_token_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            partial = Path(tmp) / "partial.gguf"
            partial.write_bytes(gguf("F16", marker_type=1))
            for _ in range(2):
                gguf_check.normalize_new_export(partial)
                self.assertEqual(partial.read_bytes(), gguf("F16", marker_type=3))
            partial.write_bytes(gguf("F16", marker_type=2))
            with self.assertRaisesRegex(ValueError, "Unexpected type"):
                gguf_check.normalize_new_export(partial)
            release = partial.rename(Path(tmp) / "full.gguf")
            with self.assertRaisesRegex(ValueError, "staging"):
                gguf_check.normalize_new_export(release)


class ExportPair(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="nautical-synthetic-export-")
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.kit = handoff.source_lock()
        self.pin = export_tools.export_lock()
        self.tier = "Light"
        self.license = self.tmp / "LICENSE"
        self.license.write_bytes(b"fixture license")
        for t in handoff.TIERS:
            self.pin["tiers"][t]["license_sha256"] = handoff.sha(self.license.read_bytes())
        self.llama = self.tmp / "external"
        self.llama.mkdir()
        self.quantizer = self.tmp / "llama-quantize"
        self.quantizer.write_bytes(b"not executable")
        self.f16 = self.tmp / "f16"
        self.small = self.tmp / "compressed"
        self.bundle = self.tmp / "bundle"
        self.job = self.tmp / "job"
        self.job.mkdir()
        self.commands = []
        for obj, field, replacement in [
            (pair, "source", lambda x: Path(x)), (pair, "quantizer", lambda x, _: Path(x)),
            (pair, "converter_versions", lambda: VERSIONS), (pair, "execute", self.converter),
            (pair, "export_lock", lambda: self.pin), (export_tools, "export_lock", lambda: self.pin)
        ]:
            patcher = patch.object(obj, field, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def converter(self, argv, dest, threads):
        self.commands.append(argv)
        if "--outtype" in argv:
            self.assertEqual(argv[-3:-1], ["f16", "--outfile"])
            self.assertEqual(Path(argv[3]), self.merged)
            target = argv[-1]
            precision = "F16"
        else:
            self.assertEqual(argv[1], self.f16 / "model-f16.gguf")
            self.assertNotIn("--allow-requantize", argv)
            target, precision = argv[2:4]
        Path(target).write_bytes(gguf(precision))

    def cli(self, *args):
        return pair.run(pair.parser().parse_args([str(s) for s in (*args, "--tier", self.tier)]))

    def inputs(self, receipt=True):
        self.merged = model(self.job, self.tier, "merged", self.kit)
        self.bnb = model(self.job, self.tier, "bnb4", self.kit)
        if receipt:
            merged = verify_export.verify(self.merged, self.tier, "merged", self.kit)
            bnb = verify_export.verify(self.bnb, self.tier, "bnb4", self.kit)
            launch.record_bnb_origin(self.job, self.tier, self.kit, merged, bnb)

    def cast(self, flag="--approved"):
        return self.cli("f16", "--llama-src", self.llama, "--merged", self.merged, "--out", self.f16, flag)

    def compress(self, kind="Q8_0", dest=None):
        return self.cli("compress", "--llama-src", self.llama, "--quantizer", self.quantizer,
                        "--f16", self.f16, "--type", kind, "--out", dest or self.small, "--approved")

    def stage(self, *extra):
        return self.cli("bundle", "--bnb4", self.bnb, "--gguf", self.small, "--license", self.license,
                        "--out", self.bundle, "--approved", *extra)

    def verify(self, digest):
        return self.cli("verify", "--directory", self.bundle, "--receipt-sha256", digest)

    def test_light_end_to_end_and_transfer_tamper(self):
        self.inputs()
        self.assertFalse(self.cast("--plan")["executed"])
        self.assertFalse(self.f16.exists())
        self.assertFalse(self.commands)
        self.cast()
        self.compress()
        digest = self.stage()["receipt_sha256"]
        result = self.verify(digest)
        self.assertEqual(result["lineage"], "launcher-receipt")
        self.assertEqual(result["quantization"], "Q8_0")
        self.assertTrue(result["private_evaluation_only"])
        self.assertFalse(result["inference_tested"])
        self.assertEqual(len(self.commands), 2)
        self.assertNotIn(str(self.tmp), (self.bundle / pair.RECEIPT).read_text())
        self.assertEqual({x.name for x in self.bundle.iterdir()}, {"light.gguf", "provenance.json", "bnb4", "LICENSE"})
        for act in (self.cast, self.compress, self.stage):
            with self.assertRaises(ValueError):
                act()
        self.assertEqual(len(self.commands), 2)
        with self.assertRaises(ValueError):
            self.verify("0"*64)
        file = self.bundle / "light.gguf"
        file.write_bytes(file.read_bytes()[:-1] + b"\xff")
        with self.assertRaises(ValueError):
            self.verify(digest)

    def test_full_candidates_share_f16_and_reject_wrong_tier(self):
        self.tier = "Full"
        self.inputs()
        self.cast()
        self.compress("Q5_K_M")
        self.compress("Q6_K", self.tmp / "q6")
        with self.assertRaises(ValueError):
            self.compress("Q8_0", self.tmp / "unsupported")
        digest = self.stage()["receipt_sha256"]
        self.assertEqual(self.verify(digest)["quantization"], "Q5_K_M")
        self.tier = "Light"
        with self.assertRaises(ValueError):
            self.verify(digest)

    def test_missing_receipt_requires_attestation_but_mismatch_cannot_be_overridden(self):
        self.inputs(receipt=False)
        self.cast()
        self.compress("Q4_K_M")
        with self.assertRaisesRegex(ValueError, "origin receipt"):
            self.stage()
        origin = self.job / "bnb4-origin.json"
        put(origin, {"format": 1, "tuned": "unknown"})
        with self.assertRaisesRegex(ValueError, "differs"):
            self.stage("--attest-same-merge")
        origin.unlink()
        receipt = self.stage("--attest-same-merge")
        self.assertEqual(self.verify(receipt["receipt_sha256"])["lineage"], "operator-attestation")

    def test_wrong_license_tokenizer_or_unlisted_files_rejected_before_copy(self):
        self.inputs()
        self.cast()
        self.compress()
        self.license.write_bytes(b"not selected")
        with self.assertRaisesRegex(ValueError, "LICENSE"):
            self.stage()
        self.license.write_bytes(b"fixture license")
        put(self.bnb / "tokenizer.json", {"fixture": False})
        sums(self.bnb)
        with self.assertRaisesRegex(ValueError, "tokenizer"):
            self.stage()
        (self.bnb / "training_args.bin").write_bytes(b"untrusted")
        with self.assertRaisesRegex(ValueError, "unlisted"):
            self.stage()
        self.assertFalse(self.bundle.exists())

    def test_static_gguf_guards_and_no_output_on_preflight(self):
        file = self.tmp / "fake.gguf"
        for bad in [b"incomplete", gguf("Q8_0"), gguf("F16", template="mismatch"),
                    gguf("F16", architecture="unknown"), gguf("F16", overlap=True), gguf("F16")[:-48],
                    b"GGUF" + struct.pack("<IQQ", 3, 1, 2**32)]:
            file.write_bytes(bad)
            with self.assertRaises(ValueError):
                gguf_check.inspect(file, "F16", SHAPE, handoff.sha(CHAT.encode()))
        self.inputs()
        (self.merged / "model.safetensors").write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            self.cast("--plan")
        self.assertFalse(self.commands or self.f16.exists())

    def test_seed_copies_only_checked_adapter_inputs(self):
        src = self.tmp / "adapter"
        src.mkdir()
        sig = handoff.signature(self.kit, self.tier)
        put(self.job / "checks.json", {"signature": sig})
        put(src / "adapter_config.json", {"base_model_name_or_path": sig["profile"]["id"],
                                           "peft_type": "LORA", "task_type": "CAUSAL_LM", "r": 16, "lora_alpha": 32})
        (src / "adapter_model.safetensors").write_bytes(tensor("m.lora_A.weight", "m.lora_B.weight"))
        (src / "training_args.bin").write_bytes(b"forbidden")
        put(src / "COMPLETE", {"wrong": True})
        argv = ("seed", "--job", self.job, "--adapter", src, "--approved")
        with self.assertRaises(ValueError):
            self.cli(*argv)
        put(src / "COMPLETE", sig)
        self.cli(*argv)
        self.assertEqual({x.name for x in (self.job / "adapter").iterdir()},
                         {"COMPLETE", "adapter_model.safetensors", "adapter_config.json"})
        with self.assertRaises(ValueError):
            self.cli(*argv)

    def test_seed_merged_and_receipt_after_manifest_change(self):
        folder = model(self.tmp, self.tier, "merged", self.kit)
        put(self.job / "checks.json", {"signature": handoff.signature(self.kit, self.tier)})
        self.cli("seed", "--job", self.job, "--merged", folder, "--approved")
        imported = self.job / "merged"
        expected = verify_export.verify(imported, self.tier, "merged", self.kit)
        put(imported / "tokenizer.json", {"modified": 1})
        sums(imported)
        with self.assertRaisesRegex(ValueError, "changed"):
            launch.record_bnb_origin(self.job, self.tier, self.kit, expected, expected)
        self.assertFalse((self.job / "bnb4-origin.json").exists())

    def test_source_guard_and_compiler_binding(self):
        (self.llama / ".git").mkdir()
        (self.llama / ".git" / "HEAD").write_text("a"*40)
        with self.assertRaisesRegex(ValueError, "revision"):
            export_tools.source(self.llama)
        with self.assertRaises(ValueError):
            export_tools.quantizer(self.quantizer, self.llama)
        self.assertEqual(self.pin["llama_cpp"]["commit"], "fdbe493884ea993bd5caf510827fc8acf5d29b3c")
        self.assertEqual(len(handoff.source_lock()["profiles"]), 2)

        binary = self.tmp / "build/bin/llama-quantize"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"fixture")
        binary.chmod(0o700)
        cache = binary.parent.parent / "CMakeCache.txt"
        cache.write_text(f"CMAKE_HOME_DIRECTORY:INTERNAL={self.tmp}\n")
        with self.assertRaisesRegex(ValueError, "different source"):
            export_tools.quantizer(binary, self.llama)
        cache.write_text(f"CMAKE_HOME_DIRECTORY:INTERNAL={self.llama}\n")
        self.assertEqual(export_tools.quantizer(binary, self.llama), binary)

    def test_converter_process_is_offline_and_credential_free(self):
        with patch.dict(os.environ, {"HF_TOKEN": "private", "PYTHONPATH": "do-not-use",
                                     "NO_LOCAL_GGUF": "1", "CUDA_VISIBLE_DEVICES": "0"}):
            with patch("export_pair.subprocess.run") as external:
                RUN_CONVERTER(["fixture", self.f16], self.job, 3)
        env = external.call_args.kwargs["env"]
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "")
        self.assertEqual(env["OMP_NUM_THREADS"], "3")
        self.assertFalse(set(env) & {"HF_TOKEN", "NO_LOCAL_GGUF", "PYTHONPATH"})
        self.assertEqual(external.call_args.args[0], ["fixture", str(self.f16)])
        self.assertFalse(external.call_args.kwargs.get("shell", False))

    def test_interrupted_conversion_never_publishes_or_overwrites(self):
        self.inputs()
        with patch.object(pair, "execute", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                self.cast()
        self.assertTrue(self.f16.is_dir())
        self.assertFalse((self.f16 / pair.RECEIPT).exists())
        with self.assertRaises(ValueError):
            self.cast()
        self.assertFalse(self.commands)

    def test_packages_only_the_build_script_allowlist(self):
        self.inputs()
        put(self.merged / "unsupported.json", {"note": "not a model asset"})
        sums(self.merged)
        with self.assertRaisesRegex(ValueError, "Unsupported model payload"):
            self.cast()
        self.assertFalse(self.f16.exists())


if __name__ == "__main__":
    unittest.main()
