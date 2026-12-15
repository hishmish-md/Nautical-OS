"""Shared appearance constants, blur presets, and local theme schedule helpers.

Stdlib-only module used by nautical-theme, nautical-theme-schedule, and settings_backend.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_APPEARANCE_TOML = Path("/usr/share/nautical/appearance.toml")
REPO_APPEARANCE_TOML = Path(__file__).resolve().parent.parent / "appearance.toml"

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

_FALLBACK_BLUR_ORDER = ("off", "subtle", "balanced", "frosted")
_FALLBACK_BLUR_PRESETS: dict[str, dict[str, Any]] = {
    "off": {"label": "Off", "size": 0, "passes": 0},
    "subtle": {"label": "Subtle", "size": 4, "passes": 2},
    "balanced": {"label": "Balanced", "size": 7, "passes": 3},
    "frosted": {"label": "Frosted", "size": 11, "passes": 4},
}
_FALLBACK_SCHEDULE: dict[str, Any] = {
    "default_enabled": False,
    "default_light_time": "07:00",
    "default_twilight_time": "19:00",
    "clock_format": "24h",
    "wake_check_seconds": 60,
}


@dataclass(frozen=True)
class BlurPreset:
    key: str
    label: str
    size: int
    passes: int


@dataclass(frozen=True)
class ScheduleWindow:
    desired_theme: str
    period_start: datetime
    next_transition: datetime

    @property
    def period_key(self) -> str:
        return self.period_start.strftime("%Y-%m-%dT%H:%M")

    @property
    def next_transition_iso(self) -> str:
        return self.next_transition.strftime("%Y-%m-%dT%H:%M")


def resolve_appearance_path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    if DEFAULT_APPEARANCE_TOML.is_file():
        return DEFAULT_APPEARANCE_TOML
    return REPO_APPEARANCE_TOML


def load_appearance_constants(path: Path | None = None) -> dict[str, Any]:
    target = resolve_appearance_path(path)
    if target.is_file():
        try:
            with target.open("rb") as fh:
                data = tomllib.load(fh)
            if isinstance(data, dict):
                return data
        except (OSError, tomllib.TOMLDecodeError):
            pass
    return {
        "blur": {
            "default": "balanced",
            "order": list(_FALLBACK_BLUR_ORDER),
            "presets": dict(_FALLBACK_BLUR_PRESETS),
        },
        "schedule": dict(_FALLBACK_SCHEDULE),
    }


def blur_presets(path: Path | None = None) -> tuple[BlurPreset, ...]:
    raw = load_appearance_constants(path).get("blur")
    if not isinstance(raw, dict):
        raw = {}
    order = raw.get("order")
    if not isinstance(order, list) or not all(isinstance(item, str) for item in order):
        order = list(_FALLBACK_BLUR_ORDER)
    presets_raw = raw.get("presets")
    if not isinstance(presets_raw, dict):
        presets_raw = _FALLBACK_BLUR_PRESETS

    result: list[BlurPreset] = []
    for key in order:
        entry = presets_raw.get(key)
        fallback = _FALLBACK_BLUR_PRESETS.get(key)
        if not isinstance(entry, dict):
            if fallback is None:
                continue
            entry = fallback
        label = entry.get("label") if isinstance(entry.get("label"), str) else key.capitalize()
        size = entry.get("size")
        passes = entry.get("passes")
        if type(size) is not int or size < 0 or type(passes) is not int or passes < 0:
            if fallback is None:
                continue
            size = int(fallback["size"])
            passes = int(fallback["passes"])
        result.append(BlurPreset(key=key, label=label, size=size, passes=passes))
    if not result:
        return tuple(
            BlurPreset(k, str(v["label"]), int(v["size"]), int(v["passes"]))
            for k, v in _FALLBACK_BLUR_PRESETS.items()
        )
    return tuple(result)


def default_blur_strength(path: Path | None = None) -> str:
    presets = {p.key for p in blur_presets(path)}
    raw = load_appearance_constants(path).get("blur")
    candidate = raw.get("default") if isinstance(raw, dict) else None
    if isinstance(candidate, str) and candidate in presets:
        return candidate
    return "balanced" if "balanced" in presets else next(iter(presets))


def normalize_blur_strength(value: object, path: Path | None = None) -> str:
    presets = {p.key for p in blur_presets(path)}
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in presets:
            return candidate
    return default_blur_strength(path)


def resolve_hypr_blur(
    transparency: bool,
    blur_strength: str,
    theme_geometry: dict[str, Any] | None = None,
    path: Path | None = None,
) -> tuple[bool, int, int]:
    """Resolve (blur_enabled, blur_size, blur_passes) for Hyprland 0.57+ Lua."""
    strength = normalize_blur_strength(blur_strength, path)
    default_key = default_blur_strength(path)
    preset_map = {p.key: p for p in blur_presets(path)}
    preset = preset_map[strength]

    if preset.size == 0 or preset.passes == 0:
        return False, 0, 0

    size = preset.size
    passes = preset.passes
    if strength == default_key and isinstance(theme_geometry, dict):
        geom_size = theme_geometry.get("blur_size")
        geom_passes = theme_geometry.get("blur_passes")
        if type(geom_size) is int and geom_size >= 0:
            size = geom_size
        if type(geom_passes) is int and geom_passes >= 0:
            passes = geom_passes

    enabled = bool(transparency) and size > 0 and passes > 0
    return enabled, size, passes


def schedule_defaults(path: Path | None = None) -> dict[str, Any]:
    raw = load_appearance_constants(path).get("schedule")
    if not isinstance(raw, dict):
        raw = {}
    light_time = raw.get("default_light_time")
    twilight_time = raw.get("default_twilight_time")
    wake = raw.get("wake_check_seconds")
    return {
        "default_enabled": raw.get("default_enabled") is True,
        "default_light_time": light_time if is_valid_time(light_time) else "07:00",
        "default_twilight_time": twilight_time if is_valid_time(twilight_time) else "19:00",
        "clock_format": "24h",
        "wake_check_seconds": wake if (type(wake) is int and 5 <= wake <= 300) else 60,
    }


def is_valid_time(value: object) -> bool:
    return isinstance(value, str) and bool(TIME_RE.fullmatch(value.strip()))


def parse_time_hm(value: str) -> tuple[int, int]:
    match = TIME_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Expected 24-hour HH:MM time, got {value!r}")
    return int(match.group(1)), int(match.group(2))


def format_time_hm(hour: int, minute: int) -> str:
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid hour/minute: {hour}:{minute}")
    return f"{hour:02d}:{minute:02d}"


def validate_schedule_times(light_time: str, twilight_time: str) -> tuple[bool, str]:
    if not is_valid_time(light_time) or not is_valid_time(twilight_time):
        return False, "Use 24-hour local times in HH:MM format."
    if light_time.strip() == twilight_time.strip():
        return False, "Choose different morning and evening times."
    return True, ""


def compute_schedule_window(
    now: datetime,
    light_time: str,
    twilight_time: str,
) -> ScheduleWindow:
    """Compute desired theme, current period start, and next transition in local time.

    Supports both daytime schedules (light < twilight, e.g. 07:00 / 19:00) and
    overnight schedules (light > twilight, e.g. 20:00 / 08:00).
    """
    ok, err = validate_schedule_times(light_time, twilight_time)
    if not ok:
        raise ValueError(err)

    lh, lm = parse_time_hm(light_time)
    th, tm = parse_time_hm(twilight_time)

    # Compare at minute precision while keeping wall-clock date/time anchored to `now`.
    base_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    candidates: list[tuple[datetime, str]] = []
    for day_offset in (-1, 0, 1):
        day = base_day + timedelta(days=day_offset)
        candidates.append((day.replace(hour=lh, minute=lm), "light"))
        candidates.append((day.replace(hour=th, minute=tm), "twilight"))
    candidates.sort(key=lambda item: item[0])

    past = [item for item in candidates if item[0] <= now]
    future = [item for item in candidates if item[0] > now]
    period_start, desired = past[-1]
    next_transition, _ = future[0]
    return ScheduleWindow(
        desired_theme=desired,
        period_start=period_start,
        next_transition=next_transition,
    )


def schedule_state_path(state_dir: Path) -> Path:
    return state_dir / "nautical" / "theme-schedule-state.json"


def load_schedule_state(state_dir: Path) -> dict[str, Any]:
    path = schedule_state_path(state_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def save_schedule_state(state_dir: Path, state: dict[str, Any]) -> None:
    path = schedule_state_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(state, indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=path.parent,
        prefix=".theme-schedule-state.",
        delete=False,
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


def clear_manual_override(state_dir: Path) -> None:
    path = schedule_state_path(state_dir)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def record_manual_override(
    state_dir: Path,
    *,
    now: datetime,
    light_time: str,
    twilight_time: str,
    chosen_theme: str,
) -> None:
    """Remember a manual switch so the scheduler leaves it alone until the next boundary."""
    window = compute_schedule_window(now, light_time, twilight_time)
    save_schedule_state(
        state_dir,
        {
            "suppressed_period": window.period_key,
            "manual_theme": chosen_theme,
            "next_transition": window.next_transition_iso,
        },
    )


def is_period_overridden(state_dir: Path, window: ScheduleWindow) -> bool:
    state = load_schedule_state(state_dir)
    return state.get("suppressed_period") == window.period_key
