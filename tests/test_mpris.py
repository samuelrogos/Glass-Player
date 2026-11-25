"""MPRIS client against a fake player on a private session bus. Run under dbus-run-session (see README)."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

gi = pytest.importorskip("gi")
from gi.repository import GLib  # noqa: E402

from glass_player.mpris import Mpris, TrackInfo, choose_player, parse_metadata  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fake_mpris.py"
needs_bus = pytest.mark.skipif(not os.environ.get("DBUS_SESSION_BUS_ADDRESS"), reason="needs dbus-run-session")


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


class Harness:
    def __init__(self, tmp_path):
        self.log = tmp_path / "calls.jsonl"
        self.proc = subprocess.Popen([sys.executable, str(FAKE), "--log", str(self.log), "--art-base", "http://x/art"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout.readline().strip() == "ready"

    def send(self, **cmd):
        self.proc.stdin.write(json.dumps(cmd) + "\n")
        self.proc.stdin.flush()

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text().splitlines()]

    def close(self):
        try:
            self.send(cmd="quit")
            self.proc.wait(5)
        except Exception:
            self.proc.kill()


@pytest.fixture
def fake(tmp_path):
    h = Harness(tmp_path)
    yield h
    h.close()


@pytest.fixture
def player(fake):
    m = Mpris()
    m.start()
    assert pump(lambda: m.state.available and m.state.track.title)
    yield m
    m.stop()


def test_choose_player():
    names = ["org.freedesktop.DBus", "org.mpris.MediaPlayer2.firefox.instance1", "org.mpris.MediaPlayer2.spotify"]
    assert choose_player(names, "spotify", False) == "org.mpris.MediaPlayer2.spotify"
    assert choose_player(names[:2], "spotify", False) is None
    assert choose_player(names[:2], "spotify", True) == "org.mpris.MediaPlayer2.firefox.instance1"
    assert choose_player(["org.mpris.MediaPlayer2.spotify.instance9"], "spotify", False).endswith("instance9")
    assert choose_player([], "spotify", True) is None


def test_parse_metadata_is_forgiving():
    t = parse_metadata({"xesam:title": "T", "xesam:artist": "Solo", "mpris:length": "2500000", "mpris:trackid": "/a/b"})
    assert (t.title, t.artists, t.length, t.trackid) == ("T", ("Solo",), 2.5, "/a/b")
    assert parse_metadata(None) == TrackInfo() and parse_metadata({}).empty
    assert parse_metadata({"xesam:artist": ["A", "B"]}).artist == "A, B"
    assert parse_metadata({"mpris:length": "oops"}).length == 0.0


@needs_bus
def test_reads_state(player):
    s = player.state
    assert s.bus_name == "org.mpris.MediaPlayer2.spotify" and s.playing
    assert (s.track.title, s.track.artists, s.track.album) == ("Northern Lights", ("The Fakers",), "Test Pressing")
    assert s.track.length == 200.0 and s.track.trackid == "/com/spotify/track/aaa111"
    assert s.track.art_url == "http://x/art/0.png"
    assert s.shuffle is False and s.loop == "None" and abs(s.volume - 0.8) < 1e-6
    assert pump(lambda: 41.5 < player.position() < 60)                 # started at 42 s and keeps running


@needs_bus
def test_play_pause_next_previous(player, fake):
    player.play_pause()
    assert pump(lambda: player.state.status == "Paused")
    pos = player.position()
    time.sleep(0.4)
    assert abs(player.position() - pos) < 0.05                          # a paused player's position doesn't move
    player.play_pause()
    assert pump(lambda: player.state.playing)
    player.next()
    assert pump(lambda: player.state.track.title.startswith("Second Song"))
    assert player.state.track.artists == ("The Fakers", "Guest Voice")
    assert pump(lambda: player.position() < 3)                          # a new song starts near zero
    player.previous()
    assert pump(lambda: player.state.track.title == "Northern Lights")
    assert [c["method"] for c in fake.calls()] == ["PlayPause", "PlayPause", "Next", "Previous"]


@needs_bus
def test_seek_to_uses_set_position_with_the_track_id(player, fake):
    seen = []
    player.connect("seeked", lambda _p, pos: seen.append(pos))
    player.seek_to(100.0)
    assert abs(player.position() - 100.0) < 0.3                         # immediate
    assert pump(lambda: seen)
    assert abs(seen[0] - 100.0) < 0.5
    call = [c for c in fake.calls() if c["method"] == "SetPosition"][0]
    assert call["args"] == ["/com/spotify/track/aaa111", 100_000_000]
    player.seek_to(10_000)                                              # past the end: clamped inside the song
    assert pump(lambda: len([c for c in fake.calls() if c["method"] == "SetPosition"]) == 2)
    assert [c for c in fake.calls() if c["method"] == "SetPosition"][1]["args"][1] == 199_800_000
    player.seek_by(-20)
    assert pump(lambda: any(c["method"] == "Seek" for c in fake.calls()))
    assert [c for c in fake.calls() if c["method"] == "Seek"][0]["args"] == [-20_000_000]


@needs_bus
def test_external_seek_resyncs_the_position(player, fake):
    fake.send(cmd="seeked", pos=150.0)
    assert pump(lambda: abs(player.position() - 150.0) < 1.0)


@needs_bus
def test_properties_can_be_set(player, fake):
    player.set_shuffle(True)
    assert pump(lambda: any(c["method"] == "Set:Shuffle" for c in fake.calls()))
    player.set_loop("Playlist")
    player.set_volume(0.25)
    assert pump(lambda: {c["method"] for c in fake.calls()} >= {"Set:Shuffle", "Set:LoopStatus", "Set:Volume"})
    assert player.state.shuffle is True and player.state.loop == "Playlist"
    assert player.cycle_loop() == "Track"
    assert [c["args"] for c in fake.calls() if c["method"] == "Set:Volume"] == [[0.25]]


@needs_bus
def test_open_uri(player, fake):
    player.open_uri("spotify:track:abc")
    assert pump(lambda: any(c["method"] == "OpenUri" for c in fake.calls()))
    assert [c for c in fake.calls() if c["method"] == "OpenUri"][0]["args"] == ["spotify:track:abc"]


@needs_bus
def test_player_quits_and_returns(tmp_path):
    h = Harness(tmp_path)
    m = Mpris()
    m.start()
    assert pump(lambda: m.state.available)
    h.close()
    assert pump(lambda: not m.state.available)
    assert m.state.track.empty
    (tmp_path / "again").mkdir()
    h2 = Harness(tmp_path / "again")
    assert pump(lambda: m.state.available and m.state.track.title)      # picked up again without a restart
    h2.close()
    m.stop()


@needs_bus
def test_no_player_means_unavailable(env):
    m = Mpris(preferred="nothing-runs-with-this-name")
    m.start()
    pump(lambda: False, timeout=0.6)
    assert not m.state.available
    m.stop()
