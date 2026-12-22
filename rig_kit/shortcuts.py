"""Shortcuts that pop a tool up in the 3D view (zter, 2026-12-21): Shift A opens Parent, say, and closes it again.

None is set until the user sets one, in the sidebar's Mastery tab or the add-on's preferences. They are kept in the
preferences as {tool id: [key, shift, ctrl, alt]}. The keymap items go in every mode's own keymap, which the
3D view asks first, so a shortcut wins over what Blender has on the same keys (clash() says what that is).
"""
import json

import bpy

from . import hud

KEYS = {}        # tool id -> (event type, shift, ctrl, alt)
_KEYMAPS = []
_CLASH = {}      # tool id -> what its keys did before, looked up when first drawn
_WAITING = {"id": ""}   # the tool that is getting its keys now

# where Blender may have the same keys; the first ones are what an animator meets first
MAPS = ("Pose", "Object Mode", "Armature", "Mesh", "Object Non-modal", "3D View", "Frames", "Screen", "Window")
# where a shortcut goes: the modes that use keys of their own; 3D View is the net under the others
MODES = ("Object Mode", "Pose", "Armature", "Mesh", "Curve", "Curves", "Metaball", "Lattice", "Sculpt", "Weight Paint",
         "Vertex Paint", "Image Paint", "Object Non-modal", "3D View")
MODIFIERS = {'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_ALT', 'RIGHT_ALT', 'OSKEY', 'HYPER', 'APP',
             'CAPS_LOCK'}
NOT_KEYS = ("MOUSE", "TIMER", "NDOF", "TRACKPAD", "WINDOW", "TABLET", "PEN", "ERASER", "TEXTINPUT", "TWEAK", "XR_",
            "ACTIONZONE", "INBETWEEN", "NONE")


def is_key(event_type):
    """A key of the keyboard that a shortcut can end in."""
    return event_type not in MODIFIERS and not any(word in event_type for word in NOT_KEYS)


def label(keys):
    """What the shortcut is called: Shift A."""
    event_type, shift, ctrl, alt = keys
    items = bpy.types.KeyMapItem.bl_rna.properties["type"].enum_items
    name = items[event_type].name if event_type in items else event_type
    return " ".join([word for word, held in (("Ctrl", ctrl), ("Alt", alt), ("Shift", shift)) if held] + [name])


def clash(panel_id):
    """What Blender (or another add-on) has on this tool's keys, "" when they are free."""
    if panel_id not in _CLASH:
        found, (event_type, *held) = [], KEYS[panel_id]
        keyconfig = bpy.context.window_manager.keyconfigs.user
        for map_name in MAPS:
            keymap = keyconfig.keymaps.get(map_name) if keyconfig is not None else None
            for item in keymap.keymap_items if keymap is not None else ():
                if item.active and item.type == event_type and item.idname != RIGKIT_OT_shortcut.bl_idname \
                        and (item.any or [bool(item.shift), bool(item.ctrl), bool(item.alt)] == list(held)):
                    found.append("%s (%s)" % (item.name, map_name))
                    break
        _CLASH[panel_id] = found[0] + (" +%d" % (len(found) - 1) if len(found) > 1 else "") if found else ""
    return _CLASH[panel_id]


def set_keys(context, panel_id, keys):
    """Give a tool its keys, or none. Another tool on the same keys loses them. -> that tool's id, or None"""
    taken = next((other for other, held in KEYS.items() if keys and held == keys and other != panel_id), None)
    KEYS.pop(taken, None)
    KEYS.pop(panel_id, None)
    if keys:
        KEYS[panel_id] = keys
    preferences = hud.prefs()
    if preferences is not None:
        preferences.hud_keys = json.dumps(KEYS)
        context.preferences.is_dirty = True
    _apply()
    return taken


def _load():
    KEYS.clear()
    preferences = hud.prefs()
    try:
        kept = json.loads(preferences.hud_keys) if preferences is not None and preferences.hud_keys else {}
        for panel_id, (event_type, shift, ctrl, alt) in kept.items():
            KEYS[panel_id] = (str(event_type), bool(shift), bool(ctrl), bool(alt))
    except (ValueError, TypeError, AttributeError):
        print("Mastery: the saved shortcuts could not be read")


def _apply():
    _remove()
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None or not KEYS:
        return
    for map_name in MODES:
        keymap = keyconfig.keymaps.new(name=map_name, space_type='VIEW_3D' if map_name == "3D View" else 'EMPTY')
        for panel_id, (event_type, shift, ctrl, alt) in KEYS.items():
            try:
                item = keymap.keymap_items.new(RIGKIT_OT_shortcut.bl_idname, event_type, 'PRESS',
                                               shift=shift, ctrl=ctrl, alt=alt)
            except TypeError:   # a key this Blender doesn't know
                continue
            item.properties.tool = panel_id
            _KEYMAPS.append((keymap, item))


def _remove():
    _CLASH.clear()
    for keymap, item in _KEYMAPS:
        try:
            keymap.keymap_items.remove(item)
        except Exception:
            pass
    _KEYMAPS.clear()


def _redraw(context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {'VIEW_3D', 'PREFERENCES'}:
                area.tag_redraw()


class RIGKIT_OT_shortcut(bpy.types.Operator):
    """Pop this Mastery tool up, or close it if it is open"""
    bl_idname = "rig_kit.shortcut"
    bl_label = "Open Mastery Tool"
    bl_options = {'INTERNAL'}

    tool: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):   # typing in a text object stays typing
        return context.area is not None and context.area.type == 'VIEW_3D' and context.mode != 'EDIT_TEXT'

    def execute(self, context):
        if hud.panel(self.tool) is None:
            return {'PASS_THROUGH'}
        context.window_manager.rigkit_hud_show = True
        if not hud.hud_visible(context):
            self.report({'INFO'}, "Turn on Overlays and Gizmos to see the HUD")
            return {'CANCELLED'}
        hud.summon(context, self.tool)
        return {'FINISHED'}


class RIGKIT_OT_shortcut_set(bpy.types.Operator):
    """Click, then press the keys you want for this tool. Esc or a click leaves it as it was"""
    bl_idname = "rig_kit.shortcut_set"
    bl_label = "Set Shortcut"
    bl_options = {'INTERNAL'}

    tool: bpy.props.StringProperty()

    def invoke(self, context, event):
        _WAITING["id"] = self.tool
        context.window_manager.modal_handler_add(self)
        _redraw(context)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.value != 'PRESS' or event.type in MODIFIERS:
            return {'RUNNING_MODAL'}
        if event.type in {'ESC', 'LEFTMOUSE', 'RIGHTMOUSE'}:
            self.cancel(context)
            return {'CANCELLED'}
        if not is_key(event.type):
            return {'RUNNING_MODAL'}
        keys = (event.type, bool(event.shift), bool(event.ctrl), bool(event.alt))
        entry, taken = hud.panel(self.tool), hud.panel(set_keys(context, self.tool, keys))
        self.cancel(context)
        if entry is not None:
            self.report({'INFO'}, "%s opens %s%s" % (label(keys), entry["short"],
                                                     ", not %s any more" % taken["short"] if taken else ""))
        return {'FINISHED'}

    def cancel(self, context):
        _WAITING["id"] = ""
        _redraw(context)


class RIGKIT_OT_shortcut_clear(bpy.types.Operator):
    """Take this tool's shortcut away"""
    bl_idname = "rig_kit.shortcut_clear"
    bl_label = "Remove Shortcut"
    bl_options = {'INTERNAL'}

    tool: bpy.props.StringProperty()

    def execute(self, context):
        set_keys(context, self.tool, None)
        _redraw(context)
        return {'FINISHED'}


def draw(layout):
    """A row for each tool: its name, its keys (click to change them), and a cross that takes them away."""
    layout.label(text="Opens a tool, press again to close")
    col = layout.column(align=True)
    for entry in hud.PANELS:
        panel_id = entry["id"]
        split = col.split(factor=0.4)
        split.label(text=entry["short"])
        row, waiting = split.row(align=True), _WAITING["id"] == panel_id
        row.operator(RIGKIT_OT_shortcut_set.bl_idname, depress=waiting,
                     text="Press keys..." if waiting else label(KEYS[panel_id]) if panel_id in KEYS else "Not set").tool = panel_id
        if panel_id in KEYS:
            row.operator(RIGKIT_OT_shortcut_clear.bl_idname, text="", icon='X').tool = panel_id
            if clash(panel_id):
                col.label(text="Replaces " + clash(panel_id), icon='INFO')


class RIGKIT_PT_shortcuts(bpy.types.Panel):
    bl_label = "Shortcuts"
    bl_idname = "RIGKIT_PT_shortcuts"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_parent_id = "RIGKIT_PT_sidebar"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        draw(self.layout)


CLASSES = (RIGKIT_OT_shortcut, RIGKIT_OT_shortcut_set, RIGKIT_OT_shortcut_clear, RIGKIT_PT_shortcuts)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _load()
    _apply()


def unregister():
    _remove()
    _WAITING["id"] = ""
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
