#!/usr/bin/env bash
# Glass Player installer. Everything goes into your home folder; nothing here needs sudo.
set -euo pipefail

SRC=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

PREFIX=
NO_HYPR=0
DRY_RUN=0
ASSUME_YES=0

usage() {
    cat <<'EOF'
Install Glass Player for your user (no sudo needed).

Usage: ./install.sh [options]

  --prefix DIR   install under DIR instead of ~/.local
                 (launcher in DIR/bin, app files in DIR/share)
  --no-hypr      don't touch your Hyprland config
  -y, --yes      don't ask before editing your Hyprland config
  --dry-run      check everything and show what would change, but write nothing
  -h, --help     show this text
EOF
}

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    B=$'\e[1m'; DIM=$'\e[2m'; GRN=$'\e[32m'; YEL=$'\e[33m'; RED=$'\e[31m'; OFF=$'\e[0m'
else
    B=; DIM=; GRN=; YEL=; RED=; OFF=
fi
say()  { printf '%s\n' "$*"; }
step() { printf '\n%s%s%s\n' "$B" "$*" "$OFF"; }
ok()   { printf '  %s✓%s %s\n' "$GRN" "$OFF" "$*"; }
miss() { printf '  %s–%s %s\n' "$YEL" "$OFF" "$*"; }
warn() { printf '%s!%s %s\n' "$YEL" "$OFF" "$*" >&2; }
die()  { printf '%s✗%s %s\n' "$RED" "$OFF" "$*" >&2; exit 1; }
# shellcheck disable=SC2088  # the ~ is for display, not for expansion
show() { case $1 in "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;; *) printf '%s' "$1" ;; esac; }

while [ $# -gt 0 ]; do
    case $1 in
        --prefix)   [ $# -ge 2 ] || die "--prefix needs a folder"; PREFIX=$2; shift 2 ;;
        --prefix=*) PREFIX=${1#*=}; shift ;;
        --no-hypr)  NO_HYPR=1; shift ;;
        -y|--yes)   ASSUME_YES=1; shift ;;
        --dry-run)  DRY_RUN=1; shift ;;
        -h|--help)  usage; exit 0 ;;
        *)          usage >&2; die "unknown option: $1" ;;
    esac
done

if [ "$(id -u)" -eq 0 ] && [ -z "${GLASS_ALLOW_ROOT:-}" ]; then
    die "Run this as your normal user, without sudo. It installs into your home folder and edits your own Hyprland config."
fi
[ -f "$SRC/glass_player/__main__.py" ] || die "Run install.sh from inside the unpacked glass-player folder."

# --- where things go --------------------------------------------------------------------------------

if [ -n "$PREFIX" ]; then
    case $PREFIX in /*) ;; *) PREFIX=$PWD/$PREFIX ;; esac
    BIN_DIR=$PREFIX/bin
    DATA_HOME=$PREFIX/share
else
    BIN_DIR=$HOME/.local/bin
    DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
fi
APP_HOME=$DATA_HOME/glass-player
LAUNCHER=$BIN_DIR/glass-player
DESKTOP_FILE=$DATA_HOME/applications/dev.glass.Player.desktop
ICON_DIR=$DATA_HOME/icons/hicolor/scalable/apps
HYPR_DIR=${GLASS_HYPR_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/hypr}
BACKUP_DIR=${XDG_STATE_HOME:-$HOME/.local/state}/glass-player/backups/$(date +%Y%m%d-%H%M%S)
VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$SRC/glass_player/__init__.py")

# The system Python is the one pacman gave PyGObject and GTK 4. GLASS_PLAYER_PYTHON=/path/to/python
# picks another one, and the launcher then remembers it.
BAKED_PY=${GLASS_PLAYER_PYTHON:-}
PY=${BAKED_PY:-/usr/bin/python3}
[ -x "$PY" ] || PY=$(command -v python3 || true)
[ -n "$PY" ] || die "python3 isn't installed.   sudo pacman -S python python-gobject gtk4"

# These end up inside a shell script and a .desktop Exec= line, so keep them boring.
case $APP_HOME$LAUNCHER$BAKED_PY in
    *\'*|*\"*|*\\*|*%*|*$'\n'*) die "A path here contains a quote, backslash, % or newline, which isn't supported. Pick another --prefix." ;;
esac

# --- requirements ------------------------------------------------------------------------------------

step "Checking what's installed"

PROBE='
import sys
if sys.version_info < (3, 10):
    print("old-python"); raise SystemExit
try:
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GdkPixbuf
except Exception:
    print("no-gtk"); raise SystemExit
if (Gtk.get_major_version(), Gtk.get_minor_version()) < (4, 10):
    print("old-gtk"); raise SystemExit
svg = "svg" if any(f.get_name() == "svg" for f in GdkPixbuf.Pixbuf.get_formats()) else "nosvg"
print("ok %d.%d GTK %d.%d %s" % (sys.version_info[0], sys.version_info[1], Gtk.get_major_version(), Gtk.get_minor_version(), svg))
'
probe=$("$PY" -c "$PROBE" 2>/dev/null || true)
case $probe in
    ok*)        ver=${probe#ok }; ver=${ver% svg}; ver=${ver% nosvg}
                ok "Python $ver" ;;
    old-python) die "Python 3.10 or newer is needed (found $("$PY" --version 2>&1))." ;;
    old-gtk)    die "GTK 4.10 or newer is needed.   sudo pacman -Syu gtk4" ;;
    *)          die "Python can't load GTK 4 here.   sudo pacman -S python-gobject gtk4" ;;
esac
case $probe in
    *" nosvg") warn "Python's image loader can't read SVG files, so every button icon would be blank.   sudo pacman -S librsvg" ;;
    *)         ok "SVG icons   ${DIM}(librsvg)${OFF}" ;;
esac

MISSING_NOTES=()
note_missing() { MISSING_NOTES+=("$1"); }

# Spotify's desktop client is what actually plays the music; Glass Player controls it over MPRIS.
if command -v spotify-launcher >/dev/null 2>&1 || command -v spotify >/dev/null 2>&1; then
    ok "Spotify app   ${DIM}(the music itself plays there)${OFF}"
elif command -v flatpak >/dev/null 2>&1 && flatpak info com.spotify.Client >/dev/null 2>&1; then
    ok "Spotify app (flatpak)   ${DIM}(the music itself plays there)${OFF}"
else
    miss "Spotify app not found   ${DIM}(spotify-launcher from the AUR / extra, or the flatpak)${OFF}"
    note_missing "Glass Player doesn't play music itself: install and log in to the Spotify desktop app (needs Premium for choosing songs)."
fi
if command -v hyprctl >/dev/null 2>&1; then
    ok "hyprctl   ${DIM}(Hyprland)${OFF}"
else
    miss "hyprctl not found   ${DIM}(the app runs anywhere; only the window rules need Hyprland)${OFF}"
fi
if [ ${#MISSING_NOTES[@]} -gt 0 ]; then
    say ""
    for n in "${MISSING_NOTES[@]}"; do say "  ${DIM}$n${OFF}"; done
fi

# --- copy the files ---------------------------------------------------------------------------------

install_files() {
    [ "$(basename -- "$APP_HOME")" = glass-player ] || die "Refusing to install into $APP_HOME"
    install -d -m 755 "$APP_HOME" "$BIN_DIR" "$(dirname -- "$DESKTOP_FILE")" "$ICON_DIR"

    # A fresh copy each time, so modules deleted in a newer version don't linger.
    local fresh=$APP_HOME/.glass_player.new line tmp
    rm -rf "$fresh"
    cp -R "$SRC/glass_player" "$fresh"
    find "$fresh" -name __pycache__ -type d -prune -exec rm -rf {} +
    find "$fresh" -type d -exec chmod 755 {} +
    find "$fresh" -type f -exec chmod 644 {} +
    rm -rf "$APP_HOME/glass_player"
    mv "$fresh" "$APP_HOME/glass_player"
    install -m 755 "$SRC/uninstall.sh" "$APP_HOME/uninstall.sh"

    # The launcher is a copy of bin/glass-player that knows where the app files are.
    tmp=$(mktemp "$BIN_DIR/.glass-player.XXXXXX")
    while IFS= read -r line || [ -n "$line" ]; do
        case $line in
            'APP_HOME="@APP_HOME@"') printf "APP_HOME='%s'\n" "$APP_HOME" ;;
            'PYTHON="@PYTHON@"') printf "PYTHON='%s'\n" "$BAKED_PY" ;;
            *) printf '%s\n' "$line" ;;
        esac
    done < "$SRC/bin/glass-player" > "$tmp"
    chmod 755 "$tmp"
    mv -f "$tmp" "$LAUNCHER"

    # The menu entry points at the launcher by full path, so it works even if ~/.local/bin isn't in PATH.
    local exec_path=$LAUNCHER
    case $exec_path in *[[:space:]]*) exec_path="\"$exec_path\"" ;; esac
    tmp=$(mktemp "$(dirname -- "$DESKTOP_FILE")/.glass-player.XXXXXX")
    while IFS= read -r line || [ -n "$line" ]; do
        case $line in
            *@BIN@*) printf '%s\n' "${line%%@BIN@*}$exec_path${line#*@BIN@}" ;;   # Exec= and the full-screen action
            *) printf '%s\n' "$line" ;;
        esac
    done < "$SRC/data/dev.glass.Player.desktop" > "$tmp"
    chmod 644 "$tmp"
    mv -f "$tmp" "$DESKTOP_FILE"

    install -m 644 "$SRC/data/dev.glass.Player.svg" "$ICON_DIR/dev.glass.Player.svg"

    # Only needed if a cache already exists for this icon folder; otherwise GTK just scans it.
    local icon_root=$DATA_HOME/icons/hicolor
    if [ -f "$icon_root/icon-theme.cache" ] && command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f "$icon_root" || true
    fi
}

if [ "$DRY_RUN" -eq 1 ]; then
    step "Would install Glass Player $VERSION (dry run: nothing is written)"
else
    step "Installing Glass Player $VERSION"
    install_files
fi
say "  app files   $(show "$APP_HOME")"
say "  launcher    $(show "$LAUNCHER")"
say "  menu entry  $(show "$DESKTOP_FILE")"

# --- Hyprland ------------------------------------------------------------------------------------------

# The app's own command line: the installed copy, or the unpacked one during a dry run.
gs() {
    if [ "$DRY_RUN" -eq 1 ]; then
        PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$SRC${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m glass_player "$@"
    else
        "$LAUNCHER" "$@"
    fi
}
indent() { sed 's/^/  /'; }

HYPR_NOTE=
hyprland_step() {
    step "Hyprland config ($(show "$HYPR_DIR"))"
    if [ "$NO_HYPR" -eq 1 ]; then
        say "  Skipped (--no-hypr). Whenever you want it:   glass-player --setup-hyprland"
        HYPR_NOTE=skipped
        return
    fi
    if [ ! -f "$HYPR_DIR/hyprland.lua" ]; then
        warn "No hyprland.lua there. Glass Player only wires itself into a Lua-based Hyprland config; the app itself works without it."
        HYPR_NOTE=missing
        return
    fi

    # Find out what would change first (this writes nothing).
    local preview rc=0 ask=0
    preview=$(gs --setup-hyprland --bin "$LAUNCHER" --dry-run --backup-dir "$BACKUP_DIR" 2>&1) || rc=$?
    if [ $rc -eq 0 ] && printf '%s' "$preview" | grep -q 'nothing to do'; then
        printf '%s\n' "$preview" | indent
        HYPR_NOTE=ready
        return
    fi
    if [ "$DRY_RUN" -eq 0 ] && [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ]; then ask=1; fi
    if [ "$DRY_RUN" -eq 1 ] || [ $ask -eq 1 ]; then
        printf '%s\n' "$preview" | indent
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        HYPR_NOTE=dry
        return
    fi
    if [ $ask -eq 1 ]; then
        printf '\n  Make these changes? %s[Y/n]%s ' "$B" "$OFF"
        local reply=
        read -r reply || reply=n
        case $reply in
            [nN]*) say "  OK. Your Hyprland config is untouched. Whenever you want it:   glass-player --setup-hyprland"
                   HYPR_NOTE=declined
                   return ;;
        esac
        printf '\n'
    fi

    rc=0
    gs --setup-hyprland --bin "$LAUNCHER" --backup-dir "$BACKUP_DIR" 2>&1 | indent || rc=$?   # pipefail: rc is gs's status
    if [ $rc -eq 0 ]; then
        HYPR_NOTE=applied
    else
        HYPR_NOTE=partial
        warn "Some of that didn't go through (see above). The app is installed and works; retry later with glass-player --setup-hyprland, or undo with uninstall.sh."
    fi
}
hyprland_step

# --- what now -------------------------------------------------------------------------------------------

if [ "$DRY_RUN" -eq 1 ]; then
    printf '\n%sDry run finished. Nothing was written.%s\n' "$B" "$OFF"
    exit 0
fi

printf '\n%sDone.%s\n' "$B" "$OFF"
n=1
if [ "$HYPR_NOTE" = applied ] || [ "$HYPR_NOTE" = ready ]; then
    say "  $n. Reload Hyprland so the window rules apply:   hyprctl reload"
    n=$((n + 1))
fi
say "  $n. Open it from your app launcher (\"Glass Player\") or run:   glass-player"
n=$((n + 1))
say "  $n. Playback controls and lyrics work straight away. To browse and play your playlists, open Settings in the"
say "     app and connect Spotify once (needs your own Client ID, see the README, \"Connect Spotify\")."
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) warn "$(show "$BIN_DIR") isn't in your PATH, so typing glass-player won't work yet. The menu entry and your Hyprland config use the full path, so they're fine." ;;
esac
say ""
say "  ${DIM}Optional keybinds (also commented out in glass_player.lua), in keybinds.lua:${OFF}"
say "  ${DIM}  hl.bind(mainMod .. \" + M\",         hl.dsp.exec_cmd(\"$LAUNCHER\"))${OFF}"
say "  ${DIM}  hl.bind(mainMod .. \" + SHIFT + M\", hl.dsp.exec_cmd(\"$LAUNCHER --toggle-fullscreen\"))${OFF}"
say "  ${DIM}To remove everything later:        $(show "$APP_HOME")/uninstall.sh${OFF}"
