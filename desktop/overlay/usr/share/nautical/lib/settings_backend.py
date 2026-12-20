"""Local settings, service checks and session-appropriate desktop launchers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

_LIB_DIR = str(Path(__file__).resolve().parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)

import appearance_config as apcfg  # noqa: E402

DEFAULT_SHORTCUTS_PATH = Path("/usr/share/nautical/shortcuts.toml")
DEFAULT_THEMES_DIR = Path("/usr/share/nautical/themes")


@dataclass(frozen=True)
class VisualSettings:
    animations: bool = True
    transparency: bool = True
    reduced_motion: bool = False
    blur_strength: str = "balanced"


@dataclass(frozen=True)
class ThemeScheduleSettings:
    enabled: bool = False
    light_time: str = "07:00"
    twilight_time: str = "19:00"


@dataclass(frozen=True)
class ClipboardSettings:
    enabled: bool = False
    mode: str = "session"
    record_images: bool = False


@dataclass(frozen=True)
class InputSettings:
    middle_button_scroll: bool = False


@dataclass(frozen=True)
class ToolAction:
    key: str
    title: str
    subtitle: str
    command: tuple[str, ...]
    available: bool
    category: str


def xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(raw) if raw.startswith("/") else Path.home() / ".config"


def xdg_state_home() -> Path:
    raw = os.environ.get("XDG_STATE_HOME", "")
    return Path(raw) if raw.startswith("/") else Path.home() / ".local" / "state"


def desktop_settings_path(config_dir: Path | None = None) -> Path:
    return (config_dir or xdg_config_home()) / "nautical" / "desktop-settings.toml"


def _read(path: Path) -> dict:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (OSError, ValueError):
        return {}


def _boolean(section: dict, key: str, default: bool) -> bool:
    value = section.get(key)
    return value if isinstance(value, bool) else default


def blur_presets() -> tuple[apcfg.BlurPreset, ...]:
    return apcfg.blur_presets()


def validate_schedule_times(light_time: str, twilight_time: str) -> tuple[bool, str]:
    return apcfg.validate_schedule_times(light_time, twilight_time)


def load_visual_settings(config_dir: Path | None = None) -> VisualSettings:
    visual = _read(desktop_settings_path(config_dir)).get("visual")
    if not isinstance(visual, dict):
        return VisualSettings(blur_strength=apcfg.default_blur_strength())
    return VisualSettings(
        animations=_boolean(visual, "animations", True),
        transparency=_boolean(visual, "transparency", True),
        reduced_motion=_boolean(visual, "reduced_motion", False),
        blur_strength=apcfg.normalize_blur_strength(visual.get("blur_strength")),
    )


def load_theme_schedule_settings(config_dir: Path | None = None) -> ThemeScheduleSettings:
    defaults = apcfg.schedule_defaults()
    sched = _read(desktop_settings_path(config_dir)).get("theme_schedule")
    if not isinstance(sched, dict):
        return ThemeScheduleSettings(
            enabled=False,
            light_time=defaults["default_light_time"],
            twilight_time=defaults["default_twilight_time"],
        )
    light_raw = sched.get("light_time")
    twilight_raw = sched.get("twilight_time")
    light_time = defaults["default_light_time"]
    twilight_time = defaults["default_twilight_time"]
    if apcfg.is_valid_time(light_raw) and apcfg.is_valid_time(twilight_raw):
        ok, _ = apcfg.validate_schedule_times(str(light_raw), str(twilight_raw))
        if ok:
            light_time = str(light_raw).strip()
            twilight_time = str(twilight_raw).strip()
    return ThemeScheduleSettings(
        enabled=_boolean(sched, "enabled", False),
        light_time=light_time,
        twilight_time=twilight_time,
    )


def load_clipboard_settings(config_dir: Path | None = None) -> ClipboardSettings:
    clip = _read(desktop_settings_path(config_dir)).get("clipboard")
    if not isinstance(clip, dict):
        return ClipboardSettings()
    mode = str(clip.get("mode", "")).strip().lower()
    return ClipboardSettings(
        enabled=_boolean(clip, "enabled", False),
        mode=mode if mode in ("session", "persistent") else "session",
        record_images=_boolean(clip, "record_images", False),
    )


def load_input_settings(config_dir: Path | None = None) -> InputSettings:
    inp = _read(desktop_settings_path(config_dir)).get("input")
    if not isinstance(inp, dict):
        return InputSettings()
    return InputSettings(
        middle_button_scroll=_boolean(inp, "middle_button_scroll", False),
    )


def read_active_theme(config_dir: Path | None = None) -> str:
    base = config_dir or xdg_config_home()
    theme = _read(base / "nautical" / "theme.toml").get("active")
    return theme if theme in ("light", "twilight") else "light"


def _save(path: Path, section: str, updates: dict[str, bool | str]) -> Path:
    """Patch the managed keys and verify the rest of the document is unchanged."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Expected a regular desktop-settings.toml")
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    expected = tomllib.loads(original)
    table = expected.setdefault(section, {})
    if not isinstance(table, dict):
        raise ValueError("Unsupported settings section")
    table.update(updates)
    remaining = dict(updates)
    lines: list[str] = []
    inside = False
    found = False

    def finish_table() -> None:
        for name, value in remaining.items():
            lines.append(f"{name} = {json.dumps(value)}")
        remaining.clear()

    for line in original.splitlines():
        if line.lstrip().startswith("["):
            if inside:
                finish_table()
            inside = bool(re.fullmatch(rf"\s*\[\s*{section}\s*\]\s*(?:#.*)?", line))
            found |= inside
        elif inside:
            match = re.match(r"^(\s*([a-z_]+)\s*=\s*)(.*?)(\s*(?:#.*)?)$", line)
            if match and match[2] in remaining:
                line = match[1] + json.dumps(remaining.pop(match[2])) + match[4]
        lines.append(line)

    if not found:
        if lines and lines[-1]:
            lines.append("")
        lines.append(f"[{section}]")
    finish_table()
    content = "\n".join(lines) + "\n"
    if tomllib.loads(content) != expected:
        raise ValueError("Cannot safely update this settings layout")

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=path.parent,
        prefix=".desktop-settings.", delete=False,
    ) as temp:
        scratch = Path(temp.name)
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            os.replace(scratch, path)
        finally:
            scratch.unlink(missing_ok=True)
    return path


def save_visual_settings(settings: VisualSettings, config_dir: Path | None = None) -> Path:
    return _save(desktop_settings_path(config_dir), "visual", {
        "animations": settings.animations,
        "transparency": settings.transparency,
        "reduced_motion": settings.reduced_motion,
        "blur_strength": apcfg.normalize_blur_strength(settings.blur_strength),
    })


def save_theme_schedule_settings(settings: ThemeScheduleSettings, config_dir: Path | None = None) -> Path:
    ok, err = apcfg.validate_schedule_times(settings.light_time, settings.twilight_time)
    if not ok:
        raise ValueError(err)
    return _save(desktop_settings_path(config_dir), "theme_schedule", {
        "enabled": bool(settings.enabled),
        "light_time": settings.light_time.strip(),
        "twilight_time": settings.twilight_time.strip(),
    })


def save_clipboard_settings(settings: ClipboardSettings, config_dir: Path | None = None) -> Path:
    return _save(desktop_settings_path(config_dir), "clipboard", {
        "enabled": settings.enabled,
        "mode": "persistent" if settings.mode == "persistent" else "session",
        "record_images": settings.record_images,
    })


def save_input_settings(settings: InputSettings, config_dir: Path | None = None) -> Path:
    return _save(desktop_settings_path(config_dir), "input", {
        "middle_button_scroll": bool(settings.middle_button_scroll),
    })


def find_executable(name: str, search_path: str | None = None) -> str | None:
    """Resolve trusted package names. The optional search path is for isolated tests."""
    return shutil.which(name, path="/usr/bin" if search_path is None else search_path)


def _helper(
    program: str,
    action: str,
    timeout: float,
    *,
    capture: bool = False,
    extra_args: tuple[str, ...] = (),
) -> bytes | None:
    exe = find_executable(program)
    if not exe:
        return None
    env = dict(os.environ, PATH="/usr/bin", PYTHONNOUSERSITE="1")
    for name in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    try:
        result = subprocess.run(
            [exe, action, *extra_args], stdin=subprocess.DEVNULL, timeout=timeout, check=False, env=env,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, cwd="/",
        )
        if result.returncode == 0:
            return result.stdout or b""
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def apply_theme_command(action: str = "apply", *, nautical_theme_bin: str = "nautical-theme") -> bool:
    return action in ("apply", "light", "twilight") and _helper(nautical_theme_bin, action, 40) is not None


def configure_input(prefs: InputSettings) -> tuple[bool, str]:
    save_input_settings(prefs)
    if not apply_theme_command("apply"):
        return False, "Scrolling preference saved, but the desktop refresh failed. Sign in again to retry."
    return True, "Middle-click scrolling preference saved."


def run_theme_schedule(
    action: str,
    *extra_args: str,
    service_bin: str = "nautical-theme-schedule",
) -> bool:
    if action not in ("sync", "stop", "check", "status"):
        return False
    if any(arg not in ("--apply-now", "--no-reload") for arg in extra_args):
        return False
    return _helper(service_bin, action, 35, extra_args=extra_args) is not None


def theme_schedule_status(*, service_bin: str = "nautical-theme-schedule") -> dict | None:
    result = _helper(service_bin, "status", 4, capture=True)
    if not result or len(result) > 16384:
        return None
    try:
        data = json.loads(result)
        if isinstance(data, dict) and isinstance(data.get("enabled"), bool):
            return data
    except (ValueError, TypeError):
        pass
    return None


def manual_override_until(
    config_dir: Path | None = None,
    state_dir: Path | None = None,
) -> str | None:
    """Return HH:MM of the next transition if a manual override is currently active."""
    sched = load_theme_schedule_settings(config_dir)
    if not sched.enabled:
        return None
    from datetime import datetime
    window = apcfg.compute_schedule_window(datetime.now(), sched.light_time, sched.twilight_time)
    st_dir = state_dir or xdg_state_home()
    if apcfg.is_period_overridden(st_dir, window):
        return window.next_transition.strftime("%H:%M")
    return None


def configure_theme_schedule(prefs: ThemeScheduleSettings, *, apply_now: bool = True) -> tuple[bool, str]:
    """Persist automatic Light/Twilight schedule preferences and sync the dormant session helper."""
    ok, err = validate_schedule_times(prefs.light_time, prefs.twilight_time)
    if not ok:
        return False, err
    if prefs.enabled and not find_executable("nautical-theme-schedule"):
        return False, "The automatic theme schedule helper is unavailable."
    save_theme_schedule_settings(prefs)
    if prefs.enabled:
        extra = ("--apply-now",) if apply_now else ()
        if run_theme_schedule("sync", *extra):
            return True, f"Automatic schedule active: Light at {prefs.light_time}, Twilight at {prefs.twilight_time}."
        try:
            save_theme_schedule_settings(ThemeScheduleSettings(False, prefs.light_time, prefs.twilight_time))
        except (ValueError, OSError):
            return False, "Could not start the automatic schedule or restore the off setting."
        return False, "Could not start the automatic theme schedule. Left off."
    if find_executable("nautical-theme-schedule"):
        run_theme_schedule("stop")
    return True, "Automatic theme schedule is off. Your current theme stays active."


def run_clipboard_service(action: str, *, service_bin: str = "nautical-clipboard-service") -> bool:
    return action in ("sync", "stop", "status", "clear") and _helper(service_bin, action, 6) is not None


def clipboard_watchers() -> int | None:
    """Check only the number of active watchers. Never read clipboard contents."""
    result = _helper("nautical-clipboard-service", "status", 4, capture=True)
    if not result or len(result) > 16384:
        return None
    try:
        pids = json.loads(result)["running_pids"]
        if isinstance(pids, list) and all(type(item) is int and item > 1 for item in pids):
            return len(pids)
    except (ValueError, KeyError, TypeError):
        pass
    return None


def session_name(session_type: str | None = None) -> str:
    raw = (session_type or os.environ.get("XDG_SESSION_TYPE", "")).casefold()
    if raw in ("x11", "wayland"):
        return raw
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    return "x11" if os.environ.get("DISPLAY") else "unknown"


def clipboard_unavailable() -> str:
    if not find_executable("nautical-clipboard-service"):
        return "The clipboard service is unavailable. Recording and clearing history need this helper."
    if session_name() != "wayland" or not os.environ.get("WAYLAND_DISPLAY"):
        return "Recording needs a Hyprland session. You can still clear saved history here."
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not runtime.startswith("/") or not Path(runtime).is_dir():
        return "A private session directory is unavailable. Sign in again to retry."
    missing = [name for name in ("wl-paste", "wl-copy", "cliphist")
               if not find_executable(name)]
    if missing:
        return "Recording is unavailable. Missing " + ", ".join(missing) + "."
    return ""


def configure_clipboard(prefs: ClipboardSettings) -> tuple[bool, str]:
    """Persist the explicit choice. Leave recording off if startup fails."""
    if prefs.enabled and (reason := clipboard_unavailable()):
        return False, reason
    save_clipboard_settings(prefs)
    synced = run_clipboard_service("sync")
    if synced:
        # The helper returns after spawning wl-paste. Allow the watcher to
        # initialize or fail before accepting the helper's status as current.
        time.sleep(0.20)
        count = clipboard_watchers()
        expected = (1 + int(prefs.record_images)) if prefs.enabled else 0
        if count == expected:
            return True, "Recording is active." if prefs.enabled else "Recording is off. Saved entries are unchanged."
    stopped = run_clipboard_service("stop") and clipboard_watchers() == 0
    if prefs.enabled:
        try:
            save_clipboard_settings(ClipboardSettings(False, prefs.mode, prefs.record_images))
        except (ValueError, OSError):
            return False, "Could not save the off setting. Verify clipboard preferences before copying anything sensitive."
    if not stopped:
        return False, "Saved as off. Could not verify the recorder stopped. Sign out before copying sensitive text."
    return False, "Recording is off. Check the clipboard tools in your Wayland session and try again."


def clear_history() -> bool:
    if not run_clipboard_service("clear"):
        return False
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    if not runtime.startswith("/") or not Path(state).is_absolute():
        return False
    for root in (runtime, state):
        try:
            (Path(root) / "nautical/cliphist/db").lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        return False
    return True


def discover_display_tool(session_type: str | None = None, search_path: str | None = None) -> tuple[str, ...]:
    candidates = {
        "x11": ("arandr",),
        "wayland": ("nwg-displays", "wdisplays"),
    }
    for name in candidates.get(session_name(session_type), ()):
        if exe := find_executable(name, search_path):
            return (exe,)
    return ()


def discover_tools(*, session_type: str | None = None, search_path: str | None = None) -> list[ToolAction]:
    """Use a local graphical launcher or a visible terminal for each tool."""
    session = session_name(session_type)
    x11 = session == "x11"
    items: list[ToolAction] = []

    def cmd(name: str, *args: str) -> tuple[str, ...]:
        exe = find_executable(name, search_path)
        return (exe, *args) if exe else ()

    def terminal(name: str, *args: str) -> tuple[str, ...]:
        target = cmd(name, *args)
        if not target:
            return ()
        return cmd("xterm", "-e", *target) if x11 else cmd("kitty", *target)

    def add(key: str, category: str, title: str, detail: str, command: tuple[str, ...], missing: str) -> None:
        items.append(ToolAction(key, title, detail if command else missing, command, bool(command), category))

    display = discover_display_tool(session, search_path)
    add("displays", "devices", "Displays", "Arrange monitors and choose resolutions.", display,
        "ARandR is unavailable for this X11 session." if x11 else "No Wayland display editor is installed.")
    add("audio", "devices", "Sound and microphones", "Choose input, output and per-app volume.",
        cmd("pavucontrol"), "The pavucontrol mixer is unavailable.")
    connection = terminal("nmtui")
    profiles = cmd("nm-connection-editor")
    if connection:
        add("wifi", "connectivity", "Connect to a network", "Choose Activate a connection in NetworkManager.",
            connection, "")
    if profiles or not connection:
        add("network", "connectivity", "Network profiles", "Edit Ethernet, Wi-Fi and VPN profiles.",
            profiles, "NetworkManager’s connection editor is unavailable.")
    add("bluetooth", "connectivity", "Bluetooth", "Pair a headset, keyboard or other device.",
        cmd("blueman-manager"), "The Blueman device manager is unavailable.")
    add("printers", "connectivity", "Printers", "Manage printers and print queues.",
        cmd("system-config-printer"), "The system-config-printer tool is unavailable.")

    diagnostic = cmd("nautical-ui", "--diagnostics")
    add("diagnostics", "nautical", "Diagnostics",
        "Check hardware and services without a model." if diagnostic else "Check graphics and desktop health in a terminal.",
        diagnostic or cmd("nautical-fallback-diagnostics"), "The diagnostics tools are unavailable.")
    add("host", "nautical", "Host overview", "Review service health, resource use and container status.",
        cmd("nautical-host"), "This profile does not include Nautical Host.")
    add("assistant", "nautical", "Assistant settings", "Edit prompts, voice options and memory controls.",
        cmd("nautical-ui", "--settings"), "The optional assistant is not installed.")
    if cmd("nautical-ui"):
        add("models", "nautical", "Local models", "Manage inference or read the Complete media guide.",
            cmd("nautical-ui", "--models"), "")
    add("recovery", "nautical", "Recovery", "Review snapshots, backups and restore options.",
        cmd("nautical-recovery", "--gui"), "Nautical Recovery is unavailable.")
    add("handbook", "nautical", "Offline handbook", "Read the desktop, developer and recovery guides.",
        cmd("nautical-handbook"), "The offline handbook is unavailable.")
    return items


def get_session_summary() -> dict[str, str]:
    """Do not infer a default application or running daemon from its installation."""
    kind = session_name()
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")[0]
    if desktop.casefold() not in ("openbox", "hyprland"):
        desktop = "Desktop"
    return {
        "session_type": {"x11": "X11", "wayland": "Wayland"}.get(kind, "Local"),
        "desktop": desktop,
    }


# The shared shortcuts.toml documents Hyprland. Openbox has its own defaults
# in /etc/skel/.config/openbox/rc.xml and only four workspaces.
OPENBOX_KEYS = (
    ("Apps", "Super + Space / D", "Open the application launcher"),
    ("Apps", "Super + Return", "Open a terminal"),
    ("Apps", "Ctrl + Alt + T", "Open a terminal"),
    ("Apps", "Super + E", "Open the file manager"),
    ("Apps", "Alt + F1", "Open the desktop menu"),
    ("Desktop", "Super + ,", "Open Nautical Settings"),
    ("Desktop", "Super + / or Super + F1", "Show keyboard shortcuts in Settings"),
    ("Desktop", "Super + T", "Switch between Light and Twilight"),
    ("Desktop", "Super + V", "Open clipboard privacy settings"),
    ("Desktop", "Super + L", "Lock the screen"),
    ("Desktop", "Super + Escape", "Open the session menu"),
    ("Nautical", "Super + A", "Open the assistant"),
    ("Nautical", "Super + S", "Open the assistant sidebar"),
    ("Nautical", "Super + Shift + Space", "Open the floating assistant"),
    ("Nautical", "Super + Shift + D", "Open desktop diagnostics"),
    ("Nautical", "Super + Shift + H", "Open the offline handbook"),
    ("Nautical", "Super + Shift + R", "Open Recovery"),
    ("Nautical", "Super + Shift + O", "Open Host overview"),
    ("Nautical", "Super + Shift + W", "Show Workbench status"),
    ("Windows", "Super + C / Alt + F4", "Close the active window"),
    ("Windows", "Super + F / F11", "Toggle fullscreen"),
    ("Windows", "Super + M", "Toggle maximize"),
    ("Windows", "Super + H", "Minimize the window"),
    ("Windows", "Alt + Tab", "Switch windows. Add Shift to go back."),
    ("Workspaces", "Super + 1..4", "Switch workspace"),
    ("Workspaces", "Super + Shift + 1..4", "Send the window to another workspace"),
    ("Workspaces", "Super + Tab", "Next workspace. Add Shift to go back."),
)


def load_shortcuts(path: Path = DEFAULT_SHORTCUTS_PATH) -> list[dict[str, str]]:
    entries = _read(path).get("shortcut", [])
    if not isinstance(entries, list):
        return []
    return [row for row in entries if isinstance(row, dict) and
            all(isinstance(row.get(k), str) and row[k].strip() for k in ("keys", "description", "category"))]


def session_shortcuts() -> list[dict[str, str]]:
    if session_name() == "x11":
        return [dict(category=category, keys=keys, description=text) for category, keys, text in OPENBOX_KEYS]
    return load_shortcuts()
