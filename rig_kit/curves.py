# SPDX-License-Identifier: GPL-3.0-or-later
"""F-Curve helpers for Blender 5's slotted actions, shared by Mastery's Controls, Keys and Library panels."""
import bpy
from bpy_extras import anim_utils


def ensure_action(obj, name=None):
    ad = obj.animation_data_create()
    if ad.action is None:
        ad.action = bpy.data.actions.new(name or obj.name + "Action")
    act = ad.action
    if ad.action_slot is None:
        ad.action_slot = next((s for s in act.slots if s.target_id_type == 'OBJECT'), None) \
            or act.slots.new(id_type='OBJECT', name=obj.name)
    return act


def channelbag(obj, create=False):
    ad = obj.animation_data
    if ad is None or ad.action is None or ad.action_slot is None:
        if not create:
            return None
        ensure_action(obj)
        ad = obj.animation_data
    if create:
        return anim_utils.action_ensure_channelbag_for_slot(ad.action, ad.action_slot)
    return anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)


def fcurves(obj):
    cb = channelbag(obj)
    return list(cb.fcurves) if cb is not None else []


def action_fcurves(action):
    """Every curve in an action, whatever slot it is in."""
    for layer in action.layers:
        for strip in layer.strips:
            for cb in getattr(strip, "channelbags", []):
                yield from cb.fcurves


def ensure_fcurve(obj, path, index=0, group=None):
    cb = channelbag(obj, create=True)
    fc = cb.fcurves.find(path, index=index)
    if fc is None:
        fc = cb.fcurves.new(path, index=index)
        if group:
            fc.group = cb.groups.get(group) or cb.groups.new(group)
    return fc


def bone_of(fc):
    """The bone a curve animates, or None."""
    head = 'pose.bones["'
    return fc.data_path[len(head):].split('"]', 1)[0] if fc.data_path.startswith(head) else None


def selected_names(obj):
    return {pb.name for pb in obj.pose.bones if pb.select}


def bone_fcurves(obj, only_selected=False):
    """The rig's bone curves; with only_selected, those of the selected bones (all when none is selected)."""
    names = selected_names(obj) if only_selected else None
    return [fc for fc in fcurves(obj) if bone_of(fc) is not None and (not names or bone_of(fc) in names)]


def split(fc, frame):
    """A key at frame that leaves the curve exactly as it was (a plain insert bends the curve around it).
    -> False if there was one already"""
    pts = sorted(fc.keyframe_points, key=lambda k: k.co.x)
    if any(abs(k.co.x - frame) < 0.01 for k in pts):
        return False
    a = next((k for k in reversed(pts) if k.co.x < frame), None)
    b = next((k for k in pts if k.co.x > frame), None)
    if a is None or b is None or a.interpolation != 'BEZIER':
        k = fc.keyframe_points.insert(frame, fc.evaluate(frame), options={'FAST'})
        k.interpolation = a.interpolation if a is not None else 'BEZIER'
        fc.update()
        return True
    p0, p3 = a.co.copy(), b.co.copy()
    p1, p2 = a.handle_right.copy(), b.handle_left.copy()
    span = p3.x - p0.x   # Blender shortens handles that reach past the next key
    reach = (p1.x - p0.x) + (p3.x - p2.x)
    if reach > span:
        p1, p2 = p0 + (p1 - p0) * (span / reach), p3 + (p2 - p3) * (span / reach)
    lo, hi = 0.0, 1.0
    for _ in range(50):   # x grows with t, so halve
        t = (lo + hi) / 2
        x = (1 - t) ** 3 * p0.x + 3 * (1 - t) ** 2 * t * p1.x + 3 * (1 - t) * t * t * p2.x + t ** 3 * p3.x
        lo, hi = (t, hi) if x < frame else (lo, t)
    q0, q1, q2 = p0.lerp(p1, t), p1.lerp(p2, t), p2.lerp(p3, t)
    r0, r1 = q0.lerp(q1, t), q1.lerp(q2, t)
    # the outer handles too: an automatic one would follow the new neighbour
    ends = [(p.co.x, p.handle_left.copy(), p.handle_right.copy(), p.handle_left_type, p.handle_right_type) for p in (a, b)]
    (ax, al, _, *at), (bx, _, br, *bt) = ends
    fc.keyframe_points.insert(frame, r0.lerp(r1, t).y, options={'FAST'})
    by_x = {round(k.co.x, 3): k for k in fc.keyframe_points}   # inserting moved the points in memory
    a, k, b = by_x[round(ax, 3)], by_x[round(float(frame), 3)], by_x[round(bx, 3)]
    k.interpolation = 'BEZIER'
    for p, left, right, types in ((a, al, q0, at), (k, r0, r1, ('ALIGNED', 'ALIGNED')), (b, q2, br, bt)):
        p.handle_left_type = p.handle_right_type = 'FREE'
        p.handle_left, p.handle_right = left, right
        if not {'FREE', 'VECTOR'} & set(types):   # still one smooth point: keep its handles in line
            p.handle_left_type = p.handle_right_type = 'ALIGNED'
    fc.update()
    return True


def write_keys(fc, frames, values, interpolation='LINEAR'):
    """Replace a curve's keys."""
    kp = fc.keyframe_points
    kp.clear()
    if not frames:
        return
    kp.add(len(frames))
    kp.foreach_set("co", [c for pair in zip(frames, values) for c in pair])
    kp.foreach_set("interpolation", [{'CONSTANT': 0, 'LINEAR': 1, 'BEZIER': 2}[interpolation]] * len(frames))
    for k in kp:
        k.handle_left_type = k.handle_right_type = 'AUTO_CLAMPED'
    fc.update()


def key_range(curves):
    """(first, last) keyed frame of some curves, or None."""
    spans = [fc.range() for fc in curves if len(fc.keyframe_points)]
    return (min(a for a, _ in spans), max(b for _, b in spans)) if spans else None


def keyed_frames(curves):
    return sorted({int(round(k.co.x)) for fc in curves for k in fc.keyframe_points})


def scene_fps(scene=None):
    r = (scene or bpy.context.scene).render
    return r.fps / (r.fps_base or 1.0)
