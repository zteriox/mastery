# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the raw copy of a rig into a preset. Runs in a Blender of its own, without a window, so nothing of this can
touch the file you have open (rigs.py starts it):
blender --background --factory-startup --python rigs_make.py -- <raw.blend> <job.json> <preset.blend> <picture.png>

The animation goes, the bones go to rest and the rig on FK or IK, textures are packed into the file, the bones' shapes go in
a collection of their own, and the picture on the card is taken, handles included."""
import importlib
import json
import os
import sys

import bpy
from mathutils import Matrix, Vector

SIZE = 256   # the picture: the most a preview icon keeps


def load(raw, names):
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    with bpy.data.libraries.load(raw, link=False) as (source, target):
        order = list(source.objects)
        target.objects = list(order)
    return {name: obj for name, obj in zip(order, target.objects) if name in names and obj is not None}


def still(objs):
    """No animation, and every bone at rest. What is held by the Parent tool stays in the hand as it is."""
    for obj in bpy.data.objects:   # the widgets too
        for data in (obj, obj.data, getattr(obj.data, "shape_keys", None)):
            anim = getattr(data, "animation_data", None)
            if anim is not None:
                anim.action = None
                for track in list(anim.nla_tracks):
                    anim.nla_tracks.remove(track)
    rigs = [obj for obj in objs if obj.type == 'ARMATURE']
    used = {getattr(constraint, "action", None) for obj in rigs for pose_bone in obj.pose.bones for constraint in pose_bone.constraints}
    for action in [action for action in bpy.data.actions if action not in used]:   # an old pose library holds on to one too
        bpy.data.actions.remove(action)
    for obj in rigs:
        for prop in [prop for prop in obj.keys() if prop == "rk_unparent" or prop.startswith("rk_ik_")]:
            obj[prop] = 1.0 if prop == "rk_unparent" else 0.0   # (start() leaves a rig with controls as it is)
        for pose_bone in obj.pose.bones:
            if not any(constraint.name.startswith("DP_") and constraint.influence > 0 and not constraint.mute for constraint in pose_bone.constraints):
                pose_bone.matrix_basis = Matrix.Identity(4)
        obj.update_tag()


def no_paths(objs):
    """Motion paths drawn on the rig are of the animation that stayed behind."""
    for obj in objs:
        if obj.motion_path is None and not (obj.type == 'ARMATURE' and any(pose_bone.motion_path for pose_bone in obj.pose.bones)):
            continue
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        bpy.ops.object.paths_clear()
        if obj.type == 'ARMATURE':
            bpy.ops.object.mode_set(mode='POSE')
            bpy.ops.pose.paths_clear()
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.context.scene.collection.objects.unlink(obj)


def only_these(objs):
    """Nothing points at something that isn't in the preset."""
    for obj in objs:
        if obj.parent is not None and obj.parent not in objs:
            matrix = obj.matrix_world.copy()
            obj.parent = None
            obj.matrix_world = matrix
        for owner in (obj, *(obj.pose.bones if obj.type == 'ARMATURE' else ())):
            for constraint in list(owner.constraints):
                if getattr(constraint, "target", None) is not None and constraint.target not in objs:
                    owner.constraints.remove(constraint)


def to_mode(lead, mode):
    """As if you clicked FK or IK in the Rig tool, with the add-on this script belongs to."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.dirname(here))
    mastery = importlib.import_module(os.path.basename(here))
    wrong = mastery.rigs.start(lead, mode)
    if wrong:
        print("not on %s: %s" % (mode, wrong))
    if bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def pack():
    """-> the textures whose file is gone"""
    missing = []
    for image in bpy.data.images:
        if image.source == 'FILE' and image.packed_file is None and image.users:
            try:
                image.pack()
            except RuntimeError:
                pass
            if image.packed_file is None:
                missing.append(os.path.basename(bpy.path.abspath(image.filepath)) or image.name)
    return missing


def collect(objs, job):
    collection = bpy.data.collections.new(job["name"])
    for obj in objs:
        collection.objects.link(obj)
    shapes = {pose_bone.custom_shape for obj in objs if obj.type == 'ARMATURE' for pose_bone in obj.pose.bones if pose_bone.custom_shape is not None}
    shapes = sorted((shape for shape in shapes if shape not in objs and not shape.name.startswith("WGT-RigKit-")), key=lambda shape: shape.name)
    if shapes:
        widgets = bpy.data.collections.new(job["name"] + " Widgets")
        widgets.hide_render = True
        collection.children.link(widgets)
        for shape in shapes:
            widgets.objects.link(shape)
    return collection, shapes


# ---------------------------------------------------------------- the picture

def _colour(pose_bone):
    for color in (pose_bone.color, pose_bone.bone.color):
        if color.palette == 'CUSTOM':
            return tuple(color.custom.normal)
        if color.palette.startswith("THEME"):
            return tuple(bpy.context.preferences.themes[0].bone_color_sets[int(color.palette[5:]) - 1].normal)
    return (0.88, 0.88, 0.9)


def _handles(armature):
    """(points, edges, colour) of every bone shape that shows."""
    for pose_bone in armature.pose.bones:
        collections = pose_bone.bone.collections
        if pose_bone.custom_shape is None or pose_bone.hide or pose_bone.bone.hide or len(collections) and not any(collection.is_visible_effectively for collection in collections):
            continue
        size = pose_bone.bone.length if pose_bone.use_custom_shape_bone_size else 1.0
        carrier = (pose_bone.custom_shape_transform or pose_bone).matrix
        matrix = armature.matrix_world @ carrier @ Matrix.LocRotScale(pose_bone.custom_shape_translation, pose_bone.custom_shape_rotation_euler,
                                                       pose_bone.custom_shape_scale_xyz * size)
        mesh = pose_bone.custom_shape.to_mesh()   # (a curve can be one too)
        if mesh is not None:
            yield [matrix @ vert.co for vert in mesh.vertices], [tuple(edge.vertices) for edge in mesh.edges], _colour(pose_bone)
            pose_bone.custom_shape.to_mesh_clear()


def picture(objs, job, path):
    scene = bpy.context.scene
    seen = [obj for obj in objs if obj.name not in job["hidden"] and not obj.hide_viewport]
    for obj in objs:
        obj.hide_render = obj not in seen
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    points = [obj.evaluated_get(depsgraph).matrix_world @ Vector(corner) for obj in seen if obj.type == 'MESH' for corner in obj.evaluated_get(depsgraph).bound_box]
    bare, lines = not points, []
    for obj in seen:
        if obj.type == 'ARMATURE':
            for shape_points, shape_edges, colour in _handles(obj):
                lines.append((shape_points, shape_edges, colour))
                points += shape_points
            if bare:
                points += [obj.matrix_world @ bone_end for bone in obj.data.bones for bone_end in (bone.head_local, bone.tail_local)]
    if not points:
        return
    front = Vector(job["front"])
    front.z = 0.0
    front = front.normalized() if front.length > 1e-4 else Vector((0, 1, 0))
    look = (front + Vector((-front.y, front.x, 0)) * 0.45 + Vector((0, 0, 0.28))).normalized()
    turn = look.to_track_quat('Z', 'Y')
    flat = [turn.inverted() @ point for point in points]
    low, high = (Vector([pick(point[axis] for point in flat) for axis in range(3)]) for pick in (min, max))
    size, middle = max(high.x - low.x, high.y - low.y, 1e-3) * 1.06, (low + high) / 2
    if 0 < job["room"] < size:
        size, middle = job["room"], turn.inverted() @ Vector(job["middle"])
    for shape_points, shape_edges, colour in lines:
        curve = bpy.data.curves.new("line", 'CURVE')
        curve.dimensions, curve.bevel_depth, curve.bevel_resolution = '3D', size * 0.0035, 0
        for start, end in shape_edges:
            spline = curve.splines.new('POLY')
            spline.points.add(1)
            spline.points[0].co, spline.points[1].co = (*shape_points[start], 1.0), (*shape_points[end], 1.0)
        material = bpy.data.materials.new("line")
        material.diffuse_color = (*colour[:3], 1.0)
        curve.materials.append(material)
        line_obj = bpy.data.objects.new("line", curve)
        line_obj.show_in_front = True
        scene.collection.objects.link(line_obj)
    camera = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    camera.data.type, camera.data.ortho_scale = 'ORTHO', size
    camera.data.clip_end = (high.z - low.z) * 4 + size * 4
    camera.matrix_world = Matrix.LocRotScale(turn @ Vector((middle.x, middle.y, high.z + size)), turn, None)
    scene.collection.objects.link(camera)
    render, shading = scene.render, scene.display.shading
    scene.camera = camera
    render.engine = 'BLENDER_WORKBENCH'
    render.resolution_x = render.resolution_y = SIZE
    render.resolution_percentage = 100
    render.film_transparent = True
    render.image_settings.file_format, render.image_settings.color_mode = 'PNG', 'RGBA'
    render.filepath = path
    scene.view_settings.view_transform = 'Standard'
    scene.display.render_aa = '16'
    shading.light, shading.color_type = 'STUDIO', 'TEXTURE'
    bpy.ops.render.render(write_still=True)


def main(raw, job, out, png):
    with open(job, encoding="utf-8") as file:
        job = json.load(file)
    found = load(raw, set(job["objects"]))
    objs = list(found.values())
    still(objs)
    only_these(objs)
    no_paths(objs)
    missing = pack()
    collection, shapes = collect(objs, job)
    bpy.context.scene.collection.children.link(collection)
    to_mode(found[job["main"]], job["mode"])
    collection["rigkit_main"] = found[job["main"]]
    for name in job["hidden"]:
        found[name]["rigkit_hidden"] = 1
    info = {"name": job["name"], "kind": job["kind"], "objects": len(objs), "widgets": len(shapes), "missing": missing}
    collection["rigkit_rig"] = json.dumps(info)
    bpy.data.libraries.write(out, {collection}, fake_user=False, compress=True)
    job["hidden"] = [found[name].name for name in job["hidden"]]
    try:
        picture(objs, job, png)
    except Exception as error:   # a preset without a picture still works
        print("no picture:", error)
    print("MADE " + json.dumps(info))


if __name__ == "__main__":
    main(*sys.argv[sys.argv.index("--") + 1:][:4])
