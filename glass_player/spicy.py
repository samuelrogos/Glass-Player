"""Word-by-word lyrics from Spicy Lyrics (https://spicylyrics.org), the community behind the Spicetify extension.

This uses their *public developer API* (https://developers.spicylyrics.org), not the extension's private
endpoints: `GET /v1/lyrics/{spotify track id}` with `Authorization: Bearer <your key>`. The key is yours: make
one at developers.spicylyrics.org and paste it into Glass Player's Settings. Without a key nothing here runs,
and lyrics come from LRCLIB as before (with the word highlight estimated).

Things this module is careful about, because the key is a credential:
* it is stored in its own file (mode 600), never in config.json, and only ever sent to the API host;
* redirects are not followed, so a redirect can't carry the key to another site;
* answers are cached for at most CACHE_DAYS, and the credits the API asks for travel with the lyrics.

Response shape (all times in seconds), as documented:
  Syllable  Content[] -> {Type, OppositeAligned, Lead{Syllables[]{Text, StartTime, EndTime, IsPartOfWord}, StartTime, EndTime},
                          Background[] (same shape as Lead)}
  Line      Content[] -> {Type, OppositeAligned, Text, StartTime, EndTime}
  Static    Lines[]   -> {Text}
  plus      source (spicy_lyrics | apple_music | spotify | unknown), UploadAttribution{Uploader{username,url}}, Maker
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

from . import USER_AGENT, config, lrc, paths

CACHE_DAYS = 14
NEGATIVE_TTL = 24 * 3600
MAX_BYTES = 2 * 1024 * 1024
MAX_LINES = 2000
MAX_TEXT = 600
GAP_SECONDS = 6.0            # a pause at least this long between two lines gets the "• • •" gap row
HOME_PAGE = "https://spicylyrics.org"
KEY_HELP = "https://developers.spicylyrics.org"

_KEY_SHAPE = re.compile(r"^sl_(sk|pk)_[A-Za-z0-9_\-]{8,200}$")
_ID_SHAPE = re.compile(r"^[A-Za-z0-9]{22}$")


class SpicyError(Exception):
    """kind: key (rejected/missing), limit (too many requests), busy (try later), network, other."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class Parsed:
    kind: str = "none"                              # syllable | line | static | none
    lines: list = field(default_factory=list)       # list[lrc.Line]
    plain: Optional[str] = None
    source: str = ""                                # spicy_lyrics | apple_music | spotify | unknown
    credits: list = field(default_factory=list)     # [(label, url or "")]


# -------------------------------------------------------------------------------------------- key
def base_url() -> str:
    return os.environ.get("GLASS_SPICY_URL", "https://api.spicylyrics.org").rstrip("/")


def key_file():
    return paths.config_dir() / "spicy.key"


def valid_key(key: str) -> bool:
    return bool(_KEY_SHAPE.match(key.strip()))


def load_key() -> str:
    env = os.environ.get("GLASS_SPICY_KEY", "").strip()
    if env:
        return env
    try:
        return key_file().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_key(key: str) -> None:
    key = key.strip()
    if not valid_key(key):
        raise ValueError("That doesn't look like a Spicy Lyrics key (they start with sl_sk_ or sl_pk_).")
    config.atomic_write(key_file(), key + "\n", mode=0o600)


def clear_key() -> None:
    try:
        key_file().unlink()
    except OSError:
        pass


def masked(key: str) -> str:
    """'sl_sk_abcd…wxyz' for showing in Settings: enough to recognise, not enough to use."""
    key = key.strip()
    return f"{key[:6]}…{key[-4:]}" if len(key) > 14 else "set"


# ------------------------------------------------------------------------------------------- http
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _get(spotify_id: str, key: str) -> tuple[int, Any]:
    url = f"{base_url()}/v1/lyrics/{urllib.parse.quote(spotify_id, safe='')}"
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with _opener.open(req, timeout=8) as resp:
            status, body = resp.status, resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise SpicyError("network", f"couldn't reach Spicy Lyrics: {exc}") from exc
    if len(body) > MAX_BYTES:
        raise SpicyError("other", "Spicy Lyrics sent an unexpectedly large answer")
    try:
        data = json.loads(body.decode("utf-8")) if body else None
    except ValueError:
        data = None
    return status, data


SAMPLE_ID = "4uLU6hMCjMI75M1A2tKUQC"          # a very well-known song, used to try a key when nothing is playing


def check_key(key: str, spotify_id: str = "") -> str:
    """Ask the API once to see whether `key` is accepted. Returns "found" or "unknown song" (both mean it works).

    Raises SpicyError (kind "key", "limit", "busy", "network", "other") otherwise. Nothing is cached.
    """
    if not valid_key(key):
        raise SpicyError("key", "That doesn't look like a Spicy Lyrics key (they start with sl_sk_ or sl_pk_).")
    status, data = _get(spotify_id if _ID_SHAPE.match(spotify_id or "") else SAMPLE_ID, key.strip())
    if status == 200:
        return "found"
    if status == 404:
        return "unknown song"
    if status in (401, 403):
        raise SpicyError("key", "Spicy Lyrics didn't accept the key.")
    if status == 429:
        raise SpicyError("limit", "Spicy Lyrics says too many requests. Try again in a minute.")
    if status in (500, 502, 503, 504):
        raise SpicyError("busy", "Spicy Lyrics is busy right now.")
    raise SpicyError("other", f"Spicy Lyrics answered with an error ({status}).")


def _cache_path(spotify_id: str):
    return paths.lyrics_dir() / f"spicy-{spotify_id}.json"


def _read_cache(spotify_id: str) -> tuple[bool, Optional[dict]]:
    try:
        entry = json.loads(_cache_path(spotify_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    if not isinstance(entry, dict):
        return False, None
    age = time.time() - float(entry.get("t") or 0)
    if entry.get("found") and isinstance(entry.get("body"), dict) and age < CACHE_DAYS * 86400:
        return True, entry["body"]
    if not entry.get("found") and age < NEGATIVE_TTL:
        return True, None
    return False, None


def _write_cache(spotify_id: str, body: Optional[dict]) -> None:
    entry = {"t": time.time(), "found": body is not None, "body": body}
    try:
        config.atomic_write(_cache_path(spotify_id), json.dumps(entry, ensure_ascii=False))
    except OSError:
        pass


def fetch(spotify_id: str, key: str, force: bool = False) -> Optional[dict]:
    """The API's answer for a song (the `Body`), or None if Spicy Lyrics doesn't have it. Blocking."""
    if not _ID_SHAPE.match(spotify_id or ""):
        return None
    if not force:
        hit, body = _read_cache(spotify_id)
        if hit:
            return body
    if not key:
        raise SpicyError("key", "No Spicy Lyrics key set.")
    status, data = _get(spotify_id, key)
    if status == 200 and isinstance(data, dict) and isinstance(data.get("Body"), dict):
        _write_cache(spotify_id, data["Body"])
        return data["Body"]
    if status == 404:
        _write_cache(spotify_id, None)
        return None
    if status in (401, 403):
        raise SpicyError("key", "Spicy Lyrics didn't accept the key. Check it in Settings.")
    if status == 429:
        raise SpicyError("limit", "Spicy Lyrics says too many requests. Try again in a minute.")
    if status in (500, 502, 503, 504):
        raise SpicyError("busy", "Spicy Lyrics is busy right now.")
    raise SpicyError("other", f"Spicy Lyrics answered with an error ({status}).")


# ------------------------------------------------------------------------------------------- parse
def _num(value: Any) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v and 0 <= v < 100_000 else None


def _text(value: Any) -> str:
    return " ".join(str(value).split())[:MAX_TEXT] if isinstance(value, (str, int, float)) else ""


def _chunks(group: Any) -> list[lrc.Word]:
    """The syllables of a Lead / Background group as timed chunks. A word ends where IsPartOfWord is false."""
    out: list[lrc.Word] = []
    syllables = group.get("Syllables") if isinstance(group, dict) else None
    for syl in syllables if isinstance(syllables, list) else []:
        if not isinstance(syl, dict):
            continue
        text = _text(syl.get("Text"))
        start, end = _num(syl.get("StartTime")), _num(syl.get("EndTime"))
        if not text or start is None:
            continue
        out.append(lrc.Word(start, end if end is not None and end >= start else start,
                            text if syl.get("IsPartOfWord") else text + " "))
    return out


def _syllable_line(item: Any) -> Optional[lrc.Line]:
    """A line of syllables. The background vocals (ad-libs) are kept apart, so they can go under the line."""
    if not isinstance(item, dict):
        return None
    words = _chunks(item.get("Lead"))
    subs: list[lrc.Word] = []
    background = item.get("Background")
    for group in background if isinstance(background, list) else []:
        extra = _chunks(group)
        if extra:
            last = extra[-1]
            extra[-1] = lrc.Word(last.start, last.end, last.text.rstrip() + " ")      # a space between two groups
            subs += extra
    if not words and not subs:
        return None
    if words:
        words[-1] = lrc.Word(words[-1].start, words[-1].end, words[-1].text.rstrip())
    if subs:
        subs[-1] = lrc.Word(subs[-1].start, subs[-1].end, subs[-1].text.rstrip())
    everything = words + subs
    start = min(w.start for w in words) if words else min(w.start for w in subs)
    end = max(w.end for w in everything)
    text = "".join(w.text for w in words).strip()
    sub_text = "".join(w.text for w in subs).strip()
    return lrc.Line(start, text, tuple(words), end, False, bool(item.get("OppositeAligned")), sub_text, tuple(subs))


def _plain_line(item: Any) -> Optional[lrc.Line]:
    if not isinstance(item, dict):
        return None
    start, end = _num(item.get("StartTime")), _num(item.get("EndTime"))
    text = _text(item.get("Text"))
    if start is None or not text:
        return None
    return lrc.Line(start, text, (), end if end is not None and end >= start else 0.0, False, bool(item.get("OppositeAligned")))


def _with_gaps(lines: list[lrc.Line]) -> list[lrc.Line]:
    """Long pauses become empty rows, which the lyrics view draws as '• • •' (what LRCLIB's empty lines do)."""
    lines = sorted(lines, key=lambda l: l.time)
    out: list[lrc.Line] = []
    if lines and lines[0].time >= GAP_SECONDS:
        out.append(lrc.Line(0.0, ""))
    for i, line in enumerate(lines):
        out.append(line)
        if i + 1 < len(lines) and line.end and lines[i + 1].time - line.end >= GAP_SECONDS:
            out.append(lrc.Line(line.end, ""))
    return out


def _credits(body: dict) -> list[tuple[str, str]]:
    credits = [("Spicy Lyrics", HOME_PAGE)]
    source = body.get("source")
    if source == "apple_music":
        credits.append(("via Apple Music", ""))
    elif source == "spotify":
        credits.append(("via Spotify", ""))
    if source == "spicy_lyrics":
        up = body.get("UploadAttribution")
        for role, label in (("Uploader", "synced by"), ("Maker", "made by")):
            person = up.get(role) if isinstance(up, dict) else None
            if isinstance(person, dict):
                name = _text(person.get("username"))
                url = person.get("url") if isinstance(person.get("url"), str) else ""
                if name:
                    credits.append((f"{label} {name}", url if url.startswith("https://") else ""))
    return credits


def parse(body: Optional[dict]) -> Parsed:
    if not isinstance(body, dict):
        return Parsed()
    kind = str(body.get("Type") or "").lower()
    source = str(body.get("source") or "unknown")
    content = body.get("Content")
    if kind == "syllable" and isinstance(content, list):
        lines = [l for l in (_syllable_line(i) for i in content[:MAX_LINES]) if l]
        if lines:
            return Parsed("syllable", _with_gaps(lines), None, source, _credits(body))
    if kind == "line" and isinstance(content, list):
        lines = [l for l in (_plain_line(i) for i in content[:MAX_LINES]) if l]
        if lines:
            return Parsed("line", _with_gaps(lines), None, source, _credits(body))
    if kind == "static" and isinstance(body.get("Lines"), list):
        rows = [_text(i.get("Text")) if isinstance(i, dict) else "" for i in body["Lines"][:MAX_LINES]]
        if any(rows):
            return Parsed("static", [], "\n".join(rows).strip(), source, _credits(body))
    return Parsed()
