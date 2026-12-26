# SPDX-License-Identifier: GPL-3.0-or-later
"""Mastery's settings in a file of their own, so an update never resets them (zter, 2026-12-22).

Blender throws an add-on's preferences away when it is removed or turned off, which is how many people update. The file
is mastery/settings.json in Blender's config folder: every change goes there too, and turning Mastery on reads it back."""
import json
import os

import bpy

NAMES = ("hud_theme", "hud_scale", "hud_keys", "hud_card_w", "hud_x", "hud_y", "hud_side", "hud_folded", "hud_pick", "hud_pages",
         "roblox_content_path", "clips_dir", "poses_dir", "rigs_dir", "references_dir", "eases")
_STATE = {"reading": False, "had": {}}   # had: what this Blender last read or wrote


def _prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon is not None else None


def path():
    return os.path.join(bpy.utils.user_resource('CONFIG', path="mastery"), "settings.json")


def changed(_self, _context):
    """A setting changed: write them all in a moment (a dragged slider changes many times a second)."""
    if _STATE["reading"]:
        return
    if bpy.app.background:
        write()
    elif not bpy.app.timers.is_registered(write):
        bpy.app.timers.register(write, first_interval=0.5, persistent=True)


def write():
    preferences = _prefs()
    if preferences is None:
        return
    try:
        place, now = path(), {name: getattr(preferences, name) for name in NAMES}
        os.makedirs(os.path.dirname(place), exist_ok=True)
        # only what changed here: another open Blender may have written the rest
        out_now = {**now, **_on_disk(), **{name: value for name, value in now.items() if _STATE["had"].get(name) != value}}
        with open(place + ".new", "w", encoding="utf-8") as out:
            json.dump(out_now, out, indent=1)
        os.replace(place + ".new", place)   # whole or not at all
        _STATE["had"] = now
    except OSError as error:
        print("Mastery: the settings could not be saved:", error)


def _on_disk():
    try:
        with open(path(), encoding="utf-8") as kept:
            return dict(json.load(kept))
    except (OSError, ValueError, TypeError):
        return {}


def read():
    """Before anything of Mastery's looks at the preferences."""
    preferences = _prefs()
    if preferences is None or not os.path.isfile(path()):
        return
    try:
        with open(path(), encoding="utf-8") as kept:
            found = dict(json.load(kept))
    except (OSError, ValueError, TypeError) as error:
        print("Mastery: the saved settings could not be read:", error)
        return
    _STATE["reading"] = True
    try:
        for name in NAMES:
            try:
                if name in found and getattr(preferences, name) != found[name]:
                    setattr(preferences, name, found[name])
            except (TypeError, ValueError):   # a theme this version doesn't have
                print("Mastery: the saved %s is not one this version knows" % name)
    finally:
        _STATE["reading"] = False
        _STATE["had"] = {name: getattr(preferences, name) for name in NAMES}


def close():
    if bpy.app.timers.is_registered(write):
        bpy.app.timers.unregister(write)
    write()
