"""Covers for local files.

Spotify's API gives local files no picture. If the file is a song that Spotify also has, its cover can be
found by searching Spotify for the title and artist (the same login the app already uses): a result counts only
if the title matches and the artist or the album does too, so a wrong cover is rarer than a missing one.
What was found (or not found) is remembered in ~/.cache/glass-player/localart.json.

    Finder(api).request(title, artists, album, done)   done(url) later on the main loop ("" if there is none)
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from typing import Callable, Optional

from gi.repository import GLib

from . import paths
from .spotify_api import Spotify, SpotifyError, Track

KEEP_FOUND = 90 * 86400
KEEP_MISSING = 3 * 86400
PAUSE = 0.25                 # between searches, so a long list of local files doesn't hit Spotify's rate limit
MAX_ENTRIES = 3000

_BRACKETS = re.compile(r"[\(\[\{].*?[\)\]\}]")
_SUFFIX = re.compile(r"\s+-\s+(remaster(ed)?|\d{4}|live|mono|stereo|single version|radio edit|bonus track).*$")
_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$")


def fold(text: str) -> str:
    """Lowercase, no accents, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def clean_title(title: str) -> str:
    """The title without (brackets), '- Remastered 2011', 'feat. someone'."""
    t = _BRACKETS.sub(" ", str(title))
    t = _SUFFIX.sub("", t.casefold())
    t = _FEAT.sub("", t)
    return fold(t)


def first_artist(artists: str) -> str:
    return fold(str(artists).split(",")[0].split("&")[0])


def cache_key(title: str, artists: str) -> str:
    return f"{clean_title(title)}|{first_artist(artists)}"


def best_cover(results: list[Track], title: str, artists: str, album: str = "") -> str:
    """The cover of the first result that is the same song, or ''."""
    want_title = clean_title(title)
    want_artist = first_artist(artists)
    want_album = fold(album)
    if not want_title:
        return ""
    for r in results:
        if not r.image_url or clean_title(r.name) != want_title:
            continue
        have = fold(r.artists)
        if want_artist and (want_artist in have or first_artist(r.artists) in want_artist):
            return r.image_url
        if want_album and fold(r.album) == want_album:
            return r.image_url
    return ""


def queries(title: str, artists: str) -> list[str]:
    t = " ".join(str(title).replace('"', " ").split())
    a = first_artist_raw(artists)
    out = []
    if t and a:
        out.append(f'track:"{t}" artist:"{a}"')
    if t:
        out.append(f"{t} {a}".strip())
    return out


def first_artist_raw(artists: str) -> str:
    return " ".join(str(artists).split(",")[0].replace('"', " ").split())


def _truthy(fn: Callable[[], bool]) -> bool:
    try:
        return bool(fn())
    except Exception:       # noqa: BLE001
        return True


class Finder:
    def __init__(self, api: Spotify) -> None:
        self.api = api
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._queue: list[tuple[str, str, str, str]] = []                    # key, title, artists, album
        self._waiting: dict[str, list[tuple[Callable[[str], None], Optional[Callable[[], bool]]]]] = {}
        self._known: dict[str, dict] = {}
        self._thread: Optional[threading.Thread] = None
        self._dirty = False
        self._loaded = False
        self._path = paths.cache_dir() / "localart.json"      # fixed now, so a late save can't land somewhere else

    # --------------------------------------------------------------------------------- disk
    def _file(self):
        return self._path

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            data = json.loads(self._file().read_text())
            items = data.get("items") if isinstance(data, dict) else None
            if isinstance(items, dict):
                for k, v in items.items():
                    if isinstance(v, dict) and isinstance(v.get("url"), str) and isinstance(v.get("at"), (int, float)):
                        self._known[str(k)] = {"url": v["url"], "at": float(v["at"])}
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        items = dict(sorted(self._known.items(), key=lambda kv: kv[1]["at"], reverse=True)[:MAX_ENTRIES])
        try:
            paths.cache_dir().mkdir(parents=True, exist_ok=True)
            tmp = self._file().with_suffix(".tmp")
            tmp.write_text(json.dumps({"v": 1, "items": items}))
            tmp.replace(self._file())
        except OSError:
            pass

    def _fresh(self, key: str) -> Optional[str]:
        entry = self._known.get(key)
        if entry is None:
            return None
        age = time.time() - entry["at"]
        if age < (KEEP_FOUND if entry["url"] else KEEP_MISSING):
            return entry["url"]
        return None

    # ---------------------------------------------------------------------------------- API
    def cached(self, title: str, artists: str) -> Optional[str]:
        """The cover url if it is already known ('' if known to be missing), else None."""
        with self._lock:
            self._load()
            return self._fresh(cache_key(title, artists))

    def request(self, title: str, artists: str, album: str, done: Callable[[str], None],
                alive: Optional[Callable[[], bool]] = None) -> None:
        key = cache_key(title, artists)
        if not clean_title(title):
            done("")
            return
        with self._lock:
            self._load()
            hit = self._fresh(key)
            if hit is not None:
                known = hit
            else:
                known = None
                if key in self._waiting:
                    self._waiting[key].append((done, alive))
                    return
                self._waiting[key] = [(done, alive)]
                self._queue.append((key, title, artists, album))
                if self._thread is None or not self._thread.is_alive():
                    self._thread = threading.Thread(target=self._run, daemon=True, name="gp-localart")
                    self._thread.start()
                self._wake.notify()
        if known is not None:
            done(known)

    def search(self, title: str, artists: str, album: str) -> str:
        """The blocking part: ask Spotify. Raises SpotifyError on trouble (nothing is remembered then)."""
        for q in queries(title, artists):
            rows, _total = self.api.search_tracks(q)
            url = best_cover(rows, title, artists, album)
            if url:
                return url
        return ""

    # ---------------------------------------------------------------------------- worker
    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._wake.wait(timeout=5.0)
                    if not self._queue:
                        self._save()
                        self._thread = None
                        return
                key, title, artists, album = self._queue.pop(0)
                if not any(a is None or _truthy(a) for _d, a in self._waiting.get(key, [])):
                    self._waiting.pop(key, None)        # everyone who asked has moved on: don't search
                    continue
            try:
                url = self.search(title, artists, album)
                remember = True
            except SpotifyError as exc:
                url, remember = "", False
                if exc.kind == "rate":
                    time.sleep(min(exc.retry_after or 2.0, 5.0))
            except Exception:       # noqa: BLE001 - a lookup must never take the app down
                url, remember = "", False
            with self._lock:
                if remember:
                    self._known[key] = {"url": url, "at": time.time()}
                    self._dirty = True
                callbacks = self._waiting.pop(key, [])
            for cb, _alive in callbacks:
                GLib.idle_add(lambda cb=cb, u=url: (cb(u), GLib.SOURCE_REMOVE)[1])
            time.sleep(PAUSE)
