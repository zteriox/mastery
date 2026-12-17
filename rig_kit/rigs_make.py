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
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    with bpy.data.libraries.load(raw, link=False) as (src, dst):
        order = list(src.objects)
        dst.objects = list(order)
    return {n: o for n, o in zip(order, dst.objects) if n in names and o is not None}


def still(objs):
    """No animation, and every bone at rest. What is held by the Parent tool stays in the hand as it is."""
    for o in bpy.data.objects:   # the widgets too
        for data in (o, o.data, getattr(o.data, "shape_keys", None)):
            ad = getattr(data, "animation_data", None)
            if ad is not None:
                ad.action = None
                for t in list(ad.nla_tracks):
                    ad.nla_tracks.remove(t)
    rigs = [o for o in objs if o.type == 'ARMATURE']
    used = {getattr(c, "action", None) for o in rigs for pb in o.pose.bones for c in pb.constraints}
    for a in [a for a in bpy.data.actions if a not in used]:   # an old pose library holds on to one too
        bpy.data.actions.remove(a)
    for o in rigs:
        for k in [k for k in o.keys() if k == "rk_unparent" or k.startswith("rk_ik_")]:
            o[k] = 1.0 if k == "rk_unparent" else 0.0   # (start() leaves a rig with controls as it is)
        for pb in o.pose.bones:
            if not any(c.name.startswith("DP_") and c.influence > 0 and not c.mute for c in pb.constraints):
                pb.matrix_basis = Matrix.Identity(4)
        o.update_tag()


def no_paths(objs):
    """Motion paths drawn on the rig are of the animation that stayed behind."""
    for o in objs:
        if o.motion_path is None and not (o.type == 'ARMATURE' and any(pb.motion_path for pb in o.pose.bones)):
            continue
        bpy.context.scene.collection.objects.link(o)
        bpy.context.view_layer.objects.active = o
        o.select_set(True)
        bpy.ops.object.paths_clear()
        if o.type == 'ARMATURE':
            bpy.ops.object.mode_set(mode='POSE')
            bpy.ops.pose.paths_clear()
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.context.scene.collection.objects.unlink(o)


def only_these(objs):
    """Nothing points at something that isn't in the preset."""
    for o in objs:
        if o.parent is not None and o.parent not in objs:
            m = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = m
        for owner in (o, *(o.pose.bones if o.type == 'ARMATURE' else ())):
            for c in list(owner.constraints):
                if getattr(c, "target", None) is not None and c.target not in objs:
                    owner.constraints.remove(c)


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
    for img in bpy.data.images:
        if img.source == 'FILE' and img.packed_file is None and img.users:
            try:
                img.pack()
            except RuntimeError:
                pass
            if img.packed_file is None:
                missing.append(os.path.basename(bpy.path.abspath(img.filepath)) or img.name)
    return missing


def collect(objs, job):
    col = bpy.data.collections.new(job["name"])
    for o in objs:
        col.objects.link(o)
    shapes = {pb.custom_shape for o in objs if o.type == 'ARMATURE' for pb in o.pose.bones if pb.custom_shape is not None}
    shapes = sorted((s for s in shapes if s not in objs and not s.name.startswith("WGT-RigKit-")), key=lambda s: s.name)
    if shapes:
        sub = bpy.data.collections.new(job["name"] + " Widgets")
        sub.hide_render = True
        col.children.link(sub)
        for s in shapes:
            sub.objects.link(s)
    return col, shapes


# ---------------------------------------------------------------- the picture

def _colour(pb):
    for c in (pb.color, pb.bone.color):
        if c.palette == 'CUSTOM':
            return tuple(c.custom.normal)
        if c.palette.startswith("THEME"):
            return tuple(bpy.context.preferences.themes[0].bone_color_sets[int(c.palette[5:]) - 1].normal)
    return (0.88, 0.88, 0.9)


def _handles(arm):
    """(points, edges, colour) of every bone shape that shows."""
    for pb in arm.pose.bones:
        colls = pb.bone.collections
        if pb.custom_shape is None or pb.hide or pb.bone.hide or len(colls) and not any(c.is_visible_effectively for c in colls):
            continue
        k = pb.bone.length if pb.use_custom_shape_bone_size else 1.0
        at = (pb.custom_shape_transform or pb).matrix
        m = arm.matrix_world @ at @ Matrix.LocRotScale(pb.custom_shape_translation, pb.custom_shape_rotation_euler,
                                                       pb.custom_shape_scale_xyz * k)
        me = pb.custom_shape.to_mesh()   # (a curve can be one too)
        if me is not None:
            yield [m @ v.co for v in me.vertices], [tuple(e.vertices) for e in me.edges], _colour(pb)
            pb.custom_shape.to_mesh_clear()


def picture(objs, job, path):
    scene = bpy.context.scene
    seen = [o for o in objs if o.name not in job["hidden"] and not o.hide_viewport]
    for o in objs:
        o.hide_render = o not in seen
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    pts = [o.evaluated_get(dg).matrix_world @ Vector(c) for o in seen if o.type == 'MESH' for c in o.evaluated_get(dg).bound_box]
    bare, lines = not pts, []
    for o in seen:
        if o.type == 'ARMATURE':
            for p, e, colour in _handles(o):
                lines.append((p, e, colour))
                pts += p
            if bare:
                pts += [o.matrix_world @ v for b in o.data.bones for v in (b.head_local, b.tail_local)]
    if not pts:
        return
    front = Vector(job["front"])
    front.z = 0.0
    front = front.normalized() if front.length > 1e-4 else Vector((0, 1, 0))
    look = (front + Vector((-front.y, front.x, 0)) * 0.45 + Vector((0, 0, 0.28))).normalized()
    turn = look.to_track_quat('Z', 'Y')
    flat = [turn.inverted() @ p for p in pts]
    lo, hi = (Vector([f(p[i] for p in flat) for i in range(3)]) for f in (min, max))
    size, mid = max(hi.x - lo.x, hi.y - lo.y, 1e-3) * 1.06, (lo + hi) / 2
    if 0 < job["room"] < size:
        size, mid = job["room"], turn.inverted() @ Vector(job["middle"])
    for p, e, colour in lines:
        cu = bpy.data.curves.new("line", 'CURVE')
        cu.dimensions, cu.bevel_depth, cu.bevel_resolution = '3D', size * 0.0035, 0
        for a, b in e:
            sp = cu.splines.new('POLY')
            sp.points.add(1)
            sp.points[0].co, sp.points[1].co = (*p[a], 1.0), (*p[b], 1.0)
        mat = bpy.data.materials.new("line")
        mat.diffuse_color = (*colour[:3], 1.0)
        cu.materials.append(mat)
        ob = bpy.data.objects.new("line", cu)
        ob.show_in_front = True
        scene.collection.objects.link(ob)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.type, cam.data.ortho_scale = 'ORTHO', size
    cam.data.clip_end = (hi.z - lo.z) * 4 + size * 4
    cam.matrix_world = Matrix.LocRotScale(turn @ Vector((mid.x, mid.y, hi.z + size)), turn, None)
    scene.collection.objects.link(cam)
    r, sh = scene.render, scene.display.shading
    scene.camera = cam
    r.engine = 'BLENDER_WORKBENCH'
    r.resolution_x = r.resolution_y = SIZE
    r.resolution_percentage = 100
    r.film_transparent = True
    r.image_settings.file_format, r.image_settings.color_mode = 'PNG', 'RGBA'
    r.filepath = path
    scene.view_settings.view_transform = 'Standard'
    scene.display.render_aa = '16'
    sh.light, sh.color_type = 'STUDIO', 'TEXTURE'
    bpy.ops.render.render(write_still=True)


def main(raw, job, out, png):
    with open(job, encoding="utf-8") as f:
        job = json.load(f)
    found = load(raw, set(job["objects"]))
    objs = list(found.values())
    still(objs)
    only_these(objs)
    no_paths(objs)
    missing = pack()
    col, shapes = collect(objs, job)
    bpy.context.scene.collection.children.link(col)
    to_mode(found[job["main"]], job["mode"])
    col["rigkit_main"] = found[job["main"]]
    for n in job["hidden"]:
        found[n]["rigkit_hidden"] = 1
    info = {"name": job["name"], "kind": job["kind"], "objects": len(objs), "widgets": len(shapes), "missing": missing}
    col["rigkit_rig"] = json.dumps(info)
    bpy.data.libraries.write(out, {col}, fake_user=False, compress=True)
    job["hidden"] = [found[n].name for n in job["hidden"]]
    try:
        picture(objs, job, png)
    except Exception as e:   # a preset without a picture still works
        print("no picture:", e)
    print("MADE " + json.dumps(info))


if __name__ == "__main__":
    main(*sys.argv[sys.argv.index("--") + 1:][:4])
