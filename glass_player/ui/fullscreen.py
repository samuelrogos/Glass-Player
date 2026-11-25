"""The full-screen view: the cover fills the screen, lyrics sit in a frosted glass panel on the right and a
small glass control bar floats at the bottom centre. Controls and the mouse pointer fade away while a song
plays and you leave the mouse alone.

art mode      the cover is the background, crisp (like the reference screenshot)
ambient mode  the cover is blurred into a colour wash, with the cover itself as a card on the left
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from ..engine import Engine
from .backdrop import CoverArt, Frame, FrostLayer
from .controls import CoverImage, FullscreenBar
from .lyrics_pane import LyricsPane
from .widgets import V, box, label

CARD_SECONDS = 5.0


def panel_geometry(w: int, h: int) -> tuple[float, float, float, float]:
    """The lyrics panel: about 40% of the width, 68% of the height, on the right."""
    pw = max(360.0, min(900.0, w * 0.40))
    ph = h * 0.68
    return w - pw - w * 0.035, (h - ph) / 2.0 - h * 0.01, pw, ph


def bar_geometry(w: int, h: int, bar_h: int) -> tuple[float, float, float, float]:
    bw = max(560.0, min(1040.0, w * 0.52))
    bw = min(bw, w - 40.0)
    return (w - bw) / 2.0, h - bar_h - h * 0.045, bw, float(bar_h)


def ambient_card_size(w: int, h: int) -> float:
    return min(w * 0.36, h * 0.60)


class FullscreenView(Gtk.Overlay):
    def __init__(self, engine: Engine, on_leave) -> None:
        super().__init__()
        self.engine = engine
        self.on_leave = on_leave
        self.add_css_class("fs-root")
        self._idle_id = 0
        self._card_id = 0
        self._last_xy = (0.0, 0.0)
        self._cursor_hidden = False
        self._applied_h = 0

        mode = engine.cfg["fullscreen"]["mode"]
        self.art = CoverArt(ambient=(mode == "ambient"))
        self.set_child(self.art)

        self.vignette = box(V, css=["fs-vignette"])
        self.vignette.set_can_target(False)
        self.add_overlay(self.vignette)

        self.frame = Frame()
        self.add_overlay(self.frame)

        # ---- lyrics panel (frosted glass over the cover) -------------------------------------------
        self.pane = LyricsPane(engine, "fullscreen", on_find_other=self._open_tools)
        panel_body = box(V, css=["fs-panel"])
        panel_body.append(self.pane)
        panel_stack = Gtk.Overlay()
        self.panel_frost = FrostLayer(self.art, radius=30, blur=34)
        panel_stack.set_child(self.panel_frost)
        panel_stack.add_overlay(panel_body)
        self.panel = Gtk.Revealer()
        self.panel.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.panel.set_transition_duration(350)
        self.panel.set_child(panel_stack)
        self.frame.add(self.panel, self._place_panel)

        # ---- cover card (ambient mode) ---------------------------------------------------------------
        self.card_cover = CoverImage(engine, 200, ("cover", "xl"))
        self.card_cover.set_halign(Gtk.Align.FILL)
        self.card_cover.set_valign(Gtk.Align.FILL)
        self.card_revealer = Gtk.Revealer()
        self.card_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.card_revealer.set_transition_duration(350)
        self.card_revealer.set_child(self.card_cover)
        self.frame.add(self.card_revealer, self._place_cover)

        # ---- what's playing (title and artist) ----------------------------------------------------------
        self.title = label("", ["fs-title"], ellipsize=True)
        self.artist = label("", ["fs-artist"], ellipsize=True)
        text = box(V, 4)
        text.append(self.title)
        text.append(self.artist)
        self.track_revealer = Gtk.Revealer()
        self.track_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.track_revealer.set_transition_duration(450)
        self.track_revealer.set_child(text)
        self.frame.add(self.track_revealer, self._place_track)

        # ---- control bar ---------------------------------------------------------------------------------------
        self.bar = FullscreenBar(engine, on_leave)
        bar_stack = Gtk.Overlay()
        self.bar_frost = FrostLayer(self.art, radius=999, blur=30)
        bar_stack.set_child(self.bar_frost)
        bar_stack.add_overlay(self.bar)
        self.bar_revealer = Gtk.Revealer()
        self.bar_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.bar_revealer.set_transition_duration(300)
        self.bar_revealer.set_reveal_child(True)
        self.bar_revealer.set_child(bar_stack)
        self.frame.add(self.bar_revealer, self._place_bar)

        # ---- pointer / keys keep the controls awake -----------------------------------------------------
        motion = Gtk.EventControllerMotion.new()
        motion.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)
        click = Gtk.GestureClick.new()
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", lambda *_: self.poke())
        self.add_controller(click)

        engine.connect("art", lambda *_: self._on_art())
        engine.connect("track", lambda *_: self._on_track())
        engine.connect("lyrics", lambda *_: self._layout_state())
        engine.connect("state", lambda *_: self._on_state())
        engine.connect("settings", lambda *_: self._on_settings())
        self._on_art()
        self._on_track(show_card=False)
        self._layout_state()

    # ===================================================================================== geometry
    @property
    def ambient(self) -> bool:
        return self.engine.cfg["fullscreen"]["mode"] == "ambient"

    def _place_panel(self, w: int, h: int):
        if abs(h - self._applied_h) > 8:
            self._applied_h = h
            GLib.idle_add(self._apply_scale, h)
        return panel_geometry(w, h)

    def _place_cover(self, w: int, h: int):
        size = ambient_card_size(w, h)
        return w * 0.075, (h - size) / 2.0 - h * 0.02, size, size

    def _place_track(self, w: int, h: int):
        nat = self.track_revealer.measure(V, int(w * 0.46))[1]
        if self.ambient:
            size = ambient_card_size(w, h)
            return w * 0.075, (h - size) / 2.0 - h * 0.02 + size + h * 0.03, size + w * 0.06, nat
        return w * 0.045, h * 0.86 - nat, w * 0.46, nat

    def _place_bar(self, w: int, h: int):
        nat = self.bar_revealer.measure(V, int(min(1040.0, w * 0.52)))[1]
        return bar_geometry(w, h, max(48, nat))

    def _apply_scale(self, h: int) -> bool:
        factor = max(0.75, min(2.4, h / 1080.0))
        self.pane.set_base_scale(factor)
        for lb in (self.title, self.artist):
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_scale_new(factor))
            lb.set_attributes(attrs)
        return GLib.SOURCE_REMOVE

    # ========================================================================================== state
    def _on_art(self) -> None:
        self.art.set_texture(self.engine.art_texture)

    def _on_settings(self) -> None:
        self.art.set_ambient(self.ambient)
        self._layout_state()
        self.frame.queue_allocate()
        self.poke()

    def _on_state(self) -> None:
        t = self.engine.track
        self.title.set_text(t.title or "")
        self.artist.set_text(t.artist or "")
        if not self.engine.state.playing:
            self._show_controls()

    def _on_track(self, show_card: bool = True) -> None:
        self._on_state()
        self._layout_state()
        if show_card:
            self._flash_card()

    def _lyrics_visible(self) -> bool:
        eng = self.engine
        if not eng.cfg["fullscreen"]["lyrics_panel"]:
            return False
        if eng.lyrics_status == "loading":
            return True
        if eng.lyrics_status == "ready" and eng.lyrics is not None:
            return eng.lyrics.kind in ("synced", "plain")
        return False

    def _layout_state(self) -> None:
        panel = self._lyrics_visible()
        self.panel.set_reveal_child(panel)
        self.card_revealer.set_reveal_child(self.ambient)
        # the big title stays on while there is no lyrics panel to look at; otherwise it only flashes
        if not panel or self.ambient:
            self.track_revealer.set_reveal_child(not self.engine.track.empty)
            if self._card_id:
                GLib.source_remove(self._card_id)
                self._card_id = 0
        elif not self._card_id:
            self.track_revealer.set_reveal_child(False)
        self.frame.queue_allocate()

    def _flash_card(self) -> None:
        if self._lyrics_visible() and not self.ambient:
            self.track_revealer.set_reveal_child(not self.engine.track.empty)
            if self._card_id:
                GLib.source_remove(self._card_id)
            self._card_id = GLib.timeout_add(int(CARD_SECONDS * 1000), self._end_card)

    def _end_card(self) -> bool:
        self._card_id = 0
        if self._lyrics_visible() and not self.ambient:
            self.track_revealer.set_reveal_child(False)
        return GLib.SOURCE_REMOVE

    def _open_tools(self) -> None:
        self.poke()
        self.bar.tools.popup()

    # ===================================================================== controls that fade away
    def hide_after(self) -> float:
        return float(self.engine.cfg["fullscreen"]["hide_controls"])

    def _on_motion(self, _ctl, x: float, y: float) -> None:
        if abs(x - self._last_xy[0]) + abs(y - self._last_xy[1]) < 3:
            return
        self._last_xy = (x, y)
        self.poke()

    def _show_controls(self) -> None:
        self.bar_revealer.set_reveal_child(True)
        if self._cursor_hidden:
            self.set_cursor(None)
            self._cursor_hidden = False

    def poke(self) -> None:
        """Something happened: show the controls and start the countdown to hide them again."""
        self._show_controls()
        if self._idle_id:
            GLib.source_remove(self._idle_id)
            self._idle_id = 0
        secs = self.hide_after()
        if secs > 0:
            self._idle_id = GLib.timeout_add(int(secs * 1000), self._go_quiet)

    def _go_quiet(self) -> bool:
        self._idle_id = 0
        if not self.engine.state.playing or self.bar.busy():
            return GLib.SOURCE_REMOVE
        self.bar_revealer.set_reveal_child(False)
        self.set_cursor(Gdk.Cursor.new_from_name("none"))
        self._cursor_hidden = True
        return GLib.SOURCE_REMOVE

    def entered(self) -> None:
        """Called when the window goes full screen."""
        self._on_track(show_card=True)
        self.poke()

    def left(self) -> None:
        if self._idle_id:
            GLib.source_remove(self._idle_id)
            self._idle_id = 0
        self._show_controls()
