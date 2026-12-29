# SPDX-License-Identifier: GPL-3.0-or-later
"""Split left / right: one mesh over both arms or both legs, made into a piece for each side.

A character's sleeves or trousers often come as one mesh. A mesh follows one body part, so Studio's Auto-weld can only
put such a one on the body, and the arms swing without their sleeves (zter's Gon, 2026-12-22). The mesh is cut down its
middle; a jacket, whose body lies between its sleeves, in three. Loose parts that only just reach over a cut stay whole
on the side they are mostly on. Each piece keeps the object's place, materials, UVs, normals, weights and shape keys; a
hole a cut leaves is closed. Meshes other objects use as well are left as they are: the pieces get their own.
"""
import re

import bmesh
import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

SLIVER = 0.03      # of the mesh's width: a loose part reaching less than this over a cut is not cut
JACKET = 3.0       # both arms are 4 studs wide and 1 deep, both legs 2 and 1: this many times wider than deep is arms
NORMAL = "mastery_split_normal"


def _corners(obj):
    return [obj.matrix_world @ v.co for v in obj.data.vertices]


def _unlike(points, axis, middle, tree):
    """How far the mesh is from its own mirror image across this axis, on average."""
    step, total, count = max(1, len(points) // 400), 0.0, 0
    for point in points[::step]:
        mirrored = point.copy()
        mirrored[axis] = 2 * middle - mirrored[axis]
        total += tree.find(mirrored)[2]
        count += 1
    return total / count


def _across(points, side='AUTO'):
    """The way that runs from side to side: X, unless the character looks sideways. Then it is its own mirror image
    across Y, clearly more so than across X, or as much and wider that way. -> (axis, low, high, depth)"""
    spans = [(min(p[axis] for p in points), max(p[axis] for p in points)) for axis in (0, 1)]
    wide = [high - low for low, high in spans]
    tree = KDTree(len(points))
    for index, point in enumerate(points):
        tree.insert(point, index)
    tree.balance()
    unlike = [_unlike(points, axis, sum(spans[axis]) / 2, tree) / max(max(wide), 1e-9) for axis in (0, 1)]
    clearly = unlike[0] + 0.03 > 1.5 * (unlike[1] + 0.03)
    axis = 1 if clearly or (wide[1] >= 1.5 * wide[0] and unlike[1] <= unlike[0] + 0.002) else 0
    axis = {'X': 0, 'Y': 1}.get(side, axis)
    return axis, *spans[axis], wide[1 - axis]


def _islands(bm):
    """The loose parts, each a list of vertices."""
    seen, found = set(), []
    for start in bm.verts:
        if start in seen:
            continue
        seen.add(start)
        island, todo = [], [start]
        while todo:
            vert = todo.pop()
            island.append(vert)
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        found.append(island)
    return found


def _left_is_low(context, axis):
    """Whether the character's left is where the axis is low: as its other parts or bones say, else as Blender has it
    (it looks along -Y, its left at +X)."""
    votes = 0
    for obj in context.scene.objects:
        spots = [(obj.name, obj.matrix_world.translation if obj.type != 'MESH' or not len(obj.data.vertices)
                  else obj.matrix_world @ (sum((Vector(corner) for corner in obj.bound_box), Vector()) / 8))]
        if obj.type == 'ARMATURE':
            spots = [(bone.name, obj.matrix_world @ bone.head_local) for bone in obj.data.bones]
        elif obj.type != 'MESH' or obj.name.startswith("WGT"):
            continue
        sides = {}
        for name, spot in spots:
            word = re.search(r"\b(left|right)\b", name.lower())
            if word:
                sides.setdefault(word.group(1), []).append(spot[axis])
        if obj.type == 'ARMATURE':
            if len(sides) == 2:
                votes += 10 if sum(sides["left"]) / len(sides["left"]) < sum(sides["right"]) / len(sides["right"]) else -10
        else:
            for word, values in sides.items():
                if abs(values[0]) > 1e-4:
                    votes += 1 if (values[0] < 0) == (word == "left") else -1
    return votes > 0


def _cut(bm, matrix, axis, at, width):
    """Cut the loose parts that reach well over a plane across the world's axis, and close the holes."""
    crossing = []
    for island in _islands(bm):
        places = [(matrix @ vert.co)[axis] for vert in island]
        if min(places) < at - SLIVER * width and max(places) > at + SLIVER * width:
            crossing += island
    if not crossing:
        return
    inverse = matrix.inverted()
    spot, normal = Vector(), Vector()
    spot[axis], normal[axis] = at, 1.0
    verts = set(crossing)
    edges = [edge for edge in bm.edges if edge.verts[0] in verts]
    faces = [face for face in bm.faces if face.verts[0] in verts]
    made = bmesh.ops.bisect_plane(bm, geom=crossing + edges + faces, dist=1e-6 * width, plane_co=inverse @ spot,
                                  plane_no=(matrix.to_3x3().transposed() @ normal).normalized())["geom_cut"]
    rim = [item for item in made if isinstance(item, bmesh.types.BMEdge)]
    if not rim:
        return
    halves = bmesh.ops.split_edges(bm, edges=rim)["edges"]
    open_edges = [edge for edge in set(halves) | {edge for edge in rim if edge.is_valid} if edge.is_valid and edge.is_boundary]
    old = set(bm.faces)
    filled = bmesh.ops.holes_fill(bm, edges=open_edges, sides=0)["faces"]
    for face in filled:   # a closed hole looks like the edge round it
        if face in old:
            continue
        for loop in face.loops:
            beside = next((other for other in loop.vert.link_loops if other.face is not face and other.face in old), None)
            if beside is None:
                continue
            face.material_index, face.smooth = beside.face.material_index, False
            for layer in bm.loops.layers.uv.values():
                loop[layer].uv = beside[layer].uv
            for layer in list(bm.loops.layers.color.values()) + list(bm.loops.layers.float_color.values()):
                loop[layer] = beside[layer]
    if filled:
        _outward(filled)


def _outward(filled):
    """A closing face turned the way its neighbours go round."""
    for face in filled:
        for loop in face.loops:
            other = loop.link_loop_radial_next
            if other is not loop:
                if other.vert is loop.vert:   # both run the same way along the edge: one is inside out
                    face.normal_flip()
                break


def split(obj, context, parts='AUTO', side='AUTO'):
    """-> the pieces (the object itself is one of them), or [] when there is nothing on one side."""
    for modifier in [m for m in obj.modifiers if m.type == 'MIRROR' and m.show_viewport]:   # half a mesh: make it whole
        if obj.data.shape_keys is None:
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            with context.temp_override(object=obj, active_object=obj, selected_objects=[obj]):
                bpy.ops.object.modifier_apply(modifier=modifier.name)
    mesh, matrix = obj.data, obj.matrix_world.copy()
    if len(mesh.polygons) == 0:
        return []
    axis, low, high, depth = _across(_corners(obj), side)
    width, middle = high - low, (low + high) / 2
    if width <= 0:
        return []
    whole = bmesh.new()
    whole.from_mesh(mesh)
    through = any(min(places) < middle - width * 0.1 and max(places) > middle + width * 0.1
                  for places in ([(matrix @ vert.co)[axis] for vert in island] for island in _islands(whole)))
    three = parts == 'THREE' or (parts == 'AUTO' and through and width >= JACKET * depth)
    cuts = [middle - width / 4, middle + width / 4] if three else [middle]
    custom = mesh.has_custom_normals
    if custom:
        layer = whole.loops.layers.float_vector.new(NORMAL)
        if hasattr(mesh, "calc_normals_split"):   # Blender 4.0 works them out only when asked
            mesh.calc_normals_split()
        normals = [Vector(corner.vector) for corner in mesh.corner_normals]
        index = 0
        for face in whole.faces:
            for loop in face.loops:
                loop[layer] = normals[index]
                index += 1
    for at in cuts:
        _cut(whole, matrix, axis, at, width)
    side_of = {}
    for island in _islands(whole):
        places = [(matrix @ vert.co)[axis] for vert in island]
        centre = (min(places) + max(places)) / 2
        for vert in island:
            side_of[vert] = sum(centre > at for at in cuts)
    whole.verts.index_update()
    sides = [side_of[vert] for vert in whole.verts]
    used = sorted(set(sides))
    if len(used) < 2:
        whole.free()
        return []
    words = (["Left", "Middle", "Right"] if three else ["Left", "Right"])
    if not _left_is_low(context, axis):
        words.reverse()
    keep = 1 if three and 1 in used else used[0]   # what hangs on the object stays with its middle
    name, pieces = obj.name, []
    for place in used:
        piece = obj if place == keep else obj.copy()
        data = mesh.copy()
        part = whole.copy()
        part.verts.ensure_lookup_table()
        bmesh.ops.delete(part, geom=[part.verts[i] for i, where in enumerate(sides) if where != place], context='VERTS')
        carried = None
        if custom:
            layer = part.loops.layers.float_vector.get(NORMAL)
            carried = [loop[layer].copy() for face in part.faces for loop in face.loops]
            carried = [tuple(n.normalized()) if n.length > 1e-4 else (0.0, 0.0, 0.0) for n in carried]   # 0: worked out by Blender
            part.loops.layers.float_vector.remove(layer)
        part.to_mesh(data)
        part.free()
        if carried:
            if hasattr(data, "use_auto_smooth"):   # Blender 4.0 shows them only with it
                data.use_auto_smooth = True
            data.normals_split_custom_set(carried)
        piece.data = data
        if piece is not obj:
            for collection in obj.users_collection:
                collection.objects.link(piece)
            piece.select_set(True)
        pieces.append((place, piece))
    whole.free()
    for place, piece in pieces:
        piece.name = "%s %s" % (name, words[place])
        piece.data.name = piece.name
    if mesh.users == 0:
        bpy.data.meshes.remove(mesh)
    return [piece for _place, piece in pieces]


def _meshes(context):
    return [obj for obj in context.selected_objects if obj.type == 'MESH' and obj.library is None and obj.data.library is None]


class RIGKIT_OT_split_sides(bpy.types.Operator):
    """Cut the selected meshes into a left and a right piece, so sleeves or trousers made in one can follow each arm or leg. A jacket becomes three: its sleeves and its body"""
    bl_idname = "rig_kit.split_sides"
    bl_label = "Split Left / Right"
    bl_options = {'REGISTER', 'UNDO'}

    parts: bpy.props.EnumProperty(name="Into", items=[
        ('AUTO', "Automatic", "Three for a jacket (its body between the sleeves), else two"),
        ('TWO', "Two", "Left and right"),
        ('THREE', "Three", "Left, middle and right")], default='AUTO', options={'SKIP_SAVE'})
    side: bpy.props.EnumProperty(name="Left to right", items=[
        ('AUTO', "Automatic", "Along X, unless the character clearly looks sideways"),
        ('X', "Along X", "The character looks along Y"),
        ('Y', "Along Y", "The character looks along X")], default='AUTO', options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(_meshes(context))

    def execute(self, context):
        if context.object is not None and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        done, whole = [], []
        for obj in _meshes(context):
            name = obj.name
            pieces = split(obj, context, self.parts, self.side)
            if pieces:
                done.append("%s into %d" % (name, len(pieces)))
            else:
                whole.append(name)
        if not done:
            self.report({'WARNING'}, "Nothing to split in " + ", ".join(whole))
            return {'CANCELLED'}
        self.report({'INFO'}, "Split " + ", ".join(done) + (". Left whole: " + ", ".join(whole) if whole else ""))
        return {'FINISHED'}


def register():
    bpy.utils.register_class(RIGKIT_OT_split_sides)


def unregister():
    bpy.utils.unregister_class(RIGKIT_OT_split_sides)
