"""Cover art as a background, and glass that really blurs it.

CoverArt   draws the cover over its whole area (scaled to cover it, cross-fading when the song changes).
           ambient=True blurs and dims it into a soft colour wash instead of a crisp picture.
FrostLayer sits somewhere on top of a CoverArt and draws the blurred part of the cover that lies beneath it,
           clipped to a rounded rectangle. Put a translucent CSS panel over it and you have frosted glass.
Frame      a tiny container that places each child with a function of the available size.
"""

from __future__ import annotations

import math
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gsk, Gtk  # noqa: E402

FADE_SECONDS = 0.55
AMBIENT_BLUR = 60.0


def cover_rect(tex_w: float, tex_h: float, w: float, h: float) -> tuple[float, float, float, float]:
    """x, y, width, height of a picture scaled so that it covers a w x h area, centred."""
    if tex_w <= 0 or tex_h <= 0 or w <= 0 or h <= 0:
        return 0.0, 0.0, max(w, 0.0), max(h, 0.0)
    scale = max(w / tex_w, h / tex_h)
    rw, rh = tex_w * scale, tex_h * scale
    return (w - rw) / 2.0, (h - rh) / 2.0, rw, rh


class CoverArt(Gtk.Widget):
    __gtype_name__ = "GlassCoverArt"

    def __init__(self, ambient: bool = False) -> None:
        super().__init__()
        self.ambient = ambient
        self._tex: Optional[Gdk.Texture] = None
        self._old: Optional[Gdk.Texture] = None
        self._fade = 1.0
        self._tick_id = 0
        self._last = 0
        self._followers: list[Gtk.Widget] = []
        self.set_overflow(Gtk.Overflow.HIDDEN)

    # ----------------------------------------------------------------------------- API
    def texture(self) -> Optional[Gdk.Texture]:
        return self._tex

    def follow(self, widget: Gtk.Widget) -> None:
        """`widget` draws from this cover (a FrostLayer): it is redrawn whenever the cover changes or fades.

        GTK keeps what a widget drew until that widget asks to be drawn again, so without this the frosted
        panels kept the previous song's cover until the window was rebuilt (leaving and re-entering full screen).
        """
        if widget not in self._followers:
            self._followers.append(widget)

    def unfollow(self, widget: Gtk.Widget) -> None:
        try:
            self._followers.remove(widget)
        except ValueError:
            pass

    def layers(self) -> list[tuple[Gdk.Texture, float]]:
        """What is on screen right now, bottom to top: the cover fading out, then the one fading in."""
        out: list[tuple[Gdk.Texture, float]] = []
        if self._old is not None:
            out.append((self._old, 1.0))
        if self._tex is not None:
            out.append((self._tex, (1.0 - (1.0 - self._fade) ** 3) if self._old is not None else 1.0))
        return out

    def _redraw(self) -> None:
        self.queue_draw()
        for widget in list(self._followers):
            widget.queue_draw()

    def set_texture(self, tex: Optional[Gdk.Texture], animate: bool = True) -> None:
        if tex is self._tex:
            return
        self._old = self._tex if animate and self._tex is not None and tex is not None and self.get_mapped() else None
        self._tex = tex
        self._fade = 0.0 if self._old is not None else 1.0
        if self._old is not None and not self._tick_id:
            self._last = 0
            self._tick_id = self.add_tick_callback(self._tick)
        elif self._old is None and self._tick_id:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._redraw()

    def set_ambient(self, ambient: bool) -> None:
        if ambient != self.ambient:
            self.ambient = ambient
            self._redraw()

    def do_size_allocate(self, width, height, baseline):
        self._redraw()

    def texture_rect(self, tex: Gdk.Texture) -> tuple[float, float, float, float]:
        """Where `tex` is drawn, in this widget's coordinates (FrostLayer needs the same geometry)."""
        w, h = float(self.get_width()), float(self.get_height())
        if self.ambient:
            margin = AMBIENT_BLUR * 1.5          # draw past the edges so the blur has no dark rim
            x, y, rw, rh = cover_rect(tex.get_width(), tex.get_height(), w + 2 * margin, h + 2 * margin)
            return x - margin, y - margin, rw, rh
        return cover_rect(tex.get_width(), tex.get_height(), w, h)

    # --------------------------------------------------------------------------- drawing
    def _tick(self, _widget, clock) -> bool:
        now = clock.get_frame_time()
        if self._last:
            self._fade = min(1.0, self._fade + (now - self._last) / 1_000_000.0 / FADE_SECONDS)
        self._last = now
        done = self._fade >= 1.0
        if done:
            self._old = None
            self._tick_id = 0
        self._redraw()
        return not done

    def _draw(self, snapshot: Gtk.Snapshot, tex: Gdk.Texture, opacity: float) -> None:
        x, y, rw, rh = self.texture_rect(tex)
        if opacity < 1.0:
            snapshot.push_opacity(opacity)
        if self.ambient:
            snapshot.push_blur(AMBIENT_BLUR)
        snapshot.append_scaled_texture(tex, Gsk.ScalingFilter.TRILINEAR, Graphene.Rect().init(x, y, rw, rh)) \
            if hasattr(snapshot, "append_scaled_texture") else \
            snapshot.append_texture(tex, Graphene.Rect().init(x, y, rw, rh))
        if self.ambient:
            snapshot.pop()
        if opacity < 1.0:
            snapshot.pop()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        snapshot.push_clip(Graphene.Rect().init(0, 0, w, h))
        layers = self.layers()
        for tex, opacity in layers:
            self._draw(snapshot, tex, opacity)
        if self.ambient and layers:
            snapshot.append_color(Gdk.RGBA(0.0, 0.0, 0.0, 0.34), Graphene.Rect().init(0, 0, w, h))
        snapshot.pop()

    def do_measure(self, orientation, for_size):
        return 0, 0, -1, -1


class FrostLayer(Gtk.Widget):
    """The blurred slice of `anchor`'s cover that lies under this widget (rounded corners of `radius`)."""

    __gtype_name__ = "GlassFrostLayer"

    def __init__(self, anchor: CoverArt, radius: float = 30.0, blur: float = 34.0) -> None:
        super().__init__()
        self.anchor = anchor
        self.radius = radius
        self.blur = blur
        self.set_can_target(False)
        anchor.follow(self)
        self.connect("map", lambda *_: self.queue_draw())

    def do_dispose(self) -> None:
        self.anchor.unfollow(self)
        Gtk.Widget.do_dispose(self)

    def do_measure(self, orientation, for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, width, height, baseline):
        self.queue_draw()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        layers = self.anchor.layers()
        w, h = self.get_width(), self.get_height()
        if not layers or w <= 0 or h <= 0:
            return
        ok, bounds = self.compute_bounds(self.anchor)
        if not ok:
            return
        clip = Gsk.RoundedRect()
        clip.init_from_rect(Graphene.Rect().init(0, 0, w, h), min(self.radius, w / 2.0, h / 2.0))
        snapshot.push_rounded_clip(clip)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(-bounds.origin.x, -bounds.origin.y))
        for tex, opacity in layers:
            x, y, rw, rh = self.anchor.texture_rect(tex)
            if opacity < 1.0:
                snapshot.push_opacity(opacity)
            snapshot.push_blur(self.blur)
            snapshot.append_texture(tex, Graphene.Rect().init(x, y, rw, rh))
            snapshot.pop()
            if opacity < 1.0:
                snapshot.pop()
        snapshot.restore()
        snapshot.pop()


class Frame(Gtk.Widget):
    """Children are placed by functions: add(child, lambda w, h: (x, y, width, height))."""

    __gtype_name__ = "GlassFrame"

    def __init__(self) -> None:
        super().__init__()
        self._items: list[tuple[Gtk.Widget, Callable[[int, int], tuple[float, float, float, float]]]] = []

    def add(self, child: Gtk.Widget, place: Callable[[int, int], tuple[float, float, float, float]]) -> None:
        child.set_parent(self)
        self._items.append((child, place))
        self.queue_allocate()

    def do_measure(self, orientation, for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, width, height, baseline):
        for child, place in self._items:
            if not child.get_visible():
                continue
            x, y, cw, ch = place(width, height)
            cw, ch = max(0, int(round(cw))), max(0, int(round(ch)))
            child.allocate(cw, ch, -1, Gsk.Transform().translate(Graphene.Point().init(round(x), round(y))))

    def do_dispose(self) -> None:
        for child, _ in self._items:
            child.unparent()
        self._items.clear()
        Gtk.Widget.do_dispose(self)


def smooth_step(current: float, target: float, dt: float, tau: float) -> float:
    """One step of exponential smoothing toward `target` (time constant `tau`, seconds)."""
    if tau <= 0:
        return target
    return target + (current - target) * math.exp(-dt / tau)
