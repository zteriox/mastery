# SPDX-License-Identifier: GPL-3.0-or-later
"""Roblox FBX: a rig and its animation as an FBX that Studio's 3D Importer takes as it is.

Does what the Roblox FBX Exporter add-on (by JOLLYShiginiii, with help from Boof) does: FBX settings Roblox
reads correctly, rig-only and rig + animation exports, quick or "save as", an action picker, a custom frame
range, selecting the rig's objects and a quaternion animation copy for that add-on's Studio plugin. Written
fresh for Mastery; the FBX settings are that add-on's.

What it adds: that add-on asks you to apply transforms, keep 4 weights per vertex and skin every part before
you animate. Here every export works on a throwaway copy of the rig that fixes those itself, so your file never
changes:
  - armature and mesh transforms are applied (bone location keys are scaled to match),
  - parts held by a constraint or parented to a bone (RBXMonkey-style rigs) are skinned to that bone,
  - each vertex keeps its 4 strongest bone weights, normalized,
  - it is as big in Studio as it should be (studs_per_unit), and parts hidden in Blender stay out,
  - every mesh has one picture, inside the FBX (fbx_look): Studio takes no more than one,
  - a mesh named like a bone gets another name: Studio took "Hand.L" the mesh for "Hand.L" the bone and tore the arm apart.
What it can't fix it reports: a root bone away from the world origin, a non-uniform armature scale, keys on the
armature object itself.
"""
import base64
import json
import math
import contextlib
import os

import bpy
import numpy as np
from bpy_extras import anim_utils
from mathutils import Matrix

from . import curves, noise
from .controls import HAND

COMMON = dict(
    use_selection=True, use_visible=False, use_active_collection=False,
    object_types={'EMPTY', 'CAMERA', 'LIGHT', 'ARMATURE', 'MESH', 'OTHER'},
    use_custom_props=False, global_scale=1.0, apply_scale_options='FBX_SCALE_UNITS',
    axis_forward='-Z', axis_up='Y', apply_unit_scale=True, use_space_transform=True,
    mesh_smooth_type='FACE', use_subsurf=False, use_mesh_modifiers=True, use_mesh_edges=False,
    use_triangles=False, use_tspace=False, colors_type='SRGB', prioritize_active_color=False,
    primary_bone_axis='Y', secondary_bone_axis='X', armature_nodetype='NULL',
    use_armature_deform_only=False, add_leaf_bones=False, bake_space_transform=False,
    path_mode='COPY', embed_textures=True,
)
RIG_SETTINGS = dict(COMMON, bake_anim=False)
ANIM_SETTINGS = dict(COMMON, bake_anim=True, bake_anim_use_all_bones=True, bake_anim_use_nla_strips=False,
                     bake_anim_use_all_actions=False, bake_anim_force_startend_keying=True, bake_anim_step=1.0,
                     bake_anim_simplify_factor=1.0)

HOLD_CONSTRAINTS = {'CHILD_OF', 'COPY_TRANSFORMS', 'ARMATURE'}
TMP = "~rkfbx"
HEIGHT = "rk_studs_tall"   # on the armature: how tall you said it is in Roblox


# ---------------------------------------------------------------- finding the rig

def props(context):
    return context.scene.rigkit_fbx


def target_armature(context):
    """The Roblox panel's rig, else the active armature, else a selected one."""
    settings = getattr(context.scene, "rbx_anim_settings", None)
    name = getattr(settings, "rbx_anim_armature", "") if settings is not None else ""
    obj = bpy.data.objects.get(name) if name else None
    if obj is not None and obj.type == 'ARMATURE' and context.scene.objects.get(obj.name) is not None:
        return obj
    obj = context.active_object
    if obj is not None and obj.type == 'ARMATURE':
        return obj
    return next((other for other in context.selected_objects if other.type == 'ARMATURE'), None)


def _holder(obj, armature):
    """The constraint that pins a mesh to one of arm's bones, or None."""
    for constraint in obj.constraints:
        if constraint.mute or constraint.type not in HOLD_CONSTRAINTS:
            continue
        if constraint.type == 'ARMATURE':
            target = next((target for target in constraint.targets if target.target == armature and target.subtarget), None)
            if target is not None:
                return constraint, target.subtarget
        elif getattr(constraint, "target", None) == armature and getattr(constraint, "subtarget", ""):
            return constraint, constraint.subtarget
    return None


def rig_meshes(armature, scene):
    """Meshes that move with arm: skinned to it, parented to it (or a bone), or pinned by a constraint."""
    meshes = []
    for obj in scene.objects:
        if obj.type != 'MESH' or obj.get("rigkit_blocky") or obj.get(HAND):   # (the Blocky look's blocks are only for posing, and Studio has its own fingers)
            continue
        skinned = any(modifier.type == 'ARMATURE' and modifier.object == armature for modifier in obj.modifiers)
        if skinned or obj.parent == armature or _holder(obj, armature) is not None:
            meshes.append(obj)
    return meshes


def shown_meshes(armature, scene):
    """-> (the rig's meshes you see, the names of its hidden ones). All of them when none is seen."""
    meshes = rig_meshes(armature, scene)
    seen = [mesh for mesh in meshes if mesh.visible_get()]
    return (seen, [mesh.name for mesh in meshes if mesh not in seen]) if seen else (meshes, [])


# ---------------------------------------------------------------- how big it is in Studio

def _own_studs(armature):
    """Studs in one Blender unit, for a rig that came from Studio: its armature's scale is all that changed. Else None"""
    scale = sum(armature.matrix_world.to_scale()) / 3.0
    if scale > 1e-6 and any("transform" in bone for bone in armature.data.bones):
        return 1.0 / scale
    return None


def rest_height(armature, scene):
    """How tall the rig stands in its rest pose, in Blender units (the parts you see)."""
    to_world, heights = armature.matrix_world, []
    for mesh in shown_meshes(armature, scene)[0]:
        if not mesh.data.vertices:
            continue
        points = np.empty(len(mesh.data.vertices) * 3, np.float32)   # (not bound_box: that one is of the pose)
        mesh.data.vertices.foreach_get("co", points)
        held = _holder(mesh, armature)
        bone = held[1] if held else mesh.parent_bone if mesh.parent == armature and mesh.parent_type == 'BONE' else ""
        place = mesh.matrix_world
        if bone in armature.pose.bones:   # where it is when its bone is at rest
            pose_bone = armature.pose.bones[bone]
            place = to_world @ pose_bone.bone.matrix_local @ (to_world @ pose_bone.matrix).inverted_safe() @ place
        up = points.reshape(-1, 3) @ np.array(place)[2, :3] + place[2][3]
        heights += [float(up.min()), float(up.max())]
    if not heights:   # no parts: from the bones
        heights = [(to_world @ point).z for bone in armature.data.bones for point in (bone.head_local, bone.tail_local)]
    return max(heights) - min(heights) if heights else 0.0


def studs_per_unit(armature, scene):
    """-> (studs in one Blender unit, how that is known: "said", "own", a rig's name, or "" when it isn't)"""
    said, tall = armature.get(HEIGHT, 0.0), rest_height(armature, scene)
    if said and tall > 1e-6:
        return said / tall, "said"
    studs, how = _own_studs(armature), "own"
    if studs is None:   # another rig in the file that came from Studio, scaled to fit this one
        found = [(not other.visible_get(), other.name, _own_studs(other)) for other in scene.objects if other.type == 'ARMATURE' and other != armature]
        _hidden, how, studs = min((one for one in found if one[2] is not None), default=(True, "", 1.0))
    return (1.0 if abs(studs - 1.0) < 1e-3 else studs), how


def size_line(armature, scene):
    """How big it comes in, for the panels"""
    studs, how = studs_per_unit(armature, scene)
    return "%.1f studs tall in Roblox%s" % (rest_height(armature, scene) * studs,
                                          {"said": ", as you set", "own": "", "": ""}.get(how, ", measured by %s" % how))


def frame_range(context):
    settings, scene = props(context), context.scene
    if settings.use_custom_range:
        return settings.frame_start, max(settings.frame_start, settings.frame_end)
    return scene.frame_start, scene.frame_end


def check(context, armature):
    """Cheap checks for the panel: what the export can't fix. -> list of warning strings."""
    warnings = []
    if armature is None:
        return ["Pick a rig: select an armature."]
    meshes = rig_meshes(armature, context.scene)
    if not meshes:
        warnings.append("No meshes follow this rig; the FBX would hold bones only.")
    elif not studs_per_unit(armature, context.scene)[1] and rest_height(armature, context.scene) < 1.5:
        warnings.append("Only %.1f studs tall in Roblox. Set its height with Size in Roblox." % rest_height(armature, context.scene))
    scale_x, scale_y, scale_z = armature.matrix_world.to_scale()
    if max(scale_x, scale_y, scale_z) - min(scale_x, scale_y, scale_z) > 1e-4 * max(scale_x, scale_y, scale_z):
        warnings.append("The armature is scaled unevenly; apply its scale (Ctrl+A) before animating.")
    roots = [bone for bone in armature.data.bones if bone.parent is None]
    if roots:
        head = armature.matrix_world @ roots[0].head_local
        if math.hypot(head.x, head.y) > 0.05:
            warnings.append("Root bone '%s' is %.2f m from the world origin; centre the rig there."
                        % (roots[0].name, math.hypot(head.x, head.y)))
    anim = armature.animation_data
    if anim is not None and anim.action is not None:
        bag = anim_utils.action_get_channelbag_for_slot(anim.action, anim.action_slot)
        if bag is not None and any(fcurve.data_path in {"location", "rotation_euler", "rotation_quaternion", "scale"}
                                  for fcurve in bag.fcurves):
            warnings.append("The armature object itself is keyed; Studio only sees bone motion. Key the root bone.")
    return warnings


def export_path(context, armature, suffix=""):
    settings = props(context)
    name = settings.export_name.strip() or (armature.name if armature is not None else "") or \
        os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "export"
    folder = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else bpy.app.tempdir
    return os.path.join(folder, "%s%s.fbx" % (bpy.path.clean_name(name), suffix))


# ---------------------------------------------------------------- the export copy

def _retarget(id_block, old, new):
    """Point every constraint, modifier and driver target of id_block from old to new."""
    anim = getattr(id_block, "animation_data", None)
    if anim is not None:
        for driver in anim.drivers:
            for variable in driver.driver.variables:
                for target in variable.targets:
                    if target.id == old:
                        target.id = new
    owners = list(getattr(id_block, "constraints", []))
    pose = getattr(id_block, "pose", None)
    if pose is not None:
        for pose_bone in pose.bones:
            owners.extend(pose_bone.constraints)
    for constraint in owners:
        if getattr(constraint, "target", None) == old:
            constraint.target = new
        if getattr(constraint, "pole_target", None) == old:
            constraint.pole_target = new
        for target in getattr(constraint, "targets", []):
            if target.target == old:
                target.target = new
    for modifier in getattr(id_block, "modifiers", []):
        if getattr(modifier, "object", None) == old:
            modifier.object = new


def _scale_bone_locations(action, slot, factor):
    bag = anim_utils.action_get_channelbag_for_slot(action, slot)
    if bag is None or abs(factor - 1.0) < 1e-9:
        return
    for fcurve in bag.fcurves:
        if fcurve.data_path.startswith("pose.bones[") and fcurve.data_path.endswith(".location"):
            for key in fcurve.keyframe_points:
                key.co.y *= factor
                key.handle_left.y *= factor
                key.handle_right.y *= factor
            noise.grow(fcurve, factor)
            fcurve.update()


def _poses(armature, frames, scene):
    """{bone: its matrix on each of the frames}, in armature space, with everything that moves it"""
    poses = {pose_bone.name: [] for pose_bone in armature.pose.bones}
    was = scene.frame_current
    for frame in frames:
        scene.frame_set(frame)
        for pose_bone in armature.pose.bones:
            poses[pose_bone.name].append(pose_bone.matrix.copy())
    scene.frame_set(was)
    return poses


def _bake(rig, matrix, poses, frames):
    """Key those poses on the copy, moved and sized by matrix. Its constraints and drivers go: many hold distances."""
    for driver in list(rig.animation_data.drivers):
        rig.animation_data.drivers.remove(driver)
    turn = matrix.to_quaternion().to_matrix().to_4x4()
    for name, own in poses.items():
        if name in rig.pose.bones:
            poses[name] = [Matrix.Translation(matrix @ pose.translation) @ turn @ pose.to_3x3().to_4x4() for pose in own]
    for fcurve in list(curves.fcurves(rig)):
        curves.channelbag(rig).fcurves.remove(fcurve)
    for pose_bone in rig.pose.bones:
        for constraint in list(pose_bone.constraints):
            pose_bone.constraints.remove(constraint)
        pose_bone.rotation_mode = 'QUATERNION'
        bone, parent, values, last = pose_bone.bone, pose_bone.parent, [], None
        for i, pose in enumerate(poses[pose_bone.name]):
            above = dict(parent_matrix=poses[parent.name][i], parent_matrix_local=parent.bone.matrix_local) if parent is not None else {}
            loc, rot, size = bone.convert_local_to_pose(pose, bone.matrix_local, invert=True, **above).decompose()
            if last is not None and rot.dot(last) < 0:
                rot.negate()
            last = rot
            values.append((*loc, *rot, *size))
        for channel, (path, index) in enumerate([("location", i) for i in range(3)] + [("rotation_quaternion", i) for i in range(4)] + [("scale", i) for i in range(3)]):
            fcurve = curves.ensure_fcurve(rig, pose_bone.path_from_id(path), index)
            fcurve.keyframe_points.add(len(frames))
            fcurve.keyframe_points.foreach_set("co", [number for frame, value in zip(frames, values) for number in (frame, value[channel])])
            fcurve.update()


def _free_name(name, taken):
    """A mesh's name that no bone has"""
    new = name + " Mesh"
    while new in taken or new in bpy.data.objects:
        new += "_"
    return new


def _skin_to_bone(mesh, armature, bone):
    """Weight every vertex of mesh 100% to bone and deform it with arm."""
    for group in list(mesh.vertex_groups):
        mesh.vertex_groups.remove(group)
    group = mesh.vertex_groups.new(name=bone)
    group.add(range(len(mesh.data.vertices)), 1.0, 'REPLACE')
    for modifier in list(mesh.modifiers):
        if modifier.type == 'ARMATURE':
            mesh.modifiers.remove(modifier)
    armature_modifier = mesh.modifiers.new("Armature", 'ARMATURE')
    armature_modifier.object = armature


def _limit_weights(mesh, armature):
    """Keep each vertex's 4 strongest bone weights, normalized (Roblox's skinning limit)."""
    bone_groups = {group.index for group in mesh.vertex_groups if group.name in armature.data.bones}
    if not bone_groups:
        return 0
    groups = mesh.vertex_groups
    fixed = 0
    drop = {}
    for vert in mesh.data.vertices:
        weights = [(element.weight, element.group) for element in vert.groups if element.group in bone_groups and element.weight > 0.0]
        weights.sort(reverse=True)
        keep = weights[:4]
        total = sum(weight for weight, _ in keep)
        if len(weights) > 4 or (total > 0 and abs(total - 1.0) > 1e-4):
            fixed += 1
            for weight, group_index in weights[4:]:
                drop.setdefault(group_index, []).append(vert.index)
            for weight, group_index in keep:
                groups[group_index].add([vert.index], weight / total, 'REPLACE')
    for group_index, vert_indices in drop.items():
        groups[group_index].remove(vert_indices)
    return fixed


class ExportCopy:
    """A throwaway copy of arm and its meshes, under the originals' names, transforms applied, every mesh
    skinned with at most 4 weights. Use as a context manager; the originals are untouched and get their names
    back on exit."""

    def __init__(self, context, arm, size=1.0, frames=()):
        """size: how many times bigger than in Blender. frames: the ones whose animation goes along"""
        self.context, self.arm, self.size, self.frames = context, arm, size, list(frames)
        self.objects, self.datas, self.actions, self.renamed = [], [], [], []
        self.info = {"meshes": 0, "skinned": 0, "weights": 0}

    def _copy(self, obj):
        copy = obj.copy()
        copy.data = obj.data.copy()
        from .blocky import strip
        strip(copy)   # the Blocky look is only for posing
        self.datas.append(copy.data)
        self.context.scene.collection.objects.link(copy)
        self.objects.append(copy)
        name = obj.name
        obj.name = name + TMP
        self.renamed.append(obj)
        copy.name = name
        return copy

    def __enter__(self):
        context, armature = self.context, self.arm
        meshes, self.info["hidden"] = shown_meshes(armature, context.scene)
        world = {obj: obj.matrix_world.copy() for obj in [armature] + meshes}
        held = {obj: _holder(obj, armature) for obj in meshes}
        bone_parent = {obj: obj.parent_bone for obj in meshes if obj.parent == armature and obj.parent_type == 'BONE'}
        # rest-pose world matrices of pinned / bone-parented parts: that is where their skin binds
        rest = {}
        if any(held.values()) or bone_parent:
            old = armature.data.pose_position
            armature.data.pose_position = 'REST'
            context.view_layer.update()
            rest = {obj: obj.matrix_world.copy() for obj in meshes if held[obj] or obj in bone_parent}
            armature.data.pose_position = old
            context.view_layer.update()

        bigger = Matrix.Scale(self.size, 4)
        poses = _poses(armature, self.frames, context.scene) if self.frames and self.size != 1.0 else None
        rig = self._copy(armature)
        anim = armature.animation_data
        if anim is not None and anim.action is not None:
            action = anim.action.copy()
            self.actions.append(action)
            rig.animation_data.action = action
            if anim.action_slot is not None and rig.animation_data.action_slot is None:
                rig.animation_data.action_slot = action.slots.get(anim.action_slot.identifier)
        _retarget(rig, armature, rig)
        if rig.parent is not None:
            rig.parent = None
        matrix = bigger @ world[armature]
        scale = sum(matrix.to_scale()) / 3.0
        rig.matrix_world = Matrix.Identity(4)
        rig.data.transform(matrix)
        from .hands import strip
        rig.hide_viewport = False
        strip(rig)
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        if poses is not None:
            if rig.animation_data is None or rig.animation_data.action is None:
                curves.ensure_action(rig, armature.name + TMP)
                self.actions.append(rig.animation_data.action)
            _bake(rig, matrix, poses, self.frames)
        elif rig.animation_data is not None and rig.animation_data.action is not None:
            _scale_bone_locations(rig.animation_data.action, rig.animation_data.action_slot, scale)

        for obj in meshes:
            copy = self._copy(obj)
            _retarget(copy, armature, rig)
            bone = (held[obj][1] if held[obj] else None) or bone_parent.get(obj)
            if held[obj]:
                copy.constraints.remove(copy.constraints[held[obj][0].name])
            rest_matrix = bigger @ rest.get(obj, world[obj])
            copy.parent = None
            copy.matrix_world = Matrix.Identity(4)
            copy.data.transform(rest_matrix)
            copy.parent = rig
            copy.parent_type = 'OBJECT'
            copy.matrix_parent_inverse = Matrix.Identity(4)
            copy.matrix_basis = Matrix.Identity(4)
            if bone:
                _skin_to_bone(copy, rig, bone)
                self.info["skinned"] += 1
            else:
                self.info["weights"] += _limit_weights(copy, rig)
            if copy.name in rig.data.bones and any(group.name != copy.name and group.name in rig.data.bones for group in copy.vertex_groups):
                copy.name = _free_name(copy.name, rig.data.bones)
                self.info["renamed"] = self.info.get("renamed", 0) + 1
            self.info["meshes"] += 1
        context.view_layer.update()
        self.rig = rig
        return self

    def __exit__(self, *exc):
        for obj in self.objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for data in self.datas:
            coll = bpy.data.armatures if isinstance(data, bpy.types.Armature) else bpy.data.meshes
            if data.users == 0:
                coll.remove(data)
        for action in self.actions:
            if action.users == 0:
                bpy.data.actions.remove(action)
        for obj in self.renamed:
            if obj.name.endswith(TMP):
                obj.name = obj.name[:-len(TMP)]
        return False


def export_fbx(context, armature, filepath, animation=True):
    """Write arm and its meshes to filepath (with the active action baked if animation). -> info dict."""
    scene = context.scene
    view_layer = context.view_layer
    prev_active = view_layer.objects.active
    prev_sel = [obj for obj in context.selected_objects]
    prev_mode = prev_active.mode if prev_active is not None else 'OBJECT'
    prev_frame = scene.frame_current
    prev_range = scene.frame_start, scene.frame_end
    first_frame, last_frame = frame_range(context)
    size, frames = studs_per_unit(armature, scene)[0], range(first_frame, last_frame + 1) if animation else ()
    tall = rest_height(armature, scene) * size
    if prev_mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    try:
        from .export_place import at_origin
        from .fbx_look import Look
        with at_origin(armature, range(first_frame, last_frame + 1)) if animation else contextlib.nullcontext(), \
                ExportCopy(context, armature, size, frames) as export_copy, \
                contextlib.closing(Look([obj for obj in export_copy.objects if obj.type == 'MESH'], export_copy.rig.name)) as look:
            for obj in context.selected_objects:
                obj.select_set(False)
            for obj in export_copy.objects:
                obj.hide_set(False)
                obj.select_set(True)
            view_layer.objects.active = export_copy.rig
            scene.frame_start, scene.frame_end = first_frame, last_frame
            os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
            bpy.ops.export_scene.fbx(filepath=filepath, **(ANIM_SETTINGS if animation else RIG_SETTINGS))
            info = dict(export_copy.info, tall=tall, lost=look.lost, frames=(first_frame, last_frame) if animation else None, path=filepath)
    finally:
        scene.frame_start, scene.frame_end = prev_range
        scene.frame_set(prev_frame)
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in prev_sel:
            if obj.name in view_layer.objects:
                obj.select_set(True)
        view_layer.objects.active = prev_active
        if prev_active is not None and prev_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=prev_mode)
    settings = props(context)
    settings.last_path = filepath
    settings.last_info = "%d mesh%s%s" % (info["meshes"], "" if info["meshes"] == 1 else "es",
                                   " · %d–%d" % info["frames"] if info["frames"] else " · rig only")
    return info


def quaternion_payload(context, armature):
    """The Roblox FBX Exporter's clipboard format (v2): every frame, each bone's rotation relative to its
    parent (roots: relative to rest) as [t, w, x, y, z], plus the bone hierarchy."""
    scene = context.scene
    first_frame, last_frame = frame_range(context)
    fps = max(scene.render.fps, 1)
    hierarchy = {pose_bone.name: pose_bone.parent.name if pose_bone.parent else None for pose_bone in armature.pose.bones}
    bones = {pose_bone.name: [] for pose_bone in armature.pose.bones}
    prev = scene.frame_current
    try:
        for frame in range(int(first_frame), int(last_frame) + 1):
            scene.frame_set(frame)
            seconds = round((frame - first_frame) / fps, 5)
            for pose_bone in armature.pose.bones:
                ref = pose_bone.parent.matrix if pose_bone.parent else pose_bone.bone.matrix_local
                turn = (ref.inverted() @ pose_bone.matrix).to_quaternion()
                bones[pose_bone.name].append([seconds, round(turn.w, 5), round(turn.x, 5), round(turn.y, 5), round(turn.z, 5)])
    finally:
        scene.frame_set(prev)
    action = armature.animation_data.action if armature.animation_data else None
    return {"v": 2, "n": action.name if action else armature.name, "f": fps, "h": hierarchy, "b": bones}


# ---------------------------------------------------------------- operators

def _need_rig(operator, context):
    armature = target_armature(context)
    if armature is None:
        operator.report({'WARNING'}, "Select an armature first")
    return armature


class RIGKIT_OT_fbx_export(bpy.types.Operator):
    """Export the rig and its meshes as an FBX Studio's 3D Importer takes as it is (works on a copy: transforms
    applied, parts skinned, 4 weights per vertex; your file is not changed)"""
    bl_idname = "rig_kit.fbx_export"
    bl_label = "Export FBX for Studio"
    bl_options = {'REGISTER'}

    animation: bpy.props.BoolProperty(name="Animation", default=True,
                                      description="Bake the active action into the FBX")
    ask: bpy.props.BoolProperty(name="Save As", default=False, options={'SKIP_SAVE'},
                                description="Pick where to save")
    filepath: bpy.props.StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    filter_glob: bpy.props.StringProperty(default="*.fbx", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return target_armature(context) is not None

    def invoke(self, context, event):
        if self.ask:
            armature = target_armature(context)
            self.filepath = export_path(context, armature, "" if self.animation else "_rig")
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        return self.execute(context)

    def execute(self, context):
        armature = _need_rig(self, context)
        if armature is None:
            return {'CANCELLED'}
        path = self.filepath or export_path(context, armature, "" if self.animation else "_rig")
        if not path.lower().endswith(".fbx"):
            path += ".fbx"
        try:
            info = export_fbx(context, armature, bpy.path.abspath(path), self.animation)
        except Exception as error:
            self.report({'ERROR'}, "FBX export failed: %s" % error)
            return {'CANCELLED'}
        extra = []
        if info["skinned"]:
            extra.append("%d part%s skinned" % (info["skinned"], "" if info["skinned"] == 1 else "s"))
        if info["weights"]:
            extra.append("%d vertices cut to 4 weights" % info["weights"])
        if info["tall"]:
            extra.append("%.1f studs tall" % info["tall"])
        if info["hidden"]:
            extra.append("left out, hidden: " + ", ".join(info["hidden"]))
        if info["lost"]:
            extra.append("no picture to take from " + ", ".join(info["lost"]))
        self.report({'INFO'}, "Saved %s%s" % (info["path"], (" (" + ", ".join(extra) + ")") if extra else ""))
        return {'FINISHED'}


class RIGKIT_OT_fbx_size(bpy.types.Operator):
    """How tall this rig is in Roblox. The FBX comes out that size; your file isn't changed"""
    bl_idname = "rig_kit.fbx_size"
    bl_label = "Size in Roblox"
    bl_options = {'REGISTER', 'UNDO'}

    height: bpy.props.FloatProperty(name="Studs tall", default=0.0, min=0.0, soft_max=100.0, precision=1,
                                    description="A Roblox character is about 5. 0 works it out: from the rig, or from another rig in the file that came from Studio")

    @classmethod
    def poll(cls, context):
        return target_armature(context) is not None

    def invoke(self, context, event):
        armature = target_armature(context)
        self.height = armature.get(HEIGHT, 0.0) or rest_height(armature, context.scene) * studs_per_unit(armature, context.scene)[0]
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        armature = _need_rig(self, context)
        if armature is None:
            return {'CANCELLED'}
        if self.height > 0.0:
            armature[HEIGHT] = self.height
        elif HEIGHT in armature:
            del armature[HEIGHT]
        self.report({'INFO'}, size_line(armature, context.scene))
        return {'FINISHED'}


class RIGKIT_OT_fbx_select_rig(bpy.types.Operator):
    """Select the rig's armature and every mesh that moves with it"""
    bl_idname = "rig_kit.fbx_select_rig"
    bl_label = "Select Rig Objects"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        armature = _need_rig(self, context)
        if armature is None:
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for obj in context.selected_objects:
            obj.select_set(False)
        objs = [armature] + rig_meshes(armature, context.scene)
        for obj in objs:
            obj.select_set(True)
        context.view_layer.objects.active = armature
        self.report({'INFO'}, "Selected %d object(s)" % len(objs))
        return {'FINISHED'}


class RIGKIT_OT_fbx_set_action(bpy.types.Operator):
    """Make this the rig's active action and export its frame range"""
    bl_idname = "rig_kit.fbx_set_action"
    bl_label = "Set Action"
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.StringProperty()

    def execute(self, context):
        armature = _need_rig(self, context)
        chosen = bpy.data.actions.get(self.action)
        if armature is None or chosen is None:
            if chosen is None:
                self.report({'WARNING'}, "No action named '%s'" % self.action)
            return {'CANCELLED'}
        if armature.animation_data is None:
            armature.animation_data_create()
        armature.animation_data.action = chosen
        if armature.animation_data.action_slot is None:
            slot = next((candidate for candidate in chosen.slots if candidate.target_id_type == 'OBJECT'), None)
            if slot is not None:
                armature.animation_data.action_slot = slot
        settings = props(context)
        first_frame, last_frame = chosen.frame_range
        settings.frame_start, settings.frame_end = int(first_frame), int(math.ceil(last_frame))
        settings.use_custom_range = True
        self.report({'INFO'}, "%s: frames %d–%d" % (chosen.name, settings.frame_start, settings.frame_end))
        return {'FINISHED'}


class RIGKIT_OT_fbx_copy_quaternions(bpy.types.Operator):
    """Copy the animation as the Roblox FBX Exporter's quaternion text (base64 JSON), for that add-on's Studio
    plugin. Mastery's own Studio plugin uses the Studio link or Send animation > Clipboard instead"""
    bl_idname = "rig_kit.fbx_copy_quaternions"
    bl_label = "Copy Quaternion Animation"

    @classmethod
    def poll(cls, context):
        return target_armature(context) is not None

    def execute(self, context):
        armature = _need_rig(self, context)
        if armature is None:
            return {'CANCELLED'}
        data = quaternion_payload(context, armature)
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        context.window_manager.clipboard = base64.b64encode(raw).decode("ascii")
        frames = len(next(iter(data["b"].values()), []))
        self.report({'INFO'}, "Copied %s: %d frames, %d bones" % (data["n"], frames, len(data["b"])))
        return {'FINISHED'}


class RIGKIT_OT_fbx_show_folder(bpy.types.Operator):
    """Open the folder of the last FBX export"""
    bl_idname = "rig_kit.fbx_show_folder"
    bl_label = "Show in Folder"

    @classmethod
    def poll(cls, context):
        return bool(props(context).last_path)

    def execute(self, context):
        folder = os.path.dirname(props(context).last_path)
        if not os.path.isdir(folder):
            self.report({'WARNING'}, "Folder is gone: %s" % folder)
            return {'CANCELLED'}
        bpy.ops.wm.path_open(filepath=folder)
        return {'FINISHED'}


class RIGKIT_PT_fbx(bpy.types.Panel):
    bl_label = "FBX Export"
    bl_idname = "RIGKIT_PT_fbx"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        settings = props(context)
        armature = target_armature(context)
        layout.label(text="Rig: " + (armature.name if armature else "none (select an armature)"), icon='ARMATURE_DATA')
        layout.prop(settings, "export_name", text="File Name")
        column = layout.column(align=True)
        column.label(text="Action")
        active = armature.animation_data.action if armature and armature.animation_data else None
        acts = [action for action in bpy.data.actions if not action.slots or any(slot.target_id_type == 'OBJECT' for slot in action.slots)]
        for action in acts:
            on = action == active
            column.operator("rig_kit.fbx_set_action", text=action.name, icon='RADIOBUT_ON' if on else 'RADIOBUT_OFF',
                         depress=on).action = action.name
        if not acts:
            column.label(text="No actions in this file")
        layout.prop(settings, "use_custom_range")
        if settings.use_custom_range:
            row = layout.row(align=True)
            row.prop(settings, "frame_start")
            row.prop(settings, "frame_end")
        else:
            layout.label(text="Scene range: %d–%d" % (context.scene.frame_start, context.scene.frame_end))
        if armature is not None:
            layout.operator("rig_kit.fbx_size", text=size_line(armature, context.scene), icon='EMPTY_SINGLE_ARROW')
        layout.operator("rig_kit.fbx_select_rig", icon='RESTRICT_SELECT_OFF')
        for anim, label in ((False, "Rig Only (no animation)"), (True, "Rig + Animation")):
            row = layout.row(align=True)
            button = row.operator("rig_kit.fbx_export", text=label, icon='EXPORT')
            button.animation = anim
            button = row.operator("rig_kit.fbx_export", text="", icon='FILEBROWSER')
            button.animation, button.ask = anim, True
        layout.operator("rig_kit.fbx_copy_quaternions", icon='COPYDOWN')
        for warning in check(context, armature) if armature else []:
            layout.label(text=warning, icon='ERROR')
        column = layout.column(align=True)
        column.scale_y = 0.8
        column.label(text="Exports use a copy: transforms applied, parts")
        column.label(text="skinned, 4 weights, one picture per mesh.")
        column.label(text="Hidden parts stay out. Your file is not changed.")
        column.label(text="Based on Roblox FBX Exporter (JOLLYShiginiii, Boof)")


class RigKitFbxProps(bpy.types.PropertyGroup):
    export_name: bpy.props.StringProperty(name="File Name", default="",
                                          description="FBX file name; blank uses the rig's name")
    use_custom_range: bpy.props.BoolProperty(name="Custom Frame Range", default=False,
                                             description="Export these frames instead of the scene's range")
    frame_start: bpy.props.IntProperty(name="Start", default=1, min=0)
    frame_end: bpy.props.IntProperty(name="End", default=60, min=0)
    last_path: bpy.props.StringProperty(options={'SKIP_SAVE'})
    last_info: bpy.props.StringProperty(options={'SKIP_SAVE'})


CLASSES = (RigKitFbxProps, RIGKIT_OT_fbx_export, RIGKIT_OT_fbx_size, RIGKIT_OT_fbx_select_rig, RIGKIT_OT_fbx_set_action,
           RIGKIT_OT_fbx_copy_quaternions, RIGKIT_OT_fbx_show_folder, RIGKIT_PT_fbx)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.rigkit_fbx = bpy.props.PointerProperty(type=RigKitFbxProps)


def unregister():
    del bpy.types.Scene.rigkit_fbx
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
