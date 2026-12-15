# Nautical owner manual

A portable English manual for the private release folder. The first chapter covers install choices, image hashes, measured results and limits. Its 20 chapters include setup, daily use, model import, recovery and training. Search, reading history, the light and dark themes, and printing work offline. A reader only needs a browser. Keep the adjacent `Guides/Images` folder for the screenshots.

## Build from a clean checkout

Use a fresh working directory for output. Keep the manual source commit separate from the ISO commit when later guide updates have landed. In Bash, run these commands at the project root with Python 3.11 or later.

```bash
out=$(mktemp -d)
python -m venv "$out/env"
"$out/env/bin/python" -m pip install --only-binary=:all: -r docs/manual/requirements.txt
"$out/env/bin/python" -IB docs/manual/collect.py --revision "$(git rev-parse HEAD)" --details "$out/Details"
"$out/env/bin/python" -IB docs/manual/render.py --details "$out/Details" --output "$out/Details/Owner manual.html"
```

The collector uses an explicit source list. It prepares the Markdown files in `Guides` and `Workspace` and the project screenshots in `Guides/Images`. It refuses to replace an existing output directory. Add new material to the mapping in `collect.py`. To include another chapter, also add it to `CHAPTER_MANIFEST` in `render.py`. Keep private materials and VM credentials outside these sources.

The renderer uses markdown-it-py with raw HTML disabled. It rewrites matching local chapters and headings to page anchors. Links to external pages, files outside the manual and missing topics keep their text. Code samples remain text. The only image sources are local PNGs in the supplied image directory. Search and navigation stay in the current browser session.

Finish generating the [other local guides](../handoff/README.md) before signing a new delivery. Use the [inventory verifier](../../tools/owner/README.md) on the assembled folder.

## Checks

```bash
"$out/env/bin/python" -IB docs/manual/test_render.py
```

The tests cover the actual guide list plus synthetic Markdown fixtures for local links, traversal, section IDs, escaping, tables, code, images and missing sources. To exercise the result manually, disconnect networking, search for `rootless`, open Recovery, select another chapter, go back, switch the theme and preview printing the selected chapter.
