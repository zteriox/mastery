# SPDX-License-Identifier: GPL-3.0-or-later
"""An animation from Studio, onto the rig that does the posing (zter, 2026-12-22).

The importer (roblox/server/requests.py) writes keys on the armature Studio picked. That shows nothing on an armature
whose bones copy another one (zter's _Rig follows _Rig.001), and comes out bent on one with controls of its own: its
legs may hang on a master bone instead of the torso, or its head keep upright. So for those the animation is played on a
stand-in, a bare copy of the plain armature, and the rig that does the posing gets the keys that put its bones there:
on the animation's own frames, and on more only where the way in between would differ.
Every animation that comes in is then left with only the keys its motion takes (thin).
"""
import bpy
from mathutils import Matrix

from . import controls, curves, switching

CLOSE = 0.02   # studs: a part further off than this between two keys gets a key there
LOOSE_LOC, LOOSE_ROT = 0.01, 0.004   # studs, and quaternion / radian units: about half a degree
FAR = 0.05     # studs: further off than this on a key is worth saying


def leader_of(obj):
    """The other armature that most of this one's bones copy, or None."""
    bones = [bone for bone in obj.pose.bones if bone.bone.get("is_transformable", bone.bone.use_deform)]
    aims = [next((constraint.target for constraint in bone.constraints if constraint.type == 'COPY_TRANSFORMS' and not constraint.mute
                  and constraint.influence > 0.5 and constraint.target not in (None, obj) and constraint.target.type == 'ARMATURE'), None)
            for bone in bones]
    best = max({aim for aim in aims if aim is not None}, key=aims.count, default=None)
    return best if best is not None and aims.count(best) * 2 > len(bones) else None


def route(obj):
    """-> (the armature that gets the keys, the plain one to play the animation on, or None: straight onto it)"""
    driven, plain = obj, None
    for _ in range(4):   # (a rig that copies a rig that copies a rig)
        leader = leader_of(driven)
        if leader is None or leader.name not in bpy.context.view_layer.objects:
            break
        driven, plain = leader, plain or obj
    if controls.has_controls(driven) and "rk_own" not in driven or any("IK_FK" in bone for bone in driven.pose.bones):
        return driven, None   # Mastery's own controls, and the importer's IK rigs, have a way of their own
    if plain is None:
        plain = next((other for other in bpy.context.scene.objects if other.type == 'ARMATURE' and other != driven and leader_of(other) == driven), None)
    if plain is None and any(bone.rotation_mode != 'QUATERNION' and not bone.bone.get(controls.HAND) for bone in driven.pose.bones):   # the importer only keys quaternions
        plain = driven
    return driven, plain


def _played(plain, play):
    """The animation on a bare copy of plain. -> ({frame: {bone: matrix}} for every frame, {bone: [(frame, interpolation, easing)]})"""
    scene, stand_in = bpy.context.scene, plain.copy()
    scene.collection.objects.link(stand_in)
    action = None
    try:
        stand_in.animation_data_clear()
        for bone in stand_in.pose.bones:
            bone.rotation_mode = 'QUATERNION'
            for constraint in list(bone.constraints):
                bone.constraints.remove(constraint)
        play(stand_in)
        action = stand_in.animation_data.action
        keyed = {curves.bone_of(fcurve): [(round(key.co.x), key.interpolation, key.easing) for key in fcurve.keyframe_points]
                 for fcurve in curves.fcurves(stand_in) if fcurve.data_path.endswith("rotation_quaternion") and fcurve.array_index == 0}
        frames, poses = [frame for rows in keyed.values() for frame, *_ in rows], {}
        for frame in range(min(frames), max(frames) + 1):
            scene.frame_set(frame)
            poses[frame] = {name: stand_in.pose.bones[name].matrix.copy() for name in keyed}
        return poses, keyed
    finally:
        bpy.data.objects.remove(stand_in)
        if action is not None and action.users == 0:
            bpy.data.actions.remove(action)


def _levels(obj, names):
    """The bones in turns: each after the ones it hangs on or follows."""
    def before(name):
        bone = obj.pose.bones[name]
        return {parent.name for parent in bone.parent_recursive} | {
            constraint.subtarget for constraint in bone.constraints if getattr(constraint, "target", None) == obj and not constraint.mute
            and constraint.influence > 0 and getattr(constraint, "subtarget", "")}
    left, levels = set(names), []
    while left:
        ready = {name for name in left if not (before(name) - {name}) & left} or set(left)   # (a circle: all at once)
        levels.append(sorted(ready))
        left -= ready
    return levels


def _channels_at(obj, poses, names):
    """{bone: {frame: its channels}} that put the bones there, whatever they hang on or follow."""
    found, layer = {name: {} for name in names}, bpy.context.view_layer
    levels, last = _levels(obj, names), {}
    for frame, pose in poses.items():
        bpy.context.scene.frame_set(frame)
        for level in levels:
            bases = {name: switching._basis(obj.pose.bones[name], pose[name]) for name in level}
            switching._apply(obj, bases)
            layer.update()
            for name, basis in bases.items():
                last[name] = found[name][frame] = switching._values(obj.pose.bones[name], basis, last.get(name))
    return found


def _apart(pose_bone, a, b, stud):
    """About how far a part is between two sets of channels, in studs (its far end two studs out)."""
    def matrix(values):
        from mathutils import Euler, Quaternion
        turn = Quaternion(values[3:]).normalized() if pose_bone.rotation_mode == 'QUATERNION' else \
            Quaternion(values[4:], values[3]) if pose_bone.rotation_mode == 'AXIS_ANGLE' else Euler(values[3:], pose_bone.rotation_mode).to_quaternion()
        return Matrix.LocRotScale(values[:3], turn, None)
    a, b = matrix(a), matrix(b)
    turn = a.to_quaternion().rotation_difference(b.to_quaternion()).angle
    return (a.translation - b.translation).length / stud + 2 * min(turn, 6.283185 - turn)


def _key(obj, name, rows, values, stud):
    """Key a bone on the animation's frames, and between them where the way there would differ."""
    pose_bone = obj.pose.bones[name]
    channels = [curves.ensure_fcurve(obj, pose_bone.path_from_id(path), i, name) for path, i in switching._channels(pose_bone)]
    ways = {frame: (interpolation, easing) for frame, interpolation, easing in rows}
    while True:
        frames = sorted(ways)
        for i, fcurve in enumerate(channels):
            curves.write_keys(fcurve, frames, [values[frame][i] for frame in frames])
            for key, frame in zip(fcurve.keyframe_points, frames):
                key.interpolation, key.easing = ways[frame]
            fcurve.update()
        more = {}
        for start, end in zip(frames, frames[1:]):
            far, frame = max(((_apart(pose_bone, [fcurve.evaluate(frame) for fcurve in channels], values[frame], stud), frame)
                              for frame in range(start + 1, end)), default=(0.0, 0))
            if far > CLOSE:
                more[start] = more[frame] = ('LINEAR', 'AUTO')
        if not more:
            return
        ways.update(more)


def keep_old(obj):
    """The animation a new one takes the place of stays in the file."""
    action = obj.animation_data.action if obj.animation_data else None
    if action is not None and action.library is None and "_ImportedAnimation" not in action.name:
        action.use_fake_user = True


def receive(driven, plain, play):
    """play(armature) puts the animation on a plain armature; here driven gets it. -> what to tell, or "" """
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    poses, keyed = _played(plain, play)
    keyed = {name: rows for name, rows in keyed.items() if name in driven.pose.bones}
    if not keyed:
        raise ValueError("%s has none of this animation's bones" % driven.name)
    keep_old(driven)
    driven.animation_data_create()
    if switching.mode_props(driven):
        switching.stamp(driven)   # its old animations were made in the mode it is in now
    driven.animation_data.action = None
    for prop in switching.mode_props(driven):
        if prop != "rk_unparent":
            driven[prop] = 0.0   # the keys are for the parts themselves, not for IK controls
    for pose_bone in driven.pose.bones:
        pose_bone.matrix_basis = Matrix.Identity(4)
    driven.update_tag()
    bpy.context.view_layer.update()
    stud = controls.stud(driven)
    values = _channels_at(driven, poses, keyed)
    curves.ensure_action(driven, "%s_ImportedAnimation" % driven.name)
    for name, rows in keyed.items():
        _key(driven, name, rows, values[name], stud)
    if switching.mode_props(driven):
        switching.stamp(driven)
    held = set()
    for frame in sorted({frame for rows in keyed.values() for frame, *_ in rows}):
        scene.frame_set(frame)
        held |= {name for name in keyed if name not in held
                 and switching.off(driven, {name: poses[frame][name]}, {name: driven.pose.bones[name].matrix}, stud) > FAR}
    scene.frame_set(now)
    return "Constraints of its own hold %s." % ", ".join(sorted(held)) if held else ""


# ---------------------------------------------------------------- only the keys it takes

def _fewest(columns, tolerances):
    """The frames (from 0) whose keys hold these samples: switching.fit's, less any the rest can do without."""
    knots = switching.fit(columns, tolerances, [])
    i = 1
    while i < len(knots) - 1:
        if all(switching._miss(column, knots[i - 1], knots[i + 1], tolerance)[0] <= 1.0 for column, tolerance in zip(columns, tolerances)):
            del knots[i]
            i = max(1, i - 1)
        else:
            i += 1
    return knots


def _samples(fcurve):
    """The curve's value on every frame. Where keys sit two or three frames apart they are samples of a motion, and the
    straight line between them is only how it was stored: there the values in between go smoothly from one to the next."""
    keys = sorted(fcurve.keyframe_points, key=lambda key: key.co.x)
    frames, values = [round(key.co.x) for key in keys], [key.co.y for key in keys]
    out = [fcurve.evaluate(frame) for frame in range(frames[0], frames[-1] + 1)]
    slopes = [(values[i + 1] - values[i]) / max(1, frames[i + 1] - frames[i]) for i in range(len(keys) - 1)]

    def through(i):
        """The speed at a key, never past either side's (so nothing overshoots); None at the end of a run."""
        if not 0 < i < len(keys) - 1 or frames[i] - frames[i - 1] > 3 or frames[i + 1] - frames[i] > 3:
            return None
        before, after = slopes[i - 1], slopes[i]
        return 2 * before * after / (before + after) if before * after > 0 else 0.0
    for i, slope in enumerate(slopes):
        gap = frames[i + 1] - frames[i]
        if gap not in (2, 3) or keys[i].interpolation != 'LINEAR':
            continue
        start, end = through(i), through(i + 1)
        if start is None and end is None:
            continue
        start, end = slope if start is None else start, slope if end is None else end
        for step in range(1, gap):
            t = step / gap
            out[frames[i] - frames[0] + step] = ((2 * t ** 3 - 3 * t * t + 1) * values[i] + (t ** 3 - 2 * t * t + t) * gap * start
                                                + (3 * t * t - 2 * t ** 3) * values[i + 1] + (t ** 3 - t * t) * gap * end)
    return out


def thin(obj):
    """Studio's animations often have a key on every frame. Each part keeps the few, curved, that give the same motion
    to within LOOSE_LOC and LOOSE_ROT; one that stands still keeps one, and one with few keys already keeps them as they
    are. -> (keys before, keys after), counting a part's keys on a frame as one"""
    channelbag, parts, had, has = curves.channelbag(obj), {}, 0, 0
    stud = controls.stud(obj)
    for fcurve in list(channelbag.fcurves) if channelbag is not None else []:
        name = curves.bone_of(fcurve)
        if name and name in obj.pose.bones and len(fcurve.keyframe_points):
            points = [key.co.y for key in fcurve.keyframe_points]
            if fcurve.data_path.endswith(".scale") and all(abs(value - 1.0) < 1e-4 for value in points):
                obj.pose.bones[name].scale[fcurve.array_index] = 1.0
                channelbag.fcurves.remove(fcurve)   # nobody scaled it
                continue
            parts.setdefault(name, []).append(fcurve)
    for mine in parts.values():
        frames = sorted({round(key.co.x) for fcurve in mine for key in fcurve.keyframe_points})
        had += len(frames)
        first, count = frames[0], frames[-1] - frames[0] + 1
        columns = [_samples(fcurve) for fcurve in mine]
        if any(len(column) != count for column in columns):   # its channels aren't keyed on the same frames
            columns = [[fcurve.evaluate(first + i) for i in range(count)] for fcurve in mine]
        tolerances = [LOOSE_LOC * stud if fcurve.data_path.endswith(".location") else LOOSE_ROT for fcurve in mine]
        if all(max(column) - min(column) < tolerance * 0.1 for column, tolerance in zip(columns, tolerances)):
            knots = [0]
        else:
            knots = _fewest(columns, tolerances)
        if len(knots) >= len(frames):
            has += len(frames)
            continue
        has += len(knots)
        for fcurve, column, tolerance in zip(mine, columns, tolerances):
            if knots == [0]:
                curves.write_keys(fcurve, [first], column[:1])
            else:
                switching.write(fcurve, first, column, knots, tolerance)
    obj.update_tag()
    return had, has
