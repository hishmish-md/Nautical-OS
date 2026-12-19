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
    except OSError:
        return LaunchResult(False, f"Could not start {friendly_name}. Check the live image.")

    return LaunchResult(True, f"Launched {friendly_name}.")


# Only fixed launcher diagnostics may select a hint. Never echo installer
# output, paths, exception strings or user entries into the Welcome window.
_LAUNCH_HINTS = {
    "sudo: a password is required":
        "The live installer permission is unavailable. Boot the verified ISO again.",
    "Could not launch Nautical: No eligible internal disk was found.":
        "No eligible internal disk was found. Check System Check for drive capacity, status, and disk IDs.",
    "Could not launch Nautical: Nautical needs 64-bit UEFI. Boot the live image in UEFI mode.":
        "Boot the verified image in 64-bit UEFI mode.",
    "Could not launch Nautical: Another installer is already running.":
        "Another installer is already running. Return to that window.",
    "Could not launch Nautical: This image contains only the live desktop. Use the Desktop or Complete image to install Nautical.":
        "Use a verified Desktop or Complete image to install Nautical.",
}
_DISK_WARNING = "If you confirmed installation, the target may be partially written. Check it before retrying."


def format_installer_exit(returncode: int, stdout: str = "", stderr: str = "") -> LaunchResult:
    """Translate an exit status without inferring whether the disk changed."""
    if returncode == 0:
        return LaunchResult(True, "Installer closed.")
    first_line = stderr[:256].partition("\n")[0].rstrip("\r")
    if returncode == 1 and not stdout and first_line in _LAUNCH_HINTS:
        return LaunchResult(False, _LAUNCH_HINTS[first_line])
    return LaunchResult(False, f"Installer stopped (exit {returncode}). {_DISK_WARNING} See Handbook → Troubleshooting.")


def launch_installer(
    *,
    binary: str = INSTALLER_BINARY,
    on_exit: Callable[[LaunchResult], None] | None = None,
) -> tuple[LaunchResult, subprocess.Popen[bytes] | None]:
    """Launch /usr/bin/nautical-install with zero arguments as the current live user.

    A daemon thread can report a fixed status message without blocking GTK.
    """
    resolved = _resolve_executable(binary)
    if not resolved:
        return (
            LaunchResult(
                False,
                "Installer launcher unavailable. Boot a verified Desktop or Complete image.",
            ),
            None,
        )

    try:
        proc = subprocess.Popen(
            [resolved],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE if on_exit is not None else subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError:
        return (
            LaunchResult(False, "Could not start the installer. Check the live image."),
            None,
        )

    if on_exit is not None:
        def _watch() -> None:
            try:
                # Drain without retaining the privileged process log. Calamares
                # output can be large and is not guaranteed to be valid UTF-8.
                assert proc.stderr is not None
                with proc.stderr as errors:
                    line = errors.readline(256).rstrip(b"\r\n").decode("ascii", "replace")
                    while errors.read(65536):
                        pass
                result = format_installer_exit(proc.wait(), stderr=line)
            except OSError:
                result = LaunchResult(False, f"Installer status unavailable. Check its window. {_DISK_WARNING}")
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
        return LaunchResult(False, "Unsupported power action.")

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
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return LaunchResult(False, f"Could not confirm the {label.lower()} request.")

    if proc.returncode != 0:
        return LaunchResult(False, f"{label} request failed. Check session permissions.")

    return LaunchResult(True, f"{label} initiated.")
