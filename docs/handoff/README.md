# Nautical Offline Release Companion

Generates a single standalone offline HTML guide (`Start Here.html`) to ship in the release folder beside the signed Nautical ISO files, detached signatures, checksums, and local Windows VM launchers (`Try Nautical.cmd`, `Open Installer.cmd`).

## Usage

Requires Python 3 (standard library only, no third-party packages or network access).

```sh
python3 docs/handoff/render.py --input verified.json --output "Start Here.html"
```

On Windows PowerShell:

```powershell
python .\docs\handoff\render.py --input .\verified.json --output ".\Start Here.html"
```

Optional flag: `--images-dir <path>` overrides the default `../images` screenshot directory.

## Input Schema (`verified.json`)

All displayed release metadata is derived strictly from the validated input JSON. Extra or missing keys are rejected.

- `version`: dotted numeric string (e.g. `"0.1.0"`)
- `pkgrel`: positive integer (e.g. `1`)
- `revision`: 40-character lowercase hex Git commit hash
- `fingerprint`: 40-character uppercase hex GPG signing fingerprint
- `images`: array of exactly 2 objects (`desktop` and `complete`), each with:
  - `edition`: `"desktop"` or `"complete"`
  - `filename`: `"nautical-<version>-<edition>-x86_64.iso"`
  - `bytes`: positive integer ISO byte size
  - `sha256`: 64-character lowercase hex SHA-256 digest

## Tests

Tests generate synthetic in-memory/temporary inputs only and write no tracked build outputs:

```sh
python3 -B -m unittest discover -s docs/handoff -v
```
