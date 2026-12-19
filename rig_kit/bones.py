"""Bone Collections: packs of bones you can show / hide, assign to, and select, from the HUD.

Built on Blender's own bone collections (Armature > Bone Collections), so hiding works in every editor, survives
without the add-on, and export ignores it. A bone stays visible while any collection it is in is visible.
"""
import bpy

from . import dock_icons, hud


def rig_of(context):
    """The armature the panel works on: the active object, or the owner of the active pose bone."""
    obj = context.object
    if obj is not None and obj.type == 'ARMATURE':
        return obj
    pose_bone = getattr(context, "active_pose_bone", None)
    return pose_bone.id_data if pose_bone is not None else None


def walk(collections, depth=0):
    for collection in collections:
        yield collection, depth
        yield from walk(collection.children, depth + 1)


def selected_bones(obj):
    """Selected bones: edit bones in Edit Mode, pose bones' bones otherwise."""
    if obj.mode == 'EDIT':
        return [edit_bone for edit_bone in obj.data.edit_bones if edit_bone.select]
    return [pose_bone.bone for pose_bone in obj.pose.bones if pose_bone.select]


def active_coll(obj):
    return obj.data.collections.active if obj is not None else None


class _RigOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return rig_of(context) is not None


class RIGKIT_OT_bcoll_new(_RigOp, bpy.types.Operator):
    """New bone collection holding the selected bones"""
    bl_idname = "rig_kit.bcoll_new"
    bl_label = "New Bone Collection"

    def execute(self, context):
        obj = rig_of(context)
        armature = obj.data
        number = len(armature.collections_all) + 1
        names = {collection.name for collection in armature.collections_all}
        while f"Collection {number}" in names:
            number += 1
        coll = armature.collections.new(f"Collection {number}")
        bones = selected_bones(obj)
        for bone in bones:
            coll.assign(bone)
        armature.collections.active = coll
        self.report({'INFO'}, f"{coll.name}: {len(bones)} bone(s)")
        return {'FINISHED'}


class RIGKIT_OT_bcoll_rename(_RigOp, bpy.types.Operator):
    """Rename the active bone collection"""
    bl_idname = "rig_kit.bcoll_rename"
    bl_label = "Rename Bone Collection"

    name: bpy.props.StringProperty(name="Name", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return active_coll(rig_of(context)) is not None

    def invoke(self, context, event):
        self.name = active_coll(rig_of(context)).name
        return context.window_manager.invoke_props_dialog(self, width=260, title="Rename Collection")

    def draw(self, context):
        self.layout.activate_init = True   # the field starts in typing mode, text selected
        self.layout.prop(self, "name", text="")

    def execute(self, context):
        coll = active_coll(rig_of(context))
        name = self.name.strip()
        if not name:
            self.report({'WARNING'}, "A collection needs a name")
            return {'CANCELLED'}
        coll.name = name
        return {'FINISHED'}


class RIGKIT_OT_bcoll_delete(_RigOp, bpy.types.Operator):
    """Delete the active bone collection (its bones stay; they just leave it)"""
    bl_idname = "rig_kit.bcoll_delete"
    bl_label = "Delete Bone Collection"

    @classmethod
    def poll(cls, context):
        return active_coll(rig_of(context)) is not None

    def execute(self, context):
        armature = rig_of(context).data
        coll = armature.collections.active
        order = [collection for collection, _ in walk(armature.collections)]
        i = order.index(coll)
        armature.collections.remove(coll)
        rest = [collection for collection, _ in walk(armature.collections)]
        if rest:
            armature.collections.active = rest[min(i, len(rest) - 1)]
        return {'FINISHED'}


class RIGKIT_OT_bcoll_assign(_RigOp, bpy.types.Operator):
    """Put the selected bones in the active collection"""
    bl_idname = "rig_kit.bcoll_assign"
    bl_label = "Assign to Collection"

    unassign: bpy.props.BoolProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return active_coll(rig_of(context)) is not None

    def execute(self, context):
        obj = rig_of(context)
        coll = active_coll(obj)
        bones = selected_bones(obj)
        if not bones:
            self.report({'WARNING'}, "Select bones first")
            return {'CANCELLED'}
        for bone in bones:
            if self.unassign:
                coll.unassign(bone)
            else:
                coll.assign(bone)
        self.report({'INFO'}, f"{len(bones)} bone(s) {'taken out of' if self.unassign else 'put in'} {coll.name}")
        return {'FINISHED'}


class RIGKIT_OT_bcoll_select(_RigOp, bpy.types.Operator):
    """Select the bones in the active collection (Shift: add to the selection)"""
    bl_idname = "rig_kit.bcoll_select"
    bl_label = "Select Collection's Bones"

    extend: bpy.props.BoolProperty(name="Extend", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return active_coll(rig_of(context)) is not None

    def invoke(self, context, event):
        self.extend = event.shift
        return self.execute(context)

    def execute(self, context):
        obj = rig_of(context)
        coll = active_coll(obj)
        names = {bone.name for bone in coll.bones}
        if obj.mode == 'EDIT':
            for edit_bone in obj.data.edit_bones:
                on = edit_bone.name in names
                if on or not self.extend:
                    edit_bone.select = edit_bone.select_head = edit_bone.select_tail = on
        else:
            for pose_bone in obj.pose.bones:
                on = pose_bone.name in names
                if on or not self.extend:
                    pose_bone.select = on
        if not coll.is_visible_effectively:
            self.report({'INFO'}, f"{coll.name} is hidden; its bones are selected but not shown")
        return {'FINISHED'}


class RIGKIT_OT_bcoll_activate(_RigOp, bpy.types.Operator):
    """Make this the active bone collection"""
    bl_idname = "rig_kit.bcoll_activate"
    bl_label = "Activate Bone Collection"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    name: bpy.props.StringProperty()

    def execute(self, context):
        armature = rig_of(context).data
        coll = armature.collections_all.get(self.name)
        if coll is None:
            return {'CANCELLED'}
        armature.collections.active = coll
        return {'FINISHED'}


class RIGKIT_OT_bcoll_visibility(_RigOp, bpy.types.Operator):
    """Show or hide this collection's bones"""
    bl_idname = "rig_kit.bcoll_visibility"
    bl_label = "Show / Hide Bone Collection"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    name: bpy.props.StringProperty()

    def execute(self, context):
        coll = rig_of(context).data.collections_all.get(self.name)
        if coll is None:
            return {'CANCELLED'}
        coll.is_visible = not coll.is_visible
        return {'FINISHED'}


# ---------------------------------------------------------------- the HUD panel


_view = {"offset": 0, "active": None}   # list scroll; per session, kept out of RNA so drawing never writes data


def _scroll(delta):
    _view["offset"] = max(0, _view["offset"] + delta)


def build(builder, context):
    obj = rig_of(context)
    if obj is None:
        builder.text("Select an armature to see its bone collections.", color="text")
        return
    armature = obj.data
    active = armature.collections.active
    collections = list(walk(armature.collections))
    rows = [{"text": "    " * depth + collection.name, "note": str(len(collection.bones)), "on": collection == active, "muted": not collection.is_visible,
             "pick": ("op", "rig_kit.bcoll_activate", {"name": collection.name}), "eye": collection.is_visible,
             "eye_action": ("op", "rig_kit.bcoll_visibility", {"name": collection.name})} for collection, depth in collections]
    view_key = (armature.name, active.name if active else None)
    if view_key != _view["active"]:
        _view["active"] = view_key   # the active collection changed (here or elsewhere): bring it into view
        if active is not None:
            active_index = next(i for i, (collection, _) in enumerate(collections) if collection == active)
            if not _view["offset"] <= active_index < _view["offset"] + 6:
                _view["offset"] = active_index // 3 * 3
    _view["offset"] = min(_view["offset"], max(0, -(-(len(rows) - 6) // 3) * 3))
    builder.listing("Collections", "bcoll", rows, 190.0, _view["offset"], _scroll,
              empty="No collections yet. Select bones, then press New.")
    has_active = active is not None
    n_sel = len(selected_bones(obj)) if obj.mode in {'POSE', 'EDIT', 'OBJECT'} else 0
    disabled = {"disabled": True}
    builder.block("This collection", 200.0)
    builder.buttons([
        ("bcoll:select", "Select", ("op", "rig_kit.bcoll_select", {}), {"style": "primary"} if has_active and len(active.bones) else disabled),
        ("bcoll:new", "New", ("op", "rig_kit.bcoll_new", {}), {}),
        ("bcoll:assign", "Assign", ("op", "rig_kit.bcoll_assign", {}), {} if has_active and n_sel else disabled),
        ("bcoll:rename", "Rename", ("op", "rig_kit.bcoll_rename", {}), {} if has_active else disabled),
        ("bcoll:remove", "Remove", ("op", "rig_kit.bcoll_assign", {"unassign": True}), {} if has_active and n_sel else disabled),
        ("bcoll:delete", "Delete", ("op", "rig_kit.bcoll_delete", {}), {} if has_active else disabled),
    ], cols=2)


CLASSES = (RIGKIT_OT_bcoll_new, RIGKIT_OT_bcoll_rename, RIGKIT_OT_bcoll_delete, RIGKIT_OT_bcoll_assign,
           RIGKIT_OT_bcoll_select, RIGKIT_OT_bcoll_activate, RIGKIT_OT_bcoll_visibility)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hud.add_panel("bones", "Bone Collections", "Bones", dock_icons.BONES, build, order=20)


def unregister():
    hud.remove_panel("bones")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
