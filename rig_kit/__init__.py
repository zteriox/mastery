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
    "version": (0, 19, 2),
    "blender": (5, 0, 0),
    "location": "3D Viewport > HUD (bottom), Sidebar > Mastery",
    "description": "Animation tools for Roblox rigs in one HUD: FK / IK controls, bone collections, pivots, dynamic parents, pose tools, motion paths, onion skin, key tools, animation checks, a cutscene camera rig that aims at a face, a clip library, rig presets, reference video, Roblox import / export and Studio sync",
    "category": "Animation",
}

if "hud" in locals():
    import importlib
    logo = importlib.reload(logo)
    dock_icons = importlib.reload(dock_icons)
    hud = importlib.reload(hud)
    bones = importlib.reload(bones)
    pivot = importlib.reload(pivot)
    parent = importlib.reload(parent)
    shared = importlib.reload(shared)
    path_curves = importlib.reload(path_curves)
    path_ghosts = importlib.reload(path_ghosts)
    path_handles = importlib.reload(path_handles)
    paths = importlib.reload(paths)
    onion = importlib.reload(onion)
    curves = importlib.reload(curves)
    leg_ik = importlib.reload(leg_ik)
    fk_handles = importlib.reload(fk_handles)
    switching = importlib.reload(switching)
    controls = importlib.reload(controls)
    body = importlib.reload(body)
    posing = importlib.reload(posing)
    check = importlib.reload(check)
    keys = importlib.reload(keys)
    rigs = importlib.reload(rigs)
    library = importlib.reload(library)
    roblox_fbx = importlib.reload(roblox_fbx)
    roblox_hud = importlib.reload(roblox_hud)
    blocky = importlib.reload(blocky)
    export_place = importlib.reload(export_place)
    camera = importlib.reload(camera)
else:
    from . import logo, dock_icons, shared, hud, bones, pivot, parent, path_curves, path_ghosts, path_handles, paths, onion, curves, leg_ik, fk_handles, switching, controls, body, posing, check, keys, rigs, library, roblox_fbx, roblox_hud, blocky, export_place, camera

import bpy

MODULES = (logo, hud, controls, blocky, bones, pivot, parent, posing, paths, onion, keys, rigs, library, check, roblox_fbx, roblox_hud, export_place, camera)


class RigKitPreferences(bpy.types.AddonPreferences):
    bl_idname = __name__

    # Roblox (RBXMonkey) looks this up by walking up its package name to this add-on
    roblox_content_path: bpy.props.StringProperty(
        name="Roblox Content Folder",
        description=("Path to Roblox's 'content' folder (or a version / Versions folder containing it). Used for "
                     "built-in meshes, fonts and clothing guides. Leave empty to find it from the Roblox Studio "
                     "install, or press Auto-Detect"),
        subtype='DIR_PATH', default="")

    hud_theme: bpy.props.EnumProperty(name="HUD Colour", items=hud.THEME_ITEMS, default='GRAY',
                                      update=lambda self, context: hud.apply_theme(self.hud_theme))
    hud_card_w: bpy.props.FloatProperty(default=0.0, min=0.0, options={'HIDDEN'})   # how wide a corner made the cards (hud.py)
    hud_x: bpy.props.FloatProperty(default=0.0, options={'HIDDEN'})   # where the dock was left (hud.py), for next time
    hud_y: bpy.props.FloatProperty(default=0.0, options={'HIDDEN'})
    hud_side: bpy.props.StringProperty(default="", options={'HIDDEN'})
    hud_folded: bpy.props.BoolProperty(default=False, options={'HIDDEN'})   # the dock folded to one tool (hud.py)
    hud_pick: bpy.props.StringProperty(default="", options={'HIDDEN'})      # …which one

    clips_dir: bpy.props.StringProperty(name="Clips Folder", subtype='DIR_PATH', default="",
                                        description="Where the Library saves clips. Empty: Documents/Mastery/Clips")
    rigs_dir: bpy.props.StringProperty(name="Rigs Folder", subtype='DIR_PATH', default="",
                                       description="Where the Library saves rig presets. Empty: Documents/Mastery/Rigs")
    references_dir: bpy.props.StringProperty(name="References Folder", subtype='DIR_PATH', default="",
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
        box.label(text="Library", icon='ASSET_MANAGER')
        box.prop(self, "clips_dir")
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
    for m in MODULES:
        m.register()
    hud.add_draw_handler()  # last, so the HUD draws over every feature's overlay


def unregister():
    hud.remove_draw_handler()
    for m in reversed(MODULES):
        m.unregister()
    bpy.utils.unregister_class(RigKitPreferences)
