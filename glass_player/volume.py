"""Spotify's own volume, through PipeWire / PulseAudio (`pactl`).

Same approach as the eww popup's app-volume.sh: the volume of the application's stream, not the whole
sound card. If no stream is found (nothing is playing yet) the player's MPRIS Volume is the fallback.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Optional


def _pactl(*args: str, timeout: float = 3.0) -> Optional[str]:
    exe = shutil.which("pactl")
    if not exe:
        return None
    try:
        res = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return res.stdout if res.returncode == 0 else None


def parse_inputs(raw: str, match: str) -> list[tuple[int, int]]:
    """[(sink-input index, percent)] for the streams whose application name or binary contains `match`."""
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    found: list[tuple[int, int]] = []
    needle = match.lower()
    for item in items if isinstance(items, list) else []:
        props = item.get("properties") or {}
        hay = f"{props.get('application.name', '')} {props.get('application.process.binary', '')}".lower()
        if needle not in hay:
            continue
        percent = 0
        volume = item.get("volume") or {}
        for chan in volume.values():
            text = str(chan.get("value_percent", "")).rstrip("%")
            if text.isdigit():
                percent = int(text)
                break
        found.append((int(item["index"]), percent))
    return found


def streams(match: str = "spotify") -> list[tuple[int, int]]:
    raw = _pactl("--format=json", "list", "sink-inputs")
    return parse_inputs(raw, match) if raw else []


def get(match: str = "spotify") -> Optional[int]:
    found = streams(match)
    return found[0][1] if found else None


def set_percent(percent: int, match: str = "spotify") -> bool:
    percent = max(0, min(100, int(percent)))
    found = streams(match)
    ok = False
    for index, _ in found:
        ok = _pactl("set-sink-input-volume", str(index), f"{percent}%") is not None or ok
    return ok
