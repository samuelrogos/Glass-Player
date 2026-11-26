"""Everything about showing lyrics: the pane (lines or a message), and the tools popover.

LyricsPane   a Gtk.Stack that shows the LyricsView when there are lyrics and a friendly note otherwise
             (loading, none found, instrumental, offline, turned off, ad break, nothing playing).
LyricsTools  timing nudge, "wrong lyrics?" search, look again.
"""

from __future__ import annotations

from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .. import colors, lrc
from ..engine import Engine
from .lyrics_view import LyricsView
from .widgets import CENTER, H, V, box, button, chip, clear, icon, label, set_icon, smooth_scroll, spinner

SIZE_FACTOR = {"small": 0.86, "medium": 1.0, "large": 1.28}
NUDGE_MS = 250
LOADING_DELAY_MS = 450      # the last song's lyrics stay (dimmed) this long before "Finding lyrics…" replaces them


def credits_markup(credits: tuple, extra: str = "") -> str:
    """The small line under the lyrics: where they came from, with links where there are some.

    Only plain https links are made clickable; every piece of text is escaped.
    """
    parts = []
    for item in credits:
        try:
            name, url = item
        except (TypeError, ValueError):
            continue
        name = GLib.markup_escape_text(str(name))
        url = str(url or "")
        if url.startswith("https://"):
            parts.append(f'<a href="{GLib.markup_escape_text(url)}">{name}</a>')
        elif name:
            parts.append(name)
    if extra:
        parts.append(GLib.markup_escape_text(extra))
    return "  ·  ".join(parts)


class LyricsPane(Gtk.Stack):
    """variant: "window" (inside a glass card) or "fullscreen" (inside the big frosted panel)."""

    def __init__(self, engine: Engine, variant: str = "window", on_find_other=None) -> None:
        super().__init__()
        self.engine = engine
        self.variant = variant
        self.base_scale = 1.0
        self.on_find_other = on_find_other
        self.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.set_transition_duration(220)
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.view = LyricsView(engine.lyric_position, self._seek)
        self.lines_box = box(V, 0, hexpand=True, vexpand=True)
        self.lines_box.append(self.view)
        self.credit = Gtk.Label()
        self.credit.add_css_class("lyr-credit")
        self.credit.set_use_markup(True)
        self.credit.set_xalign(0.0)
        self.credit.set_ellipsize(3)           # Pango.EllipsizeMode.END
        self.credit.set_visible(False)
        self.lines_box.append(self.credit)
        self.add_named(self.lines_box, "lines")

        self.note = box(V, 10, halign=CENTER, valign=CENTER)
        self.note.set_margin_start(28)
        self.note.set_margin_end(28)
        self.note_icon = icon("music-notes", 44, ["empty-icon"])
        self.note_spin = spinner(34)
        self.note_title = label("", ["lyr-note-title"], xalign=0.5, wrap=True)
        self.note_text = label("", ["lyr-note"], xalign=0.5, wrap=True)
        self.note_title.set_justify(Gtk.Justification.CENTER)
        self.note_text.set_justify(Gtk.Justification.CENTER)
        self.note_text.set_max_width_chars(34)
        self.note_actions = box(H, 8, halign=CENTER)
        self.note_actions.set_margin_top(6)
        for w in (self.note_icon, self.note_spin, self.note_title, self.note_text, self.note_actions):
            self.note.append(w)
        self.add_named(self.note, "note")

        self._shown: Optional[object] = None
        self._loading_timer = 0
        engine.connect("lyrics", lambda *_: self.refresh())
        engine.connect("settings", lambda *_: self._apply_settings())
        engine.connect("art", lambda *_: self._apply_glow())
        self._apply_glow()
        self.refresh()

    # ------------------------------------------------------------------------------- helpers
    def _seek(self, when: float) -> None:
        self.engine.seek(when + self.engine.offset_ms() / 1000.0)

    def set_base_scale(self, factor: float) -> None:
        """Fullscreen scales the type with the screen height."""
        self.base_scale = factor
        self._apply_scale()

    def _apply_scale(self) -> None:
        size = SIZE_FACTOR.get(self.engine.cfg["lyrics"].get("size", "medium"), 1.0)
        self.view.set_font_scale(self.base_scale * size)

    def _apply_glow(self) -> None:
        self.view.set_glow(colors.glow_for(self.engine.accent))

    def _apply_settings(self) -> None:
        self._apply_scale()
        self.view.set_word_mode(bool(self.engine.cfg["lyrics"].get("words", True)))
        self.view.set_grow(bool(self.engine.cfg["lyrics"].get("grow", False)))
        self._shown_credit()

    def _cancel_loading_timer(self) -> None:
        if self._loading_timer:
            GLib.source_remove(self._loading_timer)
            self._loading_timer = 0

    def _show_note(self, icon_name: Optional[str], title: str, text: str = "", busy: bool = False,
                   actions: tuple = ()) -> None:
        self._cancel_loading_timer()
        self.view.set_stale(False)
        self.note_icon.set_visible(bool(icon_name) and not busy)
        if icon_name:
            set_icon(self.note_icon, icon_name)
        self.note_spin.set_visible(busy)
        if busy:
            self.note_spin.start()
        else:
            self.note_spin.stop()
        self.note_title.set_text(title)
        self.note_title.set_visible(bool(title))
        self.note_text.set_text(text)
        self.note_text.set_visible(bool(text))
        clear(self.note_actions)
        for text_, handler, css in actions:
            self.note_actions.append(button(text_, css=css, on_click=lambda *_a, h=handler: h()))
        self.note_actions.set_visible(bool(actions))
        self.set_visible_child_name("note")
        self._shown = None

    # ----------------------------------------------------------------------------------- state
    def refresh(self) -> None:
        eng = self.engine
        status = eng.lyrics_status
        if status == "ready" and eng.lyrics is not None:
            lyr = eng.lyrics
            if lyr.kind == "instrumental":
                self._show_note("music-notes", "Instrumental", "No words in this one. Enjoy the music.")
                return
            self._cancel_loading_timer()
            if self._shown is not lyr:
                self._apply_settings()
                if lyr.kind == "synced":
                    # Word timing is only ever somebody's real timing; lines nobody timed just scroll.
                    self.view.set_synced(lrc.finalize(lyr.synced or [], lyr.duration, estimate=False))
                else:
                    self.view.set_plain(lyr.plain or "")
                self._shown = lyr
            self.view.set_stale(False)
            self._shown_credit()
            self.set_visible_child_name("lines")
            return
        find = (("Find other lyrics", self._find_other, ["ghost"]),) if self.on_find_other else ()
        if status == "loading":
            if self._shown is not None and self.get_visible_child_name() == "lines":
                # A new song: keep the last lyrics on screen, frozen and dim, and only say "Finding lyrics…" if it
                # takes a while. Most songs come from the cache at once, and then nothing flashes or fades.
                self.view.set_stale(True)
                if not self._loading_timer:
                    self._loading_timer = GLib.timeout_add(LOADING_DELAY_MS, self._loading_too_long)
            else:
                self._show_note(None, "", "Finding lyrics…", busy=True)
        elif status == "none":
            self._show_note("music-notes", "No lyrics found", "LRCLIB doesn't have this song yet.", actions=find)
        elif status == "error":
            self._show_note("wifi-slash", "Couldn't get lyrics", eng.lyrics_message,
                            actions=(("Try again", eng.reload_lyrics, ["accent"]),))
        elif status == "off":
            self._show_note("microphone-stage", "Lyrics are off", "",
                            actions=(("Turn on", lambda: eng.set_option("lyrics", "enabled", True), ["accent"]),))
        elif status == "ad":
            self._show_note("headphones", "Ad break", "Lyrics are back with the music.")
        else:
            self._show_note("music-note", "Nothing playing", "Play a song in Spotify and the words show up here.")

    def _loading_too_long(self) -> bool:
        self._loading_timer = 0
        if self.engine.lyrics_status == "loading":
            self._show_note(None, "", "Finding lyrics…", busy=True)
        return GLib.SOURCE_REMOVE

    def _find_other(self) -> None:
        if self.on_find_other:
            self.on_find_other()

    def _shown_credit(self) -> None:
        """Where the lyrics are from, and whether somebody timed the words."""
        lyr = self.engine.lyrics
        if self.engine.lyrics_status != "ready" or lyr is None or lyr.kind not in ("synced", "plain"):
            self.credit.set_visible(False)
            return
        extra = ""
        if lyr.kind == "synced" and self.engine.cfg["lyrics"].get("words", True):
            extra = "word-synced" if lyr.word_synced else ""
        text = credits_markup(lyr.credits, extra)
        self.credit.set_markup(text)
        self.credit.set_visible(bool(text))


class LyricsTools(Gtk.Popover):
    """Timing offset, search for other lyrics, look again."""

    def __init__(self, engine: Engine) -> None:
        super().__init__()
        self.engine = engine
        self._gen = 0
        body = box(V, 10)
        body.set_size_request(340, -1)
        body.set_margin_top(8)
        body.set_margin_bottom(8)
        body.set_margin_start(8)
        body.set_margin_end(8)

        body.append(label("TIMING", ["card-title"]))
        timing = box(H, 8)
        timing.append(button(icon_name="caret-left", css=["ghost"], tooltip="Lyrics earlier",
                             on_click=lambda *_: engine.nudge_offset(-NUDGE_MS)))
        self.offset_label = label("0.0 s", ["row-title"], xalign=0.5, hexpand=True)
        timing.append(self.offset_label)
        timing.append(button(icon_name="caret-right", css=["ghost"], tooltip="Lyrics later",
                             on_click=lambda *_: engine.nudge_offset(NUDGE_MS)))
        timing.append(button("Reset", css=["ghost"], on_click=lambda *_: engine.reset_offset()))
        body.append(timing)
        body.append(label("If the highlighted line is ahead of the singer, press the right arrow.",
                          ["row-sub"], wrap=True))
        self.gap_note = label("", ["row-sub"], wrap=True)
        self.gap_btn = button("", css=["ghost"], on_click=lambda *_: self._apply_suggestion())
        self.gap_btn.set_halign(Gtk.Align.START)
        body.append(self.gap_note)
        body.append(self.gap_btn)

        body.append(label("WRONG LYRICS?", ["card-title"]))
        row = box(H, 8)
        self.entry = Gtk.Entry()
        self.entry.set_hexpand(True)
        self.entry.set_placeholder_text("Song title and artist")
        self.entry.connect("activate", lambda *_: self.search())
        row.append(self.entry)
        row.append(button(icon_name="magnifying-glass", css=["accent"], tooltip="Search", on_click=lambda *_: self.search()))
        body.append(row)
        self.status = label("", ["row-sub"], wrap=True)
        self.status.set_visible(False)
        body.append(self.status)
        self.results = box(V, 2)
        scroller = smooth_scroll(Gtk.ScrolledWindow(), step=75.0)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(0)
        scroller.set_max_content_height(240)
        scroller.set_propagate_natural_height(True)
        scroller.set_child(self.results)
        body.append(scroller)

        footer = box(H, 6)
        again = button("Look again", icon_name="arrows-clockwise", css=["ghost"],
                       on_click=lambda *_: (engine.reload_lyrics(), self.popdown()))
        resync = button("Re-sync", icon_name="arrows-clockwise", css=["ghost"],
                        tooltip="Re-seek to the current spot to fix Spotify buffer drift (R in full screen)",
                        on_click=lambda *_: (engine.resync(), self.popdown()))
        footer.append(again)
        footer.append(resync)
        body.append(footer)
        self.set_child(body)
        self.connect("show", lambda *_: self._opened())
        engine.connect("lyrics", lambda *_: self._update_offset())
        self._update_offset()

    def _update_offset(self) -> None:
        ms = self.engine.offset_ms()
        self.offset_label.set_text(f"{ms / 1000:+.2f} s" if ms else "0.00 s")
        gap = self.engine.lyrics_length_gap()
        suggest = self.engine.suggested_offset_ms()
        show = bool(gap) and ms != suggest
        self.gap_note.set_visible(bool(gap))
        self.gap_btn.set_visible(show)
        if gap:
            how = "longer" if gap > 0 else "shorter"
            self.gap_note.set_text(f"These lyrics were timed for a copy of the song that is {abs(gap):.1f} s {how} than yours. "
                                   "That is the usual reason the timing is off.")
            self.gap_btn.set_label(f"Try {suggest / 1000:+.1f} s")

    def _apply_suggestion(self) -> None:
        self.engine.nudge_offset(self.engine.suggested_offset_ms() - self.engine.offset_ms())

    def _opened(self) -> None:
        t = self.engine.track
        self.entry.set_text(f"{t.title} {t.artist}".strip())
        clear(self.results)
        self.status.set_visible(False)
        self._update_offset()

    def search(self) -> None:
        query = self.entry.get_text().strip()
        if not query:
            return
        self._gen += 1
        gen = self._gen
        clear(self.results)
        self.status.set_text("Searching…")
        self.status.set_visible(True)

        def done(records: list) -> None:
            if gen != self._gen:
                return
            clear(self.results)
            if not records:
                self.status.set_text("Nothing found. Try fewer words.")
                return
            self.status.set_visible(False)
            for rec in records[:8]:
                self.results.append(self._result_row(rec))

        def fail(exc: BaseException) -> None:
            if gen == self._gen:
                self.status.set_text(str(exc) or "Couldn't reach LRCLIB.")

        self.engine.lyrics_matches(query, done, fail)

    def _result_row(self, rec: dict) -> Gtk.Widget:
        btn = Gtk.Button()
        btn.add_css_class("btn")
        btn.add_css_class("ghost")
        inner = box(H, 8)
        text = box(V, 0, hexpand=True)
        name = str(rec.get("trackName") or rec.get("name") or "?")
        text.append(label(name, ["row-title"], ellipsize=True))
        sub = " · ".join(x for x in (str(rec.get("artistName") or ""), str(rec.get("albumName") or "")) if x)
        text.append(label(sub, ["row-sub"], ellipsize=True))
        inner.append(text)
        dur = rec.get("duration")
        if isinstance(dur, (int, float)) and dur > 0:
            inner.append(label(lrc.fmt_time(float(dur)), ["row-sub"]))
        synced = bool(rec.get("syncedLyrics"))
        inner.append(chip("synced" if synced else "text", "ok" if synced else ""))
        btn.set_child(inner)
        btn.connect("clicked", lambda *_: (self.engine.choose_lyrics(rec), self.popdown()))
        return btn


def tools_button(engine: Engine, css: tuple = ("tbtn",), size: int = 18) -> Gtk.MenuButton:
    """The microphone button that opens LyricsTools."""
    mb = Gtk.MenuButton()
    for c in css:
        mb.add_css_class(c)
    mb.set_child(icon("microphone-stage", size))
    mb.set_tooltip_text("Lyrics: timing and other versions")
    mb.set_popover(LyricsTools(engine))
    mb.set_valign(CENTER)
    mb.set_direction(Gtk.ArrowType.UP)
    return mb
