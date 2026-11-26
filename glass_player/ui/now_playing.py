"""The Now Playing page of the normal window: the cover on the left, the lyrics in a glass card on the right.

The page grows with the window: past a design size of 1280x820 the cover, the names, the lyrics and the card
all scale up together (and the whole thing stays in the middle of very wide windows), so a maximized window on a
big screen isn't a small cover and small type in a sea of glass.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ..engine import Engine
from ..tasks import bg
from .controls import CoverImage, LikeButton, ProgressBar, Transport, VolumeControl
from .lyrics_pane import LyricsPane, tools_button
from .widgets import CENTER, H, V, Clamp, box, button, icon, label, margins

COVER = 290
BASE_W, BASE_H = 1280.0, 820.0       # the page size where nothing is scaled
MAX_SCALE = 2.2
COVER_SHARE = 0.34                   # the cover is never wider than this part of the page
CONTENT_W = 1500                     # widest the cover + lyrics card get, at scale 1
GAP = 22


def scale_for(width: float, height: float) -> float:
    """How much bigger than the design the page is: 1.0 up to 1280x820, then with the smaller of width and height.

    In steps of 0.05, so dragging the window edge doesn't lay everything out again on every pixel.
    """
    if width <= 0 or height <= 0:
        return 1.0
    k = max(1.0, min(width / BASE_W, height / BASE_H, MAX_SCALE))
    return round(k * 20) / 20


def cover_for(k: float, width: float) -> int:
    """Cover size in px: 290 scaled, but never more than a third of the page."""
    return int(max(COVER, min(round(COVER * k), width * COVER_SHARE)))


def tier_for(k: float) -> int:
    """Which type size set the names and times use (CSS classes np-k1 .. np-k3)."""
    return 1 if k < 1.2 else (2 if k < 1.5 else 3)


class NowPlayingPage(Gtk.Box):
    key = "now"

    def __init__(self, engine: Engine, on_fullscreen, on_album=None, on_artist=None) -> None:
        super().__init__(orientation=H, spacing=0)
        self.engine = engine
        self.on_album = on_album
        self.on_artist = on_artist
        self._k = 0.0
        self._cover = COVER
        margins(self, top=4, end=8, bottom=10, start=14)
        self.clamp = Clamp(CONTENT_W, self._resized)
        self.content = box(H, GAP, hexpand=True, vexpand=True)
        self.clamp.set_child(self.content)
        super().append(self.clamp)
        self.add_css_class("np-k1")

        # ---- left: cover, names and the controls (the bottom bar isn't shown on this page) -----------
        left = box(V, 12, valign=CENTER)
        self.left = left
        left.set_size_request(COVER, -1)
        left.set_hexpand(False)
        self.cover = CoverImage(engine, COVER, ("cover", "xl"))
        self.cover.set_halign(CENTER)
        left.append(self.cover)
        names = box(V, 3)
        names.set_margin_top(6)
        self.title = label("", ["np-title"], wrap=True)
        self.artist = label("", ["np-artist"], ellipsize=True)
        self.album = label("", ["np-album"], ellipsize=True)
        self.artist.set_halign(Gtk.Align.START)
        self.album.set_halign(Gtk.Align.START)
        if on_artist is not None:
            ac = Gtk.GestureClick.new()
            ac.connect("released", lambda _g, n, _x, _y: self._open_meta("artist") if n == 1 else None)
            self.artist.add_controller(ac)
        if on_album is not None:
            lc = Gtk.GestureClick.new()
            lc.connect("released", lambda _g, n, _x, _y: self._open_meta("album") if n == 1 else None)
            self.album.add_controller(lc)
        for w in (self.title, self.artist, self.album):
            names.append(w)
        left.append(names)

        self.controls = box(V, 4)
        self.controls.set_margin_top(4)
        self.controls.append(ProgressBar(engine))
        self.controls.append(Transport(engine))
        extras = box(H, 4, halign=CENTER)
        extras.append(LikeButton(engine, ("tbtn", "small"), 17))
        self.tools = tools_button(engine, ("tbtn", "small"), 17)
        extras.append(self.tools)
        extras.append(VolumeControl(engine, 96))
        fs = Gtk.Button()
        fs.add_css_class("tbtn")
        fs.add_css_class("small")
        fs.set_child(icon("arrows-out", 17))
        fs.set_tooltip_text("Full screen (F)")
        fs.connect("clicked", lambda *_: on_fullscreen())
        extras.append(fs)
        self.controls.append(extras)
        left.append(self.controls)

        self.closed = box(V, 10, valign=CENTER, halign=CENTER)
        self.closed.append(label("Spotify isn't running", ["empty-title"], xalign=0.5))
        self.closed.append(label("Start it and whatever you play shows up here, with lyrics.", ["empty-text"], xalign=0.5, wrap=True))
        start = button("Start Spotify", icon_name="play", css=["accent"], on_click=lambda *_: engine.launch_spotify())
        start.set_halign(CENTER)
        self.closed.append(start)

        self.left_stack = Gtk.Stack()
        self.left_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.left_stack.add_named(left, "song")
        self.left_stack.add_named(self.closed, "closed")
        self.left_stack.set_size_request(COVER, -1)
        self.left_stack.set_hexpand(False)
        self.left_stack.set_valign(CENTER)
        self.content.append(self.left_stack)

        # ---- right: lyrics in a glass card ----------------------------------------------------
        card = box(V, css=["glass", "lyr-card"], hexpand=True, vexpand=True)
        self.pane = LyricsPane(engine, "window", on_find_other=lambda: self.tools.popup())
        self.pane.set_margin_top(6)
        self.pane.set_margin_bottom(6)
        card.append(self.pane)
        self.content.append(card)

        engine.connect("state", lambda *_: self.update())
        self.update()

    # ------------------------------------------------------------------------------ scaling
    def _resized(self, width: int, height: int) -> None:
        """Called by the clamp (which lays its child out itself) when the room for the page changes."""
        k = scale_for(width + 22, height + 14)          # the page's margins
        if k != self._k:
            self._rescale(k, width)

    def _rescale(self, k: float, width: float) -> None:
        self._k = k
        cover = cover_for(k, width)
        if cover != self._cover:
            self._cover = cover
            self.cover.set_size(cover)
            self.left.set_size_request(cover, -1)
            self.left_stack.set_size_request(cover, -1)
        self.clamp.set_max_width(int(CONTENT_W * k))
        self.pane.set_base_scale(k)
        tier = tier_for(k)
        for n in (1, 2, 3):
            if n == tier:
                self.add_css_class(f"np-k{n}")
            else:
                self.remove_css_class(f"np-k{n}")

    def update(self) -> None:
        eng = self.engine
        t = eng.track
        have = eng.state.available and not t.empty
        self.left_stack.set_visible_child_name("song" if have or eng.state.available else "closed")
        self.title.set_text(t.title if not t.empty else "Nothing playing")
        self.artist.set_text(t.artist)
        self.album.set_text(t.album)
        linkable = bool(have and t.spotify_id and eng.store.connected)
        (self.artist.add_css_class if (linkable and self.on_artist) else self.artist.remove_css_class)("clickable-meta")
        (self.album.add_css_class if (linkable and self.on_album) else self.album.remove_css_class)("clickable-meta")

    def _open_meta(self, kind: str) -> None:
        eng = self.engine
        t = eng.track
        if not t.spotify_id or not eng.store.connected:
            return
        known = eng.library.find(t.ident)
        if known is not None:
            if kind == "artist" and known.artist_ids and self.on_artist:
                self.on_artist(*known.artist_ids[0])
                return
            if kind == "album" and known.album_id and self.on_album:
                self.on_album(known.album_id, known.album)
                return
        sid = t.spotify_id

        def done(resolved) -> None:
            if resolved is None:
                return
            if kind == "artist" and resolved.artist_ids and self.on_artist:
                self.on_artist(*resolved.artist_ids[0])
            elif kind == "album" and resolved.album_id and self.on_album:
                self.on_album(resolved.album_id, resolved.album)

        bg(lambda: eng.api.track(sid), done, lambda _exc: None)

    def set_controls_visible(self, visible: bool) -> None:
        """Hidden while the bottom bar is showing the same controls."""
        self.controls.set_visible(visible)
