"""Bounded reads and validation of local PNG screenshots for the tour."""

from __future__ import annotations

import os
import re
import stat
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

MAX_IMAGE = 16 * 1024**2
MAX_TOTAL = 96 * 1024**2
MAX_PIXELS = 20_000_000
MAX_TOTAL_PIXELS = 128_000_000
SIGNATURE = b"\x89PNG\r\n\x1a\n"
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,126}", re.ASCII)
DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])", re.IGNORECASE)
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
ADAM7 = (
    (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
    (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
)


@dataclass(frozen=True)
class Image:
    width: int
    height: int
    data: bytes


def image_parts(name: object) -> tuple[str, ...]:
    if not isinstance(name, str) or len(name) > 512 or not name.lower().endswith(".png"):
        raise ValueError("image must be a relative PNG filename")
    parts = tuple(name.split("/"))
    for part in parts:
        if (
            SEGMENT.fullmatch(part) is None
            or part.endswith((" ", "."))
            or DEVICE.fullmatch(part.split(".")[0].rstrip())
        ):
            raise ValueError("invalid image path component")
    return parts


def linked(entry: os.stat_result) -> bool:
    return stat.S_ISLNK(entry.st_mode) or bool(
        getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def read_file(root: Path, parts: tuple[str, ...], limit: int) -> bytes:
    """Open only regular files. Never follow manifest-selected links or junctions."""
    path = root
    for part in parts[:-1]:
        path = path / part
        info = path.lstat()
        if linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("expected a directory without links or junctions")
    path = path / parts[-1]
    before = path.lstat()
    if linked(before) or not stat.S_ISREG(before.st_mode):
        raise ValueError("expected a regular file without links")
    if not 0 < before.st_size <= limit:
        raise ValueError("file is empty or exceeds the byte limit")
    if not path.resolve(strict=True).is_relative_to(root):
        raise ValueError("file lies outside the manifest folder")

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                child = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
                )
                os.close(directory)
                directory = child
            fd = os.open(parts[-1], flags, dir_fd=directory)
        finally:
            os.close(directory)
    else:
        fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(stream.fileno())
        if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(before, actual):
            raise ValueError("file changed while opening")
        data = stream.read(limit + 1)
    if len(data) != before.st_size or not os.path.samestat(before, path.lstat()):
        raise ValueError("file changed while reading")
    return data


def check_scanlines(payload: bytes, width: int, height: int, bits: int, interlace: int) -> None:
    """Bound decompression to the exact layout, including Adam7 pass filters."""
    rows = []
    for x, y, dx, dy in ADAM7 if interlace else ((0, 0, 1, 1),):
        if x < width and y < height:
            columns = (width - x + dx - 1) // dx
            stride = 1 + (columns * bits + 7) // 8
            rows.extend([stride] * ((height - y + dy - 1) // dy))
    expected = sum(rows)
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(payload, expected + 1)
    except zlib.error as exc:
        raise ValueError("invalid compressed PNG data") from exc
    if len(raw) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("PNG data length differs from its declared dimensions")
    offset = 0
    for stride in rows:
        if raw[offset] > 4:
            raise ValueError("invalid PNG row filter")
        offset += stride


def clean_png(data: bytes) -> Image:
    """Validate the screenshot and discard ancillary text, profiles and metadata."""
    if not data.startswith(SIGNATURE) or len(data) > MAX_IMAGE:
        raise ValueError("expected a bounded PNG screenshot")
    output = bytearray(SIGNATURE)
    payload = bytearray()
    seen = set()
    offset = len(SIGNATURE)
    width = height = color = depth = interlace = entries = 0
    previous = b""
    for _ in range(4096):
        if offset + 12 > len(data):
            raise ValueError("truncated PNG")
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + size
        if end > len(data) or not re.fullmatch(rb"[A-Za-z]{2}[A-Z][A-Za-z]", kind):
            raise ValueError("invalid PNG chunk")
        chunk = data[offset + 8:end - 4]
        crc, = struct.unpack_from(">I", data, end - 4)
        if zlib.crc32(kind + chunk) != crc:
            raise ValueError("incorrect PNG checksum")
        if not previous and kind != b"IHDR":
            raise ValueError("missing PNG header")
        if kind in {b"IHDR", b"PLTE", b"tRNS"} and kind in seen:
            raise ValueError("duplicate PNG chunk")

        keep = True
        if kind == b"IHDR":
            if size != 13:
                raise ValueError("incorrect PNG header length")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if (
                not 1 <= width <= 8192 or not 1 <= height <= 8192
                or width * height > MAX_PIXELS or depth not in DEPTHS.get(color, ())
                or compression or filtering or interlace not in (0, 1)
            ):
                raise ValueError("unsupported PNG dimensions or color format")
        elif kind == b"PLTE":
            if (
                b"IDAT" in seen or b"tRNS" in seen or color in (0, 4)
                or not 3 <= size <= 768 or size % 3
                or (color == 3 and size // 3 > 2**depth)
            ):
                raise ValueError("invalid PNG palette")
            entries = size // 3
        elif kind == b"tRNS":
            if b"IDAT" in seen or not (
                (color == 3 and 1 <= size <= entries)
                or (color == 0 and size == 2)
                or (color == 2 and size == 6)
            ):
                raise ValueError("invalid PNG transparency")
        elif kind == b"IDAT":
            if b"IDAT" in seen and previous != b"IDAT":
                raise ValueError("non-contiguous PNG data")
            if color == 3 and not entries:
                raise ValueError("missing indexed PNG palette")
            payload.extend(chunk)
        elif kind == b"IEND":
            if end != len(data) or size or not payload:
                raise ValueError("invalid PNG end or trailing bytes")
            check_scanlines(bytes(payload), width, height, depth * CHANNELS[color], interlace)
            output.extend(data[offset:end])
            return Image(width, height, bytes(output))
        elif kind in {b"acTL", b"fcTL", b"fdAT"} or kind[0] < 97:
            raise ValueError("animated or unsupported PNG chunk")
        else:
            # Preserve the standard transfer curve indication only. No filenames,
            # author data, textual metadata, timestamps, EXIF or custom profiles.
            keep = (
                kind == b"sRGB" and size == 1 and chunk[0] <= 3
                and b"PLTE" not in seen and b"IDAT" not in seen and kind not in seen
            )
        if keep:
            output.extend(data[offset:end])
        seen.add(kind)
        previous = kind
        offset = end
    raise ValueError("too many PNG chunks")
