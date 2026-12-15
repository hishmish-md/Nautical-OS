# Nautical Offline Release Companion

Generates a single standalone offline HTML guide (`Start Here.html`) to ship in the release folder beside the signed Nautical ISO files, detached signatures, checksums, and local Windows VM launchers (`Try Nautical.cmd`, `Open Installer.cmd`).

## Usage

For the standard profile, a source-pinned `bash build/release.sh both` generates the companion after authenticating both ISO files. The build places `Start Here.html`, `verified.json`, `verify_media.py`, their detached signatures and a copy of the public key beside the ISO files. The optional Windows launchers require a separately prepared local preview VM. Keep any test login information separate from the repository and image payloads.

Verify the public key fingerprint against an independently trusted record. Before opening the guide or executing the local verification script, the following checks use that already trusted keyring.

```sh
gpgv --keyring "$PWD/nautical.gpg" verified.json.sig verified.json
gpgv --keyring "$PWD/nautical.gpg" 'Start Here.html.sig' 'Start Here.html'
gpgv --keyring "$PWD/nautical.gpg" verify_media.py.sig verify_media.py
```

### Manual rendering

Manual rendering expects independently verified metadata and produces an unsigned page.

Requires Python 3 (standard library only, no third-party packages or network access).

```sh
python3 docs/handoff/render.py --input verified.json --output "Start Here.html"
```

On Windows PowerShell:

```powershell
python .\docs\handoff\render.py --input .\verified.json --output ".\Start Here.html"
```

Optional flags:

- `--images-dir <path>` overrides the default `../images` screenshot directory.
- `--companions` adds six offline guides, the [owner manual](../manual/README.md), the [Linux quick reference](../reference/README.md) and the [portable handbook](../../handbook/portable/README.md) to the navigation. Export the handbook into `Details/Handbook`. Save the manual as `Details/Owner manual.html` and the reference as `Details/Quick reference.html`. Include `Nautical Tour.html`, `Build Results.html`, `Details/Desk card.html`, `Details/Packages.html`, `Details/Profiles.html` and `Details/Assistant Preferences.html`. The prepared Windows instructions also cover `Details/Workspace/Practice Nautical.cmd`, `Details/Workspace/GPU Console.cmd` and `Verify Release.cmd`. Default output uses only `#anchor` links.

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
