"""Playback controls: cover thumbnail, transport buttons, progress bar, volume, and the two bars that use them
(the wide one at the bottom of the window, and the small floating pill in full screen)."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .. import lrc
from ..engine import Engine
from ..tasks import bg
from .backdrop import CoverArt
from .lyrics_pane import tools_button
from .seekbar import SeekBar
from .widgets import CENTER, END, H, START, V, box, icon, label, set_icon


# ------------------------------------------------------------------------------------ cover
class CoverImage(Gtk.Overlay):
    """The current cover, rounded, exactly `size` px (it never grows with the picture); a note while there is none."""

    def __init__(self, engine: Engine, size: int, css: tuple = ("cover",)) -> None:
        super().__init__()
        self.set_halign(START)
        self.set_valign(CENTER)
        for c in css:
            self.add_css_class(c)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.art = CoverArt()
        self.art.set_size_request(size, size)
        self.set_child(self.art)
        self.placeholder = icon("music-note", max(18, size // 3), ["empty-icon"])
        self.placeholder.set_halign(CENTER)
        self.placeholder.set_valign(CENTER)
        self.placeholder.set_can_target(False)
        self.add_overlay(self.placeholder)
        engine.connect("art", lambda *_: self._update(engine))
        self._update(engine)

    def set_size(self, size: int) -> None:
        """The pictures are drawn to fit, so a new size is just a new size request."""
        self.art.set_size_request(size, size)
        self.placeholder.set_pixel_size(max(18, size // 3))

    def _update(self, engine: Engine) -> None:
        tex = engine.art_texture
        self.art.set_texture(tex)
        self.placeholder.set_visible(tex is None)


# --------------------------------------------------------------------------------- transport
class Transport(Gtk.Box):
    """shuffle · previous · play/pause · next · repeat"""

    def __init__(self, engine: Engine, small: bool = False, extras: bool = True) -> None:
        super().__init__(orientation=H, spacing=4 if small else 8)
        self.engine = engine
        self.set_halign(CENTER)
        css = ["tbtn", "small"] if small else ["tbtn"]
        size = 16 if small else 20

        self.shuffle = self._btn("shuffle", css, "Shuffle", size, lambda *_: engine.set_shuffle(not bool(engine.state.shuffle)))
        self.prev = self._btn("skip-back", css, "Previous", size + 2, lambda *_: engine.mpris.previous())
        self.play = Gtk.Button()
        for c in css + ["play"]:
            self.play.add_css_class(c)
        self.play_icon = icon("play", size + 4)
        self.play.set_child(self.play_icon)
        self.play.set_valign(CENTER)
        self.play.connect("clicked", lambda *_: engine.mpris.play_pause())
        self.next = self._btn("skip-forward", css, "Next", size + 2, lambda *_: engine.mpris.next())
        self.repeat = self._btn("repeat", css, "Repeat", size, lambda *_: engine.mpris.cycle_loop() and engine.emit("state"))
        self.repeat_icon = self.repeat.get_child()
        if extras:
            self.append(self.shuffle)
        self.append(self.prev)
        self.append(self.play)
        self.append(self.next)
        if extras:
            self.append(self.repeat)
        engine.connect("state", lambda *_: self.update())
        self.update()

    @staticmethod
    def _btn(name: str, css: list, tip: str, size: int, handler) -> Gtk.Button:
        b = Gtk.Button()
        for c in css:
            b.add_css_class(c)
        b.set_child(icon(name, size))
        b.set_tooltip_text(tip)
        b.set_valign(CENTER)
        b.connect("clicked", handler)
        return b

    def update(self) -> None:
        st = self.engine.state
        have = st.available
        set_icon(self.play_icon, "pause" if st.playing else "play")
        self.play.set_tooltip_text("Pause" if st.playing else "Play")
        for b in (self.play, self.prev, self.next, self.shuffle, self.repeat):
            b.set_sensitive(have)
        self.prev.set_sensitive(have and st.can_prev)
        self.next.set_sensitive(have and st.can_next)
        (self.shuffle.add_css_class if st.shuffle else self.shuffle.remove_css_class)("on")
        looping = st.loop in ("Track", "Playlist")
        (self.repeat.add_css_class if looping else self.repeat.remove_css_class)("on")
        set_icon(self.repeat_icon, "repeat-once" if st.loop == "Track" else "repeat")
        self.repeat.set_tooltip_text({"Track": "Repeat: this song", "Playlist": "Repeat: all"}.get(st.loop, "Repeat: off"))


# ----------------------------------------------------------------------------------- progress
class ProgressBar(Gtk.Box):
    """elapsed · seek bar · remaining. Press to see where you'd land, let go to seek."""

    def __init__(self, engine: Engine) -> None:
        super().__init__(orientation=H, spacing=10)
        self.engine = engine
        self._timer = 0
        self.elapsed = label("0:00", ["time"], xalign=1.0)
        self.elapsed.set_width_chars(4)
        self.remaining = label("-0:00", ["time"], xalign=0.0)
        self.remaining.set_width_chars(5)
        self.seek = SeekBar(self._preview, self._commit)
        self.append(self.elapsed)
        self.append(self.seek)
        self.append(self.remaining)
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())
        engine.connect("state", lambda *_: self._sync_range())
        self._sync_range()

    def _start(self) -> None:
        if not self._timer:
            self._timer = GLib.timeout_add(150, self._tick)
        self._tick()

    def _stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _length(self) -> float:
        return self.engine.length()

    def _sync_range(self) -> None:
        length = self._length()
        self.seek.set_sensitive(length > 0 and self.engine.state.available)
        self.seek.set_length(length)
        self._tick()

    def _tick(self) -> bool:
        length = self._length()
        pos = min(self.engine.position(), length) if length else 0.0
        self.seek.set_position(pos)
        if not self.seek.dragging:
            self._labels(pos, length)
        return GLib.SOURCE_CONTINUE

    def _labels(self, pos: float, length: float) -> None:
        self.elapsed.set_text(lrc.fmt_time(pos))
        self.remaining.set_text(f"-{lrc.fmt_time(max(0.0, length - pos))}" if length else "")

    def _preview(self, value: float) -> None:
        self._labels(value, self._length())

    def _commit(self, value: float) -> None:
        self._labels(value, self._length())
        self.engine.seek(value)


# ------------------------------------------------------------------------------------ volume
class VolumeControl(Gtk.Box):
    def __init__(self, engine: Engine, slider_width: int = 90) -> None:
        super().__init__(orientation=H, spacing=6)
        self.engine = engine
        self._premute = 0.6
        self.icon_btn = Gtk.Button()
        self.icon_btn.add_css_class("tbtn")
        self.icon_btn.add_css_class("small")
        self.icon_img = icon("speaker-high", 17)
        self.icon_btn.set_child(self.icon_img)
        self.icon_btn.set_tooltip_text("Mute")
        self.icon_btn.connect("clicked", self._mute)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_draw_value(False)
        self.scale.add_css_class("vol")
        self.scale.set_size_request(slider_width, -1)
        self.scale.set_valign(CENTER)
        self.scale.connect("change-value", self._changed)
        self.append(self.icon_btn)
        self.append(self.scale)
        engine.connect("state", lambda *_: self.update())
        self.update()

    def update(self) -> None:
        vol = self.engine.volume
        have = vol is not None and self.engine.state.available
        self.scale.set_sensitive(have)
        self.icon_btn.set_sensitive(have)
        if vol is None:
            return
        self.scale.set_value(vol * 100)
        name = "speaker-x" if vol <= 0.001 else "speaker-low" if vol < 0.5 else "speaker-high"
        set_icon(self.icon_img, name)

    def _changed(self, _scale, _scroll, value) -> bool:
        self.engine.set_volume(max(0.0, min(100.0, value)) / 100.0)
        return False

    def _mute(self, *_args) -> None:
        vol = self.engine.volume or 0.0
        if vol > 0.001:
            self._premute = vol
            self.engine.set_volume(0.0)
        else:
            self.engine.set_volume(self._premute)
        self.update()


# ------------------------------------------------------------------------------- track text
class TrackText(Gtk.Box):
    """Title over artist, ellipsized. Optionally clickable to open the current song's album / artist."""

    def __init__(self, engine: Engine, max_chars: int = 28, on_album=None, on_artist=None) -> None:
        super().__init__(orientation=V, spacing=1)
        self.engine = engine
        self.on_album = on_album
        self.on_artist = on_artist
        self.set_valign(CENTER)
        self.title = label("", ["bar-title"], ellipsize=True)
        self.artist = label("", ["bar-artist"], ellipsize=True)
        self.title.set_halign(START)
        self.artist.set_halign(START)
        self.title.set_max_width_chars(max_chars)
        self.artist.set_max_width_chars(max_chars)
        if on_album is not None:
            tc = Gtk.GestureClick.new()
            tc.connect("released", lambda _g, n, _x, _y: self._open_meta("album") if n == 1 else None)
            self.title.add_controller(tc)
        if on_artist is not None:
            ac = Gtk.GestureClick.new()
            ac.connect("released", lambda _g, n, _x, _y: self._open_meta("artist") if n == 1 else None)
            self.artist.add_controller(ac)
        self.append(self.title)
        self.append(self.artist)
        engine.connect("state", lambda *_: self._update(engine))
        self._update(engine)

    def _update(self, engine: Engine) -> None:
        t = engine.track
        if t.empty:
            self.title.set_text("Nothing playing")
            self.artist.set_text("Open Spotify and press play")
        else:
            self.title.set_text(t.title or "Unknown")
            self.artist.set_text(t.artist)
        linkable = bool(not t.empty and t.spotify_id and engine.store.connected)
        (self.title.add_css_class if (linkable and self.on_album) else self.title.remove_css_class)("clickable-meta")
        (self.artist.add_css_class if (linkable and self.on_artist) else self.artist.remove_css_class)("clickable-meta")
        self.title.set_tooltip_text("Open album" if (linkable and self.on_album) else None)
        self.artist.set_tooltip_text("Open artist" if (linkable and self.on_artist) else None)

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


class LikeButton(Gtk.Button):
    """Heart button for the currently playing song: saves/removes it from Liked Songs."""

    def __init__(self, engine: Engine, css: tuple = ("tbtn", "small"), size: int = 17) -> None:
        super().__init__()
        self.engine = engine
        self._uri = ""
        self._saved = False
        self._busy = False
        for c in css:
            self.add_css_class(c)
        self._img = icon("heart", size)
        self.set_child(self._img)
        self.set_valign(CENTER)
        self.set_tooltip_text("Save to Liked Songs")
        self.connect("clicked", self._clicked)
        engine.connect("track", lambda *_: self._on_track())
        engine.connect("account", lambda *_: self._on_track())
        engine.connect("saved", self._on_saved)
        self._on_track()

    def _on_track(self) -> None:
        sid = self.engine.track.spotify_id
        uri = f"spotify:track:{sid}" if sid else ""
        self._uri = uri
        self._busy = False
        usable = bool(uri and self.engine.store.connected)
        self.set_sensitive(usable)
        if not usable:
            self._apply(False)
            return
        self._apply(bool(self.engine.saved_cache.get(uri, False)))
        self.engine.check_saved(uri, lambda val, u=uri: self._apply(bool(val)) if (val is not None and u == self._uri) else None)

    def _on_saved(self, _eng, uri: str, saved: bool) -> None:
        if uri == self._uri:
            self._busy = False
            self._apply(saved)

    def _apply(self, saved: bool) -> None:
        self._saved = saved
        (self.add_css_class if saved else self.remove_css_class)("liked")
        self.set_tooltip_text("Remove from Liked Songs" if saved else "Save to Liked Songs")

    def _clicked(self, *_args) -> None:
        if not self._uri or self._busy:
            return
        self._busy = True
        self.set_sensitive(False)
        uri = self._uri

        def done(val: bool) -> None:
            if uri == self._uri:
                self._busy = False
                self.set_sensitive(True)
                self._apply(val)

        self.engine.toggle_saved(uri, self._saved, kind="track", done=done)


class LibraryButton(Gtk.Button):
    """Pill toggle button ('Add to library' / 'In library' or 'Follow' / 'Following') for albums, artists, playlists."""

    def __init__(self, engine: Engine, kind: str = "album") -> None:
        super().__init__()
        self.engine = engine
        self.kind = kind
        self._uri = ""
        self._saved = False
        self._busy = False
        self.add_css_class("btn")
        self.set_valign(CENTER)
        inner = box(H, 8, halign=CENTER)
        self._img = icon("plus" if kind == "artist" else "heart", 16)
        self._lbl = Gtk.Label(label="Follow" if kind == "artist" else "Add to library")
        inner.append(self._img)
        inner.append(self._lbl)
        self.set_child(inner)
        self.connect("clicked", self._clicked)
        engine.connect("saved", self._on_saved)
        self.set_sensitive(False)

    def set_target(self, uri: str, default_saved: Optional[bool] = None) -> None:
        self._uri = uri
        self._busy = False
        usable = bool(uri and self.engine.store.connected)
        self.set_sensitive(usable)
        if not usable:
            self._apply(False)
            return
        initial = self.engine.saved_cache.get(uri, bool(default_saved))
        self._apply(initial)
        self.engine.check_saved(uri, lambda val, u=uri: self._apply(bool(val)) if (val is not None and u == self._uri) else None)

    def _on_saved(self, _eng, uri: str, saved: bool) -> None:
        if uri == self._uri:
            self._busy = False
            self._apply(saved)

    def _apply(self, saved: bool) -> None:
        self._saved = saved
        (self.add_css_class if saved else self.remove_css_class)("saved")
        if self.kind == "artist":
            set_icon(self._img, "check" if saved else "plus")
            self._lbl.set_text("Following" if saved else "Follow")
            self.set_tooltip_text("Unfollow artist" if saved else "Follow artist")
        else:
            set_icon(self._img, "check-circle" if saved else "plus")
            self._lbl.set_text("In library" if saved else "Add to library")
            self.set_tooltip_text(f"Remove {self.kind} from library" if saved else f"Add {self.kind} to library")

    def _clicked(self, *_args) -> None:
        if not self._uri or self._busy:
            return
        self._busy = True
        self.set_sensitive(False)
        uri = self._uri

        def done(val: bool) -> None:
            if uri == self._uri:
                self._busy = False
                self.set_sensitive(True)
                self._apply(val)

        self.engine.toggle_saved(uri, self._saved, kind=self.kind, done=done)


# ---------------------------------------------------------------------------------- the bars
class PlayerBar(Gtk.Box):
    """The wide glass bar at the bottom of the window."""

    def __init__(self, engine: Engine, on_fullscreen, on_show_now, on_album=None, on_artist=None) -> None:
        super().__init__(orientation=H, spacing=14)
        self.add_css_class("player-bar")
        self.engine = engine

        left = box(H, 12, valign=CENTER)
        left.set_size_request(250, -1)
        self.cover_btn = Gtk.Button()
        self.cover_btn.add_css_class("tbtn")
        self.cover_btn.add_css_class("flat-cover")
        self.cover_btn.set_child(CoverImage(engine, 52, ("cover", "sm")))
        self.cover_btn.set_tooltip_text("Show what's playing")
        self.cover_btn.connect("clicked", lambda *_: on_show_now())
        self.cover_btn.set_valign(CENTER)
        left.append(self.cover_btn)
        left.append(TrackText(engine, 22, on_album=on_album, on_artist=on_artist))

        centre = box(V, 0, hexpand=True, valign=CENTER)
        centre.append(Transport(engine))
        prog = ProgressBar(engine)
        prog.set_margin_start(24)
        prog.set_margin_end(24)
        centre.append(prog)

        right = box(H, 4, valign=CENTER, halign=END)
        right.set_size_request(250, -1)
        right.append(LikeButton(engine, ("tbtn", "small"), 17))
        self.tools = tools_button(engine, ("tbtn", "small"), 17)
        right.append(self.tools)
        right.append(VolumeControl(engine, 84))
        fs = Gtk.Button()
        fs.add_css_class("tbtn")
        fs.add_css_class("small")
        fs.set_child(icon("arrows-out", 17))
        fs.set_tooltip_text("Full screen (F)")
        fs.connect("clicked", lambda *_: on_fullscreen())
        right.append(fs)

        self.append(left)
        self.append(centre)
        self.append(right)


class FullscreenBar(Gtk.Box):
    """The small floating pill of the full-screen view."""

    def __init__(self, engine: Engine, on_leave) -> None:
        super().__init__(orientation=H, spacing=14)
        self.add_css_class("fs-bar")
        self.engine = engine
        self.append(Transport(engine, small=True, extras=False))
        prog = ProgressBar(engine)
        prog.set_hexpand(True)
        prog.set_valign(CENTER)
        self.append(prog)
        text = TrackText(engine, 24)
        self.append(text)
        self.append(LikeButton(engine, ("tbtn", "small"), 16))
        self.tools = tools_button(engine, ("tbtn", "small"), 16)
        self.append(self.tools)
        self.append(VolumeControl(engine, 64))
        leave = Gtk.Button()
        leave.add_css_class("tbtn")
        leave.add_css_class("small")
        leave.set_child(icon("arrows-in", 16))
        leave.set_tooltip_text("Leave full screen (Esc)")
        leave.connect("clicked", lambda *_: on_leave())
        self.append(leave)
        self.set_valign(CENTER)

    def busy(self) -> bool:
        """True while the lyrics popover is open: the bar must not fade away under the person's hand."""
        pop = self.tools.get_popover()
        return bool(pop and pop.is_visible())
