"""The brain of the app. It ties MPRIS (what Spotify is doing), lyrics, cover art, volume and the Spotify
account together, so the windows only have to listen to its signals and draw.

Signals (all emitted on the main loop):
    state      play/pause, shuffle, repeat, volume, or the player appeared/disappeared
    track      another song started (or none)
    art        the cover of the current song is loaded (texture, tint, accent)
    lyrics     lyrics_status / lyrics changed
    account    Spotify login state changed
    settings   something in the config changed
    toast      (text, is_error) a short message for the person
"""

from __future__ import annotations

import shutil
import subprocess
import time
from typing import Optional

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, GObject  # noqa: E402

from . import artcache, colors, config, localart, localfiles, lyrics, spicy, volume  # noqa: E402
from .library import LIKED, Library  # noqa: E402
from .playcursor import PlayCursor  # noqa: E402
from .mpris import Mpris, PlayerState, TrackInfo  # noqa: E402
from .spotify_api import Spotify, SpotifyError, Track  # noqa: E402
from .spotify_auth import AuthError, LoginFlow, TokenStore  # noqa: E402
from .tasks import Debounce, bg  # noqa: E402

OFFSET_LIMIT_MS = 10_000
MAX_ART_PX = 2048            # bigger covers are shrunk on load, so one song never costs tens of MB of video memory


def load_texture(path: str) -> Optional[Gdk.Texture]:
    """The cover as a GPU texture, at most MAX_ART_PX on its long side (never scaled up)."""
    try:
        info = GdkPixbuf.Pixbuf.get_file_info(path)
        if info and max(info[1], info[2]) > MAX_ART_PX:
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, MAX_ART_PX, MAX_ART_PX, True)
            return Gdk.Texture.new_for_pixbuf(pix)
        return Gdk.Texture.new_from_filename(path)
    except GLib.Error:
        return None


class Engine(GObject.Object):
    __gsignals__ = {
        "state": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "track": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "art": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "lyrics": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "account": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "queue": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "settings": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "toast": (GObject.SignalFlags.RUN_FIRST, None, (str, bool)),
        "saved": (GObject.SignalFlags.RUN_FIRST, None, (str, bool)),
    }

    def __init__(self) -> None:
        super().__init__()
        self.cfg = config.load()
        self.store = TokenStore()
        self.api = Spotify(self.store)
        self.library = Library(self.api, self.store)
        self.library.connect("error", self._on_library_error)
        self.library.locals_enabled = bool(self.cfg["library"]["locals_in_liked"])
        self.covers = localart.Finder(self.api)
        self.files = localfiles.Locator(lambda: localfiles.music_folders(self.cfg["library"]["music_folders"]))
        self.queue_current: Optional[Track] = None     # what Spotify says plays now, and what comes after it
        self.queue_items: list[Track] = []
        self.queue_state = "idle"                      # idle | loading | ready | error
        self.queue_error = ""
        self.queue_watching = False                    # the Queue page is open: keep the list fresh
        self._queue_gen = 0
        self._queue_skipping = False
        self._queue_poke = Debounce(700, self.refresh_queue)
        self._last_shuffle: Optional[bool] = None
        self._last_loop = ""
        self.mpris = Mpris(self.cfg["player"]["name"], self.cfg["player"]["any_player"])
        self.mpris.connect("changed", self._on_mpris)
        self.mpris.connect("seeked", lambda *_: self._clear_gapless_delay())

        self.track = TrackInfo()
        self.cursor = PlayCursor()             # which row of which list is playing (duplicates!)
        self.saved_cache: dict[str, bool] = {} # Spotify URI -> saved/followed state
        self._follow_up: Optional[dict] = None # next Liked Songs tracks to play after a local file finishes
        self._gapless_delay = 0.0              # 1.0 s delay applied only on natural auto-advance (Spotify pre-buffer)
        self._seek_token = 0
        self._spicy_told: set[str] = set()      # kinds of Spicy Lyrics problems already shown to the person
        self._key = ""
        self._art_url = ""
        self._mpris_art = ""                   # the cover url the player reports for the song now
        self._stale_art = ""                   # ...and what it reported for the song before (a local file may repeat it)
        self._agen = 0
        self._lgen = 0

        self.art_texture: Optional[Gdk.Texture] = None
        self.art_path: Optional[str] = None
        self.tint: colors.RGB = colors.DEFAULT_TINT
        self.accent: colors.RGB = colors.DEFAULT_ACCENT

        self.lyrics: Optional[lyrics.Lyrics] = None
        self.lyrics_status = "idle"      # idle | off | ad | loading | ready | none | error
        self.lyrics_message = ""

        self.volume: Optional[float] = None      # 0..1, Spotify's own volume
        self.volume_via = ""                     # how the last change was made: spotify | stream | player | ""
        self.account_problem = ""                # set when Spotify refused our token
        self._vol_send = Debounce(180, self._send_volume)
        self._vol_target = 0.0
        self._vol_hold = 0.0                     # ignore volume readings until then (we just set it)
        self._length_hint = 0.0                  # song length when the player doesn't say (local files)
        self._local_arts: dict[str, str] = {}    # song key -> cover url found for a local file ("" = none)
        self._cfg_save = Debounce(400, lambda: config.save(self.cfg))

    # ============================================================================= lifecycle
    def start(self) -> None:
        self.mpris.start()
        self.refresh_volume()
        GLib.timeout_add_seconds(5, self._volume_tick)
        if self.store.connected:
            self.library.load_playlists()
        bg(artcache.prune)

    def shutdown(self) -> None:
        self.mpris.stop()
        self._cfg_save.cancel()
        config.save(self.cfg)

    # ================================================================================ player
    @property
    def state(self) -> PlayerState:
        return self.mpris.state

    def position(self) -> float:
        return self.mpris.position()

    def playing_row(self, key: str) -> int:
        """Row of list `key` (in the list's own order) that is the song playing now, or -1. One row only."""
        return self.cursor.row_in(key, self.track.ident, self.library.idents(key))

    def length(self) -> float:
        """The song's length in seconds: what the player says, or (local files often say nothing) what Spotify's lists know."""
        return self.track.length or self._length_hint

    def _find_length(self, track: TrackInfo) -> None:
        """The player reported no length for this song (usual for local files): ask the lists, then Spotify."""
        key = self._key
        row = self.library.find(track.ident) if track.ident else None
        if row is not None and row.duration_ms:
            self._length_hint = row.duration_ms / 1000.0
            return
        if not self._api_usable():
            return

        def done(seconds: Optional[float]) -> None:
            if seconds and key == self._key and not self.track.length:
                self._length_hint = seconds
                self.emit("state")

        bg(self.api.now_playing_length, done)

    def seek(self, seconds: float) -> None:
        """Jump to a point in the song.

        MPRIS first: it is instant and needs no login. If the player ignores it (some Spotify builds do),
        the position it reports a moment later gives it away and the Web API is asked instead. Local files
        are not trusted to take the MPRIS seek: the Web API is asked as well, right away.
        """
        length = self.length()
        seconds = max(0.0, min(seconds, length - 0.2) if length else seconds)
        self._gapless_delay = 0.0
        self.mpris.seek_to(seconds)
        self._seek_token += 1
        token, key = self._seek_token, self._key
        if self.track.is_local and self._api_usable():
            self._seek_with_api(seconds, quiet=True)
        GLib.timeout_add(900, lambda: self._verify_seek(token, key, seconds))

    def _verify_seek(self, token: int, key: str, target: float) -> bool:
        if token != self._seek_token or key != self._key:
            return GLib.SOURCE_REMOVE
        playing = self.state.playing

        def checked(pos: Optional[float]) -> None:
            if token != self._seek_token or key != self._key:
                return
            if pos is None:                    # the player won't say where it is: don't assume the jump worked
                if self._api_usable() and not self.track.is_local:
                    self._seek_with_api(target, quiet=True)
                return
            expected = target + (0.9 if playing else 0.0)
            if abs(pos - expected) <= 3.0:
                return
            self._seek_with_api(target)

        self.mpris.read_position(checked)
        return GLib.SOURCE_REMOVE

    def _seek_with_api(self, target: float, quiet: bool = False) -> None:
        if not self.store.connected:
            if not quiet:
                self.toast("Spotify ignored the seek. Log in to Spotify in Settings and it will use the web player API.", True)
            return

        def fail(exc: BaseException) -> None:
            if quiet:
                return
            text = exc.message if isinstance(exc, SpotifyError) else "Couldn't seek."
            self.toast(f"Couldn't seek: {text}", True)

        bg(lambda: self.api.seek(int(target * 1000)), None, fail)

    def resync(self) -> None:
        """Re-seek to the current position to flush Spotify's pre-buffer when MPRIS Position drifts ahead of audio."""
        if self.state.available and not self.track.empty:
            self.seek(self.position())

    def _clear_gapless_delay(self) -> None:
        self._gapless_delay = 0.0

    def lyric_position(self) -> float:
        """Where the lyrics should be, in seconds: playback position minus this song's timing nudge."""
        return self.mpris.position() - self.offset_ms() / 1000.0 - self._gapless_delay

    def _on_mpris(self, *_args) -> None:
        st = self.mpris.state
        track = st.track if st.available else TrackInfo()
        key = track.key if not track.empty else ""
        new_song = key != self._key
        self.track = track
        if new_song:
            prev_len = self.mpris.last_track_length or self._length_hint
            prev_pos = self.mpris.last_track_pos
            natural = bool(self._key and not track.empty and prev_len > 0
                           and prev_pos >= prev_len - 4.0 and not self.mpris.was_manual())
            self._gapless_delay = 1.0 if natural else 0.0
            self._key = key
            self._length_hint = 0.0
            self.cursor.follow(track.ident, self.library.idents(self.cursor.key))
            self._start_lyrics()
            if not track.empty and not track.length:
                self._find_length(track)
        if new_song:
            self._stale_art = self._mpris_art
        self._mpris_art = track.art_url
        art = self._art_for(track, key)
        if art != self._art_url or (new_song and not art):
            self._art_url = art
            self._start_art(art)
        if new_song and track.is_local and key not in self._local_arts:
            self._find_local_art(track, key)
        self.emit("state")
        shuffle_changed = self._last_shuffle is not None and st.shuffle != self._last_shuffle
        loop_changed = bool(self._last_loop) and st.loop != self._last_loop
        self._last_shuffle = st.shuffle
        self._last_loop = st.loop
        if new_song:
            self._check_follow_up(track)
            self.emit("track")
            if self.queue_watching:
                self._queue_poke.poke()
        elif (shuffle_changed or loop_changed) and self.queue_watching:
            self._queue_poke.poke()

    def _art_for(self, track: TrackInfo, key: str) -> str:
        """The cover to show: for a local file, what was found in its file first. Spotify has no cover for such a
        song and its player has been seen repeating the previous song's cover url for it, so a url identical to
        the previous song's is not believed."""
        if not track.is_local:
            return track.art_url
        found = self._local_arts.get(key, "")
        if found:
            return found
        return "" if track.art_url == self._stale_art else track.art_url

    def local_cover(self, title: str, artists: str, album: str, done, alive=None, url: str = "") -> None:
        """A picture for a local file: done(path or url) later, '' if there is none.

        The file itself comes first (its embedded cover, or cover.jpg beside it). Only when that gives nothing
        and Spotify is connected, Spotify is searched for the same song.
        """
        def from_spotify() -> None:
            if not self.store.connected or self.account_problem:
                done("")
                return
            self.covers.request(title, artists, album, done, alive)

        self.files.request(title, artists, album, lambda path: done(path) if path else from_spotify(), alive, url)

    def _find_local_art(self, track: TrackInfo, key: str) -> None:
        def got(url: str) -> None:
            self._local_arts[key] = url
            if len(self._local_arts) > 200:
                self._local_arts.pop(next(iter(self._local_arts)))
            if url and key == self._key:
                self._on_mpris()

        self.local_cover(track.title, track.artist, track.album, got, url=track.url)

    # -------------------------------------------------------------------------------- volume
    def _api_usable(self) -> bool:
        return self.store.connected and not self.account_problem

    def refresh_volume(self) -> None:
        """Read Spotify's own volume (Web API), or the stream's / the player's when that isn't possible."""
        if self._api_usable():
            bg(self.api.volume, self._got_api_volume, lambda _exc: bg(volume.get, self._got_volume))
        else:
            bg(volume.get, self._got_volume)

    def _got_api_volume(self, percent: Optional[int]) -> None:
        if percent is None:                      # this Spotify doesn't report one
            bg(volume.get, self._got_volume)
        else:
            self._got_volume(percent)

    def _got_volume(self, percent: Optional[int]) -> None:
        if time.monotonic() < self._vol_hold:
            return
        if percent is not None:
            self.volume = max(0.0, min(1.0, percent / 100.0))
        elif self.mpris.state.volume is not None:
            self.volume = self.mpris.state.volume
        else:
            return
        self.emit("state")

    def _volume_tick(self) -> bool:
        if self.mpris.state.available and self._vol_send._id == 0:
            self.refresh_volume()
        return GLib.SOURCE_CONTINUE

    def set_volume(self, fraction: float) -> None:
        self.volume = max(0.0, min(1.0, fraction))
        self._vol_target = self.volume
        self._vol_hold = time.monotonic() + 3.0
        self._vol_send.poke()

    def _send_volume(self) -> None:
        """Change Spotify's own volume. A stream volume in PipeWire is replaced by a fresh one with every song."""
        target = round(self._vol_target * 100)
        use_api = self._api_usable()

        def work() -> str:
            if use_api:
                try:
                    self.api.set_volume(target)
                    return "spotify"
                except SpotifyError as exc:
                    if exc.kind == "auth":
                        raise
                    # Premium missing, no device, a device without volume control...: the old way below
            return "stream" if volume.set_percent(target) else ""

        def done(how: str) -> None:
            self.volume_via = how
            if not how:                        # no PipeWire/Pulse stream found: ask the player itself
                self.volume_via = "player"
                self.mpris.set_volume(target / 100.0)

        def fail(exc: BaseException) -> None:
            if isinstance(exc, SpotifyError) and exc.kind == "auth":
                self.account_problem = "Spotify asked you to log in again."
                self.emit("account")
            if volume.set_percent(target):
                self.volume_via = "stream"
            else:
                self.volume_via = "player"
                self.mpris.set_volume(target / 100.0)

        bg(work, done, fail)

    # ================================================================================ lyrics
    def offset_key(self) -> str:
        return lyrics.offset_key(self.track.title, list(self.track.artists))

    def offset_ms(self) -> int:
        try:
            return int(self.cfg["lyrics"]["offsets"].get(self.offset_key(), 0))
        except (TypeError, ValueError):
            return 0

    def nudge_offset(self, delta_ms: int) -> int:
        """Shift this song's lyrics later (+) or earlier (-). Returns the new offset."""
        key = self.offset_key()
        if not self.track.title:
            return 0
        value = max(-OFFSET_LIMIT_MS, min(OFFSET_LIMIT_MS, self.offset_ms() + delta_ms))
        offsets = self.cfg["lyrics"]["offsets"]
        if value == 0:
            offsets.pop(key, None)
        else:
            offsets[key] = value
        self._cfg_save.poke()
        self.emit("lyrics")
        return value

    def lyrics_length_gap(self) -> float:
        """Seconds that the lyrics file's copy of the song is longer (+) or shorter (-) than the song that plays.

        Lyrics from LRCLIB are timed against somebody's copy of the song. When that copy has a different length,
        the lines are usually off by about that much. 0 when the lengths agree, are unknown, or the lyrics came
        from Spicy Lyrics (those are looked up by Spotify's own track id).
        """
        lyr = self.lyrics
        if lyr is None or self.lyrics_status != "ready" or lyr.source != "lrclib" or lyr.kind != "synced" or not lyr.duration:
            return 0.0
        length = self.track.length or self._length_hint
        if not length:
            return 0.0
        gap = lyr.duration - length
        return gap if abs(gap) >= 0.6 else 0.0

    def suggested_offset_ms(self) -> int:
        """The timing nudge that undoes the length difference (assumes the extra or missing time is at the start)."""
        return max(-OFFSET_LIMIT_MS, min(OFFSET_LIMIT_MS, int(round(-self.lyrics_length_gap() * 1000))))

    def reset_offset(self) -> None:
        self.cfg["lyrics"]["offsets"].pop(self.offset_key(), None)
        self._cfg_save.poke()
        self.emit("lyrics")

    def _set_lyrics(self, status: str, value: Optional[lyrics.Lyrics] = None, message: str = "") -> None:
        self.lyrics_status = status
        self.lyrics = value
        self.lyrics_message = message
        self.emit("lyrics")

    def _start_lyrics(self, force: bool = False) -> None:
        self._lgen += 1
        gen = self._lgen
        t = self.track
        if not self.cfg["lyrics"]["enabled"]:
            return self._set_lyrics("off")
        if t.empty or not t.title:
            return self._set_lyrics("idle")
        if t.is_ad:
            return self._set_lyrics("ad")
        self._set_lyrics("loading")
        title, artists, album, length = t.title, list(t.artists), t.album, t.length
        spotify_id = t.spotify_id
        key = spicy.load_key() if self.cfg["lyrics"].get("spicy", True) else ""
        notices: list = []

        def done(result: Optional[lyrics.Lyrics]) -> None:
            for kind, text in notices:                      # a problem with Spicy Lyrics: say so once per kind
                if kind not in self._spicy_told:
                    self._spicy_told.add(kind)
                    self.toast(text, True)
            if gen != self._lgen:
                return
            if result is None or result.kind == "none":
                self._set_lyrics("none")
            else:
                self._set_lyrics("ready", result)

        def fail(exc: BaseException) -> None:
            if gen != self._lgen:
                return
            text = str(exc) if isinstance(exc, lyrics.LyricsError) else "Couldn't look up lyrics."
            self._set_lyrics("error", None, text)

        bg(lambda: lyrics.lookup(title, artists, album, length, force=force, spotify_id=spotify_id,
                                 spicy_key=key, notices=notices), done, fail)

    def spicy_ready(self) -> bool:
        """True if lyrics will be asked from Spicy Lyrics: switched on and a key is saved."""
        return bool(self.cfg["lyrics"].get("spicy", True) and spicy.load_key())

    def spicy_changed(self) -> None:
        """The Spicy Lyrics key was saved or removed: forget which problems were already shown and look again."""
        self._spicy_told.clear()
        self.emit("settings")
        self._start_lyrics()

    def spicy_check(self, key: str, done, fail) -> None:
        """Try a key against the API (on a thread). `done(result)` gets "found" or "unknown song"; `fail(exc)` a SpicyError."""
        sid = self.track.spotify_id
        bg(lambda: spicy.check_key(key, sid), done, fail)

    def reload_lyrics(self) -> None:
        """Look again, ignoring what was cached (the 'try again' button)."""
        self._start_lyrics(force=True)

    def lyrics_matches(self, query: str, done, fail) -> None:
        bg(lambda: lyrics.search_records(query), done, fail)

    def choose_lyrics(self, rec: dict) -> None:
        """Use a hand-picked LRCLIB record for the current song from now on."""
        t = self.track
        self._lgen += 1
        gen = self._lgen
        title, artists, album, length = t.title, list(t.artists), t.album, t.length

        def done(result: lyrics.Lyrics) -> None:
            if gen == self._lgen:
                self._set_lyrics("ready" if result.kind != "none" else "none", result if result.kind != "none" else None)

        bg(lambda: lyrics.pin(title, artists, album, length, rec), done)

    # ============================================================================== cover art
    def _start_art(self, url: str) -> None:
        self._agen += 1
        gen = self._agen
        if not url:
            self._set_art(None, None, None)
            return

        def work():
            path = artcache.fetch_best(url)
            if not path:
                return None
            dom = None
            try:
                small = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 48, 48, False)
                dom = colors.dominant(colors.sample_pixbuf(small))
            except GLib.Error:
                pass
            return path, dom

        def done(result) -> None:
            if gen != self._agen:
                return
            if not result:
                self._set_art(None, None, None)
                return
            path, dom = result
            self._set_art(path, load_texture(path), dom)

        def fail(_exc: BaseException) -> None:
            if gen == self._agen:
                self._set_art(None, None, None)

        bg(work, done, fail)

    def _set_art(self, path: Optional[str], texture: Optional[Gdk.Texture], dom: Optional[colors.RGB]) -> None:
        self.art_path = path
        self.art_texture = texture
        self.tint = colors.tint_for(dom)
        self.accent = colors.accent_for(dom)
        self.emit("art")

    # ================================================================================ playing
    def _check_follow_up(self, track: TrackInfo) -> None:
        """After a local file started from Liked Songs ends (or is skipped), hand playback back to Liked Songs."""
        fu = self._follow_up
        if fu is None:
            return
        if not fu["armed"]:
            if track.ident == fu["ident"]:
                fu["armed"] = True
            return
        if track.empty or track.ident == fu["ident"]:
            return
        self._follow_up = None
        self._continue_follow_up(fu)

    def _continue_follow_up(self, fu: dict) -> None:
        remaining: list[tuple[Track, int]] = fu.get("remaining") or []
        if not remaining:
            return
        key = fu["key"]
        if self.state.shuffle:
            import random
            remaining = list(remaining)
            random.shuffle(remaining)
        first_track, first_index = remaining[0]
        if first_track.is_local and first_track.context_uri:
            next_fu = {"ident": first_track.ident, "armed": False, "key": key, "remaining": remaining[1:]} if len(remaining) > 1 else None
            self.play(context_uri=first_track.context_uri, offset_uri=first_track.uri,
                      offset_position=first_track.position if first_track.position >= 0 else None,
                      cursor=(key, first_index, first_track.ident, None), local=True, follow_up=next_fu)
            return
        uris: list[str] = []
        rows: list[int] = []
        first_ident = ""
        for t, idx in remaining:
            if t.playable and not t.is_local and t.uri.startswith("spotify:track:"):
                if not first_ident:
                    first_ident = t.ident
                uris.append(t.uri)
                rows.append(idx)
                if len(uris) >= 100:
                    break
        if uris:
            self.play(uris=uris, offset_uri=uris[0], cursor=(key, rows[0], first_ident, rows))

    def play(self, context_uri: str | None = None, uris: list[str] | None = None, offset_uri: str | None = None,
             offset_position: int | None = None, cursor: Optional[tuple] = None, local: bool = False,
             follow_up: Optional[dict] = None) -> None:
        """Start a playlist / a list of songs on this computer's Spotify.

        Uses the Web API (exact row inside the playlist, keeps the queue). If Spotify says no because the
        account isn't Premium or there is no device, the local app is asked to open the song instead.
        cursor = (list key, row number, song ident[, play order]): remembered so only that row is marked.
        """
        fallback = "" if local else (offset_uri or context_uri or (uris[0] if uris else ""))
        self.mpris.mark_manual()
        if cursor is not None:
            self.cursor.start(*cursor)
        self._follow_up = follow_up
        if follow_up is not None and self.track.ident == follow_up["ident"]:
            follow_up["armed"] = True

        def work() -> None:
            self.api.play(context_uri=context_uri, uris=uris, offset_uri=offset_uri, offset_position=offset_position)

        def fail(exc: BaseException) -> None:
            self._follow_up = None
            if isinstance(exc, SpotifyError):
                if exc.kind == "auth":
                    self.account_problem = "Spotify asked you to log in again."
                    self.emit("account")
                    self.toast("Spotify needs you to log in again (Settings).", True)
                    return
                if exc.kind in ("premium", "no_device", "forbidden") and fallback and self.mpris.state.available:
                    self.mpris.open_uri(fallback)
                    why = {"premium": "Spotify wouldn't take the command (Premium needed)",
                           "no_device": "No active Spotify device found"}.get(exc.kind, "Spotify refused the command")
                    self.toast(f"{why}, so the app was asked to open it directly.", False)
                    return
                if exc.kind == "no_device":
                    self.toast("Start the Spotify app first, then try again.", True)
                    return
                if local:
                    self.toast("Spotify wouldn't start that local file. It only plays them from the desktop app on the "
                               "computer that has them, with Settings > Local Files on.", True)
                    return
                self.toast(exc.message, True)
                return
            self.toast(str(exc) or "Couldn't start playback.", True)

        bg(work, None, fail)

    def set_shuffle(self, value: bool) -> None:
        self.mpris.set_shuffle(value)
        self._last_shuffle = value
        self.emit("state")
        if self.queue_watching:
            self._queue_poke.poke()

    # ------------------------------------------------------------------------------------- queue
    def watch_queue(self, on: bool) -> None:
        """The Queue page is open (or not): while it is, the list follows the song that plays."""
        self.queue_watching = on
        if on:
            self.refresh_queue()
        else:
            self._queue_poke.cancel()

    def refresh_queue(self) -> None:
        if not self.store.connected:
            self.queue_state, self.queue_current, self.queue_items = "idle", None, []
            self.emit("queue")
            return
        self._queue_gen += 1
        gen = self._queue_gen
        if self.queue_state != "ready":
            self.queue_state = "loading"
            self.emit("queue")

        def done(result) -> None:
            if gen != self._queue_gen:
                return
            self.queue_current, self.queue_items = result
            self.queue_state, self.queue_error = "ready", ""
            self.emit("queue")

        def fail(exc: BaseException) -> None:
            if gen != self._queue_gen:
                return
            self.queue_state = "error"
            self.queue_error = exc.message if isinstance(exc, SpotifyError) else str(exc)
            if isinstance(exc, SpotifyError) and exc.kind == "auth":
                self.account_problem = "Spotify asked you to log in again."
                self.emit("account")
            self.emit("queue")

        bg(self.api.queue, done, fail)

    def skip_ahead(self, places: int) -> None:
        """Play the song `places` ahead in the queue (1 is the next one).

        Uses local MPRIS `Next` calls (~75 ms apart) when the desktop player is available — much faster
        than round-tripping Spotify's Web API per skip and keeps the full playback context intact.
        """
        places = max(1, min(int(places), 50))
        if self._queue_skipping:
            return
        self._queue_skipping = True
        self.mpris.mark_manual()

        if self.mpris.state.available and self.mpris.state.can_next:
            left = [places]

            def step() -> bool:
                if left[0] <= 0 or not self.mpris.state.available:
                    self._queue_skipping = False
                    self._queue_poke.poke()
                    return GLib.SOURCE_REMOVE
                self.mpris.next()
                left[0] -= 1
                if left[0] <= 0:
                    self._queue_skipping = False
                    self._queue_poke.poke()
                    return GLib.SOURCE_REMOVE
                return GLib.SOURCE_CONTINUE

            if step() == GLib.SOURCE_CONTINUE:
                GLib.timeout_add(75, step)
            return

        def work() -> None:
            for n in range(places):
                self.api.skip_next()
                if n + 1 < places:
                    time.sleep(0.05)

        def finish(_result=None) -> None:
            self._queue_skipping = False
            self._queue_poke.poke()

        def fail(exc: BaseException) -> None:
            finish()
            self._queue_failed(exc, "Couldn't skip ahead")

        bg(work, finish, fail)

    def add_to_queue(self, track: Track) -> None:
        """Put a song at the end of the queue (Spotify has no 'play next')."""
        if not track.uri or not track.playable or track.is_local:
            self.toast("Spotify can't queue local files or songs that aren't available.", True)
            return

        def done(_result=None) -> None:
            self.toast(f"Added to the queue: {track.name}", False)
            if self.queue_watching:
                self._queue_poke.poke()

        bg(lambda: self.api.add_to_queue(track.uri), done, lambda exc: self._queue_failed(exc, "Couldn't add it to the queue"))

    def check_saved(self, uri: str, done) -> None:
        """Check whether a Spotify URI (track, album, artist, playlist) is in the user's library."""
        if not uri or not self._api_usable():
            done(None)
            return
        if uri in self.saved_cache:
            done(self.saved_cache[uri])

        def work() -> Optional[bool]:
            res = self.api.library_contains([uri])
            return res[0] if res else None

        def got(val: Optional[bool]) -> None:
            if val is not None:
                self.saved_cache[uri] = val
                self.emit("saved", uri, val)
            done(val)

        bg(work, got, lambda _exc: done(self.saved_cache.get(uri)))

    def toggle_saved(self, uri: str, currently_saved: bool, kind: str = "item", done=None) -> None:
        """Add or remove a Spotify URI from the user's library (kind: 'track' | 'album' | 'artist' | 'playlist')."""
        if not uri or not self.store.connected:
            self.toast("Connect Spotify in Settings first.", True)
            return
        want = not currently_saved

        def work() -> None:
            if want:
                self.api.library_save([uri])
            else:
                self.api.library_remove([uri])

        def ok(_res=None) -> None:
            self.saved_cache[uri] = want
            self.emit("saved", uri, want)
            if kind == "artist":
                self.toast("Following artist." if want else "Unfollowed artist.", False)
            elif kind == "track":
                self.toast("Saved to Liked Songs." if want else "Removed from Liked Songs.", False)
            elif kind == "album":
                self.toast("Added album to your library." if want else "Removed album from your library.", False)
            elif kind == "playlist":
                self.toast("Added playlist to your library." if want else "Removed playlist from your library.", False)
            else:
                self.toast("Added to your library." if want else "Removed from your library.", False)
            if uri.startswith("spotify:track:"):
                if self.library.track_state.get(LIKED) == "ready":
                    self.library.load_tracks(LIKED, force=True)
                else:
                    try:
                        self.library._track_cache_file(LIKED).unlink(missing_ok=True)
                    except OSError:
                        pass
            elif uri.startswith("spotify:playlist:"):
                self.library.load_playlists(force=True)
            if done is not None:
                done(want)

        def fail(exc: BaseException) -> None:
            if isinstance(exc, SpotifyError) and exc.kind in ("auth", "forbidden"):
                self.toast("Library changes need permission — click 'Log in again' in Settings.", True)
            elif isinstance(exc, SpotifyError):
                self.toast(f"Couldn't update library: {exc.message}", True)
            else:
                self.toast("Couldn't update your library.", True)
            if done is not None:
                done(currently_saved)

        bg(work, ok, fail)

    def save_track_uri(self, uri: str, remove: bool = False) -> None:
        """Save (or remove) a track in Liked Songs."""
        if not uri or not uri.startswith("spotify:track:"):
            return
        self.toggle_saved(uri, currently_saved=remove, kind="track")

    def _queue_failed(self, exc: BaseException, what: str) -> None:
        if isinstance(exc, SpotifyError):
            if exc.kind == "auth":
                self.account_problem = "Spotify asked you to log in again."
                self.emit("account")
                self.toast("Spotify needs you to log in again (Settings).", True)
            elif exc.kind == "no_device":
                self.toast("Start the Spotify app first, then try again.", True)
            elif exc.kind == "premium":
                self.toast(f"{what}: the queue needs Spotify Premium.", True)
            else:
                self.toast(f"{what}: {exc.message}", True)
        else:
            self.toast(f"{what}.", True)

    def launch_spotify(self) -> bool:
        """Start the Spotify desktop app (several Arch packagings exist)."""
        for cmd in (["spotify-launcher"], ["spotify"], ["flatpak", "run", "com.spotify.Client"]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                    return True
                except OSError:
                    continue
        self.toast("Couldn't find the Spotify app (tried spotify-launcher, spotify and flatpak).", True)
        return False

    # =============================================================================== account
    def toast(self, text: str, error: bool = False) -> None:
        self.emit("toast", text, error)

    def _on_library_error(self, _lib, kind: str, message: str) -> None:
        if kind == "auth":
            self.account_problem = "Spotify asked you to log in again."
            self.emit("account")

    def begin_login(self, client_id: str, open_url, finished) -> Optional[LoginFlow]:
        """Start the browser login. open_url(url) shows the page; finished(error_text_or_None) is called after.

        Returns the flow (call .cancel() to abort), or None if it could not even start.
        """
        cid = config.clean_id(client_id)
        if not cid:
            finished("Paste the Client ID of your Spotify app first.")
            return None
        self.cfg["spotify"]["client_id"] = cid
        config.save(self.cfg)
        flow = LoginFlow(cid, int(self.cfg["spotify"]["port"]), self.store)
        try:
            flow.bind()
        except AuthError as exc:
            finished(str(exc))
            return None
        open_url(flow.url())

        def work() -> str:
            code = flow.wait()
            flow.finish(code)
            me_id, name = self.api.me()
            self.store.set_user(me_id, name)
            return name

        def done(name: str) -> None:
            self.account_problem = ""
            self.library.reset()
            self.library.load_playlists(force=True)
            self.emit("account")
            finished(None)

        def fail(exc: BaseException) -> None:
            if isinstance(exc, (AuthError, SpotifyError)):
                text = getattr(exc, "message", None) or str(exc)
            else:
                text = str(exc) or "Login failed."
            if text == "cancelled":
                text = "Login cancelled."
            finished(text)

        bg(work, done, fail)
        return flow

    def logout(self) -> None:
        self.store.clear()
        self.account_problem = ""
        self.library.reset()
        self.emit("account")

    # =============================================================================== settings
    def save_config_soon(self) -> None:
        self._cfg_save.poke()

    def set_option(self, section: str, key: str, value) -> None:
        self.cfg[section][key] = value
        self._cfg_save.poke()
        if section == "player":
            self.mpris.set_preference(self.cfg["player"]["name"], self.cfg["player"]["any_player"])
        if section == "lyrics" and key == "enabled":
            self._start_lyrics()
        if section == "library" and key == "locals_in_liked":
            self.library.set_locals_enabled(bool(value))
        if section == "library" and key == "music_folders":
            self.files.forget()                          # look in the new folders, also for the song that plays now
            self._local_arts.clear()
            t = self.track
            if t.is_local and self._key:
                self._find_local_art(t, self._key)
        self.emit("settings")

    @staticmethod
    def has_spotify_app() -> bool:
        return any(shutil.which(c) for c in ("spotify-launcher", "spotify", "flatpak"))
