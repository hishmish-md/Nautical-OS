"""Safe unprivileged process launching for Nautical Live utilities and installer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import threading
from typing import Sequence

INSTALLER_BINARY = "/usr/bin/nautical-install"


@dataclass(frozen=True)
class LaunchResult:
    ok: bool
    message: str


def _resolve_executable(command: str) -> str | None:
    if os.path.sep in command or "/" in command:
        path = Path(command)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
        return None
    return shutil.which(command)


def launch_detached(
    argv: Sequence[str],
    *,
    friendly_name: str,
) -> LaunchResult:
    """Spawn a user-space command detached without privilege escalation."""
    if not argv:
        return LaunchResult(False, f"No command configured for {friendly_name}.")

    resolved = _resolve_executable(argv[0])
    if not resolved:
        return LaunchResult(
            False,
            f"{friendly_name} could not be launched because '{argv[0]}' was not found.",
        )

    try:
        subprocess.Popen(
            [resolved, *argv[1:]],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError as exc:
        return LaunchResult(False, f"Could not start {friendly_name}: {exc}")

    return LaunchResult(True, f"Launched {friendly_name}.")


def format_installer_exit(returncode: int, stdout: str = "", stderr: str = "") -> LaunchResult:
    """Turn an installer exit status and captured output into a clear user message."""
    if returncode == 0:
        return LaunchResult(True, "Nautical Installer exited normally.")

    raw = (stderr or stdout or "").strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    detail = " ".join(lines)
    if detail.startswith("Could not launch Nautical:"):
        detail = detail.split(":", 1)[1].strip()

    lower = detail.lower()
    if "a password is required" in lower or "not allowed to execute" in lower:
        return LaunchResult(
            False,
            "Nautical Installer could not start: the live session installer permission rule "
            "is missing or inactive. No disks were changed.",
        )

    if detail:
        if len(detail) > 280:
            detail = detail[:277].rstrip() + "..."
        if "no disk" not in lower and "not changed" not in lower:
            detail = f"{detail} No disks were changed."
        return LaunchResult(False, f"Installer stopped (exit {returncode}): {detail}")

    return LaunchResult(
        False,
        f"Nautical Installer exited with status {returncode}. "
        "Open Terminal (Alt+T or Super+Enter) and run /usr/bin/nautical-install to inspect details.",
    )


def launch_installer(
    *,
    binary: str = INSTALLER_BINARY,
    on_exit: Callable[[LaunchResult], None] | None = None,
) -> tuple[LaunchResult, subprocess.Popen[str] | None]:
    """Launch /usr/bin/nautical-install with zero arguments as the current live user.

    If on_exit is provided, a daemon thread waits for the process and reports
    captured stderr/exit status via on_exit without blocking the GTK main loop.
    """
    resolved = _resolve_executable(binary)
    if not resolved:
        return (
            LaunchResult(
                False,
                f"Nautical Installer was not found at '{binary}'. "
                "Verify that the installer overlay is included in this live image.",
            ),
            None,
        )

    try:
        proc = subprocess.Popen(
            [resolved],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            close_fds=True,
            start_new_session=True,
        )
    except OSError as exc:
        return (
            LaunchResult(False, f"Could not start Nautical Installer: {exc}"),
            None,
        )

    if on_exit is not None:
        def _watch() -> None:
            try:
                stdout, stderr = proc.communicate()
                code = proc.returncode if proc.returncode is not None else 1
                result = format_installer_exit(code, stdout or "", stderr or "")
            except OSError as exc:
                result = LaunchResult(False, f"Installer monitor error: {exc}")
            on_exit(result)

        threading.Thread(
            target=_watch,
            name="nautical-install-watch",
            daemon=True,
        ).start()

    return (
        LaunchResult(True, "Starting Nautical Installer…"),
        proc,
    )


def launch_terminal() -> LaunchResult:
    """Launch xterm as the live user."""
    return launch_detached(["xterm"], friendly_name="Terminal (xterm)")


def launch_file_manager() -> LaunchResult:
    """Launch Thunar file manager as the live user."""
    return launch_detached(["thunar"], friendly_name="File Manager (Thunar)")


def launch_network_editor() -> LaunchResult:
    """Launch NetworkManager connection editor as the live user."""
    return launch_detached(
        ["nm-connection-editor"],
        friendly_name="Network Connections",
    )


def trigger_power_action(action: str) -> LaunchResult:
    """Request reboot or poweroff via unprivileged systemd-logind (systemctl)."""
    if action not in ("reboot", "poweroff"):
        return LaunchResult(False, f"Unsupported power action: {action}")

    label = "Restart" if action == "reboot" else "Power Off"
    resolved = _resolve_executable("systemctl")
    if not resolved:
        return LaunchResult(
            False,
            f"Cannot {label.lower()}: 'systemctl' is not available in this session.",
        )

    try:
        proc = subprocess.run(
            [resolved, action],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return LaunchResult(False, f"Could not {label.lower()}: {exc}")

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        if detail:
            return LaunchResult(False, f"{label} request was declined: {detail}")
        return LaunchResult(False, f"{label} request exited with status {proc.returncode}.")

    return LaunchResult(True, f"{label} initiated.")
