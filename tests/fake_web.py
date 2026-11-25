"""A local web server that plays LRCLIB, Spotify's accounts + Web API, and a cover-art host, for tests."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import threading
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SYNCED_NORTHERN = (
    "[ar:The Fakers]\n[ti:Northern Lights]\n"
    "[00:05.00]First line of the song\n[00:09.50]Second line comes in here\n[00:14.00]\n"
    "[00:20.25]Third line after the break\n[00:26.00]Fourth line, a little longer than the others so that it wraps\n"
    "[00:34.00]Fifth line\n[00:40.00]Sixth line\n[00:46.00]Seventh line\n[00:52.00]Eighth line\n"
    "[01:00.00]Ninth line\n[01:08.00]Tenth line\n[01:16.00]Eleventh line\n[01:24.00]Twelfth line\n"
)


def png_bytes(top: tuple[int, int, int], bottom: tuple[int, int, int], size: int = 64) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        t = y / (size - 1)
        px = bytes(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        raw += px * size

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


COVERS = [((220, 90, 40), (40, 20, 70)), ((40, 120, 200), (10, 30, 60)), ((60, 160, 90), (10, 40, 30))]


class FakeWeb:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        # LRCLIB
        self.exact: dict[tuple[str, str, str | None], dict] = {}     # (track, artist, album or None) -> record
        self.search_db: list[dict] = []
        self.lrclib_down = False
        # Spicy Lyrics developer API
        self.spicy: dict[str, dict] = {}                             # spotify id -> Body
        self.spicy_key = "sl_sk_testkey12345"
        self.spicy_status: int | None = None                         # force an HTTP status
        self.spicy_redirect = False                                  # answer 302 to /elsewhere/ on the same server
        # Spotify accounts
        self.codes: dict[str, str] = {}                              # code -> challenge
        self.valid_tokens: set[str] = set()
        self.refresh_count = 0
        self.token_ttl = 3600
        self.revoke_refresh = False
        # Spotify API
        self.me = {"id": "samuel", "display_name": "Samuel"}
        self.playlists: list[dict] = []
        self.playlist_items: dict[str, list[dict]] = {}
        self.saved: list[dict] = []
        self.devices = [{"id": "dev-phone", "name": "Pixel", "type": "Smartphone", "is_active": True},
                        {"id": "dev-pc", "name": "bigbox", "type": "Computer", "is_active": False}]
        self.play_error: str | None = None                           # "premium" | "no_device_once" | "forbidden"
        self.volume = 40                                             # Spotify's own volume on the one Computer device
        self.catalog: list[dict] = []                                # track objects /search looks through
        self.now_item: dict | None = None                            # what /me/player/currently-playing shows
        self.queue_next: list[dict] = []                             # track objects, first plays next
        self.rate_limit_once = False
        self.port = 0
        self._server: ThreadingHTTPServer | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "FakeWeb":
        web = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status: int, payload=None, headers: dict | None = None, raw: bytes | None = None, ctype="application/json"):
                body = raw if raw is not None else (b"" if payload is None else json.dumps(payload).encode())
                self.send_response(status)
                if body or status != 204:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _handle(self, method: str):
                url = urllib.parse.urlparse(self.path)
                q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                with web.lock:
                    web.requests.append({"method": method, "path": url.path, "query": q, "body": body, "auth": self.headers.get("Authorization", "")})
                try:
                    self._route(method, url.path, q, body)
                except BrokenPipeError:
                    pass

            do_GET = lambda self: self._handle("GET")       # noqa: E731
            do_PUT = lambda self: self._handle("PUT")       # noqa: E731
            do_POST = lambda self: self._handle("POST")     # noqa: E731

            # ------------------------------------------------------------ routing
            def _route(self, method, path, q, body):
                if path.startswith("/lrclib/"):
                    return self._lrclib(path[len("/lrclib"):], q)
                if path.startswith("/accounts/"):
                    return self._accounts(method, path[len("/accounts"):], q, body)
                if path.startswith("/art/"):
                    n = int(path.split("/")[-1].split(".")[0])
                    top, bottom = COVERS[n % len(COVERS)]
                    return self._send(200, raw=png_bytes(top, bottom), ctype="image/png")
                if path.startswith("/spicy/v1/lyrics/"):
                    return self._spicy(path.rsplit("/", 1)[-1])
                if path.startswith("/v1/"):
                    return self._spotify(method, path[len("/v1"):], q, body)
                self._send(404, {"error": "unknown"})

            def _spicy(self, track_id):
                if web.spicy_redirect:
                    return self._send(302, None, {"Location": f"{web.base}/elsewhere/{track_id}"})
                if web.spicy_status is not None:
                    return self._send(web.spicy_status, {"error": "forced"})
                if self.headers.get("Authorization") != f"Bearer {web.spicy_key}":
                    return self._send(401, {"error": "bad key"})
                if track_id not in web.spicy:
                    return self._send(404, {"error": "not found"})
                return self._send(200, {"Body": web.spicy[track_id]})

            def _lrclib(self, path, q):
                if web.lrclib_down:
                    return self._send(503, {"message": "busy"}, {"Retry-After": "1"})
                if path == "/api/get":
                    rec = web.exact.get((q.get("track_name"), q.get("artist_name"), q.get("album_name")))
                    if rec:
                        return self._send(200, rec)
                    return self._send(404, {"message": "Failed to find specified track", "name": "TrackNotFound", "statusCode": 404})
                if path == "/api/search":
                    hits = []
                    for rec in web.search_db:
                        if "q" in q:
                            hay = f"{rec.get('trackName', '')} {rec.get('artistName', '')}".lower()
                            if all(w in hay for w in q["q"].lower().split()):
                                hits.append(rec)
                        elif q.get("track_name", "").lower() == str(rec.get("trackName", "")).lower():
                            hits.append(rec)
                    return self._send(200, hits)
                self._send(404, {"message": "no such endpoint"})

            def _accounts(self, method, path, q, body):
                if path == "/authorize":
                    code = f"code{len(web.codes) + 1}"
                    web.codes[code] = q["code_challenge"]
                    target = q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"]})
                    return self._send(302, headers={"Location": target})
                if path == "/api/token" and method == "POST":
                    f = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
                    if f.get("grant_type") == "authorization_code":
                        challenge = web.codes.get(f.get("code", ""))
                        digest = base64.urlsafe_b64encode(hashlib.sha256(f.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                        if challenge is None or challenge != digest:
                            return self._send(400, {"error": "invalid_grant", "error_description": "Invalid authorization code"})
                        web.refresh_count = 0
                        return self._token("AT-login", "RT-1")
                    if f.get("grant_type") == "refresh_token":
                        if web.revoke_refresh or not f.get("refresh_token", "").startswith("RT-"):
                            return self._send(400, {"error": "invalid_grant", "error_description": "Refresh token revoked"})
                        web.refresh_count += 1
                        return self._token(f"AT-refresh{web.refresh_count}", None)
                self._send(404, {"error": "unknown"})

            def _token(self, access, refresh):
                web.valid_tokens.add(access)
                reply = {"access_token": access, "token_type": "Bearer", "expires_in": web.token_ttl, "scope": "playlist-read-private"}
                if refresh:
                    reply["refresh_token"] = refresh
                self._send(200, reply)

            def _spotify(self, method, path, q, body):
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                if token not in web.valid_tokens:
                    return self._send(401, {"error": {"status": 401, "message": "The access token expired"}})
                if web.rate_limit_once and path == "/me/playlists":
                    web.rate_limit_once = False
                    return self._send(429, {"error": {"status": 429, "message": "rate"}}, {"Retry-After": "1"})
                if path == "/me" and method == "GET":
                    return self._send(200, web.me)
                if path == "/me/playlists":
                    return self._page(web.playlists, q)
                if path.startswith("/playlists/") and path.endswith("/items"):
                    pid = path.split("/")[2]
                    if pid not in web.playlist_items:
                        return self._send(403, {"error": {"status": 403, "message": "Forbidden"}})
                    return self._page(web.playlist_items[pid], q)
                if path == "/me/tracks":
                    return self._page(web.saved, q)
                if path == "/me/player/devices":
                    devices = [dict(d, volume_percent=web.volume) if d.get("type") == "Computer" else d for d in web.devices]
                    return self._send(200, {"devices": devices})
                if path == "/me/player/volume" and method == "PUT":
                    if web.play_error == "premium":
                        return self._send(403, {"error": {"status": 403, "message": "Premium required", "reason": "PREMIUM_REQUIRED"}})
                    try:
                        value = int(q["volume_percent"])
                    except (KeyError, ValueError):
                        return self._send(400, {"error": {"status": 400, "message": "Invalid volume"}})
                    web.volume = max(0, min(100, value))
                    return self._send(204)
                if path == "/me/player/currently-playing":
                    if web.now_item is None:
                        return self._send(204)
                    return self._send(200, {"is_playing": True, "item": web.now_item})
                if path == "/me/player/queue" and method == "GET":
                    return self._send(200, {"currently_playing": web.now_item, "queue": web.queue_next})
                if path == "/me/player/queue" and method == "POST":
                    uri = q.get("uri", "")
                    row = next((t for t in web.catalog if t.get("uri") == uri), None)
                    if row is None:
                        return self._send(400, {"error": {"status": 400, "message": "Invalid track uri"}})
                    web.queue_next.append(row)
                    return self._send(204)
                if path == "/me/player/next" and method == "POST":
                    if web.queue_next:
                        web.now_item = web.queue_next.pop(0)
                    return self._send(204)
                if path == "/search":
                    if int(q.get("limit", 5)) > 10:
                        return self._send(400, {"error": {"status": 400, "message": "Invalid limit"}})
                    words = q.get("q", "").lower().replace('track:"', " ").replace('artist:"', " ").replace('"', " ").split()
                    hits = [t for t in web.catalog
                            if all(w in (t["name"] + " " + " ".join(a["name"] for a in t["artists"])).lower() for w in words)]
                    limit, offset = int(q.get("limit", 5)), int(q.get("offset", 0))
                    return self._send(200, {"tracks": {"items": hits[offset:offset + limit], "total": len(hits),
                                                       "limit": limit, "offset": offset}})
                if path == "/me/player/play" and method == "PUT":
                    if web.play_error == "premium":
                        return self._send(403, {"error": {"status": 403, "message": "Player command failed: Premium required", "reason": "PREMIUM_REQUIRED"}})
                    if web.play_error == "no_device_once" and "device_id" not in q:
                        web.play_error = None
                        return self._send(404, {"error": {"status": 404, "message": "Player command failed: No active device found", "reason": "NO_ACTIVE_DEVICE"}})
                    return self._send(204)
                if path == "/me/player/shuffle" and method == "PUT":
                    return self._send(204)
                if path == "/me/player/seek" and method == "PUT":
                    return self._send(403 if web.play_error == "premium" else 204,
                                      {"error": {"status": 403, "message": "Premium required", "reason": "PREMIUM_REQUIRED"}}
                                      if web.play_error == "premium" else None)
                self._send(404, {"error": {"status": 404, "message": "no such endpoint"}})

            def _page(self, rows, q):
                limit, offset = int(q.get("limit", 20)), int(q.get("offset", 0))
                self._send(200, {"items": rows[offset:offset + limit], "total": len(rows), "limit": limit, "offset": offset})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def count(self, path_prefix: str) -> int:
        with self.lock:
            return sum(1 for r in self.requests if r["path"].startswith(path_prefix))

    def last(self, path_prefix: str, method: str | None = None) -> dict | None:
        with self.lock:
            for r in reversed(self.requests):
                if r["path"].startswith(path_prefix) and (method is None or r["method"] == method):
                    return r
        return None


def spotify_track(n: int, name: str | None = None, artist: str = "The Fakers", album: str = "Test Pressing",
                  key: str = "item", episode: bool = False, null: bool = False) -> dict:
    """One playlist/saved-track row in the new (`item`) or old (`track`) schema."""
    if null:
        return {"added_at": "2026-01-01T00:00:00Z", key: None}
    inner = {
        "id": f"id{n:04d}", "uri": f"spotify:track:id{n:04d}", "name": name or f"Song {n}",
        "type": "episode" if episode else "track", "duration_ms": 180000 + n * 1000,
        "artists": [{"name": artist}], "album": {"name": album, "images": [{"url": "http://x/640.jpg", "width": 640}, {"url": "http://x/64.jpg", "width": 64}]},
    }
    return {"added_at": "2026-01-01T00:00:00Z", key: inner}


def spotify_playlist(pid: str, name: str, owner: str = "samuel", total: int = 3, collaborative: bool = False, schema: str = "items") -> dict:
    return {
        "id": pid, "name": name, "uri": f"spotify:playlist:{pid}", "collaborative": collaborative,
        "owner": {"id": owner, "display_name": owner.title()}, schema: {"href": "x", "total": total},
        "images": [{"url": f"http://x/{pid}-300.jpg", "width": 300}, {"url": f"http://x/{pid}-60.jpg", "width": 60}],
        "snapshot_id": f"snap-{pid}-1",
    }


def spotify_local(n: int, artist: str = "Some Band", album: str = "Demo", added: str = "2025-03-01T12:00:00Z") -> dict:
    """A local file as a playlist row: `is_local` is on the row, the track has no id and an empty album art list."""
    title = f"Local {n}"
    return {"added_at": added, "is_local": True, "track": {
        "id": None, "uri": f"spotify:local:{artist}:{album}:{title}:{200 + n}", "name": title, "type": "track",
        "duration_ms": (200 + n) * 1000, "artists": [{"name": artist}], "album": {"name": album, "images": []}}}


def catalog_track(n: int, name: str | None = None, artist: str = "The Fakers", album: str = "Test Pressing", cover: bool = True) -> dict:
    """A bare track object as /search and the queue return it."""
    return spotify_track(n, name, artist, album)["item"] | ({} if cover else {"album": {"name": album, "images": []}})
