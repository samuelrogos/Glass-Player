"""install.sh and uninstall.sh, run for real in a throwaway home folder."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "hypr" / "hyprland.lua"


def _gtk_python():
    """A python that can load GTK 4.10+ (what the installer insists on)."""
    probe = "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk; assert Gtk.get_minor_version() >= 10"
    for cand in ("/usr/bin/python3", "/usr/bin/python3.12", "/usr/bin/python3.13", shutil.which("python3") or ""):
        if cand and os.access(cand, os.X_OK) and subprocess.run([cand, "-c", probe], capture_output=True).returncode == 0:
            return cand
    return None


PY = _gtk_python()
pytestmark = pytest.mark.skipif(PY is None or shutil.which("bash") is None, reason="needs bash and a python with GTK 4")


class Box:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.hypr = self.home / ".config" / "hypr"
        self.hypr.mkdir(parents=True)
        shutil.copy(FIXTURE, self.hypr / "hyprland.lua")
        self.before = self.snapshot(self.hypr)
        self.env = {
            "PATH": "/usr/bin:/bin", "HOME": str(self.home), "NO_COLOR": "1", "GLASS_ALLOW_ROOT": "1",
            "GLASS_PLAYER_PYTHON": PY, "LANG": "C.UTF-8",
        }

    @staticmethod
    def snapshot(root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}

    def run(self, script, *args, cwd=None):
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=self.env,
                              stdin=subprocess.DEVNULL, cwd=str(cwd or ROOT), timeout=120)

    def install(self, *args):
        return self.run(ROOT / "install.sh", "-y", *args)

    @property
    def app(self):
        return self.home / ".local" / "share" / "glass-player"

    @property
    def launcher(self):
        return self.home / ".local" / "bin" / "glass-player"

    def files(self, under=None):
        base = Path(under or self.home)
        return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_install_puts_everything_in_the_home_folder_and_the_launcher_runs(box):
    r = box.install()
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.launcher.is_file() and os.access(box.launcher, os.X_OK)
    assert (box.app / "glass_player" / "__main__.py").is_file()
    assert (box.app / "uninstall.sh").is_file()
    assert (box.app / "glass_player" / "data" / "icons" / "hicolor" / "symbolic" / "apps" / "gp-play-symbolic.svg").is_file()
    assert (box.home / ".local/share/icons/hicolor/scalable/apps/dev.glass.Player.svg").is_file()
    # nothing outside ~/.local and ~/.config/hypr was touched
    assert {f.split("/")[0] for f in box.files()} <= {".local", ".config"}

    out = subprocess.run([str(box.launcher), "--version"], capture_output=True, text=True, env=box.env, cwd="/", timeout=60)
    assert out.returncode == 0 and out.stdout.startswith("Glass Player ")


def test_menu_entry_points_at_the_installed_launcher_for_both_entries(box):
    box.install()
    text = (box.home / ".local/share/applications/dev.glass.Player.desktop").read_text()
    assert f"Exec={box.launcher}\n" in text
    assert f"Exec={box.launcher} --fullscreen\n" in text
    assert "@BIN@" not in text
    assert "StartupWMClass=dev.glass.Player" in text      # matches the window class the Lua rules use
    if shutil.which("desktop-file-validate"):
        v = subprocess.run(["desktop-file-validate", str(box.home / ".local/share/applications/dev.glass.Player.desktop")],
                           capture_output=True, text=True)
        assert v.returncode == 0, v.stdout + v.stderr


def test_hyprland_gets_the_rules_and_a_backup_of_the_original(box):
    r = box.install()
    assert (box.hypr / "glass_player.lua").is_file()
    assert 'require("glass_player") -- glass-player' in (box.hypr / "hyprland.lua").read_text()
    assert str(box.launcher) in (box.hypr / "glass_player.lua").read_text()
    backups = list((box.home / ".local/state/glass-player/backups").glob("*/hyprland.lua"))
    assert len(backups) == 1 and backups[0].read_bytes() == box.before["hyprland.lua"]
    assert "hyprctl reload" in r.stdout


def test_reinstall_changes_nothing_in_the_hypr_folder_and_makes_no_new_backup(box):
    box.install()
    snap = box.snapshot(box.hypr)
    r = box.install()
    assert r.returncode == 0 and "nothing to do" in r.stdout
    assert box.snapshot(box.hypr) == snap
    assert len(list((box.home / ".local/state/glass-player/backups").iterdir())) == 1


def test_reinstall_replaces_the_app_files(box):
    box.install()
    stale = box.app / "glass_player" / "removed_in_a_newer_version.py"
    stale.write_text("x = 1\n")
    box.install()
    assert not stale.exists()


def test_uninstall_restores_the_hypr_folder_byte_for_byte(box):
    box.install()
    r = box.run(box.app / "uninstall.sh", cwd=box.home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.snapshot(box.hypr) == box.before
    assert not box.launcher.exists() and not box.app.exists()
    assert not (box.home / ".local/share/applications/dev.glass.Player.desktop").exists()
    assert not (box.home / ".local/share/icons/hicolor/scalable/apps/dev.glass.Player.svg").exists()
    assert (box.home / ".local/state/glass-player/backups").is_dir()      # kept without --purge


def test_uninstall_from_the_unpacked_folder_works_too(box):
    box.install()
    r = box.run(ROOT / "uninstall.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.snapshot(box.hypr) == box.before and not box.launcher.exists()


def test_purge_deletes_settings_login_cache_and_backups(box):
    box.install()
    cfg = box.home / ".config/glass-player"
    cache = box.home / ".cache/glass-player"
    cfg.mkdir(parents=True)
    cache.mkdir(parents=True)
    (cfg / "spotify.json").write_text("{}")
    (cache / "x").write_text("x")
    keep = box.run(box.app / "uninstall.sh", cwd=box.home)
    assert keep.returncode == 0 and (cfg / "spotify.json").exists() and (cache / "x").exists()
    assert "spotify.com/account/apps" in keep.stdout

    box.install()
    r = box.run(box.app / "uninstall.sh", "--purge", cwd=box.home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not cfg.exists() and not cache.exists() and not (box.home / ".local/state/glass-player").exists()
    assert box.snapshot(box.hypr) == box.before


def test_dry_runs_write_nothing(box):
    r = box.run(ROOT / "install.sh", "--dry-run")
    assert r.returncode == 0 and "Nothing was written" in r.stdout
    assert box.files() == [".config/hypr/hyprland.lua"]
    box.install()
    snap = box.files()
    r = box.run(box.app / "uninstall.sh", "--dry-run", cwd=box.home)
    assert r.returncode == 0 and "would remove" in r.stdout
    assert box.files() == snap


def test_no_hypr_leaves_the_config_alone(box):
    r = box.install("--no-hypr")
    assert r.returncode == 0 and box.launcher.is_file()
    assert box.snapshot(box.hypr) == box.before
    assert "--setup-hyprland" in r.stdout


def test_a_config_without_hyprland_lua_is_not_an_error(box):
    (box.hypr / "hyprland.lua").unlink()
    r = box.install()
    assert r.returncode == 0 and box.launcher.is_file()
    assert "No hyprland.lua" in r.stderr
    assert box.files(box.hypr) == []


def test_prefix_install_and_uninstall(box, tmp_path):
    prefix = tmp_path / "opt"
    r = box.install("--prefix", str(prefix))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (prefix / "bin" / "glass-player").is_file()
    assert (prefix / "share" / "glass-player" / "glass_player" / "__main__.py").is_file()
    assert str(prefix / "bin" / "glass-player") in (box.hypr / "glass_player.lua").read_text()
    assert not box.launcher.exists()
    r = box.run(prefix / "share" / "glass-player" / "uninstall.sh", cwd=box.home)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (prefix / "bin" / "glass-player").exists() and not (prefix / "share" / "glass-player").exists()
    assert box.snapshot(box.hypr) == box.before


def test_launcher_honours_a_foreign_file_with_its_name_on_uninstall(box):
    box.install()
    box.launcher.write_text("#!/bin/sh\necho mine\n")
    r = box.run(box.app / "uninstall.sh", cwd=box.home)
    assert r.returncode == 0 and box.launcher.read_text() == "#!/bin/sh\necho mine\n"
    assert "isn't ours" in r.stderr


def test_refuses_to_run_as_root_without_the_override(box):
    if os.getuid() != 0:
        pytest.skip("only meaningful as root")
    env = dict(box.env)
    env.pop("GLASS_ALLOW_ROOT")
    r = subprocess.run(["bash", str(ROOT / "install.sh")], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    assert r.returncode != 0 and "without sudo" in r.stderr
    assert box.files() == [".config/hypr/hyprland.lua"]
