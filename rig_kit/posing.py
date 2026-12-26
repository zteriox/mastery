# SPDX-License-Identifier: GPL-3.0-or-later
"""Pose: back to the rest pose (Alt+R and Alt+G in one), mirror a pose or a whole clip, an in-between of the keys around a frame, and arms that slide out of the body.

Which of these a Roblox animator misses comes from Josh's R6 animation editor; the code is new.
A mirrored control gets its partner's motion, flipped over the middle of the rig and seen from the rig's master, so it
works on rings, on a rig's own bones and on IK controls alike. What a hand holds stays in that hand.
"""
import math

import numpy as np

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import body, controls, curves, dock_icons, hud, noise, shared, switching
from .controls import CTRL, HAND, MCH, rig_of

FLIP = Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
PAIRS = (("Left", "Right"), ("-L_", "-R_"), (".L", ".R"), ("_L", "_R"))
AMOUNTS = ((0.25, "¼"), (0.5, "½"), (0.75, "¾"))


def partner(obj, name):
    """The control on the other side; itself for one in the middle."""
    for left_tag, right_tag in PAIRS:
        for tag, other_tag in ((left_tag, right_tag), (right_tag, left_tag)):
            if tag.startswith((".", "_")) and not name.endswith(tag):
                continue
            if tag in name and name.replace(tag, other_tag, 1) in obj.pose.bones:
                return name.replace(tag, other_tag, 1)
    return name


def posable(obj):
    """What you pose on this rig right now, body first: not what is hidden, held in a hand, or moved by something else."""
    names = []
    for pose_bone in obj.pose.bones:
        collections = pose_bone.bone.collections
        if (pose_bone.hide or pose_bone.bone.hide or pose_bone.name.startswith(MCH) or controls.is_weapon_bone(pose_bone) or pose_bone.name in ("HumanoidRootPart", "Settings")
                or pose_bone.bone.get(HAND) and not pose_bone.name.startswith(CTRL)   # a finger's joint: its band moves it
                or len(collections) and not any(item.is_visible_effectively for item in collections) and not pose_bone.bone.get(HAND)   # (bands out of sight still count)
                or any(item.type in {'COPY_TRANSFORMS', 'IK'} and not item.mute and item.influence > 0.5 for item in pose_bone.constraints)):
            continue
        names.append(pose_bone.name)
    return sorted(names, key=lambda name: (_level(name), controls.depth(obj.data.bones[name]), name))


def _level(name):
    """Legs can hang on the torso through a constraint, so it comes before them whatever its parents say."""
    name = name.removeprefix(CTRL)
    return 0 if name in _MASTERS else 1 if name == "CenterCtrl" else 2 if name in ("Torso", "LowerTorso") else 3


_MASTERS = ("Root", "Master", "MasterCtrl", "Bone")


def _master(obj):
    """How far the whole rig has been carried: mirroring happens about where it stands."""
    for name in (CTRL + "Root", "Master", "MasterCtrl", controls._master_of(obj) if body.is_r6(obj) else ""):
        pose_bone = obj.pose.bones.get(name)
        if pose_bone is not None:
            return pose_bone.matrix @ pose_bone.bone.matrix_local.inverted()
    return Matrix.Identity(4)


def _same_modes(obj):
    """A mirror needs both sides on the same kind of control."""
    for prop in switching.mode_props(obj):
        if prop.startswith("rk_ik_L_") and (obj[prop] > 0.5) != (obj.get(prop.replace("_L_", "_R_"), obj[prop]) > 0.5):
            raise RuntimeError("One %s is in FK and the other in IK. Put both on the same first" % prop[-3:])


def mirrored(obj, names):
    """{control: where it stands when the pose is mirrored}"""
    _same_modes(obj)
    bones, pose_bones = obj.data.bones, obj.pose.bones
    master = _master(obj)
    back, targets = master.inverted(), {}
    for name in names:
        if name.removeprefix(CTRL) in _MASTERS:
            continue
        partner_name = partner(obj, name)
        moved = back @ pose_bones[partner_name].matrix @ bones[partner_name].matrix_local.inverted()
        targets[name] = master @ FLIP @ moved @ FLIP @ bones[name].matrix_local
    return targets


def _scope(obj, only_selected):
    names = posable(obj)
    if not only_selected:
        return names
    picked = {pose_bone.name for pose_bone in obj.pose.bones if pose_bone.select}
    chosen = [name for name in names if name in picked]
    if not chosen:
        raise RuntimeError("Select the controls first, or use the whole body")
    return chosen


@noise.quiet
def reset_pose(obj, only_selected=False):
    """Turns and moves back to rest, as Alt+R and Alt+G do: the whole body, or the selected controls."""
    names = _scope(obj, only_selected)
    for name in names:
        pose_bone = obj.pose.bones[name]
        pose_bone.location = (0.0, 0.0, 0.0)
        pose_bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pose_bone.rotation_euler = (0.0, 0.0, 0.0)
        pose_bone.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
    return len(names)


# ---------------------------------------------------------------- keys

def _animated(obj, name):
    return any(curves.bone_of(fcurve) == name for fcurve in curves.fcurves(obj))


def key(obj, name, frame, rotation=True):
    """Key a control where it has been put, if it is animated or auto-keying is on. A pose on an animated rig that isn't
    keyed is gone on the next frame."""
    pose_bone = obj.pose.bones[name]
    if not (_animated(obj, name) or bpy.context.scene.tool_settings.use_keyframe_insert_auto):
        return False
    for path, index in switching._channels(pose_bone):
        if path == "location" or rotation:
            fcurve = curves.ensure_fcurve(obj, pose_bone.path_from_id(path), index, name)
            _set_key(fcurve, frame, getattr(pose_bone, path)[index])
    return True


def _set_key(fcurve, frame, value):
    """Change the key at frame, handles and all; without one, put one in that leaves the rest of the curve alone."""
    if len(fcurve.keyframe_points):
        curves.split(fcurve, frame)
    key = next((key for key in fcurve.keyframe_points if abs(key.co.x - frame) < 0.01), None)
    if key is None:
        key = fcurve.keyframe_points.insert(frame, value, options={'FAST'})
    change = value - key.co.y
    key.co.y += change
    key.handle_left.y += change
    key.handle_right.y += change
    fcurve.update()


@noise.quiet
def put(obj, targets, frame, order=None):
    """Pose controls at these places (armature space), parents first, and key them. -> how many got a key"""
    n_keyed = 0
    for name in order or sorted(targets, key=lambda name: (_level(name), controls.depth(obj.data.bones[name]))):
        bpy.context.view_layer.update()
        pose_bone = obj.pose.bones[name]
        switching._apply(obj, {name: switching._basis(pose_bone, targets[name])})
    bpy.context.view_layer.update()
    for name in targets:
        n_keyed += key(obj, name, frame)
    return n_keyed


def _span(obj):
    span = curves.key_range(curves.bone_fcurves(obj))
    if span is None:
        raise RuntimeError("The rig has no animation open.")
    return math.floor(span[0]), math.ceil(span[1])


# ---------------------------------------------------------------- mirror

@noise.quiet
def mirror_pose(obj, only_selected=False):
    names = _scope(obj, only_selected)
    targets = mirrored(obj, names)
    put(obj, targets, bpy.context.scene.frame_current)
    return len(targets)


@noise.quiet
def mirror_clip(obj):
    """The whole animation, flipped. -> the furthest anything is from a perfect mirror, in studs"""
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    bag, (first_frame, last_frame) = curves.channelbag(obj), _span(obj)
    for prop in switching.mode_props(obj):
        fcurve = bag.fcurves.find('["%s"]' % prop)
        if fcurve is not None and len({point.co.y > 0.5 for point in fcurve.keyframe_points}) > 1:
            raise RuntimeError("This clip changes between FK and IK. Switch the whole clip to one first")
    action, slot, backup = obj.animation_data.action, obj.animation_data.action_slot_handle, obj.animation_data.action.copy()
    names, was = posable(obj), {}
    try:
        for frame in range(first_frame, last_frame + 1):
            scene.frame_set(frame)
            was[frame] = mirrored(obj, names)
        names = list(was[first_frame])
        keyed = {control: switching._frames_of(bag, {partner(obj, control)}) for control in names}
        # the body first: what hangs on it is measured against where it has gone
        worst = 0.0
        for level in (1, 2, 3):
            part = [control for control in names if _level(control) == level]
            if part:
                worst = max(worst, controls._hold(obj, part, was, keyed))
        if worst > switching.LIMIT:
            raise RuntimeError("The mirror would have been off by %.2f studs, so nothing was changed" % worst)
    except Exception:
        name, fake = action.name, action.use_fake_user
        action.user_remap(backup)
        bpy.data.actions.remove(action)
        backup.name, backup.use_fake_user = name, fake
        obj.animation_data.action = backup
        obj.animation_data.action_slot_handle = slot
        scene.frame_set(now)
        raise
    bpy.data.actions.remove(backup)
    noise.mirror(obj)
    scene.frame_set(now)
    return worst


# ---------------------------------------------------------------- in-between

def _part_way(start, end, amount):
    """Part of the turn from one quaternion to another, the short way round: under 0 is back before the first, over 1 is on past the second."""
    turn = start.inverted() @ (end if start.dot(end) >= 0.0 else -end)
    axis, angle = turn.to_axis_angle()
    return start @ Quaternion(axis, angle * amount)


@noise.quiet
def between(obj, amount, only_selected):
    """Each control part of the way from its key before this frame to the one after. Under 0 or over 1 it goes past them.
    -> how many"""
    scene, frame, done = bpy.context.scene, bpy.context.scene.frame_current, 0
    for name in _scope(obj, only_selected):
        pose_bone = obj.pose.bones[name]
        by_channel = {(fcurve.data_path, fcurve.array_index): fcurve for fcurve in curves.fcurves(obj) if curves.bone_of(fcurve) == name}
        frames = sorted({point.co.x for fcurve in by_channel.values() for point in fcurve.keyframe_points})
        before, after = [at for at in frames if at < frame - 0.01], [at for at in frames if at > frame + 0.01]
        if not before or not after:
            continue

        def values(path, at):
            now = getattr(pose_bone, path)
            return [by_channel[(pose_bone.path_from_id(path), index)].evaluate(at) if (pose_bone.path_from_id(path), index) in by_channel else now[index] for index in range(len(now))]
        rotation_path = switching._channels(pose_bone)[-1][0]
        start, end = (Vector(values("location", at)) for at in (before[-1], after[0]))
        pose_bone.location = start.lerp(end, amount)
        start, end = (values(rotation_path, at) for at in (before[-1], after[0]))
        if rotation_path == "rotation_quaternion":
            start, end = Quaternion(start).normalized(), Quaternion(end).normalized()
            turn = _part_way(start, end, amount)
            last = Quaternion(values(rotation_path, frame))
            pose_bone.rotation_quaternion = turn if turn.dot(last) >= 0.0 else -turn   # the way round its curve goes
        else:
            setattr(pose_bone, rotation_path, [at + (end_value - at) * amount for at, end_value in zip(start, end)])
        key(obj, name, frame)
        done += 1
    scene.frame_set(frame)
    return done


# ---------------------------------------------------------------- arms out of the body

def _arm_controls(obj, only_selected):
    """{arm: its control}"""
    arms = {}
    for (side, limb), (arm,) in controls.R6_LIMBS.items():
        if limb != "arm":
            continue
        control = switching.fk_name(obj, arm)
        if only_selected and not obj.pose.bones[control].select:
            continue
        if obj.get("rk_ik_%s_arm" % side, 0.0) > 0.5:
            raise RuntimeError("The %s is in IK, where its shoulder can't slide. Put it in FK first" % arm.lower())
        arms[arm] = control
    return arms


def _slide(obj, arm, control, allowed, at):
    """Slide one arm on the evaluated frame. -> whether it moved, None if there is no way out"""
    boxes = body.now(obj, at)
    offset = body.slide_out(boxes[arm], boxes["Torso"], allowed)
    if offset is None:
        return None
    if np.linalg.norm(offset) < 1e-4:
        return False
    pose_bone = obj.pose.bones[control]
    target = Matrix.Translation(Vector(offset) * at[1]) @ pose_bone.matrix
    pose_bone.location = switching._basis(pose_bone, target).translation
    return True


def _deep(obj, arm, frames):
    parts = body.sample(obj, frames)
    return body.depth(parts[arm], parts["Torso"], body.TORSO)


@noise.quiet
def clear_arms(obj, allowed, whole_clip):
    """Slide arms sideways out of the torso, turned as they are, until they are no deeper in it than allowed (studs).
    A clip: on the arm's keys, and on the frames between where that isn't enough. -> (slid, the deepest left)"""
    from . import pins
    scene, now, at = bpy.context.scene, bpy.context.scene.frame_current, body.boxes(obj)
    arms = _arm_controls(obj, False)
    if not whole_clip:
        bpy.context.view_layer.update()
        slid_count = 0
        for arm, control in arms.items():
            before = obj.pose.bones[control].matrix_basis.copy()
            if _slide(obj, arm, control, allowed, at):
                slid_count += 1
                if _animated(obj, control) or scene.tool_settings.use_keyframe_insert_auto:
                    pins.put_key(obj, control, now, before, rotation=False)
        bpy.context.view_layer.update()
        boxes = body.now(obj, at)
        return slid_count, max(float(body.depth(boxes[arm][None], boxes["Torso"][None], body.TORSO)[0]) for arm in arms)
    first_frame, last_frame = _span(obj)
    frames, slid, left = list(range(first_frame, last_frame + 1)), 0, 0.0
    for arm, control in arms.items():
        pose_bone = obj.pose.bones[control]
        if not _animated(obj, control):
            continue
        todo = {frame for frame in switching._frames_of(curves.channelbag(obj), {control}) if first_frame <= frame <= last_frame}
        for axis in range(3):   # an arm that only turns has no keys for where it is
            fcurve = curves.ensure_fcurve(obj, pose_bone.path_from_id("location"), axis, control)
            if not len(fcurve.keyframe_points):
                for frame in sorted(todo):
                    fcurve.keyframe_points.insert(frame, pose_bone.location[axis], options={'FAST'})
                fcurve.update()
        for _ in range(8):
            for frame in sorted(todo):
                scene.frame_set(frame)
                if _slide(obj, arm, control, allowed, at):
                    key(obj, control, frame, rotation=False)
                    slid += 1
            deep = _deep(obj, arm, frames)
            over = deep > allowed + 0.03
            if not over.any():
                break
            todo = {max(run, key=lambda frame: deep[frame - first_frame]) for run in switching._runs([frame for frame, is_over in zip(frames, over) if is_over])}
        left = max(left, float(deep.max()))
    scene.frame_set(now)
    return slid, left


# ---------------------------------------------------------------- operators

class _PoseOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and controls.kind_of(obj) != "Custom" and controls.posed_by(obj) in (None, obj)

    def execute(self, context):
        obj = rig_of(context)
        controls.set_mode(obj, 'POSE')
        try:
            self.report({'INFO'}, self.go(context, obj))
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class RIGKIT_OT_pose_mirror(_PoseOp, bpy.types.Operator):
    """Swap left and right. What a hand holds stays in that hand"""
    bl_idname = "rig_kit.pose_mirror"
    bl_label = "Mirror"

    clip: bpy.props.BoolProperty(name="Whole animation", options={'SKIP_SAVE'})

    def go(self, context, obj):
        if self.clip:
            mirror_clip(obj)
            return "Mirrored the animation"
        return "Mirrored %d controls" % mirror_pose(obj, context.window_manager.rigkit_pose_selected)


class RIGKIT_OT_pose_reset(_PoseOp, bpy.types.Operator):
    """Back to the rest pose: turns and moves cleared, as Alt+R and Alt+G do. Nothing is keyed"""
    bl_idname = "rig_kit.pose_reset"
    bl_label = "Reset Pose"

    def go(self, context, obj):
        count = reset_pose(obj, context.window_manager.rigkit_pose_selected)
        return "Reset %d controls to the rest pose" % count


class RIGKIT_OT_pose_between(_PoseOp, bpy.types.Operator):
    """A pose between the key before this frame and the one after"""
    bl_idname = "rig_kit.pose_between"
    bl_label = "In-between"

    amount: bpy.props.FloatProperty(default=0.5, min=-1.0, max=2.0)

    def go(self, context, obj):
        context.window_manager.rigkit_pose_between = round(self.amount * 100)
        count = between(obj, self.amount, context.window_manager.rigkit_pose_selected)
        if not count:
            raise RuntimeError("It needs a key before this frame and one after")
        return "%d%% of the way to the next key" % round(self.amount * 100)


class RIGKIT_OT_pose_clear_arms(_PoseOp, bpy.types.Operator):
    """Slide the arms out of the body by as little as it takes. They stay turned as they are"""
    bl_idname = "rig_kit.pose_clear_arms"
    bl_label = "Clear Arms"

    clip: bpy.props.BoolProperty(name="Whole animation", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return super().poll(context) and body.is_r6(rig_of(context))

    def go(self, context, obj):
        allowed = context.window_manager.rigkit_pose_deep / 100.0
        count, left = clear_arms(obj, allowed, self.clip)
        if left > allowed + 0.05:
            return "An arm is still %.2f studs in the body: turn it out a little" % left
        return "Slid the arms out%s" % (" on %d frames" % count if self.clip else "") if count else "The arms are clear already"


# ---------------------------------------------------------------- HUD panel

def build(builder, context):
    wm, obj = context.window_manager, rig_of(context)
    if not RIGKIT_OT_pose_mirror.poll(context):
        builder.text("Select an R6 or R15 rig to pose it." if obj is None or controls.kind_of(obj) == "Custom"
               else "Another rig moves this one. Select that one.", color="text")
        return
    needs_keys = {} if curves.bone_fcurves(obj) else {"disabled": True}
    builder.block("Mirror", 190.0)
    builder.buttons([("pose:mirror", "Mirror this pose", ("op", "rig_kit.pose_mirror", {}), {"style": "primary"}),
               ("pose:mirror_clip", "Mirror the animation", ("op", "rig_kit.pose_mirror", {"clip": True}), needs_keys)])
    builder.block("Reset", 160.0)
    builder.buttons([("pose:reset", "Reset pose", ("op", "rig_kit.pose_reset", {}), {"style": "primary"})])
    builder.text("Alt+R and Alt+G in one", color="dim")
    builder.block("In-between", 220.0)
    builder.buttons([("pose:mid:%d" % (amount * 100), label, ("op", "rig_kit.pose_between", {"amount": amount}), needs_keys) for amount, label in AMOUNTS], cols=3)
    builder.steppers([("pose:between", "To the next", "%d%%" % wm.rigkit_pose_between, _slide_between if not needs_keys else (lambda step: None))])
    builder.segmented("pose:scope", ((False, "Whole body"), (True, "Selected")), wm.rigkit_pose_selected,
                lambda value: setattr(wm, "rigkit_pose_selected", value))
    builder.note(_said["between"], "text")
    if body.is_r6(obj):
        builder.block("Arms out of the body", 220.0)
        builder.steppers([("pose:deep", "Allow", "%.2f studs" % (wm.rigkit_pose_deep / 100.0), _deeper)])
        builder.buttons([("pose:clear", "This pose", ("op", "rig_kit.pose_clear_arms", {}), {}),
                   ("pose:clear_clip", "Animation", ("op", "rig_kit.pose_clear_arms", {"clip": True}), needs_keys)], cols=2)
        builder.switch("pose:live", "While I pose", wm.rigkit_pose_live, _live)


def _live():
    wm = bpy.context.window_manager
    wm.rigkit_pose_live = not wm.rigkit_pose_live
    hud.tag_redraw()


def _slide_between(step):
    """The in-between, live, 5% a step. Past the keys on either side it winds up or goes over."""
    context = bpy.context
    wm, obj = context.window_manager, rig_of(context)
    amount = max(-50, min(150, wm.rigkit_pose_between + step * 5))
    try:
        count = between(obj, amount / 100.0, wm.rigkit_pose_selected)
    except RuntimeError as error:
        count, hud_says = 0, str(error)
    else:
        hud_says = "It needs a key before this frame and one after"
    _said["between"] = "" if count else hud_says
    if count:
        wm.rigkit_pose_between = amount
        shared.undo_later("In-between")
    hud.tag_redraw()


_said = {"between": ""}


def _deeper(step):
    wm = bpy.context.window_manager
    wm.rigkit_pose_deep = wm.rigkit_pose_deep + step * 5
    hud.tag_redraw()


CLASSES = (RIGKIT_OT_pose_mirror, RIGKIT_OT_pose_reset, RIGKIT_OT_pose_between, RIGKIT_OT_pose_clear_arms)
_WM_PROPS = {"rigkit_pose_selected": lambda: bpy.props.BoolProperty(default=False),
             "rigkit_pose_between": lambda: bpy.props.IntProperty(default=50, min=-100, max=200),
             "rigkit_pose_deep": lambda: bpy.props.IntProperty(default=5, min=0, max=50)}


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    for name, make in _WM_PROPS.items():
        setattr(bpy.types.WindowManager, name, make())
    hud.add_panel("pose", "Pose", "Pose", dock_icons.POSE, build, order=45)


def unregister():
    hud.remove_panel("pose")
    for name in _WM_PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
