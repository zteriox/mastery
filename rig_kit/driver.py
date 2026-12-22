# SPDX-License-Identifier: GPL-3.0-or-later
"""Driver: one yellow handle that moves many pieces the way it is set up (zter, 2026-12-21).

You pick the bones of a tentacle, or a field of blocky parts, and what the handle should do with them. From then on
only the handle gets keys. What it does is a recipe:
  Bend    the pieces bend and curl after the handle, and sway a little by themselves
  Wave    a wave runs along them; the handle makes it bigger and slides it
  Rise    they lift off, one by one, and spread out
  Record  you pose the start and the end, the handle goes between the two

How it works: the handle is a bone in the pieces' own rig, flagged as a Mastery control, so neither Studio nor an
export gets it. Every channel of a piece has a driver that reads the handle's place and the settings, which are custom
properties on the handle bone (so they can have keys too). The expressions are ones Blender works out by itself,
without Python ("simple" ones, under 256 characters): 46 driven bones cost about 0.1 ms a frame.
What a driver was made from is kept on the handle bone as JSON (SPEC): changing which pieces are in it, or their order,
puts them back as they were and makes the drivers again. Loose parts get a rig of their own first, a bone each.
"""
import json
import math
import random

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import controls, curves, dock_icons, hud
from .dock_icons import box, curve

SPEC = "mastery_driver"    # on a handle's pose bone
MARK = "mastery_drivers"   # on a rig that has one, so finding them doesn't go through every bone in the file: {handle: its SPEC}
PIECE = "mastery_piece"    # on a bone a driver moves: its name in the SPEC, to find it by after a rename
YELLOW = ((.95, .75, .15), (1.0, .9, .45), (1.0, 1.0, .8))
LOC, ROT, SCALE = "location", "rotation_quaternion", "scale"

# prop: (label on the card, start value, lowest, highest, what it says)
SETTINGS = {
    'BEND': (("Moving the handle", (("Bend", "Bends", .75, -2, 2, "How far the handle bends them to its side"),
                                    ("Curl", "Curls", .6, 0, 2, "How far the handle curls the tip"),
                                    ("Tip delay", "Tip delay", .45, 0, 1, "How far each piece sways behind the one before it"))),
             ("By itself", (("Wave", "Wave", .25, 0, 2, "How much they sway by themselves"),
                            ("Speed", "Speed", 1.0, 0, 5, "How fast they sway")))),
    'WAVE': (("Moving the handle", (("Size", "Up waves", 1.0, 0, 3, "How big the wave gets as the handle goes up"),
                                    ("Slide", "Side slides", .5, -2, 2, "How far the handle's side slides the wave along"),
                                    ("Tip delay", "Tip delay", .6, 0, 2, "How far each piece is behind the one before it"))),
             ("By itself", (("Wave", "Wave", .25, 0, 2, "The wave that is always there"),
                            ("Speed", "Speed", 1.0, 0, 5, "How fast it runs")))),
    'RISE': (("Moving the handle", (("Height", "Up lifts", .6, 0, 2, "How high they go"),
                                    ("Spread", "Side spreads", .5, -1, 2, "How far the handle's side spreads them"),
                                    ("Spin", "Spin", .4, 0, 1, "How much they turn on the way"))),
             ("Order", (("One by one", "One by one", .35, 0, 1.5, "0: all together. More: one after the other"),
                        ("Float", "Float", .16, 0, 1, "How much they bob while they are up")))),
    'RECORD': (),
}
RECIPES = (('BEND', "Bend"), ('WAVE', "Wave"), ('RISE', "Rise"), ('RECORD', "Record"))
ORDERS = (('MID', "Middle"), ('SIDE', "Side"), ('RANDOM', "Random"))
# how far the handle can go, in its own steps: (side, up)
REACH = {'BEND': ((-2, 2), (-2, 2)), 'WAVE': ((-2, 2), (0, 2)), 'RISE': ((-1, 2), (0, 2)), 'RECORD': ((0, 2), (0, 2))}
PAGES = (('NEW', "New"), ('EDIT', "Edit"), ('RECORD', "Record"))

PICS = {   # tall pictures, 44 x 46
    'BEND': [curve((14, 42), (13, 26), (16, 12), (32, 12)), [(7, 42), (21, 42)], ("circle", 32, 12, 3.2)],
    'WAVE': [curve((6, 23), (12, 6), (17, 6), (22, 23)) + curve((22, 23), (27, 40), (32, 40), (38, 23))[1:]],
    'RISE': [box(5, 31, 15, 41, 1.5), box(17, 19, 27, 29, 1.5), box(29, 7, 39, 17, 1.5)],
    'RECORD': [("circle", 12, 32, 5), ("circle", 32, 14, 5), [(16, 28.5), (28, 17.5)]],
}


# ---------------------------------------------------------------- finding things

def handles(scene):
    """[(rig, handle pose bone)] in the scene."""
    return [(obj, pose_bone) for obj in scene.objects if obj.type == 'ARMATURE' and MARK in obj
            for pose_bone in obj.pose.bones if SPEC in pose_bone]


def spec_of(pose_bone):
    return _renamed(pose_bone.id_data, json.loads(pose_bone[SPEC]))


def _renamed(obj, spec):
    """The spec with the names its pieces have now."""
    if all(name in obj.pose.bones for name in spec["bones"]):
        return spec
    known = set(spec["bones"])
    now = {bone[PIECE]: bone.name for bone in obj.pose.bones if PIECE in bone and bone.name not in known}
    names = {name: now[name] for name in spec["bones"] if name not in obj.pose.bones and name in now}
    spec["bones"] = [names.get(name, name) for name in spec["bones"]]
    for part in ("base", "mode", "start", "end"):
        if spec[part]:
            spec[part] = {names.get(name, name): value for name, value in spec[part].items()}
    return spec


def _kept(obj):
    """{handle: spec} as the rig itself has them: what is left when somebody deletes a handle by hand."""
    return json.loads(obj[MARK]) if isinstance(obj.get(MARK), str) else {}


def _lost(obj):
    """The drivers whose handle was deleted by hand."""
    drivers = obj.animation_data.drivers if obj.animation_data is not None and MARK in obj else ()

    def gone(kind, target):
        if kind == 'TRANSFORMS':
            return bool(target.bone_target) and target.bone_target not in obj.pose.bones
        try:
            obj.path_resolve(target.data_path)   # a setting on the handle
        except ValueError:
            return target.data_path.startswith("pose.bones[")
        return False
    return [fcurve for fcurve in drivers if curves.bone_of(fcurve)
            and any(gone(variable.type, target) for variable in fcurve.driver.variables for target in variable.targets if target.id == obj)]


def _tidy(obj):
    """Pieces whose handle was deleted by hand are let go, as Remove would have done."""
    if obj is None or MARK not in obj:
        return
    names = {curves.bone_of(fcurve) for fcurve in _lost(obj)}
    kept = _kept(obj)
    for handle in [handle for handle in kept if handle not in obj.pose.bones]:
        spec = _renamed(obj, kept.pop(handle))
        spec["bones"] = [name for name in spec["bones"] if name in names]
        if spec["bones"]:
            _free(obj, spec)
            _let_go(obj, spec)
            names -= set(spec["bones"])
    for name in names:   # (made before the rig kept a copy: they stay as they are)
        for channel in (LOC, ROT, SCALE):
            obj.pose.bones[name].driver_remove(channel, -1) if name in obj.pose.bones else None
    obj[MARK] = json.dumps(kept, separators=(",", ":"))


def _let_go(obj, spec):
    for name, mode in spec["mode"].items():
        if name in obj.pose.bones and name in spec["bones"]:
            obj.pose.bones[name].rotation_mode = mode
            obj.pose.bones[name].pop(PIECE, None)


def _keep(obj, handle, spec):
    obj.pose.bones[handle][SPEC] = json.dumps(spec, separators=(",", ":"))
    for name in spec["bones"]:
        if name in obj.pose.bones:
            obj.pose.bones[name][PIECE] = name
    obj[MARK] = json.dumps({**_kept(obj), handle: spec}, separators=(",", ":"))


def change_fps(scene, fps):
    """The scene has another frame rate: what sways by itself keeps its speed."""
    for obj, pose_bone in handles(scene):
        spec, handle = spec_of(pose_bone), pose_bone.name
        spec["fps"] = fps
        _keep(obj, handle, spec)
        if spec["live"] and spec["recipe"] != 'RECORD':
            rebuild(obj, handle)


def current(context):
    """The driver the card edits: the handle that is selected, else the one picked last, else the first. -> (rig, handle)"""
    found = handles(context.scene)
    active = context.active_pose_bone if context.mode == 'POSE' else None
    if active is not None and SPEC in active:
        return next(((obj, bone) for obj, bone in found if obj == active.id_data and bone.name == active.name), None)
    picked = context.window_manager.rigkit_drv_who
    return next(((obj, bone) for obj, bone in found if _key(obj, bone) == picked), found[0] if found else None)


def _key(obj, bone):
    return obj.name + "|" + bone.name


def pieces(context):
    """What is selected to be moved: (rig, bone names, []) or (None, [], parts)."""
    active = context.active_object
    if context.mode == 'POSE' and active is not None and active.type == 'ARMATURE':
        return active, [bone.name for bone in active.pose.bones if bone.select and SPEC not in bone and not bone.hide], []
    if context.mode == 'OBJECT':
        return None, [], [obj for obj in context.selected_objects if obj.type == 'MESH']
    return None, [], []


def _parent_in(obj, name, names):
    """The nearest bone above this one that is in names."""
    parent = obj.data.bones[name].parent
    while parent is not None and parent.name not in names:
        parent = parent.parent
    return parent.name if parent is not None else None


def _chains(obj, names):
    """How many of the bones hang on none of the others."""
    inside = set(names)
    return sum(_parent_in(obj, name, inside) is None for name in names)


def trouble(obj, names, parts, recipe):
    """Why these can't get a driver, or ""."""
    if obj is not None and names:
        if obj.library is not None or obj.data.library is not None or obj.override_library is not None:
            return "This rig is linked from another file."
        inside, paths = set(names), {'pose.bones["%s"].%s' % (bpy.utils.escape_identifier(name), channel)
                                     for name in names for channel in (LOC, ROT, SCALE, "rotation_euler", "rotation_axis_angle")}
        animation = obj.animation_data
        lost = {(driver.data_path, driver.array_index) for driver in _lost(obj)}   # (those go when a new one is made)
        if animation is not None and any(driver.data_path in paths and (driver.data_path, driver.array_index) not in lost
                                         for driver in animation.drivers):
            return "Some of these already have a driver."
        if any(fcurve.data_path in paths for fcurve in curves.fcurves(obj)):
            return "Some of these have keys, and a driver would take over from them. Delete those keys first."
        for name in names:
            if any(held.type in controls.POSING and not held.mute and held.influence > 0 and not held.name.startswith("DP_")
                   for held in obj.pose.bones[name].constraints):
                return "Some of these follow other bones. Select the controls you pose with instead."
        if recipe == 'RISE' and any(obj.data.bones[name].use_connect for name in names if _parent_in(obj, name, inside) is None):
            return "Rise moves pieces away, and some of these are joined to their parent."
    for part in parts:
        if part.library is not None or part.override_library is not None:
            return "%s is linked from another file." % part.name
        if part.parent is not None or part.constraints or any(mod.type == 'ARMATURE' for mod in part.modifiers):
            return "%s already belongs to a rig. Select its bones instead." % part.name
        if part.animation_data is not None and (part.animation_data.action is not None or part.animation_data.drivers):
            return "%s has an animation of its own. Clear it first." % part.name
    return ""


# ---------------------------------------------------------------- what each piece does

def _view_sides(context):
    """The world's right and up as the view shows them, on the world's axes."""
    region = getattr(context, "region_data", None)
    if region is None and context.screen is not None:
        region = next((area.spaces.active.region_3d for area in context.screen.areas if area.type == 'VIEW_3D'), None)
    right = region.view_rotation @ Vector((1, 0, 0)) if region is not None else Vector((1, 0, 0))
    axis = 0 if abs(right.x) >= abs(right.y) else 1
    side = Vector((0, 0, 0))
    side[axis] = 1.0 if right[axis] >= 0 else -1.0
    return side, Vector((0, 0, 1))


def _measure(obj, names):
    """(lowest corner, highest corner) of the pieces in the rig's space, heads and tails."""
    points = [point for name in names for point in (obj.pose.bones[name].head, obj.pose.bones[name].tail)]
    return (Vector([min(point[axis] for point in points) for axis in range(3)]),
            Vector([max(point[axis] for point in points) for axis in range(3)]))


def _basis(pose_bone):
    """Where the pose has this bone, from its rest: (location, rotation, scale)."""
    loc, rot, scale = pose_bone.matrix_basis.decompose()
    return loc, rot, scale


def _quat_plus(base, about, terms):
    """The four channels of base, turned about the vectors `about`: each is a number plus numbers times tan(half the
    angle). Blender makes the rotation whole again (its length back to 1), so this is the turn itself, not nearly."""
    spun = [base @ Quaternion((0.0, *axis)) for axis in about]
    return [_sum(base[channel], [(turn[channel], term) for turn, term in zip(spun, terms)]) for channel in range(4)]


def _sum(number, terms):
    """"number + k*term + …"; None when no term counts."""
    parts = ["%+.5g*%s" % (factor, term) for factor, term in terms if abs(factor) > 1e-5]
    return "%.5g%s" % (number, "".join(parts)) if parts else None


def _tan(angle):
    return "tan(clamp(%s,-2.8,2.8)/2)" % angle


def _expressions(obj, spec):
    """{(bone, channel, index): expression}. The pieces are at their own pose while this measures them. The names in an
    expression: s and h are the handle's side and height, the rest are settings (NAMES)."""
    names = [name for name in spec["bones"] if name in obj.pose.bones]
    recipe, found = spec["recipe"], {}
    if recipe == 'RECORD':
        return _between(spec, names)
    side, up = Vector(spec["side"]), Vector(spec["up"])
    reach, facing, inside = 1.0 / spec["step"], side.cross(up), set(names)
    low, high = _measure(obj, names)
    middle, size = (low + high) * 0.5, max(high - low)
    beat = 3.3 / spec["fps"]
    heads = {name: obj.pose.bones[name].head.copy() for name in names}
    in_chain = spec["sort"] == 'CHAIN' and recipe != 'RISE'
    above = {name: _parent_in(obj, name, inside) for name in names}
    depth, length, tips = {}, {}, {}
    for name in names:   # how far down its chain each is, and how long that chain gets below it
        line, at = [name], name
        while above[at] is not None:
            at = above[at]
            line.append(at)
        depth[name] = len(line) - 1
        for step in line:
            if length.get(step, 0) < len(line):
                length[step], tips[step] = len(line), name
        depth[name, "root"] = line[-1]
    ranked = sorted(names, key=lambda name: heads[name].dot(side))
    far = max((_flat(heads[name] - middle, up).length for name in names), default=0.0) or 1.0
    span = max(heads[ranked[-1]].dot(side) - heads[ranked[0]].dot(side), 1e-6) if ranked else 1.0

    for name in names:
        bone, chance = obj.pose.bones[name], random.Random("mastery " + name)
        loc, rot, _scale = _basis(bone)
        own = bone.matrix.to_3x3().normalized()                       # the bone as it stands now
        turn_in, move_in = own.inverted(), (own @ rot.to_matrix().inverted()).inverted()
        if in_chain:
            root = depth[name, "root"]
            count, place = length[root], depth[name]
            along = (obj.pose.bones[tips[root]].tail - heads[root]).normalized()
        else:
            count, place = 1, ranked.index(name) * 12.0 / max(len(ranked) - 1, 1)
            along = (bone.tail - bone.head).normalized()
        about = facing if abs(facing.dot(along)) < 0.9 else side       # pointing at the view: it bends the other way
        across = about.cross(along).normalized()                       # where a turn about it takes the tip
        t = (place + 1) / count if in_chain else 1.0
        if recipe == 'BEND':
            stands = abs(across.dot(side)) >= abs(across.dot(up))      # a tentacle that stands bends to the side…
            bend, curl = ("s", "h") if stands else ("h", "s")          # …one that lies, up
            way = 1.0 if across.dot(side if stands else up) >= 0 else -1.0
            swing = "frame*%.4g*v-l*%.3g" % (beat, place)
            angle = "%.4g*%s*b%+.4g*%s*c%+.4g*w*sin(%s)" % (way * 1.1 * reach / count, bend, way * 8.8 * t * t * reach / count, curl,
                                                            .44 * t / (count / 16.0 if count > 16 else 1.0), swing)
            depth_sway = "tan(%.4g*w*cos(%s))" % (.12 * t, swing)
            about_deep = across if across.length > 0.5 else side
            for channel, text in enumerate(_quat_plus(rot, (turn_in @ about, turn_in @ about_deep), (_tan(angle), depth_sway))):
                found[name, ROT, channel] = text
        elif recipe == 'WAVE':
            strength, phase = "(h*%.4g*z+w)" % (reach * .5), "sin(frame*%.4g*v-l*%.3g+s*%.4g*q)" % (beat, place, reach * 3.0)
            if in_chain or above[name] is None and obj.data.bones[name].use_connect:   # joined to its parent it can only turn
                angle = "%.4g*%s*%s" % (.5 * (.3 + .7 * t) * min(1.0, 8.0 / count), strength, phase)
                for channel, text in enumerate(_quat_plus(rot, (turn_in @ about,), (_tan(angle),))):
                    found[name, ROT, channel] = text
            elif above[name] is None:   # one that hangs on another goes with it
                lift = move_in @ up * (size * .12)
                for channel in range(3):
                    found[name, LOC, channel] = _sum(loc[channel], [(lift[channel], "%s*%s" % (strength, phase))])
        elif above[name] is None:   # RISE
            out, delay = _flat(heads[name] - middle, up), {
                'MID': _flat(heads[name] - middle, up).length / far,
                'SIDE': (heads[name].dot(side) - heads[ranked[0]].dot(side)) / span,
                'RANDOM': chance.random()}[spec["order"]]
            chance = random.Random("mastery rise " + name)
            go = "smoothstep(0,1,h*%.4g*(1+g)-g*%.3f)" % (reach * .5, delay)
            tall, start = size * chance.uniform(.7, 1.3), chance.uniform(0, 6.28)
            lift, away = move_in @ up, move_in @ (out * reach)
            for channel in range(3):
                inner = _sum(0, [(lift[channel] * tall, "z"), (lift[channel] * size * .17, "o*sin(frame*%.4g+%.2f)" % (beat, start)),
                                 (away[channel], "s*p")])
                found[name, LOC, channel] = "%.5g+%s*(%s)" % (loc[channel], go, inner) if inner else None
            spin = Vector([chance.gauss(0, 1) for _ in range(3)]).normalized()
            angle = "%s*r*%.3f" % (go, chance.uniform(1.6, 3.0))
            for channel, text in enumerate(_quat_plus(rot, (spin,), (_tan(angle),))):
                found[name, ROT, channel] = text
    return {spot: text for spot, text in found.items() if text is not None}


def _flat(vector, up):
    return vector - up * vector.dot(up)


def _between(spec, names):
    """Record: every channel goes from the start pose to the end pose."""
    start, end = spec.get("start"), spec.get("end")
    if not start or not end:
        return {}
    reach = "%s*%.5g" % ("h" if spec["way"] == 'UP' else "s", .5 / spec["step"])
    go = "smoothstep(0,1,%s)" % reach if spec["ease"] == 'SOFT' else "clamp(%s,0,1)" % reach
    found = {}
    for name in names:
        if name not in start or name not in end:
            continue
        for part, channel in enumerate((LOC, ROT, SCALE)):
            first, last = start[name][part], end[name][part]
            if channel == ROT and sum(a * b for a, b in zip(first, last)) < 0:
                last = [-value for value in last]   # the short way round
            for index, (a, b) in enumerate(zip(first, last)):
                if abs(b - a) > 1e-5:
                    found[name, channel, index] = "%.6g%+.6g*%s" % (a, b - a, go)
    return found


# the short names in the expressions -> the handle's settings
NAMES = {'BEND': {"b": "Bend", "c": "Curl", "l": "Tip delay", "w": "Wave", "v": "Speed"},
         'WAVE': {"z": "Size", "q": "Slide", "l": "Tip delay", "w": "Wave", "v": "Speed"},
         'RISE': {"z": "Height", "p": "Spread", "r": "Spin", "g": "One by one", "o": "Float"}, 'RECORD': {}}


def _words(expression):
    word, found = "", set()
    for i, letter in enumerate(expression + " "):
        if letter.isalpha() or (word and letter.isalnum()):
            word += letter
        else:
            if word and not (word == "e" and i > 1 and expression[i - 2].isdigit()):   # 1e-05 is a number
                found.add(word)
            word = ""
    return found


def _attach(obj, handle, spec):
    """Make the drivers. The pieces are at their own pose."""
    settings = NAMES[spec["recipe"]]
    for (name, channel, index), expression in _expressions(obj, spec).items():
        driver = obj.pose.bones[name].driver_add(channel, index).driver
        driver.type = 'SCRIPTED'
        for word in sorted(_words(expression) & ({"s", "h"} | set(settings))):
            variable = driver.variables.new()
            variable.name = word
            if word in ("s", "h"):
                variable.type = 'TRANSFORMS'
                target = variable.targets[0]
                target.id, target.bone_target, target.transform_space = obj, handle, 'LOCAL_SPACE'
                target.transform_type = 'LOC_X' if word == "s" else 'LOC_Y'
            else:
                target = variable.targets[0]
                target.id = obj
                target.data_path = 'pose.bones["%s"]["%s"]' % (bpy.utils.escape_identifier(handle), settings[word])
        driver.expression = expression
    spec["live"] = True


def _free(obj, spec, put_back=True):
    """Take the drivers off; the pieces go back to the pose they had when they were driven, or stay as they are."""
    now = {name: _basis(obj.pose.bones[name]) for name in spec["bones"] if name in obj.pose.bones} if not put_back else {}
    if not put_back:
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        now = {name: _basis(evaluated.pose.bones[name]) for name in now}
    for name in spec["bones"]:
        pose_bone = obj.pose.bones.get(name)
        if pose_bone is None:
            continue
        for channel in (LOC, ROT, SCALE):
            pose_bone.driver_remove(channel, -1)
        pose_bone.rotation_mode = 'QUATERNION'
        loc, rot, scale = now[name] if name in now else spec["base"].get(name, ((0, 0, 0), (1, 0, 0, 0), (1, 1, 1)))
        pose_bone.location, pose_bone.rotation_quaternion, pose_bone.scale = loc, rot, scale
    spec["live"] = False
    bpy.context.view_layer.update()


def _take(obj, spec, names):
    """Put these bones in: their pose now is the one the driver starts from."""
    for name in names:
        pose_bone = obj.pose.bones[name]
        spec["base"][name] = [list(part) for part in _basis(pose_bone)]
        spec["mode"][name] = pose_bone.rotation_mode
        loc, rot, scale = spec["base"][name]
        pose_bone.rotation_mode = 'QUATERNION'
        pose_bone.location, pose_bone.rotation_quaternion, pose_bone.scale = loc, rot, scale
        spec["bones"].append(name)
    bpy.context.view_layer.update()


def rebuild(obj, handle):
    """Make the drivers again after a change to which pieces there are or how they are ordered."""
    spec = spec_of(obj.pose.bones[handle])
    _free(obj, spec)
    _attach(obj, handle, spec)
    _keep(obj, handle, spec)
    bpy.context.view_layer.update()


# ---------------------------------------------------------------- making and removing

def _ball():
    name = "WGT-RigKit-ball"
    obj = bpy.data.objects.get(name)
    if obj is None:
        rings, around = 7, 14
        verts = [(math.sin(math.pi * r / rings) * math.cos(2 * math.pi * a / around), math.cos(math.pi * r / rings),
                  math.sin(math.pi * r / rings) * math.sin(2 * math.pi * a / around)) for r in range(1, rings) for a in range(around)]
        faces = [(r * around + a, r * around + (a + 1) % around, (r + 1) * around + (a + 1) % around, (r + 1) * around + a)
                 for r in range(rings - 2) for a in range(around)]
        faces += [tuple(range(around)), tuple(reversed(range((rings - 2) * around, (rings - 1) * around)))]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(name, mesh)
        obj.use_fake_user = True
    return obj


def rig_for(context, parts):
    """A rig for loose parts: a bone in the middle of each, which carries it. The parts stay where they are."""
    context.view_layer.update()
    corners = {part: [part.matrix_world @ Vector(corner) for corner in part.bound_box] for part in parts}
    every = [corner for found in corners.values() for corner in found]
    low = [min(corner[axis] for corner in every) for axis in range(3)]
    high = [max(corner[axis] for corner in every) for axis in range(3)]
    data = bpy.data.armatures.new("Parts rig")
    obj = bpy.data.objects.new("Parts rig", data)
    (parts[0].users_collection[0] if parts[0].users_collection else context.scene.collection).objects.link(obj)
    obj.location = ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2])
    obj.show_in_front = True
    context.view_layer.update()
    controls.set_mode(obj, 'EDIT')
    bones = {}
    for part in parts:
        bone, found = data.edit_bones.new(part.name), corners[part]
        bone.head = sum(found, Vector()) / 8 - obj.location
        bone.tail = bone.head + Vector((0, 0, max(max(c.z for c in found) - min(c.z for c in found), 1e-3) * .5))
        bones[part] = bone.name
    controls.set_mode(obj, 'POSE')
    _carry(context, obj, bones)
    return obj, list(bones.values())


def _carry(context, obj, bones):
    """Hang parts on their bones, where they are: {part: bone name}."""
    kept = {part: part.matrix_world.copy() for part in bones}
    for part, bone in bones.items():
        part.parent, part.parent_type, part.parent_bone = obj, 'BONE', bone
        part.matrix_parent_inverse = Matrix.Identity(4)
    context.view_layer.update()   # once for all of them: it takes long with many parts
    for part, place in kept.items():
        part.matrix_world = place
    context.view_layer.update()


def make(context, recipe, sort='CHAIN', order='MID'):
    """A driver for what is selected. -> (rig, the handle's name)"""
    obj, names, parts = pieces(context)
    if not names and not parts:
        raise RuntimeError("Select bones in Pose Mode, or parts in Object Mode")
    problem = trouble(obj, names, parts, recipe)
    if problem:
        raise RuntimeError(problem)
    _tidy(obj)
    side, up = _view_sides(context)
    made = obj is None
    if made:
        obj, names = rig_for(context, parts)
    to_rig = obj.matrix_world.to_3x3().inverted()
    up = (to_rig @ up).normalized()
    side = _flat(to_rig @ side, up).normalized()
    low, high = _measure(obj, names)
    size = max(max(high - low), 1e-3)
    step = size * .25   # the handle's own step: two of them is all the way
    middle = (low + high) * .5
    half = max(abs((point - middle).dot(side)) for name in names for point in (obj.pose.bones[name].head, obj.pose.bones[name].tail))
    floor = min((point - middle).dot(up) for name in names for point in (obj.pose.bones[name].head, obj.pose.bones[name].tail))
    spot = middle + side * (half + step * 1.6) + up * (floor + step * .4)
    facing = side.cross(up)

    was_shown = {collection.name for collection in obj.data.collections_all if collection.is_visible}
    controls.set_mode(obj, 'EDIT')
    bone = obj.data.edit_bones.new("Handle")
    frame = Matrix((side, up, facing)).transposed().to_4x4()
    frame.translation = spot
    bone.head, bone.tail = (0, 0, 0), (0, step * .3, 0)
    bone.matrix = frame
    bone.use_deform = False
    bone[controls.FLAG] = 1
    handle = bone.name
    controls.set_mode(obj, 'POSE')

    collection = obj.data.collections_all.get("Handles") or obj.data.collections.new("Handles")
    collection.assign(obj.data.bones[handle])
    collection.is_visible = True
    if made:   # the bones inside the parts are only in the way
        moved = obj.data.collections.new("Driven parts")
        for name in names:
            moved.assign(obj.data.bones[name])
        moved.is_visible = False
    for collection in obj.data.collections_all:
        if collection.name in was_shown:
            collection.is_visible = True
    pose_bone = obj.pose.bones[handle]
    pose_bone.custom_shape, pose_bone.use_custom_shape_bone_size = _ball(), False
    pose_bone.custom_shape_scale_xyz = (step * .22,) * 3
    pose_bone.color.palette = 'CUSTOM'
    for slot, color in zip(("normal", "select", "active"), YELLOW):
        setattr(pose_bone.color.custom, slot, color)
    pose_bone.rotation_mode = 'XYZ'
    pose_bone.lock_location, pose_bone.lock_rotation, pose_bone.lock_scale = (False, False, True), (True,) * 3, (True,) * 3
    for _block, rows in SETTINGS[recipe]:
        for prop, _label, value, lowest, highest, says in rows:
            pose_bone[prop] = float(value)
            pose_bone.id_properties_ui(prop).update(min=lowest, max=highest, soft_min=lowest, soft_max=highest, description=says)
    spec = {"recipe": recipe, "sort": 'GROUP' if made else sort, "order": order, "bones": [], "base": {}, "mode": {}, "made": made,
            "side": list(side), "up": list(up), "step": step, "fps": context.scene.render.fps / context.scene.render.fps_base,
            "way": 'UP', "ease": 'SOFT', "start": None, "end": None, "live": False}
    _fence(pose_bone, spec)
    _take(obj, spec, names)
    if recipe != 'RECORD':
        _attach(obj, handle, spec)
    _keep(obj, handle, spec)
    if recipe != 'RECORD':
        select_only(obj, [handle])
    else:
        select_only(obj, names)
    context.view_layer.update()
    return obj, handle


def _fence(pose_bone, spec):
    """Keep the handle where it does something."""
    fence = next((held for held in pose_bone.constraints if held.type == 'LIMIT_LOCATION'), None) or pose_bone.constraints.new('LIMIT_LOCATION')
    fence.name, fence.owner_space, fence.use_transform_limit = "Reach", 'LOCAL', True
    reach = REACH[spec["recipe"]]
    if spec["recipe"] == 'RECORD':
        reach = ((0, 0), (0, 2)) if spec["way"] == 'UP' else ((0, 2), (0, 0))
    for axis, (lowest, highest) in zip("xyz", (*reach, (0, 0))):
        setattr(fence, "use_min_" + axis, True)
        setattr(fence, "use_max_" + axis, True)
        setattr(fence, "min_" + axis, lowest * spec["step"])
        setattr(fence, "max_" + axis, highest * spec["step"])


def select_only(obj, names):
    controls.set_mode(obj, 'POSE')
    names = set(names)
    for pose_bone in obj.pose.bones:
        pose_bone.select = pose_bone.name in names
    obj.data.bones.active = next((obj.data.bones[name] for name in names if name in obj.data.bones), None)


def add_pieces(context, obj, handle):
    """Put what is selected in this driver as well. -> how many"""
    rig, names, parts = pieces(context)
    spec = spec_of(obj.pose.bones[handle])
    if rig is not None and rig != obj:
        raise RuntimeError("Those bones are in another rig. A driver moves bones of its own rig")
    names = [name for name in names if name not in spec["bones"]]
    if not names and not parts:
        raise RuntimeError("Select the pieces to add first")
    if parts and not spec["made"]:
        raise RuntimeError("This driver moves bones. Select bones of its rig in Pose Mode")
    problem = trouble(rig, names, parts, spec["recipe"])
    if problem:
        raise RuntimeError(problem)
    _tidy(obj)
    if spec["live"]:   # (a Record driver that is being posed keeps its pose)
        _free(obj, spec)
    if parts:
        names = _more_bones(context, obj, parts)
    _take(obj, spec, names)
    if spec["recipe"] == 'RECORD':   # the new ones are in both poses as they are now
        for pose in ("start", "end"):
            if spec[pose]:
                spec[pose].update({name: spec["base"][name] for name in names})
    if spec["recipe"] != 'RECORD' or spec["start"] and spec["end"]:
        _attach(obj, handle, spec)
    _keep(obj, handle, spec)
    select_only(obj, [handle])
    context.view_layer.update()
    return len(names)


def _more_bones(context, obj, parts):
    corners = {part: [obj.matrix_world.inverted() @ part.matrix_world @ Vector(corner) for corner in part.bound_box] for part in parts}
    controls.set_mode(obj, 'EDIT')
    bones = {}
    for part, found in corners.items():
        bone = obj.data.edit_bones.new(part.name)
        bone.head = sum(found, Vector()) / 8
        bone.tail = bone.head + Vector((0, 0, max(max(c.z for c in found) - min(c.z for c in found), 1e-3) * .5))
        bones[part] = bone.name
    controls.set_mode(obj, 'POSE')
    moved = obj.data.collections_all.get("Driven parts")
    if moved is not None:
        for name in bones.values():
            moved.assign(obj.data.bones[name])
    _carry(context, obj, bones)
    return list(bones.values())


def remove(context, obj, handle):
    """Take a driver away: the pieces are as they were before it, and so are loose parts."""
    spec = spec_of(obj.pose.bones[handle])
    _free(obj, spec)
    _let_go(obj, spec)
    context.view_layer.update()
    obj[MARK] = json.dumps({name: kept for name, kept in _kept(obj).items() if name != handle}, separators=(",", ":"))
    action = obj.animation_data.action if obj.animation_data is not None else None
    bag = curves.channelbag(obj)
    if action is not None and bag is not None:
        for fcurve in [fcurve for fcurve in bag.fcurves if curves.bone_of(fcurve) == handle]:
            bag.fcurves.remove(fcurve)
    if spec["made"] and not any(SPEC in bone for bone in obj.pose.bones if bone.name != handle):
        for part in [child for child in obj.children if child.parent_type == 'BONE' and child.parent_bone in spec["bones"]]:
            kept = part.matrix_world.copy()
            part.parent = None
            part.matrix_world = kept
        if not obj.children:
            controls.set_mode(obj, 'OBJECT')
            data = obj.data
            bpy.data.objects.remove(obj)
            if data.users == 0:
                bpy.data.armatures.remove(data)
            return
    controls.set_mode(obj, 'EDIT')
    obj.data.edit_bones.remove(obj.data.edit_bones[handle])
    controls.set_mode(obj, 'POSE')
    collection = obj.data.collections_all.get("Handles")
    if collection is not None and not len(collection.bones):
        obj.data.collections.remove(collection)
    if not any(SPEC in bone for bone in obj.pose.bones):
        del obj[MARK]


# ---------------------------------------------------------------- Record

def record(context, obj, handle, pose):
    """Keep the pieces' pose now as the start or the end. With both, the handle takes over."""
    spec = spec_of(obj.pose.bones[handle])
    if spec["live"]:
        raise RuntimeError("Press Record again first, then pose the pieces")
    context.view_layer.update()
    spec[pose] = {name: [list(part) for part in _basis(obj.pose.bones[name])] for name in spec["bones"] if name in obj.pose.bones}
    if spec["start"] and spec["end"]:
        _attach(obj, handle, spec)
        _go(obj, handle, spec, pose)
        select_only(obj, [handle])
    _keep(obj, handle, spec)
    context.view_layer.update()


def _go(obj, handle, spec, pose):
    far = 2 * spec["step"] if pose == "end" else 0.0
    obj.pose.bones[handle].location = (0, far, 0) if spec["way"] == 'UP' else (far, 0, 0)


def show(context, obj, handle, pose):
    """The handle, or the freed pieces, at the start or the end."""
    spec = spec_of(obj.pose.bones[handle])
    if spec["live"]:
        _go(obj, handle, spec, pose)
    else:
        for name, (loc, rot, scale) in (spec[pose] or {}).items():
            if name in obj.pose.bones:
                pose_bone = obj.pose.bones[name]
                pose_bone.location, pose_bone.rotation_quaternion, pose_bone.scale = loc, rot, scale
    context.view_layer.update()


def again(context, obj, handle):
    """Free the pieces where they are, to pose them once more."""
    spec = spec_of(obj.pose.bones[handle])
    _free(obj, spec, put_back=False)
    _keep(obj, handle, spec)
    if spec["made"] and obj.data.collections_all.get("Driven parts") is not None:
        obj.data.collections_all["Driven parts"].is_visible = True
    select_only(obj, spec["bones"])


# ---------------------------------------------------------------- operators

class _Op:
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            said = self.run(context)
        except RuntimeError as error:
            self.report({'WARNING'}, str(error).strip())
            return {'CANCELLED'}
        if said:
            self.report({'INFO'}, said)
        return {'FINISHED'}


class _OnOne(_Op):
    @classmethod
    def poll(cls, context):
        return context.scene is not None and current(context) is not None

    def run(self, context):
        obj, pose_bone = current(context)
        return self.on(context, obj, pose_bone.name)


class RIGKIT_OT_driver_make(_Op, bpy.types.Operator):
    """Add one yellow handle that moves everything selected. You key the handle, not the pieces"""
    bl_idname = "rig_kit.driver_make"
    bl_label = "Make Driver"

    recipe: bpy.props.EnumProperty(items=[(key, name, "") for key, name in RECIPES], default='BEND', options={'SKIP_SAVE'})
    sort: bpy.props.EnumProperty(items=[('CHAIN', "Chain", ""), ('GROUP', "Group", "")], default='CHAIN', options={'SKIP_SAVE'})
    order: bpy.props.EnumProperty(items=[(key, name, "") for key, name in ORDERS], default='MID', options={'SKIP_SAVE'})

    def run(self, context):
        obj, handle = make(context, self.recipe, self.sort, self.order)
        wm = context.window_manager
        wm.rigkit_drv_who = _key(obj, obj.pose.bones[handle])
        wm.rigkit_drv_page = 'RECORD' if self.recipe == 'RECORD' else 'EDIT'
        count = len(spec_of(obj.pose.bones[handle])["bones"])
        return "Pose the start, then press Set start pose" if self.recipe == 'RECORD' else \
            "Move the yellow handle (G): it moves %d pieces" % count


class RIGKIT_OT_driver_pick(_OnOne, bpy.types.Operator):
    """Select this driver's handle, ready to move and key"""
    bl_idname = "rig_kit.driver_pick"
    bl_label = "Select Handle"

    def on(self, context, obj, handle):
        obj.pose.bones[handle].hide = False
        select_only(obj, [handle])


class RIGKIT_OT_driver_add(_OnOne, bpy.types.Operator):
    """Put what is selected in this driver as well"""
    bl_idname = "rig_kit.driver_add"
    bl_label = "Add Pieces"

    def on(self, context, obj, handle):
        return "%d more on this handle" % add_pieces(context, obj, handle)


class RIGKIT_OT_driver_remove(_OnOne, bpy.types.Operator):
    """Remove this driver and its handle. The pieces go back to how they were before it"""
    bl_idname = "rig_kit.driver_remove"
    bl_label = "Remove Driver"

    def on(self, context, obj, handle):
        remove(context, obj, handle)
        context.window_manager.rigkit_drv_who = ""
        return "Driver removed, the pieces are as they were"


class RIGKIT_OT_driver_order(_OnOne, bpy.types.Operator):
    """Which pieces go first"""
    bl_idname = "rig_kit.driver_order"
    bl_label = "Driver Order"

    order: bpy.props.EnumProperty(items=[(key, name, "") for key, name in ORDERS], options={'SKIP_SAVE'})

    def on(self, context, obj, handle):
        spec = spec_of(obj.pose.bones[handle])
        spec["order"] = self.order
        _keep(obj, handle, spec)
        rebuild(obj, handle)


class RIGKIT_OT_driver_eye(_Op, bpy.types.Operator):
    """Show or hide this handle. It keeps moving its pieces"""
    bl_idname = "rig_kit.driver_eye"
    bl_label = "Show Handle"

    who: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def run(self, context):
        for obj, pose_bone in handles(context.scene):
            if _key(obj, pose_bone) == self.who:
                pose_bone.hide = not pose_bone.hide


class RIGKIT_OT_driver_record(_OnOne, bpy.types.Operator):
    """Keep the pieces' pose now. With a start and an end, the handle takes over"""
    bl_idname = "rig_kit.driver_record"
    bl_label = "Record Pose"

    pose: bpy.props.EnumProperty(items=[('start', "Start", ""), ('end', "End", ""), ('again', "Again", "")], options={'SKIP_SAVE'})

    def on(self, context, obj, handle):
        if self.pose == 'again':
            again(context, obj, handle)
            return "The pieces are free to pose again"
        record(context, obj, handle, self.pose)
        return "Move the yellow handle: it goes between the two poses" if spec_of(obj.pose.bones[handle])["live"] else \
            "Now pose the %s" % ("end" if self.pose == 'start' else "start")


class RIGKIT_OT_driver_show(_OnOne, bpy.types.Operator):
    """Go to this pose"""
    bl_idname = "rig_kit.driver_show"
    bl_label = "Show Pose"

    pose: bpy.props.EnumProperty(items=[('start', "Start", ""), ('end', "End", "")], options={'SKIP_SAVE'})

    def on(self, context, obj, handle):
        show(context, obj, handle, self.pose)


class RIGKIT_OT_driver_way(_OnOne, bpy.types.Operator):
    """How the handle goes from one pose to the other"""
    bl_idname = "rig_kit.driver_way"
    bl_label = "Handle Goes"

    name: bpy.props.StringProperty(options={'SKIP_SAVE'})
    value: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def on(self, context, obj, handle):
        pose_bone = obj.pose.bones[handle]
        spec = spec_of(pose_bone)
        spec[self.name] = self.value
        _fence(pose_bone, spec)
        if self.name == "way":
            pose_bone.location = (pose_bone.location.y, pose_bone.location.x, 0)
        _keep(obj, handle, spec)
        if spec["live"]:
            rebuild(obj, handle)


# ---------------------------------------------------------------- the card

_VIEW = {"offset": 0}


def _undo_later():
    """One undo step for a run of clicks or a drag on a stepper."""
    def push():
        try:
            bpy.ops.ed.undo_push(message="Driver setting")
        except RuntimeError:
            pass
    if not bpy.app.background:
        if _undo_later.timer is not None and bpy.app.timers.is_registered(_undo_later.timer):
            bpy.app.timers.unregister(_undo_later.timer)
        _undo_later.timer = push
        bpy.app.timers.register(push, first_interval=0.5)


_undo_later.timer = None


def _nudge(prop, lowest, highest):
    def run(step):
        found = current(bpy.context)
        if found is not None:
            obj, pose_bone = found
            pose_bone[prop] = max(lowest, min(highest, round(pose_bone[prop] + step * .05, 4)))
            obj.update_tag()
            _undo_later()
            hud.tag_redraw()
    return run


def _set(name):
    return lambda value: setattr(bpy.context.window_manager, name, value)


def _said(obj, names, parts):
    if parts:
        return "%d parts" % len(parts) if len(parts) > 1 else "1 part"
    if not names:
        return "nothing"
    chains = _chains(obj, names)
    text = "%d bones" % len(names) if len(names) > 1 else "1 bone"
    return text + (", one chain" if chains == 1 and len(names) > 1 else ", %d chains" % chains if 1 < chains < len(names) else "")


def _title(obj, pose_bone, found):
    """A driver's name on the list: its rig's, and its handle's when the rig has more."""
    alone = sum(other == obj for other, _bone in found) == 1
    return obj.name if alone else pose_bone.name


def _listing(builder, context, found, now):
    def scroll(step):
        _VIEW["offset"] = max(0, _VIEW["offset"] + step)

    def pick(obj, pose_bone):
        who, is_record = _key(obj, pose_bone), spec_of(pose_bone)["recipe"] == 'RECORD'

        def run():
            wm = bpy.context.window_manager
            wm.rigkit_drv_who = who
            wm.rigkit_drv_page = 'RECORD' if is_record else 'EDIT'
            active = bpy.context.active_pose_bone if bpy.context.mode == 'POSE' else None
            if active is not None and SPEC in active and _key(active.id_data, active) != who:
                bpy.ops.rig_kit.driver_pick_named('EXEC_DEFAULT', True, who=who)   # else the selected handle would win
        return run
    rows = [{"text": _title(obj, bone, found), "note": str(len(spec_of(bone)["bones"])), "on": now is not None and bone == now[1],
             "pick": pick(obj, bone), "eye": not bone.hide, "eye_action": ("op", "rig_kit.driver_eye", {"who": _key(obj, bone)})}
            for obj, bone in found]
    builder.listing("Drivers", "driver:who", rows, 146.0, _VIEW["offset"], scroll, empty="No drivers yet.", cols=1)


class RIGKIT_OT_driver_pick_named(_Op, bpy.types.Operator):
    """Select the handle of the driver picked on the card"""
    bl_idname = "rig_kit.driver_pick_named"
    bl_label = "Pick Driver"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    who: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def run(self, context):
        for obj, pose_bone in handles(context.scene):
            if _key(obj, pose_bone) == self.who:
                select_only(obj, [pose_bone.name])


def build(builder, context):
    wm = context.window_manager
    builder.pages("driver:page", PAGES, wm.rigkit_drv_page, _set("rigkit_drv_page"))
    if wm.rigkit_drv_page == 'NEW':
        _build_new(builder, context, wm)
        return
    found, now = handles(context.scene), current(context)
    _listing(builder, context, found, now)
    if now is None:
        builder.block("", 330.0)
        builder.text("A driver is one handle that moves many pieces: a whole tentacle, or a field of rocks. Select them, then "
                     "open New.")
        return
    (_build_record if wm.rigkit_drv_page == 'RECORD' else _build_edit)(builder, context, *now)


def _build_new(builder, context, wm):
    disabled, recipe = {"disabled": True}, wm.rigkit_drv_recipe
    obj, names, parts = pieces(context)
    builder.block("What should it do?", 4 * 82.0 + 3 * hud.GAP)
    builder.tiles([("driver:recipe:" + key, name, PICS[key], lambda key=key: setattr(bpy.context.window_manager, "rigkit_drv_recipe", key),
                    key == recipe) for key, name in RECIPES])
    builder.block("Selected", 220.0)
    builder.pair("Pieces", _said(obj, names, parts))
    can_chain = bool(names) and _chains(obj, names) < len(names)
    sort = 'GROUP' if not can_chain else wm.rigkit_drv_sort
    if recipe == 'RISE':
        builder.segmented("driver:first", ORDERS, wm.rigkit_drv_order, _set("rigkit_drv_order"))
    elif recipe != 'RECORD' and can_chain:
        builder.segmented("driver:sort", (('CHAIN', "Chain"), ('GROUP', "Group")), sort, _set("rigkit_drv_sort"))
    problem = trouble(obj, names, parts, recipe) if names or parts else ""
    ready = (names or parts) and not problem
    builder.buttons([("driver:make", "Make driver", ("op", "rig_kit.driver_make", {"recipe": recipe, "sort": sort, "order": wm.rigkit_drv_order}),
                      {"style": "primary"} if ready else disabled)])
    builder.note(problem or ("Adds one yellow handle beside them. You key the handle, not the pieces." if ready else
                             "Select bones in Pose Mode, or loose parts in Object Mode."), "warn" if problem else "dim")


def _build_edit(builder, context, obj, pose_bone):
    from . import driver_send
    spec = spec_of(pose_bone)
    recipe = spec["recipe"]
    if recipe == 'RECORD':
        builder.block("", 250.0)
        builder.text("This one goes between two poses. Its settings are on the Record page.")
    for title, rows in SETTINGS[recipe]:
        builder.block(title, 188.0 if title == "Moving the handle" else 176.0)
        if recipe == 'RISE' and title == "Order":
            builder.segmented("driver:order", ORDERS, spec["order"],
                              {key: ("op", "rig_kit.driver_order", {"order": key}) for key, _name in ORDERS})
        for prop, label, _value, lowest, highest, _says in rows:
            if prop in pose_bone:
                builder.steppers([("driver:p:" + prop, _label(spec, obj, prop, label), "%d%%" % round(pose_bone[prop] * 100), _nudge(prop, lowest, highest))])
    rig, names, parts = pieces(context)
    more = rig == obj and any(name not in spec["bones"] for name in names) or bool(parts) and spec["made"]
    builder.block("Handle", 114.0)
    builder.buttons([("driver:pick", "Select handle", ("op", "rig_kit.driver_pick", {}), {"style": "primary"}),
                     ("driver:add", "Add pieces", ("op", "rig_kit.driver_add", {}), {} if more else {"disabled": True}),
                     driver_send.button(),
                     ("driver:remove", "Remove", ("op", "rig_kit.driver_remove", {}), {})])


def _label(spec, obj, prop, label):
    """Bends and Curls say which way the handle goes for it: a tentacle that stands bends to the side, one that lies up."""
    if spec["recipe"] != 'BEND' or prop not in ("Bend", "Curl"):
        return label
    first = next((name for name in spec["bones"] if name in obj.data.bones), None)
    stands = True
    if first is not None:
        bone = obj.data.bones[first]
        along = (bone.tail_local - bone.head_local).normalized()
        stands = abs(along.dot(Vector(spec["up"]))) >= abs(along.dot(Vector(spec["side"])))
    return ("Side " if stands == (prop == "Bend") else "Up ") + label.lower()


def _build_record(builder, context, obj, pose_bone):
    from . import driver_send
    spec, disabled = spec_of(pose_bone), {"disabled": True}
    if spec["recipe"] != 'RECORD':
        builder.block("", 330.0)
        builder.text("This driver has its own moves: they are on the Edit page. To record poses, select the pieces, open New and "
                     "pick Record.")
        return
    start, end, live = bool(spec["start"]), bool(spec["end"]), spec["live"]
    builder.block("Poses", 260.0)

    def keep(pose, is_next):
        return ("driver:set:" + pose, "Set %s pose" % pose, ("op", "rig_kit.driver_record", {"pose": pose}),
                disabled if live else {"style": "primary"} if is_next else {})

    def see(pose, is_there):
        return "driver:show:" + pose, "Show " + pose, ("op", "rig_kit.driver_show", {"pose": pose}), {} if is_there else disabled
    builder.buttons([keep("start", not start), see("start", start)], cols=2)
    builder.buttons([keep("end", start and not end), see("end", end)], cols=2)
    if live:
        builder.buttons([("driver:again", "Record again", ("op", "rig_kit.driver_record", {"pose": "again"}), {})])
    else:
        builder.pair("Recorded", "both" if start and end else "start only" if start else "end only" if end else "nothing yet")
    builder.block("Handle goes", 210.0)
    for name, opts in (("way", (('UP', "Up"), ('SIDE', "Sideways"))), ("ease", (('SOFT', "Soft"), ('EVEN', "Even")))):
        builder.segmented("driver:" + name, opts, spec[name],
                          {key: ("op", "rig_kit.driver_way", {"name": name, "value": key}) for key, _label_text in opts})
    builder.buttons([driver_send.button() if live else ("driver:send", "To Studio…", None, disabled),
                     ("driver:remove", "Remove", ("op", "rig_kit.driver_remove", {}), {})], cols=2)
    builder.note("The handle moves between the two poses." if live else
                 "Change a pose, then set it again: the handle takes over." if start and end else
                 "Pose the pieces at the start, then at the end. The handle moves between the two.")


CLASSES = (RIGKIT_OT_driver_make, RIGKIT_OT_driver_pick, RIGKIT_OT_driver_pick_named, RIGKIT_OT_driver_add, RIGKIT_OT_driver_remove,
           RIGKIT_OT_driver_order, RIGKIT_OT_driver_eye, RIGKIT_OT_driver_record, RIGKIT_OT_driver_show, RIGKIT_OT_driver_way)
PROPS = {
    "rigkit_drv_page": lambda: bpy.props.EnumProperty(items=[(key, name, "") for key, name in PAGES], default='NEW'),
    "rigkit_drv_recipe": lambda: bpy.props.EnumProperty(items=[(key, name, "") for key, name in RECIPES], default='BEND'),
    "rigkit_drv_sort": lambda: bpy.props.EnumProperty(items=[('CHAIN', "Chain", ""), ('GROUP', "Group", "")], default='CHAIN'),
    "rigkit_drv_order": lambda: bpy.props.EnumProperty(items=[(key, name, "") for key, name in ORDERS], default='MID'),
    "rigkit_drv_who": lambda: bpy.props.StringProperty(default=""),
}


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for name, prop in PROPS.items():
        setattr(bpy.types.WindowManager, name, prop())
    hud.add_panel("driver", "Driver", "Driver", dock_icons.DRIVER, build, order=48)


def unregister():
    hud.remove_panel("driver")
    if _undo_later.timer is not None and bpy.app.timers.is_registered(_undo_later.timer):
        bpy.app.timers.unregister(_undo_later.timer)
    for name in PROPS:
        delattr(bpy.types.WindowManager, name)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
