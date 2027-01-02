# SPDX-License-Identifier: GPL-3.0-or-later
"""Mastery (Rig Kit until 0.11): zter's all-in-one animation add-on for Roblox rigs in Blender.

One package, one module per feature, sharing one viewport HUD (hud.py). Feature modules register their own panel
on the HUD's dock, in three groups: posing (Rig Controls, Bone Collections, Pivot (was Bone Pivot Presets 1.3),
Dynamic Parent (rewritten from Dynamic Parent 2.1), Pose), animating (Motion Paths (Motion Path Pro 3.2's engine), Onion
Skin, Keys, Library, Check) and Roblox (RBXMonkey 3.0.1 by Cautioned, in rig_kit/roblox). Rig Controls, Keys and Library
follow the Roblox Blender Link add-on.
Ids still say rig_kit / RigKit: saved files, keymaps and welds made before the new name hold on to them.
GPL-3 because parts are adapted from GPL-3 add-ons (Motion Path Pro, Dynamic Parent, RBXMonkey).
Everyone whose work is in here, and where: credits.py.
"""
bl_info = {
    "name": "Mastery",
    "author": "zter",
    "version": (0, 25, 3),
    "blender": (4, 0, 0),
    "location": "3D Viewport > HUD (bottom), Sidebar > Mastery",
    "description": "Animation tools for Roblox rigs in one HUD: FK / IK controls, bone collections, pivots, dynamic parents, pose tools, motion paths, onion skin, key tools, animation checks, a cutscene camera rig that aims at a face, a clip library, rig presets, reference video, Roblox import / export and Studio sync",
    "category": "Animation",
}

import importlib
import sys

# In the order they are read again when an update is installed over a running Mastery. One that is new in that update has
# not been read yet: it is imported (reloading it by name was an error, and Mastery didn't turn on)
_FILES = ("older", "keep", "logo", "dock_icons", "hud", "bones", "pivot", "parent", "shared", "path_curves", "path_ghosts",
          "path_handles", "paths", "onion", "curves", "noise", "leg_ik", "fk_handles", "switching", "controls", "body",
          "posing", "incoming", "check", "keys", "ease", "flow", "drag", "pins", "layers", "clips", "events", "rigs", "matching", "to_r15", "library", "shelf", "roblox_fbx", "split_sides", "roblox_hud", "blocky", "hands", "dress", "export_place", "hands_send",
          "camera", "camera_send", "shake", "limb_shake", "driver", "driver_send", "missing_parts", "shortcuts")
# Every other file (the whole Roblox part, and what is only imported when it is needed) is forgotten first, so it is read
# from the new version too. It used to stay the old one until Blender was restarted, under the new version's number.
for _name in [name for name in sys.modules if name.startswith(__name__ + ".")]:
    _file = _name[len(__name__) + 1:]
    if _file not in _FILES:
        del sys.modules[_name]
        globals().pop(_file, None)
for _file in _FILES:
    if _file in globals():
        globals()[_file] = importlib.reload(globals()[_file])
    else:
        globals()[_file] = importlib.import_module("." + _file, __name__)

import bpy

MODULES = (older, logo, hud, controls, blocky, bones, pivot, parent, posing, paths, onion, keys, ease, flow, drag, pins, layers, clips, rigs, matching, to_r15, library, shelf, hands, dress, check, events, roblox_fbx, split_sides, roblox_hud, export_place, camera, camera_send, shake, limb_shake, driver, driver_send, missing_parts, shortcuts)


def _theme_changed(self, context):
    hud.apply_theme(self.hud_theme)
    keep.changed(self, context)


class RigKitPreferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    # Roblox (RBXMonkey) looks this up by walking up its package name to this add-on
    roblox_content_path: bpy.props.StringProperty(
        name="Roblox Content Folder",
        description=("Path to Roblox's 'content' folder (or a version / Versions folder containing it). Used for "
                     "built-in meshes, fonts and clothing guides. Leave empty to find it from the Roblox Studio "
                     "install, or press Auto-Detect"),
        subtype='DIR_PATH', default="", update=keep.changed)

    hud_theme: bpy.props.EnumProperty(name="HUD Colour", items=hud.THEME_ITEMS, default='GRAY',
                                      update=_theme_changed)
    # 0: never set in this version, so the size of the running window is taken over (hud.py)
    hud_scale: bpy.props.FloatProperty(default=0.0, options={'HIDDEN'}, update=keep.changed)
    hud_card_w: bpy.props.FloatProperty(default=0.0, min=0.0, options={'HIDDEN'}, update=keep.changed)   # how wide a corner made the cards (hud.py)
    hud_x: bpy.props.FloatProperty(default=0.0, options={'HIDDEN'}, update=keep.changed)   # where the dock was left (hud.py), for next time
    hud_y: bpy.props.FloatProperty(default=0.0, options={'HIDDEN'}, update=keep.changed)
    hud_side: bpy.props.StringProperty(default="", options={'HIDDEN'}, update=keep.changed)
    hud_folded: bpy.props.BoolProperty(default=False, options={'HIDDEN'}, update=keep.changed)   # the dock folded to one tool (hud.py)
    hud_pick: bpy.props.StringProperty(default="", options={'HIDDEN'}, update=keep.changed)      # …which one
    hud_pages: bpy.props.StringProperty(default="", options={'HIDDEN'}, update=keep.changed)     # the last tool used on each tile
    hud_keys: bpy.props.StringProperty(default="", options={'HIDDEN'}, update=keep.changed)      # each tool's shortcut (shortcuts.py)

    eases: bpy.props.StringProperty(default="", options={'HIDDEN'}, update=keep.changed)         # your own eases (ease.py)

    clips_dir: bpy.props.StringProperty(name="Clips Folder", subtype='DIR_PATH', default="", update=keep.changed,
                                        description="Where the Library saves clips. Empty: Documents/Mastery/Clips")
    poses_dir: bpy.props.StringProperty(name="Poses Folder", subtype='DIR_PATH', default="", update=keep.changed,
                                        description="Where the Pose shelf saves poses. Empty: Documents/Mastery/Poses")
    rigs_dir: bpy.props.StringProperty(name="Rigs Folder", subtype='DIR_PATH', default="", update=keep.changed,
                                       description="Where the Library saves rig presets. Empty: Documents/Mastery/Rigs")
    references_dir: bpy.props.StringProperty(name="References Folder", subtype='DIR_PATH', default="", update=keep.changed,
                                             description="Videos the Library's Shuffle picks from. Empty: Documents/Mastery/References")

    def draw(self, context):
        row = self.layout.row()
        row.alignment = 'LEFT'
        row.template_icon(icon_value=logo.icon("big"), scale=3.0)
        col = row.column(align=True)
        col.separator(factor=2.0)
        col.label(text="Mastery " + ".".join(map(str, bl_info["version"])))
        col.label(text="by " + bl_info["author"])
        box = self.layout.box()
        box.label(text="HUD", icon='COLOR')
        box.row().prop(self, "hud_theme", expand=True)
        box = self.layout.box()
        box.label(text="Shortcuts", icon='KEYINGSET')
        shortcuts.draw(box)
        box = self.layout.box()
        box.label(text="Library", icon='ASSET_MANAGER')
        box.prop(self, "clips_dir")
        box.prop(self, "poses_dir")
        box.prop(self, "rigs_dir")
        box.prop(self, "references_dir")
        box = self.layout.box()
        box.label(text="Pivot", icon='PIVOT_CURSOR')
        try:
            pivot.draw_prefs(box, context)
        except Exception:
            pass
        box = self.layout.box()
        box.label(text="Roblox", icon='EXPORT')
        try:
            from .roblox import RbxAnimationsPreferences
            RbxAnimationsPreferences.draw_into(self, box)
        except Exception:
            box.prop(self, "roblox_content_path")
        box = self.layout.box()
        box.label(text="Credits", icon='COMMUNITY')
        from . import credits
        credits.draw(box)


def register():
    bpy.utils.register_class(RigKitPreferences)
    keep.read()
    for m in MODULES:
        m.register()
    hud.add_draw_handler()  # last, so the HUD draws over every feature's overlay
    keep.changed(None, None)   # the first time there is no file yet
    keep.start()


def unregister():
    keep.close()
    hud.remove_draw_handler()
    for m in reversed(MODULES):
        m.unregister()
    bpy.utils.unregister_class(RigKitPreferences)
