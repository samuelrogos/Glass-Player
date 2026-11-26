"""Settings: the Spotify login, which player to control, and how lyrics and full screen behave."""

from __future__ import annotations

import os
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import config, localfiles, paths, spicy
from ..engine import Engine
from ..spotify_auth import redirect_uri
from .widgets import CENTER, H, V, Card, Segmented, box, button, chip, glass_list, label, margins, set_chip, setting_row, smooth_scroll, switch

DASHBOARD_URL = "https://developer.spotify.com/dashboard"
HIDE_LABELS = {0: "Never", 2: "2 s", 3: "3 s", 5: "5 s"}


def open_uri(uri: str) -> bool:
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
        return True
    except GLib.Error:
        return False


class SettingsPage(Gtk.ScrolledWindow):
    key = "settings"

    def __init__(self, engine: Engine) -> None:
        super().__init__()
        self.engine = engine
        self._flow = None
        self._busy = False
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        smooth_scroll(self)

        content = box(V, 16)
        margins(content, top=4, end=24, bottom=34, start=14)
        self.set_child(content)
        content.append(label("Settings", ["page-title"]))
        content.append(self._spotify_card())
        content.append(self._player_card())
        content.append(self._library_card())
        content.append(self._lyrics_card())
        content.append(self._fullscreen_card())
        content.append(self._window_card())

        engine.connect("account", lambda *_: self.refresh_account())
        self.refresh_account()

    # ================================================================================== Spotify
    def _spotify_card(self) -> Card:
        eng = self.engine
        card = Card("Spotify")
        lst = glass_list()

        # account status + connect / disconnect
        self.status_chip = chip("Not connected")
        self.connect_btn = button("Connect", icon_name="link", css=["accent"], on_click=lambda *_: self._connect())
        self.logout_btn = button("Disconnect", icon_name="sign-out", css=["danger"], on_click=lambda *_: self._logout())
        controls = box(H, 8, valign=CENTER)
        for w in (self.status_chip, self.logout_btn, self.connect_btn):
            controls.append(w)
        row, self.account_title, self.account_sub = setting_row(
            "Account", "Needed for your playlists and for choosing songs. Playback controls and lyrics work without it.",
            controls)
        lst.append(row)

        # client id
        self.client_entry = Gtk.Entry()
        self.client_entry.set_placeholder_text("Client ID from the Spotify dashboard")
        self.client_entry.set_size_request(330, -1)
        self.client_entry.set_valign(CENTER)
        self.client_entry.set_text(eng.cfg["spotify"]["client_id"])
        self.client_entry.connect("changed", self._client_changed)
        row, _t, _s = setting_row("Client ID", "The 32-character ID of your own Spotify app (see below).", self.client_entry)
        lst.append(row)

        # redirect uri
        port = int(eng.cfg["spotify"]["port"])
        self.port_spin = Gtk.SpinButton.new_with_range(1024, 65535, 1)
        self.port_spin.set_value(port)
        self.port_spin.set_valign(CENTER)
        self.port_spin.connect("value-changed", self._port_changed)
        self.redirect_label = label(redirect_uri(port), ["mono"], selectable=True)
        self.redirect_label.set_valign(CENTER)
        copy = button(icon_name="copy", css=["ghost"], tooltip="Copy", on_click=lambda *_: self._copy_redirect())
        redirect_box = box(H, 8, valign=CENTER)
        redirect_box.append(self.redirect_label)
        redirect_box.append(copy)
        redirect_box.append(self.port_spin)
        row, _t, _s = setting_row("Redirect URI", "Add exactly this address to your Spotify app. The port is only used while logging in.",
                                  redirect_box)
        lst.append(row)

        # how to
        steps = (
            "1.  Open the Spotify developer dashboard and press Create app (any name).\n"
            "2.  Add the Redirect URI above, tick Web API and save. The app owner needs Premium.\n"
            "3.  Copy the app's Client ID into the field above and press Connect."
        )
        dash = button("Open dashboard", icon_name="arrow-square-out", on_click=lambda *_: self._open_dashboard())
        howto = box(H, 12, ["row-box"])
        howto.append(label(steps, ["row-sub"], hexpand=True, wrap=True))
        howto.append(dash)
        howto.set_valign(CENTER)
        lst.append(self._plain_row(howto))

        # waiting for the browser
        self.waiting = box(V, 4, ["row-box"])
        self.waiting.append(label("Waiting for the browser…", ["row-title"]))
        self.waiting.append(label("If no page opened, copy this link into a browser:", ["row-sub"]))
        self.login_link = label("", ["mono"], selectable=True, wrap=True)
        self.waiting.append(self.login_link)
        self.waiting_row = self._plain_row(self.waiting)
        self.waiting_row.set_visible(False)
        lst.append(self.waiting_row)

        card.add(lst)
        return card

    @staticmethod
    def _plain_row(child: Gtk.Widget) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_child(child)
        row.set_activatable(False)
        return row

    def refresh_account(self) -> None:
        eng = self.engine
        connected = eng.store.connected
        if self._busy:
            set_chip(self.status_chip, "Waiting for Spotify…", "accent")
        elif connected and eng.account_problem:
            set_chip(self.status_chip, "Log in again", "warn")
        elif connected:
            name = eng.store.user_name or "your account"
            set_chip(self.status_chip, f"Connected as {name}", "ok")
        else:
            set_chip(self.status_chip, "Not connected", "")
        self.logout_btn.set_visible(connected and not self._busy)
        if self._busy:
            self.connect_btn.set_label("Cancel")
        else:
            self.connect_btn.set_label("Log in again" if connected else "Connect")
        self.waiting_row.set_visible(self._busy)

    def _client_changed(self, entry: Gtk.Entry) -> None:
        self.engine.set_option("spotify", "client_id", config.clean_id(entry.get_text()))

    def _port_changed(self, spin: Gtk.SpinButton) -> None:
        port = int(spin.get_value())
        self.engine.set_option("spotify", "port", port)
        self.redirect_label.set_text(redirect_uri(port))

    def _copy_redirect(self) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(self.redirect_label.get_text())
            self.engine.toast("Redirect URI copied.")

    def _open_dashboard(self) -> None:
        if not open_uri(DASHBOARD_URL):
            self.engine.toast(f"Couldn't open a browser. Go to {DASHBOARD_URL}", True)

    def _connect(self) -> None:
        if self._busy:
            if self._flow is not None:
                self._flow.cancel()
            return
        self._busy = True
        self.login_link.set_text("")
        self.refresh_account()

        def open_url(url: str) -> None:
            self.login_link.set_text(url)
            if not open_uri(url):
                self.engine.toast("Couldn't open a browser. Copy the link shown below.", True)

        def finished(error: Optional[str]) -> None:
            self._busy = False
            self._flow = None
            if error:
                self.engine.toast(error, True)
            else:
                self.engine.toast(f"Connected to Spotify as {self.engine.store.user_name or 'you'}.")
            self.refresh_account()

        self._flow = self.engine.begin_login(self.client_entry.get_text(), open_url, finished)

    def _logout(self) -> None:
        self.engine.logout()
        self.engine.toast("Disconnected from Spotify.")

    # ===================================================================================== Player
    def _player_card(self) -> Card:
        eng = self.engine
        card = Card("Player")
        lst = glass_list()

        name = Gtk.Entry()
        name.set_text(eng.cfg["player"]["name"])
        name.set_size_request(200, -1)
        name.set_valign(CENTER)
        name.connect("changed", lambda e: eng.set_option("player", "name", e.get_text().strip().lower() or "spotify"))
        row, _t, _s = setting_row("Player to control", "The MPRIS name: spotify, spotifyd, spotify_player … (playerctl -l lists them).", name)
        lst.append(row)

        anyp = switch(bool(eng.cfg["player"]["any_player"]))
        anyp.connect("notify::active", lambda sw, _p: eng.set_option("player", "any_player", sw.get_active()))
        row, _t, _s = setting_row("Fall back to any player", "When that player isn't running, show and control whichever one is.", anyp)
        lst.append(row)
        card.add(lst)
        return card

    # ==================================================================================== Library
    def _library_card(self) -> Card:
        eng = self.engine
        card = Card("Library")
        lst = glass_list()
        on = switch(bool(eng.cfg["library"]["locals_in_liked"]))
        on.connect("notify::active", lambda sw, _p: eng.set_option("library", "locals_in_liked", sw.get_active()))
        row, _t, _s = setting_row(
            "Local files in Liked Songs",
            "Spotify keeps local files out of Liked Songs. When this is on, opening Liked Songs also reads your own "
            "playlists once (cached) and lists the local files found in them. They play from their playlist.", on)
        lst.append(row)

        self.folders_entry = Gtk.Entry()
        self.folders_entry.set_placeholder_text("~/Music; /mnt/songs")
        self.folders_entry.set_size_request(260, -1)
        self.folders_entry.set_valign(CENTER)
        self.folders_entry.set_text("; ".join(paths.tilde(p) for p in eng.cfg["library"]["music_folders"]))
        self.folders_entry.connect("activate", lambda *_: self._folders_save())
        leave = Gtk.EventControllerFocus()
        leave.connect("leave", lambda *_: self._folders_save())
        self.folders_entry.add_controller(leave)
        browse = button("Add folder", icon_name="folder-simple", css=["ghost"], on_click=lambda *_: self._folders_browse())
        controls = box(H, 8, valign=CENTER)
        controls.append(self.folders_entry)
        controls.append(browse)
        row, _t, self.folders_note = setting_row(
            "Music folders",
            "Where your own audio files are. The cover of a local song is read from its file (or a cover.jpg next to it). "
            "~/Music and the folders Spotify lists are always searched. Separate folders with ;", controls)
        lst.append(row)
        card.add(lst)
        return card

    def _folders_save(self) -> None:
        folders = config.clean_folders(self.folders_entry.get_text())
        if folders == self.engine.cfg["library"]["music_folders"]:
            return
        self.engine.set_option("library", "music_folders", folders)

    def _folders_browse(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Add a music folder")

        def chosen(dlg, result) -> None:
            try:
                folder = dlg.select_folder_finish(result)
            except GLib.Error:                            # closed without choosing
                return
            path = folder.get_path() if folder is not None else None
            if not path:
                return
            have = config.clean_folders(self.folders_entry.get_text())
            if path not in have and paths.tilde(path) not in have:
                have.append(paths.tilde(path))
            self.folders_entry.set_text("; ".join(have))
            self._folders_save()

        dialog.select_folder(self.get_root(), None, chosen)

    # ===================================================================================== Lyrics
    def _lyrics_card(self) -> Card:
        eng = self.engine
        card = Card("Lyrics")
        lst = glass_list()

        on = switch(bool(eng.cfg["lyrics"]["enabled"]))
        on.connect("notify::active", lambda sw, _p: eng.set_option("lyrics", "enabled", sw.get_active()))
        row, _t, _s = setting_row("Look lyrics up", "Asks lrclib.net for the song's lyrics (title, artist and length are sent). They are cached.", on)
        lst.append(row)

        size = Segmented([("small", "Small"), ("medium", "Medium"), ("large", "Large")], eng.cfg["lyrics"]["size"],
                         lambda v: eng.set_option("lyrics", "size", v))
        row, _t, _s = setting_row("Text size", "In full screen. The window adapts by itself.", size)
        lst.append(row)

        words = switch(bool(eng.cfg["lyrics"]["words"]))
        words.connect("notify::active", lambda sw, _p: eng.set_option("lyrics", "words", sw.get_active()))
        row, _t, _s = setting_row("Highlight word by word",
                                  "Lights each word as it is sung, for songs where somebody timed the words (Spicy Lyrics, enhanced LRC). Other songs scroll line by line.", words)
        lst.append(row)

        grow = switch(bool(eng.cfg["lyrics"]["grow"]))
        grow.connect("notify::active", lambda sw, _p: eng.set_option("lyrics", "grow", sw.get_active()))
        row, _t, _s = setting_row("Larger current line",
                                  "Sets the line being sung bigger than the others, as Apple Music does. The text then changes size as the lyrics move, which looks less smooth: leave it off for the smoothest scrolling.", grow)
        lst.append(row)

        spicy_on = switch(bool(eng.cfg["lyrics"]["spicy"]))
        spicy_on.connect("notify::active", lambda sw, _p: (eng.set_option("lyrics", "spicy", sw.get_active()), eng.spicy_changed()))
        row, _t, _s = setting_row("Use Spicy Lyrics",
                                  "Word-timed lyrics from the Spicy Lyrics community. Needs your own key (below). "
                                  "The song's Spotify ID and your key are sent to api.spicylyrics.org.", spicy_on)
        lst.append(row)
        lst.append(self._spicy_key_row())
        card.add(lst)
        return card

    def _spicy_key_row(self) -> Gtk.ListBoxRow:
        """Paste a Spicy Lyrics developer key; it is saved in its own private file, never in config.json."""
        self.spicy_entry = Gtk.Entry()
        self.spicy_entry.set_visibility(False)
        self.spicy_entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.spicy_entry.set_placeholder_text("sl_sk_…")
        self.spicy_entry.set_size_request(230, -1)
        self.spicy_entry.set_valign(CENTER)
        self.spicy_entry.connect("activate", lambda *_: self._spicy_save())
        self.spicy_status = chip("No key")
        self.spicy_save = button("Save", css=["accent"], on_click=lambda *_: self._spicy_save())
        self.spicy_test = button("Test", css=["ghost"], on_click=lambda *_: self._spicy_test())
        self.spicy_clear = button("Remove", css=["danger"], on_click=lambda *_: self._spicy_clear())
        get = button("Get a key", icon_name="link", css=["ghost"], on_click=lambda *_: open_uri(spicy.KEY_HELP))
        controls = box(H, 8, valign=CENTER)
        for w in (self.spicy_status, self.spicy_entry, self.spicy_save, self.spicy_test, self.spicy_clear, get):
            controls.append(w)
        row, _t, self.spicy_note = setting_row(
            "Spicy Lyrics key", "Make a free developer key at developers.spicylyrics.org and paste it here. "
            "It stays on this computer, in a file only you can read.", controls)
        self._spicy_refresh()
        return row

    def _spicy_refresh(self, note: str = "", kind: str = "") -> None:
        key = spicy.load_key()
        env = bool(os.environ.get("GLASS_SPICY_KEY", "").strip())
        if key:
            set_chip(self.spicy_status, ("From environment " if env else "Saved ") + spicy.masked(key), "ok")
        else:
            set_chip(self.spicy_status, "No key", "")
        self.spicy_test.set_sensitive(bool(key))
        self.spicy_clear.set_sensitive(bool(key) and not env)
        if note:
            self.spicy_note.set_text(note)
            self.spicy_note.set_visible(True)
            for k in ("bad", "ok"):
                self.spicy_note.remove_css_class(k)
            if kind:
                self.spicy_note.add_css_class(kind)

    def _spicy_save(self) -> None:
        text = self.spicy_entry.get_text().strip()
        if not text:
            return self._spicy_refresh("Paste your key first.", "bad")
        try:
            spicy.save_key(text)
        except (ValueError, OSError) as exc:
            return self._spicy_refresh(str(exc), "bad")
        self.spicy_entry.set_text("")
        self._spicy_refresh("Key saved. Looking for word-synced lyrics now.", "ok")
        self.engine.spicy_changed()

    def _spicy_test(self) -> None:
        key = spicy.load_key()
        if not key:
            return
        self.spicy_test.set_sensitive(False)
        self._spicy_refresh("Trying the key…")

        def done(result) -> None:
            self.spicy_test.set_sensitive(True)
            self._spicy_refresh("The key works.", "ok")

        def fail(exc: BaseException) -> None:
            self.spicy_test.set_sensitive(True)
            self._spicy_refresh(getattr(exc, "message", None) or "Couldn't try the key.", "bad")

        self.engine.spicy_check(key, done, fail)

    def _spicy_clear(self) -> None:
        spicy.clear_key()
        self._spicy_refresh("Key removed. Lyrics come from LRCLIB.", "ok")
        self.engine.spicy_changed()

    # ===================================================================================== Window
    def _window_card(self) -> Card:
        eng = self.engine
        card = Card("Window")
        lst = glass_list()
        bar = Segmented([("auto", "Auto"), ("always", "Always"), ("never", "Never")], eng.cfg["ui"]["bottom_bar"],
                        lambda v: eng.set_option("ui", "bottom_bar", v))
        row, _t, _s = setting_row("Bottom player bar",
                                  "Auto hides it on the Now Playing page, where the same controls are already on screen.", bar)
        lst.append(row)
        card.add(lst)
        return card

    # =================================================================================== Full screen
    def _fullscreen_card(self) -> Card:
        eng = self.engine
        card = Card("Full screen")
        lst = glass_list()

        mode = Segmented([("art", "Cover"), ("ambient", "Ambient")], eng.cfg["fullscreen"]["mode"],
                         lambda v: eng.set_option("fullscreen", "mode", v))
        row, _t, _s = setting_row("Background", "Cover: the artwork fills the screen. Ambient: a soft colour wash, with the cover beside the lyrics.", mode)
        lst.append(row)

        panel = switch(bool(eng.cfg["fullscreen"]["lyrics_panel"]))
        panel.connect("notify::active", lambda sw, _p: eng.set_option("fullscreen", "lyrics_panel", sw.get_active()))
        row, _t, _s = setting_row("Lyrics panel", "The frosted glass panel on the right. Press L in full screen to toggle it.", panel)
        lst.append(row)

        options = [(str(v), HIDE_LABELS[v]) for v in config.HIDE_CHOICES]
        hide = Segmented(options, str(eng.cfg["fullscreen"]["hide_controls"]),
                         lambda v: eng.set_option("fullscreen", "hide_controls", int(v)))
        row, _t, _s = setting_row("Hide controls after", "While a song plays and the mouse stays still.", hide)
        lst.append(row)
        card.add(lst)
        return card
