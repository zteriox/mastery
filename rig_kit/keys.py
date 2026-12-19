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

import bpy

from . import curves, dock_icons, hud
from .controls import rig_of

STEP = 0.5
BACKUP = "rigkit_step_backup"   # on the rig: the smooth action a stepped one is sampled from
FPS = (24, 30, 60, 120)


def _keys(fc):
    return sorted(fc.keyframe_points, key=lambda k: k.co.x)


def _sample(fc, lo, hi):
    return [fc.evaluate(lo + i * STEP) for i in range(int(round((hi - lo) / STEP)) + 1)]


def _move(k, v):
    d = v - k.co.y
    k.co.y = v
    k.handle_left.y += d
    k.handle_right.y += d


def clean_curve(fc, bump, overshoot, optimize, exact, soften):
    """-> (bumps flattened, overshoots clamped, keys removed)"""
    keys = _keys(fc)
    if len(keys) < 3:
        return 0, 0, 0
    lo, hi = keys[0].co.x, keys[-1].co.x
    before = _sample(fc, lo, hi)
    span = max(max(before) - min(before), 1e-9)
    tol = max(exact * span, 1e-6)
    bumps = clamped = removed = 0
    for _ in range(3 if bump > 0 else 0):   # flattening one wobble can leave a smaller one
        hit = 0
        for a, k, b in zip(keys, keys[1:], keys[2:]):
            if (k.co.y - a.co.y) * (b.co.y - k.co.y) < 0:
                line = a.co.y + (b.co.y - a.co.y) * (k.co.x - a.co.x) / max(b.co.x - a.co.x, 1e-9)
                if abs(k.co.y - line) < bump * span:
                    _move(k, line)
                    hit += 1
        fc.update()
        bumps += hit
        if not hit:
            break
    if overshoot:
        for a, b in zip(keys, keys[1:]):
            if a.interpolation != 'BEZIER':
                continue
            low, high = sorted((a.co.y, b.co.y))
            vs = [fc.evaluate(a.co.x + (b.co.x - a.co.x) * j / 8) for j in range(1, 8)]
            if max(max(vs) - high, low - min(vs)) > tol:
                a.handle_right_type = b.handle_left_type = 'AUTO_CLAMPED'
                if a.handle_left_type in {'AUTO', 'FREE', 'ALIGNED'}:
                    a.handle_left_type = 'AUTO_CLAMPED'
                if b.handle_right_type in {'AUTO', 'FREE', 'ALIGNED'}:
                    b.handle_right_type = 'AUTO_CLAMPED'
                clamped += 1
        fc.update()
    if soften > 0:
        ys = [k.co.y for k in keys]
        for i in range(1, len(keys) - 1):
            _move(keys[i], ys[i] + ((ys[i - 1] + ys[i + 1]) / 2 - ys[i]) * soften)
        fc.update()
    if optimize:
        ref = _sample(fc, lo, hi)
        pts = fc.keyframe_points
        i = 1
        while i < len(pts) - 1:
            k = pts[i]
            a, b = pts[max(0, i - 2)].co.x, pts[min(len(pts) - 1, i + 2)].co.x
            was = (k.co.x, k.co.y, k.interpolation, k.easing, k.handle_left_type, k.handle_right_type,
                   tuple(k.handle_left), tuple(k.handle_right))
            pts.remove(k)
            fc.update()
            js = range(max(0, int((a - lo) / STEP)), min(len(ref) - 1, math.ceil((b - lo) / STEP)) + 1)
            if any(abs(fc.evaluate(lo + j * STEP) - ref[j]) > tol for j in js):
                k = pts.insert(was[0], was[1], options={'FAST'})
                k.interpolation, k.easing, k.handle_left_type, k.handle_right_type = was[2:6]
                k.handle_left, k.handle_right = was[6:]
                fc.update()
                i += 1
            else:
                removed += 1
    return bumps, clamped, removed


def split_between(fcs):
    """A key halfway between every two. -> how many"""
    n = 0
    for fc in fcs:
        keys = _keys(fc)
        for f in [round((a.co.x + b.co.x) / 2) for a, b in zip(keys, keys[1:]) if b.co.x - a.co.x >= 2]:
            n += curves.split(fc, f)
    return n


def split_here(fcs, frame):
    """A key on every curve at frame, the motion unchanged. -> how many"""
    return sum(curves.split(fc, frame) for fc in fcs)


# ---------------------------------------------------------------- stepped

def is_stepped(obj):
    return obj.get(BACKUP, "") in bpy.data.actions


def step(obj, every, keep):
    """Hold a pose every `every` frames, sampled from the smooth animation (kept aside the first time)."""
    ad = obj.animation_data
    if not is_stepped(obj):
        backup = ad.action.copy()
        backup.name = ad.action.name + " (smooth)"
        backup.use_fake_user = True
        obj[BACKUP] = backup.name
    src = list(curves.action_fcurves(bpy.data.actions[obj[BACKUP]]))
    span = curves.key_range(src)
    if span is None:
        return
    lo, hi = int(round(span[0])), int(round(span[1]))
    base = set(range(lo, hi + 1, max(1, every))) | {hi}
    for s in src:
        frames = sorted(base | ({int(round(k.co.x)) for k in s.keyframe_points} if keep else set()))
        fc = curves.ensure_fcurve(obj, s.data_path, s.array_index, s.group.name if s.group else None)
        curves.write_keys(fc, frames, [s.evaluate(f) for f in frames], 'CONSTANT')


def unstep(obj, keep):
    """keep: the steps stay and the smooth one goes. Otherwise the smooth one comes back."""
    backup = bpy.data.actions[obj[BACKUP]]
    del obj[BACKUP]
    if keep:
        bpy.data.actions.remove(backup)
        return
    ad = obj.animation_data
    old, name = ad.action, ad.action.name
    ad.action = backup
    ad.action_slot = backup.slots[0]
    backup.use_fake_user = False
    if old.users == 0:
        bpy.data.actions.remove(old)
    backup.name = name


# ---------------------------------------------------------------- frame rate

def change_fps(scene, fps):
    """Another frame rate, the same timing: keys, markers, strips and the frame range all move."""
    ratio = fps / curves.scene_fps(scene)
    if abs(ratio - 1.0) < 1e-6:
        return
    start = scene.frame_start

    def at(f):
        return start + (f - start) * ratio
    for act in bpy.data.actions:
        for fc in curves.action_fcurves(act):
            pts = list(fc.keyframe_points)
            xs = [at(k.co.x) for k in pts]
            if len({round(x) for x in xs}) == len(xs):   # whole frames, unless two keys would land on one
                xs = [float(round(x)) for x in xs]
            data = [(k.handle_left.x - k.co.x, k.handle_left.y, k.handle_right.x - k.co.x, k.handle_right.y) for k in pts]
            for k, x, (lx, ly, rx, ry) in zip(pts, xs, data):
                k.co.x = x
                k.handle_left = (x + lx * ratio, ly)
                k.handle_right = (x + rx * ratio, ry)
            fc.update()
    for m in scene.timeline_markers:
        m.frame = int(round(at(m.frame)))
    for obj in scene.objects:
        for track in obj.animation_data.nla_tracks if obj.animation_data else []:
            for strip in sorted(track.strips, key=lambda s: s.frame_start, reverse=ratio > 1):
                a, b = at(strip.frame_start), at(strip.frame_end)
                if ratio > 1:
                    strip.frame_end, strip.frame_start = b, a
                else:
                    strip.frame_start, strip.frame_end = a, b
    for s in scene.sequence_editor.strips_all if scene.sequence_editor else []:
        if hasattr(s, "frame_start"):
            s.frame_start = int(round(at(s.frame_start)))
    end, now = int(round(at(scene.frame_end))), int(round(at(scene.frame_current)))
    scene.render.fps, scene.render.fps_base = int(fps), 1.0
    scene.frame_end = end
    scene.frame_set(now)


# ---------------------------------------------------------------- a section

def _rewrite(fc, rows):
    """Replace a curve's keys: rows of (frame, value, left handle, right handle, its types, interpolation, easing)."""
    pts = fc.keyframe_points
    pts.clear()
    pts.add(len(rows))
    for k, (x, y, left, right, types, interpolation, easing) in zip(pts, sorted(rows, key=lambda r: r[0])):
        k.co = (x, y)
        k.interpolation, k.easing = interpolation, easing
        k.handle_left_type = k.handle_right_type = 'FREE'
        k.handle_left, k.handle_right = left, right
        k.handle_left_type, k.handle_right_type = types
    fc.update()


def _rows(fc):
    return [(k.co.x, k.co.y, tuple(k.handle_left), tuple(k.handle_right), (k.handle_left_type, k.handle_right_type),
             k.interpolation, k.easing) for k in _keys(fc)]


def retime(fcs, action, a, b, length):
    """Make frames a..b last length frames. What comes after moves along; keys stay on whole frames."""
    k, shift = length / (b - a), length - (b - a)

    def at(x):
        return x if x <= a else a + (x - a) * k if x <= b else x + shift
    for fc in fcs:
        done = {}
        for x, y, left, right, types, ip, ease in _rows(fc):
            to = at(x) if x <= a or x > b or abs(x - round(x)) > 0.01 else round(at(x))
            grow = [(k if a < (x + s * 0.01) < b else 1.0) for s in (-1, 1)]
            done[round(to, 2)] = (to, y, (to + (left[0] - x) * grow[0], left[1]), (to + (right[0] - x) * grow[1], right[1]), types, ip, ease)
        _rewrite(fc, list(done.values()))   # (two keys squeezed onto one frame: the later one wins)
    for m in action.pose_markers:
        m.frame = round(at(m.frame))


def reverse(fcs, a, b):
    """Play frames a..b backwards."""
    for fc in fcs:
        rows = _rows(fc)
        if not rows or rows[-1][0] < a or rows[0][0] > b:
            continue
        for f in (a, b):   # so the curve is the same outside
            curves.split(fc, f)
        rows = _rows(fc)
        inside = [r for r in rows if a - 0.01 <= r[0] <= b + 0.01]
        keep = [r for r in rows if not a - 0.01 <= r[0] <= b + 0.01]
        turned = []
        for i, (x, y, left, right, types, ip, ease) in enumerate(inside):
            to = a + b - x
            before = inside[i - 1] if i else None   # an interpolation belongs to the key it starts from
            ip, ease = (before[5], {'EASE_IN': 'EASE_OUT', 'EASE_OUT': 'EASE_IN'}.get(before[6], before[6])) if before else inside[-1][5:]
            turned.append((to, y, (a + b - right[0], right[1]), (a + b - left[0], left[1]), types[::-1], ip, ease))
        _rewrite(fc, keep + turned)


def shift(fcs, d):
    """Move keys d frames, but not a curve's first and last, nor one onto another. -> how many"""
    n = 0
    for fc in fcs:
        rows = _rows(fc)
        taken = {round(r[0], 2) for r in rows}
        for i in (range(len(rows) - 2, 0, -1) if d > 0 else range(1, len(rows) - 1)):
            x, y, left, right, *rest = rows[i]
            if round(x + d, 2) in taken or not rows[0][0] < x + d < rows[-1][0]:
                continue
            taken.discard(round(x, 2))
            taken.add(round(x + d, 2))
            rows[i] = (x + d, y, (left[0] + d, left[1]), (right[0] + d, right[1]), *rest)
            n += 1
        _rewrite(fc, rows)
    return n


# ---------------------------------------------------------------- operators

class _KeysOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and bool(curves.bone_fcurves(obj))

    def curves(self, context):
        return curves.bone_fcurves(rig_of(context), context.window_manager.rigkit_keys.selected)


class RIGKIT_OT_keys_smooth(_KeysOp, bpy.types.Operator):
    """Take out wobbles and keys the motion doesn't need. Poses and timing stay"""
    bl_idname = "rig_kit.keys_smooth"
    bl_label = "Smooth Animation"

    def execute(self, context):
        p = context.window_manager.rigkit_keys
        fcs = self.curves(context)
        n = sum(len(fc.keyframe_points) for fc in fcs)
        done = [clean_curve(fc, p.bump / 100, p.overshoot, p.optimize, p.exact / 100, p.soften / 100) for fc in fcs]
        b, o, r = (sum(d[i] for d in done) for i in range(3))
        _said["smooth"] = "%d bumps, %d overshoots, keys %d → %d" % (b, o, n, n - r)
        self.report({'INFO'}, _said["smooth"])
        return {'FINISHED'}


class RIGKIT_OT_keys_split(_KeysOp, bpy.types.Operator):
    """Add keys without changing the motion: halfway between every two, or on this frame"""
    bl_idname = "rig_kit.keys_split"
    bl_label = "Split Keys"

    here: bpy.props.BoolProperty()

    def execute(self, context):
        fcs = self.curves(context)
        n = split_here(fcs, context.scene.frame_current) if self.here else split_between(fcs)
        self.report({'INFO'}, "Added %d keys" % n)
        return {'FINISHED'}


class RIGKIT_OT_keys_step(_KeysOp, bpy.types.Operator):
    """Hold poses instead of blending them, sampled from your smooth animation (it is kept aside)"""
    bl_idname = "rig_kit.keys_step"
    bl_label = "Stepped"

    action: bpy.props.EnumProperty(items=[('ON', "On", ""), ('OFF', "Back to smooth", ""), ('KEEP', "Keep steps", "")])

    def execute(self, context):
        obj, p = rig_of(context), context.window_manager.rigkit_keys
        if self.action == 'ON':
            step(obj, p.every, p.keep)
        elif is_stepped(obj):
            unstep(obj, self.action == 'KEEP')
        return {'FINISHED'}


class _SectionOp(_KeysOp):
    """On every part of the rig, with the modes its controls are in."""
    def section(self, context):
        obj, p = rig_of(context), context.window_manager.rigkit_keys
        a, b = section(obj, p)
        if b - a < 1:
            raise RuntimeError("The section has to end after it starts")
        if is_stepped(obj):
            raise RuntimeError("Go back to smooth first: stepped keys are made from your smooth ones")
        return obj, a, b


class RIGKIT_OT_keys_retime(_SectionOp, bpy.types.Operator):
    """Make this section last as long as it says, and move what comes after along"""
    bl_idname = "rig_kit.keys_retime"
    bl_label = "Retime"

    def execute(self, context):
        try:
            obj, a, b = self.section(context)
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        p = context.window_manager.rigkit_keys
        new = p.length or b - a
        retime(curves.fcurves(obj), obj.animation_data.action, a, b, new)
        p.start, p.end, p.length = a, a + new, 0
        self.report({'INFO'}, "%d frames → %d" % (b - a, new))
        return {'FINISHED'}


class RIGKIT_OT_keys_reverse(_SectionOp, bpy.types.Operator):
    """Play this section backwards"""
    bl_idname = "rig_kit.keys_reverse"
    bl_label = "Reverse"

    def execute(self, context):
        try:
            obj, a, b = self.section(context)
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        reverse(curves.bone_fcurves(obj), a, b)
        self.report({'INFO'}, "Frames %d to %d play backwards" % (a, b))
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
        n = shift(curves.bone_fcurves(obj, True), self.by)
        self.report({'INFO'}, "%s by %d" % ("Later" if self.by > 0 else "Earlier", abs(self.by)) if n else "No room to shift")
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
    def run(d):
        p = bpy.context.window_manager.rigkit_keys
        setattr(p, name, getattr(p, name) + d)
        hud.tag_redraw()
    return run


def _flip(name):
    def run():
        p = bpy.context.window_manager.rigkit_keys
        setattr(p, name, not getattr(p, name))
    return run


def section(obj, p):
    """The frames to work on: what was set, or the whole animation."""
    if p.end > p.start:
        return p.start, p.end
    span = curves.key_range(curves.bone_fcurves(obj)) or (0, 0)
    return math.floor(span[0]), math.ceil(span[1])


def _mark(which):
    """Start or end the section on this frame."""
    def run():
        p, f, obj = bpy.context.window_manager.rigkit_keys, bpy.context.scene.frame_current, rig_of(bpy.context)
        a, b = section(obj, p)
        if which == "start":
            a, b = f, b if b > f else f + 1
        else:
            a, b = a if a < f else f - 1, f
        p.start, p.end, p.length = a, b, 0
    return run


def _longer(d):
    p, obj = bpy.context.window_manager.rigkit_keys, rig_of(bpy.context)
    a, b = section(obj, p)
    p.length = max(1, (p.length or b - a) + d)
    hud.tag_redraw()


KEYS_PAGES = (('SMOOTH', "Smooth"), ('TIMING', "Timing"), ('SECTION', "Section"))


_AXES = "XYZW"
_NAMES = {"location": "Move", "rotation_euler": "Turn", "rotation_quaternion": "Turn (quat)",
          "rotation_axis_angle": "Turn (axis)", "scale": "Size"}


def _busiest(obj, pb):
    """The bone's curve that moves the most: the one the card shows and edits."""
    best, span = None, 0.0
    for fc in curves.fcurves(obj):
        n = len(fc.keyframe_points)
        if n < 2 or curves.bone_of(fc) != pb.name:
            continue
        co = [0.0] * (2 * n)
        fc.keyframe_points.foreach_get("co", co)
        reach = (max(co[1::2]) - min(co[1::2])) / (1.0 if "location" in fc.data_path else 2.0)
        if best is None or reach > span:
            best, span = fc, reach
    return best


class KeyGraph:
    """The Keys card's graph, editable with the mouse.

    Drag a key: left / right moves the bone's pose key in time (every channel of the bone keyed on that frame goes
    with it), up / down changes the shown channel's value. Shift: finer. Ctrl: value only. Drag on empty graph:
    scrub. Double-click the graph: a key there (the motion stays the same). Alt-click a key: delete it (on every
    channel of the bone). Esc or right-click while dragging: put it back. One undo step per drag.

    While a key is held the graph's frame and value range stay as they were at the press, so the key stays under
    the mouse, and only that key's F-Curves are touched on each mouse move."""

    PICK = 9.0   # pixels: how near a key a press must be to take it

    def __init__(self):
        self.hold = None      # what a drag on a key remembers
        self.scrub = None     # (first frame, last frame) while scrubbing
        self.view = None      # the frozen (curve, first frame, last frame, low, high) while a key is held
        self.last_press = 0.0
        self.said = ""
        self.zoom = None      # (channel, (first, last frame), (low, high) or None = fit): the wheel's zoom

    # ---- what the card shows

    def picture(self, obj, pb, scene):
        """(its line, its keys, the playhead), all in 0..1, and the channel's name."""
        fc = self._fc() if self.view is not None else _busiest(obj, pb)
        if fc is None:
            return [], [], None, ""
        n = len(fc.keyframe_points)
        co = [0.0] * (2 * n)
        fc.keyframe_points.foreach_get("co", co)
        xs, ys = co[0::2], co[1::2]
        chan = (fc.data_path, fc.array_index)
        if self.zoom is not None and self.zoom[0] != chan:
            self.zoom = None   # another bone or channel: the whole curve again
        if self.view is not None:
            _fc, a, b, lo, hi = self.view
        else:
            a, b = min(xs), max(xs)
            if b <= a:
                return [], [], None, ""
            if self.zoom is not None:
                a, b = self.zoom[1]
            if self.zoom is not None and self.zoom[2] is not None:
                lo, hi = self.zoom[2]
            else:   # the values fit what is shown (zoomed in on time, the curve grows to fill the graph)
                raw = [fc.evaluate(a + (b - a) * i / 128.0) for i in range(129)]
                seen = [y for x, y in zip(xs, ys) if a <= x <= b]
                lo, hi = min(raw + seen), max(raw + seen)
                pad = (hi - lo) * 0.06
                lo, hi = lo - pad, hi + pad
        size = hi - lo
        norm = (lambda v: (v - lo) / size) if size > 1e-6 else (lambda v: 0.5)
        if self.view is not None or (self.zoom is not None and self.zoom[2] is not None):
            raw = [fc.evaluate(a + (b - a) * i / 128.0) for i in range(129)]
        line = [(i / 128.0, norm(y)) for i, y in enumerate(raw)]
        now = scene.frame_current
        keys = [((x - a) / (b - a), norm(v), abs(x - now) < 0.5) for x, v in zip(xs, ys)] if n <= 150 else []
        self.shown = (fc.id_data, fc.data_path, fc.array_index, a, b, lo, hi)
        prop = fc.data_path.rsplit(".", 1)[-1]
        name = "%s %s" % (_NAMES.get(prop, prop), _AXES[fc.array_index] if fc.array_index < 4 else fc.array_index)
        return line, keys, (now - a) / (b - a) if a <= now <= b else None, name

    def _fc(self):
        sh = getattr(self, "shown", None)
        if sh is None:
            return None
        act, path, index = sh[:3]
        try:
            for fc in curves.action_fcurves(act) if isinstance(act, bpy.types.Action) else ():
                if fc.data_path == path and fc.array_index == index:
                    return fc
        except Exception:
            pass
        obj = rig_of(bpy.context)
        return next((fc for fc in curves.fcurves(obj) if fc.data_path == path and fc.array_index == index), None) \
            if obj is not None else None

    def lit(self, keys, mouse, rect, s):
        """Index of the key to light: the held one, else the one under the mouse."""
        if self.hold is not None:
            return self.hold["i"]
        if mouse is None:
            return None
        x0, y0, w, h = rect
        best, near = None, self.PICK * s
        for i, (a, b, _here) in enumerate(keys):
            d = math.hypot(x0 + a * w - mouse[0], y0 + b * h - mouse[1])
            if d < near:
                best, near = i, d
        return best

    def readout(self):
        """What the card's title says while a key is held or the graph scrubbed (frame and value)."""
        return self.said

    # ---- the mouse

    def wheel(self, context, event, u, v, d):
        """Wheel: zoom the time around the mouse (the values follow). Ctrl+wheel: zoom the values only.
        Shift+wheel: slide along the time. Zoomed all the way out: the whole curve again."""
        sh = getattr(self, "shown", None)
        fc = self._fc()
        if sh is None or fc is None or self.hold is not None:
            return
        _act, path, index, a, b, lo, hi = sh
        n = len(fc.keyframe_points)
        co = [0.0] * (2 * n)
        fc.keyframe_points.foreach_get("co", co)
        A, Bf = min(co[0::2]), max(co[0::2])
        full = max(Bf - A, 1.0)
        u, v = max(0.0, min(1.0, u)), max(0.0, min(1.0, v))
        k = 0.8 if d > 0 else 1.25
        vals = self.zoom[2] if self.zoom is not None else None
        if event.ctrl:
            mid = lo + v * (hi - lo)
            vals = (mid - (mid - lo) * k, mid + (hi - mid) * k)
        elif event.shift:
            step = (b - a) * 0.15 * (-1 if d > 0 else 1)
            a, b = a + step, b + step
        else:
            f = a + u * (b - a)
            a, b = f - (f - a) * k, f + (b - f) * k
            if b - a < 4.0:   # no closer than four frames
                a, b = f - 2.0, f + 2.0
        if b - a >= full and not event.ctrl:   # all the way out: the whole curve, values fitted again
            self.zoom = None
            self.said = ""
            return
        # stay over the curve: no sliding off its ends further than a tenth of what is shown
        over = (b - a) * 0.1
        if a < A - over:
            a, b = A - over, A - over + (b - a)
        if b > Bf + over:
            a, b = Bf + over - (b - a), Bf + over
        self.zoom = ((path, index), (a, b), vals)
        self.said = "Frames %d to %d" % (round(a), round(b))

    def _value_text(self, fc, v):
        if "rotation_euler" in fc.data_path:
            return "%.1f°" % math.degrees(v)
        return "%.3f" % v

    def press(self, context, event, u, v, rect, s):
        fc = self._fc()
        sh = getattr(self, "shown", None)
        if fc is None or sh is None:
            return
        _act, _path, _index, a, b, lo, hi = sh
        x0, y0, w, h = rect
        n = len(fc.keyframe_points)
        co = [0.0] * (2 * n)
        fc.keyframe_points.foreach_get("co", co)
        size = (hi - lo) or 1.0
        pick, near = None, self.PICK * s
        for i in range(n):
            px = x0 + (co[2 * i] - a) / (b - a) * w
            py = y0 + (co[2 * i + 1] - lo) / size * h
            d = math.hypot(px - event.mouse_region_x, py - event.mouse_region_y)
            if d < near:
                pick, near = i, d
        now = time.monotonic()
        double = now - self.last_press < 0.35
        self.last_press = now
        frame = a + max(0.0, min(1.0, u)) * (b - a)
        obj = rig_of(context)
        bone = curves.bone_of(fc)
        if pick is not None and event.alt:
            f = co[2 * pick]
            gone = 0
            for c in curves.bone_fcurves(obj):
                if curves.bone_of(c) != bone:
                    continue
                kp = next((k for k in c.keyframe_points if abs(k.co[0] - f) < 0.5), None)
                if kp is not None and len(c.keyframe_points) > 1:
                    c.keyframe_points.remove(kp)
                    c.update()
                    gone += 1
            self._changed(context, obj)
            self.said = "Deleted the key on frame %d" % round(f) if gone else ""
            _undo("Delete key")
            return
        if pick is None and double:
            f = round(frame)
            added = sum(curves.split(c, f) for c in curves.bone_fcurves(obj) if curves.bone_of(c) == bone)
            self._changed(context, obj)
            self.said = "Key on frame %d" % f if added else ""
            _undo("Add key")
            return
        if pick is None:
            self.scrub = (a, b)
            self._scrub(context, u)
            return
        # hold the key: the bone's keys on that frame move in time with it, the shown one also up and down
        f0 = co[2 * pick]
        group = []
        for c in curves.bone_fcurves(obj):
            if curves.bone_of(c) != bone:
                continue
            for j, k in enumerate(c.keyframe_points):
                if abs(k.co[0] - f0) < 0.5:
                    group.append((c, j, tuple(k.co), tuple(k.handle_left), tuple(k.handle_right)))
                    break
        lo_f, hi_f = -math.inf, math.inf   # it stays between the neighbouring keys of every channel it moves
        for c, j, _co, _l, _r in group:
            kps = c.keyframe_points
            if j > 0:
                lo_f = max(lo_f, kps[j - 1].co[0] + 1.0)
            if j < len(kps) - 1:
                hi_f = min(hi_f, kps[j + 1].co[0] - 1.0)
        self.view = (fc, a, b, lo, hi)
        self.hold = {"i": pick, "fc": fc, "group": group, "f0": f0, "v0": co[2 * pick + 1], "u0": u, "v": v,
                     "range": (lo_f, hi_f), "obj": obj, "gain": 1.0, "scale": (b - a, (hi - lo) or 1.0), "anchor": (u, v, 0.0, 0.0),
                     "last": (0.0, 0.0)}
        self.said = "Frame %d · %s" % (round(f0), self._value_text(fc, co[2 * pick + 1]))

    def _scrub(self, context, u):
        a, b = self.scrub
        f = int(round(a + max(0.0, min(1.0, u)) * (b - a)))
        if context.scene.frame_current != f:
            context.scene.frame_current = f
        self.said = "Frame %d" % f

    def move(self, context, event, u, v):
        if self.scrub is not None:
            self._scrub(context, u)
            return
        H = self.hold
        if H is None:
            return
        _fc, a, b, lo, hi = self.view
        # Shift: ten times finer. When it goes down or up the drag carries on from where it is (no jump).
        gain = 0.1 if event.shift else 1.0
        if gain != H["gain"]:
            H["anchor"], H["gain"] = (u, v) + H["last"], gain
        ua, va, dfa, dva = H["anchor"]
        fs, vs = H["scale"]   # the press's scale: the graph growing to make room doesn't speed the key up
        df, dv = dfa + (u - ua) * fs * gain, dva + (v - va) * vs * gain
        if event.ctrl:
            df = 0.0
        lo_f, hi_f = H["range"]
        new_f = max(lo_f, min(hi_f, round(H["f0"] + df)))
        H["last"] = (df, dv)
        self._apply(H, new_f - H["f0"], dv)
        # pushed past an edge of the graph: the graph makes room, so the key stays in sight at that edge
        val = H["v0"] + dv
        self.view = (_fc, min(a, new_f), max(b, new_f), min(lo, val), max(hi, val))
        self._changed(context, H["obj"])
        self.said = "Frame %d · %s" % (round(new_f), self._value_text(H["fc"], H["v0"] + dv))

    @staticmethod
    def _apply(H, df, dv):
        shown = H["fc"]
        touched = set()
        for c, j, co, hl, hr in H["group"]:
            k = c.keyframe_points[j]
            dy = dv if c == shown else 0.0
            k.co = (co[0] + df, co[1] + dy)
            k.handle_left = (hl[0] + df, hl[1] + dy)
            k.handle_right = (hr[0] + df, hr[1] + dy)
            touched.add(c)
        for c in touched:
            c.update()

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
        H, self.hold, self.view, scrub, self.scrub = self.hold, None, None, self.scrub, None
        if H is not None:
            if cancel:
                self._apply(H, 0.0, 0.0)
                self._changed(context, H["obj"])
                self.said = ""
            elif H["last"] != (0.0, 0.0):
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


def build(B, context):
    wm = context.window_manager
    p = wm.rigkit_keys
    obj = rig_of(context)
    ok = obj is not None and bool(curves.bone_fcurves(obj))
    no = {} if ok else {"disabled": True}
    scope = ("keys:scope", ((True, "Selected bones"), (False, "All bones")), p.selected, lambda v: setattr(p, "selected", v))
    B.pages("keys:page", KEYS_PAGES, wm.rigkit_keys_page, lambda v: setattr(wm, "rigkit_keys_page", v))
    if wm.rigkit_keys_page == 'SMOOTH':
        pb = context.active_pose_bone if obj is not None and context.active_object == obj else None
        line, keys, now, chan = GRAPH.picture(obj, pb, context.scene) if ok and pb is not None else ([], [], None, "")
        say = GRAPH.readout() if GRAPH.hold is not None or GRAPH.scrub is not None else ""
        B.block((hud.plain(pb.name) + (" · " + (say or chan) if (say or chan) else "")) if pb is not None else "Keys",
                240.0)
        B.curve(line, keys, now, empty="No keys on this bone" if ok else "Select a rig with keys", edit=GRAPH,
                key="graph:keys")
        B.segmented(*scope)
        B.block("Amount", 170.0)
        B.steppers([("keys:bump", "Bumps", "%d%%" % p.bump, _nudge("bump"))])
        B.steppers([("keys:exact", "Exact", "%d%%" % p.exact, _nudge("exact"))])
        B.steppers([("keys:soften", "Soften", "%d%%" % p.soften, _nudge("soften"))])
        B.block("Clean up", 196.0)
        B.switch("keys:over", "Fix overshoot", p.overshoot, _flip("overshoot"))
        B.switch("keys:opt", "Remove spare keys", p.optimize, _flip("optimize"))
        B.buttons([("keys:smooth", "Smooth keys", ("op", "rig_kit.keys_smooth", {}), {"style": "primary"} if ok else no)])
        B.note(_said["smooth"] or ("Drag a key on the graph: Shift finer, Ctrl only up / down. Double-click adds a "
                                   "key, Alt-click deletes one. Wheel zooms (Ctrl: the values, Shift: slides)." if line else ""))
        return
    if wm.rigkit_keys_page == 'SECTION':
        a, b = section(obj, p) if ok else (0, 0)
        no = {} if ok else {"disabled": True}
        B.block("Section", 200.0)
        B.pair("Frames", "%d to %d" % (a, b) if ok else "none")
        B.buttons([("keys:start", "Start here", _mark("start"), no), ("keys:end", "End here", _mark("end"), no)], cols=2)
        B.buttons([("keys:all", "Whole animation", lambda: (setattr(p, "start", 0), setattr(p, "end", 0), setattr(p, "length", 0)), no)])
        B.block("Its timing", 220.0)
        B.steppers([("keys:length", "Length", "%d frames" % (p.length or b - a), _longer if ok else (lambda d: None))])
        B.buttons([("keys:retime", "Retime", ("op", "rig_kit.keys_retime", {}),
                    {"style": "primary"} if ok and p.length not in (0, b - a) else {"disabled": True})])
        B.buttons([("keys:reverse", "Play it backwards", ("op", "rig_kit.keys_reverse", {}), no)])
        B.block("Shift selected parts", 190.0)
        B.buttons([("keys:shift:%d" % d, label, ("op", "rig_kit.keys_shift", {"by": d}), no)
                   for d, label in ((-1, "1 earlier"), (1, "1 later"), (-2, "2 earlier"), (2, "2 later"))], cols=2)
        B.note("Arms a frame or two behind the body give a hit its drag.")
        return
    B.block("Add keys", 240.0)
    B.segmented(*scope)
    B.buttons([("keys:between", "Between keys", ("op", "rig_kit.keys_split", {"here": False}), no),
               ("keys:here", "On this frame", ("op", "rig_kit.keys_split", {"here": True}), no)])
    on = ok and is_stepped(obj)
    B.block("Stepped · on" if on else "Stepped", 240.0 if on else 190.0)
    B.steppers([("keys:every", "Hold", "%d frames" % p.every, _nudge("every"))])
    B.switch("keys:keep", "Keep my key poses", p.keep, _flip("keep"))
    B.buttons([("keys:smoothed", "Back to smooth", ("op", "rig_kit.keys_step", {"action": 'OFF'}), {"style": "primary"}),
               ("keys:keepsteps", "Keep steps", ("op", "rig_kit.keys_step", {"action": 'KEEP'}), {})] if on else
              [("keys:step", "Make it stepped", ("op", "rig_kit.keys_step", {"action": 'ON'}),
                {"style": "primary"} if ok else no)], cols=2 if on else 1)
    B.block("Frame rate", 196.0)
    fps = curves.scene_fps(context.scene)
    B.segmented("keys:fps", [(f, str(f)) for f in FPS], round(fps) if abs(fps - round(fps)) < 0.01 else None,
                {f: ("op", "rig_kit.keys_fps", {"fps": f}) for f in FPS})
    B.text("The animation keeps the same timing.")


class RIGKIT_PT_keys(bpy.types.Panel):
    """The same tools where curves are edited"""
    bl_label = "Keys"
    bl_idname = "RIGKIT_PT_keys"
    bl_space_type = 'GRAPH_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Mastery"

    def draw(self, context):
        p = context.window_manager.rigkit_keys
        col = self.layout.column(align=True)
        for name in ("selected", "bump", "exact", "soften", "overshoot", "optimize"):
            col.prop(p, name)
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
