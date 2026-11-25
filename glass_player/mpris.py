"""Control a media player over MPRIS, the D-Bus interface Spotify's desktop client (and most players) offer.

No dependencies beyond GLib/Gio. The player is found by name (org.mpris.MediaPlayer2.spotify by default),
its state is kept in sync through D-Bus signals, and the playback position is interpolated locally and
re-synced now and then, because MPRIS players only report it when asked.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from gi.repository import Gio, GLib, GObject

from .playcursor import local_ident

PREFIX = "org.mpris.MediaPlayer2."
OBJECT_PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPS = "org.freedesktop.DBus.Properties"
DRIFT = 0.20         # seconds of disagreement before the interpolated position is replaced by a fresh read
POLL_SECONDS = 1


@dataclass(frozen=True)
class TrackInfo:
    trackid: str = ""
    title: str = ""
    artists: tuple[str, ...] = ()
    album: str = ""
    art_url: str = ""
    length: float = 0.0          # seconds
    url: str = ""

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)

    @property
    def key(self) -> str:
        """Same song, same key. (Spotify's track id alone changes with ads in between, titles don't.)"""
        return self.trackid or f"{self.title}|{self.artist}|{self.album}"

    @property
    def empty(self) -> bool:
        return not (self.title or self.trackid)

    @property
    def is_ad(self) -> bool:
        """Spotify plays ads through the same interface: no lyrics, no cover tint, nothing to look up."""
        return "/com/spotify/ad/" in self.trackid or self.url.startswith("spotify:ad:") or "open.spotify.com/ad" in self.url

    @property
    def is_local(self) -> bool:
        """A file from this computer that Spotify plays (it has no Spotify id)."""
        return ("/com/spotify/local/" in self.trackid or self.url.startswith("spotify:local:")
                or "spotify:local:" in self.trackid)

    @property
    def ident(self) -> str:
        """The Spotify id, or (for a local file, which has none) title + first artist. Same as Track.ident."""
        sid = self.spotify_id
        if sid:
            return sid
        if self.is_local:
            return local_ident(self.title, self.artist)
        return ""

    @property
    def spotify_id(self) -> str:
        """The bare Spotify track id (from MPRIS' /com/spotify/track/<id> or the open.spotify.com url), or ''."""
        for src in (self.trackid, self.url):
            for marker in ("/com/spotify/track/", "open.spotify.com/track/", "spotify:track:"):
                if marker in src:
                    return src.split(marker, 1)[1].split("?")[0].split("/")[0]
        return ""


@dataclass
class PlayerState:
    available: bool = False
    bus_name: str = ""
    status: str = "Stopped"                  # Playing | Paused | Stopped
    track: TrackInfo = field(default_factory=TrackInfo)
    shuffle: Optional[bool] = None
    loop: str = "None"                       # None | Track | Playlist
    volume: Optional[float] = None           # 0.0 .. 1.0
    can_next: bool = True
    can_prev: bool = True
    can_seek: bool = True
    can_control: bool = True

    @property
    def playing(self) -> bool:
        return self.status == "Playing"


def parse_metadata(meta: Any) -> TrackInfo:
    """xesam / mpris metadata (already unpacked to Python types) -> TrackInfo."""
    if not isinstance(meta, dict):
        return TrackInfo()
    artist = meta.get("xesam:artist", [])
    if isinstance(artist, str):
        artist = [artist]
    artists = tuple(str(a) for a in artist if a)
    try:
        length = float(meta.get("mpris:length") or 0) / 1_000_000.0
    except (TypeError, ValueError):
        length = 0.0
    return TrackInfo(
        trackid=str(meta.get("mpris:trackid") or ""),
        title=str(meta.get("xesam:title") or ""),
        artists=artists,
        album=str(meta.get("xesam:album") or ""),
        art_url=str(meta.get("mpris:artUrl") or ""),
        length=length,
        url=str(meta.get("xesam:url") or ""),
    )


def choose_player(names: list[str], preferred: str, any_player: bool) -> Optional[str]:
    """Pick the bus name to control from the MPRIS names that are on the bus."""
    mpris = sorted(n for n in names if n.startswith(PREFIX))
    wanted = PREFIX + preferred
    for n in mpris:
        if n == wanted or n.startswith(wanted + "."):
            return n
    return mpris[0] if (any_player and mpris) else None


class Mpris(GObject.Object):
    """Signals: `changed` (state, track, status, ... may have changed), `seeked` (position in seconds)."""

    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "seeked": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
    }

    def __init__(self, preferred: str = "spotify", any_player: bool = False):
        super().__init__()
        self.preferred = preferred
        self.any_player = any_player
        self.state = PlayerState()
        self._conn: Optional[Gio.DBusConnection] = None
        self._name = ""
        self._subs: list[int] = []
        self._names_sub = 0
        self._pos = 0.0
        self._stamp = time.monotonic()
        self._poll_id = 0
        self._resync_ids: list[int] = []
        self._track_t0 = 0.0
        self.last_track_pos = 0.0
        self.last_track_length = 0.0
        self._manual_until = 0.0

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        Gio.bus_get(Gio.BusType.SESSION, None, self._on_bus)

    def _on_bus(self, _src, res) -> None:
        try:
            self._conn = Gio.bus_get_finish(res)
        except GLib.Error:
            return                              # no session bus: the app shows "player not found"
        self._names_sub = self._conn.signal_subscribe(
            "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus",
            None, Gio.DBusSignalFlags.NONE, self._on_name_owner)
        self._conn.call(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", None,
            GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE, 2000, None, self._on_names)

    def stop(self) -> None:
        self._detach(emit=False)
        if self._conn and self._names_sub:
            self._conn.signal_unsubscribe(self._names_sub)
            self._names_sub = 0

    def set_preference(self, preferred: str, any_player: bool) -> None:
        self.preferred, self.any_player = preferred, any_player
        if self._conn:
            self._conn.call(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", None,
                GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE, 2000, None, self._on_names)

    # ------------------------------------------------------------------ discovery
    def _on_names(self, src, res) -> None:
        try:
            names = list(src.call_finish(res).unpack()[0])
        except GLib.Error:
            return
        target = choose_player(names, self.preferred, self.any_player)
        if target == self._name:
            return
        if self._name:
            self._detach(emit=False)
        if target:
            self._attach(target)
        else:
            self.emit("changed")

    def _on_name_owner(self, _conn, _sender, _path, _iface, _signal, params, *_rest) -> None:
        name, _old, new = params.unpack()
        if not name.startswith(PREFIX):
            return
        if name == self._name and not new:
            self._detach(emit=True)       # the player quit
        self._rescan()                    # a player appeared or vanished: _on_names decides what to control

    def _rescan(self) -> None:
        if self._conn:
            self._conn.call(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", None,
                GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE, 2000, None, self._on_names)

    def _attach(self, name: str) -> None:
        assert self._conn is not None
        self._name = name
        self.state = PlayerState(available=True, bus_name=name)
        self._subs = [
            self._conn.signal_subscribe(name, PROPS, "PropertiesChanged", OBJECT_PATH, None,
                                        Gio.DBusSignalFlags.NONE, self._on_props_changed),
            self._conn.signal_subscribe(name, PLAYER, "Seeked", OBJECT_PATH, None,
                                        Gio.DBusSignalFlags.NONE, self._on_seeked),
        ]
        self._conn.call(
            name, OBJECT_PATH, PROPS, "GetAll", GLib.Variant("(s)", (PLAYER,)), GLib.VariantType("(a{sv})"),
            Gio.DBusCallFlags.NONE, 2500, None, self._on_all_props)
        if not self._poll_id:
            self._poll_id = GLib.timeout_add_seconds(POLL_SECONDS, self._poll)

    def _detach(self, emit: bool) -> None:
        if self._conn:
            for sid in self._subs:
                self._conn.signal_unsubscribe(sid)
        self._subs = []
        self._name = ""
        self.state = PlayerState()
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0
        self._cancel_resync()
        if emit:
            self.emit("changed")

    def _cancel_resync(self) -> None:
        for rid in self._resync_ids:
            GLib.source_remove(rid)
        self._resync_ids.clear()

    def _schedule_resync(self) -> None:
        """Re-read Position several times right after a track change or resume, so buffering holds the clock at 0."""
        self._cancel_resync()
        for delay_ms in (250, 550, 900, 1400, 2000):
            holder = [0]

            def fire(h=holder) -> bool:
                if h[0] in self._resync_ids:
                    self._resync_ids.remove(h[0])
                self._read_position(event=True)
                return GLib.SOURCE_REMOVE

            holder[0] = GLib.timeout_add(delay_ms, fire)
            self._resync_ids.append(holder[0])

    # ----------------------------------------------------------------- properties
    def _on_all_props(self, src, res) -> None:
        try:
            props = src.call_finish(res).unpack()[0]
        except GLib.Error:
            return
        self._apply(props)
        self._read_position(event=True)

    def _on_props_changed(self, _conn, _sender, _path, _iface, _signal, params, *_rest) -> None:
        iface, changed, _invalid = params.unpack()
        if iface != PLAYER:
            return
        old_key = self.state.track.key
        was_playing = self.state.playing
        self._apply(changed)
        self._read_position(event=True)
        if self.state.track.key != old_key or (self.state.playing and not was_playing):
            self._schedule_resync()

    def _apply(self, props: dict) -> None:
        s = self.state
        if "PlaybackStatus" in props:
            new_status = str(props["PlaybackStatus"])
            if s.playing and new_status != "Playing":
                self._set_position(self.position())
            s.status = new_status
        if "Metadata" in props:
            new_track = parse_metadata(props["Metadata"])
            if new_track.key != s.track.key:
                self.last_track_pos = self.position()
                self.last_track_length = s.track.length
                self._set_position(0.0)
                self._track_t0 = time.monotonic()
            s.track = new_track
        if "Shuffle" in props:
            s.shuffle = bool(props["Shuffle"])
        if "LoopStatus" in props:
            s.loop = str(props["LoopStatus"])
        if "Volume" in props:
            try:
                s.volume = max(0.0, float(props["Volume"]))
            except (TypeError, ValueError):
                pass
        for prop, attr in (("CanGoNext", "can_next"), ("CanGoPrevious", "can_prev"),
                           ("CanSeek", "can_seek"), ("CanControl", "can_control")):
            if prop in props:
                setattr(s, attr, bool(props[prop]))
        self.emit("changed")

    # ------------------------------------------------------------------- position
    def position(self) -> float:
        """The playback position right now, in seconds."""
        if self.state.playing:
            return self._pos + (time.monotonic() - self._stamp)
        return self._pos

    def _set_position(self, seconds: float) -> None:
        self._pos = max(0.0, seconds)
        self._stamp = time.monotonic()

    def _poll(self) -> bool:
        if self._name and self.state.playing:
            self._read_position(event=False)
        return GLib.SOURCE_CONTINUE

    def _read_position(self, event: bool) -> None:
        if not (self._conn and self._name):
            return
        name = self._name
        track_key = self.state.track.key

        def done(src, res):
            if name != self._name or track_key != self.state.track.key:
                return
            try:
                value = src.call_finish(res).unpack()[0]
                pos = float(value) / 1_000_000.0
            except (GLib.Error, TypeError, ValueError):
                return
            # Right after a track change, Spotify can briefly report the previous song's ending position.
            if time.monotonic() - self._track_t0 < 1.0 and pos > 5.0 and self._pos < 2.0:
                return
            if event or not self.state.playing or abs(pos - self.position()) > DRIFT:
                self._set_position(pos)

        self._conn.call(
            name, OBJECT_PATH, PROPS, "Get", GLib.Variant("(ss)", (PLAYER, "Position")), GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE, 1500, None, done)

    def read_position(self, callback: Callable[[Optional[float]], None]) -> None:
        """Ask the player where it is right now (seconds, or None if it doesn't say). Doesn't touch our own clock."""
        if not (self._conn and self._name):
            callback(None)
            return
        name = self._name

        def done(src, res):
            try:
                value = float(src.call_finish(res).unpack()[0]) / 1_000_000.0
            except (GLib.Error, TypeError, ValueError):
                callback(None)
                return
            callback(value if name == self._name else None)

        self._conn.call(
            name, OBJECT_PATH, PROPS, "Get", GLib.Variant("(ss)", (PLAYER, "Position")), GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE, 1500, None, done)

    def _on_seeked(self, _conn, _sender, _path, _iface, _signal, params, *_rest) -> None:
        try:
            pos = float(params.unpack()[0]) / 1_000_000.0
        except (TypeError, ValueError, IndexError):
            return
        self._set_position(pos)
        self.emit("seeked", pos)

    # ------------------------------------------------------------------- commands
    def _call(self, method: str, params: Optional[GLib.Variant] = None, done: Optional[Callable] = None) -> None:
        if not (self._conn and self._name):
            return

        def finished(src, res):
            try:
                src.call_finish(res)
            except GLib.Error as exc:
                if done:
                    done(exc)
                return
            if done:
                done(None)

        self._conn.call(self._name, OBJECT_PATH, PLAYER, method, params, None,
                        Gio.DBusCallFlags.NONE, 2500, None, finished)

    def play_pause(self) -> None:
        self._call("PlayPause")

    def play(self) -> None:
        self._call("Play")

    def pause(self) -> None:
        self._call("Pause")

    def mark_manual(self) -> None:
        """Remember that the user just skipped or started a song manually (not a gapless auto-advance)."""
        self._manual_until = time.monotonic() + 2.5

    def was_manual(self) -> bool:
        return time.monotonic() < self._manual_until

    def next(self) -> None:
        self.mark_manual()
        self._call("Next")

    def previous(self) -> None:
        self.mark_manual()
        self._call("Previous")

    def seek_to(self, seconds: float) -> None:
        """Jump to a position. SetPosition when the player gave us a track id, relative Seek otherwise."""
        seconds = max(0.0, seconds)
        length = self.state.track.length
        if length:
            seconds = min(seconds, max(0.0, length - 0.2))
        tid = self.state.track.trackid
        if tid.startswith("/"):
            self._set_position(seconds)       # feels instant; the Seeked signal corrects it if needed
            self._call("SetPosition", GLib.Variant("(ox)", (tid, int(seconds * 1_000_000))))
        else:
            self.seek_by(seconds - self.position())

    def seek_by(self, delta: float) -> None:
        target = max(0.0, self.position() + delta)
        self._set_position(target)
        self._call("Seek", GLib.Variant("(x)", (int(delta * 1_000_000),)))

    def open_uri(self, uri: str) -> None:
        self.mark_manual()
        self._call("OpenUri", GLib.Variant("(s)", (uri,)))

    def _set_prop(self, name: str, value: GLib.Variant) -> None:
        self._call_props("Set", GLib.Variant("(ssv)", (PLAYER, name, value)))

    def _call_props(self, method: str, params: GLib.Variant) -> None:
        if not (self._conn and self._name):
            return

        def finished(src, res):
            try:
                src.call_finish(res)
            except GLib.Error:
                pass                          # a player that refuses to set it just keeps its own value

        self._conn.call(self._name, OBJECT_PATH, PROPS, method, params, None,
                        Gio.DBusCallFlags.NONE, 2500, None, finished)

    def set_shuffle(self, value: bool) -> None:
        self.state.shuffle = value
        self._set_prop("Shuffle", GLib.Variant("b", value))

    def set_loop(self, value: str) -> None:
        self.state.loop = value
        self._set_prop("LoopStatus", GLib.Variant("s", value))

    def set_volume(self, value: float) -> None:
        self.state.volume = value
        self._set_prop("Volume", GLib.Variant("d", max(0.0, min(1.0, value))))

    def cycle_loop(self) -> str:
        nxt = {"None": "Playlist", "Playlist": "Track", "Track": "None"}.get(self.state.loop, "None")
        self.set_loop(nxt)
        return nxt
