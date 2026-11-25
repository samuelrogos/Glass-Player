"""Synced lyrics: parse LRC ("[mm:ss.xx] text", with optional <mm:ss.xx> word stamps), find the line that is
current, and work out how far through each word the singer is.

A Line knows its start; it may also know the timing of its words (from enhanced LRC or from Spicy Lyrics),
or have them estimated (`estimate_words`). Ad-libs, the parts in (brackets), are kept apart from the main
words (`sub_text` / `sub_words`) so the lyrics view can draw them below the main line. No GTK in here.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, replace

_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_TAG = re.compile(r"^\[([A-Za-z]+):(.*)\]\s*$")
_WORD = re.compile(r"<(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?>")   # enhanced-LRC word stamps

CHARS_PER_SECOND = 13.0       # how fast a line is assumed to be sung when its words aren't timed
MIN_SUNG = 0.8               # ... but never faster than this many seconds per line
LAST_LINE = 5.0              # the last line has no next line: assume it lasts this long
MIN_WORD = 0.12


@dataclass(frozen=True)
class Word:
    """A chunk of a line (a word, or a syllable of one) with the time it is sung."""
    start: float
    end: float
    text: str     # as shown, with the space after it if there is one ("Hel" + "lo " is the word "Hello")


@dataclass(frozen=True)
class Line:
    time: float                      # seconds
    text: str                        # "" for an instrumental gap
    words: tuple[Word, ...] = ()     # empty when only the start of the line is known
    end: float = 0.0                 # 0 when unknown
    estimated: bool = False          # the words were spread over the line, nobody timed them
    right: bool = False              # second voice of a duet: drawn on the right
    sub_text: str = ""               # the ad-libs of this line, "(oh yeah)", drawn below the main words
    sub_words: tuple[Word, ...] = ()  # ... with their timing, when somebody timed them
    minor: bool = False              # a line that is only an ad-lib and has no main line to sit under


def _seconds(minutes: str, seconds: str, fraction: str | None) -> float:
    value = int(minutes) * 60 + int(seconds)
    if fraction:
        value += int(fraction) / (10 ** len(fraction))
    return float(value)


def parse(text: str) -> list[Line]:
    """Turn LRC text into lines sorted by time. Returns [] when there are no time stamps at all."""
    offset = 0.0
    lines: list[Line] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        raw = raw.strip()
        if not raw:
            continue
        stamps: list[float] = []
        pos = 0
        while True:
            m = _STAMP.match(raw, pos)
            if not m:
                break
            stamps.append(_seconds(m.group(1), m.group(2), m.group(3)))
            pos = m.end()
        if not stamps:
            tag = _TAG.match(raw)
            if tag and tag.group(1).lower() == "offset":
                try:
                    offset = int(tag.group(2).strip()) / 1000.0
                except ValueError:
                    pass
            continue
        rest = raw[pos:]
        words = _enhanced_words(rest) if len(stamps) == 1 else ()
        body = "".join(w.text for w in words).strip() if words else _WORD.sub("", rest).strip()
        for t in stamps:
            lines.append(Line(t, body, words))
    # LRC offset: a positive value means "show the lyrics sooner"
    if offset:
        lines = [_shifted(l, -offset) for l in lines]
    lines.sort(key=lambda l: l.time)          # stable: lines that share a time keep their file order
    # collapse runs of empty lines and drop empty lines at the very end
    cleaned: list[Line] = []
    for line in lines:
        if not line.text and cleaned and not cleaned[-1].text:
            continue
        cleaned.append(line)
    while cleaned and not cleaned[-1].text:
        cleaned.pop()
    return cleaned


def _shifted(line: Line, by: float) -> Line:
    def move(t: float) -> float:
        return max(0.0, t + by)

    return replace(line, time=move(line.time), end=move(line.end) if line.end else 0.0,
                   words=tuple(Word(move(w.start), move(w.end), w.text) for w in line.words),
                   sub_words=tuple(Word(move(w.start), move(w.end), w.text) for w in line.sub_words))


def _enhanced_words(rest: str) -> tuple[Word, ...]:
    """'<00:01.00>Hel<00:01.20>lo <00:01.50>world <00:02.00>' -> timed chunks. () if there are no usable stamps."""
    marks = list(_WORD.finditer(rest))
    if not marks:
        return ()
    stamps = [_seconds(m.group(1), m.group(2), m.group(3)) for m in marks]
    if any(b < a for a, b in zip(stamps, stamps[1:])):
        return ()                                 # out of order: not trustworthy
    chunks: list[tuple[float, float, str]] = []
    lead = rest[:marks[0].start()]
    if lead.strip():
        chunks.append((stamps[0], stamps[0], lead))
    for i, m in enumerate(marks):
        text_end = marks[i + 1].start() if i + 1 < len(marks) else len(rest)
        text = rest[m.end():text_end]
        if not text.strip() and not text:
            continue
        end = stamps[i + 1] if i + 1 < len(marks) else 0.0     # the last chunk's end is a closing stamp, if any
        if text.strip():
            chunks.append((stamps[i], end, text))
    if not chunks:
        return ()
    first, last = 0, len(chunks) - 1
    out: list[Word] = []
    for i, (start, end, text) in enumerate(chunks):
        if i == first:
            text = text.lstrip()
        if i == last:
            text = text.rstrip()
        if text:
            out.append(Word(start, end, text))
    return tuple(out)


def plain_lines(text: str) -> list[str]:
    """Unsynced lyrics: one entry per line, with the blank lines between stanzas kept (collapsed to one)."""
    out: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        raw = raw.rstrip()
        if not raw and (not out or not out[-1]):
            continue
        out.append(raw)
    while out and not out[-1]:
        out.pop()
    return out


def active_index(times: list[float], position: float) -> int:
    """Index of the line that is current at `position` (-1 before the first line)."""
    return bisect.bisect_right(times, position) - 1


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


# ------------------------------------------------------------------------------------------- word timing
def _tokens(text: str) -> list[str]:
    """Split on spaces but keep the space with the word before it: 'a bc ' -> ['a ', 'bc ']."""
    return re.findall(r"\S+\s*", text)


def estimate_words(line: Line, until: float) -> Line:
    """Give a line without word timing estimated ones.

    The words share the time the line is sung, in proportion to their length. The line is assumed to be sung at
    a normal pace and to stop before `until` (the next line) when that comes first.
    """
    if line.words or not line.text.strip():
        return line
    tokens = _tokens(line.text.strip())
    if not tokens:
        return line
    chars = sum(len(t.strip()) for t in tokens)
    room = max(MIN_WORD * len(tokens), until - line.time - 0.04)
    sung = min(room, max(MIN_SUNG, chars / CHARS_PER_SECOND))
    weights = [len(t.strip()) + 1.0 for t in tokens]
    total = sum(weights)
    out: list[Word] = []
    t0 = line.time
    for token, weight in zip(tokens, weights):
        t1 = t0 + sung * weight / total
        out.append(Word(t0, t1, token))
        t0 = t1
    return replace(line, words=tuple(out), end=line.time + sung, estimated=True)


def finalize(lines: list[Line], length: float = 0.0, estimate: bool = True, adlibs: bool = True) -> list[Line]:
    """Fill in where each line ends. With `adlibs`, the (bracketed) parts are moved under their line first.
    With `estimate`, lines without word timing get estimated words (the lyrics pane doesn't ask for that)."""
    if adlibs:
        lines = arrange(lines)
    out: list[Line] = []
    n = len(lines)
    for i, line in enumerate(lines):
        # the next line that starts LATER: lines that share a start time are sung together and end together
        j = i + 1
        while j < n and lines[j].time <= line.time:
            j += 1
        nxt = lines[j].time if j < n else (length if length > line.time + 1 else line.time + LAST_LINE)
        words = _fix_words(line.words, nxt)
        subs = _fix_words(line.sub_words, nxt)
        if words or subs:
            ends = [w.end for w in words + subs]
            line = replace(line, words=words, sub_words=subs, end=line.end or max(ends))
        if not words and estimate and not line.minor:
            line = estimate_words(line, nxt)
        if not line.end:
            line = replace(line, end=min(nxt, line.time + LAST_LINE))
        out.append(line)
    return out


def _fix_words(words: tuple[Word, ...], nxt: float) -> tuple[Word, ...]:
    """Words whose end is missing last until the next word starts (or a moment, for the last one)."""
    fixed = []
    for k, w in enumerate(words):
        if w.end > w.start:
            fixed.append(w)
            continue
        following = words[k + 1].start if k + 1 < len(words) else min(nxt, w.start + 0.6)
        fixed.append(Word(w.start, max(w.start + MIN_WORD, following), w.text))
    return tuple(fixed)


# ------------------------------------------------------------------------------------------- ad-libs
_OPEN, _CLOSE = "([", ")]"
SAME_MOMENT = 0.3             # an ad-lib line this close to a main line belongs to it


def _tidy(text: str) -> str:
    return " ".join(text.split())


def unbracket(text: str) -> str:
    """The text without its ( ) [ ] characters: ad-libs are shown on their own line, so the brackets are redundant."""
    return _tidy("".join(ch for ch in text if ch not in _OPEN and ch not in _CLOSE))


def split_brackets(text: str) -> tuple[str, str]:
    """('main words', 'ad-libs'): the (bracketed) groups come out of the text and are returned joined by spaces.

    The brackets themselves are dropped (the ad-libs get a line of their own). A group that is never closed is
    not an ad-lib: nothing is split.
    """
    main: list[str] = []
    groups: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in text:
        if ch in _OPEN:
            depth += 1
            cur.append(ch)
        elif ch in _CLOSE and depth > 0:
            depth -= 1
            cur.append(ch)
            if depth == 0:
                group = unbracket("".join(cur))
                if group:
                    groups.append(group)
                main.append(" ")
                cur = []
        elif depth > 0:
            cur.append(ch)
        else:
            main.append(ch)
    if depth != 0:
        return _tidy(text), ""
    return _tidy("".join(main)), " ".join(groups)


def _split_words(words: tuple[Word, ...]) -> tuple[tuple[Word, ...], tuple[Word, ...]]:
    """Timed chunks in two: the ones that open a bracket or sit inside one are ad-libs."""
    depth = 0
    flags: list[bool] = []
    for w in words:
        shown = w.text.lstrip()
        inside = depth > 0 or shown[:1] in tuple(_OPEN)
        for ch in w.text:
            if ch in _OPEN:
                depth += 1
            elif ch in _CLOSE and depth > 0:
                depth -= 1
        flags.append(bool(inside))
    if depth != 0 or not any(flags):
        return words, ()
    main = [w for w, f in zip(words, flags) if not f]
    sub = [Word(w.start, w.end, "".join(ch for ch in w.text if ch not in _OPEN and ch not in _CLOSE))
           for w, f in zip(words, flags) if f]
    return _trim_words(main), _trim_words([w for w in sub if w.text])


def _trim_words(words: list[Word]) -> tuple[Word, ...]:
    if not words:
        return ()
    out = list(words)
    out[0] = Word(out[0].start, out[0].end, out[0].text.lstrip())
    out[-1] = Word(out[-1].start, out[-1].end, out[-1].text.rstrip())
    return tuple(w for w in out if w.text)


def _split_line(line: Line) -> Line:
    """Move the ad-libs of one line into sub_text / sub_words."""
    if line.sub_text or line.sub_words or not line.text.strip():
        return line
    if line.words:
        main_w, sub_w = _split_words(line.words)
        if sub_w:
            sub_text = _tidy("".join(w.text for w in sub_w))
            main_text = _tidy("".join(w.text for w in main_w))
            return replace(line, text=main_text, words=main_w, sub_text=sub_text, sub_words=sub_w)
        return line
    main, sub = split_brackets(line.text)
    if not sub:
        return line
    return replace(line, text=main, sub_text=sub)


def arrange(lines: list[Line]) -> list[Line]:
    """Ad-libs under their main line.

    * "(oh yeah)" inside a line moves below its words;
    * a line that is only an ad-lib and starts together with a main line (before or after it) joins that line;
    * any other ad-only line stays a row of its own, drawn small (`minor`).
    """
    split = [_split_line(l) for l in lines]
    out: list[Line] = []
    held: Line | None = None              # an ad-lib-only line waiting for the main line that comes right after it
    for line in split:
        only_sub = not line.text.strip() and bool(line.sub_text or line.sub_words)
        if held is not None:
            if not only_sub and line.text.strip() and not (line.sub_text or line.sub_words) \
                    and abs(line.time - held.time) <= SAME_MOMENT:
                line = replace(line, time=min(line.time, held.time), sub_text=held.sub_text, sub_words=held.sub_words,
                               end=max(line.end, held.end))
            else:
                out.append(_as_minor(held))
            held = None
        if not only_sub:
            out.append(line)
            continue
        prev = out[-1] if out else None
        if (prev is not None and prev.text.strip() and not (prev.sub_text or prev.sub_words) and not prev.minor
                and abs(line.time - prev.time) <= SAME_MOMENT):
            out[-1] = replace(prev, sub_text=line.sub_text, sub_words=line.sub_words, end=max(prev.end, line.end))
        else:
            held = line
    if held is not None:
        out.append(_as_minor(held))
    return out


def _as_minor(line: Line) -> Line:
    """An ad-lib with nothing to sit under becomes a small line of its own."""
    return replace(line, text=line.sub_text, words=line.sub_words, sub_text="", sub_words=(), minor=True)


def word_fractions(words: tuple[Word, ...], position: float) -> list[float]:
    """For each word, how much of it has been sung at `position` (0..1)."""
    out = []
    for w in words:
        if position <= w.start:
            out.append(0.0)
        elif position >= w.end or w.end <= w.start:
            out.append(1.0)
        else:
            out.append((position - w.start) / (w.end - w.start))
    return out


def has_word_timing(lines: list[Line]) -> bool:
    """True if at least one line carries words someone actually timed (not estimated ones)."""
    return any(l.words and not l.estimated for l in lines)
