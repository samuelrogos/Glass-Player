"""Pinned playlists and playlist folders. Pure functions on the `ui` section of the config, no GTK.

Spotify's Web API has no folders and no pins, so both live in Glass Player's own config:

    ui.pinned   [playlist id, ...] in the order they were pinned
    ui.folders  [{"id", "name", "open", "playlists": [playlist id, ...]}, ...]

A pinned playlist is shown once, in the Pinned section, even if it is also in a folder (unpin it and it
goes back to its folder). A playlist is in at most one folder.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

MAX_NAME = 60


def clean_name(text: str) -> str:
    return " ".join(str(text).split())[:MAX_NAME]


def sanitize(ui: Any) -> dict:
    """Make a config `ui` section safe to use whatever was in the file."""
    out: dict = {"pinned": [], "folders": [], "sort": {}, "bottom_bar": "auto"}
    if not isinstance(ui, dict):
        return out
    pinned = ui.get("pinned")
    if isinstance(pinned, list):
        out["pinned"] = list(dict.fromkeys(p for p in pinned if isinstance(p, str) and p))
    seen_ids: set[str] = set()
    seen_pl: set[str] = set()
    for f in ui.get("folders") if isinstance(ui.get("folders"), list) else []:
        if not isinstance(f, dict):
            continue
        name = clean_name(f.get("name") or "")
        fid = f.get("id") if isinstance(f.get("id"), str) and f.get("id") else ""
        if not name:
            continue
        if not fid or fid in seen_ids:
            fid = secrets.token_hex(4)
        seen_ids.add(fid)
        members = []
        for p in f.get("playlists") if isinstance(f.get("playlists"), list) else []:
            if isinstance(p, str) and p and p not in seen_pl:
                seen_pl.add(p)
                members.append(p)
        out["folders"].append({"id": fid, "name": name, "open": bool(f.get("open", True)), "playlists": members})
    sort = ui.get("sort")
    if isinstance(sort, dict):
        out["sort"] = {str(k): str(v) for k, v in sort.items() if isinstance(v, str)}
    if ui.get("bottom_bar") in ("auto", "always", "never"):
        out["bottom_bar"] = ui["bottom_bar"]
    return out


# ----------------------------------------------------------------------------------------------- pins
def is_pinned(ui: dict, playlist_id: str) -> bool:
    return playlist_id in ui["pinned"]


def set_pinned(ui: dict, playlist_id: str, pinned: bool) -> None:
    if pinned and playlist_id not in ui["pinned"]:
        ui["pinned"].append(playlist_id)
    elif not pinned and playlist_id in ui["pinned"]:
        ui["pinned"].remove(playlist_id)


# --------------------------------------------------------------------------------------------- folders
def folder(ui: dict, folder_id: str) -> Optional[dict]:
    return next((f for f in ui["folders"] if f["id"] == folder_id), None)


def folder_of(ui: dict, playlist_id: str) -> Optional[dict]:
    return next((f for f in ui["folders"] if playlist_id in f["playlists"]), None)


def new_folder(ui: dict, name: str, playlist_id: str = "") -> Optional[dict]:
    name = clean_name(name)
    if not name:
        return None
    f = {"id": secrets.token_hex(4), "name": name, "open": True, "playlists": []}
    ui["folders"].append(f)
    if playlist_id:
        move_to_folder(ui, playlist_id, f["id"])
    return f


def rename_folder(ui: dict, folder_id: str, name: str) -> bool:
    f, name = folder(ui, folder_id), clean_name(name)
    if f is None or not name:
        return False
    f["name"] = name
    return True


def delete_folder(ui: dict, folder_id: str) -> None:
    """The playlists in it go back to the main list; nothing is deleted on Spotify."""
    ui["folders"] = [f for f in ui["folders"] if f["id"] != folder_id]


def move_to_folder(ui: dict, playlist_id: str, folder_id: Optional[str]) -> None:
    for f in ui["folders"]:
        if playlist_id in f["playlists"]:
            f["playlists"].remove(playlist_id)
    target = folder(ui, folder_id) if folder_id else None
    if target is not None:
        target["playlists"].append(playlist_id)


def set_open(ui: dict, folder_id: str, is_open: bool) -> None:
    f = folder(ui, folder_id)
    if f is not None:
        f["open"] = is_open


# --------------------------------------------------------------------------------------------- layout
@dataclass
class Layout:
    pinned: list = field(default_factory=list)                 # playlists
    folders: list = field(default_factory=list)                # [(folder dict, [playlists])]
    rest: list = field(default_factory=list)                   # playlists in no folder


def layout(ui: dict, playlists: Sequence) -> Layout:
    """Split Spotify's playlist list (objects with an `id`) into what the sidebar shows, in order."""
    by_id = {p.id: p for p in playlists}
    pinned = [by_id[i] for i in ui["pinned"] if i in by_id]
    pinned_ids = {p.id for p in pinned}
    out = Layout(pinned=pinned)
    in_folder: set[str] = set()
    for f in ui["folders"]:
        members = [p for p in playlists if p.id in f["playlists"] and p.id not in pinned_ids]
        in_folder.update(f["playlists"])
        out.folders.append((f, members))
    out.rest = [p for p in playlists if p.id not in pinned_ids and p.id not in in_folder]
    return out
