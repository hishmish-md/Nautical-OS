# Nautical Assistant Preferences Workbench

This directory builds a standalone, offline HTML workbench for drafting the Nautical master prompt, personality file, and user preference settings without editing the wrong files or touching user data.

## Render the workbench

Run the renderer with Python 3.11 or newer from the repository root.

```sh
python -IB tools/prompt/render.py --output 'Assistant Preferences.html'
```

The generated file is self-contained with inline CSS, SVG, and JavaScript. Do not commit generated HTML files into the repository.

## Grounded sources

`render.py` reads the actual shipped defaults and backend bounds directly from the repository before writing HTML.

- `assistant/packaging/master.md` supplies the shipped default master prompt.
- `assistant/packaging/preferences.toml` supplies the shipped default preferences.
- `assistant/packaging/assistant-policy.toml` and `assistant/packaging/live-policy.toml` ground the root-owned policy summary.
- `assistant/src/config.rs` supplies the character limits (`1,100` for master, `320` for personality), disk size limits (`16,384` and `8,192` bytes), and numeric bounds (`max_tools` `1` to `8`, `timeout_seconds` `1` to `600`, `context_length` `256` to `131,072`).
- `assistant/src/actions.rs` supplies all five packaged personality presets (`professional`, `concise`, `conversational`, `educational`, and `custom`).
- `assistant/src/engine.rs`, `assistant/src/window.rs`, and `assistant/src/protocol.rs` supply the harness contract wording, context budget constants, and all 19 registered operations.

## Privacy and browser safety

The rendered page enforces a strict Content Security Policy and avoids all host, storage, and network APIs.

- No network calls, external links, or remote fonts.
- No local file reads, file inputs, downloads, or automatic configuration writes.
- No browser storage, cookies, or clipboard reads and writes.
- No `eval`, `new Function`, or raw HTML injection via `innerHTML`.
- All output boxes support manual text selection so owners can review and copy on the machine where they edit files, or follow the page as a guide alongside a prepared guest that cannot share the host clipboard.

## Run tests

```sh
python -IB -m unittest discover -s tools/prompt -p 'test_*.py' -v
```
