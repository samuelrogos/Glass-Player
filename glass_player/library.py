"""Your Spotify playlists and their songs, loaded in the background page by page.

No GTK widgets in here: the windows listen to the signals and read the lists.

    playlists      the playlist list (or its state) changed
    tracks (key)   songs of one list changed; key is a playlist id, or LIKED
    error (kind, message)   something Spotify refused; kind is SpotifyError.kind

Liked Songs (the saved songs) never contain local files, and Spotify's API has no "Local Files" list either.
So when Liked Songs is opened, every playlist of yours is scanned once for local files (cached on disk, and a
playlist whose snapshot didn't change isn't read again) and the files found are added at the end of the list.
Each one remembers the playlist it was found in, because Spotify can only play a local file from there.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Callable, Optional

from gi.repository import GLib, GObject

from . import paths
from .spotify_api import Playlist, Spotify, SpotifyError, Track
from .spotify_auth import TokenStore

LIKED = "liked"
SEARCH = "search"            # the results of the search box, shown like any other list of songs
SEARCH_MAX = 100             # how many results one search loads at most (ten at a time)
LOCALS_PAUSE = 0.15          # seconds between two playlists when looking for local files (Spotify's rate limit)


class Library(GObject.Object):
    __gsignals__ = {
        "playlists": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "tracks": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
    }

    def __init__(self, api: Spotify, store: TokenStore):
        super().__init__()
        self.api = api
        self.store = store
        self.playlists: list[Playlist] = []
        self.playlists_state = "idle"          # idle | loading | ready | error
        self.tracks: dict[str, list[Track]] = {}
        self.totals: dict[str, int] = {}
        self.track_state: dict[str, str] = {}  # idle | loading | ready | error | unreadable
        self.track_error: dict[str, str] = {}
        self._pgen = 0
        self._tgen: dict[str, int] = {}
        self.search_query = ""
        self._search_offset = 0
        self.locals_enabled = True
        self.locals_state = "idle"             # idle | loading | ready | error
        self.locals: dict[str, list[Track]] = {}   # playlist id -> its local files
        self._lgen = 0
        self._locals_wanted = False

    # ------------------------------------------------------------------------------- helpers
    def reset(self) -> None:
        """Forget everything (logout)."""
        self._pgen += 1
        self._tgen.clear()
        self.playlists = []
        self.playlists_state = "idle"
        self.tracks.clear()
        self.totals.clear()
        self.track_state.clear()
        self.track_error.clear()
        self._lgen += 1
        self.locals.clear()
        self.locals_state = "idle"
        self._locals_wanted = False
        self.search_query = ""
        self._search_offset = 0
        self.emit("playlists")

    def idents(self, key: str) -> list[str]:
        """The song ident of every row of list `key`, in the list's own order."""
        return [t.ident for t in self.tracks.get(key, [])]

    def find(self, ident: str) -> Optional[Track]:
        """Any loaded song with this ident (a song's length, cover... when the player doesn't give them)."""
        if not ident:
            return None
        for rows in list(self.tracks.values()) + list(self.locals.values()):
            for t in rows:
                if t.ident == ident:
                    return t
        return None

    def playlist(self, playlist_id: str) -> Optional[Playlist]:
        return next((p for p in self.playlists if p.id == playlist_id), None)

    def _stream(self, work: Callable[[Callable[[object], None]], None], on_item: Callable[[object], None],
                on_done: Callable[[Optional[BaseException]], None]) -> None:
        """Run work(push) on a thread; every push(x) arrives as on_item(x) on the main loop, then on_done(error|None)."""

        def push(item: object) -> None:
            GLib.idle_add(lambda: (on_item(item), GLib.SOURCE_REMOVE)[1], priority=GLib.PRIORITY_DEFAULT)

        def run() -> None:
            error: Optional[BaseException] = None
            try:
                work(push)
            except BaseException as exc:    # noqa: BLE001
                error = exc
            GLib.idle_add(lambda: (on_done(error), GLib.SOURCE_REMOVE)[1], priority=GLib.PRIORITY_DEFAULT)

        threading.Thread(target=run, daemon=True, name="gp-library").start()

    def _report(self, exc: BaseException) -> str:
        if isinstance(exc, SpotifyError):
            self.emit("error", exc.kind, exc.message)
            return exc.message
        self.emit("error", "other", str(exc))
        return str(exc)

    # ---------------------------------------------------------------------------- playlists
    def load_playlists(self, force: bool = False) -> None:
        if not self.store.connected:
            return
        if self.playlists_state == "loading" or (self.playlists_state == "ready" and not force):
            return
        self._pgen += 1
        gen = self._pgen
        self.playlists_state = "loading"
        fresh: list[Playlist] = []
        self.emit("playlists")

        def work(push) -> None:
            me_id = self.store.user_id
            if not me_id:
                me_id, name = self.api.me()
                self.store.set_user(me_id, name)
            for page in self.api.playlists(me_id):
                push(page)

        def on_page(page) -> None:
            if gen != self._pgen:
                return
            fresh.extend(page)
            self.playlists = list(fresh)
            self.emit("playlists")

        def on_done(exc) -> None:
            if gen != self._pgen:
                return
            if exc is not None:
                self.playlists_state = "error"
                self._report(exc)
            else:
                self.playlists_state = "ready"
            self.emit("playlists")
            if exc is None and self._locals_wanted:
                self._start_locals()

        self._stream(work, on_page, on_done)

    # ------------------------------------------------------------------------------- songs
    def load_tracks(self, key: str, force: bool = False) -> None:
        """key: a playlist id, or LIKED for Liked Songs."""
        if key == SEARCH:
            return                                   # searches are started with search(), not loaded
        if key == LIKED:
            self.want_locals(force)
        state = self.track_state.get(key, "idle")
        if state == "loading" or (state in ("ready", "unreadable") and not force):
            return
        if not self.store.connected:
            return
        if key != LIKED:
            pl = self.playlist(key)
            if pl is not None and not pl.readable:
                self.track_state[key] = "unreadable"
                self.tracks[key] = []
                self.emit("tracks", key)
                return
        gen = self._tgen.get(key, 0) + 1
        self._tgen[key] = gen
        self.track_state[key] = "loading"
        self.track_error.pop(key, None)
        collected: list[Track] = []
        self.tracks[key] = collected
        self.emit("tracks", key)

        def work(push) -> None:
            source = self.api.saved_tracks() if key == LIKED else self.api.playlist_tracks(key)
            for rows, total in source:
                push((rows, total))

        def on_page(item) -> None:
            if gen != self._tgen.get(key):
                return
            rows, total = item
            collected.extend(rows)
            self.totals[key] = max(total, len(collected))
            self.emit("tracks", key)

        def on_done(exc) -> None:
            if gen != self._tgen.get(key):
                return
            if exc is not None:
                self.track_state[key] = "error"
                self.track_error[key] = self._report(exc)
            else:
                self.track_state[key] = "ready"
                if key == LIKED:
                    self._merge_locals()
                else:
                    self._note_locals(key)
            self.emit("tracks", key)

        self._stream(work, on_page, on_done)

    # ------------------------------------------------------------------------------------ search
    def search(self, query: str) -> None:
        """Search all of Spotify for songs; the first page lands in tracks[SEARCH], more with search_more()."""
        query = " ".join(query.split())[:200]
        gen = self._tgen.get(SEARCH, 0) + 1
        self._tgen[SEARCH] = gen
        self.search_query = query
        self.track_error.pop(SEARCH, None)
        collected: list[Track] = []
        self.tracks[SEARCH] = collected
        self.totals[SEARCH] = 0
        if not query or not self.store.connected:
            self.track_state[SEARCH] = "idle"
            self.emit("tracks", SEARCH)
            return
        self.track_state[SEARCH] = "loading"
        self.emit("tracks", SEARCH)
        self._search_page(gen, query, 0, collected)

    def search_more(self) -> None:
        """The next ten results (when there are more, and one search never loads more than SEARCH_MAX)."""
        rows = self.tracks.get(SEARCH, [])
        if self.track_state.get(SEARCH) != "ready" or not self.search_query:
            return
        if len(rows) >= min(self.totals.get(SEARCH, 0), SEARCH_MAX):
            return
        self.track_state[SEARCH] = "loading"
        self.emit("tracks", SEARCH)
        self._search_page(self._tgen.get(SEARCH, 0), self.search_query, self._search_offset, rows)

    def _search_page(self, gen: int, query: str, offset: int, collected: list[Track]) -> None:
        def work(push) -> None:
            push(self.api.search_tracks(query, offset))

        def on_page(item) -> None:
            if gen != self._tgen.get(SEARCH):
                return
            rows, total = item
            have = {t.uri for t in collected}
            collected.extend(t for t in rows if t.uri not in have)
            self._search_offset = offset + max(len(rows), 1) if rows else offset
            self.totals[SEARCH] = max(len(collected), min(total, SEARCH_MAX))
            if not rows:                              # nothing more: stop asking
                self.totals[SEARCH] = len(collected)

        def on_done(exc) -> None:
            if gen != self._tgen.get(SEARCH):
                return
            if exc is not None:
                self.track_state[SEARCH] = "error"
                self.track_error[SEARCH] = self._report(exc)
            else:
                self.track_state[SEARCH] = "ready"
            self.emit("tracks", SEARCH)

        self._stream(work, on_page, on_done)

    # ------------------------------------------------------------------------------ local files
    def set_locals_enabled(self, on: bool) -> None:
        self.locals_enabled = bool(on)
        rows = self.tracks.get(LIKED)
        if not on:
            self._lgen += 1
            self._locals_wanted = False
            if self.locals_state == "loading":
                self.locals_state = "idle"
            if rows is not None and any(t.is_local for t in rows):
                self.tracks[LIKED] = [t for t in rows if not t.is_local]
            self.emit("tracks", LIKED)
        elif rows is not None:
            self.want_locals()

    def want_locals(self, force: bool = False) -> None:
        """Liked Songs is being shown: make sure the local files of your playlists are in it."""
        if not self.locals_enabled or not self.store.connected:
            return
        self._locals_wanted = True
        if self.playlists_state == "idle":
            self.load_playlists()
            return
        if self.playlists_state == "ready":
            self._start_locals(force)

    def _local_rows(self, pl: Playlist, rows: list[Track]) -> list[Track]:
        out = []
        for t in rows:
            if t.is_local and t.name:
                t.context_uri, t.context_name = pl.uri, pl.name
                out.append(t)
        return out

    def _note_locals(self, key: str) -> None:
        """A playlist was loaded in full anyway: remember its local files without asking Spotify again."""
        pl = self.playlist(key)
        if pl is None or not self.locals_enabled:
            return
        found = self._local_rows(pl, self.tracks.get(key, []))
        if found or key in self.locals:
            self.locals[key] = found
            self._merge_locals()

    def _merge_locals(self) -> None:
        """Add the local files at the end of the loaded Liked Songs (never in the middle: the list only grows)."""
        rows = self.tracks.get(LIKED)
        if rows is None or self.track_state.get(LIKED) != "ready" or not self.locals_enabled:
            return
        seen = {t.ident for t in rows if t.is_local}
        fresh: list[Track] = []
        for pl in self.playlists:
            for t in self.locals.get(pl.id, []):
                if t.ident not in seen:
                    seen.add(t.ident)
                    fresh.append(t)
        if fresh:
            rows.extend(fresh)
            self.totals[LIKED] = max(self.totals.get(LIKED, 0), len(rows))
            self.emit("tracks", LIKED)

    def _drop_gone_locals(self) -> None:
        rows = self.tracks.get(LIKED)
        if rows is None:
            return
        current = {t.ident for lst in self.locals.values() for t in lst}
        if any(t.is_local and t.ident not in current for t in rows):
            self.tracks[LIKED] = [t for t in rows if not t.is_local or t.ident in current]

    @staticmethod
    def _cache_file():
        return paths.cache_dir() / "locals.json"

    def _read_cache(self) -> dict:
        try:
            data = json.loads(self._cache_file().read_text())
            lists = data.get("lists") if isinstance(data, dict) else None
            return lists if isinstance(lists, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_cache(self, lists: dict) -> None:
        try:
            paths.cache_dir().mkdir(parents=True, exist_ok=True)
            tmp = self._cache_file().with_suffix(".tmp")
            tmp.write_text(json.dumps({"v": 1, "lists": lists}))
            tmp.replace(self._cache_file())
        except OSError:
            pass

    @staticmethod
    def _from_cache(pl: Playlist, entry: dict) -> Optional[list[Track]]:
        if not pl.snapshot or not isinstance(entry, dict) or entry.get("snap") != pl.snapshot:
            return None
        out: list[Track] = []
        for r in entry.get("rows", []):
            if isinstance(r, dict) and isinstance(r.get("uri"), str) and isinstance(r.get("name"), str):
                out.append(Track(
                    uri=r["uri"], name=r["name"], artists=str(r.get("artists") or ""), album=str(r.get("album") or ""),
                    duration_ms=int(r.get("duration_ms") or 0), added_at=str(r.get("added_at") or ""), is_local=True,
                    position=int(r.get("position", -1)), playable=bool(r.get("playable", True))))
        return out

    @staticmethod
    def _to_cache(pl: Playlist, rows: list[Track]) -> dict:
        return {"snap": pl.snapshot, "rows": [
            {"uri": t.uri, "name": t.name, "artists": t.artists, "album": t.album, "duration_ms": t.duration_ms,
             "added_at": t.added_at, "position": t.position, "playable": t.playable} for t in rows]}

    def _start_locals(self, force: bool = False) -> None:
        if not self.locals_enabled or not self.store.connected:
            return
        if self.locals_state == "loading" or (self.locals_state == "ready" and not force):
            self._merge_locals()
            return
        self._lgen += 1
        gen = self._lgen
        self.locals_state = "loading"
        todo: list[Playlist] = []
        for pl in self.playlists:
            if not pl.readable or pl.total == 0:
                continue
            if self.track_state.get(pl.id) == "ready" and not force:
                self.locals[pl.id] = self._local_rows(pl, self.tracks.get(pl.id, []))
            else:
                todo.append(pl)
        self._merge_locals()
        self.emit("tracks", LIKED)
        found: dict[str, list[Track]] = {}

        def work(push) -> None:
            cache = self._read_cache()
            out = dict(cache) if not force else {}
            for n, pl in enumerate(todo):
                rows = None if force else self._from_cache(pl, cache.get(pl.id))
                if rows is None:
                    rows = []
                    for page, _total in self.api.playlist_tracks(pl.id):
                        rows.extend(page)
                    rows = [t for t in rows if t.is_local and t.name]
                    time.sleep(LOCALS_PAUSE)
                out[pl.id] = self._to_cache(pl, rows)
                push((pl, rows))
            keep = {p.id for p in self.playlists}
            self._write_cache({k: v for k, v in out.items() if k in keep})

        def on_item(item) -> None:
            if gen != self._lgen:
                return
            pl, rows = item
            found[pl.id] = self._local_rows(pl, rows)
            self.locals[pl.id] = found[pl.id]
            self._merge_locals()

        def on_done(exc) -> None:
            if gen != self._lgen:
                return
            if exc is not None:
                self.locals_state = "error"
                self._report(exc)
            else:
                self.locals_state = "ready"
                for pid in [k for k in self.locals if self.playlist(k) is None]:
                    self.locals.pop(pid)
                self._drop_gone_locals()
                self._merge_locals()
            self.emit("tracks", LIKED)

        self._stream(work, on_item, on_done)


def window_uris(tracks: list[Track], index: int, size: int = 100) -> list[str]:
    """The URIs to send to Spotify when you double-click song `index` of a list that has no playlist context.

    Spotify takes a limited number of URIs per request, so we send a window that starts at the song.
    Unplayable rows (local files, removed songs) are skipped.
    """
    picked = [t.uri for t in tracks[index:] if t.playable and t.uri.startswith("spotify:track:")]
    return picked[:size]
