import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fake_web import FakeWeb  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An empty home: config, cache and tokens all land in tmp_path."""
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("GLASS_HYPR_DIR", str(home / ".config" / "hypr"))
    for var in ("GLASS_LRCLIB_URL", "GLASS_SPOTIFY_API_URL", "GLASS_SPOTIFY_ACCOUNTS_URL"):
        monkeypatch.delenv(var, raising=False)
    return home


@pytest.fixture
def web(env, monkeypatch):
    server = FakeWeb().start()
    monkeypatch.setenv("GLASS_LRCLIB_URL", f"{server.base}/lrclib")
    monkeypatch.setenv("GLASS_SPOTIFY_ACCOUNTS_URL", f"{server.base}/accounts")
    monkeypatch.setenv("GLASS_SPOTIFY_API_URL", f"{server.base}/v1")
    yield server
    server.stop()
