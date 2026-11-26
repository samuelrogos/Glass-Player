"""The songs of one playlist, Liked Songs or the search results: a virtual list with a filter box.

Double-click or Enter plays; the + at the end of a row (it shows on hover) adds the song to the queue."""

from __future__ import annotations

import random
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, GObject, Gtk  # noqa: E402

from .. import lrc, sorting
from ..engine import Engine
from ..library import LIKED, SEARCH
from ..spotify_api import Playlist, Track
from . import thumbs
from .controls import LibraryButton
from .widgets import CENTER, END, H, START, V, EmptyState, box, button, icon, label, margins, smooth_scroll, spinner


class TrackItem(GObject.Object):
    __gtype_name__ = "GlassTrackItem"

    def __init__(self, track: Track, index: int) -> None:
        super().__init__()
        self.track = track
        self.index = index            # row in the list's own order, 0-based (what the play cursor means)
        self.haystack = f"{track.name} {track.artists} {track.album}".lower()
        self.ident = track.ident
        self.skey: tuple = (index,)   # what the sort mode orders by, set by the page


class TrackRow(Gtk.Box):
    """One line of the list. Created once per visible row and re-bound to different songs while scrolling."""

    def __init__(
        self,
        local_cover: Optional[Callable] = None,
        on_queue: Optional[Callable] = None,
        on_album: Optional[Callable[[str, str], None]] = None,
        on_artist: Optional[Callable[[str, str], None]] = None,
        on_like: Optional[Callable[[Track], None]] = None,
    ) -> None:
        super().__init__(orientation=H, spacing=12)
        self.add_css_class("trow")
        self._gen = 0
        self.item: Optional[TrackItem] = None
        self.local_cover = local_cover        # (track, done(url), alive()) -> None: a cover for a local file
        self.on_queue = on_queue              # (track) -> None: add to the queue
        self.on_album = on_album
        self.on_artist = on_artist
        self.on_like = on_like

        self.number = label("", ["trow-index"], xalign=1.0)
        self.number.set_width_chars(3)
        self.speaker = icon("speaker-high", 15, ["trow-playing"])
        self.lead = Gtk.Stack()
        self.lead.set_valign(CENTER)
        self.lead.add_named(self.number, "n")
        self.lead.add_named(self.speaker, "s")
        self.lead.set_size_request(30, -1)
        self.append(self.lead)

        self.thumb = thumbs.Thumb(40, ("trow-thumb",))
        self.append(self.thumb)

        text = box(V, 1, hexpand=True, valign=CENTER)
        self.title = label("", ["trow-title"], ellipsize=True)
        self.artist = label("", ["trow-sub"], ellipsize=True)
        self.artist.set_halign(START)
        artist_click = Gtk.GestureClick.new()
        artist_click.connect("released", self._artist_clicked)
        self.artist.add_controller(artist_click)
        text.append(self.title)
        text.append(self.artist)
        self.append(text)

        # The LOCAL tag is a column of the row, not part of the title line: centred on the whole row.
        self.tag = label("LOCAL", ["trow-tag"])
        self.tag.set_valign(CENTER)
        self.tag.set_halign(CENTER)
        self.tag.set_visible(False)
        self.append(self.tag)

        self.album = label("", ["trow-album"], ellipsize=True)
        self.album.set_width_chars(22)
        self.album.set_max_width_chars(22)
        self.album.set_valign(CENTER)
        album_click = Gtk.GestureClick.new()
        album_click.connect("released", self._album_clicked)
        self.album.add_controller(album_click)
        self.append(self.album)

        self.duration = label("", ["trow-dur"], xalign=1.0)
        self.duration.set_width_chars(5)
        self.duration.set_valign(CENTER)
        self.append(self.duration)

        self.like_btn = Gtk.Button()
        self.like_btn.add_css_class("pin-btn")
        self.like_btn.set_child(icon("heart", 14))
        self.like_btn.set_valign(CENTER)
        self.like_btn.set_focusable(False)
        self.like_btn.set_tooltip_text("Save to Liked Songs")
        self.like_btn.set_opacity(0.0)
        self.like_btn.connect("clicked", self._like_clicked)
        self.append(self.like_btn)

        self.queue_btn = Gtk.Button()
        self.queue_btn.add_css_class("pin-btn")
        self.queue_btn.set_child(icon("plus", 14))
        self.queue_btn.set_valign(CENTER)
        self.queue_btn.set_focusable(False)
        self.queue_btn.set_tooltip_text("Add to queue")
        self.queue_btn.set_opacity(0.0)           # shows on hover: opacity, so the row never changes size
        self.queue_btn.connect("clicked", self._queue_clicked)
        self.append(self.queue_btn)
        motion = Gtk.EventControllerMotion.new()
        motion.connect("enter", lambda *_: self._hover(True))
        motion.connect("leave", lambda *_: self._hover(False))
        self.add_controller(motion)

    def _hover(self, on: bool) -> None:
        self.like_btn.set_opacity(1.0 if on and self.like_btn.get_sensitive() else 0.0)
        self.queue_btn.set_opacity(1.0 if on and self.queue_btn.get_sensitive() else 0.0)

    def _like_clicked(self, *_args) -> None:
        if self.item is not None and self.on_like is not None:
            self.on_like(self.item.track)

    def _queue_clicked(self, *_args) -> None:
        if self.item is not None and self.on_queue is not None:
            self.on_queue(self.item.track)

    def _artist_clicked(self, gesture, n_press: int, _x: float, _y: float) -> None:
        if n_press == 1 and self.item is not None and self.on_artist is not None and self.item.track.artist_ids:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            aid, aname = self.item.track.artist_ids[0]
            self.on_artist(aid, aname)

    def _album_clicked(self, gesture, n_press: int, _x: float, _y: float) -> None:
        if n_press == 1 and self.item is not None and self.on_album is not None and self.item.track.album_id:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.on_album(self.item.track.album_id, self.item.track.album)

    def set_number(self, position: int) -> None:
        if 0 <= position < 10_000_000:
            self.number.set_text(str(position + 1))

    def bind(self, item: TrackItem, current: int, playing: bool, display_index: Optional[int] = None, in_liked: bool = False) -> None:
        self._gen += 1
        gen = self._gen
        self.item = item
        t = item.track
        self.set_number(item.index if display_index is None else display_index)
        self.title.set_text(t.name)
        self.artist.set_text(t.artists)
        self.album.set_text(t.album)
        (self.artist.add_css_class if (t.artist_ids and self.on_artist) else self.artist.remove_css_class)("clickable-meta")
        (self.album.add_css_class if (t.album_id and self.on_album) else self.album.remove_css_class)("clickable-meta")
        self.tag.set_visible(t.is_local)
        self.duration.set_text(lrc.fmt_time(t.duration_ms / 1000.0) if t.duration_ms else "")
        (self.remove_css_class if t.playable else self.add_css_class)("unplayable")
        can_like = bool(t.playable and not t.is_local and t.uri.startswith("spotify:track:") and self.on_like is not None)
        self.like_btn.set_sensitive(can_like)
        self.like_btn.set_tooltip_text("Remove from Liked Songs" if in_liked else "Save to Liked Songs")
        (self.like_btn.add_css_class if in_liked else self.like_btn.remove_css_class)("on")
        self.like_btn.set_opacity(0.0)
        self.queue_btn.set_sensitive(bool(t.playable and not t.is_local and self.on_queue is not None))
        self.queue_btn.set_opacity(0.0)
        have = thumbs.peek(t.image_url) if t.image_url else None
        self.thumb.set_texture(have, animate=False)
        if t.image_url and have is None:
            def got(tex) -> None:
                if gen == self._gen:
                    self.thumb.set_texture(tex)

            thumbs.request(t.image_url, got)
        elif t.is_local and self.local_cover is not None:
            def found(url: str) -> None:
                if gen != self._gen or not url:
                    return
                tex = thumbs.peek(url)
                if tex is not None:
                    self.thumb.set_texture(tex)
                else:
                    thumbs.request(url, lambda tex2: self.thumb.set_texture(tex2) if gen == self._gen else None)

            self.local_cover(t, found, lambda: gen == self._gen)
        self.mark(current, playing)

    def unbind(self) -> None:
        self._gen += 1
        self.item = None
        self.thumb.set_texture(None)

    def mark(self, current: int, playing: bool) -> None:
        """`current`: row number (TrackItem.index) of the one playing row, -1 for none. Never more than one."""
        cur = bool(self.item and current >= 0 and self.item.index == current)
        (self.add_css_class if cur else self.remove_css_class)("current")
        self.lead.set_visible_child_name("s" if cur else "n")
        self.speaker.set_opacity(1.0 if playing else 0.55)


class TracksPage(Gtk.Box):
    key = "tracks"

    def __init__(
        self,
        engine: Engine,
        go_settings: Callable[[], None],
        on_album: Optional[Callable[[str, str], None]] = None,
        on_artist: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        super().__init__(orientation=V, spacing=14)
        self.engine = engine
        self.go_settings = go_settings
        self.on_album = on_album
        self.on_artist = on_artist
        self.list_key = ""                    # playlist id, or LIKED
        self._rows_ref: Optional[list] = None
        self._loaded = 0
        self._bound: set[TrackRow] = set()
        self._current = -1                    # the one row (TrackItem.index) marked as playing
        self._playing = False
        self._query = ""
        self.mode = sorting.DEFAULT           # how this list is ordered (remembered per list)
        self.items: list[TrackItem] = []
        margins(self, top=4, end=14, bottom=10, start=14)

        # ---- header ------------------------------------------------------------------------------
        head = box(H, 18)
        self.cover_thumb = thumbs.Thumb(132, ("cover",))
        self.cover_thumb.set_valign(CENTER)
        self.cover_stack = Gtk.Stack()
        self.cover_stack.set_valign(CENTER)
        self.cover_stack.set_halign(START)
        self.cover_stack.add_named(self.cover_thumb, "image")
        self.cover_stack.add_named(self._liked_tile(), "liked")
        self.cover_stack.add_named(self._search_tile(), "search")
        head.append(self.cover_stack)

        info = box(V, 6, hexpand=True, valign=CENTER)
        self.kicker = label("PLAYLIST", ["card-title"])
        self.title = label("", ["track-head-title"], ellipsize=True)
        self.subtitle = label("", ["page-subtitle"], ellipsize=True)
        info.append(self.kicker)
        info.append(self.title)
        info.append(self.subtitle)
        actions = box(H, 8)
        actions.set_margin_top(8)
        self.play_btn = button("Play", icon_name="play", css=["accent"], on_click=lambda *_: self._play_all(False))
        self.shuffle_btn = button("Shuffle", icon_name="shuffle", on_click=lambda *_: self._play_all(True))
        self.lib_btn = LibraryButton(engine, kind="playlist")
        self.refresh_btn = button(icon_name="arrows-clockwise", css=["ghost"], tooltip="Reload from Spotify",
                                  on_click=lambda *_: self._reload())
        self.spin = spinner(18)
        self.spin.set_margin_start(6)
        for w in (self.play_btn, self.shuffle_btn, self.lib_btn, self.refresh_btn, self.spin):
            actions.append(w)
        info.append(actions)
        head.append(info)

        # sort + filter, bottom right of the header
        tools = box(H, 8, valign=END)
        self.sort_label = label("Order", ["sort-label"])
        sort_inner = box(H, 8, halign=CENTER)
        sort_inner.append(icon("arrows-down-up", 15))
        sort_inner.append(self.sort_label)
        sort_inner.append(icon("caret-down", 12, ["dim"]))
        self.sort_btn = Gtk.MenuButton()
        self.sort_btn.add_css_class("sort-btn")
        self.sort_btn.set_child(sort_inner)
        self.sort_btn.set_valign(CENTER)
        self.sort_btn.set_tooltip_text("Sort this list")
        self.sort_btn.set_direction(Gtk.ArrowType.NONE)
        group = Gio.SimpleActionGroup()
        self.sort_action = Gio.SimpleAction.new_stateful("sort", GLib.VariantType.new("s"), GLib.Variant.new_string(self.mode))
        self.sort_action.connect("activate", self._on_sort_action)
        group.add_action(self.sort_action)
        self.insert_action_group("tracks", group)
        menu = Gio.Menu()
        for mode_id, text in sorting.MODES:
            menu.append(text, f"tracks.sort::{mode_id}")
        self.sort_btn.set_menu_model(menu)
        tools.append(self.sort_btn)
        self.filter_entry = Gtk.SearchEntry()
        self.filter_entry.set_placeholder_text("Filter songs")
        self.filter_entry.set_valign(CENTER)
        self.filter_entry.set_size_request(210, -1)
        self.filter_entry.connect("search-changed", self._on_filter)
        tools.append(self.filter_entry)
        self.tools = tools
        head.append(tools)
        self.append(head)

        # ---- list ------------------------------------------------------------------------------------
        self.store = Gio.ListStore.new(TrackItem)
        self.filter = Gtk.CustomFilter.new(self._match)
        self.filtered = Gtk.FilterListModel.new(self.store, self.filter)
        self.sorter = Gtk.CustomSorter.new(self._compare)
        self.sorted = Gtk.SortListModel.new(self.filtered, self.sorter)
        selection = Gtk.SingleSelection.new(self.sorted)
        selection.set_autoselect(False)
        selection.set_can_unselect(True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        factory.connect("unbind", self._unbind)
        self.view = Gtk.ListView.new(selection, factory)
        self.view.add_css_class("tracks")
        self.view.set_single_click_activate(False)
        self.view.connect("activate", self._activate)
        self.scroller = smooth_scroll(Gtk.ScrolledWindow())
        self.scroller.set_child(self.view)
        self.scroller.set_vexpand(True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.add_css_class("glass")
        vadj = self.scroller.get_vadjustment()                # search results come ten at a time: near the end, ask for more
        vadj.connect("value-changed", lambda *_: self._maybe_more())
        vadj.connect("changed", lambda *_: self._maybe_more())

        self.message = EmptyState()
        self.body = Gtk.Stack()
        self.body.set_vexpand(True)
        self.body.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.body.set_transition_duration(220)
        self.body.add_named(self.scroller, "list")
        self.body.add_named(self.message, "message")
        self.append(self.body)

        lib = engine.library
        lib.connect("tracks", self._on_tracks)
        lib.connect("playlists", lambda *_: self._refresh_header())
        engine.connect("state", lambda *_: self._on_state())
        engine.connect("account", lambda *_: self._sync())

    # ===================================================================================== pieces
    @staticmethod
    def _liked_tile() -> Gtk.Widget:
        tile = box(V, css=["cover", "tile-liked-big"], halign=START, valign=CENTER)
        tile.set_size_request(132, 132)
        heart = icon("heart", 56, ["cover-heart"])
        heart.set_halign(CENTER)
        heart.set_valign(CENTER)
        heart.set_vexpand(True)
        tile.append(heart)
        return tile

    @staticmethod
    def _search_tile() -> Gtk.Widget:
        tile = box(V, css=["cover", "tile-search-big"], halign=START, valign=CENTER)
        tile.set_size_request(132, 132)
        glass = icon("magnifying-glass", 56, ["cover-heart"])
        glass.set_halign(CENTER)
        glass.set_valign(CENTER)
        glass.set_vexpand(True)
        tile.append(glass)
        return tile

    def _setup(self, _factory, list_item: Gtk.ListItem) -> None:
        row = TrackRow(self._local_cover, self.engine.add_to_queue, self.on_album, self.on_artist, self._like_track)
        list_item.set_child(row)
        list_item.connect("notify::position", lambda li, _p: row.set_number(li.get_position()))

    def _like_track(self, track: Track) -> None:
        self.engine.save_track_uri(track.uri, remove=(self.list_key == LIKED))

    def _local_cover(self, track: Track, done: Callable[[str], None], alive: Callable[[], bool]) -> None:
        self.engine.local_cover(track.name, track.artists, track.album, done, alive)

    def _bind(self, _factory, list_item: Gtk.ListItem) -> None:
        row: TrackRow = list_item.get_child()
        item = list_item.get_item()
        if item is None:
            return
        self._bound.add(row)
        row.bind(item, self._current, self._playing, display_index=list_item.get_position(), in_liked=(self.list_key == LIKED))

    def _unbind(self, _factory, list_item: Gtk.ListItem) -> None:
        row: TrackRow = list_item.get_child()
        self._bound.discard(row)
        row.unbind()

    def _match(self, item: TrackItem) -> bool:
        return not self._query or self._query in item.haystack

    @staticmethod
    def _compare(a: TrackItem, b: TrackItem, *_data) -> int:
        return -1 if a.skey < b.skey else (1 if a.skey > b.skey else 0)

    # ------------------------------------------------------------------------------------- sorting
    def _on_sort_action(self, _action, value: GLib.Variant) -> None:
        self.set_mode(value.get_string())

    def set_mode(self, mode: str, remember: bool = True) -> None:
        if mode not in sorting.MODE_IDS:
            mode = sorting.DEFAULT
        self.mode = mode
        self.sort_action.set_state(GLib.Variant.new_string(mode))
        self.sort_label.set_text(sorting.SHORT[mode])
        for item in self.items:
            item.skey = sorting.sort_key(item.track, mode, item.index)
        self.sorter.changed(Gtk.SorterChange.DIFFERENT)
        if remember and self.list_key:
            saved = self.engine.cfg["ui"]["sort"]
            if mode == sorting.DEFAULT:
                saved.pop(self.list_key, None)
            else:
                saved[self.list_key] = mode
            self.engine.save_config_soon()

    # ======================================================================================== API
    def show_list(self, key: str) -> None:
        """Show Liked Songs (key == LIKED) or the playlist with this id."""
        changed = key != self.list_key
        self.list_key = key
        if changed:
            self._rows_ref = None
            self.filter_entry.set_text("")
            self._query = ""
            self.store.remove_all()
            self.items = []
            self._loaded = 0
            self.set_mode(self.engine.cfg["ui"]["sort"].get(key, sorting.DEFAULT), remember=False)
        self.engine.library.load_tracks(key)
        self._sync()

    def current_playlist(self) -> Optional[Playlist]:
        return self.engine.library.playlist(self.list_key) if self.list_key and self.list_key not in (LIKED, SEARCH) else None

    # ===================================================================================== signals
    def _on_tracks(self, _lib, key: str) -> None:
        if key == self.list_key:
            self._sync()

    def _on_state(self) -> None:
        self._refresh_marks()

    def _refresh_marks(self) -> None:
        cur = self.engine.playing_row(self.list_key) if self.list_key else -1
        playing = self.engine.state.playing
        if cur == self._current and playing == self._playing:
            return
        self._current, self._playing = cur, playing
        for row in list(self._bound):
            row.mark(cur, playing)

    def _maybe_more(self) -> None:
        """Search results come ten at a time. Near the end of the list (or when ten don't fill the window) ask for more."""
        if self.list_key != SEARCH:
            return
        adj = self.scroller.get_vadjustment()
        if adj.get_page_size() > 0 and adj.get_upper() - (adj.get_value() + adj.get_page_size()) <= 240:
            self.engine.library.search_more()          # does nothing while a page is on its way or nothing is left

    def _on_filter(self, entry: Gtk.SearchEntry) -> None:
        self._query = entry.get_text().strip().lower()
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self._sync_body()

    def _reload(self) -> None:
        if not self.list_key:
            return
        self._rows_ref = None
        self.store.remove_all()
        self.items = []
        self._loaded = 0
        if self.list_key == SEARCH:
            self.engine.library.search(self.engine.library.search_query)
        else:
            self.engine.library.load_tracks(self.list_key, force=True)
        self._sync()

    # ======================================================================================= sync
    def _sync(self) -> None:
        lib = self.engine.library
        key = self.list_key
        if not key:
            return
        rows = lib.tracks.get(key, [])
        if rows is not self._rows_ref or len(rows) < self._loaded:
            self._rows_ref = rows
            self.store.remove_all()
            self.items = []
            self._loaded = 0
        if len(rows) > self._loaded:
            fresh = [TrackItem(t, i) for i, t in enumerate(rows[self._loaded:], self._loaded)]
            for item in fresh:
                item.skey = sorting.sort_key(item.track, self.mode, item.index)
            self.items.extend(fresh)
            self.store.splice(self._loaded, 0, fresh)
            self._loaded = len(rows)
        self._refresh_marks()
        self._refresh_header()
        self._sync_body()

    def _refresh_header(self) -> None:
        lib = self.engine.library
        key = self.list_key
        if not key:
            return
        state = lib.track_state.get(key, "idle")
        rows = lib.tracks.get(key, [])
        total = lib.totals.get(key, len(rows))
        pl = self.current_playlist()
        if key == SEARCH:
            self.kicker.set_text("SEARCH")
            self.title.set_text(f"“{lib.search_query}”" if lib.search_query else "Search")
            self.cover_stack.set_visible_child_name("search")
            who = ""
        elif key == LIKED:
            self.kicker.set_text("YOUR LIBRARY")
            self.title.set_text("Liked Songs")
            self.cover_stack.set_visible_child_name("liked")
            who = ""
        else:
            self.kicker.set_text("PLAYLIST")
            self.title.set_text(pl.name if pl else "Playlist")
            self.cover_stack.set_visible_child_name("image")
            self.cover_thumb.set_texture(thumbs.peek(pl.image_url) if pl and pl.image_url else None)
            if pl and pl.image_url and thumbs.peek(pl.image_url) is None:
                thumbs.request(pl.image_url, lambda tex, k=key: self.cover_thumb.set_texture(tex) if k == self.list_key else None)
            who = pl.owner_name if pl else ""
        bits = [who] if who else []
        if state == "unreadable":
            n = pl.total if pl and pl.total is not None else None
            if n is not None:
                bits.append(f"{n} songs")
        elif key == SEARCH:
            if state == "loading":
                bits.append("searching…")
            elif rows:
                bits.append(f"{len(rows)} of {lib.totals.get(SEARCH, len(rows))} songs shown" if total > len(rows)
                            else f"{len(rows)} songs")
        elif state == "loading":
            bits.append(f"loading… {len(rows)} of {total}" if total > len(rows) else f"loading… {len(rows)}")
        elif rows:
            n_local = sum(1 for t in rows if t.is_local)
            bits.append(f"{len(rows)} songs" + (f" ({n_local} local)" if key == LIKED and n_local else ""))
            minutes = sum(t.duration_ms for t in rows) // 60000
            if minutes:
                bits.append(f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min")
        scanning = key == LIKED and state != "loading" and lib.locals_state == "loading"
        if scanning:
            bits.append("looking for local files…")
        self.subtitle.set_text(" · ".join(bits))
        busy = state == "loading" or scanning
        if busy:
            self.spin.start()
        else:
            self.spin.stop()
        self.spin.set_visible(busy)
        can_play = (pl is not None) or (key in (LIKED, SEARCH) and bool(rows))
        self.play_btn.set_sensitive(can_play)
        self.shuffle_btn.set_sensitive(can_play)
        searching = key == SEARCH
        self.shuffle_btn.set_visible(not searching)
        self.lib_btn.set_visible(pl is not None)
        if pl is not None and self.lib_btn._uri != pl.uri:
            self.lib_btn.set_target(pl.uri, default_saved=True)
        self.refresh_btn.set_visible(not searching)
        self.filter_entry.set_visible(not searching and state in ("ready", "loading") and bool(rows))
        self.sort_btn.set_visible(not searching and state in ("ready", "loading") and bool(rows))

    def _sync_body(self) -> None:
        lib = self.engine.library
        key = self.list_key
        state = lib.track_state.get(key, "idle")
        msg = self.message
        if not self.engine.store.connected:
            msg.show_message("link", "Connect Spotify to see your songs",
                             "Playlists need a one-time login. It takes a minute in Settings.",
                             "Open Settings", self.go_settings)
            self.body.set_visible_child_name("message")
        elif key == SEARCH and not lib.search_query:
            msg.show_message("magnifying-glass", "Search Spotify", "Type a song, an artist or an album in the box at the top.")
            self.body.set_visible_child_name("message")
        elif key == SEARCH and state == "error":
            msg.show_message("warning", "Couldn't search", lib.track_error.get(key, "Something went wrong."),
                             "Try again", self._reload)
            self.body.set_visible_child_name("message")
        elif key == SEARCH and state == "loading" and self._loaded == 0:
            msg.show_message("circle-notch", "Searching…", "")
            self.body.set_visible_child_name("message")
        elif key == SEARCH and state == "ready" and self._loaded == 0:
            msg.show_message("magnifying-glass", "No songs found", f"Nothing on Spotify for “{lib.search_query}”.")
            self.body.set_visible_child_name("message")
        elif state == "unreadable":
            msg.show_message("lock", "Spotify doesn't share this playlist's songs",
                             "Apps in Spotify's development mode can only read playlists you made or collaborate on. "
                             "You can still play it with the button above.")
            self.body.set_visible_child_name("message")
        elif state == "error":
            msg.show_message("warning", "Couldn't load the songs", lib.track_error.get(key, "Something went wrong."),
                             "Try again", self._reload)
            self.body.set_visible_child_name("message")
        elif state == "loading" and self._loaded == 0:
            msg.show_message("circle-notch", "Loading songs…", "")
            self.body.set_visible_child_name("message")
        elif state == "ready" and self._loaded == 0:
            msg.show_message("music-notes", "Nothing in here yet", "Add a few songs in Spotify and reload.")
            self.body.set_visible_child_name("message")
        elif self._query and self.filtered.get_n_items() == 0:
            msg.show_message("magnifying-glass", "No song matches", f"Nothing for “{self._query}”.")
            self.body.set_visible_child_name("message")
        else:
            self.body.set_visible_child_name("list")

    # ======================================================================================= play
    def _playable(self) -> list[Track]:
        return [t for t in self.engine.library.tracks.get(self.list_key, []) if t.playable]

    def _window(self, start: int, size: int = 100) -> tuple[list[str], list[int]]:
        """Song URIs (and their rows) to send to Spotify, in the order the list shows them, from `start` on.

        Local files can't go into such a list (Spotify only plays them from inside their playlist).
        """
        uris: list[str] = []
        rows: list[int] = []
        for i in range(start, self.sorted.get_n_items()):
            item = self.sorted.get_item(i)
            t = item.track
            if t.playable and not t.is_local and t.uri.startswith("spotify:track:"):
                uris.append(t.uri)
                rows.append(item.index)
                if len(uris) >= size:
                    break
        return uris, rows

    def _remaining_after(self, start: int, size: int = 100) -> list[tuple[Track, int]]:
        """Playable songs following `start` in the currently displayed order (used to resume Liked Songs after a local file)."""
        out: list[tuple[Track, int]] = []
        for i in range(start + 1, self.sorted.get_n_items()):
            item = self.sorted.get_item(i)
            t = item.track
            if not t.playable:
                continue
            if (t.is_local and t.context_uri) or (not t.is_local and t.uri.startswith("spotify:track:")):
                out.append((t, item.index))
                if len(out) >= size:
                    break
        return out

    def _start(self, position: int) -> None:
        """Play the song at `position` of what the list shows now."""
        eng = self.engine
        item = self.sorted.get_item(position)
        if item is None:
            return
        t = item.track
        if not t.playable:
            eng.toast("Spotify can't play this one (removed, or not available in your country).", True)
            return
        key = self.list_key
        if key in (LIKED, SEARCH):
            if t.is_local:
                # Spotify plays a local file only inside the playlist it sits in: start it there, and hand
                # playback back to Liked Songs (in the order shown) as soon as the track finishes or is skipped.
                if not t.context_uri:
                    eng.toast("This local file isn't in a playlist Glass Player can read, so Spotify can't start it.", True)
                    return
                remaining = self._remaining_after(position) if key == LIKED else []
                follow_up = {"ident": item.ident, "armed": False, "key": key, "remaining": remaining} if remaining else None
                eng.play(context_uri=t.context_uri, offset_uri=t.uri,
                         offset_position=t.position if t.position >= 0 else None,
                         cursor=(key, item.index, item.ident, None), local=True, follow_up=follow_up)
                return
            uris, rows = self._window(position)
            if not uris:
                return
            eng.play(uris=uris, offset_uri=t.uri, cursor=(key, item.index, item.ident, rows))
            return
        pl = self.current_playlist()
        if pl is None:
            return
        if self.mode == sorting.DEFAULT or t.is_local:
            # In the playlist itself: the row number picks exactly this one (twice in the list, or a local file).
            if t.is_local and self.mode != sorting.DEFAULT:
                eng.toast("Local files play in the playlist's own order.", False)
            eng.play(context_uri=pl.uri, offset_uri=t.uri, offset_position=t.position if t.position >= 0 else None,
                     cursor=(key, item.index, item.ident, None), local=t.is_local)
            return
        uris, rows = self._window(position)       # sorted: send the songs in the order shown
        if not uris:
            return
        eng.play(uris=uris, offset_uri=t.uri, cursor=(key, item.index, item.ident, rows))

    def _play_all(self, shuffle: bool) -> None:
        eng = self.engine
        pl = self.current_playlist()
        key = self.list_key
        if key == SEARCH:
            self._start(0)
            return
        if key == LIKED:
            songs = self._playable()
            if not songs:
                eng.toast("Liked Songs hasn't loaded yet.", True)
                return
            if shuffle:
                picked = [t.uri for t in random.sample(songs, min(100, len(songs))) if t.uri.startswith("spotify:track:")]
                eng.cursor.clear()
                eng.play(uris=picked)
            else:
                self._start(0)
            return
        if pl is None:
            return
        if shuffle:
            eng.set_shuffle(True)
            eng.cursor.clear()
            eng.play(context_uri=pl.uri)
            return
        if self.mode != sorting.DEFAULT and self.sorted.get_n_items():
            self._start(0)
            return
        first = self.items[0] if self.items else None
        eng.play(context_uri=pl.uri, cursor=(key, 0, first.ident, None) if first else None)

    def _activate(self, _view, position: int) -> None:
        self._start(position)
