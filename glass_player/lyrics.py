"""Synced lyrics from LRCLIB (https://lrclib.net), a free community database. No account or key needed.

With a Spicy Lyrics key (see spicy.py) word-timed lyrics from there win over LRCLIB's line-timed ones, and a
lyrics set the person picked by hand always wins. Without a key nothing changes.

Lookup order for a song: an exact /api/get with the album, the same without the album, then /api/search
(with the title as is and with "- Remastered" / "(feat. ...)" style suffixes removed). The best match is
kept on disk, so a song costs one lookup, ever. "Not found" is remembered for a day.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

from . import USER_AGENT, config, lrc, paths, spicy

NEGATIVE_TTL = 24 * 3600
MAX_DURATION_DIFF = 4.0     # seconds; further apart than this is a different recording
CLOSE_ENOUGH = 1.0          # a lyrics file within this many seconds of the song's length is the same copy


def base_url() -> str:
    return os.environ.get("GLASS_LRCLIB_URL", "https://lrclib.net").rstrip("/")


class LyricsError(Exception):
    """The lookup failed (offline, server busy). Nothing is cached for this."""


@dataclass
class Lyrics:
    synced: Optional[list[lrc.Line]] = None
    plain: Optional[str] = None
    instrumental: bool = False
    lrclib_id: Optional[int] = None
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0
    source: str = "lrclib"                      # lrclib | spicy
    credits: tuple = ()                         # ((label, url or ""), ...) shown under the lyrics

    @property
    def word_synced(self) -> bool:
        """True when someone timed the words (not when we estimate them)."""
        return bool(self.synced) and lrc.has_word_timing(self.synced)

    @property
    def kind(self) -> str:
        if self.instrumental:
            return "instrumental"
        if self.synced:
            return "synced"
        if self.plain:
            return "plain"
        return "none"


def from_record(rec: dict) -> Lyrics:
    synced = lrc.parse(rec.get("syncedLyrics") or "") or None
    plain = (rec.get("plainLyrics") or "").strip() or None
    instrumental = bool(rec.get("instrumental")) and not synced and not plain
    try:
        duration = float(rec.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return Lyrics(
        synced=synced,
        plain=plain,
        instrumental=instrumental,
        lrclib_id=rec.get("id") if isinstance(rec.get("id"), int) else None,
        title=str(rec.get("trackName") or rec.get("name") or ""),
        artist=str(rec.get("artistName") or ""),
        album=str(rec.get("albumName") or ""),
        duration=duration,
        credits=(("LRCLIB", "https://lrclib.net"),),
    )


def from_spicy(parsed: spicy.Parsed, duration: float = 0.0) -> Lyrics:
    return Lyrics(synced=parsed.lines or None, plain=parsed.plain, duration=duration, source="spicy",
                  credits=tuple(parsed.credits))


def _has_content(rec: Any) -> bool:
    return isinstance(rec, dict) and bool(rec.get("syncedLyrics") or rec.get("plainLyrics") or rec.get("instrumental"))


# ---------------------------------------------------------------------------- http

def get_json(path: str, params: dict) -> tuple[int, Any]:
    url = f"{base_url()}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise LyricsError(f"couldn't reach the lyrics server: {exc}") from exc
    if status in (429, 502, 503, 504):
        raise LyricsError("the lyrics server is busy, try again in a moment")
    try:
        data = json.loads(body.decode("utf-8")) if body else None
    except ValueError:
        data = None
    return status, data


# ----------------------------------------------------------------------- matching

def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


_BRACKET_NOTES = re.compile(
    r"\s*[\(\[][^\)\]]*\b(feat|ft|featuring|with|remaster(?:ed)?|live|version|edit|mono|stereo|deluxe|bonus|"
    r"single|radio|anniversary|explicit|clean)\b[^\)\]]*[\)\]]", re.IGNORECASE)
_DASH_NOTES = re.compile(
    r"\s+[-–—]\s+[^-–—]*\b(remaster(?:ed)?|live|version|edit|mono|stereo|deluxe|bonus|single|radio|anniversary|"
    r"\d{4})\b.*$", re.IGNORECASE)


def clean_title(title: str) -> str:
    """'Song - 2011 Remaster' -> 'Song', 'Song (feat. X)' -> 'Song'."""
    out = _BRACKET_NOTES.sub("", title)
    out = _DASH_NOTES.sub("", out)
    return out.strip() or title


def length_gap(rec: Any, duration: float) -> float:
    """How many seconds a record's length is from the song's (0 when either is unknown)."""
    try:
        d = float(rec.get("duration") or 0.0)
    except (AttributeError, TypeError, ValueError):
        return 0.0
    return abs(d - duration) if (d and duration) else 0.0


def best_match(records: list, title: str, artist: str, duration: float, require_synced: bool = False) -> Optional[dict]:
    """Pick the search result that is most likely the same recording."""
    best: Optional[dict] = None
    best_score = float("-inf")
    nt, na = _norm(title), _norm(artist)
    for rec in records:
        if not _has_content(rec):
            continue
        synced = bool(rec.get("syncedLyrics"))
        if require_synced and not synced:
            continue
        try:
            d = float(rec.get("duration") or 0.0)
        except (TypeError, ValueError):
            d = 0.0
        diff = abs(d - duration) if (d and duration) else None
        if diff is not None and diff > MAX_DURATION_DIFF:
            continue
        score = 4.0 if synced else (1.0 if rec.get("plainLyrics") else 0.0)
        rt = _norm(str(rec.get("trackName") or rec.get("name") or ""))
        ra = _norm(str(rec.get("artistName") or ""))
        if rt == nt:
            score += 3
        elif nt and (nt in rt or rt in nt):
            score += 1
        if ra == na:
            score += 2
        elif na and (na in ra or ra in na):
            score += 1
        if diff is not None:
            score -= diff * 1.0                  # a different length means a different copy: its timing is off by about that
        if score > best_score:
            best, best_score = rec, score
    return best


# -------------------------------------------------------------------------- cache

def cache_key(title: str, artists: list[str] | tuple[str, ...], album: str, duration: float) -> str:
    raw = "|".join([title.lower(), ",".join(a.lower() for a in artists), album.lower(), str(int(round(duration or 0)))])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def offset_key(title: str, artists: list[str] | tuple[str, ...]) -> str:
    """Key for the per-song timing nudge in config.json (a song keeps it across albums)."""
    return f"{title.lower()}|{','.join(a.lower() for a in artists)}"


def _cache_path(key: str):
    return paths.lyrics_dir() / f"{key}.json"


def is_pinned(key: str) -> bool:
    try:
        entry = json.loads(_cache_path(key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(entry, dict) and bool(entry.get("pinned")) and isinstance(entry.get("rec"), dict)


def _read_cache(key: str) -> tuple[bool, Optional[dict]]:
    """(hit, record). A hit with record None means 'looked and found nothing, recently'."""
    try:
        entry = json.loads(_cache_path(key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    if not isinstance(entry, dict):
        return False, None
    if entry.get("found") and isinstance(entry.get("rec"), dict):
        return True, entry["rec"]
    if not entry.get("found") and time.time() - float(entry.get("t") or 0) < NEGATIVE_TTL:
        return True, None
    return False, None


def _write_cache(key: str, rec: Optional[dict], pinned: bool = False) -> None:
    entry = {"t": time.time(), "found": rec is not None, "pinned": pinned, "rec": rec}
    try:
        config.atomic_write(_cache_path(key), json.dumps(entry, ensure_ascii=False))
    except OSError:
        pass   # a cache that can't be written is only slower


def clear_cache() -> int:
    count = 0
    try:
        for p in paths.lyrics_dir().glob("*.json"):
            try:
                p.unlink()
                count += 1
            except OSError:
                pass
    except OSError:
        pass
    return count


# ------------------------------------------------------------------------- lookup

def lookup(title: str, artists: list[str] | tuple[str, ...], album: str, duration: float,
           force: bool = False, spotify_id: str = "", spicy_key: str = "",
           notices: Optional[list] = None) -> Optional[Lyrics]:
    """Find lyrics for a song. Blocking: call it from a thread. Raises LyricsError when offline.

    With `spotify_id` and `spicy_key`, Spicy Lyrics is asked too. Problems with it (a rejected key, rate
    limit) never stop the lookup: they are appended to `notices` and LRCLIB's answer is used.
    """
    key = cache_key(title, artists, album, duration)
    sp: Optional[Lyrics] = None
    if spicy_key and spotify_id and not is_pinned(key):
        try:
            sp = from_spicy(spicy.parse(spicy.fetch(spotify_id, spicy_key, force)), duration)
            if sp.kind == "none":
                sp = None
        except spicy.SpicyError as exc:
            if notices is not None:
                notices.append((exc.kind, exc.message))
    if sp is not None and sp.synced:
        # Spicy Lyrics is looked up by Spotify's own track id, so its timing is made for this very recording.
        # LRCLIB's files are made by volunteers for some copy of the song, often a few seconds off.
        return sp
    lr = _lookup_lrclib(key, title, artists, album, duration, force)
    return lr or sp


def _lookup_lrclib(key: str, title: str, artists: list[str] | tuple[str, ...], album: str, duration: float,
                   force: bool = False) -> Optional[Lyrics]:
    if not force:
        hit, rec = _read_cache(key)
        if hit:
            return from_record(rec) if rec else None

    artist = artists[0] if artists else ""
    rec: Optional[dict] = None
    if title and artist:
        params = {"track_name": title, "artist_name": artist}
        if duration and 1 <= duration <= 3600:
            params["duration"] = str(int(round(duration)))
        for with_album in ([True, False] if album else [False]):
            p = dict(params)
            if with_album:
                p["album_name"] = album
            status, data = get_json("/api/get", p)
            if status == 200 and _has_content(data):
                rec = data
                break
        # an exact hit that only has plain text: a search may know a synced version of the same recording
        if rec is not None and not rec.get("syncedLyrics") and not rec.get("instrumental"):
            better = _search(title, artist, duration, require_synced=True)
            rec = better or rec
        # a synced hit that is for a copy of a different length: another upload may match this one better
        elif rec is not None and rec.get("syncedLyrics") and length_gap(rec, duration) > CLOSE_ENOUGH:
            better = _search(title, artist, duration, require_synced=True)
            if better is not None and length_gap(better, duration) + 0.5 < length_gap(rec, duration):
                rec = better
        if rec is None:
            rec = _search(title, artist, duration)
    _write_cache(key, rec)
    return from_record(rec) if rec else None


def _search(title: str, artist: str, duration: float, require_synced: bool = False) -> Optional[dict]:
    tried: list[str] = []
    for query_title in (title, clean_title(title)):
        if query_title in tried:
            continue
        tried.append(query_title)
        status, data = get_json("/api/search", {"track_name": query_title, "artist_name": artist})
        if status == 200 and isinstance(data, list):
            found = best_match(data, title, artist, duration, require_synced=require_synced)
            if found:
                return found
    return None


def search_records(query: str) -> list[dict]:
    """Free-text search for the 'wrong lyrics?' picker. Returns up to 20 raw records."""
    query = query.strip()
    if not query:
        return []
    status, data = get_json("/api/search", {"q": query})
    if status == 200 and isinstance(data, list):
        return [r for r in data if isinstance(r, dict) and _has_content(r)]
    return []


def pin(title: str, artists: list[str] | tuple[str, ...], album: str, duration: float, rec: dict) -> Lyrics:
    """Remember a hand-picked record for this song (it replaces whatever was matched before)."""
    _write_cache(cache_key(title, artists, album, duration), rec, pinned=True)
    return from_record(rec)
