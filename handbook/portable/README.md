# Portable Nautical Handbook Exporter

This folder builds a self-contained ten-page HTML companion export from the tracked static handbook in `../overlay/usr/share/nautical/handbook/`.
It uses only the Python 3.11+ standard library and never modifies source files.

## Usage

Run the exporter with a fresh output path that does not yet exist.

```sh
python -ISB handbook/portable/export.py --out FRESH_DIRECTORY
```

The output folder receives only the ten interlinked HTML pages (`index.html`, `recipes.html`, `install.html`, `desktop.html`, `development.html`, `packages-containers.html`, `recovery.html`, `assistant.html`, `troubleshooting.html`, and `hotkeys.html`) with no non-HTML sibling files.

## What Each Exported Page Includes

- Inlined stylesheet, print rules, responsive layout, search index, and interactive script with `localStorage` persistence removed so the host stays clean
- Base64 SVG data URIs for the favicon, header star, and chapter illustrations with original `alt` and dimension attributes preserved
- Default-deny Content Security Policy authorizing only the exact SHA-256 hashes of embedded `<style>` and `<script>` blocks plus `img-src data:`
- Existing sibling links and fragments across the ten pages plus one quiet header link to `../../Start%20Here.html` for the `Details/Handbook/` companion layout
- Deterministic UTF-8 output with Unix line endings

## Validation

Run the test suite from the repository root or from this folder.

```sh
python -ISB -m unittest discover -s handbook/portable -v
```
