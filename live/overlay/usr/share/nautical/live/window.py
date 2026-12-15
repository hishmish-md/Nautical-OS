"""Main frameless frosted-card GTK4 window for Nautical Live Welcome."""

from __future__ import annotations

from collections.abc import Callable
import subprocess

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .artwork import create_brand_mark
from .launcher import (
    LaunchResult,
    launch_file_manager,
    launch_installer,
    launch_network_editor,
    launch_terminal,
    trigger_power_action,
)
from .preflight import collect_preflight
from .views import DetailsView, HandbookView, WelcomeView

TARGET_WIDTH = 840
TARGET_HEIGHT = 530


def compute_window_geometry(mon_w: int, mon_h: int) -> tuple[int, int, bool]:
    """Compute responsive card size and compact flag for 1024x768, 800x600, or smaller."""
    safe_w = max(600, mon_w - 28)
    safe_h = max(440, mon_h - 36)
    win_w = min(TARGET_WIDTH, safe_w)
    win_h = min(TARGET_HEIGHT, safe_h)
    compact = win_w < 820 or mon_w <= 840 or mon_h <= 620
    return (win_w, win_h, compact)


def _detect_monitor_metrics() -> tuple[int, int, int]:
    """Return (width, height, scale_factor) of the first available monitor."""
    display = Gdk.Display.get_default()
    if display is None:
        return (1024, 768, 1)

    monitors = display.get_monitors()
    if monitors is not None and monitors.get_n_items() > 0:
        monitor = monitors.get_item(0)
        if isinstance(monitor, Gdk.Monitor):
            geom = monitor.get_geometry()
            scale = max(1, int(monitor.get_scale_factor()))
            if geom.width > 0 and geom.height > 0:
                return (int(geom.width), int(geom.height), scale)

    return (1024, 768, 1)


class NauticalWelcomeWindow(Gtk.ApplicationWindow):
    """Frameless, low-noise centered frosted card welcome window."""

    def __init__(self, application: Gtk.Application) -> None:
        super().__init__(application=application, title="Welcome to Nautical")
        self.add_css_class("nautical-window")
        self.set_decorated(False)
        self.set_resizable(True)

        mon_w, mon_h, scale_factor = _detect_monitor_metrics()
        win_w, win_h, compact = compute_window_geometry(mon_w, mon_h)

        self.set_default_size(win_w, win_h)
        self.set_size_request(min(620, win_w), min(440, win_h))

        self._notice_timeout_id: int | None = None
        self._active_page = "welcome"
        self._installer_proc: subprocess.Popen[str] | None = None

        # Outer card shell (gives clean rounded frosted frame)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("nautical-card")
        if compact:
            card.add_css_class("compact")
        card.set_hexpand(True)
        card.set_vexpand(True)
        self.set_child(card)

        # Top drag handle bar
        window_handle = Gtk.WindowHandle()
        top_bar = Gtk.CenterBox()
        top_bar.add_css_class("top-bar")
        window_handle.set_child(top_bar)
        card.append(window_handle)

        # Top-left: brand mark + editorial wordmark
        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        brand_box.set_valign(Gtk.Align.CENTER)
        brand_box.append(create_brand_mark(size=20, scale_factor=scale_factor))

        wordmark = Gtk.Label(label="NAUTICAL")
        wordmark.add_css_class("brand-wordmark")
        brand_box.append(wordmark)

        live_badge = Gtk.Label(label="LIVE")
        live_badge.add_css_class("brand-badge")
        brand_box.append(live_badge)
        top_bar.set_start_widget(brand_box)

        # Top-center: minimal segmented view switcher
        nav_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        nav_strip.add_css_class("nav-strip")
        nav_strip.set_valign(Gtk.Align.CENTER)

        self._nav_buttons: dict[str, Gtk.Button] = {}
        nav_items = (
            ("welcome", "Welcome", "Welcome screen (Ctrl+1)"),
            ("details", "System Check", "Hardware & payload preflight (Ctrl+2)"),
            ("handbook", "Handbook", "Offline installation handbook (Ctrl+3 or F1)"),
        )
        for page_name, label_text, tooltip in nav_items:
            btn = Gtk.Button(label=label_text)
            btn.add_css_class("nav-tab")
            btn.set_tooltip_text(tooltip)
            btn.connect("clicked", lambda _b, name=page_name: self.navigate_to(name))
            nav_strip.append(btn)
            self._nav_buttons[page_name] = btn
        top_bar.set_center_widget(nav_strip)

        # Top-right: power menu button + popover
        self._power_button = Gtk.MenuButton()
        self._power_button.add_css_class("power-trigger")
        self._power_button.set_label("Power ▾")
        self._power_button.set_tooltip_text("Power & session options (Alt+P)")
        self._power_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["Power menu"],
        )
        self._power_button.set_popover(self._build_power_popover())
        top_bar.set_end_widget(self._power_button)

        # Main view stack
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(120)
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        card.append(self._stack)

        self._welcome_view = WelcomeView(
            on_install=self.action_install,
            on_open_details=lambda: self.navigate_to("details"),
            on_open_handbook=lambda: self.navigate_to("handbook"),
            on_launch_terminal=self.action_terminal,
            on_launch_files=self.action_files,
            on_launch_network=self.action_network,
            scale_factor=scale_factor,
            compact=compact,
        )
        self._details_view = DetailsView(
            on_refresh=self.refresh_preflight,
            on_back=lambda: self.navigate_to("welcome"),
        )
        self._handbook_view = HandbookView(
            on_back=lambda: self.navigate_to("welcome"),
            compact=compact,
        )

        self._stack.add_named(self._welcome_view, "welcome")
        self._stack.add_named(self._details_view, "details")
        self._stack.add_named(self._handbook_view, "handbook")

        # Subtle inline feedback banner
        self._notice_revealer = Gtk.Revealer()
        self._notice_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self._notice_revealer.set_transition_duration(140)
        self._notice_revealer.set_reveal_child(False)

        notice_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        notice_wrap.set_margin_start(18)
        notice_wrap.set_margin_end(18)
        notice_wrap.set_margin_bottom(12)

        self._notice_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._notice_banner.add_css_class("notice-banner")
        self._notice_banner.set_hexpand(True)

        self._notice_label = Gtk.Label(label="")
        self._notice_label.set_xalign(0.0)
        self._notice_label.set_hexpand(True)
        self._notice_label.set_wrap(True)
        self._notice_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._notice_banner.append(self._notice_label)

        dismiss_btn = Gtk.Button(label="Dismiss")
        dismiss_btn.add_css_class("link-button")
        dismiss_btn.connect("clicked", lambda _b: self._hide_notice())
        self._notice_banner.append(dismiss_btn)

        notice_wrap.append(self._notice_banner)
        self._notice_revealer.set_child(notice_wrap)
        card.append(self._notice_revealer)

        # Register window-scoped actions & keyboard handlers
        self._register_actions()

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

        # Initial state & live preflight check
        self.navigate_to("welcome")
        self.refresh_preflight(announce=False)

        # Give primary CTA initial keyboard focus for smooth keyboard-first UX
        self._welcome_view.install_button.grab_focus()

    def _build_power_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.add_css_class("power-popover")

        menu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        menu_box.set_size_request(196, -1)

        close_btn = Gtk.Button(label="Close Welcome")
        close_btn.add_css_class("power-item")
        close_btn.set_tooltip_text("Close this welcome card and return to Openbox (Super+Space to reopen)")
        close_btn.connect(
            "clicked",
            lambda _b: (popover.popdown(), self.close()),
        )
        menu_box.append(close_btn)

        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        menu_box.append(sep)

        restart_btn = Gtk.Button(label="Restart Live System…")
        restart_btn.add_css_class("power-item")
        restart_btn.connect(
            "clicked",
            lambda _b: (popover.popdown(), self._prompt_power_confirmation("reboot")),
        )
        menu_box.append(restart_btn)

        poweroff_btn = Gtk.Button(label="Power Off…")
        poweroff_btn.add_css_class("power-item")
        poweroff_btn.add_css_class("destructive")
        poweroff_btn.connect(
            "clicked",
            lambda _b: (popover.popdown(), self._prompt_power_confirmation("poweroff")),
        )
        menu_box.append(poweroff_btn)

        popover.set_child(menu_box)
        return popover

    def _register_actions(self) -> None:
        actions: tuple[tuple[str, Callable[[], None]], ...] = (
            ("nav-welcome", lambda: self.navigate_to("welcome")),
            ("nav-details", lambda: self.navigate_to("details")),
            ("nav-handbook", lambda: self.navigate_to("handbook")),
            ("install", self.action_install),
            ("terminal", self.action_terminal),
            ("files", self.action_files),
            ("network", self.action_network),
            ("refresh", self.refresh_preflight),
            ("power-menu", lambda: self._power_button.popup()),
        )
        for name, callback in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, cb=callback: cb())
            self.add_action(action)

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            if self._notice_revealer.get_reveal_child():
                self._hide_notice()
                return True
            if self._active_page != "welcome":
                self.navigate_to("welcome")
                return True
        return False

    def navigate_to(self, page_name: str) -> None:
        """Switch active page and update segmented tab state."""
        if page_name not in self._nav_buttons:
            return
        self._active_page = page_name
        self._stack.set_visible_child_name(page_name)
        for name, btn in self._nav_buttons.items():
            if name == page_name:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

    def refresh_preflight(self, *, announce: bool = True) -> None:
        """Run read-only hardware and media preflight checks and refresh views."""
        report = collect_preflight()
        self._welcome_view.update_preflight(report)
        self._details_view.update_preflight(report)
        if announce:
            self.show_notice(
                f"Preflight updated at {report.collected_at}: {report.compact_status_line()}"
            )

    def _handle_launch_result(self, result: LaunchResult) -> None:
        self.show_notice(result.message, is_error=not result.ok)

    def action_install(self) -> None:
        if self._installer_proc is not None and self._installer_proc.poll() is None:
            self.show_notice("Nautical Installer is already running.")
            return

        def _on_installer_exit(exit_result: LaunchResult) -> None:
            GLib.idle_add(self._finish_installer_watch, exit_result)

        result, proc = launch_installer(on_exit=_on_installer_exit)
        self._installer_proc = proc
        self._handle_launch_result(result)

    def _finish_installer_watch(self, exit_result: LaunchResult) -> bool:
        self._installer_proc = None
        if not exit_result.ok:
            self.show_notice(exit_result.message, is_error=True)
        return False

    def action_terminal(self) -> None:
        self._handle_launch_result(launch_terminal())

    def action_files(self) -> None:
        self._handle_launch_result(launch_file_manager())

    def action_network(self) -> None:
        self._handle_launch_result(launch_network_editor())

    def show_notice(self, message: str, *, is_error: bool = False) -> None:
        """Display a non-blocking feedback banner at the bottom of the card."""
        if self._notice_timeout_id is not None:
            GLib.source_remove(self._notice_timeout_id)
            self._notice_timeout_id = None

        self._notice_label.set_text(message)
        if is_error:
            self._notice_banner.add_css_class("notice-error")
        else:
            self._notice_banner.remove_css_class("notice-error")

        self._notice_revealer.set_reveal_child(True)
        timeout_ms = 9000 if is_error else 4200
        self._notice_timeout_id = GLib.timeout_add(timeout_ms, self._on_notice_timeout)

    def _on_notice_timeout(self) -> bool:
        self._notice_timeout_id = None
        self._notice_revealer.set_reveal_child(False)
        return False

    def _hide_notice(self) -> None:
        if self._notice_timeout_id is not None:
            GLib.source_remove(self._notice_timeout_id)
            self._notice_timeout_id = None
        self._notice_revealer.set_reveal_child(False)

    def _prompt_power_confirmation(self, action: str) -> None:
        """Present an explicit confirmation dialog before reboot or poweroff."""
        is_reboot = action == "reboot"
        heading_text = "Restart Live System?" if is_reboot else "Power Off Computer?"
        body_text = (
            "Any unsaved work in the live session will be lost. The computer will reboot."
            if is_reboot
            else "Any unsaved work in the live session will be lost. The computer will shut down."
        )
        confirm_label = "Restart" if is_reboot else "Power Off"

        dialog = Gtk.Window(
            transient_for=self,
            modal=True,
            decorated=False,
            resizable=False,
            title=heading_text,
        )
        dialog.add_css_class("nautical-dialog")
        dialog.set_default_size(390, -1)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("dialog-card")
        dialog.set_child(card)

        title = Gtk.Label(label=heading_text)
        title.add_css_class("page-title")
        title.set_xalign(0.0)
        title.set_wrap(True)
        card.append(title)

        body = Gtk.Label(label=body_text)
        body.add_css_class("handbook-paragraph")
        body.set_xalign(0.0)
        body.set_wrap(True)
        body.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        card.append(body)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.END)
        btn_row.set_margin_top(6)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.add_css_class("ghost-button")
        cancel_btn.connect("clicked", lambda _b: dialog.close())
        btn_row.append(cancel_btn)

        confirm_btn = Gtk.Button(label=confirm_label)
        confirm_btn.add_css_class("danger-button")

        def _do_confirm(_btn: Gtk.Button) -> None:
            dialog.close()
            result = trigger_power_action(action)
            if not result.ok:
                self.show_notice(result.message, is_error=True)

        confirm_btn.connect("clicked", _do_confirm)
        btn_row.append(confirm_btn)
        card.append(btn_row)

        key_ctrl = Gtk.EventControllerKey()

        def _on_dialog_key(
            _ctrl: Gtk.EventControllerKey,
            keyval: int,
            _keycode: int,
            _state: Gdk.ModifierType,
        ) -> bool:
            if keyval == Gdk.KEY_Escape:
                dialog.close()
                return True
            return False

        key_ctrl.connect("key-pressed", _on_dialog_key)
        dialog.add_controller(key_ctrl)

        dialog.present()
        cancel_btn.grab_focus()
