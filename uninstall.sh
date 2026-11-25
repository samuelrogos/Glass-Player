#!/usr/bin/env bash
# Glass Player uninstaller: undoes install.sh and puts your Hyprland files back as they were.
set -euo pipefail

SRC=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

PREFIX=
KEEP_HYPR=0
PURGE=0
DRY_RUN=0

usage() {
    cat <<'EOF'
Remove Glass Player.

Usage: ./uninstall.sh [options]

  --prefix DIR   the folder you gave install.sh (default: ~/.local)
  --keep-hypr    leave your Hyprland config alone
  --purge        also delete your settings, your Spotify login, caches and config backups
  --dry-run      show what would be removed, change nothing
  -h, --help     show this text

Your Hyprland files go back exactly as they were before the install (every edit was marked).
If the player is open, close it; the files it is running from are gone after this.
EOF
}

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    B=$'\e[1m'; DIM=$'\e[2m'; YEL=$'\e[33m'; RED=$'\e[31m'; OFF=$'\e[0m'
else
    B=; DIM=; YEL=; RED=; OFF=
fi
say()  { printf '%s\n' "$*"; }
step() { printf '\n%s%s%s\n' "$B" "$*" "$OFF"; }
warn() { printf '%s!%s %s\n' "$YEL" "$OFF" "$*" >&2; }
die()  { printf '%s✗%s %s\n' "$RED" "$OFF" "$*" >&2; exit 1; }
# shellcheck disable=SC2088  # the ~ is for display, not for expansion
show() { case $1 in "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;; *) printf '%s' "$1" ;; esac; }
indent() { sed 's/^/  /'; }

while [ $# -gt 0 ]; do
    case $1 in
        --prefix)    [ $# -ge 2 ] || die "--prefix needs a folder"; PREFIX=$2; shift 2 ;;
        --prefix=*)  PREFIX=${1#*=}; shift ;;
        --keep-hypr) KEEP_HYPR=1; shift ;;
        --purge)     PURGE=1; shift ;;
        --dry-run)   DRY_RUN=1; shift ;;
        -h|--help)   usage; exit 0 ;;
        *)           usage >&2; die "unknown option: $1" ;;
    esac
done

if [ "$(id -u)" -eq 0 ] && [ -z "${GLASS_ALLOW_ROOT:-}" ]; then
    die "Run this as the user you installed it for, without sudo."
fi

# --- where it was installed ------------------------------------------------------------------------

if [ -n "$PREFIX" ]; then
    case $PREFIX in /*) ;; *) PREFIX=$PWD/$PREFIX ;; esac
    BIN_DIR=$PREFIX/bin
    DATA_HOME=$PREFIX/share
elif [ ! -d "$SRC/bin" ] && [ -f "$SRC/glass_player/__main__.py" ] && [ "$(basename -- "$SRC")" = glass-player ]; then
    # This is the copy install.sh left in the app folder, so it knows where it lives.
    DATA_HOME=$(dirname -- "$SRC")
    BIN_DIR=$(dirname -- "$DATA_HOME")/bin
    [ -f "$BIN_DIR/glass-player" ] || BIN_DIR=$HOME/.local/bin
else
    BIN_DIR=$HOME/.local/bin
    DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
fi
APP_HOME=$DATA_HOME/glass-player
LAUNCHER=$BIN_DIR/glass-player
DESKTOP_FILE=$DATA_HOME/applications/dev.glass.Player.desktop
ICON_FILE=$DATA_HOME/icons/hicolor/scalable/apps/dev.glass.Player.svg
[ "$(basename -- "$APP_HOME")" = glass-player ] || die "Refusing to touch $APP_HOME"

PY=/usr/bin/python3
[ -x "$PY" ] || PY=$(command -v python3 || true)

# The package that ships next to this script (the unpacked download, or the installed copy).
gs() { PYTHONDONTWRITEBYTECODE=1 PYTHONSAFEPATH=1 PYTHONPATH="$SRC${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m glass_player "$@"; }

remove() {   # a file or a folder
    [ -e "$1" ] || [ -L "$1" ] || return 0
    if [ "$DRY_RUN" -eq 1 ]; then
        say "  would remove $(show "$1")"
    else
        rm -rf -- "$1"
        say "  removed $(show "$1")"
    fi
}

# --- 1. Hyprland files ------------------------------------------------------------------------------

HAVE_PKG=0
if [ -n "$PY" ] && [ -f "$SRC/glass_player/__main__.py" ]; then HAVE_PKG=1; fi
if [ "$KEEP_HYPR" -eq 0 ] && [ "$HAVE_PKG" -eq 0 ]; then
    die "I need python3 and the app files to put your Hyprland files back. Run uninstall.sh from the unpacked folder (or the copy in $(show "$APP_HOME")), or use --keep-hypr."
fi

if [ "$KEEP_HYPR" -eq 1 ]; then
    step "Hyprland config"
    say "  Left alone (--keep-hypr)."
else
    HYPR_DIR=${GLASS_HYPR_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/hypr}
    step "Hyprland config ($(show "$HYPR_DIR"))"
    args=(--remove-hyprland)
    [ "$DRY_RUN" -eq 0 ] || args+=(--dry-run)
    gs "${args[@]}" 2>&1 | indent || die "Couldn't put your Hyprland files back (see above). Nothing else was removed; fix that and run again."
fi

# --- 2. the app itself --------------------------------------------------------------------------------

step "Removing the app"
if [ -f "$LAUNCHER" ] && grep -q 'glass_player/__main__.py' "$LAUNCHER" 2>/dev/null; then
    remove "$LAUNCHER"
elif [ -e "$LAUNCHER" ]; then
    warn "$(show "$LAUNCHER") isn't ours, so I left it alone."
fi
remove "$DESKTOP_FILE"
remove "$ICON_FILE"
remove "$APP_HOME/.glass_player.new"
remove "$APP_HOME/glass_player"
# This script may be running from the folder it is deleting from; bash already has it open, so that's fine.
remove "$APP_HOME/uninstall.sh"
if [ "$DRY_RUN" -eq 0 ]; then
    rmdir "$APP_HOME" 2>/dev/null || true
    icon_root=$DATA_HOME/icons/hicolor
    if [ -f "$icon_root/icon-theme.cache" ] && command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f "$icon_root" || true
    fi
fi

# --- 3. your own data (only with --purge) ------------------------------------------------------------

CONFIG=${XDG_CONFIG_HOME:-$HOME/.config}/glass-player
CACHE=${XDG_CACHE_HOME:-$HOME/.cache}/glass-player
STATE=${XDG_STATE_HOME:-$HOME/.local/state}/glass-player
if [ "$PURGE" -eq 1 ]; then
    step "Deleting your saved data (--purge)"
    remove "$CONFIG"
    remove "$CACHE"
    remove "$STATE"
fi

if [ "$DRY_RUN" -eq 1 ]; then
    printf '\n%sDry run finished. Nothing was changed.%s\n' "$B" "$OFF"
    exit 0
fi

printf '\n%sRemoved.%s\n' "$B" "$OFF"
if [ "$PURGE" -eq 0 ]; then
    say "  ${DIM}Kept: your settings and Spotify login ($(show "$CONFIG")), cached covers and lyrics ($(show "$CACHE")),${OFF}"
    say "  ${DIM}and the Hyprland backups ($(show "$STATE")). Add --purge to delete those too.${OFF}"
fi
say "  ${DIM}To also revoke Glass Player's access to your Spotify account: spotify.com/account/apps${OFF}"
if [ "$KEEP_HYPR" -eq 0 ]; then
    say "  ${DIM}Reload Hyprland to drop the window rules:   hyprctl reload${OFF}"
fi
