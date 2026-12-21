#!/usr/bin/env python3
"""Render a standalone offline HTML release companion for Nautical.

Reads a validated release metadata JSON file and embeds real desktop
screenshots from ../images/ into a single self-contained HTML file with no
network requests, external fonts, trackers, or executable links.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import re
import struct
import sys
from pathlib import Path
from typing import Any

VERSION_RE = re.compile(r"\d+\.\d+\.\d+", re.ASCII)
HEX40_LOWER_RE = re.compile(r"[0-9a-f]{40}", re.ASCII)
HEX40_UPPER_RE = re.compile(r"[0-9A-F]{40}", re.ASCII)
HEX64_LOWER_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

MAX_JSON_BYTES = 256 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_ISO_BYTES = 128 * 1024**3

TOP_LEVEL_KEYS = frozenset({"version", "pkgrel", "revision", "fingerprint", "images"})
IMAGE_KEYS = frozenset({"edition", "filename", "bytes", "sha256"})
REQUIRED_EDITIONS = frozenset({"desktop", "complete"})

HERO_IMAGE_SPEC = (
    "welcome.png",
    "Nautical desktop welcome",
    "Installed Nautical Hyprland desktop in daytime mode showing the Welcome screen, "
    "offline indicator, workspace bar, and entry points for diagnostics, documentation, and local models.",
)

GALLERY_IMAGE_SPECS = (
    (
        "live.png",
        "Live session and installer entry",
        "Offline 64-bit UEFI live session displaying preflight memory and media details "
        "alongside Install Nautical, Handbook, and Terminal launchers.",
    ),
    (
        "host.png",
        "Nautical Host overview",
        "Local host status view reporting CPU, memory, storage, systemd service health, "
        "firewall status, developer tools, and recovery state offline.",
    ),
    (
        "quick-chat.png",
        "Floating assistant in Twilight",
        "Floating local assistant overlay on the dark Nautical Twilight desktop with "
        "history disabled and quick links to Diagnostics, Models, and Settings.",
    ),
    (
        "grub.png",
        "Installed GRUB boot menu",
        "Post-install GRUB menu offering the current Nautical Linux kernel, Linux LTS, "
        "LTS text recovery console, and UEFI Firmware Settings.",
    ),
)

COMPANION_PAGES = (
    (
        "Nautical%20Tour.html",
        "Desktop tour",
        "Guided look at the Hyprland workspace, host tools, and offline apps.",
        "compass",
    ),
    (
        "Details/Desk%20card.html",
        "Desktop shortcuts",
        "Find panel controls and key combinations or print the one-page guide.",
        "monitor",
    ),
    (
        "Build%20Results.html",
        "Light vs Full",
        "Measured task scores, safety flags, GPU memory use and speed.",
        "layers",
    ),
    (
        "Details/Packages.html",
        "Installed packages",
        "Browse the base system by name, version, dependency or license label.",
        "layers",
    ),
    (
        "Details/Profiles.html",
        "Package planner",
        "Compare build profiles, optional components, and direct Arch packages.",
        "drive",
    ),
    (
        "Details/Assistant%20Preferences.html",
        "Prompt editor",
        "Draft the master prompt, personality preset, and assistant preferences.",
        "terminal",
    ),
)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _read_regular_file(path: Path, max_bytes: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file: {path.name}")
    size = path.stat().st_size
    if size <= 0 or size > max_bytes:
        raise ValueError(f"File size out of range for {path.name}: {size} bytes")
    return path.read_bytes()


def validate_release(data: Any) -> dict[str, Any]:
    """Validate release metadata against the exact expected schema."""
    if not isinstance(data, dict):
        raise ValueError("Release metadata must be a JSON object")

    keys = set(data.keys())
    if keys != TOP_LEVEL_KEYS:
        missing = sorted(TOP_LEVEL_KEYS - keys)
        extra = sorted(keys - TOP_LEVEL_KEYS)
        parts = []
        if missing:
            parts.append(f"missing keys: {', '.join(missing)}")
        if extra:
            parts.append(f"unexpected keys: {', '.join(extra)}")
        raise ValueError(f"Invalid top-level schema ({'; '.join(parts)})")

    version = data["version"]
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError("version must be a dotted numeric string such as '0.1.0'")

    pkgrel = data["pkgrel"]
    if not _is_strict_int(pkgrel) or pkgrel < 1:
        raise ValueError("pkgrel must be a positive integer")

    revision = data["revision"]
    if not isinstance(revision, str) or not HEX40_LOWER_RE.fullmatch(revision):
        raise ValueError("revision must be a 40-character lowercase hexadecimal string")

    fingerprint = data["fingerprint"]
    if not isinstance(fingerprint, str) or not HEX40_UPPER_RE.fullmatch(fingerprint):
        raise ValueError("fingerprint must be a 40-character uppercase hexadecimal string")

    raw_images = data["images"]
    if not isinstance(raw_images, list) or len(raw_images) != 2:
        raise ValueError("images must be an array of exactly 2 objects")

    by_edition: dict[str, dict[str, Any]] = {}
    for index, entry in enumerate(raw_images):
        if not isinstance(entry, dict):
            raise ValueError(f"images[{index}] must be an object")
        entry_keys = set(entry.keys())
        if entry_keys != IMAGE_KEYS:
            missing = sorted(IMAGE_KEYS - entry_keys)
            extra = sorted(entry_keys - IMAGE_KEYS)
            parts = []
            if missing:
                parts.append(f"missing: {', '.join(missing)}")
            if extra:
                parts.append(f"unexpected: {', '.join(extra)}")
            raise ValueError(f"images[{index}] invalid keys ({'; '.join(parts)})")

        edition = entry["edition"]
        if not isinstance(edition, str) or edition not in REQUIRED_EDITIONS:
            raise ValueError(f"images[{index}].edition must be 'desktop' or 'complete'")
        if edition in by_edition:
            raise ValueError(f"Duplicate edition in images: {edition}")

        expected_filename = f"nautical-{version}-{edition}-x86_64.iso"
        filename = entry["filename"]
        if not isinstance(filename, str) or filename != expected_filename:
            raise ValueError(
                f"images[{index}].filename must be '{expected_filename}'"
            )

        size_bytes = entry["bytes"]
        if not _is_strict_int(size_bytes) or not (0 < size_bytes <= MAX_ISO_BYTES):
            raise ValueError(f"images[{index}].bytes must be a positive integer")

        sha256 = entry["sha256"]
        if not isinstance(sha256, str) or not HEX64_LOWER_RE.fullmatch(sha256):
            raise ValueError(
                f"images[{index}].sha256 must be a 64-character lowercase hexadecimal string"
            )

        by_edition[edition] = {
            "edition": edition,
            "filename": filename,
            "bytes": size_bytes,
            "sha256": sha256,
        }

    if set(by_edition.keys()) != REQUIRED_EDITIONS:
        raise ValueError("images must contain exactly one 'desktop' and one 'complete' entry")

    return {
        "version": version,
        "pkgrel": pkgrel,
        "revision": revision,
        "fingerprint": fingerprint,
        "images": [by_edition["desktop"], by_edition["complete"]],
        "by_edition": by_edition,
    }


def _load_png(path: Path, title: str, caption: str) -> dict[str, Any]:
    raw = _read_regular_file(path, MAX_IMAGE_BYTES)
    if len(raw) < 24 or raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR":
        raise ValueError(f"Expected a valid PNG image: {path.name}")
    width, height = struct.unpack(">II", raw[16:24])
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid PNG dimensions in {path.name}")
    encoded = base64.b64encode(raw).decode("ascii")
    return {
        "name": path.name,
        "title": title,
        "caption": caption,
        "width": width,
        "height": height,
        "data_uri": f"data:image/png;base64,{encoded}",
    }


def load_images(images_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load the required hero screenshot and optional gallery screenshots."""
    hero_name, hero_title, hero_caption = HERO_IMAGE_SPEC
    hero_path = images_dir / hero_name
    hero = _load_png(hero_path, hero_title, hero_caption)

    gallery: list[dict[str, Any]] = []
    for filename, title, caption in GALLERY_IMAGE_SPECS:
        candidate = images_dir / filename
        if candidate.exists():
            gallery.append(_load_png(candidate, title, caption))

    return hero, gallery


def format_bytes(num_bytes: int) -> str:
    """Format byte count in binary units for clear disk-budget reading."""
    gib = 1024**3
    mib = 1024**2
    kib = 1024
    if num_bytes >= gib:
        return f"{num_bytes / gib:.2f} GiB"
    if num_bytes >= mib:
        return f"{num_bytes / mib:.1f} MiB"
    if num_bytes >= kib:
        return f"{num_bytes / kib:.1f} KiB"
    return f"{num_bytes} B"


def format_fingerprint(fingerprint: str) -> str:
    """Group a 40-character fingerprint into 4-character blocks for visual inspection."""
    groups = [fingerprint[i : i + 4] for i in range(0, 40, 4)]
    return " ".join(groups[:5]) + "  " + " ".join(groups[5:])


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _icon(name: str, size: int = 18) -> str:
    """Return a thin, hand-crafted inline SVG line icon."""
    paths = {
        "compass": (
            '<path transform="scale(.09375)" fill="currentColor" stroke="none" fill-rule="evenodd" d="M128 14L155 101L242 128L155 155L128 242L101 155L14 128L101 101ZM128 58L143 113L198 128L143 143L128 198L113 143L58 128L113 113ZM128 90L137 119L166 128L137 137L128 166L119 137L90 128L119 119Z"/>'
        ),
        "shield": (
            '<path d="M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z"/>'
            '<path d="M9.2 12.2l1.9 1.9 3.8-4.1"/>'
        ),
        "layers": (
            '<path d="M12 4l8 4-8 4-8-4 8-4z"/>'
            '<path d="M4 12l8 4 8-4"/>'
            '<path d="M4 16l8 4 8-4"/>'
        ),
        "monitor": (
            '<rect x="3" y="4" width="18" height="12" rx="1.8"/>'
            '<path d="M8.5 20h7M12 16v4"/>'
        ),
        "drive": (
            '<rect x="4" y="5" width="16" height="14" rx="2"/>'
            '<path d="M4 14h16"/>'
            '<circle cx="8" cy="16.5" r="0.8" fill="currentColor" stroke="none"/>'
        ),
        "terminal": (
            '<rect x="3" y="4" width="18" height="16" rx="2"/>'
            '<path d="M7.5 9.5l3 2.5-3 2.5M12.5 14.5h4"/>'
        ),
        "key": (
            '<circle cx="8.5" cy="12" r="3.5"/>'
            '<path d="M12 12h9M17.5 12v3M20 12v2"/>'
        ),
        "lifebuoy": (
            '<circle cx="12" cy="12" r="9"/>'
            '<circle cx="12" cy="12" r="3.8"/>'
            '<path d="M5.6 5.6l3.7 3.7M14.7 14.7l3.7 3.7M18.4 5.6l-3.7 3.7M9.3 14.7l-3.7 3.7"/>'
        ),
        "alert": (
            '<path d="M12 3.5L21 19H3L12 3.5z"/>'
            '<path d="M12 9.5v4.5"/>'
            '<circle cx="12" cy="16.4" r="0.7" fill="currentColor" stroke="none"/>'
        ),
        "sun": (
            '<circle cx="12" cy="12" r="4"/>'
            '<path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
            'M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>'
        ),
        "moon": '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z"/>',
        "copy": (
            '<rect x="9" y="9" width="10" height="10" rx="1.6"/>'
            '<path d="M15 9V6.6A1.6 1.6 0 0 0 13.4 5H6.6A1.6 1.6 0 0 0 5 6.6v6.8A1.6 1.6 0 0 0 6.6 15H9"/>'
        ),
        "expand": (
            '<path d="M15 4h5v5M9 20H4v-5M20 4l-6 6M4 20l6-6"/>'
        ),
        "arrow-right": (
            '<path d="M5 12h14M13 6l6 6-6 6"/>'
        ),
    }
    body = paths[name]
    return (
        f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="1.5" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{body}</svg>"
    )


def _copy_block(label: str, text: str, multiline: bool = False) -> str:
    escaped_text = esc(text)
    escaped_label = esc(label)
    copy_btn = (
        f'<button type="button" class="copy-btn js-only" '
        f'data-copy="{escaped_text}" aria-label="Copy {escaped_label}">'
        f'{_icon("copy", 14)}<span class="copy-label">Copy</span></button>'
    )
    if multiline:
        return (
            '<div class="code-card">'
            f'<div class="code-bar"><span>{escaped_label}</span>{copy_btn}</div>'
            f'<pre><code>{escaped_text}</code></pre>'
            "</div>"
        )
    return (
        '<div class="inline-copy">'
        f'<code class="mono-value">{escaped_text}</code>'
        f"{copy_btn}"
        "</div>"
    )


def _render_companion_strip() -> str:
    cards = []
    for href, title, subtitle, icon_name in COMPANION_PAGES:
        cards.append(
            f'<a class="companion-card" href="{esc(href)}">'
            '<div class="companion-card-head">'
            f'<span class="companion-icon">{_icon(icon_name, 16)}</span>'
            f'<span class="companion-title">{esc(title)}</span>'
            f'<span class="companion-arrow">{_icon("arrow-right", 15)}</span>'
            "</div>"
            f'<span class="companion-sub">{esc(subtitle)}</span>'
            "</a>"
        )
    return (
        '<nav class="companion-strip" aria-label="Release companion pages">'
        '<div class="companion-strip-head">'
        '<h2 class="companion-strip-title">Explore Nautical</h2>'
        '<a href="Details/Owner%20manual.html">Owner manual &#8599;</a>'
        '<a href="Details/Quick%20reference.html">Linux quick reference &#8599;</a>'
        '<a href="Details/Handbook/index.html">Search the offline handbook &#8599;</a>'
        "</div>"
        f'<div class="companion-grid">{"".join(cards)}</div>'
        "</nav>"
    )


def render_html(
    release: dict[str, Any],
    hero: dict[str, Any],
    gallery: list[dict[str, Any]],
    *,
    companions: bool = False,
) -> str:
    """Render the complete standalone offline HTML document."""
    version = release["version"]
    pkgrel = release["pkgrel"]
    revision = release["revision"]
    short_rev = revision[:12]
    fingerprint = release["fingerprint"]
    grouped_fpr = format_fingerprint(fingerprint)

    desktop = release["by_edition"]["desktop"]
    complete = release["by_edition"]["complete"]

    desktop_size = format_bytes(desktop["bytes"])
    complete_size = format_bytes(complete["bytes"])
    desktop_bytes_fmt = f"{desktop['bytes']:,} bytes"
    complete_bytes_fmt = f"{complete['bytes']:,} bytes"

    verify_py_desktop = f"python -ISB ../Nautical/tools/verify_media.py --fingerprint {fingerprint} {desktop['filename']}"
    verify_py_complete = f"python -ISB ../Nautical/tools/verify_media.py --fingerprint {fingerprint} {complete['filename']}"

    linux_gpg_block = (
        f"iso={desktop['filename']}\n"
        f"# For Complete, set iso={complete['filename']}\n"
        "gpg --show-keys --fingerprint nautical.gpg\n"
        f"# Compare the VALIDSIG fingerprint with your trusted record ({fingerprint}).\n"
        'gpgv --status-fd 1 --keyring "$PWD/nautical.gpg" --weak-digest SHA1 -- "$iso.sig" "$iso" &&\n'
        'sha256sum --check --strict -- "$iso.sha256"'
    )

    win_ps_block = (
        "# Adjust this path to your independently trusted repository checkout.\n"
        "$checker = Join-Path $HOME 'Nautical\\tools\\verify_media.py'\n"
        f"python -ISB $checker --fingerprint {fingerprint} .\\{desktop['filename']} .\\{complete['filename']}"
    )

    gallery_html = ""
    if gallery:
        items = []
        for item in gallery:
            items.append(
                '<figure class="gallery-card">'
                f'<button type="button" class="shot-trigger" '
                f'data-shot-title="{esc(item["title"])}" '
                f'data-shot-caption="{esc(item["caption"])}">'
                f'<img src="{item["data_uri"]}" alt="{esc(item["title"])}" '
                f'width="{item["width"]}" height="{item["height"]}" loading="lazy">'
                f'<span class="shot-hint js-only">{_icon("expand", 14)} Inspect</span>'
                "</button>"
                "<figcaption>"
                f'<strong>{esc(item["title"])}</strong>'
                f'<span>{esc(item["caption"])}</span>'
                "</figcaption>"
                "</figure>"
            )
        gallery_html = (
            '<div class="gallery-block">'
            '<div class="subhead-row">'
            "<h3>Captured from working VM builds</h3>"
            '<p class="muted">Select any screenshot to view native detail.</p>'
            "</div>"
            f'<div class="gallery-grid">{"".join(items)}</div>'
            "</div>"
        )

    companion_strip_html = _render_companion_strip() if companions else ""

    if companions:
        horizon_lead_html = (
            "An Arch-based x86-64 UEFI desktop for daily work, software development, and optional local AI. "
            "On this prepared Windows PC, open <strong>Launch Nautical</strong> beside the release "
            "folder or run <strong>Try Nautical.cmd</strong> inside it."
        )
        overview_step1_html = (
            "Compare the full signing fingerprint with a trusted record. On this prepared PC, "
            "a trusted copy of <code>Verify Release.cmd</code> checks the signed folder and both images."
        )
        overview_step2_html = (
            "Open <code>Try Nautical.cmd</code> in File Explorer for the quickest disposable preview using "
            "the login shown in its launch window. See <strong>Try in VM</strong> for the installer, "
            "persistent practice clone, and local GPU console."
        )
        verify_release_card_html = (
            '<div class="card" style="margin-bottom: 1rem;">'
            '<h3>Quick folder check on this Windows PC</h3>'
            '<p>'
            'Open <code>Verify Release.cmd</code> at the root of this release folder in File Explorer '
            'to check the signed folder manifest and both ISO images on your PC. '
            '<code>VM login.txt</code> is excluded from this check so private login details are never hashed or read.'
            '</p>'
            '<p class="muted">'
            'If you suspect changes, close this page and avoid opening any packaged launcher. '
            'Use a trusted copy of the repository and follow <code>tools/owner/README.md</code> '
            'to verify the entire folder with an independently obtained fingerprint. '
            'The ISO commands below cover only the two images.'
            '</p>'
            '</div>'
        )
        try_notice_html = (
            '<div class="notice notice-ok">'
            f'{_icon("shield", 19)}'
            '<div>'
            '<strong>Prepared Windows launchers (open in File Explorer only, never from this browser)</strong> '
            'For the quickest start, open <code>Try Nautical.cmd</code> in File Explorer and sign in with the '
            'account shown in its launch window. These launchers are not portable. Keep the folder on this PC, '
            'outside cloud sync folders and links. '
            'Close any open Nautical VM or GPU console before starting another.'
            '</div>'
            '</div>'
        )
        try_quick_badge = '<span class="pill pill-accent">Quickest start</span>'
        try_optional_html = (
            '<div class="subhead-row" style="margin-top: 1.25rem;">'
            '<h3>Optional persistent and local GPU choices</h3>'
            '<p class="muted">Open by filename in File Explorer only. Keep secrets out of both.</p>'
            '</div>'
            '<div class="grid-2" style="margin-bottom: 1rem;">'
            '<div class="card">'
            '<div class="subhead-row">'
            '<h3><code>Details/Workspace/Practice Nautical.cmd</code></h3>'
            '<span class="pill">Persistent clone</span>'
            '</div>'
            '<p>'
            'Asks before making a separate persistent clone of the preview desktop so guest files, settings, '
            'and installed software stay across sessions. The disk lives inside NauticalBuilder in WSL. '
            'Forcing the window closed can damage that copy.'
            '</p>'
            '<ul class="clean-list muted">'
            '<li>Check the minimum free space the launcher prints. Allow that much on both the Windows drive and WSL, plus room for your changes.</li>'
            '<li>Inherits the initial private VM account.</li>'
            '<li>Use <strong>Shut Down</strong> inside Nautical and wait for the window to close so the guest shuts down cleanly.</li>'
            '<li>Keep secrets out of this working copy, and close other previews before starting it.</li>'
            '</ul>'
            '</div>'
            '<div class="card">'
            '<div class="subhead-row">'
            '<h3><code>Details/Workspace/GPU Console.cmd</code></h3>'
            '<span class="pill">Local GPU session</span>'
            '</div>'
            '<p>'
            'Runs a local, temporary NVIDIA GPU session in a restricted Arch WSL namespace on GPU 0 '
            'with vLLM and the terminal assistant. Uses real NVIDIA VRAM with no external networking '
            'and no VM or disk controls.'
            '</p>'
            '<ul class="clean-list muted">'
            '<li>Press <kbd>L</kbd> for Light, <kbd>F</kbd> for Full, or <kbd>X</kbd> to leave. Wait a few minutes for startup.</li>'
            '<li>Try <code>/examples</code>, <code>/status</code>, and <code>/check</code>. Enter <code>/quit</code> to release the model and close the session.</li>'
            '<li>The model stays loaded until exit, while installed desktops have separate idle behavior.</li>'
            '<li>Keep secrets out of this console, and do not conflate WSL GPU checks with native bare-metal GPU testing.</li>'
            '</ul>'
            '</div>'
            '</div>'
        )
    else:
        horizon_lead_html = (
            "An Arch-based x86-64 UEFI desktop for daily work, software development, and optional local AI. "
            "Choose an image below or open <strong>Try Nautical.cmd</strong> in File Explorer to explore the desktop without installing."
        )
        overview_step1_html = (
            "Check both the GPG signature against the 40-character signing fingerprint and the SHA-256 "
            "digest before booting either ISO."
        )
        overview_step2_html = (
            "Use the release folder launchers <code>Try Nautical.cmd</code> or <code>Open Installer.cmd</code> "
            "for temporary isolated offline VMs with no host disk access."
        )
        verify_release_card_html = ""
        try_notice_html = (
            '<div class="notice notice-ok">'
            f'{_icon("shield", 19)}'
            '<div>'
            '<strong>Windows release folder launchers (run from File Explorer, never from this browser)</strong> '
            'On the prepared Windows PC, double-click one of these files. They use the local NauticalBuilder WSL environment and start '
            'temporary, isolated, offline virtual machines with <strong>no host disk access</strong>.'
            '</div>'
            '</div>'
        )
        try_quick_badge = '<span class="pill">Disposable desktop</span>'
        try_optional_html = ""

    csp = (
        "default-src 'none'; "
        "img-src data:; "
        "style-src 'unsafe-inline'; "
        "script-src 'unsafe-inline'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="color-scheme" content="light dark">
<title>Nautical {esc(version)} (r{esc(pkgrel)}) — Offline Release Companion</title>
<style>
:root {{
  --bg: #f6f8fb;
  --surface: #ffffff;
  --surface-subtle: #eef3f9;
  --ink: #0f2035;
  --ink-muted: #4b6077;
  --ink-faint: #667b92;
  --accent: #1856b8;
  --accent-soft: #e6f0fc;
  --accent-strong: #0e3b7a;
  --border: #d7e2ee;
  --border-strong: #b6c8dc;
  --code-bg: #f0f4fa;
  --warn-bg: #fff8ea;
  --warn-border: #e2c48c;
  --warn-ink: #644006;
  --ok-bg: #eaf6f0;
  --ok-border: #a9d5be;
  --ok-ink: #135334;
  --shadow: 0 1px 2px rgba(15, 32, 53, 0.05), 0 8px 24px rgba(15, 32, 53, 0.04);
  --horizon-top: #0b1e39;
  --horizon-mid: #163a68;
  --horizon-bot: #21518a;
  --radius: 12px;
  --radius-sm: 8px;
  --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: "Cascadia Mono", "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
}}

@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{
    --bg: #07101c;
    --surface: #0d1a2c;
    --surface-subtle: #12233b;
    --ink: #eaf1fa;
    --ink-muted: #98b0cb;
    --ink-faint: #758fad;
    --accent: #63b3ff;
    --accent-soft: #132c4c;
    --accent-strong: #9bd0ff;
    --border: #1b314e;
    --border-strong: #2b4a73;
    --code-bg: #091423;
    --warn-bg: #231a0d;
    --warn-border: #6a4e1e;
    --warn-ink: #f3d28f;
    --ok-bg: #0e241b;
    --ok-border: #255b44;
    --ok-ink: #9be0be;
    --shadow: 0 1px 2px rgba(0, 0, 0, 0.35), 0 12px 28px rgba(0, 0, 0, 0.25);
    --horizon-top: #050c16;
    --horizon-mid: #0b1b33;
    --horizon-bot: #122d52;
  }}
}}

:root[data-theme="twilight"] {{
  --bg: #07101c;
  --surface: #0d1a2c;
  --surface-subtle: #12233b;
  --ink: #eaf1fa;
  --ink-muted: #98b0cb;
  --ink-faint: #758fad;
  --accent: #63b3ff;
  --accent-soft: #132c4c;
  --accent-strong: #9bd0ff;
  --border: #1b314e;
  --border-strong: #2b4a73;
  --code-bg: #091423;
  --warn-bg: #231a0d;
  --warn-border: #6a4e1e;
  --warn-ink: #f3d28f;
  --ok-bg: #0e241b;
  --ok-border: #255b44;
  --ok-ink: #9be0be;
  --shadow: 0 1px 2px rgba(0, 0, 0, 0.35), 0 12px 28px rgba(0, 0, 0, 0.25);
  --horizon-top: #050c16;
  --horizon-mid: #0b1b33;
  --horizon-bot: #122d52;
}}

*, *::before, *::after {{ box-sizing: border-box; }}

html {{
  scroll-behavior: smooth;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-sans);
  line-height: 1.58;
  -webkit-text-size-adjust: 100%;
}}

body {{
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  min-height: 100vh;
}}

.skip-link {{
  position: absolute;
  left: -9999px;
  top: 0;
  background: var(--accent);
  color: #ffffff;
  padding: 0.6rem 1rem;
  z-index: 100;
}}
.skip-link:focus {{ left: 1rem; top: 0.75rem; border-radius: var(--radius-sm); }}

.js-only {{ display: none !important; }}
.js-only-block {{ display: none !important; }}
html.js-ready .js-only {{ display: inline-flex !important; }}
html.js-ready .js-only-block {{ display: block !important; }}

.icon-sun {{ display: none; }}
:root[data-theme="twilight"] .icon-sun {{ display: inline-flex; }}
:root[data-theme="twilight"] .icon-moon {{ display: none; }}

.icon {{ flex-shrink: 0; vertical-align: -0.15em; }}

/* Top masthead */
.topbar {{
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}}

.topbar-inner {{
  max-width: 1080px;
  margin: 0 auto;
  padding: 0.7rem 1.25rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1.25rem;
}}

.brand {{
  display: flex;
  align-items: center;
  gap: 0.6rem;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink);
  text-decoration: none;
}}

.brand-mark {{
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: linear-gradient(150deg, var(--horizon-top), var(--horizon-bot));
  color: #eaf3ff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}}

.brand-meta {{
  display: flex;
  align-items: baseline;
  gap: 0.45rem;
  flex-wrap: wrap;
}}

.pill {{
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.76rem;
  font-weight: 600;
  padding: 0.18rem 0.55rem;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-muted);
  white-space: nowrap;
}}

.pill-warn {{
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}}

.pill-accent {{
  background: var(--accent-soft);
  border-color: transparent;
  color: var(--accent-strong);
}}

.nav-row {{
  display: flex;
  align-items: center;
  gap: 0.25rem;
  flex-wrap: wrap;
}}

.nav-link {{
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.38rem 0.72rem;
  border-radius: var(--radius-sm);
  font-size: 0.87rem;
  font-weight: 500;
  color: var(--ink-muted);
  text-decoration: none;
  border: 1px solid transparent;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}}

.nav-link:hover, .nav-link:focus-visible {{
  color: var(--ink);
  background: var(--surface-subtle);
  outline: none;
}}

.nav-link[aria-current="page"] {{
  color: var(--accent-strong);
  background: var(--accent-soft);
  border-color: var(--border);
}}

.theme-btn {{
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.38rem 0.7rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink);
  font: inherit;
  font-size: 0.83rem;
  font-weight: 500;
  cursor: pointer;
}}

.theme-btn:hover, .theme-btn:focus-visible {{
  border-color: var(--border-strong);
  outline: none;
}}

/* Main container */
.shell {{
  max-width: 1080px;
  margin: 0 auto;
  padding: 1.5rem 1.25rem 3.5rem;
}}

.section-page {{
  padding-top: 0.5rem;
  margin-bottom: 3rem;
  scroll-margin-top: 4.75rem;
}}

html.js-ready.paged-mode .section-page {{ display: none; }}
html.js-ready.paged-mode .section-page.is-active {{ display: block; }}

/* Horizon banner */
.horizon-card {{
  position: relative;
  overflow: hidden;
  background: linear-gradient(155deg, var(--horizon-top) 0%, var(--horizon-mid) 58%, var(--horizon-bot) 100%);
  color: #f0f6ff;
  border-radius: var(--radius);
  padding: 1.75rem;
  margin-bottom: 1.5rem;
  border: 1px solid rgba(255, 255, 255, 0.12);
}}

.horizon-eyebrow {{
  font-size: 0.76rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: #a9ccf2;
  margin: 0 0 0.45rem;
}}

.horizon-card h1 {{
  margin: 0 0 0.55rem;
  font-size: clamp(1.55rem, 2.7vw, 2.15rem);
  line-height: 1.18;
  letter-spacing: -0.02em;
  font-weight: 650;
}}

.horizon-lead {{
  margin: 0 0 1.25rem;
  max-width: 68ch;
  color: #d6e6f8;
  font-size: 0.98rem;
}}

.sky-mark {{ display: none; }}
@media screen and (min-width: 840px) {{
  .horizon-lead {{ max-width: min(68ch, 62%); }}
  .sky-mark {{
    display: block;
    position: absolute;
    right: 1.3rem;
    top: 1.1rem;
    width: 34%;
    height: 10.25rem;
    pointer-events: none;
  }}
}}

.meta-strip {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 150px), 1fr));
  gap: 0.75rem;
  padding-top: 1rem;
  border-top: 1px solid rgba(255, 255, 255, 0.14);
}}

.meta-cell {{
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  min-width: 0;
}}

.meta-label {{
  font-size: 0.74rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: #9ec2ea;
}}

.meta-val {{
  font-family: var(--font-mono);
  font-size: 0.88rem;
  color: #ffffff;
  word-break: break-all;
}}

/* Typography & cards */
.section-head {{
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  flex-wrap: wrap;
  margin-bottom: 1.15rem;
  padding-bottom: 0.7rem;
  border-bottom: 1px solid var(--border);
}}

.section-title {{
  display: flex;
  align-items: center;
  gap: 0.55rem;
  margin: 0;
  font-size: 1.35rem;
  font-weight: 650;
  letter-spacing: -0.015em;
}}

.section-sub {{
  margin: 0.25rem 0 0;
  color: var(--ink-muted);
  font-size: 0.94rem;
  max-width: 72ch;
}}

h3 {{
  margin: 0 0 0.5rem;
  font-size: 1.03rem;
  font-weight: 620;
  letter-spacing: -0.01em;
}}

p {{ margin: 0 0 0.75rem; }}
p:last-child {{ margin-bottom: 0; }}
.muted {{ color: var(--ink-muted); font-size: 0.92rem; }}

.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.25rem;
  box-shadow: var(--shadow);
  min-width: 0;
  overflow-wrap: break-word;
}}

.card + .card {{ margin-top: 1rem; }}

.grid-2 {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 270px), 1fr));
  gap: 1rem;
}}

.grid-3 {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 1rem;
}}

/* Companion strip (opt-in --companions mode) */
.companion-strip {{
  margin: 0 0 1.25rem;
}}

.companion-strip-head {{
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.25rem 0.9rem;
  margin-bottom: 0.65rem;
}}

.companion-strip-head a {{
  color: var(--accent-strong);
  font-size: 0.92rem;
  font-weight: 550;
  padding: 0.4rem 0;
  text-underline-offset: 0.25rem;
  text-decoration-color: var(--border);
}}

.companion-strip-head a:hover,
.companion-strip-head a:focus-visible {{
  color: var(--accent);
  text-decoration-color: currentColor;
}}

@media (max-width: 40rem) {{
  .companion-strip-head {{ flex-direction: column; align-items: stretch; gap: 0.12rem; }}
  .companion-strip-head a {{ padding: 0.55rem 0; }}
}}

.companion-strip-title {{
  margin: 0;
  font-size: 0.96rem;
  font-weight: 650;
  letter-spacing: -0.01em;
  color: var(--ink);
}}

.companion-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, max(247px, 30%)), 1fr));
  gap: 0.75rem;
}}

.companion-card {{
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  min-width: 0;
  padding: 0.9rem 1rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  color: var(--ink);
  text-decoration: none;
  overflow-wrap: break-word;
  transition: border-color 0.14s ease, background-color 0.14s ease, transform 0.14s ease;
}}

.companion-card:hover {{
  border-color: var(--accent);
  background: var(--accent-soft);
  transform: translateY(-1px);
}}

.companion-card:focus-visible {{
  border-color: var(--accent);
  background: var(--accent-soft);
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}}

.companion-card-head {{
  display: flex;
  align-items: center;
  gap: 0.55rem;
  min-width: 0;
}}

.companion-icon {{
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: var(--accent-soft);
  color: var(--accent-strong);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}}

.companion-title {{
  font-size: 0.95rem;
  font-weight: 620;
  letter-spacing: -0.01em;
  color: var(--ink);
}}

.companion-arrow {{
  margin-left: auto;
  color: var(--accent);
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
}}

.companion-sub {{
  font-size: 0.84rem;
  line-height: 1.45;
  color: var(--ink-muted);
}}

.notice {{
  display: flex;
  gap: 0.75rem;
  align-items: flex-start;
  padding: 0.95rem 1.1rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 0.92rem;
  margin-bottom: 1rem;
}}

.notice-warn {{
  background: var(--warn-bg);
  border-color: var(--warn-border);
  color: var(--warn-ink);
}}

.notice-ok {{
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-ink);
}}

/* Hero & gallery screenshots */
.hero-figure {{
  margin: 0 0 1.25rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow);
}}

.shot-trigger {{
  display: block;
  width: 100%;
  padding: 0;
  margin: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  position: relative;
  text-align: left;
  color: inherit;
}}

.shot-trigger img {{
  display: block;
  width: 100%;
  height: auto;
}}

.shot-hint {{
  position: absolute;
  right: 0.7rem;
  bottom: 0.7rem;
  align-items: center;
  gap: 0.35rem;
  padding: 0.28rem 0.6rem;
  border-radius: 999px;
  font-size: 0.76rem;
  font-weight: 500;
  background: rgba(8, 17, 30, 0.78);
  color: #f0f6ff;
  border: 1px solid rgba(255, 255, 255, 0.18);
}}

.hero-figure figcaption {{
  padding: 0.85rem 1.1rem;
  border-top: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem 0.75rem;
  align-items: baseline;
  font-size: 0.89rem;
  color: var(--ink-muted);
}}

.hero-figure figcaption strong {{ color: var(--ink); font-weight: 600; }}

.gallery-block {{ margin-top: 1.5rem; }}

.subhead-row {{
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.4rem 1rem;
  margin-bottom: 0.75rem;
}}

.gallery-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 0.9rem;
}}

.gallery-card {{
  margin: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}}

.gallery-card figcaption {{
  padding: 0.7rem 0.8rem;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  font-size: 0.82rem;
  color: var(--ink-muted);
}}

.gallery-card figcaption strong {{
  color: var(--ink);
  font-size: 0.86rem;
  font-weight: 600;
}}

/* Tables */
.table-wrap {{
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}}

table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}}

th, td {{
  text-align: left;
  padding: 0.65rem 0.85rem;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}}

tr:last-child td {{ border-bottom: 0; }}

th {{
  background: var(--surface-subtle);
  color: var(--ink-muted);
  font-size: 0.79rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}}

/* Code and copy blocks */
code {{
  font-family: var(--font-mono);
  font-size: 0.86em;
  background: var(--code-bg);
  padding: 0.12rem 0.36rem;
  border-radius: 5px;
  border: 1px solid var(--border);
}}

.code-card {{
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--code-bg);
  overflow: hidden;
  margin-top: 0.65rem;
}}

.code-bar {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.42rem 0.75rem;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--ink-muted);
}}

.code-card pre {{
  margin: 0;
  padding: 0.8rem 0.9rem;
  overflow-x: auto;
  font-family: var(--font-mono);
  font-size: 0.83rem;
  line-height: 1.55;
}}

.code-card pre code {{
  background: transparent;
  border: 0;
  padding: 0;
  font-size: inherit;
}}

.inline-copy {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.45rem 0.65rem;
  margin-top: 0.35rem;
}}

.mono-value {{
  background: transparent;
  border: 0;
  padding: 0;
  font-size: 0.82rem;
  word-break: break-all;
}}

.copy-btn {{
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.24rem 0.55rem;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 0.76rem;
  font-weight: 500;
  cursor: pointer;
  flex-shrink: 0;
}}

.copy-btn:hover, .copy-btn:focus-visible {{
  border-color: var(--accent);
  color: var(--accent-strong);
  outline: none;
}}

/* Non-automatic edition picker */
.picker-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 0.9rem;
  margin: 0.85rem 0 1rem;
}}

.picker-group {{
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.75rem 0.85rem;
  background: var(--surface-subtle);
}}

.picker-group legend {{
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--ink-muted);
  padding: 0 0.25rem;
}}

.picker-group label {{
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  font-size: 0.88rem;
  margin-top: 0.45rem;
  cursor: pointer;
}}

.picker-result {{
  padding: 0.95rem 1.05rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--accent);
  background: var(--accent-soft);
  color: var(--ink);
}}

.edition-card.is-highlighted {{
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent), var(--shadow);
}}

/* Lists & steps */
.clean-list {{
  margin: 0.4rem 0 0;
  padding-left: 1.2rem;
}}
.clean-list li {{ margin-bottom: 0.4rem; }}
.clean-list li:last-child {{ margin-bottom: 0; }}

.step-list {{
  list-style: none;
  margin: 0;
  padding: 0;
  counter-reset: step;
}}

.step-list li {{
  counter-increment: step;
  display: grid;
  grid-template-columns: 1.9rem 1fr;
  gap: 0.75rem;
  padding: 0.7rem 0;
  border-bottom: 1px solid var(--border);
}}

.step-list li:last-child {{ border-bottom: 0; padding-bottom: 0; }}

.step-list li::before {{
  content: counter(step);
  width: 1.7rem;
  height: 1.7rem;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--surface-subtle);
  color: var(--accent-strong);
  font-size: 0.8rem;
  font-weight: 650;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 0.08rem;
}}

kbd {{
  font-family: var(--font-mono);
  font-size: 0.82rem;
  padding: 0.14rem 0.42rem;
  border-radius: 5px;
  border: 1px solid var(--border-strong);
  background: var(--surface-subtle);
  color: var(--ink);
  white-space: nowrap;
}}

/* Native dialog lightbox */
dialog.lightbox {{
  border: 1px solid var(--border-strong);
  border-radius: var(--radius);
  background: var(--surface);
  color: var(--ink);
  padding: 0;
  max-width: min(94vw, 1120px);
  max-height: 92vh;
  overflow: auto;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.45);
}}

dialog.lightbox::backdrop {{
  background: rgba(5, 12, 22, 0.78);
}}

.lightbox-bar {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.75rem 1rem;
  border-bottom: 1px solid var(--border);
}}

.lightbox-body {{
  padding: 0.9rem 1rem 1.05rem;
}}

.lightbox-body img {{
  display: block;
  width: 100%;
  height: auto;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
}}

.lightbox-caption {{
  margin-top: 0.75rem;
  font-size: 0.9rem;
  color: var(--ink-muted);
}}

/* Page footer */
.page-nav-footer {{
  margin-top: 1.5rem;
  padding-top: 1rem;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.75rem;
  font-size: 0.88rem;
}}

.doc-footer {{
  margin-top: 2.5rem;
  padding-top: 1.15rem;
  border-top: 1px solid var(--border);
  color: var(--ink-faint);
  font-size: 0.83rem;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem 1.5rem;
}}

@media print {{
  .topbar, .copy-btn, .shot-hint, .picker-wrap, .page-nav-footer, .companion-arrow {{ display: none !important; }}
  html.js-ready.paged-mode .section-page {{ display: block !important; }}
  .card, .hero-figure, .companion-card {{ box-shadow: none; break-inside: avoid; }}
}}
</style>
</head>
<body>
<a class="skip-link" href="#main-content">Skip to content</a>

<header class="topbar">
  <div class="topbar-inner">
    <a class="brand" href="#overview" data-nav="overview">
      <span class="brand-mark">{_icon("compass", 18)}</span>
      <span class="brand-meta">
        <span>Nautical {esc(version)}</span>
        <span class="pill">r{esc(pkgrel)}</span>
        <span class="pill pill-warn">Experimental · Try in a VM</span>
      </span>
    </a>

    <nav class="nav-row" aria-label="Companion sections">
      <a class="nav-link" href="#overview" data-nav="overview">Overview</a>
      <a class="nav-link" href="#choose" data-nav="choose">Choose</a>
      <a class="nav-link" href="#verify" data-nav="verify">Verify</a>
      <a class="nav-link" href="#try" data-nav="try">Try in VM</a>
      <a class="nav-link" href="#install" data-nav="install">Install</a>
      <a class="nav-link" href="#reference" data-nav="reference">Reference</a>
      <button type="button" class="theme-btn js-only" id="view-all-btn" aria-pressed="false" title="Show all sections on one scrollable page">All</button>
      <button type="button" class="theme-btn js-only" id="theme-toggle" aria-label="Switch between Daylight and Nautical Twilight">
        <span class="icon-moon">{_icon("moon", 15)}</span>
        <span class="icon-sun">{_icon("sun", 15)}</span>
        <span id="theme-label">Twilight</span>
      </button>
    </nav>
  </div>
</header>

<main id="main-content" class="shell">

  <!-- PAGE 1: OVERVIEW -->
  <section id="overview" class="section-page is-active" aria-labelledby="overview-heading">
    <div class="horizon-card">
      <svg class="sky-mark" viewBox="0 0 360 168" aria-hidden="true" focusable="false">
        <defs>
          <linearGradient id="sea-light">
            <stop stop-color="#97d7ff" stop-opacity="0"/>
            <stop offset=".6" stop-color="#dcf6ff"/>
            <stop offset="1" stop-color="#97d7ff" stop-opacity="0"/>
          </linearGradient>
          <radialGradient id="sky-glow">
            <stop stop-color="#75c7ff" stop-opacity=".46"/>
            <stop offset="1" stop-color="#75c7ff" stop-opacity="0"/>
          </radialGradient>
        </defs>
        <ellipse cx="212" cy="104" rx="143" ry="60" fill="url(#sky-glow)"/>
        <g fill="none" stroke="#aad6ff">
          <path d="M32 105Q146 70 340 105" opacity=".24"/>
          <path d="M89 111Q230 68 341 101" opacity=".2"/>
          <path d="M121 105a91 91 0 0 1 182 0" opacity=".24"/>
          <path d="M139 105a73 73 0 0 1 146 0" stroke-dasharray="1 6" opacity=".8"/>
          <circle cx="212" cy="73" r="30" opacity=".4"/>
        </g>
        <g fill="#fff">
          <circle cx="110" cy="77" r="1.5"/><circle cx="147" cy="36" r="1.2"/>
          <circle cx="86" cy="48" r=".8"/><circle cx="292" cy="54" r="1.5"/>
          <circle cx="260" cy="72" r=".85"/><circle cx="278" cy="24" r="1.1"/>
          <path d="m212 23 6 44 40 6-40 6-6 26-6-26-40-6 40-6z"/>
        </g>
        <path fill="#77c2fc" d="m212 23 6 44-6 6zm0 50 46 0-40 6zm0 0v32l-6-26zm0 0h-46l40-6z"/>
        <circle cx="212" cy="73" r="4" fill="white"/>
        <path d="M0 105h360" stroke="url(#sea-light)" stroke-width="1.8"/>
        <path d="M67 113h242m-164 7h135m-113 7h70m-34 7h57m-95 6h70m-38 7h34m-25 6h11" stroke="url(#sea-light)" opacity=".68"/>
      </svg>
      <p class="horizon-eyebrow">Private development build</p>
      <h1 id="overview-heading">Nautical {esc(version)}</h1>
      <p class="horizon-lead">
        {horizon_lead_html}
      </p>
      <div class="meta-strip">
        <div class="meta-cell">
          <span class="meta-label">Release</span>
          <span class="meta-val">{esc(version)} (pkgrel {esc(pkgrel)})</span>
        </div>
        <div class="meta-cell">
          <span class="meta-label">Git Revision</span>
          <span class="meta-val" title="{esc(revision)}">{esc(short_rev)}</span>
        </div>
        <div class="meta-cell">
          <span class="meta-label">Desktop ISO</span>
          <span class="meta-val">{esc(desktop_size)}</span>
        </div>
        <div class="meta-cell">
          <span class="meta-label">Complete ISO</span>
          <span class="meta-val">{esc(complete_size)}</span>
        </div>
      </div>
    </div>

    {companion_strip_html}

    <div class="notice notice-warn">
      {_icon("alert", 19)}
      <div>
        <strong>This guide covers the Desktop and Complete pair shown above.</strong>
        Preview 17 Desktop is a separate single-image workflow. Check the image digest before following
        these instructions. Start in a disposable x86-64 UEFI VM with Secure Boot off.
        Keep other operating system disks disconnected for a hardware trial.
      </div>
    </div>

    <figure class="hero-figure">
      <button type="button" class="shot-trigger"
              data-shot-title="{esc(hero['title'])}"
              data-shot-caption="{esc(hero['caption'])}">
        <img src="{hero['data_uri']}" alt="{esc(hero['title'])}"
             width="{hero['width']}" height="{hero['height']}">
        <span class="shot-hint js-only">{_icon("expand", 14)} View full detail</span>
      </button>
      <figcaption>
        <strong>{esc(hero['title'])}</strong>
        <span>{esc(hero['caption'])}</span>
      </figcaption>
    </figure>

    <div class="grid-3">
      <div class="card">
        <h3>{_icon("shield", 17)} 1. Verify first</h3>
        <p class="muted">
          {overview_step1_html}
        </p>
      </div>
      <div class="card">
        <h3>{_icon("monitor", 17)} 2. Try the desktop</h3>
        <p class="muted">
          {overview_step2_html}
        </p>
      </div>
      <div class="card">
        <h3>{_icon("drive", 17)} 3. Dedicated blank drive</h3>
        <p class="muted">
          If testing beyond a VM, install only on a separate, empty internal drive (35 GiB+ base,
          80 GiB+ with a bundled model). Physically disconnect existing OS disks for a hardware trial.
        </p>
      </div>
    </div>

    {gallery_html}
  </section>

  <!-- PAGE 2: CHOOSE EDITION & MODEL TIERS -->
  <section id="choose" class="section-page" aria-labelledby="choose-heading">
    <div class="section-head">
      <div>
        <h2 id="choose-heading" class="section-title">{_icon("layers", 20)} Choose Desktop vs Complete</h2>
        <p class="section-sub">
          Both images install the same offline desktop, development tools, recovery tools and searchable handbook.
          Complete adds model weights and the vLLM runtime for offline installation.
        </p>
      </div>
    </div>

    <div class="card picker-wrap js-only-block" id="edition-picker" style="margin-bottom: 1rem;">
      <h3>Interactive guide picker (non-automatic)</h3>
      <p class="muted">
        Select your constraints below to highlight the matching ISO and installer model choice.
        This guide never downloads files or launches anything automatically.
      </p>
      <div class="picker-grid">
        <fieldset class="picker-group">
          <legend>Local AI models</legend>
          <label><input type="radio" name="pick-ai" value="none" checked> No bundled model (smallest ISO)</label>
          <label><input type="radio" name="pick-ai" value="yes"> Include bundled offline model</label>
        </fieldset>
        <fieldset class="picker-group">
          <legend>Target drive capacity</legend>
          <label><input type="radio" name="pick-disk" value="35"> 35–79 GiB</label>
          <label><input type="radio" name="pick-disk" value="80" checked> 80 GiB or larger</label>
        </fieldset>
        <fieldset class="picker-group">
          <legend>Graphics / runtime path</legend>
          <label><input type="radio" name="pick-gpu" value="cpu" checked> VM or CPU-only</label>
          <label><input type="radio" name="pick-gpu" value="vram8"> NVIDIA GPU (8 GiB+ VRAM)</label>
          <label><input type="radio" name="pick-gpu" value="vram12"> NVIDIA GPU (12 GiB+ VRAM)</label>
        </fieldset>
      </div>
      <div class="picker-result" id="picker-output" aria-live="polite"
           data-desktop-file="{esc(desktop['filename'])}"
           data-desktop-size="{esc(desktop_size)}"
           data-complete-file="{esc(complete['filename'])}"
           data-complete-size="{esc(complete_size)}">
        <strong>Suggested match — Desktop ISO + No model</strong> — use <code>{esc(desktop['filename'])}</code>
        ({esc(desktop_size)}). Requires at least 35 GiB on the target drive.
      </div>
    </div>

    <div class="grid-2" style="margin-bottom: 1rem;">
      <article class="card edition-card" id="card-desktop">
        <div class="subhead-row">
          <h3>Desktop Edition</h3>
          <span class="pill pill-accent">{esc(desktop_size)}</span>
        </div>
        <p class="muted"><code>{esc(desktop['filename'])}</code> ({esc(desktop_bytes_fmt)})</p>
        <ul class="clean-list">
          <li><strong>Installer model choice</strong> — No bundled model.</li>
          <li><strong>Minimum target disk</strong> — 35 GiB.</li>
          <li><strong>Included</strong> — Live UEFI session, installed desktop (Hyprland and Openbox), local pacman repository, assistant UI, offline Whisper English speech recognition, dev tools, recovery tools and rescue console.</li>
          <li><strong>Later expansion</strong> — Add a signed model add-on or import a compatible local GGUF later.</li>
        </ul>
      </article>

      <article class="card edition-card" id="card-complete">
        <div class="subhead-row">
          <h3>Complete Edition</h3>
          <span class="pill pill-accent">{esc(complete_size)}</span>
        </div>
        <p class="muted"><code>{esc(complete['filename'])}</code> ({esc(complete_bytes_fmt)})</p>
        <ul class="clean-list">
          <li><strong>Installer model choices</strong> — No model, Light, or Full depending on disk size.</li>
          <li><strong>Minimum target disk</strong> — 35 GiB without a model, or 80 GiB with Light or Full.</li>
          <li><strong>Included</strong> — Everything in Desktop plus signed Light and Full model payloads, optional GGUF CPU weights, and the local vLLM runtime SquashFS.</li>
          <li><strong>Safe default</strong> — Selecting No model remains valid even when booting Complete.</li>
        </ul>
      </article>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Installer Model Choice</th>
            <th>Available On</th>
            <th>Minimum Disk</th>
            <th>Model &amp; Target Budget</th>
            <th>Notes</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>No model</strong></td>
            <td>Desktop &amp; Complete</td>
            <td>35 GiB</td>
            <td>None installed</td>
            <td>Leaves model weights and the optional vLLM runtime off disk. Desktop, Host, Workbench, manuals and diagnostics work offline.</td>
          </tr>
          <tr>
            <td><strong>Light</strong></td>
            <td>Complete</td>
            <td>80 GiB</td>
            <td>Tuned Qwen2.5 3B · 8 GiB total VRAM target</td>
            <td>NVIDIA serving uses vLLM. Optional GGUF path runs on CPU in a VM (<code>--cpu</code>, budget 8–12 GiB VM RAM).</td>
          </tr>
          <tr>
            <td><strong>Full</strong></td>
            <td>Complete</td>
            <td>80 GiB</td>
            <td>Qwen2.5 7B · 12 GiB total VRAM target</td>
            <td>VRAM target covers the whole graphical session. Identifies upstream Qwen 7B Instruct fallback when metadata declares <code>fine_tuned: false</code>.</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="muted" style="margin-top: 0.7rem;">
      Selecting a model during installation only places verified files on disk and records <code>/etc/nautical/model-profile</code>.
      No model server starts during installation or login.
    </p>
  </section>

  <!-- PAGE 3: VERIFY MEDIA -->
  <section id="verify" class="section-page" aria-labelledby="verify-heading">
    <div class="section-head">
      <div>
        <h2 id="verify-heading" class="section-title">{_icon("shield", 20)} Verify Signed Release Media</h2>
        <p class="section-sub">
          Verify both the detached GPG signature against the full trusted fingerprint and the SHA-256 digest before booting.
          A matching checksum alone identifies a file and says nothing about who built it. Stop if any value differs.
        </p>
      </div>
    </div>

    {verify_release_card_html}

    <div class="card" style="margin-bottom: 1rem;">
      <h3>Trusted Signing Fingerprint (40 uppercase hex)</h3>
      <p class="muted">Compare every character against your builder record or a separate trusted channel.</p>
      <p style="font-family: var(--font-mono); font-size: 0.96rem; letter-spacing: 0.03em; margin: 0.4rem 0 0.5rem;">
        {esc(grouped_fpr)}
      </p>
      {_copy_block("signing fingerprint", fingerprint)}
      <p class="muted" style="margin-top: 0.65rem;">
        Release revision <code>{esc(revision)}</code> · Version <code>{esc(version)}</code> · Package release <code>{esc(pkgrel)}</code>
      </p>
    </div>

    <div class="grid-2" style="margin-bottom: 1rem;">
      <div class="card">
        <h3>Desktop ISO Digest</h3>
        <p class="muted">Size <strong>{esc(desktop_size)}</strong> ({esc(desktop_bytes_fmt)})</p>
        <p class="muted" style="margin-bottom: 0.2rem;">Filename</p>
        {_copy_block("Desktop ISO filename", desktop["filename"])}
        <p class="muted" style="margin: 0.65rem 0 0.2rem;">SHA-256</p>
        {_copy_block("Desktop SHA-256", desktop["sha256"])}
      </div>

      <div class="card">
        <h3>Complete ISO Digest</h3>
        <p class="muted">Size <strong>{esc(complete_size)}</strong> ({esc(complete_bytes_fmt)})</p>
        <p class="muted" style="margin-bottom: 0.2rem;">Filename</p>
        {_copy_block("Complete ISO filename", complete["filename"])}
        <p class="muted" style="margin: 0.65rem 0 0.2rem;">SHA-256</p>
        {_copy_block("Complete SHA-256", complete["sha256"])}
      </div>
    </div>

    <div class="card">
      <h3>Verify with local <code>verify_media.py</code></h3>
      <p class="muted">
        Run from the ISO folder. Replace <code>../Nautical/tools</code> with your independently trusted checkout’s tools directory.
        Use Windows or Linux with Python 3.11 or later and <code>gpgv</code> (GnuPG or Git for Windows bundled <code>gpgv.exe</code>).
        Performs a single disk read with no key import and no network access. Expects the ISO alongside its
        <code>.sig</code>, <code>.sha256</code>, and binary keyring <code>nautical.gpg</code> (or pass <code>--keyring</code>).
      </p>
      {_copy_block("verify_media.py — Desktop", verify_py_desktop, multiline=True)}
      {_copy_block("verify_media.py — Complete", verify_py_complete, multiline=True)}
    </div>

    <div class="grid-2" style="margin-top: 1rem;">
      <div class="card">
        <h3>Manual check on Linux</h3>
        <p class="muted">Run from the release folder containing the ISO, <code>.sig</code>, <code>.sha256</code>, and <code>nautical.gpg</code>. Check the actual <code>VALIDSIG</code> fingerprint against your own trusted record. Stop on a mismatch or any error.</p>
        {_copy_block("Linux gpgv and sha256sum", linux_gpg_block, multiline=True)}
      </div>

      <div class="card">
        <h3>Verify both images in PowerShell</h3>
        <p class="muted">From the release folder, use a trusted copy of <code>verify_media.py</code> to check the signature and SHA-256 of each image. Compare the full fingerprint with your independent builder record first.</p>
        {_copy_block("Windows PowerShell verification", win_ps_block, multiline=True)}
      </div>
    </div>
  </section>

  <!-- PAGE 4: TRY IN VM -->
  <section id="try" class="section-page" aria-labelledby="try-heading">
    <div class="section-head">
      <div>
        <h2 id="try-heading" class="section-title">{_icon("monitor", 20)} {"Virtual desktops and local GPU" if companions else "Temporary VM trials"}</h2>
        <p class="section-sub">
          Try Nautical and Open Installer use temporary offline virtual machines.
          Their virtual disks reset when you shut down or reboot.
        </p>
      </div>
    </div>

    {try_notice_html}

    <div class="grid-2" style="margin-bottom: 1rem;">
      <div class="card">
        <div class="subhead-row">
          <h3><code>Try Nautical.cmd</code></h3>
          {try_quick_badge}
        </div>
        <p>
          Starts a disposable copy of the installed desktop with Light available on CPU. Use the test account shown in the launch window or in <code>VM login.txt</code>.
        </p>
        <ul class="clean-list muted">
          <li>No host disk access, no network interface, and no shared clipboard.</li>
          <li>This prepared guest opens with Hyprland selected. Use F1 at login to choose another session.</li>
          <li>Guest disk and firmware changes disappear when the VM closes.</li>
        </ul>
      </div>

      <div class="card">
        <div class="subhead-row">
          <h3><code>Open Installer.cmd</code></h3>
          <span class="pill">Disposable installer</span>
        </div>
        <p>
          Boots the Complete ISO with one temporary 128 GiB virtual disk. Closing the window or rebooting discards this trial installation.
        </p>
        <ul class="clean-list muted">
          <li>No host disk access, no network interface, and no host firmware changes.</li>
          <li>Exercises the real disk guard, optional LUKS2 encryption, and GRUB setup on a disposable virtual disk.</li>
          <li>Intended for safe end-to-end verification before considering dedicated hardware.</li>
        </ul>
      </div>
    </div>

    {try_optional_html}

    <div class="card" style="margin-bottom: 1rem;">
      <h3>What to expect inside a VM</h3>
      <ul class="clean-list">
        <li>Press <strong>F1</strong> at login to cycle between <strong>Hyprland</strong> and the <strong>Openbox</strong> fallback. Preview 14 may select Openbox first in a VM. Preview 17 starts with Hyprland selected.</li>
        <li><strong>Super key on Windows hosts</strong> — If Windows intercepts a <code>Super</code> shortcut while the VM window is focused, use the top panel or desktop menu instead.</li>
        <li><strong>Offline by design</strong> — The VM omits network interfaces, GPU passthrough, and shared clipboard.</li>
        <li><strong>Bundled CPU model testing</strong> — With Light installed from Complete, allow 8–12 GiB of guest RAM and use <code>nautical-model start light --cpu</code>.</li>
      </ul>
    </div>

    <div class="card">
      <h3>Linux KVM / QEMU workflow</h3>
      <p class="muted">
        On Arch Linux, use a regular account with KVM access, GTK QEMU and OVMF. The helper expects
        <code>OVMF_CODE.4m.fd</code> and <code>OVMF_VARS.4m.fd</code> under <code>/usr/share/edk2/x64/</code>.
        Start in a trusted source checkout or extracted source tree, replace the media path below
        and keep the printed directory for the new sparse 128 GiB guest disk.
      </p>
      {_copy_block(
          "Linux KVM trial commands",
          'media="/absolute/path/to/verified/release"\n'
          'trial=$(mktemp -d "$HOME/nautical-trial.XXXXXXXX")/guest &&\n'
          'echo "$trial" &&\n'
          'python qa/guest.py "$trial" init &&\n'
          f'python qa/guest.py "$trial" boot --iso "$media/{desktop["filename"]}" --graphics virtio --window --ram 6144\n'
          '# After a successful install, boot again in this shell without the ISO.\n'
          'python qa/guest.py "$trial" boot --graphics virtio --window --ram 8192',
          multiline=True,
      )}
    </div>
  </section>

  <!-- PAGE 5: INSTALL SAFELY -->
  <section id="install" class="section-page" aria-labelledby="install-heading">
    <div class="section-head">
      <div>
        <h2 id="install-heading" class="section-title">{_icon("drive", 20)} Install Safely on a Dedicated Blank Drive</h2>
        <p class="section-sub">
          Complete a VM trial first. For any physical hardware test, install only onto a dedicated, completely empty
          internal drive and keep existing OS disks disconnected.
        </p>
      </div>
    </div>

    <div class="notice notice-warn">
      {_icon("alert", 19)}
      <div>
        <strong>Strict disk and firmware boundaries</strong> —
        <strong>Erase disk</strong> replaces all contents on the chosen drive. Cancel immediately if any disk name or size
        looks unfamiliar. Shared drives, dual-booting on a Windows disk, partition resizing, removable/USB targets,
        manual partitioning, LVM, BIOS boot, and Secure Boot are excluded. Keep verified backups and any BitLocker
        recovery key accessible before physical testing.
      </div>
    </div>

    <div class="card" style="margin-bottom: 1rem;">
      <h3>Installation steps</h3>
      <ol class="step-list">
        <li>
          <div>
            <strong>Boot verified media in 64-bit UEFI mode (Secure Boot off).</strong>
            Choose the regular boot entry. Basic graphics is available if the live display is unusable.
            Keep the installation medium attached until setup finishes.
          </div>
        </li>
        <li>
          <div>
            <strong>Launch the installer.</strong>
            Select <strong>Install Nautical</strong> from the live welcome window (or run <code>nautical-install</code>).
            Check the target serial, disk ID, size and partition layout. Preview 14 requires an empty disk.
            Preview 17 also lists eligible unmounted drives with existing partitions.
          </div>
        </li>
        <li>
          <div>
            <strong>Choose locale, keyboard, and model tier.</strong>
            To keep English dates and numbers in another time zone, use the lower <strong>Change</strong> button on Location.
            Select <strong>No model</strong> for the offline desktop. Complete also offers bundled <strong>Light</strong>
            or <strong>Full</strong> on disks of at least 80 GiB. In Preview 17 Desktop, Light and Full save a download
            suggestion only. All three Preview 17 choices require at least 35 GiB.
          </div>
        </li>
        <li>
          <div>
            <strong>Confirm the dedicated empty drive and optional LUKS2.</strong>
            Verify the exact disk name and size before selecting <strong>Erase disk</strong>. Optional LUKS2 encrypts
            system, home, and application data. Keep a separate copy of the passphrase.
          </div>
        </li>
        <li>
          <div>
            <strong>Create your user and review the summary.</strong>
            This account has <code>sudo</code> access with its own password. Root login and automatic login are disabled.
            Before partitioning, the installer verifies the selected signed payloads.
            If installation fails after confirmation, the disk may be partially written. Stop and inspect the target before retrying.
          </div>
        </li>
        <li>
          <div>
            <strong>Power off, detach media, and boot via firmware menu.</strong>
            GRUB installs with <code>--no-nvram</code>. The disk fallback is <code>EFI/BOOT/BOOTX64.EFI</code>.
            Preview 17 separately tries to append Nautical after existing UEFI boot entries.
            Select the new disk from your firmware boot menu.
          </div>
        </li>
      </ol>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Partition</th>
            <th>Filesystem &amp; Size</th>
            <th>Mount / Role</th>
            <th>Encryption</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>1</strong></td>
            <td>FAT32 · 512 MiB</td>
            <td><code>/boot/efi</code> — new EFI System Partition</td>
            <td>Unencrypted (required by UEFI)</td>
          </tr>
          <tr>
            <td><strong>2</strong></td>
            <td>ext4 · 2 GiB</td>
            <td><code>/boot</code> — kernels, initramfs, GRUB</td>
            <td>Unencrypted (no unlock keys stored here)</td>
          </tr>
          <tr>
            <td><strong>3</strong></td>
            <td>Btrfs · remaining space</td>
            <td>Root, <code>/home</code>, logs, cache and model storage</td>
            <td>Optional LUKS2 (<code>sd-encrypt</code> in initramfs)</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <!-- PAGE 6: REFERENCE (SHORTCUTS, MODELS, RECOVERY, CAVEATS) -->
  <section id="reference" class="section-page" aria-labelledby="reference-heading">
    <div class="section-head">
      <div>
        <h2 id="reference-heading" class="section-title">{_icon("terminal", 20)} Shortcuts, Models, Recovery &amp; Limits</h2>
        <p class="section-sub">
          Compact day-one reference for the installed desktop. Open <strong>Nautical Handbook</strong> or run
          <code>nautical-handbook</code> anytime offline for full documentation.
        </p>
      </div>
    </div>

    <div class="grid-2" style="margin-bottom: 1rem;">
      <div class="card">
        <h3>{_icon("key", 17)} Compact Shortcuts (Hyprland)</h3>
        <p class="muted" style="margin-bottom: 0.65rem;">
          Openbox uses different bindings. Press <kbd>Super + /</kbd> or open Nautical Settings for the active session's list.
        </p>
        <div class="table-wrap">
          <table>
            <tbody>
              <tr><td>Application launcher</td><td><kbd>Super + Space</kbd></td></tr>
              <tr><td>Terminal</td><td><kbd>Super + Enter</kbd></td></tr>
              <tr><td>Full assistant / sidebar</td><td><kbd>Super + A</kbd> / <kbd>Super + S</kbd></td></tr>
              <tr><td>Floating chat</td><td><kbd>Super + Shift + Space</kbd></td></tr>
              <tr><td>Quick diagnostics</td><td><kbd>Super + Shift + D</kbd></td></tr>
              <tr><td>Desktop settings</td><td><kbd>Super + ,</kbd></td></tr>
              <tr><td>Toggle Light / Twilight</td><td><kbd>Super + T</kbd></td></tr>
              <tr><td>Lock session</td><td><kbd>Super + L</kbd></td></tr>
              <tr><td>Shortcut reference</td><td><kbd>Super + /</kbd></td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <h3>{_icon("terminal", 17)} Offline Commands (No Model Needed)</h3>
        <p class="muted">
          Core diagnostics, documentation search, host inspection, and recovery status run deterministically without any model.
        </p>
        {_copy_block(
            "Useful first-login commands",
            "nautical diagnose --quick\n"
            "nautical-handbook\n"
            "nautical docs search --tool pacman -- integrity\n"
            "nautical-host --text\n"
            "nautical-recovery status",
            multiline=True,
        )}
      </div>
    </div>

    <div class="grid-2" style="margin-bottom: 1rem;">
      <div class="card">
        <h3>Model Activation &amp; Caveats</h3>
        <p class="muted">
          Models remain stopped after installation and login. Check installed tiers with <code>nautical-model list</code>
          before starting one.
        </p>
        {_copy_block(
            "Start bundled Light from Complete in the VM",
            "nautical-model start light --cpu\n"
            "nautical-model status",
            multiline=True,
        )}
        <p>Repeat <code>nautical-model status</code> until you see <code>state: running</code> and <code>health: ready</code>. Loading can take a minute or more.</p>
        {_copy_block(
            "After the model is ready",
            "nautical-model check\n"
            'nautical ask -- "What is a Linux process group? Give a short example."',
            multiline=True,
        )}
        {_copy_block("Release memory when finished", "nautical-model stop")}
        <ul class="clean-list muted" style="margin-top: 0.7rem;">
          <li><strong>Bundled models on a supported NVIDIA GPU</strong> — use <code>nautical-model start light</code> or <code>nautical-model start full</code>.</li>
          <li><strong>Preview 17 Desktop</strong> — On a connected installation, choose Download in Welcome or Models. After downloading Light, use <code>nautical-model start custom --name nautical-light-3b</code>. The offline VM cannot download weights.</li>
          <li>Browse the offline reference with <code>nautical guide</code>. Find a manual by purpose with <code>nautical docs discover -- compress</code>.</li>
          <li><strong>Safety boundary</strong> — services stay on loopback. A model response cannot authorize a package transaction or service restart.</li>
        </ul>
      </div>

      <div class="card">
        <h3>{_icon("lifebuoy", 17)} Recovery &amp; Backup Scope</h3>
        <ul class="clean-list">
          <li><strong>GRUB boot entries</strong> — current <em>Nautical Linux</em>, <em>Nautical Linux LTS</em>, and <em>Nautical Linux LTS - Text recovery</em> (basic graphics, regular console login).</li>
          <li><strong>ISO rescue console</strong> — if neither kernel boots, boot the verified ISO to access the local rescue console and prepare a one-boot recovery clone of a compatible root snapshot.</li>
          <li><strong>Snapshot limits</strong> — Snapper creates an initial root snapshot (including the pacman database), but a root snapshot does <strong>not</strong> include <code>/home</code>, <code>/boot</code>, <code>/boot/efi</code>, or the model store.</li>
          <li><strong>Backups</strong> — always keep independent backups of important user files, encryption passphrases, and keys.</li>
        </ul>
      </div>
    </div>

    <div class="card">
      <h3>Experimental Status &amp; Known Limits</h3>
      <ul class="clean-list">
        <li><strong>Verification scope</strong> — Compare the exact digest and revision with the test record for your build. A VM trial cannot establish physical hardware compatibility.</li>
        <li><strong>Pending hardware checks</strong> — Native NVIDIA graphics, suspend/resume, multiple monitors, and physical Windows coexistence remain separate hardware checks.</li>
        <li><strong>Disk selection</strong> — Erase disk destroys all partitions on the selected drive. Always check its identity. Existing Windows, Arch or data partitions can appear on an eligible Preview 17 installation target.</li>
        <li><strong>Independence</strong> — Nautical is independent of the Arch Linux project. Review third-party licenses and data provenance before redistributing any build.</li>
      </ul>
    </div>
  </section>

  <nav class="page-nav-footer js-only" id="page-pager" aria-label="Section pagination">
    <a class="nav-link" id="pager-prev" href="#overview">Previous</a>
    <span class="muted" id="pager-status">Section 1 of 6</span>
    <a class="nav-link" id="pager-next" href="#choose">Next</a>
  </nav>

  <footer class="doc-footer">
    <span>Nautical {esc(version)} (pkgrel {esc(pkgrel)}) · Revision {esc(short_rev)}</span>
    <span>Standalone offline companion · No network requests · No telemetry · No host actions</span>
  </footer>
</main>

<dialog class="lightbox" id="shot-dialog" aria-labelledby="lightbox-title">
  <div class="lightbox-bar">
    <strong id="lightbox-title">Screenshot detail</strong>
    <button type="button" class="theme-btn" id="lightbox-close">Close</button>
  </div>
  <div class="lightbox-body">
    <img id="lightbox-img" src="" alt="">
    <p class="lightbox-caption" id="lightbox-caption"></p>
  </div>
</dialog>

<script>
(function () {{
  "use strict";
  var root = document.documentElement;
  root.classList.add("js-ready", "paged-mode");

  var sections = ["overview", "choose", "verify", "try", "install", "reference"];
  var labels = {{
    overview: "Overview",
    choose: "Choose",
    verify: "Verify",
    try: "Try in VM",
    install: "Install",
    reference: "Reference"
  }};
  var viewAll = false;
  var activeId = "overview";

  var navLinks = Array.prototype.slice.call(document.querySelectorAll("a[data-nav]"));
  var viewAllBtn = document.getElementById("view-all-btn");
  var pager = document.getElementById("page-pager");
  var pagerPrev = document.getElementById("pager-prev");
  var pagerNext = document.getElementById("pager-next");
  var pagerStatus = document.getElementById("pager-status");

  function setPage(id, pushHash) {{
    if (sections.indexOf(id) === -1) {{
      id = "overview";
    }}
    activeId = id;
    sections.forEach(function (secId) {{
      var el = document.getElementById(secId);
      if (el) {{
        el.classList.toggle("is-active", secId === activeId);
      }}
    }});
    navLinks.forEach(function (link) {{
      var match = !viewAll && link.getAttribute("data-nav") === activeId;
      if (match) {{
        link.setAttribute("aria-current", "page");
      }} else {{
        link.removeAttribute("aria-current");
      }}
    }});
    var idx = sections.indexOf(activeId);
    if (pager && pagerPrev && pagerNext && pagerStatus) {{
      pager.style.display = viewAll ? "none" : "flex";
      pagerStatus.textContent = "Page " + (idx + 1) + " of " + sections.length + " — " + labels[activeId];
      if (idx > 0) {{
        var prevId = sections[idx - 1];
        pagerPrev.href = "#" + prevId;
        pagerPrev.setAttribute("data-nav", prevId);
        pagerPrev.textContent = "Previous · " + labels[prevId];
        pagerPrev.style.visibility = "visible";
      }} else {{
        pagerPrev.style.visibility = "hidden";
      }}
      if (idx < sections.length - 1) {{
        var nextId = sections[idx + 1];
        pagerNext.href = "#" + nextId;
        pagerNext.setAttribute("data-nav", nextId);
        pagerNext.textContent = "Next · " + labels[nextId];
        pagerNext.style.visibility = "visible";
      }} else {{
        pagerNext.style.visibility = "hidden";
      }}
    }}
    if (pushHash && window.location.hash !== "#" + activeId) {{
      try {{
        history.replaceState(null, "", "#" + activeId);
      }} catch (_err) {{
        window.location.hash = activeId;
      }}
    }}
  }}

  function setViewAll(nextAll) {{
    viewAll = nextAll;
    root.classList.toggle("paged-mode", !viewAll);
    if (viewAllBtn) {{
      viewAllBtn.setAttribute("aria-pressed", viewAll ? "true" : "false");
      viewAllBtn.textContent = viewAll ? "Paged" : "All";
    }}
    setPage(activeId, false);
  }}

  document.addEventListener("click", function (ev) {{
    var link = ev.target.closest("a[data-nav]");
    if (link) {{
      var target = link.getAttribute("data-nav");
      if (sections.indexOf(target) !== -1) {{
        if (!viewAll) {{
          ev.preventDefault();
          setPage(target, true);
          window.scrollTo(0, 0);
        }} else {{
          activeId = target;
        }}
      }}
    }}
  }});

  if (viewAllBtn) {{
    viewAllBtn.addEventListener("click", function () {{
      setViewAll(!viewAll);
    }});
  }}

  window.addEventListener("hashchange", function () {{
    var h = window.location.hash.replace(/^#/, "");
    if (sections.indexOf(h) !== -1 && !viewAll) {{
      setPage(h, false);
    }}
  }});

  var initialHash = window.location.hash.replace(/^#/, "");
  setPage(sections.indexOf(initialHash) !== -1 ? initialHash : "overview", false);

  /* Ephemeral Light / Twilight theme toggle (no storage or tracking) */
  var themeBtn = document.getElementById("theme-toggle");
  var themeLabel = document.getElementById("theme-label");
  var prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  var currentTheme = prefersDark ? "twilight" : "light";

  function applyTheme(mode) {{
    currentTheme = mode;
    root.setAttribute("data-theme", mode);
    if (themeLabel) {{
      themeLabel.textContent = mode === "twilight" ? "Daylight" : "Twilight";
    }}
  }}
  applyTheme(currentTheme);

  if (themeBtn) {{
    themeBtn.addEventListener("click", function () {{
      applyTheme(currentTheme === "twilight" ? "light" : "twilight");
    }});
  }}

  /* Non-automatic edition & model picker */
  var picker = document.getElementById("edition-picker");
  var pickerOut = document.getElementById("picker-output");
  var cardDesktop = document.getElementById("card-desktop");
  var cardComplete = document.getElementById("card-complete");

  function updatePicker() {{
    if (!picker || !pickerOut) return;
    var ai = (picker.querySelector('input[name="pick-ai"]:checked') || {{}}).value || "none";
    var disk = (picker.querySelector('input[name="pick-disk"]:checked') || {{}}).value || "80";
    var gpu = (picker.querySelector('input[name="pick-gpu"]:checked') || {{}}).value || "cpu";

    var desktopFile = pickerOut.getAttribute("data-desktop-file");
    var desktopSize = pickerOut.getAttribute("data-desktop-size");
    var completeFile = pickerOut.getAttribute("data-complete-file");
    var completeSize = pickerOut.getAttribute("data-complete-size");

    var useComplete = ai === "yes" && disk === "80";
    var title, detail;
    if (ai === "none") {{
      title = "Suggested match — Desktop ISO + No model";
      detail = "Use " + desktopFile + " (" + desktopSize + "). Minimum target disk is 35 GiB. You can import a compatible GGUF or signed add-on later.";
    }} else if (disk !== "80") {{
      title = "Suggested match — Desktop ISO + No model (disk under 80 GiB)";
      detail = "Bundled Light and Full models require at least 80 GiB on the target drive. Use " + desktopFile + " (" + desktopSize + ") or provide an 80 GiB+ drive for Complete.";
    }} else if (gpu === "vram12") {{
      title = "Suggested match — Complete ISO + Full (or Light)";
      detail = "Use " + completeFile + " (" + completeSize + ") and select Full (Qwen2.5 7B, 12 GiB VRAM target) or Light during installation. Requires an 80 GiB+ disk.";
    }} else if (gpu === "vram8") {{
      title = "Suggested match — Complete ISO + Light";
      detail = "Use " + completeFile + " (" + completeSize + ") and select Light (Qwen2.5 3B, 8 GiB VRAM target) during installation. Requires an 80 GiB+ disk.";
    }} else {{
      title = "Suggested match — Complete ISO + Light (CPU path)";
      detail = "Use " + completeFile + " (" + completeSize + ") and select Light. In a VM or without CUDA, start it manually after login with nautical-model start light --cpu (allow 8–12 GiB RAM).";
    }}

    pickerOut.textContent = "";
    var strong = document.createElement("strong");
    strong.textContent = title;
    pickerOut.appendChild(strong);
    pickerOut.appendChild(document.createTextNode(" — " + detail));

    if (cardDesktop) cardDesktop.classList.toggle("is-highlighted", !useComplete);
    if (cardComplete) cardComplete.classList.toggle("is-highlighted", useComplete);
  }}

  if (picker) {{
    picker.addEventListener("change", updatePicker);
    updatePicker();
  }}

  /* Clipboard copy buttons */
  function copyText(text, btn) {{
    var labelEl = btn.querySelector(".copy-label");
    function showDone() {{
      if (!labelEl) return;
      labelEl.textContent = "Copied";
      window.setTimeout(function () {{ labelEl.textContent = "Copy"; }}, 1600);
    }}
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(text).then(showDone, function () {{ fallbackCopy(text, showDone); }});
    }} else {{
      fallbackCopy(text, showDone);
    }}
  }}

  function fallbackCopy(text, onDone) {{
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {{
      if (document.execCommand("copy")) onDone();
    }} finally {{
      document.body.removeChild(ta);
    }}
  }}

  document.addEventListener("click", function (ev) {{
    var btn = ev.target.closest(".copy-btn");
    if (btn) {{
      var value = btn.getAttribute("data-copy");
      if (value !== null) copyText(value, btn);
    }}
  }});

  /* Native dialog screenshot detail viewer */
  var dialog = document.getElementById("shot-dialog");
  var dialogImg = document.getElementById("lightbox-img");
  var dialogTitle = document.getElementById("lightbox-title");
  var dialogCaption = document.getElementById("lightbox-caption");
  var dialogClose = document.getElementById("lightbox-close");

  document.addEventListener("click", function (ev) {{
    var trigger = ev.target.closest(".shot-trigger");
    if (trigger && dialog && typeof dialog.showModal === "function") {{
      var img = trigger.querySelector("img");
      if (!img) return;
      dialogImg.src = img.src;
      dialogImg.alt = img.alt;
      dialogTitle.textContent = trigger.getAttribute("data-shot-title") || img.alt;
      dialogCaption.textContent = trigger.getAttribute("data-shot-caption") || "";
      dialog.showModal();
    }}
  }});

  if (dialogClose && dialog) {{
    dialogClose.addEventListener("click", function () {{ dialog.close(); }});
    dialog.addEventListener("click", function (ev) {{
      if (ev.target === dialog) dialog.close();
    }});
  }}
}})();
</script>
</body>
</html>
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render a standalone offline Nautical release companion HTML file."
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Path to validated release metadata JSON (e.g. verified.json)",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Destination HTML path (e.g. 'Start Here.html')",
    )
    parser.add_argument(
        "--images-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "images",
        help="Directory containing real desktop PNG screenshots (default: ../images)",
    )
    parser.add_argument(
        "--companions",
        action="store_true",
        help="Include the offline handbook, owner manual, Linux quick reference, six companion pages and prepared Windows host launch choices.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        raw_json = _read_regular_file(args.input, MAX_JSON_BYTES).decode("utf-8")
        payload = json.loads(raw_json)
        release = validate_release(payload)
        hero, gallery = load_images(args.images_dir)
        rendered = render_html(release, hero, gallery, companions=args.companions)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8", newline="\n")
    except (ValueError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
