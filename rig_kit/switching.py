# SPDX-License-Identifier: GPL-3.0-or-later
"""Changing a rig's mode (FK / IK, legs that follow the torso) without touching the motion.

  1. look     every frame of the clip is played and the limb's pose written down
  2. solve    for each of those frames, where the other mode's controls have to be
  3. fit      as few keys as hold that within TOL, starting from the frames that were keyed already
              (a mode that was used before keeps its own keys wherever they are still right)
  4. check    the clip is played again; a switch that moved the limb is undone and reported, never left behind

The keys of the mode you leave stay in the action. Coming back without having changed anything finds them still right and
uses them as they are, so going back and forth costs nothing; an edit only rewrites the keys around it.
The mode itself is keyed in every action (stamp), so each animation opens in the mode it was made in.
"""
import math

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

from . import curves, leg_ik

TOL_LOC, TOL_ROT = 0.002, 0.001   # studs, and quaternion / radian units: about a tenth of a degree
SAME = 0.01                       # studs: the old keys of a mode still give this pose
NEAR = 12                         # frames: how far an edit may reach for a key that is there already
LIMIT = 0.05                      # studs: further off than this and the switch is undone


class SwitchError(RuntimeError):
    pass


# ---------------------------------------------------------------- modes, per action

def mode_props(obj):
    return [k for k in obj.keys() if k == "rk_unparent" or k.startswith("rk_ik_")]


def _path(k):
    return '["%s"]' % k


def mode_at(obj, k, frame):
    cb = curves.channelbag(obj)
    fc = cb.fcurves.find(_path(k)) if cb is not None else None
    return (fc.evaluate(frame) if fc is not None and len(fc.keyframe_points) else obj[k]) > 0.5


def _key_mode(cb, k, frame, value):
    fc = cb.fcurves.find(_path(k)) or cb.fcurves.new(_path(k))
    if fc.group is None:
        fc.group = cb.groups.get("Rig modes") or cb.groups.new("Rig modes")
    fc.keyframe_points.insert(frame, float(value), options={'FAST'}).interpolation = 'CONSTANT'
    fc.update()
    return fc


def _bags(action):
    for layer in action.layers:
        for strip in layer.strips:
            yield from getattr(strip, "channelbags", [])


def stamp(obj):
    """Write the mode the rig is in into every action of this rig that doesn't say. Without it an action shows in
    whatever mode the last one left behind."""
    props = {k: float(obj[k] > 0.5) for k in mode_props(obj)}
    mine = obj.animation_data.action if obj.animation_data else None
    others = {o.animation_data.action for o in bpy.data.objects if o != obj and o.animation_data
              and o.animation_data.action and not any(k in o for k in props)}
    legs = {fk_name(obj, n) for ns in limbs_of(obj).values() for n in ns}
    for action in bpy.data.actions:
        if action.library is not None or action in others and action != mine:
            continue
        for cb in _bags(action):
            own = action == mine and cb.slot_handle == obj.animation_data.action_slot_handle
            if not own and (action in others or not any(curves.bone_of(fc) in legs for fc in cb.fcurves)):
                continue
            at = curves.key_range([fc for fc in cb.fcurves if curves.bone_of(fc) is not None])
            for k, v in props.items():
                fc = cb.fcurves.find(_path(k))
                if fc is None or not len(fc.keyframe_points):
                    _key_mode(cb, k, at[0] if at else bpy.context.scene.frame_start, v)


_seen = {}


def _stamp_later(name):
    def go():
        obj = bpy.data.objects.get(name)
        if obj is not None and "rk_limbs" in obj and obj.animation_data and obj.animation_data.action:
            ad = obj.animation_data
            if ad.action_slot is None and len(ad.action.slots) == 1 and ad.action.slots[0].target_id_type in {'OBJECT', 'UNSPECIFIED'}:
                ad.action_slot = ad.action.slots[0]   # Blender leaves it empty when the last action's slot had another name
            cb = curves.channelbag(obj, create=True)
            legs = {fk_name(obj, n) for ns in limbs_of(obj).values() for n in ns}
            if "rk_took" in obj and not any(curves.bone_of(fc) in legs or (curves.bone_of(fc) or "").startswith("CTRL-IK-") for fc in cb.fcurves):
                from . import controls   # made on the rig's own IK, which FK now lies over
                controls.bring_legs(obj)
            else:
                stamp(obj)
        return None
    return go


@persistent
def _watch(scene, depsgraph):
    """Another action on the rig: it plays (Blender can leave its slot empty), and a new one gets the current mode."""
    obj = depsgraph.view_layer.objects.active
    if obj is None or obj.type != 'ARMATURE' or "rk_limbs" not in obj:
        return
    action = obj.animation_data.action if obj.animation_data else None
    key = action.name if action is not None else None
    if _seen.get(obj.name) != key:
        _seen[obj.name] = key
        if action is not None and (obj.animation_data.action_slot is None or not any(fc.data_path.startswith('["rk_ik_') for fc in curves.fcurves(obj))):
            bpy.app.timers.register(_stamp_later(obj.name), first_interval=0.0)


# ---------------------------------------------------------------- limbs and their controls

def limbs_of(obj):
    from .controls import R6_LIMBS, R15_LIMBS
    b = obj.data.bones
    for table in (R6_LIMBS, R15_LIMBS):
        out = {"%s_%s" % k: ns for k, ns in table.items() if "rk_ik_%s_%s" % k in obj and all(n in b for n in ns)}
        if out:
            return out
    return {}


def fk_name(obj, n):
    """What poses a part in FK: its ring, or the bone itself on a rig that kept its own controls."""
    return "CTRL-" + n if "CTRL-" + n in obj.data.bones else n


def controls_for(obj, tag, ik):
    if not ik:
        return [fk_name(obj, n) for n in limbs_of(obj)[tag]]
    return [n for n in ("CTRL-IK-" + tag, "CTRL-Hip-" + tag, "CTRL-Pole-" + tag) if n in obj.data.bones]


def _basis(pb, target, parent=None):
    """The channels that put a bone at target, from what is evaluated right now. parent: where its parent will be.
    Through Blender's own conversion, so Inherit Rotation and Local Location count (zter's legs have the latter off)."""
    b, kw = pb.bone, {}
    if b.parent is not None:
        kw = {"parent_matrix": parent or pb.parent.matrix, "parent_matrix_local": b.parent.matrix_local}
    if any(c.type == 'CHILD_OF' and not c.mute and c.influence > 0 for c in pb.constraints):
        free = b.convert_local_to_pose(pb.matrix_basis, b.matrix_local, **kw)
        target = free @ pb.matrix.inverted() @ target   # Child Of multiplies on the left, whatever it follows
    return b.convert_local_to_pose(target, b.matrix_local, invert=True, **kw)


def solve(obj, tag, ik, pose):
    """Basis matrices of the limb's controls for a pose, with the new mode on and its frame evaluated."""
    pbs, ns = obj.pose.bones, limbs_of(obj)[tag]
    if not ik:
        out = {}
        for i, n in enumerate(ns):
            out[fk_name(obj, n)] = _basis(pbs[fk_name(obj, n)], pose[n], pose[ns[i - 1]] if i else None)
        return out
    if leg_ik.has(obj, tag):
        from .controls import stud
        at = leg_ik.targets(obj, ns[0], tag, pose[ns[0]], stud(obj))
        out = {n: _basis(pbs[n], m, at["CTRL-IK-" + tag] if n.startswith("CTRL-Pole-") else None) for n, m in at.items()}
        out["CTRL-Hip-" + tag] = Matrix.Translation(out["CTRL-Hip-" + tag].translation)
        return out
    from .controls import snap_ik   # a real knee or elbow: measured with the solver running
    snap_ik(obj, tag, pose)
    return {n: pbs[n].matrix_basis.copy() for n in controls_for(obj, tag, True)}


def _apply(obj, bases):
    for n, m in bases.items():
        loc, rot, _ = m.decompose()
        pb = obj.pose.bones[n]
        pb.matrix_basis = Matrix.LocRotScale(loc, rot, pb.scale)


def look(obj, tags):
    """The pose of each limb's parts, as Roblox will get them."""
    limbs = limbs_of(obj)
    return {t: {n: obj.pose.bones[n].matrix.copy() for n in limbs[t]} for t in tags}


def off(obj, a, b, s):
    """The furthest any part of a limb is from where it was, in studs."""
    far = 0.0
    for n in a:
        rest = obj.data.bones[n].matrix_local
        move = (b[n] @ rest.inverted()) - (a[n] @ rest.inverted())
        for p in ((0, 0, 0), (s, 0, 0), (0, s, 0), (0, 0, -2 * s)):
            v = move @ (rest.translation + Vector(p)).to_4d()
            far = max(far, Vector(v[:3]).length / s)
    return far


# ---------------------------------------------------------------- keys from samples

def _channels(pb):
    rot = {'QUATERNION': ("rotation_quaternion", 4), 'AXIS_ANGLE': ("rotation_axis_angle", 4)}.get(
        pb.rotation_mode, ("rotation_euler", 3))
    return [("location", i) for i in range(3)] + [(rot[0], i) for i in range(rot[1])]


def _values(pb, m, last):
    """A basis matrix as the bone's own channels, turned the same way round as the frame before."""
    loc, q, _ = m.decompose()
    if pb.rotation_mode == 'QUATERNION':
        if last is not None and sum(a * b for a, b in zip(q, last[3:])) < 0:
            q.negate()
        return (*loc, *q)
    if pb.rotation_mode == 'AXIS_ANGLE':
        axis, angle = q.to_axis_angle()
        return (*loc, angle, *axis)
    from mathutils import Euler
    e = q.to_euler(pb.rotation_mode, Euler(last[3:], pb.rotation_mode)) if last is not None else q.to_euler(pb.rotation_mode)
    return (*loc, *e)


def _slope(v, i, j):
    """Speed of v at i, looking towards j (per frame)."""
    d = 1 if j > i else -1
    if abs(j - i) < 2:
        return (v[i + d] - v[i]) * d
    return (-3 * v[i] + 4 * v[i + d] - v[i + 2 * d]) / 2 * d


def _held(v, i, j, tol):
    return abs(v[j] - v[i]) > tol and j - i > 1 and all(abs(v[k] - v[i]) < tol * 0.1 for k in range(i + 1, j))


def _miss(v, i, j, tol):
    """(how far the curve between keys i and j runs from v, in tolerances, and where)"""
    if j - i < 2 or _held(v, i, j, tol):
        return 0.0, i
    h, a, b = j - i, _slope(v, i, j), _slope(v, j, i)
    worst = (0.0, i)
    for k in range(i + 1, j):
        t = (k - i) / h
        y = ((2 * t ** 3 - 3 * t * t + 1) * v[i] + (t ** 3 - 2 * t * t + t) * h * a
             + (3 * t * t - 2 * t ** 3) * v[j] + (t ** 3 - t * t) * h * b)
        worst = max(worst, (abs(y - v[k]) / tol, k))
    return worst


def fit(columns, tols, knots):
    """The keys that hold every column of samples: knots, plus the worst frame of each stretch until none is off."""
    knots = sorted(set(knots) | {0, len(columns[0]) - 1})
    done, todo = [], list(zip(knots, knots[1:]))
    while todo:
        i, j = todo.pop()
        miss, k = max((_miss(v, i, j, tol) for v, tol in zip(columns, tols)), default=(0.0, i))
        if miss > 1.0:
            todo += [(i, k), (k, j)]
        else:
            done.append(i)
    return sorted(set(done) | {knots[-1]})


def write(fc, first, v, knots, tol):
    """Put fitted keys on a curve between its first and last knot; keys outside keep their shape."""
    lo, hi = first + knots[0], first + knots[-1]
    old = {round(k.co.x): (k.co.y, k.handle_left.copy(), k.handle_right.copy(), k.interpolation, k.easing)
           for k in fc.keyframe_points if abs(k.co.x - round(k.co.x)) < 0.01}
    xs = [k.co.x for k in fc.keyframe_points]
    before_lo, after_hi = any(x < lo - 0.01 for x in xs), any(x > hi + 0.01 for x in xs)
    if before_lo and lo not in old:
        curves.split(fc, lo - 1)
    if after_hi and hi not in old:
        curves.split(fc, hi + 1)
    for k in reversed(range(len(fc.keyframe_points))):
        if lo - 0.01 < fc.keyframe_points[k].co.x < hi + 0.01:
            fc.keyframe_points.remove(fc.keyframe_points[k], fast=True)
    start = len(fc.keyframe_points)
    fc.keyframe_points.add(len(knots))
    for n, i in enumerate(knots):
        k = fc.keyframe_points[start + n]
        before, after = knots[n - 1] if n else None, knots[n + 1] if n + 1 < len(knots) else None
        sl = _slope(v, i, before) if before is not None and not _held(v, before, i, tol) else None
        sr = _slope(v, i, after) if after is not None else None
        smooth = sl is not None and sr is not None and abs(sl - sr) < max(tol, 0.1 * max(abs(sl), abs(sr)))
        hl, hr = (i - before) / 3 if before is not None else 1.0, (after - i) / 3 if after is not None else 1.0
        if sl is None:
            sl = 0.0 if sr is None else sr
        if sr is None:
            sr = sl
        k.co = (first + i, v[i])
        k.handle_left_type = k.handle_right_type = 'FREE'
        k.handle_left, k.handle_right = (first + i - hl, v[i] - sl * hl), (first + i + hr, v[i] + sr * hr)
        k.interpolation = 'CONSTANT' if after is not None and _held(v, i, after, tol) else 'BEZIER'
        was = old.get(first + i)
        if was is not None and before is None and before_lo:   # the side that faces the keys that stay
            k.handle_left, smooth = was[1], False
        if was is not None and after is None and after_hi:
            k.handle_right, k.interpolation, k.easing, smooth = was[2], was[3], was[4], False
        if smooth:
            k.handle_left_type = k.handle_right_type = 'ALIGNED'
    fc.keyframe_points.sort()
    fc.update()


def _stale(bad, dest, run):
    """The stretches of a run to write again: the frames that are off, out to the keys on either side if they are near."""
    out = []
    for part in _runs(bad):
        a = max([k for k in dest if max(run[0], part[0] - NEAR) <= k < part[0]], default=max(part[0] - 1, run[0]))
        b = min([k for k in dest if part[-1] < k <= min(run[-1], part[-1] + NEAR)], default=min(part[-1] + 1, run[-1]))
        if out and a <= out[-1][1]:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return [list(range(a, b + 1)) for a, b in out]


# ---------------------------------------------------------------- the switch

def _runs(frames):
    """Frames split into unbroken runs."""
    out = []
    for f in frames:
        if out and out[-1][-1] == f - 1:
            out[-1].append(f)
        else:
            out.append([f])
    return out


def _frames_of(cb, names):
    return curves.keyed_frames([fc for fc in cb.fcurves if curves.bone_of(fc) in names])


def _sample(obj, cb, tag, ik, frames, pbs, was):
    """Every channel of a limb's controls on every one of these frames: {control: [samples of each channel]}."""
    rows = {pb.name: [] for pb in pbs}
    for f in frames:
        bpy.context.scene.frame_set(f)
        bases = solve(obj, tag, ik, was[f][tag])
        for pb in pbs:
            rows[pb.name].append(_values(pb, bases[pb.name], rows[pb.name][-1] if rows[pb.name] else _turned(cb, pb, f)))
    return {n: list(zip(*r)) for n, r in rows.items()}


def _key(obj, pbs, cols, frames, hold, s):
    """Key samples on a limb's controls, on the frames in hold at least. -> the keyed frames"""
    first, tols = frames[0], [TOL_LOC * s] * 3 + [TOL_ROT] * 4
    still = {n for n, c in cols.items() if all(max(v) - min(v) < t * 0.1 for v, t in zip(c, tols))}
    moving = [(v, t) for n, c in cols.items() if n not in still for v, t in zip(c, tols)]
    knots = fit([v for v, _ in moving], [t for _, t in moving],
                [f - first for f in hold if first <= f <= frames[-1]]) if moving else []
    for pb in pbs:
        for (path, i), v, t in zip(_channels(pb), cols[pb.name], tols):
            fc = curves.ensure_fcurve(obj, pb.path_from_id(path), i, pb.name)
            write(fc, first, v, sorted({0, len(v) - 1}) if pb.name in still else knots, t)
    return {first + i for i in knots} | {first, frames[-1]}


def _fill(obj, cb, tag, ik, frames, was, hold, s):
    """Key one limb's controls so that it stands as in was on all of these frames."""
    pbs = [obj.pose.bones[n] for n in controls_for(obj, tag, ik)]
    cols = _sample(obj, cb, tag, ik, frames, pbs, was)
    hold = set(hold)
    for _ in range(6):   # keys, a look at them, and more where the frames between still drift
        knots = _key(obj, pbs, cols, frames, hold, s)
        miss = {}
        for f in frames:
            bpy.context.scene.frame_set(f)
            miss[f] = off(obj, was[f][tag], look(obj, [tag])[tag], s)
        floor = max(miss[f] for f in knots)   # an elbow's solver is never exact, and more keys don't help that
        more = {f for f, m in miss.items() if m > max(0.8 * SAME, floor + 0.2 * SAME) and f not in knots}
        if not more:
            break
        hold |= more


def _turned(cb, pb, frame):
    """The values a control has at a frame already, so new keys turn the same way round as the ones beside them."""
    fcs = [cb.fcurves.find(pb.path_from_id(p), index=i) for p, i in _channels(pb)]
    return None if any(fc is None for fc in fcs) else [fc.evaluate(frame) for fc in fcs]


def _convert(obj, values, tags, start, end, s):
    """Turn [start, end] over to the new modes. -> most studs any frame moved"""
    scene, cb = bpy.context.scene, curves.channelbag(obj)
    span = range(min(start, end), end + 1)

    def state(tag, f, new=False):
        def get(k):
            return values[k] > 0.5 if new and k in values else mode_at(obj, k, f) if k in obj else False
        ik = get("rk_ik_" + tag)
        return ik, (not ik and tag.endswith("_leg") and get("rk_unparent"))
    todo = {t: [f for f in span if state(t, f) != state(t, f, True)] for t in tags}
    aim = {t: values.get("rk_ik_" + t, obj["rk_ik_" + t]) > 0.5 for t in tags}
    was = {}
    everything = list(limbs_of(obj))
    for f in range(min([start] + curves.keyed_frames(curves.bone_fcurves(obj))[:1]), end + 1):
        scene.frame_set(f)
        was[f] = look(obj, everything)

    for k, v in values.items():   # the mode, from start on
        fc = cb.fcurves.find(_path(k))
        for i in reversed(range(len(fc.keyframe_points))):
            if fc.keyframe_points[i].co.x > start - 0.01:
                fc.keyframe_points.remove(fc.keyframe_points[i], fast=True)
        fc.update()
        _key_mode(cb, k, start, v)

    for tag, frames in todo.items():
        pbs = [obj.pose.bones[n] for n in controls_for(obj, tag, aim[tag])]
        names = {pb.name for pb in pbs}
        for run in _runs(frames):
            parts = [run]
            if all(cb.fcurves.find(pb.path_from_id(p), index=i) for pb in pbs for p, i in _channels(pb)[3:]):
                bad = []   # this mode was used before: where are its keys no longer right?
                for f in run:
                    scene.frame_set(f)
                    if off(obj, was[f][tag], look(obj, [tag])[tag], s) > SAME:
                        bad.append(f)
                parts = _stale(bad, _frames_of(cb, names), run)
            # the frames the limb itself was keyed on; a hip's keys only say where the torso was
            hold = set(_frames_of(cb, {n for ik in (True, False) for n in controls_for(obj, tag, ik) if "-Hip-" not in n}))
            for part in parts:
                _fill(obj, cb, tag, aim[tag], part, was, hold, s)

    worst = 0.0
    for f, pose in was.items():
        scene.frame_set(f)
        now = look(obj, everything)
        worst = max([worst] + [off(obj, pose[t], now[t], s) for t in everything])
    return worst


def switch(obj, values, whole_clip, limit=LIMIT):
    """Change mode props ({prop: 0 or 1}) and keep the motion: of the whole clip, or from this frame on.
    -> the furthest any part moved, in studs. Raises SwitchError, with everything as it was, if that is too far."""
    from . import controls
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    values = {k: float(v) for k, v in values.items() if k in obj}
    tags = [t for t in limbs_of(obj) if "rk_ik_" + t in values or ("rk_unparent" in values and t.endswith("_leg"))]
    controls.set_mode(obj, 'POSE')
    s = controls.stud(obj)
    span = curves.key_range(curves.bone_fcurves(obj))

    if span is None:   # nothing is animated: only this pose
        bpy.context.view_layer.update()
        pose = look(obj, tags)
        for k, v in values.items():
            obj[k] = v
        if curves.channelbag(obj) is not None:
            for k, v in values.items():
                cb = curves.channelbag(obj)
                fc = cb.fcurves.find(_path(k))
                if fc is not None:
                    fc.keyframe_points.clear()
                _key_mode(cb, k, scene.frame_start, v)
        obj.update_tag()
        bpy.context.view_layer.update()
        for t in tags:
            _apply(obj, solve(obj, t, obj["rk_ik_" + t] > 0.5, pose[t]))
            bpy.context.view_layer.update()
        after = look(obj, tags)
        return max([off(obj, pose[t], after[t], s) for t in tags], default=0.0)

    stamp(obj)
    ad = obj.animation_data
    action, slot = ad.action, ad.action_slot_handle
    backup, old = action.copy(), {k: obj[k] for k in values}
    lo, hi = math.floor(span[0]), math.ceil(span[1])
    start = lo if whole_clip else now
    try:
        worst = _convert(obj, values, tags, start, max(hi, start), s)
        if worst > limit:
            raise SwitchError("The switch would have moved the animation by %.2f studs, so nothing was changed" % worst)
    except Exception:
        name, fake = action.name, action.use_fake_user
        action.user_remap(backup)
        bpy.data.actions.remove(action)
        backup.name, backup.use_fake_user = name, fake
        ad.action = backup
        ad.action_slot_handle = slot
        for k, v in old.items():
            obj[k] = v
        scene.frame_set(now)
        raise
    bpy.data.actions.remove(backup)
    scene.frame_set(now)
    return worst


class _other_action:
    """The rig on a copy of its action for a moment; the action and the modes come back as they were."""
    def __init__(self, obj):
        self.obj = obj

    def __enter__(self):
        ad = self.obj.animation_data
        self.modes = {k: self.obj[k] for k in mode_props(self.obj)}
        self.was, self.slot, self.frame = ad.action, ad.action_slot_handle, bpy.context.scene.frame_current
        ad.action = self.was.copy()
        ad.action_slot_handle = self.slot
        return curves.channelbag(self.obj, create=True)

    def __exit__(self, *_):
        ad, copy = self.obj.animation_data, self.obj.animation_data.action
        ad.action = self.was
        ad.action_slot_handle = self.slot
        bpy.data.actions.remove(copy)
        for k, v in self.modes.items():
            self.obj[k] = v
        bpy.context.scene.frame_set(self.frame)


def as_fk(obj, read):
    """What read() gives with the whole animation in plain FK (legs that follow the torso), which any rig can play."""
    stamp(obj)
    with _other_action(obj):
        switch(obj, {k: 0.0 for k in mode_props(obj)}, True)
        return read()


def place(obj, put, tags, free, start, end):
    """Bring FK keys of these limbs (free: legs that don't follow the torso) onto a rig that may be in another mode there.
    put(skip) keys them on the action the rig is on, all but the bones in skip."""
    from .controls import stud
    curves.channelbag(obj, create=True)
    stamp(obj)
    span = range(start, end + 1)

    def there(t, f):
        ik = mode_at(obj, "rk_ik_" + t, f)
        return ik or (t.endswith("_leg") and "rk_unparent" in obj and mode_at(obj, "rk_unparent", f) != free)
    turn = {t: [f for f in span if there(t, f)] for t in tags}
    turn = {t: fs for t, fs in turn.items() if fs}
    if not turn:
        return put(set())
    scene, now, limbs, was = bpy.context.scene, bpy.context.scene.frame_current, limbs_of(obj), {}
    with _other_action(obj) as cb:
        for k in mode_props(obj):
            fc = cb.fcurves.find(_path(k))
            if fc is not None:
                cb.fcurves.remove(fc)
            _key_mode(cb, k, start, free if k == "rk_unparent" else 0.0)
        put(set())
        hold = {t: _frames_of(cb, set(controls_for(obj, t, False))) for t in turn}
        for f in span:
            scene.frame_set(f)
            was[f] = look(obj, list(turn))
    out = put({fk_name(obj, n) for t in turn for n in limbs[t]})
    cb, s = curves.channelbag(obj), stud(obj)
    for t, frames in turn.items():
        for ik in (True, False):
            for run in _runs([f for f in frames if mode_at(obj, "rk_ik_" + t, f) == ik]):
                _fill(obj, cb, t, ik, run, was, hold[t], s)
    scene.frame_set(now)
    return out


def register():
    bpy.app.handlers.depsgraph_update_post.append(_watch)


def unregister():
    if _watch in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_watch)
