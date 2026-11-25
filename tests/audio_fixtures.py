"""Tiny audio files built by hand (tags only, no sound) so the cover reader can be tested without ffmpeg or mutagen."""

from __future__ import annotations

import base64
import struct
import zlib


def png(r: int = 255, g: int = 128, b: int = 0, size: int = 4) -> bytes:
    """A real, valid PNG filled with one colour."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes((r, g, b)) * size for _ in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


JPEG = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00" + b"\x00" * 20 + b"\xff\xd9"      # starts like a JPEG: enough to sniff


def syncsafe(n: int) -> bytes:
    return bytes(((n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F))


def _text(encoding: int, value: str) -> bytes:
    if encoding == 0:
        return b"\x00" + value.encode("latin-1")
    if encoding == 1:
        return b"\x01" + b"\xff\xfe" + value.encode("utf-16-le")
    if encoding == 2:
        return b"\x02" + value.encode("utf-16-be")
    return b"\x03" + value.encode("utf-8")


def id3(version: int = 3, title: str = "", artist: str = "", album: str = "", picture: bytes = b"",
        picture_type: int = 3, encoding: int = 3, mime: bytes = b"image/png", unsync_tag: bool = False,
        extended: bool = False, extra_pictures: tuple = (), padding: int = 64, grouping: bool = False) -> bytes:
    """An ID3v2.2 / 2.3 / 2.4 tag followed by a little fake audio."""
    if version == 2:
        encoding = min(encoding, 1)
    frames = []

    def frame(fid: str, body: bytes) -> bytes:
        if version == 2:
            return fid.encode() + len(body).to_bytes(3, "big") + body
        flags = b"\x00\x00"
        if grouping:
            body = b"\x01" + body
            flags = b"\x00\x40" if version == 4 else b"\x00\x20"
        size = syncsafe(len(body)) if version == 4 else struct.pack(">I", len(body))
        return fid.encode() + size + flags + body

    ids = {2: ("TT2", "TP1", "TAL", "PIC"), 3: ("TIT2", "TPE1", "TALB", "APIC"), 4: ("TIT2", "TPE1", "TALB", "APIC")}[version]
    if title:
        frames.append(frame(ids[0], _text(encoding, title)))
    if artist:
        frames.append(frame(ids[1], _text(encoding, artist)))
    pics = ([(picture_type, picture)] if picture else []) + list(extra_pictures)
    for kind, data in pics:
        if version == 2:
            body = bytes((encoding,)) + b"PNG" + bytes((kind,)) + (b"\x00\x00" if encoding == 1 else b"\x00") + data
        else:
            desc = b"\x00\x00" if encoding in (1, 2) else b"\x00"
            body = bytes((encoding,)) + mime + b"\x00" + bytes((kind,)) + desc + data
        frames.append(frame(ids[3], body))
    if album:
        frames.append(frame(ids[2], _text(encoding, album)))
    body = b"".join(frames)
    ext = b""
    flags = 0
    if extended and version in (3, 4):
        flags |= 0x40
        if version == 4:                                  # size (counts itself), one flag byte, the flag byte
            ext = syncsafe(6) + b"\x01\x00"
        else:                                             # size (without itself) = 6: flags(2) + padding size(4)
            ext = struct.pack(">I", 6) + b"\x00\x00" + b"\x00\x00\x00\x00"
    body = ext + body + b"\x00" * padding
    if unsync_tag and version < 4:
        flags |= 0x80
        body = body.replace(b"\xff", b"\xff\x00")
    return b"ID3" + bytes((version, 0, flags)) + syncsafe(len(body)) + body + b"\xff\xfb\x90\x00" + b"\x00" * 64


def vorbis_comment(title: str = "", artist: str = "", album: str = "", extra: tuple = ()) -> bytes:
    items = []
    if title:
        items.append(("TITLE", title))
    if artist:
        items.append(("ARTIST", artist))
    if album:
        items.append(("ALBUM", album))
    items.extend(extra)
    out = struct.pack("<I", 7) + b"glass-x" + struct.pack("<I", len(items))
    for k, v in items:
        raw = f"{k}={v}".encode("utf-8")
        out += struct.pack("<I", len(raw)) + raw
    return out


def flac_picture(data: bytes, kind: int = 3, mime: bytes = b"image/png") -> bytes:
    return (struct.pack(">II", kind, len(mime)) + mime + struct.pack(">I", 0) + struct.pack(">IIII", 4, 4, 24, 0)
            + struct.pack(">I", len(data)) + data)


def flac(title: str = "", artist: str = "", album: str = "", picture: bytes = b"", picture_first: bool = False) -> bytes:
    streaminfo = b"\x00" * 34
    blocks = [(0, streaminfo)]
    comment = (4, vorbis_comment(title, artist, album))
    pic = [(6, flac_picture(picture))] if picture else []
    blocks += (pic + [comment]) if picture_first else ([comment] + pic)
    blocks.append((1, b"\x00" * 16))                  # padding
    out = b"fLaC"
    for i, (kind, body) in enumerate(blocks):
        last = 0x80 if i == len(blocks) - 1 else 0
        out += bytes((last | kind,)) + len(body).to_bytes(3, "big") + body
    return out + b"\xff\xf8" + b"\x00" * 32


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _item(kind: bytes, flags: int, value: bytes) -> bytes:
    return _box(kind, _box(b"data", struct.pack(">I", flags) + b"\x00\x00\x00\x00" + value))


def mp4(title: str = "", artist: str = "", album: str = "", picture: bytes = b"", moov_last: bool = True) -> bytes:
    items = b""
    if title:
        items += _item(b"\xa9nam", 1, title.encode())
    if artist:
        items += _item(b"\xa9ART", 1, artist.encode())
    if album:
        items += _item(b"\xa9alb", 1, album.encode())
    if picture:
        items += _item(b"covr", 14 if picture[:4] == b"\x89PNG" else 13, picture)
    meta = _box(b"meta", b"\x00\x00\x00\x00" + _box(b"hdlr", b"\x00" * 24) + _box(b"ilst", items))
    moov = _box(b"moov", _box(b"mvhd", b"\x00" * 100) + _box(b"udta", meta))
    ftyp = _box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42isom")
    mdat = _box(b"mdat", b"\x00" * 200)
    return ftyp + mdat + moov if moov_last else ftyp + moov + mdat


def _crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def ogg_page(packet_parts: bytes, serial: int = 7, seq: int = 0, header_type: int = 0, continued: bool = False,
             finished: bool = True) -> bytes:
    """One Ogg page holding `packet_parts` (up to 255 * 255 bytes). `finished` False leaves the packet open."""
    n = len(packet_parts)
    lacing = [255] * (n // 255)
    if finished:
        lacing.append(n % 255)
    elif n % 255:
        raise ValueError("an unfinished page must hold a multiple of 255 bytes")
    if continued:
        header_type |= 1
    head = b"OggS" + bytes((0, header_type)) + struct.pack("<qIII", 0, serial, seq, 0) + bytes((len(lacing),)) + bytes(lacing)
    page = head + packet_parts
    crc = _crc(page)
    return page[:22] + struct.pack("<I", crc) + page[26:]


def ogg(kind: str = "vorbis", title: str = "", artist: str = "", album: str = "", picture: bytes = b"",
        split_pages: bool = True) -> bytes:
    """An Ogg Vorbis or Opus file with real page framing; a big comment packet is spread over several pages."""
    extra = (("METADATA_BLOCK_PICTURE", base64.b64encode(flac_picture(picture)).decode()),) if picture else ()
    comment = vorbis_comment(title, artist, album, extra)
    if kind == "opus":
        first, comment = b"OpusHead\x01\x02" + b"\x00" * 17, b"OpusTags" + comment
    else:
        first, comment = b"\x01vorbis" + b"\x00" * 23, b"\x03vorbis" + comment + b"\x01"
    out = ogg_page(first, header_type=2, seq=0)
    seq = 1
    if split_pages and len(comment) > 255 * 4:
        chunk = 255 * 4
        parts = [comment[i:i + chunk] for i in range(0, len(comment), chunk)]
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            if not last:
                out += ogg_page(part, seq=seq, continued=i > 0, finished=False)
            else:
                out += ogg_page(part, seq=seq, continued=i > 0, finished=True)
            seq += 1
    else:
        out += ogg_page(comment, seq=seq)
    return out + ogg_page(b"\x05vorbis" + b"\x00" * 20, seq=seq + 1)
