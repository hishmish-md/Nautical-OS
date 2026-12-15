"""Read-only hardware and installation media preflight checks for Nautical Live.

These checks describe visible files and devices. The installer independently
verifies selected signatures, payload digests and target eligibility.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
from typing import Literal

StatusLevel = Literal["ok", "warn", "error", "info"]
MediaMode = Literal["complete", "desktop", "live-only"]

DEFAULT_MEDIA_ROOT = Path("/run/archiso/bootmnt/nautical")
SYSTEM_IMAGE = "x86_64/target.sfs"
RUNTIME_IMAGE = "runtime/runtime.sfs"
INSTALLER_PATH = Path("/usr/bin/nautical-install")
IGNORED_BLOCK_PREFIXES = ("loop", "ram", "zram", "sr", "dm-", "md", "fd")
WEIGHT_EXTENSIONS = (".gguf", ".safetensors", ".bin", ".pt")
MAX_MANIFEST_BYTES = 8 * 1024**2
MAX_MODEL_META_BYTES = 256 * 1024
SHA256_LINE_RE = re.compile(r"([a-fA-F0-9]{64}) [ *]([^\x00-\x1f\\]+)")
SECURE_BOOT_VAR = "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"


def format_bytes(num_bytes: int) -> str:
    """Format a byte count using binary IEC units."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    units = ("KiB", "MiB", "GiB", "TiB")
    value = float(num_bytes)
    for unit in units:
        value /= 1024.0
        if value < 1024.0 or unit == units[-1]:
            if value >= 100.0:
                return f"{value:.0f} {unit}"
            return f"{value:.1f} {unit}"
    return f"{num_bytes} B"


@dataclass(frozen=True)
class FirmwareInfo:
    is_uefi: bool
    bitness: int | None
    secure_boot_enabled: bool | None
    status: StatusLevel
    label: str
    detail: str


@dataclass(frozen=True)
class MemoryInfo:
    total_bytes: int | None
    available_bytes: int | None
    status: StatusLevel
    label: str
    detail: str


@dataclass(frozen=True)
class ModelProfileInfo:
    key: str
    title: str
    path: str
    exists: bool
    available: bool
    file_count: int
    total_bytes: int
    status: StatusLevel
    summary: str
    disclosure: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class MediaPayloadInfo:
    media_root: str
    system_ready: bool
    system_size_bytes: int
    system_detail: str
    runtime_ready: bool
    runtime_size_bytes: int
    runtime_detail: str
    mode: MediaMode
    mode_label: str


@dataclass(frozen=True)
class DiskDeviceInfo:
    name: str
    size_bytes: int
    size_human: str
    model: str
    removable: bool | None
    partition_count: int | None

    def summary(self) -> str:
        # A fixed USB bridge may report removable=0. Only the installer can
        # determine transport, signatures, active use and target eligibility.
        details = []
        if self.removable:
            details.append("removable")
        if self.partition_count is None:
            details.append("partition count unknown")
        elif self.partition_count == 0:
            details.append("no partitions detected")
        else:
            count = self.partition_count
            details.append(f"{count} partition{'s' if count != 1 else ''}")
        return f"/dev/{self.name} · {self.size_human} · {self.model} ({', '.join(details)})"


@dataclass(frozen=True)
class SystemInfo:
    kernel: str
    arch: str
    cpu_model: str
    cpu_cores: int | None
    session_type: str
    installer_path: str
    installer_ready: bool


@dataclass(frozen=True)
class PreflightReport:
    firmware: FirmwareInfo
    memory: MemoryInfo
    media: MediaPayloadInfo
    model_profiles: tuple[ModelProfileInfo, ...]
    disks: tuple[DiskDeviceInfo, ...]
    system: SystemInfo
    collected_at: str

    @property
    def available_profile_names(self) -> list[str]:
        return [profile.title for profile in self.model_profiles if profile.available]

    def profiles_summary(self) -> str:
        if not self.media.system_ready:
            return "System image missing or invalid"
        names = self.available_profile_names
        if names:
            return ", ".join(names) + " (+ No model)"
        return "No bundled model detected"

    def compact_status_line(self) -> str:
        parts = [self.firmware.label, self.memory.label]
        if not self.media.system_ready:
            parts.append("System image unavailable")
        elif self.available_profile_names:
            parts.append("Models: " + " / ".join(self.available_profile_names))
        else:
            parts.append("No bundled model detected")
        return "  ·  ".join(parts)


def probe_firmware(efi_dir: Path | None = None) -> FirmwareInfo:
    """Inspect /sys/firmware/efi matching disk_guard.check_firmware() read-only."""
    path = efi_dir or Path("/sys/firmware/efi")
    if not path.is_dir():
        return FirmwareInfo(
            is_uefi=False,
            bitness=None,
            secure_boot_enabled=None,
            status="error",
            label="Legacy BIOS",
            detail=(
                "64-bit UEFI firmware was not detected (/sys/firmware/efi is absent). "
                "Reboot in 64-bit UEFI mode before installing Nautical."
            ),
        )

    bitness: int | None = None
    size_file = path / "fw_platform_size"
    try:
        raw = size_file.read_text(encoding="utf-8", errors="ignore").strip()
        if raw.isdigit():
            bitness = int(raw)
    except OSError:
        bitness = None

    if bitness != 64:
        label = f"UEFI ({bitness}-bit)" if bitness else "UEFI (unknown width)"
        return FirmwareInfo(
            is_uefi=True,
            bitness=bitness,
            secure_boot_enabled=None,
            status="error",
            label=label,
            detail="Nautical requires 64-bit UEFI firmware. Boot the live image in 64-bit UEFI mode.",
        )

    efivars = path / "efivars"
    if not efivars.is_dir():
        return FirmwareInfo(
            is_uefi=True,
            bitness=64,
            secure_boot_enabled=None,
            status="error",
            label="UEFI (64-bit)",
            detail="The required UEFI variable interface is unavailable. Installation cannot proceed.",
        )

    sb_flag = efivars / SECURE_BOOT_VAR
    secure_boot_enabled: bool | None = None
    if sb_flag.exists():
        try:
            data = sb_flag.read_bytes()
            if len(data) == 5 and data[4] in (0, 1):
                secure_boot_enabled = bool(data[4])
        except OSError:
            secure_boot_enabled = None

    if secure_boot_enabled is None:
        return FirmwareInfo(
            is_uefi=True,
            bitness=64,
            secure_boot_enabled=None,
            status="warn",
            label="UEFI (Secure Boot unknown)",
            detail="Some VMs omit this setting. Confirm Secure Boot is off before installing.",
        )

    if secure_boot_enabled:
        return FirmwareInfo(
            is_uefi=True,
            bitness=64,
            secure_boot_enabled=True,
            status="error",
            label="UEFI (Secure Boot On)",
            detail=(
                "Nautical requires Secure Boot off. If another system needs it, use a VM."
            ),
        )

    return FirmwareInfo(
        is_uefi=True,
        bitness=64,
        secure_boot_enabled=secure_boot_enabled,
        status="ok",
        label="UEFI (64-bit)",
        detail=(
            "Secure Boot is off. After installation, choose the target disk in the one-time firmware menu."
        ),
    )


def probe_memory(meminfo_path: Path | None = None) -> MemoryInfo:
    """Read real system memory totals from /proc/meminfo."""
    path = meminfo_path or Path("/proc/meminfo")
    total_kib: int | None = None
    avail_kib: int | None = None

    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    total_kib = int(parts[1])
            elif line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    avail_kib = int(parts[1])
    except OSError:
        return MemoryInfo(
            total_bytes=None,
            available_bytes=None,
            status="warn",
            label="RAM unavailable",
            detail="Could not read /proc/meminfo on this system.",
        )

    if total_kib is None:
        return MemoryInfo(
            total_bytes=None,
            available_bytes=None,
            status="warn",
            label="RAM unavailable",
            detail="MemTotal was not found in /proc/meminfo.",
        )

    total_bytes = total_kib * 1024
    avail_bytes = avail_kib * 1024 if avail_kib is not None else None
    total_gib = total_bytes / (1024**3)
    label = f"{format_bytes(total_bytes)} RAM"

    avail_note = ""
    if avail_bytes is not None:
        avail_note = f" ({format_bytes(avail_bytes)} currently available)"

    status: StatusLevel = "warn" if total_gib < 4.0 else "ok"
    detail = f"{format_bytes(total_bytes)} detected{avail_note}. "
    detail += ("Memory is limited. Choose No model." if total_gib < 4.0
               else "Model performance also depends on the workload. Check GPU memory separately.")

    return MemoryInfo(
        total_bytes=total_bytes,
        available_bytes=avail_bytes,
        status=status,
        label=label,
        detail=detail,
    )


def _parse_manifest(path: Path) -> dict[str, str]:
    """Validate a .sha256 manifest file identically to nautical-installer/media.py."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or invalid checksum file {path.name}.")
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError(f"Checksum file {path.name} exceeds size limit.")

    hashes: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = SHA256_LINE_RE.fullmatch(line)
        if not match:
            raise ValueError(f"Invalid SHA-256 entry in {path.name}.")
        digest, name = match.groups()
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError(f"Unsafe path in {path.name}.")
        key = str(relative)
        if key in hashes:
            raise ValueError(f"Duplicate path in {path.name}.")
        hashes[key] = digest.lower()

    if not hashes:
        raise ValueError(f"Empty checksum file {path.name}.")
    return hashes


def _check_regular_file(media_root: Path, rel_posix: str, *, allow_empty: bool) -> int:
    """Verify a regular non-symlink file inside media_root and return its size."""
    path = media_root / Path(*PurePosixPath(rel_posix).parts)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or redirected payload file {rel_posix}.")
    expected_resolved = media_root.resolve() / Path(*PurePosixPath(rel_posix).parts)
    if path.resolve() != expected_resolved:
        raise ValueError(f"Redirected payload path {rel_posix}.")
    size = path.stat().st_size
    if size <= 0 and not allow_empty:
        raise ValueError(f"Empty image {rel_posix}.")
    return size


def _probe_squashfs_image(media_root: Path, image_rel: str) -> tuple[bool, int, str]:
    """Check an image (.sfs) and its companion .sha256 manifest without hashing."""
    sha_path = media_root / Path(*(PurePosixPath(image_rel + ".sha256").parts))
    try:
        sums = _parse_manifest(sha_path)
        image_name = PurePosixPath(image_rel).name
        if len(sums) != 1 or image_name not in sums:
            raise ValueError(f"Invalid checksum manifest for {image_rel}.")
        size = _check_regular_file(media_root, image_rel, allow_empty=False)
        return True, size, f"File and checksum list found ({format_bytes(size)})"
    except (OSError, ValueError):
        return False, 0, "Image or checksum list missing or invalid"


def _read_full_model_disclosure(media_root: Path) -> tuple[str, str | None]:
    """Inspect models/full/nautical-model.json matching media.profile_item()."""
    metadata = media_root / "models" / "full" / "nautical-model.json"
    if not metadata.exists() and not metadata.is_symlink():
        return "Full", None
    if metadata.is_symlink() or not metadata.is_file():
        raise ValueError("Invalid Full model metadata.")
    if metadata.stat().st_size > MAX_MODEL_META_BYTES:
        raise ValueError("Invalid Full model metadata.")
    record = json.loads(metadata.read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError("Invalid Full model metadata.")
    if record.get("fine_tuned") is False:
        return (
            "Full · Qwen 7B",
            "Upstream Qwen 7B Instruct, not fine-tuned for Nautical.",
        )
    return "Full", None


def _probe_single_profile(
    media_root: Path,
    profile: str,
    *,
    system_ready: bool,
    runtime_ready: bool,
) -> ModelProfileInfo:
    """Validate a model profile structurally, matching media.describe()."""
    default_title = "Light" if profile == "light" else "Full"
    folder = media_root / "models"
    directory = folder / profile
    gguf = folder / f"{profile}.gguf"
    manifest_path = folder / f"{profile}.sha256"
    exists = directory.exists() or gguf.exists() or manifest_path.exists()

    if not system_ready:
        return ModelProfileInfo(
            key=profile,
            title=default_title,
            path=str(directory),
            exists=exists,
            available=False,
            file_count=0,
            total_bytes=0,
            status="info",
            summary="System image unavailable",
            reason="System image x86_64/target.sfs is missing or invalid.",
        )

    if not runtime_ready:
        return ModelProfileInfo(
            key=profile,
            title=default_title,
            path=str(directory),
            exists=exists,
            available=False,
            file_count=0,
            total_bytes=0,
            status="info",
            summary="Model runtime unavailable",
            reason="Local AI runtime image runtime/runtime.sfs is missing or invalid.",
        )

    try:
        models = _parse_manifest(manifest_path)
        for name in models:
            if not (name.startswith(profile + "/") or name == profile + ".gguf"):
                raise ValueError("Model checksums contain files from a different profile.")

        expected: set[str] = set()
        if directory.exists() or directory.is_symlink():
            if directory.is_symlink() or not directory.is_dir():
                raise ValueError("Invalid model directory.")
            for item in directory.rglob("*"):
                if item.is_symlink():
                    raise ValueError("Model payloads must contain regular files.")
                if not item.is_dir():
                    expected.add(item.relative_to(folder).as_posix())
        if gguf.exists() or gguf.is_symlink():
            if gguf.is_symlink():
                raise ValueError("Model payloads must contain regular files.")
            expected.add(gguf.name)

        if expected != set(models.keys()):
            raise ValueError(f"The {profile} model is incomplete or has unlisted files.")
        if not any(name.endswith(WEIGHT_EXTENSIONS) for name in expected):
            raise ValueError(f"The {profile} model has no weights.")

        total_bytes = 0
        for name in models:
            total_bytes += _check_regular_file(
                media_root,
                "models/" + name,
                allow_empty=True,
            )

        title = default_title
        disclosure: str | None = None
        if profile == "full":
            title, disclosure = _read_full_model_disclosure(media_root)

        file_count = len(models)
        noun = "file" if file_count == 1 else "files"
        summary = f"Found {file_count} {noun} ({format_bytes(total_bytes)})"
        return ModelProfileInfo(
            key=profile,
            title=title,
            path=str(directory),
            exists=True,
            available=True,
            file_count=file_count,
            total_bytes=total_bytes,
            status="ok",
            summary=summary,
            disclosure=disclosure,
        )
    except (OSError, ValueError) as exc:
        reason = str(exc)
        summary = "Not present on media" if not exists else "Check model files and checksum list"
        return ModelProfileInfo(
            key=profile,
            title=default_title,
            path=str(directory),
            exists=exists,
            available=False,
            file_count=0,
            total_bytes=0,
            status="warn" if exists else "info",
            summary=summary,
            reason=reason,
        )


def probe_media_payload(
    media_root: Path | None = None,
) -> tuple[MediaPayloadInfo, tuple[ModelProfileInfo, ...]]:
    """Inspect /run/archiso/bootmnt/nautical strictly without hashing payloads."""
    if media_root is None:
        env_media = os.environ.get("NAUTICAL_MEDIA_DIR", "").strip()
        media_root = Path(env_media) if env_media else DEFAULT_MEDIA_ROOT

    system_ready, system_size, system_detail = _probe_squashfs_image(media_root, SYSTEM_IMAGE)
    runtime_ready, runtime_size, runtime_detail = _probe_squashfs_image(media_root, RUNTIME_IMAGE)

    profiles = tuple(
        _probe_single_profile(
            media_root,
            key,
            system_ready=system_ready,
            runtime_ready=runtime_ready,
        )
        for key in ("light", "full")
    )

    if not system_ready:
        mode: MediaMode = "live-only"
        mode_label = "System image unavailable"
    elif any(p.available for p in profiles):
        mode = "complete"
        mode_label = "Model files found"
    else:
        mode = "desktop"
        mode_label = "System image found"

    payload = MediaPayloadInfo(
        media_root=str(media_root),
        system_ready=system_ready,
        system_size_bytes=system_size,
        system_detail=system_detail,
        runtime_ready=runtime_ready,
        runtime_size_bytes=runtime_size,
        runtime_detail=runtime_detail,
        mode=mode,
        mode_label=mode_label,
    )
    return payload, profiles


def probe_disks(sys_block: Path | None = None) -> tuple[DiskDeviceInfo, ...]:
    """Read-only enumeration of block devices via /sys/block (no mutations or elevation)."""
    root = sys_block or Path("/sys/block")
    if not root.is_dir():
        return ()

    devices: list[DiskDeviceInfo] = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return ()

    for entry in entries:
        name = entry.name
        if name.startswith(IGNORED_BLOCK_PREFIXES):
            continue

        try:
            sectors_text = (entry / "size").read_text(encoding="utf-8", errors="ignore").strip()
            sectors = int(sectors_text) if sectors_text.isdigit() else 0
        except OSError:
            sectors = 0

        if sectors <= 0:
            continue

        size_bytes = sectors * 512
        removable = None
        try:
            rem_text = (entry / "removable").read_text(encoding="utf-8", errors="ignore").strip()
            if rem_text in ("0", "1"):
                removable = rem_text == "1"
        except OSError:
            pass

        model = ""
        for model_rel in ("device/model", "device/name"):
            model_path = entry / model_rel
            try:
                if model_path.is_file():
                    model = " ".join(model_path.read_text(encoding="utf-8", errors="ignore").split())
                    if model:
                        break
            except OSError:
                continue

        partition_count: int | None = 0
        try:
            for child in entry.iterdir():
                if child.is_dir() and child.name.startswith(name) and (child / "partition").is_file():
                    partition_count += 1
        except OSError:
            partition_count = None

        devices.append(
            DiskDeviceInfo(
                name=name,
                size_bytes=size_bytes,
                size_human=format_bytes(size_bytes),
                model=model[:80] if model and model.isprintable() else "Storage device",
                removable=removable,
                partition_count=partition_count,
            )
        )

    return tuple(devices)


def _read_cpu_model(cpuinfo_path: Path | None = None) -> str:
    path = cpuinfo_path or Path("/proc/cpuinfo")
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            key = key.strip().lower()
            if key in ("model name", "hardware", "processor model"):
                cleaned = " ".join(val.strip().split())
                if cleaned:
                    return cleaned
    except OSError:
        pass
    return platform.processor() or "Unknown processor"


def probe_system(installer_path: Path | None = None) -> SystemInfo:
    """Gather basic read-only system and installer availability metadata."""
    target = installer_path or INSTALLER_PATH
    installer_ready = target.is_file() and os.access(target, os.X_OK)

    session = os.environ.get("XDG_SESSION_TYPE", "").strip()
    if not session:
        if os.environ.get("WAYLAND_DISPLAY"):
            session = "wayland"
        elif os.environ.get("DISPLAY"):
            session = "x11"
        else:
            session = "unknown"

    return SystemInfo(
        kernel=platform.release() or "Unknown",
        arch=platform.machine() or "Unknown",
        cpu_model=_read_cpu_model(),
        cpu_cores=os.cpu_count(),
        session_type=session,
        installer_path=str(target),
        installer_ready=installer_ready,
    )


def collect_preflight(
    *,
    efi_dir: Path | None = None,
    meminfo_path: Path | None = None,
    media_root: Path | None = None,
    sys_block: Path | None = None,
    installer_path: Path | None = None,
) -> PreflightReport:
    """Run all read-only hardware and live media preflight checks."""
    media, profiles = probe_media_payload(media_root)
    return PreflightReport(
        firmware=probe_firmware(efi_dir),
        memory=probe_memory(meminfo_path),
        media=media,
        model_profiles=profiles,
        disks=probe_disks(sys_block),
        system=probe_system(installer_path),
        collected_at=datetime.now().strftime("%H:%M:%S"),
    )
