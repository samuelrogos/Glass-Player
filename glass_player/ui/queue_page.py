"""The Queue page: the song that plays now and what Spotify will play after it. Click a song to jump to it.

The list comes from Spotify (GET /me/player/queue) and is only fetched while this page is on screen; it follows
the song that plays. Spotify can't reorder or remove queue entries, so this page doesn't pretend to either:
it shows the queue, jumps ahead in it, and songs are added with the + at the end of a song row.
"""

from __future__ import annotations

from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .. import lrc
from ..engine import Engine
from ..spotify_api import Track
from . import thumbs
from .widgets import CENTER, H, START, V, EmptyState, box, button, icon, label, margins, smooth_scroll, spinner


class QueueRow(Gtk.ListBoxRow):
    """One song of the queue. `places` is how far ahead it is: 0 for the song playing now, 1 for the next one…"""

    def __init__(self, track: Track, places: int, local_cover: Optional[Callable] = None) -> None:
        super().__init__()
        self.track = track
        self.places = places
        self.set_activatable(places > 0)
        self.set_selectable(False)
        inner = box(H, 12, css=["trow"])
        if places == 0:
            inner.add_css_class("current")
        self.lead = Gtk.Stack()
        self.lead.set_valign(CENTER)
        self.lead.set_size_request(30, -1)
        number = label(str(places) if places else "", ["trow-index"], xalign=1.0)
        number.set_width_chars(3)
        self.speaker = icon("speaker-high", 15, ["trow-playing"])
        self.lead.add_named(number, "n")
        self.lead.add_named(self.speaker, "s")
        self.lead.set_visible_child_name("s" if places == 0 else "n")
        inner.append(self.lead)

        self.thumb = thumbs.Thumb(40, ("trow-thumb",))
        inner.append(self.thumb)

        text = box(V, 1, hexpand=True, valign=CENTER)
        text.append(label(track.name, ["trow-title"], ellipsize=True))
        text.append(label(track.artists, ["trow-sub"], ellipsize=True))
        inner.append(text)

        if track.is_local:
            tag = label("LOCAL", ["trow-tag"])
            tag.set_valign(CENTER)
            tag.set_halign(CENTER)
            inner.append(tag)

        album = label(track.album, ["trow-album"], ellipsize=True)
        album.set_width_chars(22)
        album.set_max_width_chars(22)
        album.set_valign(CENTER)
        inner.append(album)

        duration = label(lrc.fmt_time(track.duration_ms / 1000.0) if track.duration_ms else "", ["trow-dur"], xalign=1.0)
        duration.set_width_chars(5)
        duration.set_valign(CENTER)
        inner.append(duration)
        self.set_child(inner)

        have = thumbs.peek(track.image_url) if track.image_url else None
        self.thumb.set_texture(have, animate=False)
        if track.image_url and have is None:
            thumbs.request(track.image_url, self.thumb.set_texture)
        elif not track.image_url and track.is_local and local_cover is not None:
            def found(url: str) -> None:
                if not url:
                    return
                tex = thumbs.peek(url)
                if tex is not None:
                    self.thumb.set_texture(tex)
                else:
                    thumbs.request(url, self.thumb.set_texture)

            local_cover(track, found, lambda: self.get_root() is not None)


class QueuePage(Gtk.Box):
    key = "queue"

    def __init__(self, engine: Engine, go_settings: Callable[[], None]) -> None:
        super().__init__(orientation=V, spacing=14)
        self.engine = engine
        self.go_settings = go_settings
        self._signature: tuple = ()
        self._now_row: Optional[QueueRow] = None
        margins(self, top=4, end=14, bottom=10, start=14)

        head = box(H, 18)
        tile = box(V, css=["cover", "tile-queue"], halign=START, valign=CENTER)
        tile.set_size_request(132, 132)
        glyph = icon("queue", 56, ["cover-heart"])
        glyph.set_halign(CENTER)
        glyph.set_valign(CENTER)
        glyph.set_vexpand(True)
        tile.append(glyph)
        head.append(tile)

        info = box(V, 6, hexpand=True, valign=CENTER)
        info.append(label("UP NEXT", ["card-title"]))
        info.append(label("Queue", ["track-head-title"], ellipsize=True))
        self.subtitle = label("", ["page-subtitle"], ellipsize=True)
        info.append(self.subtitle)
        actions = box(H, 8)
        actions.set_margin_top(8)
        self.refresh_btn = button("Refresh", icon_name="arrows-clockwise", on_click=lambda *_: engine.refresh_queue())
        self.spin = spinner(18)
        self.spin.set_margin_start(6)
        actions.append(self.refresh_btn)
        actions.append(self.spin)
        info.append(actions)
        head.append(info)
        self.append(head)

        self.list = Gtk.ListBox()
        self.list.add_css_class("queue-list")
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list.set_activate_on_single_click(False)
        self.list.connect("row-activated", self._activated)
        self.scroller = smooth_scroll(Gtk.ScrolledWindow())
        self.scroller.set_child(self.list)
        self.scroller.set_vexpand(True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.add_css_class("glass")

        self.message = EmptyState()
        self.body = Gtk.Stack()
        self.body.set_vexpand(True)
        self.body.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.body.set_transition_duration(220)
        self.body.add_named(self.scroller, "list")
        self.body.add_named(self.message, "message")
        self.append(self.body)

        self.connect("map", lambda *_: engine.watch_queue(True))
        self.connect("unmap", lambda *_: engine.watch_queue(False))
        engine.connect("queue", lambda *_: self._sync())
        engine.connect("state", lambda *_: self._on_state())
        engine.connect("account", lambda *_: self._sync())
        self._sync()

    # ----------------------------------------------------------------------------------------- jumps
    def _activated(self, _list, row: Gtk.ListBoxRow) -> None:
        places = getattr(row, "places", 0)
        if places > 0:
            self.engine.skip_ahead(places)

    def _on_state(self) -> None:
        if self._now_row is not None:
            self._now_row.speaker.set_opacity(1.0 if self.engine.state.playing else 0.55)

    # ------------------------------------------------------------------------------------------ sync
    def _local_cover(self, track: Track, done: Callable[[str], None], alive: Callable[[], bool]) -> None:
        self.engine.local_cover(track.name, track.artists, track.album, done, alive)

    def _sync(self) -> None:
        eng = self.engine
        state = eng.queue_state
        current, upcoming = eng.queue_current, list(eng.queue_items)
        busy = state == "loading"
        self.spin.set_visible(busy)
        if busy:
            self.spin.start()
        else:
            self.spin.stop()
        self.refresh_btn.set_sensitive(eng.store.connected and not busy)

        msg = self.message
        if not eng.store.connected:
            self.subtitle.set_text("")
            msg.show_message("link", "Connect Spotify to see your queue",
                             "The queue comes from your Spotify account. Logging in takes a minute in Settings.",
                             "Open Settings", self.go_settings)
            self.body.set_visible_child_name("message")
            return
        if state == "error" and current is None and not upcoming:
            self.subtitle.set_text("")
            msg.show_message("warning", "Couldn't load the queue", eng.queue_error or "Something went wrong.",
                             "Try again", eng.refresh_queue)
            self.body.set_visible_child_name("message")
            return
        if state in ("idle", "loading") and current is None and not upcoming:
            self.subtitle.set_text("")
            msg.show_message("circle-notch", "Loading the queue…", "")
            self.body.set_visible_child_name("message")
            return
        if current is None and not upcoming:
            self.subtitle.set_text("")
            msg.show_message("queue", "Nothing is playing",
                             "Start a song in Spotify and its queue shows up here.")
            self.body.set_visible_child_name("message")
            return

        n = len(upcoming)
        self.subtitle.set_text(f"{n} song{'s' if n != 1 else ''} coming up" if n else "Nothing queued after this song")
        sig = (current.uri if current else "", current.name if current else "",
               tuple((t.uri, t.name) for t in upcoming))
        if sig != self._signature:
            self._signature = sig
            self._rebuild(current, upcoming)
        self._on_state()
        self.body.set_visible_child_name("list")

    def _rebuild(self, current: Optional[Track], upcoming: list[Track]) -> None:
        child = self.list.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.list.remove(child)
            child = nxt
        self._now_row = None
        if current is not None:
            self.list.append(self._caption("NOW PLAYING"))
            self._now_row = QueueRow(current, 0, self._local_cover)
            if self._now_row.thumb._tex is None and self.engine.art_texture is not None and self.engine.track.title == current.name:
                self._now_row.thumb.set_texture(self.engine.art_texture)      # the cover the player already has
            self.list.append(self._now_row)
        if upcoming:
            self.list.append(self._caption("NEXT UP"))
            for places, track in enumerate(upcoming, 1):
                self.list.append(QueueRow(track, places, self._local_cover))
        else:
            self.list.append(self._caption("NOTHING IS QUEUED AFTER THIS SONG", hint=True))

    @staticmethod
    def _caption(text: str, hint: bool = False) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        row.set_selectable(False)
        row.set_can_focus(False)
        row.set_child(label(text, ["section-label", "dim"] if hint else ["section-label"]))
        return row
