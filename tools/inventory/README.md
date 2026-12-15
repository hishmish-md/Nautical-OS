# Nautical 0.1.0 Desktop Package Explorer

Offline generator for inspecting the base installed-system SquashFS package set of Nautical 0.1.0.

## Purpose

This tool reads a locally extracted Arch `var/lib/pacman/local` directory and a matching `pacman -Q` package list, verifies exact name and version parity, resolves direct dependency names against installed packages and virtual provides, and writes a standalone offline HTML explorer plus a machine-readable JSON export.

The generator uses Python 3.11+ standard library modules only. The HTML output requires no network access, external fonts, cookies, or browser storage.

## CLI Usage

Run from the repository root to generate both the standalone HTML page and the JSON export.

```bash
python -ISB tools/inventory/inventory.py --local-db DIR --packages FILE --html FRESH.html --json FRESH.json
```

You can also export JSON alone by passing `--json` without `--html`, or HTML alone by passing `--html` without `--json`.

- `--local-db DIR` — Trusted locally extracted `var/lib/pacman/local` directory containing one flat subdirectory per package with a regular `desc` file.
- `--packages FILE` — Text output of `pacman -Q` where each row is `package-name exact-version`.
- `--html FRESH.html` — Destination path for the standalone offline HTML explorer.
- `--json FRESH.json` — Destination path for the machine-readable JSON snapshot.

## Collected Metadata

Only the following Arch pacman `desc` fields are read when present.

- `%NAME%`, `%VERSION%`, `%DESC%`, `%ARCH%`, `%LICENSE%`, `%ISIZE%` or `%SIZE%`, `%REASON%`, `%GROUPS%`, `%DEPENDS%`, `%PROVIDES%`, and `%OPTDEPENDS%`.

Build machine identifiers, URLs, packager strings, timestamps, and filesystem paths are not collected or emitted.

## Synthetic Tests

Run the local synthetic unit test suite from the repository root.

```bash
python -ISB -m unittest discover -s tools/inventory -p "test_*.py"
```

## Scope and Limits

- **Base target only** — Reflects pacman metadata from the base installed-system SquashFS image only.
- **Outside scope** — Optional model weights, extra runtime payloads, live environment packages, embedded dependencies, and later post-install changes are not covered.
- **Metadata license labels** — Packaged license identifiers come from pacman `desc` metadata and do not constitute a legal license review.
- **Name-only dependency matching** — Direct requirements and reverse links match package names and known virtual provides by name only without version constraint solving.
- **No intention or removal claims** — Missing `%REASON%` fields are not used to infer installation intention, and this tool makes no necessity claims or removal recommendations.
