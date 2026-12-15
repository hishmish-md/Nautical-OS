# Nautical Quick Reference

Offline single-file HTML renderer for the Nautical guide catalog.

## Files

- `render.py` — Validates `*.toml` guide files with Python 3.11+ stdlib and renders one standalone HTML document.
- `reference.css` — Embedded stylesheet with light default, twilight dark system theme, reduced motion and print rules.
- `reference.js` — Embedded script for live search, category filtering, topic jump sync, deep links and reading navigation.
- `test_render.py` — Unit tests for the TOML parser, HTML escaping and output integrity.

## Render

```sh
python render.py --guides ../../assistant/guides --output "Details/Quick reference.html"
```

Keep generated HTML files out of version control.

## Test

```sh
python -m unittest discover -s . -v
```
