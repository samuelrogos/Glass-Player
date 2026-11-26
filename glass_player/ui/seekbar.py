"""The playback seek bar, drawn by hand.

GTK's own slider gave trouble here (the press was claimed by its internal drag, so "let go to seek" never
fired). This one is one drag gesture: pressing already shows where you would land, dragging moves that,
letting go seeks. Keyboard: Left / Right step 5 s, Home / End jump to the ends.
"""

from __future__ import annotations

from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Graphene, Gsk, Gtk  # noqa: E402

KEY_STEP = 5.0
HIT_HEIGHT = 26          # tall enough to click without aiming
TRACK = 5.0
TRACK_HOT = 7.0
KNOB = 13.0


def fraction_at(x: float, width: float, pad: float = KNOB / 2) -> float:
    """0..1 for a pointer at `x` over a bar `width` wide whose track starts and ends `pad` px inside."""
    usable = width - 2 * pad
    if usable <= 0:
        return 0.0
    return max(0.0, min(1.0, (x - pad) / usable))


class SeekBar(Gtk.Widget):
    __gtype_name__ = "GlassSeekBar"

    def __init__(self, on_preview: Callable[[float], None], on_commit: Callable[[float], None]) -> None:
        super().__init__()
        self._on_preview = on_preview
        self._on_commit = on_commit
        self.length = 0.0
        self.position = 0.0
        self._shown_pos = 0.0
        self.dragging = False
        self._hover = False
        self._hot_t = 0.0          # 0..1 animated hover/drag state (track thickness + knob bloom)
        self._tick_id = 0
        self._last_frame = 0
        self._start_x = 0.0
        self.add_css_class("seek")
        self.set_focusable(True)
        self.set_hexpand(True)
        self.set_valign(Gtk.Align.CENTER)

        drag = Gtk.GestureDrag.new()
        drag.set_button(1)
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)

        motion = Gtk.EventControllerMotion.new()
        motion.connect("enter", lambda *_: self._set_hover(True))
        motion.connect("leave", lambda *_: self._set_hover(False))
        self.add_controller(motion)

        keys = Gtk.EventControllerKey.new()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)

    # ----------------------------------------------------------------------------------- state
    def _kick(self) -> None:
        if not self._tick_id and self.get_mapped():
            self._last_frame = 0
            self._tick_id = self.add_tick_callback(self._tick)

    def _tick(self, _widget, clock) -> bool:
        now = clock.get_frame_time()
        dt = 1 / 60 if not self._last_frame else min(0.08, (now - self._last_frame) / 1_000_000.0)
        self._last_frame = now
        target_hot = 1.0 if (self._hover or self.dragging) else 0.0
        step = dt / 0.14
        if self._hot_t < target_hot:
            self._hot_t = min(target_hot, self._hot_t + step)
        elif self._hot_t > target_hot:
            self._hot_t = max(target_hot, self._hot_t - step)
        if self.dragging or abs(self.position - self._shown_pos) > 3.0 or not self.length:
            self._shown_pos = self.position
        else:
            self._shown_pos += (self.position - self._shown_pos) * min(1.0, dt * 14.0)
            if abs(self.position - self._shown_pos) < 0.01:
                self._shown_pos = self.position
        self.queue_draw()
        moving = abs(self._hot_t - target_hot) > 0.002 or abs(self.position - self._shown_pos) > 0.01
        if not moving:
            self._tick_id = 0
            return False
        return True

    def set_length(self, length: float) -> None:
        self.length = max(0.0, length)
        if not self.length:
            self._shown_pos = 0.0
        self.queue_draw()

    def set_position(self, position: float) -> None:
        """Where the song is. Ignored while the person is dragging."""
        if self.dragging:
            return
        pos = max(0.0, min(position, self.length)) if self.length else 0.0
        if abs(pos - self.position) > 0.01:
            jump = abs(pos - self._shown_pos) > 3.0 or not self.get_mapped()
            self.position = pos
            if jump:
                self._shown_pos = pos
                self.queue_draw()
            else:
                self._kick()

    def usable(self) -> bool:
        return self.length > 0 and self.get_sensitive()

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        if self.get_mapped():
            self._kick()
        else:
            self._hot_t = 1.0 if (self._hover or self.dragging) else 0.0
            self.queue_draw()

    # -------------------------------------------------------------------------------- pointer
    def _seconds_at(self, x: float) -> float:
        return fraction_at(x, float(self.get_width())) * self.length

    def _begin(self, _gesture, x: float, _y: float) -> None:
        if not self.usable():
            return
        self.grab_focus()
        self.dragging = True
        self._start_x = x
        self.position = self._seconds_at(x)
        self._shown_pos = self.position
        self._on_preview(self.position)
        self._kick()
        self.queue_draw()

    def _update(self, _gesture, dx: float, _dy: float) -> None:
        if not self.dragging:
            return
        self.position = self._seconds_at(self._start_x + dx)
        self._shown_pos = self.position
        self._on_preview(self.position)
        self.queue_draw()

    def _end(self, _gesture, dx: float, _dy: float) -> None:
        if not self.dragging:
            return
        self.position = self._seconds_at(self._start_x + dx)
        self._shown_pos = self.position
        self.dragging = False
        self._kick()
        self.queue_draw()
        self._on_commit(self.position)

    # -------------------------------------------------------------------------------- keyboard
    def _key(self, _ctl, keyval: int, _code: int, _state) -> bool:
        if not self.usable():
            return False
        step = {Gdk.KEY_Left: -KEY_STEP, Gdk.KEY_Right: KEY_STEP}.get(keyval)
        if step is not None:
            target = max(0.0, min(self.length, self.position + step))
        elif keyval == Gdk.KEY_Home:
            target = 0.0
        elif keyval == Gdk.KEY_End:
            target = max(0.0, self.length - 0.5)
        else:
            return False
        self.position = target
        self._on_preview(target)
        self._on_commit(target)
        self.queue_draw()
        return True

    # -------------------------------------------------------------------------------- drawing
    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL:
            return HIT_HEIGHT, HIT_HEIGHT, -1, -1
        return 80, 240, -1, -1

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w, h = float(self.get_width()), float(self.get_height())
        if w <= 0 or h <= 0:
            return
        colour = self.get_color()
        alpha = 0.45 if not self.get_sensitive() else 1.0
        t = self._hot_t
        eased = t * t * (3.0 - 2.0 * t)
        thick = TRACK + (TRACK_HOT - TRACK) * eased
        pad = KNOB / 2
        usable = max(1.0, w - 2 * pad)
        frac = (self._shown_pos / self.length) if self.length else 0.0
        frac = max(0.0, min(1.0, frac))
        top = (h - thick) / 2.0

        def pill(x: float, width: float, rgba: Gdk.RGBA) -> None:
            if width <= 0:
                return
            rr = Gsk.RoundedRect()
            rr.init_from_rect(Graphene.Rect().init(x, top, width, thick), thick / 2.0)
            snapshot.push_rounded_clip(rr)
            snapshot.append_color(rgba, Graphene.Rect().init(x, top, width, thick))
            snapshot.pop()

        track = Gdk.RGBA()
        track.red, track.green, track.blue, track.alpha = colour.red, colour.green, colour.blue, 0.24 * alpha
        fill = Gdk.RGBA()
        fill.red, fill.green, fill.blue, fill.alpha = colour.red, colour.green, colour.blue, colour.alpha * alpha
        pill(pad, usable, track)
        pill(pad, usable * frac, fill)
        if eased > 0.01 and self.length:
            cx = pad + usable * frac
            k = KNOB * (0.55 + 0.45 * eased)
            knob_col = Gdk.RGBA()
            knob_col.red, knob_col.green, knob_col.blue, knob_col.alpha = fill.red, fill.green, fill.blue, fill.alpha * eased
            rr = Gsk.RoundedRect()
            rr.init_from_rect(Graphene.Rect().init(cx - k / 2, (h - k) / 2, k, k), k / 2)
            snapshot.push_rounded_clip(rr)
            snapshot.append_color(knob_col, Graphene.Rect().init(cx - k / 2, (h - k) / 2, k, k))
            snapshot.pop()
        root = self.get_root()
        if self.has_focus() and isinstance(root, Gtk.Window) and root.get_focus_visible():
            outline = Gsk.RoundedRect()
            outline.init_from_rect(Graphene.Rect().init(0, 2, w, h - 4), 8)
            ring = Gdk.RGBA()
            ring.red, ring.green, ring.blue, ring.alpha = 0.45, 0.65, 1.0, 0.8
            snapshot.append_border(outline, [1.5] * 4, [ring] * 4)
