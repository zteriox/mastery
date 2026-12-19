# SPDX-License-Identifier: GPL-3.0-or-later
"""Parent: switch what a bone or object follows over time (Dynamic Parent, folded into Mastery).

How it works (same idea and same "DP_" constraint names as Roman Volodin's Dynamic Parent 2.1, GPL, so switches
made with that add-on are read here):
- Parent here: keys the child's transform, adds a Child Of constraint to the parent with its inverse set so the
  child doesn't move, and keys the constraint's influence 0 on the frame before and 1 on this frame. If another
  DP_ constraint is in charge here, it is turned off first (Unparent here).
- Unparent here: keys influence 1 on the frame before and 0 on this frame, and keys the child where it is now,
  so it stays put and is free from this frame on.
- Clear: removes this child's DP_ constraints, their influence curves, and the child's own keys on the switch
  frames (they were made by Parent / Unparent). Other bones' keys are left alone.
- Bake: keys the child's visual transform on every frame of the scene range, then clears as above.
Fixed from Dynamic Parent 2.1: Clear deleted every bone's keys on the switch frames and left bones' influence
curves behind; Clear read the action's first slot instead of the assigned one and failed without animation;
axis-angle bones weren't keyed (typo); Bake also keyed the parent bone when it was selected.
"""
import bpy
from bpy_extras import anim_utils

from . import dock_icons, hud, shared

PREFIX = "DP_"


# ---------------------------------------------------------------- who is the child, who is the parent

def child_of(context):
    """(object, owner): owner is the active pose bone in Pose Mode, else the active object."""
    obj = context.active_object
    if obj is None:
        return None, None
    if obj.mode == 'POSE':
        pose_bone = context.active_pose_bone
        return (obj, pose_bone) if pose_bone is not None else (obj, None)
    if obj.mode == 'OBJECT':
        return obj, obj
    return obj, None


def parent_of(context, obj, owner):
    """(target object, bone name or "") the child would follow: another selected bone of the same rig, else another
    selected object (an armature means its active bone)."""
    if owner is None:
        return None, ""
    if isinstance(owner, bpy.types.PoseBone):
        others = [pose_bone for pose_bone in obj.pose.bones if pose_bone.select and pose_bone != owner]
        if others:
            return obj, others[0].name
    for other in context.selected_objects:
        if other == obj:
            continue
        if other.type == 'ARMATURE':
            active_bone = other.data.bones.active
            return (other, active_bone.name) if active_bone is not None else (None, "")
        return other, ""
    return None, ""


def target_label(target, subtarget):
    if target is None:
        return ""
    return subtarget if subtarget else target.name


def dp_constraints(owner):
    return [constraint for constraint in owner.constraints if constraint.name.startswith(PREFIX) and constraint.type == 'CHILD_OF']


def path_prefix(owner):
    if isinstance(owner, bpy.types.PoseBone):
        return f'pose.bones["{bpy.utils.escape_identifier(owner.name)}"].'
    return ""


def channelbag(obj):
    anim = obj.animation_data
    if anim is None or anim.action is None or anim.action_slot is None:
        return None
    return anim_utils.action_get_channelbag_for_slot(anim.action, anim.action_slot)


def influence_curves(obj, owner):
    bag = channelbag(obj)
    if bag is None:
        return {}
    prefix = path_prefix(owner)
    by_name = {}
    for constraint in dp_constraints(owner):
        path = f'{prefix}constraints["{bpy.utils.escape_identifier(constraint.name)}"].influence'
        fcurve = bag.fcurves.find(path)
        if fcurve is not None:
            by_name[constraint.name] = fcurve
    return by_name


def in_charge(owner, frame=None, curves=None):
    """The DP_ constraint the child follows (influence ~1, last in the stack wins), at frame or now."""
    best = None
    for constraint in dp_constraints(owner):
        fcurve = curves.get(constraint.name) if curves is not None and frame is not None else None
        influence = fcurve.evaluate(frame) if fcurve is not None else constraint.influence
        if influence >= 0.999:
            best = constraint
    return best


def switches(obj, owner):
    """[(frame, constraint or None)]: each frame where what the child follows changes."""
    curves = influence_curves(obj, owner)
    frames = sorted({key.co.x for fcurve in curves.values() for key in fcurve.keyframe_points})
    found = []
    def name(constraint):   # RNA wrappers are new objects on every access: compare by name, never by identity
        return constraint.name if constraint is not None else None
    prev = name(in_charge(owner, frames[0] - 1, curves)) if frames else None
    for frame in frames:
        constraint = in_charge(owner, frame, curves)
        if name(constraint) != prev:
            found.append((int(round(frame)), constraint))
            prev = name(constraint)
    return found


# ---------------------------------------------------------------- keying

def rot_path(owner):
    mode = owner.rotation_mode
    return "rotation_quaternion" if mode == 'QUATERNION' else "rotation_axis_angle" if mode == 'AXIS_ANGLE' else "rotation_euler"


def key_transform(owner, frame):
    for path in ("location", rot_path(owner), "scale"):
        owner.keyframe_insert(data_path=path, frame=frame)


def world_matrix(obj, owner):
    return obj.matrix_world @ owner.matrix if isinstance(owner, bpy.types.PoseBone) else owner.matrix_world.copy()


def set_world_matrix(obj, owner, matrix):
    if isinstance(owner, bpy.types.PoseBone):
        owner.matrix = obj.matrix_world.inverted() @ matrix
    else:
        owner.matrix_world = matrix


def target_matrix(target, subtarget):
    if subtarget:
        return target.matrix_world @ target.pose.bones[subtarget].matrix
    return target.matrix_world.copy()


def unparent_here(obj, owner, constraint, frame):
    """Free the child from con at frame, keeping it where it is."""
    matrix = world_matrix(obj, owner)
    key_transform(owner, frame - 1)
    constraint.keyframe_insert(data_path="influence", frame=frame - 1)
    constraint.influence = 0.0
    bpy.context.view_layer.update()
    set_world_matrix(obj, owner, matrix)
    key_transform(owner, frame)
    constraint.keyframe_insert(data_path="influence", frame=frame)


def parent_here(obj, owner, target, subtarget, frame):
    """Make the child follow target (/ bone sub) from frame on, without moving it."""
    current = in_charge(owner)
    if current is not None:
        unparent_here(obj, owner, current, frame)
        bpy.context.view_layer.update()
    key_transform(owner, frame)
    constraint = owner.constraints.new('CHILD_OF')
    constraint.name = PREFIX + target.name + ("." + subtarget if subtarget else "")
    constraint.target = target
    if subtarget:
        constraint.subtarget = subtarget
    constraint.inverse_matrix = target_matrix(target, subtarget).inverted()   # what Set Inverse does: no jump now
    constraint.influence = 0.0
    constraint.keyframe_insert(data_path="influence", frame=frame - 1)
    constraint.influence = 1.0
    constraint.keyframe_insert(data_path="influence", frame=frame)
    return constraint


def _owns(owner, path):
    """True for the child's own transform / property curves (not its constraints', not another bone's)."""
    prefix = path_prefix(owner)
    if prefix:
        return path.startswith(prefix) and not path[len(prefix):].startswith("constraints[")
    return not path.startswith(("pose.bones[", "constraints["))


def clear(obj, owner):
    """Remove the child's DP_ constraints, their curves, and its own keys on the switch frames."""
    bag = channelbag(obj)
    names = [constraint.name for constraint in dp_constraints(owner)]
    if bag is not None:
        curves = influence_curves(obj, owner)
        frames = {key.co.x for fcurve in curves.values() for key in fcurve.keyframe_points}
        for fcurve in curves.values():
            bag.fcurves.remove(fcurve)
        own_curves = [fcurve for fcurve in bag.fcurves if _owns(owner, fcurve.data_path)]
        for fcurve in own_curves:
            for key in [key for key in fcurve.keyframe_points if key.co.x in frames][::-1]:
                fcurve.keyframe_points.remove(key)
            if not len(fcurve.keyframe_points):
                bag.fcurves.remove(fcurve)
    for name in names:
        owner.constraints.remove(owner.constraints[name])
    return len(names)


# ---------------------------------------------------------------- operators

class _DPOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return child_of(context)[1] is not None


class RIGKIT_OT_dp_parent(_DPOp, bpy.types.Operator):
    """From this frame on, the active bone (or object) follows the other selected one. Nothing moves"""
    bl_idname = "rig_kit.dp_parent"
    bl_label = "Parent Here"

    def execute(self, context):
        obj, owner = child_of(context)
        target, subtarget = parent_of(context, obj, owner)
        if target is None:
            self.report({'ERROR'}, "Select the parent too (Ctrl-click it), with the child active")
            return {'CANCELLED'}
        if target == obj and subtarget == getattr(owner, "name", None):
            self.report({'ERROR'}, "A bone can't follow itself")
            return {'CANCELLED'}
        parent_here(obj, owner, target, subtarget, context.scene.frame_current)
        self.report({'INFO'}, f"{owner.name} follows {target_label(target, subtarget)} from frame {context.scene.frame_current}")
        return {'FINISHED'}


class RIGKIT_OT_dp_unparent(_DPOp, bpy.types.Operator):
    """From this frame on, the active bone (or object) stops following its dynamic parent and stays where it is"""
    bl_idname = "rig_kit.dp_unparent"
    bl_label = "Unparent Here"

    def execute(self, context):
        obj, owner = child_of(context)
        constraint = in_charge(owner)
        if constraint is None:
            self.report({'WARNING'}, f"{owner.name} isn't following a dynamic parent on this frame")
            return {'CANCELLED'}
        unparent_here(obj, owner, constraint, context.scene.frame_current)
        self.report({'INFO'}, f"{owner.name} is free from frame {context.scene.frame_current}")
        return {'FINISHED'}


class RIGKIT_OT_dp_clear(_DPOp, bpy.types.Operator):
    """Remove every dynamic parent switch from the active bone (or object), and its keys on those frames"""
    bl_idname = "rig_kit.dp_clear"
    bl_label = "Clear Dynamic Parents"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, title="Clear dynamic parents?",
                                                     message="Removes the switches and the child's keys on those frames.",
                                                     confirm_text="Clear")

    def execute(self, context):
        obj, owner = child_of(context)
        cleared = clear(obj, owner)
        self.report({'INFO'}, f"Cleared {cleared} dynamic parent(s) from {owner.name}")
        return {'FINISHED'}


class RIGKIT_OT_dp_bake(_DPOp, bpy.types.Operator):
    """Key where the active bone (or object) really is on every frame of the scene, then clear its dynamic parents"""
    bl_idname = "rig_kit.dp_bake"
    bl_label = "Bake Dynamic Parents"

    def invoke(self, context, event):
        scene = context.scene
        return context.window_manager.invoke_confirm(self, event, title="Bake dynamic parents?",
                                                     message=f"Keys every frame {scene.frame_start}–{scene.frame_end}, "
                                                             "then removes the switches.", confirm_text="Bake")

    def execute(self, context):
        obj, owner = child_of(context)
        if not dp_constraints(owner):
            self.report({'WARNING'}, "Nothing to bake")
            return {'CANCELLED'}
        scene = context.scene
        pose = isinstance(owner, bpy.types.PoseBone)
        if pose:
            was = {pose_bone.name for pose_bone in obj.pose.bones if pose_bone.select}
            for pose_bone in obj.pose.bones:
                pose_bone.select = pose_bone == owner
        else:
            was = [other for other in context.selected_objects]
            for other in was:
                other.select_set(other == owner)
        shared.begin_bake()
        try:
            bpy.ops.nla.bake(frame_start=scene.frame_start, frame_end=scene.frame_end, step=1, only_selected=True,
                             visual_keying=True, clear_constraints=False, clear_parents=False, use_current_action=True,
                             bake_types={'POSE'} if pose else {'OBJECT'})
        finally:
            shared.end_bake()
            if pose:
                for pose_bone in obj.pose.bones:
                    pose_bone.select = pose_bone.name in was
            else:
                for other in was:
                    other.select_set(True)
        bag = channelbag(obj)
        for fcurve in influence_curves(obj, owner).values():
            bag.fcurves.remove(fcurve)
        for constraint in dp_constraints(owner):
            owner.constraints.remove(constraint)
        self.report({'INFO'}, f"Baked {owner.name} over frames {scene.frame_start}–{scene.frame_end}")
        return {'FINISHED'}


class RIGKIT_OT_dp_goto(bpy.types.Operator):
    """Go to this switch's frame"""
    bl_idname = "rig_kit.dp_goto"
    bl_label = "Go to Switch"
    bl_options = {'INTERNAL'}

    frame: bpy.props.IntProperty()

    def execute(self, context):
        context.scene.frame_set(self.frame)
        return {'FINISHED'}


class RIGKIT_PT_dynamic_parent(bpy.types.Panel):
    bl_label = "Dynamic Parent"
    bl_idname = "RIGKIT_PT_dynamic_parent"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator(RIGKIT_OT_dp_parent.bl_idname, icon='CON_CHILDOF')
        col.operator(RIGKIT_OT_dp_unparent.bl_idname, icon='UNLINKED')
        row = col.row(align=True)
        row.operator(RIGKIT_OT_dp_clear.bl_idname, text="Clear", icon='X')
        row.operator(RIGKIT_OT_dp_bake.bl_idname, text="Bake", icon='REC')


# ---------------------------------------------------------------- HUD panel

_view = {"offset": 0}


def _scroll(delta):
    _view["offset"] = max(0, _view["offset"] + delta)


def plain_label(target, subtarget):
    return (target_label(target, subtarget) or "").replace("CTRL-", "")


def build(builder, context):
    obj, owner = child_of(context)
    if obj is None:
        builder.text("Select the bone or object that should switch parents.", color="text")
        return
    if owner is None:
        builder.text("Works in Pose Mode (click a bone) or Object Mode (an object).", color="text")
        return
    target, subtarget = parent_of(context, obj, owner)
    following = in_charge(owner)
    has_switches = bool(dp_constraints(owner))
    disabled = {"disabled": True}
    builder.block("Who follows whom", 220.0)
    builder.pair("Child", hud.plain(owner.name))
    builder.pair("Parent", plain_label(target, subtarget) or "Ctrl-click one more")
    builder.pair("Follows now", plain_label(following.target, following.subtarget) if following and following.target else "nothing (free)")
    builder.block("From this frame", 134.0)
    builder.buttons([
        ("dp:parent", "Parent here", ("op", "rig_kit.dp_parent", {}), {"style": "primary"} if target else disabled),
        ("dp:unparent", "Unparent here", ("op", "rig_kit.dp_unparent", {}), {} if following else disabled),
    ])
    builder.block("All switches", 96.0)
    builder.buttons([
        ("dp:bake", "Bake", ("op", "rig_kit.dp_bake", {}), {} if has_switches else disabled),
        ("dp:clear", "Clear", ("op", "rig_kit.dp_clear", {}), {} if has_switches else disabled),
    ])
    now_frame = context.scene.frame_current
    found = switches(obj, owner)
    rows = []
    for i, (frame, constraint) in enumerate(found):
        next_frame = found[i + 1][0] if i + 1 < len(found) else None
        rows.append({"text": plain_label(constraint.target, constraint.subtarget) if constraint and constraint.target else "Free", "note": str(frame),
                     "on": frame <= now_frame and (next_frame is None or now_frame < next_frame), "muted": constraint is None,
                     "pick": ("op", "rig_kit.dp_goto", {"frame": frame})})
    builder.listing("Go to a switch", "dp", rows, 190.0, _view["offset"], _scroll, empty="No switches yet.")


CLASSES = (RIGKIT_OT_dp_parent, RIGKIT_OT_dp_unparent, RIGKIT_OT_dp_clear, RIGKIT_OT_dp_bake, RIGKIT_OT_dp_goto,
           RIGKIT_PT_dynamic_parent)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hud.add_panel("parent", "Dynamic Parent", "Parent", dock_icons.PARENT, build, order=40)


def unregister():
    hud.remove_panel("parent")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
