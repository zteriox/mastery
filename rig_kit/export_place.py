# SPDX-License-Identifier: GPL-3.0-or-later
"""Export in place: the animation as if the rig's master control stood at the origin.

A rig placed in a scene by its master (zter's cutscenes: Master moved and turned on frame 0) would reach Roblox with that
placement in its root joint. Putting the master back at 0,0,0 by hand breaks the head: a bone that doesn't inherit
rotation ignores the master's turn, so its keys were posed facing the turned world.

While an export reads the rig (at_origin), the rig plays a copy of its action on which the master is undone by its
placement on the first exported frame, and each bone the master carries that doesn't inherit rotation is turned back by
the same amount. Everything keeps its pose relative to the body, any motion of the master after that frame stays, and
the rig's own action is never changed.
"""
import contextlib

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import curves, switching

PROP = "rk_export_in_place"


def master_of(obj):
    """The bone that carries the rig around, if it has one: what its legs or torso follow besides the torso."""
    from .controls import _master_of
    try:
        name = _master_of(obj)
    except KeyError:   # not an R6 rig
        return None
    return obj.pose.bones.get(name) if name else None


def is_on(obj):
    return obj is not None and bool(obj.get(PROP)) and master_of(obj) is not None


def _carried(obj, pose_bone, master):
    """Whether the master moves this bone, through its parents or a Child Of."""
    for bone in [pose_bone] + list(pose_bone.parent_recursive):
        if bone == master:
            return True
        if any(constraint.type == 'CHILD_OF' and constraint.target == obj and constraint.subtarget == master.name
               and constraint.influence > 0 and not constraint.mute for constraint in bone.constraints):
            return True
    return False


def _turned_back(obj, master):
    """The bones the master carries that don't take its turn: they need turning back by hand."""
    sometimes = switching.head_ever_free(obj)
    return [pose_bone for pose_bone in obj.pose.bones if pose_bone != master and (not pose_bone.bone.use_inherit_rotation or pose_bone.name == sometimes)
            and pose_bone.parent is not None and _carried(obj, pose_bone.parent, master)]


def _rotation_path(pose_bone):
    mode = pose_bone.rotation_mode
    return ("rotation_quaternion", 4) if mode == 'QUATERNION' else ("rotation_axis_angle", 4) if mode == 'AXIS_ANGLE' else ("rotation_euler", 3)


def _channel(channelbag, pose_bone, path, index, default):
    fcurve = channelbag.fcurves.find(pose_bone.path_from_id(path), index=index) if channelbag is not None else None
    return (lambda frame: fcurve.evaluate(frame)) if fcurve is not None and len(fcurve.keyframe_points) and not fcurve.mute else (lambda frame: default)


def _basis_reader(channelbag, pose_bone):
    """frame -> the bone's basis matrix, from its keys (or its pose where a channel has none)."""
    path, count = _rotation_path(pose_bone)
    current = list(getattr(pose_bone, path))
    loc = [_channel(channelbag, pose_bone, "location", i, pose_bone.location[i]) for i in range(3)]
    rot = [_channel(channelbag, pose_bone, path, i, current[i]) for i in range(count)]
    scale = [_channel(channelbag, pose_bone, "scale", i, pose_bone.scale[i]) for i in range(3)]
    mode = pose_bone.rotation_mode

    def read(frame):
        values = [channel(frame) for channel in rot]
        if mode == 'QUATERNION':
            quaternion = Quaternion(values).normalized()
        elif mode == 'AXIS_ANGLE':
            quaternion = Quaternion(Vector(values[1:]), values[0])
        else:
            quaternion = Euler(values, mode).to_quaternion()
        return Matrix.LocRotScale(Vector([channel(frame) for channel in loc]), quaternion, Vector([channel(frame) for channel in scale]))
    return read


def _write(channelbag, pose_bone, frames, bases, with_location):
    """Key these bases on every frame, in place of the bone's own keys (on the copy)."""
    path, count = _rotation_path(pose_bone)
    paths = ([("location", 3)] if with_location else []) + [(path, count)]
    for data_path, size in paths:
        for index in range(size):
            fcurve = channelbag.fcurves.find(pose_bone.path_from_id(data_path), index=index)
            if fcurve is not None:
                channelbag.fcurves.remove(fcurve)
    last = None
    columns = {(data_path, index): [] for data_path, size in paths for index in range(size)}
    for basis in bases:
        location, quaternion, _ = basis.decompose()
        if last is not None and quaternion.dot(last) < 0:
            quaternion.negate()   # the same turn, the short way round from the frame before
        last = quaternion
        if path == "rotation_quaternion":
            rotation = list(quaternion)
        elif path == "rotation_axis_angle":
            axis, angle = quaternion.to_axis_angle()
            rotation = [angle, *axis]
        else:
            rotation = list(quaternion.to_euler(pose_bone.rotation_mode))
        for index in range(count):
            columns[(path, index)].append(rotation[index])
        if with_location:
            for index in range(3):
                columns[("location", index)].append(location[index])
    for (data_path, index), values in columns.items():
        fcurve = curves.ensure_fcurve(pose_bone.id_data, pose_bone.path_from_id(data_path), index, pose_bone.name)
        fcurve.keyframe_points.add(len(frames))
        flat = [number for pair in zip(frames, values) for number in pair]
        fcurve.keyframe_points.foreach_set("co", flat)
        fcurve.keyframe_points.foreach_set("interpolation", [bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value] * len(frames))
        fcurve.update()


@contextlib.contextmanager
def at_origin(obj, frames=None):
    """The rig in place for as long as the block runs, if its Export in place is on. frames: what the export reads
    (the scene's range by default). Yields whether it was put in place."""
    if not is_on(obj) or obj.animation_data is None or obj.animation_data.action is None:
        yield False
        return
    scene = bpy.context.scene
    frames = list(frames) if frames is not None else list(range(scene.frame_start, scene.frame_end + 1))
    master = master_of(obj)
    anim = obj.animation_data
    action, slot = anim.action, anim.action_slot_handle
    copy = action.copy()
    anim.action = copy
    anim.action_slot_handle = slot
    was = {pose_bone.name: pose_bone.matrix_basis.copy() for pose_bone in obj.pose.bones}
    try:
        channelbag = curves.channelbag(obj, create=True)
        rest = master.bone.matrix_local
        master_basis = _basis_reader(channelbag, master)
        placed = rest @ master_basis(frames[0]) @ rest.inverted()   # armature space: where the master put the rig
        undo = placed.inverted()
        turn_back = undo.to_quaternion()
        bones = _turned_back(obj, master)
        readers = {pose_bone.name: _basis_reader(channelbag, pose_bone) for pose_bone in bones}
        # the master: its placement taken off, what it does after that stays
        _write(channelbag, master, frames, [rest.inverted() @ undo @ rest @ master_basis(frame) for frame in frames], True)
        for pose_bone in bones:
            own = pose_bone.bone.matrix_local.to_quaternion()
            turn = (own.inverted() @ turn_back @ own).to_matrix().to_4x4()
            read = readers[pose_bone.name]
            bases = []
            for frame in frames:
                basis = read(frame)
                location, rotation, scale = basis.decompose()
                if not switching.head_free_at(obj, pose_bone.name, frame):   # (a head switched mid-clip takes the turn here)
                    bases.append(basis)
                    continue
                bases.append(Matrix.LocRotScale(location, (turn @ rotation.to_matrix().to_4x4()).to_quaternion(), scale))
            _write(channelbag, pose_bone, frames, bases, False)
        obj.update_tag()
        yield True
    finally:
        anim.action = action
        anim.action_slot_handle = slot
        bpy.data.actions.remove(copy)
        for name, basis in was.items():
            pose_bone = obj.pose.bones.get(name)
            if pose_bone is not None:
                pose_bone.matrix_basis = basis
        obj.update_tag()


class RIGKIT_OT_export_in_place(bpy.types.Operator):
    """Export this rig as if its master stood at 0,0,0, facing forward: where you placed it in the scene stays out of
    the animation, and the head keeps its turn. Your keys don't change"""
    bl_idname = "rig_kit.export_in_place"
    bl_label = "Export in Place"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        from .controls import rig_of
        return master_of(rig_of(context)) is not None if rig_of(context) is not None else False

    def execute(self, context):
        from .controls import rig_of
        obj = rig_of(context)
        obj[PROP] = not bool(obj.get(PROP))
        from . import hud
        hud.tag_redraw()
        return {'FINISHED'}


def register():
    bpy.utils.register_class(RIGKIT_OT_export_in_place)


def unregister():
    bpy.utils.unregister_class(RIGKIT_OT_export_in_place)
