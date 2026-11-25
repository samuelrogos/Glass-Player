import os
import socket
import threading
import time
import urllib.request

import pytest

from fake_web import spotify_playlist, spotify_track
from glass_player import spotify_api as sp
from glass_player.spotify_auth import AuthError, LoginFlow, TokenStore, authorize_url, challenge_for, make_verifier


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def logged_in(web) -> TokenStore:
    store = TokenStore()
    web.valid_tokens.add("AT-test")
    store.data = {"client_id": "cid", "access_token": "AT-test", "refresh_token": "RT-1", "expires_at": time.time() + 3600}
    return store


# --------------------------------------------------------------------------------- auth

def test_pkce_matches_rfc7636_example():
    assert challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    v = make_verifier()
    assert 43 <= len(v) <= 128 and all(c.isalnum() or c in "-_" for c in v)


def test_authorize_url():
    url = authorize_url("cid", 8888, "st", "chal")
    assert url.startswith("https://accounts.spotify.com/authorize?")
    for part in ("response_type=code", "client_id=cid", "state=st", "code_challenge_method=S256", "code_challenge=chal",
                 "redirect_uri=http%3A%2F%2F127.0.0.1%3A8888%2Fcallback", "user-library-read", "playlist-read-private"):
        assert part in url
    assert "localhost" not in url


def test_full_login_flow(web, env):
    store = TokenStore()
    port = free_port()
    flow = LoginFlow("cid", port, store)
    flow.bind()
    got = {}
    t = threading.Thread(target=lambda: got.update(code=flow.wait(10)))
    t.start()
    with urllib.request.urlopen(flow.url(), timeout=5) as resp:       # "the browser": follows Spotify's redirect back to us
        page = resp.read().decode()
    t.join(5)
    assert "Connected" in page and got["code"].startswith("code")
    flow.finish(got["code"])
    assert store.connected and store.client_id == "cid"
    assert store.access_token() == "AT-login"
    mode = os.stat(store.path).st_mode & 0o777
    assert mode == 0o600
    assert TokenStore().connected                                      # survives a restart


def test_login_rejects_wrong_state_and_denied(web, env):
    store = TokenStore()

    def attempt(query: str) -> str:
        """Start a login, let 'the browser' hit the callback with `query`, return the error text."""
        flow = LoginFlow("cid", free_port(), store)
        flow.bind()
        errors: list[str] = []

        def waiter():
            try:
                flow.wait(10)
                errors.append("")                 # it must not succeed
            except AuthError as exc:
                errors.append(str(exc))

        t = threading.Thread(target=waiter)
        t.start()
        urllib.request.urlopen(f"http://127.0.0.1:{flow.port}/callback?{query.replace('STATE', flow.state)}", timeout=5).read()
        t.join(5)
        assert len(errors) == 1
        return errors[0]

    assert "didn't match" in attempt("code=x&state=WRONG")
    assert "didn't match" in attempt("code=x")                          # no state at all
    assert attempt("error=access_denied&state=STATE") == "access_denied"
    assert not store.connected


def test_login_port_in_use_is_explained(env):
    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    flow = LoginFlow("cid", busy.getsockname()[1], TokenStore())
    with pytest.raises(AuthError, match="in use"):
        flow.bind()
    busy.close()


def test_cancel_stops_waiting(env):
    flow = LoginFlow("cid", free_port(), TokenStore())
    flow.bind()
    t = threading.Timer(0.3, flow.cancel)
    t.start()
    with pytest.raises(AuthError, match="cancelled"):
        flow.wait(10)


def test_token_refresh_when_expired(web):
    store = logged_in(web)
    assert store.access_token() == "AT-test"
    store.data["expires_at"] = time.time() + 10                        # inside the 60 s safety margin
    assert store.access_token() == "AT-refresh1"
    assert store.data["refresh_token"] == "RT-1"                       # kept when Spotify sends no new one


def test_revoked_refresh_token_logs_out(web):
    store = logged_in(web)
    store.data["expires_at"] = 0
    web.revoke_refresh = True
    with pytest.raises(AuthError, match="connect again"):
        store.access_token()
    assert not store.connected


# ------------------------------------------------------------------------------ parsing

def test_parse_playlist_schemas_and_readable():
    new = sp.parse_playlist(spotify_playlist("a", "Mine", total=7, schema="items"), "samuel")
    old = sp.parse_playlist(spotify_playlist("b", "Old schema", total=9, schema="tracks"), "samuel")
    other = sp.parse_playlist(spotify_playlist("c", "Followed", owner="spotify", total=50), "samuel")
    collab = sp.parse_playlist(spotify_playlist("d", "Shared", owner="friend", collaborative=True), "samuel")
    assert (new.total, old.total) == (7, 9)
    assert new.readable and old.readable and collab.readable and not other.readable
    assert other.owner_name == "Spotify" and other.uri == "spotify:playlist:c"
    assert new.image_url == "http://x/a-300.jpg"                       # smallest picture that is at least 120 px
    assert sp.parse_playlist({"name": "no id"}) is None


def test_parse_track_variants():
    t = sp.parse_track(spotify_track(1, key="item"))
    t2 = sp.parse_track(spotify_track(2, key="track", artist="B"))
    assert (t.uri, t.name, t.artists, t.album, t.duration_ms) == ("spotify:track:id0001", "Song 1", "The Fakers", "Test Pressing", 181000)
    assert t2.artists == "B" and t.image_url == "http://x/64.jpg"      # small cover for list rows (>= 60 px)
    assert sp.parse_track(spotify_track(3, episode=True)) is None
    assert sp.parse_track(spotify_track(4, null=True)) is None
    assert sp.parse_track(spotify_track(5)["item"]).name == "Song 5"   # a bare track object (search results)
    local = {"item": {"uri": "spotify:local:x", "name": "Mine", "type": "track", "is_local": True, "artists": [], "album": {}}}
    lt = sp.parse_track(local)
    assert lt.is_local and lt.playable and lt.ident.startswith("local|mine|")      # shown, and playable by position
    # `is_local` is usually only on the playlist row, not on the track object inside it
    wrapped = {"added_at": "2024-05-01T10:00:00Z", "is_local": True,
               "track": {"uri": "spotify:local:A:B:Title:200", "id": None, "name": "Title", "artists": [{"name": "A"}],
                         "album": {"name": "B"}, "duration_ms": 200000}}
    w = sp.parse_track(wrapped)
    assert w is not None and w.is_local and w.added_at == "2024-05-01T10:00:00Z" and w.duration_ms == 200000


def test_play_body_and_pick_device():
    assert sp.play_body("spotify:playlist:p", offset_uri="spotify:track:t") == {"context_uri": "spotify:playlist:p", "offset": {"uri": "spotify:track:t"}}
    assert sp.play_body(uris=["a", "b"], offset_uri="b") == {"uris": ["a", "b"], "offset": {"uri": "b"}}
    assert sp.play_body(uris=["a"], offset_uri="zzz") == {"uris": ["a"]}
    devices = [{"id": "p", "name": "Pixel", "type": "Smartphone", "is_active": True},
               {"id": "pc", "name": "bigbox", "type": "Computer"}, {"id": "pc2", "name": "laptop", "type": "Computer"}]
    assert sp.pick_device(devices, "bigbox.local")["id"] == "pc"
    assert sp.pick_device(devices, "other")["id"] == "p"               # two computers, none matches: the active device
    assert sp.pick_device(devices[:2], "other")["id"] == "pc"          # exactly one computer
    assert sp.pick_device([{"id": "x", "type": "Computer", "is_restricted": True}], "") is None
    assert sp.pick_device([], "bigbox") is None


# --------------------------------------------------------------------------------- API

def test_me_and_playlists_paging(web):
    web.playlists = ([spotify_playlist(f"p{i}", f"List {i}", schema="items" if i % 2 else "tracks") for i in range(110)]
                     + [spotify_playlist("fol", "Followed", owner="spotify")])
    api = sp.Spotify(logged_in(web))
    assert api.me() == ("samuel", "Samuel")
    pages = list(api.playlists("samuel"))
    assert [len(p) for p in pages] == [50, 50, 11]
    flat = [p for page in pages for p in page]
    assert flat[0].name == "List 0" and not flat[-1].readable and flat[1].readable


def test_playlist_tracks_paging_and_skipping(web):
    rows = [spotify_track(i, key="item") for i in range(120)]
    rows[3] = spotify_track(3, episode=True)
    rows[4] = spotify_track(4, null=True)
    web.playlist_items["mine"] = rows
    api = sp.Spotify(logged_in(web))
    pages = list(api.playlist_tracks("mine"))
    assert [t for _, t in pages] == [120, 120, 120]
    assert sum(len(p) for p, _ in pages) == 118
    assert web.last("/v1/playlists/mine/items")["query"]["limit"] == "50"


def test_not_owned_playlist_is_forbidden(web):
    api = sp.Spotify(logged_in(web))
    with pytest.raises(sp.SpotifyError) as err:
        list(api.playlist_tracks("someone-elses"))
    assert err.value.kind == "forbidden"


def test_saved_tracks_use_track_key(web):
    web.saved = [spotify_track(i, key="track") for i in range(60)]
    api = sp.Spotify(logged_in(web))
    pages = list(api.saved_tracks())
    assert sum(len(p) for p, _ in pages) == 60 and pages[0][1] == 60


def test_401_triggers_one_refresh_and_retry(web):
    store = logged_in(web)
    store.data["access_token"] = "stale"                               # the server doesn't know it
    api = sp.Spotify(store)
    assert api.me()[0] == "samuel"
    assert web.refresh_count == 1


def test_expired_login_is_an_auth_error(web):
    store = logged_in(web)
    store.data["access_token"] = "stale"
    web.revoke_refresh = True
    with pytest.raises(sp.SpotifyError) as err:
        sp.Spotify(store).me()
    assert err.value.kind == "auth"


def test_not_connected_is_an_auth_error(env):
    with pytest.raises(sp.SpotifyError) as err:
        sp.Spotify(TokenStore()).me()
    assert err.value.kind == "auth"


def test_rate_limit_waits_and_retries(web):
    web.playlists = [spotify_playlist("p", "L")]
    web.rate_limit_once = True
    api = sp.Spotify(logged_in(web))
    t0 = time.monotonic()
    assert len(list(api.playlists())[0]) == 1
    assert time.monotonic() - t0 >= 0.9
    assert web.count("/v1/me/playlists") == 2


def test_play_targets_this_computer(web, monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "bigbox")
    api = sp.Spotify(logged_in(web))
    api.play(context_uri="spotify:playlist:p1", offset_uri="spotify:track:t9")
    req = web.last("/v1/me/player/play", "PUT")
    assert req["query"]["device_id"] == "dev-pc"
    assert req["body"] == b'{"context_uri": "spotify:playlist:p1", "offset": {"uri": "spotify:track:t9"}}'
    api.play(uris=["spotify:track:a", "spotify:track:b"], offset_uri="spotify:track:b")
    assert web.count("/v1/me/player/devices") == 1                      # device lookup is cached
    api.set_shuffle(True)
    assert web.last("/v1/me/player/shuffle")["query"] == {"state": "true", "device_id": "dev-pc"}


def test_play_errors_are_classified(web):
    api = sp.Spotify(logged_in(web))
    web.play_error = "premium"
    with pytest.raises(sp.SpotifyError) as err:
        api.play(context_uri="spotify:playlist:p1")
    assert err.value.kind == "premium"
    web.play_error = "no_device_once"
    web.devices = []
    api._device = (0.0, None)
    with pytest.raises(sp.SpotifyError) as err:
        api.play(context_uri="spotify:playlist:p1")
    assert err.value.kind == "no_device"
