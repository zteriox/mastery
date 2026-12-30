# SPDX-License-Identifier: GPL-3.0-or-later
"""Roblox: Mastery's HUD panel over RBXMonkey (rig_kit/roblox, GPL-3, by Cautioned).

Connect is the Studio link (RBXMonkey's live sync server; Mastery's Studio plugin or RBXMonkey's own connects to
it). The card has two pages: Rig (get one into Blender) and Animation (save it to Studio, copy it, FBX both ways).
FK / IK live in the Rig card (controls.py). Everything else (face controls, centre of mass, emote checks, account, deform scale) stays in the
sidebar panel, Mastery > Roblox.
If the standalone RBXMonkey extension is on, Mastery's copy does not register (same operators, properties and
ports) and the panel says so.
"""
import bpy

from . import dock_icons, hud, older

_skipped = False      # the standalone RBXMonkey was on when Mastery registered
_registered = False   # Mastery's copy of RBXMonkey is registered

PAGES = (('RIG', "Rig"), ('ANIM', "Animation"))
PRIORITIES = ("Idle", "Movement", "Action", "Core")


def _rbx():
    from . import roblox
    return roblox


def _settings(context):
    return getattr(context.scene, "rbx_anim_settings", None)


def _can(idname):
    """Poll an operator in the current context (False if it does not exist)."""
    module, name = idname.split(".")
    try:
        return bool(getattr(getattr(bpy.ops, module), name).poll())
    except Exception:
        return False


def rig_kind(armature):
    """R6 / R15 / '<n> bones' for an armature."""
    names = set(armature.data.bones.keys())
    if "UpperTorso" in names or "LowerTorso" in names:
        return "R15"
    if "Torso" in names and ("Left Arm" in names or "Right Arm" in names):
        return "R6"
    return "%d bones" % len(names)


def studio_status():
    from .roblox.server import studio_status as status
    return status()


def _server_port(context):
    settings = _settings(context)
    return settings.rbx_server_port if settings is not None else 31337


def _toggle_link():
    if studio_status() == "off":
        bpy.ops.rig_kit.roblox_server_start('EXEC_DEFAULT')
    else:
        bpy.ops.rig_kit.roblox_server_stop('EXEC_DEFAULT')
    hud.tag_redraw()


def _use_rig(name):
    def run():
        settings = _settings(bpy.context)
        try:
            from .roblox.core.utils import invalidate_armature_cache
            invalidate_armature_cache()  # RBXMonkey caches the armature list for a few seconds
            settings.rbx_anim_armature = name
        except Exception:
            pass
        hud.tag_redraw()
    return run


def _set_page(value):
    bpy.context.window_manager.rigkit_rbx_page = value


def _ik_value(context):
    """IK_FK of the selected IK targets (1 IK, 0 FK), or None."""
    obj = context.active_object
    if obj is None or obj.type != 'ARMATURE' or obj.mode != 'POSE':
        return None
    from .roblox.core.utils import pose_bone_selected
    values = [pose_bone["IK_FK"] for pose_bone in obj.pose.bones
            if pose_bone_selected(pose_bone) and pose_bone.name.endswith("-IKTarget") and "IK_FK" in pose_bone]
    return (sum(values) / len(values)) if values else None


def status(context):
    """The title row's right side on every card: what is being edited, and the Studio link."""
    from .controls import rig_of
    obj = rig_of(context)
    what = ""
    if obj is not None:
        pose_bone = context.active_pose_bone if context.active_object == obj else None
        kind = rig_kind(obj)
        what = (kind if kind in ("R6", "R15") else obj.name) + (", " + hud.plain(pose_bone.name) if pose_bone is not None else "")
    return what, None if _skipped else {"connected": "on"}.get(studio_status(), studio_status())


def build(builder, context):
    if _skipped:
        builder.text("The separate RBXMonkey extension is still on. Turn it off in Preferences > Add-ons, then turn "
               "Mastery off and on.", color="text")
        return
    wm = context.window_manager
    settings = _settings(context)
    disabled = {"disabled": True}
    rig = bpy.data.objects.get(settings.rbx_anim_armature) if settings is not None and settings.rbx_anim_armature else None
    rig = rig if rig is not None and rig.type == 'ARMATURE' else None
    link = studio_status()
    builder.block("Studio link", 190.0)
    builder.switch("rbx:link", "Connect", link != "off", _toggle_link)
    builder.pair("Studio", {"off": "off", "waiting": "waiting · port %d" % _server_port(context), "connected": "connected"}[link])
    builder.buttons([("rbx:pick_rig", "Rig: %s · %s  ▾" % (rig.name, rig_kind(rig)) if rig is not None else "Pick a rig  ▾",
                      ("op", "rig_kit.pick_export_rig", {}), {})])
    (_build_rig if wm.rigkit_rbx_page == 'RIG' else _build_anim)(builder, context, disabled)


def _build_rig(builder, context, disabled):
    """Get a rig into Blender."""
    builder.block("Bring a rig in", 130.0)
    builder.buttons([
        ("rbx:import_rbxm", "Import .rbxm", ("op", "object.rbxanims_import_rbxm", {}), {"style": "primary"}),
        ("rbx:genrig", "Build rig", ("op", "object.rbxanims_genrig", {}), {} if _can("object.rbxanims_genrig") else disabled),
    ])
    from . import missing_parts
    missing_parts.build(builder)
    builder.block("Plain rig", 100.0)
    builder.buttons([("rbx:new_r6", "New R6", ("op", "rig_kit.new_rig", {"kind": 'R6'}), {}),
               ("rbx:new_r15", "New R15", ("op", "rig_kit.new_rig", {"kind": 'R15'}), {})])
    from . import dress
    dress.build(builder, context)
    builder.block("Parts", 170.0)
    builder.buttons([("rbx:attach", "Attach by name", ("op", "object.rbxanims_autoconstraint", {}),
                {} if _can("object.rbxanims_autoconstraint") else disabled),
               ("rbx:split", "Split left / right", ("op", "rig_kit.split_sides", {}), {} if _can("rig_kit.split_sides") else disabled)])
    settings = _settings(context)
    if settings is not None and _can("object.rbxanims_toggle_weld_bones"):
        builder.switch("rbx:welds", "Show weld bones", not settings.rbx_hide_weld_bones, ("op", "object.rbxanims_toggle_weld_bones", {}))
    builder.note("No file needed from Studio: press Send rig to Blender in its Mastery plugin.")


def _build_anim(builder, context, disabled):
    """Animations out to Roblox, and in."""
    import os
    from . import roblox_fbx as fbx
    from .roblox.server.requests import studio_said
    link = studio_status()
    armature = fbx.target_armature(context)
    fbx_settings = fbx.props(context)
    live = link == "connected" and _can("rig_kit.studio_save")
    builder.block("To Roblox", 170.0)
    builder.buttons([
        ("rbx:save", "Save to Studio…", ("op", "rig_kit.studio_save", {}), {"style": "primary"} if live else disabled),
        ("rbx:clips", "Send every clip…", ("op", "rig_kit.clips_send", {}), {} if link == "connected" and _can("rig_kit.clips_send") else disabled),
        ("rbx:copy", "Copy to clipboard", ("op", "object.rbxanims_bake", {}), {} if _can("object.rbxanims_bake") else disabled),
        ("rbx:file", "Save .rbxanim", ("op", "object.rbxanims_bake_file", {}), {} if _can("object.rbxanims_bake_file") else disabled),
        ("rbx:clips_file", "Every clip to a file…", ("op", "rig_kit.clips_file", {}), {} if _can("rig_kit.clips_file") else disabled),
    ])
    from . import export_place
    if export_place.master_of(armature) is not None if armature is not None else False:
        builder.switch("rbx:in_place", "Export in place (master at 0,0,0)", export_place.is_on(armature),
                       ("op", "rig_kit.export_in_place", {}))
    builder.block("FBX", 180.0)
    builder.buttons([
        ("rbx:fbx", "Export rig + animation", ("op", "rig_kit.fbx_export", {"animation": True}), {} if armature is not None else disabled),
        ("rbx:fbx_size", "Size in Roblox…", ("op", "rig_kit.fbx_size", {}), {} if armature is not None else disabled),
        ("rbx:fbx_folder", "Show in folder", ("op", "rig_kit.fbx_show_folder", {}), {} if fbx_settings.last_path else disabled),
        ("rbx:import_fbx", "Import animation", ("op", "object.rbxanims_importfbxanimation", {}),
         {} if _can("object.rbxanims_importfbxanimation") else disabled),
    ])
    if studio_said["text"]:
        builder.note("Studio: " + studio_said["text"], color="warn" if studio_said["bad"] else "soft")
    elif link == "connected":
        builder.note("Save to Studio puts it on the rig selected in Studio.")
    else:
        builder.note("Turn on Connect, then press Connect in Studio's Mastery plugin." if link == "off" else
               "Waiting for Studio: press Connect in its Mastery plugin.")
    if armature is not None:
        builder.note("FBX: %s." % fbx.size_line(armature, context.scene), color="soft")
    if fbx_settings.last_path:
        builder.note("Saved %s. %s" % (os.path.basename(fbx_settings.last_path), fbx_settings.last_info), color="soft")
    for warning in fbx.check(context, armature) if armature is not None else []:
        builder.note(warning, color="warn")


def build_limb_ik(builder, context):
    """IK / FK for a rig that has RBXMonkey's IK on a limb from before the Rig card made its own."""
    obj = context.active_object
    if obj is None or obj.type != 'ARMATURE' or not any(pose_bone.name.endswith("-IKTarget") and "IK_FK" in pose_bone for pose_bone in obj.pose.bones):
        return
    ik_value, can_switch = _ik_value(context), _can("object.rbxanims_set_ikfk")
    builder.buttons([(key, label, ("op", "object.rbxanims_set_ikfk", {"value": value}),
                ({"style": "primary"} if ik_value is not None and (ik_value >= 0.5) == (value > 0.5) else {}) if can_switch else {"disabled": True})
               for key, label, value in (("rbx:ik", "Limb: IK", 1.0), ("rbx:fk", "Limb: FK", 0.0))], cols=2)


# ---------------------------------------------------------------- register

_WM_PROPS = {
    "rigkit_rbx_page": lambda: bpy.props.EnumProperty(name="Page", items=[(k, v, "") for k, v in PAGES], default='RIG'),
}


# ---------------------------------------------------------------- operators

def export_rigs(scene):
    """The rigs an animation can go out from: every armature in the scene, the selected ones first, then R6 and R15."""
    found = [obj for obj in scene.objects if obj.type == 'ARMATURE']
    return sorted(found, key=lambda obj: (not obj.select_get(), rig_kind(obj) not in ("R6", "R15"), obj.name))


_rig_items = []   # Blender keeps only pointers to an enum's strings: they have to live as long as the menu


def _rig_enum(_self, context):
    _rig_items[:] = [(obj.name, "%s  ·  %s" % (obj.name, rig_kind(obj)), "", 'ARMATURE_DATA', i)
                     for i, obj in enumerate(export_rigs(context.scene))]
    return _rig_items or [("", "No rig in this scene", "", 'ERROR', 0)]


class RIGKIT_OT_pick_export_rig(bpy.types.Operator):
    """Pick the rig whose animation goes to Roblox: Save to Studio, Copy, .rbxanim and FBX use it"""
    bl_idname = "rig_kit.pick_export_rig"
    bl_label = "Rig to Export"
    bl_property = "rig"

    rig: bpy.props.EnumProperty(name="Rig", items=_rig_enum)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if not self.rig or self.rig not in context.scene.objects:
            return {'CANCELLED'}
        _use_rig(self.rig)()
        self.report({'INFO'}, "Animations go out from %s" % self.rig)
        return {'FINISHED'}


class RIGKIT_OT_studio_save(bpy.types.Operator):
    """Save this rig's animation in Studio, on the rig selected there"""
    bl_idname = "rig_kit.studio_save"
    bl_label = "Save to Studio"

    name: bpy.props.StringProperty(name="Name", default="")
    loop: bpy.props.BoolProperty(name="Loop", default=False)
    priority: bpy.props.EnumProperty(name="Priority", items=[(p, p, "") for p in PRIORITIES], default="Action")
    camera: bpy.props.BoolProperty(name="Its camera too", description="Save the camera's move beside it, as a script that plays it",
                                   default=False, options={'SKIP_SAVE'})

    def draw(self, context):
        from . import camera_send
        self.layout.use_property_split = True
        for name in ("name", "loop", "priority") + (("camera",) if camera_send.the_camera(context) else ()):
            self.layout.prop(self, name)

    @classmethod
    def poll(cls, context):
        from .controls import rig_of
        obj = rig_of(context)
        return obj is not None and obj.animation_data is not None and obj.animation_data.action is not None

    def invoke(self, context, event):
        from .controls import rig_of
        from . import camera
        self.name = self.name or rig_of(context).animation_data.action.name
        self.camera = bool(camera.camera_rigs(context.scene))
        return older.ask(context, self, width=280, confirm_text="Save")

    def execute(self, context):
        from .controls import rig_of
        from .roblox.server.requests import outbox, studio_said
        obj = rig_of(context)
        outbox.append({"type": "save", "armature": obj.name, "name": self.name.strip() or "Animation", "loop": self.loop,
                       "priority": self.priority})
        if self.camera:
            from . import camera_send
            try:
                outbox.append(camera_send.ask(context, (self.name.strip() or "Animation") + " camera"))
            except ValueError as problem:
                self.report({'WARNING'}, str(problem))
        studio_said.update(text="on its way…", bad=False)
        self.report({'INFO'}, "Studio saves %s in a moment" % (self.name or "it"))
        return {'FINISHED'}


class RIGKIT_OT_studio_joints(bpy.types.Operator):
    """Make the joints of this rig's prop bones in Studio, on the rig selected there"""
    bl_idname = "rig_kit.studio_joints"
    bl_label = "Send Joints"

    def execute(self, context):
        from .controls import props_of, rig_of
        from .roblox.server.requests import outbox, studio_said
        obj = rig_of(context)
        names = props_of(obj) if obj is not None else []
        if not names:
            self.report({'ERROR'}, "This rig has no prop bones")
            return {'CANCELLED'}
        outbox.append({"type": "joints", "armature": obj.name, "names": names})
        studio_said.update(text="on its way…", bad=False)
        self.report({'INFO'}, "Studio adds " + ", ".join(names))
        return {'FINISHED'}


class RIGKIT_OT_new_rig(bpy.types.Operator):
    """Add a plain rig to animate, the same as one sent from Studio"""
    bl_idname = "rig_kit.new_rig"
    bl_label = "New Rig"
    bl_options = {'REGISTER', 'UNDO'}

    kind: bpy.props.EnumProperty(items=[('R6', "R6", ""), ('R15', "R15", "")])

    def execute(self, context):
        import os
        if context.object is not None and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        before = set(bpy.data.objects)
        bpy.ops.object.rbxanims_import_rbxm(filepath=os.path.join(os.path.dirname(__file__), "rigs", self.kind + ".rbxm"))
        armature = next((obj for obj in bpy.data.objects if obj not in before and obj.type == 'ARMATURE'), None)
        if armature is None:
            self.report({'ERROR'}, "The rig did not import; see the system console")
            return {'CANCELLED'}
        for obj in list(context.view_layer.objects.selected):
            obj.select_set(False)
        armature.select_set(True)
        context.view_layer.objects.active = armature
        _use_rig(armature.name)()
        return {'FINISHED'}


CLASSES = (RIGKIT_OT_studio_save, RIGKIT_OT_studio_joints, RIGKIT_OT_new_rig, RIGKIT_OT_pick_export_rig)


def standalone_on():
    """The RBXMonkey extension itself is registered (not Mastery's copy)."""
    return not _registered and (hasattr(bpy.types, "OBJECT_PT_RbxAnimations")
                                or hasattr(bpy.types.Scene, "rbx_anim_settings"))


def register():
    global _skipped, _registered
    _skipped = standalone_on()
    for name, make in _WM_PROPS.items():
        setattr(bpy.types.WindowManager, name, make())
    for c in CLASSES:
        bpy.utils.register_class(c)
    if not _skipped:
        _rbx().register()
        _registered = True
    hud.add_panel("roblox", "Roblox", "Roblox", dock_icons.ROBLOX, build, order=70,
                  pages=("rbx:page", PAGES, lambda: bpy.context.window_manager.rigkit_rbx_page, _set_page))
    hud.STATUS["fn"] = status


def unregister():
    global _registered
    hud.remove_panel("roblox")
    hud.STATUS["fn"] = None
    if _registered:
        _rbx().unregister()
        _registered = False
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
    for name in _WM_PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
