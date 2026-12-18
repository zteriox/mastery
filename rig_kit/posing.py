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

from . import body, controls, curves, dock_icons, hud, switching
from .controls import CTRL, MCH, rig_of

FLIP = Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
PAIRS = (("Left", "Right"), ("-L_", "-R_"), (".L", ".R"), ("_L", "_R"))
AMOUNTS = ((0.25, "¼"), (0.5, "½"), (0.75, "¾"))


def partner(obj, n):
    """The control on the other side; itself for one in the middle."""
    for a, b in PAIRS:
        for x, y in ((a, b), (b, a)):
            if x.startswith((".", "_")) and not n.endswith(x):
                continue
            if x in n and n.replace(x, y, 1) in obj.pose.bones:
                return n.replace(x, y, 1)
    return n


def posable(obj):
    """What you pose on this rig right now, body first: not what is hidden, held in a hand, or moved by something else."""
    out = []
    for pb in obj.pose.bones:
        colls = pb.bone.collections
        if (pb.hide or pb.bone.hide or pb.name.startswith(MCH) or controls.is_weapon_bone(pb) or pb.name in ("HumanoidRootPart", "Settings")
                or len(colls) and not any(c.is_visible_effectively for c in colls)
                or any(c.type in {'COPY_TRANSFORMS', 'IK'} and not c.mute and c.influence > 0.5 for c in pb.constraints)):
            continue
        out.append(pb.name)
    return sorted(out, key=lambda n: (_level(n), controls.depth(obj.data.bones[n]), n))


def _level(n):
    """Legs can hang on the torso through a constraint, so it comes before them whatever its parents say."""
    n = n.removeprefix(CTRL)
    return 0 if n in _MASTERS else 1 if n == "CenterCtrl" else 2 if n in ("Torso", "LowerTorso") else 3


_MASTERS = ("Root", "Master", "MasterCtrl", "Bone")


def _master(obj):
    """How far the whole rig has been carried: mirroring happens about where it stands."""
    for n in (CTRL + "Root", "Master", "MasterCtrl", controls._master_of(obj) if body.is_r6(obj) else ""):
        pb = obj.pose.bones.get(n)
        if pb is not None:
            return pb.matrix @ pb.bone.matrix_local.inverted()
    return Matrix.Identity(4)


def _same_modes(obj):
    """A mirror needs both sides on the same kind of control."""
    for k in switching.mode_props(obj):
        if k.startswith("rk_ik_L_") and (obj[k] > 0.5) != (obj.get(k.replace("_L_", "_R_"), obj[k]) > 0.5):
            raise RuntimeError("One %s is in FK and the other in IK. Put both on the same first" % k[-3:])


def mirrored(obj, names):
    """{control: where it stands when the pose is mirrored}"""
    _same_modes(obj)
    bones, pbs = obj.data.bones, obj.pose.bones
    g = _master(obj)
    back, out = g.inverted(), {}
    for n in names:
        if n.removeprefix(CTRL) in _MASTERS:
            continue
        q = partner(obj, n)
        moved = back @ pbs[q].matrix @ bones[q].matrix_local.inverted()
        out[n] = g @ FLIP @ moved @ FLIP @ bones[n].matrix_local
    return out


def _scope(obj, only_selected):
    names = posable(obj)
    if not only_selected:
        return names
    picked = {pb.name for pb in obj.pose.bones if pb.select}
    out = [n for n in names if n in picked]
    if not out:
        raise RuntimeError("Select the controls first, or use the whole body")
    return out


def reset_pose(obj, only_selected=False):
    """Turns and moves back to rest, as Alt+R and Alt+G do: the whole body, or the selected controls."""
    names = _scope(obj, only_selected)
    for n in names:
        pb = obj.pose.bones[n]
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
    return len(names)


# ---------------------------------------------------------------- keys

def _animated(obj, n):
    return any(curves.bone_of(fc) == n for fc in curves.fcurves(obj))


def key(obj, n, frame, rotation=True):
    """Key a control where it has been put, if it is animated or auto-keying is on. A pose on an animated rig that isn't
    keyed is gone on the next frame."""
    pb = obj.pose.bones[n]
    if not (_animated(obj, n) or bpy.context.scene.tool_settings.use_keyframe_insert_auto):
        return False
    for path, i in switching._channels(pb):
        if path == "location" or rotation:
            fc = curves.ensure_fcurve(obj, pb.path_from_id(path), i, n)
            _set_key(fc, frame, getattr(pb, path)[i])
    return True


def _set_key(fc, frame, value):
    """Change the key at frame, handles and all; without one, put one in that leaves the rest of the curve alone."""
    if len(fc.keyframe_points):
        curves.split(fc, frame)
    k = next((k for k in fc.keyframe_points if abs(k.co.x - frame) < 0.01), None)
    if k is None:
        k = fc.keyframe_points.insert(frame, value, options={'FAST'})
    d = value - k.co.y
    k.co.y += d
    k.handle_left.y += d
    k.handle_right.y += d
    fc.update()


def put(obj, targets, frame, order=None):
    """Pose controls at these places (armature space), parents first, and key them. -> how many got a key"""
    n_keyed = 0
    for n in order or sorted(targets, key=lambda n: (_level(n), controls.depth(obj.data.bones[n]))):
        bpy.context.view_layer.update()
        pb = obj.pose.bones[n]
        switching._apply(obj, {n: switching._basis(pb, targets[n])})
    bpy.context.view_layer.update()
    for n in targets:
        n_keyed += key(obj, n, frame)
    return n_keyed


def _span(obj):
    span = curves.key_range(curves.bone_fcurves(obj))
    if span is None:
        raise RuntimeError("The rig has no animation open.")
    return math.floor(span[0]), math.ceil(span[1])


# ---------------------------------------------------------------- mirror

def mirror_pose(obj, only_selected=False):
    names = _scope(obj, only_selected)
    targets = mirrored(obj, names)
    put(obj, targets, bpy.context.scene.frame_current)
    return len(targets)


def mirror_clip(obj):
    """The whole animation, flipped. -> the furthest anything is from a perfect mirror, in studs"""
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    cb, (a, b) = curves.channelbag(obj), _span(obj)
    for k in switching.mode_props(obj):
        fc = cb.fcurves.find('["%s"]' % k)
        if fc is not None and len({p.co.y > 0.5 for p in fc.keyframe_points}) > 1:
            raise RuntimeError("This clip changes between FK and IK. Switch the whole clip to one first")
    action, slot, backup = obj.animation_data.action, obj.animation_data.action_slot_handle, obj.animation_data.action.copy()
    names, was = posable(obj), {}
    try:
        for f in range(a, b + 1):
            scene.frame_set(f)
            was[f] = mirrored(obj, names)
        names = list(was[a])
        keyed = {n: switching._frames_of(cb, {partner(obj, n)}) for n in names}
        # the body first: what hangs on it is measured against where it has gone
        worst = 0.0
        for level in (1, 2, 3):
            part = [n for n in names if _level(n) == level]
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
    scene.frame_set(now)
    return worst


# ---------------------------------------------------------------- in-between

def between(obj, amount, only_selected):
    """Each control part of the way from its key before this frame to the one after. -> how many"""
    scene, f, done = bpy.context.scene, bpy.context.scene.frame_current, 0
    for n in _scope(obj, only_selected):
        pb = obj.pose.bones[n]
        fcs = {(fc.data_path, fc.array_index): fc for fc in curves.fcurves(obj) if curves.bone_of(fc) == n}
        frames = sorted({k.co.x for fc in fcs.values() for k in fc.keyframe_points})
        before, after = [x for x in frames if x < f - 0.01], [x for x in frames if x > f + 0.01]
        if not before or not after:
            continue

        def values(path, x):
            now = getattr(pb, path)
            return [fcs[(pb.path_from_id(path), i)].evaluate(x) if (pb.path_from_id(path), i) in fcs else now[i] for i in range(len(now))]
        rot = switching._channels(pb)[-1][0]
        a, b = (Vector(values("location", x)) for x in (before[-1], after[0]))
        pb.location = a.lerp(b, amount)
        a, b = (values(rot, x) for x in (before[-1], after[0]))
        if rot == "rotation_quaternion":
            a, b = Quaternion(a).normalized(), Quaternion(b).normalized()
            q = a.slerp(b if a.dot(b) >= 0.0 else -b, amount)
            last = Quaternion(values(rot, f))
            pb.rotation_quaternion = q if q.dot(last) >= 0.0 else -q   # the way round its curve goes
        else:
            setattr(pb, rot, [x + (y - x) * amount for x, y in zip(a, b)])
        key(obj, n, f)
        done += 1
    scene.frame_set(f)
    return done


# ---------------------------------------------------------------- arms out of the body

def _arm_controls(obj, only_selected):
    """{arm: its control}"""
    out = {}
    for (side, limb), (arm,) in controls.R6_LIMBS.items():
        if limb != "arm":
            continue
        n = switching.fk_name(obj, arm)
        if only_selected and not obj.pose.bones[n].select:
            continue
        if obj.get("rk_ik_%s_arm" % side, 0.0) > 0.5:
            raise RuntimeError("The %s is in IK, where its shoulder can't slide. Put it in FK first" % arm.lower())
        out[arm] = n
    return out


def _slide(obj, arm, n, allowed, at):
    """Slide one arm on the evaluated frame. -> whether it moved, None if there is no way out"""
    boxes = body.now(obj, at)
    d = body.slide_out(boxes[arm], boxes["Torso"], allowed)
    if d is None:
        return None
    if np.linalg.norm(d) < 1e-4:
        return False
    pb = obj.pose.bones[n]
    target = Matrix.Translation(Vector(d) * at[1]) @ pb.matrix
    pb.location = switching._basis(pb, target).translation
    return True


def _deep(obj, arm, frames):
    parts = body.sample(obj, frames)
    return body.depth(parts[arm], parts["Torso"], body.TORSO)


def clear_arms(obj, allowed, whole_clip):
    """Slide arms sideways out of the torso, turned as they are, until they are no deeper in it than allowed (studs).
    A clip: on the arm's keys, and on the frames between where that isn't enough. -> (slid, the deepest left)"""
    scene, now, at = bpy.context.scene, bpy.context.scene.frame_current, body.boxes(obj)
    arms = _arm_controls(obj, False)
    if not whole_clip:
        bpy.context.view_layer.update()
        n = sum(bool(_slide(obj, arm, c, allowed, at)) and (key(obj, c, now, rotation=False) or True) for arm, c in arms.items())
        bpy.context.view_layer.update()
        boxes = body.now(obj, at)
        return n, max(float(body.depth(boxes[a][None], boxes["Torso"][None], body.TORSO)[0]) for a in arms)
    a, b = _span(obj)
    frames, slid, left = list(range(a, b + 1)), 0, 0.0
    for arm, c in arms.items():
        pb = obj.pose.bones[c]
        if not _animated(obj, c):
            continue
        todo = {f for f in switching._frames_of(curves.channelbag(obj), {c}) if a <= f <= b}
        for i in range(3):   # an arm that only turns has no keys for where it is
            fc = curves.ensure_fcurve(obj, pb.path_from_id("location"), i, c)
            if not len(fc.keyframe_points):
                for f in sorted(todo):
                    fc.keyframe_points.insert(f, pb.location[i], options={'FAST'})
                fc.update()
        for _ in range(8):
            for f in sorted(todo):
                scene.frame_set(f)
                if _slide(obj, arm, c, allowed, at):
                    key(obj, c, f, rotation=False)
                    slid += 1
            deep = _deep(obj, arm, frames)
            over = deep > allowed + 0.03
            if not over.any():
                break
            todo = {max(run, key=lambda f: deep[f - a]) for run in switching._runs([f for f, o in zip(frames, over) if o])}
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
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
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
        n = reset_pose(obj, context.window_manager.rigkit_pose_selected)
        return "Reset %d controls to the rest pose" % n


class RIGKIT_OT_pose_between(_PoseOp, bpy.types.Operator):
    """A pose between the key before this frame and the one after"""
    bl_idname = "rig_kit.pose_between"
    bl_label = "In-between"

    amount: bpy.props.FloatProperty(default=0.5, min=0.0, max=1.0)

    def go(self, context, obj):
        n = between(obj, self.amount, context.window_manager.rigkit_pose_selected)
        if not n:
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
        n, left = clear_arms(obj, allowed, self.clip)
        if left > allowed + 0.05:
            return "An arm is still %.2f studs in the body: turn it out a little" % left
        return "Slid the arms out%s" % (" on %d frames" % n if self.clip else "") if n else "The arms are clear already"


# ---------------------------------------------------------------- HUD panel

def build(B, context):
    wm, obj = context.window_manager, rig_of(context)
    if not RIGKIT_OT_pose_mirror.poll(context):
        B.text("Select an R6 or R15 rig to pose it." if obj is None or controls.kind_of(obj) == "Custom"
               else "Another rig moves this one. Select that one.", color="text")
        return
    has = {} if curves.bone_fcurves(obj) else {"disabled": True}
    B.block("Mirror", 190.0)
    B.buttons([("pose:mirror", "Mirror this pose", ("op", "rig_kit.pose_mirror", {}), {"style": "primary"}),
               ("pose:mirror_clip", "Mirror the animation", ("op", "rig_kit.pose_mirror", {"clip": True}), has)])
    B.block("Reset", 160.0)
    B.buttons([("pose:reset", "Reset pose", ("op", "rig_kit.pose_reset", {}), {"style": "primary"})])
    B.text("Alt+R and Alt+G in one", color="dim")
    B.block("In-between", 220.0)
    B.buttons([("pose:mid:%d" % (a * 100), label, ("op", "rig_kit.pose_between", {"amount": a}), has) for a, label in AMOUNTS], cols=3)
    B.segmented("pose:scope", ((False, "Whole body"), (True, "Selected")), wm.rigkit_pose_selected,
                lambda v: setattr(wm, "rigkit_pose_selected", v))
    if body.is_r6(obj):
        B.block("Arms out of the body", 220.0)
        B.steppers([("pose:deep", "Allow", "%.2f studs" % (wm.rigkit_pose_deep / 100.0), _deeper)])
        B.buttons([("pose:clear", "This pose", ("op", "rig_kit.pose_clear_arms", {}), {}),
                   ("pose:clear_clip", "Animation", ("op", "rig_kit.pose_clear_arms", {"clip": True}), has)], cols=2)


def _deeper(d):
    wm = bpy.context.window_manager
    wm.rigkit_pose_deep = wm.rigkit_pose_deep + d * 5
    hud.tag_redraw()


CLASSES = (RIGKIT_OT_pose_mirror, RIGKIT_OT_pose_reset, RIGKIT_OT_pose_between, RIGKIT_OT_pose_clear_arms)
_WM_PROPS = {"rigkit_pose_selected": lambda: bpy.props.BoolProperty(default=False),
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
