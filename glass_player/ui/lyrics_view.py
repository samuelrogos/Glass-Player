"""The Apple-Music-style lyrics list, drawn by hand.

The first version made every line a Gtk.Label and let GTK's CSS animate blur and opacity per label, with a
re-allocation of all of them on every frame. That was the lag. Here the view owns one cached Pango layout
per line and, on each frame, only moves and paints them: a transform, a colour, and (for the lines that are
out of focus) a blur. Nothing is measured or restyled while it glides.

* the current line is big and bright; its neighbours shrink, fade and blur with distance;
* every line that is being sung right now is lit, not just the newest one: two voices that overlap, or lines
  that share a time stamp, run at the same time;
* lines that have word timing (from Spicy Lyrics or enhanced LRC) are painted word by word: the sung part is
  lit with a soft edge that sweeps through the word, with a glow on the word being sung. Lines without it
  simply light up and scroll;
* ad-libs, the (bracketed) parts, sit below the main words in smaller, dimmer type;
* text is only ever drawn at a few fixed sizes (the glide between sizes is stepped), so the renderer can reuse
  its glyph pictures instead of making new ones on every frame;
* if frames take clearly longer than the screen's refresh interval, the view gives up the fanciest effects
  one by one (glow, then most of the blur) until it keeps up;
* scrolling by hand shows everything sharp for a few seconds, then the view eases back;
* clicking a line seeks to it.
"""

from __future__ import annotations

import bisect
import math
import os
import sys
import time as _time
from typing import Callable, Collection, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

from .. import colors, lrc

IDLE_SCALE = 0.84          # with "larger current line" on: the size of the other lines, relative to the current one
FLAT_SCALE = 0.94          # with it off (the default) every line is set at this fraction of the full size, always
GAP = 16.0                 # space between lines at scale 1.0
SIDE_PAD = 30
FOCUS = 0.40               # where the current line sits, as a fraction of the view's height
BROWSE_SECONDS = 3.5
GAP_TEXT = "• • •"
GAP_DOTS_SCALE = 1.5       # the pause dots are drawn larger than the text
FADE_EDGE = 0.13           # top/bottom fade, as a fraction of the height
FEATHER = 14.0             # softness of the front of the word sweep, in px at scale 1
UNSUNG = 0.52              # how bright the not-yet-sung part of the current line is
GLOW_RADIUS = 9.0
GLOW_ALPHA = 0.65
GLOW_TAIL = 0.35           # seconds a word keeps its bright glow after it has been sung
GLOW_SETTLE = 0.42         # gentle residual glow kept on already-sung words of the active line
LINE_GLOW_RADIUS = 8.0     # soft halo for line-synced active lyrics
LINE_GLOW_ALPHA = 0.38
SUB_SCALE = 0.70           # ad-libs are set at this fraction of the main words' size
SUB_GAP = 6.0              # px between the main words and the ad-libs below them (at scale 1)
SUB_DIM = 0.72             # ad-libs are a little dimmer than the main words
MINOR_SCALE = 0.80         # a line that is only an ad-lib is drawn like that, on a row of its own
MINOR_DIM = 0.80
SCALE_STEPS = 14           # the glide between IDLE_SCALE and 1.0 happens in this many steps
MAX_OVERLAP = 4.0          # lit lines that started longer ago than this (before the newest) don't hold the focus
SLOW_RATIO = 1.6           # frames this many times longer than the refresh interval count as "too slow"
LOOKS = {"d0": (1.0, 0.0), "d1": (0.62, 0.5), "d2": (0.46, 1.3), "d3": (0.34, 2.2), "d4": (0.24, 3.2)}


# ------------------------------------------------------------------------------- pure layout
def lit_rows(times: list[float], ends: list[float], pos: float, back: int = 12) -> tuple[tuple[int, ...], int]:
    """(the rows being sung at `pos`, the row the view keeps in focus).

    A row is being sung from its start until its end; rows may overlap (a second voice) and rows that share a
    start are sung together. When nobody is in the middle of a line, the line that started last stays lit until
    the next one starts. The focus goes to the earliest lit row, unless it started more than MAX_OVERLAP before
    the newest one (a badly timed end must not hold the view back). -1 before the first line.
    """
    last = bisect.bisect_right(times, pos) - 1
    if last < 0:
        return (), -1
    lit = sorted(i for i in range(last, max(-1, last - back), -1) if times[i] <= pos < ends[i])
    if not lit:
        return (last,), last
    newest = max(times[i] for i in lit)
    anchor = next(i for i in lit if times[i] >= newest - MAX_OVERLAP)
    return tuple(lit), anchor


def quantize_scale(s: float, steps: int = SCALE_STEPS, idle: float = IDLE_SCALE) -> float:
    """The size lines are really drawn at while they grow or shrink: one of a few fixed steps.

    GTK keeps a picture of every glyph per size. A size that changes a little on every frame means new
    pictures on every frame; a handful of fixed sizes means they are made once.
    """
    if s >= 1.0 or idle >= 1.0:
        return 1.0
    if s <= idle:
        return idle
    k = round((s - idle) / (1.0 - idle) * steps)
    return idle + k * (1.0 - idle) / steps


class FrameGovernor:
    """Watches how long frames take while the lyrics move and lowers the effects when the screen can't keep up.

    Level 0 is everything; 1 has no glow; 2 blurs only the nearest lines; 3 has no blur at all.
    It only ever steps down (a restart of the app starts at 0 again).
    """
    LEVELS = 3
    WARMUP = 40           # frames to look at before judging, after the start and after every step

    def __init__(self) -> None:
        self.level = 0
        self.ema = 1.0
        self.frames = 0

    def feed(self, dt: float, interval: float) -> bool:
        """One frame took `dt` seconds on a screen that refreshes every `interval`. True if the level changed."""
        if interval <= 0:
            interval = 1.0 / 60.0
        self.frames += 1
        self.ema += (min(dt / interval, 6.0) - self.ema) * 0.08
        if self.level < self.LEVELS and self.frames >= self.WARMUP and self.ema > SLOW_RATIO:
            self.level += 1
            self.frames = 0
            self.ema = 1.0
            return True
        return False


def layout_targets(heights: list[float], active: int, view_h: float, scale: float = 1.0, plain: bool = False,
                   scroll: Optional[float] = None, focus: float = FOCUS,
                   lit: Collection[int] = (), idle: float = IDLE_SCALE) -> tuple[list[float], list[float], float]:
    """Where each line wants to be: (y positions on screen, scales, the scroll that was used).

    Synced lyrics keep the active line (or the first one, before it starts) at `focus` of the view's height
    unless `scroll` is given (the person is browsing). Plain lyrics keep every line at full size, and so does
    every other line in `lit` (lines sung at the same time as the active one). `idle` is the size of the rest:
    1.0 means no line ever changes size, which is what keeps the glide smooth.
    """
    n = len(heights)
    if n == 0:
        return [], [], 0.0
    scales = [1.0 if (plain or i == active or i in lit) else idle for i in range(n)]
    gap = GAP * scale
    ys: list[float] = []
    y = 0.0
    for i in range(n):
        ys.append(y)
        y += heights[i] * scales[i] + gap
    if scroll is None:
        fi = min(max(active, 0), n - 1)
        scroll = ys[fi] + heights[fi] * scales[fi] / 2.0 - view_h * focus
    return [v - scroll for v in ys], scales, scroll


def hit_line(ys: list[float], heights: list[float], scales: list[float], y: float) -> int:
    """The line under a click at vertical position `y`; the closest one if the click fell in a gap. -1 if none."""
    best, best_d = -1, 1e9
    for i, (top, h, s) in enumerate(zip(ys, heights, scales)):
        bottom = top + h * s
        if top <= y <= bottom:
            return i
        d = min(abs(y - top), abs(y - bottom))
        if d < best_d:
            best, best_d = i, d
    return best


def css_class_for(index: int, active: int, plain: bool, lit: Collection[int] = ()) -> str:
    """dN: how far line `index` is from the current one (d0 is the current line). Plain lyrics have none.

    When several lines are lit they are all d0 and the others count from the nearest of them.
    """
    if plain:
        return ""
    if index == active or index in lit:
        return "d0"
    near = min((abs(index - j) for j in lit), default=abs(index - active))
    return f"d{min(max(near, 1), 4)}"


def look_for(index: int, active: int, plain: bool, browsing: bool, gap: bool, lit: Collection[int] = (),
             level: int = 0) -> tuple[float, float, float]:
    """(opacity, blur radius, heat) a line wants. Heat 1 is the colour of the line being sung.

    `level` is the FrameGovernor's: from 2 on only the nearest lines are blurred, from 3 none.
    """
    if plain:
        return 0.86, 0.0, 0.0
    cls = css_class_for(index, active, plain, lit)
    current = cls == "d0"
    if browsing:
        return (1.0 if current else (0.0 if gap else 0.80)), 0.0, 1.0 if current else 0.0
    opacity, blur = LOOKS[cls]
    if level >= 3 or (level >= 2 and cls not in ("d0", "d1", "d2")):
        blur = 0.0
    if gap:
        opacity = 0.8 if current else 0.0
    return opacity, blur, 1.0 if current else 0.0


def edge_fade(top: float, bottom: float, height: float) -> float:
    """1 in the middle of the view, falling to 0 at the top and bottom edges (by the line's centre)."""
    zone = FADE_EDGE * height
    if zone <= 0:
        return 1.0
    centre = (top + bottom) / 2.0
    d = min(centre, height - centre)
    t = max(0.0, min(1.0, d / zone))
    return t * t * (3.0 - 2.0 * t)


def sweep_pieces(widths: list[float], fraction: float) -> list[float]:
    """A chunk of text may be cut across wrapped lines. Spread how much of it is sung over its pieces, in order."""
    total = sum(widths)
    filled = max(0.0, min(1.0, fraction)) * total
    out = []
    for w in widths:
        take = max(0.0, min(w, filled))
        out.append(take / w if w > 0 else 1.0)
        filled -= take
    return out


def sweep_edges(x0: float, x1: float, fraction: float, feather: float) -> tuple[float, float]:
    """Where the fully lit part ends and the soft edge ends, for a chunk spanning x0..x1.

    The edge starts out left of the chunk and finishes right of it, so at fraction 1 it is all lit and at 0
    none of it is: no jump when a word completes.
    """
    solid = x0 + fraction * ((x1 - x0) + feather) - feather
    return min(max(solid, x0), x1), min(max(solid + feather, x0), x1)


class _Part:
    """One block of text inside a row: the main words, or the ad-libs below them."""
    __slots__ = ("text", "words", "layout", "h", "dy", "pieces", "dim", "font")

    def __init__(self, text: str, words: tuple = (), dim: float = 1.0, font: float = 1.0):
        self.text = text
        self.words = words
        self.dim = dim                  # opacity factor (ad-libs are dimmer)
        self.font = font                # type size factor (ad-libs are smaller)
        self.layout: Optional[Pango.Layout] = None
        self.h = 0.0
        self.dy = 0.0                   # where it starts inside the row
        self.pieces: Optional[list] = None      # per word: [(x0, x1, y0, y1), ...], filled in when the line is lit


class _Row:
    __slots__ = ("time", "gap", "end", "right", "minor", "main", "sub", "h", "y", "s", "ty", "ts",
                 "alpha", "blur", "heat", "ta", "tb", "th")

    def __init__(self, main: _Part, when: Optional[float], gap: bool, end: float = 0.0, right: bool = False,
                 sub: Optional[_Part] = None, minor: bool = False):
        self.main = main
        self.sub = sub
        self.time = when
        self.gap = gap
        self.end = end
        self.right = right
        self.minor = minor
        self.h = 0.0
        self.y = 0.0
        self.s = 1.0
        self.ty = 0.0
        self.ts = 1.0
        self.alpha = 0.0
        self.blur = 0.0
        self.heat = 0.0
        self.ta = self.tb = self.th = 0.0

    @property
    def text(self) -> str:
        return self.main.text

    @property
    def words(self) -> tuple:
        return self.main.words

    def parts(self):
        return (self.main, self.sub) if self.sub is not None else (self.main,)

    def timed(self) -> bool:
        return any(p.words for p in self.parts())


class LyricsView(Gtk.Widget):
    __gtype_name__ = "GlassLyricsView"

    def __init__(self, position: Callable[[], float], seek: Optional[Callable[[float], None]] = None) -> None:
        super().__init__()
        self.position_fn = position
        self.seek_fn = seek
        self.rows: list[_Row] = []
        self.plain = False
        self.active = -2                 # -2: nothing laid out yet
        self.lit: tuple[int, ...] = ()   # every row being sung now (the focus row is one of them)
        self.governor = FrameGovernor()
        self._stale_pos: Optional[float] = None    # not None: the lyrics on show are the last song's, frozen
        self._font_sig = ""
        self._times: list[float] = []
        self._ends: list[float] = []
        self._stats = bool(os.environ.get("GLASS_LYRICS_STATS"))
        self._stats_t = 0.0
        self._stats_n = 0
        self._stats_worst = 0.0
        self.font_scale = 1.0
        self.words_on = True
        self.grow = False                # True: the current line is set larger than the others (sizes then change as it moves)
        self.glow_rgb = colors.glow_for(colors.DEFAULT_ACCENT)
        self.scroll_abs: Optional[float] = None    # None: follow the song; a number: the person is browsing
        self._scroll_used = 0.0
        self.browse_until = 0.0
        self._width = 0
        self._height = 0
        self._layout_key: tuple = ()
        self._rows_gen = 0
        self._tick_id = 0
        self._poll_id = 0
        self._last_tick = 0
        self._last_pos = -1.0
        self._snap = True                # place lines immediately (no gliding) on the next layout
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_hexpand(True)
        self.set_vexpand(True)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)
        click = Gtk.GestureClick.new()
        click.connect("released", self._on_click)
        self.add_controller(click)
        self.connect("map", lambda *_: self._start_poll())
        self.connect("unmap", lambda *_: self._stop_poll())

    # =================================================================================== content
    def clear(self) -> None:
        self.rows = []
        self._times, self._ends = [], []
        self._rows_gen += 1
        self.active = -2
        self.lit = ()
        self.scroll_abs = None
        self.browse_until = 0.0
        self._snap = True
        self.set_stale(False)
        self.remove_css_class("plain")
        self.remove_css_class("browsing")
        self.queue_resize()

    def set_stale(self, stale: bool) -> None:
        """The song changed and its lyrics aren't here yet: keep showing the last ones, frozen and dimmed."""
        if stale and self._stale_pos is None and self.rows:
            self._stale_pos = self.position_fn()
            self.set_opacity(0.35)
        elif not stale and self._stale_pos is not None:
            self._stale_pos = None
            self.set_opacity(1.0)

    def _pos(self) -> float:
        return self._stale_pos if self._stale_pos is not None else self.position_fn()

    def set_synced(self, lines: list[lrc.Line]) -> None:
        self.clear()
        self.plain = False
        for i, ln in enumerate(lines):
            if not ln.text.strip() and not ln.sub_text and not ln.sub_words:
                nxt = lines[i + 1].time if i + 1 < len(lines) else ln.time + 4.0
                dots = lrc.Word(ln.time, max(ln.time + 0.5, nxt), GAP_TEXT)     # the dots light up while the pause lasts
                self.rows.append(_Row(_Part(GAP_TEXT, (dots,)), ln.time, True, dots.end))
                continue
            text = "".join(w.text for w in ln.words).rstrip() if ln.words else ln.text
            main = _Part(text or ln.text, ln.words, MINOR_DIM if ln.minor else 1.0, MINOR_SCALE if ln.minor else 1.0)
            sub = None
            if (ln.sub_text or ln.sub_words) and not ln.minor:
                sub_text = "".join(w.text for w in ln.sub_words).strip() if ln.sub_words else ln.sub_text
                sub = _Part(sub_text or ln.sub_text, ln.sub_words, SUB_DIM, SUB_SCALE)
            self.rows.append(_Row(main, ln.time, False, ln.end, ln.right, sub, ln.minor))
        self._times = [float(r.time) for r in self.rows]
        self._ends = [max(r.end, float(r.time) + 0.05) for r in self.rows]
        self._after_content()

    def set_plain(self, text: str) -> None:
        self.clear()
        self.plain = True
        self.add_css_class("plain")
        self.scroll_abs = 0.0
        for raw in lrc.plain_lines(text):
            self.rows.append(_Row(_Part(raw if raw.strip() else " "), None, not raw.strip()))
        self._after_content()

    def _after_content(self) -> None:
        self._layout_key = ()
        self._ensure_layouts()
        lit, idx = self._focus_state(self._pos())
        self._set_active(idx, lit, snap=True)
        self.queue_resize()
        self._kick()

    def set_font_scale(self, factor: float) -> None:
        factor = max(0.5, min(3.0, factor))
        if abs(factor - self.font_scale) < 0.005:
            return
        self.font_scale = factor
        self._snap = True
        self.queue_resize()

    def set_grow(self, on: bool) -> None:
        """Whether the current line is larger than the rest. Off by default: text that never changes size glides smoothly."""
        if on != self.grow:
            self.grow = on
            self._layout_key = ()
            self._snap = True
            self.queue_resize()

    def idle_scale(self) -> float:
        return IDLE_SCALE if self.grow else 1.0

    def set_word_mode(self, on: bool) -> None:
        if on != self.words_on:
            self.words_on = on
            self.queue_draw()
            self._kick()

    def set_glow(self, rgb: colors.RGB) -> None:
        self.glow_rgb = rgb
        self.queue_draw()

    def has_words(self) -> bool:
        return any(r.timed() and not r.gap for r in self.rows)

    # ==================================================================================== layout
    def _side(self) -> int:
        return int(SIDE_PAD * min(1.6, self.font_scale))

    def _text_width(self) -> int:
        return max(40, self._width - 2 * self._side())

    def _ensure_layouts(self) -> None:
        """(Re)build the Pango layouts when the width, the type size or the content changed."""
        if self._width <= 0 or not self.rows:
            return
        key = (self._text_width(), round(self.font_scale, 3), self._rows_gen, self.grow)
        if key == self._layout_key:
            return
        self._layout_key = key
        width = self._text_width()
        sub_gap = SUB_GAP * self.font_scale
        flat = 1.0 if (self.grow or self.plain) else FLAT_SCALE
        for row in self.rows:
            for part in row.parts():
                lay = self.create_pango_layout(part.text)
                attrs = Pango.AttrList()
                dots = GAP_DOTS_SCALE if row.gap and not self.plain else 1.0
                attrs.insert(Pango.attr_scale_new(self.font_scale * part.font * dots * flat))
                lay.set_attributes(attrs)
                lay.set_wrap(Pango.WrapMode.WORD_CHAR)
                lay.set_width(width * Pango.SCALE)
                lay.set_alignment(Pango.Alignment.RIGHT if row.right else Pango.Alignment.LEFT)
                part.layout = lay
                part.h = float(lay.get_pixel_size()[1])
                part.pieces = None
                part.dy = 0.0
            row.h = row.main.h
            if row.sub is not None:
                row.sub.dy = row.main.h + sub_gap
                row.h = row.sub.dy + row.sub.h

    def _plain_pad(self) -> float:
        return max(24.0 * self.font_scale, self._height * 0.09)

    def _retarget(self) -> None:
        if not self.rows:
            return
        scroll = self.scroll_abs
        if self.plain and scroll is not None:
            scroll -= self._plain_pad()           # unsynced text starts a little way down, clear of the edge fade
        ys, scales, used = layout_targets([r.h for r in self.rows], self.active, float(self._height),
                                          self.font_scale, self.plain, scroll, lit=self.lit, idle=self.idle_scale())
        self._scroll_used = used
        browsing = self.browsing()
        snap, self._snap = self._snap, False          # a snap is used up by the layout that follows it
        for i, (row, y, s) in enumerate(zip(self.rows, ys, scales)):
            row.ty, row.ts = y, s
            look = look_for(i, self.active, self.plain, browsing, row.gap, self.lit, self.governor.level)
            row.ta, row.tb, row.th = look
            if snap:
                row.y, row.s = y, s
                row.alpha, row.blur, row.heat = look

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 160, 360, -1, -1
        return 120, 420, -1, -1

    def do_size_allocate(self, width, height, baseline):
        if width != self._width:
            self._width = width
            self._snap = True
        self._height = height
        self._ensure_layouts()
        self._retarget()
        if self.rows and not self._tick_id and self._unsettled():
            self._kick()
        self.queue_draw()

    def do_css_changed(self, change) -> None:
        Gtk.Widget.do_css_changed(self, change)
        # Only a different font needs new layouts. Switching between synced and plain lyrics changes a class on
        # this widget (hence a CSS change) and used to rebuild every layout a second time.
        sig = self.get_pango_context().get_font_description().to_string()
        if sig != self._font_sig:
            self._font_sig = sig
            self._layout_key = ()
            self.queue_resize()
        else:
            self.queue_draw()

    def _unsettled(self) -> bool:
        return any(abs(r.y - r.ty) > 0.4 or abs(r.s - r.ts) > 0.003 or abs(r.alpha - r.ta) > 0.01
                   or abs(r.blur - r.tb) > 0.05 or abs(r.heat - r.th) > 0.01 for r in self.rows)

    # =================================================================================== animation
    def _kick(self) -> None:
        if not self._tick_id and self.get_mapped():
            self._last_tick = 0
            self._tick_id = self.add_tick_callback(self._tick)

    def _tau_y(self, i: int) -> float:
        if self.browsing():
            return 0.08
        if self.plain or self.active < 0:
            return 0.20
        d = i - self.active
        return 0.24 if d <= 0 else 0.26 + 0.035 * min(d, 8)      # lines below lag a little: a soft wave

    def _tick(self, _widget, clock) -> bool:
        now = clock.get_frame_time()
        consecutive = bool(self._last_tick)
        dt = 1 / 60 if not consecutive else min(0.1, (now - self._last_tick) / 1_000_000.0)
        self._last_tick = now
        if consecutive and dt < 0.09:
            self._watch_frame(clock, now, dt)
        if self.browse_until > 0 and not self.browsing():
            self._end_browse()
        pos = self._pos()
        lit, idx = self._focus_state(pos)
        if idx != self.active or lit != self.lit:
            self._set_active(idx, lit)
        self._retarget()
        ease = 1.0 - math.exp(-dt / 0.20)
        for i, row in enumerate(self.rows):
            row.y += (row.ty - row.y) * (1.0 - math.exp(-dt / self._tau_y(i)))
            row.s += (row.ts - row.s) * ease
            row.alpha += (row.ta - row.alpha) * ease
            row.blur += (row.tb - row.blur) * ease
            row.heat += (row.th - row.heat) * ease
            if abs(row.ty - row.y) < 0.15:
                row.y = row.ty
            if abs(row.ts - row.s) < 0.002:
                row.s = row.ts
            if abs(row.ta - row.alpha) < 0.004:
                row.alpha = row.ta
            if abs(row.tb - row.blur) < 0.03:
                row.blur = row.tb
            if abs(row.th - row.heat) < 0.004:
                row.heat = row.th
        moved = pos != self._last_pos
        self._last_pos = pos
        sweeping = moved and self._sweeping(pos)
        self.queue_draw()
        if self._unsettled() or self.browsing() or sweeping:
            return True
        self._tick_id = 0
        return False

    def _watch_frame(self, clock, now: int, dt: float) -> None:
        """Feed the frame governor, and print a line a second when GLASS_LYRICS_STATS is set."""
        interval = 0.0
        try:
            interval = clock.get_refresh_info(now)[0] / 1_000_000.0
        except (TypeError, ValueError, AttributeError):
            pass
        if self.governor.feed(dt, interval):
            if self._stats:
                print(f"lyrics: frames are slow, effects lowered to level {self.governor.level}", file=sys.stderr)
            self._retarget()
        if self._stats:
            self._stats_n += 1
            self._stats_worst = max(self._stats_worst, dt)
            t = _time.monotonic()
            if not self._stats_t:
                self._stats_t = t
            elif t - self._stats_t >= 1.0:
                fps = self._stats_n / (t - self._stats_t)
                print(f"lyrics: {fps:5.1f} frames/s while moving, slowest {self._stats_worst * 1000:5.1f} ms, "
                      f"screen {1 / interval if interval else 0:5.1f} Hz, effects level {self.governor.level}", file=sys.stderr)
                self._stats_t, self._stats_n, self._stats_worst = t, 0, 0.0

    def _sweeping(self, pos: float) -> bool:
        """Is any lit line one whose words are being lit right now?"""
        if not self.words_on or self.plain:
            return False
        for i in self.lit:
            if not 0 <= i < len(self.rows):
                continue
            row = self.rows[i]
            if row.timed() and row.time is not None and row.time - 0.3 <= pos <= max(row.end, row.time) + 0.5:
                return True
        return False

    # ======================================================================================= sync
    def _focus_state(self, pos: float) -> tuple[tuple[int, ...], int]:
        """(rows sung at `pos`, the row in focus). Nothing for plain lyrics."""
        if self.plain or not self._times:
            return (), -1
        return lit_rows(self._times, self._ends, pos)

    def _start_poll(self) -> None:
        if not self._poll_id:
            self._poll_id = GLib.timeout_add(90, self._poll)
        self._kick()

    def _stop_poll(self) -> None:
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def _poll(self) -> bool:
        if self.rows and not self.plain:
            pos = self._pos()
            lit, idx = self._focus_state(pos)
            if idx != self.active or lit != self.lit:
                self._set_active(idx, lit)
            elif not self._tick_id and self._sweeping(pos):
                self._kick()                      # playback resumed inside a line with timed words
        return GLib.SOURCE_CONTINUE

    def _set_active(self, idx: int, lit: tuple[int, ...] = (), snap: bool = False) -> None:
        old = self.active
        self.active = idx
        self.lit = lit
        if snap or old < -1 or (abs(idx - old) > 7 and not self.browsing()):
            self._snap = True
        self._retarget()
        self.queue_draw()
        self._kick()

    # ===================================================================================== input
    def browsing(self) -> bool:
        return self.browse_until > 0 and _time.monotonic() < self.browse_until

    def _end_browse(self) -> None:
        self.browse_until = 0.0
        if not self.plain:
            self.scroll_abs = None
        self.remove_css_class("browsing")
        self._kick()

    def _content_height(self) -> float:
        if not self.rows:
            return 0.0
        return sum(r.h * (1.0 if self.plain else IDLE_SCALE) + GAP * self.font_scale for r in self.rows)

    def _on_scroll(self, _ctl, _dx, dy) -> bool:
        if not self.rows:
            return False
        step = dy * 46.0 * self.font_scale
        start = self._scroll_used if self.scroll_abs is None else self.scroll_abs
        low = 0.0 if self.plain else -self._height * 0.5
        high = max(low, self._content_height() - (self._height * 0.8 if self.plain else self._height * 0.5))
        self.scroll_abs = min(high, max(low, start + step))
        if not self.plain:
            self.browse_until = _time.monotonic() + BROWSE_SECONDS
            self.add_css_class("browsing")
        self._kick()
        return True

    def _on_click(self, _gesture, _n_press, _x, y) -> None:
        if self.plain or not self.seek_fn or not self.rows:
            return
        idx = hit_line([r.y for r in self.rows], [r.h for r in self.rows], [r.s for r in self.rows], y)
        if idx < 0 or self.rows[idx].time is None:
            return
        self._end_browse()
        self.seek_fn(self.rows[idx].time)

    # =============================================================================== word pieces
    def _word_pieces(self, part: _Part) -> list:
        """For each timed chunk of a block of text: the rectangles it covers in the layout (one per wrapped line).

        Chunks are measured on their visible glyphs, so the space after a word is not part of its sweep. If the
        words don't spell the text (they should), it gets no word effect.
        """
        if part.pieces is not None:
            return part.pieces
        lay = part.layout
        part.pieces = []
        if lay is None:
            return part.pieces
        scale = float(Pango.SCALE)
        text = lay.get_text()
        lines = []                                # per wrapped line: top, bottom, left, right in layout px
        it = lay.get_iter()
        while True:
            y0, y1 = it.get_line_yrange()
            logical = it.get_line_extents()[1]
            lines.append((y0 / scale, y1 / scale, logical.x / scale, (logical.x + logical.width) / scale))
            if not it.next_line():
                break
        pieces: list = []
        pos = 0                                   # character offset in `text`
        for word in part.words:
            chunk = word.text
            shown = chunk.rstrip()
            if text[pos:pos + len(shown)] != shown:
                return part.pieces
            if not shown:
                pieces.append([])
                pos += len(chunk)
                continue
            a_ = len(text[:pos].encode("utf-8"))
            b_ = len(text[:pos + len(shown)].encode("utf-8"))
            last = len(shown[-1].encode("utf-8"))
            la, xa = lay.index_to_line_x(a_, False)
            lb, xb = lay.index_to_line_x(b_ - last, True)
            out = []
            for li in range(la, lb + 1):
                if li >= len(lines):
                    break
                y0, y1, lx0, lx1 = lines[li]
                x0 = (lx0 + xa / scale) if li == la else lx0
                x1 = (lx0 + xb / scale) if li == lb else lx1
                if x1 > x0:
                    out.append((x0, x1, y0, y1))
            pieces.append(out)
            pos += len(chunk)
        part.pieces = pieces
        return pieces

    # ===================================================================================== drawing
    @staticmethod
    def _rgba(r: float, g: float, b: float, a: float) -> Gdk.RGBA:
        c = Gdk.RGBA()
        c.red, c.green, c.blue, c.alpha = r, g, b, max(0.0, min(1.0, a))
        return c

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0 or not self.rows:
            return
        base = self.get_color()
        glow = tuple(c / 255.0 for c in self.glow_rgb)
        pos = self._pos()
        side = float(self._side())
        level = self.governor.level
        for row in self.rows:
            if row.main.layout is None:
                continue
            top, bottom = row.y, row.y + row.h * row.s
            if bottom < -40 or top > h + 40:
                continue
            alpha = row.alpha * base.alpha * edge_fade(top, bottom, float(h))
            if alpha < 0.01:
                continue
            rs = row.s if self.plain else quantize_scale(row.s, idle=self.idle_scale())
            snapshot.save()
            # lines that sit on the right shrink towards the right edge, so they don't slide when they become current
            shift = self._text_width() * (1.0 - rs) if row.right else 0.0
            snapshot.translate(Graphene.Point().init(side + shift, round(row.y * 4.0) / 4.0))
            if rs != 1.0:
                snapshot.scale(rs, rs)
            blurred = row.blur > 0.3
            if blurred:
                snapshot.push_blur(row.blur)
            # colour: the person's text colour, drawn towards the cover's glow as the line becomes the current one
            heat = row.heat
            rgb = tuple(b_ + (g_ - b_) * heat for b_, g_ in zip((base.red, base.green, base.blue), glow))
            for part in row.parts():
                if part.layout is None:
                    continue
                if part.dy:
                    snapshot.save()
                    snapshot.translate(Graphene.Point().init(0, part.dy))
                self._paint(snapshot, row, part, pos, rgb, alpha * part.dim, level)
                if part.dy:
                    snapshot.restore()
            if blurred:
                snapshot.pop()
            snapshot.restore()

    def _paint(self, snapshot: Gtk.Snapshot, row: _Row, part: _Part, pos: float, rgb: tuple, alpha: float,
               level: int) -> None:
        """One block of text: lit word by word if it has timed words and is being sung, else in one go."""
        if (self.words_on and not self.plain and part.words and row.heat > 0.5 and row.time is not None
                and self._draw_words(snapshot, part, pos, rgb, alpha, level)):
            return
        if level < 1 and row.heat > 0.05 and not self.plain:
            snapshot.push_blur(LINE_GLOW_RADIUS * self.font_scale)
            snapshot.append_layout(part.layout, self._rgba(*rgb, alpha * LINE_GLOW_ALPHA * row.heat))
            snapshot.pop()
        snapshot.append_layout(part.layout, self._rgba(*rgb, alpha))

    def _draw_words(self, snapshot: Gtk.Snapshot, part: _Part, pos: float, rgb: tuple, alpha: float,
                    level: int) -> bool:
        """A block of text lit word by word. False if it can't be done (the caller draws it plainly)."""
        pieces = self._word_pieces(part)
        if not pieces or len(pieces) != len(part.words):
            return False
        fractions = lrc.word_fractions(part.words, pos)
        if all(f <= 0.0 for f in fractions):
            snapshot.append_layout(part.layout, self._rgba(*rgb, alpha * UNSUNG))
            return True
        if all(f >= 1.0 for f in fractions):
            snapshot.append_layout(part.layout, self._rgba(*rgb, alpha))
        else:
            snapshot.append_layout(part.layout, self._rgba(*rgb, alpha * UNSUNG))
            self._lit(snapshot, part, pieces, fractions, rgb, alpha)
        if level < 1:
            self._glow(snapshot, part, pieces, fractions, pos, rgb, alpha)
        return True

    def _lit(self, snapshot: Gtk.Snapshot, part: _Part, pieces: list, fractions: list, rgb: tuple, alpha: float) -> None:
        """The sung part: the bright text, masked to the words' sweep (a soft front edge in the word being sung)."""
        feather = FEATHER * self.font_scale
        snapshot.push_mask(Gsk.MaskMode.ALPHA)
        opaque = self._rgba(1, 1, 1, 1)
        clear = self._rgba(1, 1, 1, 0)
        for rects, f in zip(pieces, fractions):
            if f <= 0.0:
                continue
            for (x0, x1), pf, (y0, y1) in self._per_piece(rects, f):
                solid, ramp = sweep_edges(x0, x1, pf, feather)
                if solid > x0:
                    snapshot.append_color(opaque, Graphene.Rect().init(x0, y0, solid - x0, y1 - y0))
                if ramp > solid and pf < 1.0:
                    stops = []
                    for offset, color in ((0.0, opaque), (1.0, clear)):
                        stop = Gsk.ColorStop()
                        stop.offset = offset
                        stop.color = color
                        stops.append(stop)
                    # the gradient is laid out over the unclipped ramp so the part inside the chunk has the right alpha
                    full_a = x0 + pf * ((x1 - x0) + feather) - feather
                    snapshot.push_clip(Graphene.Rect().init(solid, y0, ramp - solid, y1 - y0))
                    snapshot.append_linear_gradient(Graphene.Rect().init(full_a, y0, feather, y1 - y0),
                                                    Graphene.Point().init(full_a, 0), Graphene.Point().init(full_a + feather, 0), stops)
                    snapshot.pop()
        snapshot.pop()
        snapshot.append_layout(part.layout, self._rgba(*rgb, alpha))
        snapshot.pop()

    @staticmethod
    def _per_piece(rects: list, fraction: float):
        """(x0, x1), how far through that piece, (y0, y1) for each rectangle a chunk covers."""
        widths = [r[1] - r[0] for r in rects]
        for (x0, x1, y0, y1), pf in zip(rects, sweep_pieces(widths, fraction)):
            yield (x0, x1), pf, (y0, y1)

    def _glow(self, snapshot: Gtk.Snapshot, part: _Part, pieces: list, fractions: list, pos: float, rgb: tuple,
              alpha: float) -> None:
        """A soft halo on the word being sung (and, fading out, on the one just sung).

        Only a small patch around those words is blurred: blurring the whole line on every frame is what makes
        weaker graphics cards stutter.
        """
        if GLOW_ALPHA <= 0:
            return
        radius = GLOW_RADIUS * self.font_scale
        pad = radius * 2.5
        feather = FEATHER * self.font_scale
        for word, rects, f in zip(part.words, pieces, fractions):
            if f <= 0.0 or not rects:
                continue
            weight = 1.0 if f < 1.0 else max(GLOW_SETTLE, 1.0 - (pos - word.end) / GLOW_TAIL)
            if weight <= 0.0:
                continue
            for (x0, x1), pf, (y0, y1) in self._per_piece(rects, f):
                solid = sweep_edges(x0, x1, pf, feather)[0]
                if solid <= x0:
                    continue
                snapshot.push_clip(Graphene.Rect().init(x0 - pad, y0 - pad, (x1 - x0) + 2 * pad, (y1 - y0) + 2 * pad))
                snapshot.push_blur(radius)
                snapshot.push_clip(Graphene.Rect().init(x0, y0, solid - x0, y1 - y0))
                snapshot.append_layout(part.layout, self._rgba(*rgb, alpha * GLOW_ALPHA * weight))
                snapshot.pop()
                snapshot.pop()
                snapshot.pop()

    def do_dispose(self) -> None:
        self._stop_poll()
        self.rows = []
        Gtk.Widget.do_dispose(self)


LyricsView.set_css_name("lyrics")
