# Glass Player

A music player front end for **Spotify on Arch + Hyprland**: playback controls with a seek bar, **Apple-style synced
lyrics** (word by word wherever real word timing exists), a browser for **your playlists and Liked Songs** (sorting,
pinned playlists, folders, local files), **search across all of Spotify** and a **queue** view, in the same
liquid-glass look as Glass Settings. GTK 4 and Python, no libadwaita, no pip packages.

It doesn't play audio itself. The Spotify desktop app does that; Glass Player controls it (over MPRIS, the same
interface `playerctl` uses) and uses Spotify's Web API for the playlist browser.

![Full screen](docs/screenshot-fullscreen.jpg)

<sub>Full screen (`F11`, or the arrows button): the cover fills the screen, lyrics sit in a frosted panel on the
right, and a small glass bar floats at the bottom and fades away when the mouse is still. The screenshots use made-up
songs, generated covers and a simulated backdrop. On your machine the blur and refraction behind the *windowed*
mode are drawn by the hyprliquid plugin.</sub>

| Page | What it does |
|---|---|
| **Now Playing** | big cover, title / artist / album, a seek bar and the controls, and the lyrics in a glass card next to it |
| **Liked Songs** | your saved songs **and the local files from your playlists**, filterable and sortable, click one to play it (the next 100 queue up behind it) |
| **Search** (box at the top) | search all of Spotify for songs; results load ten at a time as you scroll; double-click plays, the **+** on a row queues it |
| **Queue** (sidebar) | what plays now and what comes next, straight from Spotify; click a song to jump to it |
| **Playlists** (sidebar) | every playlist you own or follow, with **pins** and **folders**; **Play**, **Shuffle**, filter box, sort menu, click a song to start there |
| **Settings** | connect Spotify, pick which player to control, local files in Liked Songs and music folders, lyrics (size, word highlight, larger current line, Spicy Lyrics key), full-screen options, bottom bar |
| **Full screen** | cover art edge to edge (or a calmer "ambient" layout), synced lyrics, auto-hiding controls |

<p>
<img src="docs/screenshot-now-playing.jpg" width="49%"> <img src="docs/screenshot-playlist.jpg" width="49%">
</p>
<p>
<img src="docs/screenshot-sidebar.jpg" width="49%"> <img src="docs/screenshot-settings.jpg" width="49%">
</p>
<p>
<img src="docs/screenshot-search.jpg" width="49%"> <img src="docs/screenshot-queue.jpg" width="49%">
</p>

## Install

```sh
tar xf glass-player-0.3.1.tar.gz
cd glass-player
./install.sh          # shows what it would change in ~/.config/hypr, then asks
hyprctl reload        # so the new window rules apply
```

Run it as your normal user, not with sudo. `./install.sh --dry-run` shows everything and writes nothing;
`--no-hypr` installs the app and leaves your Hyprland config alone; `-y` skips the question.

| For | Package |
|---|---|
| the app | `python` `python-gobject` `gtk4` (GTK 4.10 or newer) |
| the button icons | `librsvg` (the installer warns if it's missing: without it every icon is blank) |
| the music | the Spotify desktop app: `spotify-launcher`, the `spotify` AUR package or the flatpak |
| the glass | the hyprliquid plugin you already use for kitty and thunar (optional) |

## What the installer changes

Outside your Hyprland folder: `~/.local/bin/glass-player`, `~/.local/share/glass-player/` (the app and a copy of
`uninstall.sh`), a menu entry (with a "Full screen lyrics" action) and an icon.

Inside `~/.config/hypr`, two things, both marked so they can be undone exactly:

| File | Change |
|---|---|
| `glass_player.lua` (new) | float + centre rule for the window, the hyprliquid glass rule (windowed mode only), two commented-out keybinds |
| `hyprland.lua` | one line: `require("glass_player") -- glass-player`, after your last `require` |

Nothing else is touched: not `keybinds.lua`, `look.lua`, `windowrules.lua`, and not the lines Glass Settings added.
Before the first change the original `hyprland.lua` is copied to
`~/.local/state/glass-player/backups/<date-time>/`. If `~/.config/hypr` is a clone or a symlink into your dotfiles
repo, the edits land in the repo and show up in `git diff`.

Your existing `idle-inhibit-fullscreen` rule (`class = ".*"` in `windowrules.lua`) already stops the screen from
locking while Glass Player is full screen, so the installer doesn't add a second one.

## Uninstall

```sh
~/.local/share/glass-player/uninstall.sh      # or ./uninstall.sh from the unpacked folder
```

Your Hyprland files go back exactly as they were. Your settings, your Spotify login, the cover/lyrics cache and the
backups are kept unless you add `--purge`. `--dry-run` previews, `--keep-hypr` leaves the Hyprland folder alone.
To also cut off Glass Player's access on Spotify's side, remove it at spotify.com/account/apps.

## Connect Spotify (once, for playlists)

Playback controls and lyrics work as soon as the Spotify app is running. Choosing songs from your playlists needs
the Web API, and Spotify wants every app to have its own registration, so there is a one-time setup (about two
minutes; Settings in the app shows the same steps with the exact address to copy):

1. Open the [Spotify developer dashboard](https://developer.spotify.com/dashboard) and press **Create app** (any
   name). Under *Redirect URIs* add exactly `http://127.0.0.1:8888/callback` (it must be the numeric address, not
   `localhost`; the port can be changed in Settings if 8888 is taken), tick **Web API**, save.
2. Copy the app's **Client ID** into *Settings → Spotify → Client ID* and press **Connect**. Your browser opens,
   you approve, and the app says "Connected as <you>".

No client secret is needed (the login uses PKCE) and nothing is sent anywhere except Spotify and lrclib.net (and
Spicy Lyrics, but only if you add a key for it, see Lyrics). The tokens are stored in `~/.config/glass-player/spotify.json`, readable only by you, apart from `config.json` so you
can commit or share that one.

**What Spotify allows.** An app like this runs in Spotify's *development mode*. As of the Spotify documentation I
read when writing this (late 2026), that mode needs the app *owner* to have Premium, and it only lets an app **read
the songs inside playlists you made or collaborate on**, plus Liked Songs. Playlists you merely follow still show up
in the sidebar and **can be played** (Play, Shuffle, "Start Spotify"), but the song list is replaced by a short
explanation. If Spotify loosens or tightens this, the code accepts both the old and new response shapes, but I can't
promise it keeps working.

## Using it

Open **Glass Player** from your launcher, or run `glass-player`. A second launch just raises the open window.
`--page now|liked|queue|settings` opens a given page, `--fullscreen` goes straight to full screen and
`--toggle-fullscreen` flips a running window (that one is made for a keybind).

Keybinds for `keybinds.lua` (both free in your current file; they're also in `glass_player.lua`, commented out):

```lua
hl.bind(mainMod .. " + M",         hl.dsp.exec_cmd("glass-player"))
hl.bind(mainMod .. " + SHIFT + M", hl.dsp.exec_cmd("glass-player --toggle-fullscreen"))
```

Your existing `XF86Audio*` keys keep working; they talk to Spotify directly.

| Key | Where | Does |
|---|---|---|
| `F11` / `F` | anywhere | full screen on / off |
| `Esc` | full screen | leave full screen |
| `Esc`, `Ctrl+W`, `Ctrl+Q` | windowed | close |
| `Ctrl+1`–`Ctrl+4` | windowed | Now Playing / Liked Songs / Settings / Queue |
| `Ctrl+K`, `Ctrl+F`, `/` | windowed | jump to the search box (`Esc` there clears it and goes back) |
| `Space` | everywhere except a text box | play / pause |
| `←` `→` | full screen | seek 5 s |
| `↑` `↓` | full screen | volume |
| `N` / `P` | full screen | next / previous |
| `L` | full screen | show / hide the lyrics panel |
| `M` | full screen | switch between the cover layout and the ambient layout |

### Seeking

The progress bar is a real seek bar: click or drag it, or focus it and use `←` `→` (5 s). It asks the Spotify
client directly (MPRIS); if the client ignores that, which some builds do, it repeats the jump through the Web API
(Premium). You can also click a lyric line to jump there. For **local files** the Web API is asked right away as well
as MPRIS, because the client's own seek is the one that failed for them. I couldn't reproduce that here (no real
client), so this is a guess at the cause; see Troubleshooting if it still doesn't move.

### Volume

The volume slider (and `↑` `↓` in full screen) now changes **Spotify's own volume** through the Web API, the same
number as the volume slider inside the Spotify app. Before, it changed the audio stream, which PipeWire forgets
every time Spotify starts a new song: that's why the volume jumped back. It needs the Spotify login and Premium; if
either is missing, or the Spotify device has no volume control, it falls back to the stream volume.

For scripts (waybar, eww, a keybind) the same thing is a command that needs no window:

```sh
glass-player --volume get          # prints 0-100
glass-player --volume set 40
glass-player --volume up 5         # or down; +5 / -5 work too
```

It exits with status 1 and a message on stderr when it can't (not logged in, no Premium, no Spotify on this
computer), so a script can fall back to the stream volume. Your waybar miniplayer scrolls the volume through eww's
`scripts/app-volume.sh`, so the one patched `app-volume.sh` (it tries this command first and falls back to the old
stream volume) fixes the eww slider and the waybar miniplayer together. It is delivered next to this package; copy
it over `~/.config/eww/scripts/app-volume.sh`.

### Search

The box at the top (`Ctrl+K`) searches **all of Spotify for songs**. Results appear a moment after you stop typing,
in Spotify's own order, ten at a time (a development-mode app can't ask for more per request): scroll to the end
and the next ten arrive, up to 100. Double-click a result to play it (the results below it queue up behind it), or
hover it and press **+** to add it to the queue. Emptying the box, or `Esc` in it, goes back to the page you were on.

### Queue

*Queue* in the sidebar shows the song that plays now and what Spotify has lined up, and follows along while you
listen. Click a song to jump to it (Spotify can only skip one song at a time, so the app skips that many times).
Spotify's Web API can add to the queue but not remove or reorder it, so this page doesn't pretend to: it's a
viewer with jump-to and the **+** button on song rows. Local files can't be queued (Spotify refuses them).

### Playlists: sort, pin, folders

- **Sort** (the button beside the filter box): playlist order, date added newest / oldest first, title, artist,
  album, length shortest / longest first. It is remembered per playlist. "Date added" only exists for playlists and
  Liked Songs, and rows without a date go last.
- **Pin** a playlist from its right-click menu (or the pin button that appears when you hover it) and it moves to a
  *Pinned* group at the top of the sidebar.
- **Folders:** the **+** next to *Playlists* makes one; right-click a playlist → *Move to folder*; right-click a
  folder to rename or delete it (the playlists inside go back to the list). Click a folder to open or close it.
- **Pins and folders live in Glass Player only.** Spotify's Web API has no folders or pins, so they are stored in
  `~/.config/glass-player/config.json` and are not shown in the Spotify app (and vice versa).
- The row that is playing is highlighted, **one row only**: a song that appears several times in a playlist is
  tracked by where you started it, so its twins stay plain.
- **Local files** (the ones you added to Spotify from your own disk) show in their playlist with a centred *LOCAL*
  tag and play by their place in the playlist. They also show up in **Liked Songs**, after your saved songs (Spotify's
  Liked Songs never contain local files, so the app collects them from your playlists: that scan is cached and only
  repeats for playlists that changed; *Settings → Library → Local files in Liked Songs* turns it off). Spotify can
  only play a local file from inside the playlist that has it, so playing one from Liked Songs starts that playlist
  at that file and says so. They only play if the Spotify client on this computer has the file.
- **Covers for local files come from the file itself.** Spotify's API gives a local file no picture, so the app finds
  the audio file on this computer (title and artist have to agree with what Spotify shows) and reads the cover out
  of it: embedded pictures in MP3 (ID3v2.2/2.3/2.4), FLAC, M4A/MP4 and Ogg Vorbis/Opus, no extra library needed. If
  the file has none, a `cover.jpg` / `folder.png` / `front.jpg` next to it is used. Only when there is neither, and
  you are logged in, the song is looked up on Spotify by title and artist (cached in
  `~/.cache/glass-player/localart.json`). It works without the Spotify login too.
  Where it looks: *Settings → Library → Music folders* (add as many as you like, separated with `;`), `~/Music` (or
  your `XDG_MUSIC_DIR`), the folders Spotify's own `prefs` lists for local files and the files named in Spotify's
  `local-files.bnk`. Tags it has read are remembered in `~/.cache/glass-player/localfiles.json` so the next start
  doesn't read every file again; pictures taken out of files are kept in `~/.cache/glass-player/localcovers/`.
  Spotify has been seen to repeat the *previous* song's cover address for a local file; the app doesn't believe an
  address that is the same as the song before's.

### The bottom bar

The bar with the controls under the song lists is **hidden on the Now Playing page** (the same controls are right
there) and shows everywhere else. *Settings → Window → Bottom player bar* sets it to Auto, Always or Never.

### Lyrics

By default lyrics come from [lrclib.net](https://lrclib.net) (free, no account) and are matched on title, artist,
album and length. The current line is big and bright and the rest fade and blur with distance. Lyrics are cached in
`~/.cache/glass-player/`.

- **Word by word, only where it's real.** When a song has real word timing (Spicy Lyrics, below) the line being sung
  is lit as it goes: the sung part is bright with a soft edge that sweeps through each word, with a faint glow around
  the word being sung. LRCLIB only times whole lines, and spreading words over a line by guessing looked fake, so
  those songs are **simple scrolling lines**, no word animation. *Settings → Lyrics → Highlight word by word* turns
  the sweep off for word-timed songs too.

  ![A word half sung](docs/screenshot-words.jpg)

- **Real word timing from Spicy Lyrics.** [Spicy Lyrics](https://github.com/Spikerko/spicy-lyrics) (the Spicetify
  extension) has community-synced, word-timed lyrics with duet lines on the right. Glass Player uses their public
  developer API, which needs **your own free key**: make one at
  [developers.spicylyrics.org](https://developers.spicylyrics.org), paste it into *Settings → Lyrics → Spicy
  Lyrics key* and press Save (Test checks it). The key is stored in `~/.config/glass-player/spicy.key` (readable
  only by you, never in `config.json`), is only ever sent to `api.spicylyrics.org` and redirects are not followed.
  The song's Spotify ID goes with it. Word-timed lyrics from there win over LRCLIB's; if Spicy Lyrics has nothing,
  an error or only line timing, LRCLIB is used. A lyric picked by hand with "wrong lyrics?" always wins. Their
  attribution (who synced it) is shown under the lyrics, as the API asks.
- **Ad-libs go below the line, without their brackets.** Anything in brackets, `I keep falling (falling down)`, is
  moved onto its own smaller line under the main one and shown as `falling down`; a line that is only an ad-lib stays
  a small line by itself. Spicy Lyrics' background vocals get the same treatment.

  ![Ad-libs under the main lines](docs/screenshot-adlibs.jpg)

- **Lines that overlap are all lit.** When two lines are sung at the same time (a duet, an echo, two lines with the
  same timestamp) both are bright and full size; the scroll follows the earlier one.
- **Smoother motion.** The lyrics are drawn by one widget that only moves cached text each frame. **No line changes
  size** while the lyrics move: the current line is told apart by brightness, sharpness and glow, and the lines just
  glide. (A text that grows and shrinks has to be drawn again at every size, which looked like jumping letters.
  *Settings → Lyrics → Larger current line* brings the bigger current line back, which looks less smooth.) Text moves
  in quarter-pixel steps, and the glow is only drawn around the word being sung. If frames still run long, the view
  lowers its own effects step by step (blur first) and restores them when it's fast again. `GLASS_LYRICS_STATS=1
  glass-player` prints the measured frame times to the terminal. Scroll with the mouse wheel to browse (everything
  goes sharp for a few seconds), click a line to jump there.
- **Changing songs** keeps the last lyrics on screen, dimmed, for a moment instead of flashing "finding lyrics", and
  switching between static and animated (word-timed) lyrics reuses the layout instead of rebuilding it twice.
- **Songs without synced lyrics** show the plain text if there is any, and say so when there isn't.
- **Out of time, or the wrong song's lyrics?** The tools next to the lyrics nudge the timing in 0.25 s steps
  (remembered per song), search for other lyrics by hand, and look again.
- **Why some songs need a nudge (and not in Spicetify).** Spicy Lyrics lyrics are timed for one exact Spotify recording
  and found by its Spotify ID. LRCLIB lyrics are made by volunteers for *some copy* of the song (a single, an album
  version, a video rip), found by title and artist, so a copy that is a few seconds longer or shorter than yours
  starts at a different moment. Local files have no Spotify ID at all, so Spicy Lyrics can't be asked for them.
  What the app does about it: it prefers Spicy Lyrics' line- or word-timed lyrics when you have a key; among LRCLIB's
  uploads it picks the one whose length is closest to the song's (and asks again when the first hit is more than a
  second off); and when the lyrics' length differs from the song's by more than half a second, the lyrics tools say
  how far and offer a one-click **Try +/- x.x s**. That suggestion assumes the whole difference is at the start of the
  song, which is a guess: if it's wrong, nudge by hand.

### Full screen

Two layouts, chosen in Settings (or with `M`): **Cover** is the full-bleed look from your reference, **Ambient** is a
blurred, tinted backdrop with the cover as a card beside the lyrics. Controls hide after 2, 3 or 5 seconds of
stillness (or never) and the mouse pointer hides with them. The backdrop follows the song when it changes while you
are in full screen (it used to keep the previous song's picture until you left and came back).

The **Now Playing** page scales with the window: the cover, the left column and the type grow in steps as the window
gets bigger (and the lyrics card stays beside them), instead of leaving a small player in the middle of a huge window.

## How the glass works

Windowed, the window is transparent and the blur and refraction come from **hyprliquid** through the rule in
`glass_player.lua`, which copies the recipe of your kitty and thunar rules (`liquid_glass`, rounding 24,
`tint_color = rgba(0x1a, 0x1b, 0x26, 0.5)`, no border, no shadow, `no_blur = true`). The rule sits behind
`if hl.plugin.hyprliquid`, so without the plugin the window is just translucent. The app adds its own light panels
and edge highlights on top, the same stylesheet as Glass Settings.

The glass rule has no `fullscreen` condition: Hyprland counts a maximized window as fullscreen for that match, and
with the condition the glass (and so the brightness of the window) switched off the moment you maximized it. In real
full screen the app paints the cover over the whole window and draws its own glass: the panel and the control bar are
a rounded clip of a blurred copy of the cover, a tint taken from the cover, and a bright edge.

## Limits

- Lua-based Hyprland configs only for the automatic wiring (`hyprland.lua`). The app itself runs without it.
- Spotify only. It controls whichever MPRIS player is called `spotify` (change that in Settings; there is an option
  to fall back to any player), but playlists and Liked Songs are Spotify's.
- Choosing a song starts it through the Web API, which needs **Premium**. Without it the controls and lyrics still
  work, and the app falls back to asking the Spotify client to open the song where that works.
- Playlist song lists: only playlists you own or collaborate on (see above).
- Lyrics are whatever LRCLIB (and, with your key, Spicy Lyrics) has. Word timing exists only for Spicy Lyrics songs
  that have it; everything else scrolls line by line.
- Pins and folders are Glass Player's own, they don't sync to the Spotify app or between computers.
- The queue can be viewed, jumped through and added to, not reordered or emptied (the Web API has no call for that).
  Search returns songs only (no albums, artists or playlists yet) and at most 100 per search.
- Local files play only from inside their playlist and can't be queued; their covers come from the file (or a picture
  beside it), and from Spotify only when the file has none. Spotify doesn't say where a local file is, so the app
  matches title and artist against the files in your music folders; a file outside them is missed.
- No like button and no mini player yet.

## Troubleshooting

- **Not floating, or no glass:** `hyprctl clients` should list the window with class `dev.glass.Player`, and
  `hyprctl plugin list` should list hyprliquid. If you load the plugin from a `hyprland.start` handler, run
  `hyprctl reload` once after login.
- **Brightness changes when you maximize:** that was the glass rule being switched off for maximized windows. Run
  the installer again (or `glass-player --setup-hyprland`) so `glass_player.lua` is rewritten without the
  `fullscreen = false` condition, then `hyprctl reload`. If the corners look rounded in real full screen, that is the
  plugin's rounding; I couldn't check it without a running Hyprland.
- **Spicy Lyrics says the key was refused / too many requests:** the app shows one message per kind of problem and
  falls back to LRCLIB. *Settings → Lyrics → Test* tells you whether the key itself works.
- **The cover looks soft in full screen:** the app asks Spotify's image server for the biggest size it has and falls
  back to 640 px; some old releases only have 640 px.
- **A local file doesn't play:** it has to be in the Spotify client's own local-files folders on this computer.
- **A local file won't seek:** the app already sends the seek to the Web API too. If it still doesn't move, the
  Spotify client itself refuses seeking in that file type; seeking in the Spotify app will do the same.
- **The volume slider doesn't stick / changes only this app's volume:** it needs the Spotify login, Premium and a
  Spotify device with volume control (some Connect devices have none). Check with `glass-player --volume get`.
- **A local file has no cover:** check that the file really is in one of the music folders (*Settings → Library →
  Music folders*) and that its title and artist tags match what Spotify shows. The file needs a picture inside or a
  `cover.jpg` beside it. Pictures are read from MP3, FLAC, M4A and Ogg/Opus; WAV, WMA and the like carry none the app can read.
- **Lyrics scroll looks choppy:** try `GSK_RENDERER=ngl glass-player` (or `vulkan`, `cairo`), and run with
  `GLASS_LYRICS_STATS=1` to see the real frame times; the view drops blur and glow by itself when frames run long.
- **Search says "Couldn't search":** the message says why; most often the login expired (*Settings → Spotify → Log
  in again*). The queue page and the **+** buttons need Premium.
- **Every button is an empty square:** `sudo pacman -S librsvg`.
- **"Spotify isn't running":** start the Spotify app (the button in the window does that); the MPRIS name it
  registers is `spotify` for the official client and `spotifyd` / `spotify_player` for the others (`playerctl -l`).
- **Playlists say "log in again":** *Settings → Spotify → Log in again*. Tokens refresh by themselves; this happens
  if you revoked the app on Spotify's side or changed the Client ID.
- **Login page says "INVALID_CLIENT: Invalid redirect URI":** the address in the dashboard must be exactly the one
  shown in Settings, including the port.
- **Flicker or a blank window on NVIDIA:** try `GSK_RENDERER=ngl glass-player` (or `cairo`). If one helps, set it
  wherever you keep your other environment variables.
- **Another Python:** `GLASS_PLAYER_PYTHON=/path/to/python ./install.sh` makes the launcher use it.

## Development

```sh
python -m pytest                    # needs pytest and lupa; run inside dbus-run-session to include the MPRIS tests
GSK_RENDERER=cairo GTK_A11Y=none xvfb-run -a -s "-screen 0 2000x1200x24" \
    dbus-run-session -- python3 tests/ui_harness.py /tmp/shots
```

What was checked, and how:

- The backends against fakes: a fake MPRIS player on a private D-Bus, and a fake Spotify + LRCLIB web server
  (`tests/fake_mpris.py`, `tests/fake_web.py`). That covers the login flow (PKCE, refresh, expiry), paging, the
  playlist/Liked Songs requests, the play request bodies, and LRC parsing and matching.
- The Lua patching by running the generated Lua with a stubbed `hl` API and against a verbatim copy of your
  `hyprland.lua`, including byte-exact round trips and symlinked files.
- `install.sh` and `uninstall.sh` in a throwaway home folder: install, reinstall, uninstall, `--prefix`, `--purge`,
  `--dry-run`, `--no-hypr`.
- The real window under Xvfb with the fakes: 195 click-through checks (every page, playing a song from a playlist,
  duplicate rows, local files in Liked Songs with their covers and centred tag, sorting, pins and folders, the seek
  bar including a player that ignores seeks, the bottom bar in a big window, full screen and the backdrop following
  the next song, keyboard shortcuts, every lyrics state, ad-libs, simultaneous lines, saving a Spicy Lyrics key and
  getting word-synced lyrics, search with paging, adding to and jumping through the queue, lyrics that never change
  size while they move, and a local file whose cover is read from its file and shown in the full-screen background and
  frosted panel) that also fail on any GTK warning. The screenshots above come from it.
- The tag readers on hand-built MP3 (ID3v2.2, 2.3, 2.4, unsynchronised, extended header), FLAC, M4A and Ogg
  Vorbis/Opus files (pages split over several Ogg pages, truncated and random files), and on real files made by ffmpeg
  (when it is installed); finding the file of a song by title, artist and album, Spotify's `local-files.bnk` and
  `prefs` as I understand them (only my own made-up copies of those files).
- The Spotify calls added in 0.3.0 (volume, devices, queue, next, search, playlist snapshots) against the fake
  server, and the volume command line with its exit codes.
- The lyrics view's arithmetic (layout, fades, the word sweep) and the word-timing code (enhanced LRC, Spicy Lyrics
  parsing, estimates) as plain tests, plus the Spicy Lyrics client against a fake server: key file permissions,
  no redirects, caching, every error kind, and which source wins.

What was **not** checked: the format of Spotify's real `local-files.bnk` and `prefs` (the app takes every text that
looks like `/path/song.mp3` from the first and every quoted folder on a "local" line of the second; if they look
different on your machine, *Settings → Library → Music folders* is the way to point it at the files), and that Spotify
repeats the previous cover address for local files (the stale-cover guard is based on that guess); a real Spotify client and account (MPRIS names, the real Web API responses, Premium
behaviour, local files, whether the Web API seek, the volume call, the queue and search calls and the "play from row
N" requests behave as documented; the local-file seek fix is a guess at a cause I couldn't see), the waybar
and eww changes against your real bars, the real
Spicy Lyrics API (only a fake built from their documentation, so a field I misread would show up as "no lyrics"
rather than an error), a running Hyprland with hyprliquid, Wayland rendering (everything was drawn on X11 with the
cairo renderer), how smooth the lyrics are on your GPU (I measured the work per frame, not the frame rate; the static-to-animated lag
you saw I could not reproduce, I removed the double layout work I could see), the
higher-resolution cover sizes (Spotify's image server isn't reachable from where this was written; the app falls
back to the 640 px cover when a size is missing), and whether removing `fullscreen = false` really fixes the
brightness jump on maximize (it is my reading of your symptom, not something I saw). If something misbehaves, start
there.

```
glass_player/   the app: ui/ holds the GTK widgets, the other modules are the backends
bin/            launcher          data/   desktop entry and app icon
tests/          pytest suite, UI harness, fake MPRIS player and fake web server
```

Icons are [Phosphor Icons](https://phosphoricons.com) (MIT); the licence text is in
`glass_player/data/icons/PHOSPHOR-LICENSE.txt`.
