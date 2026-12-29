# SPDX-License-Identifier: GPL-3.0-or-later
"""Pins (shares the Pose tile): a hand or a foot stays where it is while you move the body, in FK, with no switch to IK.
And Clear Arms while you pose: an arm that you turn into the body slides out of it as you turn it (zter, 2026-12-24).

Both watch the rig after every update on the frame you are on, and only answer what you move there: going to another frame,
playing, or moving the pinned limb itself just makes that the new place. The limb gets its key once the body has its own.
A pinned R6 limb turns to keep its joint at the body and its end on the pin, and slides along itself for the rest; a limb
of three parts bends. Undo has the pose but not our key, which comes after it, so what is still owed is kept on the rig.
"""
import json
import math
import time
import traceback

import numpy as np

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

from . import body, controls, curves, dock_icons, hud, noise, older, shared, switching
from .controls import rig_of
from .drag import _carriers

PINS, OWED = "rk_pins", "rk_pins_owed"
EPS = 1e-4
NEAR = 0.35     # studs: a foot this close to the pin on another key was meant to be on it
CLOSE = 0.05    # studs a steadied foot may still slide
_state = {}     # rig's name -> what was seen last (see _capture)
_busy = [0]
_said = {"pins": ""}


# ---------------------------------------------------------------- which limb

def limb_of(obj, pin):
    """(the bones that pose it, from the body out; its end, in the last one's space; which way it bends if it is straight)"""
    bones = obj.data.bones
    if not pin.startswith("bone:"):
        parts = next((parts for table in (controls.R6_LIMBS, controls.R15_LIMBS) for limb, parts in table.items()
                      if "%s_%s" % limb == pin and all(part in bones for part in parts)), None)
        if parts is None:
            return None
        names = tuple(switching.fk_name(obj, part) for part in parts)
        middle, up, front = controls.part_frame(obj, parts[-1])
        if len(parts) > 1:
            return names, Vector(), front if pin.endswith("leg") else -front
        return names, bones[parts[0]].matrix_local.inverted() @ (middle - up * controls.stud(obj)), front
    name = pin[5:]
    if name not in bones:
        return None
    bone = bones[name]
    middle, top = bone.parent, bone.parent.parent if bone.parent is not None else None
    if top is not None and bone.use_deform and all((below.head_local - above.tail_local).length < 0.1 * above.length
                                                   for above, below in ((top, middle), (middle, bone))):
        return (top.name, middle.name, name), Vector(), top.matrix_local.col[2].to_3d()
    return (name,), Vector((0.0, bone.length, 0.0)), Vector((0.0, -1.0, 0.0))


def pins_of(obj):
    try:
        return [pin for pin in json.loads(obj.get(PINS, "[]")) if limb_of(obj, pin) is not None]
    except (ValueError, TypeError):
        return []


def in_ik(obj, pin):
    return obj.get("rk_ik_" + pin, 0.0) > 0.5 or any(
        constraint.type == 'IK' and not constraint.mute and constraint.influence > 0.5
        for name in limb_of(obj, pin)[0] for constraint in obj.pose.bones[name].constraints)


def set_pin(obj, pin, on):
    now = [other for other in pins_of(obj) if other != pin]
    if on:
        if in_ik(obj, pin):
            raise RuntimeError("That limb is in IK, where it stays put already")
        now.append(pin)
    if now:
        obj[PINS] = json.dumps(now)
    elif PINS in obj:
        del obj[PINS]
    if not now and OWED in obj:
        del obj[OWED]
    _state.pop(obj.name, None)
    look(obj)


# ---------------------------------------------------------------- where it goes

def _placed(pose_bone, basis):
    """Where a bone would be with other channels, everything that carries it as it is now."""
    bone, parents = pose_bone.bone, {}
    if bone.parent is not None:
        parents = {"parent_matrix": pose_bone.parent.matrix, "parent_matrix_local": bone.parent.matrix_local}
    now = bone.convert_local_to_pose(pose_bone.matrix_basis, bone.matrix_local, **parents)
    return pose_bone.matrix @ now.inverted() @ bone.convert_local_to_pose(basis, bone.matrix_local, **parents)


def _aimed(was, direction, wanted):
    """A turn that points direction (as it was) the wanted way, by as little as it takes."""
    return direction.rotation_difference(wanted).to_matrix() @ was


def _solve_one(obj, name, end, was, joint):
    """One rigid part: its end stays, it points from there to its joint, and slides along itself if that is nearer or further."""
    rotation, spot = was.to_quaternion().to_matrix(), was @ end
    reach = rotation @ end
    if (spot - joint).length > 0.05 * reach.length:
        rotation = _aimed(rotation, reach, spot - joint)
    place = Matrix.Translation(spot - rotation @ end) @ rotation.to_4x4()
    return {name: switching._basis(obj.pose.bones[name], place)}


def _solve_three(obj, names, bend, was, shoulder):
    """Three parts in a row: the last stays, the two before it bend to reach it. Too far away, it comes along."""
    upper, lower, last = was
    wrist, old = last.translation, last.translation - upper.translation
    first, second = (lower.translation - upper.translation).length, (last.translation - lower.translation).length
    line = wrist - shoulder
    distance = max(abs(first - second) + 1e-4, min(first + second - 1e-5, line.length))
    line = line.normalized() if line.length > 1e-6 else old.normalized()
    swing = old.rotation_difference(line)
    elbow = lower.translation - upper.translation
    out = swing @ (elbow - elbow.project(old))
    if out.length < 0.02 * first:   # straight: the way a knee or an elbow goes
        out = upper.to_quaternion() @ (obj.data.bones[names[0]].matrix_local.to_quaternion().inverted() @ bend)
    out = (out - out.project(line)).normalized()
    along = (first ** 2 - second ** 2 + distance ** 2) / (2 * distance)
    knee = shoulder + line * along + out * math.sqrt(max(0.0, first ** 2 - along ** 2))
    end = shoulder + line * distance
    turns = [_aimed(swing.to_matrix() @ matrix.to_quaternion().to_matrix(), swing @ (stop - start), new_stop - new_start)
             for matrix, start, stop, new_start, new_stop in ((upper, upper.translation, lower.translation, shoulder, knee),
                                                              (lower, lower.translation, last.translation, knee, end))]
    places = [Matrix.Translation(spot) @ turn.to_4x4() for spot, turn in zip((shoulder, knee), turns)]
    places.append(Matrix.Translation(end) @ last.to_quaternion().to_matrix().to_4x4())
    bones = obj.pose.bones
    return {name: switching._basis(bones[name], place, places[i - 1] if i else None) for i, (name, place) in enumerate(zip(names, places))}


def _solve(obj, pin, seen):
    """The channels that put a pinned limb back. seen: {"bases", "places" (in the world)} from when it was right."""
    names, end, bend = limb_of(obj, pin)
    to_rig = obj.matrix_world.inverted()
    was = [to_rig @ place for place in seen["places"]]
    joint = _placed(obj.pose.bones[names[0]], seen["bases"][0]).translation
    if len(names) == 1:
        return _solve_one(obj, names[0], end, was[0], joint)
    return _solve_three(obj, names, bend, was, joint)


def _off(obj, pin, seen):
    """How far the end is from the pin, in studs (a turned hand counts too)."""
    names, end, _bend = limb_of(obj, pin)
    now, was = obj.matrix_world @ obj.pose.bones[names[-1]].matrix, seen["places"][-1]
    off = (now @ end - was @ end).length / (controls.stud(obj) * obj.matrix_world.median_scale)
    if len(names) > 1:
        off += 2 * math.acos(min(1.0, abs(now.to_quaternion().dot(was.to_quaternion()))))
    return off


# ---------------------------------------------------------------- keys

def _same(this, that, close=1e-5):
    return all(abs(a - b) < close for row, other in zip(this, that) for a, b in zip(row, other))


def _curves_of(obj, name):
    return {(fcurve.data_path.rpartition(".")[2], fcurve.array_index): fcurve for fcurve in curves.fcurves(obj)
            if curves.bone_of(fcurve) == name and len(fcurve.keyframe_points)}


def _is_keyed(obj, name, frame):
    """Whether a bone is where its keys put it (a bone without any always is)."""
    pose_bone = obj.pose.bones[name]
    return all(abs(getattr(pose_bone, path)[index] - fcurve.evaluate(frame)) < 1e-4 for (path, index), fcurve in _curves_of(obj, name).items()
               if path in {"location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle"})


def _all_carriers(obj, name, found=None):
    found = set() if found is None else found
    for item in _carriers(obj.pose.bones[name]):
        holder = item if isinstance(item, bpy.types.PoseBone) else obj.pose.bones.get(item.subtarget)
        if holder is not None and holder.name not in found:
            found.add(holder.name)
            _all_carriers(obj, holder.name, found)
    return found


def _key_frames(obj, names):
    return sorted({round(key.co.x) for name in names for fcurve in _curves_of(obj, name).values() for key in fcurve.keyframe_points})


@noise.quiet
def put_key(obj, name, frame, before, others=(), rotation=True):
    """Key a control as it is posed now. A channel that had no keys was the same on every frame, so it first gets
    that value (before, its basis then) on the control's other keys, or on others if it has none."""
    from .posing import _set_key
    pose_bone, had = obj.pose.bones[name], _curves_of(obj, name)
    path = switching._channels(pose_bone)[-1][0]
    held = switching._values(pose_bone, before, (0.0, 0.0, 0.0, *getattr(pose_bone, path)))
    frames = _key_frames(obj, [name]) or list(others)
    for i, (path, index) in enumerate(switching._channels(pose_bone)):
        if path != "location" and not rotation:
            continue
        value = getattr(pose_bone, path)[index]
        if (path, index) not in had and path == "location" and abs(value - held[i]) < 1e-6 and had:
            continue   # it only turns: no keys for a place it never leaves
        fcurve = curves.ensure_fcurve(obj, pose_bone.path_from_id(path), index, name)
        if (path, index) not in had:
            for other in frames:
                if other != frame:
                    fcurve.keyframe_points.insert(other, held[i], options={'FAST'})
            fcurve.update()
        _set_key(fcurve, frame, value)


def _wants_keys(obj, names):
    return bpy.context.scene.tool_settings.use_keyframe_insert_auto or bool(_key_frames(obj, names))


def _settle(obj):
    """Give what was moved its key, once what moved it has one. -> True when nothing is owed any more"""
    try:
        owed = json.loads(obj.get(OWED, "{}"))
    except ValueError:
        owed = {}
    frame, left = bpy.context.scene.frame_current, {}
    if owed and owed.get("frame") == frame:
        for name, entry in owed["bones"].items():
            if name not in obj.pose.bones:
                continue
            carriers = _all_carriers(obj, name) if entry["pin"] else set()
            if not all(_is_keyed(obj, other, frame) for other in carriers):
                left[name] = entry
            elif not entry["pin"] and not _turn_is_keyed(obj, name, frame):
                left[name] = entry
            elif _wants_keys(obj, carriers | {name}):
                before = Matrix([entry["before"][i * 4:i * 4 + 4] for i in range(4)])
                if _same(before, obj.pose.bones[name].matrix_basis, 1e-4) and _is_keyed(obj, name, frame):
                    continue   # Esc, or moved back: nothing to key
                put_key(obj, name, frame, before, _key_frames(obj, carriers), rotation=entry["pin"])
    if left:
        obj[OWED] = json.dumps({"frame": frame, "bones": left})
    elif OWED in obj:
        del obj[OWED]
    return not left


def _turn_is_keyed(obj, name, frame):
    pose_bone = obj.pose.bones[name]
    return all(abs(getattr(pose_bone, path)[index] - fcurve.evaluate(frame)) < 1e-4 for (path, index), fcurve in _curves_of(obj, name).items()
               if path.startswith("rotation"))


def _owe(obj, name, before, pin):
    try:
        owed = json.loads(obj.get(OWED, "{}"))
    except ValueError:
        owed = {}
    frame = bpy.context.scene.frame_current
    if owed.get("frame") != frame:
        owed = {"frame": frame, "bones": {}}
    if name not in owed["bones"]:
        owed["bones"][name] = {"pin": pin, "before": [value for row in before for value in row]}
        obj[OWED] = json.dumps(owed)


# ---------------------------------------------------------------- watching

def _capture(obj):
    """Take everything as it is now for right."""
    seen = {"frame": bpy.context.scene.frame_current, "pins": {}, "arms": {}}
    for pin in pins_of(obj):
        seen["pins"][pin] = _see(obj, pin)
    if _clears(obj):
        torso = obj.pose.bones["Torso"].matrix
        for arm, control in _free_arms(obj).items():
            pose_bone = obj.pose.bones[control]
            seen["arms"][arm] = {"base": pose_bone.location.copy(), "set": pose_bone.location.copy(),
                                 "held": torso.inverted() @ obj.pose.bones[arm].matrix}
    _state[obj.name] = seen
    return seen


def forget(obj):
    """The keys were rewritten under it: what is there now is right, and nothing is owed."""
    _state.pop(obj.name, None)
    if OWED in obj:
        del obj[OWED]


def _see(obj, pin):
    bones = [obj.pose.bones[name] for name in limb_of(obj, pin)[0]]
    return {"bases": [bone.matrix_basis.copy() for bone in bones], "set": [bone.matrix_basis.copy() for bone in bones],
            "places": [obj.matrix_world @ bone.matrix for bone in bones]}


def _clears(obj):
    return getattr(bpy.context.window_manager, "rigkit_pose_live", False) and body.is_r6(obj) and controls.posed_by(obj) in (None, obj)


def _free_arms(obj):
    pinned = pins_of(obj)
    return {arm: switching.fk_name(obj, arm) for (side, limb), (arm,) in controls.R6_LIMBS.items()
            if limb == "arm" and "%s_arm" % side not in pinned and obj.get("rk_ik_%s_arm" % side, 0.0) <= 0.5}


def look(obj):
    """Answer what has been moved on this frame. -> whether it moved anything"""
    seen, frame = _state.get(obj.name), bpy.context.scene.frame_current
    if seen is None or seen["frame"] != frame or set(seen["pins"]) != set(pins_of(obj)) or (_clears(obj) and set(seen["arms"]) != set(_free_arms(obj))):
        _capture(obj)
        return False
    moved = False
    for pin, was in seen["pins"].items():
        names = limb_of(obj, pin)[0]
        now = [obj.pose.bones[name].matrix_basis for name in names]
        if not all(_same(this, that) for this, that in zip(now, was["set"])):
            owed = json.loads(obj.get(OWED, "{}")).get("bones", {})
            if not (names[0] in owed and any(_curves_of(obj, name) for name in names) and all(_is_keyed(obj, name, frame) for name in names)):
                seen["pins"][pin] = _see(obj, pin)   # you moved the limb itself: this is its place now
                continue
            # else its animation took it back to its old keys before it had this one: put it there again
        if in_ik(obj, pin) or _off(obj, pin, was) < EPS:
            continue
        bases = _solve(obj, pin, was)
        if len(names) > 1 and all(_same(bases[name], obj.pose.bones[name].matrix_basis, 1e-4) for name in names):
            continue   # out of reach: as near as it gets
        for name, before in zip(names, was["bases"]):
            _owe(obj, name, before, True)
        _apply(obj, bases)
        was["set"] = [obj.pose.bones[name].matrix_basis.copy() for name in names]
        moved = True
    if _clears(obj):
        moved = _clear(obj, seen) or moved
    return moved


def _apply(obj, bases):
    for name, basis in bases.items():
        pose_bone = obj.pose.bones[name]
        path = switching._channels(pose_bone)[-1][0]
        values = switching._values(pose_bone, basis, (*pose_bone.location, *getattr(pose_bone, path)))
        pose_bone.location = values[:3]
        setattr(pose_bone, path, values[3:])


def _clear(obj, seen):
    """An arm that was turned or moved against the body slides out of it, from where you have it and not from where it slid to."""
    allowed, moved = bpy.context.window_manager.rigkit_pose_deep / 100.0, False
    torso, boxes = obj.pose.bones["Torso"].matrix, None
    for arm, control in _free_arms(obj).items():
        pose_bone, was = obj.pose.bones[control], seen["arms"][arm]
        held = torso.inverted() @ obj.pose.bones[arm].matrix
        if _same(held, was["held"], 1e-4):
            continue
        if (pose_bone.location - was["set"]).length > 1e-5:
            was["base"] = pose_bone.location.copy()
        _, turn, scale = pose_bone.matrix_basis.decompose()
        target = _placed(pose_bone, Matrix.LocRotScale(was["base"], turn, scale))
        to_box, stud_size = boxes = boxes or body.boxes(obj)
        arm_box, torso_box = np.array(target) @ to_box[arm], np.array(torso) @ to_box["Torso"]
        arm_box[:3, 3] /= stud_size
        torso_box[:3, 3] /= stud_size
        offset = body.slide_out(arm_box, torso_box, allowed)
        if offset is None:   # no way out near here: as far out as it was, rather than a jump back in
            target = _placed(pose_bone, Matrix.LocRotScale(was["set"], turn, scale))
        else:
            target = Matrix.Translation(Vector(offset) * stud_size) @ target
        spot = switching._basis(pose_bone, target).translation
        if (spot - pose_bone.location).length > 1e-5:
            _owe(obj, control, Matrix.Translation(was["base"]) @ turn.to_matrix().to_4x4(), False)
            pose_bone.location = spot
            moved = True
        was["set"] = pose_bone.location.copy()
        was["held"] = torso.inverted() @ target
    return moved


_moved = [0.0]   # when the scene last changed
_noted = [0]     # the operator that had run last when the keys were last written


def _last_run():
    ran = bpy.context.window_manager.operators
    return ran[-1] if len(ran) else None


def _dragging():
    if not older.SEES_MODALS:   # Blender 4.0 and 4.1 don't say: once a move is in the history, or nothing has moved for a moment
        last = _last_run()
        if _noted[0] is None:   # (an undo: nothing is held)
            return False
        if last is not None and last.bl_idname.startswith("TRANSFORM_OT") and last.as_pointer() != _noted[0]:
            return False
        return time.monotonic() - _moved[0] < 0.6
    return any(operator.bl_idname.startswith("TRANSFORM_OT") for window in bpy.context.window_manager.windows
               for operator in window.modal_operators)


def _rig():
    obj = getattr(bpy.context.view_layer.objects, "active", None) if bpy.context.view_layer else None
    if obj is None or obj.type != 'ARMATURE' or obj.mode != 'POSE' or not (PINS in obj or OWED in obj or _clears(obj)):
        return None
    return obj


def _playing():
    return any(window.screen.is_animation_playing for window in bpy.context.window_manager.windows)


def _soon():
    """The keys that are owed, when the mouse has let go."""
    obj = _rig()
    if obj is None or OWED not in obj:
        return None
    if _dragging():
        return 0.05
    _busy[0] += 1
    try:
        last = _last_run()
        _noted[0] = last.as_pointer() if last is not None else 0
        _settle(obj)
    except Exception:
        traceback.print_exc()
    finally:
        _busy[0] -= 1
    hud.tag_redraw()
    return None


@persistent
def _on_update(scene, depsgraph):
    if _busy[0] or shared.baking():
        return
    obj = _rig()
    if obj is None or _playing():
        return
    _busy[0] += 1
    try:
        look(obj)
        _moved[0] = time.monotonic()
        if OWED in obj and not bpy.app.background and not bpy.app.timers.is_registered(_soon):
            bpy.app.timers.register(_soon, first_interval=0.02)
    except Exception:
        traceback.print_exc()
    finally:
        _busy[0] -= 1


@persistent
def _on_frame(scene, depsgraph):
    if _busy[0] or shared.baking():
        return
    obj = _rig()
    if obj is not None:
        if OWED in obj:
            del obj[OWED]   # the body went to its keys again too
        _capture(obj)


@persistent
def _on_undo(*_args):
    """Undo gives the pose from before our key back: what it owes is still written on the rig."""
    _state.clear()
    _noted[0] = None
    obj = _rig()
    if obj is None:
        return
    _capture(obj)
    if OWED in obj and not bpy.app.background and not bpy.app.timers.is_registered(_soon):
        bpy.app.timers.register(_soon, first_interval=0.02)


# ---------------------------------------------------------------- no sliding between the keys

def steady(obj, pin):
    """Keep a pinned end where it is now on every frame around this one that has it near there on its keys, with as few
    new keys as that takes. -> (first frame, last frame, keys added, the furthest it still slides, in studs)"""
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    names, end, _bend = limb_of(obj, pin)
    if in_ik(obj, pin):
        raise RuntimeError("That limb is in IK, where it stays put already")
    seen, stud_size = _see(obj, pin), controls.stud(obj) * obj.matrix_world.median_scale
    spot = seen["places"][-1] @ end
    keys = _key_frames(obj, _all_carriers(obj, names[0]) | set(names))

    def off(frame):
        scene.frame_set(frame)
        return (obj.matrix_world @ obj.pose.bones[names[-1]].matrix @ end - spot).length / stud_size
    _busy[0] += 1
    try:
        first = last = now
        for frame in [key for key in keys if key < now][::-1]:
            if off(frame) > NEAR:
                break
            first = frame
        for frame in [key for key in keys if key > now]:
            if off(frame) > NEAR:
                break
            last = frame
        if last - first < 2:
            raise RuntimeError("The end isn't near here on the key before or after, so there is nothing to keep still")
        todo, added, had = [frame for frame in {first, last, *(key for key in keys if first < key < last)}], 0, set(_key_frames(obj, names))
        for _ in range(8):
            for frame in sorted(todo):
                if off(frame) < CLOSE / 5:
                    continue
                here = dict(seen, bases=[obj.pose.bones[name].matrix_basis.copy() for name in names])
                before = here["bases"]
                _apply(obj, _solve(obj, pin, here))
                for name, basis in zip(names, before):
                    put_key(obj, name, frame, basis, [first, last])
            slides = {frame: off(frame) for frame in range(first, last + 1)}
            over = [frame for frame, slid in slides.items() if slid > CLOSE]
            if not over:
                break
            todo = [max(run, key=slides.get) for run in switching._runs(over)]
        added = len(set(_key_frames(obj, names)) - had)
    finally:
        scene.frame_set(now)
        _busy[0] -= 1
    _capture(obj)
    return first, last, added, max(slides.values())


# ---------------------------------------------------------------- buttons

class _PinOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and controls.posed_by(obj) in (None, obj)

    def execute(self, context):
        obj = rig_of(context)
        controls.set_mode(obj, 'POSE')
        try:
            self.report({'INFO'}, self.go(context, obj))
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class RIGKIT_OT_pin(_PinOp, bpy.types.Operator):
    """This hand or foot stays where it is while you move the body. Click again to let go"""
    bl_idname = "rig_kit.pin"
    bl_label = "Pin"

    pin: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def go(self, context, obj):
        pins = [self.pin] if self.pin else ["bone:" + bone.name for bone in obj.pose.bones if bone.select]
        if not pins:
            raise RuntimeError("Select the hand or foot first")
        on = not all(pin in pins_of(obj) for pin in pins)
        for pin in pins:
            set_pin(obj, pin, on)
        return "It stays there while you move the body" if on else "Let go"


class RIGKIT_OT_pins_off(_PinOp, bpy.types.Operator):
    """Let go of every pin"""
    bl_idname = "rig_kit.pins_off"
    bl_label = "Let Go of All"

    def go(self, context, obj):
        for pin in pins_of(obj):
            set_pin(obj, pin, False)
        return "Let go of every pin"


class RIGKIT_OT_pins_steady(_PinOp, bpy.types.Operator):
    """Between the keys around this frame where the pinned end is near here, it stays exactly here. Adds a key only where it slid"""
    bl_idname = "rig_kit.pins_steady"
    bl_label = "Stop It Sliding"

    def go(self, context, obj):
        pins = pins_of(obj)
        if not pins:
            raise RuntimeError("Pin a hand or a foot first")
        done, problem = [], None
        for pin in pins:
            try:
                done.append(steady(obj, pin))
            except RuntimeError as error:
                problem = error
        if not done:
            raise problem
        return "Still from frame %d to %d, %d keys added" % (min(d[0] for d in done), max(d[1] for d in done), sum(d[2] for d in done))


def build(builder, context):
    obj = rig_of(context)
    if not RIGKIT_OT_pin.poll(context):
        builder.text("Select a rig to pin its hands and feet." if obj is None else "Another rig moves this one. Select that one.", color="text")
        return
    pins, limbs = pins_of(obj), [tag for tag, _label in controls.LIMB_NAMES if limb_of(obj, tag) is not None]
    others = [pin for pin in pins if pin.startswith("bone:")]
    if limbs:
        builder.block("Pin", 96.0)
        builder.figure({tag: ("pin:" + tag, ("op", "rig_kit.pin", {"pin": tag}), tag in pins) for tag in limbs})
    builder.block("Any part" if limbs else "Pin", 200.0)
    builder.pair("Pinned", "%d" % len(pins) if pins else "none")
    picked = [bone.name for bone in obj.pose.bones if bone.select] if obj.mode == 'POSE' else []
    on = bool(picked) and all("bone:" + name in others for name in picked)
    builder.buttons([("pin:selected", "Let go of selected" if on else "Pin selected", ("op", "rig_kit.pin", {}),
                      ({} if limbs else {"style": "primary"}) if picked else {"disabled": True})])
    builder.buttons([("pin:off", "Let go of all", ("op", "rig_kit.pins_off", {}), {} if pins else {"disabled": True})])
    builder.block("Between keys", 200.0)
    builder.buttons([("pin:steady", "Stop it sliding", ("op", "rig_kit.pins_steady", {}),
                      {"style": "primary"} if pins and curves.bone_fcurves(obj) else {"disabled": True})])
    ik = [pin for pin in pins if in_ik(obj, pin)]
    builder.note("A pinned limb in IK stays put by itself: its pin does nothing there." if ik else
                 "Unparented legs stay put already when the body moves. Parented ones need the pin." if pins and
                 all(pin.endswith("_leg") for pin in pins) and obj.get("rk_unparent", 0.0) > 0.5 else
                 "Now move the body: what is pinned stays where it is on this frame." if pins else
                 "Click a hand or foot, then move the body. It stays put, with no switch to IK." if limbs else
                 "Select a hand or foot and pin it, then move the body.")


# ---------------------------------------------------------------- the mark in the view

_draw_handle = {"it": None}


def _draw():
    obj, context = bpy.context.active_object, bpy.context
    if obj is None or obj.type != 'ARMATURE' or PINS not in obj or not context.space_data.overlay.show_overlays:
        return
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    size = 7.0 * context.preferences.system.ui_scale
    gpu.state.blend_set('ALPHA')
    try:
        for pin in pins_of(obj):
            names, end, _bend = limb_of(obj, pin)
            at = location_3d_to_region_2d(context.region, context.region_data, obj.matrix_world @ obj.pose.bones[names[-1]].matrix @ end)
            if at is None:
                continue
            ring = [(at.x + math.cos(i / 24 * 2 * math.pi) * size, at.y + math.sin(i / 24 * 2 * math.pi) * size) for i in range(24)]
            dot = [(at.x + (x - at.x) * 0.4, at.y + (y - at.y) * 0.4) for x, y in ring]
            shader.uniform_float("color", (0.0, 0.0, 0.0, 0.55))
            batch_for_shader(shader, 'TRI_FAN', {"pos": [tuple(at), *ring, ring[0]]}).draw(shader)
            shader.uniform_float("color", tuple(hud.C["accent"][:3]) + (1.0,))
            batch_for_shader(shader, 'TRI_FAN', {"pos": [tuple(at), *dot, dot[0]]}).draw(shader)
            batch_for_shader(shader, 'LINE_LOOP', {"pos": ring}).draw(shader)
    finally:
        gpu.state.blend_set('NONE')


CLASSES = (RIGKIT_OT_pin, RIGKIT_OT_pins_off, RIGKIT_OT_pins_steady)
_HANDLERS = (("depsgraph_update_post", _on_update), ("frame_change_post", _on_frame), ("undo_post", _on_undo),
             ("redo_post", _on_undo), ("load_post", _on_undo))


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rigkit_pose_live = bpy.props.BoolProperty(default=False, update=lambda self, context: _state.clear())
    for name, handler in _HANDLERS:
        getattr(bpy.app.handlers, name).append(handler)
    hud.add_panel("pins", "Pins", "Pins", dock_icons.POSE, build, order=46)
    if not bpy.app.background:
        _draw_handle["it"] = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    hud.remove_panel("pins")
    if _draw_handle["it"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle["it"], 'WINDOW')
        _draw_handle["it"] = None
    for name, handler in _HANDLERS:
        if handler in getattr(bpy.app.handlers, name):
            getattr(bpy.app.handlers, name).remove(handler)
    if bpy.app.timers.is_registered(_soon):
        bpy.app.timers.unregister(_soon)
    _state.clear()
    if hasattr(bpy.types.WindowManager, "rigkit_pose_live"):
        del bpy.types.WindowManager.rigkit_pose_live
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
