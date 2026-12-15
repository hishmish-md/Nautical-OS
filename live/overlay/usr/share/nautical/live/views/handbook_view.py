"""Offline Handbook view with topic navigation and prev/next controls."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gtk, Pango

from ..handbook_data import HANDBOOK_TOPICS, HandbookTopic


class HandbookView(Gtk.Box):
    """Fully offline handbook with keyboard-accessible topic list and reading pane."""

    def __init__(
        self,
        *,
        on_back: Callable[[], None],
        compact: bool = False,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add_css_class("page-body")
        self.set_hexpand(True)
        self.set_vexpand(True)

        self._current_index = 0

        # Header
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.set_hexpand(True)

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_col.set_hexpand(True)

        title = Gtk.Label(label="Offline Handbook")
        title.add_css_class("page-title")
        title.set_xalign(0.0)
        title_col.append(title)

        subtitle = Gtk.Label(
            label="Installation guidance, encryption notes, model profiles, and shortcuts."
        )
        subtitle.add_css_class("page-subtitle")
        subtitle.set_xalign(0.0)
        subtitle.set_wrap(True)
        subtitle.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title_col.append(subtitle)
        header.append(title_col)

        back_btn = Gtk.Button(label="Back")
        back_btn.add_css_class("ghost-button")
        back_btn.set_valign(Gtk.Align.CENTER)
        back_btn.set_tooltip_text("Return to Welcome (Ctrl+1 or Esc)")
        back_btn.connect("clicked", lambda _btn: on_back())
        header.append(back_btn)
        self.append(header)

        # Split body: left topic list + right reading pane
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        body.set_hexpand(True)
        body.set_vexpand(True)
        self.append(body)

        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.add_css_class("handbook-sidebar")
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.set_size_request(168 if compact else 196, -1)
        sidebar_scroll.set_hexpand(False)
        sidebar_scroll.set_vexpand(True)

        self._topic_list = Gtk.ListBox()
        self._topic_list.add_css_class("handbook-list")
        self._topic_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._topic_list.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["Handbook topics"],
        )

        for topic in HANDBOOK_TOPICS:
            row = Gtk.ListBoxRow()
            label = Gtk.Label(label=topic.title)
            label.add_css_class("handbook-topic-label")
            label.set_xalign(0.0)
            label.set_wrap(True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            row.set_child(label)
            self._topic_list.append(row)

        self._topic_list.connect("row-selected", self._on_topic_selected)
        sidebar_scroll.set_child(self._topic_list)
        body.append(sidebar_scroll)

        # Right column: scrollable reader + footer prev/next nav
        reader_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        reader_col.set_hexpand(True)
        reader_col.set_vexpand(True)
        body.append(reader_col)

        self._reader_scroll = Gtk.ScrolledWindow()
        self._reader_scroll.add_css_class("handbook-reader")
        self._reader_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._reader_scroll.set_hexpand(True)
        self._reader_scroll.set_vexpand(True)

        self._article_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._article_box.set_hexpand(True)
        self._reader_scroll.set_child(self._article_box)
        reader_col.append(self._reader_scroll)

        # Prev / Next topic navigation bar
        nav_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        nav_row.set_hexpand(True)

        self._prev_btn = Gtk.Button(label="← Previous")
        self._prev_btn.add_css_class("ghost-button")
        self._prev_btn.connect("clicked", lambda _btn: self.select_topic(self._current_index - 1))
        nav_row.append(self._prev_btn)

        self._counter_label = Gtk.Label(label="")
        self._counter_label.add_css_class("page-subtitle")
        self._counter_label.set_hexpand(True)
        self._counter_label.set_halign(Gtk.Align.CENTER)
        nav_row.append(self._counter_label)

        self._next_btn = Gtk.Button(label="Next →")
        self._next_btn.add_css_class("ghost-button")
        self._next_btn.connect("clicked", lambda _btn: self.select_topic(self._current_index + 1))
        nav_row.append(self._next_btn)

        reader_col.append(nav_row)

        # Select initial topic
        self.select_topic(0)

    def select_topic(self, index: int) -> None:
        """Select a handbook topic by index."""
        if not HANDBOOK_TOPICS:
            return
        clamped = max(0, min(index, len(HANDBOOK_TOPICS) - 1))
        row = self._topic_list.get_row_at_index(clamped)
        if row is not None:
            self._topic_list.select_row(row)

    def _on_topic_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        idx = row.get_index()
        if 0 <= idx < len(HANDBOOK_TOPICS):
            self._current_index = idx
            self._render_topic(HANDBOOK_TOPICS[idx])

    def _clear_article(self) -> None:
        child = self._article_box.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._article_box.remove(child)
            child = next_child

    def _render_topic(self, topic: HandbookTopic) -> None:
        self._clear_article()

        heading = Gtk.Label(label=topic.title)
        heading.add_css_class("handbook-heading")
        heading.set_xalign(0.0)
        heading.set_wrap(True)
        heading.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._article_box.append(heading)

        sub = Gtk.Label(label=topic.subtitle)
        sub.add_css_class("page-subtitle")
        sub.set_xalign(0.0)
        sub.set_wrap(True)
        sub.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._article_box.append(sub)

        for section in topic.sections:
            sec_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            sec_box.set_margin_top(6)

            s_title = Gtk.Label(label=section.heading)
            s_title.add_css_class("handbook-section-title")
            s_title.set_xalign(0.0)
            s_title.set_wrap(True)
            s_title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            sec_box.append(s_title)

            for paragraph in section.paragraphs:
                p_label = Gtk.Label(label=paragraph)
                p_label.add_css_class("handbook-paragraph")
                p_label.set_xalign(0.0)
                p_label.set_wrap(True)
                p_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                p_label.set_selectable(True)
                sec_box.append(p_label)

            for bullet in section.bullets:
                b_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
                b_row.set_hexpand(True)

                dot = Gtk.Label(label="•")
                dot.add_css_class("fact-dot")
                dot.set_valign(Gtk.Align.START)
                b_row.append(dot)

                b_label = Gtk.Label(label=bullet)
                b_label.add_css_class("handbook-bullet")
                b_label.set_xalign(0.0)
                b_label.set_hexpand(True)
                b_label.set_wrap(True)
                b_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                b_label.set_selectable(True)
                b_row.append(b_label)

                sec_box.append(b_row)

            self._article_box.append(sec_box)

        # Reset scroll to top
        vadj = self._reader_scroll.get_vadjustment()
        if vadj is not None:
            vadj.set_value(0.0)

        total = len(HANDBOOK_TOPICS)
        self._counter_label.set_text(f"Topic {self._current_index + 1} of {total}")
        self._prev_btn.set_sensitive(self._current_index > 0)
        self._next_btn.set_sensitive(self._current_index < total - 1)
