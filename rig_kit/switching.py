# SPDX-License-Identifier: GPL-3.0-or-later
"""Changing a rig's mode (FK / IK, legs that follow the torso) without touching the motion.

  1. look     every frame of the clip is played and the limb's pose written down
  2. solve    for each of those frames, where the other mode's controls have to be
  3. fit      as few keys as hold that within TOL, starting from the frames that were keyed already
              (a mode that was used before keeps its own keys wherever they are still right)
  4. check    the clip is played again; a switch that moved the limb is undone and reported, never left behind

The keys of the mode you leave stay in the action. Coming back without having changed anything finds them still right and
uses them as they are, so going back and forth costs nothing; an edit only rewrites the keys around it.
A leg without a single key gets none (zter, 2026-12-29: leg keys appeared on every switch): its controls are only put where
the limb is on the frame you see, and from there it does what the new mode does. Back again gives the pose it had. (An arm does get keys: a hand left behind by the torso is no use.)
The mode itself is keyed in every action (stamp), so each animation opens in the mode it was made in.
"""
import json
import math

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

from . import curves, leg_ik, noise, shared
from .rig_names import ring_name

TOL_LOC, TOL_ROT = 0.002, 0.001   # studs, and quaternion / radian units: about a tenth of a degree
SAME = 0.01                       # studs: the old keys of a mode still give this pose
# Going to FK, the stretches that were edited in IK are fitted this much more exactly (tolerances and SAME divided by
# it): the FK keys give back what was made in IK to about 0.0001 studs. Finding those stretches still uses SAME, so an
# unedited IK -> FK round trip keeps the old FK keys. Going to IK keeps the plain tolerances, so the IK controls stay
# light to edit (100 here would key them on every frame).
EXACT_FK = 100.0
NEAR = 12                         # frames: how far an edit may reach for a key that is there already
LIMIT = 0.05                      # studs: further off than this and the switch is undone


class SwitchError(RuntimeError):
    pass


# ---------------------------------------------------------------- modes, per action

def mode_props(obj):
    return [prop for prop in obj.keys() if prop == "rk_unparent" or prop.startswith("rk_ik_")]


def _path(prop):
    return '["%s"]' % prop


HEAD = "rk_head_free"       # 1: the head doesn't inherit the torso's rotation. Not in mode_props: it is no FK / IK mode
HEAD_WAS = "rk_head_was"    # a head without keys: how it was posed before its last switch, and after


def head_name(obj):
    """What poses the head, or None if nothing it could inherit from holds it."""
    bone = obj.data.bones.get(fk_name(obj, "Head"))
    return bone.name if bone is not None and bone.parent is not None else None


def _head_path(name):
    return 'bones["%s"].use_inherit_rotation' % name


def head_free_at(obj, name, frame):
    """Whether a bone ignores its parent's rotation on a frame"""
    if HEAD in obj and name == head_name(obj):
        return mode_at(obj, HEAD, frame)
    return not obj.data.bones[name].use_inherit_rotation


def head_ever_free(obj):
    """The head's control if it ignores the torso's rotation anywhere in the open animation, else None"""
    name = head_name(obj) if obj is not None and HEAD in obj else None
    if name is None:
        return None
    channelbag = curves.channelbag(obj)
    fcurve = channelbag.fcurves.find(_path(HEAD)) if channelbag is not None else None
    values = [point.co.y for point in fcurve.keyframe_points] if fcurve is not None and len(fcurve.keyframe_points) else [obj[HEAD]]
    return name if max(values) > 0.5 else None


def why_no_head(obj):
    """Why the head's Inherit Rotation can't be switched, or None if it can"""
    name = head_name(obj)
    if name is None:
        return "This rig has no head that hangs on a torso"
    if HEAD in obj:
        return None
    arm = obj.data
    if arm.library is not None or arm.override_library is not None:
        return "This rig's bones come from another file, so they can't be changed here"
    if any(other != obj and other.data == arm for other in bpy.data.objects):
        return "Another rig uses the same bones. Make this one single first (Object > Relations > Make Single User)"
    if arm.animation_data is not None and arm.animation_data.drivers.find(_head_path(name)) is not None:
        return "This rig switches its head by itself"
    return None


def add_head(obj):
    """Let HEAD say whether the head inherits rotation, so every animation can have its own answer (the bone's setting
    is one for all of them). Nothing moves: each animation gets the answer the bone has now."""
    reason = why_no_head(obj)
    if reason:
        raise SwitchError(reason)
    if HEAD in obj:
        return
    from . import controls
    name = head_name(obj)
    controls._prop(obj, HEAD, 0.0 if obj.data.bones[name].use_inherit_rotation else 1.0, "The head doesn't inherit the torso's rotation")
    controls._drive(obj, obj.data, "h < 0.5", _head_path(name), h=HEAD)
    obj.update_tag()
    bpy.context.view_layer.update()
    stamp(obj)


def drop_head(obj, actions):
    """Take add_head's switch off a rig that keeps its head bone: the bone's setting stays as it is now, and the
    animations ([(action, slot handle)]) that say something else are turned over to it."""
    if HEAD not in obj:
        return
    name, free, anim = head_name(obj), obj[HEAD] > 0.5, obj.animation_data
    open_one = (anim.action, anim.action_slot_handle) if anim is not None else None
    for action, slot in actions:
        anim.action = action
        anim.action_slot_handle = slot
        channelbag = curves.channelbag(obj)
        fcurve = channelbag.fcurves.find(_path(HEAD)) if channelbag is not None else None
        if fcurve is not None and any((point.co.y > 0.5) != free for point in fcurve.keyframe_points):
            switch(obj, {HEAD: float(free)}, True, limit=1e9)
        fcurve = curves.channelbag(obj).fcurves.find(_path(HEAD)) if channelbag is not None else None
        if fcurve is not None:
            curves.channelbag(obj).fcurves.remove(fcurve)
    if open_one is not None and open_one[0] is not None:
        anim.action, anim.action_slot_handle = open_one
    obj.data.driver_remove(_head_path(name))
    obj.data.bones[name].use_inherit_rotation = not free
    for prop in (HEAD, HEAD_WAS):
        if prop in obj:
            del obj[prop]
    obj.update_tag()
    bpy.context.view_layer.update()


def mode_at(obj, prop, frame):
    channelbag = curves.channelbag(obj)
    fcurve = channelbag.fcurves.find(_path(prop)) if channelbag is not None else None
    return (fcurve.evaluate(frame) if fcurve is not None and len(fcurve.keyframe_points) else obj[prop]) > 0.5


def _key_mode(channelbag, prop, frame, value):
    fcurve = channelbag.fcurves.find(_path(prop)) or channelbag.fcurves.new(_path(prop))
    if fcurve.group is None:
        fcurve.group = channelbag.groups.get("Rig modes") or channelbag.groups.new("Rig modes")
    fcurve.keyframe_points.insert(frame, float(value), options={'FAST'}).interpolation = 'CONSTANT'
    fcurve.update()
    return fcurve


def _bags(action):
    for layer in action.layers:
        for strip in layer.strips:
            yield from getattr(strip, "channelbags", [])


def stamp(obj):
    """Write the mode the rig is in into every action of this rig that doesn't say. Without it an action shows in
    whatever mode the last one left behind."""
    props = {prop: float(obj[prop] > 0.5) for prop in mode_props(obj) + ([HEAD] if HEAD in obj else [])}
    mine = obj.animation_data.action if obj.animation_data else None
    others = {other.animation_data.action for other in bpy.data.objects if other != obj and other.animation_data
              and other.animation_data.action and not any(prop in other for prop in props)}
    legs = {fk_name(obj, name) for limb_bones in limbs_of(obj).values() for name in limb_bones}
    if HEAD in obj:   # an animation of only the torso shows it too
        head = obj.data.bones[head_name(obj)]
        legs |= {head.name, *(bone.name for bone in head.parent_recursive)}
    for action in bpy.data.actions:
        if action.library is not None or action in others and action != mine:
            continue
        for channelbag in _bags(action):
            own = action == mine and channelbag.slot_handle == obj.animation_data.action_slot_handle
            if not own and (action in others or not any(curves.bone_of(fcurve) in legs for fcurve in channelbag.fcurves)):
                continue
            keyed_span = curves.key_range([fcurve for fcurve in channelbag.fcurves if curves.bone_of(fcurve) is not None])
            for prop, value in props.items():
                fcurve = channelbag.fcurves.find(_path(prop))
                if fcurve is None or not len(fcurve.keyframe_points):
                    _key_mode(channelbag, prop, keyed_span[0] if keyed_span else bpy.context.scene.frame_start, value)


_seen = {}


def _stamp_later(name):
    def go():
        obj = bpy.data.objects.get(name)
        if obj is not None and ("rk_limbs" in obj or HEAD in obj) and obj.animation_data and obj.animation_data.action:
            anim = obj.animation_data
            if anim.action_slot is None and len(anim.action.slots) == 1 and anim.action.slots[0].target_id_type in {'OBJECT', 'UNSPECIFIED'}:
                anim.action_slot = anim.action.slots[0]   # Blender leaves it empty when the last action's slot had another name
            channelbag = curves.channelbag(obj, create=True)
            legs = {fk_name(obj, n) for ns in limbs_of(obj).values() for n in ns}
            if "rk_took" in obj and not any(curves.bone_of(fcurve) in legs or (curves.bone_of(fcurve) or "").startswith("CTRL-IK-") for fcurve in channelbag.fcurves):
                from . import controls   # made on the rig's own IK, which FK now lies over
                controls.bring_legs(obj)
            else:
                stamp(obj)
        return None
    return go


@persistent
def _watch(scene, depsgraph):
    """Another action on the rig: it plays (Blender can leave its slot empty), and a new one gets the current mode."""
    obj = depsgraph.view_layer.objects.active
    if obj is None or obj.type != 'ARMATURE' or "rk_limbs" not in obj and HEAD not in obj:
        return
    action = obj.animation_data.action if obj.animation_data else None
    key = action.name if action is not None else None
    if _seen.get(obj.name) != key:
        _seen[obj.name] = key
        if action is not None and (obj.animation_data.action_slot is None or not any(fc.data_path.startswith('["rk_ik_') for fc in curves.fcurves(obj))):
            bpy.app.timers.register(_stamp_later(obj.name), first_interval=0.0)


# ---------------------------------------------------------------- limbs and their controls

def limbs_of(obj):
    from .controls import R6_LIMBS, R15_LIMBS
    bones = obj.data.bones
    for table in (R6_LIMBS, R15_LIMBS):
        limbs = {"%s_%s" % limb_key: limb_bones for limb_key, limb_bones in table.items() if "rk_ik_%s_%s" % limb_key in obj and all(name in bones for name in limb_bones)}
        if limbs:
            return limbs
    return {}


def fk_name(obj, name):
    """What poses a part in FK: its ring, or the bone itself on a rig that kept its own controls."""
    ring = ring_name(name)
    return ring if ring in obj.data.bones else name


def controls_for(obj, tag, ik):
    if not ik:
        return [fk_name(obj, name) for name in limbs_of(obj)[tag]]
    return [name for name in (leg_ik.control_name(kind, tag) for kind in ("IK", "Hip", "Pole")) if name in obj.data.bones]


def _basis(pose_bone, target, parent=None):
    """The channels that put a bone at target, from what is evaluated right now. parent: where its parent will be.
    Through Blender's own conversion, so Inherit Rotation and Local Location count (zter's legs have the latter off)."""
    bone, parents = pose_bone.bone, {}
    if bone.parent is not None:
        parents = {"parent_matrix": parent or pose_bone.parent.matrix, "parent_matrix_local": bone.parent.matrix_local}
    if any(constraint.type == 'CHILD_OF' and not constraint.mute and constraint.influence > 0 for constraint in pose_bone.constraints):
        free = bone.convert_local_to_pose(pose_bone.matrix_basis, bone.matrix_local, **parents)
        target = free @ pose_bone.matrix.inverted() @ target   # Child Of multiplies on the left, whatever it follows
    return bone.convert_local_to_pose(target, bone.matrix_local, invert=True, **parents)


def solve(obj, tag, ik, pose):
    """Basis matrices of the limb's controls for a pose, with the new mode on and its frame evaluated."""
    pose_bones, limb_bones = obj.pose.bones, limbs_of(obj)[tag]
    if not ik:
        bases = {}
        for i, name in enumerate(limb_bones):
            bases[fk_name(obj, name)] = _basis(pose_bones[fk_name(obj, name)], pose[name], pose[limb_bones[i - 1]] if i else None)
        return bases
    if leg_ik.has(obj, tag):
        from .controls import stud
        targets = leg_ik.targets(obj, limb_bones[0], tag, pose[limb_bones[0]], stud(obj))
        return _refined_leg(obj, tag, limb_bones[0], pose[limb_bones[0]], targets)
    from .controls import snap_ik   # a real knee or elbow: measured with the solver running
    snap_ik(obj, tag, pose)
    return {name: pose_bones[name].matrix_basis.copy() for name in controls_for(obj, tag, True)}


REFINE_STEPS = 4      # at most this many corrections of an IK leg's hip, per solve
REFINE_DONE = 1e-6    # radians: an IK leg this close to the turn it should have is done


def _leg_bases(pose_bones, tag, targets):
    bases = {name: _basis(pose_bones[name], matrix, targets[leg_ik.control_name("IK", tag)] if name.startswith("CTRL-Pole-") else None)
             for name, matrix in targets.items()}
    hip = leg_ik.control_name("Hip", tag)
    bases[hip] = Matrix.Translation(bases[hip].translation)
    return bases


def _refined_leg(obj, tag, leg, wanted, targets):
    """Basis matrices of an IK leg's controls that put the leg at wanted (armature space), corrected by measuring.
    The leg aims at a knee the solver places, and a nearly straight chain leaves it a few thousandths of a stud off
    (more than a switch should move anything). So: solve, see how far the leg's turn is off, swing the hip about the
    foot by that much, again. The controls are put back as they were after measuring."""
    pose_bones = obj.pose.bones
    names = list(targets)
    before = {name: pose_bones[name].matrix_basis.copy() for name in names}
    hip_name, foot_name = leg_ik.control_name("Hip", tag), leg_ik.control_name("IK", tag)
    bases = _leg_bases(pose_bones, tag, targets)
    want_turn = wanted.to_quaternion()
    try:
        for _ in range(REFINE_STEPS):
            _apply(obj, bases)
            bpy.context.view_layer.update()
            off_turn = want_turn @ pose_bones[leg].matrix.to_quaternion().inverted()
            if off_turn.angle < REFINE_DONE or off_turn.angle > 0.5:   # done, or something else is wrong: leave it
                break
            foot_at = targets[foot_name].translation
            hip = targets[hip_name]
            moved = foot_at + off_turn @ (hip.translation - foot_at)
            targets[hip_name] = Matrix.Translation(moved) @ hip.to_3x3().to_4x4()
            bases = _leg_bases(pose_bones, tag, targets)
    finally:
        for name, basis in before.items():
            pose_bones[name].matrix_basis = basis
    return bases


def _apply(obj, bases):
    for name, matrix in bases.items():
        location, rotation, _ = matrix.decompose()
        pose_bone = obj.pose.bones[name]
        pose_bone.matrix_basis = Matrix.LocRotScale(location, rotation, pose_bone.scale)


def look(obj, tags):
    """The pose of each limb's parts, as Roblox will get them."""
    limbs = limbs_of(obj)
    return {tag: {name: obj.pose.bones[name].matrix.copy() for name in limbs[tag]} for tag in tags}


def off(obj, before, after, stud_size):
    """The furthest any part of a limb is from where it was, in studs."""
    far = 0.0
    for name in before:
        rest = obj.data.bones[name].matrix_local
        move = (after[name] @ rest.inverted()) - (before[name] @ rest.inverted())
        for point in ((0, 0, 0), (stud_size, 0, 0), (0, stud_size, 0), (0, 0, -2 * stud_size)):
            moved = move @ (rest.translation + Vector(point)).to_4d()
            far = max(far, Vector(moved[:3]).length / stud_size)
    return far


# ---------------------------------------------------------------- keys from samples

def _channels(pose_bone):
    rotation = {'QUATERNION': ("rotation_quaternion", 4), 'AXIS_ANGLE': ("rotation_axis_angle", 4)}.get(
        pose_bone.rotation_mode, ("rotation_euler", 3))
    return [("location", i) for i in range(3)] + [(rotation[0], i) for i in range(rotation[1])]


def _values(pose_bone, basis, last):
    """A basis matrix as the bone's own channels, turned the same way round as the frame before."""
    location, turn, _ = basis.decompose()
    if pose_bone.rotation_mode == 'QUATERNION':
        if last is not None and sum(this * that for this, that in zip(turn, last[3:])) < 0:
            turn.negate()
        return (*location, *turn)
    if pose_bone.rotation_mode == 'AXIS_ANGLE':
        axis, angle = turn.to_axis_angle()
        return (*location, angle, *axis)
    from mathutils import Euler
    euler = turn.to_euler(pose_bone.rotation_mode, Euler(last[3:], pose_bone.rotation_mode)) if last is not None else turn.to_euler(pose_bone.rotation_mode)
    return (*location, *euler)


def _slope(samples, at, towards):
    """Speed of v at i, looking towards j (per frame)."""
    step = 1 if towards > at else -1
    if abs(towards - at) < 2:
        return (samples[at + step] - samples[at]) * step
    return (-3 * samples[at] + 4 * samples[at + step] - samples[at + 2 * step]) / 2 * step


def _held(samples, start, end, tolerance):
    return abs(samples[end] - samples[start]) > tolerance and end - start > 1 and all(abs(samples[between] - samples[start]) < tolerance * 0.1 for between in range(start + 1, end))


def _miss(samples, start, end, tolerance):
    """(how far the curve between keys i and j runs from v, in tolerances, and where)"""
    if end - start < 2 or _held(samples, start, end, tolerance):
        return 0.0, start
    span, start_slope, end_slope = end - start, _slope(samples, start, end), _slope(samples, end, start)
    worst = (0.0, start)
    for frame in range(start + 1, end):
        t_along = (frame - start) / span
        curve_value = ((2 * t_along ** 3 - 3 * t_along * t_along + 1) * samples[start] + (t_along ** 3 - 2 * t_along * t_along + t_along) * span * start_slope
             + (3 * t_along * t_along - 2 * t_along ** 3) * samples[end] + (t_along ** 3 - t_along * t_along) * span * end_slope)
        worst = max(worst, (abs(curve_value - samples[frame]) / tolerance, frame))
    return worst


def fit(columns, tolerances, knots):
    """The keys that hold every column of samples: knots, plus the worst frame of each stretch until none is off."""
    knots = sorted(set(knots) | {0, len(columns[0]) - 1})
    done, todo = [], list(zip(knots, knots[1:]))
    while todo:
        start, end = todo.pop()
        miss, worst_frame = max((_miss(column, start, end, tolerance) for column, tolerance in zip(columns, tolerances)), default=(0.0, start))
        if miss > 1.0:
            todo += [(start, worst_frame), (worst_frame, end)]
        else:
            done.append(start)
    return sorted(set(done) | {knots[-1]})


def write(fcurve, first, samples, knots, tolerance):
    """Put fitted keys on a curve between its first and last knot; keys outside keep their shape."""
    first_frame, last_frame = first + knots[0], first + knots[-1]
    old = {round(key.co.x): (key.co.y, key.handle_left.copy(), key.handle_right.copy(), key.interpolation, key.easing)
           for key in fcurve.keyframe_points if abs(key.co.x - round(key.co.x)) < 0.01}
    frames = [key.co.x for key in fcurve.keyframe_points]
    before_lo, after_hi = any(frame < first_frame - 0.01 for frame in frames), any(frame > last_frame + 0.01 for frame in frames)
    if before_lo and first_frame not in old:
        curves.split(fcurve, first_frame - 1)
    if after_hi and last_frame not in old:
        curves.split(fcurve, last_frame + 1)
    for index in reversed(range(len(fcurve.keyframe_points))):
        if first_frame - 0.01 < fcurve.keyframe_points[index].co.x < last_frame + 0.01:
            fcurve.keyframe_points.remove(fcurve.keyframe_points[index], fast=True)
    start = len(fcurve.keyframe_points)
    fcurve.keyframe_points.add(len(knots))
    for number, knot in enumerate(knots):
        key = fcurve.keyframe_points[start + number]
        before, after = knots[number - 1] if number else None, knots[number + 1] if number + 1 < len(knots) else None
        slope_left = _slope(samples, knot, before) if before is not None and not _held(samples, before, knot, tolerance) else None
        slope_right = _slope(samples, knot, after) if after is not None else None
        reach_left, reach_right = (knot - before) / 3 if before is not None else 1.0, (after - knot) / 3 if after is not None else 1.0
        # (a slope counts over its whole handle: a hair of one left at the start of a long hold would drift the hold away)
        smooth = slope_left is not None and slope_right is not None and abs(slope_left - slope_right) < max(
            tolerance / max(1.0, reach_left, reach_right), 0.1 * max(abs(slope_left), abs(slope_right)))
        if slope_left is None:
            slope_left = 0.0 if slope_right is None else slope_right
        if slope_right is None:
            slope_right = slope_left
        key.co = (first + knot, samples[knot])
        key.handle_left_type = key.handle_right_type = 'FREE'
        key.handle_left, key.handle_right = (first + knot - reach_left, samples[knot] - slope_left * reach_left), (first + knot + reach_right, samples[knot] + slope_right * reach_right)
        key.interpolation = 'CONSTANT' if after is not None and _held(samples, knot, after, tolerance) else 'BEZIER'
        was = old.get(first + knot)
        if was is not None and before is None and before_lo:   # the side that faces the keys that stay
            key.handle_left, smooth = was[1], False
        if was is not None and after is None and after_hi:
            key.handle_right, key.interpolation, key.easing, smooth = was[2], was[3], was[4], False
        if smooth:
            key.handle_left_type = key.handle_right_type = 'ALIGNED'
    fcurve.keyframe_points.sort()
    fcurve.update()


def _stale(bad, keyed, run):
    """The stretches of a run to write again: the frames that are off, out to the keys on either side if they are near."""
    stretches = []
    for part in _runs(bad):
        first = max([frame for frame in keyed if max(run[0], part[0] - NEAR) <= frame < part[0]], default=max(part[0] - 1, run[0]))
        last = min([frame for frame in keyed if part[-1] < frame <= min(run[-1], part[-1] + NEAR)], default=min(part[-1] + 1, run[-1]))
        if stretches and first <= stretches[-1][1]:
            stretches[-1][1] = max(last, stretches[-1][1])
        else:
            stretches.append([first, last])
    return [list(range(first, last + 1)) for first, last in stretches]


# ---------------------------------------------------------------- the switch

def _grown(bad, distance, tight):
    """bad frames, and on either side of each stretch of them the frames an edit still moves by more than tight:
    an edit fades out over its neighbours, and those must follow it too."""
    out = set(bad)
    for frame in bad:
        for step in (-1, 1):
            near = frame + step
            while near in distance and near not in out and distance[near] > tight:
                out.add(near)
                near += step
    return sorted(out)


def _runs(frames):
    """Frames split into unbroken runs."""
    runs = []
    for frame in frames:
        if runs and runs[-1][-1] == frame - 1:
            runs[-1].append(frame)
        else:
            runs.append([frame])
    return runs


def _frames_of(channelbag, names):
    return curves.keyed_frames([fcurve for fcurve in channelbag.fcurves if curves.bone_of(fcurve) in names])


def _sample(obj, channelbag, tag, ik, frames, pose_bones, was):
    """Every channel of a limb's controls on every one of these frames: {control: [samples of each channel]}."""
    rows = {pose_bone.name: [] for pose_bone in pose_bones}
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        bases = solve(obj, tag, ik, was[frame][tag])
        for pose_bone in pose_bones:
            rows[pose_bone.name].append(_values(pose_bone, bases[pose_bone.name], rows[pose_bone.name][-1] if rows[pose_bone.name] else _turned(channelbag, pose_bone, frame)))
    return {name: list(zip(*row)) for name, row in rows.items()}


def _key(obj, pose_bones, cols, frames, hold, stud_size, exact=1.0):
    """Key samples on a limb's controls, on the frames in hold at least; exact divides the tolerances.
    -> the keyed frames"""
    first, tolerances = frames[0], [TOL_LOC * stud_size / exact] * 3 + [TOL_ROT / exact] * 4
    still = {name for name, channels in cols.items() if all(max(samples) - min(samples) < tolerance * 0.1 for samples, tolerance in zip(channels, tolerances))}
    moving = [(samples, tolerance) for name, channels in cols.items() if name not in still for samples, tolerance in zip(channels, tolerances)]
    knots = fit([samples for samples, _ in moving], [tolerance for _, tolerance in moving],
                [f - first for f in hold if first <= f <= frames[-1]]) if moving else []
    for pose_bone in pose_bones:
        for (data_path, i), samples, tolerance in zip(_channels(pose_bone), cols[pose_bone.name], tolerances):
            fcurve = curves.ensure_fcurve(obj, pose_bone.path_from_id(data_path), i, pose_bone.name)
            write(fcurve, first, samples, sorted({0, len(samples) - 1}) if pose_bone.name in still else knots, tolerance)
    return {first + i for i in knots} | {first, frames[-1]}


def _set_keys(fcurve, values):
    """{frame: value} onto an F-curve: a key already on that frame moves with its handles (the curve keeps its
    shape), others are inserted. Existing keys first: inserting can move the key list, which leaves old references
    pointing at the wrong keys."""
    points = {round(point.co.x): index for index, point in enumerate(fcurve.keyframe_points)}
    for frame, wanted in values.items():
        if frame in points:
            point = fcurve.keyframe_points[points[frame]]
            delta = wanted - point.co.y
            point.co.y += delta
            point.handle_left.y += delta
            point.handle_right.y += delta
    fcurve.update()
    left = [frame for frame in values if frame not in points]
    while True:   # a key can put a frame off that was right before it (an empty curve says 0 everywhere): look again
        off_now = [frame for frame in left if abs(fcurve.evaluate(frame) - values[frame]) > 1e-5]   # else it is right there already
        if not off_now:
            break
        for frame in off_now:
            if abs(fcurve.evaluate(frame) - values[frame]) > 1e-5:
                fcurve.keyframe_points.insert(frame, values[frame])
                fcurve.update()
            left.remove(frame)


def _shield(fcurve, run, before, after):
    """Keep a curve's shape up to the frame before a run that gets keys, and from the frame after it (None: that side
    has nothing to keep)."""
    for frame in (before, after):
        if frame is not None:
            curves.split(fcurve, frame)
    points = sorted(fcurve.keyframe_points, key=lambda point: point.co.x)
    kept = [point for point in points if before is not None and point.co.x < run[0] - 0.01][-1:]
    kept += [point for point in points if after is not None and point.co.x > run[-1] + 0.01][:1]
    for point in kept:
        point.handle_left_type = point.handle_right_type = 'FREE'


def _together(jobs):
    """Run jobs side by side, playing each frame once for all that want it. A job is a generator that yields
    (frames, read): read(frame) is called with each of those frames evaluated, then the job goes on.
    -> {name: what the job returned}"""
    scene, asked, done = bpy.context.scene, {}, {}

    def go_on(name):
        try:
            frames, read = next(jobs[name])
            asked[name] = (set(frames), read)
        except StopIteration as end:
            asked.pop(name, None)
            done[name] = end.value
    for name in jobs:
        go_on(name)
    while asked:
        for frame in sorted(set().union(*(frames for frames, _ in asked.values()))):
            scene.frame_set(frame)
            for frames, read in asked.values():
                if frame in frames:
                    read(frame)
        for name in list(asked):
            go_on(name)
    return done


def _fill_on_keys(obj, cb, tag, frames, was, keyed, ik=False, before=None, after=None):
    """Key one limb's controls in the new mode (FK bones, or IK foot / hip / knee) with as few keys as hold the pose:
    first only on the frames those controls are keyed on already; then, one at a time, the frame the limb is
    furthest off on, of the frames something of that limb was keyed on in either mode. Never any other frame, and a
    curve that already says the right value gets no key (zter, 2026-12-20: no baked keys, either way).
    Between those keys the limb follows its own curves, not the old mode's path.
    before / after: the frame next to these, when the controls pose the limb already somewhere on that side: their
    curves keep their shape from there on.
    A job for _together: playing frames is what a switch costs, so where the controls go is worked out once per frame,
    and after a new key only the frames it changed are looked at again."""
    from .controls import stud
    stud_size = stud(obj)
    pose_bones = [obj.pose.bones[name] for name in controls_for(obj, tag, ik)]
    names = {pose_bone.name for pose_bone in pose_bones}
    channels = [(pose_bone, pose_bone.path_from_id(data_path), data_path, index) for pose_bone in pose_bones for data_path, index in _channels(pose_bone)]
    candidates = sorted({frame for frame in frames if frame in keyed}) or sorted({frames[0], frames[-1]})
    own = sorted({round(frame) for frame in _frames_of(cb, names)} & set(candidates))
    still = {pose_bone.name: [getattr(pose_bone, data_path)[index] for data_path, index in _channels(pose_bone)] for pose_bone in pose_bones}
    chosen = own or [candidates[0]]
    solved, distance, seen = {}, {}, {}   # by frame: the controls' matrices; how far the limb is off; the channels it was off with

    def work_out(frame):
        bases = solve(obj, tag, ik, was[frame][tag])
        solved[frame] = {pose_bone.name: bases[pose_bone.name] if pose_bone.name in bases else pose_bone.matrix_basis.copy() for pose_bone in pose_bones}

    def measure(frame):
        distance[frame] = off(obj, was[frame][tag], look(obj, [tag])[tag], stud_size)

    def write(chosen):
        last, rows = {}, {}
        for frame in chosen:
            for pose_bone in pose_bones:
                last[pose_bone.name] = rows.setdefault(pose_bone.name, {})[frame] = _values(pose_bone, solved[frame][pose_bone.name], last.get(pose_bone.name))
        for pose_bone in pose_bones:
            for channel, (data_path, index) in enumerate(_channels(pose_bone)):
                path = pose_bone.path_from_id(data_path)
                fcurve = cb.fcurves.find(path, index=index)
                wanted = {frame: rows[pose_bone.name][frame][channel] for frame in chosen}
                if fcurve is None:
                    if all(abs(value - getattr(pose_bone, data_path)[index]) < 1e-5 for value in wanted.values()):
                        continue   # never animated, and doesn't need to be
                    fcurve = cb.fcurves.new(path, index=index)
                    fcurve.group = cb.groups.get(pose_bone.name) or cb.groups.new(pose_bone.name)
                    for frame in (before, after):   # it stood still there
                        if frame is not None:
                            fcurve.keyframe_points.insert(frame, still[pose_bone.name][channel])
                    fcurve.update()
                _shield(fcurve, frames, before, after)
                _set_keys(fcurve, wanted)

    def changed(rest):
        """The frames whose channels say something else than when the limb was last measured there."""
        found = [(cb.fcurves.find(path, index=index), getattr(pose_bone, data_path)[index]) for pose_bone, path, data_path, index in channels]
        out = []
        for frame in rest:
            now = [fcurve.evaluate(frame) if fcurve is not None else value for fcurve, value in found]
            if frame not in seen or any(abs(this - that) > 1e-7 for this, that in zip(now, seen[frame])):
                seen[frame] = now
                out.append(frame)
        return out
    for _ in range(len(candidates)):
        new = [frame for frame in chosen if frame not in solved]
        if new:
            yield new, work_out
        write(chosen)
        rest = [frame for frame in candidates if frame not in chosen]
        again = changed(rest)
        if again:
            yield again, measure
        worst, worst_frame = SAME, None
        for frame in rest:
            if distance[frame] > worst:
                worst, worst_frame = distance[frame], frame
        if worst_frame is None:
            break
        chosen = sorted(set(chosen) | {worst_frame})
    return candidates


def _fill(obj, cb, tag, ik, frames, was, hold, stud_size):
    """Key one limb's controls so that it stands as in was on all of these frames."""
    pose_bones = [obj.pose.bones[name] for name in controls_for(obj, tag, ik)]
    cols = _sample(obj, cb, tag, ik, frames, pose_bones, was)
    hold = set(hold)
    exact = 1.0 if ik else EXACT_FK
    same = SAME / exact
    for _ in range(6):   # keys, a look at them, and more where the frames between still drift
        knots = _key(obj, pose_bones, cols, frames, hold, stud_size, exact)
        miss = {}
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            miss[frame] = off(obj, was[frame][tag], look(obj, [tag])[tag], stud_size)
        floor = max(miss[frame] for frame in knots)   # an elbow's solver is never exact, and more keys don't help that
        more = {frame for frame, distance in miss.items() if distance > max(0.8 * same, floor + 0.2 * same) and frame not in knots}
        if not more:
            break
        hold |= more


def _turned(channelbag, pose_bone, frame):
    """The values a control has at a frame already, so new keys turn the same way round as the ones beside them."""
    fcurve_list = [channelbag.fcurves.find(pose_bone.path_from_id(data_path), index=index) for data_path, index in _channels(pose_bone)]
    return None if any(fcurve is None for fcurve in fcurve_list) else [fcurve.evaluate(frame) for fcurve in fcurve_list]


LEFT = "rk_unkeyed"   # {limb: where its controls (of both modes) were after its last switch}, for the ones without keys


def _where(obj, tag):
    """What a limb's controls say, in both modes, as numbers"""
    names = [name for ik in (False, True) for name in controls_for(obj, tag, ik)]
    return [obj.get("rk_unparent", 0.0)] + [round(value, 5) for name in names for row in obj.pose.bones[name].matrix_basis for value in row]


def _untouched(obj, tag):
    """Whether nothing of this limb was moved since its last switch: the mode before still has its pose"""
    try:
        before = json.loads(obj.get(LEFT, "{}")).get(tag)
    except ValueError:
        return False
    now = _where(obj, tag)
    return before is not None and len(before) == len(now) and all(abs(this - that) < 2e-5 for this, that in zip(before, now))


def _remember(obj, tags):
    try:
        said = json.loads(obj.get(LEFT, "{}"))
    except ValueError:
        said = {}
    said.update({tag: _where(obj, tag) for tag in tags})
    obj[LEFT] = json.dumps(said)


def _convert(obj, values, tags, start, end, stud_size, now=None, fill=True):
    """Turn [start, end] over to the new modes. -> most studs any frame moved
    fill: a leg without keys gets some where the rest of the rig has, to keep its motion; else none, only the pose on
    frame now (this returns how far it is off there; on other frames it may move another way)."""
    scene, channelbag = bpy.context.scene, curves.channelbag(obj)
    span = range(min(start, end), end + 1)

    def state(tag, frame, new=False):
        def get(prop):
            return values[prop] > 0.5 if new and prop in values else mode_at(obj, prop, frame) if prop in obj else False
        is_ik = get("rk_ik_" + tag)
        return is_ik, (not is_ik and tag.endswith("_leg") and get("rk_unparent"))
    todo = {tag: [frame for frame in span if state(tag, frame) != state(tag, frame, True)] for tag in tags}
    aim = {tag: values.get("rk_ik_" + tag, obj["rk_ik_" + tag]) > 0.5 for tag in tags}
    was = {}
    everything = list(limbs_of(obj))
    rig_keyed = curves.keyed_frames(curves.bone_fcurves(obj))
    first = min([start] + rig_keyed[:1])
    before_run = {tag: any(state(tag, frame) == state(tag, frame, True) for frame in range(first, start)) for tag in tags}
    bare = {tag for tag in tags if todo[tag] and not fill and tag.endswith("_leg") and not _frames_of(channelbag, {name for ik in (True, False) for name in controls_for(obj, tag, ik)})}
    kept = {tag for tag in bare if state(tag, now)[0] != aim[tag] and "rk_unparent" not in values and _untouched(obj, tag)}
    # in its new mode earlier in the clip, and moved since: its one pose can't serve both, so that limb does get keys
    bare -= {tag for tag in bare if before_run[tag] and tag not in kept}

    def used_before(tag):
        return all(channelbag.fcurves.find(pose_bone.path_from_id(data_path), index=index)
                   for pose_bone in (obj.pose.bones[name] for name in controls_for(obj, tag, aim[tag])) for data_path, index in _channels(pose_bone)[3:])
    again = {tag for tag in tags if tag not in bare and used_before(tag)}
    # every frame where a limb was in its new mode before (where are those keys still right?), else only where keys can go
    ends = {edge for frames in todo.values() for run in _runs(frames) for edge in (run[0], run[-1])}
    looked = range(first, end + 1) if again else sorted({frame for frame in rig_keyed if first <= frame <= end} | ends | {start})
    looked = sorted(set(looked) | ({now} if bare else set()))
    for frame in looked:
        scene.frame_set(frame)
        was[frame] = look(obj, everything)

    already = {tag: {frame for frame in range(first, end + 1) if state(tag, frame) == state(tag, frame, True)} for tag in tags}
    for prop, value in values.items():   # the mode, from start on
        fcurve = channelbag.fcurves.find(_path(prop))
        for index in reversed(range(len(fcurve.keyframe_points))):
            if fcurve.keyframe_points[index].co.x > start - 0.01:
                fcurve.keyframe_points.remove(fcurve.keyframe_points[index], fast=True)
        fcurve.update()
        _key_mode(channelbag, prop, start, value)
    jump = 0.0   # what the pose on screen moved of the limbs without keys
    if bare:
        scene.frame_set(now)
        for tag in sorted(bare - kept):
            if now in todo[tag]:
                _apply(obj, solve(obj, tag, aim[tag], was[now][tag]))
                bpy.context.view_layer.update()
        for tag, pose in look(obj, sorted(tag for tag in bare - kept if now in todo[tag])).items():
            jump = max(jump, off(obj, was[now][tag], pose, stud_size))
        _remember(obj, bare)

    def turn(tag, frames):
        """One limb's keys in its new mode. -> the frames it must hold on"""
        pose_bones, held = [obj.pose.bones[name] for name in controls_for(obj, tag, aim[tag])], set()
        names = {pose_bone.name for pose_bone in pose_bones}
        for run in _runs(frames):
            parts = [run]
            if tag in again:
                distance = {}   # this mode was used before: where are its keys no longer right?

                def measure(frame):
                    distance[frame] = off(obj, was[frame][tag], look(obj, [tag])[tag], stud_size)
                yield run, measure
                bad = [frame for frame in run if distance[frame] > SAME]   # the IK fit leaves up to that; more is an edit
                if not aim[tag]:
                    bad = _grown(bad, distance, SAME / EXACT_FK)
                parts = _stale(bad, _frames_of(channelbag, names), run)
            posed = set(_frames_of(channelbag, {name for mode_ik in (True, False) for name in controls_for(obj, tag, mode_ik)}))
            # where it has no keys of its own (before its first, after its last, or it never had any) it may get one
            # where the rest of the rig has: an IK foot would stay behind when the torso goes on
            low, high = min(posed, default=math.inf), max(posed, default=-math.inf)
            posed |= {frame for frame in rig_keyed if not low <= frame <= high or not posed}
            if posed and run[0] == start > first:   # a switch from mid-clip: the limb must not jump on the switch frame
                posed.add(start)
            for part in parts:   # on the frames the limb was posed on, nothing baked
                before = part[0] - 1 if any(frame < part[0] for frame in already[tag]) else None
                after = part[-1] + 1 if any(frame > part[-1] for frame in already[tag]) else None
                held |= set((yield from _fill_on_keys(obj, channelbag, tag, list(part), was, {round(frame) for frame in posed}, aim[tag], before, after)))
        return held
    # limbs keyed only on their own frames: {tag: the frames they must hold on}
    measured = _together({tag: turn(tag, frames) for tag, frames in todo.items() if frames and tag not in bare})

    worst = jump
    everything = [tag for tag in everything if tag not in bare]
    untouched = [tag for tag in everything if tag not in measured]
    for frame in sorted(set().union(*measured.values()) | (set(rig_keyed) & set(was) if untouched else set())):
        pose = was[frame]
        scene.frame_set(frame)
        now = look(obj, everything)
        worst = max([worst] + [off(obj, pose[tag], now[tag], stud_size) for tag in everything
                               if tag not in measured or frame in measured[tag]])
    return worst


def _pose_head(obj, name, stood, stud_size):
    """Put a head without keys where it stood, its new mode on. Not touched since the last switch: exactly the pose it
    had before that, whatever frame this is, so there and back changes nothing. -> how far off it is, in studs"""
    pose_bone = obj.pose.bones[name]

    def numbers():
        return [value for row in pose_bone.matrix_basis for value in row]
    try:
        before, after = json.loads(obj.get(HEAD_WAS, "[[], []]"))
    except ValueError:
        before, after = [], []
    now = numbers()
    if len(before) == len(after) == 16 and all(abs(this - that) < 2e-5 for this, that in zip(now, after)):
        pose_bone.matrix_basis = Matrix([before[i:i + 4] for i in range(0, 16, 4)])
        far = 0.0
    else:
        _apply(obj, {name: _basis(pose_bone, stood)})
        bpy.context.view_layer.update()
        far = off(obj, {name: stood}, {name: pose_bone.matrix}, stud_size)
    obj[HEAD_WAS] = json.dumps([now, numbers()])
    bpy.context.view_layer.update()
    return far


def _reparent(obj, prop, value, legs, start, end, stud_size, now):
    """prop: rk_unparent with the legs' controls, or HEAD with the head's, which goes the same way.
    Unparented <-> Parented FK legs: each leg keeps its own keys, on the frames it already had them, and only their
    values change, so the leg is where it was on each of those frames. No key is added on a new frame (in between, a
    parented leg goes with the torso: that is the point), and a leg without keys gets none. Only a switch from
    mid-clip keys a keyed leg on its switch frame (else it jumps there) and the frame before (so the frames before
    don't move). A head without keys stays put on the frame you see (now), without keys; only a switch from mid-clip
    with the torso turned keys it, on those two frames: one pose can't serve both. -> most studs a keyed frame moved"""
    scene, channelbag = bpy.context.scene, curves.channelbag(obj)
    span = curves.key_range(curves.bone_fcurves(obj))
    seam = {start, start - 1} if span is not None and span[0] < start - 0.01 else {start}
    keyed = {}
    for name in legs:
        pose_bone = obj.pose.bones[name]
        paths = [(pose_bone.path_from_id(data_path), index) for data_path, index in _channels(pose_bone)]
        found = [channelbag.fcurves.find(path, index=index) for path, index in paths]
        frames = sorted({round(point.co.x) for fcurve in found if fcurve is not None for point in fcurve.keyframe_points
                         if start - 0.01 <= point.co.x <= end + 0.01})
        if any(fcurve is not None and len(fcurve.keyframe_points) for fcurve in found):
            frames = sorted(set(frames) | seam)
        if prop == HEAD and not frames and start > span[0] + 0.01:
            frames = sorted(seam)
        if frames:
            keyed[name] = (paths, frames)
            if prop == HEAD and start > span[0] + 0.01:   # every frame before stays exactly as it was
                for fcurve in found:
                    if fcurve is not None and len(fcurve.keyframe_points):
                        curves.split(fcurve, start - 1)
                        curves.split(fcurve, start)
    every = sorted({frame for _paths, frames in keyed.values() for frame in frames})
    was = {}
    for frame in every:
        scene.frame_set(frame)
        was[frame] = {name: obj.pose.bones[name].matrix.copy() for name in keyed if frame in keyed[name][1]}
    bare = legs[0] if prop == HEAD and not keyed else None
    if bare is not None:
        scene.frame_set(now)
        stood = obj.pose.bones[bare].matrix.copy()

    fcurve = channelbag.fcurves.find(_path(prop))   # the mode, from start on
    if fcurve is not None:
        for index in reversed(range(len(fcurve.keyframe_points))):
            if fcurve.keyframe_points[index].co.x > start - 0.01:
                fcurve.keyframe_points.remove(fcurve.keyframe_points[index], fast=True)
        fcurve.update()
    _key_mode(channelbag, prop, start, value)
    obj[prop] = value
    if bare is not None:
        scene.frame_set(now)
        return _pose_head(obj, bare, stood, stud_size)

    new, last = {}, {}
    for frame in every:   # what each key must say now, read with the keys as they are (a key's neighbours don't matter)
        scene.frame_set(frame)
        for name in was[frame]:
            pose_bone = obj.pose.bones[name]
            last[name] = new.setdefault(name, {})[frame] = _values(pose_bone, _basis(pose_bone, was[frame][name]), last.get(name))
    for name, (paths, frames) in keyed.items():
        group = channelbag.groups.get(name) or channelbag.groups.new(name)
        for channel, (path, index) in enumerate(paths):
            fcurve = channelbag.fcurves.find(path, index=index)
            # latest first: the switch frame's new key bends the curve before it, so the frame before is then keyed
            values = {frame: new[name][frame][channel] for frame in reversed(frames)}
            if fcurve is None:   # a channel the leg never needed (its place, mostly): keyed on the leg's own frames only
                if all(abs(v - values[frames[0]]) < 1e-5 for v in values.values()) and abs(values[frames[0]] - getattr(obj.pose.bones[name], path.rsplit(".", 1)[1])[index]) < 1e-5:
                    continue
                fcurve = channelbag.fcurves.new(path, index=index)
                fcurve.group = group
            _set_keys(fcurve, values)
    worst = 0.0
    for frame in every:
        scene.frame_set(frame)
        worst = max([worst] + [off(obj, {name: matrix}, {name: obj.pose.bones[name].matrix}, stud_size) for name, matrix in was[frame].items()])
    return worst


def _head_is(obj, value, whole_clip):
    """Whether the head already is that way (1 free, 0 inheriting) on every frame a switch would change"""
    channelbag, wanted, now = curves.channelbag(obj), value > 0.5, bpy.context.scene.frame_current
    fcurve = channelbag.fcurves.find(_path(HEAD)) if channelbag is not None else None
    if fcurve is None or not len(fcurve.keyframe_points):
        return (obj[HEAD] > 0.5) == wanted
    if not whole_clip and mode_at(obj, HEAD, now) != wanted:
        return False
    return all((point.co.y > 0.5) == wanted for point in fcurve.keyframe_points if whole_clip or point.co.x > now)


@noise.quiet
def switch(obj, values, whole_clip, limit=LIMIT, fill=False):
    """Change mode props ({prop: 0 or 1}) and keep the motion: of the whole clip, or from this frame on.
    A leg without keys gets none, so it moves as the new mode moves it; fill: it does, to keep its motion too.
    -> the furthest any part moved, in studs. Raises SwitchError, with everything as it was, if that is too far."""
    from . import controls
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    if HEAD in values:   # (goes on its own)
        add_head(obj)
        values = {HEAD: values[HEAD]}
    values = {prop: float(value) for prop, value in values.items() if prop in obj}
    head = head_name(obj) if HEAD in values else None
    if head is not None and _head_is(obj, values[HEAD], whole_clip):
        return 0.0
    tags = [tag for tag in limbs_of(obj) if "rk_ik_" + tag in values or ("rk_unparent" in values and tag.endswith("_leg"))]
    controls.set_mode(obj, 'POSE')
    stud_size = controls.stud(obj)
    span = curves.key_range(curves.bone_fcurves(obj))

    if span is None:   # nothing is animated: only this pose
        bpy.context.view_layer.update()
        pose = look(obj, tags)
        stood = obj.pose.bones[head].matrix.copy() if head is not None else None
        for prop, value in values.items():
            obj[prop] = value
        if curves.channelbag(obj) is not None:
            for prop, value in values.items():
                channelbag = curves.channelbag(obj)
                fcurve = channelbag.fcurves.find(_path(prop))
                if fcurve is not None:
                    fcurve.keyframe_points.clear()
                _key_mode(channelbag, prop, scene.frame_start, value)
        obj.update_tag()
        bpy.context.view_layer.update()
        for tag in tags:
            _apply(obj, solve(obj, tag, obj["rk_ik_" + tag] > 0.5, pose[tag]))
            bpy.context.view_layer.update()
        if head is not None:
            return _pose_head(obj, head, stood, stud_size)
        after = look(obj, tags)
        return max([off(obj, pose[tag], after[tag], stud_size) for tag in tags], default=0.0)

    stamp(obj)
    anim = obj.animation_data
    action, slot = anim.action, anim.action_slot_handle
    backup, old = action.copy(), {prop: obj[prop] for prop in values}
    stood = {name: obj.pose.bones[name].matrix_basis.copy() for tag in tags for ik in (False, True) for name in controls_for(obj, tag, ik)}
    if head is not None:
        stood[head] = obj.pose.bones[head].matrix_basis.copy()
    first_frame, last_frame = math.floor(span[0]), math.ceil(span[1])
    start = first_frame if whole_clip else now
    only_parent = set(values) == {"rk_unparent"} and not any(
        mode_at(obj, "rk_ik_" + tag, frame) for tag in tags for frame in range(start, max(last_frame, start) + 1))
    try:
        with shared.alone(obj):
            if head is not None:
                worst = _reparent(obj, HEAD, values[HEAD], [head], start, max(last_frame, start), stud_size, now)
            elif only_parent:   # FK legs on or off the torso: their keys stay theirs
                worst = _reparent(obj, "rk_unparent", values["rk_unparent"], [fk_name(obj, limbs_of(obj)[tag][0]) for tag in tags],
                                  start, max(last_frame, start), stud_size, now)
            else:
                worst = _convert(obj, values, tags, start, max(last_frame, start), stud_size, now, fill)
        if worst > limit:
            raise SwitchError("The switch would have moved the animation by %.2f studs, so nothing was changed" % worst)
    except Exception:
        name, fake = action.name, action.use_fake_user
        action.user_remap(backup)
        bpy.data.actions.remove(action)
        backup.name, backup.use_fake_user = name, fake
        anim.action = backup
        anim.action_slot_handle = slot
        for prop, value in old.items():
            obj[prop] = value
        for name, basis in stood.items():
            obj.pose.bones[name].matrix_basis = basis
        scene.frame_set(now)
        raise
    bpy.data.actions.remove(backup)
    scene.frame_set(now)
    return worst


# ---------------------------------------------------------------- seams: a switch frame the limb jumps on

# studs: a limb further than this from where the mode before would have put it jumps. Above what a switch may leave
# (LIMIT; an R15 knee's solver leaves ~0.05), well under what shows (zter's cutscene: 0.21 after a torso turn).
SEAM = 0.08


def _changes(obj, prop):
    """The frames a mode prop's keys change it on: [(frame, on from there)]."""
    channelbag = curves.channelbag(obj)
    fcurve = channelbag.fcurves.find(_path(prop)) if channelbag is not None else None
    if fcurve is None:
        return []
    found, last = [], None
    for frame, value in sorted((key.co.x, key.co.y > 0.5) for key in fcurve.keyframe_points):
        if last is not None and value != last:
            found.append((round(frame), value))
        last = value
    return found


class _mode_held:
    """A mode prop held at one value, whatever its keys say; its keys and value come back as they were."""
    def __init__(self, obj, prop, value):
        self.obj, self.prop, self.value = obj, prop, float(value)

    def __enter__(self):
        channelbag = curves.channelbag(self.obj)
        self.fcurve = channelbag.fcurves.find(_path(self.prop)) if channelbag is not None else None
        self.muted, self.was = self.fcurve is not None and self.fcurve.mute, self.obj[self.prop]
        if self.fcurve is not None:
            self.fcurve.mute = True
        self.obj[self.prop] = self.value
        self.obj.update_tag()

    def __exit__(self, *_):
        if self.fcurve is not None:
            self.fcurve.mute = self.muted
        self.obj[self.prop] = self.was
        self.obj.update_tag()


def unkeyed(obj):
    """Whether a keyed channel of the rig is not what its keys say right now: a pose not keyed yet, which playing
    another frame would throw away."""
    frame = bpy.context.scene.frame_current
    for fcurve in curves.fcurves(obj):
        if fcurve.mute or not len(fcurve.keyframe_points):
            continue
        try:
            value = obj.path_resolve(fcurve.data_path)
        except ValueError:
            continue
        if hasattr(value, "__len__"):
            if fcurve.array_index >= len(value):
                continue
            value = value[fcurve.array_index]
        if isinstance(value, (int, float)) and abs(value - fcurve.evaluate(frame)) > 1e-4:
            return True
    return False


@noise.quiet
def seams(obj):
    """The switch frames a limb jumps on: its new mode there is not where the old one would have carried it, as when
    the torso or a control was changed after the switch. Plays frames, so only call it with nothing unkeyed.
    -> [(tag, frame, now IK, studs)]"""
    scene, now, found = bpy.context.scene, bpy.context.scene.frame_current, []
    if curves.channelbag(obj) is None:
        return found
    from .controls import stud
    stud_size = stud(obj)
    try:
        for tag in limbs_of(obj):
            prop = "rk_ik_" + tag
            for frame, to_ik in _changes(obj, prop):
                scene.frame_set(frame)
                new = look(obj, [tag])[tag]
                with _mode_held(obj, prop, not to_ik):
                    scene.frame_set(frame)
                    old = look(obj, [tag])[tag]
                distance = off(obj, old, new, stud_size)
                if distance > SEAM:
                    found.append((tag, frame, to_ik, distance))
    finally:
        scene.frame_set(now)
    return found


@noise.quiet
def match(obj, tag, frame, limit=LIMIT):
    """Make a limb carry on from the mode before a switch frame: the new mode's keys, from there to the next switch,
    made again from the pose the old mode gives. -> how far the limb is from that pose afterwards, in studs.
    Raises SwitchError, with everything as it was, if that is too far."""
    from .controls import set_mode, stud
    scene, now, prop = bpy.context.scene, bpy.context.scene.frame_current, "rk_ik_" + tag
    set_mode(obj, 'POSE')
    to_ik, stud_size = mode_at(obj, prop, frame), stud(obj)
    later = [at for at, _ in _changes(obj, prop) if at > frame]
    span = curves.key_range(curves.bone_fcurves(obj))
    run = list(range(frame, later[0] if later else max(frame, math.ceil(span[1]) if span else frame) + 1))
    was = {}
    with shared.alone(obj), _mode_held(obj, prop, not to_ik):
        for at in run:
            scene.frame_set(at)
            was[at] = look(obj, [tag])
    anim = obj.animation_data
    action, slot = anim.action, anim.action_slot_handle
    backup = action.copy()
    try:
        channelbag = curves.channelbag(obj)
        hold = {at for at in _frames_of(channelbag, {name for mode_ik in (True, False) for name in controls_for(obj, tag, mode_ik) if "-Hip-" not in name}) if frame <= at <= run[-1]}
        with shared.alone(obj):
            _fill(obj, channelbag, tag, to_ik, run, was, hold, stud_size)
            worst = 0.0
            for at in run:
                scene.frame_set(at)
                worst = max(worst, off(obj, was[at][tag], look(obj, [tag])[tag], stud_size))
        if worst > limit:
            raise SwitchError("Matching would leave the limb %.2f studs off, so nothing was changed" % worst)
    except Exception:
        name, fake = action.name, action.use_fake_user
        action.user_remap(backup)
        bpy.data.actions.remove(action)
        backup.name, backup.use_fake_user = name, fake
        anim.action = backup
        anim.action_slot_handle = slot
        scene.frame_set(now)
        raise
    bpy.data.actions.remove(backup)
    scene.frame_set(now)
    return worst


class _other_action:
    """The rig on a copy of its action for a moment; the action and the modes come back as they were."""
    def __init__(self, obj):
        self.obj = obj

    def __enter__(self):
        anim = self.obj.animation_data
        self.modes = {prop: self.obj[prop] for prop in mode_props(self.obj)}
        self.was, self.slot, self.frame = anim.action, anim.action_slot_handle, bpy.context.scene.frame_current
        anim.action = self.was.copy()
        anim.action_slot_handle = self.slot
        return curves.channelbag(self.obj, create=True)

    def __exit__(self, *_):
        anim, copy = self.obj.animation_data, self.obj.animation_data.action
        anim.action = self.was
        anim.action_slot_handle = self.slot
        bpy.data.actions.remove(copy)
        for prop, value in self.modes.items():
            self.obj[prop] = value
        bpy.context.scene.frame_set(self.frame)


def as_fk(obj, read):
    """What read() gives with the whole animation in plain FK (legs that follow the torso), which any rig can play."""
    stamp(obj)
    with _other_action(obj):
        switch(obj, {prop: 0.0 for prop in mode_props(obj)}, True)
        return read()


@noise.quiet
def place(obj, put, tags, free, start, end):
    """Bring FK keys of these limbs (free: legs that don't follow the torso) onto a rig that may be in another mode there.
    put(skip) keys them on the action the rig is on, all but the bones in skip."""
    from .controls import stud
    curves.channelbag(obj, create=True)
    stamp(obj)
    span = range(start, end + 1)

    def there(tag, frame):
        is_ik = mode_at(obj, "rk_ik_" + tag, frame)
        return is_ik or (tag.endswith("_leg") and "rk_unparent" in obj and mode_at(obj, "rk_unparent", frame) != free)
    turn = {tag: [frame for frame in span if there(tag, frame)] for tag in tags}
    turn = {tag: tag_frames for tag, tag_frames in turn.items() if tag_frames}
    if not turn:
        return put(set())
    scene, now, limbs, was = bpy.context.scene, bpy.context.scene.frame_current, limbs_of(obj), {}
    with _other_action(obj) as channelbag:
        for prop in mode_props(obj):
            fcurve = channelbag.fcurves.find(_path(prop))
            if fcurve is not None:
                channelbag.fcurves.remove(fcurve)
            _key_mode(channelbag, prop, start, free if prop == "rk_unparent" else 0.0)
        put(set())
        hold = {tag: _frames_of(channelbag, set(controls_for(obj, tag, False))) for tag in turn}
        for frame in span:
            scene.frame_set(frame)
            was[frame] = look(obj, list(turn))
    out = put({fk_name(obj, name) for tag in turn for name in limbs[tag]})
    channelbag, stud_size = curves.channelbag(obj), stud(obj)
    for tag, frames in turn.items():
        for is_ik in (True, False):
            for run in _runs([frame for frame in frames if mode_at(obj, "rk_ik_" + tag, frame) == is_ik]):
                _fill(obj, channelbag, tag, is_ik, run, was, hold[tag], stud_size)
    scene.frame_set(now)
    return out


def register():
    bpy.app.handlers.depsgraph_update_post.append(_watch)


def unregister():
    if _watch in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_watch)
