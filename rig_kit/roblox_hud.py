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

from . import dock_icons, hud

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
    mod, name = idname.split(".")
    try:
        return bool(getattr(getattr(bpy.ops, mod), name).poll())
    except Exception:
        return False


def rig_kind(arm):
    """R6 / R15 / '<n> bones' for an armature."""
    names = set(arm.data.bones.keys())
    if "UpperTorso" in names or "LowerTorso" in names:
        return "R15"
    if "Torso" in names and ("Left Arm" in names or "Right Arm" in names):
        return "R6"
    return "%d bones" % len(names)


def studio_status():
    from .roblox.server import studio_status as status
    return status()


def _server_port(context):
    s = _settings(context)
    return s.rbx_server_port if s is not None else 31337


def _toggle_link():
    if studio_status() == "off":
        bpy.ops.rig_kit.roblox_server_start('EXEC_DEFAULT')
    else:
        bpy.ops.rig_kit.roblox_server_stop('EXEC_DEFAULT')
    hud.tag_redraw()


def _use_rig(name):
    def run():
        s = _settings(bpy.context)
        try:
            from .roblox.core.utils import invalidate_armature_cache
            invalidate_armature_cache()  # RBXMonkey caches the armature list for a few seconds
            s.rbx_anim_armature = name
        except Exception:
            pass
        hud.tag_redraw()
    return run


def _set_page(value):
    bpy.context.window_manager.rigkit_rbx_page = value


def _ik_value(context):
    """IK_FK of the selected IK targets (1 IK, 0 FK), or None."""
    ob = context.active_object
    if ob is None or ob.type != 'ARMATURE' or ob.mode != 'POSE':
        return None
    from .roblox.core.utils import pose_bone_selected
    vals = [pb["IK_FK"] for pb in ob.pose.bones
            if pose_bone_selected(pb) and pb.name.endswith("-IKTarget") and "IK_FK" in pb]
    return (sum(vals) / len(vals)) if vals else None


def status(context):
    """The title row's right side on every card: what is being edited, and the Studio link."""
    from .controls import rig_of
    obj = rig_of(context)
    what = ""
    if obj is not None:
        pb = context.active_pose_bone if context.active_object == obj else None
        kind = rig_kind(obj)
        what = (kind if kind in ("R6", "R15") else obj.name) + (", " + hud.plain(pb.name) if pb is not None else "")
    return what, None if _skipped else {"connected": "on"}.get(studio_status(), studio_status())


def build(B, context):
    if _skipped:
        B.text("The separate RBXMonkey extension is still on. Turn it off in Preferences > Add-ons, then turn "
               "Mastery off and on.", color="text")
        return
    wm = context.window_manager
    s = _settings(context)
    no = {"disabled": True}
    rig = bpy.data.objects.get(s.rbx_anim_armature) if s is not None and s.rbx_anim_armature else None
    rig = rig if rig is not None and rig.type == 'ARMATURE' else None
    link = studio_status()
    B.pages("rbx:page", PAGES, wm.rigkit_rbx_page, _set_page)
    B.block("Studio link", 190.0)
    B.switch("rbx:link", "Connect", link != "off", _toggle_link)
    B.pair("Studio", {"off": "off", "waiting": "waiting · port %d" % _server_port(context), "connected": "connected"}[link])
    ob = context.active_object
    if ob is not None and ob.type == 'ARMATURE' and (rig is None or ob.name != rig.name):
        B.buttons([("rbx:use_rig", "Use " + ob.name, _use_rig(ob.name), {})])
    else:
        B.pair("Rig", "%s · %s" % (rig.name, rig_kind(rig)) if rig is not None else "none")
    (_build_rig if wm.rigkit_rbx_page == 'RIG' else _build_anim)(B, context, no)


def _build_rig(B, context, no):
    """Get a rig into Blender."""
    B.block("Bring a rig in", 130.0)
    B.buttons([
        ("rbx:import_rbxm", "Import .rbxm", ("op", "object.rbxanims_import_rbxm", {}), {"style": "primary"}),
        ("rbx:genrig", "Build rig", ("op", "object.rbxanims_genrig", {}), {} if _can("object.rbxanims_genrig") else no),
    ])
    B.block("Plain rig", 100.0)
    B.buttons([("rbx:new_r6", "New R6", ("op", "rig_kit.new_rig", {"kind": 'R6'}), {}),
               ("rbx:new_r15", "New R15", ("op", "rig_kit.new_rig", {"kind": 'R15'}), {})])
    B.block("Parts", 170.0)
    B.buttons([("rbx:attach", "Attach by name", ("op", "object.rbxanims_autoconstraint", {}),
                {} if _can("object.rbxanims_autoconstraint") else no)])
    s = _settings(context)
    if s is not None and _can("object.rbxanims_toggle_weld_bones"):
        B.switch("rbx:welds", "Show weld bones", not s.rbx_hide_weld_bones, ("op", "object.rbxanims_toggle_weld_bones", {}))
    B.note("No file needed from Studio: press Send rig to Blender in its Mastery plugin.")


def _build_anim(B, context, no):
    """Animations out to Roblox, and in."""
    import os
    from . import roblox_fbx as fbx
    from .roblox.server.requests import studio_said
    link = studio_status()
    arm = fbx.target_armature(context)
    p = fbx.props(context)
    live = link == "connected" and _can("rig_kit.studio_save")
    B.block("To Roblox", 160.0)
    B.buttons([
        ("rbx:save", "Save to Studio…", ("op", "rig_kit.studio_save", {}), {"style": "primary"} if live else no),
        ("rbx:copy", "Copy to clipboard", ("op", "object.rbxanims_bake", {}), {} if _can("object.rbxanims_bake") else no),
        ("rbx:file", "Save .rbxanim", ("op", "object.rbxanims_bake_file", {}), {} if _can("object.rbxanims_bake_file") else no),
    ])
    B.block("FBX", 180.0)
    B.buttons([
        ("rbx:fbx", "Export rig + animation", ("op", "rig_kit.fbx_export", {"animation": True}), {} if arm is not None else no),
        ("rbx:fbx_folder", "Show in folder", ("op", "rig_kit.fbx_show_folder", {}), {} if p.last_path else no),
        ("rbx:import_fbx", "Import animation", ("op", "object.rbxanims_importfbxanimation", {}),
         {} if _can("object.rbxanims_importfbxanimation") else no),
    ])
    if studio_said["text"]:
        B.note("Studio: " + studio_said["text"], color="warn" if studio_said["bad"] else "soft")
    elif link == "connected":
        B.note("Save to Studio puts it on the rig selected in Studio.")
    else:
        B.note("Turn on Connect, then press Connect in Studio's Mastery plugin." if link == "off" else
               "Waiting for Studio: press Connect in its Mastery plugin.")
    if p.last_path:
        B.note("Saved %s. %s" % (os.path.basename(p.last_path), p.last_info), color="soft")
    for w in fbx.check(context, arm) if arm is not None else []:
        B.note(w, color="warn")


def build_limb_ik(B, context):
    """IK / FK for a rig that has RBXMonkey's IK on a limb from before the Rig card made its own."""
    ob = context.active_object
    if ob is None or ob.type != 'ARMATURE' or not any(pb.name.endswith("-IKTarget") and "IK_FK" in pb for pb in ob.pose.bones):
        return
    ik, can_switch = _ik_value(context), _can("object.rbxanims_set_ikfk")
    B.buttons([(key, label, ("op", "object.rbxanims_set_ikfk", {"value": v}),
                ({"style": "primary"} if ik is not None and (ik >= 0.5) == (v > 0.5) else {}) if can_switch else {"disabled": True})
               for key, label, v in (("rbx:ik", "Limb: IK", 1.0), ("rbx:fk", "Limb: FK", 0.0))], cols=2)


# ---------------------------------------------------------------- register

_WM_PROPS = {
    "rigkit_rbx_page": lambda: bpy.props.EnumProperty(name="Page", items=[(k, v, "") for k, v in PAGES], default='RIG'),
}


# ---------------------------------------------------------------- operators

class RIGKIT_OT_studio_save(bpy.types.Operator):
    """Save this rig's animation in Studio, on the rig selected there"""
    bl_idname = "rig_kit.studio_save"
    bl_label = "Save to Studio"

    name: bpy.props.StringProperty(name="Name", default="")
    loop: bpy.props.BoolProperty(name="Loop", default=False)
    priority: bpy.props.EnumProperty(name="Priority", items=[(p, p, "") for p in PRIORITIES], default="Action")

    @classmethod
    def poll(cls, context):
        from .controls import rig_of
        obj = rig_of(context)
        return obj is not None and obj.animation_data is not None and obj.animation_data.action is not None

    def invoke(self, context, event):
        from .controls import rig_of
        self.name = self.name or rig_of(context).animation_data.action.name
        return context.window_manager.invoke_props_dialog(self, width=280, confirm_text="Save")

    def execute(self, context):
        from .controls import rig_of
        from .roblox.server.requests import outbox, studio_said
        obj = rig_of(context)
        outbox.append({"type": "save", "armature": obj.name, "name": self.name.strip() or "Animation", "loop": self.loop,
                       "priority": self.priority})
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
        arm = next((o for o in bpy.data.objects if o not in before and o.type == 'ARMATURE'), None)
        if arm is None:
            self.report({'ERROR'}, "The rig did not import; see the system console")
            return {'CANCELLED'}
        for o in list(context.view_layer.objects.selected):
            o.select_set(False)
        arm.select_set(True)
        context.view_layer.objects.active = arm
        _use_rig(arm.name)()
        return {'FINISHED'}


CLASSES = (RIGKIT_OT_studio_save, RIGKIT_OT_studio_joints, RIGKIT_OT_new_rig)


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
    hud.add_panel("roblox", "Roblox", "Roblox", dock_icons.ROBLOX, build, order=70)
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
