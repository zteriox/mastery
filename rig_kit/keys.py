# SPDX-License-Identifier: GPL-3.0-or-later
"""Keys: clean a rig's curves, split keys, stepped animation, a frame rate change that keeps the timing, and the
timing of a section: faster, slower, backwards, or one part a frame later.

Smooth takes wobbles and spare keys away but keeps the poses: key values move only where a wobble is smaller than
Bumps, overshooting handles get clamped, and a key goes only if the curve stays within Exact of where it was on
every half frame. Both are shares of each curve's own range.
From Draco's Roblox Blender Link add-on (2026-12-15), on Blender 5's slotted actions.
"""
import math
import time
from dataclasses import dataclass
from typing import NamedTuple, Optional

import bpy

from . import curves, dock_icons, hud, noise
from .controls import rig_of

STEP = 0.5   # frames between the samples Smooth compares against
BACKUP = "rigkit_step_backup"   # on the rig: the smooth action a stepped one is sampled from
FPS = (24, 30, 60, 120)


def _keys(fcurve):
    """The curve's keys in time order."""
    return sorted(fcurve.keyframe_points, key=lambda key: key.co.x)


def _sample(fcurve, first_frame, last_frame):
    """The curve's value every STEP frames from first_frame to last_frame."""
    count = int(round((last_frame - first_frame) / STEP)) + 1
    return [fcurve.evaluate(first_frame + i * STEP) for i in range(count)]


def _set_value(key, value):
    """Move a key up or down to value, its handles with it."""
    value_change = value - key.co.y
    key.co.y = value
    key.handle_left.y += value_change
    key.handle_right.y += value_change


def clean_curve(fcurve, bump, overshoot, optimize, exact, soften):
    """Smooth one curve. -> (bumps flattened, overshoots clamped, keys removed)"""
    keys = _keys(fcurve)
    if len(keys) < 3:
        return 0, 0, 0
    first_frame, last_frame = keys[0].co.x, keys[-1].co.x
    before = _sample(fcurve, first_frame, last_frame)
    value_range = max(max(before) - min(before), 1e-9)
    tolerance = max(exact * value_range, 1e-6)
    bumps = clamped = removed = 0
    for _ in range(3 if bump > 0 else 0):   # flattening one wobble can leave a smaller one
        flattened = 0
        for previous, key, following in zip(keys, keys[1:], keys[2:]):
            if (key.co.y - previous.co.y) * (following.co.y - key.co.y) < 0:
                line = previous.co.y + (following.co.y - previous.co.y) * (key.co.x - previous.co.x) \
                    / max(following.co.x - previous.co.x, 1e-9)
                if abs(key.co.y - line) < bump * value_range:
                    _set_value(key, line)
                    flattened += 1
        fcurve.update()
        bumps += flattened
        if not flattened:
            break
    if overshoot:
        for key, following in zip(keys, keys[1:]):
            if key.interpolation != 'BEZIER':
                continue
            low, high = sorted((key.co.y, following.co.y))
            between = [fcurve.evaluate(key.co.x + (following.co.x - key.co.x) * j / 8) for j in range(1, 8)]
            if max(max(between) - high, low - min(between)) > tolerance:
                key.handle_right_type = following.handle_left_type = 'AUTO_CLAMPED'
                if key.handle_left_type in {'AUTO', 'FREE', 'ALIGNED'}:
                    key.handle_left_type = 'AUTO_CLAMPED'
                if following.handle_right_type in {'AUTO', 'FREE', 'ALIGNED'}:
                    following.handle_right_type = 'AUTO_CLAMPED'
                clamped += 1
        fcurve.update()
    if soften > 0:
        values = [key.co.y for key in keys]
        for i in range(1, len(keys) - 1):
            _set_value(keys[i], values[i] + ((values[i - 1] + values[i + 1]) / 2 - values[i]) * soften)
        fcurve.update()
    if optimize:
        reference = _sample(fcurve, first_frame, last_frame)
        points = fcurve.keyframe_points
        i = 1
        while i < len(points) - 1:
            key = points[i]
            near_first = points[max(0, i - 2)].co.x
            near_last = points[min(len(points) - 1, i + 2)].co.x
            was = (key.co.x, key.co.y, key.interpolation, key.easing, key.handle_left_type, key.handle_right_type,
                   tuple(key.handle_left), tuple(key.handle_right))
            points.remove(key)
            fcurve.update()
            samples = range(max(0, int((near_first - first_frame) / STEP)),
                            min(len(reference) - 1, math.ceil((near_last - first_frame) / STEP)) + 1)
            if any(abs(fcurve.evaluate(first_frame + j * STEP) - reference[j]) > tolerance for j in samples):
                key = points.insert(was[0], was[1], options={'FAST'})
                key.interpolation, key.easing, key.handle_left_type, key.handle_right_type = was[2:6]
                key.handle_left, key.handle_right = was[6:]
                fcurve.update()
                i += 1
            else:
                removed += 1
    return bumps, clamped, removed


def split_between(fcurve_list):
    """A key halfway between every two. -> how many"""
    added = 0
    for fcurve in fcurve_list:
        keys = _keys(fcurve)
        halfways = [round((key.co.x + following.co.x) / 2) for key, following in zip(keys, keys[1:])
                    if following.co.x - key.co.x >= 2]
        for frame in halfways:
            added += curves.split(fcurve, frame)
    return added


def split_here(fcurve_list, frame):
    """A key on every curve at frame, the motion unchanged. -> how many"""
    return sum(curves.split(fcurve, frame) for fcurve in fcurve_list)


# ---------------------------------------------------------------- stepped

def is_stepped(obj):
    return obj.get(BACKUP, "") in bpy.data.actions


@noise.quiet
def step(obj, every, keep):
    """Hold a pose every `every` frames, sampled from the smooth animation (kept aside the first time)."""
    anim = obj.animation_data
    if not is_stepped(obj):
        backup = anim.action.copy()
        backup.name = anim.action.name + " (smooth)"
        backup.use_fake_user = True
        obj[BACKUP] = backup.name
    smooth_curves = list(curves.action_fcurves(bpy.data.actions[obj[BACKUP]]))
    keyed = curves.key_range(smooth_curves)
    if keyed is None:
        return
    first_frame, last_frame = int(round(keyed[0])), int(round(keyed[1]))
    held_frames = set(range(first_frame, last_frame + 1, max(1, every))) | {last_frame}
    for smooth in smooth_curves:
        own_keys = {int(round(key.co.x)) for key in smooth.keyframe_points} if keep else set()
        frames = sorted(held_frames | own_keys)
        fcurve = curves.ensure_fcurve(obj, smooth.data_path, smooth.array_index,
                                      smooth.group.name if smooth.group else None)
        curves.write_keys(fcurve, frames, [smooth.evaluate(frame) for frame in frames], 'CONSTANT')


@noise.quiet
def unstep(obj, keep):
    """keep: the steps stay and the smooth one goes. Otherwise the smooth one comes back."""
    backup = bpy.data.actions[obj[BACKUP]]
    del obj[BACKUP]
    if keep:
        bpy.data.actions.remove(backup)
        return
    anim = obj.animation_data
    stepped, name = anim.action, anim.action.name
    anim.action = backup
    anim.action_slot = backup.slots[0]
    backup.use_fake_user = False
    if stepped.users == 0:
        bpy.data.actions.remove(stepped)
    backup.name = name


# ---------------------------------------------------------------- frame rate

def change_fps(scene, fps):
    """Another frame rate, the same timing: keys, markers, strips and the frame range all move."""
    from . import layers   # (it needs this module first)
    ratio = fps / curves.scene_fps(scene)
    if abs(ratio - 1.0) < 1e-6:
        return
    start, untouched = scene.frame_start, layers.untouched()

    def scaled(frame):
        return start + (frame - start) * ratio
    for action in bpy.data.actions:
        for fcurve in curves.action_fcurves(action):
            points = list(fcurve.keyframe_points)
            new_frames = [scaled(key.co.x) for key in points]
            if len({round(frame) for frame in new_frames}) == len(new_frames):   # whole frames, unless two keys would land on one
                new_frames = [float(round(frame)) for frame in new_frames]
            handles = [(key.handle_left.x - key.co.x, key.handle_left.y, key.handle_right.x - key.co.x, key.handle_right.y)
                       for key in points]
            for key, frame, (left_offset, left_value, right_offset, right_value) in zip(points, new_frames, handles):
                key.co.x = frame
                key.handle_left = (frame + left_offset * ratio, left_value)
                key.handle_right = (frame + right_offset * ratio, right_value)
            fcurve.update()
        layers.change_fps(action, scaled, ratio)
        noise.move_frames(action, scaled)
    layers.shown_again(untouched)
    for marker in [*scene.timeline_markers] + [marker for action in bpy.data.actions for marker in action.pose_markers]:
        marker.frame = int(round(scaled(marker.frame)))
    for obj in scene.objects:
        for track in obj.animation_data.nla_tracks if obj.animation_data else []:
            for strip in sorted(track.strips, key=lambda strip: strip.frame_start, reverse=ratio > 1):
                new_start, new_end = scaled(strip.frame_start), scaled(strip.frame_end)
                if ratio > 1:
                    strip.frame_end, strip.frame_start = new_end, new_start
                else:
                    strip.frame_start, strip.frame_end = new_start, new_end
    for strip in scene.sequence_editor.strips_all if scene.sequence_editor else []:
        if hasattr(strip, "frame_start"):
            strip.frame_start = int(round(scaled(strip.frame_start)))
    end, now = int(round(scaled(scene.frame_end))), int(round(scaled(scene.frame_current)))
    scene.render.fps, scene.render.fps_base = int(fps), 1.0
    scene.frame_end = end
    noise.follow_all()   # as often a second as before
    scene.frame_set(now)
    from . import driver
    driver.change_fps(scene, fps)   # what sways by itself keeps its speed


# ---------------------------------------------------------------- a section

class KeyRow(NamedTuple):
    """Everything about one key, to write it back changed."""
    frame: float
    value: float
    handle_left: tuple
    handle_right: tuple
    handle_types: tuple   # (left, right)
    interpolation: str
    easing: str


def _rewrite(fcurve, rows):
    """Replace a curve's keys with rows (KeyRow), in time order."""
    points = fcurve.keyframe_points
    points.clear()
    points.add(len(rows))
    for key, row in zip(points, sorted(rows, key=lambda row: row.frame)):
        key.co = (row.frame, row.value)
        key.interpolation, key.easing = row.interpolation, row.easing
        key.handle_left_type = key.handle_right_type = 'FREE'
        key.handle_left, key.handle_right = row.handle_left, row.handle_right
        key.handle_left_type, key.handle_right_type = row.handle_types
    fcurve.update()


def _rows(fcurve):
    """The curve's keys as KeyRows, in time order."""
    return [KeyRow(key.co.x, key.co.y, tuple(key.handle_left), tuple(key.handle_right),
                   (key.handle_left_type, key.handle_right_type), key.interpolation, key.easing)
            for key in _keys(fcurve)]


def retime(fcurve_list, action, first_frame, last_frame, length):
    """Make frames first_frame..last_frame last `length` frames. What comes after moves along; keys stay on whole
    frames."""
    stretch, extra = length / (last_frame - first_frame), length - (last_frame - first_frame)

    def moved(frame):
        if frame <= first_frame:
            return frame
        if frame <= last_frame:
            return first_frame + (frame - first_frame) * stretch
        return frame + extra
    for fcurve in fcurve_list:
        by_frame = {}
        for row in _rows(fcurve):
            frame = row.frame
            outside = frame <= first_frame or frame > last_frame or abs(frame - round(frame)) > 0.01
            new_frame = moved(frame) if outside else round(moved(frame))
            left_grow, right_grow = [(stretch if first_frame < (frame + side * 0.01) < last_frame else 1.0)
                                     for side in (-1, 1)]
            by_frame[round(new_frame, 2)] = row._replace(
                frame=new_frame,
                handle_left=(new_frame + (row.handle_left[0] - frame) * left_grow, row.handle_left[1]),
                handle_right=(new_frame + (row.handle_right[0] - frame) * right_grow, row.handle_right[1]))
        _rewrite(fcurve, list(by_frame.values()))   # (two keys squeezed onto one frame: the later one wins)
    for marker in action.pose_markers:
        marker.frame = round(moved(marker.frame))
    noise.move_frames(action, moved)


def reverse(fcurve_list, first_frame, last_frame):
    """Play frames first_frame..last_frame backwards."""
    mirror = first_frame + last_frame   # a frame f lands on mirror - f
    for fcurve in fcurve_list:
        rows = _rows(fcurve)
        if not rows or rows[-1].frame < first_frame or rows[0].frame > last_frame:
            continue
        for frame in (first_frame, last_frame):   # so the curve is the same outside
            curves.split(fcurve, frame)
        rows = _rows(fcurve)
        inside = [row for row in rows if first_frame - 0.01 <= row.frame <= last_frame + 0.01]
        outside = [row for row in rows if not first_frame - 0.01 <= row.frame <= last_frame + 0.01]
        turned = []
        for i, row in enumerate(inside):
            before = inside[i - 1] if i else None   # an interpolation belongs to the key it starts from
            if before is not None:
                interpolation = before.interpolation
                easing = {'EASE_IN': 'EASE_OUT', 'EASE_OUT': 'EASE_IN'}.get(before.easing, before.easing)
            else:
                interpolation, easing = inside[-1].interpolation, inside[-1].easing
            turned.append(KeyRow(mirror - row.frame, row.value,
                                 (mirror - row.handle_right[0], row.handle_right[1]),
                                 (mirror - row.handle_left[0], row.handle_left[1]),
                                 row.handle_types[::-1], interpolation, easing))
        _rewrite(fcurve, outside + turned)


def shift(fcurve_list, by):
    """Move keys `by` frames, but not a curve's first and last, nor one onto another. -> how many"""
    moved = 0
    for fcurve in fcurve_list:
        rows = _rows(fcurve)
        taken = {round(row.frame, 2) for row in rows}
        for i in (range(len(rows) - 2, 0, -1) if by > 0 else range(1, len(rows) - 1)):
            row = rows[i]
            new_frame = row.frame + by
            if round(new_frame, 2) in taken or not rows[0].frame < new_frame < rows[-1].frame:
                continue
            taken.discard(round(row.frame, 2))
            taken.add(round(new_frame, 2))
            rows[i] = row._replace(frame=new_frame,
                                   handle_left=(row.handle_left[0] + by, row.handle_left[1]),
                                   handle_right=(row.handle_right[0] + by, row.handle_right[1]))
            moved += 1
        _rewrite(fcurve, rows)
    return moved


# ---------------------------------------------------------------- operators

class _KeysOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and bool(curves.bone_fcurves(obj))

    def curves(self, context):
        """The curves the card works on: the selected bones', or every bone's."""
        return curves.bone_fcurves(rig_of(context), context.window_manager.rigkit_keys.selected)


class RIGKIT_OT_keys_smooth(_KeysOp, bpy.types.Operator):
    """Take out wobbles and keys the motion doesn't need. Poses and timing stay"""
    bl_idname = "rig_kit.keys_smooth"
    bl_label = "Smooth Animation"

    @noise.quiet_press
    def execute(self, context):
        settings = context.window_manager.rigkit_keys
        fcurve_list = self.curves(context)
        key_count = sum(len(fcurve.keyframe_points) for fcurve in fcurve_list)
        results = [clean_curve(fcurve, settings.bump / 100, settings.overshoot, settings.optimize,
                               settings.exact / 100, settings.soften / 100) for fcurve in fcurve_list]
        bumps, overshoots, removed = (sum(result[i] for result in results) for i in range(3))
        _said["smooth"] = "%d bumps, %d overshoots, keys %d → %d" % (bumps, overshoots, key_count, key_count - removed)
        self.report({'INFO'}, _said["smooth"])
        return {'FINISHED'}


class RIGKIT_OT_keys_split(_KeysOp, bpy.types.Operator):
    """Add keys without changing the motion: halfway between every two, or on this frame"""
    bl_idname = "rig_kit.keys_split"
    bl_label = "Split Keys"

    here: bpy.props.BoolProperty()

    @noise.quiet_press
    def execute(self, context):
        fcurve_list = self.curves(context)
        added = split_here(fcurve_list, context.scene.frame_current) if self.here else split_between(fcurve_list)
        self.report({'INFO'}, "Added %d keys" % added)
        return {'FINISHED'}


class RIGKIT_OT_keys_step(_KeysOp, bpy.types.Operator):
    """Hold poses instead of blending them, sampled from your smooth animation (it is kept aside)"""
    bl_idname = "rig_kit.keys_step"
    bl_label = "Stepped"

    action: bpy.props.EnumProperty(items=[('ON', "On", ""), ('OFF', "Back to smooth", ""), ('KEEP', "Keep steps", "")])

    def execute(self, context):
        obj, settings = rig_of(context), context.window_manager.rigkit_keys
        if self.action == 'ON':
            step(obj, settings.every, settings.keep)
        elif is_stepped(obj):
            unstep(obj, self.action == 'KEEP')
        return {'FINISHED'}


class _SectionOp(_KeysOp):
    """On every part of the rig, with the modes its controls are in."""
    def section(self, context):
        """-> (rig, first frame, last frame) of the section, or RuntimeError with what's wrong."""
        obj, settings = rig_of(context), context.window_manager.rigkit_keys
        first_frame, last_frame = section(obj, settings)
        if last_frame - first_frame < 1:
            raise RuntimeError("The section has to end after it starts")
        if is_stepped(obj):
            raise RuntimeError("Go back to smooth first: stepped keys are made from your smooth ones")
        return obj, first_frame, last_frame


class RIGKIT_OT_keys_retime(_SectionOp, bpy.types.Operator):
    """Make this section last as long as it says, and move what comes after along"""
    bl_idname = "rig_kit.keys_retime"
    bl_label = "Retime"

    @noise.quiet_press
    def execute(self, context):
        try:
            obj, first_frame, last_frame = self.section(context)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        settings = context.window_manager.rigkit_keys
        new_length = settings.length or last_frame - first_frame
        retime(curves.fcurves(obj), obj.animation_data.action, first_frame, last_frame, new_length)
        settings.start, settings.end, settings.length = first_frame, first_frame + new_length, 0
        self.report({'INFO'}, "%d frames → %d" % (last_frame - first_frame, new_length))
        return {'FINISHED'}


class RIGKIT_OT_keys_reverse(_SectionOp, bpy.types.Operator):
    """Play this section backwards"""
    bl_idname = "rig_kit.keys_reverse"
    bl_label = "Reverse"

    @noise.quiet_press
    def execute(self, context):
        try:
            obj, first_frame, last_frame = self.section(context)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        reverse(curves.bone_fcurves(obj), first_frame, last_frame)
        noise.turn_round(obj, first_frame, last_frame)
        self.report({'INFO'}, "Frames %d to %d play backwards" % (first_frame, last_frame))
        return {'FINISHED'}


class RIGKIT_OT_keys_shift(_KeysOp, bpy.types.Operator):
    """Let the selected parts come a frame earlier or later than the rest. The first and last keys stay"""
    bl_idname = "rig_kit.keys_shift"
    bl_label = "Shift Keys"

    by: bpy.props.IntProperty(default=1)

    def execute(self, context):
        obj = rig_of(context)
        if not curves.selected_names(obj):
            self.report({'ERROR'}, "Select the parts to shift first")
            return {'CANCELLED'}
        if is_stepped(obj):
            self.report({'ERROR'}, "Go back to smooth first: stepped keys are made from your smooth ones")
            return {'CANCELLED'}
        moved = shift(curves.bone_fcurves(obj, True), self.by)
        self.report({'INFO'}, "%s by %d" % ("Later" if self.by > 0 else "Earlier", abs(self.by)) if moved else "No room to shift")
        return {'FINISHED'}


class RIGKIT_OT_keys_fps(bpy.types.Operator):
    """Change the frame rate and move every key with it, so the animation plays the same"""
    bl_idname = "rig_kit.keys_fps"
    bl_label = "Set Frame Rate"
    bl_options = {'REGISTER', 'UNDO'}

    fps: bpy.props.IntProperty(default=60, min=1)

    def execute(self, context):
        change_fps(context.scene, self.fps)
        self.report({'INFO'}, "%d fps, same timing" % self.fps)
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel + the Graph Editor's sidebar

_said = {"smooth": ""}


def _restep(self, context):
    obj = rig_of(context)
    if obj is not None and is_stepped(obj):
        step(obj, self.every, self.keep)


class RigKitKeys(bpy.types.PropertyGroup):
    selected: bpy.props.BoolProperty(name="Selected bones", default=True, description="Every bone when none is selected")
    bump: bpy.props.IntProperty(name="Bumps %", default=4, min=0, max=50,
                                description="Wobbles smaller than this share of a curve's range are flattened")
    exact: bpy.props.IntProperty(name="Exact %", default=1, min=1, max=10,
                                 description="How far the result may be from your animation, as a share of each curve's range")
    soften: bpy.props.IntProperty(name="Soften %", default=0, min=0, max=100,
                                  description="Pull keys towards their neighbours. Makes poses smaller")
    overshoot: bpy.props.BoolProperty(name="Fix overshoot", default=True, description="Clamp curves that bulge past their keys")
    optimize: bpy.props.BoolProperty(name="Remove spare keys", default=True)
    start: bpy.props.IntProperty(name="From", default=0)
    end: bpy.props.IntProperty(name="To", default=0, description="The same as From: the whole animation")
    length: bpy.props.IntProperty(name="New length", default=0, min=0, description="0: as long as it is")
    every: bpy.props.IntProperty(name="Every", default=2, min=1, max=24, update=_restep, description="Frames a pose holds")
    keep: bpy.props.BoolProperty(name="Keep my key poses", default=True, update=_restep)


def _nudge(name):
    """A stepper's action: add its step to the setting `name`."""
    def run(change):
        settings = bpy.context.window_manager.rigkit_keys
        setattr(settings, name, getattr(settings, name) + change)
        hud.tag_redraw()
    return run


def _flip(name):
    """A switch's action: turn the setting `name` on or off."""
    def run():
        settings = bpy.context.window_manager.rigkit_keys
        setattr(settings, name, not getattr(settings, name))
    return run


def section(obj, settings):
    """The frames to work on, (first, last): what was set, or the whole animation."""
    if settings.end > settings.start:
        return settings.start, settings.end
    keyed = curves.key_range(curves.bone_fcurves(obj)) or (0, 0)
    return math.floor(keyed[0]), math.ceil(keyed[1])


def _mark(which):
    """Start or end the section on this frame."""
    def run():
        settings, frame, obj = bpy.context.window_manager.rigkit_keys, bpy.context.scene.frame_current, rig_of(bpy.context)
        first_frame, last_frame = section(obj, settings)
        if which == "start":
            first_frame, last_frame = frame, last_frame if last_frame > frame else frame + 1
        else:
            first_frame, last_frame = first_frame if first_frame < frame else frame - 1, frame
        settings.start, settings.end, settings.length = first_frame, last_frame, 0
    return run


def _longer(change):
    """The Length stepper: the section's new length, `change` frames longer."""
    settings, obj = bpy.context.window_manager.rigkit_keys, rig_of(bpy.context)
    first_frame, last_frame = section(obj, settings)
    settings.length = max(1, (settings.length or last_frame - first_frame) + change)
    hud.tag_redraw()


KEYS_PAGES = (('SMOOTH', "Smooth"), ('TIMING', "Timing"), ('EASE', "Ease"), ('SECTION', "Section"), ('FLOW', "Flow"), ('DRAG', "Drag"))


_AXES = "XYZW"
_NAMES = {"location": "Move", "rotation_euler": "Turn", "rotation_quaternion": "Turn (quat)",
          "rotation_axis_angle": "Turn (axis)", "scale": "Size"}


def _key_coords(fcurve):
    """-> (frames, values) of the curve's keys, read in one go."""
    coords = [0.0] * (2 * len(fcurve.keyframe_points))
    fcurve.keyframe_points.foreach_get("co", coords)
    return coords[0::2], coords[1::2]


def _busiest(obj, pose_bone):
    """The bone's curve that moves the most: the one the card shows and edits."""
    best, best_reach = None, 0.0
    for fcurve in curves.fcurves(obj):
        if len(fcurve.keyframe_points) < 2 or curves.bone_of(fcurve) != pose_bone.name:
            continue
        _frames, values = _key_coords(fcurve)
        reach = (max(values) - min(values)) / (1.0 if "location" in fcurve.data_path else 2.0)
        if best is None or reach > best_reach:
            best, best_reach = fcurve, reach
    return best


class GraphView(NamedTuple):
    """The curve the Keys graph showed last, and the frames and values its box spans."""
    action: object        # the curve's owner (an Action), to find the curve again
    data_path: str
    array_index: int
    first_frame: float
    last_frame: float
    low: float
    high: float


class FrozenView(NamedTuple):
    """The graph's box while a key is held: it doesn't refit, so the key stays under the mouse."""
    fcurve: object
    first_frame: float
    last_frame: float
    low: float
    high: float


class GraphZoom(NamedTuple):
    """What the wheel zoomed the graph to."""
    channel: tuple        # (data_path, array_index): another channel shows the whole curve again
    frames: tuple         # (first, last)
    values: Optional[tuple]   # (low, high), or None: fit the values to the frames shown


class KeyOnChannel(NamedTuple):
    """One channel's key that moves with the held one, as it was at the press."""
    fcurve: object
    index: int            # in fcurve.keyframe_points
    coords: tuple
    handle_left: tuple
    handle_right: tuple


@dataclass
class HeldKey:
    """What a drag on a key remembers."""
    index: int            # of the key in the shown curve
    fcurve: object        # the shown curve: the only one whose value changes
    group: list           # KeyOnChannel: the bone's keys on that frame, all moving in time together
    frame_at_press: float
    value_at_press: float
    frame_low: float      # it stays between the neighbouring keys of every channel it moves
    frame_high: float
    obj: object
    frame_scale: float    # frames across the graph at the press: the graph growing doesn't speed the key up
    value_scale: float    # values up the graph at the press
    gain: float = 1.0     # 0.1 while Shift is held
    anchor: tuple = (0.0, 0.0, 0.0, 0.0)   # (across, up, frame change, value change) where the gain last changed
    last_change: tuple = (0.0, 0.0)   # (frame change, value change) of the last move


class KeyGraph:
    """The Keys card's graph, editable with the mouse.

    Drag a key: left / right moves the bone's pose key in time (every channel of the bone keyed on that frame goes
    with it), up / down changes the shown channel's value. Shift: finer. Ctrl: value only. Drag on empty graph:
    scrub. Double-click the graph: a key there (the motion stays the same). Alt-click a key: delete it (on every
    channel of the bone). Esc or right-click while dragging: put it back. One undo step per drag.

    While a key is held the graph's frame and value range stay as they were at the press, so the key stays under
    the mouse, and only that key's F-Curves are touched on each mouse move.

    The mouse comes in as `across, up`: 0..1 inside the graph's rect, from its left / bottom."""

    PICK = 9.0   # pixels: how near a key a press must be to take it

    def __init__(self):
        self.hold = None      # HeldKey while a key is dragged
        self.scrub = None     # (first frame, last frame) while scrubbing
        self.frozen = None    # FrozenView while a key is held
        self.shown = None     # GraphView: what the last picture showed
        self.last_press = 0.0
        self.said = ""
        self.zoom = None      # GraphZoom, or None: the whole curve

    # ---- what the card shows

    def picture(self, obj, pose_bone, scene):
        """(its line, its keys, the playhead), all in 0..1, and the channel's name."""
        fcurve = self._shown_fcurve() if self.frozen is not None else _busiest(obj, pose_bone)
        if fcurve is None:
            return [], [], None, ""
        key_count = len(fcurve.keyframe_points)
        frames, values = _key_coords(fcurve)
        channel = (fcurve.data_path, fcurve.array_index)
        if self.zoom is not None and self.zoom.channel != channel:
            self.zoom = None   # another bone or channel: the whole curve again
        if self.frozen is not None:
            first_frame, last_frame, low, high = self.frozen[1:]
        else:
            first_frame, last_frame = min(frames), max(frames)
            if last_frame <= first_frame:
                return [], [], None, ""
            if self.zoom is not None:
                first_frame, last_frame = self.zoom.frames
            if self.zoom is not None and self.zoom.values is not None:
                low, high = self.zoom.values
            else:   # the values fit what is shown (zoomed in on time, the curve grows to fill the graph)
                samples = self._samples(fcurve, first_frame, last_frame)
                seen = [value for frame, value in zip(frames, values) if first_frame <= frame <= last_frame]
                low, high = min(samples + seen), max(samples + seen)
                margin = (high - low) * 0.06
                low, high = low - margin, high + margin
        value_span = high - low
        to_up = (lambda value: (value - low) / value_span) if value_span > 1e-6 else (lambda value: 0.5)
        if self.frozen is not None or (self.zoom is not None and self.zoom.values is not None):
            samples = self._samples(fcurve, first_frame, last_frame)
        line = [(i / 128.0, to_up(value)) for i, value in enumerate(samples)]
        now = scene.frame_current
        frame_span = last_frame - first_frame
        keys = [((frame - first_frame) / frame_span, to_up(value), abs(frame - now) < 0.5)
                for frame, value in zip(frames, values)] if key_count <= 150 else []
        self.shown = GraphView(fcurve.id_data, fcurve.data_path, fcurve.array_index, first_frame, last_frame, low, high)
        prop = fcurve.data_path.rsplit(".", 1)[-1]
        axis = _AXES[fcurve.array_index] if fcurve.array_index < 4 else fcurve.array_index
        name = "%s %s" % (_NAMES.get(prop, prop), axis)
        playhead = (now - first_frame) / frame_span if first_frame <= now <= last_frame else None
        return line, keys, playhead, name

    @staticmethod
    def _samples(fcurve, first_frame, last_frame):
        """The curve's value at 129 even steps from first_frame to last_frame: the drawn line."""
        return [fcurve.evaluate(first_frame + (last_frame - first_frame) * i / 128.0) for i in range(129)]

    def _shown_fcurve(self):
        """The curve the last picture showed, found again (None if it's gone)."""
        shown = self.shown
        if shown is None:
            return None
        try:
            if isinstance(shown.action, bpy.types.Action):
                for fcurve in curves.action_fcurves(shown.action):
                    if fcurve.data_path == shown.data_path and fcurve.array_index == shown.array_index:
                        return fcurve
        except Exception:
            pass
        obj = rig_of(bpy.context)
        if obj is None:
            return None
        return next((fcurve for fcurve in curves.fcurves(obj)
                     if fcurve.data_path == shown.data_path and fcurve.array_index == shown.array_index), None)

    def lit(self, keys, mouse, rect, scale):
        """Index of the key to light: the held one, else the one under the mouse."""
        if self.hold is not None:
            return self.hold.index
        if mouse is None:
            return None
        left, bottom, width, height = rect
        best, best_distance = None, self.PICK * scale
        for i, (across, up, _is_now) in enumerate(keys):
            distance = math.hypot(left + across * width - mouse[0], bottom + up * height - mouse[1])
            if distance < best_distance:
                best, best_distance = i, distance
        return best

    def readout(self):
        """What the card's title says while a key is held or the graph scrubbed (frame and value)."""
        return self.said

    # ---- the mouse

    def wheel(self, context, event, across, up, wheel_step):
        """Wheel: zoom the time around the mouse (the values follow). Ctrl+wheel: zoom the values only.
        Shift+wheel: slide along the time. Zoomed all the way out: the whole curve again.
        wheel_step: 1 = wheel up (in), -1 = wheel down (out)."""
        shown = self.shown
        fcurve = self._shown_fcurve()
        if shown is None or fcurve is None or self.hold is not None:
            return
        first_frame, last_frame, low, high = shown.first_frame, shown.last_frame, shown.low, shown.high
        frames, _values = _key_coords(fcurve)
        curve_first, curve_last = min(frames), max(frames)
        whole_span = max(curve_last - curve_first, 1.0)
        across, up = max(0.0, min(1.0, across)), max(0.0, min(1.0, up))
        factor = 0.8 if wheel_step > 0 else 1.25
        values = self.zoom.values if self.zoom is not None else None
        if event.ctrl:
            middle = low + up * (high - low)
            values = (middle - (middle - low) * factor, middle + (high - middle) * factor)
        elif event.shift:
            slide = (last_frame - first_frame) * 0.15 * (-1 if wheel_step > 0 else 1)
            first_frame, last_frame = first_frame + slide, last_frame + slide
        else:
            frame = first_frame + across * (last_frame - first_frame)
            first_frame, last_frame = frame - (frame - first_frame) * factor, frame + (last_frame - frame) * factor
            if last_frame - first_frame < 4.0:   # no closer than four frames
                first_frame, last_frame = frame - 2.0, frame + 2.0
        if last_frame - first_frame >= whole_span and not event.ctrl:   # all the way out: the whole curve, values fitted again
            self.zoom = None
            self.said = ""
            return
        # stay over the curve: no sliding off its ends further than a tenth of what is shown
        overhang = (last_frame - first_frame) * 0.1
        if first_frame < curve_first - overhang:
            first_frame, last_frame = curve_first - overhang, curve_first - overhang + (last_frame - first_frame)
        if last_frame > curve_last + overhang:
            first_frame, last_frame = curve_last + overhang - (last_frame - first_frame), curve_last + overhang
        self.zoom = GraphZoom((shown.data_path, shown.array_index), (first_frame, last_frame), values)
        self.said = "Frames %d to %d" % (round(first_frame), round(last_frame))

    def _value_text(self, fcurve, value):
        if "rotation_euler" in fcurve.data_path:
            return "%.1f°" % math.degrees(value)
        return "%.3f" % value

    def press(self, context, event, across, up, rect, scale):
        """Take the key under the mouse, or delete it (Alt), add one (double-click) or start scrubbing."""
        fcurve = self._shown_fcurve()
        shown = self.shown
        if fcurve is None or shown is None:
            return
        first_frame, last_frame, low, high = shown.first_frame, shown.last_frame, shown.low, shown.high
        left, bottom, width, height = rect
        frames, values = _key_coords(fcurve)
        value_span = (high - low) or 1.0
        picked, best_distance = None, self.PICK * scale
        for i, (key_frame, key_value) in enumerate(zip(frames, values)):
            key_x = left + (key_frame - first_frame) / (last_frame - first_frame) * width
            key_y = bottom + (key_value - low) / value_span * height
            distance = math.hypot(key_x - event.mouse_region_x, key_y - event.mouse_region_y)
            if distance < best_distance:
                picked, best_distance = i, distance
        now = time.monotonic()
        is_double = now - self.last_press < 0.35
        self.last_press = now
        mouse_frame = first_frame + max(0.0, min(1.0, across)) * (last_frame - first_frame)
        obj = rig_of(context)
        bone = curves.bone_of(fcurve)
        if picked is not None and event.alt:
            frame = frames[picked]
            deleted = 0
            for channel in curves.bone_fcurves(obj):
                if curves.bone_of(channel) != bone:
                    continue
                key = next((key for key in channel.keyframe_points if abs(key.co[0] - frame) < 0.5), None)
                if key is not None and len(channel.keyframe_points) > 1:
                    channel.keyframe_points.remove(key)
                    channel.update()
                    deleted += 1
            self._changed(context, obj)
            self.said = "Deleted the key on frame %d" % round(frame) if deleted else ""
            _undo("Delete key")
            return
        if picked is None and is_double:
            frame = round(mouse_frame)
            added = sum(curves.split(channel, frame) for channel in curves.bone_fcurves(obj)
                        if curves.bone_of(channel) == bone)
            self._changed(context, obj)
            self.said = "Key on frame %d" % frame if added else ""
            _undo("Add key")
            return
        if picked is None:
            self.scrub = (first_frame, last_frame)
            self._scrub(context, across)
            return
        # hold the key: the bone's keys on that frame move in time with it, the shown one also up and down
        frame_at_press = frames[picked]
        group = []
        for channel in curves.bone_fcurves(obj):
            if curves.bone_of(channel) != bone:
                continue
            for j, key in enumerate(channel.keyframe_points):
                if abs(key.co[0] - frame_at_press) < 0.5:
                    group.append(KeyOnChannel(channel, j, tuple(key.co), tuple(key.handle_left), tuple(key.handle_right)))
                    break
        frame_low, frame_high = -math.inf, math.inf   # it stays between the neighbouring keys of every channel it moves
        for moving in group:
            points = moving.fcurve.keyframe_points
            if moving.index > 0:
                frame_low = max(frame_low, points[moving.index - 1].co[0] + 1.0)
            if moving.index < len(points) - 1:
                frame_high = min(frame_high, points[moving.index + 1].co[0] - 1.0)
        self.frozen = FrozenView(fcurve, first_frame, last_frame, low, high)
        self.hold = HeldKey(index=picked, fcurve=fcurve, group=group, frame_at_press=frame_at_press,
                            value_at_press=values[picked], frame_low=frame_low, frame_high=frame_high, obj=obj,
                            frame_scale=last_frame - first_frame, value_scale=(high - low) or 1.0,
                            anchor=(across, up, 0.0, 0.0))
        self.said = "Frame %d · %s" % (round(frame_at_press), self._value_text(fcurve, values[picked]))

    def _scrub(self, context, across):
        first_frame, last_frame = self.scrub
        frame = int(round(first_frame + max(0.0, min(1.0, across)) * (last_frame - first_frame)))
        if context.scene.frame_current != frame:
            context.scene.frame_current = frame
        self.said = "Frame %d" % frame

    def move(self, context, event, across, up):
        """Scrub, or move the held key (and the bone's keys on its frame) with the mouse."""
        if self.scrub is not None:
            self._scrub(context, across)
            return
        held = self.hold
        if held is None:
            return
        frozen = self.frozen
        # Shift: ten times finer. When it goes down or up the drag carries on from where it is (no jump).
        gain = 0.1 if event.shift else 1.0
        if gain != held.gain:
            held.anchor, held.gain = (across, up) + held.last_change, gain
        anchor_across, anchor_up, anchor_frame_change, anchor_value_change = held.anchor
        frame_change = anchor_frame_change + (across - anchor_across) * held.frame_scale * gain
        value_change = anchor_value_change + (up - anchor_up) * held.value_scale * gain
        if event.ctrl:
            frame_change = 0.0
        new_frame = max(held.frame_low, min(held.frame_high, round(held.frame_at_press + frame_change)))
        held.last_change = (frame_change, value_change)
        self._apply(held, new_frame - held.frame_at_press, value_change)
        # pushed past an edge of the graph: the graph makes room, so the key stays in sight at that edge
        new_value = held.value_at_press + value_change
        self.frozen = FrozenView(frozen.fcurve, min(frozen.first_frame, new_frame), max(frozen.last_frame, new_frame),
                                 min(frozen.low, new_value), max(frozen.high, new_value))
        self._changed(context, held.obj)
        self.said = "Frame %d · %s" % (round(new_frame), self._value_text(held.fcurve, new_value))

    @staticmethod
    def _apply(held, frame_change, value_change):
        """Put the held keys where the press left them, moved by frame_change (all) and value_change (the shown
        channel only)."""
        touched = set()
        for moving in held.group:
            key = moving.fcurve.keyframe_points[moving.index]
            channel_value_change = value_change if moving.fcurve == held.fcurve else 0.0
            key.co = (moving.coords[0] + frame_change, moving.coords[1] + channel_value_change)
            key.handle_left = (moving.handle_left[0] + frame_change, moving.handle_left[1] + channel_value_change)
            key.handle_right = (moving.handle_right[0] + frame_change, moving.handle_right[1] + channel_value_change)
            touched.add(moving.fcurve)
        for fcurve in touched:
            fcurve.update()

    @staticmethod
    def _changed(context, obj):
        """Show the pose for the edited keys. Only tagged: Blender evaluates once per redraw, however many mouse
        moves came in between (no frame_set per move)."""
        try:
            obj.animation_data.action.update_tag()
            obj.update_tag(refresh={'OBJECT', 'DATA', 'TIME'})
        except Exception:
            pass

    def release(self, context, cancel):
        """Let go: cancel puts the held key back; a real change is one undo step."""
        held, scrub = self.hold, self.scrub
        self.hold, self.frozen, self.scrub = None, None, None
        if held is not None:
            if cancel:
                self._apply(held, 0.0, 0.0)
                self._changed(context, held.obj)
                self.said = ""
            elif held.last_change != (0.0, 0.0):
                _undo("Edit key")
        elif scrub is not None:
            self.said = ""
        hud.tag_redraw()


def _undo(message):
    try:
        bpy.ops.ed.undo_push(message=message)
    except Exception:
        pass


GRAPH = KeyGraph()


def build(builder, context):
    wm = context.window_manager
    settings = wm.rigkit_keys
    obj = rig_of(context)
    has_keys = obj is not None and bool(curves.bone_fcurves(obj))
    disabled = {} if has_keys else {"disabled": True}
    scope = ("keys:scope", ((True, "Selected bones"), (False, "All bones")), settings.selected,
             lambda value: setattr(settings, "selected", value))
    builder.pages("keys:page", KEYS_PAGES, wm.rigkit_keys_page, lambda value: setattr(wm, "rigkit_keys_page", value))
    if wm.rigkit_keys_page == 'SMOOTH':
        pose_bone = context.active_pose_bone if obj is not None and context.active_object == obj else None
        if has_keys and pose_bone is not None:
            line, keys, playhead, channel_name = GRAPH.picture(obj, pose_bone, context.scene)
        else:
            line, keys, playhead, channel_name = [], [], None, ""
        readout = GRAPH.readout() if GRAPH.hold is not None or GRAPH.scrub is not None else ""
        subtitle = readout or channel_name
        title = (hud.plain(pose_bone.name) + (" · " + subtitle if subtitle else "")) if pose_bone is not None else "Keys"
        builder.block(title, 240.0)
        builder.curve(line, keys, playhead, empty="No keys on this bone" if has_keys else "Select a rig with keys",
                      edit=GRAPH, key="graph:keys")
        builder.segmented(*scope)
        builder.block("Amount", 170.0)
        builder.steppers([("keys:bump", "Bumps", "%d%%" % settings.bump, _nudge("bump"))])
        builder.steppers([("keys:exact", "Exact", "%d%%" % settings.exact, _nudge("exact"))])
        builder.steppers([("keys:soften", "Soften", "%d%%" % settings.soften, _nudge("soften"))])
        builder.block("Clean up", 196.0)
        builder.switch("keys:over", "Fix overshoot", settings.overshoot, _flip("overshoot"))
        builder.switch("keys:opt", "Remove spare keys", settings.optimize, _flip("optimize"))
        builder.buttons([("keys:smooth", "Smooth keys", ("op", "rig_kit.keys_smooth", {}),
                          {"style": "primary"} if has_keys else disabled)])
        builder.note(_said["smooth"] or ("Drag a key on the graph: Shift finer, Ctrl only up / down. Double-click adds a "
                                         "key, Alt-click deletes one. Wheel zooms (Ctrl: the values, Shift: slides)."
                                         if line else ""))
        return
    if wm.rigkit_keys_page == 'EASE':
        from . import ease
        ease.build(builder, context, scope)
        return
    if wm.rigkit_keys_page == 'FLOW':
        from . import flow   # (it needs this module first)
        flow.build(builder, context)
        return
    if wm.rigkit_keys_page == 'DRAG':
        from . import drag
        drag.build(builder, context)
        return
    if wm.rigkit_keys_page == 'SECTION':
        first_frame, last_frame = section(obj, settings) if has_keys else (0, 0)
        disabled = {} if has_keys else {"disabled": True}
        builder.block("Section", 200.0)
        builder.pair("Frames", "%d to %d" % (first_frame, last_frame) if has_keys else "none")
        builder.buttons([("keys:start", "Start here", _mark("start"), disabled),
                         ("keys:end", "End here", _mark("end"), disabled)], cols=2)
        builder.buttons([("keys:all", "Whole animation",
                          lambda: (setattr(settings, "start", 0), setattr(settings, "end", 0), setattr(settings, "length", 0)),
                          disabled)])
        builder.block("Its timing", 220.0)
        builder.steppers([("keys:length", "Length", "%d frames" % (settings.length or last_frame - first_frame),
                           _longer if has_keys else (lambda change: None))])
        can_retime = has_keys and settings.length not in (0, last_frame - first_frame)
        builder.buttons([("keys:retime", "Retime", ("op", "rig_kit.keys_retime", {}),
                          {"style": "primary"} if can_retime else {"disabled": True})])
        builder.buttons([("keys:reverse", "Play it backwards", ("op", "rig_kit.keys_reverse", {}), disabled)])
        builder.block("Shift selected parts", 190.0)
        builder.buttons([("keys:shift:%d" % by, label, ("op", "rig_kit.keys_shift", {"by": by}), disabled)
                         for by, label in ((-1, "1 earlier"), (1, "1 later"), (-2, "2 earlier"), (2, "2 later"))], cols=2)
        builder.note("Arms a frame or two behind the body give a hit its drag.")
        return
    builder.block("Add keys", 240.0)
    builder.segmented(*scope)
    builder.buttons([("keys:between", "Between keys", ("op", "rig_kit.keys_split", {"here": False}), disabled),
                     ("keys:here", "On this frame", ("op", "rig_kit.keys_split", {"here": True}), disabled)])
    stepped = has_keys and is_stepped(obj)
    builder.block("Stepped · on" if stepped else "Stepped", 240.0 if stepped else 190.0)
    builder.steppers([("keys:every", "Hold", "%d frames" % settings.every, _nudge("every"))])
    builder.switch("keys:keep", "Keep my key poses", settings.keep, _flip("keep"))
    if stepped:
        builder.buttons([("keys:smoothed", "Back to smooth", ("op", "rig_kit.keys_step", {"action": 'OFF'}), {"style": "primary"}),
                         ("keys:keepsteps", "Keep steps", ("op", "rig_kit.keys_step", {"action": 'KEEP'}), {})], cols=2)
    else:
        builder.buttons([("keys:step", "Make it stepped", ("op", "rig_kit.keys_step", {"action": 'ON'}),
                          {"style": "primary"} if has_keys else disabled)], cols=1)
    builder.block("Frame rate", 196.0)
    fps = curves.scene_fps(context.scene)
    builder.segmented("keys:fps", [(rate, str(rate)) for rate in FPS], round(fps) if abs(fps - round(fps)) < 0.01 else None,
                      {rate: ("op", "rig_kit.keys_fps", {"fps": rate}) for rate in FPS})
    builder.text("The animation keeps the same timing.")


class RIGKIT_PT_keys(bpy.types.Panel):
    """The same tools where curves are edited"""
    bl_label = "Keys"
    bl_idname = "RIGKIT_PT_keys"
    bl_space_type = 'GRAPH_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Mastery"

    def draw(self, context):
        settings = context.window_manager.rigkit_keys
        col = self.layout.column(align=True)
        for name in ("selected", "bump", "exact", "soften", "overshoot", "optimize"):
            col.prop(settings, name)
        col.operator("rig_kit.keys_smooth", text="Smooth", icon='SMOOTHCURVE')
        row = self.layout.row(align=True)
        row.operator("rig_kit.keys_split", text="Between keys").here = False
        row.operator("rig_kit.keys_split", text="On this frame").here = True


CLASSES = (RigKitKeys, RIGKIT_OT_keys_smooth, RIGKIT_OT_keys_split, RIGKIT_OT_keys_step, RIGKIT_OT_keys_fps,
           RIGKIT_OT_keys_retime, RIGKIT_OT_keys_reverse, RIGKIT_OT_keys_shift, RIGKIT_PT_keys)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.rigkit_keys = bpy.props.PointerProperty(type=RigKitKeys)
    bpy.types.WindowManager.rigkit_keys_page = bpy.props.EnumProperty(items=[(k, v, "") for k, v in KEYS_PAGES])
    hud.add_panel("keys", "Keys", "Keys", dock_icons.KEYS, build, order=62)


def unregister():
    hud.remove_panel("keys")
    for name in ("rigkit_keys", "rigkit_keys_page"):
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
