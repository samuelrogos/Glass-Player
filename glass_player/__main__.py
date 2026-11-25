"""Command line entry point: the GUI by default, plus the Hyprland wiring helpers."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import APP_NAME, __version__


def _print_report(rep) -> None:
    for line in rep.actions:
        print(" -", line)
    for line in rep.warnings:
        print(" !", line)
    if not rep.actions and not rep.warnings:
        print(" - nothing to do (already up to date)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="glass-player", description=f"{APP_NAME}: Spotify playback, synced lyrics and your playlists, in glass.")
    ap.add_argument("--page", choices=("now", "liked", "queue", "settings"), help="open on this page")
    ap.add_argument("--fullscreen", action="store_true", help="open (or switch the running window) to full screen")
    ap.add_argument("--toggle-fullscreen", action="store_true", help="toggle full screen of the running window (bind this to a key)")
    ap.add_argument("--setup-hyprland", action="store_true", help="wire the window rules into ~/.config/hypr")
    ap.add_argument("--remove-hyprland", action="store_true", help="undo --setup-hyprland")
    ap.add_argument("--dry-run", action="store_true", help="with --setup/--remove-hyprland: show what would change")
    ap.add_argument("--bin", help="path of the installed glass-player launcher (for the generated Lua)")
    ap.add_argument("--backup-dir", help="with --setup-hyprland: copy each file here before it is changed")
    ap.add_argument("--volume", nargs="+", metavar="ACTION", help="Spotify's own volume without opening the window: get | set N | up [N] | down [N] | +N | -N")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = ap.parse_args(argv)
    if args.volume is not None:
        from . import volumecli
        return volumecli.run(list(args.volume))

    if args.setup_hyprland or args.remove_hyprland:
        from . import hyprconf, paths
        try:
            if args.remove_hyprland:
                rep = hyprconf.remove(paths.hypr_dir(), dry_run=args.dry_run)
            else:
                bin_path = paths.launcher_path(args.bin)
                if not bin_path:
                    print("Can't find the glass-player launcher. Pass --bin /path/to/glass-player.", file=sys.stderr)
                    return 2
                backup_dir = Path(args.backup_dir).expanduser() if args.backup_dir else None
                rep = hyprconf.setup(paths.hypr_dir(), bin_path, dry_run=args.dry_run, backup_dir=backup_dir)
        except OSError as e:
            print(f"glass-player: couldn't update the Hyprland config: {e}", file=sys.stderr)
            return 1
        _print_report(rep)
        return 0 if rep.ok else 1

    from .ui.app import run
    return run(page=args.page, fullscreen=args.fullscreen, toggle_fullscreen=args.toggle_fullscreen)


if __name__ == "__main__":
    sys.exit(main())
