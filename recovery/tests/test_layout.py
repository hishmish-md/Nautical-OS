"""Recovery layout regression tests without reading the running system."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import _path  # noqa: F401
from nautical_recovery import gui


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.gtk = Mock(ApplicationWindow=object)
        self.gtk.Box.side_effect = lambda **kw: Mock()
        window = gui._window_type(self.gtk, None, Mock())
        self.win = window.__new__(window)
        self.win._compact = True
        self.win._form_rows = []
        self.win._card_rows = {}
        self.win._tabs = Mock()
        self.win._choice = Mock()
        self.win.stack = Mock()

    def resize(self, width):
        self.win._on_width(SimpleNamespace(get_width=lambda: width), None)

    def test_resize_preserves_existing_widgets_and_page(self):
        form = self.win._form_row()
        cards = [object() for _ in range(6)]
        self.win._card_pairs("overview", cards, 14)
        rows = self.win._card_rows["overview"]
        self.assertEqual([item.args[0] for row in rows for item in row.append.call_args_list], cards)
        for width, compact in [(1024, False), (624, True), (2560, False), (600, True)]:
            with self.subTest(width=width):
                self.resize(width)
                orientation = self.gtk.Orientation
                for row in [form] + rows:
                    row.set_orientation.assert_called_with(
                        orientation.VERTICAL if compact else orientation.HORIZONTAL
                    )
                    row.set_homogeneous.assert_called_with(row is not form and not compact)
                self.win._tabs.set_visible.assert_called_with(not compact)
                self.win._choice.set_visible.assert_called_with(compact)
        self.win.stack.set_visible_child_name.assert_not_called()
        self.win._choice.set_selected.assert_not_called()
        self.assertEqual(sum(row.append.call_count for row in rows), 6)

    def test_diagnostic_refresh_replaces_rows_and_obeys_current_width(self):
        self.resize(1024)
        self.win._card_pairs("maintenance", list(range(4)), 12)
        old = self.win._card_rows["maintenance"]
        self.win._card_pairs("maintenance", list(range(4)), 12)
        new = self.win._card_rows["maintenance"]
        self.resize(600)
        for row in old:
            row.set_orientation.assert_called_once_with(self.gtk.Orientation.HORIZONTAL)
        for row in new:
            row.set_orientation.assert_called_with(self.gtk.Orientation.VERTICAL)

    def test_all_pages_sync_in_both_directions_without_recursion(self):
        names = ("overview", "maintenance", "snapshots", "backup", "restore", "guide")
        self.win._pages = [SimpleNamespace(get_name=lambda n=n: n) for n in names]
        choice, stack = self.win._choice, self.win.stack
        for index, name in enumerate(names):
            choice.get_selected.return_value = index
            stack.get_visible_child_name.return_value = None
            self.win._choose_page(choice, None)
            stack.set_visible_child_name.assert_called_with(name)
            stack.get_visible_child_name.return_value = name
            self.win._choose_page(choice, None)
            choice.get_selected.return_value = 0xffffffff  # GTK_INVALID_LIST_POSITION
            self.win._choose_page(choice, None)
            self.win._sync_choice(stack, None)
            choice.set_selected.assert_called_with(index)
        self.assertEqual(stack.set_visible_child_name.call_count, len(names))

    def test_scroll_fallback_for_wide_content(self):
        content = object()
        scroller = self.win._wrap_scroll(content)
        automatic = self.gtk.PolicyType.AUTOMATIC
        scroller.set_policy.assert_called_once_with(automatic, automatic)
        scroller.set_child.assert_called_once_with(content)

    def test_recreated_surface_uses_current_width_and_drops_old_subscription(self):
        self.win.get_surface = Mock()
        for width in (1024, 624):
            surface = Mock()
            surface.get_width.return_value = width
            self.win.get_surface.return_value = surface
            self.win._watch_width(None)
            surface.connect.assert_called_once_with("notify::width", self.win._on_width)
            self.win._choice.set_visible.assert_called_with(width == 624)
            self.win.get_surface.return_value = None
            self.win._unwatch_width(None)
            surface.disconnect.assert_called_once_with(surface.connect.return_value)


class GtkLayoutTests(unittest.TestCase):
    def test_window_and_all_pages_fit_a_half_screen_when_gtk_available(self):
        try:
            Gtk, Gdk, _, GLib, Pango = gui._import_gtk()
        except gui.GtkUnavailableError:
            self.skipTest("GTK4 unavailable")
        if not Gtk.init_check() or Gdk.Display.get_default() is None:
            self.skipTest("A display or virtual display is needed for GTK measurements")
        display = Gdk.Display.get_default()
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(gui.__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.addCleanup(Gtk.StyleContext.remove_provider_for_display, display, css)
        window = gui._window_type(Gtk, GLib, Pango)
        with patch.object(window, "_refresh_all_async"):
            win = window(None)
        self.addCleanup(win.destroy)
        self.assertEqual(len(win._pages), 6)
        win.restore_backup_label.set_text("/backup/" + "a" * 255)
        win.ov_kernel_val.set_text("kernel-" + "b" * 255)
        win._set_status_bar("file-" + "c" * 255)
        for width in (1024, 624, 2560, 600):
            win._on_width(SimpleNamespace(get_width=lambda: width), None)
            self.assertLessEqual(win.get_titlebar().measure(Gtk.Orientation.HORIZONTAL, -1)[0], width)
            self.assertLessEqual(win.measure(Gtk.Orientation.HORIZONTAL, -1)[0], width)
            self.assertLessEqual(win.measure(Gtk.Orientation.VERTICAL, width)[0], 700)
            for i, page in enumerate(win._pages):
                win._choice.set_selected(i)
                self.assertEqual(win.stack.get_visible_child_name(), page.get_name())
                scroller = page.get_child()
                self.assertEqual(scroller.get_policy()[0], Gtk.PolicyType.AUTOMATIC)
                content = scroller.get_child()
                if isinstance(content, Gtk.Viewport):
                    content = content.get_child()
                self.assertLessEqual(content.measure(Gtk.Orientation.HORIZONTAL, -1)[0], width)


if __name__ == "__main__":
    unittest.main()
