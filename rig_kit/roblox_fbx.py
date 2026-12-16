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
  - each vertex keeps its 4 strongest bone weights, normalized.
What it can't fix it reports: a root bone away from the world origin, a non-uniform armature scale, keys on the
armature object itself.
"""
import base64
import json
import math
import os

import bpy
from bpy_extras import anim_utils
from mathutils import Matrix

COMMON = dict(
    use_selection=True, use_visible=False, use_active_collection=False,
    object_types={'EMPTY', 'CAMERA', 'LIGHT', 'ARMATURE', 'MESH', 'OTHER'},
    use_custom_props=False, global_scale=1.0, apply_scale_options='FBX_SCALE_UNITS',
    axis_forward='-Z', axis_up='Y', apply_unit_scale=True, use_space_transform=True,
    mesh_smooth_type='FACE', use_subsurf=False, use_mesh_modifiers=True, use_mesh_edges=False,
    use_triangles=False, use_tspace=False, colors_type='SRGB', prioritize_active_color=False,
    primary_bone_axis='Y', secondary_bone_axis='X', armature_nodetype='NULL',
    use_armature_deform_only=False, add_leaf_bones=False, bake_space_transform=False,
)
RIG_SETTINGS = dict(COMMON, bake_anim=False)
ANIM_SETTINGS = dict(COMMON, bake_anim=True, bake_anim_use_all_bones=True, bake_anim_use_nla_strips=False,
                     bake_anim_use_all_actions=False, bake_anim_force_startend_keying=True, bake_anim_step=1.0,
                     bake_anim_simplify_factor=1.0)

HOLD_CONSTRAINTS = {'CHILD_OF', 'COPY_TRANSFORMS', 'ARMATURE'}
TMP = "~rkfbx"


# ---------------------------------------------------------------- finding the rig

def props(context):
    return context.scene.rigkit_fbx


def target_armature(context):
    """The Roblox panel's rig, else the active armature, else a selected one."""
    s = getattr(context.scene, "rbx_anim_settings", None)
    name = getattr(s, "rbx_anim_armature", "") if s is not None else ""
    ob = bpy.data.objects.get(name) if name else None
    if ob is not None and ob.type == 'ARMATURE' and context.scene.objects.get(ob.name) is not None:
        return ob
    ob = context.active_object
    if ob is not None and ob.type == 'ARMATURE':
        return ob
    return next((o for o in context.selected_objects if o.type == 'ARMATURE'), None)


def _holder(ob, arm):
    """The constraint that pins a mesh to one of arm's bones, or None."""
    for c in ob.constraints:
        if c.mute or c.type not in HOLD_CONSTRAINTS:
            continue
        if c.type == 'ARMATURE':
            t = next((t for t in c.targets if t.target == arm and t.subtarget), None)
            if t is not None:
                return c, t.subtarget
        elif getattr(c, "target", None) == arm and getattr(c, "subtarget", ""):
            return c, c.subtarget
    return None


def rig_meshes(arm, scene):
    """Meshes that move with arm: skinned to it, parented to it (or a bone), or pinned by a constraint."""
    out = []
    for ob in scene.objects:
        if ob.type != 'MESH':
            continue
        skinned = any(m.type == 'ARMATURE' and m.object == arm for m in ob.modifiers)
        if skinned or ob.parent == arm or _holder(ob, arm) is not None:
            out.append(ob)
    return out


def frame_range(context):
    p, sc = props(context), context.scene
    if p.use_custom_range:
        return p.frame_start, max(p.frame_start, p.frame_end)
    return sc.frame_start, sc.frame_end


def check(context, arm):
    """Cheap checks for the panel: what the export can't fix. -> list of warning strings."""
    warn = []
    if arm is None:
        return ["Pick a rig: select an armature."]
    meshes = rig_meshes(arm, context.scene)
    if not meshes:
        warn.append("No meshes follow this rig; the FBX would hold bones only.")
    sx, sy, sz = arm.matrix_world.to_scale()
    if max(sx, sy, sz) - min(sx, sy, sz) > 1e-4 * max(sx, sy, sz):
        warn.append("The armature is scaled unevenly; apply its scale (Ctrl+A) before animating.")
    roots = [b for b in arm.data.bones if b.parent is None]
    if roots:
        head = arm.matrix_world @ roots[0].head_local
        if math.hypot(head.x, head.y) > 0.05:
            warn.append("Root bone '%s' is %.2f m from the world origin; centre the rig there."
                        % (roots[0].name, math.hypot(head.x, head.y)))
    ad = arm.animation_data
    if ad is not None and ad.action is not None:
        cb = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
        if cb is not None and any(fc.data_path in {"location", "rotation_euler", "rotation_quaternion", "scale"}
                                  for fc in cb.fcurves):
            warn.append("The armature object itself is keyed; Studio only sees bone motion. Key the root bone.")
    return warn


def export_path(context, arm, suffix=""):
    p = props(context)
    name = p.export_name.strip() or (arm.name if arm is not None else "") or \
        os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "export"
    folder = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else bpy.app.tempdir
    return os.path.join(folder, "%s%s.fbx" % (bpy.path.clean_name(name), suffix))


# ---------------------------------------------------------------- the export copy

def _retarget(id_block, old, new):
    """Point every constraint, modifier and driver target of id_block from old to new."""
    ad = getattr(id_block, "animation_data", None)
    if ad is not None:
        for d in ad.drivers:
            for v in d.driver.variables:
                for t in v.targets:
                    if t.id == old:
                        t.id = new
    owners = list(getattr(id_block, "constraints", []))
    pose = getattr(id_block, "pose", None)
    if pose is not None:
        for pb in pose.bones:
            owners.extend(pb.constraints)
    for c in owners:
        if getattr(c, "target", None) == old:
            c.target = new
        if getattr(c, "pole_target", None) == old:
            c.pole_target = new
        for t in getattr(c, "targets", []):
            if t.target == old:
                t.target = new
    for m in getattr(id_block, "modifiers", []):
        if getattr(m, "object", None) == old:
            m.object = new


def _scale_bone_locations(action, slot, factor):
    cb = anim_utils.action_get_channelbag_for_slot(action, slot)
    if cb is None or abs(factor - 1.0) < 1e-9:
        return
    for fc in cb.fcurves:
        if fc.data_path.startswith("pose.bones[") and fc.data_path.endswith(".location"):
            for kp in fc.keyframe_points:
                kp.co.y *= factor
                kp.handle_left.y *= factor
                kp.handle_right.y *= factor
            fc.update()


def _skin_to_bone(mesh, arm, bone):
    """Weight every vertex of mesh 100% to bone and deform it with arm."""
    for vg in list(mesh.vertex_groups):
        mesh.vertex_groups.remove(vg)
    vg = mesh.vertex_groups.new(name=bone)
    vg.add(range(len(mesh.data.vertices)), 1.0, 'REPLACE')
    for m in list(mesh.modifiers):
        if m.type == 'ARMATURE':
            mesh.modifiers.remove(m)
    mod = mesh.modifiers.new("Armature", 'ARMATURE')
    mod.object = arm


def _limit_weights(mesh, arm):
    """Keep each vertex's 4 strongest bone weights, normalized (Roblox's skinning limit)."""
    bone_groups = {vg.index for vg in mesh.vertex_groups if vg.name in arm.data.bones}
    if not bone_groups:
        return 0
    groups = mesh.vertex_groups
    fixed = 0
    drop = {}
    for v in mesh.data.vertices:
        ws = [(g.weight, g.group) for g in v.groups if g.group in bone_groups and g.weight > 0.0]
        ws.sort(reverse=True)
        keep = ws[:4]
        total = sum(w for w, _ in keep)
        if len(ws) > 4 or (total > 0 and abs(total - 1.0) > 1e-4):
            fixed += 1
            for w, gi in ws[4:]:
                drop.setdefault(gi, []).append(v.index)
            for w, gi in keep:
                groups[gi].add([v.index], w / total, 'REPLACE')
    for gi, idx in drop.items():
        groups[gi].remove(idx)
    return fixed


class ExportCopy:
    """A throwaway copy of arm and its meshes, under the originals' names, transforms applied, every mesh
    skinned with at most 4 weights. Use as a context manager; the originals are untouched and get their names
    back on exit."""

    def __init__(self, context, arm):
        self.context, self.arm = context, arm
        self.objects, self.datas, self.actions, self.renamed = [], [], [], []
        self.info = {"meshes": 0, "skinned": 0, "weights": 0}

    def _copy(self, ob):
        c = ob.copy()
        c.data = ob.data.copy()
        self.datas.append(c.data)
        self.context.scene.collection.objects.link(c)
        self.objects.append(c)
        name = ob.name
        ob.name = name + TMP
        self.renamed.append(ob)
        c.name = name
        return c

    def __enter__(self):
        ctx, arm = self.context, self.arm
        meshes = rig_meshes(arm, ctx.scene)
        world = {ob: ob.matrix_world.copy() for ob in [arm] + meshes}
        held = {ob: _holder(ob, arm) for ob in meshes}
        bone_parent = {ob: ob.parent_bone for ob in meshes if ob.parent == arm and ob.parent_type == 'BONE'}
        # rest-pose world matrices of pinned / bone-parented parts: that is where their skin binds
        rest = {}
        if any(held.values()) or bone_parent:
            old = arm.data.pose_position
            arm.data.pose_position = 'REST'
            ctx.view_layer.update()
            rest = {ob: ob.matrix_world.copy() for ob in meshes if held[ob] or ob in bone_parent}
            arm.data.pose_position = old
            ctx.view_layer.update()

        a = self._copy(arm)
        ad = arm.animation_data
        if ad is not None and ad.action is not None:
            act = ad.action.copy()
            self.actions.append(act)
            a.animation_data.action = act
            if ad.action_slot is not None and a.animation_data.action_slot is None:
                a.animation_data.action_slot = act.slots.get(ad.action_slot.identifier)
        _retarget(a, arm, a)
        if a.parent is not None:
            a.parent = None
        m = world[arm]
        scale = sum(m.to_scale()) / 3.0
        a.matrix_world = Matrix.Identity(4)
        a.data.transform(m)
        if a.animation_data is not None and a.animation_data.action is not None:
            _scale_bone_locations(a.animation_data.action, a.animation_data.action_slot, scale)

        for ob in meshes:
            c = self._copy(ob)
            _retarget(c, arm, a)
            bone = (held[ob][1] if held[ob] else None) or bone_parent.get(ob)
            if held[ob]:
                c.constraints.remove(c.constraints[held[ob][0].name])
            mw = rest.get(ob, world[ob])
            c.parent = None
            c.matrix_world = Matrix.Identity(4)
            c.data.transform(mw)
            c.parent = a
            c.parent_type = 'OBJECT'
            c.matrix_parent_inverse = Matrix.Identity(4)
            c.matrix_basis = Matrix.Identity(4)
            if bone:
                _skin_to_bone(c, a, bone)
                self.info["skinned"] += 1
            else:
                self.info["weights"] += _limit_weights(c, a)
            self.info["meshes"] += 1
        ctx.view_layer.update()
        self.rig = a
        return self

    def __exit__(self, *exc):
        for ob in self.objects:
            bpy.data.objects.remove(ob, do_unlink=True)
        for d in self.datas:
            coll = bpy.data.armatures if isinstance(d, bpy.types.Armature) else bpy.data.meshes
            if d.users == 0:
                coll.remove(d)
        for act in self.actions:
            if act.users == 0:
                bpy.data.actions.remove(act)
        for ob in self.renamed:
            if ob.name.endswith(TMP):
                ob.name = ob.name[:-len(TMP)]
        return False


def export_fbx(context, arm, filepath, animation=True):
    """Write arm and its meshes to filepath (with the active action baked if animation). -> info dict."""
    sc = context.scene
    view_layer = context.view_layer
    prev_active = view_layer.objects.active
    prev_sel = [o for o in context.selected_objects]
    prev_mode = prev_active.mode if prev_active is not None else 'OBJECT'
    prev_frame = sc.frame_current
    prev_range = sc.frame_start, sc.frame_end
    fs, fe = frame_range(context)
    if prev_mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    try:
        with ExportCopy(context, arm) as cp:
            for o in context.selected_objects:
                o.select_set(False)
            for o in cp.objects:
                o.hide_set(False)
                o.select_set(True)
            view_layer.objects.active = cp.rig
            sc.frame_start, sc.frame_end = fs, fe
            os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
            bpy.ops.export_scene.fbx(filepath=filepath, **(ANIM_SETTINGS if animation else RIG_SETTINGS))
            info = dict(cp.info, frames=(fs, fe) if animation else None, path=filepath)
    finally:
        sc.frame_start, sc.frame_end = prev_range
        sc.frame_set(prev_frame)
        for o in context.selected_objects:
            o.select_set(False)
        for o in prev_sel:
            if o.name in view_layer.objects:
                o.select_set(True)
        view_layer.objects.active = prev_active
        if prev_active is not None and prev_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=prev_mode)
    p = props(context)
    p.last_path = filepath
    p.last_info = "%d mesh%s%s" % (info["meshes"], "" if info["meshes"] == 1 else "es",
                                   " · %d–%d" % info["frames"] if info["frames"] else " · rig only")
    return info


def quaternion_payload(context, arm):
    """The Roblox FBX Exporter's clipboard format (v2): every frame, each bone's rotation relative to its
    parent (roots: relative to rest) as [t, w, x, y, z], plus the bone hierarchy."""
    sc = context.scene
    fs, fe = frame_range(context)
    fps = max(sc.render.fps, 1)
    hierarchy = {pb.name: pb.parent.name if pb.parent else None for pb in arm.pose.bones}
    bones = {pb.name: [] for pb in arm.pose.bones}
    prev = sc.frame_current
    try:
        for f in range(int(fs), int(fe) + 1):
            sc.frame_set(f)
            t = round((f - fs) / fps, 5)
            for pb in arm.pose.bones:
                ref = pb.parent.matrix if pb.parent else pb.bone.matrix_local
                q = (ref.inverted() @ pb.matrix).to_quaternion()
                bones[pb.name].append([t, round(q.w, 5), round(q.x, 5), round(q.y, 5), round(q.z, 5)])
    finally:
        sc.frame_set(prev)
    action = arm.animation_data.action if arm.animation_data else None
    return {"v": 2, "n": action.name if action else arm.name, "f": fps, "h": hierarchy, "b": bones}


# ---------------------------------------------------------------- operators

def _need_rig(op, context):
    arm = target_armature(context)
    if arm is None:
        op.report({'WARNING'}, "Select an armature first")
    return arm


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
            arm = target_armature(context)
            self.filepath = export_path(context, arm, "" if self.animation else "_rig")
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        return self.execute(context)

    def execute(self, context):
        arm = _need_rig(self, context)
        if arm is None:
            return {'CANCELLED'}
        path = self.filepath or export_path(context, arm, "" if self.animation else "_rig")
        if not path.lower().endswith(".fbx"):
            path += ".fbx"
        try:
            info = export_fbx(context, arm, bpy.path.abspath(path), self.animation)
        except Exception as e:
            self.report({'ERROR'}, "FBX export failed: %s" % e)
            return {'CANCELLED'}
        extra = []
        if info["skinned"]:
            extra.append("%d part%s skinned" % (info["skinned"], "" if info["skinned"] == 1 else "s"))
        if info["weights"]:
            extra.append("%d vertices cut to 4 weights" % info["weights"])
        self.report({'INFO'}, "Saved %s%s" % (info["path"], (" (" + ", ".join(extra) + ")") if extra else ""))
        return {'FINISHED'}


class RIGKIT_OT_fbx_select_rig(bpy.types.Operator):
    """Select the rig's armature and every mesh that moves with it"""
    bl_idname = "rig_kit.fbx_select_rig"
    bl_label = "Select Rig Objects"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        arm = _need_rig(self, context)
        if arm is None:
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for o in context.selected_objects:
            o.select_set(False)
        objs = [arm] + rig_meshes(arm, context.scene)
        for o in objs:
            o.select_set(True)
        context.view_layer.objects.active = arm
        self.report({'INFO'}, "Selected %d object(s)" % len(objs))
        return {'FINISHED'}


class RIGKIT_OT_fbx_set_action(bpy.types.Operator):
    """Make this the rig's active action and export its frame range"""
    bl_idname = "rig_kit.fbx_set_action"
    bl_label = "Set Action"
    bl_options = {'REGISTER', 'UNDO'}

    action: bpy.props.StringProperty()

    def execute(self, context):
        arm = _need_rig(self, context)
        act = bpy.data.actions.get(self.action)
        if arm is None or act is None:
            if act is None:
                self.report({'WARNING'}, "No action named '%s'" % self.action)
            return {'CANCELLED'}
        if arm.animation_data is None:
            arm.animation_data_create()
        arm.animation_data.action = act
        if arm.animation_data.action_slot is None:
            slot = next((s for s in act.slots if s.target_id_type == 'OBJECT'), None)
            if slot is not None:
                arm.animation_data.action_slot = slot
        p = props(context)
        fs, fe = act.frame_range
        p.frame_start, p.frame_end = int(fs), int(math.ceil(fe))
        p.use_custom_range = True
        self.report({'INFO'}, "%s: frames %d–%d" % (act.name, p.frame_start, p.frame_end))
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
        arm = _need_rig(self, context)
        if arm is None:
            return {'CANCELLED'}
        data = quaternion_payload(context, arm)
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
        lay = self.layout
        p = props(context)
        arm = target_armature(context)
        lay.label(text="Rig: " + (arm.name if arm else "none (select an armature)"), icon='ARMATURE_DATA')
        lay.prop(p, "export_name", text="File Name")
        col = lay.column(align=True)
        col.label(text="Action")
        active = arm.animation_data.action if arm and arm.animation_data else None
        acts = [a for a in bpy.data.actions if not a.slots or any(s.target_id_type == 'OBJECT' for s in a.slots)]
        for a in acts:
            on = a == active
            col.operator("rig_kit.fbx_set_action", text=a.name, icon='RADIOBUT_ON' if on else 'RADIOBUT_OFF',
                         depress=on).action = a.name
        if not acts:
            col.label(text="No actions in this file")
        lay.prop(p, "use_custom_range")
        if p.use_custom_range:
            row = lay.row(align=True)
            row.prop(p, "frame_start")
            row.prop(p, "frame_end")
        else:
            lay.label(text="Scene range: %d–%d" % (context.scene.frame_start, context.scene.frame_end))
        lay.operator("rig_kit.fbx_select_rig", icon='RESTRICT_SELECT_OFF')
        for anim, label in ((False, "Rig Only (no animation)"), (True, "Rig + Animation")):
            row = lay.row(align=True)
            op = row.operator("rig_kit.fbx_export", text=label, icon='EXPORT')
            op.animation = anim
            op = row.operator("rig_kit.fbx_export", text="", icon='FILEBROWSER')
            op.animation, op.ask = anim, True
        lay.operator("rig_kit.fbx_copy_quaternions", icon='COPYDOWN')
        for w in check(context, arm) if arm else []:
            lay.label(text=w, icon='ERROR')
        col = lay.column(align=True)
        col.scale_y = 0.8
        col.label(text="Exports use a copy: transforms applied, parts")
        col.label(text="skinned, 4 weights. Your file is not changed.")
        col.label(text="Based on Roblox FBX Exporter (JOLLYShiginiii, Boof)")


class RigKitFbxProps(bpy.types.PropertyGroup):
    export_name: bpy.props.StringProperty(name="File Name", default="",
                                          description="FBX file name; blank uses the rig's name")
    use_custom_range: bpy.props.BoolProperty(name="Custom Frame Range", default=False,
                                             description="Export these frames instead of the scene's range")
    frame_start: bpy.props.IntProperty(name="Start", default=1, min=0)
    frame_end: bpy.props.IntProperty(name="End", default=60, min=0)
    last_path: bpy.props.StringProperty(options={'SKIP_SAVE'})
    last_info: bpy.props.StringProperty(options={'SKIP_SAVE'})


CLASSES = (RigKitFbxProps, RIGKIT_OT_fbx_export, RIGKIT_OT_fbx_select_rig, RIGKIT_OT_fbx_set_action,
           RIGKIT_OT_fbx_copy_quaternions, RIGKIT_OT_fbx_show_folder, RIGKIT_PT_fbx)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.rigkit_fbx = bpy.props.PointerProperty(type=RigKitFbxProps)


def unregister():
    del bpy.types.Scene.rigkit_fbx
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
