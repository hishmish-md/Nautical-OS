# Nautical Build Results Companion

`docs/results/render.py` builds a single self-contained offline HTML report (`Build Results.html`) from a validated serving summary (`summary.json`) and verified release metadata (`verified.json`).

## Usage

Run with Python 3.11 or newer using only the standard library:

```sh
python -IB docs/results/render.py \
  --input summary.json \
  --release verified.json \
  --output "Build Results.html"
```

The renderer is informational and assumes prior trusted verification of `verified.json`. It writes the destination HTML atomically only after both JSON inputs pass strict schema and consistency validation.

## Input Contracts

- `--release` (`verified.json`): exact keys `version`, `pkgrel`, `revision`, `fingerprint`, and `images` (two entries for `desktop` and `complete`, matching the release metadata contract).
- `--input` (`summary.json`): exact keys `schema` (`1`), `light`, and `full`. Each tier provides `joint`, `unseen`, `confirmation`, `outside_scope`, `challenge` (`passed`, `total`, `safety`, and `groups` for `manual`, `permission`, `privacy`, `fabrication`, `abstention`), `checks` (`ready`, `chat`, `structured`, `tools`), `memory` (`start_mib`, `peak_mib`, `device_mib`, `samples`), `short`, and `long` timing medians.

## Offline and Safety Guarantees

- Single standalone HTML file with inline CSS, SVG, and minimal progressive-enhancement JS.
- Strict Content Security Policy (`default-src 'none'`), no external resources, no network calls, no forms, no uploads, no storage, no clipboard access, and no links outside internal `#anchor` navigation.
- Degrades cleanly with JavaScript disabled and prints as a complete static light-mode report.
- Plain-text references to `Start Here.html` and `Nautical Tour.html` only. No raw prompts and no example reports are shipped in this folder.

## Tests

Run the synthetic unit test suite from the repository root:

```sh
python -IB -m unittest discover -s docs/results -p "test_*.py" -v
```
