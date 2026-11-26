"""Small pictures (playlist covers, song covers) loaded in the background, remembered in memory."""

from __future__ import annotations

from collections import OrderedDict
from typing import Callable, Optional

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib  # noqa: E402

from .. import artcache
from ..tasks import bg

MAX_ENTRIES = 700

_cache: "OrderedDict[str, Gdk.Texture]" = OrderedDict()
_waiting: dict[str, list[Callable[[Optional[Gdk.Texture]], None]]] = {}
_failed: set[str] = set()


def peek(url: str) -> Optional[Gdk.Texture]:
    tex = _cache.get(url)
    if tex is not None:
        _cache.move_to_end(url)
    return tex


def request(url: str, callback: Callable[[Optional[Gdk.Texture]], None]) -> None:
    """callback(texture) now if we have it, later (on the main loop) if not; callback(None) if it can't be had."""
    if not url or url in _failed:
        callback(None)
        return
    tex = peek(url)
    if tex is not None:
        callback(tex)
        return
    if url in _waiting:
        _waiting[url].append(callback)
        return
    _waiting[url] = [callback]

    def done(path: Optional[str]) -> None:
        tex: Optional[Gdk.Texture] = None
        if path:
            try:
                tex = Gdk.Texture.new_from_filename(path)
            except GLib.Error:
                tex = None
        if tex is None:
            _failed.add(url)
        else:
            _cache[url] = tex
            while len(_cache) > MAX_ENTRIES:
                _cache.popitem(last=False)
        for cb in _waiting.pop(url, []):
            cb(tex)

    def fail(_exc: BaseException) -> None:
        _failed.add(url)
        for cb in _waiting.pop(url, []):
            cb(None)

    bg(lambda: artcache.fetch(url), done, fail, pooled=True)


# ------------------------------------------------------------------------------------- widget
gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Graphene, Gtk  # noqa: E402

from .backdrop import cover_rect  # noqa: E402


class Thumb(Gtk.Widget):
    """A fixed-size square picture, cover-fitted. Rounded corners and the empty-state colour come from CSS
    (give it a class with a border-radius; it clips to it)."""

    __gtype_name__ = "GlassThumb"

    def __init__(self, size: int = 40, css: tuple = ("thumb",)) -> None:
        super().__init__()
        self.size = size
        self._tex: Optional[Gdk.Texture] = None
        self._alpha = 1.0
        self._tick_id = 0
        self._last = 0
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_halign(Gtk.Align.START)
        self.set_valign(Gtk.Align.CENTER)
        for c in css:
            self.add_css_class(c)

    def set_texture(self, tex: Optional[Gdk.Texture], animate: bool = True) -> None:
        if tex is self._tex:
            return
        was_none = self._tex is None
        self._tex = tex
        if tex is not None and was_none and animate and self.get_mapped():
            self._alpha = 0.0
            if not self._tick_id:
                self._last = 0
                self._tick_id = self.add_tick_callback(self._tick)
        else:
            self._alpha = 1.0
            if self._tick_id:
                self.remove_tick_callback(self._tick_id)
                self._tick_id = 0
        self.queue_draw()

    def _tick(self, _widget, clock) -> bool:
        now = clock.get_frame_time()
        if self._last:
            self._alpha = min(1.0, self._alpha + (now - self._last) / 1_000_000.0 / 0.22)
        self._last = now
        done = self._alpha >= 1.0
        if done:
            self._tick_id = 0
        self.queue_draw()
        return not done

    def do_measure(self, orientation, for_size):
        return self.size, self.size, -1, -1

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        tex = self._tex
        w, h = self.get_width(), self.get_height()
        if tex is None or w <= 0 or h <= 0:
            return
        x, y, rw, rh = cover_rect(tex.get_width(), tex.get_height(), w, h)
        if self._alpha < 1.0:
            eased = 1.0 - (1.0 - self._alpha) ** 3
            snapshot.push_opacity(eased)
            snapshot.append_texture(tex, Graphene.Rect().init(x, y, rw, rh))
            snapshot.pop()
        else:
            snapshot.append_texture(tex, Graphene.Rect().init(x, y, rw, rh))
