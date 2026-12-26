"""The finger hands of rig_kit/hands.py as numbers for Studio: where every joint sits and the flat sides of every piece.

    blender --background --factory-startup --python studio_plugin/hands_spec.py
        -> writes studio_plugin/hands/Spec.lua and studio_plugin/src/HandsNumbers.lua (what HandsPose.lua poses with)

Studio can't make a mesh without uploading it, so its pieces are solids cut from blocks (hands/make.luau, run once in a
test Studio, see there). Run both again after a change to the shape in rig_kit/hands.py. All in studs, in Roblox's axes.
"""
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.dont_write_bytecode = True
import rig_kit  # noqa: E402

rig_kit.register()
from rig_kit import hands, hands_send  # noqa: E402

bpy.ops.rig_kit.new_rig(kind="R6")
rig = bpy.context.view_layer.objects.active
hands.add(rig)
inside = hands_send.tucked(rig)   # at rest in Studio a hand is in its arm: rig_kit/hands_send.py says why


def numbers(values):
    return ", ".join("%.6g" % (round(value, 6) + 0.0) for value in values)


def frame(matrix):
    return "CFrame.new(%s)" % numbers([*matrix.translation, *(value for row in matrix.to_3x3().normalized() for value in row)])


def solids(piece, to_joint):
    """The loose parts of a mesh, each as { points = its corners, sides = { a point on it, the way out } }"""
    mesh = bmesh.new()
    mesh.from_mesh(piece.data)
    mesh.transform(to_joint)
    mesh.normal_update()
    left, rows, bent = set(mesh.verts), [], []
    while left:
        todo, own = [left.pop()], set()
        while todo:
            vert = todo.pop()
            own.add(vert)
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if other in left:
                    left.discard(other)
                    todo.append(other)
        sides = []
        for face in {face for vert in own for face in vert.link_faces}:
            point, out = face.calc_center_median(), face.normal
            over = max((vert.co - point).dot(out) for vert in own)
            bent.append(over)
            if not any(out.dot(other) > 0.99999 and abs((point - spot).dot(out)) < 1e-4 for spot, other in sides):
                sides.append((point.copy(), out.copy()))
        rows.append((sorted((vert.co.copy() for vert in own), key=tuple), sorted(sides, key=lambda side: tuple(side[1]))))
    mesh.free()
    assert max(bent) < 1e-3, "%s has a hollow side" % piece.name
    return sorted(rows, key=lambda row: -len(row[0]))


lines = ["-- Written by hands_spec.py: don't edit.", "return {"]
for side, arm in hands.ARMS.items():
    away = Vector((1, 0, 0)) if side == "R" else Vector((-1, 0, 0))
    to_arm = Matrix((away, (0, 0, -1), (0, 1, 0))).transposed()   # a hand's axes in the arm part's
    from_rig = to_arm.to_4x4() @ hands._hand_space(rig, side).inverted()
    for finger, number in hands.frames():
        name = hands.bone_name(finger, number, side)
        bone = rig.data.bones[name]
        parent = bone.parent.name if number else arm
        rest = bone.parent.matrix_local.inverted() @ bone.matrix_local if number else from_rig @ bone.matrix_local
        rest = rest @ inside[name]
        piece = next(piece for piece in hands.pieces_of(rig) if piece.constraints[0].subtarget == name)
        lines.append('\t{ name = "%s", parent = "%s", rest = %s, solids = {' % (name, parent, frame(rest)))
        for points, sides in solids(piece, piece.matrix_basis):
            lines.append("\t\t{ points = { %s }," % ", ".join("Vector3.new(%s)" % numbers(point) for point in points))
            lines.append("\t\t\tsides = { %s } }," % ", ".join("{ Vector3.new(%s), Vector3.new(%s) }" % (numbers(point), numbers(out)) for point, out in sides))
        lines.append("\t} },")
lines.append("}\n")
os.makedirs(os.path.join(HERE, "hands"), exist_ok=True)
with open(os.path.join(HERE, "hands", "Spec.lua"), "w", encoding="utf-8", newline="\n") as out:
    out.write("\n".join(lines))


def row(values):
    return "{ %s }" % ", ".join("%g" % value for value in values)


# degrees: a finger's (close, sideways, bend), the thumb's (in, across, its tip), from relaxed
lines = ["-- Written by hands_spec.py: don't edit.", "return {", "\tposes = {"]
for name, pose in hands.POSES.items():
    lines.append("\t\t%s = { %s }," % (name, ", ".join("%s = %s" % (finger, row(pose.get(finger, (0, 0, 0)))) for finger in hands.CONTROLS[1:])))
lines += ["\t},", "\t-- how far it closes, how much further its last joint goes, its share of a spread", "\tcloses = {"]
lines += ["\t\t%s = %s," % (finger, row(values)) for finger, values in hands.CLOSES.items()]
lines += ["\t},", "\tfull = %g," % hands.FULL, "\tthumbCloses = %s," % row(hands.THUMB_CLOSES), "\tback = %g," % hands.BACK, "\tforward = %g," % hands.FORWARD]
lines += ["\t-- how each joint stands while its hand is in the arm", "\tinside = {"]
lines += ["\t\t%s = %s," % (name, frame(inside[name])) for name in hands_send.JOINTS]
lines += ["\t},", "\t-- the band round each finger, from its first joint, and how wide it is along its X and Z", "\tbands = {"]
for side in sorted(hands.ARMS):
    for finger in hands.CONTROLS[1:]:
        band = rig.pose.bones[hands.control_name(finger, side)]
        at = Matrix.Translation(band.custom_shape_translation) @ band.custom_shape_rotation_euler.to_matrix().to_4x4()
        wide = band.custom_shape_scale_xyz
        lines.append("\t\t%s = { %s, %.4g, %.4g }," % (hands.bone_name(finger, 0, side), frame(at), wide[0], wide[2]))
lines += ["\t},", "}\n"]
with open(os.path.join(HERE, "src", "HandsNumbers.lua"), "w", encoding="utf-8", newline="\n") as out:
    out.write("\n".join(lines))
print("SPEC")
