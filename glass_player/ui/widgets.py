"""Small building blocks shared by the pages and the player views."""

from __future__ import annotations

import math
from typing import Callable, Iterable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

H = Gtk.Orientation.HORIZONTAL
V = Gtk.Orientation.VERTICAL
CENTER = Gtk.Align.CENTER
START = Gtk.Align.START
END = Gtk.Align.END
FILL = Gtk.Align.FILL


def icon(name: str, size: int = 18, css: Iterable[str] = ()) -> Gtk.Image:
    """One of the bundled symbolic icons (see data/icons)."""
    img = Gtk.Image.new_from_icon_name(f"gp-{name}-symbolic")
    img.set_pixel_size(size)
    for c in css:
        img.add_css_class(c)
    return img


def set_icon(img: Gtk.Image, name: str) -> None:
    img.set_from_icon_name(f"gp-{name}-symbolic")


def label(
    text: str = "",
    css: Iterable[str] = (),
    xalign: float = 0.0,
    wrap: bool = False,
    ellipsize: bool = False,
    hexpand: bool = False,
    selectable: bool = False,
) -> Gtk.Label:
    lb = Gtk.Label(label=text, xalign=xalign)
    for c in css:
        lb.add_css_class(c)
    if wrap:
        lb.set_wrap(True)
        lb.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        lb.set_ellipsize(Pango.EllipsizeMode.END)
    lb.set_hexpand(hexpand)
    lb.set_selectable(selectable)
    return lb


def spaced(text: str) -> Gtk.Label:
    """A small-caps style card title: upper-case with a little letter spacing."""
    lb = label(text.upper(), ["card-title"], hexpand=True)
    try:
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_letter_spacing_new(700))
        lb.set_attributes(attrs)
    except (AttributeError, TypeError):
        pass
    return lb


def box(
    orientation: Gtk.Orientation = V,
    spacing: int = 0,
    css: Iterable[str] = (),
    hexpand: bool = False,
    vexpand: bool = False,
    halign: Optional[Gtk.Align] = None,
    valign: Optional[Gtk.Align] = None,
) -> Gtk.Box:
    b = Gtk.Box(orientation=orientation, spacing=spacing)
    for c in css:
        b.add_css_class(c)
    b.set_hexpand(hexpand)
    b.set_vexpand(vexpand)
    if halign is not None:
        b.set_halign(halign)
    if valign is not None:
        b.set_valign(valign)
    return b


def margins(widget: Gtk.Widget, top: int = 0, end: int = 0, bottom: int = 0, start: int = 0) -> Gtk.Widget:
    widget.set_margin_top(top)
    widget.set_margin_end(end)
    widget.set_margin_bottom(bottom)
    widget.set_margin_start(start)
    return widget


def button(
    text: Optional[str] = None,
    icon_name: Optional[str] = None,
    css: Iterable[str] = (),
    tooltip: Optional[str] = None,
    on_click: Optional[Callable[[Gtk.Button], None]] = None,
) -> Gtk.Button:
    btn = Gtk.Button()
    btn.add_css_class("btn")
    for c in css:
        btn.add_css_class(c)
    if icon_name and text:
        inner = box(H, 8, halign=CENTER)
        inner.append(icon(icon_name, 16))
        inner.append(Gtk.Label(label=text))
        btn.set_child(inner)
    elif icon_name:
        btn.add_css_class("icon")
        btn.set_child(icon(icon_name, 18))
    else:
        btn.set_label(text or "")
    if tooltip:
        btn.set_tooltip_text(tooltip)
    btn.set_valign(CENTER)
    if on_click:
        btn.connect("clicked", on_click)
    return btn


def switch(active: bool = False) -> Gtk.Switch:
    sw = Gtk.Switch()
    sw.set_valign(CENTER)
    sw.set_active(active)
    return sw


def spinner(size: int = 18) -> Gtk.Spinner:
    sp = Gtk.Spinner()
    sp.set_size_request(size, size)
    sp.set_valign(CENTER)
    return sp


def clear(container: Gtk.Box) -> None:
    child = container.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        container.remove(child)
        child = nxt


def smooth_scroll(scroller: Gtk.ScrolledWindow, step: float = 120.0, duration: float = 0.24) -> Gtk.ScrolledWindow:
    """Smoothly glide scrolling on `scroller` with a cubic ease-out curve (no snap, no lingering tail)."""
    scroller.set_kinetic_scrolling(True)
    state = {
        "start": 0.0, "pos": 0.0, "target": 0.0, "elapsed": 0.0,
        "tick": 0, "last": 0, "setting": False, "last_val": 0.0,
    }

    def stop() -> None:
        if state["tick"]:
            scroller.remove_tick_callback(state["tick"])
            state["tick"] = 0
            state["last"] = 0

    def tick(_widget, clock) -> bool:
        now = clock.get_frame_time()
        dt = 1 / 60 if not state["last"] else min(0.05, (now - state["last"]) / 1_000_000.0)
        state["last"] = now
        vadj = scroller.get_vadjustment()
        lo = vadj.get_lower()
        hi = max(lo, vadj.get_upper() - vadj.get_page_size())
        target = max(lo, min(hi, state["target"]))
        state["target"] = target
        state["elapsed"] = min(duration, state["elapsed"] + dt)
        u = state["elapsed"] / duration
        eased = 1.0 - (1.0 - u) ** 3
        val = state["start"] + (target - state["start"]) * eased
        state["pos"] = val
        state["setting"] = True
        state["last_val"] = val
        vadj.set_value(val)
        state["setting"] = False
        if u >= 1.0:
            state["tick"] = 0
            state["last"] = 0
            return False
        return True

    def on_scroll(ctl, _dx: float, dy: float) -> bool:
        if dy == 0:
            return False
        is_surface = (
            hasattr(ctl, "get_unit")
            and hasattr(Gdk, "ScrollUnit")
            and ctl.get_unit() == Gdk.ScrollUnit.SURFACE
        )
        vadj = scroller.get_vadjustment()
        lo = vadj.get_lower()
        hi = max(lo, vadj.get_upper() - vadj.get_page_size())
        if hi <= lo:
            return False
        delta = dy * 2.4 if is_surface else dy * step
        cur = vadj.get_value()
        if not state["tick"]:
            state["pos"] = cur
            state["target"] = cur
        elif (state["target"] - state["pos"]) * delta < 0:
            state["target"] = state["pos"]
        state["start"] = state["pos"]
        state["target"] = max(lo, min(hi, state["target"] + delta))
        state["elapsed"] = 0.0
        if not state["tick"] and scroller.get_mapped():
            state["last"] = 0
            state["last_val"] = cur
            state["tick"] = scroller.add_tick_callback(tick)
        elif not scroller.get_mapped():
            state["pos"] = state["target"]
            state["setting"] = True
            state["last_val"] = state["target"]
            vadj.set_value(state["target"])
            state["setting"] = False
        return True

    def on_value_changed(vadj) -> None:
        if state["setting"] or not state["tick"]:
            return
        # Ignore small layout-estimation nudges from Gtk.ListView; only cancel on a real external jump/drag.
        if abs(vadj.get_value() - state["last_val"]) > 30.0:
            stop()

    ctl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
    ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    ctl.connect("scroll", on_scroll)
    scroller.add_controller(ctl)
    scroller.get_vadjustment().connect("value-changed", on_value_changed)
    scroller.connect("unmap", lambda *_: stop())
    return scroller


def glass_list(hoverable: bool = False) -> Gtk.ListBox:
    lb = Gtk.ListBox()
    lb.set_selection_mode(Gtk.SelectionMode.NONE)
    lb.add_css_class("glass-list")
    lb.set_activate_on_single_click(True)
    return lb


def list_row(child: Gtk.Widget, clickable: bool = False) -> Gtk.ListBoxRow:
    row = Gtk.ListBoxRow()
    row.set_child(child)
    row.set_activatable(clickable)
    if clickable:
        row.add_css_class("hoverable")
    return row


def setting_row(
    title: str, sub: str = "", control: Optional[Gtk.Widget] = None
) -> tuple[Gtk.ListBoxRow, Gtk.Label, Gtk.Label]:
    """A non-clickable list row: title and small grey text on the left, an optional control on the
    right. Returns (row, title_label, sub_label) so callers can change the text later."""
    top = box(H, 12, ["row-box"])
    text = box(V, 2, hexpand=True, valign=CENTER)
    title_label = label(title, ["row-title"], wrap=True)
    sub_label = label(sub, ["row-sub"], wrap=True)
    sub_label.set_visible(bool(sub))
    text.append(title_label)
    text.append(sub_label)
    top.append(text)
    if control is not None:
        top.append(control)
    return list_row(top), title_label, sub_label


def set_chip(chip_label: Gtk.Label, text: str, kind: str = "") -> None:
    """Change a chip's text and colour (kind: ok | warn | bad | accent | '')."""
    chip_label.set_text(text)
    for k in ("ok", "warn", "bad", "accent"):
        chip_label.remove_css_class(k)
    if kind:
        chip_label.add_css_class(kind)


def chip(text: str, kind: str = "") -> Gtk.Label:
    lb = label(text, ["chip"] + ([kind] if kind else []))
    lb.set_valign(CENTER)
    return lb


class Card(Gtk.Box):
    """A glass panel with an optional title row (and an optional widget on its right)."""

    def __init__(self, title: str = "", action: Optional[Gtk.Widget] = None):
        super().__init__(orientation=V)
        self.add_css_class("card")
        self.title_label: Optional[Gtk.Label] = None
        if title or action:
            head = box(H, 8, ["card-head"])
            if title:
                self.title_label = spaced(title)
                head.append(self.title_label)
            else:
                head.append(box(H, hexpand=True))
            if action is not None:
                head.append(action)
            self.append(head)
        self.body = box(V)
        self.append(self.body)

    def add(self, widget: Gtk.Widget) -> Gtk.Widget:
        self.body.append(widget)
        return widget


class EmptyState(Gtk.Box):
    """Big icon + title + text (+ optional button), centred."""

    def __init__(self) -> None:
        super().__init__(orientation=V, spacing=10)
        self.set_halign(CENTER)
        self.set_valign(CENTER)
        self.set_vexpand(True)
        self.icon = icon("music-note", 64, ["empty-icon"])
        self.title = label("", ["empty-title"], xalign=0.5)
        self.text = label("", ["empty-text"], xalign=0.5, wrap=True)
        self.text.set_max_width_chars(46)
        self.text.set_justify(Gtk.Justification.CENTER)
        self.action = button("", css=["accent"])
        self.action.set_halign(CENTER)
        self.action.set_margin_top(8)
        self._handler = 0
        for w in (self.icon, self.title, self.text, self.action):
            self.append(w)

    def show_message(
        self,
        icon_name: str,
        title: str,
        text: str = "",
        action: Optional[str] = None,
        on_action: Optional[Callable[[], None]] = None,
    ) -> None:
        set_icon(self.icon, icon_name)
        self.title.set_text(title)
        self.text.set_text(text)
        self.text.set_visible(bool(text))
        if self._handler:
            self.action.disconnect(self._handler)
            self._handler = 0
        self.action.set_visible(bool(action and on_action))
        if action and on_action:
            self.action.set_label(action)
            self._handler = self.action.connect("clicked", lambda *_: on_action())


class Segmented(Gtk.Box):
    """Pill-shaped radio group."""

    def __init__(self, options: list[tuple[str, str]], value: str, on_change: Callable[[str], None]):
        super().__init__(orientation=H)
        self.add_css_class("seg")
        self.set_valign(CENTER)
        self.value = value
        self._on_change = on_change
        self._buttons: dict[str, Gtk.ToggleButton] = {}
        self._quiet = False
        first: Optional[Gtk.ToggleButton] = None
        for key, text in options:
            b = Gtk.ToggleButton(label=text)
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._toggled, key)
            self._buttons[key] = b
            self.append(b)
        self.set_value(value)

    def set_value(self, key: str) -> None:
        self.value = key
        self._quiet = True
        if key in self._buttons:
            self._buttons[key].set_active(True)
        self._quiet = False

    def _toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if self._quiet or not btn.get_active():
            return
        self.value = key
        self._on_change(key)


class Toaster:
    """Floating pill at the bottom of the window for short messages."""

    def __init__(self, overlay: Gtk.Overlay):
        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.revealer.set_transition_duration(280)
        self.revealer.set_halign(CENTER)
        self.revealer.set_valign(END)
        self.revealer.set_margin_bottom(24)
        self.revealer.set_can_target(False)
        self.label = label("", xalign=0.5, ellipsize=True)
        self.label.set_max_width_chars(60)
        self.pill = box(H, css=["toast"])
        self.pill.append(self.label)
        self.revealer.set_child(self.pill)
        overlay.add_overlay(self.revealer)
        self._timer = 0

    def show(self, text: str, error: bool = False, ms: int = 3400) -> None:
        self.label.set_text(text)
        if error:
            self.pill.add_css_class("error")
        else:
            self.pill.remove_css_class("error")
        self.revealer.set_reveal_child(True)
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(ms if not error else ms + 2000, self._hide)

    def _hide(self) -> bool:
        self.revealer.set_reveal_child(False)
        self._timer = 0
        return GLib.SOURCE_REMOVE


class Clamp(Gtk.Widget):
    """One child that is never wider than `max_width` and sits in the middle when there is more room."""

    __gtype_name__ = "GlassClamp"

    def __init__(self, max_width: int = 100000, on_size: Optional[Callable[[int, int], None]] = None) -> None:
        super().__init__()
        self.max_width = max_width
        self.on_size = on_size              # called (width, height) after every layout pass in which the size changed
        self._size = (0, 0)
        self._child: Optional[Gtk.Widget] = None
        self.set_hexpand(True)
        self.set_vexpand(True)

    def set_child(self, child: Gtk.Widget) -> None:
        if self._child is not None:
            self._child.unparent()
        self._child = child
        child.set_parent(self)

    def set_max_width(self, px: int) -> None:
        if px != self.max_width:
            self.max_width = px
            self.queue_resize()

    def do_measure(self, orientation, for_size):
        if self._child is None:
            return 0, 0, -1, -1
        if orientation == Gtk.Orientation.HORIZONTAL:
            mn, nat, _a, _b = self._child.measure(orientation, for_size)
            return mn, min(nat, max(self.max_width, mn)), -1, -1
        if for_size >= 0:
            for_size = min(for_size, self.max_width)
        mn, nat, _a, _b = self._child.measure(orientation, for_size)
        return mn, nat, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        if self.on_size is not None and (width, height) != self._size:
            self._size = (width, height)
            GLib.idle_add(self._report, width, height)
        if self._child is None:
            return
        mn = self._child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        w = min(width, max(self.max_width, mn))
        x = (width - w) // 2
        transform = Gsk.Transform.new().translate(Graphene.Point().init(float(x), 0.0)) if x else None
        self._child.allocate(w, height, baseline, transform)

    def _report(self, width: int, height: int) -> bool:
        if self.on_size is not None and (width, height) == self._size:
            self.on_size(width, height)         # only for the latest size: a drag makes many in a row
        return GLib.SOURCE_REMOVE

    def do_dispose(self) -> None:
        if self._child is not None:
            self._child.unparent()
            self._child = None
        Gtk.Widget.do_dispose(self)
