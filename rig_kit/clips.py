# SPDX-License-Identifier: GPL-3.0-or-later
"""Every clip at once: each animation in the file that is this rig's goes to Studio (or into one file), with its name,
priority and loop (zter, 2026-12-22). Each is opened, read as Save to Studio reads the open one, and put back."""
import contextlib
import json
import re
import zlib

import bpy
from bpy_extras.io_utils import ExportHelper

from . import curves, driver, hud, keys

PRIORITIES = ("Idle", "Movement", "Action", "Core")
LOOP, PRIORITY = "rk_clip_loop", "rk_clip_priority"   # on the action: what was picked for it last time
_other = [0]
TWEAKING = "Leave the NLA strip first (Tab in the NLA editor)"


def other_open():
    """A clip that isn't the one the user has open is being read (the timeline's markers are not its)."""
    return _other[0] > 0


def of(obj):
    """The rig's clips: actions that move its bones, by name. Not the smooth original a stepped one keeps aside."""
    bones, found = set(obj.data.bones.keys()), []
    aside = {other[keys.BACKUP] for other in bpy.data.objects if isinstance(other.get(keys.BACKUP), str)}
    aside |= {other[keys.BACKUP].name for other in bpy.data.objects if isinstance(other.get(keys.BACKUP), bpy.types.Action)}
    mine = obj.animation_data.action if obj.animation_data is not None else None
    elsewhere = {other.animation_data.action for other in bpy.data.objects
                 if other != obj and other.animation_data is not None and other.animation_data.action not in (None, mine)}
    for action in bpy.data.actions:
        if action.library is not None or action.name in aside:
            continue
        fcurve_list = [fcurve for fcurve in curves.action_fcurves(action) if curves.bone_of(fcurve)]
        moved = {curves.bone_of(fcurve) for fcurve in fcurve_list}
        span = curves.key_range(fcurve_list)
        if action in elsewhere and moved & bones and all(driver.SPEC in obj.pose.bones[name] for name in moved & bones):
            continue   # every rig's handle is called Handle: the clip of another rig's driver
        if moved and len(moved & bones) * 2 > len(moved) and span is not None and span[1] - span[0] >= 1:
            found.append(action)
    return sorted(found, key=lambda action: action.name.lower())


def guess(name):
    """(priority, loop) from what a clip is called."""
    words = set(re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))
    if words & {"idle", "breathe", "breathing", "stance"}:
        return "Idle", True
    if words & {"walk", "run", "jog", "sprint", "strafe", "climb", "swim", "crawl", "fall", "walking", "running", "cycle"}:
        return "Movement", True
    return "Action", "loop" in words


CHANNELS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")


def _others(obj, actions):
    """What these clips key that isn't a bone's place: an influence, a driver's or a rig's setting. -> {(path, index): value}"""
    found = {}
    for action in actions:
        for fcurve in curves.action_fcurves(action) if action is not None else ():
            path, index = fcurve.data_path, fcurve.array_index
            if curves.bone_of(fcurve) and path.rsplit(".", 1)[-1] in CHANNELS:
                continue
            try:
                value = obj.path_resolve(path)
                if hasattr(value, "__len__") and not isinstance(value, str):
                    value = value[index]
            except (ValueError, IndexError):   # something this rig doesn't have
                continue
            found[path, index] = value
    return found


def _put_others(obj, values):
    for (path, index), value in values.items():
        try:
            if path.endswith('"]'):
                at = path.rindex('["')
                owner, name = obj.path_resolve(path[:at]) if at else obj, bpy.utils.unescape_identifier(path[at + 2:-2])
                now = owner[name]
                if hasattr(now, "__len__") and not isinstance(now, str):
                    now[index] = value
                else:
                    owner[name] = value
            else:
                head, _, name = path.rpartition(".")
                owner = obj.path_resolve(head) if head else obj
                now = getattr(owner, name)
                if hasattr(now, "__len__") and not isinstance(now, str):
                    now[index] = value
                else:
                    setattr(owner, name, value)
        except (ValueError, KeyError, AttributeError, TypeError) as error:
            print("Mastery: %s could not be put back: %s" % (path, error))


@contextlib.contextmanager
def opened(obj, action):
    """The rig with this clip open and the scene set to its frames, for as long as the block runs."""
    scene, anim = bpy.context.scene, obj.animation_data_create()
    same = anim.action == action   # the open one too is as long as its keys, not as the timeline
    if anim.use_tweak_mode:
        raise RuntimeError(TWEAKING)
    was = (anim.action, anim.action_slot_handle, anim.use_nla)
    frames = (scene.frame_start, scene.frame_end, scene.frame_current)
    poses = {bone.name: [tuple(getattr(bone, channel)) for channel in CHANNELS] for bone in obj.pose.bones}
    others = _others(obj, (anim.action, action))   # one clip's must not stay on for the next
    _other[0] += not same
    try:
        if not same:
            anim.use_nla = False
            anim.action = action
            if anim.action_slot is None and len(anim.action_suitable_slots):
                anim.action_slot = anim.action_suitable_slots[0]
            for bone in obj.pose.bones:   # a bone this clip leaves alone is at rest, not where the open clip has it
                bone.matrix_basis.identity()
        first_frame, last_frame = curves.key_range(curves.fcurves(obj) or list(curves.action_fcurves(action)))
        scene.frame_start, scene.frame_end = int(round(first_frame)), int(round(last_frame))
        scene.frame_set(scene.frame_start)
        yield
    finally:
        _other[0] -= not same
        if not same:
            anim.action = was[0]
            if was[0] is not None:
                anim.action_slot_handle = was[1]
            anim.use_nla = was[2]
        scene.frame_start, scene.frame_end = frames[:2]
        scene.frame_set(frames[2])
        _put_others(obj, others)
        for name, values in poses.items():   # the channels themselves: a matrix forgets full turns
            for channel, value in zip(CHANNELS, values):
                setattr(obj.pose.bones[name], channel, value)
        bpy.context.view_layer.update()


class RigKitClip(bpy.types.PropertyGroup):
    """One row of the list."""
    on: bpy.props.BoolProperty(default=True, description="Send this one")
    loop: bpy.props.BoolProperty(name="Loop", description="It repeats")
    priority: bpy.props.EnumProperty(items=[(p, p, "") for p in PRIORITIES], default="Action")


class _ClipsOp:
    rows: bpy.props.CollectionProperty(type=RigKitClip)

    @classmethod
    def poll(cls, context):
        from .controls import rig_of
        obj = rig_of(context)
        return obj is not None and bool(len(bpy.data.actions))   # (asked at every redraw: which are the rig's comes later)

    def fill(self, context):
        from .controls import rig_of
        self.rows.clear()
        for action in of(rig_of(context)):
            row = self.rows.add()
            row.name = action.name
            priority, loop = guess(action.name)
            row.priority = action.get(PRIORITY) if action.get(PRIORITY) in PRIORITIES else priority
            row.loop = bool(action.get(LOOP, loop))

    def stuck(self, context):
        """Says why it can't be done, if it can't."""
        from .controls import rig_of
        obj = rig_of(context)
        problem = TWEAKING if obj.animation_data is not None and obj.animation_data.use_tweak_mode else "" if of(obj) else "This rig has no clips yet"
        if problem:
            self.report({'ERROR'}, problem)
        return bool(problem)

    def cut(self, clips):
        """Blender's range starts at 0: what a clip has before that stays behind. -> a warning, or \"\""""
        early = [clip["name"] for clip in clips
                 if curves.key_range(list(curves.action_fcurves(bpy.data.actions[clip["action"]])))[0] < -0.5]
        return ". Without what is before frame 0 in %s" % ", ".join(early) if early else ""

    def draw(self, context):
        col = self.layout.column(align=True)
        for row in self.rows:
            line = col.row(align=True)
            line.prop(row, "on", text=row.name)
            part = line.row(align=True)
            part.enabled = row.on
            part.prop(row, "loop", toggle=True)
            part.prop(row, "priority", text="")

    def picked(self, context):
        """The clips to send, as [{action, name, loop, priority}]; remembers what was picked for each."""
        if not len(self.rows):
            self.fill(context)
        for row in self.rows:
            action = bpy.data.actions.get(row.name)
            if action is not None:
                action[LOOP], action[PRIORITY] = row.loop, row.priority
        return [{"action": row.name, "name": row.name, "loop": row.loop, "priority": row.priority}
                for row in self.rows if row.on and row.name in bpy.data.actions]


class RIGKIT_OT_clips_send(_ClipsOp, bpy.types.Operator):
    """Save every clip of this rig in Studio, on the rig selected there"""
    bl_idname = "rig_kit.clips_send"
    bl_label = "Send Every Clip"

    rows: bpy.props.CollectionProperty(type=RigKitClip)

    def invoke(self, context, event):
        if self.stuck(context):
            return {'CANCELLED'}
        self.fill(context)
        return context.window_manager.invoke_props_dialog(self, width=380, confirm_text="Send")

    def execute(self, context):
        if self.stuck(context):
            return {'CANCELLED'}
        from .controls import rig_of
        from .roblox.server.requests import outbox, studio_said
        clips = self.picked(context)
        if not clips:
            self.report({'ERROR'}, "No clip is ticked")
            return {'CANCELLED'}
        outbox.append({"type": "clips", "armature": rig_of(context).name, "clips": clips})
        studio_said.update(text="%d clips on their way…" % len(clips), bad=False)
        self.report({'WARNING'} if self.cut(clips) else {'INFO'}, "Studio saves %d clips in a moment%s" % (len(clips), self.cut(clips)))
        return {'FINISHED'}


class RIGKIT_OT_clips_file(_ClipsOp, bpy.types.Operator, ExportHelper):
    """Save every clip of this rig in one file. In Studio: Mastery > Anim > Bring in > Open a file"""
    bl_idname = "rig_kit.clips_file"
    bl_label = "Every Clip to a File"

    filename_ext = ".rbxanim"
    filter_glob: bpy.props.StringProperty(default="*.rbxanim", options={'HIDDEN'})
    rows: bpy.props.CollectionProperty(type=RigKitClip)

    def invoke(self, context, event):
        if self.stuck(context):
            return {'CANCELLED'}
        self.fill(context)
        self.filepath = bpy.path.clean_name(bpy.path.display_name_from_filepath(bpy.data.filepath) or "Clips") + " clips.rbxanim"
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if self.stuck(context):
            return {'CANCELLED'}
        from .controls import rig_of
        from .roblox.animation.serialization import serialize
        obj, found = rig_of(context), []
        clips = self.picked(context)
        for clip in clips:
            with opened(obj, bpy.data.actions[clip["action"]]):
                found.append({"name": clip["name"], "loop": clip["loop"], "priority": clip["priority"], "animation": serialize(obj)})
        if not found:
            self.report({'ERROR'}, "No clip is ticked")
            return {'CANCELLED'}
        with open(self.filepath, "wb") as out:
            out.write(zlib.compress(json.dumps({"clips": found}, separators=(",", ":")).encode(), 9))
        self.report({'WARNING'} if self.cut(clips) else {'INFO'}, "Saved %d clips in one file%s" % (len(found), self.cut(clips)))
        return {'FINISHED'}


CLASSES = (RigKitClip, RIGKIT_OT_clips_send, RIGKIT_OT_clips_file)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
