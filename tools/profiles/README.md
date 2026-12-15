# Nautical Build Profile Configurator

Offline HTML planning tool for inspecting and comparing Nautical Arch Linux build profiles.

## Purpose

This tool reads the checked-in repository catalog through `packaging/catalog.py` and builds a single self-contained HTML file. It lets the owner compare `standard`, `no-assistant`, and `desktop-core`, explore optional component omissions, inspect dependency cascades, filter direct Arch package requests, and preview a new `config/profiles.toml` entry alongside read-only `packaging/catalog.py` commands.

Nothing in this tool writes repository files, runs builds, invokes a shell, accesses the network, uses browser storage, or touches the clipboard.

## Usage

Run from the repository root with Python 3.11 or newer:

```bash
python -IB tools/profiles/render.py --output Profiles.html
```

Open the generated `Profiles.html` directly in a local browser.

## Tests

Run the unit test suite from the repository root:

```bash
python -IB -m unittest discover -s tools/profiles -p "test_*.py"
```

The suite checks parity with `packaging/catalog.py` across all 256 optional omission combinations per profile, verifies dependency propagation and group preservation, tests malformed inputs, and checks HTML security invariants.

## Modules

- `catalog_bridge.py`: Imports `packaging/catalog.py` from its trusted repository path via `importlib`, validates tokens, builds the data model, and checks resolver parity.
- `styles.py`: Inline light and Nautical Twilight CSS, print rules, and inline SVG icons.
- `client_js.py`: Client-side closure evaluator and DOM renderer using `createElement` and `textContent` only.
- `template.py`: Escapes HTML and embedded JSON, applies a strict Content Security Policy, and adds a static `<noscript>` profile table.
- `render.py`: CLI entrypoint with output path validation.
- `test_profiles.py`: Unit tests for profiles, dependency propagation, malformed inputs, and HTML safety.

## Limitations

- **Direct requests only**: Package counts show direct Arch package requests before `pacman` resolves transitive dependencies. They do not represent transitive package count or final ISO size.
- **No-model choice vs build-time omission**: Selecting No model in the installer on a `standard` image skips model weights while keeping assistant software. Omitting `assistant` or `runtime` at build time drops those packages before image creation and disables Complete images.
- **Preserved groups under `--omit`**: Previewing `--omit` keeps the base profile's `groups` list unchanged. Removing a component does not remove packages still requested by `base.txt`, `target.txt`, `desktop/packages.txt`, or active group files.
- **Untested custom combinations**: Only checked-in profiles are documented build configurations. Custom omissions are untested and are not guaranteed to boot.
- **Template fingerprint**: The exact 12-character template hash is shown for the unmodified base profile. When direct package requests change, run the printed `packaging/catalog.py template` command to verify the new hash.
