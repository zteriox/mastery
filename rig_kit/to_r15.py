# SPDX-License-Identifier: GPL-3.0-or-later
"""An R6 animation on an R15 rig, looking the same.

Copying the turns isn't enough: an R15's shoulders sit 0.3 studs higher than an R6's and its hips half a stud further in,
so hands and feet would end up elsewhere. A plain R15 is built out of the same boxes, though: its upper arm, forearm and
hand together are the R6 arm. So each R15 limb is moved as one piece to where the R6 limb is, elbows and knees straight.

Everything is worked out in the room of a plain rig, in studs (rest.json): the R6's parts are read off the rig as it plays
(FK, IK or somebody's own controls, it doesn't matter), and the R15 may be bigger or built otherwise: its limbs then hang
where its own joints are and leave them as far as the R6's leave theirs.
"""
import json
import math
import os

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import body, controls, curves, matching, noise, shared, switching
from .controls import rig_of
from .rig_names import ring_name

GOES = {"Torso": "LowerTorso", "Head": "Head", "Left Arm": "LeftUpperArm", "Right Arm": "RightUpperArm",
        "Left Leg": "LeftUpperLeg", "Right Leg": "RightUpperLeg"}
HOLDS = {"Torso": "UpperTorso", "Head": "Head", "Left Arm": "LeftHand", "Right Arm": "RightHand", "Left Leg": "LeftFoot", "Right Leg": "RightFoot"}
MIDDLES = {"Torso": (0, 0, 3), "Head": (0, 0, 4.5), "Left Arm": (-1.5, 0, 3), "Right Arm": (1.5, 0, 3), "Left Leg": (-0.5, 0, 1), "Right Leg": (0.5, 0, 1)}
PARTS = ("UpperTorso", "LowerTorso", "Head", *(side + part for side in ("Left", "Right") for part in ("UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot")))
EXACT = 0.5   # of a switch's tolerances: 0.004 studs, a quarter of a degree between the keys
_plain = {}


def _joints():
    """Where a plain R15's joints are, in studs."""
    if not _plain:
        with open(os.path.join(os.path.dirname(__file__), "rigs", "rest.json"), encoding="utf-8") as file:
            _plain.update({name: Vector((matrix[3], matrix[7], matrix[11])) for name, (_, matrix) in json.load(file)["R15"].items()})
    return _plain


def is_r15(obj):
    return obj is not None and obj.type == 'ARMATURE' and controls.kind_of(obj) == "R15" and all(name in obj.pose.bones for name in GOES.values())


def _axes(up, front):
    return Matrix((front.cross(up), front, up)).transposed()


def _room_of_r6(obj):
    """What takes a plain R6's room (studs) to this rig's armature space."""
    middle, up, front = controls.part_frame(obj, "Torso")
    return Matrix.LocRotScale(middle, _axes(up, front), Vector([controls.stud(obj)] * 3)) @ Matrix.Translation(-Vector(MIDDLES["Torso"]))


def _room_of_r15(obj):
    _, up, front = controls.part_frame(obj, "UpperTorso")
    size = controls.stud(obj)
    size = 1.0 if abs(size - 1.0) < 0.01 else size   # (a plain one measures 0.997)
    return Matrix.LocRotScale(obj.data.bones["LowerTorso"].head_local, _axes(up, front), Vector([size] * 3)) @ Matrix.Translation(-_joints()["LowerTorso"])


# ---------------------------------------------------------------- reading the R6

def actions_of(obj, parts=None):
    """[(action, slot handle)] of the animations made for this rig (that move these bones): the open one first. All R6 rigs
    have the same bones, so one that another character plays, has in its NLA, or that carries its name isn't counted."""
    from .rigs import lead_of
    anim = obj.animation_data
    mine = (anim.action, anim.action_slot_handle) if anim is not None and curves.channelbag(obj) is not None else None
    others = [other for other in bpy.data.objects if other != obj and other.animation_data]
    used = {other.animation_data.action for other in others}
    used |= {strip.action for other in others for track in other.animation_data.nla_tracks for strip in track.strips}
    names = {other.name for other in bpy.data.objects if other != obj and other.type == 'ARMATURE' and lead_of(other) != obj}
    parts = parts or {name for part in GOES for name in (part, ring_name(part))} & set(obj.data.bones.keys())
    found = [mine] if mine is not None else []
    for action in bpy.data.actions:
        if action.library is None and action not in used:
            called = {slot.handle: slot.name_display for slot in action.slots}
            for bag in switching._bags(action):
                if (action, bag.slot_handle) != mine and called.get(bag.slot_handle) not in names and any(curves.bone_of(fcurve) in parts for fcurve in bag.fcurves):
                    found.append((action, bag.slot_handle))
    return found


def _strips(obj):
    """The range the NLA plays, or None."""
    anim = obj.animation_data
    if anim is None or not anim.use_nla:
        return None
    strips = [strip for track in anim.nla_tracks if not track.mute for strip in track.strips if not strip.mute]
    return (min(strip.frame_start for strip in strips), max(strip.frame_end for strip in strips)) if strips else None


CHANNELS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")
RESTS = ((0, 0, 0), (1, 0, 0, 0), (0, 0, 0), (0, 0, 1, 0), (1, 1, 1))


def _held(obj):
    """What every bone's channels say now."""
    return {bone.name: [tuple(getattr(bone, path)) for path in CHANNELS] for bone in obj.pose.bones}


def _hold(obj, held, rest=()):
    """Those back on the bones; rest: bones that go to rest instead."""
    for name, values in held.items():
        for path, value in zip(CHANNELS, RESTS if name in rest else values):
            setattr(obj.pose.bones[name], path, value)


def _keyed(obj, part):
    """The frames a part has keys on, whatever poses it (its ring, its IK controls, or somebody's own: then the rig's)."""
    bag = curves.channelbag(obj)
    if bag is None:
        return []
    names = {part, ring_name(part)}
    for tag, limb in switching.limbs_of(obj).items():
        if part in limb:
            names |= {name for ik in (True, False) for name in switching.controls_for(obj, tag, ik)}
    own = switching._frames_of(bag, names)
    copies = any(not constraint.mute and constraint.influence > 0 for constraint in obj.pose.bones[part].constraints)
    return own or (curves.keyed_frames(curves.bone_fcurves(obj)) if copies else [])


def _moves(obj, frames):
    """{frame: {part: how it is moved from a plain R6's stance, in studs; "room": where the rig itself is}}"""
    to_box, stud_size = body.boxes(obj)
    room = _room_of_r6(obj)
    room = Matrix.LocRotScale(room.translation / stud_size, room.to_quaternion(), None).inverted()
    still = {part: Matrix.Translation(-Vector(middle)) for part, middle in MIDDLES.items()}
    out = {}
    for frame in frames:
        if frame is not None:
            bpy.context.scene.frame_set(frame)
        now = body.now(obj, (to_box, stud_size))
        out[frame] = {part: room @ Matrix(now[part].tolist()) @ still[part] for part in GOES}
        out[frame]["room"] = obj.matrix_world.copy()
    return out


# ---------------------------------------------------------------- posing the R15

class _Body:
    """An R15 at rest, and the pose of its bones for the R6's."""
    def __init__(self, obj, closed):
        self.obj, self.closed, self.room = obj, closed, _room_of_r15(obj)
        self.free = obj.get("rk_unparent", 0.0) > 0.5   # Mastery's leg controls ignore the torso
        self.turn = self.room.to_quaternion()
        back = self.room.inverted()
        bones = obj.data.bones
        self.rest = {name: bones[name].matrix_local.copy() for name in GOES.values()}
        self.joint = {name: back @ bones[name].head_local for name in GOES.values()}
        rig, up = matching._of_rig(obj), matching._upright(obj).to_quaternion()
        self.straight = {}   # one that rests with its arms out hangs them first
        for part, name in GOES.items():
            swing = Quaternion()
            if part.endswith(("Arm", "Leg")) and name in rig.rest:
                way = matching._limb_way(rig, name, ("upperarm" if part.endswith("Arm") else "upperleg", "L" if part.startswith("Left") else "R"))
                swing = up.inverted() @ matching._swing(way, matching.DOWN) @ up
            self.straight[name] = swing @ self.rest[name].to_quaternion()

    def bases(self, moves):
        """{bone: its channels as a matrix, or those of its FK control}"""
        plain, torso = _joints(), moves["Torso"]
        hips = torso @ plain["LowerTorso"]
        turned, out = torso.to_quaternion(), {}
        carried = None
        for part, name in GOES.items():
            if name == "LowerTorso":
                at = hips
            else:
                at = hips + turned @ (self.joint[name] - self.joint["LowerTorso"])
                if not self.closed:
                    at = at + moves[part] @ plain[name] - torso @ plain[name]
            turn = self.turn @ moves[part].to_quaternion() @ self.turn.inverted() @ self.straight[name]
            want = Matrix.LocRotScale(self.room @ at, turn, None)
            if name == "LowerTorso":
                carried = want @ self.rest[name].inverted()
            bone = self.obj.data.bones[switching.fk_name(self.obj, name)]
            above = self.obj.data.bones[name].parent_recursive
            hangs = any(each.name == "LowerTorso" for each in above) and not (self.free and part.endswith("Leg"))
            by = carried if hangs else Matrix()
            parents = {"parent_matrix": by @ bone.parent.matrix_local, "parent_matrix_local": bone.parent.matrix_local} if bone.parent is not None else {}
            if bone.parent is None:   # a leg's control: a constraint carries it
                want = by.inverted() @ want
            out[name] = bone.convert_local_to_pose(want, bone.matrix_local, invert=True, **parents)
        return out


def _write(target, figure, moves, keyed):
    """Keys for the open action of the R15: on the frames the R6 has them, and more only where the way between would differ."""
    frames, pose_bones = sorted(moves), {name: target.pose.bones[switching.fk_name(target, name)] for name in GOES.values()}
    rows = {name: [] for name in pose_bones}
    for frame in frames:
        bases = figure.bases(moves[frame])
        for name, pose_bone in pose_bones.items():
            rows[name].append(switching._values(pose_bone, bases[name], rows[name][-1] if rows[name] else None))
    stud_size = controls.stud(target)
    bag = curves.channelbag(target, create=True)
    for part, name in GOES.items():
        pose_bone, columns = pose_bones[name], list(zip(*rows[name]))
        switching._key(target, [pose_bone], {pose_bone.name: columns}, frames, set(keyed[part]), stud_size, EXACT)
        for number, (path, index) in enumerate(switching._channels(pose_bone)):
            if number < 3 and max(abs(value) for column in columns[:3] for value in column) < 1e-4 * stud_size:
                bag.fcurves.remove(bag.fcurves.find(pose_bone.path_from_id(path), index=index))   # it stays on its joint
                pose_bone.location = (0, 0, 0)


def _straighten(target, frame=None):
    """An R15 that was animated before: its waist, elbows, knees, hands and feet at rest, keyed there once (frame), so a
    bend of its other animation can't stay in this one."""
    for name in PARTS:
        pose_bone = target.pose.bones.get(switching.fk_name(target, name))
        if pose_bone is None or name in GOES.values():
            continue
        pose_bone.location, pose_bone.scale = (0, 0, 0), (1, 1, 1)
        switching._apply(target, {pose_bone.name: Matrix()})
        for path, index in switching._channels(pose_bone) if frame is not None else ():
            fcurve = curves.ensure_fcurve(target, pose_bone.path_from_id(path), index, pose_bone.name)
            fcurve.keyframe_points.insert(frame, getattr(pose_bone, path)[index])
            fcurve.update()


def _ride(target, moves, across, hold):
    """Keys on the rig itself, for an R6 that a constraint carries or whose body isn't where a plain one's is."""
    frames = sorted(moves)
    bag, size, rows = curves.channelbag(target, create=True), controls.stud(target) * target.matrix_world.median_scale, []
    for frame in frames:
        location, turn, _ = (moves[frame]["room"] @ across).decompose()
        if rows and sum(a * b for a, b in zip(turn, rows[-1][3:])) < 0:
            turn.negate()
        rows.append((*location, *turn))
    columns, loose = list(zip(*rows)), [switching.TOL_LOC * 2 * size] * 3 + [switching.TOL_ROT * 2] * 4
    knots = switching.fit(columns, loose, [frame - frames[0] for frame in hold if frames[0] <= frame <= frames[-1]])
    for number, column in enumerate(columns):
        path, index = ("location", number) if number < 3 else ("rotation_quaternion", number - 3)
        switching.write(bag.fcurves.new(path, index=index), frames[0], column, knots, loose[number])


# ---------------------------------------------------------------- what it holds

def _props(obj):
    """{weapon bone: the part it hangs on}"""
    return {bone.name: bone.parent.name for bone in obj.data.bones if bone.get("rigkit_prop") and bone.parent is not None and bone.parent.name in HOLDS}


def _hand_over(obj, target, figure, props):
    """The weapon bones, in the same place on the R15's hand."""
    new = {name: part for name, part in props.items() if name not in target.data.bones}
    if not new:
        return
    across = figure.room @ _room_of_r6(obj).inverted()
    made = {name: (across @ obj.data.bones[name].head_local, across @ obj.data.bones[name].tail_local,
                   across.to_quaternion() @ (obj.data.bones[name].matrix_local.to_3x3() @ Vector((0, 0, 1)))) for name in new}
    controls.set_mode(target, 'EDIT')
    for name, part in new.items():
        bone = target.data.edit_bones.new(name)
        bone.head, bone.tail = made[name][:2]
        bone.align_roll(made[name][2])
        bone.parent, bone.use_deform = target.data.edit_bones[HOLDS[part]], False
        bone["rigkit_prop"] = 1
    controls.set_mode(target, 'POSE')
    for name in new:
        theirs, mine = obj.pose.bones[name], target.pose.bones[name]
        mine.rotation_mode, mine.custom_shape = theirs.rotation_mode, theirs.custom_shape
        mine.custom_shape_scale_xyz = theirs.custom_shape_scale_xyz
        for path in ("rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale"):
            setattr(mine, path, getattr(theirs, path))
        mine.location = theirs.location * across.median_scale


def _copy_curve(fcurve, bag, scale=1.0, group=None):
    new = bag.fcurves.new(fcurve.data_path, index=fcurve.array_index)
    new.extrapolation = fcurve.extrapolation
    if group:
        new.group = bag.groups.get(group) or bag.groups.new(group)
    new.keyframe_points.add(len(fcurve.keyframe_points))
    for key, was in zip(new.keyframe_points, fcurve.keyframe_points):
        key.co = (was.co.x, was.co.y * scale)
        key.interpolation, key.easing, key.back, key.amplitude, key.period = was.interpolation, was.easing, was.back, was.amplitude, was.period
        key.handle_left_type, key.handle_right_type = was.handle_left_type, was.handle_right_type
        key.handle_left, key.handle_right = (was.handle_left.x, was.handle_left.y * scale), (was.handle_right.x, was.handle_right.y * scale)
    new.update()


# ---------------------------------------------------------------- the whole of it

@noise.quiet
def convert(obj, target=None, everything=False, closed=False):
    """Put the R6 rig's animation (everything: each one made for it) on an R15: target, or a new one in the same place.
    closed: arms and legs stay on their joints, and only turn as the R6's do. The R6 and its animation stay as they are.
    -> (the R15, [its new actions])"""
    scene, now = bpy.context.scene, bpy.context.scene.frame_current
    if not body.is_r6(obj):
        raise RuntimeError("That isn't an R6 rig")
    if target is not None and (not is_r15(target) or controls.posed_by(target) is not None):
        raise RuntimeError("%s can't take it: pick a plain R15, or one with Mastery's controls" % target.name)
    for rig in (obj, target):
        if rig is not None and rig.animation_data is not None and rig.animation_data.use_tweak_mode:
            raise RuntimeError("%s is in the NLA's tweak mode. Leave it first (Tab in the NLA editor)" % rig.name)
    before = {kind: set(getattr(bpy.data, kind)) for kind in ("objects", "actions", "collections")}
    was_open = (target.animation_data.action, target.animation_data.action_slot_handle) if target is not None and target.animation_data is not None else None
    read, standing = _read(obj, everything)
    try:
        return _make(obj, target, read, standing, closed)
    except Exception:   # nothing half done stays
        if target is not None and target.animation_data is not None:
            target.animation_data.action = was_open[0] if was_open is not None else None
            if was_open is not None and was_open[0] is not None:
                target.animation_data.action_slot_handle = was_open[1]
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for kind in ("objects", "collections", "actions"):
            for new in set(getattr(bpy.data, kind)) - before[kind]:
                getattr(bpy.data, kind).remove(new)
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        raise
    finally:
        scene.frame_set(now)
        bpy.context.view_layer.update()


def _read(obj, everything):
    """-> ([(action, slot, moves, the frames each part is keyed on, those of the rig itself)], how it stands now)"""
    scene, now, anim = bpy.context.scene, bpy.context.scene.frame_current, obj.animation_data
    todo, strips = actions_of(obj), _strips(obj)
    if curves.channelbag(obj) is None and strips is not None:   # what its NLA plays
        todo = [(None, None)] + (todo if everything else [])
    elif not everything:
        todo = todo[:1] if curves.channelbag(obj) is not None else []
    standing, read = _moves(obj, [None])[None], []
    if not todo:
        return read, standing
    open_one, modes, held = (anim.action, anim.action_slot_handle), {prop: obj[prop] for prop in switching.mode_props(obj)}, _held(obj)
    bones = {action: {curves.bone_of(fcurve) for bag in switching._bags(action) if bag.slot_handle == slot for fcurve in bag.fcurves}
             for action, slot in todo if action is not None}
    moved = set().union(*bones.values()) if bones else set()
    with shared.alone(obj):
        try:
            for action, slot in todo:
                for prop, value in modes.items():
                    obj[prop] = value
                # what this one has no keys for isn't left over from another: as it is now for the open one, else at rest
                _hold(obj, held, () if action in (open_one[0], None) else moved - bones[action])
                if action is not None:
                    anim.action, anim.action_slot_handle = action, slot
                span = curves.key_range(curves.fcurves(obj)) if action is not None else strips
                if span is None:
                    continue
                frames = range(math.floor(span[0]), max(math.ceil(span[1]), math.floor(span[0]) + 1) + 1)
                moves = _moves(obj, frames)
                read.append((action, slot, moves, {part: _keyed(obj, part) for part in GOES},
                             curves.keyed_frames([fcurve for fcurve in curves.fcurves(obj) if _is_place(fcurve)])))
        finally:
            anim.action = open_one[0]
            if open_one[0] is not None:
                anim.action_slot_handle = open_one[1]
            for prop, value in modes.items():
                obj[prop] = value
            _hold(obj, held)
            scene.frame_set(now)
    scene.frame_set(now)
    return read, standing


def _is_place(fcurve):
    """Whether a curve moves the rig itself."""
    return fcurve.data_path in CHANNELS


def _make(obj, target, read, standing, closed):
    fresh, same, across = target is None, False, Matrix()
    if fresh:
        bpy.ops.rig_kit.new_rig(kind='R15')
        target = bpy.context.view_layer.objects.active
        if not is_r15(target):
            raise RuntimeError("The R15 rig did not import; see the system console")
        target.name = obj.name + " R15"
        for pose_bone in target.pose.bones:
            pose_bone.rotation_mode = 'QUATERNION'
        bpy.context.view_layer.update()
        across = _room_of_r6(obj) @ _room_of_r15(target).inverted()
        carried = any(not constraint.mute and constraint.influence > 0 for constraint in obj.constraints)
        same = not carried and max(abs(a - b) for row, other in zip(across, Matrix()) for a, b in zip(row, other)) < 1e-4
        # the rig itself moves: with the R6's own keys where they fit, else worked out frame by frame, free of a parent
        rides = not same and (carried or any(keys for _, _, _, _, keys in read))
        if not rides:
            target.parent, target.parent_type, target.parent_bone = obj.parent, obj.parent_type, obj.parent_bone
            target.matrix_parent_inverse = obj.matrix_parent_inverse
        if same:
            target.rotation_mode, target.matrix_basis = obj.rotation_mode, obj.matrix_basis
        else:
            bpy.context.view_layer.update()
            target.matrix_world = standing["room"] @ across
            if rides:
                target.rotation_mode = 'QUATERNION'
        if controls.has_controls(obj) or controls.own_controls(obj):
            controls.build(target)
    controls.set_mode(target, 'POSE')
    if controls.has_controls(target):
        if target.animation_data is not None and target.animation_data.action is not None:
            switching.stamp(target)   # its old animations were made in the mode it is in now
        for prop in switching.mode_props(target):
            if prop != "rk_unparent":
                target[prop] = 0.0
        target.update_tag()
    props, figure = _props(obj), _Body(target, closed)
    _hand_over(obj, target, figure, props)

    made = []
    for action, slot, moves, keyed, place_keys in read:
        new = bpy.data.actions.new((action.name if action is not None else obj.name) + " R15")
        theirs = target.animation_data_create()
        if theirs.action is not None and not theirs.action.use_fake_user:
            theirs.action.use_fake_user = True   # what was open on it stays in the file
        theirs.action = new
        curves.ensure_action(target)
        if not fresh:
            _straighten(target, min(moves))
        _write(target, figure, moves, keyed)
        switching.stamp(target)
        bag, scale = curves.channelbag(target, create=True), figure.room.median_scale / controls.stud(obj)
        source = next((each for each in switching._bags(action) if each.slot_handle == slot), None) if action is not None else None
        for fcurve in source.fcurves if source is not None else ():
            bone = curves.bone_of(fcurve)
            if bone in props:
                _copy_curve(fcurve, bag, scale if fcurve.data_path.endswith(".location") else 1.0, bone)
            elif fresh and same and _is_place(fcurve):
                _copy_curve(fcurve, bag)
        noise.bring(target, noise.of_action(action, slot))
        if fresh and rides:
            _ride(target, moves, across, place_keys)
        new.use_fake_user = True
        made.append(new)
    if made:   # the one that is open on the R6
        target.animation_data.action = made[0]
        if target.animation_data.action_slot is None:
            target.animation_data.action_slot = made[0].slots[0]
    else:
        if not fresh:
            _straighten(target)
        for name, basis in figure.bases(standing).items():
            switching._apply(target, {switching.fk_name(target, name): basis})
    return target, made


def _other(context, obj):
    """An R15 that is selected next to the R6: it goes on that one."""
    return next((other for other in context.selected_objects if other != obj and is_r15(other)), None)


class RIGKIT_OT_to_r15(bpy.types.Operator):
    """Make an R15 that moves exactly like this R6 rig, in the same place. The R6 stays in the file, hidden. With an R15
    selected too, the animation goes on that one instead"""
    bl_idname = "rig_kit.to_r15"
    bl_label = "R6 to R15"
    bl_options = {'REGISTER', 'UNDO'}

    way: bpy.props.EnumProperty(name="Arms and legs", default='SAME', items=[
        ('SAME', "Same look", "Every part ends up exactly where the R6's is"),
        ('CLOSED', "Joints closed", "Arms and legs only turn, so a shoulder or hip never opens. Hands and feet can end up a little off")])
    everything: bpy.props.BoolProperty(name="Every animation made for this rig", default=False, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        from .rigs import lead_of
        obj = rig_of(context)
        return obj is not None and (body.is_r6(obj) and body.is_r6(lead_of(obj)) or is_r15(obj) and _r6_beside(context, obj) is not None)

    def _rigs(self, context):
        """-> (the R6, the R15 that is selected too or None)"""
        from .rigs import lead_of
        obj = rig_of(context)
        if not body.is_r6(obj):   # the R15 was clicked last
            obj = _r6_beside(context, obj)
        return lead_of(obj), _other(context, obj)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=300, title="R6 to R15", confirm_text="Convert")

    def draw(self, context):
        obj, picked = self._rigs(context)
        count = len(actions_of(obj))
        self.layout.row().prop(self, "way", expand=True)
        self.layout.label(text="Every part goes exactly where it goes now." if self.way == 'SAME' else "Shoulders and hips never open; hands and feet can shift.")
        if count > 1:
            self.layout.prop(self, "everything", text="All %d animations, not only this one" % count)
            if self.everything:
                names = [action.name for action, _ in actions_of(obj)]
                for name in names[:6]:
                    self.layout.label(text="      " + name)
                if count > 6:
                    self.layout.label(text="      and %d more" % (count - 6))
        self.layout.label(text="It goes on %s." % picked.name if picked is not None else "It goes on a new R15. The R6 is kept, hidden.")

    def execute(self, context):
        from . import rigs
        obj, picked = self._rigs(context)
        hide = [] if picked is not None else [member for member in rigs.members(obj, context.scene) if member.visible_get()]
        try:
            target, made = convert(obj, picked, self.everything, self.way == 'CLOSED')
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        for member in hide:
            member.hide_set(True)
        what = "its pose" if not made else "1 animation" if len(made) == 1 else "%d animations" % len(made)
        self.report({'INFO'}, "%s has %s now%s" % (target.name, what, "" if picked is not None else ". The R6 is hidden, not gone (Alt+H)"))
        return {'FINISHED'}


def _r6_beside(context, obj):
    return next((other for other in context.selected_objects if other != obj and other.type == 'ARMATURE' and body.is_r6(other)), None)


def buttons(builder, context):
    """On the Rig card, for an R6."""
    if RIGKIT_OT_to_r15.poll(context):
        builder.buttons([("ctl:r15", "Make it an R15", ("op", "rig_kit.to_r15", {}), {})])


def register():
    bpy.utils.register_class(RIGKIT_OT_to_r15)


def unregister():
    bpy.utils.unregister_class(RIGKIT_OT_to_r15)
