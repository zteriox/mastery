# SPDX-License-Identifier: GPL-3.0-or-later
"""Paths: Motion Path Pro 3.2.0 (Hamdi Amer, GPL-3) folded into Mastery.

The engine is kept as it was: path_curves (bake once, then solve the path live from the F-Curves, and draw it),
path_handles (drag keys and their handles on the path) and path_ghosts (ghosts of the keys being edited).
This module is the glue that was Motion Path Pro's __init__ and HUD: the operators (renamed rig_kit.path_*),
their settings, the sidebar panel and the Mastery HUD panel. Paths are saved the same way (Scene.mpp_paths),
so files made with Motion Path Pro keep theirs.

Changes from Motion Path Pro: paths update live by default (a switch, not a Start button in the Graph Editor);
one Make Path button (bones in Pose Mode, objects otherwise); Pivot's cursor sync waits while a path bakes.
"""
import traceback

import bpy
from bpy.app.handlers import persistent

from . import dock_icons, hud, noise
from . import path_curves as curve
from . import path_handles as handles

TRANSFORM_PROPS = ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale")
_skipped = False  # the standalone Motion Path Pro was on when Mastery registered


# ---------------------------------------------------------------- keys helpers (from Motion Path Pro)

def get_id_fcurves(id_data):
    """F-Curves of the action slot assigned to id_data (an action can hold several slots)."""
    fcurves = curve.get_anim_fcurves(id_data)
    return fcurves if fcurves is not None else []


def channel_path(item, prop):
    if isinstance(item, bpy.types.PoseBone):
        return 'pose.bones["%s"].%s' % (bpy.utils.escape_identifier(item.name), prop)
    return prop


def _offset_channel(item, prop, delta):
    fcurves = get_id_fcurves(item.id_data)
    if not fcurves:
        return
    path = channel_path(item, prop)
    for i, change in enumerate(delta):
        fcurve = fcurves.find(path, index=i)
        if fcurve is None or not change:
            continue
        for key in fcurve.keyframe_points:
            key.co[1] += change
            key.handle_left[1] += change
            key.handle_right[1] += change
        fcurve.update()


def smart_offset_targets(context):
    """Selected bones (Pose Mode) or selected objects, and the active one."""
    obj = context.active_object
    if obj is None:
        return []
    if obj.mode == 'POSE':
        items = list(context.selected_pose_bones or [])
        active_bone = context.active_pose_bone
        if active_bone is not None and active_bone not in items:
            items.append(active_bone)
        return items
    if obj.mode == 'OBJECT':
        items = list(context.selected_objects or [])
        if obj not in items:
            items.append(obj)
        return items
    return []


def smart_offset(item, frame):
    """Offset every key of a transform channel by how far the bone / object was moved, turned or scaled by
    hand on this frame (its value minus what its keys give). Changing frames or editing keys never offsets.
    True if keys moved."""
    obj = item.id_data
    fcurves = get_id_fcurves(obj)
    if not fcurves or curve._nla_active(obj):
        return False
    anim = obj.animation_data
    drivers = anim.drivers if anim is not None else None
    moved = False
    for prop in TRANSFORM_PROPS:
        path = channel_path(item, prop)
        value = getattr(item, prop)
        delta = []
        for i in range(len(value)):
            fcurve = fcurves.find(path, index=i)
            if (fcurve is None or fcurve.mute or not len(fcurve.keyframe_points)
                    or (drivers is not None and drivers.find(path, index=i) is not None)):
                delta.append(0.0)
                continue
            offset = value[i] - fcurve.evaluate(frame)
            delta.append(offset if abs(offset) > 1e-5 * max(1.0, abs(value[i])) else 0.0)
        if any(delta):
            _offset_channel(item, prop, delta)
            moved = True
    return moved


def transform_fcurves(obj, bone=""):
    """The F-Curves of a bone's / object's transform channels (like Blender's Available keying set)."""
    fcurves = get_id_fcurves(obj)
    if not fcurves:
        return []
    prefix = 'pose.bones["%s"].' % bpy.utils.escape_identifier(bone) if bone else ""
    paths = {prefix + prop for prop in TRANSFORM_PROPS}
    return [fcurve for fcurve in fcurves if fcurve.data_path in paths]


def path_point_at_mouse(context, event, view):
    """(object, bone name, frame) of the shown path point under the mouse."""
    from bpy_extras import view3d_utils
    from mathutils import Vector
    wm = context.window_manager
    if not getattr(wm, "mpp_show_paths", True):
        return None
    region, rv3d = view[1], view[2]
    mouse = Vector((event.mouse_x - region.x, event.mouse_y - region.y))
    now = context.scene.frame_current
    best, best_d = None, 8.0 * curve.ui_scale()
    for obj, bone in curve.selection_targets(context):
        try:
            if not obj.visible_get():
                continue
        except Exception:
            continue
        points = curve.get_path_points(obj, bone)
        if not points:
            continue
        first_index, end_index, _start, _end = curve.display_range(wm, [frame for frame, _position in points], now)
        for frame, position in points[first_index:end_index]:
            on_screen = view3d_utils.location_3d_to_region_2d(region, rv3d, position)
            if on_screen is None:
                continue
            distance = (on_screen - mouse).length
            if distance < best_d:
                best, best_d = (obj, bone, frame), distance
    return best


def insert_keys_on_path(obj, bone, frame):
    """Key every transform channel of a bone / object on frame with its curve's value; the keys on that frame
    end up selected. Returns (new keys, channels)."""
    fcurve_list = transform_fcurves(obj, bone)
    added = 0
    for fcurve in fcurve_list:
        keys = fcurve.keyframe_points
        key_count = len(keys)
        if key_count:
            zeros = [False] * key_count
            keys.foreach_set("select_control_point", zeros)
            keys.foreach_set("select_left_handle", zeros)
            keys.foreach_set("select_right_handle", zeros)
        key = next((candidate for candidate in keys if abs(candidate.co[0] - frame) < 0.5), None)
        if key is None:
            key = keys.insert(frame, noise.plain(fcurve, frame), options={'FAST'})
            added += 1
        key.select_control_point = key.select_left_handle = key.select_right_handle = True
        fcurve.update()
    return added, len(fcurve_list)


def clear_native_paths(context, only_selected):
    """Also clear Blender's own motion paths."""
    obj = context.active_object
    if obj is None:
        return
    try:
        if obj.mode == 'POSE':
            bpy.ops.pose.paths_clear(only_selected=only_selected)
        bpy.ops.object.paths_clear(only_selected=only_selected)
    except Exception:
        pass


# ---------------------------------------------------------------- operators

class RIGKIT_OT_path_make(bpy.types.Operator):
    """Make a motion path for the selected bones (Pose Mode) or the selected objects. It updates live while
you animate"""
    bl_idname = "rig_kit.path_make"
    bl_label = "Make Motion Path"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.mode in {'POSE', 'OBJECT'}

    def execute(self, context):
        targets = curve.selection_targets(context)
        if not targets:
            self.report({'WARNING'}, "Select a bone (Pose Mode) or an object first")
            return {'CANCELLED'}
        curve.create_paths(context, targets)
        if context.window_manager.auto_update_active:
            curve.start_auto_update()
        self.report({'INFO'}, "Motion path on %s" % handles.describe([(obj.name, bone) for obj, bone in targets]))
        return {'FINISHED'}


class RIGKIT_OT_path_clear(bpy.types.Operator):
    """Delete the motion paths of the selected bones / objects"""
    bl_idname = "rig_kit.path_clear"
    bl_label = "Clear Motion Paths"
    bl_options = {'REGISTER', 'UNDO'}

    all: bpy.props.BoolProperty(name="All", description="Every motion path, not only the selection's",
                                default=False, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, props):
        return "Delete every motion path" if props.all else cls.__doc__

    def execute(self, context):
        cleared = curve.clear_paths(context, only_selected=not self.all)
        clear_native_paths(context, only_selected=not self.all)
        self.report({'INFO'}, "Deleted %d motion path%s" % (cleared, "" if cleared == 1 else "s"))
        return {'FINISHED'}


class RIGKIT_OT_path_offset_run(bpy.types.Operator):
    """Smart offset, running: move / turn / scale a keyed bone or object and all its keys follow"""
    bl_idname = "rig_kit.path_offset_run"
    bl_label = "Smart Offset"
    bl_options = {'INTERNAL'}

    _timer = None

    def modal(self, context, event):
        if not context.window_manager.generic_offest_active:
            return self.cancel(context)
        if event.type == 'TIMER' and not curve.is_playing():
            try:
                items = smart_offset_targets(context)
                if items:
                    context.view_layer.update()
                    scene = context.scene
                    frame = scene.frame_current + scene.frame_subframe
                    moved = False
                    for item in items:
                        moved = smart_offset(item, frame) or moved
                    if moved:
                        curve.tag_redraw()
            except Exception:
                traceback.print_exc()
        return {'PASS_THROUGH'}

    def execute(self, context):
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        wm.generic_offest_active = True
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        if self._timer:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        context.window_manager.generic_offest_active = False
        curve.tag_redraw()
        hud.tag_redraw()
        return {'CANCELLED'}


class RIGKIT_OT_path_offset(bpy.types.Operator):
    """Smart offset: move / turn / scale a keyed bone or object in the viewport and every key of it moves too.
With Edit keys on path, dragging a point moves the whole path. Click again to stop"""
    bl_idname = "rig_kit.path_offset"
    bl_label = "Smart Offset"

    def execute(self, context):
        wm = context.window_manager
        if wm.generic_offest_active:
            wm.generic_offest_active = False
        else:
            bpy.ops.rig_kit.path_offset_run('INVOKE_DEFAULT')
        curve.tag_redraw()
        return {'FINISHED'}


class RIGKIT_OT_path_insert_run(bpy.types.Operator):
    """Insert keys on path, running: click a point of a selected bone's / object's path to key it there"""
    bl_idname = "rig_kit.path_insert_run"
    bl_label = "Insert Keys on Path"
    bl_options = {'INTERNAL'}

    running = None  # the running operator

    def modal(self, context, event):
        if RIGKIT_OT_path_insert_run.running is not self:
            return {'CANCELLED', 'PASS_THROUGH'}
        if event.type != 'LEFTMOUSE' or event.value != 'PRESS' or event.alt or handles.is_busy():
            return {'PASS_THROUGH'}
        view = handles.view_under_mouse(context, event)  # None over the HUD and other panels
        if view is None:
            return {'PASS_THROUGH'}
        hit = path_point_at_mouse(context, event, view)
        if hit is None:
            return {'PASS_THROUGH'}
        obj, bone, frame = hit
        try:
            added, channels = insert_keys_on_path(obj, bone, frame)
        except Exception as error:
            self.report({'WARNING'}, "Could not insert keys: %s" % error)
            return {'RUNNING_MODAL'}
        if not channels:
            self.report({'WARNING'}, "%s has no keyed transform channels" % (bone or obj.name))
            return {'RUNNING_MODAL'}
        key = (obj.name, bone)
        if added:
            try:
                bpy.ops.ed.undo_push(message="Insert Keys on Path")
            except Exception:
                pass
        curve.poll_changes({obj.name}, force=True)
        curve.update_paths(keys={key}, refine=False, bake_missing=False)
        curve.refresh_keys(key)
        if context.window_manager.direct_manipulation_active:
            handles.grab_key(context, event, view, key, frame)  # drag it right away
        curve.tag_redraw()
        return {'RUNNING_MODAL'}

    def execute(self, context):
        obj = context.active_object
        if obj is not None and obj.mode in {'POSE', 'OBJECT'}:
            missing = [(target_obj, bone) for target_obj, bone in curve.selection_targets(context) if curve.find_path(target_obj, bone) is None]
            if missing:
                curve.create_paths(context, missing)
        context.window_manager.modal_handler_add(self)
        RIGKIT_OT_path_insert_run.running = self
        context.window_manager.anim_deactivate_keyframe_operator = True
        curve.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        if RIGKIT_OT_path_insert_run.running is self:
            RIGKIT_OT_path_insert_run.running = None
        context.window_manager.anim_deactivate_keyframe_operator = False
        curve.tag_redraw()
        return {'CANCELLED'}


class RIGKIT_OT_path_insert(bpy.types.Operator):
    """Insert keys on path: click a point on the motion path of a selected bone / object to key all its
transform channels on that frame. Click again to stop"""
    bl_idname = "rig_kit.path_insert"
    bl_label = "Insert Keys on Path"

    def execute(self, context):
        wm = context.window_manager
        if wm.anim_deactivate_keyframe_operator:
            RIGKIT_OT_path_insert_run.running = None  # its modal ends on the next event
            wm.anim_deactivate_keyframe_operator = False
        else:
            bpy.ops.rig_kit.path_insert_run('INVOKE_DEFAULT')
        curve.tag_redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- sidebar

class RIGKIT_PT_paths(bpy.types.Panel):
    """Motion paths, keys on the path and display options (all of them; the HUD has the common ones)"""
    bl_idname = "RIGKIT_PT_paths"
    bl_label = "Motion Paths"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        wm = context.window_manager
        if _skipped:
            layout.label(text="Turn off Motion Path Pro, then Mastery off and on", icon='ERROR')
            return
        col = layout.column(align=True)
        row = col.row(align=True)
        row.operator("rig_kit.path_make", text="Make Path", icon='CURVE_PATH')
        row.prop(wm, "mpp_show_paths", text="", icon='HIDE_OFF' if wm.mpp_show_paths else 'HIDE_ON')
        row = col.row(align=True)
        row.operator("motion_path.curve_update", text="Update", icon='FILE_REFRESH')
        row.operator("rig_kit.path_clear", text="Clear", icon='X').all = False
        row.operator("rig_kit.path_clear", text="All", icon='TRASH').all = True
        layout.prop(wm, "auto_update_active", text="Update Live")
        if wm.auto_update_active:
            row = layout.row(align=True)
            row.prop(wm, "update_mode", text="")
            if wm.update_mode == 'TIMER':
                row.prop(wm, "auto_update_timer_interval", text="Every")

        box = layout.box()
        box.label(text="Keys on the Path", icon='HANDLE_AUTO')
        col = box.column(align=True)
        col.operator("motion_path.direct_manipulation_toggle",
                     text="Stop Editing Keys" if wm.direct_manipulation_active else "Edit Keys on Path",
                     icon='PAUSE' if wm.direct_manipulation_active else 'PLAY', depress=wm.direct_manipulation_active)
        if wm.direct_manipulation_active:
            row = col.row(align=True)
            row.operator("motion_path.handles_add_selected", text="Add Selected", icon='ADD')
            row.operator("motion_path.handles_remove_selected", text="Remove Selected", icon='REMOVE')
        col = box.column(align=True)
        col.operator("rig_kit.path_insert", text="Insert Keys on Path", icon='KEYFRAME',
                     depress=wm.anim_deactivate_keyframe_operator)
        col.operator("rig_kit.path_offset", text="Smart Offset", icon='CON_TRANSLIKE', depress=wm.generic_offest_active)
        col = box.column(align=True)
        col.prop(wm, "handle_type", text="")
        row = col.row(align=True)
        row.operator("motion_path.set_handle_type", text="Set on Selected").handle_type = wm.handle_type
        row.operator("motion_path.set_handle_type_all", text="Set on All").handle_type = wm.handle_type
        col = box.column(align=True)
        col.prop(wm, "show_all_handles", text="Handles on All Keys")
        col.prop(wm, "show_only_selected_handles", text="Handles on Selected Keys")
        sub = box.box()
        sub.prop(wm, "mpp_onion", text="Ghosts of the Edited Keys", icon='ONIONSKIN_ON' if wm.mpp_onion else 'ONIONSKIN_OFF')
        if wm.mpp_onion:
            from . import path_ghosts
            path_ghosts.draw_settings(sub, context)

        box = layout.box()
        box.label(text="Path", icon='PREFERENCES')
        curve.draw_calculation(box, context)
        box = layout.box()
        box.label(text="Display", icon='OVERLAY')
        curve.draw_display(box, context)


# ---------------------------------------------------------------- HUD panel

HANDLE_OPTS = (('AUTO_CLAMPED', "Clamped"), ('AUTO', "Auto"), ('ALIGNED', "Aligned"), ('VECTOR', "Vector"),
               ('FREE', "Free"))
RANGE_OPTS = (('RANGE', "Whole path"), ('CURRENT_FRAME', "Around frame"))


def _toggle(prop):
    def run():
        wm = bpy.context.window_manager
        setattr(wm, prop, not getattr(wm, prop))
        curve.tag_redraw()
    return run


def _setter(prop):
    def run(value):
        setattr(bpy.context.window_manager, prop, value)
        curve.tag_redraw()
    return run


def _stepper(prop):
    def run(step):
        wm = bpy.context.window_manager
        setattr(wm, prop, max(0, getattr(wm, prop) + step))
        curve.tag_redraw()
    return run


def header(context):
    if _skipped:
        return {"on": False, "action": None, "disabled": True}
    return {"on": context.window_manager.mpp_show_paths, "action": _toggle("mpp_show_paths")}


def build(builder, context):
    if _skipped:
        builder.text("The separate Motion Path Pro add-on is still on. Turn it off in Preferences > Add-ons, "
               "then turn Mastery off and on.", color="text")
        return
    wm = context.window_manager
    disabled = {"disabled": True}
    targets = curve.selection_targets(context)
    keys = [(obj.name, bone) for obj, bone in targets]
    with_path = [key for key, target in zip(keys, targets) if curve.find_path(*target) is not None]
    n_paths = len(curve.path_objects())

    builder.block("Path of " + hud.plain(handles.describe(keys).strip('"')) if keys else "Select a bone", 204.0)
    make = ({"style": "primary"} if len(with_path) < len(keys) else {}) if keys else disabled
    builder.buttons([
        ("path:make", "Make path", ("op", "rig_kit.path_make", {}), make),
        ("path:update", "Update", ("op", "motion_path.curve_update", {}), {} if n_paths else disabled),
        ("path:clear", "Clear", ("op", "rig_kit.path_clear", {"all": False}), {} if with_path else disabled),
        ("path:clear_all", "Clear all", ("op", "rig_kit.path_clear", {"all": True}), {} if n_paths else disabled),
    ], cols=2)
    builder.switch("path:live", "Update live", wm.auto_update_active, _toggle("auto_update_active"))
    builder.block("Editing", 194.0)
    builder.switch("path:edit", "Edit keys on path", wm.direct_manipulation_active,
             ("op", "motion_path.direct_manipulation_toggle", {}))
    builder.switch("path:insert", "Insert keys on click", wm.anim_deactivate_keyframe_operator,
             ("op", "rig_kit.path_insert", {}))
    builder.switch("path:offset", "Smart offset", wm.generic_offest_active, ("op", "rig_kit.path_offset", {}))
    if wm.direct_manipulation_active:
        builder.block("Keys you can drag", 150.0)
        builder.buttons([
            ("path:h_add", "Add selected", ("op", "motion_path.handles_add_selected", {}), {}),
            ("path:h_remove", "Remove selected", ("op", "motion_path.handles_remove_selected", {}), {}),
        ])
    builder.block("Handles", 310.0)
    builder.segmented("path:ht", HANDLE_OPTS, wm.handle_type, _setter("handle_type"))
    builder.buttons([
        ("path:ht_sel", "Set on selected", ("op", "motion_path.set_handle_type", {"handle_type": wm.handle_type}), {}),
        ("path:ht_all", "Set on all", ("op", "motion_path.set_handle_type_all", {"handle_type": wm.handle_type}), {}),
    ])
    around = wm.mpp_display_type == 'CURRENT_FRAME'
    builder.block("Show", 264.0 if around else 204.0)
    builder.segmented("path:range", RANGE_OPTS, wm.mpp_display_type, _setter("mpp_display_type"))
    if around:
        builder.steppers([("path:before", "Before", wm.mpp_frames_before, _stepper("mpp_frames_before")),
                    ("path:after", "After", wm.mpp_frames_after, _stepper("mpp_frames_after"))])
    builder.switch("path:speed", "Speed colours", wm.mpp_speed_colors, _toggle("mpp_speed_colors"))
    builder.switch("path:keynums", "Key frame numbers", wm.mpp_show_keyframe_numbers, _toggle("mpp_show_keyframe_numbers"))
    if wm.direct_manipulation_active:
        builder.note("Drag a key. Shift-click picks more, Shift-drag moves them together.")


# ---------------------------------------------------------------- settings + register

def _on_live(self, context):
    if self.auto_update_active:
        curve.start_auto_update()
    else:
        curve.stop_auto_update()
    hud.tag_redraw()


def _redraw(self, context):
    curve.tag_redraw()


_WM_PROPS = {
    "auto_update_active": lambda: bpy.props.BoolProperty(
        name="Update Live", description="Update the motion paths while you animate", default=True, update=_on_live),
    "auto_update_timer_interval": lambda: bpy.props.FloatProperty(
        name="Every", description="Seconds between live updates", default=0.1, min=0.1, max=1.0),
    "update_mode": lambda: bpy.props.EnumProperty(
        name="Update Mode",
        items=[('TIMER', "Real Time", "Update while you drag (medium or fast computers)"),
               ('EVENT', "After a Change", "Update when you let go (slow computers)")],
        default='TIMER'),
    "generic_offest_active": lambda: bpy.props.BoolProperty(name="Smart Offset", default=False),
    "anim_deactivate_keyframe_operator": lambda: bpy.props.BoolProperty(name="Insert Keys on Path", default=False),
    "direct_manipulation_active": lambda: bpy.props.BoolProperty(
        name="Edit Keys on Path", description="Show and drag keys and handles on the motion path", default=False),
    "auto_sapty_active": lambda: bpy.props.BoolProperty(default=False),
    "auto_midawq_timer_interval": lambda: bpy.props.FloatProperty(
        name="Interval", description="How often the keys on the path check for changes (seconds)",
        default=0.1, min=0.05, max=1.0),
    "handle_type": lambda: bpy.props.EnumProperty(
        name="Handle Type", description="Handle type the Set buttons put on the location keys",
        items=handles.HANDLE_TYPES, default='AUTO_CLAMPED', update=_redraw),
    "show_all_handles": lambda: bpy.props.BoolProperty(
        name="Handles on All Keys", description="Show the handles of every key", default=True, update=_redraw),
    "show_only_selected_handles": lambda: bpy.props.BoolProperty(
        name="Handles on Selected Keys", description="Show the handles of the selected keys", default=False,
        update=_redraw),
}
_RUNTIME_FLAGS = ("generic_offest_active", "anim_deactivate_keyframe_operator")

classes = (RIGKIT_OT_path_make, RIGKIT_OT_path_clear, RIGKIT_OT_path_offset_run, RIGKIT_OT_path_offset,
           RIGKIT_OT_path_insert_run, RIGKIT_OT_path_insert, RIGKIT_PT_paths)


@persistent
def _on_load_post(*_args):
    """Modal tools do not survive loading a file: show them as stopped."""
    try:
        wm = bpy.context.window_manager
        for name in _RUNTIME_FLAGS:
            if getattr(wm, name, False):
                setattr(wm, name, False)
        RIGKIT_OT_path_insert_run.running = None
    except Exception:
        pass


def _over_hud(area, region, x, y):
    return hud.hit_window(area, region.x + x, region.y + y)


def register():
    global _skipped
    _skipped = hasattr(bpy.types, "VIEW3D_PT_motion_path")  # Motion Path Pro itself is on: same operators
    if not _skipped:
        for name, make in _WM_PROPS.items():
            setattr(bpy.types.WindowManager, name, make())
        curve.register()
        handles.register()
        handles.set_ui_blocker(_over_hud)
        for cls in classes:
            bpy.utils.register_class(cls)
        if _on_load_post not in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.append(_on_load_post)
        curve.start_auto_update()  # stops by itself when Update live is off
    hud.add_panel("paths", "Motion Paths", "Paths", dock_icons.PATHS, build, order=50, header=header)


def unregister():
    hud.remove_panel("paths")
    if _skipped:
        return
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    try:
        wm = bpy.context.window_manager
        if wm.direct_manipulation_active:
            handles.stop(bpy.context)
        for name in _RUNTIME_FLAGS:
            setattr(wm, name, False)
    except Exception:
        pass
    RIGKIT_OT_path_insert_run.running = None
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    handles.set_ui_blocker(None)
    handles.unregister()
    curve.unregister()
    for name in _WM_PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
