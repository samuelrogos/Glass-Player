"""Ways to order the songs of a list. Pure functions, no GTK.

sort_key(...) gives a tuple that Python's sort understands, so a mode is just a key. The row's place in the
list is the last element, which keeps equal songs in the order Spotify gave them.
"""

from __future__ import annotations

from typing import Callable

from .spotify_api import Track

DEFAULT = "order"

MODES: tuple[tuple[str, str], ...] = (
    ("order", "Playlist order"),
    ("added_desc", "Date added · newest first"),
    ("added_asc", "Date added · oldest first"),
    ("title", "Title"),
    ("artist", "Artist"),
    ("album", "Album"),
    ("length_asc", "Length · shortest first"),
    ("length_desc", "Length · longest first"),
)
MODE_IDS = tuple(m for m, _ in MODES)
SHORT = {"order": "Order", "added_desc": "Newest", "added_asc": "Oldest", "title": "Title", "artist": "Artist",
         "album": "Album", "length_asc": "Shortest", "length_desc": "Longest"}


def label_for(mode: str) -> str:
    return dict(MODES).get(mode, dict(MODES)[DEFAULT])


def _text(value: str) -> str:
    return " ".join(str(value).casefold().split())


def _name(value: str) -> str:
    """Names sort without a leading 'the ' (the usual library convention)."""
    t = _text(value)
    return t[4:] if t.startswith("the ") else t


def timestamp(iso: str) -> int:
    """'2024-05-01T10:00:00Z' -> 20240501100000 (zero when there is no date)."""
    digits = "".join(ch for ch in str(iso) if ch.isdigit())[:14]
    return int(digits.ljust(14, "0")) if digits else 0


def sort_key(t: Track, mode: str, index: int) -> tuple:
    if mode == "added_desc":
        ts = timestamp(t.added_at)
        return (ts == 0, -ts, index)
    if mode == "added_asc":
        ts = timestamp(t.added_at)
        return (ts == 0, ts, index)
    if mode == "title":
        return (_text(t.name), _name(t.artists), index)
    if mode == "artist":
        return (_name(t.artists) == "", _name(t.artists), _text(t.album), index)
    if mode == "album":
        return (_text(t.album) == "", _text(t.album), _name(t.artists), index)
    if mode == "length_asc":
        return (t.duration_ms <= 0, t.duration_ms, index)
    if mode == "length_desc":
        return (t.duration_ms <= 0, -t.duration_ms, index)
    return (index,)


def key_function(mode: str) -> Callable[[Track, int], tuple]:
    return lambda t, i: sort_key(t, mode, i)


def order(tracks: list[Track], mode: str) -> list[int]:
    """Row numbers of `tracks` in the order `mode` puts them."""
    return sorted(range(len(tracks)), key=lambda i: sort_key(tracks[i], mode, i))
