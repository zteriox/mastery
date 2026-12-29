# SPDX-License-Identifier: GPL-3.0-or-later
"""Mastery's settings in a file of their own, so an update never resets them (zter, 2026-12-22).

Blender throws an add-on's preferences away when it is removed or turned off, which is how many people update. The file
is mastery/settings.json in Blender's config folder: every change goes there too, and turning Mastery on reads it back.

The tools' own switches and numbers are in there as well, under "tools". They live on the scene or the window, so each new
file had them as they come (the pivots were on again every time)."""
import json
import os

import bpy
from bpy.app.handlers import persistent

NAMES = ("hud_theme", "hud_scale", "hud_keys", "hud_card_w", "hud_x", "hud_y", "hud_side", "hud_folded", "hud_pick", "hud_pages",
         "roblox_content_path", "clips_dir", "poses_dir", "rigs_dir", "references_dir", "eases")
# (where, its settings): what a tool is set to, not what it is doing (onion skin on, a frame range, a page)
TOOLS = (("scene.bone_pivots", ("enabled", "show_markers")),
         ("scene.rigkit_onion", ("mode", "before", "after", "step", "look", "opacity", "selected_keys", "in_front", "show_playback", "color_before", "color_after", "color_pin")),
         ("window_manager.rigkit_keys", ("selected", "bump", "exact", "soften", "overshoot", "optimize", "every", "keep")),
         ("window_manager.rigkit_ease", ("live", "where")),
         ("window_manager.rigkit_flow", ("frames", "through", "drift")),
         ("window_manager.rigkit_drag", ("behind", "past", "most")),
         ("window_manager", ("rigkit_pose_selected", "rigkit_pose_deep", "rigkit_pose_live", "rigkit_hand_side", "rigkit_paste", "rigkit_paste_fps",
                             "auto_update_active", "auto_update_timer_interval", "update_mode", "generic_offest_active", "handle_type", "show_all_handles",
                             "mpp_frame_step", "mpp_point", "mpp_skip_meshes", "mpp_show_paths", "mpp_display_type", "mpp_frames_before", "mpp_frames_after",
                             "mpp_show_frame_numbers", "mpp_show_keyframes", "mpp_keys_all", "mpp_show_keyframe_numbers", "mpp_show_lines", "mpp_show_dots",
                             "mpp_line_width", "mpp_in_front", "mpp_speed_colors", "mpp_use_custom_color", "mpp_color", "mpp_color_post",
                             "mpp_onion_form", "mpp_onion_dot_size", "mpp_onion_range", "mpp_onion_before", "mpp_onion_after", "mpp_onion_follow",
                             "mpp_onion_selected", "mpp_onion_opacity", "mpp_onion_in_front", "mpp_onion_color_before", "mpp_onion_color_after")))
EVERY = 1.0   # seconds between two looks at them
_STATE = {"reading": False, "had": {}, "scene": None, "tools": {}}   # had: what this Blender last read or wrote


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
        now = {name: getattr(preferences, name) for name in NAMES}
        # only what changed here: another open Blender may have written the rest
        out_now = {**now, **_on_disk(), **{name: value for name, value in now.items() if _STATE["had"].get(name) != value}}
        _store(out_now)
        _STATE["had"] = now
    except OSError as error:
        print("Mastery: the settings could not be saved:", error)


def _store(settings):
    place = path()
    os.makedirs(os.path.dirname(place), exist_ok=True)
    with open(place + ".new", "w", encoding="utf-8") as out:
        json.dump(settings, out, indent=1)
    os.replace(place + ".new", place)   # whole or not at all


def _tools():
    """(its name in the file, whose it is, the setting) of every tool's setting there is"""
    for where, names in TOOLS:
        owner = bpy.context
        for part in where.split("."):
            owner = getattr(owner, part, None)
        for name in names if owner is not None else ():
            if name in owner.bl_rna.properties:
                yield where.rsplit(".", 1)[-1] + "." + name, owner, name


def _value(owner, name):
    value = getattr(owner, name)
    return value if isinstance(value, (bool, int, float, str)) else [round(part, 5) for part in value]


def give_tools():
    """The tools get the settings they were left with."""
    kept = _on_disk().get("tools")
    kept = kept if isinstance(kept, dict) else {}
    for key, owner, name in _tools():
        try:
            if key in kept and _value(owner, name) != kept[key]:
                setattr(owner, name, kept[key])
        except (TypeError, ValueError):   # a choice this version doesn't have
            print("Mastery: the saved %s is not one this version knows" % key)
    _STATE["scene"], _STATE["tools"] = bpy.context.scene, {key: _value(owner, name) for key, owner, name in _tools()}


def look_at_tools():
    """Keep what was changed since the last look. Another scene or file gets the settings instead of changing them."""
    scene = bpy.context.scene
    if scene is None:
        return
    if _STATE["scene"] != scene:
        give_tools()
        return
    now = {key: _value(owner, name) for key, owner, name in _tools()}
    new = {key: value for key, value in now.items() if _STATE["tools"].get(key) != value}
    if not new:
        return
    _STATE["tools"] = now
    settings = _on_disk()
    settings["tools"] = {**(settings["tools"] if isinstance(settings.get("tools"), dict) else {}), **new}
    try:
        _store(settings)
    except OSError as error:
        print("Mastery: the settings could not be saved:", error)


def _tick():
    try:
        look_at_tools()
    except (AttributeError, ReferenceError, RuntimeError):   # in the middle of a file being opened
        _STATE["scene"] = None
    return EVERY


@persistent
def _before_load(*_args):
    if _STATE["scene"] is not None:
        _tick()
    _STATE["scene"] = None


@persistent
def _on_load(*_args):
    give_tools()


def start():
    """Once every tool is there"""
    bpy.app.handlers.load_pre.append(_before_load)
    bpy.app.handlers.load_post.append(_on_load)
    _STATE["scene"] = None
    if not bpy.app.background:
        bpy.app.timers.register(_tick, first_interval=0.1, persistent=True)   # (turning an add-on on may not touch the scene)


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
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for handlers, own in ((bpy.app.handlers.load_pre, _before_load), (bpy.app.handlers.load_post, _on_load)):
        if own in handlers:
            handlers.remove(own)
    if _STATE["scene"] is not None:
        _tick()
    if bpy.app.timers.is_registered(write):
        bpy.app.timers.unregister(write)
    write()
