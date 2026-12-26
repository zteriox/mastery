# SPDX-License-Identifier: GPL-3.0-or-later
"""Layers (shares the Motion tile): work on top of an animation without touching it, and turn that down, off or away later
(zter, 2026-12-24).

What the rig plays is always plain keys on its own action, so every tool, the clips and the way to Studio see what you see.
A layer is two pictures of those keys, from before and after what you did on it: the difference, a bone at a time in the
bone's own space, is what goes on whatever is under it. As long as nothing under it changed and it is at 100%, that is
exactly the keys you made; otherwise the sum is keyed where either had a key, and in between only where that isn't enough.
You see everything up to the layer you are on, as that is what you edit.
"""
import hashlib
import json
import math

import numpy as np

import bpy

from . import controls, curves, dock_icons, drag, hud, keys, noise, pins, shared, switching
from .controls import rig_of

SAVED = "rigkit_layers"
HEAD = "rigkit_layers_head"      # the names alone, for the card
TURN, MOVE = 0.7, 0.01           # how far (degrees, studs) the keys of a sum may be off between them
_said = {"it": ""}


# ---------------------------------------------------------------- pictures of the keys

def _snap(obj):
    """Every curve of the rig as it is, and the channels that have none (None there: it has one)."""
    found = {"curves": {}, "still": {}}
    for fcurve in curves.fcurves(obj):
        if len(fcurve.keyframe_points):
            found["curves"]["%s|%d" % (fcurve.data_path, fcurve.array_index)] = [
                [round(row.frame, 4), row.value, list(row.handle_left), list(row.handle_right), list(row.handle_types), row.interpolation, row.easing]
                for row in keys._rows(fcurve)]
    for pose_bone in obj.pose.bones:
        for path in ("location", _turn_path(pose_bone), "scale"):
            full = pose_bone.path_from_id(path)
            values = [None if "%s|%d" % (full, index) in found["curves"] else round(value, 6) for index, value in enumerate(getattr(pose_bone, path))]
            if any(value is not None for value in values):
                found["still"][full] = values
    return json.loads(json.dumps(found))


def _turn_path(pose_bone):
    return {'QUATERNION': "rotation_quaternion", 'AXIS_ANGLE': "rotation_axis_angle"}.get(pose_bone.rotation_mode, "rotation_euler")


def _digest(snap):
    """Whether two pictures are the same, short."""
    def plain(value):
        if isinstance(value, float):
            return round(value, 5) + 0.0
        if isinstance(value, list):
            return [plain(item) for item in value]
        if isinstance(value, dict):
            return {key: plain(value[key]) for key in sorted(value)}
        return value
    return hashlib.md5(json.dumps(plain(snap)).encode()).hexdigest()


def _near(this, that):
    if isinstance(this, list) and isinstance(that, list):
        return len(this) == len(that) and all(_near(a, b) for a, b in zip(this, that))
    if this is None or that is None or isinstance(this, str) or isinstance(that, str):
        return this == that
    return abs(this - that) < 1e-4


def _only_changes(now, before):
    """The picture now, with whatever is only rounded differently from before exactly as it was before."""
    return {kind: {name: before[kind][name] if name in before[kind] and _near(found, before[kind][name]) else found
                   for name, found in now[kind].items()} for kind in ("curves", "still")}


@noise.quiet
def _write(obj, snap):
    """The rig's keys as in the picture, no more and no less."""
    bag, wanted = curves.channelbag(obj, create=True), snap["curves"]
    for fcurve in [fcurve for fcurve in bag.fcurves if "%s|%d" % (fcurve.data_path, fcurve.array_index) not in wanted]:
        bag.fcurves.remove(fcurve)
    now = {"%s|%d" % (fcurve.data_path, fcurve.array_index): fcurve for fcurve in bag.fcurves}
    made = [name for name in wanted if name not in now]
    for name in made:
        path, _, index = name.rpartition("|")
        fcurve = curves.ensure_fcurve(obj, path, int(index))
        bone = curves.bone_of(fcurve)
        if bone:
            fcurve.group = bag.groups.get(bone) or bag.groups.new(bone)
    now = {"%s|%d" % (fcurve.data_path, fcurve.array_index): fcurve for fcurve in bag.fcurves}
    for name, rows in wanted.items():
        keys._rewrite(now[name], [keys.KeyRow(*row) for row in rows])
    for pose_bone in obj.pose.bones:
        for path in ("location", _turn_path(pose_bone), "scale"):
            for index, value in enumerate(snap["still"].get(pose_bone.path_from_id(path), ())):
                if value is not None:
                    getattr(pose_bone, path)[index] = value
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    pins.forget(obj)   # the body went where these keys have it: nobody dragged it


# ---------------------------------------------------------------- the sum of a layer and what is under it

class _Reader:
    """The curves of a picture, to read on any frame."""
    def __init__(self, snap):
        self.snap, self.action = snap, bpy.data.actions.new("rigkit layer")

    def __enter__(self):
        slot = self.action.slots.new(id_type='OBJECT', name="it")
        self.bag = self.action.layers.new("it").strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
        return self

    def __exit__(self, *_):
        bpy.data.actions.remove(self.action)

    def values(self, path, size, frames):
        """(frames, size) or None if the picture knows nothing of it"""
        still, columns = self.snap["still"].get(path), []
        if still is None and not any("%s|%d" % (path, index) in self.snap["curves"] for index in range(size)):
            return None
        for index in range(size):
            rows = self.snap["curves"].get("%s|%d" % (path, index))
            if rows is None:
                default = still[index] if still is not None and still[index] is not None else 1.0 if path.endswith("scale") or path.endswith("quaternion") and index == 0 else 0.0
                columns.append(np.full(len(frames), default))
                continue
            fcurve = self.bag.fcurves.find(path, index=index)
            if fcurve is None:
                fcurve = self.bag.fcurves.new(path, index=index)
                keys._rewrite(fcurve, [keys.KeyRow(*row) for row in rows])
            columns.append(np.array([fcurve.evaluate(frame) for frame in frames]))
        return np.stack(columns, 1)


def _times(a, b):
    """Quaternion rows multiplied."""
    aw, ax, ay, az = a.T
    bw, bx, by, bz = b.T
    return np.stack([aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw], 1)


def _part(turns, amount):
    """This much of each turn, the short way."""
    turns = turns * np.where(turns[:, :1] < 0, -1.0, 1.0)
    length = np.linalg.norm(turns[:, 1:], axis=1)
    half = np.arctan2(length, turns[:, 0]) * amount
    axis = turns[:, 1:] / np.maximum(length, 1e-12)[:, None]
    return np.hstack([np.cos(half)[:, None], axis * np.sin(half)[:, None]])


def _unflipped(turns):
    turns = turns / np.linalg.norm(turns, axis=1)[:, None]
    signs = np.where((turns[1:] * turns[:-1]).sum(1) < 0, -1.0, 1.0)
    turns[1:] *= np.cumprod(signs)[:, None]
    return turns


def _as_turns(pose_bone, values):
    if pose_bone.rotation_mode == 'QUATERNION':
        return _unflipped(values.copy())
    from mathutils import Euler, Quaternion
    if pose_bone.rotation_mode == 'AXIS_ANGLE':
        return _unflipped(np.array([tuple(Quaternion(row[1:], row[0])) for row in values]))
    return _unflipped(np.array([tuple(Euler(row, pose_bone.rotation_mode).to_quaternion()) for row in values]))


def _as_channels(pose_bone, turns, start):
    from mathutils import Quaternion
    if pose_bone.rotation_mode == 'AXIS_ANGLE':
        rows = []
        for turn in turns:
            axis, angle = Quaternion(turn).to_axis_angle()
            rows.append((angle, *axis))
        return np.array(rows)
    return drag._in_channels(pose_bone, [Quaternion(turn) for turn in turns], start)


def _modes(snap):
    return {name: [[row[0], row[1]] for row in rows] for name, rows in snap["curves"].items() if name.startswith('["rk_')}


def _of_bone(snap, pose_bone):
    prefix = pose_bone.path_from_id("location")[:-len("location")]
    return {name: rows for name, rows in snap["curves"].items() if name.startswith(prefix)}, \
        {name: values for name, values in snap["still"].items() if name.startswith(prefix)}


def _sum(obj, below, under, over, amount):
    """The picture of `below` with the change from under to over on it, amount of it."""
    if not _modes(below) == _modes(under) == _modes(over):
        raise RuntimeError("The rig switched between FK and IK on a layer. Merge the layers, or switch it back")
    result = {"curves": dict(below["curves"]), "still": dict(below["still"])}
    for name in set(under["curves"]) | set(over["curves"]):   # what isn't a bone's place, turn or size goes as a whole
        if name.rpartition(".")[2].partition("|")[0] not in PATHS and under["curves"].get(name) != over["curves"].get(name):
            if name in over["curves"]:
                result["curves"][name] = over["curves"][name]
            else:
                result["curves"].pop(name, None)
    stud_size = controls.stud(obj)
    with _Reader(below) as low, _Reader(under) as was, _Reader(over) as now:
        for pose_bone in obj.pose.bones:
            before, after = _of_bone(under, pose_bone), _of_bone(over, pose_bone)
            if before == after:
                continue
            here = _of_bone(below, pose_bone)
            if here == before and amount == 1.0:
                for kind, (kept, new) in (("curves", (here[0], after[0])), ("still", (here[1], after[1]))):
                    for name in kept:
                        result[kind].pop(name, None)
                    result[kind].update(new)
                continue
            _sum_bone(pose_bone, low, was, now, [here, before, after], amount, result, stud_size)
    return result


PATHS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")


def _sum_bone(pose_bone, low, was, now, found, amount, result, stud_size):
    turn_path = _turn_path(pose_bone)
    for path, size in (("location", 3), (turn_path, 4 if turn_path != "rotation_euler" else 3), ("scale", 3)):
        full = pose_bone.path_from_id(path)
        names = ["%s|%d" % (full, index) for index in range(size)]
        if all(before.get(name) == after.get(name) for before, after in zip(found[1], found[2]) for name in (*names, full)):
            continue
        frames = sorted({int(round(row[0])) for curved, _still in found for name in names for row in curved.get(name, ())})
        first, last = (frames[0], frames[-1]) if frames else (0, 0)
        span = range(first, last + 1)
        below, under, over = (reader.values(full, size, span) for reader in (low, was, now))
        if over is None or under is None or below is None:   # the bone turns in another way than it did on this layer
            continue
        if path == turn_path:
            base, start, end = (_as_turns(pose_bone, values) for values in (below, under, over))
            summed = _unflipped(_times(base, _part(_times(start * np.array((1.0, -1.0, -1.0, -1.0)), end), amount)))
            rows, close = _as_channels(pose_bone, summed, below[0]), TURN
        else:
            summed = rows = below + (over - under) * amount
            close = MOVE * (stud_size if path == "location" else 1.0)
        if not frames:
            result["still"][full] = [float(value) for value in rows[0]]
            continue
        slopes, frames = _slopes_at(rows, [frame - first for frame in frames]), [frame - first for frame in frames]
        frames = _enough(rows, slopes, frames, path == turn_path, turn_path, close)
        result["still"].pop(full, None)
        for index, name in enumerate(names):
            result["curves"][name] = [list(row) for row in _key_rows(rows[:, index], slopes[:, index], frames, first)]


def _slopes_at(rows, frames):
    """How fast each channel goes on every frame; flat where it stands still on one side, so a hold stays a hold."""
    slopes = drag._slopes(rows)
    for frame in frames[1:-1]:
        before, after = rows[frame] - rows[frame - 1], rows[frame + 1] - rows[frame]
        slopes[frame] = np.where((np.abs(before) < 1e-6) | (np.abs(after) < 1e-6), 0.0, slopes[frame])
    return slopes


def _enough(rows, slopes, frames, turns, turn_path, close):
    """These frames, and those in between where the keys alone would be further off than close."""
    scale = math.degrees(1.0) * (2.0 if turn_path == "rotation_quaternion" else 1.0) if turns else 1.0
    wanted, todo = {*frames}, list(zip(frames, frames[1:]))
    while todo:
        first, last = todo.pop()
        if last - first < 2:
            continue
        off = np.linalg.norm(drag._between(rows, slopes, first, last) - rows[first:last + 1], axis=1) * scale / close
        at = first + int(np.argmax(off))
        if off[at - first] > 1.0:   # (the ends are right, so it is never one of those)
            wanted.add(at)
            todo += [(first, at), (at, last)]
    return sorted(wanted)


def _key_rows(values, slopes, frames, first):
    for place, frame in enumerate(frames):
        before = (frame - frames[place - 1]) / 3 if place else 1.0
        after = (frames[place + 1] - frame) / 3 if place + 1 < len(frames) else 1.0
        x, y, slope = float(first + frame), float(values[frame]), float(slopes[frame])
        yield (x, y, [x - before, y - slope * before], [x + after, y + slope * after], ['FREE', 'FREE'], 'BEZIER', 'AUTO')


# ---------------------------------------------------------------- the stack

def _name(obj, kind):
    return "%s_%d" % (kind, obj.animation_data.action_slot.handle)


def _load(obj):
    if curves.channelbag(obj) is None:
        return None
    try:
        return json.loads(obj.animation_data.action.get(_name(obj, SAVED), "null"))
    except ValueError:
        return None


def _store(obj, data):
    action = obj.animation_data.action
    if data is None or not data["layers"]:
        for kind in (SAVED, HEAD):
            if _name(obj, kind) in action:
                del action[_name(obj, kind)]
        return
    action[_name(obj, SAVED)] = json.dumps(data)
    action[_name(obj, HEAD)] = json.dumps({"at": data["at"], "layers": [[layer["name"], layer["amount"], layer["hidden"]] for layer in data["layers"]]})


def head(obj):
    """{"at": the layer you are on (0: what is under them all), "layers": [[name, amount, hidden]]} for the card, or None"""
    if obj is None or curves.channelbag(obj) is None:
        return None
    text = obj.animation_data.action.get(_name(obj, HEAD))
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _result(obj, data, count):
    """The picture with the first count layers on."""
    shown = data["base"]
    for layer in data["layers"][:count]:
        if layer["hidden"] or not layer["amount"]:
            continue
        if layer["amount"] == 1.0 and _digest(shown) == _digest(layer["under"]):
            shown = layer["over"]
        else:
            shown = _sum(obj, shown, layer["under"], layer["over"], layer["amount"])
    return shown


def _commit(obj, data):
    """What you changed since the last press belongs to the layer you are on."""
    now = _snap(obj)
    if _digest(now) == data["shown"]:
        return
    now = _only_changes(now, _result(obj, data, data["at"]))
    if data["at"] == 0:
        data["base"] = now
        return
    layer, under = data["layers"][data["at"] - 1], _result(obj, data, data["at"] - 1)
    if layer["hidden"] or not layer["amount"]:   # what you see hasn't got the layer in it: what you did goes on top of what it had
        now = _only_changes(now, under)
        if _digest(now) != _digest(under):
            layer["over"], layer["amount"], layer["hidden"] = _sum(obj, layer["over"], under, now, 1.0), layer["amount"] or 1.0, False
        return
    layer["under"], layer["over"], layer["amount"], layer["hidden"] = under, _only_changes(now, under), 1.0, False


def _show(obj, data, at):
    _write(obj, _result(obj, data, at))
    data["at"], data["shown"] = at, _digest(_snap(obj))


def _open(obj):
    data = _load(obj)
    if data is None:
        raise RuntimeError("There are no layers yet")
    _smooth(obj)
    _commit(obj, data)
    return data


def _smooth(obj):
    if keys.is_stepped(obj):
        raise RuntimeError("Go back to smooth first: stepped keys are made from your smooth ones")


def add(obj, name=""):
    if not curves.bone_fcurves(obj):
        raise RuntimeError("Animate the rig first: a layer goes on top of that")
    _smooth(obj)
    data = _load(obj)
    if data is None:
        now = _snap(obj)
        data = {"layers": [], "at": 0, "base": now, "shown": _digest(now)}
    else:
        _commit(obj, data)
        if data["at"] != len(data["layers"]):
            _show(obj, data, len(data["layers"]))
    under = _result(obj, data, len(data["layers"]))
    data["layers"].append({"name": name or "Layer %d" % (len(data["layers"]) + 1), "amount": 1.0, "hidden": False, "under": under, "over": under})
    data["at"], data["shown"] = len(data["layers"]), _digest(_snap(obj))
    _store(obj, data)


def go_to(obj, at):
    data = _open(obj)
    _show(obj, data, max(0, min(at, len(data["layers"]))))
    _store(obj, data)


def set_amount(obj, at, amount):
    data = _open(obj)
    data["layers"][at - 1]["amount"] = round(amount, 2)
    _show(obj, data, data["at"])
    _store(obj, data)


def set_hidden(obj, at, hidden):
    data = _open(obj)
    data["layers"][at - 1]["hidden"] = hidden
    _show(obj, data, data["at"])
    _store(obj, data)


def delete(obj, at):
    data = _open(obj)
    del data["layers"][at - 1]
    _show(obj, data, min(len(data["layers"]), at if at <= len(data["layers"]) else at - 1))
    _store(obj, data)


def merge(obj, at):
    """A layer into what is under it, as it is shown."""
    data = _load(obj)
    if data is None:
        raise RuntimeError("There are no layers yet")
    _smooth(obj)
    if len(data["layers"]) == 1 and data["at"] == 1:   # what you see is what it becomes, whatever was done to it
        _store(obj, None)
        return
    _commit(obj, data)
    result = _result(obj, data, at)
    if at == 1:
        data["base"] = result
    else:
        below = data["layers"][at - 2]
        below["under"], below["over"], below["amount"], below["hidden"] = _result(obj, data, at - 2), result, 1.0, False
    del data["layers"][at - 1]
    _show(obj, data, len(data["layers"]))
    _store(obj, data)


def untouched():
    """The rigs that show what their layers gave them, with nothing done since (keys.change_fps)."""
    return [obj for obj in bpy.data.objects if obj.type == 'ARMATURE' and head(obj) and _digest(_snap(obj)) == _load(obj)["shown"]]


def shown_again(rigs):
    for obj in rigs:
        data = _load(obj)
        data["shown"] = _digest(_snap(obj))
        _store(obj, data)


def forget_bones(action, names):
    """These bones are gone: out of the pictures too."""
    gone = tuple('pose.bones["%s"]' % name for name in names)
    for name in [name for name in action.keys() if name.startswith(SAVED + "_") and not name.startswith(HEAD)]:
        data = json.loads(action[name])
        for snap in [data["base"]] + [layer[side] for layer in data["layers"] for side in ("under", "over")]:
            for kind in ("curves", "still"):
                snap[kind] = {path: found for path, found in snap[kind].items() if not path.startswith(gone)}
        action[name] = json.dumps(data)


def change_fps(action, scaled, ratio):
    """Another frame rate: the pictures too (keys.change_fps)."""
    for name in [name for name in action.keys() if name.startswith(SAVED + "_") and not name.startswith(HEAD)]:
        data = json.loads(action[name])
        for snap in [data["base"]] + [layer[side] for layer in data["layers"] for side in ("under", "over")]:
            for rows in snap["curves"].values():
                frames = [scaled(row[0]) for row in rows]
                if len({round(frame) for frame in frames}) == len(frames):
                    frames = [float(round(frame)) for frame in frames]
                for row, frame in zip(rows, frames):
                    for side in (2, 3):
                        row[side][0] = frame + (row[side][0] - row[0]) * ratio
                    row[0] = frame
        data["shown"] = ""
        action[name] = json.dumps(data)


# ---------------------------------------------------------------- buttons

class _LayerOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and controls.posed_by(obj) in (None, obj)

    def execute(self, context):
        obj = rig_of(context)
        shared.begin_bake()
        try:
            said = self.go(context, obj)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        finally:
            shared.end_bake()
        if said:
            self.report({'INFO'}, said)
        hud.tag_redraw()
        return {'FINISHED'}


class RIGKIT_OT_layer_add(_LayerOp, bpy.types.Operator):
    """A new layer on top. What you key now goes on it, and what is under it stays as it is"""
    bl_idname = "rig_kit.layer_add"
    bl_label = "Add Layer"

    name: bpy.props.StringProperty(name="Name", options={'SKIP_SAVE'})

    def invoke(self, context, event):
        now = head(rig_of(context))
        self.name = self.name or "Layer %d" % (len(now["layers"]) + 1 if now else 1)
        return context.window_manager.invoke_props_dialog(self, width=260)

    def go(self, context, obj):
        add(obj, self.name.strip())
        return "You are on it: animate as usual"


class RIGKIT_OT_layer_go(_LayerOp, bpy.types.Operator):
    """Edit this one. You see it with everything under it"""
    bl_idname = "rig_kit.layer_go"
    bl_label = "Edit Layer"

    at: bpy.props.IntProperty(options={'SKIP_SAVE'})

    def go(self, context, obj):
        go_to(obj, self.at)


class RIGKIT_OT_layer_eye(_LayerOp, bpy.types.Operator):
    """This layer on or off"""
    bl_idname = "rig_kit.layer_eye"
    bl_label = "Show Layer"

    at: bpy.props.IntProperty(options={'SKIP_SAVE'})

    def go(self, context, obj):
        set_hidden(obj, self.at, not head(obj)["layers"][self.at - 1][2])


class RIGKIT_OT_layer_delete(_LayerOp, bpy.types.Operator):
    """Take this layer away, with everything done on it"""
    bl_idname = "rig_kit.layer_delete"
    bl_label = "Delete Layer"

    def go(self, context, obj):
        now = head(obj)
        if not now or not now["at"]:
            raise RuntimeError("Click a layer first")
        delete(obj, now["at"])
        return "The layer is gone"


class RIGKIT_OT_layer_merge(_LayerOp, bpy.types.Operator):
    """Put this layer into the one under it, for good"""
    bl_idname = "rig_kit.layer_merge"
    bl_label = "Merge Layer Down"

    def go(self, context, obj):
        now = head(obj)
        if not now or not now["at"]:
            raise RuntimeError("Click a layer first")
        merge(obj, now["at"])
        return "Merged with what was under it"


def _strength(step):
    obj = rig_of(bpy.context)
    now = head(obj)
    if not now or not now["at"]:
        return
    amount = max(0.0, min(2.0, round(now["layers"][now["at"] - 1][1] + step * 0.05, 2)))
    shared.begin_bake()
    try:
        set_amount(obj, now["at"], amount)
        _said["it"] = ""
        shared.undo_later("Layer strength")
    except RuntimeError as error:
        _said["it"] = str(error)
    finally:
        shared.end_bake()
    hud.tag_redraw()


def _scroll(step):
    _view["offset"] = max(0, _view["offset"] + step)
    hud.tag_redraw()


_view = {"offset": 0}


def build(builder, context):
    obj = rig_of(context)
    if not RIGKIT_OT_layer_add.poll(context):
        builder.text("Select a rig to work in layers." if obj is None else "Another rig moves this one. Select that one.", color="text")
        return
    now = head(obj)
    at, layers = (now["at"], now["layers"]) if now else (0, [])
    rows = [{"text": name, "note": "" if amount == 1.0 else "%d%%" % round(amount * 100), "on": at == i + 1, "muted": hidden or i + 1 > at,
             "pick": ("op", "rig_kit.layer_go", {"at": i + 1}), "eye": not hidden, "eye_action": ("op", "rig_kit.layer_eye", {"at": i + 1})}
            for i, (name, amount, hidden) in enumerate(layers)][::-1]
    if layers:
        rows.append({"text": "Animation", "on": at == 0, "pick": ("op", "rig_kit.layer_go", {"at": 0})})
    builder.listing("Layers · %d" % len(layers), "layer", rows, 230.0, _view["offset"], _scroll, cols=1,
                    empty="Put a sway, a shake or a fix on top of this animation, and turn it down or off later.")
    on = {} if layers and at else {"disabled": True}
    builder.block("This layer", 210.0)
    builder.steppers([("layer:amount", "Strength", "%d%%" % round(layers[at - 1][1] * 100) if at else "–", _strength)])
    builder.buttons([("layer:merge", "Merge down", ("op", "rig_kit.layer_merge", {}), on), ("layer:delete", "Delete", ("op", "rig_kit.layer_delete", {}), on)], cols=2)
    can_add = bool(curves.bone_fcurves(obj))
    builder.buttons([("layer:add", "Add a layer", ("op", "rig_kit.layer_add", {}), {"disabled": True} if not can_add else {} if layers else {"style": "primary"})])
    builder.note(_said["it"] or ("Animate the rig first: a layer goes on top of that." if not can_add else
                 "" if not layers else
                 "You see and send only what is up to here. Click the top layer for all of it." if at < len(layers) else
                 "What you key now goes on %s. Its strength works on all of it." % layers[at - 1][0]))


CLASSES = (RIGKIT_OT_layer_add, RIGKIT_OT_layer_go, RIGKIT_OT_layer_eye, RIGKIT_OT_layer_delete, RIGKIT_OT_layer_merge)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hud.add_panel("layers", "Layers", "Layers", dock_icons.ONION, build, order=61)


def unregister():
    hud.remove_panel("layers")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
