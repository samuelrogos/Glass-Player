#!/usr/bin/env python3
"""A stand-in for Spotify's MPRIS interface, for tests.

    fake_mpris.py --log CALLS.jsonl [--art-base http://127.0.0.1:1234/art] [--name spotify]

Every method call it receives is appended to the log as one JSON line. Commands arrive on stdin as JSON lines:
    {"cmd": "track", "index": 1}        switch to another of the three songs
    {"cmd": "status", "value": "Paused"}
    {"cmd": "seeked", "pos": 12.0}      the player jumped (emits Seeked)
    {"cmd": "quit"}
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time

from gi.repository import Gio, GLib

XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/><method name="Quit"/>
    <property name="Identity" type="s" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/><method name="Previous"/><method name="Pause"/><method name="PlayPause"/>
    <method name="Stop"/><method name="Play"/>
    <method name="Seek"><arg direction="in" name="Offset" type="x"/></method>
    <method name="SetPosition"><arg direction="in" name="TrackId" type="o"/><arg direction="in" name="Position" type="x"/></method>
    <method name="OpenUri"><arg direction="in" name="Uri" type="s"/></method>
    <signal name="Seeked"><arg name="Position" type="x"/></signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""

PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"

SONGS = [
    {"id": "aaa111", "title": "Northern Lights", "artists": ["The Fakers"], "album": "Test Pressing", "length": 200},
    {"id": "bbb222", "title": "Second Song - 2011 Remaster", "artists": ["The Fakers", "Guest Voice"], "album": "Test Pressing", "length": 185},
    {"id": "ccc333", "title": "No Words Here", "artists": ["Solo Act"], "album": "Quiet", "length": 240},
]


class Fake:
    def __init__(self, log: str, art_base: str):
        self.log = log
        self.art_base = art_base
        self.index = 0
        self.status = "Playing"
        self.shuffle = False
        self.loop = "None"
        self.volume = 0.8
        self._pos = 42.0
        self._t0 = time.monotonic()
        self.conn: Gio.DBusConnection | None = None
        self.custom: dict | None = None        # a song set by the test, instead of one of SONGS
        self.ignore_seek = False               # behave like a player that drops Seek / SetPosition

    # -- state
    def position(self) -> float:
        return self._pos + ((time.monotonic() - self._t0) if self.status == "Playing" else 0.0)

    def set_position(self, seconds: float) -> None:
        self._pos = max(0.0, seconds)
        self._t0 = time.monotonic()

    def song(self) -> dict:
        return self.custom or SONGS[self.index % len(SONGS)]

    def metadata(self) -> GLib.Variant:
        s = self.song()
        local = bool(s.get("local"))
        return GLib.Variant("a{sv}", {
            "mpris:trackid": GLib.Variant("o", f"/com/spotify/{'local' if local else 'track'}/{s['id']}"),
            "mpris:length": GLib.Variant("x", int(s["length"] * 1_000_000)),
            "mpris:artUrl": GLib.Variant("s", f"{self.art_base}/{self.index % len(SONGS)}.png"),
            "xesam:title": GLib.Variant("s", s["title"]),
            "xesam:artist": GLib.Variant("as", s["artists"]),
            "xesam:album": GLib.Variant("s", s["album"]),
            "xesam:url": GLib.Variant("s", s["url"] if local else f"https://open.spotify.com/track/{s['id']}"),
        })

    def prop(self, name: str):
        table = {
            "PlaybackStatus": GLib.Variant("s", self.status),
            "LoopStatus": GLib.Variant("s", self.loop),
            "Shuffle": GLib.Variant("b", self.shuffle),
            "Metadata": self.metadata(),
            "Volume": GLib.Variant("d", self.volume),
            "Position": GLib.Variant("x", int(self.position() * 1_000_000)),
            "CanGoNext": GLib.Variant("b", True), "CanGoPrevious": GLib.Variant("b", True),
            "CanPlay": GLib.Variant("b", True), "CanPause": GLib.Variant("b", True),
            "CanSeek": GLib.Variant("b", True), "CanControl": GLib.Variant("b", True),
            "Identity": GLib.Variant("s", "Fake Spotify"),
        }
        return table.get(name)

    def emit_changed(self, *names: str) -> None:
        if not self.conn:
            return
        changed = {n: self.prop(n) for n in names}
        self.conn.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                              GLib.Variant("(sa{sv}as)", (PLAYER, changed, [])))

    def emit_seeked(self) -> None:
        if self.conn:
            self.conn.emit_signal(None, PATH, PLAYER, "Seeked", GLib.Variant("(x)", (int(self.position() * 1_000_000),)))

    # -- D-Bus handlers
    def record(self, method: str, args) -> None:
        with open(self.log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"method": method, "args": args}) + "\n")

    def on_method(self, conn, sender, path, iface, method, params, invocation) -> None:
        args = list(params.unpack()) if params is not None else []
        self.record(method, args)
        if method == "PlayPause":
            self.status = "Paused" if self.status == "Playing" else "Playing"
            self.set_position(self.position() if self.status == "Playing" else self._pos)
            self.emit_changed("PlaybackStatus")
        elif method == "Play":
            self.status = "Playing"
            self.emit_changed("PlaybackStatus")
        elif method == "Pause":
            self.status = "Paused"
            self.emit_changed("PlaybackStatus")
        elif method in ("Next", "Previous"):
            self.index += 1 if method == "Next" else -1
            self.set_position(0)
            self.emit_changed("Metadata")
        elif method == "Seek":
            if not self.ignore_seek:
                self.set_position(self.position() + args[0] / 1_000_000)
                self.emit_seeked()
        elif method == "SetPosition":
            if not self.ignore_seek and args[0].endswith(self.song()["id"]):
                self.set_position(args[1] / 1_000_000)
                self.emit_seeked()
        invocation.return_value(None)

    def on_get(self, conn, sender, path, iface, name):
        return self.prop(name)

    def on_set(self, conn, sender, path, iface, name, value) -> bool:
        self.record("Set:" + name, [value.unpack()])
        if name == "Shuffle":
            self.shuffle = value.unpack()
        elif name == "LoopStatus":
            self.loop = value.unpack()
        elif name == "Volume":
            self.volume = value.unpack()
        else:
            return False
        self.emit_changed(name)
        return True

    def command(self, line: str) -> bool:
        try:
            cmd = json.loads(line)
        except ValueError:
            return False
        kind = cmd.get("cmd")
        if kind == "set_song":
            self.custom = {k: cmd[k] for k in ("id", "title", "artists", "album", "length") if k in cmd}
            self.custom.update(local=bool(cmd.get("local")), url=cmd.get("url", ""))
            self.set_position(float(cmd.get("pos", 0)))
            self.emit_changed("Metadata")
        elif kind == "ignore_seek":
            self.ignore_seek = bool(cmd.get("value", True))
        elif kind == "track":
            self.custom = None
            self.index = int(cmd["index"])
            self.set_position(float(cmd.get("pos", 0)))
            self.emit_changed("Metadata")
        elif kind == "status":
            self.status = cmd["value"]
            self.set_position(self.position() if self.status == "Playing" else self._pos)
            self.emit_changed("PlaybackStatus")
        elif kind == "seeked":
            self.set_position(float(cmd["pos"]))
            self.emit_seeked()
        elif kind == "quit":
            loop.quit()
        return False


loop = GLib.MainLoop()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--art-base", default="")
    ap.add_argument("--name", default="spotify")
    args = ap.parse_args()
    fake = Fake(args.log, args.art_base)
    info = Gio.DBusNodeInfo.new_for_xml(XML)

    def on_bus(conn, name):
        fake.conn = conn
        conn.register_object(PATH, info.interfaces[0], fake.on_method, fake.on_get, fake.on_set)
        conn.register_object(PATH, info.interfaces[1], fake.on_method, fake.on_get, fake.on_set)

    def on_acquired(conn, name):
        print("ready", flush=True)

    Gio.bus_own_name(Gio.BusType.SESSION, "org.mpris.MediaPlayer2." + args.name, Gio.BusNameOwnerFlags.NONE,
                     on_bus, on_acquired, lambda *a: loop.quit())

    def reader():
        for line in sys.stdin:
            GLib.idle_add(fake.command, line)
        GLib.idle_add(loop.quit)

    threading.Thread(target=reader, daemon=True).start()
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
