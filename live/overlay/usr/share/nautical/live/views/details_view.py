"""System Check / Preflight Details view for Nautical Live."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gtk, Pango

from ..handbook_data import ALONGSIDE_ONLY
from ..preflight import PreflightReport, StatusLevel

_PILL_TEXT: dict[StatusLevel, str] = {
    "ok": "Ready",
    "warn": "Notice",
    "error": "Required",
    "info": "Optional",
}


class DetailsView(Gtk.ScrolledWindow):
    """Read-only hardware, UEFI, RAM, storage, and payload inspection view."""

    def __init__(
        self,
        *,
        on_refresh: Callable[[], None],
        on_back: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_hexpand(True)
        self.set_vexpand(True)

        self._container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._container.add_css_class("page-body")
        self._container.set_hexpand(True)
        self.set_child(self._container)

        # Header row
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.set_hexpand(True)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_col.set_hexpand(True)

        title = Gtk.Label(label="System Check")
        title.add_css_class("page-title")
        title.set_xalign(0.0)
        title_col.append(title)

        self._subtitle = Gtk.Label(
            label="Read-only hardware and media check. The installer checks target eligibility separately."
        )
        self._subtitle.add_css_class("page-subtitle")
        self._subtitle.set_xalign(0.0)
        self._subtitle.set_wrap(True)
        self._subtitle.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title_col.append(self._subtitle)
        header.append(title_col)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_valign(Gtk.Align.CENTER)

        refresh_btn = Gtk.Button(label="Refresh")
        refresh_btn.add_css_class("tool-button")
        refresh_btn.set_tooltip_text("Re-run hardware and media payload checks (F5)")
        refresh_btn.connect("clicked", lambda _btn: on_refresh())
        actions.append(refresh_btn)

        back_btn = Gtk.Button(label="Back")
        back_btn.add_css_class("ghost-button")
        back_btn.set_tooltip_text("Return to Welcome (Ctrl+1 or Esc)")
        back_btn.connect("clicked", lambda _btn: on_back())
        actions.append(back_btn)

        header.append(actions)
        self._container.append(header)

        # Dynamic cards container
        self._cards_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._cards_box.set_hexpand(True)
        self._container.append(self._cards_box)

    def _clear_cards(self) -> None:
        child = self._cards_box.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._cards_box.remove(child)
            child = next_child

    @staticmethod
    def _make_pill(status: StatusLevel, text: str | None = None) -> Gtk.Label:
        pill = Gtk.Label(label=text or _PILL_TEXT.get(status, "Info"))
        pill.add_css_class("status-pill")
        pill.add_css_class(f"pill-{status}")
        pill.set_valign(Gtk.Align.CENTER)
        return pill

    def _make_card(
        self,
        *,
        kicker: str,
        value: str,
        detail: str,
        status: StatusLevel,
        pill_text: str | None = None,
    ) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("info-card")
        card.set_hexpand(True)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top.set_hexpand(True)

        k_label = Gtk.Label(label=kicker)
        k_label.add_css_class("info-card-title")
        k_label.set_xalign(0.0)
        k_label.set_hexpand(True)
        top.append(k_label)
        top.append(self._make_pill(status, pill_text))
        card.append(top)

        v_label = Gtk.Label(label=value)
        v_label.add_css_class("info-card-value")
        v_label.set_xalign(0.0)
        v_label.set_wrap(True)
        v_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        card.append(v_label)

        d_label = Gtk.Label(label=detail)
        d_label.add_css_class("info-card-detail")
        d_label.set_xalign(0.0)
        d_label.set_wrap(True)
        d_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        card.append(d_label)

        return card

    def update_preflight(self, report: PreflightReport) -> None:
        """Render the latest real preflight report."""
        self._subtitle.set_text(
            f"Read-only check at {report.collected_at}. The installer checks target eligibility separately."
        )
        self._clear_cards()

        # Row 1: Firmware + Memory side-by-side
        top_grid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        top_grid.set_hexpand(True)
        top_grid.set_homogeneous(True)

        fw_pill = "64-bit UEFI" if report.firmware.status == "ok" else "Check firmware"
        top_grid.append(
            self._make_card(
                kicker="FIRMWARE MODE",
                value=report.firmware.label,
                detail=report.firmware.detail,
                status=report.firmware.status,
                pill_text=fw_pill,
            )
        )
        top_grid.append(
            self._make_card(
                kicker="SYSTEM MEMORY",
                value=report.memory.label,
                detail=report.memory.detail,
                status=report.memory.status,
                pill_text="Detected" if report.memory.total_bytes else "Unavailable",
            )
        )
        self._cards_box.append(top_grid)

        # Row 2: Detected Storage & Disk IDs (read-only, full-width for clear disambiguation)
        storage_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        storage_card.add_css_class("info-card")
        storage_card.set_hexpand(True)

        s_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        s_title = Gtk.Label(label="DETECTED STORAGE & DISK IDS (READ-ONLY)")
        s_title.add_css_class("info-card-title")
        s_title.set_xalign(0.0)
        s_title.set_hexpand(True)
        s_head.append(s_title)
        s_head.append(self._make_pill("info", "Read-Only"))
        storage_card.append(s_head)

        if report.disks:
            s_count = Gtk.Label(
                label=f"{len(report.disks)} block device{'s' if len(report.disks) != 1 else ''} visible"
            )
            s_count.add_css_class("info-card-value")
            s_count.set_xalign(0.0)
            storage_card.append(s_count)

            for disk in report.disks[:8]:
                d_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                d_row.add_css_class("disk-row")
                d_row.set_hexpand(True)

                d_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                d_left.set_hexpand(True)

                d_headline = Gtk.Label(
                    label=f"{disk.device_path}  ·  {disk.size_human}  ·  {disk.model}"
                )
                d_headline.add_css_class("fact-title")
                d_headline.set_xalign(0.0)
                d_headline.set_wrap(True)
                d_headline.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                d_headline.set_selectable(True)
                d_left.append(d_headline)

                serial_str = disk.serial or "Unavailable"
                pci_str = disk.pci_address or "Unavailable"
                by_id_str = disk.disk_by_id_path or "Unavailable"
                d_meta = Gtk.Label(
                    label=(
                        f"Serial: {serial_str}  ·  PCI: {pci_str}\n"
                        f"Disk ID: {by_id_str}"
                    )
                )
                d_meta.add_css_class("mono-text")
                d_meta.set_xalign(0.0)
                d_meta.set_wrap(True)
                d_meta.set_wrap_mode(Pango.WrapMode.CHAR)
                d_meta.set_selectable(True)
                d_left.append(d_meta)

                d_row.append(d_left)

                pill_status: StatusLevel = "warn" if disk.removable else "info"
                d_row.append(self._make_pill(pill_status, disk.partition_status()))
                storage_card.append(d_row)

            if len(report.disks) > 8:
                more_label = Gtk.Label(
                    label=f"+ {len(report.disks) - 8} additional device(s)"
                )
                more_label.add_css_class("info-card-detail")
                more_label.set_xalign(0.0)
                storage_card.append(more_label)

            storage_note_text = (
                "Double-check the serial number, PCI address, and /dev/disk/by-id path before erasing any drive. "
                "Identical disk models can share the same capacity and name. A disk can contain data even when no partitions appear."
            )
        else:
            s_empty = Gtk.Label(label="No block devices enumerated")
            s_empty.add_css_class("info-card-value")
            s_empty.set_xalign(0.0)
            storage_card.append(s_empty)
            storage_note_text = (
                "No drive information was available. "
                "The installer selects from eligible internal disks (35 GiB minimum for Desktop). "
                "Verify the disk ID and serial number in the installer before erasing."
            )

        if ALONGSIDE_ONLY:
            storage_note_text = (
                "Check your Windows drive by serial and disk ID. The installer requires a GPT disk "
                "with at least 35 GiB of unallocated space after C:. It cannot shrink Windows."
            )
        storage_note = Gtk.Label(label=storage_note_text)
        storage_note.add_css_class("info-card-detail")
        storage_note.set_xalign(0.0)
        storage_note.set_wrap(True)
        storage_note.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        storage_card.append(storage_note)
        self._cards_box.append(storage_card)

        # Row 3: Strict Installation Media & Bundled Model Profiles
        models_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        models_card.add_css_class("info-card")
        models_card.set_hexpand(True)

        m_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        m_title = Gtk.Label(label="INSTALLATION PAYLOAD & MODEL PROFILES")
        m_title.add_css_class("info-card-title")
        m_title.set_xalign(0.0)
        m_title.set_hexpand(True)
        m_head.append(m_title)

        media_pill_status: StatusLevel = "ok" if report.media.system_ready else "warn"
        m_head.append(self._make_pill(media_pill_status, report.media.mode_label))
        models_card.append(m_head)

        # Base images summary (target.sfs & runtime.sfs)
        images_line = Gtk.Label(
            label=(
                f"System image (x86_64/target.sfs): {report.media.system_detail}\n"
                f"Model runtime: {report.media.runtime_detail}"
            )
        )
        images_line.add_css_class("mono-text")
        images_line.set_xalign(0.0)
        images_line.set_wrap(True)
        images_line.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        models_card.append(images_line)

        for profile in report.model_profiles:
            p_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            p_row.set_hexpand(True)

            p_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            p_left.set_hexpand(True)

            p_name = Gtk.Label(label=f"{profile.title}  —  {profile.summary}")
            p_name.add_css_class("fact-title")
            p_name.set_xalign(0.0)
            p_name.set_wrap(True)
            p_name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            p_left.append(p_name)

            if profile.disclosure:
                p_disc = Gtk.Label(label=profile.disclosure)
                p_disc.add_css_class("info-card-detail")
                p_disc.set_xalign(0.0)
                p_disc.set_wrap(True)
                p_disc.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                p_left.append(p_disc)

            p_path = Gtk.Label(label="Available from Hugging Face after login" if report.media.downloads else profile.path)
            p_path.add_css_class("mono-text")
            p_path.set_xalign(0.0)
            p_path.set_wrap(True)
            p_path.set_wrap_mode(Pango.WrapMode.CHAR)
            p_left.append(p_path)

            p_row.append(p_left)
            pill_label = "Bundled" if profile.available else ("Invalid" if profile.status == "warn" else "Absent")
            if report.media.downloads:
                pill_label = "Optional"
            p_row.append(
                self._make_pill(
                    "ok" if profile.available else profile.status,
                    pill_label,
                )
            )
            models_card.append(p_row)

        payload_note_text = (
            "System Check looks for files and reads checksum lists. The installer verifies the selected "
            "signatures and file hashes before partitioning."
        )
        payload_note = Gtk.Label(label=payload_note_text)
        payload_note.add_css_class("info-card-detail")
        payload_note.set_xalign(0.0)
        payload_note.set_wrap(True)
        payload_note.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        models_card.append(payload_note)
        self._cards_box.append(models_card)

        # Row 4: Live Environment
        cores = f"{report.system.cpu_cores} threads" if report.system.cpu_cores else "unknown cores"
        env_detail = (
            f"CPU: {report.system.cpu_model} ({cores})\n"
            f"Kernel: {report.system.kernel} ({report.system.arch}) · Session: {report.system.session_type}\n"
            f"Installer: {report.system.installer_path}"
        )
        self._cards_box.append(
            self._make_card(
                kicker="LIVE ENVIRONMENT",
                value="Launcher found" if report.system.installer_ready else "Launcher unavailable",
                detail=env_detail,
                status="ok" if report.system.installer_ready else "warn",
                pill_text="Executable" if report.system.installer_ready else "Missing",
            )
        )
