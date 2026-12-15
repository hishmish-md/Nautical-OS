#!/usr/bin/env python3
"""Build one offline Nautical tour from a vetted JSON manifest and PNG files."""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import os
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Iterator

if __package__:
    from . import tour_png as png
else:
    import tour_png as png

ASSETS = Path(__file__).resolve().parent
MAX_JSON = 256 * 1024
MAX_SLIDES = 36


@dataclass(frozen=True)
class Slide:
    chapter: str
    title: str
    alt: str
    caption: str
    notes: tuple[str, ...]
    image: png.Image


@dataclass(frozen=True)
class Tour:
    title: str
    intro: str
    slides: tuple[Slide, ...]


def unique(pairs: list[tuple]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def text(obj: dict, key: str, limit: int) -> str:
    value = obj.get(key)
    if (
        not isinstance(value, str) or not value.strip() or len(value) > limit
        or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value)
    ):
        raise ValueError(f"{key} must be one nonempty line of at most {limit} characters")
    return value.strip()


def load_tour(manifest: Path) -> Tour:
    root = manifest.parent.resolve(strict=True)
    data = png.read_file(root, (manifest.name,), MAX_JSON)
    try:
        obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("expected a valid UTF-8 JSON manifest") from exc
    keys = {"schema", "title", "intro", "slides"}
    if not isinstance(obj, dict) or set(obj) != keys:
        raise ValueError("expected exactly schema, title, intro and slides")
    if type(obj["schema"]) is not int or obj["schema"] != 1:
        raise ValueError("expected manifest schema 1")
    title = text(obj, "title", 90)
    intro = text(obj, "intro", 240)
    records = obj["slides"]
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_SLIDES:
        raise ValueError(f"expected between 1 and {MAX_SLIDES} slides")

    slides = []
    chapters = set()
    total = pixels = 0
    for number, row in enumerate(records, 1):
        try:
            required = {"chapter", "title", "image", "alt", "caption"}
            if not isinstance(row, dict) or set(row) - {"notes"} != required:
                raise ValueError("expected chapter, title, image, alt, caption and optional notes")
            chapter = text(row, "chapter", 48)
            if not slides or chapter != slides[-1].chapter:
                if chapter.casefold() in chapters:
                    raise ValueError("group slides from each chapter together with consistent case")
                chapters.add(chapter.casefold())
            heading = text(row, "title", 100)
            alt = text(row, "alt", 400)
            caption = text(row, "caption", 800)
            notes = row.get("notes", [])
            if not isinstance(notes, list) or len(notes) > 4:
                raise ValueError("notes must be a list of up to four short annotations")
            annotations = tuple(text({"note": note}, "note", 180) for note in notes)
            path = png.image_parts(row["image"])
            try:
                raw = png.read_file(root, path, min(png.MAX_IMAGE, png.MAX_TOTAL - total))
            except OSError as exc:
                raise ValueError("cannot open the local screenshot") from exc
            total += len(raw)
            image = png.clean_png(raw)
            pixels += image.width * image.height
            if pixels > png.MAX_TOTAL_PIXELS:
                raise ValueError("the combined screenshot dimensions exceed 128 megapixels")
            slides.append(Slide(chapter, heading, alt, caption, annotations, image))
        except ValueError as exc:
            raise ValueError(f"slide {number} — {exc}") from exc
    return Tour(title, intro, tuple(slides))


def digest(content: str) -> str:
    binary = hashlib.sha256(content.encode("utf-8")).digest()
    return base64.b64encode(binary).decode("ascii")


def esc(value: str) -> str:
    return html.escape(value, quote=True)


def article(slide: Slide, index: int, count: int) -> str:
    number = index + 1
    image = slide.image
    notes = ""
    if slide.notes:
        items = "".join(f"<li>{esc(note)}</li>" for note in slide.notes)
        notes = f'<ul class="notes" aria-label="Details">{items}</ul>'
    image64 = base64.b64encode(image.data).decode("ascii")
    loading = "eager" if not index else "lazy"
    decoding = "sync" if not index else "async"
    return f"""
    <article class="slide" aria-labelledby="heading-{number}">
      <div class="heading">
        <p class="eyebrow"><span>{number:02}</span><span class="chapter">{esc(slide.chapter)}</span></p>
        <h2 id="heading-{number}" tabindex="-1">{esc(slide.title)}</h2>
      </div>
      <figure class="shot">
        <img src="data:image/png;base64,{image64}" width="{image.width}" height="{image.height}"
             alt="{esc(slide.alt)}" loading="{loading}" decoding="{decoding}">
        <figcaption>
          <span class="counter">{number:02} <span aria-hidden="true">/</span> {count:02}</span>
          <progress max="{count}" value="{number}" aria-label="Slide {number} of {count}"></progress>
          <button type="button" class="expand interactive" aria-haspopup="dialog">
            <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/></svg>
            Full image
          </button>
        </figcaption>
      </figure>
      <div class="story">
        <p class="caption">{esc(slide.caption)}</p>
        {notes}
      </div>
    </article>
"""


def render(tour: Tour) -> Iterator[str]:
    """Yield page sections so the complete base64 document need not be held in memory."""
    markup = (ASSETS / "tour.html").read_text(encoding="utf-8")
    css = (ASSETS / "tour.css").read_text(encoding="utf-8")
    script = (ASSETS / "tour.js").read_text(encoding="utf-8")
    before, after = markup.split("<!-- SLIDES -->")
    options = []
    previous = None
    for i, slide in enumerate(tour.slides):
        if slide.chapter != previous:
            options.append(f'<option value="{i}">{esc(slide.chapter)}</option>')
            previous = slide.chapter
    # Substitute trusted templates exactly once. Manifest values are always escaped
    # text or attributes. They never enter the script, CSS, or policy itself.
    fields = {
        "title": esc(tour.title), "intro": esc(tour.intro), "chapters": "".join(options),
        "css": css, "js": script, "css_hash": digest(css), "js_hash": digest(script),
    }
    yield Template(before).substitute(fields)
    for i, slide in enumerate(tour.slides):
        yield article(slide, i, len(tour.slides))
    yield Template(after).substitute(fields)


def save(tour: Tour, output: Path, force: bool) -> None:
    if output.suffix.lower() != ".html":
        raise ValueError("choose an .html output file")
    if output.exists() or output.is_symlink():
        if png.linked(output.lstat()) or not output.is_file():
            raise ValueError("output must be a regular HTML file")
        if not force:
            raise ValueError("output exists, use --force to replace it")
    # Stage an entire page before publishing. Never truncate the old copy on error.
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=output.parent, delete=False) as handle:
            tmp = Path(handle.name)
            for part in render(tour):
                handle.write(part)
        if force:
            os.replace(tmp, output)
        elif os.name == "nt":
            os.rename(tmp, output)  # Windows refuses an existing destination.
        else:
            os.link(tmp, output)  # Exclusive, even if the destination just appeared.
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="UTF-8 JSON manifest")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="standalone .html file")
    mode.add_argument("--check", action="store_true", help="validate all inputs without writing")
    parser.add_argument("--force", action="store_true", help="replace an existing HTML file")
    args = parser.parse_args(argv)
    if args.force and args.check:
        parser.error("--force requires --output")
    try:
        if args.output and args.input.resolve() == args.output.resolve():
            raise ValueError("input and output must be distinct files")
        tour = load_tour(args.input)
        if not args.check:
            save(tour, args.output, args.force)
    except (OSError, ValueError, RuntimeError, OverflowError) as exc:
        print(f"Tour could not be built. {exc}", file=sys.stderr)
        return 1
    result = "Validated" if args.check else "Rendered"
    chapters = len({s.chapter for s in tour.slides})
    print(f"{result} {len(tour.slides)} slide(s) in {chapters} chapter(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
