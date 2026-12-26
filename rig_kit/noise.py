# SPDX-License-Identifier: GPL-3.0-or-later
"""Shakes on a rig's parts: the Graph Editor's own Noise and waves, put on the curves of the controls that move them (limb_shake.py
is the page; zter, 2026-12-26).

A shake is an entry on the action: its kind, parts, frames, strength and speed. follow() makes the curves' Noise modifiers
match the entries, so a switch to IK, a Layer or Remove controls only has to call it. The keys are never touched, but for
a part that has none: a curve needs one key to shake.

Blender's Noise runs from 0 to 1 and not around 0, so one alone would also push the part to the side. They come in twos,
one added and one taken away: together they shake around the pose. Part of a shake is one move of the whole body (the Graph
Editor's sine waves, the same for every part), or it would be six blocks that shake by themselves.

Everything that reads the animation to write keys has to do so with the shakes held still (still, @quiet), or the shake
would end up in the keys and then come on top of them again.
"""
import collections
import contextlib
import functools
import json
import math
import random
import zlib

import bpy
from mathutils import Euler, Quaternion, Vector

from . import curves

SAVED = "rigkit_shakes"           # on the action, one per slot
MOD = "Mastery Shake "
BODY = ("head", "torso", "L_arm", "R_arm", "L_leg", "R_leg")   # parts by these names fit any R6 or R15; any other is a bone's
JOINTS = {"head": ("Head",), "torso": ("Torso",)}, {"head": ("Head",), "torso": ("UpperTorso",)}   # R6, R15

Kind = collections.namedtuple("Kind", "label hint turn studs often depth seconds rise fall together beats end up late sharp", defaults=((), False, 0.0, (0, 0, 0, 0), False))
# How it looks. turn: degrees the head, torso, arms and legs go at most, about. studs: the body's place. often: a second.
# seconds: how long it is put on for; rise and fall: its fades, as parts of that. together: how much of it is one move that
# goes through the whole body, the rest is each part's own; beats: that move is waves ((how fast, how much), ...) with
# their tops on the first frame (or the last: end), two a little apart come in bursts. up: studs the ground
# throws it, and that move is its jolts. late: seconds after the body for the same four. sharp: most of it is near the top.
# Strain is read off a fight clip: arms 3-4 degrees, 4-6 a second.
KINDS = {
    "strain": Kind("Strain", "gripping, pushing, holding someone down", (2.2, 1.6, 4.8, 1.0), 0.03, 5.0, 1, 1.0, 0.2, 0.2, 0.65,
                   ((1.0, 0.82), (1.37, 0.18))),
    "tremble": Kind("Tremble", "scared, cold or hurt", (2.4, 1.1, 2.5, 1.1), 0.012, 9.5, 0, 1.5, 0.15, 0.15, 0.55, ((0.9, 0.5), (1.1, 0.5))),
    "charge": Kind("Charge up", "grows until the moment it lets go", (3.2, 2.7, 6.5, 1.5), 0.05, 9.0, 1, 1.2, 1.0, 0.0, 0.7, ((1.0, 1.0),), True, sharp=True),
    "impact": Kind("Impact", "a hit or a hard landing, gone in a moment", (6.5, 4.8, 8.5, 2.0), 0.06, 8.0, 0, 0.45, 0.0, 1.0, 0.8, ((1.0, 1.0),),
                   late=(0.017, 0, 0.017, 0), sharp=True),
    "rumble": Kind("Rumble", "the ground shakes under it", (1.8, 0.9, 2.8, 0.5), 0.02, 6.0, 1, 1.5, 0.15, 0.3, 0.65, up=0.12, late=(0.017, 0, 0.034, 0)),
    "shock": Kind("Shock", "electrocuted or stunned", (7.0, 4.8, 10.0, 3.5), 0.05, 12.0, 1, 0.8, 0.0, 0.15, 0.55, ((0.72, 0.4), (1.05, 0.3), (1.31, 0.3))),
    "drift": Kind("Drift", "slow, so a held pose stays alive", (2.0, 1.9, 2.4, 0.7), 0.03, 0.7, 0, 3.0, 0.2, 0.2, 0.5, ((0.5, 1.0),), late=(0.8, 0.7, 0.85, 0.7)),
}
GROUPS = ("head", "torso", "arm", "leg")
CHAIN = (0.5, 0.55, 0.7)          # of an arm's or a leg's turn, for the upper, lower and end part of an R15 limb
SWAY = Vector((0.92, 0.2, 0.33))  # what the whole body turns about together: mostly forward and back
# Measured on Blender's Noise: how often a second (times its Scale) and how far (root mean square, two of them) it goes
OFTEN, FAR = (0.42, 0.51), (0.253, 0.185)
FINEST = 1.3                      # frames: a smaller Scale is faster than the frames can show
WAVE = 4.0                        # frames: nor can they show a shorter wave


# ---------------------------------------------------------------- the entries

def _name(slot):
    return "%s_%d" % (SAVED, slot)


def _read(action, slot):
    try:
        data = json.loads(action.get(_name(slot), "null")) if action is not None else None
    except (TypeError, ValueError):
        data = None
    return data or {"list": [], "made": [], "next": 1}


def _write(action, slot, data):
    if data["list"] or data["made"]:
        action[_name(slot)] = json.dumps(data)
    elif _name(slot) in action:
        del action[_name(slot)]


def _open(obj):
    """(action, slot) the rig plays, or (None, None)"""
    anim = obj.animation_data if obj is not None else None
    if anim is None or anim.action is None or anim.action_slot is None:
        return None, None
    return anim.action, anim.action_slot_handle


def of(obj):
    """The shakes of the animation that is open: [{id, kind, parts, start, end, fade_in, fade_out, strength, speed, on}]"""
    action, slot = _open(obj)
    return _read(action, slot)["list"] if action is not None and _name(slot) in action else []


def of_action(action, slot):
    """The shakes that show in an animation, open or not."""
    return [shake for shake in _read(action, slot)["list"] if shake["on"]]


def put(obj, kind, parts, start, end=None):
    """A new shake. -> its id"""
    curves.ensure_action(obj)
    action, slot = _open(obj)
    data = _read(action, slot)
    preset = KINDS[kind]
    length = max(2, round(preset.seconds * curves.scene_fps())) if end is None else max(1, end - start)
    shake = {"id": data["next"], "kind": kind, "parts": list(parts), "start": start, "end": start + length,
             "fade_in": round(length * preset.rise), "fade_out": round(length * preset.fall), "strength": 1.0, "speed": 1.0, "on": True}
    data["list"].append(shake)
    data["next"] += 1
    _write(action, slot, data)
    follow(obj)
    return shake["id"]


def change(obj, number, **what):
    """Set some of a shake's entries. Another kind keeps its frames and gets its own fades; other frames stretch the fades."""
    action, slot = _open(obj)
    data = _read(action, slot)
    shake = next((shake for shake in data["list"] if shake["id"] == number), None)
    if shake is None:
        return
    before = shake["end"] - shake["start"]
    shake.update(what)
    shake["end"] = max(shake["end"], shake["start"] + 1)
    length = shake["end"] - shake["start"]
    if "kind" in what:
        shake["fade_in"], shake["fade_out"] = (round(length * share) for share in (KINDS[shake["kind"]].rise, KINDS[shake["kind"]].fall))
    elif length != before:
        shake["fade_in"], shake["fade_out"] = (round(shake[fade] * length / before) for fade in ("fade_in", "fade_out"))
    shake["fade_in"] = max(0, min(shake["fade_in"], length))
    shake["fade_out"] = max(0, min(shake["fade_out"], length if "fade_out" in what else length - shake["fade_in"]))
    shake["fade_in"] = min(shake["fade_in"], length - shake["fade_out"])
    _write(action, slot, data)
    follow(obj)


def remove(obj, number=None):
    """Take a shake off (all without a number); the keys it needed go with the last one that used them."""
    action, slot = _open(obj)
    if action is None:
        return
    data = _read(action, slot)
    data["list"] = [shake for shake in data["list"] if number is not None and shake["id"] != number]
    _write(action, slot, data)
    follow(obj)


# ---------------------------------------------------------------- which curves shake, and how

def _kind_of(obj):
    from . import controls
    return controls.kind_of(obj)


def bones_of(obj, part):
    """[(bone, how much of the part's turn it takes)]"""
    from . import controls
    kind = _kind_of(obj)
    if part not in BODY:
        return [(part, 1.0)] if part in obj.pose.bones else []
    if kind == "Custom":
        return []
    if part in ("head", "torso"):
        return [(name, 1.0) for name in JOINTS[kind == "R15"][part] if name in obj.pose.bones]
    names = (controls.R15_LIMBS if kind == "R15" else controls.R6_LIMBS)[tuple(part.split("_"))]
    shares = CHAIN if len(names) == 3 else (1.0,)
    return [(name, share) for name, share in zip(names, shares) if name in obj.pose.bones]


def _follows(pose_bone):
    return any(constraint.type in {'COPY_TRANSFORMS', 'COPY_ROTATION', 'IK', 'DAMPED_TRACK', 'TRACK_TO'} and not constraint.mute
               and constraint.influence > 0.5 for constraint in pose_bone.constraints)


def carriers(obj, part):
    """What to shake for a part: [(control, how much it turns, how far it moves in studs a degree)]. A limb that has both
    kinds of keys shakes in FK and in IK. In IK a leg shakes at the hip (R6) or the knee (R15), and the foot stays put."""
    from . import leg_ik, switching
    found = []
    for name, share in bones_of(obj, part):
        control = switching.fk_name(obj, name)
        if control in obj.pose.bones and not _follows(obj.pose.bones[control]):
            found.append((control, share, 0.0))
    if part in switching.limbs_of(obj):
        keyed = {curves.bone_of(fcurve) for fcurve in curves.fcurves(obj) if len(fcurve.keyframe_points)}
        in_ik = obj.get("rk_ik_" + part, 0.0) > 0.5
        arm = part.endswith("arm")
        control = leg_ik.control_name("IK" if arm else "Hip", part)
        if not arm and control not in obj.pose.bones:
            control = leg_ik.control_name("Pole", part)
        if control in obj.pose.bones and (in_ik or control in keyed):
            found = [each for each in found if not in_ik or each[0] in keyed]   # (nothing to shake in FK, so no key for it)
            found.append((control, 1.0 if arm else 0.0, math.radians(1.0) * (1.0 if arm else 2.0)))
    return found


def cannot(obj, parts):
    """The parts that nothing here can shake (they copy something else)."""
    return [part for part in parts if not carriers(obj, part)]


def _own(modifier):
    return modifier.type in {'NOISE', 'FNGENERATOR'} and modifier.name.startswith(MOD)


def _phase(*what):
    """Where in the noise this curve reads: always the same for it, and another for every other curve."""
    return (zlib.crc32("|".join(map(str, what)).encode()) % 100000) / 100.0 + 0.137


def _ranges(shake, kind):
    """[(how much, its frames and fades)]. Blender's fades are straight, so each is a few on top of each other: together
    they ease in and out, or, for a sharp one, keep the most for near the top."""
    start, end, rise, fall = (float(shake[name]) for name in ("start", "end", "fade_in", "fade_out"))

    def faded(first, rising, last, falling):   # (the end first: Blender keeps them in order)
        return {"frame_end": end - round(last), "frame_start": start + round(first), "blend_in": float(round(rising)), "blend_out": float(round(falling))}
    whole = faded(0, rise, 0, fall)
    if max(rise, fall) < 4:
        return [(1.0, whole)]
    if not kind.sharp:
        return [(0.5, whole), (0.5, faded(rise * 0.25, rise * 0.5, fall * 0.25, fall * 0.5))]
    top = faded(rise * 0.55, rise * 0.45, fall * 0.55, fall * 0.45)
    if kind.end:   # it can be seen from the start
        return [(0.15, faded(0, min(rise, 6), 0, fall)), (0.3, whole), (0.55, top)]
    return [(0.45, whole), (0.55, top)]


def _jolts(shake, often, late=0):
    """[(how high, its frames and fades)] for what the ground throws: up fast, down slower, on the floor in between, and no
    two alike. They stay the same as long as the shake does."""
    luck, step = random.Random(shake["id"]), curves.scene_fps() / often
    found, at = [], shake["start"] + step * 0.3
    while at < shake["end"] - 2:
        up, down = max(1, round(step * 0.25)), max(1, round(step * 0.45))
        first, last = round(at + late), min(round(at + late) + up + down, shake["end"])
        middle = first + up
        near = min(1.0, (middle - shake["start"]) / max(1, shake["fade_in"]), (shake["end"] - middle) / max(1, shake["fade_out"]))
        if last - first >= 2 and near > 0:
            found.append((near * luck.choice((0.45, 0.6, 0.75, 1.0)), {"frame_end": float(last), "frame_start": float(first), "blend_in": float(min(up, last - first - 1)),
                                                                       "blend_out": float(last - first - min(up, last - first - 1))}))
        at += step * luck.uniform(0.75, 1.3)
    return found


def _pose_at(obj, pose_bone, path, count, frame):
    """What the bone's turn is on a frame, without shakes"""
    values, bag, full = list(getattr(pose_bone, path)), curves.channelbag(obj), pose_bone.path_from_id(path)
    for index in range(count):
        fcurve = bag.fcurves.find(full, index=index) if bag is not None else None
        if fcurve is not None and len(fcurve.keyframe_points):
            values[index] = plain(fcurve, frame)
    return values


def _turned(pose_bone, path, values, about):
    """What each channel changes by for a turn of one radian about this axis (as the bone lies at rest)."""
    if path == "rotation_quaternion":
        return [0.5 * value for value in Quaternion((0.0, *about)) @ Quaternion(values)]
    turn = Euler(values, pose_bone.rotation_mode)
    after = (Quaternion(about, 1e-3) @ turn.to_quaternion()).to_euler(pose_bone.rotation_mode, turn)
    return [(new - old) / 1e-3 for new, old in zip(after, turn)]


def _loose_legs(obj, parts):
    """The controls of the FK legs that don't go along with the body"""
    if obj.get("rk_unparent", 0.0) < 0.5:
        return []
    return [name for part in parts if part.endswith("_leg") and obj.get("rk_ik_" + part, 0.0) < 0.5 for name, *_ in carriers(obj, part)[:1]]


def _wanted(obj, shakes):
    """{(path, index): [what each modifier is set to]} for these shakes"""
    from . import controls, switching
    wanted, stud, fps = {}, controls.stud(obj), curves.scene_fps()
    for shake in shakes:
        kind = KINDS[shake["kind"]]
        often, strength = kind.often * shake["speed"], shake["strength"]
        scale = max(FINEST, OFTEN[kind.depth] * fps / often)
        far = 1.0 / FAR[kind.depth] / 2.2   # 2.2: the furthest it goes is about that many times its middle
        shared, alone = kind.together, 1 - kind.together
        ranges = _ranges(shake, kind)
        shown = shake["end"] if kind.end else shake["start"] if not shake["fade_in"] else (shake["start"] + shake["end"]) / 2

        def add(full, index, part_of, settings):
            own = wanted.setdefault((full, index), [])
            for much, frames in part_of:
                each = {name: value * much if name in {"strength", "amplitude", "value_offset"} else value for name, value in settings.items()}
                own.append({"name": "%s%d %d" % (MOD, shake["id"], len(own)), **each, **frames, "mute": not shake["on"]})

        def noise(full, index, much):
            for sign, blend in (("+", 'ADD'), ("-", 'SUBTRACT')):
                add(full, index, ranges, {"type": 'NOISE', "blend_type": blend, "scale": scale, "strength": much * far, "depth": kind.depth,
                                          "phase": _phase(shake["id"], full, index, sign), "offset": float(shake["start"])})

        def wave(full, index, much, fast, top):
            """At its top on that frame"""
            step = 2 * math.pi * min(often * fast / fps, 1 / WAVE)
            add(full, index, ranges, {"type": 'FNGENERATOR', "function_type": 'SIN', "use_additive": True, "amplitude": much, "value_offset": 0.0,
                                      "phase_multiplier": step, "phase_offset": (math.pi / 2 - step * top) % (2 * math.pi)})

        def jolts(full, index, much, late=0.0):
            add(full, index, _jolts(shake, often, late), {"type": 'FNGENERATOR', "function_type": 'SIN', "use_additive": True, "amplitude": 0.0,
                                                          "value_offset": much, "phase_multiplier": 1.0, "phase_offset": 0.0})

        def together(full, index, much, late):
            """The move that is the same all through the body"""
            if abs(much) < 1e-6:
                return
            if kind.up:   # what the ground throws throws the head and the arms too, a moment later
                jolts(full, index, much, late)
                return
            for fast, share in kind.beats:
                wave(full, index, much * share, fast, shake["end"] if kind.end else shake["start"] + late)

        def lying(pose_bone, way):
            """A direction in the world, as this bone lies at rest"""
            return (obj.matrix_world.to_quaternion() @ pose_bone.bone.matrix_local.to_quaternion()).inverted() @ way

        shaken = set()
        for part in shake["parts"]:
            group = GROUPS.index(part if part in GROUPS else "leg" if part.endswith("_leg") and part in BODY else "arm")
            degrees, late = kind.turn[group] * strength, kind.late[group] * fps / shake["speed"]
            for name, turn, move in carriers(obj, part):
                if name in shaken:   # picked twice: as a limb and as a bone
                    continue
                shaken.add(name)
                pose_bone = obj.pose.bones[name]
                if turn and pose_bone.rotation_mode != 'AXIS_ANGLE':
                    path, count, half = ("rotation_quaternion", 4, 0.5) if pose_bone.rotation_mode == 'QUATERNION' else ("rotation_euler", 3, 1.0)
                    full, much = pose_bone.path_from_id(path), math.radians(degrees * turn)
                    values = _pose_at(obj, pose_bone, path, count, shown)
                    size = Quaternion(values).magnitude if count == 4 else 1.0
                    along = _turned(pose_bone, path, values, lying(pose_bone, SWAY.normalized()))
                    for index in range(count):
                        noise(full, index, much * half * size * alone)
                        together(full, index, much * along[index] * shared, late)
                reach = (kind.studs * strength if part == "torso" else move * degrees) * stud
                if reach:
                    full = pose_bone.path_from_id("location")
                    way = lying(pose_bone, Vector((0, 0.45, 0.9) if group == 2 else (0, 1, 0)))
                    for index in range(3):
                        noise(full, index, reach * alone)
                        together(full, index, reach * way[index] * shared, late)
        if kind.up and "torso" in shake["parts"]:   # from the ground: the whole body goes up, never into the floor
            body = switching.fk_name(obj, "LowerTorso" if "LowerTorso" in obj.pose.bones else "Torso")
            for name in ([body] if body in obj.pose.bones else []) + _loose_legs(obj, shake["parts"]):
                pose_bone = obj.pose.bones[name]
                full, way = pose_bone.path_from_id("location"), lying(pose_bone, Vector((0, 0, 1)))
                for index in range(3):
                    much = kind.up * strength * stud * way[index]
                    if abs(much) > 1e-4 * stud:
                        jolts(full, index, much)
    return wanted


def _same(modifier, settings):
    return modifier.type == settings["type"] and all(getattr(modifier, name) == value if isinstance(value, (str, bool, int)) else abs(getattr(modifier, name) - value) < 1e-4 * max(1.0, abs(value))
               for name, value in settings.items())


def follow(obj):
    """Make the curves of the animation that is open shake as its entries say, and no more than that."""
    action, slot = _open(obj)
    if action is None or _name(slot) not in action and not any(_own(modifier) for fcurve in curves.fcurves(obj) for modifier in fcurve.modifiers):
        return
    data = _read(action, slot)
    wanted, made = _wanted(obj, data["list"]), {tuple(each[:2]): each[2] for each in data["made"]}
    bag = curves.channelbag(obj, create=True)
    span = curves.key_range(curves.bone_fcurves(obj))
    for fcurve in list(bag.fcurves):
        at = (fcurve.data_path, fcurve.array_index)
        settings = wanted.get(at, ())
        have = [modifier for modifier in fcurve.modifiers if _own(modifier)]
        if len(have) != len(settings) or not all(_same(*pair) for pair in zip(have, settings)):
            for modifier in have:
                fcurve.modifiers.remove(modifier)
            for each in settings:
                _add(fcurve, each)
        if not settings and at in made:
            _take_back(obj, bag, fcurve, made.pop(at))
    for (path, index), settings in wanted.items():
        fcurve = bag.fcurves.find(path, index=index)
        if fcurve is not None and len(fcurve.keyframe_points):
            continue
        value = obj.path_resolve(path)[index]
        fcurve = curves.ensure_fcurve(obj, path, index)
        if fcurve.group is None:
            fcurve.group = bag.groups.get(curves.bone_of(fcurve)) or bag.groups.new(curves.bone_of(fcurve))
        fcurve.keyframe_points.insert(span[0] if span else bpy.context.scene.frame_start, value, options={'FAST'})
        fcurve.update()
        made[path, index] = value
        for each in settings if not any(_own(modifier) for modifier in fcurve.modifiers) else ():
            _add(fcurve, each)
    data["made"] = [[*at, value] for at, value in made.items() if at in wanted]
    _write(action, slot, data)
    obj.update_tag()


def _take_back(obj, bag, fcurve, value):
    """The curve that was only there to shake, unless its key has become the user's; the part goes back to where it was."""
    if len(fcurve.keyframe_points) == 1 and abs(fcurve.keyframe_points[0].co.y - value) < 1e-5:
        path, index = fcurve.data_path, fcurve.array_index
        bag.fcurves.remove(fcurve)
        try:
            obj.path_resolve(path)[index] = value
        except ValueError:   # a bone that is gone
            pass


def _add(fcurve, settings):
    modifier = fcurve.modifiers.new(settings["type"])
    modifier.use_restricted_range = True
    for name, value in settings.items():
        if name != "type":
            setattr(modifier, name, value)
    modifier.show_expanded = False


# ---------------------------------------------------------------- held still

_held = set()   # the rigs whose shakes are held right now


def _actions(obj):
    """Every action with shakes that is this rig's: the open one, and those no other rig has open."""
    mine = obj.animation_data.action if obj.animation_data is not None else None
    others = None
    for action in bpy.data.actions:
        if action.library is None and any(name.startswith(SAVED) for name in action.keys()):
            if others is None:
                others = {other.animation_data.action for other in bpy.data.objects if other != obj and other.animation_data is not None}
            if action == mine or action not in others:
                yield action


def _mute(obj, on):
    for action in _actions(obj):
        off = {"%s%d" % (MOD, shake["id"]) for name in action.keys() if name.startswith(SAVED)
               for shake in json.loads(action[name])["list"] if not shake["on"]}
        for fcurve in curves.action_fcurves(action):
            for modifier in fcurve.modifiers:
                if _own(modifier):
                    modifier.mute = on or modifier.name.rpartition(" ")[0] in off


def _now(obj):
    """What the curves that shake give on this frame"""
    frame = bpy.context.scene.frame_current_final
    return {(fcurve.data_path, fcurve.array_index): fcurve.evaluate(frame) for fcurve in curves.fcurves(obj)
            if not fcurve.mute and any(_own(modifier) for modifier in fcurve.modifiers)}


def _shift(obj, before, after):
    """The pose as it stands, by what the shakes add to it now: one that isn't keyed yet stays what it was."""
    for (path, index), value in after.items():
        try:
            channel = obj.path_resolve(path)
            channel[index] = channel[index] + value - before[path, index] if (path, index) in before else value
        except (ValueError, IndexError):
            pass


@contextlib.contextmanager
def still(obj):
    """The rig without its shakes, for whatever reads its motion or its pose to write keys. They come back afterwards, on
    whatever moves the parts by then."""
    if obj is None or obj.name in _held or not any(True for _ in _actions(obj)):
        yield
        return
    name, before = obj.name, _now(obj)
    _held.add(name)
    try:
        _mute(obj, True)
        _shift(obj, before, _now(obj))
        action, slot = _open(obj)
        bag = curves.channelbag(obj)
        for path, index, value in _read(action, slot)["made"] if bag is not None else ():   # nobody has to work on those
            fcurve = bag.fcurves.find(path, index=index)
            if fcurve is not None:
                _take_back(obj, bag, fcurve, value)
        yield
    finally:
        _held.discard(name)
        if bpy.data.objects.get(name) == obj:
            before = _now(obj)
            _mute(obj, False)
            follow(obj)
            _shift(obj, before, _now(obj))


def quiet(work):
    """@quiet: a function whose first argument is the rig, done with its shakes held still."""
    @functools.wraps(work)
    def run(obj, *args, **kwargs):
        with still(obj):
            return work(obj, *args, **kwargs)
    return run


def quiet_press(execute):
    """@quiet_press: the same for an operator's execute; it works on the rig that is active."""
    @functools.wraps(execute)
    def run(self, context):
        from .controls import rig_of
        with still(rig_of(context)):
            return execute(self, context)
    return run


# ---------------------------------------------------------------- along with the keys

def move_frames(action, moved):
    """The keys of this action went from frame to moved(frame): its shakes go along."""
    for name in [name for name in action.keys() if name.startswith(SAVED)]:
        data = json.loads(action[name])
        for shake in data["list"]:
            before = shake["end"] - shake["start"]
            start, end = round(moved(shake["start"])), round(moved(shake["end"]))
            shake["start"], shake["end"] = start, max(end, start + 1)
            for fade in ("fade_in", "fade_out"):
                shake[fade] = round(shake[fade] * (shake["end"] - start) / before)
        action[name] = json.dumps(data)


def turn_round(obj, first_frame, last_frame):
    """These frames play backwards now: so do the shakes that are all in there."""
    action, slot = _open(obj)
    data = _read(action, slot)
    for shake in data["list"]:
        if first_frame <= shake["start"] and shake["end"] <= last_frame:
            shake["start"], shake["end"] = first_frame + last_frame - shake["end"], first_frame + last_frame - shake["start"]
            shake["fade_in"], shake["fade_out"] = shake["fade_out"], shake["fade_in"]
    _write(action, slot, data)


def follow_all():
    """After something changed in every animation at once: each rig's, with the action it has open and the others in turn."""
    for obj in [obj for obj in bpy.data.objects if obj.type == 'ARMATURE' and obj.animation_data is not None and obj.animation_data.action is not None]:
        for action in list(_actions(obj)):
            with _opened(obj, action):
                follow(obj)


@contextlib.contextmanager
def _opened(obj, action):
    anim = obj.animation_data
    mine, slot = anim.action, anim.action_slot_handle
    if action == mine:
        yield
        return
    names = [int(name.rpartition("_")[2]) for name in action.keys() if name.startswith(SAVED)]
    try:
        anim.action = action
        anim.action_slot_handle = names[0]
        yield
    finally:
        anim.action = mine
        anim.action_slot_handle = slot


def mirror(obj):
    """The clip was flipped: what shook on the left shakes on the right."""
    from . import posing
    action, slot = _open(obj)
    data = _read(action, slot)
    for shake in data["list"]:
        shake["parts"] = [{"L": "R", "R": "L"}[part[0]] + part[1:] if part in BODY and part[1] == "_" else
                          part if part in BODY else posing.partner(obj, part) for part in shake["parts"]]
    _write(action, slot, data)


def carried(obj, first_frame, names=None):
    """The shakes as a clip keeps them, from its first frame. names: only those of these bones or controls"""
    found = []
    for shake in of(obj):
        parts = [part for part in shake["parts"] if not names or any(name in names for name, *_ in (*bones_of(obj, part), *carriers(obj, part)))]
        if parts and shake["on"]:
            found.append({**shake, "parts": parts, "start": shake["start"] - first_frame, "end": shake["end"] - first_frame})
    return found


def bring(obj, shakes, frame=0, time_scale=1.0, wanted=None):
    """A clip's shakes, onto the parts this rig has too. wanted: only on these bones or controls"""
    for shake in shakes:
        parts = [part for part in shake["parts"] if carriers(obj, part) and (not wanted or any(name in wanted for name, *_ in carriers(obj, part)))]
        if not parts or shake["kind"] not in KINDS:
            continue
        number = put(obj, shake["kind"], parts, round(frame + shake["start"] * time_scale), round(frame + shake["end"] * time_scale))
        change(obj, number, fade_in=round(shake["fade_in"] * time_scale), strength=shake["strength"], speed=shake["speed"])
        change(obj, number, fade_out=round(shake["fade_out"] * time_scale))


def plain(fcurve, frame):
    """What the curve gives on a frame without its shakes."""
    shaking = [modifier for modifier in fcurve.modifiers if _own(modifier) and not modifier.mute]
    for modifier in shaking:
        modifier.mute = True
    value = fcurve.evaluate(frame)
    for modifier in shaking:
        modifier.mute = False
    return value


_LOOKS = {'NOISE': ("strength", "scale", "phase"), 'FNGENERATOR': ("amplitude", "phase_multiplier", "phase_offset", "value_offset")}


def mark(fcurve):
    """What a picture of the motion has to look at to know that a curve's modifiers changed."""
    return tuple((modifier.type, modifier.mute, *(round(getattr(modifier, name), 5) for name in (
        *_LOOKS[modifier.type], "frame_start", "frame_end", "blend_in", "blend_out"))) if modifier.type in _LOOKS else (modifier.type, modifier.mute)
        for modifier in fcurve.modifiers)


def grow(fcurve, factor):
    """The curve's values were all made this many times as big: what shakes it goes along."""
    for modifier in fcurve.modifiers:
        if modifier.type == 'NOISE' and modifier.blend_type in {'ADD', 'SUBTRACT'}:
            modifier.strength *= factor
        elif _own(modifier):
            modifier.amplitude *= factor
            modifier.value_offset *= factor
