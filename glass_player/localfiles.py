"""Covers read straight out of the audio files on this computer.

Spotify's API gives a local file no picture, but the file itself usually carries one (embedded in its tags) or has
one beside it (cover.jpg). This module finds the file Spotify is playing and reads the picture out of it. No tag
library is needed: MP3 (ID3v2.2/2.3/2.4), FLAC, MP4/M4A and Ogg Vorbis/Opus are read here.

Which file is it? Spotify doesn't say where a local file lives. So the music folders are listed (the ones set in
Settings, ~/Music, and the places Spotify keeps in its own files), the tags of those files are read once (and
remembered in ~/.cache/glass-player/localfiles.json) and the file whose title and artist match is the one.

    Locator(folders).request(title, artists, album, done)     done(path of a picture) later, "" if there is none
    read_tags(path), cover_for_file(path)                      the pieces, for tests
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import struct
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable, Iterable, Iterator, Optional

from . import paths
from .localart import cache_key, clean_title, first_artist, fold
from .tasks import bg

TAG_EXTS = (".mp3", ".flac", ".m4a", ".m4b", ".mp4", ".ogg", ".oga", ".opus")
AUDIO_EXTS = TAG_EXTS + (".aac", ".wav", ".wma", ".aif", ".aiff", ".ape", ".wv", ".mka", ".webm")
PICTURE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
FOLDER_PICTURES = ("cover", "folder", "front", "albumart", "album", "artwork", "art", "thumb", "thumbnail")

MAX_FILES = 40000
MAX_DEPTH = 10
MAX_PICTURE = 32 * 1024 * 1024
MAX_TEXT_FRAME = 64 * 1024
MAX_ID3 = 64 * 1024 * 1024
MAX_MOOV = 96 * 1024 * 1024
KEEP_LISTING = 60.0           # seconds a folder listing is trusted
KEEP_MISSING = 45.0           # seconds "no such file" is trusted (a new folder in Settings shouldn't wait long)
MAX_COVERS = 400
MAX_TAGS = 60000


@dataclass
class Tags:
    title: str = ""
    artist: str = ""
    album: str = ""
    pictures: list = field(default_factory=list)       # [(kind, bytes)], kind 3 = front cover

    def picture(self) -> Optional[bytes]:
        """The front cover if the file says which one it is, else the first picture."""
        good = [(k, d) for k, d in self.pictures if image_ext(d)]
        for kind, data in good:
            if kind == 3:
                return data
        return good[0][1] if good else None


def image_ext(data: bytes) -> str:
    """'.jpg' / '.png' / '.webp' / '.gif' / '.bmp' from the first bytes, '' if it isn't a picture."""
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] in (b"GIF8",):
        return ".gif"
    if data[:2] == b"BM":
        return ".bmp"
    return ""


# ============================================================================================ ID3v2
def _syncsafe(raw: bytes) -> int:
    n = 0
    for b in raw:
        n = (n << 7) | (b & 0x7F)
    return n


def _deunsync(raw: bytes) -> bytes:
    return raw.replace(b"\xff\x00", b"\xff")


def _decode(enc: int, body: bytes) -> str:
    try:
        if enc == 0:
            return body.decode("latin-1")
        if enc == 1:
            return body.decode("utf-16")
        if enc == 2:
            return body.decode("utf-16-be")
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("utf-8", "replace")


def _id3_text(raw: bytes) -> list[str]:
    if not raw:
        return []
    parts = _decode(raw[0], raw[1:]).split("\x00")
    return [p.strip() for p in parts if p.strip()]


def _id3_picture(body: bytes, v22: bool) -> Optional[tuple[int, bytes]]:
    if len(body) < 6:
        return None
    enc = body[0]
    if v22:
        i = 4                                        # encoding, 3 letters of image format
    else:
        end = body.find(b"\x00", 1)
        if end < 0:
            return None
        i = end + 1                                  # encoding, mime type, 0
    if i >= len(body):
        return None
    kind = body[i]
    i += 1
    if enc in (1, 2):                                # the description ends with a double zero at an even offset
        while i + 1 < len(body) and not (body[i] == 0 and body[i + 1] == 0):
            i += 2
        i += 2
    else:
        j = body.find(b"\x00", i)
        i = j + 1 if j >= 0 else len(body)
    return kind, body[i:]


def _id3(fh: BinaryIO, want_picture: bool) -> Tags:
    tags = Tags()
    head = fh.read(10)
    if len(head) < 10 or head[:3] != b"ID3" or head[3] not in (2, 3, 4):
        return tags
    version, flags = head[3], head[5]
    size = _syncsafe(head[6:10])
    if size <= 0 or size > MAX_ID3:
        return tags
    src: BinaryIO = fh
    pos, end = 10, 10 + size
    if flags & 0x80 and version < 4:                 # the whole tag is unsynchronised: undo it, then it is seekable
        data = _deunsync(fh.read(size))
        src, pos, end = io.BytesIO(data), 0, len(data)
    if flags & 0x40:                                 # an extended header comes first
        src.seek(pos)
        ext = src.read(4)
        if len(ext) < 4:
            return tags
        pos += _syncsafe(ext) if version == 4 else struct.unpack(">I", ext)[0] + 4
    v22 = version == 2
    step = 6 if v22 else 10
    while pos + step <= end:
        src.seek(pos)
        raw = src.read(step)
        if len(raw) < step or raw[0] == 0:
            break
        if v22:
            fid = raw[:3].decode("latin-1")
            fsize = int.from_bytes(raw[3:6], "big")
            fflags = 0
        else:
            fid = raw[:4].decode("latin-1")
            fsize = _syncsafe(raw[4:8]) if version == 4 else struct.unpack(">I", raw[4:8])[0]
            fflags = struct.unpack(">H", raw[8:10])[0]
        body_at = pos + step
        pos = body_at + fsize
        if fsize <= 0 or pos > end:
            break
        is_text = fid in ("TIT2", "TPE1", "TALB", "TT2", "TP1", "TAL")
        is_pic = fid in ("APIC", "PIC")
        if not (is_text or (is_pic and want_picture)):
            continue
        if fsize > (MAX_PICTURE if is_pic else MAX_TEXT_FRAME):
            continue
        skip = 0
        unsync = False
        if version == 3:
            if fflags & 0x00C0:                      # compressed or encrypted
                continue
            skip = 1 if fflags & 0x0020 else 0
        elif version == 4:
            if fflags & 0x000C:
                continue
            skip = (1 if fflags & 0x0040 else 0) + (4 if fflags & 0x0001 else 0)
            unsync = bool(fflags & 0x0002)
        src.seek(body_at + skip)
        body = src.read(fsize - skip)
        if unsync:
            body = _deunsync(body)
        if is_pic:
            found = _id3_picture(body, v22)
            if found:
                tags.pictures.append(found)
            continue
        values = _id3_text(body)
        if not values:
            continue
        if fid in ("TIT2", "TT2"):
            tags.title = tags.title or values[0]
        elif fid in ("TPE1", "TP1"):
            tags.artist = tags.artist or ", ".join(values)
        else:
            tags.album = tags.album or values[0]
    return tags


# ================================================================================== Vorbis / FLAC / Ogg
def _flac_picture(block: bytes) -> Optional[tuple[int, bytes]]:
    """A FLAC PICTURE block (also what Ogg files carry, base64 encoded, in METADATA_BLOCK_PICTURE)."""
    try:
        kind, mlen = struct.unpack(">II", block[:8])
        i = 8 + mlen
        (dlen,) = struct.unpack(">I", block[i:i + 4])
        i += 4 + dlen + 16                           # description, then width, height, depth, colours
        (n,) = struct.unpack(">I", block[i:i + 4])
        i += 4
        data = block[i:i + n]
    except struct.error:
        return None
    return (kind, data) if data else None


def _vorbis_comments(block: bytes, tags: Tags, want_picture: bool) -> None:
    try:
        (vendor,) = struct.unpack("<I", block[:4])
        i = 4 + vendor
        (count,) = struct.unpack("<I", block[i:i + 4])
        i += 4
        artists: list[str] = []
        for _ in range(min(count, 4000)):
            (n,) = struct.unpack("<I", block[i:i + 4])
            i += 4
            item = block[i:i + n]
            i += n
            key, _eq, value = item.partition(b"=")
            key_s = key.decode("ascii", "ignore").upper()
            if key_s == "TITLE" and not tags.title:
                tags.title = value.decode("utf-8", "replace").strip()
            elif key_s == "ARTIST":
                artists.append(value.decode("utf-8", "replace").strip())
            elif key_s == "ALBUM" and not tags.album:
                tags.album = value.decode("utf-8", "replace").strip()
            elif key_s == "METADATA_BLOCK_PICTURE" and want_picture:
                try:
                    found = _flac_picture(base64.b64decode(value, validate=False))
                except ValueError:
                    found = None
                if found:
                    tags.pictures.append(found)
        if artists and not tags.artist:
            tags.artist = ", ".join(a for a in artists if a)
    except struct.error:
        pass


def _flac(fh: BinaryIO, want_picture: bool) -> Tags:
    tags = Tags()
    if fh.read(4) != b"fLaC":
        return tags
    while True:
        head = fh.read(4)
        if len(head) < 4:
            break
        last, kind, n = head[0] & 0x80, head[0] & 0x7F, int.from_bytes(head[1:4], "big")
        if kind == 4:
            _vorbis_comments(fh.read(n), tags, False)
        elif kind == 6 and want_picture and n <= MAX_PICTURE:
            found = _flac_picture(fh.read(n))
            if found:
                tags.pictures.append(found)
        else:
            fh.seek(n, 1)
        if last:
            break
    return tags


def _ogg_packets(fh: BinaryIO, count: int, limit: int = 40 * 1024 * 1024) -> list[bytes]:
    """The first `count` packets of the first stream, put back together from the pages they were split over."""
    packets: list[bytes] = []
    cur = b""
    used = 0
    while len(packets) < count and used < limit:
        head = fh.read(27)
        if len(head) < 27 or head[:4] != b"OggS":
            break
        table = fh.read(head[26])
        if len(table) < head[26]:
            break
        for lace in table:
            cur += fh.read(lace)
            used += lace
            if lace < 255:
                packets.append(cur)
                cur = b""
                if len(packets) >= count:
                    break
    return packets


def _ogg(fh: BinaryIO, want_picture: bool) -> Tags:
    tags = Tags()
    packets = _ogg_packets(fh, 2)
    if len(packets) < 2:
        return tags
    first, comment = packets
    if first[:7] == b"\x01vorbis" and comment[:7] == b"\x03vorbis":
        _vorbis_comments(comment[7:], tags, want_picture)
    elif first[:8] == b"OpusHead" and comment[:8] == b"OpusTags":
        _vorbis_comments(comment[8:], tags, want_picture)
    return tags


# ===================================================================================================== MP4
def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(type, payload start, payload end) of the boxes between start and end."""
    pos = start
    while pos + 8 <= end:
        n = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        head = 8
        if n == 1:
            n = int.from_bytes(data[pos + 8:pos + 16], "big")
            head = 16
        elif n == 0:
            n = end - pos
        if n < head or pos + n > end:
            return
        yield kind, pos + head, pos + n
        pos += n


def _child(data: bytes, parent: tuple[int, int], name: bytes) -> Optional[tuple[int, int]]:
    for kind, a, b in _boxes(data, *parent):
        if kind == name:
            return a, b
    return None


def _mp4_tags(moov: bytes, want_picture: bool) -> Tags:
    tags = Tags()
    root = (0, len(moov))
    lists = []
    udta = _child(moov, root, b"udta")
    for holder in (udta, root):
        if holder is None:
            continue
        meta = _child(moov, holder, b"meta")
        if meta is not None:
            ilst = _child(moov, (meta[0] + 4, meta[1]), b"ilst")      # `meta` has four bytes of version and flags
            if ilst is not None:
                lists.append(ilst)
    for ilst in lists:
        for kind, a, b in _boxes(moov, *ilst):
            if kind not in (b"\xa9nam", b"\xa9ART", b"\xa9alb", b"aART", b"covr"):
                continue
            for dkind, da, db in _boxes(moov, a, b):
                if dkind != b"data" or db - da < 8:
                    continue
                payload = moov[da + 8:db]                 # version and flags, a locale, then the value
                if kind == b"covr":
                    if want_picture:
                        tags.pictures.append((3, payload))
                elif kind == b"\xa9nam" and not tags.title:
                    tags.title = payload.decode("utf-8", "replace").strip()
                elif kind == b"\xa9ART" and not tags.artist:
                    tags.artist = payload.decode("utf-8", "replace").strip()
                elif kind == b"aART" and not tags.artist:
                    tags.artist = payload.decode("utf-8", "replace").strip()
                elif kind == b"\xa9alb" and not tags.album:
                    tags.album = payload.decode("utf-8", "replace").strip()
    return tags


def _mp4(fh: BinaryIO, size: int, want_picture: bool) -> Tags:
    pos = 0
    while pos + 8 <= size:
        fh.seek(pos)
        head = fh.read(8)
        if len(head) < 8:
            break
        n = int.from_bytes(head[:4], "big")
        kind = head[4:8]
        hlen = 8
        if n == 1:
            n = int.from_bytes(fh.read(8), "big")
            hlen = 16
        elif n == 0:
            n = size - pos
        if n < hlen:
            break
        if kind == b"moov":
            if n - hlen > MAX_MOOV:
                break
            return _mp4_tags(fh.read(n - hlen), want_picture)
        pos += n
    return Tags()


# ================================================================================================ one file
def read_tags(path: str, want_picture: bool = False) -> Tags:
    """Title, artist, album (and the pictures, if asked) of an audio file. Never raises: a broken file is just empty."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in TAG_EXTS:
        return Tags()
    try:
        with open(path, "rb") as fh:
            magic = fh.read(12)
            fh.seek(0)
            if magic[:3] == b"ID3":
                return _id3(fh, want_picture)
            if magic[:4] == b"fLaC":
                return _flac(fh, want_picture)
            if magic[:4] == b"OggS":
                return _ogg(fh, want_picture)
            if magic[4:8] == b"ftyp":
                return _mp4(fh, os.fstat(fh.fileno()).st_size, want_picture)
            if ext == ".mp3":                        # a tag after some junk, or none: nothing to read
                return Tags()
    except (OSError, ValueError, struct.error, MemoryError):
        pass
    return Tags()


def folder_picture(path: str) -> str:
    """cover.jpg, folder.png, … in the folder of the file (any capitals), or ''."""
    folder = os.path.dirname(path)
    try:
        names = os.listdir(folder)
    except OSError:
        return ""
    found: dict[str, str] = {}
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() not in PICTURE_EXTS:
            continue
        stem = stem.lower()
        if stem.startswith("albumart") and "small" not in stem:
            stem = "albumart"
        found.setdefault(stem, name)
    for want in FOLDER_PICTURES:
        if want in found:
            full = os.path.join(folder, found[want])
            if os.path.isfile(full):
                return full
    return ""


def covers_dir() -> Path:
    return paths.cache_dir() / "localcovers"


def cover_for_file(path: str) -> str:
    """A picture file for this audio file: the one inside it (saved to the cache), else the one beside it, else ''."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    tags = read_tags(path, want_picture=True)
    data = tags.picture()
    if data:
        ext = image_ext(data)
        key = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8", "surrogateescape")).hexdigest()
        target = covers_dir() / (key + ext)
        try:
            if not (target.is_file() and target.stat().st_size == len(data)):
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + ".part")
                tmp.write_bytes(data)
                os.replace(tmp, target)
            else:
                os.utime(target)
            return str(target)
        except OSError:
            pass
    return folder_picture(path)


def prune_covers(keep: int = MAX_COVERS) -> None:
    try:
        files = sorted((p for p in covers_dir().iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for p in files[: max(0, len(files) - keep)]:
        try:
            p.unlink()
        except OSError:
            pass


# ====================================================================================== where the files are
def xdg_music_dir() -> str:
    """The music folder from ~/.config/user-dirs.dirs (XDG_MUSIC_DIR), or ~/Music."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path(paths._home()) / ".config")
    home = str(paths._home())
    try:
        for line in (base / "user-dirs.dirs").read_text(errors="replace").splitlines():
            m = re.match(r'\s*XDG_MUSIC_DIR\s*=\s*"?([^"]+)"?', line)
            if m:
                value = m.group(1).replace("$HOME", home).replace("${HOME}", home)
                return value
    except OSError:
        pass
    return os.path.join(home, "Music")


def spotify_config_dirs() -> list[Path]:
    home = paths._home()
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    out = [config / "spotify", home / ".config" / "spotify",
           home / ".var" / "app" / "com.spotify.Client" / "config" / "spotify",
           home / "snap" / "spotify" / "current" / ".config" / "spotify"]
    return list(dict.fromkeys(out))


_PATHISH = re.compile(rb"(/[^\x00-\x1f\x7f]{2,600}?\.(?:mp3|flac|m4a|m4b|mp4|ogg|oga|opus|wav|aac|wma|aiff?|ape|wv|mka))",
                      re.IGNORECASE)


def spotify_local_files() -> list[str]:
    """Paths Spotify has written to its local-files.bnk (best effort: the format is Spotify's own).

    Every run of text that looks like /some/path.mp3 is taken, and only the ones that exist on disk are kept.
    """
    found: list[str] = []
    for base in spotify_config_dirs():
        try:
            banks = list(base.glob("Users/*/local-files.bnk"))
        except OSError:
            continue
        for bank in banks:
            try:
                raw = bank.read_bytes()[: 16 * 1024 * 1024]
            except OSError:
                continue
            for m in _PATHISH.finditer(raw):
                text = m.group(1).decode("utf-8", "replace")
                for candidate in (text, text[1:]):    # a length byte that happens to be "/" sticks to the front
                    if candidate.startswith("/") and os.path.isfile(candidate):
                        found.append(candidate)
                        break
    return list(dict.fromkeys(found))


def spotify_pref_folders() -> list[str]:
    """Folders Spotify's prefs file names for local files (lines like local-files...="/path")."""
    out: list[str] = []
    for base in spotify_config_dirs():
        try:
            text = (base / "prefs").read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            key, eq, value = line.partition("=")
            if not eq or "local" not in key.lower():
                continue
            for m in re.finditer(r'"(/[^"]+)"', value):
                if os.path.isdir(m.group(1)):
                    out.append(m.group(1))
    return out


def music_folders(configured: Iterable[str] = ()) -> list[str]:
    """The folders to look in: those from Settings, then ~/Music and what Spotify lists. Only folders that exist."""
    wanted = [os.path.expanduser(str(p)).strip() for p in configured if str(p).strip()]
    wanted += [xdg_music_dir(), str(paths._home() / "Music")] + spotify_pref_folders()
    out: list[str] = []
    seen: set[str] = set()
    for p in wanted:
        real = os.path.realpath(p)
        if real not in seen and os.path.isdir(real):
            seen.add(real)
            out.append(real)
    return out


def scan(folders: Iterable[str], limit: int = MAX_FILES, depth: int = MAX_DEPTH) -> list[str]:
    """Every audio file under the folders (hidden folders skipped, loops and huge libraries cut off)."""
    out: list[str] = []
    seen: set[str] = set()
    stack = [(os.path.realpath(f), 0) for f in folders]
    while stack and len(out) < limit:
        folder, level = stack.pop()
        if folder in seen:
            continue
        seen.add(folder)
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            try:
                if e.name.startswith("."):
                    continue
                if e.is_dir(follow_symlinks=True):
                    if level < depth:
                        stack.append((os.path.realpath(e.path), level + 1))
                elif e.name.lower().endswith(AUDIO_EXTS) and e.is_file():
                    out.append(e.path)
                    if len(out) >= limit:
                        break
            except OSError:
                continue
    return list(dict.fromkeys(out))


# ================================================================================================ matching
def match_score(want_title: str, want_artist: str, want_album: str, tags_title: str, tags_artist: str,
                tags_album: str, stem: str) -> int:
    """How well a file fits the song Spotify named: -1 = not it. Title must be the same; artist or album help."""
    if not want_title:
        return -1
    if tags_title:
        if clean_title(tags_title) != want_title:
            return -1
    elif clean_title(stem) != want_title:             # Spotify shows the file name of a file without a title tag
        return -1
    score = 1
    if want_artist and tags_artist:
        have = fold(tags_artist)
        if want_artist in have or first_artist(tags_artist) in want_artist:
            score += 4
        else:
            return -1                                 # same title, other artist: another song
    if want_album and tags_album and fold(tags_album) == fold(want_album):
        score += 2
    return score


class Locator:
    """Finds the audio file of a local song and hands back its picture. All the slow work runs in worker threads."""

    def __init__(self, folders: Callable[[], list[str]]) -> None:
        self._folders = folders
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._tags: dict[str, list] = {}               # path -> [mtime_ns, size, title, artist, album]
        self._loaded = False
        self._dirty = False
        self._listing: list[str] = []
        self._listing_at = 0.0
        self._results: dict[str, tuple[str, float]] = {}
        self._waiting: dict[str, list[Callable[[str], None]]] = {}
        self._path = paths.cache_dir() / "localfiles.json"
        self.generation = 0

    # ----------------------------------------------------------------------------------------- disk
    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            data = json.loads(self._path.read_text())
            items = data.get("tags") if isinstance(data, dict) else None
            if isinstance(items, dict):
                for k, v in items.items():
                    if isinstance(v, list) and len(v) == 5 and isinstance(v[0], int) and isinstance(v[1], int) \
                            and all(isinstance(x, str) for x in v[2:]):
                        self._tags[str(k)] = v
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            self._dirty = False
            items = dict(list(self._tags.items())[-MAX_TAGS:])
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"v": 1, "tags": items}, ensure_ascii=False))
            tmp.replace(self._path)
        except OSError:
            pass

    # ------------------------------------------------------------------------------------- listing
    def forget(self) -> None:
        """The folders changed (or files were added): look again."""
        with self._lock:
            self._listing = []
            self._listing_at = 0.0
            self._results.clear()
            self.generation += 1

    def files(self) -> list[str]:
        with self._scan_lock:
            with self._lock:
                if self._listing and time.monotonic() - self._listing_at < KEEP_LISTING:
                    return self._listing
            listing = scan(self._folders())
            known = set(listing)
            listing += [p for p in spotify_local_files() if p not in known]
            with self._lock:
                self._listing = listing
                self._listing_at = time.monotonic()
            return listing

    def tags(self, path: str) -> Optional[list]:
        """[mtime_ns, size, title, artist, album] for a file (read once, then remembered)."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        with self._lock:
            self._load()
            have = self._tags.get(path)
        if have is not None and have[0] == st.st_mtime_ns and have[1] == st.st_size:
            return have
        t = read_tags(path)
        entry = [st.st_mtime_ns, st.st_size, t.title, t.artist, t.album]
        with self._lock:
            self._tags[path] = entry
            self._dirty = True
        return entry

    # ---------------------------------------------------------------------------------------- find
    def find(self, title: str, artists: str, album: str = "", url: str = "") -> str:
        """The path of the audio file for this song, or ''. Blocking."""
        if url.startswith("file://"):
            direct = urllib.parse.unquote(urllib.parse.urlparse(url).path)
            if os.path.isfile(direct):
                return direct
        want = clean_title(title)
        if not want:
            return ""
        want_artist = first_artist(artists)
        listing = self.files()
        near = [p for p in listing if want in clean_title(os.path.splitext(os.path.basename(p))[0])
                or want in fold(os.path.splitext(os.path.basename(p))[0])]
        near_set = set(near)
        rest = [p for p in listing if p not in near_set]
        best, best_score = "", 0
        perfect = 5 + (2 if fold(album) else 0)           # title, artist and (when Spotify says one) album all agree
        enough = 5 if want_artist else 1                  # good enough to stop looking in the files that are further away
        for group in (near, rest):
            for p in group:
                entry = self.tags(p)
                if entry is None:
                    continue
                s = match_score(want, want_artist, album, entry[2], entry[3], entry[4],
                                os.path.splitext(os.path.basename(p))[0])
                if s > best_score:
                    best, best_score = p, s
                    if s >= perfect:
                        break
            if best_score >= enough:
                break
        self._save()
        return best

    def cover(self, title: str, artists: str, album: str = "", url: str = "") -> str:
        """Blocking: the picture file for a local song, or ''."""
        key = cache_key(title, artists)
        with self._lock:
            hit = self._results.get(key)
        if hit is not None:
            path, at = hit
            if path and os.path.isfile(path):
                return path
            if not path and time.monotonic() - at < KEEP_MISSING:
                return ""
        generation = self.generation
        found = self.find(title, artists, album, url)
        picture = cover_for_file(found) if found else ""
        if picture:
            prune_covers()
        with self._lock:
            if generation == self.generation:
                self._results[key] = (picture, time.monotonic())
        return picture

    def known(self, title: str, artists: str) -> Optional[str]:
        """The picture if it was found earlier ('' if known missing), None if not asked yet. Never blocks."""
        key = cache_key(title, artists)
        with self._lock:
            hit = self._results.get(key)
        if hit is None:
            return None
        path, at = hit
        if path:
            return path if os.path.isfile(path) else None
        return "" if time.monotonic() - at < KEEP_MISSING else None

    def request(self, title: str, artists: str, album: str, done: Callable[[str], None],
                alive: Optional[Callable[[], bool]] = None, url: str = "") -> None:
        """done(path) on the main loop, soon: '' if the file or its picture can't be found."""
        if not clean_title(title):
            done("")
            return
        key = cache_key(title, artists)
        hit = self.known(title, artists)
        if hit is not None:
            done(hit)
            return
        waiting = self._waiting.get(key)
        if waiting is not None:
            waiting.append(done)
            return
        self._waiting[key] = [done]

        def finished(path: str) -> None:
            for cb in self._waiting.pop(key, []):
                cb(path or "")

        bg(lambda: self.cover(title, artists, album, url), finished, lambda _exc: finished(""), pooled=True)
