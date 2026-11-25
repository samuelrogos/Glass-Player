import json
import os

from glass_player import artcache, colors, config, paths, volume


# --------------------------------------------------------------------------- colours

def test_dominant_picks_the_vivid_colour_not_the_background():
    pixels = [(10, 10, 12)] * 300 + [(220, 90, 40)] * 80 + [(200, 200, 205)] * 60
    r, g, b = colors.dominant(pixels)
    assert r > 190 and 70 < g < 110 and b < 70


def test_dominant_grey_and_empty():
    assert colors.dominant([(100, 100, 100), (50, 50, 50)]) == (75, 75, 75)
    assert colors.dominant([]) is None


def test_tint_is_dark_and_accent_is_light():
    tint = colors.tint_for((220, 90, 40))
    accent = colors.accent_for((220, 90, 40))
    assert max(tint) <= 80 and max(accent) >= 240
    assert tint[0] > tint[2] and accent[0] > accent[2]                  # both keep the orange hue
    assert colors.tint_for(None) == colors.DEFAULT_TINT
    assert colors.hex_of((255, 0, 16)) == "#ff0010"


# ---------------------------------------------------------------------------- artcache

def test_artcache_file_url_and_download(web, env):
    local = env / "pic.png"
    local.write_bytes(b"x")
    assert artcache.fetch(f"file://{local}") == str(local)
    assert artcache.fetch("file:///nonexistent.png") is None
    assert artcache.fetch("") is None and artcache.fetch("ftp://x/y") is None
    got = artcache.fetch(f"{web.base}/art/1.png")
    assert got and os.path.getsize(got) > 50
    n = web.count("/art/")
    assert artcache.fetch(f"{web.base}/art/1.png") == got and web.count("/art/") == n      # second time: from disk
    assert artcache.fetch("http://127.0.0.1:9/art/0.png") is None                         # unreachable host: None, no exception


def test_artcache_prune_keeps_newest(env):
    d = paths.art_dir()
    d.mkdir(parents=True)
    for i in range(6):
        p = d / f"f{i}"
        p.write_bytes(b"x")
        os.utime(p, (1000 + i, 1000 + i))
    artcache.prune(max_files=2)
    assert sorted(p.name for p in d.iterdir()) == ["f4", "f5"]


# ----------------------------------------------------------------------------- config

def test_config_defaults_roundtrip_and_validation(env):
    cfg = config.load()
    assert cfg["fullscreen"]["mode"] == "art" and cfg["spotify"]["port"] == 8888 and cfg["lyrics"]["enabled"] is True
    cfg["fullscreen"]["mode"] = "ambient"
    cfg["spotify"]["client_id"] = "abc"
    config.save(cfg)
    again = config.load()
    assert again["fullscreen"]["mode"] == "ambient" and again["spotify"]["client_id"] == "abc"
    bad = {"fullscreen": {"mode": "weird", "hide_controls": 7}, "lyrics": {"size": "huge", "offsets": []},
           "spotify": {"port": 80, "client_id": 5}}
    paths.config_file().write_text(json.dumps(bad))
    fixed = config.load()
    assert fixed["fullscreen"] == {"mode": "art", "hide_controls": 3, "lyrics_panel": True}
    assert fixed["lyrics"]["size"] == "medium" and fixed["lyrics"]["offsets"] == {}
    assert fixed["spotify"] == {"client_id": "", "port": 8888}
    paths.config_file().write_text("{not json")
    assert config.load()["fullscreen"]["mode"] == "art"


def test_client_id_cleanup():
    assert config.clean_id("  \"0123abcd0123abcd0123abcd0123abcd\"\n") == "0123abcd0123abcd0123abcd0123abcd"


# ---------------------------------------------------------------------------- volume

PACTL = json.dumps([
    {"index": 5, "properties": {"application.name": "Firefox", "application.process.binary": "firefox"},
     "volume": {"front-left": {"value": 65536, "value_percent": "100%"}}},
    {"index": 12, "properties": {"application.name": "spotify", "application.process.binary": "spotify"},
     "volume": {"front-left": {"value": 41943, "value_percent": "64%"}, "front-right": {"value": 41943, "value_percent": "64%"}}},
])


def test_volume_parse_inputs():
    assert volume.parse_inputs(PACTL, "spotify") == [(12, 64)]
    assert volume.parse_inputs(PACTL, "nothing") == []
    assert volume.parse_inputs("not json", "spotify") == []
    assert volume.parse_inputs("{}", "spotify") == []
