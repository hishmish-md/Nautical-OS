"""Offline GTK4 graphical interface for Nautical Recovery (White & Blue Twilight theme).

Uses python-gobject (GTK4) and shares the Python standard library backend.
Never performs automatic writes, never caches credentials, never touches boot or partitioning.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional
import shlex
import sys
import threading

from . import APP_ID, APP_NAME, __version__
from .backup import DEFAULT_EXCLUDES, execute_rsync_backup, plan_rsync_backup
from .checklist import get_recovery_sections
from .maintenance import MaintenanceReport, run_maintenance_diagnostics
from .models import BackupPlan, RestorePlan, SnapshotInfo, SystemStatus
from .restore import execute_restore, list_backup_entries, plan_restore
from .snapper import (
    build_create_snapshot_command,
    create_root_snapshot,
    diff_snapshots,
    list_snapshots,
    saved_snapshot_count,
)
from .system_probe import probe_system


class GtkUnavailableError(RuntimeError):
    """Raised when python-gobject / GTK4 cannot be imported or initialized."""


def _import_gtk():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango

        return Gtk, Gdk, Gio, GLib, Pango
    except Exception as exc:
        raise GtkUnavailableError(
            f"GTK4 (python-gobject + gtk4) is unavailable: {exc}"
        ) from exc


def _format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def _window_type(Gtk, GLib, Pango):
    """Keep GTK optional for the CLI and allow layout checks with no system probes."""
    def _label(**kwargs):
        # Commands, kernel names and paths can have no spaces for hundreds of characters.
        return Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, **kwargs)

    class NauticalWindow(Gtk.ApplicationWindow):
        def __init__(self, app: Gtk.Application) -> None:
            super().__init__(application=app, title=APP_NAME)
            self.set_default_size(1024, 700)
            self.add_css_class("nautical-window")
            # Begin at the smallest layout so a tiler can assign half a screen.
            self._compact = True
            self._form_rows = []
            self._card_rows = {}

            self._status: Optional[SystemStatus] = None
            self._maintenance: Optional[MaintenanceReport] = None
            self._snapshots: list[SnapshotInfo] = []
            self._backup_sources: list[Path] = []
            self._backup_dest: Optional[Path] = None
            self._last_backup_plan: Optional[BackupPlan] = None
            self._restore_backup_root: Optional[Path] = None
            self._restore_subpath: str = ""
            self._restore_dest: Optional[Path] = None
            self._restore_checks: list[tuple[str, Gtk.CheckButton]] = []
            self._last_restore_plan: Optional[RestorePlan] = None

            self._build_ui()
            self.connect("realize", self._watch_width)
            self.connect("unrealize", self._unwatch_width)
            self._refresh_all_async()

        def _build_ui(self) -> None:
            header = Gtk.HeaderBar()
            header.add_css_class("nautical-header")

            title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            title_lbl = Gtk.Label(label=APP_NAME, xalign=0)
            title_lbl.add_css_class("title")
            sub_lbl = Gtk.Label(label=f"Offline toolkit v{__version__}", xalign=0)
            sub_lbl.add_css_class("subtitle")
            title_box.append(title_lbl)
            title_box.append(sub_lbl)
            header.pack_start(title_box)

            self.stack = Gtk.Stack()
            self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            self.stack.set_transition_duration(160)

            switcher = Gtk.StackSwitcher()
            switcher.set_stack(self.stack)
            switcher.add_css_class("nautical-switcher")
            self._set_accessible(
                switcher,
                "Navigation tabs",
                "Switch between Overview, Maintenance, Snapshots, Backup, Restore, and Guide views",
            )
            refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
            refresh_btn.set_tooltip_text("Refresh diagnostics")
            refresh_btn.add_css_class("nautical-secondary")
            self._set_accessible(
                refresh_btn,
                "Refresh diagnostics",
                "Re-run read-only system, maintenance, and snapshot checks",
            )
            refresh_btn.connect("clicked", lambda *_: self._refresh_all_async())
            header.pack_end(refresh_btn)

            self.set_titlebar(header)

            self.stack.add_titled(self._build_overview_page(), "overview", "Overview")
            self.stack.add_titled(self._build_maintenance_page(), "maintenance", "Maintenance")
            self.stack.add_titled(self._build_snapshots_page(), "snapshots", "Snapshots")
            self.stack.add_titled(self._build_backup_page(), "backup", "Backup")
            self.stack.add_titled(self._build_restore_page(), "restore", "Restore")
            self.stack.add_titled(self._build_guide_page(), "guide", "Guide")

            pages = self.stack.get_pages()
            self._pages = [pages.get_item(i) for i in range(pages.get_n_items())]
            self._choice = Gtk.DropDown.new_from_strings([p.get_title() for p in self._pages])
            self._choice.add_css_class("nautical-page-choice")
            self._set_accessible(self._choice, "Recovery page", "Choose a page to view")
            self._choice.connect("notify::selected", self._choose_page)
            self.stack.connect("notify::visible-child-name", self._sync_choice)
            # A wide switcher must never set a minimum width on the window.
            # Its scroll fallback also accommodates unusually large system fonts.
            self._tabs = Gtk.ScrolledWindow()
            self._tabs.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
            self._tabs.set_propagate_natural_width(True)
            self._tabs.set_child(switcher)
            self._tabs.set_visible(False)
            navigation = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            navigation.append(self._choice)
            navigation.append(self._tabs)
            header.set_title_widget(navigation)

            root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.stack.set_vexpand(True)
            root_box.append(self.stack)

            self.status_bar_label = _label(
                label="Read-only mode active. No automatic writes, no auto-backup, no telemetry.",
                xalign=0,
                lines=2,
                ellipsize=Pango.EllipsizeMode.END,
            )
            self.status_bar_label.add_css_class("status-bar")
            root_box.append(self.status_bar_label)

            self.set_child(root_box)

        # ---- Helpers ----

        def _choose_page(self, choice, _spec) -> None:
            index = choice.get_selected()
            if 0 <= index < len(self._pages):
                name = self._pages[index].get_name()
                if name != self.stack.get_visible_child_name():
                    self.stack.set_visible_child_name(name)

        def _sync_choice(self, stack, _spec) -> None:
            for i, page in enumerate(self._pages):
                if page.get_name() == stack.get_visible_child_name():
                    if self._choice.get_selected() != i:
                        self._choice.set_selected(i)
                    return

        def _watch_width(self, _window) -> None:
            surface = self.get_surface()
            self._watched_surface = surface
            self._width_handler = surface.connect("notify::width", self._on_width)
            self._on_width(surface, None)

        def _unwatch_width(self, _window) -> None:
            self._watched_surface.disconnect(self._width_handler)
            self._watched_surface = None

        def _on_width(self, surface, _spec) -> None:
            # GDK reports logical pixels, including when a monitor uses fractional scaling.
            compact = surface.get_width() < 960
            if compact == self._compact:
                return
            self._compact = compact
            self._choice.set_visible(compact)
            self._tabs.set_visible(not compact)
            for row in self._form_rows:
                self._orient(row)
            for pairs in self._card_rows.values():
                for row in pairs:
                    self._orient(row, cards=True)

        def _orient(self, row, *, cards=False) -> None:
            row.set_orientation(Gtk.Orientation.VERTICAL if self._compact else Gtk.Orientation.HORIZONTAL)
            row.set_homogeneous(cards and not self._compact)

        def _form_row(self, spacing=10):
            row = Gtk.Box(spacing=spacing)
            self._orient(row)
            self._form_rows.append(row)
            return row

        def _card_pairs(self, page, cards, spacing):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
            # Replace the old maintenance rows on refresh. Resizing keeps all widgets intact.
            self._card_rows[page] = []
            for i in range(0, len(cards), 2):
                row = Gtk.Box(spacing=spacing)
                self._orient(row, cards=True)
                for card in cards[i:i + 2]:
                    row.append(card)
                self._card_rows[page].append(row)
                box.append(row)
            return box

        def _set_status_bar(self, text: str) -> None:
            self.status_bar_label.set_text(text)
            self.status_bar_label.set_tooltip_text(text)

        def _run_bg(self, fn: Callable, on_done: Callable) -> None:
            def _worker() -> None:
                try:
                    result = fn()
                    GLib.idle_add(on_done, result, None)
                except Exception as exc:
                    GLib.idle_add(on_done, None, exc)

            threading.Thread(target=_worker, daemon=True).start()

        def _show_message(self, heading: str, body: str) -> None:
            dialog = Gtk.AlertDialog()
            dialog.set_message(heading)
            dialog.set_detail(body)
            dialog.set_buttons(["OK"])
            dialog.show(self)

        def _confirm(self, heading: str, body: str, confirm_label: str, on_confirm: Callable[[], None]) -> None:
            dialog = Gtk.AlertDialog()
            dialog.set_message(heading)
            dialog.set_detail(body)
            dialog.set_buttons(["Cancel", confirm_label])
            dialog.set_cancel_button(0)
            dialog.set_default_button(0)

            def _cb(dlg, res) -> None:
                try:
                    idx = dlg.choose_finish(res)
                except Exception:
                    return
                if idx == 1:
                    on_confirm()

            dialog.choose(self, None, _cb)

        def _pick_folder(self, title: str, on_picked: Callable[[Path], None]) -> None:
            dialog = Gtk.FileDialog(title=title)

            def _cb(dlg, res) -> None:
                try:
                    gfile = dlg.select_folder_finish(res)
                except Exception:
                    return
                if gfile is not None:
                    path_str = gfile.get_path()
                    if path_str:
                        on_picked(Path(path_str))

            dialog.select_folder(self, None, _cb)

        def _clear_listbox(self, listbox: Gtk.ListBox) -> None:
            child = listbox.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                listbox.remove(child)
                child = nxt

        def _set_accessible(
            self,
            widget: Gtk.Widget,
            label: str,
            description: Optional[str] = None,
        ) -> None:
            """Attach GTK4 AT-SPI accessible label and description for screenreaders."""
            try:
                props = [Gtk.AccessibleProperty.LABEL]
                vals = [label]
                if description:
                    props.append(Gtk.AccessibleProperty.DESCRIPTION)
                    vals.append(description)
                widget.update_property(props, vals)
            except Exception:
                pass

        def _make_badge(self, text: str, status: str) -> Gtk.Label:
            badge = Gtk.Label(label=text)
            css_map = {
                "ok": "badge-ok",
                "warn": "badge-warn",
                "fail": "badge-fail",
                "restricted": "badge-restricted",
            }
            badge.add_css_class(css_map.get(status, "badge-info"))
            self._set_accessible(badge, f"Status: {text}")
            return badge

        def _wrap_scroll(self, widget: Gtk.Widget) -> Gtk.ScrolledWindow:
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            sc.set_child(widget)
            sc.set_vexpand(True)
            return sc

        # ---- Page 1: Overview ----

        def _build_overview_page(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            box.set_margin_top(18)
            box.set_margin_bottom(18)
            box.set_margin_start(22)
            box.set_margin_end(22)

            hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            hero.add_css_class("nautical-card-twilight")
            h_title = _label(label="Workstation Storage, Snapshot & Boot Readiness", xalign=0)
            h_title.add_css_class("section-title")
            h_sub = _label(
                label="Read-only inspection of Btrfs subvolumes (@, @home), /boot & ESP boundaries, Snapper, and dual-kernel GRUB LTS support.",
                xalign=0,
            )
            h_sub.add_css_class("section-subtitle")
            hero.append(h_title)
            hero.append(h_sub)
            box.append(hero)

            self.ov_root_val = _label(label="Detecting...", xalign=0)
            self.ov_home_val = _label(label="Detecting...", xalign=0)
            self.ov_esp_val = _label(label="Detecting...", xalign=0)
            self.ov_snapper_val = _label(label="Detecting...", xalign=0)
            self.ov_kernel_val = _label(label="Detecting...", xalign=0)
            self.ov_tools_val = _label(label="Detecting...", xalign=0)

            cards = []
            for label_text, val_widget in (
                ("Root Filesystem (/)", self.ov_root_val),
                ("Home Mount (/home)", self.ov_home_val),
                ("/boot & EFI System Partition", self.ov_esp_val),
                ("Snapper Root Config", self.ov_snapper_val),
                ("Kernels & GRUB Dual-Kernel", self.ov_kernel_val),
                ("Offline Tools (rsync / pkexec)", self.ov_tools_val),
            ):
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                card.add_css_class("nautical-card")
                lbl = _label(label=label_text, xalign=0)
                lbl.add_css_class("metric-label")
                val_widget.add_css_class("metric-value")
                card.append(lbl)
                card.append(val_widget)
                cards.append(card)

            box.append(self._card_pairs("overview", cards, 14))

            # Prominent ESP boundary card
            esp_notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            esp_notice.add_css_class("nautical-card-warning")
            esp_t = _label(label="Important: Root Snapshots Never Cover the EFI System Partition (ESP)", xalign=0)
            esp_t.add_css_class("metric-value")
            esp_b = _label(
                label="FAT32 EFI partitions (/efi, /boot/efi, or /boot on ESP) live outside Btrfs. "
                "Nautical Recovery never assumes the ESP is snapshotted and never mutates GRUB or partitions.",
                xalign=0,
            )
            esp_notice.append(esp_t)
            esp_notice.append(esp_b)
            box.append(esp_notice)

            self.ov_warnings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.ov_warnings_box.add_css_class("nautical-card")
            box.append(self.ov_warnings_box)

            return self._wrap_scroll(box)

        # ---- Page 2: System Maintenance (Read-Only) ----

        def _build_maintenance_page(self) -> Gtk.Widget:
            self.maint_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.maint_container.set_margin_top(14)
            self.maint_container.set_margin_bottom(16)
            self.maint_container.set_margin_start(18)
            self.maint_container.set_margin_end(18)
            self._set_accessible(
                self.maint_container,
                "System Maintenance diagnostics",
                "Read-only Nautical Arch maintenance diagnostics and review-only full update recipe",
            )
            loading = _label(label="Running read-only system maintenance diagnostics…", xalign=0)
            loading.add_css_class("section-subtitle")
            self.maint_container.append(loading)
            return self._wrap_scroll(self.maint_container)

        def _populate_maintenance(self, report: MaintenanceReport) -> None:
            child = self.maint_container.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.maint_container.remove(child)
                child = nxt

            # Header banner
            hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            hero.add_css_class("nautical-card-twilight")
            ht = _label(label="System Maintenance (Read-Only)", xalign=0)
            ht.add_css_class("section-title")
            hs = _label(label=report.sync_policy_note, xalign=0, selectable=True)
            hs.add_css_class("section-subtitle")
            hero.append(ht)
            hero.append(hs)
            self._set_accessible(hero, "System Maintenance Policy", report.sync_policy_note)
            self.maint_container.append(hero)

            cards = []

            def _diag_card(title: str, status: str, status_text: str, body_lines: list[str]) -> Gtk.Box:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                card.add_css_class("nautical-card")
                hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                tl = _label(label=title, xalign=0)
                tl.add_css_class("metric-value")
                tl.set_hexpand(True)
                hdr.append(tl)
                hdr.append(self._make_badge(status_text, status))
                card.append(hdr)
                for line in body_lines:
                    lbl = _label(label=line, xalign=0, selectable=True)
                    lbl.add_css_class("section-subtitle")
                    card.append(lbl)
                self._set_accessible(card, f"{title}: {status_text}", " ".join(body_lines))
                return card

            # Card A: Pacman history
            ph = report.pacman_history
            ph_lines = [ph.reason]
            for cmd in ph.recent_commands[:3]:
                ph_lines.append(f"• {cmd}")
            cards.append(
                _diag_card("Latest Intentional Update History", ph.status, ph.status.upper(), ph_lines)
            )

            # Card B: Pacman Lock & Root Snapper
            lock_status = report.pacman_lock.status
            snap_status = report.snapper.status
            combined_st = "warn" if "warn" in (lock_status, snap_status) else (
                "ok" if lock_status == "ok" and snap_status == "ok" else "info"
            )
            cards.append(
                _diag_card(
                    "Pacman Lock & Root Snapper",
                    combined_st,
                    "LOCKED" if report.pacman_lock.locked else combined_st.upper(),
                    [
                        f"Lock: {report.pacman_lock.reason}",
                        f"Snapper: {report.snapper.reason}",
                    ],
                )
            )

            # Card C: Disk Headroom (/ and /boot)
            disk_statuses = [d.status for d in report.disk_headroom]
            disk_st = "fail" if "fail" in disk_statuses else (
                "warn" if "warn" in disk_statuses else (
                    "restricted" if "restricted" in disk_statuses else "ok"
                )
            )
            disk_lines = [f"{d.mountpoint}: [{d.status.upper()}] {d.reason}" for d in report.disk_headroom]
            cards.append(
                _diag_card("Disk Headroom (/ and /boot)", disk_st, disk_st.upper(), disk_lines)
            )

            # Card D: /etc .pacnew / .pacsave
            pn = report.pacnew
            pn_lines = [pn.reason]
            for p in pn.pacnew_files[:4]:
                pn_lines.append(f"• {p}")
            for p in pn.pacsave_files[:4]:
                pn_lines.append(f"• {p}")
            cards.append(
                _diag_card("Orphan /etc .pacnew / .pacsave", pn.status, pn.status.upper(), pn_lines)
            )

            self.maint_container.append(self._card_pairs("maintenance", cards, 12))

            # Kernels & /boot SHA256 verification card
            kern = report.kernels
            k_lines = [
                f"Running kernel: {kern.running_release} ({'LTS' if kern.running_is_lts else 'mainline'})",
                f"Mount state: /boot={kern.boot_mount_fstype or 'not separately mounted'}, "
                f"ESP={kern.esp_mount_fstype or 'not detected'}",
                kern.reason,
            ]
            for m in kern.matches:
                k_lines.append(f"• {m.pkgbase}: [{m.status.upper()}] {m.reason}")
            self.maint_container.append(
                _diag_card(
                    "Running & Installed Kernels (/boot SHA256 vs /usr/lib/modules)",
                    kern.status,
                    kern.status.upper(),
                    k_lines,
                )
            )

            # Bootable Recovery Checklist card
            rec_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            rec_card.add_css_class("nautical-card")
            rt = _label(label="Bootable Recovery Checklist (Read-Only)", xalign=0)
            rt.add_css_class("metric-value")
            rec_card.append(rt)
            for chk in report.recovery_checks:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.append(self._make_badge(chk.status.upper(), chk.status))
                desc = _label(label=f"{chk.label} — {chk.reason}", xalign=0, selectable=True)
                desc.set_hexpand(True)
                row.append(desc)
                self._set_accessible(row, chk.label, f"{chk.status}: {chk.reason}")
                rec_card.append(row)
            self.maint_container.append(rec_card)

            # Review-Only Full Arch Update Recipe card
            recipe_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            recipe_card.add_css_class("nautical-card")
            r_title = _label(label="Review-Only Recipe: Full Arch Update (No Partial Refresh)", xalign=0)
            r_title.add_css_class("section-title")
            r_sub = _label(
                label="Manual reference only — Nautical never runs pacman, elevates, modifies /boot, or schedules updates from this page.",
                xalign=0,
            )
            r_sub.add_css_class("section-subtitle")
            recipe_card.append(r_title)
            recipe_card.append(r_sub)

            for step in report.update_recipe:
                s_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                s_hdr = _label(label=f"{step.step_number}. {step.title}", xalign=0)
                s_hdr.add_css_class("metric-value")
                s_txt = _label(label=step.guidance, xalign=0, selectable=True)
                s_txt.add_css_class("section-subtitle")
                s_box.append(s_hdr)
                s_box.append(s_txt)
                if step.commands:
                    cmd_lbl = _label(
                        label="\n".join(f"$ {c}" for c in step.commands),
                        xalign=0,
                        selectable=True,
                    )
                    cmd_lbl.add_css_class("mono-box")
                    s_box.append(cmd_lbl)
                self._set_accessible(s_box, f"Step {step.step_number}: {step.title}", step.guidance)
                recipe_card.append(s_box)

            self.maint_container.append(recipe_card)

        # ---- Page 2: Snapshots ----

        def _build_snapshots_page(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            box.set_margin_top(18)
            box.set_margin_bottom(18)
            box.set_margin_start(22)
            box.set_margin_end(22)

            # Create card
            create_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            create_card.add_css_class("nautical-card")
            ct = _label(label="Create Named Root Snapshot (Explicit Polkit Consent)", xalign=0)
            ct.add_css_class("section-title")
            cs = _label(
                label="Invokes `pkexec snapper -c root create` only after you confirm. No automatic snapshots or stored credentials.",
                xalign=0,
            )
            cs.add_css_class("section-subtitle")
            create_card.append(ct)
            create_card.append(cs)

            create_row = self._form_row()
            self.snap_name_entry = Gtk.Entry()
            self.snap_name_entry.set_placeholder_text("Snapshot name (e.g., before-hyprland-upgrade)")
            self.snap_name_entry.set_hexpand(True)

            self.snap_cleanup_combo = Gtk.DropDown.new_from_strings(["number", "timeline", "empty"])
            self.snap_create_btn = Gtk.Button(label="Create via Polkit…")
            self.snap_create_btn.add_css_class("nautical-primary")
            self.snap_create_btn.connect("clicked", self._on_create_snapshot_clicked)

            create_row.append(self.snap_name_entry)
            create_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            create_actions.append(self.snap_cleanup_combo)
            create_actions.append(self.snap_create_btn)
            create_row.append(create_actions)
            create_card.append(create_row)
            box.append(create_card)

            # Snapshot list card
            list_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            list_card.add_css_class("nautical-card")
            lt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lt = _label(label="Root Snapper Snapshots", xalign=0)
            lt.add_css_class("section-title")
            lt.set_hexpand(True)
            self.snap_state_badge = Gtk.Label(label="Checking…")
            self.snap_state_badge.add_css_class("badge-info")
            lt_row.append(lt)
            lt_row.append(self.snap_state_badge)
            list_card.append(lt_row)

            self.snap_message_label = _label(label="", xalign=0)
            self.snap_message_label.add_css_class("section-subtitle")
            list_card.append(self.snap_message_label)

            self.snap_listbox = Gtk.ListBox()
            self.snap_listbox.add_css_class("nautical-list")
            self.snap_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            sc_list = Gtk.ScrolledWindow()
            sc_list.set_min_content_height(180)
            sc_list.set_child(self.snap_listbox)
            list_card.append(sc_list)
            box.append(list_card)

            # Diff summary card
            diff_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            diff_card.add_css_class("nautical-card")
            dt = _label(label="Snapshot Diff Summary", xalign=0)
            dt.add_css_class("section-title")
            diff_card.append(dt)

            diff_form = self._form_row()
            diff_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            diff_row.append(Gtk.Label(label="From #:"))
            self.diff_from_entry = Gtk.Entry()
            self.diff_from_entry.set_width_chars(6)
            self.diff_from_entry.set_placeholder_text("0")
            diff_row.append(self.diff_from_entry)

            diff_row.append(Gtk.Label(label="To #:"))
            self.diff_to_entry = Gtk.Entry()
            self.diff_to_entry.set_width_chars(6)
            self.diff_to_entry.set_placeholder_text("1")
            diff_row.append(self.diff_to_entry)

            self.diff_btn = Gtk.Button(label="Compute Diff Summary")
            self.diff_btn.add_css_class("nautical-secondary")
            self.diff_btn.connect("clicked", self._on_diff_clicked)
            diff_form.append(diff_row)
            diff_form.append(self.diff_btn)
            diff_card.append(diff_form)

            self.diff_output = Gtk.TextView()
            self.diff_output.set_editable(False)
            self.diff_output.set_monospace(True)
            self.diff_output.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.diff_output.add_css_class("mono-box")
            diff_sc = Gtk.ScrolledWindow()
            diff_sc.set_min_content_height(140)
            diff_sc.set_child(self.diff_output)
            diff_card.append(diff_sc)
            box.append(diff_card)

            return self._wrap_scroll(box)

        # ---- Page 3: Safe Rsync Backup ----

        def _build_backup_page(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            box.set_margin_top(18)
            box.set_margin_bottom(18)
            box.set_margin_start(22)
            box.set_margin_end(22)

            intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            intro.add_css_class("nautical-card-twilight")
            it = _label(label="Local Safe Rsync Backup (No Deleting, No Overwriting)", xalign=0)
            it.add_css_class("section-title")
            isub = _label(
                label="Always uses `--ignore-existing` and writes into a new timestamped subfolder on your chosen external drive. Never uses `--delete`.",
                xalign=0,
            )
            isub.add_css_class("section-subtitle")
            intro.append(it)
            intro.append(isub)
            box.append(intro)

            # Sources card
            src_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            src_card.add_css_class("nautical-card")
            src_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sl = _label(label="1. Source Folders to Back Up", xalign=0)
            sl.add_css_class("metric-value")
            sl.set_hexpand(True)
            add_src_btn = Gtk.Button(label="Add Folder…")
            add_src_btn.add_css_class("nautical-secondary")
            add_src_btn.connect("clicked", self._on_add_backup_source)
            clear_src_btn = Gtk.Button(label="Clear")
            clear_src_btn.add_css_class("nautical-secondary")
            clear_src_btn.connect("clicked", self._on_clear_backup_sources)
            src_hdr.append(sl)
            src_hdr.append(add_src_btn)
            src_hdr.append(clear_src_btn)
            src_card.append(src_hdr)

            self.backup_sources_list = Gtk.ListBox()
            self.backup_sources_list.add_css_class("nautical-list")
            src_card.append(self.backup_sources_list)
            box.append(src_card)

            # Destination card
            dst_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            dst_card.add_css_class("nautical-card")
            dl = _label(label="2. Chosen External Destination & Options", xalign=0)
            dl.add_css_class("metric-value")
            dst_card.append(dl)

            dst_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            self.backup_dest_label = _label(label="No external destination selected", xalign=0)
            self.backup_dest_label.set_hexpand(True)
            pick_dst_btn = Gtk.Button(label="Choose External Folder…")
            pick_dst_btn.add_css_class("nautical-secondary")
            pick_dst_btn.connect("clicked", self._on_pick_backup_dest)
            dst_row.append(self.backup_dest_label)
            dst_row.append(pick_dst_btn)
            dst_card.append(dst_row)

            opt_row = self._form_row(spacing=12)
            self.backup_name_entry = Gtk.Entry()
            self.backup_name_entry.set_placeholder_text("Optional folder name (default: nautical-backup-YYYYMMDD-HHMMSS)")
            self.backup_name_entry.set_hexpand(True)
            self.backup_excludes_check = Gtk.CheckButton(label="Exclude caches & Trash (.cache/, Trash/)")
            self.backup_excludes_check.set_active(True)
            opt_row.append(self.backup_name_entry)
            opt_row.append(self.backup_excludes_check)
            dst_card.append(opt_row)

            act_row = self._form_row()
            self.backup_dryrun_btn = Gtk.Button(label="Preview Backup (Dry Run)")
            self.backup_dryrun_btn.add_css_class("nautical-secondary")
            self.backup_dryrun_btn.connect("clicked", lambda *_: self._run_backup_action(dry_run=True))

            self.backup_run_btn = Gtk.Button(label="Execute Safe Backup…")
            self.backup_run_btn.add_css_class("nautical-primary")
            self.backup_run_btn.connect("clicked", lambda *_: self._run_backup_action(dry_run=False))
            act_row.append(self.backup_dryrun_btn)
            act_row.append(self.backup_run_btn)
            dst_card.append(act_row)
            box.append(dst_card)

            # Preview / output card
            out_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            out_card.add_css_class("nautical-card")
            ol = _label(label="Backup Preview & Log", xalign=0)
            ol.add_css_class("metric-value")
            out_card.append(ol)
            self.backup_output = Gtk.TextView()
            self.backup_output.set_editable(False)
            self.backup_output.set_monospace(True)
            self.backup_output.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.backup_output.add_css_class("mono-box")
            out_sc = Gtk.ScrolledWindow()
            out_sc.set_min_content_height(180)
            out_sc.set_child(self.backup_output)
            out_card.append(out_sc)
            box.append(out_card)

            return self._wrap_scroll(box)

        # ---- Page 4: Non-Destructive Restore ----

        def _build_restore_page(self) -> Gtk.Widget:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            box.set_margin_top(18)
            box.set_margin_bottom(18)
            box.set_margin_start(22)
            box.set_margin_end(22)

            intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            intro.add_css_class("nautical-card-twilight")
            it = _label(label="Read-Only Restore Preview & Non-Destructive Restore to NEW Paths", xalign=0)
            it.add_css_class("section-title")
            isub = _label(
                label="Browse a local backup read-only, select files, preview exact target paths, and copy ONLY to new non-existing paths.",
                xalign=0,
            )
            isub.add_css_class("section-subtitle")
            intro.append(it)
            intro.append(isub)
            box.append(intro)

            # Backup browser card
            browse_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            browse_card.add_css_class("nautical-card")
            top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            self.restore_backup_label = _label(label="No backup folder opened", xalign=0)
            self.restore_backup_label.set_hexpand(True)
            open_btn = Gtk.Button(label="Open Backup Folder…")
            open_btn.add_css_class("nautical-secondary")
            open_btn.connect("clicked", self._on_pick_restore_backup)
            self.restore_up_btn = Gtk.Button(label="Up")
            self.restore_up_btn.add_css_class("nautical-secondary")
            self.restore_up_btn.set_sensitive(False)
            self.restore_up_btn.connect("clicked", self._on_restore_up)
            top_row.append(self.restore_backup_label)
            top_row.append(self.restore_up_btn)
            top_row.append(open_btn)
            browse_card.append(top_row)

            self.restore_entries_list = Gtk.ListBox()
            self.restore_entries_list.add_css_class("nautical-list")
            self.restore_entries_list.set_selection_mode(Gtk.SelectionMode.NONE)
            sc_entries = Gtk.ScrolledWindow()
            sc_entries.set_min_content_height(180)
            sc_entries.set_child(self.restore_entries_list)
            browse_card.append(sc_entries)
            box.append(browse_card)

            # Destination + Preview card
            dest_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            dest_card.add_css_class("nautical-card")
            drow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            self.restore_dest_label = _label(label="No NEW restore destination selected", xalign=0)
            self.restore_dest_label.set_hexpand(True)
            pick_dest_btn = Gtk.Button(label="Choose NEW Destination…")
            pick_dest_btn.add_css_class("nautical-secondary")
            pick_dest_btn.connect("clicked", self._on_pick_restore_dest)
            drow.append(self.restore_dest_label)
            drow.append(pick_dest_btn)
            dest_card.append(drow)

            arow = self._form_row()
            preview_btn = Gtk.Button(label="Preview Restore Plan")
            preview_btn.add_css_class("nautical-secondary")
            preview_btn.connect("clicked", self._on_preview_restore)
            self.restore_apply_btn = Gtk.Button(label="Restore Selected to NEW Paths…")
            self.restore_apply_btn.add_css_class("nautical-primary")
            self.restore_apply_btn.set_sensitive(False)
            self.restore_apply_btn.connect("clicked", self._on_apply_restore)
            arow.append(preview_btn)
            arow.append(self.restore_apply_btn)
            dest_card.append(arow)

            self.restore_output = Gtk.TextView()
            self.restore_output.set_editable(False)
            self.restore_output.set_monospace(True)
            self.restore_output.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.restore_output.add_css_class("mono-box")
            rest_sc = Gtk.ScrolledWindow()
            rest_sc.set_min_content_height(150)
            rest_sc.set_child(self.restore_output)
            dest_card.append(rest_sc)
            box.append(dest_card)

            return self._wrap_scroll(box)

        # ---- Page 5: Recovery Guide ----

        def _build_guide_page(self) -> Gtk.Widget:
            self.guide_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            self.guide_container.set_margin_top(18)
            self.guide_container.set_margin_bottom(18)
            self.guide_container.set_margin_start(22)
            self.guide_container.set_margin_end(22)
            self._populate_guide(None)
            return self._wrap_scroll(self.guide_container)

        def _populate_guide(self, status: Optional[SystemStatus]) -> None:
            child = self.guide_container.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.guide_container.remove(child)
                child = nxt

            for sec in get_recovery_sections(status):
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                card.add_css_class("nautical-card")
                t = _label(label=sec.title, xalign=0)
                t.add_css_class("section-title")
                s = _label(label=sec.summary, xalign=0)
                s.add_css_class("section-subtitle")
                card.append(t)
                card.append(s)
                for item in sec.items:
                    lbl = _label(label=f"• {item}", xalign=0)
                    card.append(lbl)
                if sec.commands:
                    cmd_lbl = _label(
                        label="\n".join(f"$ {c}" for c in sec.commands),
                        xalign=0,
                        selectable=True,
                    )
                    cmd_lbl.add_css_class("mono-box")
                    card.append(cmd_lbl)
                self.guide_container.append(card)

        # ---- Data Refresh & Actions ----

        def _refresh_all_async(self) -> None:
            self._set_status_bar("Probing workstation storage, Snapper, and kernel layout (read-only)…")

            def _job():
                st = probe_system()
                maint = run_maintenance_diagnostics()
                snaps, snap_err = list_snapshots(config="root")
                return st, maint, snaps, snap_err

            def _done(result, exc) -> None:
                if exc is not None:
                    self._set_status_bar(f"Probe error: {exc}")
                    return
                st, maint, snaps, snap_err = result
                self._status = st
                self._maintenance = maint
                self._snapshots = snaps
                self._update_overview(st)
                self._populate_maintenance(maint)
                self._update_snapshots_ui(st, snaps, snap_err)
                self._populate_guide(st)
                self._set_status_bar(
                    "Read-only diagnostics complete. No packages, boot files, or locks were modified."
                )

            self._run_bg(_job, _done)

        def _update_overview(self, st: SystemStatus) -> None:
            subvol = f" (subvol={st.root_subvol})" if st.root_subvol else ""
            self.ov_root_val.set_text(f"{st.root_fstype}{subvol}")
            h_sv = f" (subvol={st.home_subvol})" if st.home_subvol else ""
            self.ov_home_val.set_text(f"{st.home_fstype or 'on root'}{h_sv}")

            if st.boot_on_esp:
                self.ov_esp_val.set_text(f"/boot is on FAT ESP ({st.esp_mount.fstype}) — NOT snapshotted")
            elif st.esp_mount:
                self.ov_esp_val.set_text(f"ESP at {st.esp_mount.target} ({st.esp_mount.fstype}) — NOT snapshotted")
            else:
                self.ov_esp_val.set_text("No separate ESP mount detected (never assumed covered)")

            if st.snapper_root_ready:
                self.ov_snapper_val.set_text(f"Ready (configs: {', '.join(st.snapper_configs)})")
            elif st.snapper_installed:
                self.ov_snapper_val.set_text("Installed, but 'root' config unavailable")
            else:
                self.ov_snapper_val.set_text("Not installed (gracefully disabled)")

            kernels = ", ".join(st.kernel_info.installed_kernels) or "none detected"
            lts_note = "LTS Ready" if st.kernel_info.has_lts_kernel else "No LTS found"
            self.ov_kernel_val.set_text(f"{lts_note} • Running {st.kernel_info.running_release}\n/boot: {kernels}")

            self.ov_tools_val.set_text(
                f"rsync: {'available' if st.rsync_installed else 'missing'}  •  "
                f"pkexec: {'available' if st.pkexec_installed else 'missing'}"
            )

            # Warnings box
            child = self.ov_warnings_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.ov_warnings_box.remove(child)
                child = nxt

            w_title = _label(label="Detected Notices & Recommendations", xalign=0)
            w_title.add_css_class("metric-value")
            self.ov_warnings_box.append(w_title)
            if not st.warnings:
                self.ov_warnings_box.append(_label(label="All checks look healthy.", xalign=0))
            else:
                for w in st.warnings:
                    self.ov_warnings_box.append(_label(label=f"• {w}", xalign=0))

        def _update_snapshots_ui(
            self,
            st: SystemStatus,
            snaps: list[SnapshotInfo],
            snap_err: Optional[str],
        ) -> None:
            self._clear_listbox(self.snap_listbox)
            self.snap_create_btn.set_sensitive(st.snapper_installed and st.pkexec_installed
                                               and st.root_fstype == "btrfs" and st.root_subvol in ("@", "/@"))
            self.diff_btn.set_sensitive(st.snapper_installed)

            if snap_err:
                self.snap_state_badge.set_text("Unavailable")
                self.snap_message_label.set_text(
                    f"Snapper root snapshots are currently unavailable: {snap_err}"
                )
                return

            count = saved_snapshot_count(snaps)
            self.snap_state_badge.set_text(f"{count} saved")
            self.snap_message_label.set_text(
                "Saved root snapshots. Entry #0 is the running system." if count
                else "No saved root snapshots. Entry #0 is the running system."
            )
            for s in snaps:
                row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
                num_lbl = Gtk.Label(label=f"#{s.number}", xalign=0)
                num_lbl.add_css_class("metric-value")
                num_lbl.set_width_chars(6)
                details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                details.set_hexpand(True)
                date_lbl = _label(label=f"{s.snap_type}  •  {s.date}", xalign=0)
                date_lbl.add_css_class("section-subtitle")
                desc_lbl = _label(label=s.description or "(no description)", xalign=0)
                details.append(date_lbl)
                details.append(desc_lbl)
                row_box.append(num_lbl)
                row_box.append(details)
                self.snap_listbox.append(row_box)

        def _on_create_snapshot_clicked(self, _btn) -> None:
            desc = self.snap_name_entry.get_text().strip()
            cleanup_options = ("number", "timeline", "empty")
            cleanup = cleanup_options[self.snap_cleanup_combo.get_selected()]
            try:
                cmd = build_create_snapshot_command(description=desc, config="root", cleanup=cleanup)
            except ValueError as exc:
                self._show_message("Invalid Snapshot Name", str(exc))
                return

            cmd_str = " ".join(shlex.quote(c) for c in cmd)

            def _do_create() -> None:
                self._set_status_bar("Requesting polkit authorization to create root snapshot…")
                self._run_bg(
                    lambda: create_root_snapshot(description=desc, config="root", cleanup=cleanup),
                    self._on_create_snapshot_done,
                )

            self._confirm(
                "Create Named Root Snapshot?",
                f"Polkit will prompt for administrator consent to run:\n\n{cmd_str}\n\n"
                "Note: Root Btrfs snapshots do not cover a separate FAT32 ESP.",
                "Authorize & Create",
                _do_create,
            )

        def _on_create_snapshot_done(self, result, exc) -> None:
            if exc is not None:
                self._show_message("Snapshot Error", str(exc))
                return
            snap_num, res = result
            if not res.ok:
                self._show_message(
                    "Snapshot Not Created",
                    res.stderr.strip() or res.stdout.strip() or f"Exited with code {res.returncode}",
                )
                self._set_status_bar("Snapshot creation cancelled or failed.")
                return
            self.snap_name_entry.set_text("")
            msg = f"Created root snapshot #{snap_num}." if snap_num is not None else "Created root snapshot."
            self._set_status_bar(msg)
            self._refresh_all_async()

        def _on_diff_clicked(self, _btn) -> None:
            try:
                a = int(self.diff_from_entry.get_text().strip())
                b = int(self.diff_to_entry.get_text().strip())
            except ValueError:
                self._show_message("Invalid Snapshot Numbers", "Enter two distinct integer snapshot numbers.")
                return

            self._set_status_bar(f"Computing diff summary for snapshots {a}..{b}…")
            self._run_bg(
                lambda: diff_snapshots(from_snapshot=a, to_snapshot=b, config="root"),
                self._on_diff_done,
            )

        def _on_diff_done(self, summary, exc) -> None:
            buf = self.diff_output.get_buffer()
            if exc is not None:
                buf.set_text(f"Error: {exc}")
                return
            if summary.error:
                buf.set_text(f"Diff unavailable: {summary.error}")
                self._set_status_bar("Snapshot diff failed.")
                return
            lines = [
                f"Snapper diff ({summary.config}: {summary.from_snapshot}..{summary.to_snapshot})",
                f"Added: {summary.added} | Modified: {summary.modified} | "
                f"Removed: {summary.removed} | Metadata: {summary.metadata_only} | "
                f"Total: {summary.total_changes}",
                "-" * 64,
            ]
            for e in summary.entries:
                lines.append(f"{e.status_flags:<8} {e.path}")
            if summary.truncated:
                lines.append("... output truncated ...")
            buf.set_text("\n".join(lines))
            self._set_status_bar(f"Diff complete: {summary.total_changes} change(s).")

        # ---- Backup Handlers ----

        def _on_add_backup_source(self, _btn) -> None:
            def _picked(path: Path) -> None:
                if path not in self._backup_sources:
                    self._backup_sources.append(path)
                    self._render_backup_sources()

            self._pick_folder("Select Source Folder to Back Up", _picked)

        def _on_clear_backup_sources(self, _btn) -> None:
            self._backup_sources.clear()
            self._render_backup_sources()

        def _render_backup_sources(self) -> None:
            self._clear_listbox(self.backup_sources_list)
            for p in self._backup_sources:
                self.backup_sources_list.append(_label(label=str(p), xalign=0))

        def _on_pick_backup_dest(self, _btn) -> None:
            def _picked(path: Path) -> None:
                self._backup_dest = path
                self.backup_dest_label.set_text(str(path))

            self._pick_folder("Select External Backup Destination", _picked)

        def _run_backup_action(self, dry_run: bool) -> None:
            if not self._backup_sources:
                self._show_message("No Sources Selected", "Add at least one source folder to back up.")
                return
            if self._backup_dest is None:
                self._show_message("No Destination Selected", "Choose an external destination folder first.")
                return

            excludes = DEFAULT_EXCLUDES if self.backup_excludes_check.get_active() else ()
            name = self.backup_name_entry.get_text().strip() or None
            try:
                plan = plan_rsync_backup(
                    sources=self._backup_sources,
                    destination_root=self._backup_dest,
                    backup_name=name,
                    dry_run=dry_run,
                    excludes=excludes,
                )
            except ValueError as exc:
                self._show_message("Backup Plan Blocked", str(exc))
                return

            cmd_str = " ".join(shlex.quote(c) for c in plan.argv)
            if dry_run:
                self._set_status_bar("Running read-only rsync dry run…")
                self._run_bg(lambda: execute_rsync_backup(plan), self._on_backup_done)
            else:
                def _do_exec() -> None:
                    self._set_status_bar("Running non-destructive rsync backup…")
                    self._run_bg(lambda: execute_rsync_backup(plan), self._on_backup_done)

                self._confirm(
                    "Run Non-Destructive Backup?",
                    f"Destination folder:\n{plan.backup_dir}\n\n"
                    f"Command:\n{cmd_str}\n\n"
                    "No existing files will be deleted or overwritten.",
                    "Start Backup",
                    _do_exec,
                )

        def _on_backup_done(self, result, exc) -> None:
            buf = self.backup_output.get_buffer()
            if exc is not None:
                buf.set_text(f"Backup error: {exc}")
                return
            mode = "DRY RUN (no files written)" if result.plan.dry_run else "BACKUP COMPLETE"
            lines = [
                f"Status      : {'OK' if result.ok else 'FAILED'} — {mode}",
                f"Destination : {result.plan.backup_dir}",
                f"Command     : {' '.join(shlex.quote(c) for c in result.plan.argv)}",
                f"Summary     : {result.summary_line}",
            ]
            if result.stderr.strip():
                lines.append(f"Stderr      : {result.stderr.strip()}")
            if result.files_listed:
                lines.append("-" * 64)
                lines.extend(result.files_listed[:200])
            buf.set_text("\n".join(lines))
            self._set_status_bar(f"{mode}: {result.summary_line}")

        # ---- Restore Handlers ----

        def _on_pick_restore_backup(self, _btn) -> None:
            def _picked(path: Path) -> None:
                self._restore_backup_root = path
                self._restore_subpath = ""
                self._last_restore_plan = None
                self.restore_apply_btn.set_sensitive(False)
                self._load_restore_entries()

            self._pick_folder("Open Local Backup Directory (Read-Only)", _picked)

        def _on_restore_up(self, _btn) -> None:
            if not self._restore_subpath:
                return
            parent = Path(self._restore_subpath).parent.as_posix()
            self._restore_subpath = "" if parent == "." else parent
            self._load_restore_entries()

        def _load_restore_entries(self) -> None:
            if self._restore_backup_root is None:
                return
            try:
                entries = list_backup_entries(self._restore_backup_root, subpath=self._restore_subpath)
            except ValueError as exc:
                self._show_message("Cannot Read Backup", str(exc))
                return

            loc = str(self._restore_backup_root)
            if self._restore_subpath:
                loc = f"{loc}/{self._restore_subpath}"
            self.restore_backup_label.set_text(loc)
            self.restore_up_btn.set_sensitive(bool(self._restore_subpath))

            self._clear_listbox(self.restore_entries_list)
            self._restore_checks.clear()

            for entry in entries:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                chk = Gtk.CheckButton()
                self._restore_checks.append((entry.relative_path, chk))
                row.append(chk)

                kind = "[DIR]" if entry.is_dir else "[FILE]"
                name_lbl = _label(label=f"{kind} {entry.relative_path}", xalign=0)
                name_lbl.set_hexpand(True)
                row.append(name_lbl)

                meta_lbl = _label(
                    label=("—" if entry.is_dir else _format_bytes(entry.size_bytes)) + f"  •  {entry.mtime_iso}",
                    xalign=1,
                )
                meta_lbl.add_css_class("section-subtitle")
                row.append(meta_lbl)

                if entry.is_dir:
                    open_sub = Gtk.Button(label="Open")
                    open_sub.add_css_class("nautical-secondary")
                    rel_copy = entry.relative_path
                    open_sub.connect("clicked", lambda _b, r=rel_copy: self._enter_restore_subpath(r))
                    row.append(open_sub)

                self.restore_entries_list.append(row)

        def _enter_restore_subpath(self, rel: str) -> None:
            self._restore_subpath = rel
            self._load_restore_entries()

        def _on_pick_restore_dest(self, _btn) -> None:
            def _picked(path: Path) -> None:
                self._restore_dest = path
                self.restore_dest_label.set_text(str(path))
                self._last_restore_plan = None
                self.restore_apply_btn.set_sensitive(False)

            self._pick_folder("Choose NEW Restore Destination Folder", _picked)

        def _on_preview_restore(self, _btn) -> None:
            if self._restore_backup_root is None:
                self._show_message("No Backup Opened", "Open a local backup directory first.")
                return
            if self._restore_dest is None:
                self._show_message("No Destination Selected", "Choose a NEW destination directory first.")
                return
            selected = [rel for rel, chk in self._restore_checks if chk.get_active()]
            if not selected:
                self._show_message("Nothing Selected", "Check one or more files or folders to restore.")
                return

            try:
                plan = plan_restore(
                    backup_root=self._restore_backup_root,
                    selected_relative_paths=selected,
                    destination_dir=self._restore_dest,
                )
            except ValueError as exc:
                self._show_message("Restore Plan Blocked", str(exc))
                return

            self._last_restore_plan = plan
            self.restore_apply_btn.set_sensitive(plan.is_safe)

            lines = [
                f"Restore Preview: {plan.file_count} file(s), {plan.dir_count} folder(s), "
                f"{_format_bytes(plan.total_bytes)}",
                f"Destination    : {plan.destination_dir}",
                f"Safety Status  : {'SAFE (all targets are NEW paths)' if plan.is_safe else 'BLOCKED (conflicts detected)'}",
                "-" * 64,
            ]
            for item in plan.items[:150]:
                tag = "[DIR] " if item.is_dir else "[FILE]"
                lines.append(f"{tag} {item.relative_path}  ==>  {item.target_path}")
            if len(plan.items) > 150:
                lines.append(f"... and {len(plan.items) - 150} more item(s)")
            if plan.unsupported:
                lines.append("")
                lines.append(
                    f"Unsupported entries ({len(plan.unsupported)} skipped — symlinks and special files are not restored):"
                )
                for u in plan.unsupported[:50]:
                    lines.append(f"  ~ {u}")
            if plan.conflicts:
                lines.append("")
                lines.append("Conflicts (existing files will NEVER be overwritten):")
                for c in plan.conflicts:
                    lines.append(f"  ! {c}")
            self.restore_output.get_buffer().set_text("\n".join(lines))
            self._set_status_bar("Restore preview complete. No files or folders were written.")

        def _on_apply_restore(self, _btn) -> None:
            plan = self._last_restore_plan
            if plan is None or not plan.is_safe:
                self._show_message("Preview Required", "Generate a conflict-free Restore Preview first.")
                return

            def _do_restore() -> None:
                self._set_status_bar("Restoring selected files and folders to NEW paths…")
                self._run_bg(lambda: execute_restore(plan), self._on_restore_done)

            extra = (
                f"\n\nNote: {len(plan.unsupported)} unsupported symlink/special file(s) will be skipped."
                if plan.unsupported
                else ""
            )
            self._confirm(
                "Restore Selected Files & Folders to NEW Paths?",
                f"Restore {plan.file_count} file(s) and {plan.dir_count} folder(s) "
                f"({_format_bytes(plan.total_bytes)}) into:\n"
                f"{plan.destination_dir}\n\n"
                f"Existing files will never be overwritten.{extra}",
                "Restore to New Paths",
                _do_restore,
            )

        def _on_restore_done(self, result, exc) -> None:
            buf = self.restore_output.get_buffer()
            if exc is not None:
                buf.set_text(f"Restore error: {exc}")
                return
            lines = [
                f"Restore Status   : {'SUCCESS' if result.ok else 'INCOMPLETE (see errors below)'}",
                f"Restored Files   : {len(result.restored_files)}",
                f"Restored Folders : {len(result.restored_dirs)}",
                f"Skipped Items    : {len(result.skipped_paths)}",
            ]
            if result.unsupported:
                lines.append(f"Unsupported Links/Specials Skipped: {len(result.unsupported)}")
            for p in result.restored_dirs[:50]:
                lines.append(f"  + [DIR]  {p}")
            for p in result.restored_files[:100]:
                lines.append(f"  + [FILE] {p}")
            for u in result.unsupported[:30]:
                lines.append(f"  ~ {u}")
            for e in result.errors:
                lines.append(f"  ! {e}")
            buf.set_text("\n".join(lines))
            self._last_restore_plan = None
            self.restore_apply_btn.set_sensitive(False)
            self._set_status_bar(
                f"Restored {len(result.restored_files)} file(s) and {len(result.restored_dirs)} folder(s)."
                if result.ok
                else f"Restore incomplete: {len(result.errors)} error(s)."
            )

    return NauticalWindow


def launch_gui(argv: Optional[list[str]] = None) -> int:
    """Start the GTK4 Nautical Recovery application."""
    Gtk, Gdk, Gio, GLib, Pango = _import_gtk()
    NauticalWindow = _window_type(Gtk, GLib, Pango)

    class NauticalApp(Gtk.Application):
        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)

        def do_startup(self) -> None:
            Gtk.Application.do_startup(self)
            css_path = Path(__file__).with_name("style.css")
            if css_path.exists():
                provider = Gtk.CssProvider()
                provider.load_from_path(str(css_path))
                display = Gdk.Display.get_default()
                if display is not None:
                    Gtk.StyleContext.add_provider_for_display(
                        display,
                        provider,
                        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                    )

        def do_activate(self) -> None:
            win = self.props.active_window
            if win is None:
                win = NauticalWindow(self)
            win.present()

    app = NauticalApp()
    return int(app.run(argv if argv is not None else sys.argv[:1]))
