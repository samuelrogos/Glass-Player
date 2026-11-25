#!/usr/bin/env python3
"""Drive the real Glass Player window against a fake Spotify player and fake web services; take screenshots.

Needs a display and a session bus. Run it with the system Python (it has PyGObject):

    GSK_RENDERER=cairo GTK_A11Y=none xvfb-run -a -s "-screen 0 2000x1200x24" \
        dbus-run-session -- /usr/bin/python3.12 tests/ui_harness.py OUTDIR

What it does: creates an isolated HOME with a saved Spotify login, starts a fake MPRIS player (tests/fake_mpris.py)
and a fake LRCLIB / Spotify / cover-art server (tests/fake_web.py), opens the window and walks through every page
like a user would, checking the result after each step. Screenshots (the window composited over a plain backdrop)
go to OUTDIR. Exit status is 1 when a check fails.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "ui-shots").resolve()
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="glass-player-ui-"))

# ------------------------------------------------------------------ sandbox (before importing the app)
HOME = WORK / "home"
(HOME / ".config").mkdir(parents=True)
os.environ.update({
    "HOME": str(HOME), "XDG_CONFIG_HOME": str(HOME / ".config"), "XDG_CACHE_HOME": str(HOME / ".cache"),
    "XDG_DATA_HOME": str(HOME / ".local" / "share"), "GLASS_HYPR_DIR": str(HOME / ".config" / "hypr"),
})

import fake_web  # noqa: E402
from fake_web import FakeWeb, catalog_track, spotify_local, spotify_playlist, spotify_track  # noqa: E402

COVER_COLOURS = (((240, 160, 96), (59, 29, 94)), ((74, 163, 224), (11, 42, 74)),
                 ((123, 209, 138), (14, 59, 43)), ((232, 106, 138), (42, 17, 56)))
fake_web.COVERS = list(COVER_COLOURS)       # the server picks one by the number in /art/N.png
_cover_cache: dict[tuple, bytes] = {}


def cover_png(top: tuple, bottom: tuple, *_ignored) -> bytes:
    """A 900 px plasma in the two colours, standing in for album art."""
    key = (top, bottom)
    if key not in _cover_cache:
        a, b = ("#%02x%02x%02x" % tuple(c) for c in key)
        _cover_cache[key] = subprocess.run(
            ["convert", "-seed", str(7 + sum(top) % 50), "-size", "900x900", f"plasma:{a}-{b}", "-blur", "0x6", "png:-"],
            check=True, capture_output=True).stdout
    return _cover_cache[key]


LYRICS = """\
[00:06.00]Streetlights hum a quiet tune
[00:11.50]While the city folds its wings
[00:17.00]I keep the window half way down
[00:22.50]And count the passing things
[00:28.00]
[00:31.00]Every mile a small goodbye
[00:36.50]Every turn a brand new start
[00:42.00]Headlights paint the ceiling gold
[00:47.50]And I carry you in my heart
[00:53.00]Hold the line, hold the light
[00:58.50]We're only halfway home tonight
[01:04.00]Hold the line, hold the light
[01:09.50]Everything will be alright
[01:16.00]
[01:20.00]Radio static, soft and low
[01:25.50]Fading into somebody's song
[01:31.00]I never knew the words before
[01:36.50]But I'm humming right along
[01:42.00]Hold the line, hold the light
[01:47.50]We're only halfway home tonight
[01:53.00]Hold the line, hold the light
[01:58.50]Everything will be alright
[02:08.00]Dawn is waiting down the road
[02:13.50]Pink and quiet on the glass
[02:19.00]All the lights are turning off
[02:24.50]One by one, they let us pass
"""

PLAIN_ONLY = "Nothing is synced here\nJust the words\nAs plain text"

ECHO = """\
[00:02.00]I keep falling (falling down)
[00:06.00]Hold me close
[00:06.00](hold me now)
[00:10.00]Two voices at once
[00:10.00]Singing together here
[00:15.00](a lonely echo)
[00:18.00]Last line of the song
"""

CHECKS: list[tuple[bool, str]] = []


def check(cond: bool, what: str) -> None:
    CHECKS.append((bool(cond), what))
    print(("  ok    " if cond else "  FAIL  ") + what, flush=True)


# ------------------------------------------------------------------------- fake world
web = FakeWeb().start()
fake_web.png_bytes = cover_png            # the server calls this for /art/N.png
os.environ["GLASS_LRCLIB_URL"] = f"{web.base}/lrclib"
os.environ["GLASS_SPOTIFY_API_URL"] = f"{web.base}/v1"
os.environ["GLASS_SPOTIFY_ACCOUNTS_URL"] = f"{web.base}/accounts"
os.environ["GLASS_SPICY_URL"] = f"{web.base}/spicy"


def art(n: int) -> str:
    return f"{web.base}/art/{n}.png"


def songs(count: int, start: int = 0) -> list[dict]:
    names = ["Midnight Drive", "Glass Houses", "Neon Rain", "Slow Burn", "Paper Moons", "Afterglow", "Static Hearts",
             "Velvet Skyline", "Low Tide", "Northern Lights", "Satellite", "Golden Hour", "Dust & Echoes",
             "The Long Way Home", "Blue Hour", "Wildflower", "Harbour Lights", "Quiet Thunder", "Daydream Machine",
             "Cold Coffee", "Polaroid", "Winter Sun", "Fireflies", "Last Train"]
    artists = ["The Fakers", "Solo Act", "Nova Bloom", "Kite & Compass", "Hollow Pines", "Marlowe"]
    albums = ["Test Pressing", "Quiet", "Afterglow EP", "Long Way Home", "Blue Hour"]
    rows = []
    for i in range(start, start + count):
        row = spotify_track(i, name=names[i % len(names)] + ("" if i < len(names) else f" {i // len(names) + 1}"),
                            artist=artists[i % len(artists)], album=albums[i % len(albums)], key="item")
        row["item"]["album"]["images"] = [{"url": art(i), "width": 640}]
        row["added_at"] = f"2026-0{1 + i % 9}-{1 + (i * 7) % 28:02d}T10:00:00Z"
        rows.append(row)
    return rows


SPICY_KEY = "sl_sk_harnesskey12345"
SPICY_TRACK = "4uLU6hMCjMI75M1A2tKUQC"
SPICY_BODY = {
    "Type": "Syllable", "source": "spicy_lyrics",
    "UploadAttribution": {"Uploader": {"username": "alice", "url": "https://example.org/alice"}},
    "Content": [
        {"Type": "Vocal", "OppositeAligned": False, "Lead": {"StartTime": 1.0, "EndTime": 3.0, "Syllables": [
            {"Text": "Hel", "StartTime": 1.0, "EndTime": 1.4, "IsPartOfWord": True},
            {"Text": "lo", "StartTime": 1.4, "EndTime": 1.9, "IsPartOfWord": False},
            {"Text": "world", "StartTime": 2.0, "EndTime": 3.0, "IsPartOfWord": False}]}},
        {"Type": "Vocal", "OppositeAligned": True, "Lead": {"StartTime": 14.0, "EndTime": 17.0, "Syllables": [
            {"Text": "answer", "StartTime": 14.0, "EndTime": 15.0, "IsPartOfWord": False},
            {"Text": "from", "StartTime": 15.0, "EndTime": 16.0, "IsPartOfWord": False},
            {"Text": "the", "StartTime": 16.0, "EndTime": 16.4, "IsPartOfWord": False},
            {"Text": "right", "StartTime": 16.4, "EndTime": 17.0, "IsPartOfWord": False}]}},
    ],
}


def seed_world() -> None:
    web.exact[("Northern Lights", "The Fakers", "Test Pressing")] = {
        "id": 1, "trackName": "Northern Lights", "artistName": "The Fakers", "albumName": "Test Pressing",
        "duration": 200, "instrumental": False, "plainLyrics": "x", "syncedLyrics": LYRICS}
    web.exact[("Second Song - 2011 Remaster", "The Fakers", "Test Pressing")] = {
        "id": 2, "trackName": "Second Song", "artistName": "The Fakers", "albumName": "Test Pressing",
        "duration": 185, "instrumental": False, "plainLyrics": PLAIN_ONLY, "syncedLyrics": None}
    if os.environ.get("HARNESS_NO_PLAIN"):
        web.exact.pop(("Second Song - 2011 Remaster", "The Fakers", "Test Pressing"))
    web.exact[("Echo Chamber", "The Fakers", "Test Pressing")] = {
        "id": 4, "trackName": "Echo Chamber", "artistName": "The Fakers", "albumName": "Test Pressing",
        "duration": 200, "instrumental": False, "plainLyrics": "x", "syncedLyrics": ECHO}
    web.exact[("No Words Here", "Solo Act", "Quiet")] = {
        "id": 3, "trackName": "No Words Here", "artistName": "Solo Act", "albumName": "Quiet",
        "duration": 240, "instrumental": True, "plainLyrics": None, "syncedLyrics": None}

    pls = [
        spotify_playlist("late", "Late Night Drive", total=24),
        spotify_playlist("focus", "Focus", total=60),
        spotify_playlist("gym", "Gym Collab", owner="friend", collaborative=True, total=12),
        spotify_playlist("mix", "Chill Mix (made by Spotify)", owner="spotify", total=50),
        spotify_playlist("sunday", "Sunday Morning", total=18),
        spotify_playlist("dupes", "Doubles & Local", total=5),
    ]
    for i, p in enumerate(pls):
        p["images"] = [{"url": art(i + 1), "width": 300}]
    web.playlists = pls
    web.playlist_items["late"] = songs(24)
    web.playlist_items["focus"] = songs(60, 3)
    web.playlist_items["gym"] = songs(12, 9)
    web.playlist_items["sunday"] = songs(18, 5)
    three = songs(3)
    local_row = spotify_local(7)
    local_row["track"]["album"]["images"] = []
    web.playlist_items["dupes"] = [three[0], three[1], json.loads(json.dumps(three[0])), three[2], local_row]
    web.saved = [{**r, "track": r.pop("item")} for r in songs(40, 2)]
    found = catalog_track(30, name="Local 7", artist="Some Band", album="Demo")      # Spotify knows the local file's song
    found["album"]["images"] = [{"url": art(2), "width": 640}]
    web.catalog = [found]
    web.valid_tokens.add("AT-harness")
    token = {"client_id": "0123456789abcdef0123456789abcdef", "access_token": "AT-harness", "refresh_token": "RT-1",
             "expires_at": time.time() + 3600, "user_id": "samuel", "user_name": "Samuel"}
    cfg_dir = HOME / ".config" / "glass-player"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "spotify.json").write_text(json.dumps(token))
    (cfg_dir / "config.json").write_text(json.dumps({"spotify": {"client_id": token["client_id"]}}))


seed_world()
mpris_log = WORK / "mpris.jsonl"
mpris = subprocess.Popen([sys.executable, str(ROOT / "tests" / "fake_mpris.py"), "--log", str(mpris_log), "--art-base", f"{web.base}/art"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
assert mpris.stdout.readline().strip() == "ready"


def mpris_cmd(**cmd) -> None:
    mpris.stdin.write(json.dumps(cmd) + "\n")
    mpris.stdin.flush()


def mpris_calls() -> list[str]:
    if not mpris_log.exists():
        return []
    return [json.loads(line)["method"] for line in mpris_log.read_text().splitlines()]


# ------------------------------------------------------------------------------- GTK
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

from glass_player import sorting  # noqa: E402
from glass_player.ui.lyrics_view import css_class_for  # noqa: E402
from glass_player.ui import app as appmod  # noqa: E402

WARNINGS: list[str] = []
SONG_TITLES = ["Northern Lights", "Second Song - 2011 Remaster", "No Words Here"]


def _on_log(domain, level, message, _data) -> None:
    WARNINGS.append(f"{domain}: {message}")
    print(f"   !! {domain}: {message}", flush=True)
    if os.environ.get("HARNESS_DEBUG"):
        traceback.print_stack()


for _domain in ("Gtk", "Gdk", "Gsk", "GLib-GObject", "Pango", "GLib"):
    GLib.log_set_handler(_domain, GLib.LogLevelFlags.LEVEL_WARNING | GLib.LogLevelFlags.LEVEL_CRITICAL, _on_log, None)


def shot(name: str, widget: Gtk.Widget | None = None) -> None:
    """Render the window (or a widget) to PNG and composite it over a dark gradient, like a wallpaper behind glass."""
    widget = widget or player.win
    w, h = widget.get_width(), widget.get_height()
    node = None
    for _attempt in range(10):            # right after a resize or a page switch the widget can be briefly empty
        w, h = widget.get_width(), widget.get_height()
        paintable = Gtk.WidgetPaintable.new(widget)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is not None:
            break
        pump(300)
    if node is None:
        check(False, f"screenshot {name}: nothing to draw")
        return
    tex = widget.get_native().get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h))
    raw = WORK / f"{name}-raw.png"
    tex.save_to_png(str(raw))
    subprocess.run(["convert", "-size", f"{w}x{h}", "gradient:#2b2742-#12111c", "(", str(raw), ")", "-composite", str(OUT / f"{name}.png")],
                   check=True)


def _spin(deadline: float, cond=None) -> bool:
    """Run the main loop until the deadline (or until cond() is true). Never trusts ctx.pending() to settle."""
    ctx = GLib.MainContext.default()
    while time.monotonic() < deadline:
        for _ in range(200):
            if not ctx.iteration(False):
                break
        if cond is not None and cond():
            return True
        time.sleep(0.005)
    return bool(cond()) if cond is not None else True


def pump(ms: int) -> None:
    """Let the main loop run (used inside steps, which are plain functions called from timeouts)."""
    _spin(time.monotonic() + ms / 1000)


def wait_for(cond, seconds: float = 8.0) -> bool:
    return _spin(time.monotonic() + seconds, cond)


def lyric_classes(view) -> list[str]:
    """How far each lyric row is from the current one (d0 is current), as the view sees it."""
    return [css_class_for(i, view.active, view.plain, view.lit) or "-" for i in range(len(view.rows))]


def find(widget: Gtk.Widget, kind: type) -> list:
    found = []
    stack = [widget]
    while stack:
        w = stack.pop()
        if isinstance(w, kind):
            found.append(w)
        c = w.get_first_child()
        while c is not None:
            stack.append(c)
            c = c.get_next_sibling()
    return found


# ------------------------------------------------------------------------------- the walk-through
def walk() -> None:
    win = player.win
    eng = player.engine
    print("windowed layout", flush=True)
    check(wait_for(lambda: eng.state.available and eng.track.title == "Northern Lights"), "Spotify (fake) found, song shown")
    check(wait_for(lambda: eng.lyrics_status == "ready"), "lyrics found for the current song")
    check(wait_for(lambda: eng.art_texture is not None), "cover art loaded")
    pump(1200)
    shot("01-now-playing")

    print("playlists in the sidebar", flush=True)
    check(wait_for(lambda: _count_rows(win) == 6), "6 playlists listed in the sidebar")
    check(_nav_keys(win) == ["now", "liked", "queue", "pl:late", "pl:focus", "pl:gym", "pl:mix", "pl:sunday", "pl:dupes", "settings"], f"sidebar rows are right: {_nav_keys(win)}")
    check(not win.bar_revealer.get_reveal_child() and win.now.controls.get_visible(), "Now Playing: no bottom bar, its own controls instead")

    print("liked songs", flush=True)
    win.show_page("liked")
    check(wait_for(lambda: win.tracks.store.get_n_items() == 41 and eng.library.locals_state == "ready"),
          f"40 liked songs + the local file found in a playlist ({win.tracks.store.get_n_items()})")
    liked_local = [it for it in win.tracks.items if it.track.is_local]
    check(len(liked_local) == 1 and liked_local[0].track.context_uri == "spotify:playlist:dupes" and liked_local[0].track.position == 4,
          "…it remembers the playlist it sits in")
    pump(800)
    pos_local = next(i for i in range(win.tracks.store.get_n_items()) if win.tracks.store.get_item(i).track.is_local)
    win.tracks.view.scroll_to(pos_local, Gtk.ListScrollFlags.NONE, None)          # the local file is the last row
    pump(1800)
    shot("02b-liked-songs-local-row")
    row = next((r for r in win.tracks._bound if r.item is not None and r.item.track.is_local), None)
    check(row is not None and row.tag.get_visible(), "…and it is tagged LOCAL")
    if row is not None:
        ok_t, tb = row.tag.compute_bounds(row)
        ok_r, rb = row.title.compute_bounds(row)
        ok_a, ab = row.artist.compute_bounds(row)
        mid = row.get_height() / 2.0
        check(ok_t and abs((tb.get_y() + tb.get_height() / 2.0) - mid) <= 2.0, f"the tag is centred on the whole row ({tb.get_y() + tb.get_height() / 2.0:.1f} vs {mid:.1f})")
        check(ok_r and ok_a and tb.get_x() >= rb.get_x() + rb.get_width() - 1 and tb.get_y() > rb.get_y() - 1,
              f"…as its own column to the right of the text, not on the title line (tag x {tb.get_x():.0f}, title {rb.get_x():.0f}+{rb.get_width():.0f})")
        check(row.thumb._tex is not None and eng.covers.cached("Local 7", "Some Band") == art(2),
              "…and its cover was found on Spotify by title and artist")
    if os.environ.get("HARNESS_DEBUG"):
        lib = eng.library
        print("   debug:", lib.track_state, lib.track_error, len(lib.tracks.get("liked", [])), [r["path"] for r in web.requests][-8:], flush=True)
    pump(1200)
    shot("02-liked-songs")

    print("a playlist you can read", flush=True)
    win.show_page("pl:late")
    check(wait_for(lambda: win.tracks.store.get_n_items() == 24), f"playlist loaded ({win.tracks.store.get_n_items()} songs)")
    pump(1200)
    shot("03-playlist")
    win.tracks.filter_entry.set_text("night")
    pump(300)
    n = win.tracks.filtered.get_n_items()
    check(0 < n < 24, f"filter narrows the list ({n} left for 'night')")
    shot("04-playlist-filtered")
    win.tracks.filter_entry.set_text("")
    pump(200)
    check(win.tracks.filtered.get_n_items() == 24, "clearing the filter brings every song back")

    print("playing from a playlist", flush=True)
    web.requests.clear()
    win.tracks._activate(None, 3)
    pump(600)
    req = web.last("/v1/me/player/play", "PUT")
    body = json.loads(req["body"]) if req and req["body"] else {}
    check(req is not None and body.get("context_uri") == "spotify:playlist:late", f"play request sent with the playlist as context ({body})")
    check(body.get("offset") == {"position": 3}, "…starting at the row you picked (by position)")

    print("sorting", flush=True)
    t = win.tracks
    shown = lambda: [t.sorted.get_item(i).track for i in range(t.sorted.get_n_items())]
    sort_to = lambda mode: (t.sort_action.activate(GLib.Variant.new_string(mode)), pump(250))
    check(t.mode == "order" and [x.name for x in shown()][:2] == ["Midnight Drive", "Glass Houses"], "playlist order by default")
    sort_to("title")
    names = [x.name for x in shown()]
    check(names == sorted(names, key=str.casefold), f"sorted by title ({names[:3]})")
    sort_to("length_desc")
    lens = [x.duration_ms for x in shown()]
    check(lens == sorted(lens, reverse=True), "sorted by length, longest first")
    sort_to("length_asc")
    lens = [x.duration_ms for x in shown()]
    check(lens == sorted(lens), "sorted by length, shortest first")
    sort_to("added_desc")
    dates = [x.added_at for x in shown()]
    check(dates == sorted(dates, reverse=True), "newest added first")
    sort_to("added_asc")
    dates = [x.added_at for x in shown()]
    check(dates == sorted(dates), "oldest added first")
    sort_to("artist")
    arts = [sorting._name(x.artists) for x in shown()]
    check(arts == sorted(arts), "sorted by artist (ignoring a leading 'The')")
    sort_to("album")
    albs = [x.album.casefold() for x in shown()]
    check(albs == sorted(albs), "sorted by album")
    check(t.sort_label.get_text() == "Album", "the sort button says what it is sorted by")
    shot("04b-playlist-sorted-by-album")
    t.filter_entry.set_text("quiet")
    pump(250)
    albs = [x.album.casefold() for x in shown()]
    check(albs == sorted(albs) and 0 < t.filtered.get_n_items() < 24, f"sorting and filtering work together ({t.filtered.get_n_items()} left)")
    t.filter_entry.set_text("")
    sort_to("length_desc")
    web.requests.clear()
    t._activate(None, 1)                      # second longest song
    pump(500)
    req = web.last("/v1/me/player/play", "PUT")
    body = json.loads(req["body"]) if req and req["body"] else {}
    want = [x.uri for x in shown()][1:101]
    check("context_uri" not in body and body.get("uris", [])[:3] == want[:3] and body.get("offset") == {"uri": want[0]},
          f"a sorted list plays in the order shown, from the song you picked ({str(body)[:110]})")
    check(eng.cursor.order is not None and eng.cursor.index == t.sorted.get_item(1).index, "…and the highlight follows that order")
    check(eng.cfg["ui"]["sort"].get("late") == "length_desc", "the sort is remembered for this playlist")
    win.show_page("pl:focus")
    check(wait_for(lambda: t.store.get_n_items() == 60) and t.mode == "order", "another playlist starts in its own order")
    win.show_page("pl:late")
    check(wait_for(lambda: t.store.get_n_items() == 24) and t.mode == "length_desc", "coming back restores the sort")
    sort_to("order")
    pump(300)

    print("the same song twice, and local files", flush=True)
    win.show_page("pl:dupes")
    check(wait_for(lambda: t.store.get_n_items() == 5), f"a playlist with a repeated song and a local file loads ({t.store.get_n_items()} rows)")
    pump(600)
    local = t.items[4].track
    check(local.is_local and local.playable and local.position == 4, "the local file is listed and playable")
    tags = [r.tag.get_visible() for r in t._bound if r.item is not None and r.item.index == 4]
    check(tags == [True], "…and tagged as a local file")
    shot("04c-doubles-and-local")
    web.requests.clear()
    t._activate(None, 2)                      # the SECOND copy of the first song
    pump(400)
    body = json.loads(web.last("/v1/me/player/play", "PUT")["body"])
    check(body == {"context_uri": "spotify:playlist:dupes", "offset": {"position": 2}}, f"plays row 3, not the first copy ({body})")
    mpris_cmd(cmd="set_song", id="id0000", title="Midnight Drive", artists=["The Fakers"], album="Test Pressing", length=180, pos=1)
    check(wait_for(lambda: eng.track.title == "Midnight Drive"), "the player now plays the repeated song")
    pump(300)
    marked = sorted(r.item.index for r in t._bound if r.item is not None and r.has_css_class("current"))
    check(marked == [2], f"only the row you started is highlighted ({marked})")
    mpris_cmd(cmd="set_song", id="id0001", title="Glass Houses", artists=["Solo Act"], album="Quiet", length=181)
    check(wait_for(lambda: eng.track.title == "Glass Houses"), "next song")
    pump(300)
    marked = sorted(r.item.index for r in t._bound if r.item is not None and r.has_css_class("current"))
    check(marked == [1], f"the highlight moved to it ({marked})")
    mpris_cmd(cmd="set_song", id="id0000", title="Midnight Drive", artists=["The Fakers"], album="Test Pressing", length=180)
    check(wait_for(lambda: eng.track.title == "Midnight Drive"), "the repeated song comes round again")
    pump(300)
    marked = sorted(r.item.index for r in t._bound if r.item is not None and r.has_css_class("current"))
    check(marked == [2], f"…and it's the next copy that lights up, not both ({marked})")
    mpris_cmd(cmd="set_song", id="deadbeef", title="Local 7", artists=["Some Band"], album="Demo", length=207, local=True,
              url="spotify:local:Some+Band:Demo:Local+7:207")
    check(wait_for(lambda: eng.track.title == "Local 7"), "a local file is playing")
    pump(300)
    marked = sorted(r.item.index for r in t._bound if r.item is not None and r.has_css_class("current"))
    check(marked == [4], f"the local file's row is the highlighted one ({marked})")
    web.requests.clear()
    t._activate(None, 4)
    pump(400)
    body = json.loads(web.last("/v1/me/player/play", "PUT")["body"])
    check(body.get("offset") == {"position": 4} and body.get("context_uri") == "spotify:playlist:dupes", f"a local file is started by its row ({body})")
    mpris_cmd(cmd="track", index=0, pos=42)
    check(wait_for(lambda: eng.track.title == "Northern Lights"), "back to the first song")

    print("pinned playlists and folders", flush=True)
    win._toggle_pin("sunday")
    pump(200)
    check(_nav_keys(win) == ["now", "liked", "queue", "pl:sunday", "pl:late", "pl:focus", "pl:gym", "pl:mix", "pl:dupes", "settings"], f"pinned playlist moves to the top ({_nav_keys(win)})")
    win._new_folder("  Work   stuff ", "focus")
    pump(200)
    keys = _nav_keys(win)
    fk = [k for k in keys if k.startswith("folder:")]
    check(len(fk) == 1 and keys.index("pl:focus") == keys.index(fk[0]) + 1 and keys.count("pl:focus") == 1, f"a folder holds the playlist ({keys})")
    folder_row = win._find_row(win.playlists, fk[0])
    check("Work stuff" in _all_text(folder_row), "the folder name is tidied up")
    shot("14-sidebar-pins-folders")
    win._row_chosen(win.playlists, folder_row)
    pump(200)
    check("pl:focus" not in _nav_keys(win), "closing the folder hides its playlists")
    win._row_chosen(win.playlists, win._find_row(win.playlists, fk[0]))
    pump(200)
    check("pl:focus" in _nav_keys(win), "…and opening shows them again")
    win.show_page("pl:focus")
    check(wait_for(lambda: win._current == "pl:focus" and t.store.get_n_items() == 60), "a playlist inside a folder opens")
    gest = Gtk.GestureClick.new()
    win._on_right_click(gest, 1, 20, 12, win._find_row(win.playlists, "pl:focus"))
    pump(300)
    check(bool(find(win, Gtk.PopoverMenu)), "right click opens the playlist menu")
    for pop in find(win, Gtk.PopoverMenu):
        pop.popdown()
    pump(300)
    pump(500)
    saved = json.loads((HOME / ".config" / "glass-player" / "config.json").read_text())
    check(saved["ui"]["pinned"] == ["sunday"] and saved["ui"]["folders"][0]["playlists"] == ["focus"]
          and saved["ui"]["folders"][0]["name"] == "Work stuff", "pins and folders are saved to the config")
    win.show_page("now")
    pump(200)

    print("a playlist Spotify won't share", flush=True)
    win.show_page("pl:mix")
    check(wait_for(lambda: win.tracks.body.get_visible_child_name() == "message"), "explanation shown for the unreadable playlist")
    pump(700)
    shot("05-unreadable")

    print("settings", flush=True)
    win.show_page("settings")
    pump(900)
    shot("06-settings")
    check("Connected as Samuel" in _all_text(win.settings), "settings show who is connected")

    print("the bottom bar in a big (maximized) window", flush=True)
    win.show_page("liked")
    win.set_default_size(2400, 1300)
    pump(1500)
    bar_h, cover_h = win.bar.get_height(), win.bar.cover_btn.get_height()
    check(win.bar_revealer.get_reveal_child(), "the bottom bar shows on the song lists")
    check(0 < bar_h <= 100 and 0 < cover_h <= 70, f"…and stays slim in a {win.get_width()}x{win.get_height()} window (bar {bar_h}px, cover {cover_h}px)")
    shot("15-large-window-liked")
    win.show_page("now")
    pump(900)
    np_ = win.now
    cover_px = np_.cover.art.get_width()
    pw = np_.get_width()
    check(cover_px > 290 and cover_px <= 0.35 * pw, f"Now Playing grows in a big window: the cover is {cover_px}px in a {pw}px page")
    check(np_.has_css_class("np-k2") or np_.has_css_class("np-k3"), "…and so do the names and times (type tier)")
    check(np_.pane.view.font_scale > 1.2, f"…and the lyrics ({np_.pane.view.font_scale:.2f}x)")
    ok_c, cb = np_.cover.compute_bounds(np_)
    ok_p, pb = np_.pane.compute_bounds(np_)
    check(ok_c and ok_p and cb.get_x() + cb.get_width() < pb.get_x(), "…with the cover and the lyrics card side by side")
    shot("15b-large-window-now-playing")
    eng.set_option("ui", "bottom_bar", "always")
    pump(500)
    check(win.bar_revealer.get_reveal_child() and not win.now.controls.get_visible(), "'always' shows the bar on Now Playing too and hides the duplicate controls")
    eng.set_option("ui", "bottom_bar", "never")
    pump(500)
    win.show_page("liked")
    pump(500)
    check(not win.bar_revealer.get_reveal_child(), "'never' hides it everywhere")
    eng.set_option("ui", "bottom_bar", "auto")
    win.show_page("now")
    pump(500)

    print("seeking", flush=True)
    sb = win.now.controls.get_first_child().seek
    check(sb.get_width() > 100 and sb.usable(), f"the seek bar is live ({sb.get_width()}px wide)")
    from glass_player.ui.seekbar import KNOB
    x_at = lambda frac: KNOB / 2 + (sb.get_width() - KNOB) * frac
    mpris_log.write_text("")
    sb._begin(None, x_at(0.75), 0)
    check(sb.dragging and abs(sb.position - 150) < 1, "pressing shows where you would land")
    sb._update(None, x_at(0.25) - x_at(0.75), 0)
    check(abs(sb.position - 50) < 1, "dragging moves it")
    check("SetPosition" not in mpris_calls(), "nothing is sent while you are still dragging")
    sb._update(None, x_at(0.5) - x_at(0.75), 0)
    sb._end(None, x_at(0.5) - x_at(0.75), 0)
    pump(300)
    sets = [json.loads(l)["args"] for l in mpris_log.read_text().splitlines() if json.loads(l)["method"] == "SetPosition"]
    check(len(sets) == 1 and abs(sets[0][1] / 1e6 - 100) < 1.5, f"letting go seeks once, to the right place ({sets})")
    web.requests.clear()
    pump(2000)
    check(web.count("/v1/me/player/seek") == 0, "when the player did the seek, the Web API isn't bothered")
    sb._begin(None, x_at(0.2), 0)                  # a plain click seeks too
    sb._end(None, 0, 0)
    pump(300)
    sets = [json.loads(l)["args"] for l in mpris_log.read_text().splitlines() if json.loads(l)["method"] == "SetPosition"]
    check(len(sets) == 2 and abs(sets[1][1] / 1e6 - 40) < 1.5, "a click on the bar seeks")
    mpris_cmd(cmd="ignore_seek", value=True)       # a Spotify build that drops SetPosition
    pump(200)
    web.requests.clear()
    sb._begin(None, x_at(0.9), 0)
    sb._end(None, 0, 0)
    pump(2600)
    req = web.last("/v1/me/player/seek", "PUT")
    check(req is not None and abs(int(req["query"]["position_ms"]) - 180000) < 1500, f"a seek the player ignores is redone through the Web API ({req and req['query']})")
    mpris_cmd(cmd="ignore_seek", value=False)
    mpris_cmd(cmd="seeked", pos=42)
    pump(300)

    print("full screen, cover as background", flush=True)
    win.show_page("now")
    win.set_default_size(1920, 1080)
    pump(500)
    win.enter_fullscreen()
    pump(1800)
    check(win.modes.get_visible_child_name() == "full", "window switched to the full-screen view")
    check(win.full_view.panel.get_reveal_child(), "lyrics panel shown")
    shot("07-fullscreen-art")
    classes = lyric_classes(win.full_view.pane.view)
    check("d0" in classes, f"one lyric line is active: {classes[:12]}")

    print("controls fade away", flush=True)
    win.full_view.poke()
    check(win.full_view.bar_revealer.get_reveal_child(), "controls visible after movement")
    pump(int(win.full_view.hide_after() * 1000) + 900)
    check(not win.full_view.bar_revealer.get_reveal_child(), "controls hide when you leave the mouse alone")
    shot("08-fullscreen-quiet")
    win.full_view.poke()

    print("full screen, ambient", flush=True)
    eng.set_option("fullscreen", "mode", "ambient")
    pump(1400)
    shot("09-fullscreen-ambient")
    eng.set_option("fullscreen", "mode", "art")

    print("full screen: the frosted glass follows the next song", flush=True)

    def glass_hue(widget) -> str:
        """Which colour dominates the middle of `widget` as the window really draws it: r, g or b."""
        ok, rect = widget.compute_bounds(win)
        cx, cy = int(rect.origin.x + rect.size.width / 2), int(rect.origin.y + rect.size.height / 2)
        w_, h_ = win.get_width(), win.get_height()
        node = None
        for _try in range(8):                      # a window that has been idle can have nothing to hand out for a moment
            snap = Gtk.Snapshot()
            Gtk.WidgetPaintable.new(win).snapshot(snap, w_, h_)
            node = snap.to_node()
            if node is not None:
                break
            win.queue_draw()
            pump(250)
        if node is None:
            print(f"   (nothing to look at: window {w_}x{h_}, fullscreen {win.is_fullscreen()}, mode {win.modes.get_visible_child_name()}, "
                  f"mapped {widget.get_mapped()})", flush=True)
            return "?"
        tex_ = win.get_native().get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w_, h_))
        dl = Gdk.TextureDownloader.new(tex_)
        dl.set_format(Gdk.MemoryFormat.R8G8B8A8)
        data, stride = dl.download_bytes()
        px = data.get_data()[cy * stride + cx * 4: cy * stride + cx * 4 + 3]
        return "rgb"[max(range(3), key=lambda i: px[i])]

    hues = {0: "r", 1: "b", 2: "g"}              # the fake covers: orange, blue, green
    for mode in ("art", "ambient"):
        eng.set_option("fullscreen", "mode", mode)
        pump(700)
        for index in (1, 0, 1, 0):                 # (song 2 has no lyrics, so no panel to look at)
            mpris_cmd(cmd="track", index=index)
            check(wait_for(lambda: eng.track.title == SONG_TITLES[index] and eng.lyrics_status == "ready"), f"{mode}: song {index} is playing")
            pump(1500)                             # the cross-fade is 0.55 s
            panel = win.full_view.panel
            check(panel.get_reveal_child() and panel.get_child_revealed(), f"{mode}: lyrics panel is shown for song {index}")
            got = glass_hue(win.full_view.panel)
            check(got == hues[index], f"{mode}: the frosted panel shows song {index}'s cover (hue {got!r}, want {hues[index]!r})")
            check(glass_hue(win.full_view.art) == hues[index], f"{mode}: the background shows song {index}'s cover")
    eng.set_option("fullscreen", "mode", "art")
    mpris_cmd(cmd="track", index=0)
    pump(1500)

    print("full screen: a local file shows the cover inside its file, not the song before's", flush=True)
    import audio_fixtures as fx
    mpris_cmd(cmd="track", index=0)
    check(wait_for(lambda: eng.track.title == SONG_TITLES[0] and eng.art_texture is not None), "a normal song with its cover plays")
    pump(1500)
    check(glass_hue(win.full_view.art) == "r", "…the background is its (orange) cover")
    web.exact[("Home Recording", "Garage Band", "Demo")] = {
        "id": 9, "trackName": "Home Recording", "artistName": "Garage Band", "albumName": "Demo",
        "duration": 200, "instrumental": False, "plainLyrics": "x", "syncedLyrics": "[00:01.00] one\n[00:05.00] two\n[00:09.00] three"}
    # the fake player repeats the previous song's cover url for the local file: as Spotify's has been seen to do
    mpris_cmd(cmd="set_song", id="loc01", title="Home Recording", artists=["Garage Band"], album="Demo", length=200, pos=2.0,
              local=True, url="spotify:local:Garage+Band:Demo:Home+Recording:200")
    check(wait_for(lambda: eng.track.title == "Home Recording" and eng.lyrics_status == "ready"), "the local song plays, with lyrics")
    pump(1500)
    check(eng.track.art_url != "" and eng.track.is_local, "the player did report a cover url for it (the one of the song before)")
    check(eng.art_texture is None and win.full_view.art.texture() is None, "…which is not believed: no cover rather than the old one")
    songs_dir = HOME / "Songs"
    songs_dir.mkdir(exist_ok=True)
    (songs_dir / "whatever.mp3").write_bytes(fx.id3(3, "Home Recording", "Garage Band", "Demo", fx.png(30, 200, 30, size=64)))
    eng.set_option("library", "music_folders", [str(songs_dir)])
    check(wait_for(lambda: eng.art_texture is not None), "after pointing Settings at the folder, the cover is found in the file")
    pump(1800)
    check(eng.art_path is not None and "localcovers" in eng.art_path, f"…it is the picture from the file ({eng.art_path})")
    check(glass_hue(win.full_view.art) == "g", "full screen background shows the file's (green) cover")
    check(win.full_view.panel.get_child_revealed() and glass_hue(win.full_view.panel) == "g", "…and so does the frosted lyrics panel")
    shot("19-local-file-cover-fullscreen")
    mpris_cmd(cmd="track", index=0)
    check(wait_for(lambda: eng.track.title == SONG_TITLES[0]), "back to a streamed song")
    pump(1500)
    check(glass_hue(win.full_view.art) == "r" and glass_hue(win.full_view.panel) == "r", "…the background and the panel follow it again")

    print("keyboard in full screen", flush=True)
    before = mpris_calls().count("PlayPause")
    win._full_key(appmod.Gdk.KEY_space)
    pump(300)
    check(mpris_calls().count("PlayPause") == before + 1, "Space plays/pauses")
    win._full_key(appmod.Gdk.KEY_space)
    pump(300)

    print("a song with plain lyrics", flush=True)
    mpris_cmd(cmd="track", index=1, pos=12)
    check(wait_for(lambda: eng.track.title.startswith("Second Song") and eng.lyrics_status in ("ready", "none")), "next song picked up")
    pump(1500)
    print("   lyrics:", eng.lyrics_status, getattr(eng.lyrics, "kind", None), eng.lyrics_message, flush=True)
    check(eng.lyrics_status == "ready" and eng.lyrics.kind == "plain", "plain (unsynced) lyrics were found")
    check(win.full_view.panel.get_reveal_child(), "lyrics panel shown for plain lyrics")
    shot("10-fullscreen-plain-lyrics")

    print("a song without lyrics", flush=True)
    mpris_cmd(cmd="track", index=2, pos=30)
    check(wait_for(lambda: eng.track.title == "No Words Here"), "third song picked up")
    pump(1500)
    check(not win.full_view.panel.get_reveal_child(), "no lyrics panel for an instrumental")
    shot("11-fullscreen-instrumental")

    print("back to the window", flush=True)
    mpris_cmd(cmd="track", index=0, pos=42)
    pump(1200)
    win.leave_fullscreen()
    pump(900)
    check(win.modes.get_visible_child_name() == "window", "back in the normal layout")
    check(not win.has_css_class("is-fullscreen"), "full-screen styling removed")
    win.show_page("now")
    pump(800)
    shot("12-now-playing-again")

    print("every lyrics state, in the window and in full screen", flush=True)
    for state in ("none", "error", "off", "ad", "loading", "idle"):
        eng._set_lyrics(state)
        pump(350)
        if state in ("none", "error"):
            shot(f"13-window-lyrics-{state}")
    check(True, "windowed lyrics card survived every state")
    win.enter_fullscreen()
    pump(800)
    for state in ("none", "error", "off", "ad", "loading", "idle"):
        eng._set_lyrics(state)
        pump(350)
    check(True, "full-screen view survived every state")
    win.leave_fullscreen()
    pump(400)

    print("ad-libs, lines sung together, no invented word timing", flush=True)
    mpris_cmd(cmd="set_song", id="id0400", title="Echo Chamber", artists=["The Fakers"], album="Test Pressing", length=200, pos=3.0)
    check(wait_for(lambda: eng.lyrics_status == "ready" and eng.lyrics is not None and eng.lyrics.title == "Echo Chamber"
                   if hasattr(eng.lyrics, "title") else eng.lyrics_status == "ready"), "lyrics found for the song with ad-libs")
    mpris_cmd(cmd="status", value="Paused")
    mpris_cmd(cmd="seeked", pos=3.0)
    pump(1500)
    view = win.now.pane.view
    check(len(view.rows) == 6, f"six rows: the lone ad-lib is a row, the other ad-libs are not ({[r.text for r in view.rows]})")
    first = view.rows[0]
    check(first.text == "I keep falling" and first.sub is not None and first.sub.text == "falling down",
          f"the ad-lib sits under its line ({first.text!r} / {first.sub and first.sub.text!r})")
    check(first.sub.dy >= first.main.h and first.h > first.main.h, "…below the main words, inside the same row")
    check(view.rows[1].sub is not None and view.rows[1].sub.text == "hold me now", "an ad-lib line with the same time stamp joins its line")
    check(view.rows[4].minor and view.rows[4].text == "a lonely echo", "an ad-lib with nothing to sit under is a small row of its own")
    check(not view.has_words(), "lines nobody timed have no word animation")
    shot("18-adlib-below-window")
    mpris_cmd(cmd="seeked", pos=11.0)
    pump(1800)
    check(len(view.lit) == 2 and view.active == view.lit[0], f"two lines sung together are both lit ({view.lit}, focus {view.active})")
    classes = lyric_classes(view)
    check([classes[i] for i in view.lit] == ["d0", "d0"], f"…both with the current line's look ({classes})")
    check(all(abs(view.rows[i].s - 1.0) < 0.02 for i in view.lit), "…and both at full size")
    shot("18b-two-lines-together-window")

    # lyrics scroll without any line changing size (the default) ...
    check(not eng.cfg["lyrics"]["grow"] and not view.grow, "lines keep one size by default")
    key_before = view._layout_key
    sizes = []
    for pos in (3.0, 6.0, 14.0, 11.0):
        mpris_cmd(cmd="seeked", pos=pos)
        for _ in range(8):
            pump(60)
            sizes.append(tuple(round(r.s, 4) for r in view.rows))
    check(all(set(row) == {1.0} for row in sizes), "…no line ever changes size while the lyrics move")
    check(view._layout_key == key_before, "…and the text is not laid out again when the line changes")
    # ... and the option brings the growing current line back
    eng.set_option("lyrics", "grow", True)
    pump(900)
    check(view.grow and view._layout_key != key_before, "'Larger current line' lays the text out again")
    smaller = [r.s for i, r in enumerate(view.rows) if i not in view.lit and i != view.active and not r.gap]
    check(smaller and all(s < 0.9 for s in smaller), f"…and the other lines are smaller ({smaller[:3]})")
    eng.set_option("lyrics", "grow", False)
    pump(900)
    check(all(abs(r.s - 1.0) < 1e-6 for r in view.rows), "switching it off puts every line back to one size")
    mpris_cmd(cmd="seeked", pos=11.0)
    pump(1800)
    check(len(view.lit) == 2, f"back where two lines are sung together ({view.lit})")
    win.enter_fullscreen()
    pump(1500)
    fview = win.full_view.pane.view
    check(len(fview.lit) == 2, f"the full-screen view lights both too (lit {fview.lit}, active {fview.active}, window lit {view.lit}, "
                               f"rows {len(fview.rows)}, pos {eng.lyric_position():.1f})")
    shot("18c-two-lines-together-fullscreen")
    win.leave_fullscreen()
    pump(400)

    print("a new song keeps the old lyrics (dimmed) instead of flashing a note", flush=True)
    pane = win.now.pane
    eng._set_lyrics("loading")
    pump(150)
    check(pane.get_visible_child_name() == "lines" and abs(view.get_opacity() - 0.35) < 0.01,
          f"short wait: the last lyrics stay on screen, dimmed ({pane.get_visible_child_name()}, opacity {view.get_opacity():.2f})")
    pump(800)
    check(pane.get_visible_child_name() == "note", "a long wait: now it says it is finding lyrics")
    check(abs(view.get_opacity() - 1.0) < 0.01, "…and the view is back to normal opacity")
    mpris_cmd(cmd="set_song", id="id0401", title="Northern Lights", artists=["The Fakers"], album="Test Pressing", length=200, pos=7.0)
    check(wait_for(lambda: eng.lyrics_status == "ready" and pane.get_visible_child_name() == "lines"), "the next song's lyrics replace it")
    pump(300)

    print("word-synced lyrics from Spicy Lyrics, through Settings", flush=True)
    from glass_player import lrc, spicy
    web.spicy_key = SPICY_KEY
    web.spicy[SPICY_TRACK] = SPICY_BODY
    win.show_page("settings")
    pump(400)
    page = win.settings
    check(not spicy.load_key(), "no Spicy Lyrics key to begin with")
    page.spicy_entry.set_text("not a key")
    page._spicy_save()
    check(not spicy.load_key() and page.spicy_note.has_css_class("bad"), "a mistyped key is refused with a message")
    page.spicy_entry.set_text(SPICY_KEY)
    page._spicy_save()
    check(spicy.load_key() == SPICY_KEY and page.spicy_entry.get_text() == "", "the key is saved and the box emptied")
    check(oct(spicy.key_file().stat().st_mode & 0o777) == "0o600", "…in a file only the user can read")
    check(SPICY_KEY not in (HOME / ".config" / "glass-player" / "config.json").read_text(), "…and it is not in config.json")
    check(SPICY_KEY not in _all_text(page), "…and the key is not shown on screen")
    page._spicy_test()
    check(wait_for(lambda: page.spicy_note.get_text() == "The key works."), "the Test button reports that the key works")
    shot("16-settings-spicy")

    mpris_cmd(cmd="set_song", id=SPICY_TRACK, title="Northern Lights", artists=["The Fakers"], album="Test Pressing", length=200, pos=2.5)
    check(wait_for(lambda: eng.lyrics_status == "ready" and eng.lyrics is not None and eng.lyrics.source == "spicy"),
          "lyrics now come from Spicy Lyrics")
    check(eng.lyrics.word_synced and web.last("/spicy/v1/lyrics/")["auth"] == f"Bearer {SPICY_KEY}", "…with real word timing, fetched with the key")
    mpris_cmd(cmd="status", value="Paused")
    mpris_cmd(cmd="seeked", pos=2.5)
    win.show_page("now")
    win.enter_fullscreen()
    pump(1600)
    view = win.full_view.pane.view
    row_ = view.rows[view.active] if 0 <= view.active < len(view.rows) else None
    check(row_ is not None and row_.words and row_.text.startswith("Hello world"), f"the current line carries its timed words ({row_ and row_.text!r})")
    fr = lrc.word_fractions(row_.words, eng.lyric_position()) if row_ else []
    check(any(0.0 < f < 1.0 for f in fr), f"playback is in the middle of a word: {[round(f, 2) for f in fr]}")
    check(view.words_on and view.has_words(), "the view is in word mode")
    credit = win.full_view.pane.credit
    check(credit.get_visible() and "Spicy Lyrics" in credit.get_text() and "word-synced" in credit.get_text(), f"credit line shown: {credit.get_text()!r}")
    check("synced by alice" in credit.get_text() and 'href="https://example.org/alice"' in credit.get_label(), "…with the uploader linked")
    shot("17-fullscreen-word-sweep")
    eng.set_option("lyrics", "words", False)
    pump(500)
    check(not view.words_on, "the word highlight can be switched off")
    shot("17b-fullscreen-line-only")
    eng.set_option("lyrics", "words", True)
    win.leave_fullscreen()
    pump(300)

    page._spicy_clear()
    check(not spicy.load_key(), "removing the key deletes it")
    check(wait_for(lambda: eng.lyrics_status == "ready" and eng.lyrics is not None and eng.lyrics.source == "lrclib"),
          "lyrics fall back to LRCLIB")
    mpris_cmd(cmd="status", value="Playing")
    pump(300)

    print("search", flush=True)
    glow = [catalog_track(100 + i, name=f"Glow {i}", artist="Nova Bloom" if i % 2 else "Marlowe", album="Afterglow EP")
            for i in range(1, 24)]
    for i, row_ in enumerate(glow, 1):
        row_["album"]["images"] = [{"url": art(i), "width": 640}]
    web.catalog += glow
    win.show_page("liked")
    pump(400)
    win.focus_search()
    pump(100)
    check(isinstance(win.get_focus(), Gtk.Editable) and win.get_focus().is_ancestor(win.search_entry), "Ctrl+K / the search box takes the keyboard")
    win.search_entry.set_text("glow")
    check(wait_for(lambda: win._current == "search" and win.tracks.list_key == "search" and win.tracks.store.get_n_items() >= 10),
          f"typing a few letters shows the results page ({win.tracks.store.get_n_items()} songs)")
    check(win.stack.get_visible_child_name() == "tracks" and all(lb.get_selected_row() is None for lb in win._lists()),
          "…and no sidebar entry is highlighted")
    check(win.tracks.kicker.get_text() == "SEARCH" and "glow" in win.tracks.title.get_text(), f"header says what was searched: {win.tracks.title.get_text()!r}")
    check(not win.tracks.sort_btn.get_visible() and not win.tracks.shuffle_btn.get_visible() and not win.tracks.filter_entry.get_visible(),
          "…without sort / shuffle / filter, which make no sense for results")
    check(web.last("/v1/search")["query"]["limit"] == "10", "Spotify is asked for ten at a time")
    pump(1200)
    shot("19-search-results")
    adj = win.tracks.scroller.get_vadjustment()
    for _ in range(12):
        adj.set_value(adj.get_upper())
        pump(250)
        if win.tracks.store.get_n_items() >= 23:
            break
    check(win.tracks.store.get_n_items() == 23, f"scrolling to the end loads the rest ({win.tracks.store.get_n_items()} of 23)")
    check([it.track.name for it in win.tracks.items][:3] == ["Glow 1", "Glow 2", "Glow 3"], "…in Spotify's order")
    asked = web.count("/v1/search")
    pump(600)
    check(web.count("/v1/search") == asked, "…and once everything is here nothing more is asked")
    web.requests.clear()
    win.tracks._start(2)
    pump(300)
    body = json.loads(web.last("/v1/me/player/play", "PUT")["body"])
    check(body.get("offset") == {"uri": glow[2]["uri"]} and body["uris"][0] == glow[2]["uri"] and len(body["uris"]) == 21,
          f"double-clicking a result plays it, with the results after it ({len(body.get('uris', []))} uris)")
    first_row = next(iter(win.tracks._bound), None)
    check(first_row is not None and first_row.queue_btn.get_sensitive(), "result rows have an enabled + button")

    print("adding to the queue", flush=True)
    web.now_item = catalog_track(1, name="Northern Lights")
    web.queue_next = []
    before = len(web.queue_next)
    first_row.on_queue(win.tracks.items[4].track)
    check(wait_for(lambda: len(web.queue_next) == before + 1 and web.queue_next[-1]["uri"] == glow[4]["uri"]), "the + puts the song at the end of Spotify's queue")
    check(web.last("/v1/me/player/queue", "POST")["query"]["uri"] == glow[4]["uri"], "…by its uri")
    from glass_player.spotify_api import Track as SpTrack
    eng.add_to_queue(SpTrack(uri="spotify:local:a:b:c:200", name="c", is_local=True))
    pump(200)
    check(len(web.queue_next) == 1, "a local file can't be queued: nothing is sent")

    print("the queue page", flush=True)
    web.now_item = catalog_track(1, name="Northern Lights", artist="The Fakers")
    web.queue_next = [catalog_track(200 + i, name=f"Up Next {i}", artist="Solo Act", album="Quiet") for i in range(1, 7)]
    for i, row_ in enumerate(web.queue_next, 1):
        row_["album"]["images"] = [{"url": art(i + 1), "width": 640}]
    win.search_entry.set_text("")
    pump(300)
    check(win._current == "liked", f"emptying the search box goes back to where you were ({win._current})")
    win.show_page("queue")
    check(wait_for(lambda: eng.queue_state == "ready" and len(eng.queue_items) == 6), "opening Queue fetches it from Spotify")
    check(eng.queue_watching, "…and keeps it fresh while the page is open")
    pump(900)
    qp = win.queue
    rows_ = _queue_rows(qp)
    check([r.places for r in rows_] == [0, 1, 2, 3, 4, 5, 6], f"now playing + six upcoming rows ({[r.places for r in rows_]})")
    check("6 songs coming up" in qp.subtitle.get_text(), f"subtitle counts them: {qp.subtitle.get_text()!r}")
    check(win.stack.get_visible_child_name() == "queue" and "queue" in _nav_keys(win), "Queue is a sidebar page")
    shot("20-queue")
    skips = web.count("/v1/me/player/next")
    qp._activated(qp.list, rows_[3])
    check(wait_for(lambda: web.count("/v1/me/player/next") == skips + 3), "clicking the third song skips three times")
    check(wait_for(lambda: eng.queue_current is not None and eng.queue_current.name == "Up Next 3"), "…and the page follows to that song")
    pump(500)
    rows_ = _queue_rows(qp)
    check(rows_[0].track.name == "Up Next 3" and len(rows_) == 4, f"now playing is Up Next 3, three songs remain ({len(rows_)} rows)")
    win.show_page("now")
    pump(200)
    check(not eng.queue_watching, "leaving the page stops watching the queue")
    web.queue_next = []
    web.now_item = None
    win.show_page("queue")
    check(wait_for(lambda: eng.queue_state == "ready" and qp.body.get_visible_child_name() == "message"), "nothing playing: a friendly empty state")
    shot("20b-queue-empty")
    win.show_page("now")
    pump(200)


def _queue_rows(page) -> list:
    rows, c = [], page.list.get_first_child()
    while c is not None:
        if hasattr(c, "places"):
            rows.append(c)
        c = c.get_next_sibling()
    return rows


def _all_text(widget: Gtk.Widget) -> str:
    return " | ".join(l.get_text() for l in find(widget, Gtk.Label))


def _nav_keys(win) -> list[str]:
    keys = []
    for lb in (win.pinned, win.playlists, win.footer):
        c = lb.get_first_child()
        while c is not None:
            if getattr(c, "key", "?"):
                keys.append(c.key)
            c = c.get_next_sibling()
    return keys


def _count_rows(win) -> int:
    n, c = 0, win.playlists.get_first_child()
    while c is not None:
        n += 1
        c = c.get_next_sibling()
    return n


# --------------------------------------------------------------------------------- run
player = appmod.PlayerApp()


def driver() -> bool:
    try:
        walk()
    except Exception:
        traceback.print_exc()
        check(False, "walk-through raised an exception")
    finally:
        player.quit()
    return GLib.SOURCE_REMOVE


def begin() -> bool:
    if player.win is None:
        return GLib.SOURCE_CONTINUE
    GLib.timeout_add(400, driver)
    return GLib.SOURCE_REMOVE


def main() -> int:
    GLib.set_prgname("dev.glass.Player")
    GLib.timeout_add(100, begin)
    GLib.timeout_add_seconds(240, lambda: (print("TIMEOUT", flush=True), player.quit(), GLib.SOURCE_REMOVE)[-1])
    code = player.run([sys.argv[0]])
    try:
        mpris_cmd(cmd="quit")
        mpris.wait(5)
    except Exception:
        mpris.kill()
    web.stop()
    check(not WARNINGS, f"no GTK warnings ({len(WARNINGS)}: {WARNINGS[:3]})")
    failed = [w for ok, w in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)} of {len(CHECKS)} checks passed; screenshots in {OUT}")
    for w in failed:
        print("  FAILED:", w)
    return 1 if failed or code else 0


if __name__ == "__main__":
    sys.exit(main())
