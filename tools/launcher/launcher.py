#!/usr/bin/env python3
"""Optional Windows graphical launch menu for a prepared Nautical release.

Run with Python 3.11+ as ``pythonw -ISB`` from ``Release/Details/Workspace/Launcher.py``.
Standard library only. Performs no file writes, network access, or shell commands.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import sys
from typing import Callable

# Windows reparse points, offline files, and recall-on-open / recall-on-data-access attributes.
INDIRECT_ATTRIBUTES = 0x400 | 0x1000 | 0x40000 | 0x400000

WINDOW_TITLE = "Nautical"
HEADER_TITLE = "Nautical"
HEADER_SUBTITLE = "Private preview   /   Desktop and local AI"
OTHER_MODES_HEADING = "Other modes"
READY_STATUS = "Ready to launch on this PC."
MISSING_CORE_WARNING = "Some required release files are missing from this folder."

GUIDANCE_LINES = (
    "Run one session at a time. Use Power Off in the guest before switching modes.",
    "Practice Desktop saves changes in WSL. Keep the launch window open while you work.",
)

PALETTE = {
    "bg": "#080d16",
    "surface": "#0f1726",
    "subtle": "#0c1320",
    "ink": "#e6eef8",
    "muted": "#8b9bb4",
    "faint": "#6b7d99",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "accent_active": "#1d4ed8",
    "accent_soft": "#162945",
    "accent_ink": "#8ec5ff",
    "border": "#1e2b42",
    "border_strong": "#2e405e",
    "button_hover": "#162135",
    "disabled_bg": "#0c1320",
    "disabled_fg": "#4b5d78",
    "warn_bg": "#221a0b",
    "warn_border": "#f59e0b",
    "warn_ink": "#fcd34d",
    "ok_bg": "#0f241f",
    "ok_border": "#34d399",
    "ok_ink": "#6ee7b7",
    "header_top": (8, 13, 22),
    "header_mid": (15, 23, 38),
    "header_bot": (22, 41, 69),
}


@dataclass(frozen=True)
class ActionSpec:
    key: str
    rel_parts: tuple[str, ...]
    label: str
    button_text: str
    tag: str
    summary: str
    is_dir: bool = False
    required: bool = True


PRIMARY_ACTION = ActionSpec(
    key="try_desktop",
    rel_parts=("Try Nautical.cmd",),
    label="Try Nautical",
    button_text="Start preview",
    tag="Temporary",
    summary=(
        "Explore the offline desktop. Your sign-in details appear in the launch window."
    ),
)

SECONDARY_ACTIONS = (
    ActionSpec(
        key="installer",
        rel_parts=("Open Installer.cmd",),
        label="Offline installer",
        button_text="Open installer",
        tag="Temporary",
        summary=(
            "Install to an empty virtual disk. Rebooting discards the installation."
        ),
    ),
    ActionSpec(
        key="practice",
        rel_parts=("Details", "Workspace", "Practice Nautical.cmd"),
        label="Practice Desktop",
        button_text="Open practice",
        tag="Persistent",
        summary=(
            "Keep files and settings in a separate copy. You confirm before creating it."
        ),
        required=False,
    ),
    ActionSpec(
        key="gpu_console",
        rel_parts=("Details", "Workspace", "GPU Console.cmd"),
        label="GPU Console",
        button_text="Choose model",
        tag="NVIDIA",
        summary=(
            "Use this PC’s GPU outside the VM. Press L for Light or F for Full."
        ),
        required=False,
    ),
)

FOOTER_ACTIONS = (
    ActionSpec("guide", ("Start Here.html",), "Offline guide", "Offline guide", "",
               "Opens the offline release guide in your browser."),
    ActionSpec("tour", ("Nautical Tour.html",), "Screenshot tour", "Screenshot tour", "",
               "Opens the offline screenshot tour in your browser.", required=False),
    ActionSpec("folder", (), "Release folder", "Release folder", "",
               "Opens the verified release folder in File Explorer.", is_dir=True),
    ActionSpec("verify", ("Verify Release.cmd",), "Verify release", "Verify release", "",
               "Runs the signed release folder verifier.", required=False),
)

ALL_ACTIONS = (PRIMARY_ACTION, *SECONDARY_ACTIONS, *FOOTER_ACTIONS)
ACTIONS_BY_KEY: dict[str, ActionSpec] = {spec.key: spec for spec in ALL_ACTIONS}


class LauncherError(ValueError):
    """Safe user-facing diagnostic without sensitive details."""


class MissingTargetError(LauncherError):
    """Raised when an allowlisted destination is absent."""


def require_windows(platform_name: str | None = None, os_name: str | None = None) -> None:
    plat = sys.platform if platform_name is None else platform_name
    kind = os.name if os_name is None else os_name
    if plat != "win32" or kind != "nt":
        raise LauncherError("This launcher runs only on Windows.")


def check_no_extra_args(argv: list[str] | tuple[str, ...]) -> None:
    if argv:
        raise LauncherError("Extra command line arguments are not allowed.")


def _is_indirect_stat(st: os.stat_result) -> bool:
    return (
        stat.S_ISLNK(st.st_mode)
        or getattr(st, "st_reparse_tag", 0) != 0
        or bool(getattr(st, "st_file_attributes", 0) & INDIRECT_ATTRIBUTES)
    )


def _check_local_path_syntax(path: Path, os_name: str, *, require_absolute: bool) -> None:
    normalized = os.fspath(path).replace("\\", "/")
    if ".." in path.parts or normalized.startswith("//"):
        raise LauncherError("Network paths and parent references are not supported.")
    if os_name == "nt":
        if path.drive and not path.root:
            raise LauncherError("Choose a local release folder on a Windows drive.")
        if require_absolute and (not path.drive or not path.root or path.drive.startswith("\\")):
            raise LauncherError("Choose a local release folder on a Windows drive.")


def verify_node(path: Path, *, directory: bool) -> os.stat_result:
    try:
        st = path.lstat()
    except FileNotFoundError as exc:
        raise MissingTargetError("The selected release item is not present in this folder.") from exc
    except OSError as exc:
        raise LauncherError("The selected release path could not be inspected.") from exc

    if _is_indirect_stat(st):
        raise LauncherError("Links, reparse points, and offline placeholders are not supported.")
    if directory:
        if not stat.S_ISDIR(st.st_mode):
            raise LauncherError("Expected a real local directory in the release folder.")
    elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size == 0:
        raise LauncherError("Expected a nonempty regular file in the release folder.")
    return st


def verify_directory_chain(path: Path) -> None:
    for parent in reversed(path.parents):
        verify_node(parent, directory=True)
    verify_node(path, directory=True)


def resolve_release_root(
    script_path: Path,
    *,
    platform_name: str | None = None,
    os_name: str | None = None,
) -> Path:
    """Derive and verify the release root strictly from Details/Workspace/Launcher.py."""
    require_windows(platform_name=platform_name, os_name=os_name)
    kind = os.name if os_name is None else os_name
    _check_local_path_syntax(script_path, kind, require_absolute=False)
    script = script_path.absolute()
    _check_local_path_syntax(script, kind, require_absolute=True)

    if (
        script.name.lower() != "launcher.py"
        or script.parent.name.lower() != "workspace"
        or script.parent.parent.name.lower() != "details"
    ):
        raise LauncherError("Keep Launcher.py inside Details and Workspace in the prepared release folder.")

    release_root = script.parent.parent.parent
    if not release_root.name:
        raise LauncherError("Place the release folder inside a local directory.")

    verify_directory_chain(script.parent)
    verify_node(script, directory=False)
    return release_root


def resolve_action_target(
    release_root: Path,
    action_key: str,
    *,
    platform_name: str | None = None,
    os_name: str | None = None,
) -> Path:
    """Resolve and validate an allowlisted target inside the verified release root."""
    require_windows(platform_name=platform_name, os_name=os_name)
    spec = ACTIONS_BY_KEY.get(action_key)
    if spec is None:
        raise LauncherError("That launch destination is not allowed.")

    kind = os.name if os_name is None else os_name
    _check_local_path_syntax(release_root, kind, require_absolute=True)
    verify_directory_chain(release_root)
    if spec.is_dir:
        return release_root
    if action_key == "installer":
        # Open Installer.cmd calls its sibling with the fixed install mode.
        verify_node(release_root / PRIMARY_ACTION.rel_parts[0], directory=False)

    current = release_root
    for folder_name in spec.rel_parts[:-1]:
        current = current / folder_name
        verify_node(current, directory=True)

    target = current / spec.rel_parts[-1]
    verify_node(target, directory=False)
    if not target.is_relative_to(release_root):
        raise LauncherError("The target path must remain inside the release folder.")
    return target


def inspect_release_actions(
    release_root: Path,
    *,
    platform_name: str | None = None,
    os_name: str | None = None,
) -> dict[str, tuple[bool, str]]:
    """Inspect all allowlisted destinations without reading or running any files."""
    statuses: dict[str, tuple[bool, str]] = {}
    for spec in ALL_ACTIONS:
        try:
            resolve_action_target(release_root, spec.key, platform_name=platform_name, os_name=os_name)
        except MissingTargetError:
            statuses[spec.key] = (False, f"{spec.label} is not included in this release folder.")
        except LauncherError as exc:
            statuses[spec.key] = (False, str(exc))
        else:
            statuses[spec.key] = (True, "")
    return statuses


def launch_action(
    release_root: Path,
    action_key: str,
    *,
    starter: Callable[[str], None] | None = None,
    platform_name: str | None = None,
    os_name: str | None = None,
) -> Path:
    """Re-verify an allowlisted local destination and open it via os.startfile."""
    target = resolve_action_target(release_root, action_key, platform_name=platform_name, os_name=os_name)
    spec = ACTIONS_BY_KEY[action_key]
    start_fn = starter if starter is not None else getattr(os, "startfile", None)
    if start_fn is None:
        raise LauncherError("This launcher runs only on Windows.")
    try:
        start_fn(os.fspath(target))
    except OSError as exc:
        raise LauncherError(f"{spec.label} could not be opened on this PC.") from exc
    return target


def _blend_hex(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> str:
    r = round(c1[0] + (c2[0] - c1[0]) * t)
    g = round(c1[1] + (c2[1] - c1[1]) * t)
    b = round(c1[2] + (c2[2] - c1[2]) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _draw_header(canvas, width: int, height: int) -> None:
    """Draw the Deep Space Minimal header with starfield pinpoints and compass emblem."""
    canvas.delete("all")
    w, h = max(width, 320), max(height, 88)
    top, mid, bot = PALETTE["header_top"], PALETTE["header_mid"], PALETTE["header_bot"]
    steps = max(24, h // 2)
    band_h = h / steps
    for i in range(steps):
        t = i / max(1, steps - 1)
        color = _blend_hex(top, mid, t * 2.0) if t < 0.5 else _blend_hex(mid, bot, (t - 0.5) * 2.0)
        canvas.create_rectangle(0, int(i * band_h), w, int((i + 1) * band_h) + 1, fill=color, outline="")
    canvas.create_line(0, h - 1, w, h - 1, fill="#1e2b42", width=1)

    for fx, fy, sr, scol in (
        (0.28, 0.22, 1.2, "#8ec5ff"),
        (0.41, 0.72, 1.0, "#e6eef8"),
        (0.56, 0.28, 1.3, "#e6eef8"),
        (0.68, 0.64, 1.1, "#8ec5ff"),
        (0.84, 0.24, 1.5, "#e6eef8"),
        (0.92, 0.70, 1.1, "#3b82f6"),
    ):
        px, py = w * fx, h * fy
        canvas.create_oval(px - sr, py - sr, px + sr, py + sr, fill=scol, outline="")

    cx, cy, tip, waist = 42, h // 2, 16, 4.2
    for pts, fill in (
        ([cx, cy, cx, cy - tip, cx + waist, cy - waist], "#8ec5ff"),
        ([cx, cy, cx, cy - tip, cx - waist, cy - waist], "#3b82f6"),
        ([cx, cy, cx + tip, cy, cx + waist, cy - waist], "#8ec5ff"),
        ([cx, cy, cx + tip, cy, cx + waist, cy + waist], "#3b82f6"),
        ([cx, cy, cx, cy + tip, cx - waist, cy + waist], "#8ec5ff"),
        ([cx, cy, cx, cy + tip, cx + waist, cy + waist], "#3b82f6"),
        ([cx, cy, cx - tip, cy, cx - waist, cy + waist], "#8ec5ff"),
        ([cx, cy, cx - tip, cy, cx - waist, cy - waist], "#3b82f6"),
    ):
        canvas.create_polygon(pts, fill=fill, outline="")

    canvas.create_text(74, cy - 12, text=HEADER_TITLE, anchor="w", fill="#e6eef8",
                       font=("Segoe UI Semibold", 17))
    canvas.create_text(74, cy + 13, text=HEADER_SUBTITLE, anchor="w", fill="#8ec5ff",
                       font=("Segoe UI", 9))

    if w >= 620:
        hx1, hx2 = w - 132, w - 26
        hmid, hy = (hx1 + hx2) / 2.0, cy + 9
        canvas.create_line(hx1, hy, hx2, hy, fill="#3b82f6", width=1.2)
        canvas.create_arc(hmid - 16, hy - 14, hmid + 16, hy + 14, start=0, extent=180,
                          style="arc", outline="#8ec5ff", width=1.1)
        sx, sy = hmid, hy - 22
        canvas.create_line(sx, sy - 5, sx, sy + 5, fill="#e6eef8", width=1.2)
        canvas.create_line(sx - 5, sy, sx + 5, sy, fill="#e6eef8", width=1.2)
        canvas.create_line(hmid - 26, hy + 6, hmid + 26, hy + 6, fill="#3b82f6", width=1.0)
        canvas.create_line(hmid - 16, hy + 11, hmid + 16, hy + 11, fill="#2563eb", width=1.0)
        canvas.create_line(hmid - 8, hy + 16, hmid + 8, hy + 16, fill="#1e2b42", width=1.0)


def _make_button(
    tk,
    parent,
    *,
    text: str,
    command: Callable[[], None],
    bg: str,
    fg: str,
    hover_bg: str,
    active_bg: str,
    active_fg: str,
    focus_ring: str,
    outer_bg: str,
    font: tuple[str, int],
    padx: int,
    pady: int,
    enabled: bool = True,
    width: int | None = None,
):
    opts = {
        "text": text,
        "command": command,
        "bg": bg if enabled else PALETTE["disabled_bg"],
        "fg": fg if enabled else PALETTE["disabled_fg"],
        "activebackground": active_bg,
        "activeforeground": active_fg,
        "disabledforeground": PALETTE["disabled_fg"],
        "font": font,
        "relief": "flat",
        "bd": 0,
        "padx": padx,
        "pady": pady,
        "cursor": "hand2" if enabled else "arrow",
        "state": "normal" if enabled else "disabled",
        "highlightthickness": 2,
        "highlightcolor": focus_ring,
        "highlightbackground": outer_bg,
    }
    if width is not None:
        opts["width"] = width
    btn = tk.Button(parent, **opts)
    if enabled:
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        btn.bind("<Return>", lambda _e: (command(), "break")[1])
        btn.bind("<space>", lambda _e: (command(), "break")[1])
    return btn


def _show_error_window(message: str) -> None:
    import tkinter as tk

    _enable_windows_dpi_awareness()
    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.configure(bg=PALETTE["bg"])
    root.resizable(False, False)

    header = tk.Canvas(root, height=84, highlightthickness=0, bd=0, bg="#080d16")
    header.pack(fill="x")
    header.bind("<Configure>", lambda e: _draw_header(header, e.width, e.height))

    body = tk.Frame(root, bg=PALETTE["bg"], padx=24, pady=20)
    body.pack(fill="both", expand=True)

    card = tk.Frame(body, bg=PALETTE["warn_bg"], highlightbackground=PALETTE["warn_border"],
                    highlightthickness=1, padx=16, pady=14)
    card.pack(fill="x")
    tk.Label(card, text="Launcher cannot start here", bg=PALETTE["warn_bg"], fg=PALETTE["warn_ink"],
             font=("Segoe UI Semibold", 11), anchor="w").pack(fill="x")
    tk.Label(card, text=message, bg=PALETTE["warn_bg"], fg=PALETTE["warn_ink"],
             font=("Segoe UI", 10), justify="left", wraplength=440, anchor="w").pack(fill="x", pady=(6, 0))

    close_btn = _make_button(
        tk, body, text="Close", command=root.destroy,
        bg=PALETTE["accent"], fg="#ffffff", hover_bg=PALETTE["accent_hover"],
        active_bg=PALETTE["accent_active"], active_fg="#ffffff",
        focus_ring=PALETTE["accent_active"], outer_bg=PALETTE["bg"],
        font=("Segoe UI Semibold", 10), padx=18, pady=8,
    )
    close_btn.pack(anchor="e", pady=(16, 0))
    close_btn.focus_set()

    root.update_idletasks()
    w, h = max(500, root.winfo_reqwidth()), root.winfo_reqheight()
    x = max(20, (root.winfo_screenwidth() - w) // 2)
    y = max(20, (root.winfo_screenheight() - h) // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")
    root.mainloop()


class LauncherApp:
    """Minimal, accessible day-theme Tkinter launcher for Nautical."""

    def __init__(self, release_root: Path) -> None:
        import tkinter as tk
        from tkinter import ttk

        self._tk = tk
        self._ttk = ttk
        self.release_root = release_root
        self.statuses = inspect_release_actions(release_root)
        self._wrap_labels: list[tuple[tk.Label, int]] = []
        self._scroll_job: str | None = None

        _enable_windows_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(WINDOW_TITLE)
        try:
            icon = release_root / "Details" / "Workspace" / "Nautical.ico"
            verify_directory_chain(icon.parent)
            verify_node(icon, directory=False)
            self.root.iconbitmap(default=os.fspath(icon))
        except (LauncherError, tk.TclError):
            pass
        self.root.configure(bg=PALETTE["bg"])
        self.root.minsize(640, 480)
        self._build_ui()
        self._place_window()
        self.root.deiconify()

    def _place_window(self) -> None:
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        scale = float(self.root.tk.call("tk", "scaling"))
        w = min(max(820, int(552 * scale)), max(640, sw - 64))
        self._fit_layout(w)
        self.root.update_idletasks()
        content = self.header.winfo_reqheight() + self.body.winfo_reqheight()
        h = min(max(content + 6, 500), max(480, sh - 110))
        self.root.geometry(f"{w}x{h}+{max(16, (sw - w) // 2)}+{max(16, (sh - h) // 2)}")

    def _build_ui(self) -> None:
        tk, ttk = self._tk, self._ttk

        self.header = tk.Canvas(self.root, height=88, highlightthickness=0, bd=0, bg="#080d16")
        self.header.pack(fill="x", side="top")
        self.header.bind("<Configure>", lambda e: _draw_header(self.header, e.width, e.height))

        outer = tk.Frame(self.root, bg=PALETTE["bg"])
        outer.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(outer, bg=PALETTE["bg"], highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)

        self.body = tk.Frame(self.canvas, bg=PALETTE["bg"], padx=22, pady=14)
        self._body_window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        if any(spec.required and not self.statuses[spec.key][0] for spec in ALL_ACTIONS):
            warn = tk.Frame(self.body, bg=PALETTE["warn_bg"], highlightbackground=PALETTE["warn_border"],
                            highlightthickness=1, padx=14, pady=10)
            warn.pack(fill="x", pady=(0, 14))
            lbl = tk.Label(warn, text=MISSING_CORE_WARNING, bg=PALETTE["warn_bg"], fg=PALETTE["warn_ink"],
                           font=("Segoe UI Semibold", 9), anchor="w", justify="left")
            lbl.pack(fill="x")
            self._wrap_labels.append((lbl, 90))

        self._build_action_card(PRIMARY_ACTION, primary=True)

        tk.Label(self.body, text=OTHER_MODES_HEADING, bg=PALETTE["bg"], fg=PALETTE["muted"],
                 font=("Segoe UI Semibold", 10), anchor="w").pack(fill="x", pady=(9, 6))
        for spec in SECONDARY_ACTIONS:
            self._build_action_card(spec, primary=False)

        guide_box = tk.Frame(self.body, bg=PALETTE["subtle"], highlightbackground=PALETTE["border"],
                             highlightthickness=1, padx=16, pady=8)
        guide_box.pack(fill="x", pady=(2, 8))
        for idx, line in enumerate(GUIDANCE_LINES):
            lbl = tk.Label(guide_box, text=line, bg=PALETTE["subtle"], fg=PALETTE["muted"],
                           font=("Segoe UI", 9), anchor="w", justify="left")
            lbl.pack(fill="x", pady=(0 if idx == 0 else 3, 0))
            self._wrap_labels.append((lbl, 96))

        self.status_frame = tk.Frame(self.body, bg=PALETTE["surface"], highlightbackground=PALETTE["border"],
                                     highlightthickness=1, padx=14, pady=8)
        self.status_frame.pack(fill="x", pady=(0, 6))
        ready = READY_STATUS if all(ok for ok, _ in self.statuses.values()) else "Unavailable items are disabled."
        self.status_label = tk.Label(self.status_frame, text=ready, bg=PALETTE["surface"],
                                     fg=PALETTE["muted"], font=("Segoe UI", 9), anchor="w", justify="left")
        self.status_label.pack(fill="x")
        self._wrap_labels.append((self.status_label, 96))

        footer = tk.Frame(self.body, bg=PALETTE["bg"])
        footer.pack(fill="x")
        self._footer_buttons = []
        for spec in FOOTER_ACTIONS:
            available = self.statuses[spec.key][0]
            btn = _make_button(
                tk, footer, text=spec.button_text, command=lambda k=spec.key: self._handle_launch(k),
                bg=PALETTE["bg"], fg=PALETTE["accent"], hover_bg=PALETTE["accent_soft"],
                active_bg=PALETTE["accent_soft"], active_fg=PALETTE["accent_ink"],
                focus_ring=PALETTE["accent"], outer_bg=PALETTE["bg"],
                font=("Segoe UI Semibold", 9), padx=10, pady=5, enabled=available,
            )
            self._footer_buttons.append(btn)
            btn.bind("<FocusIn>", self._reveal_button)

    def _build_action_card(self, spec: ActionSpec, *, primary: bool) -> None:
        tk = self._tk
        available = self.statuses[spec.key][0]
        card = tk.Frame(
            self.body, bg=PALETTE["surface"],
            highlightbackground=PALETTE["border_strong"] if primary else PALETTE["border"],
            highlightthickness=1, padx=16, pady=12 if primary else 9,
        )
        card.pack(fill="x", pady=(0, 0 if primary else 8))

        left = tk.Frame(card, bg=PALETTE["surface"])
        title_row = tk.Frame(left, bg=PALETTE["surface"])
        title_row.pack(fill="x")

        tk.Label(
            title_row, text=spec.label, bg=PALETTE["surface"],
            fg=PALETTE["ink"] if available else PALETTE["faint"],
            font=("Segoe UI Semibold", 13 if primary else 11), anchor="w",
        ).pack(side="left")

        if spec.tag:
            tk.Label(
                title_row, text=spec.tag,
                bg=PALETTE["accent_soft"] if primary else PALETTE["subtle"],
                fg=PALETTE["accent_ink"] if primary else PALETTE["muted"],
                font=("Segoe UI Semibold" if primary else "Segoe UI", 8),
                padx=8 if primary else 7, pady=2 if primary else 1,
            ).pack(side="left", padx=(10 if primary else 8, 0))

        desc = tk.Label(
            left, text=spec.summary, bg=PALETTE["surface"],
            fg=PALETTE["muted"] if available else PALETTE["faint"],
            font=("Segoe UI", 10 if primary else 9), anchor="w", justify="left",
        )
        desc.pack(fill="x", pady=(6 if primary else 4, 0))

        if primary:
            btn = _make_button(
                tk, card, text=spec.button_text, command=lambda k=spec.key: self._handle_launch(k),
                bg=PALETTE["accent"], fg="#ffffff", hover_bg=PALETTE["accent_hover"],
                active_bg=PALETTE["accent_active"], active_fg="#ffffff",
                focus_ring=PALETTE["accent_active"], outer_bg=PALETTE["surface"],
                font=("Segoe UI Semibold", 9), padx=14, pady=9, enabled=available, width=16,
            )
            btn.pack(side="right", padx=(16, 0), anchor="center")
            if available:
                btn.focus_set()
        else:
            border = tk.Frame(card, bg=PALETTE["border_strong"] if available else PALETTE["border"], padx=1, pady=1)
            border.pack(side="right", padx=(16, 0), anchor="center")
            btn = _make_button(
                tk, border, text=spec.button_text, command=lambda k=spec.key: self._handle_launch(k),
                bg=PALETTE["surface"], fg=PALETTE["ink"], hover_bg=PALETTE["button_hover"],
                active_bg=PALETTE["accent_soft"], active_fg=PALETTE["accent_ink"],
                focus_ring=PALETTE["accent"], outer_bg=PALETTE["surface"],
                font=("Segoe UI Semibold", 9), padx=14, pady=7, enabled=available, width=16,
            )
            btn.pack()
        left.pack(side="left", fill="x", expand=True)
        self._wrap_labels.append((desc, 106 + btn.winfo_reqwidth()))
        btn.bind("<FocusIn>", self._reveal_button)

    def _reveal_button(self, event) -> None:
        if not self.scrollbar.winfo_ismapped():
            return
        button = event.widget
        top = button.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + button.winfo_height()
        view = self.canvas.winfo_height()
        delta = min(0, top - 12) or max(0, bottom + 12 - view)
        if delta:
            self.canvas.yview_moveto((self.canvas.canvasy(0) + delta) / max(1, self.body.winfo_height()))

    def _set_status(self, message: str, *, tone: str = "neutral") -> None:
        styles = {
            "ok": (PALETTE["ok_bg"], PALETTE["ok_border"], PALETTE["ok_ink"]),
            "warn": (PALETTE["warn_bg"], PALETTE["warn_border"], PALETTE["warn_ink"]),
            "neutral": (PALETTE["surface"], PALETTE["border"], PALETTE["muted"]),
        }
        bg, border, fg = styles[tone]
        self.status_frame.configure(bg=bg, highlightbackground=border)
        self.status_label.configure(text=message, bg=bg, fg=fg)

    def _handle_launch(self, action_key: str) -> None:
        spec = ACTIONS_BY_KEY.get(action_key)
        try:
            launch_action(self.release_root, action_key)
        except MissingTargetError:
            name = spec.label if spec else "The selected item"
            self._set_status(f"{name} is not included in this release folder.", tone="warn")
        except LauncherError as exc:
            self._set_status(str(exc), tone="warn")
        else:
            if spec is not None:
                self._set_status(f"Opened {spec.label}.", tone="ok")

    def _schedule_scrollbar_check(self) -> None:
        if self._scroll_job is None:
            self._scroll_job = self.root.after_idle(self._update_scrollbar_visibility)

    def _on_body_configure(self, _event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._schedule_scrollbar_check()

    def _on_canvas_configure(self, event) -> None:
        self._fit_layout(event.width)
        self._schedule_scrollbar_check()

    def _fit_layout(self, width: int) -> None:
        self.canvas.itemconfigure(self._body_window, width=width)
        for label, margin in self._wrap_labels:
            label.configure(wraplength=max(200, width - margin))
        buttons = self._footer_buttons
        columns = 4 if sum(b.winfo_reqwidth() for b in buttons) + 68 <= width else 2
        for i, button in enumerate(buttons):
            button.master.columnconfigure(i, weight=int(i < columns), uniform="links" if i < columns else "")
            button.grid(row=i // columns, column=i % columns, sticky="ew")

    def _update_scrollbar_visibility(self) -> None:
        self._scroll_job = None
        bbox = self.canvas.bbox("all")
        view_h = self.canvas.winfo_height()
        if not bbox or view_h <= 1:
            return
        content_h = bbox[3] - bbox[1]
        if content_h > view_h + 4 and not self.scrollbar.winfo_ismapped():
            self.scrollbar.pack(side="right", fill="y")
        elif content_h < view_h - 4:
            if self.scrollbar.winfo_ismapped():
                self.scrollbar.pack_forget()
            self.canvas.yview_moveto(0.0)

    def _on_mousewheel(self, event) -> None:
        if self.scrollbar.winfo_ismapped():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def run(self) -> None:
        self.root.mainloop()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    try:
        check_no_extra_args(args)
    except LauncherError:
        return 2

    try:
        require_windows()
    except LauncherError:
        return 1

    try:
        release_root = resolve_release_root(Path(__file__))
    except LauncherError as exc:
        _show_error_window(str(exc))
        return 1

    LauncherApp(release_root).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
