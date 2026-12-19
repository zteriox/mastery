# SPDX-License-Identifier: GPL-3.0-or-later
"""Blocky look: an R6 rig shown as plain blocks, one per body part, each face coloured and lettered by the way it
faces (FRONT / F, B, L, R, top, bottom), so you see at a glance which way every part points while you pose.

The blocks are the parts' real Roblox sizes, carried by the parts' bones, so they move with the pose. The rig's own
meshes are hidden meanwhile and shown again when the look goes off. Blocks are marked BLOCK (an object property):
exports, Studio and rig presets leave them out. The head keeps its own mesh, so its face still shows.
"""
import bpy
from mathutils import Matrix, Vector

from . import body, controls
from .rig_names import bone_of_ring

BLOCK = "rigkit_blocky"          # on every block and letter this module makes
HIDDEN = "rk_blocky_hidden"      # on the rig: the meshes it hid, as JSON
PARTS = ("Torso", "Left Arm", "Right Arm", "Left Leg", "Right Leg")
SIZE = {"Torso": (2.0, 1.0, 2.0)}  # studs: across (right), deep (front), high; the limbs are 1 x 1 x 2
LIMB = (1.0, 1.0, 2.0)
# which way a face looks, in the part's own (right, front, up) frame -> its colour and its letter
FACES = {
    "front": ((0, 1, 0), (0.86, 0.12, 0.12, 1.0), "F"),
    "back": ((0, -1, 0), (0.42, 0.08, 0.08, 1.0), "B"),
    "right": ((1, 0, 0), (0.20, 0.62, 0.25, 1.0), "R"),
    "left": ((-1, 0, 0), (0.95, 0.75, 0.10, 1.0), "L"),
    "top": ((0, 0, 1), (0.15, 0.55, 0.95, 1.0), ""),
    "bottom": ((0, 0, -1), (0.30, 0.30, 0.34, 1.0), ""),
}
LETTER_COLOUR = (0.97, 0.97, 0.97, 1.0)


def is_on(obj):
    return obj is not None and any(o.get(BLOCK) == obj.name for o in bpy.data.objects)


def _material(name, colour):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.diffuse_color = colour   # what Solid view shows
    mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = colour
    mat[BLOCK] = "material"
    return mat


def _block_mesh(name, size):
    """A box of size (right, front, up), one material slot per facing."""
    half = Vector(size) / 2
    corners = [Vector((x * half.x, y * half.y, z * half.z)) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    index = {(x, y, z): i for i, (x, y, z) in enumerate((x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1))}
    faces, slots = [], []
    for slot, (facing, (direction, _colour, _letter)) in enumerate(FACES.items()):
        axis = next(i for i in range(3) if direction[i])
        sign = direction[axis]
        others = [i for i in range(3) if i != axis]
        square = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
        loop = []
        for a, b in square:
            key = [0, 0, 0]
            key[axis], key[others[0]], key[others[1]] = sign, a, b
            loop.append(index[tuple(key)])
        normal = Vector(direction)
        first = corners[loop[0]]
        if (corners[loop[1]] - first).cross(corners[loop[2]] - first).dot(normal) < 0:
            loop.reverse()
        faces.append(loop)
        slots.append(slot)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(c) for c in corners], [], faces)
    for poly, slot in zip(mesh.polygons, slots):
        poly.material_index = slot
    for facing, (_direction, colour, _letter) in FACES.items():
        mesh.materials.append(_material("Mastery Block " + facing.title(), colour))
    mesh.update()
    return mesh


def _letter(text, size, parent, where, turn, collection, owner):
    """Flat white text on a face of a block, in the block's own space."""
    curve = bpy.data.curves.new("Mastery Letter", 'FONT')
    curve.body = text
    curve.size = size
    curve.align_x, curve.align_y = 'CENTER', 'CENTER'
    curve.materials.append(_material("Mastery Block Letter", LETTER_COLOUR))
    letter = bpy.data.objects.new("%s %s" % (parent.name, text), curve)
    letter[BLOCK] = owner
    collection.objects.link(letter)
    letter.parent = parent
    letter.matrix_parent_inverse = Matrix.Identity(4)
    letter.matrix_basis = Matrix.Translation(where) @ turn
    letter.hide_select = True
    return letter


def _face_turn(direction):
    """Turns text (drawn in its XY plane, facing +Z) to lie on a face looking along direction, upright."""
    look = Vector(direction)
    up = Vector((0, 0, 1)) if abs(look.z) < 0.5 else Vector((0, 1, 0))
    right = up.cross(look).normalized()
    up = look.cross(right).normalized()
    return Matrix((right, up, look)).transposed().to_4x4()


def blocks_on(obj, context):
    """Show the rig as blocks. -> how many"""
    scene = context.scene
    stud = controls.stud(obj)
    collection = bpy.data.collections.new(obj.name + " Blocks")
    collection[BLOCK] = obj.name
    scene.collection.children.link(collection)
    made = 0
    for part in PARTS:
        if part not in obj.pose.bones:
            continue
        middle, up, front = controls.part_frame(obj, part)
        right = front.cross(up).normalized()
        size = Vector(SIZE.get(part, LIMB)) * stud
        rest = Matrix((right, front, up)).transposed().to_4x4()
        rest.translation = middle
        block = bpy.data.objects.new("%s Block" % part, _block_mesh("%s Block" % part, size))
        block[BLOCK] = obj.name
        collection.objects.link(block)
        bone = obj.data.bones[part]
        block.parent, block.parent_type, block.parent_bone = obj, 'BONE', part
        # parented to the bone's tail: back to armature space at rest, then the block's own frame
        to_bone = (bone.matrix_local @ Matrix.Translation((0, bone.length, 0))).inverted()
        block.matrix_parent_inverse = Matrix.Identity(4)
        block.matrix_basis = to_bone @ rest
        block.hide_select = True
        height = min(size.x, size.z) * (0.28 if part == "Torso" else 0.42)
        for facing, (direction, _colour, letter) in FACES.items():
            text = "FRONT" if part == "Torso" and facing == "front" else letter
            if not text:
                continue
            reach = abs(Vector(direction).dot(size)) / 2 + 0.002 * stud
            _letter(text, height * (0.75 if text == "FRONT" else 1.0), block, Vector(direction) * reach,
                    _face_turn(direction), collection, obj.name)
        made += 1
    hidden = []
    from . import rigs
    group = rigs.members(obj, scene, weapons=False)
    armatures = [member for member in group if member.type == 'ARMATURE']   # (a rig another one copies has the meshes)
    for member in group:
        if member.type == 'MESH' and not member.get(BLOCK) and not member.hide_get() and \
                any(_follows_body(armature, member) for armature in armatures):
            member.hide_set(True)
            hidden.append(member.name)
    obj[HIDDEN] = ",".join(hidden)
    return made


def _follows_body(obj, mesh):
    """A mesh obj's bones carry that shows a body part a block now stands for (not the head, a weapon or a hat)."""
    if obj.pose is None:
        return False
    bone = mesh.parent_bone if mesh.parent == obj and mesh.parent_type == 'BONE' else ""
    for constraint in getattr(mesh, "constraints", ()):
        if getattr(constraint, "target", None) == obj and getattr(constraint, "subtarget", ""):
            bone = constraint.subtarget
    if bone:
        own = bone if bone in PARTS else (bone_of_ring(bone, obj.data.bones) or "")
        return own in PARTS
    return any(m.type == 'ARMATURE' and m.object == obj for m in mesh.modifiers)   # a skinned body


def blocks_off(obj):
    """Back to the rig's own meshes."""
    for o in [o for o in bpy.data.objects if o.get(BLOCK) == obj.name]:
        data = o.data
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.curves).remove(data)
    for collection in [c for c in bpy.data.collections if c.get(BLOCK) == obj.name]:
        bpy.data.collections.remove(collection)
    for name in obj.get(HIDDEN, "").split(","):
        mesh = bpy.data.objects.get(name)
        if mesh is not None:
            mesh.hide_set(False)
    if HIDDEN in obj:
        del obj[HIDDEN]


class RIGKIT_OT_blocky(bpy.types.Operator):
    """Show the rig as plain blocks, each face coloured and lettered by the way it faces. Again: its own meshes"""
    bl_idname = "rig_kit.blocky"
    bl_label = "Blocky Look"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return body.is_r6(controls.rig_of(context))

    def execute(self, context):
        obj = controls.rig_of(context)
        if is_on(obj):
            blocks_off(obj)
            self.report({'INFO'}, "%s shows its own meshes again" % obj.name)
        else:
            made = blocks_on(obj, context)
            self.report({'INFO'}, "%d blocks on %s" % (made, obj.name))
        return {'FINISHED'}


CLASSES = (RIGKIT_OT_blocky,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
