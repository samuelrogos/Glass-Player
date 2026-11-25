"""Pure logic behind local files, the playing-row cursor, sorting, pins/folders and sharper covers."""

import json

import pytest

from fake_web import spotify_local, spotify_track
from glass_player import artcache, organize, sorting
from glass_player import spotify_api as sp
from glass_player.config import DEFAULTS, load
from glass_player.playcursor import PlayCursor, local_ident, track_ident
from test_spotify import logged_in


# ------------------------------------------------------------------------------ positions and local files

def test_playlist_positions_count_every_row_and_local_files_are_kept(web):
    rows = [spotify_track(i) for i in range(7)]
    rows[2] = spotify_track(2, episode=True)          # no song, but it still takes position 2
    rows[3] = spotify_local(3)
    rows[4] = spotify_track(4, null=True)             # a removed song: position 4 too
    web.playlist_items["mine"] = rows
    pages = list(sp.Spotify(logged_in(web)).playlist_tracks("mine"))
    found = [t for page, _ in pages for t in page]
    assert [t.position for t in found] == [0, 1, 3, 5, 6]
    local = found[2]
    assert local.is_local and local.playable and local.added_at == "2025-03-01T12:00:00Z"
    assert local.ident == local_ident("Local 3", "Some Band")


def test_positions_continue_across_pages(web):
    web.playlist_items["big"] = [spotify_track(i) for i in range(130)]
    flat = [t for page, _ in sp.Spotify(logged_in(web)).playlist_tracks("big") for t in page]
    assert [t.position for t in flat] == list(range(130))


def test_play_with_a_row_number_beats_the_uri():
    assert sp.play_body("spotify:playlist:p", offset_uri="spotify:track:t", offset_position=7) == \
        {"context_uri": "spotify:playlist:p", "offset": {"position": 7}}
    assert sp.play_body("spotify:playlist:p", offset_position=0)["offset"] == {"position": 0}
    assert sp.play_body("spotify:playlist:p", offset_uri="spotify:track:t")["offset"] == {"uri": "spotify:track:t"}
    assert "offset" not in sp.play_body(uris=["a"], offset_position=3)       # a bare list of songs has no rows


def test_api_play_sends_the_position(web):
    api = sp.Spotify(logged_in(web))
    api.play(context_uri="spotify:playlist:p1", offset_position=4)
    assert json.loads(web.last("/v1/me/player/play", "PUT")["body"]) == {"context_uri": "spotify:playlist:p1", "offset": {"position": 4}}


def test_api_seek(web):
    api = sp.Spotify(logged_in(web))
    api.seek(93_500)
    req = web.last("/v1/me/player/seek", "PUT")
    assert req["query"]["position_ms"] == "93500" and req["query"]["device_id"] == "dev-pc"
    api.seek(-5)
    assert web.last("/v1/me/player/seek", "PUT")["query"]["position_ms"] == "0"
    web.play_error = "premium"
    with pytest.raises(sp.SpotifyError) as err:
        api.seek(1000)
    assert err.value.kind == "premium"


def test_idents():
    assert track_ident("spotify:track:abc") == "abc"
    assert track_ident("spotify:local:A:B:Song:200", "Song", "A, B") == "local|song|a"
    assert track_ident("spotify:episode:x") == ""
    assert local_ident("  Song  Name ", "Åsa") == local_ident("song name", "åsa")


# ------------------------------------------------------------------------------------------ play cursor

def test_cursor_marks_only_the_row_that_was_started():
    ids = ["a", "b", "a", "c"]
    cur = PlayCursor()
    cur.start("pl", 2, "a")
    assert cur.row_in("pl", "a", ids) == 2                       # not 0, not both
    assert cur.row_in("other", "a", ids) == 0                    # another list: the first one, still only one
    assert cur.row_in("pl", "zzz", ids) == -1 and cur.row_in("pl", "", ids) == -1


def test_cursor_follows_next_and_previous_through_duplicates():
    ids = ["a", "b", "a", "b", "a"]
    cur = PlayCursor()
    cur.start("pl", 0, "a")
    cur.follow("b", ids)
    assert cur.index == 1
    cur.follow("a", ids)
    assert cur.index == 2                                        # the next "a", not the first one
    cur.follow("b", ids)
    cur.follow("a", ids)
    assert cur.index == 4
    cur.follow("b", ids)                                         # "previous": one step back
    assert cur.index == 3
    cur.follow("a", ids)
    cur.follow("b", ids)
    assert cur.index in (1, 3)


def test_cursor_wraps_and_gives_up():
    ids = ["a", "b", "c"]
    cur = PlayCursor()
    cur.start("pl", 2, "c")
    cur.follow("a", ids)
    assert cur.index == 0                                        # wrapped round
    cur.follow("zzz", ids)                                       # not in the list: the song came from elsewhere
    assert cur.key == "" and cur.row_in("pl", "a", ids) == 0


def test_cursor_follows_a_sorted_play_order():
    # the list holds [a, b, a, b]; it was sorted so that it plays rows 1, 0, 3, 2 (b, a, b, a)
    ids = ["a", "b", "a", "b"]
    cur = PlayCursor()
    cur.start("pl", 1, "b", order=[1, 0, 3, 2])
    cur.follow("a", ids)
    assert cur.index == 0                                        # next in play order, not the other "a"
    cur.follow("b", ids)
    assert cur.index == 3
    cur.follow("a", ids)
    assert cur.index == 2
    cur.follow("b", ids)                                         # past the last row: round to the first
    assert cur.index == 1


def test_cursor_ignores_rows_that_vanished():
    cur = PlayCursor()
    cur.start("pl", 9, "a")
    cur.follow("a", ["a"])                                       # the list is shorter now
    assert cur.index == 0


# --------------------------------------------------------------------------------------------- sorting

def mk(name, artist, album, ms, added, i=0):
    return sp.Track(uri=f"spotify:track:{name}", name=name, artists=artist, album=album, duration_ms=ms, added_at=added, position=i)


SONGS = [
    mk("Delta", "The Beta", "Z Album", 200_000, "2024-01-05T10:00:00Z"),
    mk("alpha", "Cher", "A Album", 100_000, "2025-06-01T09:00:00Z"),
    mk("Charlie", "abba", "M Album", 300_000, ""),
    mk("Bravo", "The Beta", "A Album", 0, "2023-12-31T23:59:59Z"),
]


def names(mode):
    return [SONGS[i].name for i in sorting.order(SONGS, mode)]


def test_sort_modes():
    assert names("order") == ["Delta", "alpha", "Charlie", "Bravo"]
    assert names("added_desc") == ["alpha", "Delta", "Bravo", "Charlie"]          # no date: always last
    assert names("added_asc") == ["Bravo", "Delta", "alpha", "Charlie"]
    assert names("title") == ["alpha", "Bravo", "Charlie", "Delta"]
    assert names("artist") == ["Charlie", "Bravo", "Delta", "alpha"]               # abba, (the) beta x2 by album, cher
    assert names("album") == ["Bravo", "alpha", "Charlie", "Delta"]               # "A Album" holds Bravo (beta) and alpha (cher)
    assert names("length_asc") == ["alpha", "Delta", "Charlie", "Bravo"]           # unknown length last
    assert names("length_desc") == ["Charlie", "Delta", "alpha", "Bravo"]


def test_sorting_is_stable_and_every_mode_has_a_label():
    same = [mk("x", "a", "b", 1000, "", i) for i in range(5)]
    for mode in sorting.MODE_IDS:
        assert sorting.order(same, mode) == [0, 1, 2, 3, 4]
        assert sorting.label_for(mode)
    assert sorting.label_for("nonsense") == "Playlist order"
    assert sorting.timestamp("2024-05-01T10:00:00Z") == 20240501100000 and sorting.timestamp("") == 0


# ------------------------------------------------------------------------------------ pins and folders

class P:
    def __init__(self, id):
        self.id = id


def ui():
    return organize.sanitize({})


def test_pin_and_unpin_keep_order():
    u = ui()
    organize.set_pinned(u, "b", True)
    organize.set_pinned(u, "a", True)
    organize.set_pinned(u, "b", True)
    assert u["pinned"] == ["b", "a"] and organize.is_pinned(u, "a")
    organize.set_pinned(u, "b", False)
    assert u["pinned"] == ["a"]


def test_layout_pinned_folders_rest():
    pls = [P(c) for c in "abcdef"]
    u = ui()
    f = organize.new_folder(u, "  Chill   mix ", "c")
    organize.move_to_folder(u, "d", f["id"])
    organize.set_pinned(u, "e", True)
    organize.set_pinned(u, "d", True)              # pinned and in a folder: shown once, in Pinned
    organize.set_pinned(u, "gone", True)           # a playlist the user unfollowed: ignored
    lay = organize.layout(u, pls)
    assert [p.id for p in lay.pinned] == ["e", "d"]
    assert f["name"] == "Chill mix"
    assert [(fo["name"], [p.id for p in members]) for fo, members in lay.folders] == [("Chill mix", ["c"])]
    assert [p.id for p in lay.rest] == ["a", "b", "f"]
    organize.set_pinned(u, "d", False)
    lay = organize.layout(u, pls)
    assert [p.id for p in lay.folders[0][1]] == ["c", "d"]          # back in its folder


def test_folder_operations():
    u = ui()
    assert organize.new_folder(u, "   ") is None
    a = organize.new_folder(u, "A", "x")
    b = organize.new_folder(u, "B")
    organize.move_to_folder(u, "x", b["id"])                         # one folder at a time
    assert a["playlists"] == [] and b["playlists"] == ["x"] and organize.folder_of(u, "x") is b
    assert organize.rename_folder(u, b["id"], " Gym ") and b["name"] == "Gym"
    assert not organize.rename_folder(u, b["id"], "") and not organize.rename_folder(u, "nope", "z")
    organize.set_open(u, b["id"], False)
    assert b["open"] is False
    organize.move_to_folder(u, "x", None)
    assert organize.folder_of(u, "x") is None
    organize.move_to_folder(u, "x", b["id"])
    organize.delete_folder(u, b["id"])
    assert organize.folder_of(u, "x") is None and [f["id"] for f in u["folders"]] == [a["id"]]
    assert len(organize.clean_name("x" * 500)) == organize.MAX_NAME


def test_sanitize_survives_garbage():
    u = organize.sanitize({"pinned": ["a", "a", 3, None, ""], "folders": [
        "junk", {"name": ""}, {"name": "ok", "id": "1", "playlists": ["p", "p", 7]},
        {"name": "dup", "id": "1", "playlists": ["p", "q"]}], "sort": {"x": "title", "y": 5}, "bottom_bar": "weird"})
    assert u["pinned"] == ["a"]
    assert [f["name"] for f in u["folders"]] == ["ok", "dup"]
    assert u["folders"][0]["playlists"] == ["p"] and u["folders"][1]["playlists"] == ["q"]     # in one folder only
    assert u["folders"][0]["id"] != u["folders"][1]["id"]
    assert u["sort"] == {"x": "title"} and u["bottom_bar"] == "auto"
    assert organize.sanitize("nonsense") == ui() == organize.sanitize(None)


def test_config_loads_ui_section_and_new_lyrics_options(env):
    cfg = load()
    assert cfg["ui"] == ui() and cfg["lyrics"]["words"] is True and cfg["lyrics"]["spicy"] is True
    assert DEFAULTS["ui"]["bottom_bar"] == "auto"
    from glass_player import paths
    paths.config_file().parent.mkdir(parents=True, exist_ok=True)
    paths.config_file().write_text(json.dumps({"ui": {"pinned": ["p1"], "bottom_bar": "never"}, "lyrics": {"words": "yes"}}))
    cfg = load()
    assert cfg["ui"]["pinned"] == ["p1"] and cfg["ui"]["bottom_bar"] == "never" and cfg["lyrics"]["words"] is True


# --------------------------------------------------------------------------------------------- covers

def test_cover_variants_prefer_bigger_pictures():
    url = "https://i.scdn.co/image/ab67616d00001e02deadbeef"
    assert artcache.variants(url) == [
        "https://i.scdn.co/image/ab67616d000082c1deadbeef",
        "https://i.scdn.co/image/ab67616d0000b273deadbeef", url]
    assert artcache.variants("file:///tmp/a.jpg") == ["file:///tmp/a.jpg"]
    assert artcache.variants("https://example.com/a.jpg") == ["https://example.com/a.jpg"]


def test_cover_original_is_given_up_after_the_cdn_says_no(web, env, monkeypatch):
    monkeypatch.setattr(artcache, "_original_works", True)
    calls = []

    def fake_fetch_one(url):
        calls.append(url)
        return None
    # fetch() itself records the refusal: simulate it through a real HTTP 404 from the fake server
    url = f"{web.base}/image/{artcache.ORIGINAL_ID}abc"
    assert artcache.fetch(url) is None
    assert artcache._original_works is False
    assert artcache.variants(f"{web.base}/image/{artcache.SIZE_IDS[1]}abc")[0].endswith(artcache.LARGE_ID + "abc")
