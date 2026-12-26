# SPDX-License-Identifier: GPL-3.0-or-later
"""Drag (a page of the Keys card): the picked parts come after what carries them, swing past and settle (zter,
2026-12-24: "arms have drag, so it's a little bit realistic, and more fluid").

Each part turns like something on a spring that is pulled towards the animation as it is: Behind is how late it comes,
Swing past how far it goes over when the body stops, At most how far from the animation it may get: a sword swing is so
fast that a free spring would leave the arm behind the back. Two hands on one weapon turn as one, about the middle of
their shoulders, so the grip holds. A part carried by another picked one follows where that one went,
so a tail or arm > sword runs down the chain. Only turns change; where a part sits stays as it was (but for those two arms).

It doesn't bake. The spring is worked out on every frame, and then as few keys as follow it closely enough are written,
with their handles along its speed (fit). The turns from before are kept on the action, so another amount starts from
them again, and Take it off gives them back.
"""
import json
import math

import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector

from . import body, controls, curves, hud, keys, noise, switching
from .controls import rig_of

STEPS = 480          # spring steps a second
CLOSE = 2.0          # degrees the keys may be off the spring,
EARLY = 0.25         # and as much more as it turns in this part of a frame
FOLD = 85.0          # degrees behind at which the spring is taken along, so it never folds over
KNEE = 1.5           # how much the slow parts keep of their drag when a fast one is held in
NEAR = 1.4           # studs between two hands that hold one weapon
SAVED = "rigkit_drag"   # on the action: {bone: {"was": its turns before, "now": what Drag wrote}}


# ---------------------------------------------------------------- the spring

def _turn(quaternion):
    """A quaternion (w, x, y, z) as axis x angle, the short way round."""
    if quaternion.w < 0:
        quaternion = -quaternion
    axis = Vector((quaternion.x, quaternion.y, quaternion.z))
    size = axis.length
    return axis * (2 * math.atan2(size, quaternion.w) / size) if size > 1e-9 else axis * 2


def _by(turn):
    angle = turn.length
    return Quaternion(turn / angle, angle) if angle > 1e-9 else Quaternion()


def spring_of(behind, past):
    """(stiffness, damping) of a spring that comes `behind` seconds late and swings past by `past` (0-0.9) of a stop."""
    damping = 1.0 if past <= 0.001 else -math.log(past) / math.hypot(math.pi, math.log(past))
    speed = 2 * damping / behind
    return speed * speed, 2 * damping * speed


def swing(targets, fps, behind, past, loop=False):
    """targets: a quaternion per frame. -> the spring's quaternion per frame"""
    stiffness, damping = spring_of(behind, past)
    n_steps = max(4, math.ceil(STEPS / fps))
    dt = 1.0 / (fps * n_steps)
    most = math.radians(FOLD)
    at, speed, out = targets[0].copy(), Vector(), []
    for lap in range(4 if loop else 1):
        out = [at.copy()]
        for start, end in zip(targets, targets[1:]):
            for step in range(1, n_steps + 1):
                away = _turn(start.slerp(end, step / n_steps) @ at.inverted())
                speed += (away * stiffness - speed * damping) * dt
                at = _by(speed * dt) @ at
            at.normalize()
            target_away = _turn(end @ at.inverted())
            if target_away.length > most:   # it never folds back over itself
                at = _by(target_away * (1 - most / target_away.length)) @ at
            out.append(at.copy())
    return out


# ---------------------------------------------------------------- few keys

def _slopes(values):
    """How fast each value goes, per frame."""
    return np.gradient(values, axis=0) if len(values) > 1 else np.zeros_like(values)


def _between(values, slopes, first, last):
    """The bezier from first to last with those slopes, on every frame."""
    length = last - first
    t = (np.arange(length + 1) / length)[:, None]
    a, b, m, n = values[first], values[last], slopes[first] * length, slopes[last] * length
    return (2 * t**3 - 3 * t**2 + 1) * a + (t**3 - 2 * t**2 + t) * m + (3 * t**2 - 2 * t**3) * b + (t**3 - t**2) * n


def _off(values, slopes, first, last, close):
    """(how far off at the worst frame, 1 = as much as may be; that frame). values: a turn, and maybe a place after it."""
    line, there = _between(values, slopes, first, last), values[first:last + 1]
    dots = np.abs((line[:, :4] * there[:, :4]).sum(axis=1)) / np.linalg.norm(line[:, :4], axis=1)
    pace = slopes[first:last + 1] * EARLY
    off = np.degrees(2 * np.arccos(np.clip(dots, 0, 1))) / (close[0] + np.degrees(2 * np.linalg.norm(pace[:, :4], axis=1)))
    if values.shape[1] > 4:
        off = np.maximum(off, np.linalg.norm(line[:, 4:] - there[:, 4:], axis=1) / (close[1] + np.linalg.norm(pace[:, 4:], axis=1)))
    worst = int(np.argmax(off))
    return off[worst], first + worst


def fit(parts, close=(CLOSE, 1.0)):
    """The frames (from 0) that need a key for all of `parts` to be followed within `close` (degrees, distance). A part is
    a quaternion a row, maybe a place after it; arms that hold one thing go in together, so no hand slips between keys."""
    moving = [(values, _slopes(values)) for values in parts]
    frames = [0, len(parts[0]) - 1]

    def off(first, last):
        return max(_off(values, slopes, first, last, close) for values, slopes in moving)
    while True:
        worst = max((off(a, b) for a, b in zip(frames, frames[1:]) if b - a > 1), default=(0, 0))
        if worst[0] <= 1:
            break
        frames = sorted({*frames, worst[1]})
    for frame in frames[1:-1]:   # one put in early may not be needed any more
        place = frames.index(frame)
        if off(frames[place - 1], frames[place + 1])[0] <= 1:
            frames.remove(frame)
    return frames


# ---------------------------------------------------------------- the rig

def _carriers(pose_bone):
    """What may carry a bone: constraints first, then its parent."""
    for constraint in pose_bone.constraints:
        if constraint.type in {'CHILD_OF', 'COPY_TRANSFORMS'} and constraint.target == pose_bone.id_data and constraint.subtarget:
            yield constraint
    if pose_bone.parent is not None:
        yield pose_bone.parent


def carrier(pose_bone, names, seen=()):
    """The picked bone that carries this one on the evaluated frame, or None."""
    if pose_bone.name in seen:
        return None
    for item in _carriers(pose_bone):
        if isinstance(item, bpy.types.PoseBone):
            holder = item if pose_bone.bone.use_inherit_rotation else None
        else:
            holder = pose_bone.id_data.pose.bones.get(item.subtarget) if not item.mute and item.influence > 0.5 else None
        if holder is None:
            continue
        found = holder.name if holder.name in names else carrier(holder, names, (*seen, pose_bone.name))
        if found:
            return found
    return None


def sample(obj, names, first_frame, last_frame):
    """-> ({name: [where it is, armature space, per frame]}, {name: [its own channels, as a matrix]}, {name: [who carries it]})"""
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    places, bases, held = ({name: [] for name in names} for _ in range(3))
    for frame in range(first_frame, last_frame + 1):
        scene.frame_set(frame)
        for name in names:
            pose_bone = obj.pose.bones[name]
            places[name].append(pose_bone.matrix.copy())
            bases[name].append(pose_bone.matrix_basis.copy())
            held[name].append(carrier(pose_bone, set(names)))
    scene.frame_set(now)
    return places, bases, held


def in_line(names, held):
    """Carriers first."""
    order = []

    def put(name, seen=()):
        if name in order or name in seen:
            return
        for holder in sorted({holder for holder in held[name] if holder}):
            put(holder, (*seen, name))
        order.append(name)
    for name in names:
        put(name)
    return order


def held_in(turns, most):
    """The same turns with the furthest one at most: all made smaller together, so it keeps its shape, the slow parts a
    little less than the fast one."""
    peak = max(turn.length for turn in turns)
    if peak <= most:
        return turns
    return [turn * (most * math.tanh(KNEE * turn.length / peak) / math.tanh(KNEE) / turn.length) if turn.length > 1e-9 else turn
            for turn in turns]


def dragged(places, bases, held, fps, behind, past, most, together=(), loop=False, back=0):
    """-> ({name: where it is now, per frame}, {name: its own channels now, as a matrix}). most: radians. together: names that turn as one.
    back: over how many frames at the end it comes back to the animation."""
    new_places, new_bases = {}, {}
    order = in_line(list(places), held)
    groups = [[name] for name in order if name not in together]
    if together:
        groups.insert(0, list(together))
    for group in sorted(groups, key=lambda group: min(map(order.index, group))):
        carried, offs = {}, []
        for name in group:
            carried[name] = [place if holder is None or holder not in new_places
                             else new_places[holder][i] @ places[holder][i].inverted() @ place
                             for i, (place, holder) in enumerate(zip(places[name], held[name]))]
            targets = [place.to_quaternion() for place in carried[name]]
            offs.append([_turn(at @ target.inverted()) for at, target in zip(swing(targets, fps, behind, past, loop), targets)])
            new_places[name], new_bases[name] = [], []
        off = held_in([sum(each, Vector()) / len(group) for each in zip(*offs)], most)
        last = len(off) - 1
        for i in range(last + 1):
            t = min(1.0, (last - i) / back) if back and not loop else 1.0
            turn = off[i] * (t * t * (3 - 2 * t))
            about = Matrix.Translation(sum((carried[name][i].translation for name in group), Vector()) / len(group))
            move = about @ _by(turn).to_matrix().to_4x4() @ about.inverted()
            for name in group:
                place = carried[name][i]
                new_places[name].append(move @ place)
                new_bases[name].append(bases[name][i] @ place.inverted() @ move @ place)
    return new_places, new_bases


# ---------------------------------------------------------------- the keys

def _channel(pose_bone):
    return "rotation_quaternion" if pose_bone.rotation_mode == 'QUATERNION' else "rotation_euler"


def _in_channels(pose_bone, turns, start):
    """The turns as rows of what the bone is keyed in, without a flip on the way. start: what the curves say at first."""
    if pose_bone.rotation_mode == 'QUATERNION':
        rows = np.array([tuple(turn) for turn in turns])
        rows *= np.where((rows[0] * np.array(start)).sum() < 0, -1.0, 1.0)
        for i in range(1, len(rows)):
            if (rows[i] * rows[i - 1]).sum() < 0:
                rows[i] *= -1
        return rows
    last, rows = Euler(start, pose_bone.rotation_mode), []
    for turn in turns:
        last = turn.to_euler(pose_bone.rotation_mode, last)
        rows.append(tuple(last))
    return np.array(rows)


def _find(obj, path):
    return sorted((fcurve for fcurve in curves.fcurves(obj) if fcurve.data_path == path), key=lambda fcurve: fcurve.array_index)


def _mark(obj, paths):
    """What these curves are now, to see later whether someone changed them."""
    return [[path, fcurve.array_index, [[round(key.co.x, 2), round(key.co.y, 4)] for key in fcurve.keyframe_points]]
            for path in paths for fcurve in _find(obj, path)]


def _write(obj, name, path, rows, slopes, frames, first_frame):
    """Keys on these frames, going as fast there as the rows do."""
    for index in range(rows.shape[1]):
        fcurve, keyed = curves.ensure_fcurve(obj, path, index, name), []
        for place, frame in enumerate(frames):
            before = (frame - frames[place - 1]) / 3 if place else 1.0
            after = (frames[place + 1] - frame) / 3 if place + 1 < len(frames) else 1.0
            x, y, slope = first_frame + frame, float(rows[frame, index]), float(slopes[frame, index])
            keyed.append(keys.KeyRow(x, y, (x - before, y - slope * before), (x + after, y + slope * after),
                                     ('ALIGNED', 'ALIGNED') if 0 < place < len(frames) - 1 else ('FREE', 'FREE'), 'BEZIER', 'AUTO'))
        keys._rewrite(fcurve, keyed)


def _saved(obj):
    try:
        return json.loads(obj.animation_data.action.get(SAVED, "{}"))
    except (AttributeError, ValueError):
        return {}


def _save(obj, saved):
    action = obj.animation_data.action
    if saved:
        action[SAVED] = json.dumps(saved)
    elif SAVED in action:
        del action[SAVED]


def _slot_key(obj, name):
    return "%d/%s" % (obj.animation_data.action_slot.handle, name)


def with_drag(obj, names):
    """Those of these bones that have drag, and are as Drag left them."""
    if curves.channelbag(obj) is None:
        return []
    saved = _saved(obj)
    return [name for name in names if (entry := saved.get(_slot_key(obj, name))) and entry["now"] == _mark(obj, entry["paths"])]


@noise.quiet
def take_off(obj, names):
    """The keys from before. -> (how many parts, how many were changed since and stay as they are)"""
    saved, clean = _saved(obj), with_drag(obj, names)
    changed = [name for name in names if _slot_key(obj, name) in saved and name not in clean]
    bag = curves.channelbag(obj)
    for name in clean:
        entry = saved.pop(_slot_key(obj, name))
        for path in entry["paths"]:
            for fcurve in _find(obj, path):
                rows = next((rows for was_path, index, rows in entry["was"] if (was_path, index) == (path, fcurve.array_index)), None)
                if rows is None:   # there was no curve before
                    bag.fcurves.remove(fcurve)
                else:
                    keys._rewrite(fcurve, [keys.KeyRow(*row) for row in rows])
    if clean:
        _save(obj, saved)
    return len(clean), len(changed)


def _arms(obj):
    """The two controls that turn an R6 rig's arms, or ()"""
    if not body.is_r6(obj):
        return ()
    return tuple(switching.fk_name(obj, arm) for arm in body.ARMS)


def _hold_one_thing(obj, places):
    """The two arms, if both are picked and their hands are close together for a good part of it (arms that swing by the sides never are); else ()"""
    arms = _arms(obj)
    if not arms or not all(arm in places for arm in arms):
        return ()
    to_box, stud_size = body.boxes(obj)
    hands = []
    for part, name in zip(body.ARMS, arms):
        boxes = np.array([np.array(place) for place in places[name]]) @ to_box[part]
        hands.append(boxes[:, :3, 3] / stud_size - boxes[:, :3, 2])
    return arms if np.percentile(np.linalg.norm(hands[0] - hands[1], axis=1), 25) < NEAR else ()


@noise.quiet
def put_on(obj, names, *amounts):
    """_put_on, from the animation as it was and not on top of the last drag. If it can't, all stays as it is now."""
    paths = [path for name in names for path in _saved(obj).get(_slot_key(obj, name), {"paths": []})["paths"]]
    now = [(path, fcurve.array_index, keys._rows(fcurve)) for path in paths for fcurve in _find(obj, path)]
    saved, changed = _saved(obj), take_off(obj, names)[1]
    try:
        return {**_put_on(obj, names, *amounts), "changed": changed}
    except RuntimeError:
        for path, index, rows in now:
            keys._rewrite(curves.ensure_fcurve(obj, path, index), rows)
        _save(obj, saved)
        raise


def _put_on(obj, names, behind, past, most, loop=False):
    """Drag on these bones, over the whole clip. behind: frames, past: 0-0.9, most: degrees.
    -> {"keys": the most any part has now, "together": did the arms turn as one}"""
    first_frame, last_frame = curves.key_range(curves.bone_fcurves(obj))
    first_frame, last_frame = math.floor(first_frame + 0.01), math.ceil(last_frame - 0.01)
    length = last_frame - first_frame
    if length < 4:
        raise RuntimeError("The animation is too short for drag")
    bpy.context.view_layer.update()
    places, bases, held = sample(obj, names, first_frame, last_frame)
    if loop:
        for name in names:
            start, end = bases[name][0].to_quaternion(), bases[name][-1].to_quaternion()
            if _turn(end @ start.inverted()).length > math.radians(1.0):
                raise RuntimeError("This loop isn't closed yet: press Flow > Close the loop first, or turn It loops off")
    together = _hold_one_thing(obj, places)
    _places, new_bases = dragged(places, bases, held, curves.scene_fps(), behind / curves.scene_fps(), past, math.radians(most),
                                together, loop, back=min(3 * behind, length // 4))
    saved, stud_size, ready = _saved(obj), controls.stud(obj) if together else 1.0, {}
    for name in names:
        pose_bone = obj.pose.bones[name]
        path = _channel(pose_bone)
        turn_path = pose_bone.path_from_id(path)
        old = {fcurve.array_index: fcurve.evaluate(first_frame) for fcurve in _find(obj, turn_path)}
        start = [old.get(index, value) for index, value in enumerate(getattr(pose_bone, path))]
        new_turns = [basis.to_quaternion() for basis in new_bases[name]]
        rows = _in_channels(pose_bone, new_turns, start)
        fitted = np.array([tuple(turn) for turn in new_turns])
        for i in range(1, len(fitted)):
            if (fitted[i] * fitted[i - 1]).sum() < 0:
                fitted[i] *= -1
        written = {turn_path: rows}
        if name in together:   # turned about a point that isn't its own shoulder: it sits elsewhere
            spots = np.array([tuple(basis.translation) for basis in new_bases[name]])
            fitted = np.hstack([fitted, spots])
            written[pose_bone.path_from_id("location")] = spots
        ready[name] = (written, fitted)
    close = (CLOSE, 0.05 * stud_size)
    grip, most_keys = fit([ready[name][1] for name in together], close) if together else [], 0
    for name, (written, fitted) in ready.items():
        frames, paths = grip if name in together else fit([fitted], close), list(written)
        most_keys = max(most_keys, len(frames))
        entry = {"paths": paths, "was": [[fcurve.data_path, fcurve.array_index, keys._rows(fcurve)]
                                         for each in paths for fcurve in _find(obj, each)]}
        for each, values in written.items():
            slopes = _slopes(values)
            if loop:   # as fast at the end as at the start
                sign = -1.0 if values.shape[1] == 4 and (values[0] * values[-1]).sum() < 0 else 1.0
                slopes[0] = ((values[1] - values[0]) + sign * (values[-1] - values[-2])) / 2
                slopes[-1] = sign * slopes[0]
            _write(obj, name, each, values, slopes, frames, first_frame)
        entry["now"] = _mark(obj, paths)
        saved[_slot_key(obj, name)] = entry
    _save(obj, saved)
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    return {"keys": most_keys, "together": bool(together)}


# ---------------------------------------------------------------- the button

def picked(context):
    """(the rig, the bones Drag works on, a problem to say)"""
    obj = rig_of(context)
    if obj is None or context.active_object is not obj or obj.mode != 'POSE':
        return obj, [], "Select the parts that drag, in Pose Mode"
    parts = [bone for bone in obj.pose.bones if bone.select]
    if not parts:
        return obj, [], "Select the parts that drag: arms, a sword, a tail"
    if not curves.bone_fcurves(obj):
        return obj, [], "This rig has no animation to follow yet"
    if keys.is_stepped(obj):
        return obj, [], "Go back to smooth first: stepped keys are made from your smooth ones"
    for bone in parts:
        if bone.name.startswith(IK_CONTROLS):
            return obj, [], "Drag turns a part, and an IK control is moved. Put that limb in FK first"
        if any(item.type in {'COPY_TRANSFORMS', 'COPY_ROTATION', 'IK'} and not item.mute and item.influence > 0.5 for item in bone.constraints):
            return obj, [], "%s follows something else. Select the control that moves it" % hud.plain(bone.name)
        if bone.rotation_mode == 'AXIS_ANGLE':
            return obj, [], "%s turns in Axis Angle. Set it to Quaternion first" % hud.plain(bone.name)
    return obj, [bone.name for bone in parts], ""


IK_CONTROLS = ("CTRL-IK-", "CTRL-Pole-", "CTRL-Hip-")


class RIGKIT_OT_keys_drag(bpy.types.Operator):
    """The selected parts come after the body, swing past and settle. Press again to try other amounts"""
    bl_idname = "rig_kit.keys_drag"
    bl_label = "Add Drag"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        settings = context.window_manager.rigkit_drag
        obj, names, problem = picked(context)
        if problem:
            self.report({'ERROR'}, problem)
            return {'CANCELLED'}
        try:
            done = put_on(obj, names, settings.behind, settings.past / 100, settings.most, settings.loops)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        said = "%d %s, up to %d keys each" % (len(names), "part drags" if len(names) == 1 else "parts drag", done["keys"])
        if done["together"]:
            said += ". Both hands kept together"
        if done["changed"]:
            said += ". You had changed keys since the last drag, so this one is on top of it"
        self.report({'INFO'}, said)
        return {'FINISHED'}


class RIGKIT_OT_keys_drag_off(bpy.types.Operator):
    """Give the selected parts the keys back that they had before Drag"""
    bl_idname = "rig_kit.keys_drag_off"
    bl_label = "Take Drag Off"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj, names, problem = picked(context)
        n_off, n_changed = take_off(obj, names) if names else (0, 0)
        if n_changed:
            self.report({'WARNING'}, "%d with keys you changed since: those stay as they are" % n_changed)
        elif not n_off:
            self.report({'ERROR'}, problem or "No drag on these parts")
            return {'CANCELLED'}
        else:
            self.report({'INFO'}, "The keys from before are back")
        context.scene.frame_set(context.scene.frame_current)
        return {'FINISHED'} if n_off else {'CANCELLED'}


# ---------------------------------------------------------------- the page, and register

class RigKitDrag(bpy.types.PropertyGroup):
    behind: bpy.props.IntProperty(name="Behind", default=3, min=1, max=20, description="How many frames late the part comes")
    past: bpy.props.IntProperty(name="Swing past", default=20, min=0, max=80, subtype='PERCENTAGE',
                                description="How far it goes over when the body stops")
    most: bpy.props.IntProperty(name="At most", default=15, min=3, max=80, description="How many degrees from your animation it may get")
    loops: bpy.props.BoolProperty(name="It loops", default=False, description="The end swings on into the start")


def _nudge(name, by=1):
    def run(change):
        settings = bpy.context.window_manager.rigkit_drag
        setattr(settings, name, getattr(settings, name) + change * by)
        hud.tag_redraw()
    return run


def _flip():
    settings = bpy.context.window_manager.rigkit_drag
    settings.loops = not settings.loops
    hud.tag_redraw()


def build(builder, context):
    settings = context.window_manager.rigkit_drag
    obj, names, problem = picked(context)
    on = with_drag(obj, names) if names else []
    builder.block("How it drags", 220.0)
    builder.steppers([("drag:behind", "Behind", "%d %s" % (settings.behind, "frame" if settings.behind == 1 else "frames"), _nudge("behind"))])
    builder.steppers([("drag:past", "Swing past", "%d%%" % settings.past, _nudge("past", 5))])
    builder.steppers([("drag:most", "At most", "%d\u00b0" % settings.most, _nudge("most"))])
    builder.block("Drag", 220.0)
    builder.pair("Selected", "1 part" if len(names) == 1 else "%d parts" % len(names))
    builder.switch("drag:loops", "It loops", settings.loops, _flip)
    builder.buttons([("drag:on", "Change the drag" if on else "Add drag", ("op", "rig_kit.keys_drag", {}),
                      {"style": "primary"} if names else {"disabled": True})])
    builder.buttons([("drag:off", "Take it off", ("op", "rig_kit.keys_drag_off", {}), {} if on else {"disabled": True})])
    builder.note(problem + "." if problem else
                 "Arms then the sword, or a whole tail: select them together and each follows the one before it.")


CLASSES = (RigKitDrag, RIGKIT_OT_keys_drag, RIGKIT_OT_keys_drag_off)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rigkit_drag = bpy.props.PointerProperty(type=RigKitDrag)


def unregister():
    if hasattr(bpy.types.WindowManager, "rigkit_drag"):
        del bpy.types.WindowManager.rigkit_drag
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
