"""Word-by-word lyrics: timing from LRC / Spicy Lyrics / estimates, the Spicy client, lookup order, view maths."""

import json
import stat

import pytest

from fake_web import SYNCED_NORTHERN
from glass_player import lrc, lyrics, spicy

TRACK = "4uLU6hMCjMI75M1A2tKUQC"
KEY = "sl_sk_testkey12345"


# ------------------------------------------------------------------------------------ lrc word timing
def test_enhanced_lrc_gives_timed_words():
    lines = lrc.parse("[00:10.00]<00:10.00>Hel<00:10.40>lo <00:10.80>world<00:11.50>")
    assert len(lines) == 1 and lines[0].text == "Hello world"
    assert [w.text for w in lines[0].words] == ["Hel", "lo ", "world"]
    assert lines[0].words[0].start == pytest.approx(10.0) and lines[0].words[2].end == pytest.approx(11.5)
    assert lrc.has_word_timing(lines)


def test_plain_lrc_has_no_word_timing_until_estimated():
    lines = lrc.parse("[00:01.00]one two three\n[00:05.00]four five")
    assert not lrc.has_word_timing(lines)
    done = lrc.finalize(lines, 20.0)
    assert all(l.words and l.estimated for l in done)
    assert not lrc.has_word_timing(done)                       # estimated is not "someone timed it"


def test_estimate_stays_inside_the_line_and_in_order():
    line = lrc.Line(10.0, "a considerably long line of words to sing")
    est = lrc.estimate_words(line, until=12.0)                  # the next line starts in 2 s
    assert est.words[0].start == pytest.approx(10.0)
    assert est.end <= 12.0
    assert all(a.end == pytest.approx(b.start) for a, b in zip(est.words, est.words[1:]))
    assert "".join(w.text for w in est.words).strip() == line.text


def test_estimate_gives_long_words_more_time():
    est = lrc.estimate_words(lrc.Line(0.0, "a extraordinarily"), until=10.0)
    short, long_ = est.words
    assert (long_.end - long_.start) > (short.end - short.start)


def test_estimate_leaves_gaps_and_timed_lines_alone():
    gap = lrc.Line(3.0, "")
    assert lrc.estimate_words(gap, 9.0) == gap
    timed = lrc.Line(1.0, "hi", (lrc.Word(1.0, 1.4, "hi"),), 1.4)
    assert lrc.estimate_words(timed, 9.0) is timed


def test_finalize_sets_line_ends_and_fixes_zero_length_words():
    lines = [lrc.Line(1.0, "ab cd", (lrc.Word(1.0, 1.0, "ab "), lrc.Word(1.5, 1.5, "cd")), 0.0),
             lrc.Line(6.0, "next")]
    done = lrc.finalize(lines, 30.0)
    first = done[0]
    assert all(w.end > w.start for w in first.words) and first.end >= first.words[-1].end
    assert not first.estimated
    assert done[1].end > 6.0


def test_finalize_without_estimates_leaves_untimed_lines_bare():
    done = lrc.finalize([lrc.Line(1.0, "plain")], 10.0, estimate=False)
    assert done[0].words == () and done[0].end > 1.0


def test_word_fractions():
    words = (lrc.Word(1.0, 2.0, "a "), lrc.Word(2.0, 4.0, "b"))
    assert lrc.word_fractions(words, 0.5) == [0.0, 0.0]
    assert lrc.word_fractions(words, 1.5) == [0.5, 0.0]
    assert lrc.word_fractions(words, 3.0) == [1.0, 0.5]
    assert lrc.word_fractions(words, 9.0) == [1.0, 1.0]


# ------------------------------------------------------------------------------------- Spicy: parsing
SYLLABLE = {
    "Type": "Syllable", "source": "spicy_lyrics",
    "UploadAttribution": {"Uploader": {"username": "alice", "url": "https://example.org/alice"},
                          "Maker": {"username": "bob<b>", "url": "javascript:alert(1)"}},
    "Content": [
        {"Type": "Vocal", "OppositeAligned": False,
         "Lead": {"StartTime": 1.0, "EndTime": 3.0, "Syllables": [
             {"Text": "Hel", "StartTime": 1.0, "EndTime": 1.4, "IsPartOfWord": True},
             {"Text": "lo", "StartTime": 1.4, "EndTime": 1.9, "IsPartOfWord": False},
             {"Text": "world", "StartTime": 2.0, "EndTime": 3.0, "IsPartOfWord": False}]},
         "Background": [{"StartTime": 2.5, "EndTime": 3.0, "Syllables": [
             {"Text": "ooh", "StartTime": 2.5, "EndTime": 3.0, "IsPartOfWord": False}]}]},
        {"Type": "Vocal", "OppositeAligned": True,
         "Lead": {"StartTime": 14.0, "EndTime": 16.0, "Syllables": [
             {"Text": "answer", "StartTime": 14.0, "EndTime": 16.0, "IsPartOfWord": False}]}},
    ],
}


def test_spicy_syllables_become_timed_words_with_duet_and_background():
    parsed = spicy.parse(SYLLABLE)
    assert parsed.kind == "syllable"
    first = next(l for l in parsed.lines if l.text)
    assert first.text == "Hello world"                                        # the ad-lib is kept apart, to go below
    assert first.sub_text == "ooh" and [w.text for w in first.sub_words] == ["ooh"]
    assert first.sub_words[0].start == 2.5 and first.end == pytest.approx(3.0)
    assert [w.text for w in first.words][:3] == ["Hel", "lo ", "world"]       # syllables join, words get a space
    assert first.words[0].start == 1.0 and not first.right
    answer = [l for l in parsed.lines if l.text][1]
    assert answer.right and answer.text == "answer"
    assert lrc.has_word_timing(parsed.lines)


def test_spicy_long_pause_becomes_a_gap_row():
    lines = spicy.parse(SYLLABLE).lines
    gaps = [l for l in lines if not l.text]
    assert gaps and gaps[0].time == pytest.approx(3.0)


def test_spicy_credits_are_safe():
    credits = dict(spicy.parse(SYLLABLE).credits)
    assert "Spicy Lyrics" in credits and credits["Spicy Lyrics"].startswith("https://")
    assert credits["synced by alice"] == "https://example.org/alice"
    assert credits["made by bob<b>"] == ""                                       # not https: no link


def test_spicy_line_and_static_bodies():
    line = spicy.parse({"Type": "Line", "Content": [
        {"Type": "Vocal", "Text": "first", "StartTime": 1, "EndTime": 3, "OppositeAligned": False},
        {"Type": "Vocal", "Text": "second", "StartTime": 4, "EndTime": 6, "OppositeAligned": True}]})
    assert line.kind == "line" and [l.text for l in line.lines] == ["first", "second"] and line.lines[1].right
    assert not lrc.has_word_timing(line.lines)
    static = spicy.parse({"Type": "Static", "Lines": [{"Text": "a"}, {"Text": "b"}]})
    assert static.kind == "static" and static.plain == "a\nb" and static.lines == []


@pytest.mark.parametrize("body", [None, {}, [], "x", {"Type": "Syllable", "Content": "no"},
                                  {"Type": "Syllable", "Content": [{"Lead": {"Syllables": [{"Text": "x", "StartTime": "NaN"}]}}]},
                                  {"Type": "Static", "Lines": [{"Text": ""}]}])
def test_spicy_garbage_parses_to_nothing(body):
    assert spicy.parse(body).kind == "none"


# --------------------------------------------------------------------------------------- Spicy: client
@pytest.fixture
def spicy_web(web, monkeypatch):
    monkeypatch.setenv("GLASS_SPICY_URL", f"{web.base}/spicy")
    monkeypatch.delenv("GLASS_SPICY_KEY", raising=False)
    web.spicy_key = KEY
    web.spicy[TRACK] = SYLLABLE
    return web


def test_key_file_is_private_and_not_in_config(spicy_web, env):
    spicy.save_key(KEY)
    path = spicy.key_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert spicy.load_key() == KEY
    from glass_player import config
    assert KEY not in json.dumps(config.load())
    assert spicy.masked(KEY) == "sl_sk_…2345" and KEY not in spicy.masked(KEY)
    spicy.clear_key()
    assert spicy.load_key() == ""


@pytest.mark.parametrize("bad", ["", "hello", "sl_xx_abcdefghij", "sl_sk_short", "sl_sk_has space inside1"])
def test_bad_keys_are_refused(spicy_web, bad):
    with pytest.raises(ValueError):
        spicy.save_key(bad)


def test_fetch_sends_the_key_only_to_the_api_and_caches(spicy_web):
    body = spicy.fetch(TRACK, KEY)
    assert body["Type"] == "Syllable"
    assert spicy_web.last("/spicy/v1/lyrics/")["auth"] == f"Bearer {KEY}"
    assert spicy.fetch(TRACK, KEY) == body
    assert spicy_web.count("/spicy/v1/lyrics/") == 1                              # second answer came from the cache
    spicy.fetch(TRACK, KEY, force=True)
    assert spicy_web.count("/spicy/v1/lyrics/") == 2


def test_not_found_is_remembered(spicy_web):
    other = "0123456789abcdefghijAB"
    assert spicy.fetch(other, KEY) is None and spicy.fetch(other, KEY) is None
    assert spicy_web.count("/spicy/v1/lyrics/") == 1


def test_invalid_ids_never_leave_the_machine(spicy_web):
    assert spicy.fetch("../../etc/passwd", KEY) is None
    assert spicy.fetch("", KEY) is None
    assert spicy_web.count("/spicy/") == 0


def test_a_redirect_is_not_followed_so_the_key_cannot_travel(spicy_web):
    spicy_web.spicy_redirect = True
    with pytest.raises(spicy.SpicyError) as err:
        spicy.fetch(TRACK, KEY, force=True)
    assert err.value.kind == "other"
    assert spicy_web.count("/elsewhere/") == 0


@pytest.mark.parametrize("status,kind", [(401, "key"), (403, "key"), (429, "limit"), (503, "busy"), (418, "other")])
def test_error_kinds(spicy_web, status, kind):
    spicy_web.spicy_status = status
    with pytest.raises(spicy.SpicyError) as err:
        spicy.fetch(TRACK, KEY, force=True)
    assert err.value.kind == kind


def test_wrong_key_is_a_key_error_and_nothing_cached(spicy_web):
    with pytest.raises(spicy.SpicyError) as err:
        spicy.fetch(TRACK, "sl_sk_notthekey000000")
    assert err.value.kind == "key"
    assert spicy.fetch(TRACK, KEY)["Type"] == "Syllable"


def test_no_key_and_no_cache_is_a_key_error(spicy_web):
    with pytest.raises(spicy.SpicyError) as err:
        spicy.fetch(TRACK, "")
    assert err.value.kind == "key"


def test_unreachable_server_is_a_network_error(spicy_web, monkeypatch):
    monkeypatch.setenv("GLASS_SPICY_URL", "http://127.0.0.1:1")
    with pytest.raises(spicy.SpicyError) as err:
        spicy.fetch(TRACK, KEY, force=True)
    assert err.value.kind == "network"


# -------------------------------------------------------------------------------------- lookup order
def _lookup(web, **kw):
    web.exact[("Northern Lights", "The Fakers", None)] = {
        "id": 7, "trackName": "Northern Lights", "artistName": "The Fakers", "albumName": "Test Pressing",
        "duration": 200, "syncedLyrics": SYNCED_NORTHERN, "plainLyrics": "x"}
    return lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0, **kw)


def test_word_timed_spicy_beats_lrclib(spicy_web):
    found = _lookup(spicy_web, spotify_id=TRACK, spicy_key=KEY)
    assert found.source == "spicy" and found.word_synced
    assert ("Spicy Lyrics", spicy.HOME_PAGE) in found.credits


def test_without_a_key_spicy_is_never_asked(spicy_web):
    found = _lookup(spicy_web, spotify_id=TRACK, spicy_key="")
    assert found.source == "lrclib" and spicy_web.count("/spicy/") == 0


def test_a_hand_picked_version_beats_spicy(spicy_web):
    rec = {"id": 9, "trackName": "Northern Lights", "artistName": "The Fakers", "albumName": "Test Pressing",
           "duration": 200, "syncedLyrics": "[00:01.00]picked by hand"}
    lyrics.pin("Northern Lights", ["The Fakers"], "Test Pressing", 200.0, rec)
    found = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0, spotify_id=TRACK, spicy_key=KEY)
    assert found.source == "lrclib" and found.synced[0].text == "picked by hand"
    assert spicy_web.count("/spicy/") == 0


def test_spicy_trouble_falls_back_to_lrclib_and_reports_it(spicy_web):
    spicy_web.spicy_status = 429
    notices: list = []
    found = _lookup(spicy_web, spotify_id=TRACK, spicy_key=KEY, notices=notices)
    assert found.source == "lrclib" and found.synced
    assert notices and notices[0][0] == "limit"


def test_line_timed_spicy_beats_synced_lrclib_because_it_is_timed_for_this_track(spicy_web):
    spicy_web.spicy[TRACK] = {"Type": "Line", "Content": [
        {"Type": "Vocal", "Text": "spicy line", "StartTime": 1, "EndTime": 3, "OppositeAligned": False}]}
    found = _lookup(spicy_web, spotify_id=TRACK, spicy_key=KEY)
    assert found.source == "spicy" and found.synced[0].text == "spicy line"
    assert spicy_web.count("/api/get") == 0                       # LRCLIB wasn't even needed


def test_static_spicy_loses_to_synced_lrclib_but_beats_plain_only(spicy_web):
    spicy_web.spicy[TRACK] = {"Type": "Static", "Lines": [{"Text": "just text"}]}
    assert _lookup(spicy_web, spotify_id=TRACK, spicy_key=KEY).source == "lrclib"
    spicy_web.exact[("Northern Lights", "The Fakers", None)]["syncedLyrics"] = ""
    spicy_web.exact[("Northern Lights", "The Fakers", None)]["plainLyrics"] = ""
    lyrics.clear_cache()
    found = lyrics.lookup("Northern Lights", ["The Fakers"], "Test Pressing", 200.0, force=True, spotify_id=TRACK, spicy_key=KEY)
    assert found.source == "spicy" and found.plain
