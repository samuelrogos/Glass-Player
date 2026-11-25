"""0.3.0: Spotify's own volume, covers and Liked-Songs entries for local files, queue and search calls."""

import json
import time

import pytest
from gi.repository import GLib

from fake_web import catalog_track, spotify_local, spotify_playlist, spotify_track
from glass_player import library as lib_mod
from glass_player import localart, volumecli
from glass_player import spotify_api as sp
from glass_player.library import LIKED, SEARCH, Library
from glass_player.playcursor import local_ident
from test_spotify import logged_in


def pump(cond, timeout=6.0):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        if cond():
            return True
        time.sleep(0.01)
    return False


# ------------------------------------------------------------------------------------- volume

def test_api_volume_reads_and_sets_the_computers_spotify(web):
    api = sp.Spotify(logged_in(web))
    web.volume = 37
    assert api.volume() == 37
    api.set_volume(80)
    assert web.volume == 80
    req = web.last("/v1/me/player/volume", "PUT")
    assert req["query"]["volume_percent"] == "80" and req["query"]["device_id"] == "dev-pc"
    api.set_volume(250)
    assert web.volume == 100
    api.set_volume(-4)
    assert web.volume == 0


def test_api_volume_unknown_when_the_device_does_not_say(web):
    web.devices = [{"id": "dev-pc", "name": "bigbox", "type": "Smartphone", "is_active": True}]
    assert sp.Spotify(logged_in(web)).volume() is None


def test_api_volume_needs_premium(web):
    web.play_error = "premium"
    with pytest.raises(sp.SpotifyError) as err:
        sp.Spotify(logged_in(web)).set_volume(10)
    assert err.value.kind == "premium"


@pytest.mark.parametrize("words,expected", [
    (["get"], ("get", 0)), (["set", "40"], ("set", 40)), (["set", "140"], ("set", 100)), (["set", "-3"], ("set", 0)),
    (["up"], ("delta", 5)), (["down"], ("delta", -5)), (["up", "10"], ("delta", 10)), (["down", "2"], ("delta", -2)),
    (["+5"], ("delta", 5)), (["-5"], ("delta", -5)), (["-2.5"], ("delta", -2)),
])
def test_volume_request_parsing(words, expected):
    assert volumecli.parse_request(words) == expected


@pytest.mark.parametrize("words", [[], ["set"], ["louder"], ["set", "abc"]])
def test_volume_request_rejects_nonsense(words):
    with pytest.raises(ValueError):
        volumecli.parse_request(words)


def test_volume_cli_get_set_and_step(web, capsys):
    api = sp.Spotify(logged_in(web))
    web.volume = 30
    assert volumecli.run(["get"], api) == 0
    assert capsys.readouterr().out.strip() == "30"
    assert volumecli.run(["+5"], api) == 0
    assert capsys.readouterr().out.strip() == "35" and web.volume == 35
    # a script that asks again straight away is answered from what was just set, not from a stale device list
    assert volumecli.run(["down", "10"], api) == 0
    assert capsys.readouterr().out.strip() == "25" and web.volume == 25
    assert volumecli.run(["set", "90"], api) == 0
    assert web.volume == 90


def test_volume_cli_failures_have_exit_codes(web, capsys, env):
    assert volumecli.run(["sideways"], sp.Spotify(logged_in(web))) == 2
    assert volumecli.run(["get"]) == 1                       # not logged in: scripts fall back to the stream volume
    assert "not logged in" in capsys.readouterr().err
    web.play_error = "premium"
    assert volumecli.run(["set", "10"], sp.Spotify(logged_in(web))) == 1


# ---------------------------------------------------------------------------- queue, search, skip

def test_queue_search_and_skip(web):
    web.catalog = [catalog_track(i, name=f"Tune {i}", artist="Alpha" if i % 2 else "Beta") for i in range(1, 26)]
    web.now_item = web.catalog[0]
    web.queue_next = list(web.catalog[1:4])
    api = sp.Spotify(logged_in(web))
    current, upcoming = api.queue()
    assert current.name == "Tune 1" and [t.name for t in upcoming] == ["Tune 2", "Tune 3", "Tune 4"]
    api.add_to_queue(web.catalog[10]["uri"])
    assert web.last("/v1/me/player/queue", "POST")["query"]["device_id"] == "dev-pc"
    assert [t.name for t in api.queue()[1]][-1] == "Tune 11"
    api.skip_next()
    assert api.queue()[0].name == "Tune 2"
    assert api.now_playing_length() == pytest.approx(182.0)


def test_search_pages_of_ten(web):
    web.catalog = [catalog_track(i, name=f"Tune {i}") for i in range(1, 26)]
    api = sp.Spotify(logged_in(web))
    first, total = api.search_tracks("tune")
    assert len(first) == 10 and total == 25
    assert web.last("/v1/search")["query"]["limit"] == "10"        # development-mode apps are refused anything bigger
    third, _ = api.search_tracks("tune", offset=20)
    assert len(third) == 5 and third[0].name == "Tune 21"
    assert api.search_tracks("   ") == ([], 0)
    assert api.search_tracks("nothing like it")[0] == []


# ------------------------------------------------------------------------------- local covers

@pytest.mark.parametrize("raw,clean", [
    ("Hurt", "hurt"), ("Hurt - Remastered 2011", "hurt"), ("Hurt (feat. Someone)", "hurt"),
    ("Café del Mar [Live]", "cafe del mar"), ("  Song   Name  ", "song name"), ("Song - Radio Edit", "song"),
])
def test_clean_title(raw, clean):
    assert localart.clean_title(raw) == clean


def test_best_cover_wants_the_same_song():
    right = sp.Track(uri="u1", name="Hurt - Remastered", artists="Nine Inch Nails", album="X", image_url="http://img/right")
    other = sp.Track(uri="u2", name="Hurt", artists="Somebody Else", album="Y", image_url="http://img/other")
    nameless = sp.Track(uri="u3", name="Hurt", artists="Nine Inch Nails", album="X", image_url="")
    assert localart.best_cover([other, nameless, right], "Hurt", "Nine Inch Nails, Guest") == "http://img/right"
    assert localart.best_cover([other], "Hurt", "Nine Inch Nails") == ""                # wrong artist, wrong album
    assert localart.best_cover([other], "Hurt", "Nine Inch Nails", album="Y") == "http://img/other"   # album agrees
    assert localart.best_cover([right], "Different", "Nine Inch Nails") == ""
    assert localart.best_cover([right], "", "Nine Inch Nails") == ""


def test_finder_searches_once_and_remembers(web, env):
    web.catalog = [catalog_track(7, name="Local 3", artist="Some Band", album="Demo")]
    api = sp.Spotify(logged_in(web))
    finder = localart.Finder(api)
    got: list[str] = []
    finder.request("Local 3", "Some Band", "Demo", got.append)
    finder.request("Local 3", "Some Band", "Demo", got.append)          # the same song, asked twice while it is queued
    assert pump(lambda: len(got) == 2)
    assert got[0] == got[1] == "http://x/640.jpg" or got[0].startswith("http")
    assert web.count("/v1/search") == 1
    again: list[str] = []
    finder.request("Local 3", "Some Band", "Demo", again.append)        # now from memory, no request
    assert again == [got[0]] and web.count("/v1/search") == 1
    assert finder.cached("Local 3", "Some Band") == got[0]


def test_finder_remembers_misses_on_disk(web, env):
    api = sp.Spotify(logged_in(web))
    finder = localart.Finder(api)
    got: list[str] = []
    finder.request("Not On Spotify", "Garage Band", "", got.append)
    assert pump(lambda: got == [""])
    assert pump(lambda: (env / ".cache" / "glass-player" / "localart.json").exists(), 8.0)
    fresh = localart.Finder(api)                                          # a new run of the app
    before = web.count("/v1/search")
    again: list[str] = []
    fresh.request("Not On Spotify", "Garage Band", "", again.append)
    assert again == [""] and web.count("/v1/search") == before


def test_finder_skips_rows_that_scrolled_away(web, env):
    web.catalog = [catalog_track(1, name="Local 1", artist="Some Band")]
    finder = localart.Finder(sp.Spotify(logged_in(web)))
    finder.request("Local 0", "Some Band", "", lambda u: None, alive=lambda: False)
    got: list[str] = []
    finder.request("Local 1", "Some Band", "", got.append, alive=lambda: True)
    assert pump(lambda: len(got) == 1)
    queries = [r["query"]["q"] for r in web.requests if r["path"] == "/v1/search"]
    assert all("Local 0" not in q for q in queries)


def test_finder_does_not_remember_a_failed_search(web, env):
    api = sp.Spotify(logged_in(web))
    web.valid_tokens.clear()
    web.revoke_refresh = True                 # Spotify refuses the login: the search fails, which is not "no cover"
    finder = localart.Finder(api)
    got: list[str] = []
    finder.request("Some Song", "Band", "", got.append)
    assert pump(lambda: got == [""])
    assert finder.cached("Some Song", "Band") is None


# ------------------------------------------------------------------- local files in Liked Songs

@pytest.fixture
def lib_env(web, monkeypatch):
    monkeypatch.setattr(lib_mod, "LOCALS_PAUSE", 0)
    web.me = {"id": "samuel", "display_name": "Samuel"}
    web.playlists = [spotify_playlist("mix", "Road Mix", total=4), spotify_playlist("chill", "Chill", total=2),
                     spotify_playlist("plain", "Plain", total=2), spotify_playlist("theirs", "Theirs", owner="other", total=1)]
    web.playlist_items = {
        "mix": [spotify_track(1), spotify_local(1), spotify_track(2), spotify_local(2)],
        "chill": [spotify_local(2), spotify_local(3, artist="Other Band")],       # "Local 2" is in two playlists
        "plain": [spotify_track(3), spotify_track(4)],
    }
    web.saved = [spotify_track(i) for i in range(10, 14)]
    store = logged_in(web)
    store.data["user_id"] = "samuel"
    library = Library(sp.Spotify(store), store)
    return web, library


def open_liked(library):
    library.load_playlists()
    assert pump(lambda: library.playlists_state == "ready")
    library.load_tracks(LIKED)
    assert pump(lambda: library.track_state.get(LIKED) == "ready" and library.locals_state == "ready")


def test_liked_songs_get_the_local_files_of_your_playlists(lib_env):
    web, library = lib_env
    open_liked(library)
    rows = library.tracks[LIKED]
    assert [t.is_local for t in rows] == [False] * 4 + [True] * 3             # saved songs first, the files after them
    local = {t.name: t for t in rows if t.is_local}
    assert set(local) == {"Local 1", "Local 2", "Local 3"}                      # "Local 2" only once
    one = local["Local 1"]
    assert one.context_uri == "spotify:playlist:mix" and one.context_name == "Road Mix"
    assert one.position == 1                                                    # row 1 of "Road Mix": what Spotify's offset means
    assert local["Local 2"].context_uri == "spotify:playlist:mix"             # the first playlist that has it
    assert library.idents(LIKED)[-3:] == [local_ident("Local 1", "Some Band"), local_ident("Local 2", "Some Band"),
                                          local_ident("Local 3", "Other Band")]
    assert web.count("/v1/playlists/theirs") == 0                               # not readable, never asked
    assert library.find(local_ident("Local 3", "Other Band")).duration_ms == 203000


def test_local_scan_is_cached_and_follows_snapshots(lib_env, monkeypatch):
    web, library = lib_env
    open_liked(library)
    first = web.count("/v1/playlists/")
    assert first >= 3

    again = Library(library.api, library.store)                                  # next run of the app
    again.locals_enabled = True
    open_liked(again)
    assert web.count("/v1/playlists/") == first                                  # same snapshots: nothing read again
    assert len([t for t in again.tracks[LIKED] if t.is_local]) == 3

    web.playlists[1]["snapshot_id"] = "snap-chill-2"                              # "Chill" changed in Spotify
    web.playlist_items["chill"] = [spotify_local(9, artist="New Band")]
    third = Library(library.api, library.store)
    open_liked(third)
    assert web.count("/v1/playlists/") == first + 1
    names = sorted(t.name for t in third.tracks[LIKED] if t.is_local)
    assert names == ["Local 1", "Local 2", "Local 9"]


def test_local_files_can_be_switched_off(lib_env):
    web, library = lib_env
    library.set_locals_enabled(False)
    library.load_playlists()
    assert pump(lambda: library.playlists_state == "ready")
    library.load_tracks(LIKED)
    assert pump(lambda: library.track_state.get(LIKED) == "ready")
    assert not any(t.is_local for t in library.tracks[LIKED])
    assert web.count("/v1/playlists/") == 0
    library.set_locals_enabled(True)
    assert pump(lambda: library.locals_state == "ready" and any(t.is_local for t in library.tracks[LIKED]))
    library.set_locals_enabled(False)
    assert not any(t.is_local for t in library.tracks[LIKED])


def test_a_playlist_opened_anyway_is_not_asked_twice(lib_env):
    web, library = lib_env
    library.load_playlists()
    assert pump(lambda: library.playlists_state == "ready")
    library.load_tracks("mix")
    assert pump(lambda: library.track_state.get("mix") == "ready")
    seen = web.count("/v1/playlists/mix")
    library.load_tracks(LIKED)
    assert pump(lambda: library.locals_state == "ready" and library.track_state.get(LIKED) == "ready")
    assert web.count("/v1/playlists/mix") == seen


def test_locals_wait_for_the_playlist_list(lib_env):
    web, library = lib_env
    library.load_tracks(LIKED)                         # Liked Songs opened before the playlists were even loaded
    assert pump(lambda: library.locals_state == "ready" and library.track_state.get(LIKED) == "ready")
    assert len([t for t in library.tracks[LIKED] if t.is_local]) == 3


def tune_catalog(web, count=25):
    web.catalog = [catalog_track(i, name=f"Tune {i}", artist="Alpha" if i % 2 else "Beta") for i in range(1, count + 1)]


def test_search_shows_ten_songs_and_asks_for_more_on_demand(lib_env):
    web, library = lib_env
    tune_catalog(web)
    library.search("  tune  ")
    assert library.search_query == "tune" and library.track_state[SEARCH] == "loading"
    assert pump(lambda: library.track_state.get(SEARCH) == "ready")
    assert [t.name for t in library.tracks[SEARCH]] == [f"Tune {i}" for i in range(1, 11)]     # Spotify's order
    assert library.totals[SEARCH] == 25
    library.search_more()
    assert pump(lambda: library.track_state.get(SEARCH) == "ready" and len(library.tracks[SEARCH]) == 20)
    library.search_more()
    assert pump(lambda: len(library.tracks[SEARCH]) == 25 and library.track_state.get(SEARCH) == "ready")
    asked = web.count("/v1/search")
    library.search_more()                                                     # nothing left: no more requests
    library.search_more()
    pump(lambda: False, 0.3)
    assert web.count("/v1/search") == asked and len(library.tracks[SEARCH]) == 25
    assert library.idents(SEARCH)[:2] == [t.ident for t in library.tracks[SEARCH][:2]]


def test_search_never_collects_more_than_the_cap(lib_env, monkeypatch):
    web, library = lib_env
    monkeypatch.setattr(lib_mod, "SEARCH_MAX", 20)
    tune_catalog(web, 60)
    library.search("tune")
    assert pump(lambda: library.track_state.get(SEARCH) == "ready")
    for _ in range(5):
        library.search_more()
        pump(lambda: library.track_state.get(SEARCH) == "ready", 1.0)
    assert len(library.tracks[SEARCH]) == 20 and library.totals[SEARCH] == 20


def test_a_new_search_replaces_the_old_one_and_late_pages_are_dropped(lib_env):
    web, library = lib_env
    tune_catalog(web)
    library.search("tune")
    library.search("tune 24")                                                 # typed on before the first came back
    assert pump(lambda: library.track_state.get(SEARCH) == "ready")
    pump(lambda: False, 0.3)
    assert library.search_query == "tune 24" and [t.name for t in library.tracks[SEARCH]] == ["Tune 24"]
    library.search("zzz nothing")
    assert pump(lambda: library.track_state.get(SEARCH) == "ready" and library.search_query == "zzz nothing")
    assert library.tracks[SEARCH] == [] and library.totals[SEARCH] == 0


def test_an_empty_search_clears_the_results(lib_env):
    web, library = lib_env
    tune_catalog(web)
    library.search("tune")
    assert pump(lambda: library.track_state.get(SEARCH) == "ready")
    seen = []
    library.connect("tracks", lambda _lib, key: seen.append(key))
    library.search("   ")
    assert library.tracks[SEARCH] == [] and library.track_state[SEARCH] == "idle" and library.search_query == ""
    assert SEARCH in seen
    before = web.count("/v1/search")
    pump(lambda: False, 0.2)
    assert web.count("/v1/search") == before


def test_a_failed_search_says_so(lib_env):
    web, library = lib_env
    tune_catalog(web)
    web.revoke_refresh = True                                     # Spotify refuses the login: the search fails
    library.store.data["expires_at"] = 0
    library.search("tune")
    assert pump(lambda: library.track_state.get(SEARCH) == "error")
    assert library.track_error[SEARCH] and library.tracks[SEARCH] == []
    library.search_more()                                         # nothing to continue: no crash, no request
    assert library.track_state[SEARCH] == "error"


def test_logging_out_forgets_the_search(lib_env):
    web, library = lib_env
    tune_catalog(web)
    library.search("tune")
    assert pump(lambda: library.track_state.get(SEARCH) == "ready")
    library.reset()
    assert library.search_query == "" and SEARCH not in library.tracks


def test_locals_that_vanish_from_their_playlist_leave_liked_songs_on_reload(lib_env):
    web, library = lib_env
    open_liked(library)
    web.playlist_items["chill"] = [spotify_local(2)]
    web.playlist_items["mix"] = [spotify_track(1), spotify_track(2)]
    web.playlists[0]["snapshot_id"] = "snap-mix-2"
    web.playlists[1]["snapshot_id"] = "snap-chill-2"
    library.load_playlists(force=True)
    assert pump(lambda: library.playlists_state == "ready")
    library.load_tracks(LIKED, force=True)
    assert pump(lambda: library.track_state.get(LIKED) == "ready" and library.locals_state == "ready")
    assert [t.name for t in library.tracks[LIKED] if t.is_local] == ["Local 2"]


# ------------------------------------------------------------------------------------ ad-libs
from glass_player import lrc  # noqa: E402
from glass_player.ui.lyrics_view import (IDLE_SCALE, SLOW_RATIO, FrameGovernor, css_class_for, layout_targets,  # noqa: E402
                                          lit_rows, look_for, quantize_scale)

W = lrc.Word
L = lrc.Line


@pytest.mark.parametrize("text,main,sub", [
    ("I keep falling (falling down)", "I keep falling", "falling down"),
    ("(oh yeah) take me home", "take me home", "oh yeah"),
    ("one (a) two [b] three", "one two three", "a b"),
    ("nested (a (b) c) end", "nested end", "a b c"),
    ("never closed (oh", "never closed (oh", ""),
    ("stray ) bracket", "stray ) bracket", ""),
    ("empty () brackets", "empty brackets", ""),                  # an empty pair is just dropped
    ("no adlibs here", "no adlibs here", ""),
    ("(only adlib)", "", "only adlib"),
])
def test_split_brackets(text, main, sub):
    assert lrc.split_brackets(text) == (main, sub)


def test_adlibs_inside_a_line_move_below_it():
    done = lrc.finalize([L(1.0, "I keep falling (falling down)"), L(5.0, "next")], 20.0, estimate=False)
    assert (done[0].text, done[0].sub_text, done[0].minor) == ("I keep falling", "falling down", False)
    assert done[1].sub_text == ""


def test_adlib_lines_join_the_main_line_they_start_with():
    after = lrc.finalize([L(5.0, "Main line"), L(5.0, "(oh yeah)"), L(9.0, "later")], 20.0, estimate=False)
    assert [(l.text, l.sub_text) for l in after] == [("Main line", "oh yeah"), ("later", "")]
    before = lrc.finalize([L(5.0, "(oh yeah)"), L(5.1, "Main line"), L(9.0, "later")], 20.0, estimate=False)
    assert [(l.text, l.sub_text) for l in before] == [("Main line", "oh yeah"), ("later", "")]
    assert before[0].time == 5.0


def test_a_lone_adlib_line_stays_a_small_line_of_its_own():
    done = lrc.finalize([L(1.0, "Main"), L(4.0, "(echo)"), L(8.0, "More")], 20.0, estimate=False)
    assert [(l.text, l.minor) for l in done] == [("Main", False), ("echo", True), ("More", False)]
    assert done[1].sub_text == ""


def test_adlib_words_keep_their_timing():
    words = (W(1, 1.5, "I "), W(1.5, 2, "fall "), W(2, 2.5, "(down "), W(2.5, 3, "now) "), W(3, 3.5, "again"))
    line = lrc.finalize([L(1.0, "I fall (down now) again", words)], 10.0, estimate=False)[0]
    assert line.text == "I fall again" and [w.text for w in line.words] == ["I ", "fall ", "again"]
    assert line.sub_text == "down now" and [w.text for w in line.sub_words] == ["down ", "now"] and [(w.start, w.end) for w in line.sub_words] == [(2, 2.5), (2.5, 3)]
    assert line.end == pytest.approx(3.5)


def test_a_line_that_is_all_brackets_in_timed_words_becomes_a_small_line():
    line = lrc.finalize([L(1.0, "(a b)", (W(1, 2, "(a "), W(2, 3, "b)")))], 10.0, estimate=False)[0]
    assert line.minor and line.text == "a b" and line.sub_text == ""


def test_lines_with_the_same_start_end_together():
    done = lrc.finalize([L(5.0, "voice one"), L(5.0, "voice two"), L(9.0, "next")], 20.0, estimate=False)
    assert done[0].end == done[1].end == 9.0                       # both run until the next LATER line


def test_untimed_lines_are_not_given_word_timing_by_the_pane_path():
    done = lrc.finalize(lrc.parse("[00:01.00]one two three\n[00:05.00]four five"), 20.0, estimate=False)
    assert all(not l.words for l in done) and not lrc.has_word_timing(done)


def test_adlib_shift_moves_the_adlib_words_too():
    parsed = lrc.parse("[offset:500]\n[00:10.00]<00:10.00>Hi <00:11.00>(oh) <00:12.00>")
    line = lrc.finalize(parsed, 30.0, estimate=False)[0]
    assert line.time == pytest.approx(9.5) and line.sub_words[0].start == pytest.approx(10.5)


# --------------------------------------------------------------- lit lines (sung at the same time)
def test_overlapping_lines_are_all_lit_and_focus_stays_on_the_earliest():
    times, ends = [0.0, 10.0, 12.0, 20.0], [8.0, 15.0, 16.0, 25.0]
    assert lit_rows(times, ends, 5.0) == ((0,), 0)
    assert lit_rows(times, ends, 13.0) == ((1, 2), 1)              # two voices at once
    assert lit_rows(times, ends, 15.5) == ((2,), 2)                # the first one is done: focus moves on
    assert lit_rows(times, ends, 17.0) == ((2,), 2)                # a pause: the last line stays lit
    assert lit_rows(times, ends, 20.0) == ((3,), 3)


def test_lines_with_the_same_start_are_lit_together():
    assert lit_rows([5.0, 5.0, 9.0], [9.0, 9.0, 12.0], 6.0) == ((0, 1), 0)


def test_nothing_is_lit_before_the_first_line():
    assert lit_rows([3.0, 6.0], [5.0, 8.0], 1.0) == ((), -1)


def test_a_badly_timed_end_cannot_hold_the_focus_forever():
    times, ends = [0.0, 30.0], [100.0, 34.0]                       # line 0 claims to last for 100 s
    lit, focus = lit_rows(times, ends, 31.0)
    assert lit == (0, 1) and focus == 1                            # both lit, but the view follows the newer line


def test_lit_rows_get_full_size_and_the_look_of_the_current_line():
    ys, scales, _ = layout_targets([30.0] * 5, 1, 400.0, lit=(1, 2))
    assert scales == [IDLE_SCALE, 1.0, 1.0, IDLE_SCALE, IDLE_SCALE]
    assert [css_class_for(i, 1, False, (1, 2)) for i in range(5)] == ["d1", "d0", "d0", "d1", "d2"]
    assert look_for(2, 1, False, False, False, (1, 2)) == (1.0, 0.0, 1.0)
    assert look_for(2, 1, False, False, False)[2] == 0.0           # without `lit` only the active row is hot


# ------------------------------------------------------------------------- smooth drawing
def test_scale_comes_in_a_few_fixed_steps():
    assert quantize_scale(1.2) == 1.0 and quantize_scale(0.5) == IDLE_SCALE
    seen = {round(quantize_scale(IDLE_SCALE + i * (1 - IDLE_SCALE) / 400), 6) for i in range(401)}
    assert len(seen) <= 15 and min(seen) == round(IDLE_SCALE, 6) and max(seen) == 1.0
    assert quantize_scale(0.92) == pytest.approx(0.92, abs=(1 - IDLE_SCALE) / 28 + 1e-9)


def test_governor_lowers_effects_only_when_frames_stay_slow():
    gov = FrameGovernor()
    for _ in range(400):
        gov.feed(1 / 60, 1 / 60)                                   # keeping up
    assert gov.level == 0
    for _ in range(400):
        gov.feed(1 / 60 * (SLOW_RATIO + 0.5), 1 / 60)              # clearly too slow
    assert gov.level == FrameGovernor.LEVELS
    gov = FrameGovernor()
    for i in range(300):
        gov.feed(1 / 30 if i % 40 == 0 else 1 / 60, 1 / 60)        # an occasional long frame is not enough
    assert gov.level == 0
    gov = FrameGovernor()
    for _ in range(300):
        gov.feed(1 / 120, 1 / 144)                                 # a fast screen, a slightly slow card: still fine
    assert gov.level == 0


def test_blur_is_dropped_step_by_step_at_higher_levels():
    far = look_for(30, 5, False, False, False)
    assert far[1] > 0
    assert look_for(30, 5, False, False, False, level=1)[1] == far[1]        # level 1 only loses the glow
    assert look_for(30, 5, False, False, False, level=2)[1] == 0.0
    assert look_for(6, 5, False, False, False, level=2)[1] > 0.0             # the nearest lines keep theirs
    assert look_for(6, 5, False, False, False, level=3)[1] == 0.0


# ------------------------------------------------------------------- Now Playing page scaling
from glass_player.ui.now_playing import COVER, cover_for, scale_for, tier_for  # noqa: E402


def test_page_scale_is_one_up_to_the_design_size_and_grows_with_the_smaller_side():
    assert scale_for(900, 700) == 1.0 and scale_for(1280, 820) == 1.0 and scale_for(0, 0) == 1.0
    assert scale_for(2560, 820) == 1.0                                 # wide but short: nothing to grow into
    assert scale_for(2560, 1230) == pytest.approx(1.5)
    assert scale_for(1280, 1640) == pytest.approx(1.0 * 1.0)           # tall but narrow: width decides
    assert scale_for(9000, 9000) == 2.2                                 # capped
    assert scale_for(1900, 1100) * 20 == pytest.approx(round(scale_for(1900, 1100) * 20))   # steps of 0.05


def test_cover_grows_but_never_takes_over_the_page():
    assert cover_for(1.0, 1000) == COVER
    assert cover_for(1.5, 2200) == 435
    assert cover_for(2.2, 800) == COVER                                 # 34% of 800 is less than 290: the minimum wins
    assert cover_for(2.0, 1400) == 476                                  # 34% of the width, not 580


@pytest.mark.parametrize("k,tier", [(1.0, 1), (1.15, 1), (1.2, 2), (1.45, 2), (1.5, 3), (2.2, 3)])
def test_type_tiers(k, tier):
    assert tier_for(k) == tier


def test_no_bracket_is_ever_left_on_an_adlib_line():
    done = lrc.finalize([L(1.0, "Main [one] and (two)"), L(5.0, "(solo [nested])"), L(9.0, "end")], 20.0, estimate=False)
    shown = [l.text + "|" + l.sub_text for l in done]
    assert shown == ["Main and|one two", "solo nested|", "end|"]
    assert not any(ch in "()[]" for text in shown for ch in text)


# ------------------------------------------------------------------------------------------ lyrics timing
def _rec(rid, duration, synced=True, title="Gap Song", artist="Gapper"):
    return {"id": rid, "trackName": title, "artistName": artist, "albumName": "A", "duration": duration,
            "syncedLyrics": "[00:01.00]line" if synced else "", "plainLyrics": "line"}


def test_lrclib_picks_the_upload_that_matches_the_songs_length(web):
    from glass_player import lyrics
    web.exact[("Gap Song", "Gapper", None)] = _rec(1, 203.0)          # the server's best guess: 3 s too long
    web.search_db = [_rec(1, 203.0), _rec(2, 200.0), _rec(3, 197.0)]
    found = lyrics.lookup("Gap Song", ["Gapper"], "", 200.0)
    assert found.lrclib_id == 2


def test_lrclib_keeps_a_close_enough_file_without_searching_again(web):
    from glass_player import lyrics
    web.exact[("Gap Song", "Gapper", None)] = _rec(1, 200.6)
    web.search_db = [_rec(2, 200.0)]
    assert lyrics.lookup("Gap Song", ["Gapper"], "", 200.0).lrclib_id == 1
    assert web.count("/api/search") == 0


def test_a_much_closer_length_beats_a_better_title_match(web):
    from glass_player import lyrics
    best = lyrics.best_match([_rec(1, 203.5, title="Gap Song"), _rec(2, 200.0, title="Gap Song (remastered)")],
                             "Gap Song", "Gapper", 200.0)
    assert best["id"] == 2


def test_the_lyrics_know_how_far_their_copy_is_from_the_song(web):
    from glass_player.lyrics import from_record
    lyr = from_record(_rec(1, 203.0))
    assert lyr.duration == 203.0 and lyr.source == "lrclib"
