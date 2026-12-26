# SPDX-License-Identifier: GPL-3.0-or-later
"""F-Curve helpers for Blender 5's slotted actions, shared by Mastery's Controls, Keys and Library panels."""
import re

import bpy
from bpy_extras import anim_utils


def ensure_action(obj, name=None):
    anim = obj.animation_data_create()
    if anim.action is None:
        anim.action = bpy.data.actions.new(name or obj.name + "Action")
    action = anim.action
    if anim.action_slot is None:
        anim.action_slot = next((slot for slot in action.slots if slot.target_id_type == 'OBJECT'), None) \
            or action.slots.new(id_type='OBJECT', name=obj.name)
    return action


def channelbag(obj, create=False):
    anim = obj.animation_data
    if anim is None or anim.action is None or anim.action_slot is None:
        if not create:
            return None
        ensure_action(obj)
        anim = obj.animation_data
    if create:
        return anim_utils.action_ensure_channelbag_for_slot(anim.action, anim.action_slot)
    return anim_utils.action_get_channelbag_for_slot(anim.action, anim.action_slot)


def fcurves(obj):
    bag = channelbag(obj)
    return list(bag.fcurves) if bag is not None else []


def action_fcurves(action):
    """Every curve in an action, whatever slot it is in."""
    for layer in action.layers:
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                yield from bag.fcurves


def ensure_fcurve(obj, path, index=0, group=None):
    bag = channelbag(obj, create=True)
    fcurve = bag.fcurves.find(path, index=index)
    if fcurve is None:
        fcurve = bag.fcurves.new(path, index=index)
        if group:
            fcurve.group = bag.groups.get(group) or bag.groups.new(group)
    return fcurve


def bone_of(fcurve):
    """The bone a curve animates, or None."""
    head = 'pose.bones["'
    if "\\" in fcurve.data_path:   # a name with a quote or a backslash in it
        found = re.match(r'pose\.bones\["((?:[^"\\]|\\.)*)"\]', fcurve.data_path)
        return bpy.utils.unescape_identifier(found.group(1)) if found else None
    return fcurve.data_path[len(head):].split('"]', 1)[0] if fcurve.data_path.startswith(head) else None


def selected_names(obj):
    return {pose_bone.name for pose_bone in obj.pose.bones if pose_bone.select}


def bone_fcurves(obj, only_selected=False):
    """The rig's bone curves; with only_selected, those of the selected bones (all when none is selected)."""
    names = selected_names(obj) if only_selected else None
    return [fcurve for fcurve in fcurves(obj) if bone_of(fcurve) is not None and (not names or bone_of(fcurve) in names)]


def split(fcurve, frame):
    """A key at frame that leaves the curve exactly as it was (a plain insert bends the curve around it).
    -> False if there was one already"""
    keys = sorted(fcurve.keyframe_points, key=lambda key: key.co.x)
    if any(abs(key.co.x - frame) < 0.01 for key in keys):
        return False
    before = next((key for key in reversed(keys) if key.co.x < frame), None)
    after = next((key for key in keys if key.co.x > frame), None)
    if before is None or after is None or before.interpolation != 'BEZIER':
        shape = before.interpolation if before is not None else 'BEZIER'   # read first: a new key moves the others in memory
        key = fcurve.keyframe_points.insert(frame, fcurve.evaluate(frame), options={'FAST'})
        key.interpolation = shape
        fcurve.update()
        return True
    p0, p3 = before.co.copy(), after.co.copy()
    p1, p2 = before.handle_right.copy(), after.handle_left.copy()
    span = p3.x - p0.x   # Blender shortens handles that reach past the next key
    reach = (p1.x - p0.x) + (p3.x - p2.x)
    if reach > span:
        p1, p2 = p0 + (p1 - p0) * (span / reach), p3 + (p2 - p3) * (span / reach)
    t_low, t_high = 0.0, 1.0
    for _ in range(50):   # x grows with t, so halve
        t = (t_low + t_high) / 2
        x = (1 - t) ** 3 * p0.x + 3 * (1 - t) ** 2 * t * p1.x + 3 * (1 - t) * t * t * p2.x + t ** 3 * p3.x
        t_low, t_high = (t, t_high) if x < frame else (t_low, t)
    q0, q1, q2 = p0.lerp(p1, t), p1.lerp(p2, t), p2.lerp(p3, t)
    r0, r1 = q0.lerp(q1, t), q1.lerp(q2, t)
    # the outer handles too: an automatic one would follow the new neighbour
    ends = [(point.co.x, point.handle_left.copy(), point.handle_right.copy(), point.handle_left_type, point.handle_right_type) for point in (before, after)]
    (before_frame, before_left, _, *before_types), (after_frame, _, after_right, *after_types) = ends
    fcurve.keyframe_points.insert(frame, r0.lerp(r1, t).y, options={'FAST'})
    by_x = {round(key.co.x, 3): key for key in fcurve.keyframe_points}   # inserting moved the points in memory
    before, key, after = by_x[round(before_frame, 3)], by_x[round(float(frame), 3)], by_x[round(after_frame, 3)]
    key.interpolation = 'BEZIER'
    for point, left, right, types in ((before, before_left, q0, before_types), (key, r0, r1, ('ALIGNED', 'ALIGNED')), (after, q2, after_right, after_types)):
        point.handle_left_type = point.handle_right_type = 'FREE'
        point.handle_left, point.handle_right = left, right
        if not {'FREE', 'VECTOR'} & set(types):   # still one smooth point: keep its handles in line
            point.handle_left_type = point.handle_right_type = 'ALIGNED'
    fcurve.update()
    return True


def write_keys(fcurve, frames, values, interpolation='LINEAR'):
    """Replace a curve's keys."""
    points = fcurve.keyframe_points
    points.clear()
    if not frames:
        return
    points.add(len(frames))
    points.foreach_set("co", [number for pair in zip(frames, values) for number in pair])
    points.foreach_set("interpolation", [{'CONSTANT': 0, 'LINEAR': 1, 'BEZIER': 2}[interpolation]] * len(frames))
    for key in points:
        key.handle_left_type = key.handle_right_type = 'AUTO_CLAMPED'
    fcurve.update()


def key_range(curves):
    """(first, last) keyed frame of some curves, or None."""
    spans = [fcurve.range() for fcurve in curves if len(fcurve.keyframe_points)]
    return (min(first for first, _ in spans), max(last for _, last in spans)) if spans else None


def keyed_frames(curves):
    return sorted({int(round(key.co.x)) for fcurve in curves for key in fcurve.keyframe_points})


def scene_fps(scene=None):
    render = (scene or bpy.context.scene).render
    return render.fps / (render.fps_base or 1.0)
