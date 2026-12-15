#!/usr/bin/env python3
"""Render the standalone offline Nautical build profile configurator HTML.

Usage:
    python -IB tools/profiles/render.py --output Profiles.html
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Support isolated mode (-I) by adding only this tool's own directory.
TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

from catalog_bridge import build_model  # noqa: E402
from template import render_html  # noqa: E402


def validate_output_path(raw_output: str) -> Path:
    """Validate the destination path without following symlinks or directories."""
    if not raw_output or "\x00" in raw_output:
        raise ValueError("Output path must be a non-empty file path")
    path = Path(raw_output)
    if path.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink: {path}")
    if path.exists() and path.is_dir():
        raise ValueError(f"Output path is a directory: {path}")
    parent = path.resolve().parent
    if not parent.exists() or not parent.is_dir():
        raise FileNotFoundError(f"Output parent directory does not exist: {parent}")
    return path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render the offline Nautical build profile configurator."
    )
    parser.add_argument(
        "-o",
        "--output",
        default="Profiles.html",
        help="Destination HTML file path (default: Profiles.html)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        output_path = validate_output_path(args.output)
        model = build_model()
        document = render_html(model)
        output_path.write_text(document, encoding="utf-8", newline="\n")
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
