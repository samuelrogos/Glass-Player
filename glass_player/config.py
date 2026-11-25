"""User configuration (~/.config/glass-player/config.json). Spotify tokens live in spotify.json."""

from __future__ import annotations

import copy
import json
import os
import tempfile
from typing import Any

from . import organize, paths

DEFAULTS: dict[str, Any] = {
    "spotify": {
        "client_id": "",
        "port": 8888,                 # loopback port of the login redirect: http://127.0.0.1:PORT/callback
    },
    "player": {
        "name": "spotify",            # MPRIS name to control: org.mpris.MediaPlayer2.<name>
        "any_player": False,          # when that player isn't running, control whichever one is
    },
    "lyrics": {
        "enabled": True,              # look lyrics up on lrclib.net
        "offsets": {},                # per-track timing nudge in milliseconds, keyed by the track key
        "size": "medium",             # small | medium | large (fullscreen)
        "words": True,                # highlight word by word when the song has real word timing
        "grow": False,                # the current line larger than the rest (smoothest when off: no line changes size)
        "spicy": True,                # ask Spicy Lyrics for word-synced lyrics (needs your own key in Settings)
    },
    "ui": {
        "pinned": [],                 # playlist ids, pinned to the top of the sidebar
        "folders": [],                # [{"id", "name", "open", "playlists": [ids]}]: Glass Player's own, Spotify has none
        "sort": {},                   # list key -> sort mode, remembered per playlist
        "bottom_bar": "auto",         # auto (not on the Now Playing page) | always | never
    },
    "library": {
        "locals_in_liked": True,      # list the local files found in your playlists under Liked Songs too
        "music_folders": [],          # where the audio files of local songs are, to read their covers (also ~/Music)
    },
    "fullscreen": {
        "mode": "art",                # art (full-bleed cover, like the reference) | ambient (blurred, cover beside)
        "hide_controls": 3,           # seconds without mouse movement; 0 = never hide
        "lyrics_panel": True,
    },
}

MODES = ("art", "ambient")
SIZES = ("small", "medium", "large")
HIDE_CHOICES = (0, 2, 3, 5)


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(paths.config_file(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            _merge(cfg, data)
    except (OSError, ValueError):
        pass  # missing or corrupt -> defaults
    if cfg["fullscreen"].get("mode") not in MODES:
        cfg["fullscreen"]["mode"] = "art"
    if cfg["lyrics"].get("size") not in SIZES:
        cfg["lyrics"]["size"] = "medium"
    if cfg["fullscreen"].get("hide_controls") not in HIDE_CHOICES:
        cfg["fullscreen"]["hide_controls"] = 3
    cfg["ui"] = organize.sanitize(cfg.get("ui"))
    for key in ("words", "spicy", "grow"):
        if not isinstance(cfg["lyrics"].get(key), bool):
            cfg["lyrics"][key] = DEFAULTS["lyrics"][key]
    if not isinstance(cfg.get("library"), dict):
        cfg["library"] = copy.deepcopy(DEFAULTS["library"])
    if not isinstance(cfg["library"].get("locals_in_liked"), bool):
        cfg["library"]["locals_in_liked"] = DEFAULTS["library"]["locals_in_liked"]
    cfg["library"]["music_folders"] = clean_folders(cfg["library"].get("music_folders"))
    if not isinstance(cfg["lyrics"].get("offsets"), dict):
        cfg["lyrics"]["offsets"] = {}
    try:
        port = int(cfg["spotify"].get("port", 8888))
    except (TypeError, ValueError):
        port = 8888
    cfg["spotify"]["port"] = port if 1024 <= port <= 65535 else 8888
    if not isinstance(cfg["spotify"].get("client_id"), str):
        cfg["spotify"]["client_id"] = ""
    return cfg


def clean_folders(value: Any) -> list[str]:
    """The music folder list from config.json or from the Settings field: strings, no blanks, no repeats, at most 20."""
    if isinstance(value, str):
        value = value.split(";")
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip() if isinstance(item, (str, os.PathLike)) else ""
        if text and text not in out:
            out.append(text)
    return out[:20]


def atomic_write(target, text: str, mode: int | None = None) -> None:
    """Write a file so that a crash never leaves it half-written."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(cfg: dict) -> None:
    atomic_write(paths.config_file(), json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")


def clean_id(value: str) -> str:
    """A Spotify client ID is 32 hex characters; people paste it with stray spaces or quotes."""
    return "".join(ch for ch in value if ch.isalnum())
