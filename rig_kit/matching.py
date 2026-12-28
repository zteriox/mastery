# SPDX-License-Identifier: GPL-3.0-or-later
"""A saved clip on a rig whose bones have other names, or that is built otherwise: custom characters,
creatures, R6 to R15 and back.

Which bone plays which is guessed from the names, then from where the bones are; what the user changes is kept on the
rig ("rk_match"). The motion goes over as turns of the body: a bone turns as far from its rest as the clip's did, in the
same direction in the room. Arms and legs point where the clip's point, so a rig that rests with its arms out plays an
R6 walk with them down. Distances are scaled to the rig's size.
"""
import json
import math
import os
import re

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import curves, switching
from .controls import CTRL, HAND, rig_of
from .rig_names import bone_of_ring

KEPT = "rk_match"
OTHER_WAY = math.radians(30)   # how far a bone of the same name points elsewhere to be one built otherwise
LOOSE_TURN, LOOSE_MOVE = 0.002, 0.002   # quaternion units; parts of the rig's size
UPPER, LOWER = ("upperarm", "upperleg"), ("lowerarm", "lowerleg")
DOWN = Vector((0, 0, -1))

# what a bone is, by the first of these its name has in it
WORDS = (("", r"twist|roll|pole|target|socket|attach|weapon|grip|thumb|index|middle|ring|pinky|finger|toe|^ik|ik$|^end|end$|eye|jaw|hair|ear(?!m)"),
         ("lowerarm", r"forearm|lowerarm|elbow|armlower"), ("upperarm", r"upperarm|uparm|bicep|armupper"),
         ("shoulder", r"shoulder|clavicle|collar|scapula"), ("hand", r"hand|wrist|palm"),
         ("upperleg", r"thigh|upleg|upperleg|legupper|femur"), ("lowerleg", r"calf|shin|lowerleg|lowleg|leglower|knee|tibia"),
         ("foot", r"foot|ankle|paw|hoof"), ("head", r"^head|head$|skull"), ("neck", r"neck"), ("root", r"^(humanoid)?root$|rootpart|^master$"),
         ("chest", r"uppertorso|upperbody|chest|ribcage"), ("hips", r"lowertorso|lowerbody|^hips?|hips?$|pelvis"),
         ("torso", r"spine|torso|^body$|abdomen|waist"), ("arm", r"arm"), ("leg", r"leg"), ("upper", r"^upper$"), ("lower", r"^lower$"))
FRONT = {"upper": "upperarm", "lower": "lowerarm", "leg": "arm", "upperleg": "upperarm", "lowerleg": "lowerarm", "foot": "hand"}
BACK = {"upper": "upperleg", "lower": "lowerleg", "arm": "leg", "upperarm": "upperleg", "lowerarm": "lowerleg", "hand": "foot"}
CORNERS = {"fl": ("L", FRONT), "fr": ("R", FRONT), "bl": ("L", BACK), "br": ("R", BACK), "rl": ("L", BACK), "rr": ("R", BACK),
           "hl": ("L", BACK), "hr": ("R", BACK)}
NOISE = {"bip", "def", "org", "jnt", "joint", "bone", "b", "cc", "base", "bind", "sk", "part"}


# ---------------------------------------------------------------- a rig at rest

def _upright(obj):
    """The turn that stands an armature up: one from an .fbx often lies on its back inside a turned object."""
    up = obj.matrix_world.to_quaternion().inverted() @ Vector((0, 0, 1))
    axis = max(range(3), key=lambda i: abs(up[i]))
    straight = Vector([math.copysign(1.0, up[i]) if i == axis else 0.0 for i in range(3)])
    return straight.rotation_difference(Vector((0, 0, 1))).to_matrix().to_4x4()


def _known(name, bones):
    return bone_of_ring(name, bones) or name


def rest_of(obj, names, free=False):
    """What a clip keeps of the rig it came from: {bone: [the bone it hangs on, its matrix at rest]}, for these bones
    (rings go by their bone's name) and the ones above them."""
    bones, turn, rest = obj.data.bones, _upright(obj), {}
    todo = [name for name in names if name in bones and not bones[name].get(HAND)]   # (fingers only go by name)
    while todo:
        ring = todo.pop()
        name = _known(ring, bones)
        if name in rest:
            continue
        above = bones[ring].parent
        if above is None and ring != name and not free:   # (a leg's ring follows the torso through a constraint)
            above = bones[name].parent
        rest[name] = [_known(above.name, bones) if above is not None else "",
                      [round(number, 6) for row in turn @ bones[ring].matrix_local for number in row]]
        if above is not None:
            todo.append(above.name)
    return rest


_plain = {}


def rest_in(data):
    """The clip's rig at rest. One saved before clips kept it: R6 or R15, or None."""
    if data.get("rest"):
        return data["rest"]
    if not _plain:
        with open(os.path.join(os.path.dirname(__file__), "rigs", "rest.json"), encoding="utf-8") as file:
            _plain.update(json.load(file))
    names = {bone for bone in _clip_bones(data)}
    for rest in _plain.values():
        if names and all(_known(name, rest) in rest or name.startswith(CTRL) for name in names) and any(_known(name, rest) in rest for name in names):
            return rest
    return None


class _Rig:
    """Bones at rest, upright: parent, matrix, and what each one is."""
    def __init__(self, parents, rests, usable=None):
        self.parent, self.rest = parents, rests
        self.order = sorted(parents, key=lambda name: (self.depth(name), name))
        self.usable = [name for name in self.order if usable is None or name in usable]
        heights = [rests[name].translation.z for name in self.usable] or [0.0]
        self.low, self.tall = min(heights), max(max(heights) - min(heights), 1e-6)
        self.role = _roles(self)

    def depth(self, name):
        count = 0
        while self.parent.get(name):
            name, count = self.parent[name], count + 1
        return count

    def head(self, name):
        return self.rest[name].translation

    def under(self, name):
        found = [name]
        for other in self.order:
            if self.parent[other] in found:
                found.append(other)
        return found[1:]


def _of_clip(rest):
    return _Rig({name: parent for name, (parent, _) in rest.items()},
                {name: Matrix([matrix[i:i + 4] for i in (0, 4, 8, 12)]) for name, (_, matrix) in rest.items()})


def _of_rig(obj):
    bones, turn = obj.data.bones, _upright(obj)
    mine = [bone for bone in bones if not bone.name.startswith((CTRL, "MCH-")) and not bone.get("rigkit_control")]
    names = {bone.name for bone in mine}

    def above(bone):
        while bone.parent is not None and bone.parent.name not in names:
            bone = bone.parent
        return bone.parent.name if bone.parent is not None else ""
    ringed = {_known(bone.name, bones) for bone in bones if bone.name.startswith(CTRL)}
    usable = {name for name in names if name in ringed or not any(
        not constraint.mute and constraint.influence > 0 for constraint in obj.pose.bones[name].constraints)}
    return _Rig({bone.name: above(bone) for bone in mine}, {bone.name: turn @ bone.matrix_local for bone in mine}, usable)


# ---------------------------------------------------------------- what each bone is

def _read(name):
    """-> (kind or None, "L", "R" or "") from a name; "" for a bone that is none of a body's."""
    name = re.sub(r"[.]\d{3}$", "", name.rsplit(":", 1)[-1])
    words = [word.lower() for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", name)]
    side, way, rest = "", None, []
    for word in words:
        if word in ("left", "l"):
            side = "L"
        elif word in ("right", "r"):
            side = "R"
        elif word in CORNERS:
            side, way = CORNERS[word]
        elif word in ("front", "fore"):
            way = FRONT
        elif word in ("hind", "rear", "back"):
            way = BACK
        elif word not in NOISE:
            rest.append(word)
    text = "".join(rest)
    for joined, short in (("left", "L"), ("right", "R")):   # leftarm, armright
        if not side and (text.startswith(joined) or text.endswith(joined)):
            side, text = short, text.replace(joined, "", 1)
    kind = next((kind for kind, pattern in WORDS if text and re.search(pattern, text)), None)
    if way:
        kind = way.get(kind, kind)
    if kind == "hips" and side:
        kind = "upperleg"
    return kind, side


def _roles(rig):
    """{(kind, side): bone}, each kind once: which spine is the chest, and whether a "leg" is a thigh or a shin, show from the rest."""
    found, spines = {}, []
    read = {name: _read(name) for name in rig.usable}
    for name in rig.usable:   # from the top down
        kind, side = read[name]
        if kind == "torso":
            spines.append(name)
        elif kind and (side or kind in ("head", "neck", "root", "chest", "hips")):
            found.setdefault((kind, side), name)
    for side in "LR":
        arm, leg, shoulder = found.pop(("arm", side), None), found.pop(("leg", side), None), found.get(("shoulder", side))
        if arm:
            found.setdefault(("upperarm", side), arm)
        elif shoulder and ("upperarm", side) not in found:
            found["upperarm", side] = found.pop(("shoulder", side))
        if leg:
            found.setdefault(("lowerleg" if ("upperleg", side) in found else "upperleg", side), leg)
        found.pop(("upper", side), None), found.pop(("lower", side), None)
    if spines and ("hips", "") in found:
        found.setdefault(("chest", ""), spines[-1])
    elif spines and ("chest", "") in found or len(spines) > 1:
        found["hips", ""] = spines[0]
        found.setdefault(("chest", ""), spines[-1])
    elif spines:
        found["torso", ""] = spines[0]
    return found


def _shape(rig):
    """The same from the build alone, for bones without names: a limb is a chain that leaves the middle to one side; the
    lowest reaching ones are legs."""
    wide = 0.02 * rig.tall
    middle = {name for name in rig.usable if abs(rig.head(name).x) <= wide}
    found, limbs = {}, {"L": [], "R": []}
    for name in rig.usable:
        if name in middle or rig.parent[name] and rig.parent[name] not in middle:
            continue
        chain, now = [name], name
        while now:
            now = max((other for other in rig.usable if rig.parent[other] == now), key=lambda other: len(rig.under(other)), default=None)
            chain += [now] if now else []
        limbs["L" if rig.head(name).x < 0 else "R"].append(chain)
    for side, chains in limbs.items():
        chains = sorted((chain for chain in chains if len(chain) > 1), key=lambda chain: rig.head(chain[-1]).z)
        if len(chains) < 2 or rig.head(chains[0][-1]).z > rig.low + 0.3 * rig.tall:
            continue
        found.update({(kind, side): name for kind, name in zip(("upperleg", "lowerleg", "foot"), chains[0])})
        arm = max(chains[1:], key=len)
        found.update({(kind, side): name for kind, name in zip(("upperarm", "lowerarm", "hand"), arm[1:] if len(arm) > 3 else arm)})
    hips = rig.parent.get(found.get(("upperleg", "L")))
    if hips:
        found["hips", ""] = hips
        tops = [name for name in middle if not any(other in middle for other in rig.under(name))]
        if tops:
            found["head", ""] = max(tops, key=lambda name: rig.head(name).z)
    return found


def _guess(source, target):
    pairs, taken = {}, set()

    def pair(ours, theirs):
        if ours and theirs and ours not in pairs and theirs not in taken:
            pairs[ours] = theirs
            taken.add(theirs)
    for key, name in source.role.items():
        pair(name, target.role.get(key))
    trunk = [target.role.get((kind, "")) for kind in ("torso", "hips", "chest")]
    for kind in ("torso", "chest", "hips"):
        pair(source.role.get((kind, "")), next((name for name in trunk if name and name not in taken), None)
             if kind == "torso" or trunk[0] else None)
    known = set(source.role.values())
    for name in source.usable:
        if name not in known and name in target.usable:   # a sword, a cape: only under its own name
            pair(name, name)
    shape = _shape(target)
    for key, name in source.role.items():
        other = shape.get(("hips" if key[0] in ("torso", "chest") else key[0], key[1]))
        if other and _read(other)[0] is None:   # (a name that says something else is believed)
            pair(name, other)
    return pairs


# ---------------------------------------------------------------- the pairs of a clip and a rig

def _clip_bones(data):
    found = {}
    for curve in data["curves"]:
        if curve["path"].startswith('pose.bones["'):
            found[curve["path"][len('pose.bones["'):].split('"]', 1)[0]] = 1
    return list(found)


def kept(obj):
    try:
        found = json.loads(obj.get(KEPT, "{}"))
        return found if isinstance(found, dict) else {}
    except (TypeError, ValueError):
        return {}


def pairs_for(obj, data):
    """{the clip's bone: the rig's bone or ""}, or None when the clip can go on by name (or nothing is known of its rig)."""
    from .library import _bone_here
    names, rest = _clip_bones(data), rest_in(data)
    if rest is None or not names:
        return None
    source, target = _of_clip(rest), _of_rig(obj)
    guess, own = _guess(source, target), kept(obj)
    moving = [name for name in source.order if name in {_known(name, rest) for name in names}]
    lacking = [name for name in moving if _bone_here(obj, name) is None]
    if not any(name in guess or name in own for name in lacking) and len(lacking) * 2 <= len(moving):
        return None
    return {name: own[name] if name in own and (own[name] in target.rest or not own[name]) else guess.get(name, "") for name in moving}


_seen = {"key": None, "pairs": None}


def pairs_shown(obj, path):
    """pairs_for, for the dock: worked out again only when the clip, the rig or the choices change."""
    try:
        key = (path, os.path.getmtime(path), obj.name, len(obj.data.bones), obj.get(KEPT, ""))
        if _seen["key"] != key:
            with open(path, encoding="utf-8") as file:
                pairs = pairs_for(obj, json.load(file))
            _seen.update(key=key, pairs=pairs)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    return _seen["pairs"]


# ---------------------------------------------------------------- the motion

def _limb_way(rig, name, pairs_side):
    """Which way an arm, leg, forearm or shin points at rest."""
    kind, side = next(((kind, side) for (kind, side), bone in rig.role.items() if bone == name), ("", ""))
    if not kind:
        kind, side = pairs_side
    tips = [rig.role.get((tip, side)) for tip in (("hand", "lowerarm") if kind.endswith("arm") else ("foot", "lowerleg"))]
    under = rig.under(name)
    tip = next((bone for bone in tips if bone and bone != name and bone in under), None)
    if tip is None and under:
        tip = max(under, key=lambda bone: (rig.head(bone) - rig.head(name)).length)
    if tip is not None:
        way, slack = rig.head(tip) - rig.head(name), 25.0   # an R15 arm's joints lie 18 degrees off its parts
    else:
        way, slack = rig.rest[name].to_quaternion() @ Vector((0, 1, 0)), 50.0   # one part: its joint may sit on a corner
        if way.angle(-DOWN) < math.radians(slack):   # a straight R6 bone stands on its joint and points up: the limb hangs from it
            return DOWN.copy()
    if way.length < 1e-6:
        return DOWN.copy()
    return DOWN.copy() if way.angle(DOWN) < math.radians(slack) else way.normalized()


def _facing(source, target, pairs):
    """The turn, in quarters, between the way the two rigs look: from where their left and right are."""
    across = [Vector((0, 0)), Vector((0, 0))]
    for (kind, side), name in source.role.items():
        if side and pairs.get(name):
            sign = 1 if side == "R" else -1
            across[0] += sign * source.head(name).xy / source.tall
            across[1] += sign * target.head(pairs[name]).xy / target.tall
    if min(way.length for way in across) < 0.05:
        return Quaternion()
    turn = math.atan2(across[1].y, across[1].x) - math.atan2(across[0].y, across[0].x)
    return Quaternion((0, 0, 1), round(turn / (math.pi / 2)) * math.pi / 2)


def _size(rig, names):
    middle = sum((rig.head(name) for name in names), Vector()) / len(names)
    return math.sqrt(sum((rig.head(name) - middle).length_squared for name in names) / len(names))


def _swing(was, now):
    """The shortest turn between two directions."""
    if was.dot(now) < -0.9999:
        return Quaternion((0, 1, 0), math.pi)
    return was.rotation_difference(now)


def _faces(source, target):
    """How far the second rig is turned round from the first, when their bones go by the same names."""
    shared = [name for name in source.order if name in target.rest]
    middles = [sum((rig.head(name) for name in shared), Vector()) / len(shared) for rig in (source, target)]
    across = [[(rig.head(name) - middle).xy / rig.tall for name in shared] for rig, middle in zip((source, target), middles)]
    along, aside = sum(a.dot(b) for a, b in zip(*across)), sum(a.cross(b) for a, b in zip(*across))
    if math.hypot(along, aside) < 1e-3:   # all above each other, as a torso and a head: by the torso's own axes
        body = next((name for name in shared if source.role.get(name, ("",))[0] in ("torso", "hips", "chest")), None)
        if body is None:
            return Quaternion()
        turn = target.rest[body].to_3x3() @ source.rest[body].to_3x3().inverted()
        along, aside = turn[0][0] + turn[1][1], turn[1][0] - turn[0][1]
    return Quaternion((0, 0, 1), math.atan2(aside, along))


def _by_axes(obj, data):
    """The clip for a rig with the same bones, where some of them point another way: an R6 rig Mastery built before 0.23.5
    has slanted ones, a newer one and zter's own have straight ones. Position and rotation keys are turned to the bone's own
    axes, which keeps every key and what is between them. The clip itself when there is nothing to turn."""
    from .library import _bone_here, fill, stored
    rest = rest_in(data)
    if rest is None:
        return data
    source, up = _of_clip(rest), _upright(obj)
    here = {name: _bone_here(obj, name) for name in source.order}
    target = _Rig({name: "" for name in source.order if here[name]},
                  {name: up @ obj.data.bones[here[name]].matrix_local for name in source.order if here[name]})
    if not target.order:
        return data
    facing, turns = _faces(source, target), {}
    for name in target.order:
        turn = (facing @ source.rest[name].to_quaternion()).inverted() @ target.rest[name].to_quaternion()
        if turn.rotation_difference(Quaternion()).angle > OTHER_WAY:
            turns[name] = turn.normalized()
    if not turns:
        return data
    out, channels = [], {}
    for curve in data["curves"]:
        path = curve["path"]
        name = _known(path[len('pose.bones["'):].split('"]', 1)[0], rest) if path.startswith('pose.bones["') else ""
        channel = path.rsplit(".", 1)[-1]
        if name in turns and (channel == "location" or channel.startswith("rotation")):
            channels.setdefault((name, path), {})[curve["index"]] = curve
        else:
            out.append(curve)
    action = bpy.data.actions.new("Mastery matching")
    try:
        bag = curves.anim_utils.action_ensure_channelbag_for_slot(action, action.slots.new(id_type='OBJECT', name="clip"))
        for (name, path), mine in channels.items():
            channel, turn = path.rsplit(".", 1)[-1], turns[name]
            still = {"location": (0.0,) * 3, "rotation_quaternion": (1.0, 0.0, 0.0, 0.0)}.get(channel)

            def turned(values):
                if channel == "location":
                    return tuple(turn.inverted() @ Vector(values))
                return tuple(turn.inverted() @ Quaternion(values) @ turn)
            shapes = {tuple((key[0], key[2], round(key[3], 2), round(key[5], 2), key[9]) for key in curve["keys"]) for curve in mine.values()}
            first = next(iter(mine.values()))
            if still is not None and len(shapes) == 1:   # keyed together, as keys mostly are: they turn as they are
                keys = [[list(key) for key in first["keys"]] for _ in still]
                for number in range(len(first["keys"])):
                    for part in (1, 4, 6):
                        values = turned([mine[index]["keys"][number][part] if index in mine else rest_value for index, rest_value in enumerate(still)])
                        for index, value in enumerate(values):
                            keys[index][number][part] = value
                    for index in range(len(still)):   # (a clamped handle is flat where its own curve turns back)
                        keys[index][number][7:9] = ['ALIGNED' if kind == 'AUTO_CLAMPED' else kind for kind in keys[index][number][7:9]]
                out += [dict(first, index=index, keys=keys[index]) for index in range(len(still))]
                continue
            made = {}
            for index, curve in mine.items():
                made[channel, index] = bag.fcurves.new("in%d" % len(bag.fcurves))
                fill(made[channel, index], curve["keys"], 0.0, 1.0)
            last, columns = max(1, math.ceil(float(data["length"]))), None
            for frame in range(last + 1):
                place, spin = _basis_at(made, data.get("modes", {}).get(name, 'XYZ'), frame)
                values = turned(place) if channel == "location" else turned(spin)
                columns = columns or [[] for _ in values]
                if channel != "location" and frame and sum(column[-1] * value for column, value in zip(columns, values)) < 0:
                    values = [-value for value in values]
                for column, value in zip(columns, values):
                    column.append(value)
            loose = LOOSE_MOVE * source.tall if channel == "location" else LOOSE_TURN
            knots = switching.fit(columns, [loose] * len(columns), sorted({max(0, min(last, round(key[0]))) for curve in mine.values() for key in curve["keys"]}))
            for index, column in enumerate(columns):
                fcurve = bag.fcurves.new("out%d" % len(bag.fcurves))
                switching.write(fcurve, 0, column, knots, loose)
                out.append(dict(first, path=path if channel == "location" else path[:-len(channel)] + "rotation_quaternion", index=index, keys=stored(fcurve, 0.0)))
    finally:
        bpy.data.actions.remove(action)
    return dict(data, curves=out)


def _basis_at(channels, mode, frame):
    location = Vector([channels["location", i].evaluate(frame) if ("location", i) in channels else 0.0 for i in range(3)])
    if any(path == "rotation_quaternion" for path, _ in channels):
        turn = Quaternion([channels["rotation_quaternion", i].evaluate(frame) if ("rotation_quaternion", i) in channels else float(i == 0) for i in range(4)])
        turn = turn.normalized() if turn.magnitude > 1e-6 else Quaternion()
    elif any(path == "rotation_axis_angle" for path, _ in channels):
        angle, *axis = [channels["rotation_axis_angle", i].evaluate(frame) if ("rotation_axis_angle", i) in channels else float(i == 2) for i in range(4)]
        turn = Quaternion(axis, angle) if Vector(axis).length > 1e-6 else Quaternion()
    else:
        turn = Euler([channels["rotation_euler", i].evaluate(frame) if ("rotation_euler", i) in channels else 0.0 for i in range(3)], mode).to_quaternion()
    return location, turn


def fitted(obj, data):
    """The clip as this rig plays it. -> (the clip, the bones of it that play nothing here); unchanged when it fits by name."""
    pairs = pairs_for(obj, data)
    if pairs is None:
        return _by_axes(obj, data), []
    left_out = [name for name, other in pairs.items() if not other]
    pairs = {name: other for name, other in pairs.items() if other}
    if not pairs:
        return dict(data, curves=[]), left_out
    from .library import fill, stored
    rest = rest_in(data)
    source, target = _of_clip(rest), _of_rig(obj)
    comes = {other: name for name, other in pairs.items()}
    action = bpy.data.actions.new("Mastery matching")
    try:
        slot = action.slots.new(id_type='OBJECT', name="clip")
        bag = curves.anim_utils.action_ensure_channelbag_for_slot(action, slot)
        channels, keyed = {}, {}
        for number, curve in enumerate(data["curves"]):
            if not curve["path"].startswith('pose.bones["'):
                continue
            name = _known(curve["path"][len('pose.bones["'):].split('"]', 1)[0], rest)
            fcurve = bag.fcurves.new("in%d" % number)
            fill(fcurve, curve["keys"], 0.0, 1.0)
            channels.setdefault(name, {})[curve["path"].rsplit(".", 1)[-1], curve["index"]] = fcurve
            keyed.setdefault(name, set()).update(max(0, round(key[0])) for key in curve["keys"])
        last = max(1, math.ceil(float(data["length"])))

        facing, scale = _facing(source, target, pairs), 1.0
        if len(pairs) > 1 and _size(source, pairs) > 1e-6:
            scale = _size(target, comes) / _size(source, pairs)
        else:
            scale = target.tall / source.tall
        kinds = {name: key for key, name in source.role.items()}
        straight = {}   # {the rig's bone: how its rest is turned first, so its limb points as the clip's does}
        for other in target.order:
            above = target.parent[other]
            while above and above not in straight:
                above = target.parent[above]
            kind = kinds.get(comes.get(other), ("", ""))
            if kind[0] in UPPER + LOWER:
                way = facing @ _limb_way(source, comes[other], kind)
                straight[other] = _swing(_limb_way(target, other, kind), way)
            elif other in comes:
                straight[other] = straight[above].copy() if above and kind[0] in ("hand", "foot") else Quaternion()
        modes, size = data.get("modes", {}), _size(target, comes) or target.tall
        source_rest = {name: matrix.to_quaternion() for name, matrix in source.rest.items()}
        target_rest = {name: matrix.to_quaternion() for name, matrix in target.rest.items()}
        step = {name: (source.rest[source.parent[name]].inverted() if source.parent[name] else Matrix()) @ source.rest[name] for name in source.order}
        down = {name: (target.rest[target.parent[name]].inverted() if target.parent[name] else Matrix()) @ target.rest[name] for name in target.order}
        tops = {other for other in comes if not any(above in comes for above in _above(target, other))}
        needed = set(comes) | {above for other in comes for above in _above(target, other)}
        columns = {other: [[] for _ in range(7)] for other in comes}
        for frame in range(last + 1):
            pose, moved = {}, {}
            for name in source.order:
                location, turn = _basis_at(channels[name], modes.get(name, 'XYZ'), frame) if name in channels else (Vector(), Quaternion())
                moved[name] = location
                pose[name] = (pose[source.parent[name]] if source.parent[name] else Matrix()) @ step[name] @ Matrix.LocRotScale(location, turn, None)
            here = {}
            for other in target.order:
                if other not in needed:
                    continue
                still = (here[target.parent[other]] if target.parent[other] else Matrix()) @ down[other]
                name = comes.get(other)
                if name is None:
                    here[other] = still
                    continue
                turned = pose[name].to_quaternion() @ source_rest[name].inverted()
                want = facing @ turned @ facing.inverted() @ straight[other] @ target_rest[other]
                turn = still.to_quaternion().inverted() @ want
                if other in tops:
                    shift = facing @ (pose[name].translation - source.head(name)) * scale
                    location = still.inverted() @ (target.head(other) + shift)
                else:
                    location = target_rest[other].inverted() @ (facing @ (source_rest[name] @ moved[name])) * scale
                here[other] = still @ Matrix.LocRotScale(location, turn, None)
                before = [column[-1] for column in columns[other][3:]] if frame else None
                if before and sum(a * b for a, b in zip(turn, before)) < 0:
                    turn.negate()
                for column, value in zip(columns[other], (*location, *turn)):
                    column.append(value)

        out = []
        for other, mine in columns.items():
            bone = obj.data.bones[other]
            parts = []
            if not (bone.use_connect and bone.parent) and any(abs(value) > 1e-4 * size for column in mine[:3] for value in column):
                parts.append(("location", mine[:3], LOOSE_MOVE * size))
            if comes[other] in channels or any(abs(value - rest_value) > 1e-4 for column, rest_value in zip(mine[3:], (1, 0, 0, 0)) for value in column):
                parts.append(("rotation_quaternion", mine[3:], LOOSE_TURN))
            if not parts:
                continue
            tolerances = [loose for _, group, loose in parts for _ in group]
            everything = [column for _, group, _ in parts for column in group]
            if all(max(column) - min(column) < loose * 0.1 for column, loose in zip(everything, tolerances)):
                knots = [0]
            else:   # the clip's own keys, and more only where the way in between would differ
                knots = switching.fit(everything, tolerances, sorted(frame for frame in keyed.get(comes[other], ()) if frame <= last))
            for path, group, loose in parts:
                for index, column in enumerate(group):
                    fcurve = bag.fcurves.new("out%d" % len(out))
                    if knots == [0]:
                        curves.write_keys(fcurve, [0], column[:1])
                    else:
                        switching.write(fcurve, 0, column, knots, loose)
                    out.append({"path": 'pose.bones["%s"].%s' % (other, path), "index": index, "group": other, "keys": stored(fcurve, 0.0)})
        return dict(data, curves=out, legs="torso"), left_out
    finally:
        bpy.data.actions.remove(action)


def _above(rig, name):
    found = []
    while rig.parent.get(name):
        name = rig.parent[name]
        found.append(name)
    return found


# ---------------------------------------------------------------- the dock

_row = {"name": "", "offset": 0}


def _show(obj, name, other):
    def pick():
        _row["name"] = name
        ring = next((bone.name for bone in obj.data.bones if bone.name.startswith(CTRL) and _known(bone.name, obj.data.bones) == other), other)
        if ring in obj.pose.bones and obj.mode == 'POSE':
            for pose_bone in obj.pose.bones:
                pose_bone.select = pose_bone.name == ring
            obj.data.bones.active = obj.data.bones[ring]
    return pick


def _scroll(step):
    _row["offset"] = max(0, _row["offset"] + step)


def build(builder, obj, path):
    """The pairs, under the clips. Nothing when the clip fits the rig as it is."""
    pairs = pairs_shown(obj, path)
    if pairs is None:
        return
    rows = [{"text": name, "note": other or "none", "on": name == _row["name"], "muted": not other, "pick": _show(obj, name, other)}
            for name, other in pairs.items()]
    builder.listing("Bones · %d of %d matched" % (sum(map(bool, pairs.values())), len(pairs)), "match", rows, 230.0, _row["offset"], _scroll)
    builder.block("Change a match", 210.0)
    picked, bone = _row["name"] if _row["name"] in pairs else "", _selected(obj)
    if not picked:
        builder.text("Click a bone in the list.")
    ready = {} if picked else {"disabled": True}
    builder.buttons([("match:use", "Use " + bone if bone else "Select its bone", ("op", "rig_kit.match_bone", {"source": picked, "bone": bone}),
                      ({"style": "primary"} if picked else ready) if bone else {"disabled": True})])
    builder.buttons([("match:none", "Leave out", ("op", "rig_kit.match_bone", {"source": picked, "bone": ""}), ready),
                     ("match:guess", "Guess again", ("op", "rig_kit.match_guess", {}), {} if KEPT in obj else {"disabled": True})], cols=2)


def _selected(obj):
    active = obj.data.bones.active
    return _known(active.name, obj.data.bones) if obj.mode == 'POSE' and active is not None else ""


class RIGKIT_OT_match_bone(bpy.types.Operator):
    """The selected bone plays this one of the clip's. The rig remembers it, for other clips too"""
    bl_idname = "rig_kit.match_bone"
    bl_label = "Match Bone"
    bl_options = {'REGISTER', 'UNDO'}

    source: bpy.props.StringProperty(options={'SKIP_SAVE'})
    bone: bpy.props.StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return rig_of(context) is not None

    def execute(self, context):
        from .library import picked
        obj, clip = rig_of(context), picked()
        pairs = pairs_shown(obj, clip["path"]) if clip is not None else None
        if not pairs or self.source not in pairs or (self.bone and self.bone not in obj.data.bones):
            self.report({'ERROR'}, "Pick a clip and one of its bones first")
            return {'CANCELLED'}
        own = kept(obj)
        for name, other in pairs.items():   # a bone plays one at a time
            if self.bone and other == self.bone:
                own[name] = ""
        own[self.source] = self.bone
        obj[KEPT] = json.dumps(own)
        return {'FINISHED'}


class RIGKIT_OT_match_guess(bpy.types.Operator):
    """Forget the matches you made on this rig and guess them again"""
    bl_idname = "rig_kit.match_guess"
    bl_label = "Guess Bones Again"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and KEPT in obj

    def execute(self, context):
        del rig_of(context)[KEPT]
        return {'FINISHED'}


CLASSES = (RIGKIT_OT_match_bone, RIGKIT_OT_match_guess)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
