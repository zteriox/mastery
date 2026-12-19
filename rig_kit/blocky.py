# SPDX-License-Identifier: GPL-3.0-or-later
"""Blocky look: an R6 rig's own body parts made sharp-edged blocks, like Roblox's old parts.

A Cast modifier (cuboid, all the way) on each body-part mesh (Torso, arms, legs) pulls its rounded edges out to a box.
The meshes stay the rig's own, with their clothes, textures and materials; turning the look off takes the modifier off
again. The head keeps its shape (its face), and hair, hats and other accessories don't change. Exports leave the
modifier out: what goes to Roblox is the rig as it is.
"""
import re

import bpy

from . import body, controls

MOD = "Mastery Blocky"           # the modifier's name: how it is found again
OLD_BLOCK, OLD_HIDDEN = "rigkit_blocky", "rk_blocky_hidden"   # 0.17.1-0.17.2: coloured blocks over hidden meshes
PARTS = ("Torso", "Left Arm", "Right Arm", "Left Leg", "Right Leg")


def _part_meshes(obj, scene):
    """The meshes that show the rig's body parts: named for a part (a Roblox rig's own, also those of a rig that
    copies it). Hair, a backpack or the head are not."""
    from . import rigs
    return [member for member in rigs.members(obj, scene, weapons=False) if member.type == 'MESH' and _part_name(member.name) in PARTS]


def _part_name(name):
    """'Left Arm.003', 'R6.model/Left Arm.Part' -> 'Left Arm'"""
    name = re.sub(r"\.\d+$", "", name.rsplit("/", 1)[-1])
    return re.sub(r"\.Part$", "", name)


def _old_blocks(obj):
    return [o for o in bpy.data.objects if o.get(OLD_BLOCK) == obj.name]


def old_blocks_away(obj):
    """The coloured blocks 0.17.1 put over a rig, gone, and the meshes they hid shown again."""
    for o in _old_blocks(obj):
        data = o.data
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.curves).remove(data)
    for collection in [c for c in bpy.data.collections if c.get(OLD_BLOCK) == obj.name]:
        bpy.data.collections.remove(collection)
    for name in obj.get(OLD_HIDDEN, "").split(","):
        mesh = bpy.data.objects.get(name)
        if mesh is not None:
            mesh.hide_set(False)
    if OLD_HIDDEN in obj:
        del obj[OLD_HIDDEN]


def is_on(obj, scene=None):
    if obj is None:
        return False
    return bool(_old_blocks(obj)) or any(MOD in mesh.modifiers for mesh in _part_meshes(obj, scene or bpy.context.scene))


def blocky_on(obj, context):
    """-> how many meshes got blocky"""
    made = 0
    for mesh in _part_meshes(obj, context.scene):
        if MOD in mesh.modifiers:
            continue
        cast = mesh.modifiers.new(MOD, 'CAST')
        cast.cast_type, cast.factor, cast.use_radius_as_size = 'CUBOID', 1.0, False
        cast.use_x = cast.use_y = cast.use_z = True
        made += 1
    return made


def blocky_off(obj, context):
    for mesh in _part_meshes(obj, context.scene):
        modifier = mesh.modifiers.get(MOD)
        if modifier is not None:
            mesh.modifiers.remove(modifier)


def strip(obj):
    """Take the look off a copy that is being exported."""
    modifier = obj.modifiers.get(MOD) if hasattr(obj, "modifiers") else None
    if modifier is not None:
        obj.modifiers.remove(modifier)


class RIGKIT_OT_blocky(bpy.types.Operator):
    """Make the rig's own body parts sharp-edged blocks, clothes and all. Again: back to their own shape"""
    bl_idname = "rig_kit.blocky"
    bl_label = "Blocky Look"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return body.is_r6(controls.rig_of(context))

    def execute(self, context):
        obj = controls.rig_of(context)
        if _old_blocks(obj):
            old_blocks_away(obj)
            self.report({'INFO'}, "%s has its own meshes again" % obj.name)
        elif is_on(obj, context.scene):
            blocky_off(obj, context)
            self.report({'INFO'}, "%s has its own shape again" % obj.name)
        else:
            made = blocky_on(obj, context)
            if not made:
                self.report({'INFO'}, "%s has no body-part meshes to make blocky" % obj.name)
                return {'CANCELLED'}
            self.report({'INFO'}, "%d parts of %s made blocky" % (made, obj.name))
        return {'FINISHED'}


CLASSES = (RIGKIT_OT_blocky,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
