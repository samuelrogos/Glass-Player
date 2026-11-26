"""The liquid-glass look: Glass Settings' stylesheet plus the player parts.

Two layers of CSS:

* `css_text()`     is static: the glass panels, buttons, sliders, lyric lines, the full-screen overlay.
* `dynamic_css()`  is regenerated for every cover: the tint of the full-screen glass and the accent colour
                   of the progress bar, the active lyric line and the toggled buttons.

Plain templating instead of CSS variables, because GTK only learned `var()` in 4.16.
"""

from __future__ import annotations

from string import Template

PALETTE = {
    "rosewater": "#f5e0dc", "flamingo": "#f2cdcd", "pink": "#f5c2e7", "mauve": "#cba6f7",
    "red": "#f38ba8", "maroon": "#eba0ac", "peach": "#fab387", "yellow": "#f9e2af",
    "green": "#a6e3a1", "teal": "#94e2d5", "sky": "#89dceb", "sapphire": "#74c7ec",
    "blue": "#89b4fa", "lavender": "#b4befe",
    "text": "#cdd6f4", "subtext1": "#bac2de", "subtext0": "#a6adc8",
    "overlay2": "#9399b2", "overlay1": "#7f849c", "overlay0": "#6c7086",
    "surface2": "#585b70", "surface1": "#45475a", "surface0": "#313244",
    "base": "#1e1e2e", "mantle": "#181825", "crust": "#11111b",
}

# Gradient pairs (top, bottom) for the coloured icon tiles in the sidebar.
TILES = {
    "now": ("#ff7b6b", "#d94862"),
    "liked": ("#8b5cf6", "#ec4899"),
    "queue": ("#38bdf8", "#2563eb"),
    "settings": ("#4a4e5e", "#2b2e3a"),
}


def _rgb(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    return f"{int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)}"


def tokens() -> dict[str, str]:
    t: dict[str, str] = {}
    for name, value in PALETTE.items():
        t[name] = value
        t[f"{name}_rgb"] = _rgb(value)
    for name, (top, bottom) in TILES.items():
        t[f"tile_{name}_top"] = top
        t[f"tile_{name}_bottom"] = bottom
    return t


CSS = Template(
    r"""
/* ------------------------------------------------------------------ window */
window.glass-window {
  background: transparent;
  color: $text;
  font-family: "Inter", "SF Pro Text", "Noto Sans", "Cantarell", sans-serif;
  font-size: 14px;
}
window.glass-window.is-fullscreen { background-color: #000000; }

.shell {
  border-radius: 24px;
  background-color: rgba($mantle_rgb, 0.24);
  background-image: linear-gradient(155deg, rgba(255,255,255,0.10) 0%, rgba(255,255,255,0.025) 34%, rgba(255,255,255,0.0) 62%);
}

/* ------------------------------------------------------------- glass panels */
.glass, .sidebar, .card, .player-bar {
  background-color: rgba(255,255,255,0.045);
  background-image: linear-gradient(160deg, rgba(255,255,255,0.11), rgba(255,255,255,0.025) 46%, rgba(255,255,255,0.0));
  border: 1px solid rgba(255,255,255,0.10);
  border-radius: 22px;
  box-shadow: inset 1px 1px 0 rgba(255,255,255,0.30),
              inset -1px -1px 0 rgba(255,255,255,0.07),
              0 12px 32px rgba(0,0,0,0.20);
}

/* ------------------------------------------------------------------ sidebar */
.sidebar { padding: 12px 10px; }
.sidebar-title { font-size: 15px; font-weight: 700; color: $text; }
.sidebar-sub { font-size: 12px; color: $subtext0; }
.section-label { font-size: 11px; font-weight: 700; color: $overlay1; margin: 14px 10px 4px 10px; }

list.nav { background: transparent; }
list.nav > row {
  margin: 2px 0;
  padding: 6px 10px;
  border-radius: 15px;
  border: 1px solid transparent;
  background-color: transparent;
  color: $subtext1;
  transition: background-color 180ms ease, border-color 180ms ease, box-shadow 180ms ease, color 180ms ease, transform 180ms cubic-bezier(0.22, 1, 0.36, 1);
}
list.nav > row:hover { background-color: rgba(255,255,255,0.07); transform: translateX(2px); }
list.nav > row:active { transform: translateX(1px) scale(0.985); }
list.nav > row:selected {
  color: $text;
  background-color: rgba(255,255,255,0.10);
  background-image: linear-gradient(180deg, rgba(255,255,255,0.20), rgba(255,255,255,0.07));
  border-color: rgba(255,255,255,0.16);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.40), 0 8px 20px rgba(0,0,0,0.22);
}
list.nav > row:focus-visible { outline: 2px solid rgba($blue_rgb, 0.65); outline-offset: -2px; }
.nav-label { font-weight: 600; transition: color 180ms ease; }
list.nav > row.header, .nav-rule { min-height: 1px; background-color: rgba(255,255,255,0.08); margin: 6px 12px; }
.folder-icon { color: $subtext0; transition: color 180ms ease; }
list.nav > row:hover .folder-icon { color: $text; }
button.pin-btn {
  min-width: 24px; min-height: 24px; padding: 0; border-radius: 999px;
  background: none; border: none; box-shadow: none; color: $overlay1;
  transition: opacity 180ms ease, background-color 160ms ease, color 160ms ease, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
button.pin-btn:hover { background-color: rgba(255,255,255,0.14); color: $text; transform: scale(1.12); }
button.pin-btn:active { transform: scale(0.90); }
button.pin-btn.on { color: $blue; }
button.mini { min-width: 26px; min-height: 26px; padding: 0; }
.nav-sub { font-size: 11px; color: $overlay1; }

.tile {
  min-width: 30px; min-height: 30px;
  border-radius: 10px;
  border: 1px solid rgba(255,255,255,0.16);
  color: rgba(255,255,255,0.95);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.38), inset 0 -1px 0 rgba(0,0,0,0.22), 0 4px 10px rgba(0,0,0,0.32);
  transition: transform 200ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 200ms ease;
}
list.nav > row:hover .tile { transform: scale(1.06); }
.tile-now      { background-image: linear-gradient(145deg, $tile_now_top, $tile_now_bottom); }
.tile-liked    { background-image: linear-gradient(145deg, $tile_liked_top, $tile_liked_bottom); }
.tile-queue    { background-image: linear-gradient(145deg, $tile_queue_top, $tile_queue_bottom); }
.tile-settings { background-image: linear-gradient(145deg, $tile_settings_top, $tile_settings_bottom); color: rgba(255,255,255,0.88); }

.pl-thumb {
  min-width: 34px; min-height: 34px;
  border-radius: 9px;
  background-color: rgba(255,255,255,0.08);
  color: $overlay1;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.25), 0 3px 8px rgba(0,0,0,0.26);
  transition: transform 200ms cubic-bezier(0.22, 1, 0.36, 1);
}
list.nav > row:hover .pl-thumb { transform: scale(1.05); }

.app-mark {
  min-width: 34px; min-height: 34px;
  border-radius: 11px;
  border: 1px solid rgba(255,255,255,0.16);
  color: #f2f4fb;
  background-image: linear-gradient(155deg, #3c3f4d, #1c1e27);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.28), inset 0 -1px 0 rgba(0,0,0,0.35), 0 4px 12px rgba(0,0,0,0.40);
  transition: transform 200ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 200ms ease;
}

/* --------------------------------------------------------------- page chrome */
.page-title { font-size: 28px; font-weight: 700; color: $text; }
.page-subtitle { font-size: 13px; color: $subtext0; }

.card { padding: 0; }
.card-head { padding: 14px 18px 4px 18px; }
.card-title { font-size: 12px; font-weight: 700; color: $subtext0; }
.card-pad { padding: 16px 18px; }

.row-box { padding: 12px 16px; }
.row-title { font-size: 14px; font-weight: 600; color: $text; }
.row-sub { font-size: 12px; color: $subtext0; }
.dim { color: $subtext0; }
.faint { color: $overlay1; }
.small { font-size: 12px; }
.error-text { color: $red; font-size: 12px; }
.ok-text { color: $green; }
.mono { font-family: "JetBrains Mono", "Fira Code", monospace; font-size: 12px; }

list.glass-list { background: transparent; }
list.glass-list > row {
  background-color: transparent;
  padding: 0;
  border-top: 1px solid rgba(255,255,255,0.075);
  transition: background-color 120ms ease;
}
list.glass-list > row:first-child { border-top-color: transparent; border-top-left-radius: 21px; border-top-right-radius: 21px; }
list.glass-list > row:last-child { border-bottom-left-radius: 21px; border-bottom-right-radius: 21px; }
list.glass-list > row.hoverable:hover { background-color: rgba(255,255,255,0.055); }
list.glass-list > row:focus-visible { outline: 2px solid rgba($blue_rgb, 0.6); outline-offset: -2px; }

.chip {
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px; font-weight: 600;
  color: $subtext1;
  background-color: rgba(255,255,255,0.10);
  border: 1px solid rgba(255,255,255,0.08);
  transition: color 180ms ease, background-color 180ms ease, border-color 180ms ease;
}
.chip.ok { color: $green; background-color: rgba($green_rgb, 0.14); border-color: rgba($green_rgb, 0.18); }
.chip.warn { color: $yellow; background-color: rgba($yellow_rgb, 0.13); border-color: rgba($yellow_rgb, 0.18); }
.row-sub.ok { color: $green; }
.row-sub.bad { color: $red; }
.chip.bad { color: $red; background-color: rgba($red_rgb, 0.13); border-color: rgba($red_rgb, 0.18); }
.chip.accent { color: $blue; background-color: rgba($blue_rgb, 0.15); border-color: rgba($blue_rgb, 0.20); }

/* ------------------------------------------------------------------ buttons */
button.btn {
  min-height: 20px;
  padding: 7px 16px;
  border-radius: 999px;
  border: 1px solid rgba(255,255,255,0.17);
  background-color: transparent;
  background-image: linear-gradient(180deg, rgba(255,255,255,0.17), rgba(255,255,255,0.07));
  color: $text;
  font-weight: 600;
  text-shadow: none;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.30), 0 4px 12px rgba(0,0,0,0.18);
  transition: background-color 180ms ease, border-color 180ms ease, box-shadow 180ms ease, color 180ms ease, opacity 160ms ease, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
button.btn:hover { background-image: linear-gradient(180deg, rgba(255,255,255,0.26), rgba(255,255,255,0.12)); transform: translateY(-1px); }
button.btn:active { background-image: linear-gradient(180deg, rgba(255,255,255,0.05), rgba(255,255,255,0.12)); box-shadow: inset 0 1px 3px rgba(0,0,0,0.28); transform: scale(0.96); }
button.btn:disabled { opacity: 0.42; transform: none; }
button.btn:focus-visible { outline: 2px solid rgba($blue_rgb, 0.7); outline-offset: 2px; }

button.btn.accent {
  color: $crust;
  border-color: rgba(255,255,255,0.42);
  background-image: linear-gradient(180deg, $lavender, $blue);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.60), 0 8px 20px rgba($blue_rgb, 0.34);
}
button.btn.accent:hover { background-image: linear-gradient(180deg, #c8cfff, #9bc2fb); box-shadow: inset 0 1px 0 rgba(255,255,255,0.70), 0 10px 24px rgba($blue_rgb, 0.42); }
button.btn.accent:active { background-image: linear-gradient(180deg, #8a99f0, #78a6ef); transform: scale(0.96); }
button.btn.saved {
  color: $green;
  border-color: rgba($green_rgb, 0.34);
  background-color: rgba($green_rgb, 0.12);
  background-image: linear-gradient(180deg, rgba($green_rgb, 0.18), rgba($green_rgb, 0.08));
}
button.btn.saved:hover { background-image: linear-gradient(180deg, rgba($green_rgb, 0.25), rgba($green_rgb, 0.12)); }
button.btn.danger { color: $red; }
button.btn.ghost { background-image: none; border-color: transparent; box-shadow: none; }
button.btn.ghost:hover { background-color: rgba(255,255,255,0.10); background-image: none; transform: none; }
button.btn.ghost:active { transform: scale(0.96); }
button.btn.icon { padding: 0; min-width: 34px; min-height: 34px; }
button.btn.close:hover { background-color: rgba($red_rgb, 0.22); color: $red; }

/* transport buttons (previous / play / next / shuffle / repeat ...) */
button.tbtn {
  padding: 0;
  min-width: 36px; min-height: 36px;
  border-radius: 999px;
  border: 1px solid transparent;
  background-image: none;
  background-color: transparent;
  box-shadow: none;
  color: rgba(255,255,255,0.86);
  transition: background-color 180ms ease, color 260ms ease, box-shadow 180ms ease, opacity 160ms ease, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
button.tbtn:hover { background-color: rgba(255,255,255,0.12); color: #ffffff; transform: scale(1.08); }
button.tbtn:active { background-color: rgba(255,255,255,0.20); transform: scale(0.92); }
button.tbtn:disabled { opacity: 0.35; transform: none; }
button.tbtn:focus-visible { outline: 2px solid rgba(255,255,255,0.7); outline-offset: 1px; }
button.tbtn.play {
  min-width: 46px; min-height: 46px;
  color: $crust;
  border-color: rgba(255,255,255,0.65);
  background-image: linear-gradient(180deg, rgba(255,255,255,0.97), rgba(214,220,242,0.90));
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.9), 0 6px 18px rgba(0,0,0,0.34);
}
button.tbtn.play:hover { background-image: linear-gradient(180deg, #ffffff, #e4e8f8); transform: scale(1.06); box-shadow: inset 0 1px 0 #ffffff, 0 8px 22px rgba(0,0,0,0.40); }
button.tbtn.play:active { background-image: linear-gradient(180deg, #d6dcf2, #c4cbe6); transform: scale(0.94); }
button.tbtn.small { min-width: 30px; min-height: 30px; }
button.tbtn.flat-cover { border-radius: 14px; min-width: 0; min-height: 0; padding: 2px; }
button.tbtn.flat-cover:hover { transform: scale(1.05); }
button.tbtn.flat-cover:active { transform: scale(0.96); }
button.tbtn.small.play { min-width: 36px; min-height: 36px; }
button.tbtn.liked { color: $pink; }
button.tbtn.liked:hover { color: #ffd4f2; }

/* ------------------------------------------------------------------ switches */
switch {
  min-width: 52px; min-height: 30px;
  border-radius: 999px;
  background-image: none;
  background-color: rgba(255,255,255,0.14);
  border: 1px solid rgba(255,255,255,0.16);
  box-shadow: inset 0 1px 3px rgba(0,0,0,0.30);
  color: transparent;
  transition: background-color 200ms ease, border-color 200ms ease, box-shadow 200ms ease;
}
switch:checked {
  background-image: linear-gradient(180deg, $lavender, $blue);
  border-color: rgba(255,255,255,0.38);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.45), 0 0 16px rgba($blue_rgb, 0.38);
}
switch:disabled { opacity: 0.45; }
switch slider {
  min-width: 24px; min-height: 24px;
  margin: 2px;
  border-radius: 999px;
  background-image: linear-gradient(180deg, #ffffff, #dde1f2);
  border: 1px solid rgba(255,255,255,0.70);
  box-shadow: 0 2px 7px rgba(0,0,0,0.38);
  transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 180ms ease;
}
switch:hover slider { transform: scale(1.06); }
switch:active slider { transform: scale(0.94); }
switch:focus-visible { outline: 2px solid rgba($blue_rgb, 0.7); outline-offset: 2px; }

/* -------------------------------------------------------------------- sliders */
scale { padding: 10px 0; }
scale trough {
  min-height: 8px;
  border-radius: 999px;
  border: none;
  background-color: rgba(255,255,255,0.14);
  box-shadow: inset 0 1px 2px rgba(0,0,0,0.32);
  transition: min-height 160ms ease, background-color 160ms ease;
}
scale highlight {
  margin: 0;
  min-height: 8px;
  border-radius: 999px;
  border: none;
  background-image: linear-gradient(90deg, $lavender, $blue);
  box-shadow: 0 0 12px rgba($blue_rgb, 0.35);
  transition: min-height 160ms ease, background-color 160ms ease;
}
scale slider {
  min-width: 24px; min-height: 24px;
  margin: -9px;
  border-radius: 999px;
  background-image: linear-gradient(180deg, #ffffff, #dde1f2);
  border: 1px solid rgba(255,255,255,0.72);
  box-shadow: 0 3px 10px rgba(0,0,0,0.40);
  outline-color: transparent;
  transition: transform 160ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 160ms ease, opacity 160ms ease;
}
scale:hover slider { transform: scale(1.14); }
scale:active slider { transform: scale(1.04); }
scale:disabled { opacity: 0.45; }

/* the playback progress bar: thin, white, a knob only while you hover it */
scale.progress { padding: 8px 0; }
scale.progress trough { min-height: 5px; background-color: rgba(255,255,255,0.22); box-shadow: none; }
scale.progress highlight { min-height: 5px; background-image: none; background-color: rgba(255,255,255,0.92); box-shadow: none; }
scale.progress slider {
  min-width: 12px; min-height: 12px;
  margin: -4px;
  background-image: none;
  background-color: #ffffff;
  border: none;
  box-shadow: 0 1px 6px rgba(0,0,0,0.45);
  opacity: 0;
  transition: opacity 160ms ease, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
scale.progress:hover slider, scale.progress:active slider { opacity: 1; }
scale.progress:hover trough, scale.progress:hover highlight { min-height: 7px; }
scale.vol { padding: 6px 0; }
scale.vol trough { min-height: 4px; background-color: rgba(255,255,255,0.22); box-shadow: none; }
scale.vol highlight { min-height: 4px; background-image: none; background-color: rgba(255,255,255,0.85); box-shadow: none; }
scale.vol slider { min-width: 12px; min-height: 12px; margin: -4px; background-image: none; background-color: #ffffff; border: none; box-shadow: 0 1px 6px rgba(0,0,0,0.45); }

.seek { color: rgba(255,255,255,0.92); }
.time { font-size: 12px; font-weight: 600; color: rgba(255,255,255,0.70); font-feature-settings: "tnum"; }

/* ------------------------------------------------------------------- entries */
entry {
  min-height: 22px;
  padding: 8px 14px;
  border-radius: 14px;
  color: $text;
  caret-color: $text;
  background-image: none;
  background-color: rgba(0,0,0,0.24);
  border: 1px solid rgba(255,255,255,0.14);
  box-shadow: inset 0 1px 3px rgba(0,0,0,0.32);
  transition: border-color 180ms ease, box-shadow 200ms ease, background-color 180ms ease;
}
entry:hover { border-color: rgba(255,255,255,0.24); }
entry:focus-within { border-color: rgba($blue_rgb, 0.85); background-color: rgba(0,0,0,0.30); box-shadow: inset 0 1px 3px rgba(0,0,0,0.32), 0 0 0 3px rgba($blue_rgb, 0.22); }
entry selection { background-color: rgba($blue_rgb, 0.45); color: $text; }
entry placeholder { color: $overlay1; }

/* ---------------------------------------------------------- segmented control */
.seg {
  padding: 3px;
  border-radius: 999px;
  background-color: rgba(0,0,0,0.22);
  border: 1px solid rgba(255,255,255,0.10);
  box-shadow: inset 0 1px 3px rgba(0,0,0,0.28);
}
.seg button {
  min-height: 20px;
  padding: 5px 16px;
  border-radius: 999px;
  border: 1px solid transparent;
  background-image: none;
  background-color: transparent;
  box-shadow: none;
  color: $subtext0;
  font-weight: 600;
  transition: color 180ms ease, background-color 180ms ease, border-color 180ms ease, box-shadow 180ms ease, transform 150ms cubic-bezier(0.22, 1, 0.36, 1);
}
.seg button:hover { color: $text; background-color: rgba(255,255,255,0.06); }
.seg button:active { transform: scale(0.96); }
.seg button:checked {
  color: $text;
  border-color: rgba(255,255,255,0.20);
  background-image: linear-gradient(180deg, rgba(255,255,255,0.30), rgba(255,255,255,0.14));
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.42), 0 3px 10px rgba(0,0,0,0.26);
}
.seg button:disabled { opacity: 0.45; }

/* --------------------------------------------------------------- now playing */
.cover {
  border-radius: 16px;
  background-color: rgba(0,0,0,0.28);
  background-image: linear-gradient(160deg, rgba(255,255,255,0.10), rgba(255,255,255,0.02));
  border: 1px solid rgba(255,255,255,0.10);
  box-shadow: 0 18px 44px rgba(0,0,0,0.42);
  color: $overlay1;
}
.cover.xl { border-radius: 24px; box-shadow: 0 26px 64px rgba(0,0,0,0.50); }
.cover.sm { border-radius: 9px; box-shadow: 0 4px 12px rgba(0,0,0,0.34); }
.np-title { font-size: 26px; font-weight: 800; color: #ffffff; }
.np-artist { font-size: 17px; font-weight: 600; color: rgba(255,255,255,0.74); }
.np-album { font-size: 13px; color: rgba(255,255,255,0.50); }

.np-k2 .np-title { font-size: 33px; }
.np-k2 .np-artist { font-size: 21px; }
.np-k2 .np-album { font-size: 15px; }
.np-k2 .time { font-size: 14px; }
.np-k3 .np-title { font-size: 42px; }
.np-k3 .np-artist { font-size: 25px; }
.np-k3 .np-album { font-size: 18px; }
.np-k3 .time { font-size: 16px; }
.np-k2 .lyr-credit { font-size: 13px; }
.np-k3 .lyr-credit { font-size: 15px; }

.lyr-card { padding: 0; }

/* -------------------------------------------------------------------- lyrics */
/* The lyrics view paints itself: this node sets the font and the (not current) text colour. The current line's
   colour follows the cover and is set from code. */
lyrics {
  font-size: 22px;
  font-weight: 800;
  color: rgba(255,255,255,0.94);
}
.lyr-credit { font-size: 11px; font-weight: 600; color: rgba(255,255,255,0.46); padding: 2px 30px 10px 30px; }
.lyr-credit link { color: rgba(255,255,255,0.66); }
.lyr-note { font-size: 15px; font-weight: 600; color: rgba(255,255,255,0.62); }
.lyr-note-title { font-size: 17px; font-weight: 700; color: #ffffff; }

/* ---------------------------------------------------------------- track list */
.track-head-title { font-size: 30px; font-weight: 800; color: #ffffff; }
listview.tracks { background: transparent; }
listview.tracks > row {
  padding: 0;
  margin: 1px 6px;
  border-radius: 12px;
  background-color: transparent;
  transition: background-color 180ms ease;
}
listview.tracks > row:hover { background-color: rgba(255,255,255,0.07); }
listview.tracks > row:selected { background-color: rgba(255,255,255,0.13); }
listview.tracks > row:focus-visible { outline: 2px solid rgba($blue_rgb, 0.6); outline-offset: -2px; }
list.queue-list { background: transparent; }
list.queue-list > row {
  padding: 0;
  margin: 1px 6px;
  border-radius: 12px;
  background-color: transparent;
  transition: background-color 180ms ease;
}
list.queue-list > row:hover { background-color: rgba(255,255,255,0.07); }
list.queue-list > row:focus-visible { outline: 2px solid rgba($blue_rgb, 0.6); outline-offset: -2px; }
.top-search { min-height: 34px; border-radius: 999px; }
.trow { padding: 6px 12px; }
.trow-index { font-size: 13px; color: $overlay1; font-feature-settings: "tnum"; min-width: 28px; transition: color 320ms ease; }
.trow-title { font-size: 14px; font-weight: 600; color: $text; transition: color 320ms ease; }
.trow-sub { font-size: 12px; color: $subtext0; transition: color 160ms ease; }
.trow-album { font-size: 13px; color: $subtext0; transition: color 160ms ease; }
.trow-dur { font-size: 13px; color: $subtext0; font-feature-settings: "tnum"; }
.trow.current .trow-title, .trow.current .trow-index { color: $blue; }
.trow.unplayable { opacity: 0.45; }
.trow-thumb { border-radius: 8px; background-color: rgba(255,255,255,0.08); box-shadow: 0 2px 6px rgba(0,0,0,0.30); transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1); }
.trow-playing { color: $blue; }
.trow-tag {
  font-size: 10px; font-weight: 700; letter-spacing: 1px; color: $subtext0;
  padding: 1px 7px; border-radius: 999px; background-color: rgba(255,255,255,0.10);
  border: 1px solid rgba(255,255,255,0.14);
}
menubutton.sort-btn > button {
  min-height: 20px; padding: 7px 16px; border-radius: 999px;
  border: 1px solid rgba(255,255,255,0.17); background-color: transparent;
  background-image: linear-gradient(180deg, rgba(255,255,255,0.17), rgba(255,255,255,0.07));
  color: $text; text-shadow: none;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.30), 0 4px 12px rgba(0,0,0,0.18);
  transition: background-color 180ms ease, border-color 180ms ease, box-shadow 180ms ease, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
menubutton.sort-btn > button:hover { background-image: linear-gradient(180deg, rgba(255,255,255,0.26), rgba(255,255,255,0.12)); }
menubutton.sort-btn > button:active { transform: scale(0.96); }
menubutton.sort-btn > button:checked { background-image: linear-gradient(180deg, rgba(255,255,255,0.05), rgba(255,255,255,0.12)); }
.sort-label { font-weight: 600; }
.tile-liked-big { background-image: linear-gradient(145deg, $tile_liked_top, $tile_liked_bottom); }
.tile-search-big { background-image: linear-gradient(145deg, $tile_now_top, $tile_now_bottom); }
.cover-heart { color: rgba(255,255,255,0.92); }

/* ----------------------------------------------------------- search, album & artist */
button.media-card {
  padding: 12px;
  border-radius: 18px;
  border: 1px solid rgba(255,255,255,0.09);
  background-color: rgba(255,255,255,0.045);
  background-image: linear-gradient(160deg, rgba(255,255,255,0.09), rgba(255,255,255,0.015) 55%, rgba(255,255,255,0.0));
  box-shadow: inset 1px 1px 0 rgba(255,255,255,0.18), 0 8px 22px rgba(0,0,0,0.20);
  transition: background-color 200ms ease, border-color 200ms ease, box-shadow 220ms ease, transform 200ms cubic-bezier(0.22, 1, 0.36, 1);
}
button.media-card:hover {
  background-color: rgba(255,255,255,0.10);
  border-color: rgba(255,255,255,0.22);
  box-shadow: inset 1px 1px 0 rgba(255,255,255,0.28), 0 14px 30px rgba(0,0,0,0.32);
  transform: translateY(-3px);
}
button.media-card:active { background-color: rgba(255,255,255,0.14); transform: translateY(-1px) scale(0.98); }
.media-card-title { font-size: 13px; font-weight: 700; color: $text; }
.media-card-sub { font-size: 11px; color: $subtext0; }
.card-cover { border-radius: 12px; box-shadow: 0 8px 20px rgba(0,0,0,0.34); transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1); }
.artist-avatar { border-radius: 999px; box-shadow: 0 8px 22px rgba(0,0,0,0.36); transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1); }
button.media-card:hover .card-cover, button.media-card:hover .artist-avatar { transform: scale(1.035); }
.card-art-bg { background-color: rgba(255,255,255,0.08); }
button.link-btn {
  padding: 0;
  min-height: 0;
  min-width: 0;
  border: none;
  background: none;
  background-image: none;
  box-shadow: none;
}
button.link-btn label, .clickable-meta { transition: color 160ms ease; }
button.link-btn:hover label { text-decoration: underline; color: $text; }
.clickable-meta:hover { text-decoration: underline; color: $text; }
.album-artist-link { font-size: 15px; font-weight: 700; color: $text; }

/* ----------------------------------------------------------- player bar (window) */
.player-bar { border-radius: 26px; padding: 8px 14px; min-height: 60px; transition: background-color 480ms ease; }
.bar-title { font-size: 13px; font-weight: 700; color: #ffffff; transition: color 160ms ease; }
.bar-artist { font-size: 12px; color: rgba(255,255,255,0.65); transition: color 160ms ease; }

/* ------------------------------------------------------------------ fullscreen */
.fs-root { background-color: #000000; }
.fs-vignette {
  background-image: linear-gradient(0deg, rgba(0,0,0,0.62) 0%, rgba(0,0,0,0.0) 30%),
                    linear-gradient(90deg, rgba(0,0,0,0.0) 38%, rgba(0,0,0,0.30) 100%);
}
.fs-dim { background-color: rgba(0,0,0,0.34); }
.fs-panel, .fs-bar {
  border: 1px solid rgba(255,255,255,0.24);
  background-image: linear-gradient(160deg, rgba(255,255,255,0.17), rgba(255,255,255,0.03) 44%, rgba(255,255,255,0.0));
  /* no outer shadow: the revealers around these boxes clip it to a square at the corners */
  box-shadow: inset 1px 1px 0 rgba(255,255,255,0.38),
              inset -1px -1px 0 rgba(255,255,255,0.09);
  transition: background-color 480ms ease;
}
.fs-root .cover.xl { box-shadow: none; }
.fs-panel { border-radius: 30px; }
.fs-bar { border-radius: 999px; padding: 6px 12px; }
.fs-title { font-size: 34px; font-weight: 800; color: #ffffff; text-shadow: 0 2px 18px rgba(0,0,0,0.55); }
.fs-artist { font-size: 19px; font-weight: 600; color: rgba(255,255,255,0.82); text-shadow: 0 2px 14px rgba(0,0,0,0.55); }
.fs-hint { font-size: 12px; color: rgba(255,255,255,0.55); }
.fs-bar .bar-title { font-size: 12px; }
.fs-bar .bar-artist { font-size: 11px; }

/* ------------------------------------------------------------- empty / toast */
.empty-icon { color: $overlay1; }
.empty-title { font-size: 18px; font-weight: 700; color: $text; }
.empty-text { font-size: 13px; color: $subtext0; }

.toast {
  padding: 10px 20px;
  border-radius: 999px;
  color: $text;
  font-weight: 600;
  background-color: rgba($mantle_rgb, 0.86);
  border: 1px solid rgba(255,255,255,0.20);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.22), 0 14px 34px rgba(0,0,0,0.45);
}
.toast.error { color: $red; border-color: rgba($red_rgb, 0.40); }

/* ----------------------------------------------------------------- popovers */
popover > contents {
  border-radius: 16px;
  color: $text;
  background-color: rgba($mantle_rgb, 0.94);
  background-image: none;
  border: 1px solid rgba(255,255,255,0.16);
  box-shadow: 0 18px 44px rgba(0,0,0,0.5);
  padding: 6px;
}

/* --------------------------------------------------------- scrollbars, misc */
scrollbar { background: transparent; border: none; }
scrollbar slider { min-width: 6px; min-height: 40px; border-radius: 999px; background-color: rgba(255,255,255,0.26); transition: background-color 180ms ease, min-width 180ms ease; }
scrollbar slider:hover { background-color: rgba(255,255,255,0.48); min-width: 8px; }
tooltip, tooltip.background {
  border-radius: 10px;
  color: $text;
  background-color: rgba($mantle_rgb, 0.94);
  border: 1px solid rgba(255,255,255,0.16);
}
tooltip label { color: $text; }
spinner { color: $blue; }
separator { background-color: rgba(255,255,255,0.08); min-height: 1px; }
"""
)


def css_text() -> str:
    return CSS.substitute(tokens())


def _rgb_text(rgb: tuple[int, int, int]) -> str:
    return f"{rgb[0]}, {rgb[1]}, {rgb[2]}"


def _mix(rgb: tuple[int, int, int], other: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(round(a + (b - a) * amount) for a, b in zip(rgb, other))  # type: ignore[return-value]


def dynamic_css(tint: tuple[int, int, int], accent: tuple[int, int, int]) -> str:
    """The parts of the look that follow the cover. `tint` is a dark shade, `accent` a light one."""
    return f"""
.fs-panel {{ background-color: rgba({_rgb_text(tint)}, 0.40); }}
.fs-bar {{ background-color: rgba({_rgb_text(tint)}, 0.55); }}
.player-bar {{ background-color: rgba({_rgb_text(tint)}, 0.30); }}
button.tbtn.on {{ color: rgb({_rgb_text(accent)}); }}
button.tbtn.on:hover {{ color: rgb({_rgb_text(_mix(accent, (255, 255, 255), 0.3))}); }}
.trow.current .trow-title, .trow.current .trow-index {{ color: rgb({_rgb_text(accent)}); }}
"""
