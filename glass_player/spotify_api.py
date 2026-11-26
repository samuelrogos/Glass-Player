"""The parts of the Spotify Web API that Glass Player uses.

Spotify's Development Mode (February 2026) keeps exactly what is needed here: your own playlists
(GET /me/playlists), the tracks inside the ones you own or collaborate on (GET /playlists/{id}/items),
Liked Songs (GET /me/tracks) and the Player endpoints (play, devices). Playlists you only follow are not
readable by apps in that mode, but they can still be *played*. Playback commands need Premium.
The response parsers accept the old field names (`tracks`/`track`) and the new ones (`items`/`item`).
"""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterator, Optional

from . import USER_AGENT
from .playcursor import track_ident
from .spotify_auth import AuthError, TokenStore

PAGE = 50
MAX_ITEMS = 5000            # per list, so a 20,000 song library can't hang the app

def api_url() -> str:
    return os.environ.get("GLASS_SPOTIFY_API_URL", "https://api.spotify.com/v1").rstrip("/")

class SpotifyError(Exception):
    """kind: auth | forbidden | premium | no_device | rate | network | not_found | other"""

    def __init__(self, kind: str, message: str, status: int = 0, retry_after: float = 0.0):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status = status
        self.retry_after = retry_after

@dataclass
class Playlist:
    id: str
    name: str
    uri: str
    owner_id: str = ""
    owner_name: str = ""
    image_url: str = ""
    total: Optional[int] = None
    readable: bool = True          # False: Spotify won't hand this app the track list (not yours)
    snapshot: str = ""             # changes whenever the playlist's songs change (lets us skip unchanged lists)

@dataclass
class Track:
    uri: str
    name: str
    artists: str = ""
    album: str = ""
    duration_ms: int = 0
    image_url: str = ""
    playable: bool = True
    added_at: str = ""            # ISO 8601, when it was added to this playlist / to Liked Songs
    is_local: bool = False        # a file from this computer that Spotify lists in the playlist
    position: int = -1            # place inside the playlist, counting every row (what Spotify's offset means)
    context_uri: str = ""         # set on a local file found in a playlist and shown elsewhere: play it from there
    context_name: str = ""        # …and the name of that playlist
    album_id: str = ""            # Spotify album id (for opening Album view)
    artist_ids: tuple[tuple[str, str], ...] = ()   # ((artist_id, artist_name), ...) for opening Artist view

    @property
    def ident(self) -> str:
        """What 'is this the song that is playing?' compares: the Spotify id, or title + artist for local files."""
        return track_ident(self.uri, self.name, self.artists)


@dataclass
class Album:
    id: str
    name: str
    uri: str
    artists: str = ""
    artist_ids: tuple[tuple[str, str], ...] = ()
    image_url: str = ""
    release_date: str = ""
    total_tracks: int = 0
    album_type: str = "album"     # album | single | compilation
    label: str = ""

    @property
    def year(self) -> str:
        return self.release_date[:4] if len(self.release_date) >= 4 else self.release_date


@dataclass
class Artist:
    id: str
    name: str
    uri: str
    image_url: str = ""
    genres: tuple[str, ...] = ()

# ------------------------------------------------------------------------- parsing

def pick_image(images: Any, want: int = 120) -> str:
    """The smallest picture that is at least `want` px wide; otherwise the last (usually smallest) one."""
    if not isinstance(images, list):
        return ""
    urls = [i for i in images if isinstance(i, dict) and i.get("url")]
    if not urls:
        return ""
    sized = sorted((i for i in urls if isinstance(i.get("width"), int) and i["width"] >= want), key=lambda i: i["width"])
    return str((sized[0] if sized else urls[-1])["url"])

def parse_playlist(d: dict, me_id: str = "") -> Optional[Playlist]:
    if not isinstance(d, dict) or not d.get("id"):
        return None
    owner = d.get("owner") if isinstance(d.get("owner"), dict) else {}
    ref = d.get("items") if isinstance(d.get("items"), dict) else d.get("tracks")
    total = ref.get("total") if isinstance(ref, dict) and isinstance(ref.get("total"), int) else None
    owner_id = str(owner.get("id") or "")
    readable = (not me_id) or owner_id == me_id or bool(d.get("collaborative"))
    return Playlist(
        id=str(d["id"]), name=str(d.get("name") or "Untitled"), uri=str(d.get("uri") or f"spotify:playlist:{d['id']}"),
        owner_id=owner_id, owner_name=str(owner.get("display_name") or owner_id), image_url=pick_image(d.get("images")),
        total=total, readable=readable, snapshot=str(d.get("snapshot_id") or ""))

def _parse_artists(raw: Any) -> tuple[str, tuple[tuple[str, str], ...]]:
    names: list[str] = []
    pairs: list[tuple[str, str]] = []
    for a in raw if isinstance(raw, list) else []:
        if isinstance(a, dict) and a.get("name"):
            name = str(a["name"])
            names.append(name)
            if a.get("id"):
                pairs.append((str(a["id"]), name))
    return ", ".join(names), tuple(pairs)


def parse_album(d: Any) -> Optional[Album]:
    if not isinstance(d, dict) or not d.get("id"):
        return None
    artists, artist_ids = _parse_artists(d.get("artists"))
    total = d.get("total_tracks")
    return Album(
        id=str(d["id"]),
        name=str(d.get("name") or "Untitled"),
        uri=str(d.get("uri") or f"spotify:album:{d['id']}"),
        artists=artists,
        artist_ids=artist_ids,
        image_url=pick_image(d.get("images"), want=300),
        release_date=str(d.get("release_date") or ""),
        total_tracks=int(total) if isinstance(total, int) else 0,
        album_type=str(d.get("album_type") or "album").lower(),
        label=str(d.get("label") or ""),
    )


def parse_artist(d: Any) -> Optional[Artist]:
    if not isinstance(d, dict) or not d.get("id"):
        return None
    genres = tuple(str(g) for g in (d.get("genres") or []) if isinstance(g, str) and g)
    return Artist(
        id=str(d["id"]),
        name=str(d.get("name") or "Unknown Artist"),
        uri=str(d.get("uri") or f"spotify:artist:{d['id']}"),
        image_url=pick_image(d.get("images"), want=300),
        genres=genres,
    )


def parse_track(row: Any, fallback_album: Optional[Album] = None) -> Optional[Track]:
    """A track from a playlist row, a saved-track row or a bare track object. None for episodes and gaps."""
    if not isinstance(row, dict):
        return None
    if isinstance(row.get("item"), dict):
        item = row["item"]
    elif isinstance(row.get("track"), dict):
        item = row["track"]
    else:
        item = row
    if item.get("type") not in (None, "track"):
        return None
    uri = item.get("uri")
    if not uri:
        return None
    # Playlist rows say `is_local` on the row itself; the track object often doesn't repeat it.
    is_local = bool(item.get("is_local") or row.get("is_local") or str(uri).startswith("spotify:local:"))
    if not item.get("id") and not is_local:
        return None
    album = item.get("album") if isinstance(item.get("album"), dict) else {}
    artists, artist_ids = _parse_artists(item.get("artists"))
    added = row.get("added_at") if row is not item else None
    album_name = str(album.get("name") or (fallback_album.name if fallback_album else ""))
    album_id = str(album.get("id") or (fallback_album.id if fallback_album else ""))
    image_url = pick_image(album.get("images"), want=60) or (fallback_album.image_url if fallback_album else "")
    return Track(
        uri=str(uri), name=str(item.get("name") or ""), artists=artists, album=album_name,
        duration_ms=int(item.get("duration_ms") or 0), image_url=image_url,
        playable=bool(item.get("is_playable", True)), added_at=str(added or ""), is_local=is_local,
        album_id=album_id, artist_ids=artist_ids)

def play_body(context_uri: str | None = None, uris: list[str] | None = None, offset_uri: str | None = None,
              position_ms: int | None = None, offset_position: int | None = None) -> dict:
    """`offset_position` (a row number) beats `offset_uri`: with the same song twice in a playlist, the uri
    always means the first one, and local files have no usable uri at all."""
    body: dict = {}
    if context_uri:
        body["context_uri"] = context_uri
        if offset_position is not None and offset_position >= 0:
            body["offset"] = {"position": int(offset_position)}
        elif offset_uri:
            body["offset"] = {"uri": offset_uri}
    elif uris:
        body["uris"] = uris
        if offset_uri and offset_uri in uris:
            body["offset"] = {"uri": offset_uri}
    if position_ms:
        body["position_ms"] = int(position_ms)
    return body

def pick_device(devices: list[dict], hostname: str = "") -> Optional[dict]:
    """The device that is this computer's Spotify app, else the active one, else any computer."""
    usable = [d for d in devices if isinstance(d, dict) and d.get("id") and not d.get("is_restricted")]
    computers = [d for d in usable if str(d.get("type")).lower() == "computer"]
    host = hostname.lower().split(".")[0]
    if host:
        for d in computers:
            if str(d.get("name") or "").lower().split(".")[0] == host:
                return d
    if len(computers) == 1:
        return computers[0]
    for d in usable:
        if d.get("is_active"):
            return d
    return computers[0] if computers else None

# ---------------------------------------------------------------------------- client

def _error_from(status: int, raw: bytes, headers) -> SpotifyError:
    reason = message = ""
    try:
        err = json.loads(raw.decode("utf-8")).get("error")
        if isinstance(err, dict):
            reason = str(err.get("reason") or "")
            message = str(err.get("message") or "")
        elif isinstance(err, str):
            message = err
    except (ValueError, AttributeError):
        pass
    retry = 0.0
    try:
        retry = float(headers.get("Retry-After") or 0)
    except (TypeError, ValueError):
        pass
    if reason == "NO_ACTIVE_DEVICE":
        return SpotifyError("no_device", "Spotify isn't running on this computer", status)
    if reason == "PREMIUM_REQUIRED":
        return SpotifyError("premium", "Spotify says playback control needs Premium", status)
    if status == 401:
        return SpotifyError("auth", message or "the Spotify login isn't valid", status)
    if status == 403:
        return SpotifyError("forbidden", message or "Spotify refused this request", status)
    if status == 404:
        return SpotifyError("not_found", message or "not found", status)
    if status == 429:
        return SpotifyError("rate", "Spotify is rate limiting this app, try again in a moment", status, retry)
    return SpotifyError("other", message or f"Spotify answered HTTP {status}", status)

SEARCH_PAGE = 10                 # the most a development-mode app may ask for (Feb 2026)


class Spotify:
    def __init__(self, store: TokenStore):
        self.store = store
        self._device: tuple[float, Optional[str]] = (float("-inf"), None)

    # -- plumbing
    def _request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> Any:
        for attempt in range(3):
            try:
                token = self.store.access_token()
            except AuthError as exc:
                raise SpotifyError("auth", str(exc)) from exc
            url = api_url() + path + ("?" + urllib.parse.urlencode(params) if params else "")
            headers = {"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT, "Accept": "application/json"}
            data = None
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    status, raw, hdrs = resp.status, resp.read(), resp.headers
            except urllib.error.HTTPError as exc:
                status, raw, hdrs = exc.code, exc.read(), exc.headers
            except (urllib.error.URLError, OSError) as exc:
                raise SpotifyError("network", f"couldn't reach Spotify: {exc}") from exc
            if status == 401 and attempt == 0:
                self.store.expire()           # the token was refused: get a fresh one and retry once
                continue
            if status == 429 and attempt < 2:
                wait = _error_from(status, raw, hdrs).retry_after or 1.0
                if wait <= 5:
                    time.sleep(wait)
                    continue
            if 200 <= status < 300:
                if status == 204 or not raw:
                    return None
                try:
                    return json.loads(raw.decode("utf-8"))
                except ValueError:
                    return None
            raise _error_from(status, raw, hdrs)
        raise SpotifyError("other", "Spotify didn't answer")

    def _pages(self, path: str, extra: dict | None = None) -> Iterator[tuple[list[dict], int]]:
        """Yield (rows, total) one page at a time."""
        offset = 0
        while offset < MAX_ITEMS:
            params = {"limit": PAGE, "offset": offset, **(extra or {})}
            page = self._request("GET", path, params) or {}
            rows = page.get("items") if isinstance(page.get("items"), list) else []
            total = page.get("total") if isinstance(page.get("total"), int) else offset + len(rows)
            yield rows, total
            offset += PAGE
            if len(rows) < PAGE or offset >= total:
                return

    # -- account and library
    def me(self) -> tuple[str, str]:
        d = self._request("GET", "/me") or {}
        return str(d.get("id") or ""), str(d.get("display_name") or d.get("id") or "")

    def playlists(self, me_id: str = "") -> Iterator[list[Playlist]]:
        for rows, _total in self._pages("/me/playlists"):
            yield [p for p in (parse_playlist(r, me_id) for r in rows) if p]

    def playlist_tracks(self, playlist_id: str) -> Iterator[tuple[list[Track], int]]:
        place = 0
        for rows, total in self._pages(f"/playlists/{urllib.parse.quote(playlist_id)}/items"):
            found: list[Track] = []
            for row in rows:                      # episodes and removed songs still take up a position
                t = parse_track(row)
                if t:
                    t.position = place
                    found.append(t)
                place += 1
            yield found, total

    def saved_tracks(self) -> Iterator[tuple[list[Track], int]]:
        place = 0
        for rows, total in self._pages("/me/tracks"):
            found: list[Track] = []
            for row in rows:
                t = parse_track(row)
                if t:
                    t.position = place
                    found.append(t)
                place += 1
            yield found, total

    def saved_tracks_head(self) -> tuple[int, str, str]:
        """Lightweight check of Liked Songs: (total, newest_uri, newest_added_at) in a single limit=1 call."""
        page = self._request("GET", "/me/tracks", {"limit": 1, "offset": 0}) or {}
        rows = page.get("items") if isinstance(page.get("items"), list) else []
        total = page.get("total") if isinstance(page.get("total"), int) else len(rows)
        first = parse_track(rows[0]) if rows else None
        return total, (first.uri if first else ""), (first.added_at if first else "")

    # -- player
    def devices(self) -> list[dict]:
        d = self._request("GET", "/me/player/devices") or {}
        return [x for x in d.get("devices", []) if isinstance(x, dict)]

    def local_device_id(self) -> Optional[str]:
        """This computer's Spotify app, looked up at most every 30 s."""
        stamp, cached = self._device
        if time.monotonic() - stamp < 30:
            return cached
        dev = pick_device(self.devices(), socket.gethostname())
        self._device = (time.monotonic(), str(dev["id"]) if dev else None)
        return self._device[1]

    def play(self, context_uri: str | None = None, uris: list[str] | None = None, offset_uri: str | None = None,
             offset_position: int | None = None) -> None:
        body = play_body(context_uri, uris, offset_uri, offset_position=offset_position)
        params: dict = {}
        try:
            device = self.local_device_id()
        except SpotifyError as exc:
            if exc.kind in ("auth", "network"):
                raise
            device = None
        if device:
            params["device_id"] = device
        try:
            self._request("PUT", "/me/player/play", params or None, body)
        except SpotifyError as exc:
            if exc.kind == "no_device":
                self._device = (float("-inf"), None)
            raise

    def seek(self, position_ms: int) -> None:
        """Jump to a point in the song that is playing (Premium, like every player command)."""
        params: dict = {"position_ms": max(0, int(position_ms))}
        device = self.local_device_id()
        if device:
            params["device_id"] = device
        self._request("PUT", "/me/player/seek", params)

    def volume(self) -> Optional[int]:
        """Spotify's own volume on this computer (0-100), or None if that device can't report one."""
        dev = pick_device(self.devices(), socket.gethostname())
        value = dev.get("volume_percent") if dev else None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return max(0, min(100, int(value)))

    def set_volume(self, percent: int) -> None:
        """Set Spotify's own volume. Unlike a stream volume in PipeWire this survives the next song (Premium)."""
        params: dict = {"volume_percent": max(0, min(100, int(percent)))}
        device = self.local_device_id()
        if device:
            params["device_id"] = device
        self._request("PUT", "/me/player/volume", params)

    def now_playing_length(self) -> Optional[float]:
        """Length in seconds of what Spotify is playing (local files often come without one over MPRIS)."""
        d = self._request("GET", "/me/player/currently-playing") or {}
        item = d.get("item") if isinstance(d.get("item"), dict) else {}
        ms = item.get("duration_ms")
        return ms / 1000.0 if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms > 0 else None

    def now_playing_progress(self) -> Optional[tuple[str, str, float, bool]]:
        """(track_id, title, position_seconds, is_playing) from Spotify's Web API, adjusted for round-trip latency."""
        t0 = time.monotonic()
        d = self._request("GET", "/me/player/currently-playing")
        t1 = time.monotonic()
        if not isinstance(d, dict):
            return None
        ms = d.get("progress_ms")
        if isinstance(ms, bool) or not isinstance(ms, (int, float)):
            return None
        item = d.get("item") if isinstance(d.get("item"), dict) else {}
        playing = bool(d.get("is_playing"))
        pos = max(0.0, ms / 1000.0 + ((t1 - t0) / 2.0 if playing else 0.0))
        return str(item.get("id") or ""), str(item.get("name") or ""), pos, playing

    def queue(self) -> tuple[Optional[Track], list[Track]]:
        """(what is playing, what comes next). Episodes in the queue are left out."""
        d = self._request("GET", "/me/player/queue") or {}
        current = parse_track(d.get("currently_playing")) if isinstance(d.get("currently_playing"), dict) else None
        upcoming = [t for t in (parse_track(r) for r in d.get("queue", []) if isinstance(r, dict)) if t]
        return current, upcoming

    def add_to_queue(self, uri: str) -> None:
        params: dict = {"uri": uri}
        device = self.local_device_id()
        if device:
            params["device_id"] = device
        self._request("POST", "/me/player/queue", params)

    def skip_next(self) -> None:
        params: dict = {}
        device = self.local_device_id()
        if device:
            params["device_id"] = device
        self._request("POST", "/me/player/next", params or None)

    def search_tracks(self, query: str, offset: int = 0) -> tuple[list[Track], int]:
        """One page of songs from all of Spotify. Development-mode apps get at most 10 per page."""
        q = " ".join(query.split())[:200]
        if not q:
            return [], 0
        d = self._request("GET", "/search", {"q": q, "type": "track", "limit": SEARCH_PAGE, "offset": max(0, int(offset))}) or {}
        block = d.get("tracks") if isinstance(d.get("tracks"), dict) else {}
        rows = block.get("items") if isinstance(block.get("items"), list) else []
        total = block.get("total") if isinstance(block.get("total"), int) else offset + len(rows)
        return [t for t in (parse_track(r) for r in rows) if t], total

    def search_all(self, query: str, offset: int = 0) -> dict[str, Any]:
        """Search tracks, albums and artists in a single request (limit=10 per type for Development Mode)."""
        q = " ".join(query.split())[:200]
        empty = {"tracks": [], "tracks_total": 0, "albums": [], "artists": []}
        if not q:
            return empty
        d = self._request("GET", "/search", {
            "q": q, "type": "track,album,artist", "limit": SEARCH_PAGE, "offset": max(0, int(offset)),
        }) or {}
        tb = d.get("tracks") if isinstance(d.get("tracks"), dict) else {}
        t_rows = tb.get("items") if isinstance(tb.get("items"), list) else []
        ab = d.get("albums") if isinstance(d.get("albums"), dict) else {}
        a_rows = ab.get("items") if isinstance(ab.get("items"), list) else []
        rb = d.get("artists") if isinstance(d.get("artists"), dict) else {}
        r_rows = rb.get("items") if isinstance(rb.get("items"), list) else []
        return {
            "tracks": [t for t in (parse_track(r) for r in t_rows) if t],
            "tracks_total": tb.get("total") if isinstance(tb.get("total"), int) else offset + len(t_rows),
            "albums": [a for a in (parse_album(r) for r in a_rows) if a],
            "artists": [a for a in (parse_artist(r) for r in r_rows) if a],
        }

    def track(self, track_id: str) -> Optional[Track]:
        """Fetch a single track (used to resolve album/artist IDs for the currently playing song)."""
        if not track_id:
            return None
        d = self._request("GET", f"/tracks/{urllib.parse.quote(track_id)}")
        return parse_track(d) if isinstance(d, dict) else None

    def album(self, album_id: str) -> tuple[Optional[Album], list[Track]]:
        """Album metadata and all of its tracks (in disc/track order)."""
        d = self._request("GET", f"/albums/{urllib.parse.quote(album_id)}")
        alb = parse_album(d)
        if alb is None or not isinstance(d, dict):
            return None, []
        tb = d.get("tracks") if isinstance(d.get("tracks"), dict) else {}
        items = list(tb.get("items")) if isinstance(tb.get("items"), list) else []
        total = tb.get("total") if isinstance(tb.get("total"), int) else len(items)
        tracks: list[Track] = []
        for idx, row in enumerate(items):
            t = parse_track(row, fallback_album=alb)
            if t:
                t.position = idx
                tracks.append(t)
        offset = len(items)
        page_size = 50
        while offset < total and offset < MAX_ITEMS:
            try:
                page = self._request("GET", f"/albums/{urllib.parse.quote(album_id)}/tracks",
                                     {"limit": page_size, "offset": offset}) or {}
            except SpotifyError as exc:
                if exc.status == 400 and page_size > SEARCH_PAGE:
                    page_size = SEARCH_PAGE
                    continue
                break
            more = page.get("items") if isinstance(page.get("items"), list) else []
            if not more:
                break
            for row in more:
                t = parse_track(row, fallback_album=alb)
                if t:
                    t.position = offset
                    tracks.append(t)
                offset += 1
        return alb, tracks

    def artist(self, artist_id: str) -> Optional[Artist]:
        """Fetch an artist's profile (name, image, genres)."""
        d = self._request("GET", f"/artists/{urllib.parse.quote(artist_id)}")
        return parse_artist(d) if isinstance(d, dict) else None

    def artist_albums(self, artist_id: str, max_pages: int = 4) -> list[Album]:
        """Albums and singles by `artist_id` (uses limit=10 per page for Development Mode compatibility)."""
        seen: set[tuple[str, str]] = set()
        out: list[Album] = []
        offset = 0
        for _ in range(max_pages):
            page = self._request("GET", f"/artists/{urllib.parse.quote(artist_id)}/albums", {
                "include_groups": "album,single", "limit": SEARCH_PAGE, "offset": offset,
            }) or {}
            rows = page.get("items") if isinstance(page.get("items"), list) else []
            if not rows:
                break
            for r in rows:
                alb = parse_album(r)
                if alb is None:
                    continue
                dedupe = (alb.album_type, alb.name.casefold().strip())
                if dedupe not in seen:
                    seen.add(dedupe)
                    out.append(alb)
            offset += len(rows)
            total = page.get("total") if isinstance(page.get("total"), int) else offset
            if len(rows) < SEARCH_PAGE or offset >= total:
                break
        return out

    def artist_tracks(self, artist_id: str, artist_name: str) -> list[Track]:
        """Popular tracks by `artist_id` via Search (since /artists/{id}/top-tracks was removed in Dev Mode)."""
        if not artist_name.strip():
            return []
        q = f'artist:"{artist_name.strip()}"'
        rows, _total = self.search_tracks(q, offset=0)
        matched = [t for t in rows if any(aid == artist_id for aid, _ in t.artist_ids)]
        if matched:
            return matched
        low = artist_name.casefold().strip()
        return [t for t in rows if low in t.artists.casefold()] or rows

    def set_shuffle(self, state: bool) -> None:
        params: dict = {"state": "true" if state else "false"}
        device = self.local_device_id()
        if device:
            params["device_id"] = device
        self._request("PUT", "/me/player/shuffle", params)

    # -- library (unified Feb 2026 endpoints: tracks, albums, artists, playlists)
    def library_contains(self, uris: list[str]) -> list[bool]:
        """Check whether each Spotify URI is saved/followed in the user's library."""
        clean = [u for u in uris if u]
        if not clean:
            return []
        res = self._request("GET", "/me/library/contains", {"uris": ",".join(clean[:40])})
        if isinstance(res, list):
            return [bool(x) for x in res]
        return [False] * len(clean)

    def library_save(self, uris: list[str]) -> None:
        """Save/follow one or more Spotify URIs (tracks, albums, artists, playlists) into the library."""
        clean = [u for u in uris if u]
        if clean:
            self._request("PUT", "/me/library", {"uris": ",".join(clean[:40])})

    def library_remove(self, uris: list[str]) -> None:
        """Remove/unfollow one or more Spotify URIs from the library."""
        clean = [u for u in uris if u]
        if clean:
            self._request("DELETE", "/me/library", {"uris": ",".join(clean[:40])})
