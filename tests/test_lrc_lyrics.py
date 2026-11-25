import json

import pytest

from fake_web import SYNCED_NORTHERN
from glass_player import lrc, lyrics


# ------------------------------------------------------------------------------- lrc

def test_parse_basic_and_sorted():
    lines = lrc.parse("[ar:Someone]\n[00:12.50]second\n[00:05.00]first\n[01:02.5]third\n")
    assert [(l.time, l.text) for l in lines] == [(5.0, "first"), (12.5, "second"), (62.5, "third")]


def test_parse_multiple_stamps_and_word_stamps():
    lines = lrc.parse("[00:10.00][00:30.00]chorus line\n[00:20.00]<00:20.00>word <00:20.40>by <00:20.80>word\n")
    assert [(l.time, l.text) for l in lines] == [(10.0, "chorus line"), (20.0, "word by word"), (30.0, "chorus line")]


def test_parse_fraction_digits():
    lines = lrc.parse("[00:01.5]a\n[00:02.05]b\n[00:03.123]c\n[00:04]d\n")
    assert [l.time for l in lines] == [1.5, 2.05, 3.123, 4.0]


def test_parse_offset_tag_moves_lines_earlier():
    lines = lrc.parse("[offset:+500]\n[00:10.00]a\n[00:00.20]b\n")
    assert [(l.time, l.text) for l in lines] == [(0.0, "b"), (9.5, "a")]


def test_empty_lines_are_gaps_and_collapse():
    lines = lrc.parse("[00:01.00]a\n[00:05.00]\n[00:06.00]\n[00:09.00]b\n[00:12.00]\n")
    assert [(l.time, l.text) for l in lines] == [(1.0, "a"), (5.0, ""), (9.0, "b")]


def test_parse_without_stamps_is_empty():
    assert lrc.parse("just\nplain words\n") == []
    assert lrc.parse("") == []


def test_crlf_and_blank_lines():
    assert len(lrc.parse("[00:01.00]a\r\n\r\n[00:02.00]b\r\n")) == 2


def test_active_index():
    times = [5.0, 10.0, 20.0]
    assert lrc.active_index(times, 0.0) == -1
    assert lrc.active_index(times, 5.0) == 0
    assert lrc.active_index(times, 9.99) == 0
    assert lrc.active_index(times, 10.0) == 1
    assert lrc.active_index(times, 999) == 2
    assert lrc.active_index([], 3.0) == -1


def test_plain_lines_and_fmt_time():
    assert lrc.plain_lines("a\n\n\n\nb\n\n") == ["a", "", "b"]
    assert lrc.fmt_time(0) == "0:00"
    assert lrc.fmt_time(75.9) == "1:15"
    assert lrc.fmt_time(-3) == "0:00"


# --------------------------------------------------------------------------- lyrics

def rec(id=1, title="Northern Lights", artist="The Fakers", album="Test Pressing", duration=200, synced=SYNCED_NORTHERN,
        plain="First line of the song\nSecond line comes in here", instrumental=False):
    return {"id": id, "trackName": title, "artistName": artist, "albumName": album, "duration": duration,
            "instrumental": instrumental, "plainLyrics": plain, "syncedLyrics": synced}


def test_clean_title():
    assert lyrics.clean_title("Song - 2011 Remaster") == "Song"
    assert lyrics.clean_title("Song (feat. Someone)") == "Song"
    assert lyrics.clean_title("Song [Live at Wembley]") == "Song"
    assert lyrics.clean_title("Song - Radio Edit") == "Song"
    assert lyrics.clean_title("Song - Part 2") == "Song - Part 2"        # not a version note
    assert lyrics.clean_title("(Remastered)") == "(Remastered)"          # never returns an empty title


def test_best_match_prefers_synced_title_artist_and_duration():
    records = [
        rec(1, synced=None, duration=200),
        rec(2, duration=214),                                    # too far away: another recording
        rec(3, title="Northern Lights (Live)", duration=203),
        rec(4, duration=201),
    ]
    assert lyrics.best_match(records, "Northern Lights", "The Fakers", 200)["id"] == 4
    assert lyrics.best_match(records, "Northern Lights", "The Fakers", 200, require_synced=True)["id"] == 4
    assert lyrics.best_match([rec(1, synced=None)], "Northern Lights", "The Fakers", 200, require_synced=True) is None
    assert lyrics.best_match([{"id": 9, "duration": 200}], "x", "y", 200) is None     # nothing to show


def test_exact_hit_then_cache(web):
    web.exact[("Northern Lights", "The Fakers", "Test Pressing")] = rec()
    got = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)
    assert got.kind == "synced" and got.lrclib_id == 1 and len(got.synced) == 13   # 12 sung lines + 1 gap
    assert web.last("/lrclib/api/get")["query"]["duration"] == "200"
    assert web.last("/lrclib/api/get")["query"]["artist_name"] == "The Fakers"
    before = web.count("/lrclib")
    again = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)
    assert again.lrclib_id == 1 and web.count("/lrclib") == before           # served from disk


def test_album_mismatch_retries_without_album(web):
    web.exact[("Northern Lights", "The Fakers", None)] = rec()
    got = lyrics.lookup("Northern Lights", ["The Fakers"], "Deluxe Edition", 200.0)
    assert got.kind == "synced"
    gets = [r for r in web.requests if r["path"] == "/lrclib/api/get"]
    assert len(gets) == 2 and "album_name" in gets[0]["query"] and "album_name" not in gets[1]["query"]


def test_search_with_cleaned_title(web):
    web.search_db.append(rec(5, title="Second Song", duration=185))
    got = lyrics.lookup("Second Song - 2011 Remaster", ["The Fakers", "Guest Voice"], "Test Pressing", 185.0)
    assert got.lrclib_id == 5
    searches = [r["query"]["track_name"] for r in web.requests if r["path"] == "/lrclib/api/search"]
    assert searches == ["Second Song - 2011 Remaster", "Second Song"]
    assert all(r["query"]["artist_name"] == "The Fakers" for r in web.requests if r["path"] == "/lrclib/api/search")


def test_plain_only_hit_is_upgraded_to_synced(web):
    web.exact[("Northern Lights", "The Fakers", "Test Pressing")] = rec(12, synced=None)
    web.search_db.append(rec(13))
    got = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)
    assert got.kind == "synced" and got.lrclib_id == 13


def test_plain_only_stays_plain_when_nothing_better(web):
    web.exact[("Northern Lights", "The Fakers", "Test Pressing")] = rec(12, synced=None)
    got = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)
    assert got.kind == "plain" and got.lrclib_id == 12


def test_instrumental(web):
    web.exact[("No Words Here", "Solo Act", "Quiet")] = rec(20, title="No Words Here", artist="Solo Act", album="Quiet",
                                                             duration=240, synced=None, plain=None, instrumental=True)
    got = lyrics.lookup("No Words Here", ["Solo Act"], "Quiet", 240.0)
    assert got.kind == "instrumental"


def test_not_found_is_cached_for_a_day(web, env):
    assert lyrics.lookup("Nothing", ["Nobody"], "None", 100.0) is None
    before = web.count("/lrclib")
    assert before > 0
    assert lyrics.lookup("Nothing", ["Nobody"], "None", 100.0) is None
    assert web.count("/lrclib") == before
    # ...but a forced lookup asks again, and an old "not found" expires
    lyrics.lookup("Nothing", ["Nobody"], "None", 100.0, force=True)
    assert web.count("/lrclib") > before
    key = lyrics.cache_key("Nothing", ["Nobody"], "None", 100.0)
    path = lyrics._cache_path(key)
    entry = json.loads(path.read_text())
    entry["t"] -= 2 * 24 * 3600
    path.write_text(json.dumps(entry))
    web.search_db.append(rec(30, title="Nothing", artist="Nobody", album="None", duration=100))
    assert lyrics.lookup("Nothing", ["Nobody"], "None", 100.0).lrclib_id == 30


def test_offline_raises_and_caches_nothing(web, monkeypatch):
    monkeypatch.setenv("GLASS_LRCLIB_URL", "http://127.0.0.1:9")          # nothing listens on the discard port
    with pytest.raises(lyrics.LyricsError):
        lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)
    monkeypatch.setenv("GLASS_LRCLIB_URL", f"{web.base}/lrclib")
    web.exact[("Northern Lights", "The Fakers", "Test Pressing")] = rec()
    assert lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0).kind == "synced"


def test_busy_server_raises(web):
    web.lrclib_down = True
    with pytest.raises(lyrics.LyricsError):
        lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)


def test_pin_overrides_and_search_records(web):
    web.search_db.extend([rec(40, title="Other Title", artist="Other Artist"), rec(41, title="Northern Lights Demo")])
    found = lyrics.search_records("northern lights")
    assert [r["id"] for r in found] == [41]
    assert lyrics.search_records("   ") == []
    got = lyrics.pin("Northern Lights", ["The Fakers"], "Test Pressing", 200.0, found[0])
    assert got.lrclib_id == 41
    again = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0)
    assert again.lrclib_id == 41
    assert lyrics.clear_cache() == 1


def test_offset_key_ignores_album_and_case():
    assert lyrics.offset_key("Song", ["A", "B"]) == lyrics.offset_key("SONG", ["a", "b"])
    assert lyrics.cache_key("Song", ["A"], "Alb1", 200) != lyrics.cache_key("Song", ["A"], "Alb2", 200)
