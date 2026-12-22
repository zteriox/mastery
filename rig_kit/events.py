# SPDX-License-Identifier: GPL-3.0-or-later
"""Events: a name on a frame ("hit", "footstep") that arrives in Roblox as an animation event, for a script to listen to
with GetMarkerReachedSignal (zter, 2026-12-22).

They belong to the clip: they are its action's own markers, so Retime moves them and every clip keeps its own. A plain
marker dropped on the timeline (M) counts too, for the clip that is open. "hit=heavy" sends heavy along as its value.
"""
import bpy

from . import curves, dock_icons, hud
from .controls import rig_of

USUAL = ("hit", "footstep", "swing", "end")
_state = {"pick": None, "offset": 0}   # pick: (is it the timeline's, name, frame)


def split_name(text):
    """"hit=heavy" -> ("hit", "heavy")"""
    name, _, value = text.partition("=")
    return name.strip(), value.strip()


def action_of(obj):
    return obj.animation_data.action if obj is not None and obj.animation_data is not None else None


def markers_of(obj, scene):
    """[(marker, is it the timeline's)] of the clip that is open, in time order. A marker bound to a camera is a cut."""
    action = action_of(obj)
    own = [(marker, False) for marker in action.pose_markers] if action is not None else []
    timeline = [(marker, True) for marker in scene.timeline_markers if marker.camera is None]
    return sorted((entry for entry in own + timeline if split_name(entry[0].name)[0]), key=lambda entry: (entry[0].frame, entry[0].name))


def payload(obj, scene, first_frame, last_frame, fps, timeline=True):
    """The events of the open clip as the export writes them. -> [{t, name, value}]"""
    found, seen = [], set()
    for marker, on_timeline in markers_of(obj, scene):
        name, value = split_name(marker.name)
        if not first_frame <= marker.frame <= last_frame or (on_timeline and not timeline) or (marker.frame, name) in seen:
            continue
        seen.add((marker.frame, name))
        found.append({"t": (marker.frame - first_frame) / fps, "name": name, "value": value})
    return found


def add_to(data, obj):
    """The exporter hands its animation over: its events go in."""
    info = data.get("export_info") or {}
    if "frame_start" in info and info.get("fps"):
        from . import clips
        found = payload(obj, bpy.context.scene, info["frame_start"], info["frame_end"], info["fps"], timeline=not clips.other_open())
        if found:
            data["events"] = found
    return data


def signature(obj):
    """Changes when an event does, for live sync."""
    return repr([(marker.frame, marker.name) for marker, _ in markers_of(obj, bpy.context.scene)])


def receive(obj, data):
    """An animation came from Studio: its events go on the clip it became."""
    action = action_of(obj)
    fps = (data.get("export_info") or {}).get("fps") or curves.scene_fps()
    if action is not None and data.get("events"):   # one that went out from the timeline comes back as the clip's own
        scene, names = bpy.context.scene, {str(event.get("name", "")).strip() for event in data["events"]}
        for marker, on_timeline in markers_of(obj, scene):
            if on_timeline and split_name(marker.name)[0] in names and scene.frame_start <= marker.frame <= scene.frame_end:
                scene.timeline_markers.remove(marker)
    for event in data.get("events") or () if action is not None else ():
        name, value = str(event.get("name", "")).strip(), str(event.get("value", "") or "").strip()
        if name:
            marker = action.pose_markers.new(name + ("=" + value if value else ""))
            marker.frame = int(round(float(event["t"]) * fps)) + bpy.context.scene.frame_start


# ---------------------------------------------------------------- operators

class _EventOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return action_of(rig_of(context)) is not None

    def picked(self, context):
        return next(((marker, on_timeline) for marker, on_timeline in markers_of(rig_of(context), context.scene)
                     if (on_timeline, marker.name, marker.frame) == _state["pick"]), (None, False))


class RIGKIT_OT_event_add(_EventOp, bpy.types.Operator):
    """Put an event on this frame of the clip"""
    bl_idname = "rig_kit.event_add"
    bl_label = "Add Event"

    name: bpy.props.StringProperty(name="Name", description="What your script listens for", default="hit")
    value: bpy.props.StringProperty(name="Value", description="Sent along to the script. Can stay empty", default="")
    ask: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        if not self.ask:
            return self.execute(context)
        return context.window_manager.invoke_props_dialog(self, width=260, confirm_text="Add")

    def execute(self, context):
        name, value, frame = split_name(self.name)[0], split_name(self.name)[1] or self.value.strip(), context.scene.frame_current
        if not name:
            self.report({'ERROR'}, "An event needs a name")
            return {'CANCELLED'}
        obj, full = rig_of(context), name + ("=" + value if value else "")
        for marker, _on_timeline in markers_of(obj, context.scene):
            if marker.frame == frame and split_name(marker.name)[0] == name:
                marker.name = full   # one of a name a frame: only its value changes
                break
        else:
            marker = action_of(obj).pose_markers.new(full)
            marker.frame = frame
        _state["pick"] = None
        hud.tag_redraw()
        _redraw_timelines()
        self.report({'INFO'}, "%s on frame %d" % (name, frame))
        return {'FINISHED'}


class RIGKIT_OT_event_go(_EventOp, bpy.types.Operator):
    """Go to this event"""
    bl_idname = "rig_kit.event_go"
    bl_label = "Show Event"

    index: bpy.props.IntProperty(options={'HIDDEN'})

    def execute(self, context):
        found = markers_of(rig_of(context), context.scene)
        if not 0 <= self.index < len(found):
            return {'CANCELLED'}
        marker, on_timeline = found[self.index]
        _state["pick"] = (on_timeline, marker.name, marker.frame)
        context.scene.frame_set(marker.frame)
        return {'FINISHED'}


class RIGKIT_OT_event_edit(_EventOp, bpy.types.Operator):
    """Rename the picked event, or move or remove it"""
    bl_idname = "rig_kit.event_edit"
    bl_label = "Change Event"

    what: bpy.props.EnumProperty(items=[('NAME', "Name", ""), ('HERE', "Move to this frame", ""), ('REMOVE', "Remove", "")], options={'HIDDEN'})
    name: bpy.props.StringProperty(name="Name", description="name, or name=value")

    def invoke(self, context, event):
        marker, _ = self.picked(context)
        if marker is None or self.what != 'NAME':
            return self.execute(context)
        self.name = marker.name
        return context.window_manager.invoke_props_dialog(self, width=260, confirm_text="Rename")

    def execute(self, context):
        marker, on_timeline = self.picked(context)
        if marker is None:
            self.report({'ERROR'}, "Pick an event first")
            return {'CANCELLED'}
        if self.what == 'REMOVE':
            (context.scene.timeline_markers if on_timeline else action_of(rig_of(context)).pose_markers).remove(marker)
            _state["pick"] = None
        else:
            if self.what == 'HERE':
                marker.frame = context.scene.frame_current
            elif split_name(self.name)[0]:
                marker.name = self.name.strip()
            _state["pick"] = (on_timeline, marker.name, marker.frame)
        hud.tag_redraw()
        _redraw_timelines()
        return {'FINISHED'}


def script_for(names):
    """The Roblox side: a listener for each event."""
    lines = ["-- track: the AnimationTrack from Animator:LoadAnimation(animation)"]
    for name in names:
        lines += ['track:GetMarkerReachedSignal("%s"):Connect(function(value)' % name.replace("\\", "\\\\").replace('"', '\\"'),
                  "\t-- %s" % name.replace("\n", " "), "end)"]
    return "\n".join(lines) + "\n"


class RIGKIT_OT_event_script(_EventOp, bpy.types.Operator):
    """Copy the lines a Roblox script needs to hear these events"""
    bl_idname = "rig_kit.event_script"
    bl_label = "Copy Script"
    bl_options = {'REGISTER'}

    def execute(self, context):
        names = list(dict.fromkeys(split_name(marker.name)[0] for marker, _ in markers_of(rig_of(context), context.scene)))
        if not names:
            self.report({'ERROR'}, "This clip has no events yet")
            return {'CANCELLED'}
        context.window_manager.clipboard = script_for(names)
        self.report({'INFO'}, "Copied. Paste it in your script")
        return {'FINISHED'}


# ---------------------------------------------------------------- the card

def _scroll(step):
    _state["offset"] = max(0, _state["offset"] + step)


def quick_names():
    """Four to add at one click: the ones this file uses most, then the usual ones."""
    used = {}
    for action in bpy.data.actions:
        for marker in action.pose_markers:
            name = split_name(marker.name)[0]
            if name:
                used[name] = used.get(name, 0) + 1
    ordered = sorted(used, key=lambda name: -used[name]) + [name for name in USUAL if name not in used]
    return [name for name in ordered if len(name) <= 12][:4]


def build(builder, context):
    obj = rig_of(context)
    if action_of(obj) is None:
        builder.text("Select a rig with an animation to put events on it.", color="text")
        return
    found = markers_of(obj, context.scene)
    builder.block("Add on frame %d" % context.scene.frame_current, 200.0)
    builder.buttons([("event:quick:%d" % i, name, ("op", "rig_kit.event_add", {"name": name, "value": ""}), {})
                     for i, name in enumerate(quick_names())], cols=2)
    builder.buttons([("event:new", "Another name…", ("op", "rig_kit.event_add", {"ask": True, "value": ""}), {})])
    first_frame, last_frame = context.scene.frame_start, context.scene.frame_end
    rows, outside = [], 0
    for index, (marker, on_timeline) in enumerate(found):
        inside = first_frame <= marker.frame <= last_frame
        outside += not inside
        rows.append({"text": marker.name, "note": "f%d" % marker.frame, "muted": not inside,
                     "on": (on_timeline, marker.name, marker.frame) == _state["pick"], "pick": ("op", "rig_kit.event_go", {"index": index})})
    builder.listing("Events in this clip · %d" % len(found), "event", rows, 230.0, _state["offset"], _scroll,
                    empty="None yet. Add one, or press M over the timeline.")
    if any(row["on"] for row in rows):
        builder.block("The one you picked", 200.0)
        builder.buttons([("event:name", "Rename…", ("op", "rig_kit.event_edit", {"what": 'NAME'}), {}),
                         ("event:here", "Move here", ("op", "rig_kit.event_edit", {"what": 'HERE'}), {}),
                         ("event:remove", "Remove", ("op", "rig_kit.event_edit", {"what": 'REMOVE'}), {})], cols=2)
    builder.block("In your script", 150.0)
    builder.buttons([("event:script", "Copy the script", ("op", "rig_kit.event_script", {}), {} if found else {"disabled": True})])
    if outside:
        builder.note("%d outside frames %d to %d won't be sent." % (outside, first_frame, last_frame), "warn")
    else:
        builder.note("They go to Studio with the animation. FBX files can't carry them.")


# ---------------------------------------------------------------- the timeline shows a clip's own events

def _redraw_timelines():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'DOPESHEET_EDITOR':
                area.tag_redraw()


def _draw_timeline():
    import blf
    context = bpy.context
    try:
        obj, space = rig_of(context), context.space_data
        action = action_of(obj)
        if action is None or not len(action.pose_markers) or (space.mode == 'ACTION' and space.show_pose_markers):
            return   # (the Action Editor can show them itself)
        to_region, scale = context.region.view2d.view_to_region, context.preferences.system.ui_scale
        font, last_x, row = 0, -1e9, 0
        blf.size(font, 11 * scale)
        for marker in sorted(action.pose_markers, key=lambda marker: marker.frame):
            x = to_region(marker.frame, 0, clip=False)[0]
            row = (row + 1) % 2 if x < last_x else 0   # names that would touch take turns, up and down
            text = "◆ " + marker.name
            blf.color(font, *hud.C["accent"][:3], 1.0)
            blf.position(font, x - 5 * scale, (5 + 13 * row) * scale, 0)
            blf.draw(font, text)
            last_x = x + blf.dimensions(font, text)[0]
    except Exception as error:   # a broken label must not take the timeline with it
        print("Mastery: event labels:", error)


CLASSES = (RIGKIT_OT_event_add, RIGKIT_OT_event_go, RIGKIT_OT_event_edit, RIGKIT_OT_event_script)
_draw = [None]


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hud.add_panel("events", "Events", "Events", dock_icons.EVENTS, build, order=69)
    if not bpy.app.background:
        _draw[0] = bpy.types.SpaceDopeSheetEditor.draw_handler_add(_draw_timeline, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    if _draw[0] is not None:
        bpy.types.SpaceDopeSheetEditor.draw_handler_remove(_draw[0], 'WINDOW')
        _draw[0] = None
    hud.remove_panel("events")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
