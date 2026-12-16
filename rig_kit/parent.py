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
        pb = context.active_pose_bone
        return (obj, pb) if pb is not None else (obj, None)
    if obj.mode == 'OBJECT':
        return obj, obj
    return obj, None


def parent_of(context, obj, owner):
    """(target object, bone name or "") the child would follow: another selected bone of the same rig, else another
    selected object (an armature means its active bone)."""
    if owner is None:
        return None, ""
    if isinstance(owner, bpy.types.PoseBone):
        others = [pb for pb in obj.pose.bones if pb.select and pb != owner]
        if others:
            return obj, others[0].name
    for o in context.selected_objects:
        if o == obj:
            continue
        if o.type == 'ARMATURE':
            act = o.data.bones.active
            return (o, act.name) if act is not None else (None, "")
        return o, ""
    return None, ""


def target_label(target, sub):
    if target is None:
        return ""
    return sub if sub else target.name


def dp_constraints(owner):
    return [c for c in owner.constraints if c.name.startswith(PREFIX) and c.type == 'CHILD_OF']


def path_prefix(owner):
    if isinstance(owner, bpy.types.PoseBone):
        return f'pose.bones["{bpy.utils.escape_identifier(owner.name)}"].'
    return ""


def channelbag(obj):
    ad = obj.animation_data
    if ad is None or ad.action is None or ad.action_slot is None:
        return None
    return anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)


def influence_curves(obj, owner):
    cb = channelbag(obj)
    if cb is None:
        return {}
    pre = path_prefix(owner)
    out = {}
    for c in dp_constraints(owner):
        path = f'{pre}constraints["{bpy.utils.escape_identifier(c.name)}"].influence'
        fc = cb.fcurves.find(path)
        if fc is not None:
            out[c.name] = fc
    return out


def in_charge(owner, frame=None, curves=None):
    """The DP_ constraint the child follows (influence ~1, last in the stack wins), at frame or now."""
    best = None
    for c in dp_constraints(owner):
        fc = curves.get(c.name) if curves is not None and frame is not None else None
        v = fc.evaluate(frame) if fc is not None else c.influence
        if v >= 0.999:
            best = c
    return best


def switches(obj, owner):
    """[(frame, constraint or None)]: each frame where what the child follows changes."""
    curves = influence_curves(obj, owner)
    frames = sorted({kp.co.x for fc in curves.values() for kp in fc.keyframe_points})
    out = []
    def name(c):   # RNA wrappers are new objects on every access: compare by name, never by identity
        return c.name if c is not None else None
    prev = name(in_charge(owner, frames[0] - 1, curves)) if frames else None
    for f in frames:
        c = in_charge(owner, f, curves)
        if name(c) != prev:
            out.append((int(round(f)), c))
            prev = name(c)
    return out


# ---------------------------------------------------------------- keying

def rot_path(owner):
    m = owner.rotation_mode
    return "rotation_quaternion" if m == 'QUATERNION' else "rotation_axis_angle" if m == 'AXIS_ANGLE' else "rotation_euler"


def key_transform(owner, frame):
    for path in ("location", rot_path(owner), "scale"):
        owner.keyframe_insert(data_path=path, frame=frame)


def world_matrix(obj, owner):
    return obj.matrix_world @ owner.matrix if isinstance(owner, bpy.types.PoseBone) else owner.matrix_world.copy()


def set_world_matrix(obj, owner, m):
    if isinstance(owner, bpy.types.PoseBone):
        owner.matrix = obj.matrix_world.inverted() @ m
    else:
        owner.matrix_world = m


def target_matrix(target, sub):
    if sub:
        return target.matrix_world @ target.pose.bones[sub].matrix
    return target.matrix_world.copy()


def unparent_here(obj, owner, con, frame):
    """Free the child from con at frame, keeping it where it is."""
    m = world_matrix(obj, owner)
    key_transform(owner, frame - 1)
    con.keyframe_insert(data_path="influence", frame=frame - 1)
    con.influence = 0.0
    bpy.context.view_layer.update()
    set_world_matrix(obj, owner, m)
    key_transform(owner, frame)
    con.keyframe_insert(data_path="influence", frame=frame)


def parent_here(obj, owner, target, sub, frame):
    """Make the child follow target (/ bone sub) from frame on, without moving it."""
    current = in_charge(owner)
    if current is not None:
        unparent_here(obj, owner, current, frame)
        bpy.context.view_layer.update()
    key_transform(owner, frame)
    con = owner.constraints.new('CHILD_OF')
    con.name = PREFIX + target.name + ("." + sub if sub else "")
    con.target = target
    if sub:
        con.subtarget = sub
    con.inverse_matrix = target_matrix(target, sub).inverted()   # what Set Inverse does: no jump now
    con.influence = 0.0
    con.keyframe_insert(data_path="influence", frame=frame - 1)
    con.influence = 1.0
    con.keyframe_insert(data_path="influence", frame=frame)
    return con


def _owns(owner, path):
    """True for the child's own transform / property curves (not its constraints', not another bone's)."""
    pre = path_prefix(owner)
    if pre:
        return path.startswith(pre) and not path[len(pre):].startswith("constraints[")
    return not path.startswith(("pose.bones[", "constraints["))


def clear(obj, owner):
    """Remove the child's DP_ constraints, their curves, and its own keys on the switch frames."""
    cb = channelbag(obj)
    names = [c.name for c in dp_constraints(owner)]
    if cb is not None:
        curves = influence_curves(obj, owner)
        frames = {kp.co.x for fc in curves.values() for kp in fc.keyframe_points}
        for fc in curves.values():
            cb.fcurves.remove(fc)
        own = [fc for fc in cb.fcurves if _owns(owner, fc.data_path)]
        for fc in own:
            for kp in [kp for kp in fc.keyframe_points if kp.co.x in frames][::-1]:
                fc.keyframe_points.remove(kp)
            if not len(fc.keyframe_points):
                cb.fcurves.remove(fc)
    for n in names:
        owner.constraints.remove(owner.constraints[n])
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
        target, sub = parent_of(context, obj, owner)
        if target is None:
            self.report({'ERROR'}, "Select the parent too (Ctrl-click it), with the child active")
            return {'CANCELLED'}
        if target == obj and sub == getattr(owner, "name", None):
            self.report({'ERROR'}, "A bone can't follow itself")
            return {'CANCELLED'}
        parent_here(obj, owner, target, sub, context.scene.frame_current)
        self.report({'INFO'}, f"{owner.name} follows {target_label(target, sub)} from frame {context.scene.frame_current}")
        return {'FINISHED'}


class RIGKIT_OT_dp_unparent(_DPOp, bpy.types.Operator):
    """From this frame on, the active bone (or object) stops following its dynamic parent and stays where it is"""
    bl_idname = "rig_kit.dp_unparent"
    bl_label = "Unparent Here"

    def execute(self, context):
        obj, owner = child_of(context)
        con = in_charge(owner)
        if con is None:
            self.report({'WARNING'}, f"{owner.name} isn't following a dynamic parent on this frame")
            return {'CANCELLED'}
        unparent_here(obj, owner, con, context.scene.frame_current)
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
        n = clear(obj, owner)
        self.report({'INFO'}, f"Cleared {n} dynamic parent(s) from {owner.name}")
        return {'FINISHED'}


class RIGKIT_OT_dp_bake(_DPOp, bpy.types.Operator):
    """Key where the active bone (or object) really is on every frame of the scene, then clear its dynamic parents"""
    bl_idname = "rig_kit.dp_bake"
    bl_label = "Bake Dynamic Parents"

    def invoke(self, context, event):
        sc = context.scene
        return context.window_manager.invoke_confirm(self, event, title="Bake dynamic parents?",
                                                     message=f"Keys every frame {sc.frame_start}–{sc.frame_end}, "
                                                             "then removes the switches.", confirm_text="Bake")

    def execute(self, context):
        obj, owner = child_of(context)
        if not dp_constraints(owner):
            self.report({'WARNING'}, "Nothing to bake")
            return {'CANCELLED'}
        sc = context.scene
        pose = isinstance(owner, bpy.types.PoseBone)
        if pose:
            was = {pb.name for pb in obj.pose.bones if pb.select}
            for pb in obj.pose.bones:
                pb.select = pb == owner
        else:
            was = [o for o in context.selected_objects]
            for o in was:
                o.select_set(o == owner)
        shared.begin_bake()
        try:
            bpy.ops.nla.bake(frame_start=sc.frame_start, frame_end=sc.frame_end, step=1, only_selected=True,
                             visual_keying=True, clear_constraints=False, clear_parents=False, use_current_action=True,
                             bake_types={'POSE'} if pose else {'OBJECT'})
        finally:
            shared.end_bake()
            if pose:
                for pb in obj.pose.bones:
                    pb.select = pb.name in was
            else:
                for o in was:
                    o.select_set(True)
        cb = channelbag(obj)
        for fc in influence_curves(obj, owner).values():
            cb.fcurves.remove(fc)
        for c in dp_constraints(owner):
            owner.constraints.remove(c)
        self.report({'INFO'}, f"Baked {owner.name} over frames {sc.frame_start}–{sc.frame_end}")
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


def plain_label(target, sub):
    return (target_label(target, sub) or "").replace("CTRL-", "")


def build(B, context):
    obj, owner = child_of(context)
    if obj is None:
        B.text("Select the bone or object that should switch parents.", color="text")
        return
    if owner is None:
        B.text("Works in Pose Mode (click a bone) or Object Mode (an object).", color="text")
        return
    target, sub = parent_of(context, obj, owner)
    now = in_charge(owner)
    has = bool(dp_constraints(owner))
    no = {"disabled": True}
    B.block("Who follows whom", 220.0)
    B.pair("Child", hud.plain(owner.name))
    B.pair("Parent", plain_label(target, sub) or "Ctrl-click one more")
    B.pair("Follows now", plain_label(now.target, now.subtarget) if now and now.target else "nothing (free)")
    B.block("From this frame", 134.0)
    B.buttons([
        ("dp:parent", "Parent here", ("op", "rig_kit.dp_parent", {}), {"style": "primary"} if target else no),
        ("dp:unparent", "Unparent here", ("op", "rig_kit.dp_unparent", {}), {} if now else no),
    ])
    B.block("All switches", 96.0)
    B.buttons([
        ("dp:bake", "Bake", ("op", "rig_kit.dp_bake", {}), {} if has else no),
        ("dp:clear", "Clear", ("op", "rig_kit.dp_clear", {}), {} if has else no),
    ])
    cur = context.scene.frame_current
    sw = switches(obj, owner)
    rows = []
    for i, (f, c) in enumerate(sw):
        nxt = sw[i + 1][0] if i + 1 < len(sw) else None
        rows.append({"text": plain_label(c.target, c.subtarget) if c and c.target else "Free", "note": str(f),
                     "on": f <= cur and (nxt is None or cur < nxt), "muted": c is None,
                     "pick": ("op", "rig_kit.dp_goto", {"frame": f})})
    B.listing("Go to a switch", "dp", rows, 190.0, _view["offset"], _scroll, empty="No switches yet.")


CLASSES = (RIGKIT_OT_dp_parent, RIGKIT_OT_dp_unparent, RIGKIT_OT_dp_clear, RIGKIT_OT_dp_bake, RIGKIT_OT_dp_goto,
           RIGKIT_PT_dynamic_parent)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    hud.add_panel("parent", "Dynamic Parent", "Parent", dock_icons.PARENT, build, order=40)


def unregister():
    hud.remove_panel("parent")
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
