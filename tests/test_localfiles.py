"""Covers read straight out of local audio files: the tag readers, finding the file of a song, and the engine's order."""

import os
import shutil
import subprocess
import time

import pytest
from gi.repository import GLib

import audio_fixtures as fx
from fake_web import catalog_track
from glass_player import localfiles as lf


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


PNG = fx.png(255, 128, 0)
PNG2 = fx.png(0, 0, 255, size=6)


def put(folder, name, data):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


# ------------------------------------------------------------------------------------------ ID3v2
@pytest.mark.parametrize("version,encoding", [(2, 0), (2, 1), (3, 0), (3, 1), (3, 3 - 3), (4, 3), (4, 1), (4, 2), (4, 0)])
def test_id3_text_and_picture_in_every_version_and_encoding(tmp_path, version, encoding):
    path = put(tmp_path, "a.mp3", fx.id3(version, "Van Cleef Island", "Trippie Redd", "Island LP", PNG, encoding=encoding))
    t = lf.read_tags(path, want_picture=True)
    assert (t.title, t.artist, t.album) == ("Van Cleef Island", "Trippie Redd", "Island LP")
    assert t.picture() == PNG


def test_id3_without_asking_for_the_picture_reads_no_picture(tmp_path):
    path = put(tmp_path, "a.mp3", fx.id3(3, "Song", "Band", "LP", PNG))
    t = lf.read_tags(path)
    assert t.title == "Song" and t.pictures == []


def test_id3_non_ascii_text(tmp_path):
    path = put(tmp_path, "a.mp3", fx.id3(4, "Pôsobím ľahko", "Čaká & Ľubo", "Žltá"))
    t = lf.read_tags(path)
    assert (t.title, t.artist, t.album) == ("Pôsobím ľahko", "Čaká & Ľubo", "Žltá")


def test_id3_prefers_the_front_cover_over_other_pictures(tmp_path):
    back = fx.png(1, 2, 3, size=5)
    path = put(tmp_path, "a.mp3", fx.id3(3, "S", "B", "", back, picture_type=4, extra_pictures=((3, PNG),)))
    assert lf.read_tags(path, True).picture() == PNG
    only = put(tmp_path, "b.mp3", fx.id3(3, "S", "B", "", back, picture_type=4))
    assert lf.read_tags(only, True).picture() == back          # no front cover: the first picture will do


def test_id3_picture_with_a_jpeg(tmp_path):
    path = put(tmp_path, "a.mp3", fx.id3(3, "S", "B", "", fx.JPEG, mime=b"image/jpeg"))
    assert lf.image_ext(lf.read_tags(path, True).picture()) == ".jpg"


def test_id3_unsynchronised_tag(tmp_path):
    path = put(tmp_path, "a.mp3", fx.id3(3, "Song", "Band", "LP", fx.JPEG, unsync_tag=True, mime=b"image/jpeg"))
    t = lf.read_tags(path, True)
    assert t.title == "Song" and t.picture() == fx.JPEG


@pytest.mark.parametrize("version", [3, 4])
def test_id3_extended_header_and_grouped_frames(tmp_path, version):
    path = put(tmp_path, "a.mp3", fx.id3(version, "Song", "Band", "LP", PNG, extended=True, grouping=True))
    t = lf.read_tags(path, True)
    assert (t.title, t.artist, t.album) == ("Song", "Band", "LP") and t.picture() == PNG


def test_id3_a_picture_that_is_not_an_image_is_ignored(tmp_path):
    path = put(tmp_path, "a.mp3", fx.id3(3, "Song", "Band", "LP", b"not a picture at all"))
    assert lf.read_tags(path, True).picture() is None


def test_id3_two_artists_are_joined(tmp_path):
    body = fx.id3(4, "Song", "", "")
    # a second TPE1-style value separated by a zero: build the frame by hand
    text = b"\x03" + b"First\x00Second"
    frame = b"TPE1" + fx.syncsafe(len(text)) + b"\x00\x00" + text
    tag = b"ID3" + bytes((4, 0, 0)) + fx.syncsafe(len(frame) + 32) + frame + b"\x00" * 32
    path = put(tmp_path, "a.mp3", tag + b"\xff\xfb\x90\x00" * 4)
    assert lf.read_tags(path).artist == "First, Second"
    assert body  # the plain builder still works


# ------------------------------------------------------------------------------------------- FLAC
@pytest.mark.parametrize("first", [False, True])
def test_flac_tags_and_picture(tmp_path, first):
    path = put(tmp_path, "a.flac", fx.flac("Flac Song", "Some Band", "Flac LP", PNG, picture_first=first))
    t = lf.read_tags(path, True)
    assert (t.title, t.artist, t.album) == ("Flac Song", "Some Band", "Flac LP") and t.picture() == PNG


def test_flac_without_a_picture(tmp_path):
    path = put(tmp_path, "a.flac", fx.flac("Flac Song", "Some Band"))
    t = lf.read_tags(path, True)
    assert t.title == "Flac Song" and t.picture() is None


# -------------------------------------------------------------------------------------------- MP4
@pytest.mark.parametrize("moov_last", [True, False])
@pytest.mark.parametrize("picture", [PNG, fx.JPEG])
def test_mp4_tags_and_picture(tmp_path, moov_last, picture):
    path = put(tmp_path, "a.m4a", fx.mp4("Mp4 Song", "Mp4 Band", "Mp4 LP", picture, moov_last=moov_last))
    t = lf.read_tags(path, True)
    assert (t.title, t.artist, t.album) == ("Mp4 Song", "Mp4 Band", "Mp4 LP") and t.picture() == picture


def test_mp4_without_tags(tmp_path):
    path = put(tmp_path, "a.m4a", fx.mp4())
    t = lf.read_tags(path, True)
    assert t.title == "" and t.picture() is None


# -------------------------------------------------------------------------------------------- Ogg
@pytest.mark.parametrize("kind", ["vorbis", "opus"])
@pytest.mark.parametrize("split", [False, True])
def test_ogg_tags_and_picture(tmp_path, kind, split):
    big = fx.png(10, 20, 30, size=120)              # larger than a page, so the comment packet spans pages
    path = put(tmp_path, f"a.{'ogg' if kind == 'vorbis' else 'opus'}",
               fx.ogg(kind, "Ogg Song", "Ogg Band", "Ogg LP", big, split_pages=split))
    t = lf.read_tags(path, True)
    assert (t.title, t.artist, t.album) == ("Ogg Song", "Ogg Band", "Ogg LP") and t.picture() == big


def test_ogg_without_a_picture(tmp_path):
    path = put(tmp_path, "a.ogg", fx.ogg("vorbis", "Ogg Song", "Ogg Band"))
    t = lf.read_tags(path, True)
    assert t.title == "Ogg Song" and t.picture() is None


# ------------------------------------------------------------------------------------ broken files
@pytest.mark.parametrize("name,data", [
    ("empty.mp3", b""), ("noise.mp3", os.urandom(4000)), ("short.flac", b"fLaC\x00"), ("cut.m4a", fx.mp4("A", "B", "C", PNG)[:90]),
    ("cut.ogg", fx.ogg("vorbis", "A", "B", "C", PNG)[:300]), ("cut.mp3", fx.id3(3, "Song", "Band", "LP", PNG)[:60]),
    ("huge.mp3", b"ID3\x04\x00\x00\x7f\x7f\x7f\x7f" + b"\x00" * 50), ("loop.m4a", b"\x00\x00\x00\x08ftyp" + b"\x00\x00\x00\x00moov"),
    ("text.flac", b"this is not audio"), ("lie.ogg", b"OggS" + b"\xff" * 40),
])
def test_a_broken_file_reads_as_empty_and_never_raises(tmp_path, name, data):
    t = lf.read_tags(put(tmp_path, name, data), True)
    assert t.picture() is None


def test_a_missing_file_and_a_folder_read_as_empty(tmp_path):
    assert lf.read_tags(str(tmp_path / "nope.mp3"), True).pictures == []
    (tmp_path / "dir.mp3").mkdir()
    assert lf.read_tags(str(tmp_path / "dir.mp3"), True).pictures == []


def test_a_file_is_known_by_what_it_contains_not_its_extension(tmp_path):
    path = put(tmp_path, "really-flac.mp3", fx.flac("Hidden", "Band", "", PNG))
    t = lf.read_tags(path, True)
    assert t.title == "Hidden" and t.picture() == PNG


# --------------------------------------------------------------------------------- pictures beside
def test_folder_picture_finds_the_usual_names_in_any_case(tmp_path):
    song = put(tmp_path, "a.mp3", fx.id3(3, "S", "B"))
    assert lf.folder_picture(song) == ""
    put(tmp_path, "AlbumArtSmall.jpg", fx.JPEG)
    assert lf.folder_picture(song) == ""                    # the tiny Windows Media Player one is not good enough
    put(tmp_path, "random.jpg", fx.JPEG)
    assert lf.folder_picture(song) == ""
    put(tmp_path, "Folder.JPG", fx.JPEG)
    assert lf.folder_picture(song).endswith("Folder.JPG")
    put(tmp_path, "cover.png", PNG)
    assert lf.folder_picture(song).endswith("cover.png")    # "cover" outranks "folder"


def test_cover_for_file_prefers_the_embedded_picture_and_caches_it(env, tmp_path):
    song = put(tmp_path / "m", "a.mp3", fx.id3(3, "S", "B", "", PNG))
    put(tmp_path / "m", "cover.jpg", fx.JPEG)
    out = lf.cover_for_file(song)
    assert out.startswith(str(lf.covers_dir())) and out.endswith(".png")
    assert open(out, "rb").read() == PNG
    assert lf.cover_for_file(song) == out                    # the same file again: the same picture, not a second copy
    assert len(list(lf.covers_dir().iterdir())) == 1


def test_cover_for_file_falls_back_to_the_folder_then_to_nothing(env, tmp_path):
    song = put(tmp_path / "m", "a.mp3", fx.id3(3, "S", "B"))
    assert lf.cover_for_file(song) == ""
    cover = put(tmp_path / "m", "cover.jpg", fx.JPEG)
    assert lf.cover_for_file(song) == cover
    assert lf.cover_for_file(str(tmp_path / "gone.mp3")) == ""


def test_a_changed_file_gets_a_new_cached_picture(env, tmp_path):
    song = put(tmp_path / "m", "a.mp3", fx.id3(3, "S", "B", "", PNG))
    first = lf.cover_for_file(song)
    put(tmp_path / "m", "a.mp3", fx.id3(3, "S", "B", "", PNG2))
    second = lf.cover_for_file(song)
    assert first != second and open(second, "rb").read() == PNG2


def test_old_cached_covers_are_pruned(env):
    lf.covers_dir().mkdir(parents=True)
    for i in range(12):
        p = lf.covers_dir() / f"{i}.png"
        p.write_bytes(PNG)
        os.utime(p, (1000 + i, 1000 + i))
    lf.prune_covers(keep=5)
    assert sorted(int(p.stem) for p in lf.covers_dir().iterdir()) == list(range(7, 12))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")
def test_files_made_by_ffmpeg_are_read_too(tmp_path):
    cover = tmp_path / "c.jpg"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=orange:s=64x64:d=1", "-frames:v", "1", str(cover)], check=True)
    meta = ["-metadata", "title=Real One", "-metadata", "artist=Real Band", "-metadata", "album=Real LP"]
    cases = {
        "r3.mp3": ["-c:a", "libmp3lame", "-c:v", "copy", "-id3v2_version", "3"],
        "r4.mp3": ["-c:a", "libmp3lame", "-c:v", "copy", "-id3v2_version", "4"],
        "r.flac": ["-c:a", "flac", "-c:v", "copy", "-disposition:v", "attached_pic"],
        "r.m4a": ["-c:a", "aac", "-c:v", "copy", "-disposition:v", "attached_pic"],
    }
    for name, args in cases.items():
        out = tmp_path / name
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-i", str(cover),
                        "-map", "0", "-map", "1", *args, *meta, str(out)], check=True)
        t = lf.read_tags(str(out), True)
        assert (t.title, t.artist, t.album) == ("Real One", "Real Band", "Real LP"), name
        assert t.picture() == cover.read_bytes(), name


# --------------------------------------------------------------------------------------- the library
@pytest.fixture
def music(env, tmp_path):
    root = tmp_path / "Music"
    put(root / "Trippie Redd", "Van Cleef Island.mp3", fx.id3(3, "Van Cleef Island", "Trippie Redd", "Island LP", PNG))
    put(root / "misc", "track07.flac", fx.flac("Flac Song", "Some Band", "Flac LP", PNG2))                    # file name says nothing
    put(root / "misc", "No Tags At All.mp3", fx.id3(3))                                                         # Spotify shows the file name
    put(root / "Other", "Van Cleef Island.mp3", fx.id3(3, "Van Cleef Island", "Somebody Else", "", fx.png(9, 9, 9)))
    put(root / ".hidden", "Secret.mp3", fx.id3(3, "Secret", "Band", "", PNG))
    put(root / "Album", "01 Shared.m4a", fx.mp4("Shared", "Band", "Right Album", PNG))
    put(root / "Album2", "01 Shared.m4a", fx.mp4("Shared", "Band", "Wrong Album", PNG2))
    return root


def locator(root, extra=()):
    return lf.Locator(lambda: [str(root), *extra])


def test_scan_lists_audio_files_only_and_skips_hidden_folders(music):
    put(music, "notes.txt", b"hello")
    put(music, "pic.jpg", fx.JPEG)
    names = sorted(os.path.basename(p) for p in lf.scan([str(music)]))
    assert "notes.txt" not in names and "pic.jpg" not in names and "Secret.mp3" not in names
    assert names.count("Van Cleef Island.mp3") == 2 and "track07.flac" in names


def test_scan_survives_loops_depth_and_limits(tmp_path):
    root = tmp_path / "m"
    put(root, "a.mp3", fx.id3(3, "A", "B"))
    os.symlink(str(root), str(root / "loop"))
    deep = root
    for i in range(14):
        deep = deep / f"d{i}"
    put(deep, "deep.mp3", fx.id3(3, "Deep", "B"))
    names = [os.path.basename(p) for p in lf.scan([str(root)])]
    assert names == ["a.mp3"]                                # the loop is followed once, the too-deep file is left out
    for i in range(30):
        put(root / "many", f"{i:02}.mp3", fx.id3(3, str(i), "B"))
    assert len(lf.scan([str(root)], limit=10)) == 10


def test_a_file_is_found_by_its_tags(music):
    loc = locator(music)
    found = loc.find("Van Cleef Island", "Trippie Redd", "Island LP")
    assert found == str(music / "Trippie Redd" / "Van Cleef Island.mp3")
    assert loc.find("Flac Song", "Some Band") == str(music / "misc" / "track07.flac")      # the name of the file doesn't matter


def test_the_artist_must_agree_so_a_namesake_is_not_picked(music):
    loc = locator(music)
    assert loc.find("Van Cleef Island", "Somebody Else") == str(music / "Other" / "Van Cleef Island.mp3")
    assert loc.find("Van Cleef Island", "Nobody At All") == ""


def test_the_album_picks_between_two_files_of_the_same_song(music):
    loc = locator(music)
    assert loc.find("Shared", "Band", "Wrong Album").endswith("Album2/01 Shared.m4a")
    assert loc.find("Shared", "Band", "Right Album").endswith("Album/01 Shared.m4a")


def test_brackets_feat_and_case_do_not_matter(music):
    loc = locator(music)
    assert loc.find("VAN CLEEF ISLAND (feat. Someone) - Remastered 2014", "trippie redd") == str(music / "Trippie Redd" / "Van Cleef Island.mp3")


def test_a_file_without_a_title_tag_is_known_by_its_name(music):
    assert locator(music).find("No Tags At All", "") == str(music / "misc" / "No Tags At All.mp3")


def test_a_hidden_folder_is_not_searched(music):
    assert locator(music).find("Secret", "Band") == ""


def test_a_direct_file_url_wins_without_any_search(music, tmp_path):
    song = put(tmp_path / "elsewhere", "x y.mp3", fx.id3(3, "Anything", "Anyone"))
    url = "file://" + song.replace(" ", "%20")
    assert locator(music).find("Whatever", "Whoever", "", url) == song


def test_cover_returns_the_picture_of_the_found_file(music):
    out = locator(music).cover("Flac Song", "Some Band", "Flac LP")
    assert open(out, "rb").read() == PNG2


def test_a_missing_song_gives_nothing_and_a_new_file_is_found_after_forget(music):
    loc = locator(music)
    assert loc.cover("Brand New", "Fresh Band") == ""
    put(music, "Brand New.mp3", fx.id3(3, "Brand New", "Fresh Band", "", PNG))
    assert loc.cover("Brand New", "Fresh Band") == ""            # a miss is remembered for a short while
    loc.forget()
    assert open(loc.cover("Brand New", "Fresh Band"), "rb").read() == PNG


def test_tags_are_read_once_and_remembered_on_disk(music, monkeypatch):
    calls = []
    real = lf.read_tags
    monkeypatch.setattr(lf, "read_tags", lambda path, want_picture=False: (calls.append(path), real(path, want_picture))[1])
    loc = locator(music)
    loc.find("Flac Song", "Some Band")
    first = len(calls)
    assert first >= 1
    loc.forget()
    loc.find("Flac Song", "Some Band")
    assert len(calls) == first                                   # same files, same tags: nothing read again
    assert (lf.paths.cache_dir() / "localfiles.json").is_file()
    again = locator(music)                                       # a new run of the app
    again.find("Flac Song", "Some Band")
    assert len(calls) == first
    time.sleep(0.01)
    os.utime(music / "misc" / "track07.flac", None)
    put(music / "misc", "track07.flac", fx.flac("Flac Song", "Some Band", "Flac LP", PNG))   # the file changed
    again.forget()
    again.find("Flac Song", "Some Band")
    assert len(calls) > first


def test_a_damaged_tag_cache_is_ignored(music):
    cache = lf.paths.cache_dir()
    cache.mkdir(parents=True)
    (cache / "localfiles.json").write_text('{"v": 1, "tags": {"/x.mp3": ["a"], "/y": 5}}')
    assert locator(music).find("Flac Song", "Some Band")
    (cache / "localfiles.json").write_text("not json")
    assert locator(music).find("Flac Song", "Some Band")


def test_request_answers_on_the_main_loop_and_shares_one_search(music):
    loc = locator(music)
    answers = []
    for _ in range(3):
        loc.request("Flac Song", "Some Band", "Flac LP", answers.append)
    assert pump(lambda: len(answers) == 3)
    assert len(set(answers)) == 1 and open(answers[0], "rb").read() == PNG2
    later = []
    loc.request("Flac Song", "Some Band", "Flac LP", later.append)
    assert later == answers[:1]                                  # known now: answered at once
    nothing = []
    loc.request("", "x", "", nothing.append)
    assert nothing == [""]
    miss = []
    loc.request("Not Here", "x", "", miss.append)
    assert pump(lambda: miss == [""])


# ------------------------------------------------------------------------------ where to look
def test_music_folders_are_the_configured_ones_plus_the_usual_ones(env):
    home = env
    (home / "Music").mkdir()
    (home / "Stuff").mkdir()
    folders = lf.music_folders(["~/Stuff", str(home / "Stuff"), "~/nowhere", "", "~/Music"])
    assert folders == [str(home / "Stuff"), str(home / "Music")]


def test_the_xdg_music_folder_is_used(env):
    (env / "Tunes").mkdir()
    (env / ".config" / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Desktop"\nXDG_MUSIC_DIR="$HOME/Tunes"\n')
    assert lf.xdg_music_dir() == str(env / "Tunes")
    assert lf.music_folders() == [str(env / "Tunes")]


def test_spotifys_local_files_list_is_read_for_paths(env):
    a = put(env / "Songs", "Left Alone.mp3", fx.id3(3, "Left Alone", "Band"))
    b = put(env / "Songs" / "sub dir", "Ünïcode Name.flac", fx.flac("U", "B"))
    bank = env / ".config" / "spotify" / "Users" / "me-user" / "local-files.bnk"
    bank.parent.mkdir(parents=True)
    blob = (b"\x08\x01\x00junk" + bytes((len(a),)) + a.encode() + b"\x00\x00\x07garbage\xff\xfe" +
            bytes((len(b.encode()),)) + b.encode() + b"\x00" + b"/not/there/at/all.mp3\x00" + b"/some/dir/readme.txt")
    bank.write_bytes(blob)
    assert sorted(lf.spotify_local_files()) == sorted([a, b])


def test_files_from_spotifys_list_outside_the_folders_are_found(env, tmp_path):
    song = put(env / "Odd Place", "whatever.mp3", fx.id3(3, "Odd One", "Odd Band", "", PNG))
    bank = env / ".config" / "spotify" / "Users" / "me-user" / "local-files.bnk"
    bank.parent.mkdir(parents=True)
    bank.write_bytes(bytes((len(song),)) + song.encode() + b"\x00")
    loc = lf.Locator(lambda: [str(tmp_path / "empty")])
    assert loc.find("Odd One", "Odd Band") == song


def test_spotifys_prefs_name_folders(env):
    (env / "Fromprefs").mkdir()
    prefs = env / ".config" / "spotify" / "prefs"
    prefs.parent.mkdir(parents=True)
    prefs.write_text(f'audio.sync_bitrate_enumeration=4\nlocal-files.source="{env}/Fromprefs"\nunrelated="{env}/Elsewhere"\n')
    assert lf.spotify_pref_folders() == [str(env / "Fromprefs")]


# ------------------------------------------------------------------------------------------ config
def test_music_folders_in_config_are_cleaned():
    from glass_player import config
    assert config.clean_folders(" ~/a ; ;/b;~/a ") == ["~/a", "/b"]
    assert config.clean_folders(["x", 5, None, "x", "y"]) == ["x", "y"]
    assert config.clean_folders(None) == [] and config.clean_folders({"a": 1}) == []
    assert len(config.clean_folders([str(i) for i in range(50)])) == 20


def test_music_folders_load_from_config_json(env):
    from glass_player import config, paths
    paths.config_dir().mkdir(parents=True)
    paths.config_file().write_text('{"library": {"music_folders": ["~/x", 3, "~/x"], "locals_in_liked": "yes"}}')
    cfg = config.load()
    assert cfg["library"]["music_folders"] == ["~/x"] and cfg["library"]["locals_in_liked"] is True
    paths.config_file().write_text('{"library": 4}')
    assert config.load()["library"] == {"locals_in_liked": True, "music_folders": []}


# ----------------------------------------------------------------------------------------- the engine
def test_the_engine_takes_the_cover_from_the_file_before_asking_spotify(web, env, tmp_path):
    from glass_player.engine import Engine
    from test_spotify import logged_in
    root = tmp_path / "songs"
    put(root, "a.mp3", fx.id3(3, "Cover In File", "Some Band", "", PNG))
    put(root, "b.mp3", fx.id3(3, "Cover On Spotify", "Some Band"))
    eng = Engine()
    eng.cfg["library"]["music_folders"] = [str(root)]
    eng.store.data = logged_in(web).data                                # the engine's own store, now logged in
    assert eng.store.connected
    web.catalog = [catalog_track(1, name="Cover On Spotify", artist="Some Band"),
                   catalog_track(2, name="Cover In File", artist="Some Band")]

    got = {}
    eng.local_cover("Cover In File", "Some Band", "", lambda u: got.setdefault("file", u))
    eng.local_cover("Cover On Spotify", "Some Band", "", lambda u: got.setdefault("spotify", u))
    eng.local_cover("Nowhere At All", "Nobody", "", lambda u: got.setdefault("none", u))
    assert pump(lambda: len(got) == 3, 10)
    assert open(got["file"], "rb").read() == PNG                       # not the Spotify picture
    assert got["spotify"].startswith("http")                           # no picture in the file: Spotify is asked
    assert got["none"] == ""
    queries = [r["query"].get("q", "") for r in web.requests if r["path"].endswith("/search")]
    assert queries and all("in file" not in q.lower() for q in queries)    # the song with a picture was never searched for


def test_a_local_cover_needs_no_spotify_login(env, tmp_path):
    from glass_player.engine import Engine
    root = tmp_path / "songs"
    put(root, "a.mp3", fx.id3(3, "Offline", "Band", "", PNG))
    eng = Engine()
    eng.cfg["library"]["music_folders"] = [str(root)]
    assert not eng.store.connected
    got = []
    eng.local_cover("Offline", "Band", "", got.append)
    assert pump(lambda: got)
    assert open(got[0], "rb").read() == PNG
    missing = []
    eng.local_cover("Not Even Here", "Band", "", missing.append)
    assert pump(lambda: missing == [""])


def test_changing_the_music_folders_looks_again(env, tmp_path):
    from glass_player.engine import Engine
    eng = Engine()
    got = []
    eng.local_cover("Later Song", "Band", "", got.append)
    assert pump(lambda: got == [""])
    put(tmp_path / "newhome", "x.mp3", fx.id3(3, "Later Song", "Band", "", PNG))
    eng.set_option("library", "music_folders", [str(tmp_path / "newhome")])
    again = []
    eng.local_cover("Later Song", "Band", "", again.append)
    assert pump(lambda: again)
    assert open(again[0], "rb").read() == PNG
