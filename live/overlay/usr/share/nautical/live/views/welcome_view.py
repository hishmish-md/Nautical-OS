"""Primary editorial Welcome view for Nautical Live."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gtk, Pango

from ..artwork import create_brand_mark, create_horizon_artwork
from ..handbook_data import ALONGSIDE_ONLY
from ..preflight import PreflightReport


class WelcomeView(Gtk.ScrolledWindow):
    """Balanced, low-noise editorial welcome surface with horizon artwork and primary CTA."""

    def __init__(
        self,
        *,
        on_install: Callable[[], None],
        on_open_details: Callable[[], None],
        on_open_handbook: Callable[[], None],
        on_launch_terminal: Callable[[], None],
        on_launch_files: Callable[[], None],
        on_launch_network: Callable[[], None],
        scale_factor: int = 1,
        compact: bool = False,
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_hexpand(True)
        self.set_vexpand(True)

        root = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=16 if compact else 22,
        )
        root.add_css_class("welcome-body")
        root.set_hexpand(True)
        root.set_vexpand(True)
        self.set_child(root)

        # Left column: signature horizon/nautical twilight artwork card
        artwork_width = 224 if compact else 268
        artwork_overlay = Gtk.Overlay()
        artwork_overlay.add_css_class("artwork-frame")
        artwork_overlay.set_overflow(Gtk.Overflow.HIDDEN)
        artwork_overlay.set_size_request(artwork_width, 340)
        artwork_overlay.set_hexpand(False)
        artwork_overlay.set_vexpand(True)

        artwork_bg = create_horizon_artwork(
            width=artwork_width,
            height=410,
            scale_factor=scale_factor,
        )
        artwork_overlay.set_child(artwork_bg)

        scrim = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scrim.add_css_class("artwork-scrim")
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        artwork_overlay.add_overlay(scrim)

        # Top emblem inside artwork card
        emblem_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        emblem_row.set_valign(Gtk.Align.START)
        star_widget = create_brand_mark(size=22, scale_factor=scale_factor)
        emblem_row.append(star_widget)

        kicker = Gtk.Label(label="OFFLINE INSTALL MEDIA")
        kicker.add_css_class("artwork-kicker")
        kicker.set_xalign(0.0)
        kicker.set_valign(Gtk.Align.CENTER)
        kicker.set_wrap(True)
        emblem_row.append(kicker)
        scrim.append(emblem_row)

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        scrim.append(spacer)

        # Quiet live preflight summary anchored cleanly on the twilight card
        status_chip = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        status_chip.add_css_class("artwork-status-chip")

        status_heading = Gtk.Label(label="LIVE PREFLIGHT")
        status_heading.add_css_class("artwork-status-title")
        status_heading.set_xalign(0.0)
        status_chip.append(status_heading)

        self._preflight_summary = Gtk.Label(label="Checking hardware and media…")
        self._preflight_summary.add_css_class("artwork-status-value")
        self._preflight_summary.set_xalign(0.0)
        self._preflight_summary.set_wrap(True)
        self._preflight_summary.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        status_chip.append(self._preflight_summary)

        self._preflight_models = Gtk.Label(label="")
        self._preflight_models.add_css_class("artwork-caption")
        self._preflight_models.set_xalign(0.0)
        self._preflight_models.set_wrap(True)
        self._preflight_models.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        status_chip.append(self._preflight_models)

        self._preflight_disks = Gtk.Label(label="")
        self._preflight_disks.add_css_class("artwork-disks")
        self._preflight_disks.set_xalign(0.0)
        self._preflight_disks.set_wrap(True)
        self._preflight_disks.set_wrap_mode(Pango.WrapMode.CHAR)
        self._preflight_disks.set_visible(False)
        status_chip.append(self._preflight_disks)

        self._preflight_note = Gtk.Label(label="")
        self._preflight_note.add_css_class("artwork-note")
        self._preflight_note.set_xalign(0.0)
        self._preflight_note.set_wrap(True)
        self._preflight_note.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._preflight_note.set_visible(False)
        status_chip.append(self._preflight_note)

        inspect_btn = Gtk.Button(label="System Check  →")
        inspect_btn.add_css_class("link-button")
        inspect_btn.set_halign(Gtk.Align.START)
        inspect_btn.set_tooltip_text("View detailed hardware & payload preflight (Ctrl+2)")
        inspect_btn.connect("clicked", lambda _btn: on_open_details())
        inspect_btn_label = inspect_btn.get_child()
        if isinstance(inspect_btn_label, Gtk.Label):
            inspect_btn_label.set_markup('<span foreground="#DCEBFB">System Check  →</span>')
        status_chip.append(inspect_btn)

        scrim.append(status_chip)
        root.append(artwork_overlay)

        # Right column: editorial typography, installation facts, primary CTA, utilities
        right_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10 if compact else 12,
        )
        right_col.set_hexpand(True)
        right_col.set_vexpand(True)
        right_col.set_valign(Gtk.Align.CENTER)
        root.append(right_col)

        eyebrow = Gtk.Label(label="ARCH LINUX 64-BIT UEFI LIVE SESSION")
        eyebrow.add_css_class("editorial-eyebrow")
        eyebrow.set_xalign(0.0)
        eyebrow.set_wrap(True)
        right_col.append(eyebrow)

        title = Gtk.Label(label="Welcome to Nautical")
        title.add_css_class("editorial-title")
        title.set_xalign(0.0)
        title.set_wrap(True)
        title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        right_col.append(title)

        subtitle = Gtk.Label(
            label=(
                "Inspect hardware readiness, explore the live Openbox desktop, or start "
                "the offline installer when ready."
            )
        )
        subtitle.add_css_class("editorial-subtitle")
        subtitle.set_xalign(0.0)
        subtitle.set_wrap(True)
        subtitle.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        right_col.append(subtitle)

        # Key installation facts (honest, concise, zero narrow overflow)
        facts_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        facts_box.add_css_class("facts-card")
        facts_box.set_hexpand(True)

        facts = (
            (
                "Select an internal target disk",
                "Setup erases the whole chosen disk (35 GiB minimum for Desktop). Double-check its disk ID, serial, and PCI path first. Disconnect other system or backup drives when unsure.",
            ),
            (
                "Optional LUKS2 encryption",
                "Protects the system, home and data. The /boot and EFI partitions stay unencrypted.",
            ),
            (
                "64-bit UEFI with Secure Boot off",
                "Use verified Desktop or Complete media. After setup, boot the new disk from the one-time firmware menu.",
            ),
        )
        if ALONGSIDE_ONLY:
            facts = (
                (
                    "Keep Windows on this GPT disk",
                    "Use 35 GiB or more of unallocated space after C:. Prepare it in Windows first. This installer has no erase option.",
                ),
                (
                    "Back up before installing",
                    "Confirm your BitLocker recovery key is available. Nautical creates unencrypted Linux partitions and adds its own EFI loader.",
                ),
                (
                    "64-bit UEFI with Secure Boot off",
                    "Choose Nautical from the firmware menu for GRUB. Windows Boot Manager stays available directly.",
                ),
            )
        for fact_title, fact_desc in facts:
            facts_box.append(self._build_fact_row(fact_title, fact_desc))
        right_col.append(facts_box)

        # Primary CTA row
        cta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        cta_row.set_hexpand(True)

        install_label = "Install alongside Windows" if ALONGSIDE_ONLY else "Install Nautical"
        self.install_button = Gtk.Button(label=install_label)
        self.install_button.add_css_class("cta-primary")
        self.install_button.set_hexpand(True)
        self.install_button.set_tooltip_text("Open the installer with administrator privileges (Alt+I or Ctrl+Enter)")
        self.install_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [install_label],
        )
        self.install_button.connect("clicked", lambda _btn: on_install())
        cta_row.append(self.install_button)

        handbook_btn = Gtk.Button(label="Handbook")
        handbook_btn.add_css_class("ghost-button")
        handbook_btn.set_tooltip_text("Read the offline installation handbook (F1 or Ctrl+3)")
        handbook_btn.connect("clicked", lambda _btn: on_open_handbook())
        cta_row.append(handbook_btn)

        right_col.append(cta_row)

        # Quiet utility launchers row
        tools_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tools_row.set_hexpand(True)
        tools_row.set_homogeneous(True)

        term_btn = Gtk.Button(label="Terminal")
        term_btn.add_css_class("tool-button")
        term_btn.set_tooltip_text("Open xterm terminal (Alt+T or Super+Enter)")
        term_btn.connect("clicked", lambda _btn: on_launch_terminal())
        tools_row.append(term_btn)

        files_btn = Gtk.Button(label="Files")
        files_btn.add_css_class("tool-button")
        files_btn.set_tooltip_text("Open Thunar file manager (Alt+F)")
        files_btn.connect("clicked", lambda _btn: on_launch_files())
        tools_row.append(files_btn)

        net_btn = Gtk.Button(label="Network")
        net_btn.add_css_class("tool-button")
        net_btn.set_tooltip_text("Open NetworkManager connection editor (Alt+N)")
        net_btn.connect("clicked", lambda _btn: on_launch_network())
        tools_row.append(net_btn)

        right_col.append(tools_row)

    @staticmethod
    def _build_fact_row(title: str, description: str) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_hexpand(True)

        dot = Gtk.Label(label="◆")
        dot.add_css_class("fact-dot")
        dot.set_valign(Gtk.Align.START)
        row.append(dot)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_col.set_hexpand(True)

        t_label = Gtk.Label(label=title)
        t_label.add_css_class("fact-title")
        t_label.set_xalign(0.0)
        t_label.set_wrap(True)
        t_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text_col.append(t_label)

        d_label = Gtk.Label(label=description)
        d_label.add_css_class("fact-body")
        d_label.set_xalign(0.0)
        d_label.set_wrap(True)
        d_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text_col.append(d_label)

        row.append(text_col)
        return row

    def update_preflight(self, report: PreflightReport) -> None:
        """Update the live preflight summary on the welcome artwork card."""
        self._preflight_summary.set_text(
            f"{report.firmware.label}  ·  {report.memory.label}"
        )
        self._preflight_models.set_text(f"Media: {report.profiles_summary()}")

        disk_preview = report.disks_preview(max_items=2)
        if disk_preview:
            self._preflight_disks.set_text(disk_preview)
            self._preflight_disks.set_visible(True)
        else:
            self._preflight_disks.set_visible(False)

        disclosures = [
            p.disclosure for p in report.model_profiles if p.available and p.disclosure
        ]
        if disclosures:
            self._preflight_note.set_text(disclosures[0])
            self._preflight_note.set_visible(True)
        else:
            self._preflight_note.set_visible(False)
