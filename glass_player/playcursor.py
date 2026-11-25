"""Which row of a list is the one that is playing.

A song can be in a playlist twice. Marking rows by song id lights up both. The cursor remembers the row the
person started from, then follows the player: next / previous move it one step, anything else looks for the
nearest row with that song. No GTK in here.
"""

from __future__ import annotations

from typing import Optional, Sequence


def _norm(text: str) -> str:
    return " ".join(str(text).casefold().split())


def local_ident(title: str, artist: str) -> str:
    """Local files have no Spotify id. The player and the playlist agree on the title and the first artist."""
    first = str(artist).split(",")[0]
    return f"local|{_norm(title)}|{_norm(first)}"


def track_ident(uri: str, title: str = "", artists: str = "") -> str:
    if uri.startswith("spotify:track:"):
        return uri.rsplit(":", 1)[-1]
    if uri.startswith("spotify:local:"):
        return local_ident(title, artists)
    return ""


class PlayCursor:
    """key: the list (a playlist id or "liked"); index: row in that list's full order; ident: its song.

    `order` is the order in which the rows will play when it isn't the list's own (a sorted list sent to
    Spotify as a window of songs): row numbers, in play order.
    """

    def __init__(self) -> None:
        self.key = ""
        self.index = -1
        self.ident = ""
        self.order: Optional[list[int]] = None

    def clear(self) -> None:
        self.key, self.index, self.ident, self.order = "", -1, "", None

    def start(self, key: str, index: int, ident: str, order: Optional[Sequence[int]] = None) -> None:
        self.key, self.index, self.ident = key, index, ident
        self.order = list(order) if order is not None else None

    def _sequence(self, n: int) -> list[int]:
        if self.order is not None:
            return [i for i in self.order if 0 <= i < n]
        return list(range(n))

    def follow(self, ident: str, idents: Sequence[str]) -> None:
        """The player moved to another song. `idents` are the song idents of the cursor's list, in list order."""
        if not self.key:
            return
        if not ident:
            self.clear()
            return
        n = len(idents)
        if 0 <= self.index < n and idents[self.index] == ident:
            self.ident = ident
            return
        seq = self._sequence(n)
        try:
            pos = seq.index(self.index)
        except ValueError:
            pos = -1
        m = len(seq)
        if m == 0:
            self.clear()
            return
        # next, previous, then the nearest one further on (wrapping round once)
        if pos >= 0:
            tries = [(pos + 1) % m, (pos - 1) % m] + [(pos + k) % m for k in range(2, m)]
        else:
            tries = list(range(m))
        for t in tries:
            if idents[seq[t]] == ident:
                self.index, self.ident = seq[t], ident
                return
        self.clear()

    def row_in(self, key: str, ident: str, idents: Sequence[str]) -> int:
        """The row of list `key` to mark as playing: the cursor's, else the first row with this song, else -1."""
        if not ident:
            return -1
        if key == self.key and 0 <= self.index < len(idents) and idents[self.index] == ident:
            return self.index
        for i, other in enumerate(idents):
            if other == ident:
                return i
        return -1
