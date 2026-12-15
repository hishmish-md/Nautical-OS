#!/usr/bin/env python3
"""Collect the public-facing guides used by the private owner manual."""
from __future__ import annotations

import argparse
import posixpath
import re
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "https://github.com/hishmish-md/Nautical"

# The title controls the Windows filename. No private project directory,
# notebook output, model, VM login, or unreviewed screenshot is collected.
GUIDES = {
    "docs/release.md": "Release notes",
    "docs/try.md": "First steps",
    "docs/hardware.md": "Hardware",
    "docs/assistant-use.md": "Assistant owner guide",
    "docs/assistant-examples.md": "Assistant exercises",
    "tools/update-media/README.md": "Update image",
    "docs/build.md": "Build",
    "installer/README.md": "Installer",
    "installer/diagnostics/README.md": "Installer diagnostics",
    "installer/addons/README.md": "Optional models",
    "installer/updates/README.md": "Updating",
    "installer/rescue/README.md": "Rescue",
    "app/README.md": "Desktop interface",
    "desktop/README.md": "Desktop settings",
    "assistant/README.md": "Assistant",
    "runtime/docs/CLI.md": "Local models",
    "workbench/README.md": "Development",
    "workbench/docs/AUR_REVIEW_GUIDE.md": "AUR review",
    "host/README.md": "Hosting",
    "recovery/README.md": "Recovery",
    "tools/owner/README.md": "Verify contents",
    "qa/qualification/README.md": "Compare reports",
    "qa/hardware/README.md": "Hardware reports",
    "qa/witness/README.md": "Test disk",
    "qa/serving/README.md": "Measure performance",
    "qa/gpu-console/README.md": "Console build",
    "training/README.md": "Training workflow",
    "training/COLAB.md": "Colab",
    "training/EXPORT.md": "Export a model",
    "training/HTTP_EVALUATION.md": "Evaluation",
    "training/cards/DATASET.md": "Dataset card",
    "training/cards/LIGHT.md": "Light card",
    "training/cards/FULL.md": "Full card",
    "training/audit/README.md": "Dataset audit",
    "training/challenge/README.md": "Model challenge",
    "training/review/README.md": "Training review",
}
WORKSPACE = {
    "tools/launcher/README.md": "Launch Guide",
    "qa/gpu-preview/README.md": "GPU Guide",
    "qa/practice/README.md": "Practice Guide",
}
IMAGES = (
    "grub", "host", "light-checks", "live", "occupied", "projects",
    "quick-chat", "quick-reference", "timers", "topic-search", "welcome", "windows-launch",
)
FILES = {
    **{src: f"Guides/{title}.md" for src, title in GUIDES.items()},
    **{src: f"Workspace/{title}.md" for src, title in WORKSPACE.items()},
    **{f"docs/images/{name}.png": f"Guides/Images/{name}.png" for name in IMAGES},
}


def source_path(name: str) -> Path:
    path = ROOT / name
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"Expected a regular source file at {name}")
    return path


def localize(text: str, source: str, revision: str) -> str:
    """Rewrite links in the curated Markdown sources before rendering."""
    here = posixpath.dirname(FILES[source])

    def link(match: re.Match[str]) -> str:
        raw = match[1]
        parsed = urlsplit(raw)
        if raw.startswith("#") or parsed.scheme in ("https", "http"):
            return match[0]
        path = unquote(parsed.path)
        rel = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
        if (parsed.scheme or parsed.netloc or parsed.query or "\\" in path
                or ":" in path or rel.startswith(("/", "../")) or rel == ".."):
            raise ValueError(f"Unexpected link in {source}")
        if rel + "/README.md" in FILES:
            rel += "/README.md"
        if rel in FILES:
            target = quote(posixpath.relpath("/" + FILES[rel], "/" + here))
        else:
            kind = "tree" if (ROOT / rel).is_dir() else "blob"
            target = f"{REPOSITORY}/{kind}/{revision}/{quote(rel)}"
        tail = "#" + parsed.fragment if parsed.fragment else ""
        return f"]({target}{tail})"

    body = re.sub(r"\]\(([^)\n]+)\)", link, text).rstrip()
    return (body + f"\n\n[Private source copy]({REPOSITORY}/blob/{revision}/{source})"
            " · Some links open the private repository.\n")


def collect(details: Path, revision: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Supply the full lowercase Git commit of the guides")
    if len(set(FILES.values())) != len(FILES):
        raise ValueError("Duplicate output path")
    sources = {src: source_path(src) for src in FILES}
    # Use a fresh destination. A previous signed delivery must stay intact.
    details.mkdir(parents=True, exist_ok=False)
    for name, path in sources.items():
        dest = details / FILES[name]
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".md":
            body = localize(path.read_text(encoding="utf8"), name, revision)
            with dest.open("x", encoding="utf8", newline="\n") as stream:
                stream.write(body)
        else:
            with dest.open("xb") as stream:
                stream.write(path.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details", type=Path, required=True, help="New Details directory")
    parser.add_argument("--revision", required=True, help="Full Git commit of this source tree")
    args = parser.parse_args()
    try:
        collect(args.details, args.revision)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
