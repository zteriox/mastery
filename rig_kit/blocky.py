# SPDX-License-Identifier: GPL-3.0-or-later
"""Blocky look: an R6 rig's own body parts made sharp-edged blocks, like Roblox's old parts.

A Geometry Nodes modifier (SHARPEN) on each body-part mesh (Torso, arms, legs) snaps every coordinate that lies on a
rounded edge out to the mesh's own bounding box: the flat faces stay exactly where they are, with their UVs, the bevels
fold into sharp edges, and the part keeps its size and place to the last digit (a Cast modifier pulls towards the
object's origin, which on Roblox rigs is the rig's centre, not the part's: it shrank and moved them). Roblox's R6 part
meshes are boxes with a 0.065-stud bevel; EDGE (a share of the part's thinnest side) reaches past that and stays well
inside the part. The folded bevels are left out and the flat sides shade flat: with the round part's normals they went
dark towards one side, with streaks in the shadow. Turning the look off takes the modifier off again. The head keeps its shape (its face), and hair, hats and other accessories don't change. Exports leave the
modifier out: what goes to Roblox is the rig as it is.
"""
import re

import bpy
from bpy.app.handlers import persistent

from . import body, controls

MOD = "Mastery Blocky"           # the modifier's name: how it is found again
SHARPEN = "Mastery Blocky Edges"  # its node group, made once per file
EDGE = 0.15                      # of the part's thinnest side: how far in from its box a coordinate is still an edge
OLD_BLOCK, OLD_HIDDEN = "rigkit_blocky", "rk_blocky_hidden"   # 0.17.1-0.17.2: coloured blocks over hidden meshes
PARTS = ("Torso", "Left Arm", "Right Arm", "Left Leg", "Right Leg")


def _part_meshes(obj, scene):
    """The meshes that show the rig's body parts: named for a part (a Roblox rig's own, also those of a rig that
    copies it). Hair, a backpack or the head are not."""
    from . import rigs
    return [member for member in rigs.members(obj, scene, weapons=False) if member.type == 'MESH' and _part_name(member.name) in PARTS]


def _part_name(name):
    """'Left Arm.003', 'R6.model/Left Arm.Part' -> 'Left Arm'"""
    name = re.sub(r"\.\d+$", "", name.rsplit("/", 1)[-1])
    return re.sub(r"\.Part$", "", name)


def _old_blocks(obj):
    return [o for o in bpy.data.objects if o.get(OLD_BLOCK) == obj.name]


def old_blocks_away(obj):
    """The coloured blocks 0.17.1 put over a rig, gone, and the meshes they hid shown again."""
    for o in _old_blocks(obj):
        data = o.data
        bpy.data.objects.remove(o)
        if data is not None and data.users == 0:
            (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.curves).remove(data)
    for collection in [c for c in bpy.data.collections if c.get(OLD_BLOCK) == obj.name]:
        bpy.data.collections.remove(collection)
    for name in obj.get(OLD_HIDDEN, "").split(","):
        mesh = bpy.data.objects.get(name)
        if mesh is not None:
            mesh.hide_set(False)
    if OLD_HIDDEN in obj:
        del obj[OLD_HIDDEN]


def is_on(obj, scene=None):
    if obj is None:
        return False
    return bool(_old_blocks(obj)) or any(MOD in mesh.modifiers for mesh in _part_meshes(obj, scene or bpy.context.scene))


def _sharpen_group():
    """position -> on each axis, the box's side when within the Edge input of it, else where it was; the sides shade flat."""
    group = bpy.data.node_groups.get(SHARPEN)
    if group is None:
        group = bpy.data.node_groups.new(SHARPEN, 'GeometryNodeTree')
        group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
        edge_socket = group.interface.new_socket("Edge", in_out='INPUT', socket_type='NodeSocketFloat')
        edge_socket.min_value, edge_socket.default_value = 0.0, 0.1
        group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    elif group.library is not None or any(node.bl_idname == 'GeometryNodeDeleteGeometry' for node in group.nodes):
        return group
    nodes, links = group.nodes, group.links
    nodes.clear()   # (one made before 0.23.1 kept the round part's shading: built again in place, its modifiers stay)
    given, result = nodes.new('NodeGroupInput'), nodes.new('NodeGroupOutput')
    bounds, position = nodes.new('GeometryNodeBoundBox'), nodes.new('GeometryNodeInputPosition')
    links.new(given.outputs["Geometry"], bounds.inputs["Geometry"])
    split = {name: nodes.new('ShaderNodeSeparateXYZ') for name in ("pos", "min", "max")}
    links.new(position.outputs["Position"], split["pos"].inputs[0])
    links.new(bounds.outputs["Min"], split["min"].inputs[0])
    links.new(bounds.outputs["Max"], split["max"].inputs[0])
    joined = nodes.new('ShaderNodeCombineXYZ')

    def node(kind, **settings):
        made = nodes.new(kind)
        for key, value in settings.items():
            setattr(made, key, value)
        return made
    for axis in range(3):
        here, low, high = (split[name].outputs[axis] for name in ("pos", "min", "max"))
        near_low = node('ShaderNodeMath', operation='SUBTRACT')        # here - low < edge
        links.new(here, near_low.inputs[0]); links.new(low, near_low.inputs[1])
        is_low = node('FunctionNodeCompare', data_type='FLOAT', operation='LESS_THAN')
        links.new(near_low.outputs[0], is_low.inputs[0]); links.new(given.outputs["Edge"], is_low.inputs[1])
        near_high = node('ShaderNodeMath', operation='SUBTRACT')       # high - here < edge
        links.new(high, near_high.inputs[0]); links.new(here, near_high.inputs[1])
        is_high = node('FunctionNodeCompare', data_type='FLOAT', operation='LESS_THAN')
        links.new(near_high.outputs[0], is_high.inputs[0]); links.new(given.outputs["Edge"], is_high.inputs[1])
        to_low = node('GeometryNodeSwitch', input_type='FLOAT')
        links.new(is_low.outputs[0], to_low.inputs["Switch"]); links.new(here, to_low.inputs["False"]); links.new(low, to_low.inputs["True"])
        to_high = node('GeometryNodeSwitch', input_type='FLOAT')
        links.new(is_high.outputs[0], to_high.inputs["Switch"]); links.new(to_low.outputs[0], to_high.inputs["False"]); links.new(high, to_high.inputs["True"])
        links.new(to_high.outputs[0], joined.inputs[axis])
    moved = nodes.new('GeometryNodeSetPosition')
    links.new(joined.outputs[0], moved.inputs["Position"])
    links.new(given.outputs["Geometry"], moved.inputs["Geometry"])
    # the bevels folded to nothing: out, or they tilt the shading of the sides (the points stay)
    area, speck, gone = nodes.new('GeometryNodeInputMeshFaceArea'), node('ShaderNodeMath', operation='MULTIPLY'), node(
        'FunctionNodeCompare', data_type='FLOAT', operation='LESS_THAN')
    links.new(given.outputs["Edge"], speck.inputs[0]); links.new(given.outputs["Edge"], speck.inputs[1])
    tiny = node('ShaderNodeMath', operation='MULTIPLY')
    links.new(speck.outputs[0], tiny.inputs[0]); tiny.inputs[1].default_value = 1e-3
    links.new(area.outputs["Area"], gone.inputs[0]); links.new(tiny.outputs[0], gone.inputs[1])
    folded = node('GeometryNodeDeleteGeometry', domain='FACE', mode='ONLY_FACE')
    links.new(moved.outputs["Geometry"], folded.inputs["Geometry"]); links.new(gone.outputs[0], folded.inputs["Selection"])
    # a face square to an axis is a side of the box
    size, axes = node('ShaderNodeVectorMath', operation='ABSOLUTE'), nodes.new('ShaderNodeSeparateXYZ')
    normal = nodes.new('GeometryNodeInputNormal')
    flat = normal.outputs.get("True Normal") or normal.outputs["Normal"]
    links.new(flat, size.inputs[0]); links.new(size.outputs[0], axes.inputs[0])
    most, more = node('ShaderNodeMath', operation='MAXIMUM'), node('ShaderNodeMath', operation='MAXIMUM')
    links.new(axes.outputs[0], more.inputs[0]); links.new(axes.outputs[1], more.inputs[1])
    links.new(more.outputs[0], most.inputs[0]); links.new(axes.outputs[2], most.inputs[1])
    side = node('FunctionNodeCompare', data_type='FLOAT', operation='GREATER_THAN')
    links.new(most.outputs[0], side.inputs[0]); side.inputs[1].default_value = 0.9999
    if not hasattr(bpy.types, "GeometryNodeSetMeshNormal"):   # Blender before 4.5
        shaded = nodes.new('GeometryNodeSetShadeSmooth')
        links.new(folded.outputs["Geometry"], shaded.inputs["Geometry"]); links.new(side.outputs[0], shaded.inputs["Selection"])
        shaded.inputs["Shade Smooth"].default_value = False
        links.new(shaded.outputs["Geometry"], result.inputs["Geometry"])
        return group
    kept = node('GeometryNodeCaptureAttribute', domain='CORNER')   # the part's own shading, for what isn't a flat side
    kept.capture_items.new('VECTOR', "Normal")
    links.new(given.outputs["Geometry"], kept.inputs["Geometry"]); links.new(normal.outputs["Normal"], kept.inputs["Normal"])
    links.new(kept.outputs["Geometry"], moved.inputs["Geometry"])
    shade = node('GeometryNodeSwitch', input_type='VECTOR')
    links.new(side.outputs[0], shade.inputs["Switch"])
    links.new(kept.outputs["Normal"], shade.inputs["False"]); links.new(flat, shade.inputs["True"])
    shaded = node('GeometryNodeSetMeshNormal', mode='FREE', domain='CORNER')
    links.new(folded.outputs["Geometry"], shaded.inputs["Mesh"]); links.new(shade.outputs[0], shaded.inputs["Custom Normal"])
    links.new(shaded.outputs["Mesh"], result.inputs["Geometry"])
    return group


@persistent
def _shade_old_ones(*_args):
    """A file with the look on from before 0.23.1 gets the flat shading as it opens."""
    if SHARPEN in bpy.data.node_groups:
        _sharpen_group()


def blocky_on(obj, context):
    """-> how many meshes got blocky"""
    made = 0
    for mesh in _part_meshes(obj, context.scene):
        if MOD in mesh.modifiers or not len(mesh.data.vertices):
            continue
        modifier = mesh.modifiers.new(MOD, 'NODES')
        modifier.node_group = _sharpen_group()
        sides = [max(v.co[axis] for v in mesh.data.vertices) - min(v.co[axis] for v in mesh.data.vertices) for axis in range(3)]
        edge = next(item for item in modifier.node_group.interface.items_tree if getattr(item, "name", "") == "Edge" and item.in_out == 'INPUT')
        modifier[edge.identifier] = EDGE * min(side for side in sides if side > 1e-6)
        made += 1
    return made


def blocky_off(obj, context):
    for mesh in _part_meshes(obj, context.scene):
        modifier = mesh.modifiers.get(MOD)
        if modifier is not None:
            mesh.modifiers.remove(modifier)


def strip(obj):
    """Take the look off a copy that is being exported."""
    modifier = obj.modifiers.get(MOD) if hasattr(obj, "modifiers") else None
    if modifier is not None:
        obj.modifiers.remove(modifier)


class RIGKIT_OT_blocky(bpy.types.Operator):
    """Make the rig's own body parts sharp-edged blocks, clothes and all, keeping their size and place. Again: back to their own shape"""
    bl_idname = "rig_kit.blocky"
    bl_label = "Blocky Look"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return body.is_r6(controls.rig_of(context))

    def execute(self, context):
        obj = controls.rig_of(context)
        if _old_blocks(obj):
            old_blocks_away(obj)
            self.report({'INFO'}, "%s has its own meshes again" % obj.name)
        elif is_on(obj, context.scene):
            blocky_off(obj, context)
            self.report({'INFO'}, "%s has its own shape again" % obj.name)
        else:
            made = blocky_on(obj, context)
            if not made:
                self.report({'INFO'}, "%s has no body-part meshes to make blocky" % obj.name)
                return {'CANCELLED'}
            self.report({'INFO'}, "%d parts of %s made blocky" % (made, obj.name))
        return {'FINISHED'}


CLASSES = (RIGKIT_OT_blocky,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _shade_old_ones not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_shade_old_ones)
    bpy.app.timers.register(_shade_old_ones, first_interval=0.0)   # the file that is open now


def unregister():
    if _shade_old_ones in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_shade_old_ones)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
