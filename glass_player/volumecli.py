"""`glass-player --volume ...`: Spotify's own volume from a shell script (waybar, eww, a keybind).

    glass-player --volume get          prints 0-100
    glass-player --volume set 40
    glass-player --volume up [5]       also: down
    glass-player --volume +5 / -5

Uses the login saved by the app (Settings -> Spotify) and the Web API, so the change is Spotify's own
volume and survives the next song. Exit status 1 (and a message on stderr) if that isn't possible: not
logged in, not Premium, no Spotify on this computer. Scripts can then fall back to the stream volume.
Needs neither GTK nor a running window.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Optional

from . import paths

STEP = 5
RECENT_SECONDS = 5.0       # a script may ask once a second: answer from the last reading, and trust what we just set


def _recent_path():
    return paths.cache_dir() / "volume.json"


def _recent() -> Optional[int]:
    try:
        data = json.loads(_recent_path().read_text())
        if time.time() - float(data["at"]) <= RECENT_SECONDS:
            return max(0, min(100, int(data["percent"])))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _remember(percent: int) -> None:
    try:
        paths.cache_dir().mkdir(parents=True, exist_ok=True)
        _recent_path().write_text(json.dumps({"percent": percent, "at": time.time()}))
    except OSError:
        pass


def _read(api) -> Optional[int]:
    now = _recent()
    if now is None:
        now = api.volume()
        if now is not None:
            _remember(now)
    return now


def parse_request(words: list[str]) -> tuple[str, int]:
    """("get", 0) | ("set", n) | ("delta", +-n). Raises ValueError on anything else."""
    if not words:
        raise ValueError("say what to do: get, set N, up, down, +N or -N")
    first = words[0].lower()
    if first == "get":
        return "get", 0
    if first == "set":
        if len(words) < 2:
            raise ValueError("set needs a number from 0 to 100")
        return "set", max(0, min(100, int(float(words[1]))))
    if first in ("up", "down"):
        n = int(float(words[1])) if len(words) > 1 else STEP
        return "delta", abs(n) if first == "up" else -abs(n)
    if first[0] in "+-" and first[1:].replace(".", "", 1).isdigit():
        return "delta", int(float(first))
    raise ValueError(f"don't know what '{words[0]}' means")


def run(words: list[str], api=None) -> int:
    from .spotify_api import Spotify, SpotifyError
    from .spotify_auth import TokenStore

    try:
        action, amount = parse_request(words)
    except ValueError as exc:
        print(f"glass-player --volume: {exc}", file=sys.stderr)
        return 2
    store = TokenStore()
    if api is None:
        if not store.connected:
            print("glass-player --volume: not logged in to Spotify (Settings -> Spotify)", file=sys.stderr)
            return 1
        api = Spotify(store)
    try:
        if action == "get":
            now = _read(api)
            if now is None:
                print("glass-player --volume: Spotify on this computer doesn't report a volume", file=sys.stderr)
                return 1
            print(now)
            return 0
        if action == "set":
            target = amount
        else:
            now = _read(api)
            if now is None:
                print("glass-player --volume: Spotify on this computer doesn't report a volume", file=sys.stderr)
                return 1
            target = max(0, min(100, now + amount))
        api.set_volume(target)
        _remember(target)
        print(target)
        return 0
    except SpotifyError as exc:
        print(f"glass-player --volume: {exc.message}", file=sys.stderr)
        return 1
