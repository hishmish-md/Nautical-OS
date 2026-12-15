"""GTK4 Application entry point for Nautical Live Welcome."""

from __future__ import annotations

from pathlib import Path
import sys

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, Gtk

from .window import NauticalWelcomeWindow

APPLICATION_ID = "org.nautical.LiveWelcome"
STYLESHEET_PATH = Path(__file__).resolve().parent / "style.css"


class NauticalWelcomeApp(Gtk.Application):
    """Single-instance GTK4 application for Nautical live ISO welcome."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APPLICATION_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self._window: NauticalWelcomeWindow | None = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        self._load_css()
        self._register_app_actions_and_accels()

    def do_activate(self) -> None:
        if self._window is None:
            self._window = NauticalWelcomeWindow(self)
        self._window.present()

    def _load_css(self) -> None:
        display = Gdk.Display.get_default()
        if display is None or not STYLESHEET_PATH.is_file():
            return
        provider = Gtk.CssProvider()
        provider.load_from_path(str(STYLESHEET_PATH))
        Gtk.StyleContext.add_provider_for_display(
            display,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _register_app_actions_and_accels(self) -> None:
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda _a, _p: self.quit())
        self.add_action(quit_action)

        accels = {
            "app.quit": ["<Ctrl>q"],
            "win.nav-welcome": ["<Ctrl>1", "<Alt>1"],
            "win.nav-details": ["<Ctrl>2", "<Alt>2"],
            "win.nav-handbook": ["<Ctrl>3", "<Alt>3", "F1"],
            "win.install": ["<Alt>i", "<Ctrl>Return"],
            "win.terminal": ["<Alt>t"],
            "win.files": ["<Alt>f"],
            "win.network": ["<Alt>n"],
            "win.refresh": ["F5", "<Ctrl>r"],
            "win.power-menu": ["<Alt>p"],
        }
        for detailed_action, shortcuts in accels.items():
            self.set_accels_for_action(detailed_action, shortcuts)


def main(argv: list[str] | None = None) -> int:
    app = NauticalWelcomeApp()
    return int(app.run(argv if argv is not None else sys.argv))
