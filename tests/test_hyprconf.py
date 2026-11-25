"""The Hyprland wiring: the generated Lua is executed against a stubbed `hl` API, the patching is checked
for exact round trips against copies of the real hyprland.lua, and the CLI is run end to end."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa")

from glass_player import hyprconf  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "hypr"
BIN = "/home/samuel/.local/bin/glass-player"
ROOT = Path(__file__).resolve().parent.parent


def read(name):
    return (FIXTURES / name).read_text()


def run_lua(source: str, plugin: bool = False):
    """Execute Lua with a stubbed `hl` API; return (window rules, binds)."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(
        """
        RULES, BINDS = {}, {}
        function setup(plugin_on)
          hl = {
            window_rule = function(t) RULES[#RULES + 1] = t end,
            bind = function(k, a) BINDS[#BINDS + 1] = { k, a } end,
            dsp = { exec_cmd = function(c) return c end },
            plugin = plugin_on and { hyprliquid = true } or {},
          }
        end
        """
    )
    lua.globals().setup(plugin)
    lua.execute(source)
    g = lua.globals()
    rules = [g.RULES[i] for i in range(1, len(g.RULES) + 1)]
    binds = [g.BINDS[i] for i in range(1, len(g.BINDS) + 1)]
    return rules, binds


def lua_match(pattern: str, text: str) -> bool:
    """Hyprland uses RE2; for these simple anchored patterns Python's re agrees. (Lua source `\\\\.` is `\\.`.)"""
    import re
    return re.search(pattern, text) is not None


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def hypr(tmp_path):
    d = tmp_path / "hypr"
    d.mkdir()
    (d / "hyprland.lua").write_text(read("hyprland.lua"))
    return d


# --- the generated Lua -----------------------------------------------------------------------------------


def test_rules_float_and_centre_the_player_window():
    rules, _ = run_lua(hyprconf.rules_text(BIN), plugin=False)
    assert len(rules) == 1
    r = rules[0]
    assert r.name == "glass-player" and r.float is True and r.center is True
    assert (r.size[1], r.size[2]) == (1120, 720)
    assert lua_match(r.match["class"], "dev.glass.Player")
    assert not lua_match(r.match["class"], "dev.glass.Settings")
    assert not lua_match(r.match["class"], "dev.glass.Player2")
    # opening straight into full screen must not stop it from floating once you leave it
    assert r.match["fullscreen"] is None


def test_glass_rule_only_with_hyprliquid_and_never_gated_on_fullscreen():
    off, _ = run_lua(hyprconf.rules_text(BIN), plugin=False)
    on, _ = run_lua(hyprconf.rules_text(BIN), plugin=True)
    assert len(on) == len(off) + 1
    glass = on[-1]
    assert glass.name == "glass-player-glass"
    # a maximized window counts as fullscreen for that match: gating on it switched the glass off on maximize
    assert glass.match["fullscreen"] is None
    assert lua_match(glass.match["class"], "dev.glass.Player")
    assert glass["hyprliquid:effect"] == "liquid_glass"
    assert glass["hyprliquid:rounding_lua"] == 24
    assert glass.no_blur is True and glass.no_shadow is True and glass.border_size == 0


def test_the_glass_recipe_matches_the_users_own_rules():
    """Same tint and highlight as the kitty / thunar rules in look.lua, so the windows look alike."""
    look = (ROOT.parent / "look.lua")
    if not look.is_file():
        pytest.skip("dotfiles look.lua not next to the app")
    src = look.read_text()
    glass = run_lua(hyprconf.rules_text(BIN), plugin=True)[0][-1]
    for key in ("hyprliquid:tint_color", "hyprliquid:highlight_style", "hyprliquid:effect"):
        value = glass[key]
        assert (f'"{value}"' in src) or (f"= {value}" in src), key


def test_keybinds_are_commented_out_and_show_the_launcher():
    text = hyprconf.rules_text(BIN)
    _, binds = run_lua(text, plugin=True)
    assert binds == []
    assert f'-- hl.bind("SUPER + M",         hl.dsp.exec_cmd("{BIN}"))' in text
    assert f'hl.dsp.exec_cmd("{BIN} --toggle-fullscreen")' in text


def test_a_launcher_path_with_quotes_and_spaces_still_makes_valid_lua():
    weird = '/home/a b/"x"/glass-player'
    text = hyprconf.rules_text(weird)
    run_lua(text, plugin=True)          # parses and runs
    assert '\\"x\\"' in text
    with pytest.raises(ValueError):
        hyprconf.rules_text("/bad\npath")


# --- hyprland.lua --------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["hyprland.lua", "hyprland_with_settings.lua"])
def test_require_goes_after_the_last_require_and_round_trips(name):
    before = read(name)
    res = hyprconf.patch_hyprland(before)
    assert res.changed and res.ok
    lines = res.text.splitlines()
    assert lines[-1] == hyprconf.REQUIRE_LINE
    assert lines[:-1] == before.splitlines()
    assert hyprconf.unpatch_hyprland(res.text).text == before        # byte for byte, incl. a missing final newline


def test_patch_is_idempotent_and_does_not_touch_glass_settings_line():
    once = hyprconf.patch_hyprland(read("hyprland_with_settings.lua"))
    again = hyprconf.patch_hyprland(once.text)
    assert not again.changed and again.text == once.text
    assert 'require("glass_settings") -- glass-settings' in once.text
    # removing ours leaves theirs
    assert 'require("glass_settings") -- glass-settings' in hyprconf.unpatch_hyprland(once.text).text


def test_a_hand_written_require_without_our_marker_is_not_removed():
    text = 'require("keybinds")\nrequire("glass_player")\n'
    assert not hyprconf.patch_hyprland(text).changed        # already loaded by the user
    assert not hyprconf.unpatch_hyprland(text).changed


def test_hyprland_lua_without_any_require_gets_the_line_appended():
    res = hyprconf.patch_hyprland("-- empty\n")
    assert res.text == f"-- empty\n{hyprconf.REQUIRE_LINE}\n"
    assert hyprconf.unpatch_hyprland(res.text).text == "-- empty\n"
    assert hyprconf.patch_hyprland("").text == hyprconf.REQUIRE_LINE


# --- setup / remove on a folder ---------------------------------------------------------------------------


def test_setup_then_remove_restores_every_byte(hypr):
    before = snapshot(hypr)
    rep = hyprconf.setup(hypr, BIN)
    assert rep.ok and len(rep.actions) == 2, rep.actions
    assert (hypr / "glass_player.lua").read_text() == hyprconf.rules_text(BIN)
    assert hyprconf.REQUIRE_LINE in (hypr / "hyprland.lua").read_text()
    run_lua((hypr / "glass_player.lua").read_text(), plugin=True)

    rep = hyprconf.remove(hypr)
    assert len(rep.actions) == 2
    assert snapshot(hypr) == before


def test_setup_is_idempotent_and_updates_a_moved_launcher(hypr):
    hyprconf.setup(hypr, BIN)
    snap = snapshot(hypr)
    assert hyprconf.setup(hypr, BIN).actions == []
    assert snapshot(hypr) == snap
    rep = hyprconf.setup(hypr, "/opt/glass player/glass-player")
    assert [a for a in rep.actions if "glass_player.lua" in a]
    assert "/opt/glass player/glass-player" in (hypr / "glass_player.lua").read_text()


def test_dry_run_changes_nothing(hypr):
    before = snapshot(hypr)
    rep = hyprconf.setup(hypr, BIN, dry_run=True)
    assert rep.actions and all(a.startswith("Would") for a in rep.actions)
    assert snapshot(hypr) == before
    hyprconf.setup(hypr, BIN)
    after = snapshot(hypr)
    rep = hyprconf.remove(hypr, dry_run=True)
    assert rep.actions and all(a.startswith("Would") for a in rep.actions)
    assert snapshot(hypr) == after


def test_without_hyprland_lua_nothing_is_written(tmp_path):
    rep = hyprconf.setup(tmp_path, BIN)
    assert not rep.ok and "hyprland.lua" in rep.warnings[0]
    assert list(tmp_path.iterdir()) == []


def test_remove_on_a_clean_folder_is_a_no_op(hypr):
    before = snapshot(hypr)
    rep = hyprconf.remove(hypr)
    assert rep.actions == [] and snapshot(hypr) == before
    assert hyprconf.remove(hypr / "does-not-exist").actions == []


def test_setup_keeps_file_permissions_and_symlinks(hypr, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    real = repo / "hyprland.lua"
    real.write_bytes((hypr / "hyprland.lua").read_bytes())
    real.chmod(0o640)
    original = real.read_bytes()
    (hypr / "hyprland.lua").unlink()
    (hypr / "hyprland.lua").symlink_to(real)

    hyprconf.setup(hypr, BIN)
    assert (hypr / "hyprland.lua").is_symlink()
    assert real.read_bytes() != original and real.stat().st_mode & 0o777 == 0o640
    hyprconf.remove(hypr)
    assert real.read_bytes() == original


def test_backup_holds_the_original_hyprland_lua(hypr, tmp_path):
    before = snapshot(hypr)
    backup = tmp_path / "state" / "t1"
    rep = hyprconf.setup(hypr, BIN, backup_dir=backup)
    assert snapshot(backup) == {"hyprland.lua": before["hyprland.lua"]}
    assert any(a.startswith("Did: back up hyprland.lua") for a in rep.actions)
    # a second run has nothing to change, so it makes no backup
    again = tmp_path / "state" / "t2"
    assert hyprconf.setup(hypr, BIN, backup_dir=again).actions == [] and not again.exists()


def test_dry_run_with_a_backup_folder_writes_nothing(hypr, tmp_path):
    before = snapshot(hypr)
    backup = tmp_path / "b"
    rep = hyprconf.setup(hypr, BIN, dry_run=True, backup_dir=backup)
    assert any("back up hyprland.lua" in a for a in rep.actions)
    assert not backup.exists() and snapshot(hypr) == before


def test_a_backup_that_cannot_be_made_stops_before_the_file_is_edited(hypr, tmp_path):
    before = snapshot(hypr)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(OSError):
        hyprconf.setup(hypr, BIN, backup_dir=blocker / "sub")
    assert (hypr / "hyprland.lua").read_bytes() == before["hyprland.lua"]


# --- the command line --------------------------------------------------------------------------------------


def test_cli_setup_dry_run_setup_and_remove(hypr, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    before = snapshot(hypr)
    def run(*a):
        env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), GLASS_HYPR_DIR=str(hypr),
                   PATH="/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
        env.pop("GLASS_PLAYER_BIN", None)
        return subprocess.run([sys.executable, "-m", "glass_player", *a], capture_output=True, text=True, env=env,
                              cwd=str(ROOT), timeout=60)

    r = run("--setup-hyprland", "--bin", BIN, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "Would: write glass_player.lua" in r.stdout and snapshot(hypr) == before

    r = run("--setup-hyprland", "--bin", BIN, "--backup-dir", str(tmp_path / "bk"))
    assert r.returncode == 0, r.stderr
    assert (hypr / "glass_player.lua").is_file() and (tmp_path / "bk" / "hyprland.lua").is_file()

    r = run("--setup-hyprland", "--bin", BIN)
    assert r.returncode == 0 and "nothing to do" in r.stdout

    r = run("--remove-hyprland")
    assert r.returncode == 0, r.stderr
    assert snapshot(hypr) == before


def test_cli_needs_a_launcher_path_to_set_up(hypr, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), GLASS_HYPR_DIR=str(hypr),
               PATH="/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
    env.pop("GLASS_PLAYER_BIN", None)
    r = subprocess.run([sys.executable, "-m", "glass_player", "--setup-hyprland"], capture_output=True, text=True,
                       env=env, cwd=str(ROOT), timeout=60)
    assert r.returncode == 2 and "--bin" in r.stderr


def test_cli_reports_a_config_without_hyprland_lua(tmp_path):
    empty = tmp_path / "hypr"
    empty.mkdir()
    env = dict(os.environ, HOME=str(tmp_path), GLASS_HYPR_DIR=str(empty), PATH="/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, "-m", "glass_player", "--setup-hyprland", "--bin", BIN],
                       capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=60)
    assert r.returncode == 1 and "Lua-based" in r.stdout
