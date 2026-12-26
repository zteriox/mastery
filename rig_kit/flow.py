# SPDX-License-Identifier: GPL-3.0-or-later
"""Flow (a page of the Keys card): Stagger, so each part of a chain or set comes a little after the one before,
Close the loop, so the last pose meets the first (zter, 2026-12-22), and Holds, so a held pose drifts on instead of freezing.

None bakes: Stagger only moves keys along, Close the loop changes each curve's last key (or adds the one missing), and
Holds changes the last key of a hold.
"""
import math

import bpy
from mathutils import Euler, Quaternion, Vector

from . import controls, curves, hud, keys, noise, switching
from .controls import rig_of

FULL_TURN = 2 * math.pi


# ---------------------------------------------------------------- stagger

def in_order(places, parents, active=None):
    """The parts in the order they move, as lists that move together. places: {name: Vector}, parents: {name: parent or
    None}. Down the chain when some hang from others; otherwise from the active one (or one end) outwards."""
    steps = {}
    for name in places:
        steps[name], parent = 0, parents.get(name)
        while parent is not None:
            steps[name] += parent in places
            parent = parents.get(parent)
    if not any(steps.values()):
        if active not in places:   # the end of the row: the one furthest from the middle, the same one every time
            middle = sum(places.values(), Vector()) / len(places)
            active = max(sorted(places), key=lambda name: round((places[name] - middle).length, 4))
        away = {name: round((places[name] - places[active]).length, 3) for name in places}
        ranks = sorted(set(away.values()))
        steps = {name: ranks.index(away[name]) for name in places}
    used = sorted(set(steps.values()))
    return [sorted(name for name in places if steps[name] == step) for step in used]


def move_all(fcurve, by):
    """Every key `by` frames later: the same motion, only later. The curve holds its first value until then."""
    keys._rewrite(fcurve, [row._replace(frame=row.frame + by, handle_left=(row.handle_left[0] + by, row.handle_left[1]),
                                        handle_right=(row.handle_right[0] + by, row.handle_right[1]))
                           for row in keys._rows(fcurve)])


def move_round(fcurve, by, first_frame, last_frame, flip=False):
    """The same on a loop: what goes past its end comes in at its start, so it still closes and is as long as it was.
    flip: a quaternion that ends on the other sign of its start (the same turn): the piece that comes round changes sign."""
    length = last_frame - first_frame
    by %= length
    rows = keys._rows(fcurve)
    if not by or not rows or len({round(row.value, 6) for row in rows}) == 1:
        return
    for frame in (first_frame, last_frame, last_frame - by):   # the new seam is where the curve was at last - by
        curves.split(fcurve, frame)
    rows = [row for row in keys._rows(fcurve) if first_frame - 0.01 <= row.frame <= last_frame + 0.01]
    start, end = rows[0], rows[-1]
    sign = -1.0 if flip else 1.0
    turn = start.value - sign * end.value   # a full turn, on a part that spins: the piece that comes round is that much on
    seam = start._replace(handle_left=(start.frame + end.handle_left[0] - end.frame, sign * end.handle_left[1] + turn),
                          handle_types=('FREE', 'FREE'))   # the old start and end are one key inside now
    turned = []

    def put(row, frame_change, value_change, sign=1.0):
        turned.append(row._replace(
            frame=round(row.frame + frame_change, 4), value=sign * row.value + value_change,
            handle_left=(row.handle_left[0] + frame_change, sign * row.handle_left[1] + value_change),
            handle_right=(row.handle_right[0] + frame_change, sign * row.handle_right[1] + value_change)))
    for row in [seam] + rows[1:-1]:
        if row.frame <= last_frame - by + 0.01:
            put(row, by, 0.0)
        if row.frame >= last_frame - by - 0.01:
            put(row, by - length, turn, sign)
    turned = [row._replace(handle_types=('FREE', 'FREE')) if row.frame in (first_frame, last_frame) else row
              for row in turned]   # (Blender flattens an automatic handle on a curve's first or last key)
    keys._rewrite(fcurve, turned)


def _flipped(fcurve_list, first_frame, last_frame):
    """The quaternion curves that end on the other sign of their start, which is the same turn: Close the loop does that
    when the motion comes in that way. Judged together, all four of a bone. -> their pointers"""
    sets, now = [], {}
    for fcurve in fcurve_list:
        if fcurve.data_path.endswith("rotation_quaternion"):
            key = (fcurve.id_data.as_pointer(), fcurve.data_path)
            if key not in now or fcurve.array_index in now[key]:   # (two objects can have the same path in one action)
                now[key] = {}
                sets.append(now[key])
            now[key][fcurve.array_index] = fcurve
    return {fcurve.as_pointer() for parts in sets
            if any(abs(part.evaluate(first_frame)) > 1e-3 for part in parts.values())
            and all(abs(part.evaluate(last_frame) + part.evaluate(first_frame)) < 1e-3 for part in parts.values())
            for fcurve in parts.values()}


def _spin_ok(fcurve, first_frame, last_frame):
    """Does this curve close? The same value at both ends, or whole turns apart."""
    apart = fcurve.evaluate(last_frame) - fcurve.evaluate(first_frame)
    if fcurve.data_path.endswith("rotation_euler"):
        apart -= FULL_TURN * round(apart / FULL_TURN)
    return abs(apart) < 1e-3


def stagger(groups, by, loop=None):
    """groups: lists of lists of curves, the first one stays; each next one comes `by` frames after it.
    loop: (first frame, last frame) of a loop, or None. by < 0: the last one stays and the first comes last."""
    if by < 0:
        groups, by = groups[::-1], -by
    flipped = {id(fcurve) for fcurve_list in groups for fcurve in fcurve_list
               if fcurve.as_pointer() in _flipped(fcurve_list, *loop)} if loop else set()
    for place, fcurve_list in enumerate(groups):
        for fcurve in fcurve_list if place else ():
            if loop:
                move_round(fcurve, place * by, *loop, flip=id(fcurve) in flipped)
            else:
                move_all(fcurve, place * by)
    return (len(groups) - 1) * by


def picked(context):
    """What Stagger works on: (lists of curves in order, how many parts, every curve of the clip, a problem to say)."""
    obj = context.active_object
    if obj is not None and obj.type == 'ARMATURE' and obj.mode == 'POSE':
        by_bone = {}
        for fcurve in curves.bone_fcurves(obj):
            by_bone.setdefault(curves.bone_of(fcurve), []).append(fcurve)
        parts = [bone for bone in obj.pose.bones if bone.select]
        with_keys = [bone for bone in parts if bone.name in by_bone]
        places = {bone.name: obj.data.bones[bone.name].head_local.copy() for bone in with_keys}
        parents = {bone.name: bone.parent.name if bone.parent else None for bone in obj.pose.bones}
        active = context.active_pose_bone.name if context.active_pose_bone else None
        every = curves.bone_fcurves(obj)
        stepped = keys.is_stepped(obj)
    else:
        parts = list(context.selected_objects)
        by_bone, shared = {}, set()
        for part in parts:
            found = curves.fcurves(part)
            if found:
                bag = curves.channelbag(part).as_pointer()
                if bag in shared:
                    return [], len(parts), [], "Some share one animation. Object > Relations > Make Single User > Object Animation first"
                shared.add(bag)
                by_bone[part.name] = found
        with_keys = [part for part in parts if part.name in by_bone]
        places = {part.name: part.matrix_world.translation.copy() for part in with_keys}
        parents = {part.name: part.parent.name if part.parent else None for part in context.scene.objects}
        active = obj.name if obj is not None else None
        every = [fcurve for found in by_bone.values() for fcurve in found]
        stepped = any(keys.is_stepped(part) for part in with_keys)
    if len(with_keys) < 2:
        return [], len(parts), every, "Select two or more parts that have keys"
    if stepped:
        return [], len(parts), every, "Go back to smooth first: stepped keys are made from your smooth ones"
    order = in_order(places, parents, active)
    if len(order) < 2:
        return [], len(parts), every, "They are all at the same place in the chain"
    return [[fcurve for name in names for fcurve in by_bone[name]] for names in order], len(with_keys), every, ""


class RIGKIT_OT_keys_stagger(bpy.types.Operator):
    """Each selected part comes a little after the one before it: down the chain, or outwards from the active one"""
    bl_idname = "rig_kit.keys_stagger"
    bl_label = "Stagger Keys"
    bl_options = {'REGISTER', 'UNDO'}

    @noise.quiet_press
    def execute(self, context):
        settings = context.window_manager.rigkit_flow
        groups, _count, every, problem = picked(context)
        if problem:
            self.report({'ERROR'}, problem)
            return {'CANCELLED'}
        loop = None
        if settings.loops:
            first_frame, last_frame = (round(frame) for frame in curves.key_range(every))
            open_ones = [fcurve for fcurve_list in groups for fcurve in fcurve_list
                         if not _spin_ok(fcurve, first_frame, last_frame)
                         and fcurve.as_pointer() not in _flipped(fcurve_list, first_frame, last_frame)]
            if open_ones:
                self.report({'ERROR'}, "This loop isn't closed yet: press Close the loop first, or turn It loops off")
                return {'CANCELLED'}
            if last_frame - first_frame < 2:
                self.report({'ERROR'}, "The loop is too short to stagger")
                return {'CANCELLED'}
            loop = (first_frame, last_frame)
        last = stagger(groups, settings.frames, loop)
        self.report({'INFO'}, "%d steps, the last one %d frames later" % (len(groups), last))
        return {'FINISHED'}


# ---------------------------------------------------------------- close the loop

def _slope(before, frame, value, after):
    """How steep the curve goes through the seam: along the line between its neighbours, flat where it turns back."""
    if (value - before[1]) * (after[1] - value) <= 0:
        return 0.0
    slope = (after[1] - before[1]) / (after[0] - before[0])
    steepest = 3 * min((value - before[1]) / (frame - before[0]), (after[1] - value) / (after[0] - frame), key=abs)
    return min(slope, steepest, key=abs)   # any steeper and it would swing past the next key


def _meet(fcurve, value, first_frame, last_frame, through):
    """The curve's last key at value. -> was anything changed"""
    points = fcurve.keyframe_points
    start = next((key for key in points if abs(key.co.x - first_frame) < 0.01), None)
    end = next((key for key in points if abs(key.co.x - last_frame) < 0.01), None)
    shift = value - fcurve.evaluate(first_frame)   # whole turns, or the other sign of a quaternion
    apart = abs(fcurve.evaluate(last_frame) - value) > 1e-6
    if end is None:
        if not apart:
            return False
        last = max(points, key=lambda key: key.co.x)
        kind = last.interpolation
        end = points.insert(last_frame, value, options={'FAST'})
        end.interpolation = kind
        end.handle_left_type = end.handle_right_type = 'AUTO_CLAMPED'
        fcurve.update()
        start = next((key for key in fcurve.keyframe_points if abs(key.co.x - first_frame) < 0.01), None)
        end = next(key for key in fcurve.keyframe_points if abs(key.co.x - last_frame) < 0.01)
    elif apart:
        keys._set_value(end, value)
        fcurve.update()
    if not through or start is None:
        return apart
    ordered = sorted(fcurve.keyframe_points, key=lambda key: key.co.x)
    inside = [key for key in ordered if first_frame + 0.01 < key.co.x < last_frame - 0.01]
    if not inside or start.interpolation != 'BEZIER' or inside[-1].interpolation != 'BEZIER':
        return apart
    length = last_frame - first_frame
    before = (inside[-1].co.x - length, inside[-1].co.y - shift)
    after = (inside[0].co.x, inside[0].co.y)
    slope = _slope(before, first_frame, start.co.y, after)
    start.handle_left_type = start.handle_right_type = end.handle_left_type = end.handle_right_type = 'FREE'
    ahead, behind = (after[0] - first_frame) / 3, (first_frame - before[0]) / 3
    for key in (start, end):
        x, y = key.co
        key.handle_right, key.handle_left = (x + ahead, y + slope * ahead), (x - behind, y - slope * behind)
        key.handle_left_type = key.handle_right_type = 'ALIGNED'
    fcurve.update()
    return True


def close_loop(fcurve_list, first_frame, last_frame, through=True):
    """The last pose becomes the first one. Full turns stay full turns. -> how many curves changed"""
    quaternions, changed = {}, 0
    for fcurve in fcurve_list:
        if fcurve.data_path.endswith("rotation_quaternion"):
            quaternions.setdefault(fcurve.data_path, []).append(fcurve)
    other_sign = set()   # q and -q are the same turn: end on the one the motion comes in with
    for path, parts in quaternions.items():
        if sum(part.evaluate(first_frame) * part.evaluate(last_frame) for part in parts) < 0:
            other_sign.add(path)
    for fcurve in fcurve_list:
        if not len(fcurve.keyframe_points):
            continue
        value = fcurve.evaluate(first_frame)
        if fcurve.data_path in other_sign:
            value = -value
        elif fcurve.data_path.endswith("rotation_euler"):
            value += FULL_TURN * round((fcurve.evaluate(last_frame) - value) / FULL_TURN)
        # (a curve mirrored in sign can't share a slope with its start: its last key only)
        changed += _meet(fcurve, value, first_frame, last_frame, through and fcurve.data_path not in other_sign)
    return changed


class RIGKIT_OT_keys_close_loop(bpy.types.Operator):
    """Make the last pose the first one, so the animation repeats without a jump"""
    bl_idname = "rig_kit.keys_close_loop"
    bl_label = "Close the Loop"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and bool(curves.bone_fcurves(obj))

    @noise.quiet_press
    def execute(self, context):
        obj, settings = rig_of(context), context.window_manager.rigkit_flow
        if keys.is_stepped(obj):
            self.report({'ERROR'}, "Go back to smooth first: stepped keys are made from your smooth ones")
            return {'CANCELLED'}
        fcurve_list = curves.bone_fcurves(obj)
        first_frame, last_frame = (round(frame) for frame in curves.key_range(fcurve_list))
        if last_frame - first_frame < 2:
            self.report({'ERROR'}, "The animation is too short to loop")
            return {'CANCELLED'}
        changed = close_loop(fcurve_list, first_frame, last_frame, settings.through)
        self.report({'INFO'}, "Frame %d is frame %d again" % (last_frame, first_frame) if changed else "It closed already")
        return {'FINISHED'}


# ---------------------------------------------------------------- the page, and register


# ---------------------------------------------------------------- holds

HELD = math.radians(0.5), 0.02   # a pose counts as held while it turns and moves (studs) no more than this
SHORTEST = 4                     # frames


def _pose_at(by_path, pose_bone, path, frame):
    now = getattr(pose_bone, path)
    return [by_path[(path, index)].evaluate(frame) if (path, index) in by_path else now[index] for index in range(len(now))]


def _turn_at(by_path, pose_bone, path, frame):
    values = _pose_at(by_path, pose_bone, path, frame)
    return Quaternion(values).normalized() if path == "rotation_quaternion" else Euler(values, pose_bone.rotation_mode).to_quaternion()


def holds(obj, name):
    """[(the key it came from, the first of the hold, the last)]: where a bone is keyed twice or more in the same pose."""
    pose_bone = obj.pose.bones[name]
    path = switching._channels(pose_bone)[-1][0]
    by_path = {(fcurve.data_path.rpartition(".")[2], fcurve.array_index): fcurve for fcurve in curves.fcurves(obj) if curves.bone_of(fcurve) == name}
    frames = sorted({round(key.co.x, 3) for fcurve in by_path.values() for key in fcurve.keyframe_points})
    turns = [_turn_at(by_path, pose_bone, path, frame) for frame in frames]
    spots = [Vector(_pose_at(by_path, pose_bone, "location", frame)) for frame in frames]
    stud_size, found, first = controls.stud(obj), [], 0

    def same(this, that):
        return 2 * math.acos(min(1.0, abs(turns[this].dot(turns[that])))) < HELD[0] and (spots[this] - spots[that]).length < HELD[1] * stud_size
    for i in range(1, len(frames) + 1):
        if i < len(frames) and same(first, i):
            continue
        if i - 1 > first and first > 0 and frames[i - 1] - frames[first] >= SHORTEST:
            loops = i == len(frames) and same(0, first)   # its end is its start: that has to stay
            if not loops:
                found.append((frames[first - 1], frames[first], frames[i - 1]))
        first = i
    return found


def drift(obj, name, amount, most):
    """Every hold of a bone goes on a little the way it came: amount of that move, and never more than most (radians).
    The pose at the start of a hold stays. -> how many holds"""
    pose_bone, found = obj.pose.bones[name], holds(obj, name)
    path = switching._channels(pose_bone)[-1][0]
    by_path = {(fcurve.data_path.rpartition(".")[2], fcurve.array_index): fcurve for fcurve in curves.fcurves(obj) if curves.bone_of(fcurve) == name}
    stud_size = controls.stud(obj)
    for before, start, end in found:
        turn = _turn_at(by_path, pose_bone, path, start)
        came = turn @ _turn_at(by_path, pose_bone, path, before).inverted()
        if came.w < 0:
            came.negate()
        axis, angle = came.to_axis_angle()
        turned = Quaternion(axis, min(angle * amount, most)) @ turn
        spot = Vector(_pose_at(by_path, pose_bone, "location", start))
        moved = (spot - Vector(_pose_at(by_path, pose_bone, "location", before))) * amount
        spot += moved if moved.length <= 0.15 * stud_size else moved.normalized() * 0.15 * stud_size
        old = _pose_at(by_path, pose_bone, path, start)
        if path == "rotation_quaternion":
            if turned.dot(Quaternion(old)) < 0:
                turned.negate()
            values = list(turned)
        else:
            values = list(turned.to_euler(pose_bone.rotation_mode, Euler(old, pose_bone.rotation_mode)))
        for (channel, index), fcurve in by_path.items():
            if channel == path:
                _drift_to(fcurve, start, end, values[index])
            elif channel == "location":
                _drift_to(fcurve, start, end, spot[index])
    return len(found)


def _drift_to(fcurve, start, end, value):
    """From the key at start slowly on to value at end, slower and slower, with no keys in between."""
    points = fcurve.keyframe_points
    at = {round(key.co.x, 3): key for key in points}
    if start not in at or end not in at:   # this channel has no keys of its own here
        if not len(points):
            return
        for frame in (start, end):
            if frame not in at:
                curves.split(fcurve, frame)
    for key in [key for key in points if start + 0.01 < key.co.x < end - 0.01][::-1]:
        points.remove(key, fast=True)
    fcurve.update()
    first = min(points, key=lambda key: abs(key.co.x - start))
    last = min(points, key=lambda key: abs(key.co.x - end))
    third, change = (end - start) / 3.0, value - first.co.y
    first.interpolation = 'BEZIER'
    for key in (first, last):
        key.handle_left_type = key.handle_right_type = 'FREE'
    slope = 2.0 * change / (end - start)
    reach = first.co.x - first.handle_left.x
    if reach > 1e-6 and abs((first.co.y - first.handle_left.y) / reach) < abs(slope):   # it came to a full stop here
        first.handle_left = (first.co.x - reach, first.co.y - slope * reach)
    first.handle_right = (first.co.x + third, first.co.y + slope * third)
    after = last.handle_right.y - last.co.y
    last.co.y = value
    last.handle_left = (last.co.x - third, value)
    last.handle_right.y = value + after
    fcurve.update()


class RIGKIT_OT_keys_drift(bpy.types.Operator):
    """Where the selected parts stand still between two keys, let them go on a little the way they came"""
    bl_idname = "rig_kit.keys_drift"
    bl_label = "Keep Holds Alive"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and obj.mode == 'POSE' and context.active_object is obj and bool(curves.bone_fcurves(obj))

    @noise.quiet_press
    def execute(self, context):
        obj, settings = rig_of(context), context.window_manager.rigkit_flow
        names = [bone.name for bone in obj.pose.bones if bone.select and bone.rotation_mode != 'AXIS_ANGLE']
        problem = "Select the parts that hold still: arms, head, body" if not names else \
            "Go back to smooth first: stepped keys are made from your smooth ones" if keys.is_stepped(obj) else ""
        count = 0 if problem else sum(drift(obj, name, settings.drift / 100.0, math.radians(6.0)) for name in names)
        if not count:
            self.report({'ERROR'}, problem or "These parts have no held pose: two keys the same, 4 frames apart or more")
            return {'CANCELLED'}
        context.scene.frame_set(context.scene.frame_current)
        self.report({'INFO'}, "%d %s now" % (count, "hold drifts" if count == 1 else "holds drift"))
        return {'FINISHED'}


def _more_drift(change):
    settings = bpy.context.window_manager.rigkit_flow
    settings.drift = settings.drift + change
    hud.tag_redraw()


class RigKitFlow(bpy.types.PropertyGroup):
    frames: bpy.props.IntProperty(name="Each one later by", default=1, min=-12, max=12, description="Below 0: the end of the chain leads")
    loops: bpy.props.BoolProperty(name="It loops", default=False, description="What goes past the end comes in at the start")
    through: bpy.props.BoolProperty(name="Keep moving through it", default=True,
                                    description="The same speed before and after the seam, so it doesn't stop there")
    drift: bpy.props.IntProperty(name="Drift", default=8, min=1, max=40, subtype='PERCENTAGE',
                                 description="How much of the move into a held pose goes on during the hold")


def _frames(change):
    settings = bpy.context.window_manager.rigkit_flow
    value = settings.frames + change
    settings.frames = value if value else (1 if change > 0 else -1)   # 0 would do nothing
    hud.tag_redraw()


def _flip(name):
    def run():
        settings = bpy.context.window_manager.rigkit_flow
        setattr(settings, name, not getattr(settings, name))
        hud.tag_redraw()
    return run


def build(builder, context):
    settings = context.window_manager.rigkit_flow
    groups, count, _every, problem = picked(context)
    by = settings.frames
    builder.block("Stagger", 210.0)
    builder.pair("Selected", "%d parts, %d steps" % (count, len(groups)) if groups else "%d parts" % count if count != 1 else "1 part")
    builder.steppers([("flow:frames", "Each one", "%d %s" % (abs(by), "later" if by > 0 else "earlier"), _frames)])
    builder.switch("flow:loops", "It loops", settings.loops, _flip("loops"))
    builder.buttons([("flow:stagger", "Stagger them", ("op", "rig_kit.keys_stagger", {}),
                      {"style": "primary"} if groups else {"disabled": True})])
    can_close = RIGKIT_OT_keys_close_loop.poll(context)
    builder.block("Loop", 210.0)
    builder.switch("flow:through", "Keep moving through it", settings.through, _flip("through"))
    builder.buttons([("flow:close", "Close the loop", ("op", "rig_kit.keys_close_loop", {}), {} if can_close else {"disabled": True})])
    builder.block("Holds", 210.0)
    builder.steppers([("flow:drift", "Drift", "%d%%" % settings.drift, _more_drift)])
    builder.buttons([("flow:hold", "Keep holds alive", ("op", "rig_kit.keys_drift", {}), {} if RIGKIT_OT_keys_drift.poll(context) else {"disabled": True})])
    builder.note(problem + "." if problem and count > 1 else
                 "Arms, tails, capes: select the chain. Rocks: the active one goes first, the rest follow outwards.")


CLASSES = (RigKitFlow, RIGKIT_OT_keys_stagger, RIGKIT_OT_keys_close_loop, RIGKIT_OT_keys_drift)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rigkit_flow = bpy.props.PointerProperty(type=RigKitFlow)


def unregister():
    if hasattr(bpy.types.WindowManager, "rigkit_flow"):
        del bpy.types.WindowManager.rigkit_flow
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
