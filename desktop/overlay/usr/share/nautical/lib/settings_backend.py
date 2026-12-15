"""Pure-Python backend for Nautical OS Control Center (nautical-settings).

No root privileges required. Operates strictly on user-owned XDG paths
without overwriting unrelated user configuration files.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SHORTCUTS_PATH = Path("/usr/share/nautical/shortcuts.toml")
DEFAULT_THEMES_DIR = Path("/usr/share/nautical/themes")


def xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".config"


@dataclass(frozen=True)
class VisualSettings:
    animations: bool = True
    transparency: bool = True
    reduced_motion: bool = False


@dataclass(frozen=True)
class ClipboardSettings:
    enabled: bool = False
    mode: str = "session"  # "session" ($XDG_RUNTIME_DIR 0700) or "persistent" ($XDG_STATE_HOME 0700)
    record_images: bool = False


@dataclass(frozen=True)
class ToolAction:
    key: str
    title: str
    subtitle: str
    command: tuple[str, ...]
    available: bool
    category: str


def desktop_settings_path(config_dir: Path | None = None) -> Path:
    base = config_dir if config_dir is not None else xdg_config_home()
    return base / "nautical" / "desktop-settings.toml"


def load_visual_settings(config_dir: Path | None = None) -> VisualSettings:
    path = desktop_settings_path(config_dir)
    if not path.is_file():
        return VisualSettings()
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return VisualSettings()
    visual = data.get("visual", {})
    if not isinstance(visual, dict):
        return VisualSettings()
    return VisualSettings(
        animations=bool(visual.get("animations", True)),
        transparency=bool(visual.get("transparency", True)),
        reduced_motion=bool(visual.get("reduced_motion", False)),
    )


def save_visual_settings(settings: VisualSettings, config_dir: Path | None = None) -> Path:
    """Persist visual toggles into ~/.config/nautical/desktop-settings.toml.

    Preserves any unrelated sections or user comments in the file.
    """
    path = desktop_settings_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    bool_str = lambda v: "true" if v else "false"
    desired = {
        "animations": bool_str(settings.animations),
        "transparency": bool_str(settings.transparency),
        "reduced_motion": bool_str(settings.reduced_motion),
    }

    if not path.is_file():
        content = (
            "# Nautical OS — Per-user desktop visual settings\n"
            "# Managed by nautical-settings (never overwrites unrelated user configs).\n\n"
            "[visual]\n"
            f"animations = {desired['animations']}\n"
            f"transparency = {desired['transparency']}\n"
            f"reduced_motion = {desired['reduced_motion']}\n"
        )
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_visual = False
    found_visual = False
    written: set[str] = set()

    section_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    key_re = re.compile(r"^\s*(animations|transparency|reduced_motion)\s*=")

    for line in lines:
        m_sec = section_re.match(line)
        if m_sec:
            if in_visual:
                for k, v in desired.items():
                    if k not in written:
                        out.append(f"{k} = {v}")
                        written.add(k)
            sec_name = m_sec.group(1).strip()
            in_visual = sec_name == "visual"
            if in_visual:
                found_visual = True
            out.append(line)
            continue

        if in_visual:
            m_key = key_re.match(line)
            if m_key:
                key = m_key.group(1)
                if key not in written:
                    out.append(f"{key} = {desired[key]}")
                    written.add(key)
                continue
        out.append(line)

    if in_visual:
        for k, v in desired.items():
            if k not in written:
                out.append(f"{k} = {v}")
                written.add(k)
    elif not found_visual:
        if out and out[-1].strip() != "":
            out.append("")
        out.append("[visual]")
        for k, v in desired.items():
            out.append(f"{k} = {v}")

    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return path


def load_clipboard_settings(config_dir: Path | None = None) -> ClipboardSettings:
    path = desktop_settings_path(config_dir)
    if not path.is_file():
        return ClipboardSettings()
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return ClipboardSettings()
    clip = data.get("clipboard", {})
    if not isinstance(clip, dict):
        return ClipboardSettings()
    mode = str(clip.get("mode", "session")).strip().lower()
    if mode not in ("session", "persistent"):
        mode = "session"
    return ClipboardSettings(
        enabled=bool(clip.get("enabled", False)),
        mode=mode,
        record_images=bool(clip.get("record_images", False)),
    )


def save_clipboard_settings(settings: ClipboardSettings, config_dir: Path | None = None) -> Path:
    """Persist [clipboard] toggles in ~/.config/nautical/desktop-settings.toml without clobbering other sections."""
    path = desktop_settings_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = settings.mode if settings.mode in ("session", "persistent") else "session"
    desired = {
        "enabled": "true" if settings.enabled else "false",
        "mode": f'"{mode}"',
        "record_images": "true" if settings.record_images else "false",
    }

    if not path.is_file():
        content = (
            "# Nautical OS — Per-user desktop visual & privacy settings\n"
            "# Managed by nautical-settings (never overwrites unrelated user configs).\n\n"
            "[clipboard]\n"
            f"enabled = {desired['enabled']}\n"
            f"mode = {desired['mode']}\n"
            f"record_images = {desired['record_images']}\n"
        )
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_clip = False
    found_clip = False
    written: set[str] = set()
    section_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    key_re = re.compile(r"^\s*(enabled|mode|record_images)\s*=")

    for line in lines:
        m_sec = section_re.match(line)
        if m_sec:
            if in_clip:
                for k, v in desired.items():
                    if k not in written:
                        out.append(f"{k} = {v}")
                        written.add(k)
            sec_name = m_sec.group(1).strip()
            in_clip = sec_name == "clipboard"
            if in_clip:
                found_clip = True
            out.append(line)
            continue

        if in_clip:
            m_key = key_re.match(line)
            if m_key:
                key = m_key.group(1)
                if key not in written:
                    out.append(f"{key} = {desired[key]}")
                    written.add(key)
                continue
        out.append(line)

    if in_clip:
        for k, v in desired.items():
            if k not in written:
                out.append(f"{k} = {v}")
                written.add(k)
    elif not found_clip:
        if out and out[-1].strip() != "":
            out.append("")
        out.append("[clipboard]")
        for k, v in desired.items():
            out.append(f"{k} = {v}")

    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return path


def run_clipboard_service(action: str, *, service_bin: str = "nautical-clipboard-service") -> bool:
    exe = shutil.which(service_bin) or (service_bin if Path(service_bin).is_file() else None)
    if not exe:
        return False
    proc = subprocess.run([exe, action], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.returncode == 0


def read_active_theme(config_dir: Path | None = None) -> str:
    base = config_dir if config_dir is not None else xdg_config_home()
    path = base / "nautical" / "theme.toml"
    if not path.is_file():
        return "light"
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return "light"
    active = str(data.get("active", "light")).strip().lower()
    return active if active in ("light", "twilight") else "light"


def apply_theme_command(action: str = "apply", *, nautical_theme_bin: str = "nautical-theme") -> bool:
    exe = shutil.which(nautical_theme_bin) or (
        nautical_theme_bin if Path(nautical_theme_bin).is_file() else None
    )
    if not exe:
        return False
    proc = subprocess.run([exe, action], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.returncode == 0


def find_executable(name: str, search_path: str | None = None) -> str | None:
    if "/" in name:
        p = Path(name)
        return str(p) if p.is_file() and os.access(p, os.X_OK) else None
    return shutil.which(name, path=search_path)


def discover_display_tool(session_type: str | None = None, search_path: str | None = None) -> tuple[str, ...]:
    sess = (session_type or os.environ.get("XDG_SESSION_TYPE", "")).lower()
    if sess == "x11":
        candidates = ("arandr", "nwg-displays", "wdisplays")
    else:
        candidates = ("nwg-displays", "wdisplays", "arandr")
    for tool in candidates:
        found = find_executable(tool, search_path=search_path)
        if found:
            return (found,)
    return ()


def discover_tools(
    *,
    session_type: str | None = None,
    search_path: str | None = None,
) -> list[ToolAction]:
    """Discover installed tools only — never expose broken commands."""
    display_cmd = discover_display_tool(session_type=session_type, search_path=search_path)
    pavu = find_executable("pavucontrol", search_path=search_path)
    nm = find_executable("nm-connection-editor", search_path=search_path)
    bt = find_executable("blueman-manager", search_path=search_path)
    printers = find_executable("system-config-printer", search_path=search_path)
    nautical_ui = find_executable("nautical-ui", search_path=search_path) or find_executable(
        "/usr/bin/nautical-ui"
    )
    recovery = find_executable("nautical-recovery", search_path=search_path) or find_executable(
        "/usr/bin/nautical-recovery"
    )
    handbook = find_executable("nautical-handbook", search_path=search_path) or find_executable(
        "/usr/bin/nautical-handbook"
    )
    fallback_diag = find_executable("nautical-fallback-diagnostics", search_path=search_path) or find_executable(
        "/usr/bin/nautical-fallback-diagnostics"
    )

    diag_cmd: tuple[str, ...] = ()
    diag_sub = "Inspect graphics, audio, and session health"
    if nautical_ui:
        diag_cmd = (nautical_ui, "--diagnostics")
        diag_sub = "Open Nautical Diagnostics (nautical-ui --diagnostics)"
    elif fallback_diag:
        diag_cmd = (fallback_diag,)
        diag_sub = "Open terminal desktop and GPU diagnostics"

    return [
        ToolAction(
            key="displays",
            title="Displays & Scaling",
            subtitle=f"Configure monitors and HiDPI ({Path(display_cmd[0]).name})" if display_cmd else "Install nwg-displays, wdisplays, or arandr",
            command=display_cmd,
            available=bool(display_cmd),
            category="devices",
        ),
        ToolAction(
            key="audio",
            title="Sound & PipeWire",
            subtitle="Output devices, microphones, and per-app volume (pavucontrol)",
            command=(pavu,) if pavu else (),
            available=bool(pavu),
            category="devices",
        ),
        ToolAction(
            key="network",
            title="Network & Wi-Fi",
            subtitle="Manage Wi-Fi, Ethernet, and VPN connections (nm-connection-editor)",
            command=(nm,) if nm else (),
            available=bool(nm),
            category="connectivity",
        ),
        ToolAction(
            key="bluetooth",
            title="Bluetooth",
            subtitle="Pair headsets, keyboards, and peripherals (blueman-manager)",
            command=(bt,) if bt else (),
            available=bool(bt),
            category="connectivity",
        ),
        ToolAction(
            key="printers",
            title="Printers",
            subtitle="Configure local and network CUPS printers (system-config-printer)",
            command=(printers,) if printers else (),
            available=bool(printers),
            category="connectivity",
        ),
        ToolAction(
            key="assistant",
            title="Assistant Settings",
            subtitle="Configure Nautical Assistant preferences (nautical-ui --settings)" if nautical_ui else "Optional nautical-ui binary not installed",
            command=(nautical_ui, "--settings") if nautical_ui else (),
            available=bool(nautical_ui),
            category="nautical",
        ),
        ToolAction(
            key="recovery",
            title="System Recovery",
            subtitle="Launch Nautical Recovery tools (nautical-recovery)" if recovery else "Optional nautical-recovery tool not installed",
            command=(recovery,) if recovery else (),
            available=bool(recovery),
            category="nautical",
        ),
        ToolAction(
            key="handbook",
            title="Nautical Handbook",
            subtitle="Read offline system documentation (nautical-handbook)" if handbook else "Optional nautical-handbook not installed",
            command=(handbook,) if handbook else (),
            available=bool(handbook),
            category="nautical",
        ),
        ToolAction(
            key="diagnostics",
            title="System Diagnostics",
            subtitle=diag_sub,
            command=diag_cmd,
            available=bool(diag_cmd),
            category="nautical",
        ),
    ]


def load_shortcuts(path: Path = DEFAULT_SHORTCUTS_PATH) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    entries = data.get("shortcut", [])
    return [item for item in entries if isinstance(item, dict)]


def launch_detached(command: tuple[str, ...]) -> bool:
    if not command:
        return False
    try:
        subprocess.Popen(
            list(command),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def get_session_summary() -> dict[str, Any]:
    default_browser = "firefox.desktop"
    xdg_settings = shutil.which("xdg-settings")
    if xdg_settings:
        try:
            proc = subprocess.run(
                [xdg_settings, "get", "default-web-browser"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                default_browser = proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass

    return {
        "session_type": os.environ.get("XDG_SESSION_TYPE", "wayland"),
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP", "Hyprland"),
        "file_manager": "Thunar" if shutil.which("thunar") else "Unavailable",
        "browser": default_browser.replace(".desktop", ""),
        "lock_screen": "Hyprlock" if shutil.which("hyprlock") else ("i3lock" if shutil.which("i3lock") else "loginctl"),
        "notifications": "SwayNC" if shutil.which("swaync") else ("Dunst" if shutil.which("dunst") else "None"),
    }
