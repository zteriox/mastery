# SPDX-License-Identifier: GPL-3.0-or-later
"""Finger hands for an R6 rig: four blocky fingers and a thumb on the end of each arm, and the controls to animate them.

Shape and sizes were measured on a reference sheet and settled in a blockout; the numbers below are studs and degrees.
A hand's own axes: x = away from the body, y = the rig's front (the thumb's side), -z = out of the arm's end; its zero is
the middle of that end. The left hand is the right one mirrored.
Each arm gets a cuff (CTRL-Fingers) and a band on every finger (CTRL-Index ...). All of them work alike:
  turned round X    a finger closes, both its joints together; the cuff closes the whole hand, thumb and all
  turned round Z    a finger goes sideways; the cuff spreads them
  moved along Z     a finger bends where it joins the arm; the thumb bends its tip
The cuff also moves along Y: up the arm, and the hand goes into it, a stud for all of it. Only slides, no scale, so that
Studio can have it too. The fingers go in straight whatever they were doing, and take their pose again on the way out.
At zero the hand is relaxed, so Alt+R and Alt+G give that. The joints follow through drivers, and stop at a closed fist.
The bones carry controls.FLAG: Send and FBX leave them out. The fingers' poses go to Studio by hands_send, which has its
own pieces there; an FBX has no fingers.
"""
import math

import bmesh
import bpy
import numpy
from mathutils import Color, Matrix, Vector

from . import body, controls, curves, dock_icons, hud, layers, pins, posing, rigs, shared, switching, to_r15
from .controls import CTRL, FLAG, HAND, rig_of

ARMS = {"L": "Left Arm", "R": "Right Arm"}
SHOWN, HIDDEN = "Hands", "Finger bones"   # the bone collections
COLOR = "mastery_hand_color"   # on a piece: the colour its hand was given
PLAIN = "Mastery Hand"   # the material of a hand whose arm has none

# finger: (where across the arm's end, the lengths of its pieces, width, thickness)
FINGERS = {"Index": (0.342, (0.2634, 0.2365, 0.258), 0.204, 0.215), "Middle": (0.115, (0.301, 0.2688, 0.2795), 0.206, 0.22),
           "Ring": (-0.120, (0.2688, 0.2311, 0.258), 0.202, 0.215), "Pinky": (-0.344, (0.2204, 0.1774, 0.2258), 0.200, 0.205)}
ROW_X = 0.335   # the line the fingers stand on: the knuckle side of the arm's end
THUMB_AT, THUMB, THUMB_WIDE, THUMB_THICK = Vector((-0.272, 0.45, 0.37)), (0.385, 0.32), 0.235, 0.24
TWIST, LEAN, SETTLED = 21.0, 9.0, 28.0   # the thumb: turned round its own length, leaning to the palm, its resting bend
THUMB_OUT, THUMB_ACROSS = 30.0, -9.0     # how it stands on the arm at rest
REST, HINGE = 12.0, 0.015                # the bend the pieces are cut for, and how far to the knuckle side a joint sits
TIP, THUMB_TIP, EDGE, SEAM, TIP_EDGE, SUNK = 0.90, 0.82, 0.030, 0.019, 0.046, 0.10
THUMB_IN = 0.43   # how far to its side a thumb goes that is in the arm
ROW_WIDE, ROW_OUT = 0.445, 0.45   # how far the row of fingers goes to its sides, and to the knuckle side
SAME = 0.05   # an arm that ends this close to a plain block's end counts as one

RELAXED = {"Index": (0, 15, 15, 1), "Middle": (-1, 14, 14, 0), "Ring": (-2, 13, 13, 0), "Pinky": (-3, 11, 12, -1)}   # bends, sideways
# finger: (how far it closes, how much further its last joint goes, its share of a spread)
CLOSES = {"Index": (75.0, 1.0, 1.0), "Middle": (76.0, 1.13, 0.33), "Ring": (77.0, 1.13, -0.33), "Pinky": (74.0, 1.19, -1.0)}
FULL = 75.0                          # the cuff's turn that makes a fist
THUMB_CLOSES = (8.0, 29.0, -8.0)     # what the thumb does meanwhile: in, across, its tip
MOVE = math.radians(225.0)           # the bend a stud of moving gives
BACK, FORWARD = -40.0, 95.0          # as far as a finger bends where it joins the arm
# finger: (the slide that hides it in the arm, in the hand's axes; when it sets off, of the whole way out)
SLIDES = {"Index": ((0, 0, 0.79), 0.0), "Middle": ((0, 0, 0.89), 0.03), "Ring": ((0, 0, 0.81), 0.07), "Pinky": ((0, 0, 0.68), 0.11)}
SLIDING, UNFOLDS = 0.70, 0.35        # how much of the way out one finger's slide takes, and from where on they take their pose
THUMB_DOWN, THUMB_ASIDE = ((0, 0, 0.38), 0.0, 0.48), ((0, -0.17, 0), 0.18, 0.44)   # the thumb comes down with them, then flat out of the side: how far, from, for
THUMB_FOLD = (30.0, 0.46, 0.38)      # and lies flat along the arm until it swings out: how far, from, for
PAST, TIGHTER, OPENER = 0.06, 3.0, 2.3   # a hand that comes out goes this far past, a fist tighter and an open hand wider, and settles

# pose: {control: (close, sideways, bend)}, in degrees from relaxed; the same for both hands
_FIST = {"Index": (75, -1, 0), "Middle": (76, 0, 1), "Ring": (77, 0, 2), "Pinky": (74, 1, 3)}
POSES = {
    "Open": {"Index": (-8, 8, -3), "Middle": (-7, 3, -2), "Ring": (-6, -3, -1), "Pinky": (-4, -9, 0), "Thumb": (-8, 0, -4)},
    "Relaxed": {},
    "Fist": {**_FIST, "Thumb": (8, 29, -8)},
    "Point": {**_FIST, "Index": (-8, -1, -3), "Thumb": (8, 34, -18)},
    "Grip": {"Index": (35, -1, 7), "Middle": (43, 0, 8), "Ring": (36, 0, 10), "Pinky": (25, 1, 10), "Thumb": (8, 19, 2)},
    "Peace": {**_FIST, "Index": (-8, 8, -3), "Middle": (-7, -5, -2), "Thumb": (8, 34, -18)},
}
WHOLE = "Fingers"   # the cuff
CONTROLS = (WHOLE, *FINGERS, "Thumb")


def control_name(finger, side):
    return "%s%s.%s" % (CTRL, finger, side)


CONTROL_NAMES = frozenset(control_name(finger, side) for side in ARMS for finger in CONTROLS)


def bone_name(finger, number, side):
    """Roblox's own name for the joint."""
    return "%sHand%s%d" % ("Left" if side == "L" else "Right", finger, number + 1)


def has_hands(obj):
    return obj is not None and any(control_name(WHOLE, side) in obj.data.bones for side in ARMS)


def lead(context):
    """The rig the hands go on: the one you pose, when that is an R6."""
    obj = rig_of(context)
    obj = rigs.lead_of(obj) if obj is not None else None
    return obj if body.is_r6(obj) else None


# ---------------------------------------------------------------- the shape

def _turn(degrees, axis):
    return Matrix.Rotation(math.radians(degrees), 4, axis)


def _thumb_joint(bend):
    return _turn(bend, 'Y') @ _turn(-LEAN, 'X')


def _untwist():
    """The thumb's joint bends its tip; this takes out the twist that comes with it, so the sides run on."""
    rest = _thumb_joint(SETTLED).to_quaternion()
    down = Vector((0, 0, -1))
    return (rest.inverted() @ down.rotation_difference(rest @ down)).to_matrix().to_4x4()


def frames():
    """{(finger, piece): (where the piece is at rest, its joint, the way its bone points, the way the bone's Z looks)}"""
    found = {}
    for finger, (across, lengths, _wide, _thick) in FINGERS.items():
        *bends, sideways = RELAXED[finger]
        place = Matrix.Translation((ROW_X, across, 0)) @ _turn(sideways, 'X') @ _turn(bends[0], 'Y')
        for number, length in enumerate(lengths):
            if number:
                place = place @ Matrix.Translation((HINGE, 0, -lengths[number - 1])) @ _turn(bends[number], 'Y') @ Matrix.Translation((-HINGE, 0, 0))
            joint = place @ Vector((HINGE if number else 0, 0, 0))
            found[finger, number] = (place, joint, place.to_3x3() @ Vector((0, 0, -length)), place.to_3x3() @ Vector((-1, 0, 0)))
    base = Matrix.Translation(THUMB_AT) @ _turn(-THUMB_ACROSS, 'Y') @ _turn(THUMB_OUT, 'X') @ _turn(90, 'Z')
    tip = base @ Matrix.Translation((0, 0, -THUMB[0])) @ _thumb_joint(SETTLED) @ _untwist()
    # the first joint turns round the hand's own axes, the tip's round the first piece's
    found["Thumb", 0] = (base @ _turn(TWIST, 'Z'), base.translation, Vector((0, 0, -THUMB[0])), Vector((0, -1, 0)))
    axis = base.to_3x3() @ Vector((0, 1, 0))
    along = tip.to_3x3() @ Vector((0, 0, -THUMB[1]))
    along -= axis * along.dot(axis)
    found["Thumb", 1] = (tip @ _turn(TWIST, 'Z'), tip.translation, along, axis.cross(along))
    return found


def _piece(length, wide, thick, top, low, tip=1.0, at=0.0, core=0.05, turned=0.0):
    """One bar with clipped edges along -z, its joint at zero. top, low: the planes its ends are cut on (point, normal), so
    that two pieces meet flush at rest; None is the end sunk in the arm, or a tip. at: where across the joint sits."""
    mesh, ends = bmesh.new(), {}
    for vert in bmesh.ops.create_cube(mesh, size=1)["verts"]:
        far = vert.co.z < 0
        narrow = tip if far and low is None else 1.0
        x, y, plane = vert.co.x * thick * narrow, vert.co.y * wide * narrow, low if far else top
        z = (-length if far else SUNK) if plane is None else plane[0].z - ((x - plane[0].x) * plane[1].x + y * plane[1].y) / plane[1].z
        ends.setdefault(far, set()).add(vert)
        vert.co = Vector((x, y, z))
    mesh.normal_update()
    caps = [next(face for face in mesh.faces if set(face.verts) == verts) for verts in ends.values()]
    sides = [edge for edge in mesh.edges if not any(edge in cap.edges[:] for cap in caps)]
    bmesh.ops.bevel(mesh, geom=sides, offset=EDGE, segments=1, profile=0.5, affect='EDGES')
    mesh.normal_update()
    for far in (True, False):
        cap = (min if far else max)(mesh.faces, key=lambda face: face.calc_center_median().z)
        bmesh.ops.bevel(mesh, geom=list(cap.edges), offset=TIP_EDGE if far and low is None else SEAM, segments=1, profile=0.5, affect='EDGES', clamp_overlap=True)
        mesh.normal_update()
    if top is not None:   # the round core a bent joint shows
        neck = bmesh.ops.create_cone(mesh, cap_ends=True, segments=10, radius1=core, radius2=core, depth=wide * 0.6 if turned else wide - 0.072)["verts"]
        bmesh.ops.transform(mesh, matrix=_turn(-turned, 'Z') @ Matrix.Translation((at, 0, 0)) @ _turn(90, 'X') @ _turn(18, 'Z'), verts=neck)
    bmesh.ops.recalc_face_normals(mesh, faces=mesh.faces)
    return mesh


def _pieces():
    """{(finger, piece): bmesh}, in studs"""
    half = math.radians(REST / 2)   # cut on the plane halfway between two pieces at rest
    top, low, made = Vector((-math.sin(half), 0, math.cos(half))), Vector((math.sin(half), 0, math.cos(half))), {}
    for finger, (_across, lengths, wide, thick) in FINGERS.items():
        for number, length in enumerate(lengths):
            made[finger, number] = _piece(length, wide, thick, (Vector((HINGE, 0, 0)), top) if number else None,
                                          (Vector((HINGE, 0, -length)), low) if number < 2 else None, TIP, HINGE, thick / 2 - HINGE - 0.020)
    twist = _turn(TWIST, 'Z').to_3x3()
    bend = twist.inverted() @ (_thumb_joint(SETTLED) @ _untwist()).to_3x3() @ twist
    middle = (Vector((0, 0, 1)) + bend @ Vector((0, 0, 1))).normalized()
    made["Thumb", 0] = _piece(THUMB[0], THUMB_WIDE, THUMB_THICK, None, (Vector((0, 0, -THUMB[0])), middle))
    made["Thumb", 1] = _piece(THUMB[1], THUMB_WIDE, THUMB_THICK, (Vector(), bend.inverted() @ middle), None, THUMB_TIP, 0.0, 0.07, TWIST)
    return made


# ---------------------------------------------------------------- putting them on

def _hand_space(obj, side):
    """A hand's axes in the armature, a stud long, on the end of a plain block arm: mirrored for the left hand."""
    middle, up, front = controls.part_frame(obj, ARMS[side])
    away = front.cross(up) * (1.0 if side == "R" else -1.0)
    size = controls.stud(obj)
    space = Matrix((away * size, front * size, up * size)).transposed().to_4x4()
    space.translation = middle - up * size
    return space


def _arm_mesh(obj, side):
    """The mesh that is this arm, or None"""
    arm = ARMS[side]
    meshes = [mesh for mesh in rigs.members(obj, bpy.context.scene) if mesh.type == 'MESH' and len(mesh.data.polygons)
              and (mesh.parent_bone == arm or any(getattr(hold, "subtarget", "") == arm for hold in mesh.constraints))]
    return min(meshes, key=lambda mesh: (not mesh.visible_get(), arm.lower() not in mesh.name.lower(), mesh.name), default=None)   # (not a sleeve or a bracelet)


def _to_hand(obj, side, space, mesh):
    """From the mesh's own points to the hand's axes, however the arm is posed"""
    arm = ARMS[side]
    return (obj.matrix_world @ obj.pose.bones[arm].matrix @ obj.data.bones[arm].matrix_local.inverted() @ space).inverted() @ mesh.matrix_world


def _reach(section, along, at):
    """How far a cut through the arm goes out along x (0) or y (1), where its other side is at this place; None beside it.
    section: the points of its outline, taken as if it had no dents"""
    other, out = section[:, 1 - along], section[:, along]
    before, after = other <= at, other >= at
    if not before.any() or not after.any():
        return None
    gap = other[after][None, :] - other[before][:, None]
    part = numpy.where(gap > 1e-9, (at - other[before][:, None]) / numpy.maximum(gap, 1e-9), 0.0)
    ways = out[before][:, None] * (1 - part) + out[after][None, :] * part
    return float(numpy.maximum(ways, numpy.where(gap > 1e-9, ways, out[after][None, :])).max())


def fit(points, edges):
    """Where a hand goes on an arm, and how large: (x, y, z, size), all in studs from the end of a plain block arm, which
    gives (0, 0, 0, 1). It gets the wrist's own size, and lies within the arm all the way up, so that it can go in there.
    studio_plugin/src/HandsFit.lua does the same: change both. points: the arm's mesh in the hand's axes; edges: pairs"""
    first, second = points[edges].transpose(1, 0, 2)

    def cut(height):
        through = (first[:, 2] > height) != (second[:, 2] > height)
        start, end = first[through], second[through]
        return (start + (end - start) * ((height - start[:, 2]) / (end[:, 2] - start[:, 2]))[:, None])[:, :2]
    plain = (0.0, 0.0, 0.0, 1.0)
    if not len(edges):
        return plain
    lowest = points[:, 2].min()
    cuts = [(height, section, numpy.ptp(section, axis=0)) for height in lowest + 0.001 + 0.02 * numpy.arange(50) for section in (cut(height),) if len(section) > 2]
    if not cuts:
        return plain
    # a point or a loose bit below the wrist is not the end: that is where the arm has half its width
    half = numpy.max([wide for _height, _section, wide in cuts], axis=0) / 2
    end = next((height for height, _section, wide in cuts if (wide >= half).all()), cuts[0][0])
    wrist = cut(end + SUNK)   # where the fingers stand in it
    if len(wrist) < 3:
        return plain
    middle, whole = float(wrist[:, 0].min() + wrist[:, 0].max()) / 2, float(numpy.ptp(wrist, axis=0).min())
    front = float(wrist[:, 1].max())
    x, y, size = middle, front - whole / 2, whole
    ways = [(step, aside) for step in range(21) for aside in range(11)]   # as large as goes in, then as little to the palm as goes
    walls, walls_of = [], None
    for step, aside in ways:
        large = whole * (1 - 0.02 * step)
        if walls_of != step:
            walls, walls_of = [section for section in (cut(end + SUNK + up / 10 * large) for up in range(10)) if len(section) > 2], step
        at = middle - 0.02 * aside * large
        thumbs = [_reach(section, 1, at + (THUMB_AT.x + way) * large) for section in walls for way in (-0.14, 0.14)]
        if None in thumbs:
            continue
        back = min(front - large / 2, min(thumbs) - THUMB_IN * large)
        rows = [_reach(section, 0, back + way * large) for section in walls for way in (-ROW_WIDE, ROW_WIDE)]
        if None not in rows and min(rows) - ROW_OUT * large >= at - 0.01:
            x, y, size = at, back, large
            break
    if max(abs(x), abs(y), abs(end)) <= SAME and abs(size - 1) <= SAME * 2:
        return plain
    return x, y, float(end), size


def _seat(obj, side, space, mesh):
    """The hand's axes on the end of the arm's own mesh, and how large the hand is against one for a block. A plain arm
    gives space itself."""
    if mesh is None:
        return space, 1.0
    points = numpy.empty(len(mesh.data.vertices) * 3)
    mesh.data.vertices.foreach_get("co", points)
    to_hand = numpy.array(_to_hand(obj, side, space, mesh))
    edges = numpy.empty(len(mesh.data.edges) * 2, dtype=numpy.int32)
    mesh.data.edges.foreach_get("vertices", edges)
    *offset, size = fit(points.reshape(-1, 3) @ to_hand[:3, :3].T + to_hand[:3, 3], edges.reshape(-1, 2))
    if not any(offset) and size == 1:
        return space, 1.0
    return space @ Matrix.Translation(offset) @ Matrix.Diagonal((size, size, size, 1)), size


def _arm_look(obj, side, space, mesh):
    """How the arm's end looks: (material, its collection, {uv map: point}, {colour attribute: (kind, domain, colour)}).
    A hand wears the arm's own material, with every face on that one spot, so it goes with a shirt or a skin."""
    if mesh is None:
        return None, None, {}, {}
    data, to_hand = mesh.data, _to_hand(obj, side, space, mesh)
    end = min(data.polygons, key=lambda face: round((to_hand @ face.center).z, 3) - face.area * 1e-6)
    loops = list(end.loop_indices)
    spots = {layer.name: sum((layer.data[loop].uv for loop in loops), Vector((0, 0))) / len(loops) for layer in data.uv_layers}
    shades = {}
    for layer in data.color_attributes:
        rows = [layer.data[index].color[:] for index in (loops if layer.domain == 'CORNER' else end.vertices)]
        shades[layer.name] = (layer.data_type, layer.domain, [sum(row[channel] for row in rows) / len(rows) for channel in range(4)])
    material = data.materials[end.material_index] if end.material_index < len(data.materials) else None
    return material, mesh.users_collection[0] if mesh.users_collection else None, spots, shades


def _plain():
    material = bpy.data.materials.get(PLAIN)
    if material is None:
        material = bpy.data.materials.new(PLAIN)
        material.diffuse_color = (0.8, 0.8, 0.8, 1.0)
    return material


def _dress(data, look):
    """A piece's mesh gets an arm's look (_arm_look)."""
    material, _collection, spots, shades = look
    data.materials.clear()
    data.materials.append(material or _plain())
    for layer, spot in spots.items():
        (data.uv_layers.get(layer) or data.uv_layers.new(name=layer)).data.foreach_set("uv", [*spot] * len(data.loops))
    for layer, (kind, domain, colour) in shades.items():
        for item in (data.color_attributes.get(layer) or data.color_attributes.new(layer, kind, domain)).data:
            item.color = colour


def _add_mesh(obj, name, shape, place, look, size, mirror):
    """One piece, held by its bone as the rig's own parts are. place: the piece seen from its bone."""
    collection = look[1]
    if mirror:
        bmesh.ops.scale(shape, vec=(-1, 1, 1), verts=shape.verts)
        bmesh.ops.reverse_faces(shape, faces=shape.faces)
    bmesh.ops.scale(shape, vec=(size, size, size), verts=shape.verts)
    data = bpy.data.meshes.new(name)
    shape.to_mesh(data)
    _dress(data, look)
    piece = bpy.data.objects.new(name, data)
    piece[HAND] = 1
    (collection or (obj.users_collection or [bpy.context.scene.collection])[0]).objects.link(piece)
    piece.matrix_basis = place
    hold = piece.constraints.new('CHILD_OF')
    hold.target, hold.subtarget = obj, name
    hold.set_inverse_pending, hold.inverse_matrix = False, Matrix.Identity(4)
    return piece


def _follow(obj, bone, axis, expression, path="rotation_euler", **sources):
    """A joint's turn round one axis (or its slide) from its controls. sources: name -> (control, channel)"""
    driver = obj.pose.bones[bone].driver_add(path, axis).driver
    driver.type = 'SCRIPTED'
    for name, (control, channel) in sources.items():
        variable = driver.variables.new()
        variable.name, variable.type = name, 'TRANSFORMS'
        target = variable.targets[0]
        target.id, target.bone_target, target.transform_type, target.transform_space, target.rotation_mode = obj, control, channel, 'LOCAL_SPACE', 'XYZ'
    driver.expression = expression


def _turned(*names):
    """These turns added up. Blender reads a turn as -180 to 180: past a fist it would come out as wide open, so it goes on to 260."""
    return " + ".join("(%s if %s > -1.75 else %s + 6.2832)" % (name, name, name) for name in names)


def _between(expression, low, high):
    return "min(max(%s, %.4f), %.4f)" % (expression, math.radians(low), math.radians(high))


def _drive(obj, side, size, space):
    cuff = control_name(WHOLE, side)
    bend, out = MOVE / size, "(1 + y * %.5f" % (1 / size)
    pull, takes_pose = {"y": (cuff, 'LOC_Y')}, "min(max(%s - %.2f) * %.4f, 0), 1)" % (out, UNFOLDS, 1 / (1 - UNFOLDS))

    def turn(bone, axis, expression, **sources):
        _follow(obj, bone, axis, "(%s) * %s" % (expression, takes_pose), **sources, **pull)

    def slides(joint, *ways):
        turned = obj.data.bones[joint].matrix_local.to_3x3().inverted() @ space.to_3x3()
        ways = [(turned @ Vector(slide), start, lasts) for slide, start, lasts in ways]
        for axis in range(3):
            parts = ["(1 - %s) * %.6f" % (still(start, lasts), way[axis]) for way, start, lasts in ways if abs(way[axis]) > 1e-5 * size]
            if parts:
                _follow(obj, joint, axis, " + ".join(parts), "location", **pull)

    def still(start, lasts):
        """0 until start, 1 once it is there"""
        return "min(max(%s - %.2f) * %.4f, 0), 1)" % (out, start, 1 / lasts)
    for finger, (slide, start) in SLIDES.items():
        slides(bone_name(finger, 0, side), (slide, start, SLIDING))
    slides(bone_name("Thumb", 0, side), THUMB_DOWN, THUMB_ASIDE)
    past = "min(max(y * %.5f, 0), %.2f)" % (1 / size, PAST)
    for finger, (full, further, share) in CLOSES.items():
        own = control_name(finger, side)
        first, second, third = (bone_name(finger, number, side) for number in range(3))
        turn(first, 0, _between("(f + h) * %.4f" % bend, BACK, FORWARD), f=(own, 'LOC_Z'), h=(cuff, 'LOC_Z'))
        turn(first, 2, _between("f + h * %.2f" % share, -30, 30), f=(own, 'ROT_Z'), h=(cuff, 'ROT_Z'))
        for joint, more in ((second, 1.0), (third, further)):
            _follow(obj, joint, 0, "%s * %.2f * (%s + %s * %.1f) - %s * %.1f" % (_between(_turned("f", "h"), -25, full), more, takes_pose, past, TIGHTER, past, OPENER),
                    f=(own, 'ROT_X'), h=(cuff, 'ROT_X'), **pull)
    own, closed = control_name("Thumb", side), _between(_turned("h"), 0, FULL)
    inward, across, tip = (part / FULL for part in THUMB_CLOSES)
    side_way = 1.0 if side == "R" else -1.0   # a turn round Z is the other way on the mirrored hand
    takes_pose = still(*THUMB_FOLD[1:])
    obj.pose.bones[bone_name("Thumb", 0, side)].rotation_mode = 'YXZ'   # its twist comes before the rest
    _follow(obj, bone_name("Thumb", 0, side), 1, "(1 - %s) * %.4f" % (takes_pose, math.radians(TWIST) * side_way), **pull)
    _follow(obj, bone_name("Thumb", 0, side), 0, "(f + %s * %.4f - %.4f) * %s + %.4f" % (closed, inward, math.radians(THUMB_FOLD[0]), takes_pose, math.radians(THUMB_FOLD[0])),
            f=(own, 'ROT_X'), h=(cuff, 'ROT_X'), **pull)
    turn(bone_name("Thumb", 0, side), 2, "f + %s * %.4f" % (closed, across * side_way), f=(own, 'ROT_Z'), h=(cuff, 'ROT_X'))
    turn(bone_name("Thumb", 1, side), 0, "%s + %s * %.4f" % (_between("f * %.4f" % bend, -60, 90), closed, tip), f=(own, 'LOC_Z'), h=(cuff, 'ROT_X'))


def _band(pose_bone, side, middle, turn, sizes, follows=None):
    """The shape you click: a coloured band round a finger, or round the arm's end. sizes: across its X and Z"""
    pose_bone.custom_shape = controls.widget("square")
    pose_bone.use_custom_shape_bone_size, pose_bone.custom_shape_wire_width = False, 3.0
    pose_bone.custom_shape_scale_xyz, pose_bone.custom_shape_translation, pose_bone.custom_shape_rotation_euler = (sizes[0], 1.0, sizes[1]), middle, turn.to_euler()
    pose_bone.custom_shape_transform = follows
    pose_bone.color.palette = controls.COLORS[side]
    pose_bone.rotation_mode = 'XYZ'
    pose_bone.lock_location, pose_bone.lock_rotation, pose_bone.lock_scale = (True, True, False), (False, True, False), (True, True, True)


def _edit(obj):
    """Into Edit Mode, or an error before anything has changed."""
    if obj.library is not None or obj.data.library is not None or obj.override_library is not None:
        raise RuntimeError("%s is linked from another file. Make it local first" % obj.name)
    twin = next((other for other in bpy.data.objects if other != obj and other.data == obj.data), None)
    if twin is not None:
        raise RuntimeError("%s and %s share their bones. Object > Relations > Make Single User > Object & Data first" % (obj.name, twin.name))
    try:
        controls.set_mode(obj, 'EDIT')
    except RuntimeError:
        raise RuntimeError("%s can't be edited: show it in the viewport first" % obj.name) from None


def add(obj):
    """Hands on both arms. -> how many pieces they are made of"""
    arm, size, rest = obj.data, controls.stud(obj), frames()
    taken = [name for side in ARMS for name in [*(control_name(finger, side) for finger in CONTROLS), *(bone_name(finger, number, side) for finger, number in rest)]
             if name in arm.bones]
    if taken:
        raise RuntimeError("This rig already has a bone called %s" % taken[0])
    bpy.context.view_layer.update()
    arms = {side: _arm_mesh(obj, side) for side in ARMS}
    seats = {side: _seat(obj, side, _hand_space(obj, side), mesh) for side, mesh in arms.items()}
    spaces = {side: space for side, (space, _fits) in seats.items()}
    looks = {side: _arm_look(obj, side, spaces[side], mesh) for side, mesh in arms.items()}
    _edit(obj)
    mirrored = arm.use_mirror_x
    arm.use_mirror_x = False   # (it would make every bone twice)

    def new(name, head, along, look, parent):
        bone = arm.edit_bones.new(name)
        bone.head, bone.tail = head, head + along
        bone.align_roll(look)
        bone.parent, bone.use_deform = parent, False
        bone[FLAG] = bone[HAND] = 1
        return bone
    for side, space in spaces.items():
        holder, turned = arm.edit_bones[ARMS[side]], space.to_3x3()
        new(control_name(WHOLE, side), space.translation, turned @ Vector((0, 0, -0.3)), turned @ Vector((-1, 0, 0)), holder)
        for (finger, number), (_place, joint, along, look) in rest.items():
            row = (space @ joint, turned @ along, turned @ look)
            parent = arm.edit_bones[bone_name(finger, number - 1, side)] if number else holder
            new(bone_name(finger, number, side), *row, parent)
            if not number:
                new(control_name(finger, side), *row, holder)
    arm.use_mirror_x = mirrored
    controls.set_mode(obj, 'POSE')
    arm.show_names = arm.show_axes = False   # (as controls.build does: on for imported rigs, only noise on a hand)

    shown, hidden = controls._collection(arm, SHOWN, True), controls._collection(arm, HIDDEN, False)
    count = 0
    for side, space in spaces.items():
        for finger in CONTROLS:
            shown.assign(arm.bones[control_name(finger, side)])
        cuff, large = obj.pose.bones[control_name(WHOLE, side)], size * seats[side][1]
        _band(cuff, side, Vector((0, -0.10 * large, 0)), Matrix.Identity(3), (1.1 * large, 1.1 * large))
        flip = Matrix.Diagonal((-1, 1, 1, 1)) if side == "L" else Matrix.Identity(4)
        for (finger, number), shape in _pieces().items():
            name = bone_name(finger, number, side)
            hidden.assign(arm.bones[name])
            obj.pose.bones[name].rotation_mode = 'XYZ'
            place = arm.bones[name].matrix_local.inverted() @ space @ rest[finger, number][0] @ flip   # (two mirrors: a plain turn)
            turn = place.to_3x3().normalized().to_4x4()
            turn.translation = place.translation
            _add_mesh(obj, name, shape, turn, looks[side], large, side == "L")
            shape.free()
            count += 1
            if not number:
                wide, thick = (FINGERS[finger][2:] if finger in FINGERS else (THUMB_WIDE, THUMB_THICK))
                length = (FINGERS[finger][1] if finger in FINGERS else THUMB)[0]
                # the band's own axis is Y, a piece runs along -Z
                _band(obj.pose.bones[control_name(finger, side)], side, turn @ Vector((0, 0, -0.55 * length * large)), (turn @ _turn(90, 'X')).to_3x3(),
                      ((thick + 0.045) * large, (wide + 0.024) * large), obj.pose.bones[name])
        _drive(obj, side, size, space)
        cuff.lock_location[1] = False
    bpy.context.view_layer.update()
    return count


def pieces_of(obj):
    return [piece for piece in bpy.data.objects if piece.get(HAND) and any(getattr(hold, "target", None) == obj for hold in piece.constraints)]


def _side_pieces(obj, side):
    start = "Left" if side == "L" else "Right"
    return [piece for piece in pieces_of(obj) if next(hold.subtarget for hold in piece.constraints if getattr(hold, "target", None) == obj).startswith(start)]


def color_of(obj, side):
    """The colour a hand was given (as on the screen, 0..1), or None: it looks like its arm"""
    piece = next(iter(_side_pieces(obj, side)), None)
    return tuple(piece[COLOR]) if piece is not None and COLOR in piece else None


def paint(obj, side, color=None):
    """One hand in a colour of its own; without one, back to what its arm looks like."""
    pieces = _side_pieces(obj, side)
    if not pieces:
        return
    if color is None:
        look = _arm_look(obj, side, _hand_space(obj, side), _arm_mesh(obj, side))
        for piece in pieces:
            _dress(piece.data, look)
            if COLOR in piece:
                del piece[COLOR]
        return
    material = pieces[0].data.materials[0] if COLOR in pieces[0] and pieces[0].data.materials else None
    if material is None or HAND not in material:
        material = bpy.data.materials.new("%s %s %s" % (PLAIN, side, obj.name))
        material[HAND] = 1
        if material.node_tree is None:
            material.use_nodes = True
    linear = (*Color(color[:3]).from_srgb_to_scene_linear(), 1.0)
    material.diffuse_color = linear
    node = next((node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED'), None)
    if node is not None:
        node.inputs["Base Color"].default_value = linear
    for piece in pieces:
        piece[COLOR] = [float(value) for value in color[:3]]
        data = piece.data
        if len(data.materials) != 1 or data.materials[0] != material:
            data.materials.clear()
            data.materials.append(material)
        for layer in data.color_attributes:   # (a view that shows those)
            for item in layer.data:
                item.color = linear


def wear_again(obj):
    """The arms look different now: hands without a colour of their own follow."""
    if has_hands(obj):
        for side in ARMS:
            if color_of(obj, side) is None:
                paint(obj, side)


def strip(obj):
    """The bones of the hands off. -> their names"""
    arm = obj.data
    names = {bone.name for bone in arm.bones if bone.get(HAND)}
    if names:
        _edit(obj)
        for name in names:
            arm.edit_bones.remove(arm.edit_bones[name])
        for driver in list(obj.animation_data.drivers) if obj.animation_data is not None else []:
            if curves.bone_of(driver) in names:
                obj.animation_data.drivers.remove(driver)
        controls.set_mode(obj, 'POSE')
    return names


def remove(obj):
    """The hands, their controls and what was keyed on them."""
    arm = obj.data
    shown = [rig for rig in layers.untouched() if rig == obj]
    _edit(obj)
    for piece in pieces_of(obj):
        data = piece.data
        bpy.data.objects.remove(piece)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
    names = strip(obj)
    for action, slot in to_r15.actions_of(obj, names):
        for bag in switching._bags(action):
            if bag.slot_handle != slot:
                continue
            for fcurve in [fcurve for fcurve in bag.fcurves if curves.bone_of(fcurve) in names]:
                bag.fcurves.remove(fcurve)
            for group in [group for group in bag.groups if group.name in names and not len(group.channels)]:
                bag.groups.remove(group)
        layers.forget_bones(action, names)
    layers.shown_again(shown)
    for name in (SHOWN, HIDDEN):
        collection = arm.collections_all.get(name)
        if collection is not None and not len(collection.bones) and not len(collection.children):
            arm.collections.remove(collection)


# ---------------------------------------------------------------- posing them

def _sides(context):
    side = context.window_manager.rigkit_hand_side
    return tuple(ARMS) if side == 'BOTH' else (side,)


def _values(obj, name):
    """{(channel, index): its value}, only the channels a hand's control has."""
    pose_bone, values = obj.pose.bones[name], {}
    for path, index in switching._channels(pose_bone):
        locked = pose_bone.lock_location if path == "location" else pose_bone.lock_rotation if path == "rotation_euler" else ()
        if not (index < len(locked) and locked[index]):
            values[path, index] = getattr(pose_bone, path)[index]
    return values


def _key(obj, side, before, frame):
    """Key the controls in before ({name: its _values until now}), if anything of this hand is animated or auto keying is on.
    One that had no keys was the same on every frame: it keeps that on the hand's other keys. -> how many"""
    found = {(name, *channel): fcurve for name in (control_name(finger, side) for finger in CONTROLS) for channel, fcurve in pins._curves_of(obj, name).items()}
    if not found and not bpy.context.scene.tool_settings.use_keyframe_insert_auto:
        return 0
    slide = (control_name(WHOLE, side), "location", 1)   # where the hand comes out is no pose: that has keys of its own
    frames = sorted({round(key.co.x) for channel, fcurve in found.items() if channel != slide for key in fcurve.keyframe_points})
    for name, was in before.items():
        had = pins._curves_of(obj, name)
        for (path, index), value in _values(obj, name).items():
            if (name, path, index) == slide and abs(value - was[path, index]) < 1e-6:
                continue
            fcurve = curves.ensure_fcurve(obj, obj.pose.bones[name].path_from_id(path), index, name)
            if (path, index) not in had:
                for other in frames:
                    if other != frame:
                        fcurve.keyframe_points.insert(other, was[path, index], options={'FAST'})
                fcurve.update()
            posing._set_key(fcurve, frame, value)
    return len(before)


def _set(obj, finger, side, close=0.0, sideways=0.0, bend=0.0):
    """A control at these degrees from relaxed. sideways: a finger goes to the thumb's side, the thumb goes across the palm"""
    pose_bone = obj.pose.bones[control_name(finger, side)]
    way = (1.0 if finger == "Thumb" else -1.0) * (1.0 if side == "R" else -1.0)
    turn = Matrix.Rotation(math.radians(sideways * way), 3, 'Z') @ Matrix.Rotation(math.radians(close), 3, 'X')
    pose_bone.location = (0.0, pose_bone.location[1], math.radians(bend) / MOVE * controls.stud(obj))   # (Y: a cuff keeps how far out the hand is)
    if pose_bone.rotation_mode == 'QUATERNION':
        pose_bone.rotation_quaternion = turn.to_quaternion()
    elif pose_bone.rotation_mode == 'AXIS_ANGLE':
        axis, angle = turn.to_quaternion().to_axis_angle()
        pose_bone.rotation_axis_angle = (angle, *axis)
    else:
        pose_bone.rotation_euler = turn.to_euler(pose_bone.rotation_mode)


def pose(obj, name, sides, frame):
    """A ready pose. The cuff's turns go back to zero, so it closes and spreads from there. -> how many controls got a key"""
    before = {side: {control_name(finger, side): _values(obj, control_name(finger, side)) for finger in CONTROLS} for side in sides}
    for side in sides:
        for finger in CONTROLS:
            _set(obj, finger, side, *POSES[name].get(finger, (0, 0, 0)))
    keyed = sum(_key(obj, side, before[side], frame) for side in sides)   # (before an update: that would play the keys over the pose)
    bpy.context.view_layer.update()
    return keyed


def cuff(obj, side):
    """(how closed, 0 to 1; how spread, in degrees) the cuff has the hand."""
    turn = obj.pose.bones[control_name(WHOLE, side)].matrix_basis.to_euler('XYZ')
    return math.degrees(turn.x) / FULL, math.degrees(turn.z) * (-1.0 if side == "R" else 1.0)


def set_cuff(obj, side, closed, spread, frame):
    name = control_name(WHOLE, side)
    before, kept = {name: _values(obj, name)}, obj.pose.bones[name].location[2]
    _set(obj, WHOLE, side, closed * FULL, spread)
    obj.pose.bones[name].location[2] = kept
    _key(obj, side, before, frame)


def out_of(obj, side):
    """How far out of the arm the hand is, 0 to 1."""
    return max(0.0, min(1.0, 1.0 + obj.pose.bones[control_name(WHOLE, side)].location[1] / controls.stud(obj)))


def set_out(obj, side, out, frame):
    name = control_name(WHOLE, side)
    before = {name: _values(obj, name)}
    obj.pose.bones[name].location[1] = (out - 1.0) * controls.stud(obj)
    _key(obj, side, before, frame)


def grow(obj, side, out, frame, length):
    """Key the hand coming out of the arm (or going in) from this frame on, on the cuff's slide alone: two keys, and one in
    between where it goes a little past on its way out. Before the first one it is the other way round, so a hand can turn
    up halfway an animation. -> False if it already is there"""
    pose_bone, size = obj.pose.bones[control_name(WHOLE, side)], controls.stud(obj)
    ends = (-size, 0.0) if out else (0.0, -size)
    fcurve = curves.ensure_fcurve(obj, pose_bone.path_from_id("location"), 1, pose_bone.name)
    start, end = ends[0], frame + length

    def there(value):
        return abs(min(value, 0.0) - ends[1]) < 0.01 * size
    if len(fcurve.keyframe_points):
        start = min(0.0, max(-size, fcurve.evaluate(frame)))
        if there(start):
            earlier = [key.co.x for key in fcurve.keyframe_points if key.co.x < frame + 0.01]
            if any(not there(key.co.y) for key in fcurve.keyframe_points if key.co.x in earlier):
                return False
            for x in earlier:   # it was there all along: from now on it only is from here
                fcurve.keyframe_points.remove(next(key for key in fcurve.keyframe_points if key.co.x == x))
            start = ends[0]
        else:
            curves.split(fcurve, frame)
        ahead = [(key.co.x, key.co.y) for key in sorted(fcurve.keyframe_points, key=lambda key: key.co.x) if key.co.x > frame - 0.01]
        gone = [x for x, _value in ahead if x < end + 0.01]   # what is in the way
        for x, value in ahead[len(gone):]:   # and the same move, had it been keyed later
            if there(value):
                break
            gone.append(x)
        for x in gone:
            fcurve.keyframe_points.remove(next(key for key in fcurve.keyframe_points if abs(key.co.x - x) < 0.001))
    rows = [(frame, start), (end, ends[1])]
    if out and length > 3:
        rows.insert(1, (frame + round(length * 0.7), PAST * size))
    for at, value in rows:
        fcurve.keyframe_points.insert(at, value, options={'FAST'})
    fcurve.update()
    found = [next(key for key in fcurve.keyframe_points if abs(key.co.x - at) < 0.01) for at, _value in rows]
    quick, soft = (0.12, 0.45) if out else (0.6, 0.2)   # out: off at once, soft where it lands; in: the other way round
    for number, (key, (at, value)) in enumerate(zip(found, rows)):   # all of them flat
        before = at - rows[number - 1][0] if number else length
        after = rows[number + 1][0] - at if number + 1 < len(rows) else length
        key.interpolation = 'BEZIER'
        key.handle_left_type = key.handle_right_type = 'FREE'
        key.handle_left, key.handle_right = (at - before * (soft if number == 1 else 0.4 if number else 0.3), value), (at + after * (0.4 if number else quick), value)
    fcurve.update()
    return True


def _length(context):
    """Over how many frames: what the card says, or four tenths of a second."""
    return context.window_manager.rigkit_hand_frames or max(2, round(curves.scene_fps(context.scene) * 0.4))


class _HandOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return has_hands(lead(context))


class RIGKIT_OT_hands_add(_HandOp, bpy.types.Operator):
    """Put blocky hands on the ends of this R6 rig's arms, with controls to animate the fingers"""
    bl_idname = "rig_kit.hands_add"
    bl_label = "Add Hands"

    @classmethod
    def poll(cls, context):
        obj = lead(context)
        return obj is not None and not has_hands(obj)

    def execute(self, context):
        obj = lead(context)
        try:
            add(obj)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "Hands on %s" % obj.name)
        return {'FINISHED'}


class RIGKIT_OT_hands_remove(_HandOp, bpy.types.Operator):
    """Take the hands off again, with their controls and the keys on them. The rest of the animation stays"""
    bl_idname = "rig_kit.hands_remove"
    bl_label = "Remove Hands"

    def execute(self, context):
        obj = lead(context)
        try:
            remove(obj)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "%s has its own arms again" % obj.name)
        return {'FINISHED'}


class RIGKIT_OT_hands_pose(_HandOp, bpy.types.Operator):
    """Put the fingers in this pose. On an animated hand, or with auto keying on, it is keyed"""
    bl_idname = "rig_kit.hands_pose"
    bl_label = "Hand Pose"

    name: bpy.props.EnumProperty(items=[(name, name, "") for name in POSES])

    def execute(self, context):
        obj, sides = lead(context), _sides(context)
        keyed = pose(obj, self.name, sides, context.scene.frame_current)
        self.report({'INFO'}, "%s%s" % (self.name, ", keyed" if keyed else ""))
        return {'FINISHED'}


class RIGKIT_OT_hands_grow(_HandOp, bpy.types.Operator):
    """Key the hands coming out of the arms, from this frame on. Before it the arms are plain blocks"""
    bl_idname = "rig_kit.hands_grow"
    bl_label = "Grow Hands"

    back: bpy.props.BoolProperty(name="Back in", options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return "Key the hands going back into the arms, from this frame on" if properties.back else cls.__doc__

    def execute(self, context):
        obj, scene, length = lead(context), context.scene, _length(context)
        if obj.animation_data is not None and obj.animation_data.use_tweak_mode:
            self.report({'ERROR'}, "%s is in the NLA's tweak mode. Leave it first (Tab in the NLA editor)" % obj.name)
            return {'CANCELLED'}
        done = [grow(obj, side, not self.back, scene.frame_current, length) for side in _sides(context)]
        if not any(done):
            self.report({'WARNING'}, "Already %s on this frame. Go to where it should start" % ("in the arm" if self.back else "out"))
            return {'CANCELLED'}
        scene.frame_set(scene.frame_current)
        self.report({'INFO'}, "%s, frames %d to %d" % ("Back into the arm" if self.back else "Out of the arm", scene.frame_current, scene.frame_current + length))
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel

class RIGKIT_OT_hands_color(bpy.types.Operator):
    """Give the hands a colour of their own. It goes to Studio with the animation"""
    bl_idname = "rig_kit.hands_color"
    bl_label = "Hand Colour"
    bl_options = {'REGISTER', 'UNDO'}

    like_arm: bpy.props.BoolProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return has_hands(lead(context))

    @classmethod
    def description(cls, context, properties):
        return "Back to what the arm looks like" if properties.like_arm else cls.__doc__

    def invoke(self, context, event):
        if self.like_arm:
            return self.execute(context)
        obj = lead(context)
        _picking[0] = True
        try:
            context.window_manager.rigkit_hand_color = color_of(obj, _sides(context)[-1]) or shown_color(obj, _sides(context)[-1])
        finally:
            _picking[0] = False
        return context.window_manager.invoke_popup(self, width=220)

    def draw(self, context):
        self.layout.template_color_picker(context.window_manager, "rigkit_hand_color", value_slider=True)
        self.layout.prop(context.window_manager, "rigkit_hand_color", text="")

    def execute(self, context):
        if self.like_arm:
            for side in _sides(context):
                paint(lead(context), side)
            hud.tag_redraw()
        return {'FINISHED'}


_picking = [False]


def _picked_color(self, context):
    obj = lead(context)
    if _picking[0] or not has_hands(obj):
        return
    for side in _sides(context):
        paint(obj, side, self.rigkit_hand_color)
    shared.undo_later("Hand colour")
    hud.tag_redraw()


def shown_color(obj, side):
    """What a hand looks like now, as one colour: where the picker starts"""
    piece = next(iter(_side_pieces(obj, side)), None)
    material = piece.data.materials[0] if piece is not None and piece.data.materials else None
    if material is None:
        return 0.8, 0.8, 0.8
    node = next((node for node in material.node_tree.nodes if node.type == 'TEX_IMAGE' and node.image is not None and len(node.image.pixels)), None) if material.node_tree is not None else None
    if node is not None and piece.data.uv_layers.active is not None:
        image, spot = node.image, piece.data.uv_layers.active.data[0].uv
        wide, high = image.size
        at = (min(int(spot.y % 1 * high), high - 1) * wide + min(int(spot.x % 1 * wide), wide - 1)) * image.channels
        if image.channels >= 3:
            return tuple(image.pixels[at:at + 3])
    if len(piece.data.color_attributes):
        return tuple(piece.data.color_attributes[0].data[0].color_srgb[:3])
    return tuple(Color(material.diffuse_color[:3]).from_scene_linear_to_srgb())


def _step(closed=0.0, spread=0.0):
    """A stepper's click or drag on the cuff."""
    context = bpy.context
    obj = lead(context)
    if not has_hands(obj):
        return
    for side in _sides(context):
        closed_now, spread_now = cuff(obj, side)
        set_cuff(obj, side, max(-0.3, min(1.0, closed_now + closed)), max(-25.0, min(25.0, spread_now + spread)), context.scene.frame_current)
    shared.undo_later("Hand")
    hud.tag_redraw()


def _step_out(step):
    context = bpy.context
    obj = lead(context)
    if not has_hands(obj):
        return
    for side in _sides(context):
        set_out(obj, side, max(0.0, min(1.0, out_of(obj, side) + step * 0.05)), context.scene.frame_current)
    shared.undo_later("Hand")
    hud.tag_redraw()


def _step_frames(step):
    context = bpy.context
    context.window_manager.rigkit_hand_frames = max(1, min(240, _length(context) + step))
    hud.tag_redraw()


def _show(obj):
    collection = obj.data.collections_all.get(SHOWN)
    if collection is not None:
        collection.is_visible = not collection.is_visible
    hud.tag_redraw()


def build(builder, context):
    wm, obj = context.window_manager, lead(context)
    if obj is None:
        builder.text("Select an R6 rig to give it hands." if rig_of(context) is None else "Hands go on an R6 rig. This one isn't.", color="text")
        return
    if not has_hands(obj):
        builder.block("Hands", 330.0)
        builder.buttons([("hands:add", "Add hands", ("op", "rig_kit.hands_add", {}), {"style": "primary"})])
        builder.text("Four blocky fingers and a thumb on each arm.")
        builder.text("They wear the arm's own colour or shirt.")
        return
    builder.block("Ready poses", 250.0)
    names = list(POSES)
    for row in (names[:3], names[3:]):
        builder.buttons([("hands:" + name.lower(), name, ("op", "rig_kit.hands_pose", {"name": name}), {}) for name in row], cols=3)
    builder.segmented("hands:side", (('L', "Left"), ('BOTH', "Both"), ('R', "Right")), wm.rigkit_hand_side,
                      lambda value: setattr(wm, "rigkit_hand_side", value))
    closed, spread = cuff(obj, _sides(context)[-1])
    builder.block("Whole hand", 190.0)
    builder.steppers([("hands:close", "Close", "%d%%" % round(closed * 100), lambda step: _step(closed=step * 0.05))])
    builder.steppers([("hands:spread", "Spread", "%d°" % round(spread), lambda step: _step(spread=step * 1.0))])
    builder.switch("hands:show", "Show the bands", obj.data.collections_all[SHOWN].is_visible if SHOWN in obj.data.collections_all else True, lambda: _show(obj))
    builder.block("Out of the arm", 250.0)
    builder.buttons([("hands:grow", "Grow out", ("op", "rig_kit.hands_grow", {}), {}), ("hands:back", "Pull in", ("op", "rig_kit.hands_grow", {"back": True}), {})], cols=2)
    builder.steppers([("hands:frames", "Over", "%d frames" % _length(context), _step_frames)])
    builder.steppers([("hands:out", "Out", "%d%%" % round(out_of(obj, _sides(context)[-1]) * 100), _step_out)])
    builder.block("Colour", 190.0)
    own = any(color_of(obj, side) is not None for side in _sides(context))
    builder.buttons([("hands:color", "Pick a colour…", ("op", "rig_kit.hands_color", {}), {}),
                     ("hands:like_arm", "Like the arm", ("op", "rig_kit.hands_color", {"like_arm": True}), {} if own else {"disabled": True})])
    builder.block("Each finger", 330.0)
    builder.text("Turn its band (R X X): it closes. R Z Z: sideways.")
    builder.text("Move it (G Z Z): it bends at the arm. The thumb: its tip.")
    builder.text("The big band up the arm (G Y Y): the hand goes in.")
    builder.buttons([("hands:remove", "Remove hands", ("op", "rig_kit.hands_remove", {}), {})])
    builder.note("They go to Studio with the animation, on an R6 rig. An FBX leaves them out.")


CLASSES = (RIGKIT_OT_hands_add, RIGKIT_OT_hands_remove, RIGKIT_OT_hands_pose, RIGKIT_OT_hands_grow, RIGKIT_OT_hands_color)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rigkit_hand_side = bpy.props.EnumProperty(name="Which hand", items=[('L', "Left", ""), ('BOTH', "Both", ""), ('R', "Right", "")], default='BOTH')
    bpy.types.WindowManager.rigkit_hand_frames = bpy.props.IntProperty(name="Over how many frames the hands come out", default=0, min=0)   # 0: four tenths of a second
    bpy.types.WindowManager.rigkit_hand_color = bpy.props.FloatVectorProperty(name="Hand colour", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0, default=(0.8, 0.8, 0.8), update=_picked_color, options={'SKIP_SAVE'})
    hud.add_panel("hands", "Hands", "Hands", dock_icons.POSE, build, order=48)


def unregister():
    hud.remove_panel("hands")
    for prop in ("rigkit_hand_side", "rigkit_hand_frames", "rigkit_hand_color"):
        if hasattr(bpy.types.WindowManager, prop):
            delattr(bpy.types.WindowManager, prop)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
