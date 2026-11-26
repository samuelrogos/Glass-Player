"""The application: one glass window that switches between the normal layout and the full-screen player."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import APP_ID, APP_NAME, organize, paths
from ..engine import Engine
from ..library import LIKED, SEARCH
from . import style, thumbs
from .browse_pages import AlbumPage, ArtistPage, SearchPage
from .controls import PlayerBar
from .fullscreen import FullscreenView
from .now_playing import NowPlayingPage
from .queue_page import QueuePage
from .settings_page import SettingsPage
from .tracks_page import TracksPage
from .widgets import CENTER, H, V, Toaster, box, button, icon, label, margins, smooth_scroll

MIN_GTK = (4, 10)
PAGES = ("now", "liked", "settings", "queue")      # Ctrl+1 … Ctrl+4

_static_provider: Optional[Gtk.CssProvider] = None
_dynamic_provider: Optional[Gtk.CssProvider] = None


def bar_visible(setting: str, page: str) -> bool:
    """Should the bottom bar be on screen? setting: auto | always | never; page: the open page's key."""
    if setting == "never":
        return False
    if setting == "always":
        return True
    return page != "now"


def _load(provider: Gtk.CssProvider, css: str) -> None:
    try:
        provider.load_from_string(css)                    # GTK 4.12+
    except AttributeError:
        provider.load_from_data(css.encode("utf-8"), -1)


def install_style() -> None:
    """The stylesheet, the bundled icons and a second provider that follows the cover colours."""
    global _static_provider, _dynamic_provider
    if _static_provider is not None:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    _static_provider = Gtk.CssProvider()
    _load(_static_provider, style.css_text())
    Gtk.StyleContext.add_provider_for_display(display, _static_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _dynamic_provider = Gtk.CssProvider()
    _load(_dynamic_provider, style.dynamic_css((30, 30, 46), (203, 166, 247)))
    Gtk.StyleContext.add_provider_for_display(display, _dynamic_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    Gtk.IconTheme.get_for_display(display).add_search_path(str(paths.data_dir() / "icons"))
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)


def follow_cover(engine: Engine) -> None:
    def update(*_args) -> None:
        if _dynamic_provider is not None:
            _load(_dynamic_provider, style.dynamic_css(engine.tint, engine.accent))

    engine.connect("art", update)
    update()


# ======================================================================================== sidebar rows
class NavRow(Gtk.ListBoxRow):
    def __init__(self, key: str, title: str, tile: Optional[str] = None, icon_name: str = "music-note") -> None:
        super().__init__()
        self.key = key
        inner = box(H, 12)
        t = box(H, css=["tile", f"tile-{tile}"], valign=CENTER)
        glyph = icon(icon_name, 17)
        glyph.set_hexpand(True)
        glyph.set_vexpand(True)
        glyph.set_halign(CENTER)
        glyph.set_valign(CENTER)
        t.append(glyph)
        inner.append(t)
        inner.append(label(title, ["nav-label"], hexpand=True, ellipsize=True))
        self.set_child(inner)


class HeaderRow(Gtk.ListBoxRow):
    """A small caption (or a thin rule) between groups of playlists. Not selectable."""

    key = ""

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.set_selectable(False)
        self.set_activatable(False)
        self.set_can_focus(False)
        if text:
            self.set_child(label(text, ["section-label"]))
        else:
            rule = box(H, css=["nav-rule"])
            self.set_child(rule)


class FolderRow(Gtk.ListBoxRow):
    """A folder of playlists (Glass Player's own: Spotify has none). Click to open or close it."""

    def __init__(self, folder: dict, count: int) -> None:
        super().__init__()
        self.key = f"folder:{folder['id']}"
        self.folder_id = folder["id"]
        self.set_selectable(False)
        inner = box(H, 10)
        self.caret = icon("caret-right" if not folder["open"] else "caret-down", 12, ["dim"])
        inner.append(self.caret)
        inner.append(icon("folder-simple", 18, ["folder-icon"]))
        inner.append(label(folder["name"], ["nav-label"], hexpand=True, ellipsize=True))
        inner.append(label(str(count), ["nav-sub"]))
        self.set_child(inner)
        self.set_tooltip_text(folder["name"])


class PlaylistRow(Gtk.ListBoxRow):
    def __init__(self, playlist, pinned: bool = False, indent: bool = False, on_pin=None) -> None:
        super().__init__()
        self.key = f"pl:{playlist.id}"
        self.playlist_id = playlist.id
        self.pinned = pinned
        inner = box(H, 12)
        if indent:
            inner.set_margin_start(16)
        self.thumb = thumbs.Thumb(34, ("pl-thumb",))
        inner.append(self.thumb)
        inner.append(label(playlist.name, ["nav-label"], hexpand=True, ellipsize=True))
        self.pin_btn = Gtk.Button()
        self.pin_btn.add_css_class("pin-btn")
        self.pin_btn.set_child(icon("push-pin", 14))
        self.pin_btn.set_valign(CENTER)
        self.pin_btn.set_focusable(False)
        self.pin_btn.set_tooltip_text("Unpin" if pinned else "Pin to the top")
        if pinned:
            self.pin_btn.add_css_class("on")
        else:
            self.pin_btn.set_opacity(0.0)           # shows on hover: opacity, so the row never changes size
        if on_pin is not None:
            self.pin_btn.connect("clicked", lambda *_: on_pin(playlist.id))
        inner.append(self.pin_btn)
        if not pinned:
            motion = Gtk.EventControllerMotion.new()
            motion.connect("enter", lambda *_: self.pin_btn.set_opacity(1.0))
            motion.connect("leave", lambda *_: self.pin_btn.set_opacity(0.0))
            self.add_controller(motion)
        self.set_child(inner)
        self.set_tooltip_text(playlist.name)
        if playlist.image_url:
            thumbs.request(playlist.image_url, self.thumb.set_texture)


# ============================================================================================== window
class PlayerWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, engine: Engine, start_page: str = "now") -> None:
        super().__init__(application=app, title=APP_NAME)
        self.engine = engine
        self.add_css_class("glass-window")
        self.set_decorated(False)
        self.set_default_size(1120, 720)
        self.set_size_request(860, 620)
        self.full_view: Optional[FullscreenView] = None
        self._full_on = False
        self._current = ""
        self._quiet = False
        self._pl_signature: tuple = ()
        self._before_search = "now"            # where Esc / an emptied search box goes back to
        self._history: list[tuple[str, str, str]] = []   # navigation stack for Back from album/artist views

        overlay = Gtk.Overlay()
        self.toaster = Toaster(overlay)
        self.modes = Gtk.Stack()
        self.modes.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.modes.set_transition_duration(300)
        overlay.set_child(self.modes)
        self.set_child(overlay)

        shell = box(H, 0, ["shell"])
        self.modes.add_named(shell, "window")
        shell.append(self._build_sidebar())
        shell.append(self._build_main())

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self.connect("notify::fullscreened", self._on_fullscreened)

        self._install_actions()
        engine.connect("settings", lambda *_: self._update_bar())
        engine.connect("toast", lambda _e, text, error: self.toaster.show(text, error))
        engine.library.connect("playlists", lambda *_: self._sync_playlists())
        engine.connect("account", lambda *_: self._sync_playlists())
        self._sync_playlists()
        self.show_page(start_page if start_page in PAGES else "now")

    # ------------------------------------------------------------------------------------ building
    def _build_sidebar(self) -> Gtk.Widget:
        side = box(V, 0, ["sidebar"])
        side.set_size_request(236, -1)
        side.set_hexpand(False)
        margins(side, top=12, bottom=12, start=12)

        head = box(H, 10)
        margins(head, top=8, end=8, bottom=12, start=8)
        mark = box(H, css=["app-mark"], valign=CENTER)
        glyph = icon("music-notes", 18)
        glyph.set_hexpand(True)
        glyph.set_vexpand(True)
        glyph.set_halign(CENTER)
        glyph.set_valign(CENTER)
        mark.append(glyph)
        titles = box(V, 0, valign=CENTER)
        titles.append(label(APP_NAME, ["sidebar-title"]))
        titles.append(label("Spotify, in glass", ["sidebar-sub"]))
        head.append(mark)
        head.append(titles)
        handle = Gtk.WindowHandle()
        handle.set_child(head)
        side.append(handle)

        self.pinned = self._nav_list()
        self.pinned.append(NavRow("now", "Now Playing", "now", "music-notes"))
        self.pinned.append(NavRow("liked", "Liked Songs", "liked", "heart"))
        self.pinned.append(NavRow("queue", "Queue", "queue", "queue"))
        side.append(self.pinned)

        lib_head = box(H, 0)
        lib_head.append(label("PLAYLISTS", ["section-label"], hexpand=True))
        self.folder_btn = button(icon_name="plus", css=["ghost", "mini"], tooltip="New folder")
        self.folder_btn.set_margin_top(10)
        self.folder_btn.connect("clicked", lambda b: self._ask_name(b, "New folder", "", lambda n: self._new_folder(n, "")))
        lib_head.append(self.folder_btn)
        side.append(lib_head)
        self.playlists = self._nav_list()
        scroller = smooth_scroll(Gtk.ScrolledWindow(), step=85.0)
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        pl_box = box(V, 0)
        pl_box.append(self.playlists)
        self.pl_hint = box(V, 8)
        margins(self.pl_hint, top=6, end=10, bottom=6, start=10)
        self.pl_hint_text = label("", ["dim", "small"], wrap=True)
        self.pl_hint_btn = button("", css=["ghost"])
        self.pl_hint_btn.set_halign(Gtk.Align.START)
        self.pl_hint.append(self.pl_hint_text)
        self.pl_hint.append(self.pl_hint_btn)
        self._hint_handler = 0
        pl_box.append(self.pl_hint)
        scroller.set_child(pl_box)
        side.append(scroller)

        self.footer = self._nav_list()
        self.footer.append(NavRow("settings", "Settings", "settings", "gear-six"))
        side.append(self.footer)
        return side

    def _nav_list(self) -> Gtk.ListBox:
        lb = Gtk.ListBox()
        lb.add_css_class("nav")
        lb.set_selection_mode(Gtk.SelectionMode.SINGLE)
        lb.connect("row-activated", lambda _lb, row: self._row_chosen(lb, row))
        lb.connect("row-selected", lambda _lb, row: self._row_chosen(lb, row) if row is not None else None)
        return lb

    def _build_main(self) -> Gtk.Widget:
        main = box(V, 0, hexpand=True, vexpand=True)

        top = box(H, 0)
        margins(top, top=10, end=14, bottom=4, start=14)
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.add_css_class("top-search")
        self.search_entry.set_placeholder_text("Search songs, artists, albums")
        self.search_entry.set_size_request(340, -1)
        self.search_entry.set_valign(CENTER)
        self.search_entry.set_tooltip_text("Search all of Spotify (Ctrl+K)")
        if hasattr(self.search_entry, "set_search_delay"):
            self.search_entry.set_search_delay(400)       # GTK 4.8+: wait until typing pauses
        self.search_entry.connect("search-changed", lambda e: self._on_search(e.get_text(), False))
        self.search_entry.connect("activate", lambda e: self._on_search(e.get_text(), True))
        self.search_entry.connect("stop-search", self._on_stop_search)
        top.append(self.search_entry)
        top.append(box(H, hexpand=True))
        top.append(button(icon_name="x", css=["ghost", "close"], tooltip="Close (Esc)", on_click=lambda *_: self.close()))
        handle = Gtk.WindowHandle()
        handle.set_child(top)
        main.append(handle)

        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(220)
        self.bar = PlayerBar(self.engine, self.enter_fullscreen, lambda: self.show_page("now"),
                             on_album=self.open_album, on_artist=self.open_artist)
        self.now = NowPlayingPage(self.engine, self.enter_fullscreen, on_album=self.open_album, on_artist=self.open_artist)
        self.tracks = TracksPage(self.engine, lambda: self.show_page("settings"), on_album=self.open_album, on_artist=self.open_artist)
        self.settings = SettingsPage(self.engine)
        self.queue = QueuePage(self.engine, lambda: self.show_page("settings"))
        self.search_page = SearchPage(self.engine, lambda: self.show_page("settings"), self.open_album, self.open_artist)
        self.album_page = AlbumPage(self.engine, self.go_back, self.open_artist, self.open_album)
        self.artist_page = ArtistPage(self.engine, self.go_back, self.open_album, self.open_artist)
        self.stack.add_named(self.now, "now")
        self.stack.add_named(self.tracks, "tracks")
        self.stack.add_named(self.queue, "queue")
        self.stack.add_named(self.settings, "settings")
        self.stack.add_named(self.search_page, "search")
        self.stack.add_named(self.album_page, "album")
        self.stack.add_named(self.artist_page, "artist")
        main.append(self.stack)

        bar_wrap = box(V, 0, valign=Gtk.Align.END)
        margins(bar_wrap, top=6, end=14, bottom=14, start=14)
        bar_wrap.append(self.bar)
        self.bar_revealer = Gtk.Revealer()
        self.bar_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.bar_revealer.set_transition_duration(280)
        self.bar_revealer.set_vexpand(False)
        self.bar_revealer.set_child(bar_wrap)
        main.append(self.bar_revealer)
        return main

    def _update_bar(self) -> None:
        """The bottom bar: on every page except Now Playing, which carries the same controls itself."""
        show = bar_visible(self.engine.cfg["ui"]["bottom_bar"], self._current)
        self.bar_revealer.set_reveal_child(show)
        self.now.set_controls_visible(not show)

    # ---------------------------------------------------------------------------------- navigation
    def _lists(self) -> tuple[Gtk.ListBox, ...]:
        return self.pinned, self.playlists, self.footer

    def _row_chosen(self, source: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self._quiet or row is None:
            return
        if isinstance(row, FolderRow):                 # a folder opens and closes, it isn't a page
            folder = organize.folder(self.engine.cfg["ui"], row.folder_id)
            if folder is not None:
                organize.set_open(self.engine.cfg["ui"], row.folder_id, not folder["open"])
                self.engine.save_config_soon()
                self._sync_playlists()
            return
        if not row.key:
            return
        self._quiet = True
        for lb in self._lists():
            if lb is not source:
                lb.unselect_all()
        source.select_row(row)
        self._quiet = False
        self._open(row.key)

    def show_page(self, key: str) -> None:
        """key: now | liked | queue | settings | search | pl:<playlist id>"""
        if key == "search":
            self._open("search")
            return
        for lb in self._lists():
            row = self._find_row(lb, key)
            if row is not None:
                self._row_chosen(lb, row)
                return
        if key.startswith("pl:"):                 # playlist not in the sidebar (yet): open it anyway
            self._open(key)

    @staticmethod
    def _find_row(lb: Gtk.ListBox, key: str) -> Optional[Gtk.ListBoxRow]:
        child = lb.get_first_child()
        while child is not None:
            if getattr(child, "key", None) == key:
                return child
            child = child.get_next_sibling()
        return None

    def _open(self, key: str) -> None:
        if key == "search" and self._current != "search":
            self._before_search = self._current or "now"
        self._current = key
        self._update_bar()
        if key == "now":
            self.stack.set_visible_child_name("now")
        elif key == "settings":
            self.stack.set_visible_child_name("settings")
        elif key == "queue":
            self.stack.set_visible_child_name("queue")
        elif key == "liked":
            self.tracks.show_list(LIKED)
            self.stack.set_visible_child_name("tracks")
        elif key == "search":
            self._unselect_sidebar()
            self.search_page.sync()
            self.stack.set_visible_child_name("search")
        elif key.startswith("pl:"):
            self.tracks.show_list(key[3:])
            self.stack.set_visible_child_name("tracks")

    def _unselect_sidebar(self) -> None:
        self._quiet = True
        for lb in self._lists():
            lb.unselect_all()
        self._quiet = False

    def _push_history(self) -> None:
        if self._current:
            if self._current == "album":
                entry = ("album", self.album_page._album_id, self.album_page.title.get_text())
            elif self._current == "artist":
                entry = ("artist", self.artist_page._artist_id, self.artist_page.title.get_text())
            else:
                entry = ("page", self._current, "")
            if not self._history or self._history[-1] != entry:
                self._history.append(entry)
                if len(self._history) > 30:
                    self._history.pop(0)

    def open_album(self, album_id: str, title: str = "", push: bool = True) -> None:
        if not album_id:
            return
        if push:
            self._push_history()
        self._current = "album"
        self._unselect_sidebar()
        self._update_bar()
        self.album_page.show_album(album_id, title)
        self.stack.set_visible_child_name("album")

    def open_artist(self, artist_id: str, name: str = "", push: bool = True) -> None:
        if not artist_id:
            return
        if push:
            self._push_history()
        self._current = "artist"
        self._unselect_sidebar()
        self._update_bar()
        self.artist_page.show_artist(artist_id, name)
        self.stack.set_visible_child_name("artist")

    def go_back(self) -> None:
        if not self._history:
            self.show_page("now")
            return
        kind, target, title = self._history.pop()
        if kind == "album":
            self.open_album(target, title, push=False)
        elif kind == "artist":
            self.open_artist(target, title, push=False)
        else:
            self.show_page(target)

    # -------------------------------------------------------------------------------------- search
    def focus_search(self) -> None:
        self.search_entry.grab_focus()

    def _on_search(self, text: str, now: bool) -> None:
        """The search box changed (or Enter was pressed): show the results, or go back when it was emptied."""
        query = " ".join(text.split())[:200]
        lib = self.engine.library
        if not query:
            if self._current == "search":
                self._leave_search()
            return
        if now or query != lib.search_query:         # Enter right after the typing pause: already searched
            lib.search(query)
        if self._current != "search":
            self._open("search")

    def _leave_search(self) -> None:
        self.engine.library.search("")
        self.show_page(self._before_search if self._before_search != "search" else "now")

    def _on_stop_search(self, entry: Gtk.SearchEntry) -> None:
        """Esc in the box: clear it and give the keyboard back to the page."""
        entry.set_text("")
        self.set_focus(None)
        if self._current == "search":
            self._leave_search()

    # ------------------------------------------------------------------------------------ playlists
    def _sync_playlists(self) -> None:
        lib = self.engine.library
        ui = self.engine.cfg["ui"]
        connected = self.engine.store.connected
        sig = (tuple((p.id, p.name, p.image_url) for p in lib.playlists) if connected else (),
               json.dumps(ui["pinned"]), json.dumps(ui["folders"], sort_keys=True))
        if sig != self._pl_signature:
            self._pl_signature = sig
            self._quiet = True
            focus = self.get_focus()
            if focus is not None and focus.is_ancestor(self.playlists):
                self.set_focus(None)
            child = self.playlists.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self.playlists.remove(child)
                child = nxt
            lay = organize.layout(ui, lib.playlists if connected else [])
            if lay.pinned:
                self.playlists.append(HeaderRow("PINNED"))
                for pl in lay.pinned:
                    self.playlists.append(PlaylistRow(pl, pinned=True, on_pin=self._toggle_pin))
                if lay.folders or lay.rest:
                    self.playlists.append(HeaderRow())
            for folder, members in lay.folders:
                self.playlists.append(FolderRow(folder, len(members)))
                if folder["open"]:
                    for pl in members:
                        self.playlists.append(PlaylistRow(pl, indent=True, on_pin=self._toggle_pin))
            for pl in lay.rest:
                self.playlists.append(PlaylistRow(pl, on_pin=self._toggle_pin))
            self._attach_menus()
            self._quiet = False
            if self._current.startswith("pl:"):
                row = self._find_row(self.playlists, self._current)
                if row is not None:
                    self._quiet = True
                    self.playlists.select_row(row)
                    self._quiet = False
        self.folder_btn.set_visible(connected)
        self._update_hint(connected, lib.playlists_state, len(lib.playlists))

    # ------------------------------------------------------------------------- pins, folders, menus
    def _toggle_pin(self, playlist_id: str) -> None:
        ui = self.engine.cfg["ui"]
        organize.set_pinned(ui, playlist_id, not organize.is_pinned(ui, playlist_id))
        self.engine.save_config_soon()
        self._sync_playlists()

    def _new_folder(self, name: str, playlist_id: str) -> None:
        if organize.new_folder(self.engine.cfg["ui"], name, playlist_id) is None:
            return
        self.engine.save_config_soon()
        self._sync_playlists()

    def _attach_menus(self) -> None:
        """A right click on a playlist or a folder opens its menu."""
        child = self.playlists.get_first_child()
        while child is not None:
            if isinstance(child, (PlaylistRow, FolderRow)):
                click = Gtk.GestureClick.new()
                click.set_button(3)
                click.connect("pressed", self._on_right_click, child)
                child.add_controller(click)
            child = child.get_next_sibling()

    def _on_right_click(self, gesture, _n, x: float, y: float, row: Gtk.ListBoxRow) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        ui = self.engine.cfg["ui"]
        menu = Gio.Menu()
        if isinstance(row, PlaylistRow):
            pid = row.playlist_id
            pinned = organize.is_pinned(ui, pid)
            menu.append_item(self._item("Unpin" if pinned else "Pin to the top", "sb.pin", pid))
            move = Gio.Menu()
            current = organize.folder_of(ui, pid)
            for f in ui["folders"]:
                if current is None or current["id"] != f["id"]:
                    move.append_item(self._item(f["name"], "sb.move", f"{pid}\x1f{f['id']}"))
            move.append_item(self._item("New folder…", "sb.newfolder", pid))
            if current is not None:
                move.append_item(self._item("Take out of its folder", "sb.move", f"{pid}\x1f"))
            menu.append_submenu("Move to folder", move)
        else:
            fid = row.folder_id
            menu.append_item(self._item("Rename…", "sb.rename", fid))
            menu.append_item(self._item("Delete folder", "sb.deletefolder", fid))
        pop = Gtk.PopoverMenu.new_from_model(menu)
        pop.set_parent(row)
        pop.set_has_arrow(False)
        pop.set_halign(Gtk.Align.START)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    @staticmethod
    def _item(text: str, action: str, target: str) -> Gio.MenuItem:
        item = Gio.MenuItem.new(text, None)
        item.set_action_and_target_value(action, GLib.Variant.new_string(target))
        return item

    def _install_actions(self) -> None:
        group = Gio.SimpleActionGroup()

        def add(name: str, fn) -> None:
            act = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            act.connect("activate", lambda _a, v: fn(v.get_string()))
            group.add_action(act)

        def move(arg: str) -> None:
            pid, _, fid = arg.partition("\x1f")
            organize.move_to_folder(self.engine.cfg["ui"], pid, fid or None)
            self.engine.save_config_soon()
            self._sync_playlists()

        def newfolder(pid: str) -> None:
            row = self._find_row(self.playlists, f"pl:{pid}")
            self._ask_name(row or self.folder_btn, "New folder", "", lambda n: self._new_folder(n, pid))

        def rename(fid: str) -> None:
            f = organize.folder(self.engine.cfg["ui"], fid)
            row = self._find_row(self.playlists, f"folder:{fid}")
            if f is None:
                return

            def done(name: str) -> None:
                if organize.rename_folder(self.engine.cfg["ui"], fid, name):
                    self.engine.save_config_soon()
                    self._sync_playlists()

            self._ask_name(row or self.folder_btn, "Rename folder", f["name"], done)

        def delete(fid: str) -> None:
            organize.delete_folder(self.engine.cfg["ui"], fid)
            self.engine.save_config_soon()
            self._sync_playlists()

        add("pin", self._toggle_pin)
        add("move", move)
        add("newfolder", newfolder)
        add("rename", rename)
        add("deletefolder", delete)
        self.insert_action_group("sb", group)

    def _ask_name(self, anchor: Gtk.Widget, title: str, initial: str, done) -> None:
        """A small popover with one text field."""
        pop = Gtk.Popover()
        pop.set_parent(anchor)
        pop.set_autohide(True)
        inner = box(V, 8)
        margins(inner, top=8, end=8, bottom=8, start=8)
        inner.append(label(title, ["card-title"]))
        entry = Gtk.Entry()
        entry.set_text(initial)
        entry.set_max_length(organize.MAX_NAME)
        entry.set_size_request(220, -1)
        entry.set_placeholder_text("Folder name")
        inner.append(entry)

        def accept(*_a) -> None:
            text = entry.get_text()
            pop.popdown()
            if text.strip():
                done(text)

        entry.connect("activate", accept)
        ok = button("Save", css=["accent"], on_click=accept)
        ok.set_halign(Gtk.Align.END)
        inner.append(ok)
        pop.set_child(inner)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()
        entry.grab_focus()
        entry.select_region(0, -1)

    def _update_hint(self, connected: bool, state: str, count: int) -> None:
        if self._hint_handler:
            self.pl_hint_btn.disconnect(self._hint_handler)
            self._hint_handler = 0
        text, action, handler = "", "", None
        if not connected:
            text, action, handler = "Connect Spotify to see your playlists here.", "Open Settings", lambda *_: self.show_page("settings")
        elif state == "loading" and count == 0:
            text = "Loading your playlists…"
        elif state == "error":
            text, action, handler = "Couldn't load your playlists.", "Try again", lambda *_: self.engine.library.load_playlists(force=True)
        elif state == "ready" and count == 0:
            text = "You don't have any playlists yet."
        self.pl_hint.set_visible(bool(text))
        self.pl_hint_text.set_text(text)
        self.pl_hint_btn.set_visible(bool(action))
        if action and handler:
            self.pl_hint_btn.set_label(action)
            self._hint_handler = self.pl_hint_btn.connect("clicked", handler)

    # ------------------------------------------------------------------------------------ full screen
    def _ensure_full(self) -> FullscreenView:
        if self.full_view is None:
            self.full_view = FullscreenView(self.engine, self.leave_fullscreen)
            self.modes.add_named(self.full_view, "full")
        return self.full_view

    def _show_full(self, on: bool) -> None:
        if on == self._full_on:
            return
        self._full_on = on
        if on:
            view = self._ensure_full()
            self.add_css_class("is-fullscreen")
            self.modes.set_visible_child_name("full")
            view.entered()
        else:
            self.remove_css_class("is-fullscreen")
            self.modes.set_visible_child_name("window")
            if self.full_view is not None:
                self.full_view.left()

    def enter_fullscreen(self) -> None:
        self.fullscreen()
        self._show_full(True)

    def leave_fullscreen(self) -> None:
        self.unfullscreen()
        self._show_full(False)

    def toggle_fullscreen(self) -> None:
        (self.leave_fullscreen if self._full_on else self.enter_fullscreen)()

    def _on_fullscreened(self, *_args) -> None:
        # the compositor can also toggle full screen (a keybind, say): follow it
        self._show_full(self.is_fullscreen())

    # --------------------------------------------------------------------------------------- keys
    @staticmethod
    def _space_is_ours(focus: Optional[Gtk.Widget]) -> bool:
        if focus is None:
            return True
        if isinstance(focus, (Gtk.Button, Gtk.Scale, Gtk.Switch, Gtk.Editable)):
            return False
        for kind in (Gtk.ListView, Gtk.ListBox, Gtk.SpinButton, Gtk.Popover):
            if focus.get_ancestor(kind) is not None:
                return False
        return True

    def _on_key(self, _ctl, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        eng = self.engine
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        focus = self.get_focus()
        typing = isinstance(focus, Gtk.Editable)
        if ctrl and keyval in (Gdk.KEY_w, Gdk.KEY_q):
            self.close()
            return True
        if keyval == Gdk.KEY_F11:
            self.toggle_fullscreen()
            return True
        if ctrl and Gdk.KEY_1 <= keyval <= Gdk.KEY_4:
            self.show_page(PAGES[keyval - Gdk.KEY_1])
            return True
        if ctrl and keyval in (Gdk.KEY_k, Gdk.KEY_f) and not self._full_on:
            self.focus_search()
            return True
        if alt and keyval == Gdk.KEY_Left and not self._full_on and self._current in ("album", "artist"):
            self.go_back()
            return True
        if typing or ctrl or alt:
            return False
        if keyval == Gdk.KEY_slash and not self._full_on:
            self.focus_search()
            return True
        if self._full_on and self.full_view is not None:
            return self._full_key(keyval)
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        if keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.enter_fullscreen()
            return True
        if keyval == Gdk.KEY_space and self._space_is_ours(focus):
            eng.mpris.play_pause()
            return True
        return False

    def _full_key(self, keyval: int) -> bool:
        eng = self.engine
        view = self.full_view
        assert view is not None
        view.poke()
        if keyval == Gdk.KEY_Escape or keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.leave_fullscreen()
        elif keyval == Gdk.KEY_space:
            eng.mpris.play_pause()
        elif keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            length = eng.length()
            step = -5.0 if keyval == Gdk.KEY_Left else 5.0
            if length:
                eng.seek(max(0.0, min(length, eng.position() + step)))
        elif keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
            now = eng.volume if eng.volume is not None else 0.5
            eng.set_volume(now + (0.05 if keyval == Gdk.KEY_Up else -0.05))
            eng.emit("state")
        elif keyval in (Gdk.KEY_n, Gdk.KEY_N):
            eng.mpris.next()
        elif keyval in (Gdk.KEY_p, Gdk.KEY_P):
            eng.mpris.previous()
        elif keyval in (Gdk.KEY_l, Gdk.KEY_L):
            eng.set_option("fullscreen", "lyrics_panel", not eng.cfg["fullscreen"]["lyrics_panel"])
        elif keyval in (Gdk.KEY_m, Gdk.KEY_M):
            eng.set_option("fullscreen", "mode", "ambient" if eng.cfg["fullscreen"]["mode"] == "art" else "art")
        elif keyval in (Gdk.KEY_r, Gdk.KEY_R):
            eng.resync()
        else:
            return False
        return True


# ========================================================================================= application
def parse_gui_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="glass-player", add_help=False, exit_on_error=False)
    ap.add_argument("--page", choices=PAGES)
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--toggle-fullscreen", action="store_true")
    ns, _rest = ap.parse_known_args(argv)
    return ns


class PlayerApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.engine: Optional[Engine] = None
        self.win: Optional[PlayerWindow] = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        install_style()
        self.engine = Engine()
        follow_cover(self.engine)
        self.engine.start()

    def do_shutdown(self) -> None:
        if self.engine is not None:
            self.engine.shutdown()
        Gtk.Application.do_shutdown(self)

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        try:
            ns = parse_gui_args(command_line.get_arguments()[1:])
        except (argparse.ArgumentError, SystemExit):
            command_line.printerr("glass-player: bad arguments\n")
            return 2
        assert self.engine is not None
        fresh = self.win is None
        if fresh:
            self.win = PlayerWindow(self, self.engine, ns.page or "now")
            self.win.connect("close-request", self._on_close)
        win = self.win
        win.present()
        if ns.page and not fresh:
            win.show_page(ns.page)
        if ns.fullscreen:
            win.enter_fullscreen()
        elif ns.toggle_fullscreen:
            win.toggle_fullscreen()
        return 0

    def _on_close(self, _win) -> bool:
        self.win = None
        return False


def run(page: Optional[str] = None, fullscreen: bool = False, toggle_fullscreen: bool = False) -> int:
    if (Gtk.get_major_version(), Gtk.get_minor_version()) < MIN_GTK:
        print(f"{APP_NAME} needs GTK {MIN_GTK[0]}.{MIN_GTK[1]} or newer.", file=sys.stderr)
        return 1
    if not Gtk.init_check():
        print(f"{APP_NAME} needs a display. Start it from your Hyprland session.", file=sys.stderr)
        return 1
    GLib.set_prgname(APP_ID)           # Wayland app_id = what the window rule matches on
    GLib.set_application_name(APP_NAME)
    argv = [sys.argv[0]]
    if page:
        argv += ["--page", page]
    if fullscreen:
        argv.append("--fullscreen")
    if toggle_fullscreen:
        argv.append("--toggle-fullscreen")
    return PlayerApp().run(argv)
