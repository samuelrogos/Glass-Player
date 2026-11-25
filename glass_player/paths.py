"""Where things live. Everything honours XDG variables so tests can redirect it."""

from __future__ import annotations

import os
from pathlib import Path


def _home() -> Path:
    return Path(os.environ.get("HOME") or os.path.expanduser("~"))


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else _home() / fallback


def tilde(path: str) -> str:
    """/home/me/x -> ~/x, for showing a path to a person."""
    home = str(_home())
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "glass-player"


def cache_dir() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache") / "glass-player"


def config_file() -> Path:
    return config_dir() / "config.json"


def token_file() -> Path:
    """Spotify tokens. Kept apart from config.json so that file can be shared or committed."""
    return config_dir() / "spotify.json"


def art_dir() -> Path:
    return cache_dir() / "art"


def lyrics_dir() -> Path:
    return cache_dir() / "lyrics"


def hypr_dir() -> Path:
    """The directory holding hyprland.lua (override with GLASS_HYPR_DIR)."""
    override = os.environ.get("GLASS_HYPR_DIR")
    if override:
        return Path(override)
    return _xdg("XDG_CONFIG_HOME", ".config") / "hypr"


def launcher_path(explicit: str | None = None) -> str | None:
    """Absolute path of the installed `glass-player` launcher, if there is one."""
    import shutil

    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    override = os.environ.get("GLASS_PLAYER_BIN")
    if override:
        return override
    found = shutil.which("glass-player")
    if found:
        return found
    fallback = _home() / ".local" / "bin" / "glass-player"
    return str(fallback) if fallback.exists() else None


def data_dir() -> Path:
    return Path(__file__).resolve().parent / "data"
