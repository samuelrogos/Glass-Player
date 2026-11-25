"""Cover art: turn the player's art URL into a local file (downloaded once, kept in ~/.cache/glass-player/art)."""

from __future__ import annotations

import hashlib
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from . import USER_AGENT, paths

MAX_BYTES = 12 * 1024 * 1024
MAX_FILES = 400

# Spotify serves one cover under several ids that differ only in this prefix. The player (MPRIS) hands out
# the 300 px one; the 640 px one is the largest the Web API documents. The "original" id is not documented:
# it is tried first, and given up for the rest of the session the first time the CDN says no.
SIZE_IDS = ("ab67616d00004851", "ab67616d00001e02", "ab67616d0000b273", "ab67616d000082c1")
LARGE_ID = "ab67616d0000b273"
ORIGINAL_ID = "ab67616d000082c1"
_original_works = True


def variants(url: str) -> list[str]:
    """The same cover in better resolutions, best first, ending with `url` itself."""
    for known in SIZE_IDS:
        if f"/image/{known}" in url:
            out = []
            if _original_works:
                out.append(url.replace(known, ORIGINAL_ID))
            out.append(url.replace(known, LARGE_ID))
            out.append(url)
            return list(dict.fromkeys(out))
    return [url]


def fetch_best(url: str) -> Optional[str]:
    """Like fetch(), but looks for a sharper version of a Spotify cover first. Blocking."""
    for candidate in variants(url):
        path = fetch(candidate)
        if path:
            return path
    return None


def fetch(url: str) -> Optional[str]:
    """Local path of the picture behind `url`, or None. Blocking: call it from a thread."""
    if not url:
        return None
    if url.startswith("file://"):
        path = urllib.parse.unquote(url[len("file://"):])
        return path if os.path.isfile(path) else None
    if url.startswith("/"):
        return url if os.path.isfile(url) else None
    if not url.startswith(("http://", "https://")):
        return None
    target = paths.art_dir() / hashlib.md5(url.encode("utf-8")).hexdigest()
    try:
        if target.is_file() and target.stat().st_size > 0:
            os.utime(target)
            return str(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = resp.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            return None
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return str(target)
    except urllib.error.HTTPError as exc:
        global _original_works
        if exc.code in (400, 403, 404) and f"/image/{ORIGINAL_ID}" in url:
            _original_works = False
        return None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def prune(max_files: int = MAX_FILES) -> None:
    """Forget the least recently used pictures so the cache doesn't grow forever."""
    try:
        files = sorted((p for p in paths.art_dir().iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for p in files[: max(0, len(files) - max_files)]:
        try:
            p.unlink()
        except OSError:
            pass
