# SPDX-License-Identifier: GPL-3.0-or-later
"""The finger hands' animation, for Studio: it goes along with the body's, on channels with Roblox's own joint names.

The bands and the drivers stay in Blender; what goes out is how each of the 28 joints stands. In Studio a hand at rest is
inside its arm: an arm is a plain block until an animation that has fingers plays, and a hand comes out and goes back by
itself as that fades in and out. So a pose is sent from there (tucked), not from the relaxed hand that is zero here.
The body's keys are left as they are. The fingers get keys of their own, as few as follow the drivers' curve closely.
"""
import math

import bpy
import numpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import controls, curves, hands, rigs
from .export_place import _basis_reader

TURN, SLIDE = math.radians(1.5), 0.012   # how far the lines between the keys may be off, in radians and studs


JOINTS = tuple(hands.bone_name(finger, number, side) for side in hands.ARMS for finger, number in hands.frames())


def _formulas(obj):
    """[(joint, its channel, axis, the driver's own sum, {name: (control, channel)})]"""
    found = []
    for fcurve in obj.animation_data.drivers:
        joint = curves.bone_of(fcurve)
        if joint in JOINTS and not fcurve.mute:
            sources = {variable.name: (variable.targets[0].bone_target, variable.targets[0].transform_type) for variable in fcurve.driver.variables}
            found.append((joint, fcurve.data_path.rsplit(".", 1)[1], fcurve.array_index, compile(fcurve.driver.expression, joint, "eval"), sources))
    return found


def _stand(obj, formulas, bases):
    """{joint: how it stands} with the controls at these matrices, in studs"""
    size, modes = controls.stud(obj), {name: obj.pose.bones[name].rotation_mode for name in JOINTS}
    turns = {name: basis.to_euler('XYZ') for name, basis in bases.items()}
    values = {name: {"location": [0.0] * 3, "rotation_euler": [0.0] * 3} for name in modes}
    for joint, path, axis, formula, sources in formulas:
        given = {name: (bases[control].translation if channel[:3] == "LOC" else turns[control])["XYZ".index(channel[-1])] for name, (control, channel) in sources.items()}
        values[joint][path][axis] = eval(formula, {"__builtins__": {}, "min": min, "max": max}, given)
    return {name: Matrix.LocRotScale(Vector(value["location"]) / size, Euler(value["rotation_euler"], modes[name]), None) for name, value in values.items()}


def tucked(obj):
    """{joint: how it stands} with both hands in their arms: where they are at rest in Studio"""
    bases = {name: Matrix.Identity(4) for name in hands.CONTROL_NAMES}
    for side in hands.ARMS:
        bases[hands.control_name(hands.WHOLE, side)].translation.y = -controls.stud(obj)
    return _stand(obj, _formulas(obj), bases)


def _plain(obj):
    """Whether the controls only do what their own keys say: then nothing has to be played to read them."""
    anim = obj.animation_data
    if anim.use_tweak_mode or anim.use_nla and any(not track.mute and len(track.strips) for track in anim.nla_tracks) or anim.action is not None and anim.action_influence < 1:
        return False
    names = hands.CONTROL_NAMES
    return not any(obj.pose.bones[name].constraints for name in names) and not any(curves.bone_of(driver) in names for driver in anim.drivers)


def _keyed(obj):
    bag = curves.channelbag(obj)
    return bag is not None and any(name in hands.CONTROL_NAMES for name in map(curves.bone_of, bag.fcurves))


def poses(obj, frames):
    """[{joint: how it stands, in studs}], one for each of these frames"""
    if _plain(obj):
        bag, formulas = curves.channelbag(obj), _formulas(obj)
        readers = {name: _basis_reader(bag, obj.pose.bones[name]) for name in hands.CONTROL_NAMES}
        return [_stand(obj, formulas, {name: read(frame) for name, read in readers.items()}) for frame in frames]
    scene, now, found, size = bpy.context.scene, bpy.context.scene.frame_current, [], controls.stud(obj)
    try:
        for frame in frames:
            scene.frame_set(frame)
            played = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            row = {name: played.pose.bones[name].matrix_basis.copy() for name in JOINTS}
            for basis in row.values():
                basis.translation /= size
            found.append(row)
    finally:
        scene.frame_set(now)
    return found


def _needed(turns, slides):
    """Which rows to key so that straight lines between them stay close to all of it. turns, slides: rows of joints"""
    last, kept = len(turns) - 1, [0]

    def fits(first, end):
        if end - first < 2:
            return True
        part = (numpy.arange(first + 1, end) - first)[:, None, None] / (end - first)
        if numpy.abs(slides[first] + (slides[end] - slides[first]) * part - slides[first + 1:end]).max() > SLIDE:
            return False
        dot = numpy.clip((turns[first] * turns[end]).sum(-1), -1.0, 1.0)[None, :, None]
        angle = numpy.arccos(dot)
        flat = numpy.sin(angle) < 1e-5
        whole = numpy.where(flat, 1.0, numpy.sin(angle))
        way = numpy.where(flat, 1.0 - part, numpy.sin((1.0 - part) * angle) / whole) * turns[first] + numpy.where(flat, part, numpy.sin(part * angle) / whole) * turns[end]
        way /= numpy.linalg.norm(way, axis=-1, keepdims=True)
        apart = numpy.linalg.norm(way - turns[first + 1:end], axis=-1)   # (half the turn between them)
        return apart.max() * 2 <= TURN
    while kept[-1] < last:
        first, step = kept[-1], 1
        while first + step * 2 <= last and fits(first, first + step * 2):
            step *= 2
        low, high = first + step, min(first + step * 2, last)   # it fits up to low, maybe up to high
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if fits(first, middle) else (low, middle - 1)
        kept.append(low)
    return kept


def leave_out(data):
    """An animation from Studio: the fingers' poses come out of it, since here drivers move those joints. -> whether it had any"""
    found = False
    for frame in data.get("kfs", ()):
        for name in set(JOINTS) & set(frame.get("kf") or ()):
            del frame["kf"][name]
            found = True
    return found


def looks(obj):
    """{arm: what its hand looks like}, for Studio: {"color": the one it was given}, {"spot": where on the arm's texture
    all of it is, from the top left}, or {}: the arm's own colour. Studio can show a texture, but not read whose spot it is:
    "size", the arm's mesh against an arm two studs long, tells it whether its rig is this one or another."""
    found = {}
    for side, arm in hands.ARMS.items():
        color, piece = hands.color_of(obj, side), next(iter(hands._side_pieces(obj, side)), None)
        found[arm] = {}
        mesh = hands._arm_mesh(obj, side)
        if mesh is not None:
            scale = hands._to_hand(obj, side, hands._hand_space(obj, side), mesh).to_scale()
            found[arm]["size"] = [round(abs(length) * (max(row) - min(row)), 4) for length, row in zip(scale, zip(*mesh.bound_box))]
        if color is not None:
            found[arm]["color"] = [round(value, 4) for value in color]
        elif piece is not None and piece.data.uv_layers.active is not None:
            material = piece.data.materials[0] if piece.data.materials else None
            if material is not None and material.node_tree is not None and any(node.type == 'TEX_IMAGE' for node in material.node_tree.nodes):
                spot = piece.data.uv_layers.active.data[0].uv
                found[arm]["spot"] = [round(spot.x % 1, 5), round((1 - spot.y) % 1, 5)]
    return found


def _same(row, other):
    return all(abs(a - b) < 1e-4 for first, second in zip(row, other) for a, b in zip(first, second))


def add_to(data, obj):
    """The exporter hands its animation over: the fingers go in, on the frames they need. A hand that is in its arm all
    along, as it is at rest in Studio, stays out. A rig that copies the one you pose has that one's fingers."""
    if not hands.has_hands(obj):
        obj = rigs.lead_of(obj)
    if not hands.has_hands(obj) or not data.get("kfs"):
        return data
    if data.get("is_deform_bone_rig") and not all(hands._arm_mesh(obj, side) for side in hands.ARMS):   # (one skinned mesh has no arms to hang them on; a tail or cape on a rig of parts is no matter)
        return data
    scene, fps, start = bpy.context.scene, curves.scene_fps(), bpy.context.scene.frame_start
    still = len(data["kfs"]) == 1 and not data.get("t") and _plain(obj) and not _keyed(obj)   # (a pose, not an animation)
    frames = [scene.frame_current] if still else sorted({*range(start, scene.frame_end + 1, max(scene.frame_step, 1)), scene.frame_end})
    rest = {name: basis.inverted() for name, basis in tucked(obj).items()}
    rows = [{name: rest[name] @ basis for name, basis in row.items()} for row in poses(obj, frames)]
    for side in hands.ARMS:
        names = [name for name in JOINTS if name.startswith("Left" if side == "L" else "Right")]
        if all(_same(row[name], Matrix.Identity(4)) for row in rows for name in names):
            for row in rows:
                for name in names:
                    del row[name]
    names = list(rows[0])
    if not names:
        return data
    data["hand_looks"] = looks(obj)
    turns, slides = [], []
    for row in rows:
        turn = [row[name].to_quaternion() for name in names]
        if turns:
            turn = [-value if value.dot(Quaternion(was)) < 0 else value for value, was in zip(turn, turns[-1])]
        turns.append([value[:] for value in turn])
        slides.append([row[name].translation[:] for name in names])
    kept = _needed(numpy.array(turns), numpy.array(slides))
    moving = {name for name in names if not all(_same(rows[index][name], rows[0][name]) for index in kept)}
    there = {round(frame["t"] * fps, 2): frame for frame in data["kfs"]}
    for index in kept:
        at = frames[index] - start if not still else 0
        frame = there.get(round(at, 2))
        if frame is None:
            frame = {"t": at / fps, "kf": {}}
            data["kfs"].append(frame)
        for name in names if index in (0, kept[-1]) else [name for name in names if name in moving]:
            basis = rows[index][name]
            frame["kf"][name] = [[*basis.translation, *(value for row in basis.to_3x3() for value in row)], "Linear", "Out"]
    data["kfs"].sort(key=lambda frame: frame["t"])
    data["t"] = max(data.get("t") or 0, data["kfs"][-1]["t"])   # (when only the fingers have keys)
    return data
