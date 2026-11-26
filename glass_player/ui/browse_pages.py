"""Rich browsing pages: Search (songs, artists, albums), Album view, and Artist view."""

from __future__ import annotations

from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .. import lrc
from ..engine import Engine
from ..library import SEARCH
from ..spotify_api import Album, Artist, Track
from . import thumbs
from .controls import LibraryButton
from .widgets import (
    CENTER,
    END,
    H,
    START,
    V,
    EmptyState,
    box,
    button,
    clear,
    icon,
    label,
    margins,
    smooth_scroll,
    spaced,
    spinner,
)


def _link_btn(text: str, css: list[str], on_click: Callable[[], None], max_chars: int = 0) -> Gtk.Button:
    btn = Gtk.Button()
    btn.add_css_class("link-btn")
    btn.set_focusable(False)
    btn.set_valign(CENTER)
    btn.set_halign(START)
    lb = label(text, css, ellipsize=True)
    if max_chars > 0:
        lb.set_width_chars(max_chars)
        lb.set_max_width_chars(max_chars)
    btn.set_child(lb)
    btn.connect("clicked", lambda *_: on_click())
    return btn


def _thumb_card_art(url: str, size: int, fallback_icon: str, circular: bool = False) -> Gtk.Widget:
    css = ("artist-avatar",) if circular else ("card-cover",)
    wrap = Gtk.Overlay()
    wrap.set_size_request(size, size)
    wrap.set_halign(CENTER)
    wrap.set_valign(CENTER)
    bg_box = box(V, 0, css=list(css) + ["card-art-bg"], halign=CENTER, valign=CENTER)
    bg_box.set_size_request(size, size)
    ph = icon(fallback_icon, max(28, size // 3), ["empty-icon"])
    ph.set_halign(CENTER)
    ph.set_valign(CENTER)
    ph.set_vexpand(True)
    bg_box.append(ph)
    wrap.set_child(bg_box)

    th = thumbs.Thumb(size, css)
    th.set_halign(CENTER)
    th.set_valign(CENTER)
    wrap.add_overlay(th)

    def apply(tex) -> None:
        th.set_texture(tex)
        ph.set_visible(tex is None)

    if url:
        have = thumbs.peek(url)
        if have is not None:
            apply(have)
        else:
            thumbs.request(url, apply)
    return wrap


def _artist_card(artist: Artist, on_artist: Callable[[str, str], None]) -> Gtk.Button:
    btn = Gtk.Button()
    btn.add_css_class("media-card")
    btn.set_tooltip_text(artist.name)
    inner = box(V, 8, halign=CENTER)
    inner.set_size_request(146, -1)
    inner.append(_thumb_card_art(artist.image_url, 118, "user", circular=True))
    name = label(artist.name, ["media-card-title"], xalign=0.5, ellipsize=True)
    name.set_max_width_chars(16)
    sub = label("Artist", ["media-card-sub"], xalign=0.5, ellipsize=True)
    inner.append(name)
    inner.append(sub)
    btn.set_child(inner)
    btn.connect("clicked", lambda *_: on_artist(artist.id, artist.name))
    return btn


def _album_card(album: Album, on_album: Callable[[str, str], None], show_artist: bool = True) -> Gtk.Button:
    btn = Gtk.Button()
    btn.add_css_class("media-card")
    btn.set_tooltip_text(f"{album.name} — {album.artists}" if album.artists else album.name)
    inner = box(V, 7)
    inner.set_size_request(152, -1)
    inner.append(_thumb_card_art(album.image_url, 132, "disc", circular=False))
    title = label(album.name, ["media-card-title"], ellipsize=True)
    title.set_max_width_chars(17)
    bits = []
    if album.year:
        bits.append(album.year)
    if show_artist and album.artists:
        bits.append(album.artists)
    elif album.album_type:
        bits.append(album.album_type.capitalize())
    sub = label(" · ".join(bits), ["media-card-sub"], ellipsize=True)
    sub.set_max_width_chars(19)
    inner.append(title)
    inner.append(sub)
    btn.set_child(inner)
    btn.connect("clicked", lambda *_: on_album(album.id, album.name))
    return btn


def _card_flow(min_cols: int = 2, max_cols: int = 7) -> Gtk.FlowBox:
    flow = Gtk.FlowBox()
    flow.set_selection_mode(Gtk.SelectionMode.NONE)
    flow.set_homogeneous(True)
    flow.set_row_spacing(12)
    flow.set_column_spacing(12)
    flow.set_min_children_per_line(min_cols)
    flow.set_max_children_per_line(max_cols)
    flow.set_halign(Gtk.Align.FILL)
    flow.set_valign(START)
    return flow


def _segmented(options: list[tuple[str, str]], initial: str, on_pick: Callable[[str], None]) -> tuple[Gtk.Box, dict[str, Gtk.ToggleButton]]:
    bar = box(H, 2, css=["seg"], halign=START, valign=CENTER)
    buttons: dict[str, Gtk.ToggleButton] = {}
    group: Optional[Gtk.ToggleButton] = None
    for key, text in options:
        tb = Gtk.ToggleButton(label=text)
        if group is None:
            group = tb
        else:
            tb.set_group(group)
        if key == initial:
            tb.set_active(True)
        tb.connect("toggled", lambda b, k=key: on_pick(k) if b.get_active() else None)
        bar.append(tb)
        buttons[key] = tb
    return bar, buttons


class BrowseTrackRow(Gtk.ListBoxRow):
    """A track row used on Search, Album, and Artist pages, with clickable artist/album links and queue +."""

    def __init__(
        self,
        track: Track,
        index: int,
        on_queue: Callable[[Track], None],
        on_artist: Callable[[str, str], None],
        on_album: Callable[[str, str], None],
        show_thumb: bool = True,
        show_album: bool = True,
        on_like: Optional[Callable[[Track], None]] = None,
    ) -> None:
        super().__init__()
        self.track = track
        self.index = index
        self.set_selectable(False)
        self.set_activatable(track.playable)
        self.inner = box(H, 12, css=["trow"])
        if not track.playable:
            self.inner.add_css_class("unplayable")

        self.lead = Gtk.Stack()
        self.lead.set_valign(CENTER)
        self.lead.set_size_request(30, -1)
        num = label(str(index + 1), ["trow-index"], xalign=1.0)
        num.set_width_chars(3)
        self.speaker = icon("speaker-high", 15, ["trow-playing"])
        self.lead.add_named(num, "n")
        self.lead.add_named(self.speaker, "s")
        self.lead.set_visible_child_name("n")
        self.inner.append(self.lead)

        if show_thumb:
            th = thumbs.Thumb(40, ("trow-thumb",))
            have = thumbs.peek(track.image_url) if track.image_url else None
            th.set_texture(have)
            if track.image_url and have is None:
                thumbs.request(track.image_url, th.set_texture)
            self.inner.append(th)

        text = box(V, 1, hexpand=True, valign=CENTER)
        text.append(label(track.name, ["trow-title"], ellipsize=True))
        if track.artist_ids:
            aid, aname = track.artist_ids[0]
            text.append(_link_btn(track.artists or aname, ["trow-sub"], lambda a=aid, n=aname: on_artist(a, n)))
        else:
            text.append(label(track.artists, ["trow-sub"], ellipsize=True))
        self.inner.append(text)

        if show_album:
            if track.album_id and track.album:
                alb_w: Gtk.Widget = _link_btn(track.album, ["trow-album"], lambda a=track.album_id, n=track.album: on_album(a, n), max_chars=22)
            else:
                alb_w = label(track.album, ["trow-album"], ellipsize=True)
                alb_w.set_width_chars(22)
                alb_w.set_max_width_chars(22)
            alb_w.set_valign(CENTER)
            self.inner.append(alb_w)

        dur = label(lrc.fmt_time(track.duration_ms / 1000.0) if track.duration_ms else "", ["trow-dur"], xalign=1.0)
        dur.set_width_chars(5)
        dur.set_valign(CENTER)
        self.inner.append(dur)

        self.like_btn = Gtk.Button()
        self.like_btn.add_css_class("pin-btn")
        self.like_btn.set_child(icon("heart", 14))
        self.like_btn.set_valign(CENTER)
        self.like_btn.set_focusable(False)
        self.like_btn.set_tooltip_text("Save to Liked Songs")
        self.like_btn.set_sensitive(bool(track.playable and not track.is_local and track.uri.startswith("spotify:track:")))
        self.like_btn.set_opacity(0.0)
        self.like_btn.connect("clicked", lambda *_: on_like(track) if on_like else None)
        self.inner.append(self.like_btn)

        self.queue_btn = Gtk.Button()
        self.queue_btn.add_css_class("pin-btn")
        self.queue_btn.set_child(icon("plus", 14))
        self.queue_btn.set_valign(CENTER)
        self.queue_btn.set_focusable(False)
        self.queue_btn.set_tooltip_text("Add to queue")
        self.queue_btn.set_sensitive(bool(track.playable and not track.is_local))
        self.queue_btn.set_opacity(0.0)
        self.queue_btn.connect("clicked", lambda *_: on_queue(track))
        self.inner.append(self.queue_btn)

        motion = Gtk.EventControllerMotion.new()
        motion.connect("enter", lambda *_: (
            self.like_btn.set_opacity(1.0 if self.like_btn.get_sensitive() else 0.0),
            self.queue_btn.set_opacity(1.0 if self.queue_btn.get_sensitive() else 0.0),
        ))
        motion.connect("leave", lambda *_: (self.like_btn.set_opacity(0.0), self.queue_btn.set_opacity(0.0)))
        self.inner.add_controller(motion)

        self.set_child(self.inner)

    def mark(self, playing_ident: str, playing: bool) -> None:
        cur = bool(playing_ident and self.track.ident == playing_ident)
        (self.inner.add_css_class if cur else self.inner.remove_css_class)("current")
        self.lead.set_visible_child_name("s" if cur else "n")
        self.speaker.set_opacity(1.0 if playing else 0.55)


# ============================================================================================= Search
class SearchPage(Gtk.Box):
    """Unified Spotify search: Songs, Artists, and Albums with filter tabs."""

    key = "search"

    def __init__(
        self,
        engine: Engine,
        go_settings: Callable[[], None],
        on_album: Callable[[str, str], None],
        on_artist: Callable[[str, str], None],
    ) -> None:
        super().__init__(orientation=V, spacing=14)
        self.engine = engine
        self.go_settings = go_settings
        self.on_album = on_album
        self.on_artist = on_artist
        self._tab = "all"
        self._rows: list[BrowseTrackRow] = []
        self._rendered_sig: tuple = ()
        margins(self, top=4, end=14, bottom=10, start=14)

        # ---- header
        head = box(H, 16)
        tile = box(V, css=["cover", "tile-search-big"], halign=START, valign=CENTER)
        tile.set_size_request(88, 88)
        glyph = icon("magnifying-glass", 38, ["cover-heart"])
        glyph.set_halign(CENTER)
        glyph.set_valign(CENTER)
        glyph.set_vexpand(True)
        tile.append(glyph)
        head.append(tile)

        info = box(V, 4, hexpand=True, valign=CENTER)
        info.append(label("SEARCH", ["card-title"]))
        self.title = label("Search Spotify", ["track-head-title"], ellipsize=True)
        self.subtitle = label("", ["page-subtitle"], ellipsize=True)
        info.append(self.title)
        info.append(self.subtitle)
        head.append(info)

        self.spin = spinner(18)
        self.spin.set_visible(False)
        head.append(self.spin)

        self.tabs_bar, self._tab_btns = _segmented(
            [("all", "All"), ("songs", "Songs"), ("artists", "Artists"), ("albums", "Albums")],
            "all",
            self._set_tab,
        )
        head.append(self.tabs_bar)
        self.append(head)

        # ---- scrollable content
        self.content = box(V, 18)
        margins(self.content, top=2, end=4, bottom=18, start=2)
        self.scroller = smooth_scroll(Gtk.ScrolledWindow())
        self.scroller.set_child(self.content)
        self.scroller.set_vexpand(True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.message = EmptyState()
        self.body = Gtk.Stack()
        self.body.set_vexpand(True)
        self.body.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.body.set_transition_duration(220)
        self.body.add_named(self.scroller, "results")
        self.body.add_named(self.message, "message")
        self.append(self.body)

        engine.library.connect("tracks", self._on_tracks)
        engine.connect("state", lambda *_: self._refresh_marks())
        engine.connect("account", lambda *_: self.sync())
        self.sync()

    def _set_tab(self, tab: str) -> None:
        if tab != self._tab:
            self._tab = tab
            self._rendered_sig = ()
            self.sync()

    def _on_tracks(self, _lib, key: str) -> None:
        if key == SEARCH:
            self.sync()

    def _refresh_marks(self) -> None:
        ident = self.engine.track.ident
        playing = self.engine.state.playing
        for row in self._rows:
            row.mark(ident, playing)

    def _play_song(self, index: int) -> None:
        tracks = self.engine.library.tracks.get(SEARCH, [])
        if not 0 <= index < len(tracks):
            return
        t = tracks[index]
        if not t.playable:
            self.engine.toast("Spotify can't play this song.", True)
            return
        uris = [x.uri for x in tracks[index:] if x.playable and not x.is_local and x.uri.startswith("spotify:track:")][:100]
        if uris:
            self.engine.play(uris=uris, offset_uri=t.uri)

    def sync(self) -> None:
        lib = self.engine.library
        state = lib.track_state.get(SEARCH, "idle")
        q = lib.search_query
        tracks = lib.tracks.get(SEARCH, [])
        albums = lib.search_albums
        artists = lib.search_artists
        total_tracks = lib.totals.get(SEARCH, len(tracks))

        self.title.set_text(f"“{q}”" if q else "Search Spotify")
        busy = state == "loading"
        self.spin.set_visible(busy)
        (self.spin.start if busy else self.spin.stop)()

        bits = []
        if busy and not (tracks or albums or artists):
            bits.append("searching…")
        else:
            if tracks:
                bits.append(f"{len(tracks)} of {total_tracks} songs" if total_tracks > len(tracks) else f"{len(tracks)} songs")
            if artists:
                bits.append(f"{len(artists)} artists")
            if albums:
                bits.append(f"{len(albums)} albums")
        self.subtitle.set_text(" · ".join(bits))

        has_any = bool(tracks or albums or artists)
        self.tabs_bar.set_visible(bool(q) and has_any)

        if not self.engine.store.connected:
            self.message.show_message("link", "Connect Spotify to search",
                                      "Search needs a one-time Spotify login in Settings.",
                                      "Open Settings", self.go_settings)
            self.body.set_visible_child_name("message")
            return
        if not q:
            self.message.show_message("magnifying-glass", "Search Spotify",
                                      "Find songs, artists, and albums from the search box above.")
            self.body.set_visible_child_name("message")
            return
        if state == "error" and not has_any:
            self.message.show_message("warning", "Couldn't search",
                                      lib.track_error.get(SEARCH, "Something went wrong."),
                                      "Try again", lambda: lib.search(q))
            self.body.set_visible_child_name("message")
            return
        if state == "loading" and not has_any:
            self.message.show_message("circle-notch", "Searching…", "")
            self.body.set_visible_child_name("message")
            return
        if state == "ready" and not has_any:
            self.message.show_message("magnifying-glass", "No results", f"Nothing on Spotify for “{q}”.")
            self.body.set_visible_child_name("message")
            return

        sig = (
            q, self._tab, state, total_tracks,
            tuple(t.uri for t in tracks),
            tuple(a.id for a in albums),
            tuple(a.id for a in artists),
        )
        if sig == self._rendered_sig:
            self.body.set_visible_child_name("results")
            return
        self._rendered_sig = sig

        clear(self.content)
        self._rows.clear()

        show_artists = self._tab in ("all", "artists") and bool(artists)
        show_albums = self._tab in ("all", "albums") and bool(albums)
        show_songs = self._tab in ("all", "songs") and bool(tracks)

        if show_artists:
            sec = box(V, 10)
            hdr = box(H, 8)
            hdr.append(spaced("Artists"))
            if self._tab == "all" and len(artists) > 6:
                hdr.append(button("See all", css=["ghost"], on_click=lambda *_: self._tab_btns["artists"].set_active(True)))
            sec.append(hdr)
            flow = _card_flow(min_cols=2, max_cols=6)
            for art in (artists[:6] if self._tab == "all" else artists):
                flow.append(_artist_card(art, self.on_artist))
            sec.append(flow)
            self.content.append(sec)

        if show_albums:
            sec = box(V, 10)
            hdr = box(H, 8)
            hdr.append(spaced("Albums"))
            if self._tab == "all" and len(albums) > 6:
                hdr.append(button("See all", css=["ghost"], on_click=lambda *_: self._tab_btns["albums"].set_active(True)))
            sec.append(hdr)
            flow = _card_flow(min_cols=2, max_cols=6)
            for alb in (albums[:6] if self._tab == "all" else albums):
                flow.append(_album_card(alb, self.on_album))
            sec.append(flow)
            self.content.append(sec)

        if show_songs:
            sec = box(V, 10)
            sec.append(spaced("Songs"))
            card = box(V, 0, css=["glass"])
            lb = Gtk.ListBox()
            lb.add_css_class("queue-list")
            lb.set_selection_mode(Gtk.SelectionMode.NONE)
            lb.set_activate_on_single_click(False)
            lb.connect("row-activated", lambda _l, r: self._play_song(getattr(r, "index", -1)))
            for i, t in enumerate(tracks):
                row = BrowseTrackRow(t, i, self.engine.add_to_queue, self.on_artist, self.on_album,
                                     show_thumb=True, show_album=True,
                                     on_like=lambda tr: self.engine.save_track_uri(tr.uri))
                self._rows.append(row)
                lb.append(row)
            card.append(lb)
            sec.append(card)
            if total_tracks > len(tracks):
                more = button("Loading more…" if busy else "Load more songs", css=["ghost"],
                              on_click=lambda *_: lib.search_more())
                more.set_sensitive(not busy)
                more.set_halign(CENTER)
                sec.append(more)
            self.content.append(sec)

        if not (show_artists or show_albums or show_songs):
            kind = {"songs": "songs", "artists": "artists", "albums": "albums"}.get(self._tab, "results")
            self.message.show_message("magnifying-glass", f"No {kind} found", f"No {kind} matched “{q}”.")
            self.body.set_visible_child_name("message")
            return

        self._refresh_marks()
        self.body.set_visible_child_name("results")


# ============================================================================================== Album
class AlbumPage(Gtk.Box):
    """Full album view: cover, artist link, release info, Play/Shuffle, and complete tracklist."""

    key = "album"

    def __init__(
        self,
        engine: Engine,
        on_back: Callable[[], None],
        on_artist: Callable[[str, str], None],
        on_album: Callable[[str, str], None],
    ) -> None:
        super().__init__(orientation=V, spacing=14)
        self.engine = engine
        self.on_back = on_back
        self.on_artist = on_artist
        self.on_album = on_album
        self._album_id = ""
        self._gen = 0
        self._album: Optional[Album] = None
        self._tracks: list[Track] = []
        self._rows: list[BrowseTrackRow] = []
        margins(self, top=4, end=14, bottom=10, start=14)

        # ---- header
        nav_row = box(H, 8)
        self.back_btn = button("Back", icon_name="caret-left", css=["ghost"], on_click=lambda *_: on_back())
        nav_row.append(self.back_btn)
        self.append(nav_row)

        head = box(H, 18)
        self.cover_wrap = Gtk.Overlay()
        self.cover_wrap.set_size_request(148, 148)
        self.cover_wrap.set_valign(CENTER)
        self.cover_bg = box(V, 0, css=["cover", "card-art-bg"], halign=CENTER, valign=CENTER)
        self.cover_bg.set_size_request(148, 148)
        self.cover_ph = icon("disc", 52, ["empty-icon"])
        self.cover_ph.set_halign(CENTER)
        self.cover_ph.set_valign(CENTER)
        self.cover_ph.set_vexpand(True)
        self.cover_bg.append(self.cover_ph)
        self.cover_wrap.set_child(self.cover_bg)
        self.cover_thumb = thumbs.Thumb(148, ("cover",))
        self.cover_wrap.add_overlay(self.cover_thumb)
        head.append(self.cover_wrap)

        info = box(V, 6, hexpand=True, valign=CENTER)
        self.kicker = label("ALBUM", ["card-title"])
        self.title = label("", ["track-head-title"], ellipsize=True)
        self.artists_box = box(H, 4)
        self.meta = label("", ["page-subtitle"], ellipsize=True)
        info.append(self.kicker)
        info.append(self.title)
        info.append(self.artists_box)
        info.append(self.meta)

        actions = box(H, 8)
        actions.set_margin_top(6)
        self.play_btn = button("Play", icon_name="play", css=["accent"], on_click=lambda *_: self._play(False))
        self.shuffle_btn = button("Shuffle", icon_name="shuffle", on_click=lambda *_: self._play(True))
        self.lib_btn = LibraryButton(engine, kind="album")
        self.refresh_btn = button(icon_name="arrows-clockwise", css=["ghost"], tooltip="Reload album",
                                  on_click=lambda *_: self.show_album(self._album_id, self.title.get_text(), force=True))
        self.spin = spinner(18)
        self.spin.set_margin_start(6)
        self.spin.set_visible(False)
        for w in (self.play_btn, self.shuffle_btn, self.lib_btn, self.refresh_btn, self.spin):
            actions.append(w)
        info.append(actions)
        head.append(info)
        self.append(head)

        # ---- tracklist
        self.list_box = Gtk.ListBox()
        self.list_box.add_css_class("queue-list")
        self.list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list_box.set_activate_on_single_click(False)
        self.list_box.connect("row-activated", lambda _l, r: self._play_track(getattr(r, "index", -1)))
        self.scroller = smooth_scroll(Gtk.ScrolledWindow())
        self.scroller.set_child(self.list_box)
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

        engine.connect("state", lambda *_: self._refresh_marks())

    def show_album(self, album_id: str, placeholder_title: str = "", force: bool = False) -> None:
        if not album_id:
            return
        self._album_id = album_id
        self._gen += 1
        gen = self._gen
        self._album = None
        self._tracks = []
        self._rows.clear()
        self._clear_list()
        clear(self.artists_box)
        self.kicker.set_text("ALBUM")
        self.title.set_text(placeholder_title or "Loading album…")
        self.meta.set_text("")
        self.cover_thumb.set_texture(None)
        self.cover_ph.set_visible(True)
        self.play_btn.set_sensitive(False)
        self.shuffle_btn.set_sensitive(False)
        self.lib_btn.set_target("")
        self.spin.set_visible(True)
        self.spin.start()
        self.message.show_message("circle-notch", "Loading album…", "")
        self.body.set_visible_child_name("message")

        def done(alb: Optional[Album], tracks: list[Track]) -> None:
            if gen != self._gen:
                return
            self.spin.stop()
            self.spin.set_visible(False)
            if alb is None:
                self.message.show_message("warning", "Album not found", "")
                return
            self._render(alb, tracks)

        def fail(msg: str) -> None:
            if gen != self._gen:
                return
            self.spin.stop()
            self.spin.set_visible(False)
            self.message.show_message("warning", "Couldn't load album", msg,
                                      "Try again", lambda: self.show_album(album_id, placeholder_title, force=True))
            self.body.set_visible_child_name("message")

        self.engine.library.load_album(album_id, done, fail, force=force)

    def _clear_list(self) -> None:
        child = self.list_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.list_box.remove(child)
            child = nxt

    def _render(self, alb: Album, tracks: list[Track]) -> None:
        self._album = alb
        self._tracks = tracks
        kind = (alb.album_type or "album").upper()
        self.kicker.set_text(kind)
        self.title.set_text(alb.name)

        clear(self.artists_box)
        if alb.artist_ids:
            for idx, (aid, aname) in enumerate(alb.artist_ids):
                if idx > 0:
                    self.artists_box.append(label("·", ["page-subtitle"]))
                self.artists_box.append(_link_btn(aname, ["album-artist-link"], lambda a=aid, n=aname: self.on_artist(a, n)))
        elif alb.artists:
            self.artists_box.append(label(alb.artists, ["page-subtitle"]))

        bits = []
        if alb.year:
            bits.append(alb.year)
        if tracks:
            bits.append(f"{len(tracks)} song{'s' if len(tracks) != 1 else ''}")
            mins = sum(t.duration_ms for t in tracks) // 60000
            if mins:
                bits.append(f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min")
        if alb.label:
            bits.append(alb.label)
        self.meta.set_text(" · ".join(bits))

        if alb.image_url:
            gen = self._gen

            def got(tex) -> None:
                if gen == self._gen:
                    self.cover_thumb.set_texture(tex)
                    self.cover_ph.set_visible(tex is None)

            have = thumbs.peek(alb.image_url)
            if have is not None:
                got(have)
            else:
                thumbs.request(alb.image_url, got)

        self.play_btn.set_sensitive(bool(tracks))
        self.shuffle_btn.set_sensitive(bool(tracks))
        self.lib_btn.set_target(alb.uri)

        self._clear_list()
        self._rows.clear()
        for i, t in enumerate(tracks):
            row = BrowseTrackRow(t, i, self.engine.add_to_queue, self.on_artist, self.on_album,
                                 show_thumb=False, show_album=False,
                                 on_like=lambda tr: self.engine.save_track_uri(tr.uri))
            self._rows.append(row)
            self.list_box.append(row)
        self._refresh_marks()
        if tracks:
            self.body.set_visible_child_name("list")
        else:
            self.message.show_message("music-notes", "No tracks listed", "")
            self.body.set_visible_child_name("message")

    def _refresh_marks(self) -> None:
        ident = self.engine.track.ident
        playing = self.engine.state.playing
        for row in self._rows:
            row.mark(ident, playing)

    def _play(self, shuffle: bool) -> None:
        if self._album is None:
            return
        if shuffle:
            self.engine.set_shuffle(True)
        self.engine.cursor.clear()
        self.engine.play(context_uri=self._album.uri)

    def _play_track(self, index: int) -> None:
        if self._album is None or not 0 <= index < len(self._tracks):
            return
        t = self._tracks[index]
        if not t.playable:
            self.engine.toast("Spotify can't play this song.", True)
            return
        self.engine.cursor.clear()
        self.engine.play(context_uri=self._album.uri, offset_uri=t.uri,
                         offset_position=t.position if t.position >= 0 else index)


# ============================================================================================= Artist
class ArtistPage(Gtk.Box):
    """Artist profile: circular portrait, popular songs (via Search), and filterable discography grid."""

    key = "artist"

    def __init__(
        self,
        engine: Engine,
        on_back: Callable[[], None],
        on_album: Callable[[str, str], None],
        on_artist: Callable[[str, str], None],
    ) -> None:
        super().__init__(orientation=V, spacing=14)
        self.engine = engine
        self.on_back = on_back
        self.on_album = on_album
        self.on_artist = on_artist
        self._artist_id = ""
        self._gen = 0
        self._artist: Optional[Artist] = None
        self._tracks: list[Track] = []
        self._albums: list[Album] = []
        self._disc_filter = "all"
        self._rows: list[BrowseTrackRow] = []
        margins(self, top=4, end=14, bottom=10, start=14)

        # ---- header
        nav_row = box(H, 8)
        self.back_btn = button("Back", icon_name="caret-left", css=["ghost"], on_click=lambda *_: on_back())
        nav_row.append(self.back_btn)
        self.append(nav_row)

        head = box(H, 18)
        self.avatar_wrap = Gtk.Overlay()
        self.avatar_wrap.set_size_request(144, 144)
        self.avatar_wrap.set_valign(CENTER)
        self.avatar_bg = box(V, 0, css=["artist-avatar", "card-art-bg"], halign=CENTER, valign=CENTER)
        self.avatar_bg.set_size_request(144, 144)
        self.avatar_ph = icon("user", 52, ["empty-icon"])
        self.avatar_ph.set_halign(CENTER)
        self.avatar_ph.set_valign(CENTER)
        self.avatar_ph.set_vexpand(True)
        self.avatar_bg.append(self.avatar_ph)
        self.avatar_wrap.set_child(self.avatar_bg)
        self.avatar_thumb = thumbs.Thumb(144, ("artist-avatar",))
        self.avatar_wrap.add_overlay(self.avatar_thumb)
        head.append(self.avatar_wrap)

        info = box(V, 6, hexpand=True, valign=CENTER)
        info.append(label("ARTIST", ["card-title"]))
        self.title = label("", ["track-head-title"], ellipsize=True)
        self.subtitle = label("", ["page-subtitle"], ellipsize=True)
        info.append(self.title)
        info.append(self.subtitle)

        actions = box(H, 8)
        actions.set_margin_top(6)
        self.play_btn = button("Play", icon_name="play", css=["accent"], on_click=lambda *_: self._play(False))
        self.shuffle_btn = button("Shuffle", icon_name="shuffle", on_click=lambda *_: self._play(True))
        self.lib_btn = LibraryButton(engine, kind="artist")
        self.refresh_btn = button(icon_name="arrows-clockwise", css=["ghost"], tooltip="Reload artist",
                                  on_click=lambda *_: self.show_artist(self._artist_id, self.title.get_text(), force=True))
        self.spin = spinner(18)
        self.spin.set_margin_start(6)
        self.spin.set_visible(False)
        for w in (self.play_btn, self.shuffle_btn, self.lib_btn, self.refresh_btn, self.spin):
            actions.append(w)
        info.append(actions)
        head.append(info)
        self.append(head)

        # ---- scrollable sections
        self.content = box(V, 18)
        margins(self.content, top=2, end=4, bottom=18, start=2)
        self.scroller = smooth_scroll(Gtk.ScrolledWindow())
        self.scroller.set_child(self.content)
        self.scroller.set_vexpand(True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.message = EmptyState()
        self.body = Gtk.Stack()
        self.body.set_vexpand(True)
        self.body.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.body.set_transition_duration(220)
        self.body.add_named(self.scroller, "content")
        self.body.add_named(self.message, "message")
        self.append(self.body)

        engine.connect("state", lambda *_: self._refresh_marks())

    def show_artist(self, artist_id: str, placeholder_name: str = "", force: bool = False) -> None:
        if not artist_id:
            return
        self._artist_id = artist_id
        self._gen += 1
        gen = self._gen
        self._artist = None
        self._tracks = []
        self._albums = []
        self._disc_filter = "all"
        self._rows.clear()
        clear(self.content)
        self.title.set_text(placeholder_name or "Loading artist…")
        self.subtitle.set_text("")
        self.avatar_thumb.set_texture(None)
        self.avatar_ph.set_visible(True)
        self.play_btn.set_sensitive(False)
        self.shuffle_btn.set_sensitive(False)
        self.lib_btn.set_target("")
        self.spin.set_visible(True)
        self.spin.start()
        self.message.show_message("circle-notch", "Loading artist…", "")
        self.body.set_visible_child_name("message")

        def done(art: Optional[Artist], tracks: list[Track], albums: list[Album]) -> None:
            if gen != self._gen:
                return
            self.spin.stop()
            self.spin.set_visible(False)
            if art is None:
                self.message.show_message("warning", "Artist not found", "")
                return
            self._render(art, tracks, albums)

        def fail(msg: str) -> None:
            if gen != self._gen:
                return
            self.spin.stop()
            self.spin.set_visible(False)
            self.message.show_message("warning", "Couldn't load artist", msg,
                                      "Try again", lambda: self.show_artist(artist_id, placeholder_name, force=True))
            self.body.set_visible_child_name("message")

        self.engine.library.load_artist(artist_id, done, fail, force=force)

    def _render(self, art: Artist, tracks: list[Track], albums: list[Album]) -> None:
        self._artist = art
        self._tracks = tracks
        self._albums = albums
        self.title.set_text(art.name)
        bits = []
        if art.genres:
            bits.append(", ".join(g.title() for g in art.genres[:3]))
        if albums:
            bits.append(f"{len(albums)} release{'s' if len(albums) != 1 else ''}")
        self.subtitle.set_text(" · ".join(bits))

        if art.image_url:
            gen = self._gen

            def got(tex) -> None:
                if gen == self._gen:
                    self.avatar_thumb.set_texture(tex)
                    self.avatar_ph.set_visible(tex is None)

            have = thumbs.peek(art.image_url)
            if have is not None:
                got(have)
            else:
                thumbs.request(art.image_url, got)

        self.play_btn.set_sensitive(bool(tracks or art.uri))
        self.shuffle_btn.set_sensitive(bool(tracks or art.uri))
        self.lib_btn.set_target(art.uri)
        self._rebuild_sections()

    def _rebuild_sections(self) -> None:
        clear(self.content)
        self._rows.clear()
        tracks = self._tracks
        albums = self._albums

        if tracks:
            sec = box(V, 10)
            sec.append(spaced("Popular songs"))
            card = box(V, 0, css=["glass"])
            lb = Gtk.ListBox()
            lb.add_css_class("queue-list")
            lb.set_selection_mode(Gtk.SelectionMode.NONE)
            lb.set_activate_on_single_click(False)
            lb.connect("row-activated", lambda _l, r: self._play_track(getattr(r, "index", -1)))
            for i, t in enumerate(tracks[:10]):
                row = BrowseTrackRow(t, i, self.engine.add_to_queue, self.on_artist, self.on_album,
                                     show_thumb=True, show_album=True,
                                     on_like=lambda tr: self.engine.save_track_uri(tr.uri))
                self._rows.append(row)
                lb.append(row)
            card.append(lb)
            sec.append(card)
            self.content.append(sec)

        if albums:
            sec = box(V, 10)
            hdr = box(H, 10)
            hdr.append(spaced("Discography"))
            has_alb = any(a.album_type == "album" for a in albums)
            has_sng = any(a.album_type == "single" for a in albums)
            if has_alb and has_sng:
                seg, _btns = _segmented(
                    [("all", "All"), ("album", "Albums"), ("single", "Singles")],
                    self._disc_filter,
                    self._set_disc_filter,
                )
                hdr.append(seg)
            sec.append(hdr)
            shown = [a for a in albums if self._disc_filter == "all" or a.album_type == self._disc_filter]
            flow = _card_flow(min_cols=2, max_cols=6)
            for alb in shown:
                flow.append(_album_card(alb, self.on_album, show_artist=False))
            sec.append(flow)
            self.content.append(sec)

        self._refresh_marks()
        if tracks or albums:
            self.body.set_visible_child_name("content")
        else:
            self.message.show_message("music-notes", "No releases available",
                                      "Spotify didn't return songs or albums for this artist.")
            self.body.set_visible_child_name("message")

    def _set_disc_filter(self, kind: str) -> None:
        if kind != self._disc_filter:
            self._disc_filter = kind
            self._rebuild_sections()

    def _refresh_marks(self) -> None:
        ident = self.engine.track.ident
        playing = self.engine.state.playing
        for row in self._rows:
            row.mark(ident, playing)

    def _play(self, shuffle: bool) -> None:
        if self._artist is None:
            return
        if shuffle:
            self.engine.set_shuffle(True)
        self.engine.cursor.clear()
        if self._tracks:
            uris = [t.uri for t in self._tracks if t.playable and t.uri.startswith("spotify:track:")]
            if uris:
                self.engine.play(uris=uris, offset_uri=uris[0])
                return
        self.engine.play(context_uri=self._artist.uri)

    def _play_track(self, index: int) -> None:
        if not 0 <= index < len(self._tracks):
            return
        t = self._tracks[index]
        if not t.playable:
            self.engine.toast("Spotify can't play this song.", True)
            return
        uris = [x.uri for x in self._tracks[index:] if x.playable and x.uri.startswith("spotify:track:")]
        if uris:
            self.engine.cursor.clear()
            self.engine.play(uris=uris, offset_uri=t.uri)
