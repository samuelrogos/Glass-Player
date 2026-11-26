"""Spotify login: the Authorization Code flow with PKCE, which needs a client ID but no client secret.

The browser is sent to Spotify, comes back to http://127.0.0.1:<port>/callback, and a tiny one-shot web
server in this process catches the code. Tokens are kept in ~/.config/glass-player/spotify.json (mode 600)
and refreshed on their own. Spotify only accepts loopback IP addresses here, not "localhost".
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Optional

from . import USER_AGENT, config, paths

SCOPES = (
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-private",
    "playlist-modify-public",
    "user-library-read",
    "user-library-modify",
    "user-follow-read",
    "user-follow-modify",
    "user-modify-playback-state",
    "user-read-playback-state",
)


def accounts_url() -> str:
    return os.environ.get("GLASS_SPOTIFY_ACCOUNTS_URL", "https://accounts.spotify.com").rstrip("/")


class AuthError(Exception):
    pass


# ---------------------------------------------------------------------------- PKCE

def make_verifier() -> str:
    return secrets.token_urlsafe(64)          # 86 characters from [A-Za-z0-9_-], within PKCE's 43..128


def challenge_for(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def redirect_uri(port: int) -> str:
    return f"http://127.0.0.1:{port}/callback"


def authorize_url(client_id: str, port: int, state: str, challenge: str) -> str:
    query = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client_id,
        "scope": " ".join(SCOPES),
        "redirect_uri": redirect_uri(port),
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    })
    return f"{accounts_url()}/authorize?{query}"


def _post_form(fields: dict) -> tuple[int, Any]:
    body = urllib.parse.urlencode(fields).encode("ascii")
    req = urllib.request.Request(
        f"{accounts_url()}/api/token", data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise AuthError(f"couldn't reach Spotify: {exc}") from exc
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        return status, {}


# ------------------------------------------------------------------------- tokens

class TokenStore:
    """The saved login. Thread-safe; refreshes the access token when it is about to expire."""

    def __init__(self, path=None):
        self.path = path or paths.token_file()
        self._lock = threading.RLock()
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.data = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self.data = {}

    def save(self) -> None:
        with self._lock:
            config.atomic_write(self.path, json.dumps(self.data, indent=2) + "\n", mode=0o600)

    def clear(self) -> None:
        with self._lock:
            self.data = {}
            try:
                self.path.unlink()
            except OSError:
                pass

    @property
    def connected(self) -> bool:
        return bool(self.data.get("refresh_token"))

    @property
    def client_id(self) -> str:
        return str(self.data.get("client_id") or "")

    def set_user(self, user_id: str, name: str) -> None:
        with self._lock:
            self.data["user_id"] = user_id
            self.data["user_name"] = name
            self.save()

    @property
    def user_id(self) -> str:
        return str(self.data.get("user_id") or "")

    @property
    def user_name(self) -> str:
        return str(self.data.get("user_name") or "")

    def _apply(self, reply: dict, client_id: str) -> None:
        self.data["client_id"] = client_id
        self.data["access_token"] = reply["access_token"]
        self.data["expires_at"] = time.time() + float(reply.get("expires_in") or 3600)
        if reply.get("refresh_token"):
            self.data["refresh_token"] = reply["refresh_token"]
        if reply.get("scope"):
            self.data["scope"] = reply["scope"]
        self.save()

    def exchange(self, code: str, verifier: str, client_id: str, port: int) -> None:
        status, reply = _post_form({
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(port),
            "client_id": client_id, "code_verifier": verifier})
        if status != 200 or "access_token" not in reply:
            raise AuthError(_describe(reply) or f"Spotify refused the login (HTTP {status})")
        with self._lock:
            self._apply(reply, client_id)

    def expire(self) -> None:
        """Mark the access token as used up (the API said 401)."""
        with self._lock:
            self.data["expires_at"] = 0

    def access_token(self) -> str:
        with self._lock:
            if not self.connected:
                raise AuthError("not connected to Spotify")
            if time.time() > float(self.data.get("expires_at") or 0) - 60 or not self.data.get("access_token"):
                self._refresh()
            return str(self.data["access_token"])

    def _refresh(self) -> None:
        status, reply = _post_form({
            "grant_type": "refresh_token", "refresh_token": self.data["refresh_token"], "client_id": self.client_id})
        if status == 200 and "access_token" in reply:
            self._apply(reply, self.client_id)
            return
        if reply.get("error") == "invalid_grant" or status in (400, 401):
            self.clear()                      # the login was revoked or expired: start over
            raise AuthError("the Spotify login expired, connect again")
        raise AuthError(_describe(reply) or f"couldn't refresh the Spotify login (HTTP {status})")


def _describe(reply: Any) -> str:
    if isinstance(reply, dict):
        return str(reply.get("error_description") or reply.get("error") or "")
    return ""


# ---------------------------------------------------------------------- login flow

_DONE_PAGE = """<!doctype html><meta charset="utf-8"><title>Glass Player</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#1e1e2e;color:#cdd6f4;font:16px system-ui,sans-serif">
<div style="padding:36px 44px;border-radius:24px;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);text-align:center">
<div style="font-size:22px;font-weight:700;margin-bottom:8px">%s</div><div style="color:#a6adc8">%s</div></div></body>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):                         # noqa: N802 (http.server API)
        url = urllib.parse.urlparse(self.path)
        if url.path != "/callback":
            self.send_error(404)
            return
        q = urllib.parse.parse_qs(url.query)
        self.server.result = {k: v[0] for k, v in q.items() if v}   # type: ignore[attr-defined]
        if "code" in q:
            page = _DONE_PAGE % ("Connected", "You can close this tab and go back to Glass Player.")
        else:
            page = _DONE_PAGE % ("Not connected", html.escape(q.get("error_description", q.get("error", ["Spotify said no."]))[0]))
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):             # keep the terminal quiet
        pass


class LoginFlow:
    """One login attempt. bind() -> open url() in a browser -> wait() for the code -> finish()."""

    def __init__(self, client_id: str, port: int, store: TokenStore):
        self.client_id = client_id
        self.port = port
        self.store = store
        self.verifier = make_verifier()
        self.state = secrets.token_urlsafe(16)
        self._cancel = threading.Event()
        self._server: Optional[HTTPServer] = None

    def url(self) -> str:
        return authorize_url(self.client_id, self.port, self.state, challenge_for(self.verifier))

    def bind(self) -> None:
        try:
            self._server = HTTPServer(("127.0.0.1", self.port), _Handler)
        except OSError as exc:
            raise AuthError(f"port {self.port} on 127.0.0.1 is in use ({exc.strerror or exc}); "
                            f"pick another one in Settings and add it to the redirect URI in your Spotify app") from exc
        self._server.timeout = 0.4
        self._server.result = None            # type: ignore[attr-defined]

    def cancel(self) -> None:
        self._cancel.set()

    def wait(self, timeout: float = 300.0) -> str:
        """Block until the browser comes back. Returns the authorization code."""
        server = self._server
        if server is None:
            raise AuthError("login not started")
        deadline = time.monotonic() + timeout
        try:
            while server.result is None:      # type: ignore[attr-defined]
                if self._cancel.is_set():
                    raise AuthError("cancelled")
                if time.monotonic() > deadline:
                    raise AuthError("timed out waiting for the browser")
                server.handle_request()
        finally:
            server.server_close()
            self._server = None
        result = server.result                # type: ignore[attr-defined]
        if result.get("state") != self.state:
            raise AuthError("the answer didn't match this login attempt")
        if "code" not in result:
            raise AuthError(result.get("error_description") or result.get("error") or "Spotify said no")
        return result["code"]

    def finish(self, code: str) -> None:
        self.store.exchange(code, self.verifier, self.client_id, self.port)
