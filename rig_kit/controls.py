# SPDX-License-Identifier: GPL-3.0-or-later
"""Controls: an animator's rig on top of a Roblox one, switched FK / IK without the animation changing.

  the rig's own bones   stay as they are (names, rest pose, export). Each copies its control, so what Studio gets
                        never depends on how the pose was made.
  CTRL-*                what you animate. One ring per body part; CTRL-IK-* / CTRL-Pole-* for hands and feet.
  MCH-*                 hidden helpers (the IK chains).

A ring rests exactly where its bone does, under the same parents, so an animation moves from the bones to the
rings (and back, when Studio sends one) by renaming its curves: nothing is resampled.
Modes live on the armature object (rk_unparent, rk_ik_<side>_<limb>, rk_bend, rk_floor); switching.py changes and keys
them. FK legs stay where they are when the torso moves (rk_unparent 1); the IK of an R6 leg is in leg_ik.py.
The first click on FK or IK puts them on; remove() takes them off again, with the animation back on the rig's bones.
A rig that already has its own controls (own_controls) keeps them: it only gets the IK legs (add_own_ik). One whose legs
are on an IK of its own (own_ik_legs: the soft-IK rig of ikrig.blend) gets FK legs and Mastery's IK laid over it
(take_legs); its own IK stays underneath, hidden, and comes back with remove(). AySplash's R15 rig has FK / IK
switches of its own: Mastery's buttons work those (use_own_switches). One that something else poses (posed_by:
another armature, controls for the whole body) is left alone.
The rig layout follows Draco's Roblox Blender Link add-on (2026-12-15); pieces of its code are in here.
"""
import contextlib
import json
import math
import traceback

import bpy
from bpy.app.handlers import persistent
from mathutils import Euler, Matrix, Vector

from . import curves, dock_icons, fk_handles, hud, leg_ik, noise, older, shared, switching
from .switching import SwitchError, mode_props

from .rig_names import CTRL, bone_of_ring, old_ring_name, ring_name

MCH = "MCH-"
IK_CTRL = (CTRL + "IK-", CTRL + "Pole-", CTRL + "Hip-")
FLAG = "rigkit_control"   # on every bone this module adds: the exporter and Studio skip them
HAND = "rigkit_hand"      # on the finger hands' bones too (hands.py): putting controls on and off leaves those alone

R6_LIMBS = {("L", "leg"): ("Left Leg",), ("R", "leg"): ("Right Leg",),
            ("L", "arm"): ("Left Arm",), ("R", "arm"): ("Right Arm",)}
R15_LIMBS = {("L", "leg"): ("LeftUpperLeg", "LeftLowerLeg", "LeftFoot"),
             ("R", "leg"): ("RightUpperLeg", "RightLowerLeg", "RightFoot"),
             ("L", "arm"): ("LeftUpperArm", "LeftLowerArm", "LeftHand"),
             ("R", "arm"): ("RightUpperArm", "RightLowerArm", "RightHand")}
R6_PARTS = ("HumanoidRootPart", "Torso", "Head", "Left Arm", "Right Arm", "Left Leg", "Right Leg")
LIMB_NAMES = (("L_arm", "Left arm"), ("R_arm", "Right arm"), ("L_leg", "Left leg"), ("R_leg", "Right leg"))
COLORS = {"L": 'THEME04', "R": 'THEME01', "C": 'THEME09', "ROOT": 'THEME06', "PROP": 'THEME07'}
# How far (studs) a knee / elbow rests out of line, which is what tells the IK solver the way to bend. An R6 limb has
# no knee of its own, so it can be generous; an R15 one has to stay at its real joint. (measured: pose kept within 1°)
NUDGE = {"R6": 0.25, "R15": 0.02}
FLOOR_NOTE = "A foot is under the floor in this animation, so Feet stop at the floor is off"
MODES = (('FK', "FK"), ('IK', "IK"))
# where FK legs hang, the Options switch: (mode id, label, rk_unparent)
FOLLOW_MODES = (('FK_FREE', "Unparented", 1.0), ('FK_PARENT', "Parented", 0.0))
ADDED = {"Controls", "IK Controls", "Mechanism", "Roblox parts"}   # the bone collections this module makes


# ---------------------------------------------------------------- the rig

def rig_of(context):
    """The active armature, or the one picked for Studio."""
    active = context.active_object
    if active is not None and active.type == 'ARMATURE':
        return active
    if active is not None and active.find_armature() is not None:
        return active.find_armature()
    settings = getattr(context.scene, "rbx_anim_settings", None)
    active = context.scene.objects.get(settings.rbx_anim_armature) if settings is not None and settings.rbx_anim_armature else None
    return active if active is not None and active.type == 'ARMATURE' else None


def has_controls(obj):
    return obj is not None and "rk_limbs" in obj


def own_controls(obj):
    """An R6 rig someone already made controls for: legs off the torso, or with shapes of their own. Its leg bones have
    to be what you pose, so a rig whose legs copy something else is not one."""
    if obj is None or has_controls(obj) or kind_of(obj) != "R6":
        return False
    legs = [obj.pose.bones.get(name) for name in ("Left Leg", "Right Leg")]
    return all(pose_bone is not None and (pose_bone.parent is None or pose_bone.custom_shape is not None)
               and not any(constraint.type in {'COPY_TRANSFORMS', 'IK'} and not constraint.mute for constraint in pose_bone.constraints) for pose_bone in legs)


POSING = {'COPY_TRANSFORMS', 'COPY_ROTATION', 'COPY_LOCATION', 'IK', 'SPLINE_IK', 'DAMPED_TRACK', 'LOCKED_TRACK',
          'TRACK_TO', 'STRETCH_TO', 'TRANSFORM', 'ARMATURE'}


def posed_by(obj):
    """The armature that poses a rig Mastery should not add controls to: the rig itself when someone already made
    controls for it, or another one it copies. None for a plain rig, and for the ones Mastery knows."""
    if obj is None or has_controls(obj) or own_controls(obj):
        return None
    for pose_bone in obj.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.type not in POSING or constraint.mute or constraint.influence <= 0 or constraint.name.startswith("DP_"):   # Parent's own are fine
                continue
            aims = [target.target for target in constraint.targets] if constraint.type == 'ARMATURE' else [getattr(constraint, "target", None)]
            aim = next((candidate for candidate in aims if candidate is not None and candidate.type == 'ARMATURE'), None)
            if aim is not None:
                return aim
    return None


def _copied(obj, name):
    """The bone of the same rig that a bone copies, or None."""
    pose_bone = obj.pose.bones.get(name)
    for constraint in pose_bone.constraints if pose_bone is not None else ():
        if constraint.type == 'COPY_TRANSFORMS' and not constraint.mute and constraint.influence > 0.99 and constraint.target == obj and constraint.subtarget in obj.pose.bones:
            return constraint.subtarget
    return None


def own_ik_legs(obj):
    """The IK someone already made for an R6 rig's legs (zter's ikrig.blend), or None:
    {tag: {"leg", "end": the bone the leg copies, "foot", "pole", "hip", "bones": all that is only there for it}}"""
    if obj is None or has_controls(obj) or kind_of(obj) != "R6":
        return None
    return _ik_ways(obj)


def _ik_ways(obj):
    pose_bones = obj.pose.bones
    if any(_copied(obj, name) for name in ("Torso", "Head", "Left Arm", "Right Arm")):
        return None   # the whole body follows something
    body = pose_bones.get("Torso")
    stop = {body.name, *(bone.name for bone in body.parent_recursive)} if body is not None else set()
    master = pose_bones.get(_master_of(obj)) if body is not None and all(limb_bones[0] in pose_bones for limb_bones in R6_LIMBS.values()) else None
    if master is not None:
        stop |= {master.name, *(bone.name for bone in master.parent_recursive)}
    ways = {}
    for (side, limb), (leg,) in R6_LIMBS.items():
        if limb != "leg":
            continue
        end = _copied(obj, leg)
        if end is None or end.startswith((CTRL, MCH)):
            return None
        solvers = []
        for pose_bone in pose_bones:
            for constraint in pose_bone.constraints:
                if constraint.type == 'IK' and constraint.target == obj and not constraint.mute and not constraint.name.startswith("RK-"):
                    chain = [pose_bone, *pose_bone.parent_recursive]
                    solvers.append((constraint, [bone.name for bone in chain[:constraint.chain_count or len(chain)]]))
        found, todo = set(), [end]
        while todo:   # back from the end: parents, what constraints aim at, and the solvers that move any of it
            name = todo.pop()
            if name in found or name in stop or name not in pose_bones:
                continue
            found.add(name)
            todo += [pose_bones[name].parent.name] if pose_bones[name].parent is not None else []
            todo += [constraint.subtarget for constraint in pose_bones[name].constraints if getattr(constraint, "target", None) == obj and getattr(constraint, "subtarget", "")
                     and not constraint.name.startswith("RK-")]
            for constraint, chain in solvers:
                if name in chain:
                    todo += [*chain, constraint.subtarget, constraint.pole_subtarget]
        solver = next(((constraint, chain) for constraint, chain in solvers if found & set(chain)), None)
        if solver is None or solver[0].subtarget not in found:
            return None
        ways["%s_%s" % (side, limb)] = {"leg": leg, "end": end, "foot": solver[0].subtarget, "pole": solver[0].pole_subtarget,
                                       "hip": solver[1][-1], "bones": sorted(found)}
    return ways


# AySplash's R15 rig: per limb its switch on the bone Settings and what it says in IK, the same for "the foot / hand turns
# with its control", and the bones of its IK
OWN_SWITCHES = {"L_leg": ("LeftLegFK", 0, "FootFollow.L", 0, "LeftLowerLeg.001", "LegPole.L"),
                "R_leg": ("RightLegFK", 0, "FootFollow.R", 0, "RightLowerLeg.001", "LegPole.R"),
                "L_arm": ("LeftArmIK", 1, "HandFollow.L", 1, "ArmIkHandle.L", "ArmIkPole.L"),
                "R_arm": ("RightArmIK", 1, "HandFollow.R", 1, "ArmIkHandle.R", "ArmIkPole.R")}


def own_switches(obj):
    """Whether this is AySplash's R15 rig, with the switches it came with."""
    if obj is None or has_controls(obj) or kind_of(obj) != "R15" or "Settings" not in obj.pose.bones:
        return False
    settings = obj.pose.bones["Settings"]
    return all(switch in settings and follow in settings and handle in obj.pose.bones and pole in obj.pose.bones for switch, _, follow, _, handle, pole in OWN_SWITCHES.values())


def kind_of(obj):
    names = obj.data.bones.keys()
    if "UpperTorso" in names and "LowerTorso" in names:
        return "R15"
    if "Torso" in names and ("Left Leg" in names or "Left Arm" in names):
        return "R6"
    return "Custom"


def joints(obj):
    """The bones that get a ring: the ones Roblox animates. Not the root, accessories or prop bones."""
    return [bone for bone in obj.data.bones if bone.parent is not None and not bone.get(FLAG) and not bone.get("rigkit_prop")
            and bone.get("is_transformable", True)]


def _added(bone):
    """Whether a bone came with the controls."""
    return bool(bone.get(FLAG)) and not bone.get(HAND)


def depth(bone):
    return len(bone.parent_recursive)


def set_mode(obj, mode):
    current = bpy.context.object
    if current is not None and current != obj and current.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    view_layer = bpy.context.view_layer
    if view_layer.objects.active != obj:
        for other in list(view_layer.objects.selected):
            other.select_set(False)
        view_layer.objects.active = obj
    obj.select_set(True)
    if obj.mode != mode:
        bpy.ops.object.mode_set(mode=mode)


def part_frame(obj, name):
    """A part in armature space: (middle, up, front), from the CFrame the importer left on its bone."""
    from .roblox.core.constants import get_transform_to_blender
    bone = obj.data.bones[name]
    if "transform" in bone:
        matrix = get_transform_to_blender() @ Matrix(bone["transform"])
        rotation = matrix.to_3x3()
        return matrix.translation.copy(), (rotation @ Vector((0, 1, 0))).normalized(), (rotation @ Vector((0, 0, -1))).normalized()
    return (bone.head_local + bone.tail_local) / 2, Vector((0, 0, 1)), Vector((0, -1, 0))


def stud(obj):
    """One stud in armature units, read off the rig: R6 legs stand one apart, an R15 ankle hangs 1.8 below the hip."""
    bones = obj.data.bones
    if "Left Leg" in bones and "Right Leg" in bones:
        return max((part_frame(obj, "Left Leg")[0] - part_frame(obj, "Right Leg")[0]).length, 1e-3)
    if "LeftUpperLeg" in bones and "LeftFoot" in bones:
        return max((bones["LeftUpperLeg"].head_local - bones["LeftFoot"].head_local).length / 1.8, 1e-3)
    return 1.0


def ground(obj):
    """Height of the soles, in armature space."""
    to_armature = obj.matrix_world.inverted()
    heights = [(to_armature @ mesh.matrix_world @ Vector(corner)).z
               for mesh in bpy.context.scene.objects if mesh.type == 'MESH'
               and (mesh.parent == obj or any(getattr(constraint, "target", None) == obj for constraint in mesh.constraints))
               for corner in mesh.bound_box]
    return min(heights) if heights else 0.0


# ---------------------------------------------------------------- the shapes you click

def widget(kind):
    name = "WGT-RigKit-" + kind
    obj = bpy.data.objects.get(name)
    if obj is not None:
        return obj
    verts, edges, faces = [], [], []
    if kind in fk_handles.SHAPES:
        verts, edges, faces = fk_handles.SHAPES[kind]
    elif kind in ("circle", "root"):
        count, radius = 32, 1.0 if kind == "circle" else 1.6
        verts = [(math.cos(2 * math.pi * i / count) * radius, 0.0, math.sin(2 * math.pi * i / count) * radius) for i in range(count)]
        edges = [(i, (i + 1) % count) for i in range(count)]
        if kind == "root":
            verts += [(0, 0, -radius - 0.6), (-0.35, 0, -radius - 0.15), (0.35, 0, -radius - 0.15)]
            edges += [(count, count + 1), (count, count + 2)]
    elif kind == "cube":   # solid, like the ones on ikrig.blend
        verts = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    elif kind == "square":
        verts = [(-0.5, 0, -0.5), (0.5, 0, -0.5), (0.5, 0, 0.5), (-0.5, 0, 0.5)]
        edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    elif kind == "box":
        verts = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.15, 0.8) for z in (-0.5, 0.5)]
        edges = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
    elif kind == "pole":
        size = 0.4
        verts = [(size, 0, 0), (-size, 0, 0), (0, size, 0), (0, -size, 0), (0, 0, size), (0, 0, -size)]
        edges = [(0, 2), (2, 1), (1, 3), (3, 0), (0, 4), (4, 1), (1, 5), (5, 0), (2, 4), (4, 3), (3, 5), (5, 2)]
    else:  # prop: a cross at the grip and a line out of it
        verts = [(-0.35, 0, 0), (0.35, 0, 0), (0, 0, -0.35), (0, 0, 0.35), (0, 0, 0), (0, 1, 0)]
        edges = [(0, 1), (2, 3), (4, 5)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, edges, faces)
    obj = bpy.data.objects.new(name, mesh)  # in no collection: a custom shape needs none, and the scene stays clean
    obj.use_fake_user = True
    return obj


def _style(pose_bone, shape, color, size):
    pose_bone.custom_shape = widget(shape)
    pose_bone.custom_shape_scale_xyz = (size, size, size)
    pose_bone.use_custom_shape_bone_size = True
    pose_bone.color.palette = color


def _collection(arm, name, visible):
    collection = arm.collections_all.get(name) or arm.collections.new(name)
    collection.is_visible = visible
    return collection


def _side(name):
    lower = name.lower()
    return "L" if lower.startswith("left") else "R" if lower.startswith("right") else "C"


# ---------------------------------------------------------------- building

def _pole_angle(base, ik, pole):
    normal = (ik.tail - base.head).cross(pole - base.head)
    axis = base.tail - base.head
    flat = normal.cross(axis)
    if flat.length < 1e-6:
        return 0.0
    return leg_ik.signed_angle(base.x_axis, flat, axis)


def _drive(obj, owner, expr, path="influence", **props):
    driver = owner.driver_add(path).driver
    driver.type = 'SCRIPTED'
    for name, prop in props.items():
        variable = driver.variables.new()
        variable.name = name
        variable.targets[0].id = obj
        variable.targets[0].data_path = '["%s"]' % prop
    driver.expression = expr


def _prop(obj, name, value, text):
    obj[name] = value
    obj.id_properties_ui(name).update(min=0.0, max=1.0, description=text)


def _maker(edit_bones):
    def new(name, head, tail, parent=None, like=None):
        bone = edit_bones.new(name)
        bone.head, bone.tail = head, tail
        if like is not None:
            bone.matrix = like.matrix.copy()
            bone.length = like.length
        bone.parent = parent
        bone.use_deform = False
        bone[FLAG] = 1
        return bone
    return new


def _ring(obj, name, stud_size):
    """A ring that lies flat whatever way the joint points, around the middle of the part."""
    pose_bone = obj.pose.bones[ring_name(name)]
    _style(pose_bone, "circle", COLORS[_side(name)], (1.3 if "orso" in name else 0.8) * stud_size / max(pose_bone.bone.length, 1e-4))
    local = pose_bone.bone.matrix_local
    pose_bone.custom_shape_rotation_euler = (local.to_3x3().inverted() @ Matrix.Rotation(math.radians(90), 3, 'X')).to_euler()
    pose_bone.custom_shape_translation = local.inverted() @ part_frame(obj, name)[0]


def _wear(obj, name, key, stud_size, floor=0.0, color=None):
    """The handle one of zter's FK rig's bones has (fk_handles.LOOK), as big and in the place it has there: whatever way
    this rig looks, and whatever way its bones point. An IK switch's cubes take their colour from it."""
    pose_bone = obj.pose.bones[name]
    shape, scale, at, turn, pose, bone = fk_handles.LOOK[key]
    where, size = pose_bone.bone.head_local, 0.25 * stud_size   # (how long the bones of that rig are)
    if key == "Master":   # flat on the floor
        where, size = Vector(at) * stud_size + Vector((0, 0, floor)), stud_size
    if key == "Handle":   # what is held has a way of its own
        axes = pose_bone.bone.matrix_local.to_3x3()
    else:
        _, up, front = part_frame(obj, "Torso" if key == "Master" else key)
        right = front.cross(up)
        axes = Matrix((-right, -front, up) if key in ("Torso", "Head") else (right, up, -front)).transposed()
    place = Matrix.Translation(where) @ axes.to_4x4() @ Euler(turn).to_matrix().to_4x4()
    pose_bone.custom_shape, pose_bone.custom_shape_transform, pose_bone.use_custom_shape_bone_size = widget(shape), None, False
    pose_bone.custom_shape_scale_xyz = [factor * size for factor in scale]
    local = pose_bone.bone.matrix_local.inverted() @ place
    pose_bone.custom_shape_translation, pose_bone.custom_shape_rotation_euler = local.to_translation(), local.to_euler()
    pose_bone.color.palette, pose_bone.bone.color.palette, pose_bone.bone.show_wire = pose, color or bone, False


def _wear_r6(obj, names, stud_size, floor):
    """Mastery's controls on an R6 rig look like zter's own rig."""
    _wear(obj, CTRL + "Root", "Master", stud_size, floor)
    for name in names:
        if name in fk_handles.LOOK and name in R6_PARTS:
            _wear(obj, ring_name(name), name, stud_size)
        elif is_weapon_bone(obj.pose.bones[name]):
            left = any("Left" in bone.name for bone in obj.data.bones[name].parent_recursive)
            _wear(obj, ring_name(name), "Handle", stud_size, color="THEME06" if left else None)


def _follow(obj, name, torso, root):
    """An FK leg goes with the torso, or with the rig's root: rk_unparent says which."""
    for subtarget, expr, label in ((torso, "1 - u", "Torso"), (root, "u", "Root")):
        if subtarget not in obj.pose.bones:
            continue
        constraint = obj.pose.bones[ring_name(name)].constraints.new('CHILD_OF')
        constraint.name, constraint.target, constraint.subtarget = "RK-Follow " + label, obj, subtarget
        constraint.inverse_matrix = obj.data.bones[subtarget].matrix_local.inverted()
        _drive(obj, constraint, expr, u="rk_unparent")


def _copy(obj, owner, target, name):
    constraint = obj.pose.bones[owner].constraints.new('COPY_TRANSFORMS')
    constraint.name, constraint.target, constraint.subtarget = name, obj, target
    return constraint


def half_built(obj):
    """Whether controls were left on this rig half made: before 0.23.5 an error on the way stopped there."""
    bones = obj.data.edit_bones if obj.mode == 'EDIT' else obj.data.bones
    return not has_controls(obj) and CTRL + "Root" in bones and bool(bones[CTRL + "Root"].get(FLAG))


def _is_ours(driver):
    """Whether a driver follows one of Mastery's switches"""
    return any(target.data_path.startswith('["rk_') for variable in driver.driver.variables for target in variable.targets)


def _clear_half(obj):
    """Take half made controls off again: the rig's own bones were not changed yet, or are put back."""
    arm = obj.data
    set_mode(obj, 'OBJECT')   # (what Edit Mode made is only in the bones after it)
    older.remove_drivers(obj, _is_ours)
    for name, collections in json.loads(obj.get("rk_colls", "{}")).items():
        if name in arm.bones:
            for collection in list(arm.bones[name].collections):
                collection.unassign(arm.bones[name])
            for collection_name in collections:
                (arm.collections_all.get(collection_name) or arm.collections.new(collection_name)).assign(arm.bones[name])
    for pose_bone in obj.pose.bones:
        for constraint in [constraint for constraint in pose_bone.constraints if constraint.name.startswith("RK-")]:
            pose_bone.constraints.remove(constraint)
    set_mode(obj, 'EDIT')
    for bone in [bone for bone in arm.edit_bones if _added(bone) and bone.name.startswith((CTRL, MCH))]:
        arm.edit_bones.remove(bone)
    set_mode(obj, 'POSE')
    for collection in [collection for collection in arm.collections_all
                       if collection.name in ADDED and not len(collection.bones) and not len(collection.children)]:
        arm.collections.remove(collection)
    for key in [key for key in obj.keys() if key.startswith("rk_")]:
        del obj[key]


@noise.quiet
def build(obj):
    """Add the controls. An animation already on the rig moves onto them (a copy: the old action is kept).
    All of them or none: an error on the way takes them off again."""
    if half_built(obj):
        _clear_half(obj)
    anim = obj.animation_data
    was = (anim.action, anim.action_slot_handle) if anim is not None else None
    kept = {key: obj[key] for key in obj.keys() if key.startswith("rk_")}
    try:
        return _build(obj)
    except Exception as error:
        if CTRL + "Root" not in (obj.data.edit_bones if obj.mode == 'EDIT' else obj.data.bones):
            raise   # it said no before it began
        traceback.print_exc()
        if "rk_limbs" in obj:
            del obj["rk_limbs"]
        _clear_half(obj)
        for key, value in kept.items():
            obj[key] = value
        if was is not None:
            obj.animation_data.action = was[0]
            if was[0] is not None:
                obj.animation_data.action_slot_handle = was[1]
        raise RuntimeError("The controls could not be made, so the rig is as it was (%s)" % error) from error


def _build(obj):
    if own_controls(obj):
        raise RuntimeError("This rig has controls of its own. Click IK and it gets IK legs.")
    poser = posed_by(obj)
    if poser is not None:
        raise RuntimeError("This rig has its own controls" if poser == obj else "%s moves this rig: pose that one" % poser.name)
    arm = obj.data
    kind = kind_of(obj)
    stud_size = stud(obj)
    floor = ground(obj)
    limbs = {limb_key: parts for limb_key, parts in (R6_LIMBS if kind == "R6" else R15_LIMBS if kind == "R15" else {}).items()
             if all(name in arm.bones for name in parts)}
    names = [bone.name for bone in sorted(joints(obj), key=depth)]
    if not names:
        raise RuntimeError("This armature has no bones to control.")
    legs = [name for name in names if "leg" in name.lower() and "leg" not in arm.bones[name].parent.name.lower()]
    parent_of = {name: arm.bones[name].parent.name for name in names}

    shape = {}
    for key, limb_bones in limbs.items():
        start = arm.bones[limb_bones[0]].head_local.copy()
        if kind == "R6":
            mid, up, front = part_frame(obj, limb_bones[0])
            end = mid - up * stud_size   # the sole, or the fist
            knee = (start + end) / 2
        else:
            end, knee = arm.bones[limb_bones[2]].head_local.copy(), arm.bones[limb_bones[1]].head_local.copy()
            front = part_frame(obj, limb_bones[0])[2]
        bend = front if key[1] == "leg" else -front
        shape[key] = (start, knee + bend * NUDGE[kind] * stud_size, end, bend)

    part_frames = {limb_bones[0]: part_frame(obj, limb_bones[0]) for limb_bones in limbs.values()}
    action = obj.animation_data.action if obj.animation_data else None
    set_mode(obj, 'EDIT')
    edit_bones = arm.edit_bones

    new = _maker(edit_bones)
    floor_point = Vector((0, 0, floor))
    root = new(CTRL + "Root", floor_point, floor_point + Vector((0, 0, stud_size)))
    for name in names:
        bone = edit_bones[name]
        new(ring_name(name), bone.head, bone.tail, edit_bones.get(ring_name(parent_of[name])) or root, like=bone)
    for name in legs:
        edit_bones[ring_name(name)].parent = None   # follows the torso or the root, by constraint
    made = {}
    for (side, limb), limb_bones in limbs.items():
        start, knee, end, bend = shape[(side, limb)]
        tag = "%s_%s" % (side, limb)
        top = edit_bones.get(ring_name(parent_of[limb_bones[0]])) or root
        if kind == "R6" and limb == "leg":
            leg_ik.add_bones(new, edit_bones[limb_bones[0]], tag, part_frames[limb_bones[0]], stud_size, top, root)
            continue
        ik_bone = new(leg_ik.control_name("IK", tag), end, end + Vector((0, 0, 0.6 * stud_size)), root)
        pole_at = knee + bend * 2.5 * stud_size
        pole = new(leg_ik.control_name("Pole", tag), pole_at, pole_at + Vector((0, 0, 0.3 * stud_size)), ik_bone)
        upper = new(MCH + tag + "-Upper", start, knee, top)
        lower = new(MCH + tag + "-Lower", knee, end, upper)
        lower.use_connect = True
        if kind == "R15":
            lower.align_roll(-bend)   # the shin folds back, the forearm forward: that is a turn about its own +X
        ik_names = {"ik": ik_bone.name, "pole": pole.name, "lower": lower.name, "angle": _pole_angle(upper, lower, pole_at)}
        if kind == "R6":
            aim = new(MCH + tag + "-Aim", start, end, top)
            ik_names.update(aim=aim.name, aim_angle=_pole_angle(aim, aim, pole_at),
                     straight=new(MCH + tag + "-Straight", start, end, aim, like=edit_bones[limb_bones[0]]).name,
                     bent=new(MCH + tag + "-Bent", start, end, lower, like=edit_bones[limb_bones[0]]).name)
        else:
            ik_names["blocks"] = [new(MCH + name + "-IK", start, end, parent, like=edit_bones[name]).name for name, parent in zip(limb_bones, (upper, lower, ik_bone))]
        made[(side, limb)] = ik_names

    set_mode(obj, 'POSE')
    bpy.context.view_layer.update()
    pose_bones = obj.pose.bones
    _prop(obj, "rk_unparent", 0.0, "Legs ignore the torso")
    _prop(obj, "rk_floor", 1.0, "IK feet stop at the ground")
    if kind == "R6":
        _prop(obj, "rk_bend", 1.0, "R6 arms lean with the elbow instead of pointing straight at the hand")
    for tag in ("%s_%s" % limb_key for limb_key in limbs):
        _prop(obj, "rk_ik_" + tag, 0.0, "IK on this limb")

    rings, ik_collection, mechanism = (_collection(arm, "Controls", True), _collection(arm, "IK Controls", True),
                        _collection(arm, "Mechanism", False))
    hidden = _collection(arm, "Roblox parts", False)
    obj["rk_colls"] = json.dumps({name: [collection.name for collection in arm.bones[name].collections] for name in parent_of})   # for remove()
    for bone in arm.bones:
        if bone.get(HAND):
            continue
        if bone.name.startswith(IK_CTRL):
            ik_collection.assign(bone)
        elif bone.name.startswith(CTRL):
            rings.assign(bone)
        elif bone.name.startswith(MCH):
            mechanism.assign(bone)
        elif bone.name in parent_of:
            for collection in list(bone.collections):   # a bone shows if any of its collections does
                collection.unassign(bone)
            hidden.assign(bone)

    _style(pose_bones[CTRL + "Root"], "root", COLORS["ROOT"], 1.0)
    for name in names:
        pose_bone = pose_bones[ring_name(name)]
        pose_bone.rotation_mode = pose_bones[name].rotation_mode
        _ring(obj, name, stud_size)
        _copy(obj, name, ring_name(name), "RK-FK")
    if kind == "R6":
        _wear_r6(obj, names, stud_size, floor)
    for name in legs:
        _follow(obj, name, ring_name(parent_of[name]), CTRL + "Root")
    snaps = []
    if kind == "R6":
        for (side, limb), limb_bones in limbs.items():
            if limb == "leg":
                _finish_leg(obj, "%s_%s" % (side, limb), limb_bones[0], True)
                snaps.append([leg_ik.control_name("IK", "%s_%s" % (side, limb)), limb_bones[0], "%s_%s" % (side, limb)])
    for (side, limb), ik_names in made.items():
        tag = "%s_%s" % (side, limb)
        limb_bones, prop = limbs[(side, limb)], "rk_ik_" + tag
        if kind == "R6":
            _cube(obj, ik_names["ik"], ring_name(limb_bones[0]), 0.28)
            _cube(obj, ik_names["pole"], ring_name(limb_bones[0]), 0.2)
        else:
            _style(pose_bones[ik_names["ik"]], "box", COLORS[side], 1.6)
            _style(pose_bones[ik_names["pole"]], "pole", COLORS[side], 2.0)
        pose_bones[ik_names["ik"]].rotation_mode = 'QUATERNION'
        if limb == "leg":   # the target is the ankle, and stops as high as it rests
            _stop_at(obj, ik_names["ik"], (obj.matrix_world @ shape[(side, limb)][2]).z)

        def add_ik(solved, angle, chain):
            constraint = pose_bones[solved].constraints.new('IK')
            constraint.name = "RK-Solve"
            constraint.target = constraint.pole_target = obj
            constraint.subtarget, constraint.pole_subtarget = ik_names["ik"], ik_names["pole"]
            constraint.pole_angle, constraint.chain_count = angle, chain

        add_ik(ik_names["lower"], ik_names["angle"], 2)
        if kind == "R15":   # a hinge, as the joint is: the shoulder sits beside the arm, so a free elbow would roll it
            pose_bone = pose_bones[ik_names["lower"]]
            pose_bone.lock_ik_y = pose_bone.lock_ik_z = True
            pose_bone.use_ik_limit_x = True
            pose_bone.ik_min_x, pose_bone.ik_max_x = math.radians(-4), math.radians(165)
        if kind == "R6":
            add_ik(ik_names["aim"], ik_names["aim_angle"], 1)
            _drive(obj, _copy(obj, limb_bones[0], ik_names["straight"], "RK-IK"), "ik", ik=prop)
            _drive(obj, _copy(obj, limb_bones[0], ik_names["bent"], "RK-IK bend"), "ik * b", ik=prop, b="rk_bend")
        else:
            for name, block in zip(limb_bones, ik_names["blocks"]):
                _drive(obj, _copy(obj, name, block, "RK-IK"), "ik", ik=prop)
        for name in limb_bones:   # only the controls that move this limb right now are shown
            _drive(obj, older.hider(obj, ring_name(name)), "ik > 0.5", "hide", ik=prop)
        for name in (ik_names["ik"], ik_names["pole"]):
            _drive(obj, older.hider(obj, name), "ik < 0.5", "hide", ik=prop)
        snaps += [[ik_names["ik"], limb_bones[-1], tag], [ik_names["pole"], limb_bones[0], tag]]
    arm.show_names = arm.show_axes = False   # on for imported rigs; over the rings they are only noise
    obj["rk_snap"] = json.dumps(snaps)
    obj["rk_limbs"] = json.dumps(["%s_%s" % limb_key for limb_key in limbs])
    if action is not None and any(curves.bone_of(fcurve) in parent_of for fcurve in curves.fcurves(obj)):
        slot = obj.animation_data.action_slot
        i = list(action.slots).index(slot)
        copy = action.copy()
        copy.name = action.name + " (controls)"
        action.use_fake_user = True
        obj.animation_data.action = copy
        obj.animation_data.action_slot = copy.slots[i]
        _to_controls(obj)
    _reset(obj, parent_of)
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    if legs:
        switching.switch(obj, {"rk_unparent": 1.0}, True)   # the keys came in under the torso
    return kind


def _stop_at(obj, bone, z):
    constraint = obj.pose.bones[bone].constraints.new('LIMIT_LOCATION')
    constraint.name, constraint.owner_space, constraint.use_transform_limit = "RK-Floor", 'WORLD', True
    constraint.use_min_z, constraint.min_z = True, z
    _drive(obj, constraint, "f", f="rk_floor")


def _recolor(pose_bone, like):
    for target, source in ((pose_bone.color, like.color), (pose_bone.bone.color, like.bone.color)):
        target.palette = source.palette
        if source.palette == 'CUSTOM':
            for name in ("normal", "select", "active"):
                setattr(target.custom, name, getattr(source.custom, name))


def _cube(obj, name, like, size):
    """An IK control: a solid cube, like the ones on ikrig.blend, in the colour of its FK control. size: in studs"""
    pose_bone = obj.pose.bones[name]
    _recolor(pose_bone, obj.pose.bones[like])
    pose_bone.custom_shape, pose_bone.custom_shape_transform = widget("cube"), None
    pose_bone.use_custom_shape_bone_size = False
    pose_bone.custom_shape_scale_xyz = (size * stud(obj),) * 3
    pose_bone.custom_shape_translation = pose_bone.custom_shape_rotation_euler = (0, 0, 0)


def _dress_leg(obj, tag, leg):
    """The IK controls of a leg."""
    for key, size in (("ik", 0.28), ("hip", 0.2), ("pole", 0.2)):
        _cube(obj, leg_ik.names(tag)[key], switching.fk_name(obj, leg), size)


def _dress_old(obj):
    """Legs that got their IK from an older version: 0.10.0 made the cubes green, 0.10.1 made them copies of the FK
    control, with the hip's drawn at the leg."""
    if not has_controls(obj):
        return
    for (side, limb), limb_bones in R6_LIMBS.items():
        tag = "%s_%s" % (side, limb)
        hip = obj.pose.bones.get(leg_ik.names(tag)["hip"])
        if hip is not None and (hip.custom_shape_transform is not None or
                                hip.custom_shape == widget("cube") and hip.color.palette == 'THEME03'):
            _dress_leg(obj, tag, limb_bones[0])


def _finish_leg(obj, tag, leg, floor=False, onto=None):
    """An R6 leg's IK, once its bones are there: the solver, the shapes, and what shows in which mode.
    onto: the bone that gets the result, if the leg copies another one."""
    bone_names, prop, pose_bones = leg_ik.names(tag), "rk_ik_" + tag, obj.pose.bones
    leg_ik.add_constraints(obj, tag)
    _dress_leg(obj, tag, leg)
    for key in ("ik", "hip", "pole"):
        pose_bones[bone_names[key]].rotation_mode = 'QUATERNION'
        _drive(obj, older.hider(obj, bone_names[key]), "ik < 0.5", "hide", ik=prop)
    if floor:
        _stop_at(obj, bone_names["ik"], (obj.matrix_world @ obj.data.bones[bone_names["ik"]].head_local).z)
    _drive(obj, _copy(obj, onto or leg, bone_names["leg"], "RK-IK"), "ik", ik=prop)
    _drive(obj, older.hider(obj, switching.fk_name(obj, leg)), "ik > 0.5", "hide", ik=prop)


def _master_of(obj):
    """The bone an own rig is carried around by: what its legs, or else its torso, follow besides the torso."""
    if FOLLOW_WAS in obj:   # its legs' Child Of is driven now, and may be at 0
        return json.loads(obj[FOLLOW_WAS])["master"]
    for name in ("Left Leg", "Right Leg", "Torso"):
        for constraint in obj.pose.bones[name].constraints:
            if constraint.type == 'CHILD_OF' and constraint.target == obj and constraint.subtarget not in ("", "Torso") and constraint.influence > 0:
                return constraint.subtarget
    return ""


FOLLOW_WAS = "rk_follow_was"   # an own rig's legs' Child Of influences before Mastery drove them, to give back


def _own_follow_pairs(obj):
    """{leg: (its Child Of the torso, its Child Of the master)} on a rig with its own controls, or {} if it has none."""
    master, pairs = _master_of(obj), {}
    for leg in ("Left Leg", "Right Leg"):
        pose_bone = obj.pose.bones.get(leg)
        found = {constraint.subtarget: constraint for constraint in (pose_bone.constraints if pose_bone else ())
                 if constraint.type == 'CHILD_OF' and constraint.target == obj and not constraint.name.startswith("RK-")}
        if "Torso" in found and master in found:
            pairs[leg] = (found["Torso"], found[master])
    return pairs if len(pairs) == 2 else {}


def add_own_follow(obj):
    """Let rk_unparent move an own rig's legs between its torso and its master, through the rig's own two Child Of
    (zter's cutscene rigs: Torso at 0, Master at 1). -> whether the rig can do it"""
    if "rk_unparent" in obj:
        return True
    pairs = _own_follow_pairs(obj)
    if not pairs:
        return False
    obj[FOLLOW_WAS] = json.dumps({"master": _master_of(obj), "legs": {leg: [torso.name, torso.influence, master.name, master.influence]
                                                                      for leg, (torso, master) in pairs.items()}})
    _prop(obj, "rk_unparent", 1.0 if all(master.influence >= 0.5 for _torso, master in pairs.values()) else 0.0,
          "Legs ignore the torso")
    for torso, master in pairs.values():
        _drive(obj, torso, "1 - u", u="rk_unparent")
        _drive(obj, master, "u", u="rk_unparent")
    obj.update_tag()
    bpy.context.view_layer.update()
    switching.stamp(obj)
    return True


def _give_back_follow(obj):
    """The influences an own rig's legs had before add_own_follow (its drivers are gone by now)."""
    if FOLLOW_WAS not in obj:
        return
    for leg, (torso, torso_on, master, master_on) in json.loads(obj[FOLLOW_WAS])["legs"].items():
        constraints = obj.pose.bones[leg].constraints
        if torso in constraints and master in constraints:
            constraints[torso].influence, constraints[master].influence = torso_on, master_on


def can_follow(obj):
    """Can this rig's FK legs be picked as unparented or parented?"""
    if obj is None or kind_of(obj) == "Custom":
        return False
    if "rk_unparent" in obj:
        return True
    if "rk_own" in obj or own_controls(obj):
        return bool(_own_follow_pairs(obj))
    return not has_controls(obj) and posed_by(obj) is None and own_ik_legs(obj) is None and not own_switches(obj)


def add_own_ik(obj):
    """IK legs for a rig with its own controls. Nothing of the rig changes: in FK its legs are posed as ever."""
    arm, stud_size, master = obj.data, stud(obj), _master_of(obj)
    limbs = {"%s_%s" % limb_key: limb_bones[0] for limb_key, limb_bones in R6_LIMBS.items() if limb_key[1] == "leg"}
    frames = {leg: part_frame(obj, leg) for leg in limbs.values()}
    set_mode(obj, 'EDIT')
    edit_bones = arm.edit_bones
    for tag, leg in limbs.items():
        leg_ik.add_bones(_maker(edit_bones), edit_bones[leg], tag, frames[leg], stud_size, edit_bones["Torso"], edit_bones.get(master))
    set_mode(obj, 'POSE')
    for tag in limbs:
        _prop(obj, "rk_ik_" + tag, 0.0, "IK on this leg")
    shown, mechanism = _collection(arm, "IK Controls", True), _collection(arm, "Mechanism", False)
    for bone in arm.bones:
        if _added(bone):
            for collection in list(bone.collections):
                collection.unassign(bone)
            (shown if bone.name.startswith(IK_CTRL) else mechanism).assign(bone)
    for tag, leg in limbs.items():
        _finish_leg(obj, tag, leg)
    obj["rk_own"] = 1
    obj["rk_snap"] = "[]"
    obj["rk_limbs"] = json.dumps(list(limbs))
    obj.update_tag()
    bpy.context.view_layer.update()
    switching.stamp(obj)


def _sort_added(obj):
    """The bones this module added, each in its collection."""
    arm = obj.data
    shown, mechanism = _collection(arm, "IK Controls", True), _collection(arm, "Mechanism", False)
    for bone in arm.bones:
        if _added(bone):
            for collection in list(bone.collections):
                collection.unassign(bone)
            (shown if bone.name.startswith(IK_CTRL) else mechanism if bone.name.startswith(MCH)
             else _collection(arm, "Controls", True)).assign(bone)


def _fk_look(obj, master):
    """The handles of zter's FK rig on one that came with others. -> what was there, for _old_look"""
    stud_size, was = stud(obj), {}
    held = [pose_bone.name for pose_bone in obj.pose.bones if is_weapon_bone(pose_bone)]
    todo = [(name, name) for name in ("Torso", "Head", "Right Arm", "Left Arm")] + [(master, "Master")]
    todo += [(ring_name(name), name) for name in ("Right Leg", "Left Leg")] + [(name, "Handle") for name in held]
    for name, key in todo:
        pose_bone = obj.pose.bones.get(name)
        if pose_bone is None:
            continue
        if not pose_bone.bone.get(FLAG):
            was[name] = [list(pose_bone.custom_shape_scale_xyz), list(pose_bone.custom_shape_translation), list(pose_bone.custom_shape_rotation_euler),
                      pose_bone.use_custom_shape_bone_size, pose_bone.color.palette, pose_bone.bone.color.palette, pose_bone.bone.show_wire]
            if pose_bone.custom_shape is not None:
                obj["rk_shape " + name] = pose_bone.custom_shape   # a pointer: an unused shape would be gone after a save
        shape, scale, at, turn, pose, bone = fk_handles.LOOK[key]
        pose_bone.custom_shape, pose_bone.use_custom_shape_bone_size, pose_bone.bone.show_wire = widget(shape), True, False
        pose_bone.custom_shape_scale_xyz, pose_bone.custom_shape_rotation_euler = scale, turn
        # the master's ring lies at a height of the rig, wherever its bone is
        pose_bone.custom_shape_translation = pose_bone.bone.matrix_local.inverted() @ (Vector(at) * stud_size) if key == "Master" else at
        if key == "Master":
            pose_bone.custom_shape_scale_xyz = [factor * stud_size / max(pose_bone.bone.length, 1e-4) for factor in scale]
        pose_bone.color.palette, pose_bone.bone.color.palette = pose, bone
    return was


def _old_look(obj, was):
    for name, (scale, at, turn, sized, pose, bone, wire) in was.items():
        pose_bone = obj.pose.bones.get(name)
        if pose_bone is not None:
            pose_bone.custom_shape = obj.get("rk_shape " + name)
            pose_bone.custom_shape_scale_xyz, pose_bone.custom_shape_translation, pose_bone.custom_shape_rotation_euler = scale, at, turn
            pose_bone.use_custom_shape_bone_size, pose_bone.bone.show_wire = sized, wire
            pose_bone.color.palette, pose_bone.bone.color.palette = pose, bone


def is_weapon_bone(pose_bone):
    """A bone that is only there to hold something: named so, made by Add weapon bone, or put in a hand by the Parent tool."""
    name = pose_bone.name
    if name in R6_PARTS or name.startswith((CTRL, MCH)):
        return False
    return name.lower().startswith(("handle", "grip", "weapon")) or bool(pose_bone.bone.get("rigkit_prop")) or any(
        constraint.name.startswith("DP_") and getattr(constraint, "target", None) == pose_bone.id_data and any(part in constraint.subtarget for part in ("Arm", "Hand"))
        for constraint in pose_bone.constraints)


def take_legs(obj):
    """FK legs, and Mastery's IK, for a rig whose legs are on an IK of its own. Both go on the bone its legs copy, so
    whatever else copies that bone follows too. Its own IK and its keys stay as they are, out of sight, and the handles
    become those of zter's FK rig."""
    ways = own_ik_legs(obj)
    if ways is None:
        raise RuntimeError("This rig's legs have no IK of their own.")
    arm, stud_size, master = obj.data, stud(obj), _master_of(obj)
    frames = {way["leg"]: part_frame(obj, way["leg"]) for way in ways.values()}
    set_mode(obj, 'EDIT')
    edit_bones = arm.edit_bones
    new = _maker(edit_bones)
    for tag, way in ways.items():
        leg = edit_bones[way["leg"]]
        new(ring_name(way["leg"]), leg.head, leg.tail, like=leg)
        leg_ik.add_bones(new, leg, tag, frames[way["leg"]], stud_size, edit_bones["Torso"], edit_bones.get(master))
    set_mode(obj, 'POSE')
    _prop(obj, "rk_unparent", 1.0, "Legs ignore the torso")
    for tag in ways:
        _prop(obj, "rk_ik_" + tag, 0.0, "IK on this leg")
    _sort_added(obj)
    pose_bones, hidden, look = obj.pose.bones, [], _fk_look(obj, master)
    drawn = [arm.show_bone_custom_shapes, arm.display_type, obj.show_in_front]   # ikrig.blend shows blocks, not its shapes
    arm.show_bone_custom_shapes, arm.display_type, obj.show_in_front = True, 'OCTAHEDRAL', True
    for tag, way in ways.items():
        leg_name = way["leg"]
        pose_bones[ring_name(leg_name)].rotation_mode = pose_bones[leg_name].rotation_mode
        _follow(obj, leg_name, "Torso", master)
        _copy(obj, way["end"], ring_name(leg_name), "RK-FK")
        _finish_leg(obj, tag, leg_name, onto=way["end"])
        hidden += [bone for bone in way["bones"] if not pose_bones[bone].hide]
    for bone in hidden:
        pose_bones[bone].hide = True
    obj["rk_took"] = json.dumps({"hidden": hidden, "look": look, "drawn": drawn})
    obj["rk_snap"] = "[]"
    obj["rk_limbs"] = json.dumps(list(ways))
    obj.update_tag()
    worst = bring_legs(obj)
    if worst > switching.LIMIT:
        _give_back(obj, keep=False)
        raise SwitchError("FK would have moved the animation by %.2f studs, so nothing was changed" % worst)


def bring_legs(obj):
    """Key the FK legs of a rig that take_legs was used on, so that the open animation stands as the rig's own IK has it.
    -> the furthest a leg is from where it was, in studs"""
    scene, now, pose_bones = bpy.context.scene, bpy.context.scene.frame_current, obj.pose.bones
    ways = _ik_ways(obj)
    legs = [way["leg"] for way in ways.values()]
    channelbag = curves.channelbag(obj)
    span = curves.key_range([fcurve for fcurve in channelbag.fcurves if curves.bone_of(fcurve) is not None]) if channelbag is not None else None
    frames = range(math.floor(span[0]), math.ceil(span[1]) + 1) if span else []
    ours = [constraint for way in ways.values() for constraint in pose_bones[way["end"]].constraints if constraint.name.startswith("RK-")]
    muted = [constraint.mute for constraint in ours]
    for constraint in ours:
        constraint.mute = True
    try:
        bpy.context.view_layer.update()
        still = {ring_name(leg): pose_bones[leg].matrix.copy() for leg in legs}
        was = {frame: {ring_name(leg): matrix for leg, matrix in pose.items()} for frame, pose in _poses(obj, legs, frames).items()}
    finally:
        for constraint, was_muted in zip(ours, muted):
            constraint.mute = was_muted
    for fcurve in [fcurve for fcurve in channelbag.fcurves if fcurve.data_path.startswith('["rk_')] if channelbag is not None else []:
        channelbag.fcurves.remove(fcurve)
    for prop in mode_props(obj):
        obj[prop] = 1.0 if prop == "rk_unparent" else 0.0
    obj.update_tag()
    if channelbag is not None:
        switching.stamp(obj)
    if span:
        keyed = {ring_name(way["leg"]): switching._frames_of(channelbag, set(way["bones"])) for way in ways.values()}
        worst = _hold(obj, list(still), was, keyed)
        scene.frame_set(now)
        return worst
    bpy.context.view_layer.update()
    for leg, matrix in still.items():
        switching._apply(obj, {leg: switching._basis(pose_bones[leg], matrix)})
    bpy.context.view_layer.update()
    return 0.0


def _rename(obj, names):
    """Rename bones, in the animations too: Blender only does that in the ones that are open."""
    others = {other.animation_data.action for other in bpy.data.objects if other != obj and other.animation_data}
    for old, new in names.items():
        obj.data.bones[old].name = new
    for action in bpy.data.actions:
        if action.library is None and action not in others:
            for channelbag in switching._bags(action):
                for fcurve in channelbag.fcurves:
                    bone = curves.bone_of(fcurve)
                    if bone in names:
                        fcurve.data_path = fcurve.data_path.replace('pose.bones["%s"]' % bone, 'pose.bones["%s"]' % names[bone], 1)
                for group in channelbag.groups:   # (only how the Graph Editor lists them)
                    if group.name in names and names[group.name] not in channelbag.groups:
                        group.name = names[group.name]


def rename_old_controls(obj):
    """Rigs set up before 0.17 call their controls CTRL-IK-L_leg and CTRL-Left Leg..., which Blender's own mirroring
    can't flip: give them the names they have now (CTRL-IK-Leg.L, CTRL-Leg.L; rig_names), in every animation of the rig
    too, and in what Mastery keeps about them. Nothing moves. -> how many were renamed"""
    if obj is None or obj.type != 'ARMATURE' or "rk_limbs" not in obj or obj.library is not None:
        return 0
    bones = obj.data.bones
    renames = {}
    for tag in json.loads(obj["rk_limbs"]):
        for kind in ("IK", "Pole", "Hip"):
            old, new = leg_ik.old_control_name(kind, tag), leg_ik.control_name(kind, tag)
            if old in bones and new not in bones:
                renames[old] = new
    for bone in bones:   # FK rings
        own = bone.name[len(CTRL):] if bone.name.startswith(CTRL) and bone.get(FLAG) else None
        if own and own in bones and not bones[own].get(FLAG):
            new = ring_name(own)
            if new != bone.name and new not in bones and new not in renames.values():
                renames[bone.name] = new
    if not renames:
        return 0
    _rename(obj, renames)
    for old, new in renames.items():   # the shapes take_legs put aside, by bone name
        if "rk_shape " + old in obj:
            obj["rk_shape " + new] = obj["rk_shape " + old]
            del obj["rk_shape " + old]
    if "rk_took" in obj:
        took = json.loads(obj["rk_took"])
        took["look"] = {renames.get(name, name): look for name, look in took["look"].items()}
        took["hidden"] = [renames.get(name, name) for name in took["hidden"]]
        obj["rk_took"] = json.dumps(took)
    if "rk_snap" in obj:
        obj["rk_snap"] = json.dumps([[renames.get(control, control), part, tag] for control, part, tag in json.loads(obj["rk_snap"])])
    if "rk_switches" in obj:   # AySplash's rig: what its own IK bones were renamed to
        had = json.loads(obj["rk_switches"])
        had["names"] = {own: renames.get(control, control) for own, control in had["names"].items()}
        obj["rk_switches"] = json.dumps(had)
    for _owner, driver in older.drivers(obj):   # (Blender renames these itself; this is in case it didn't)
        for old, new in renames.items():
            if '"%s"' % old in driver.data_path:
                driver.data_path = driver.data_path.replace('"%s"' % old, '"%s"' % new)
    obj.update_tag()
    return len(renames)


@persistent
def _rename_old_rigs(*_args):
    for obj in bpy.data.objects:
        try:
            rename_old_controls(obj)
        except Exception as error:   # a file that won't take it still opens
            print("Mastery: could not rename the IK controls of %s: %s" % (obj.name, error))


def _cross_hands(obj, right):
    """That rig's HandFollow switches each free the other hand from its arm (a slip in the rig). right: undo the mix-up."""
    anim = obj.data.animation_data
    for driver in anim.drivers if anim is not None else ():
        for side, hand in (("L", "LeftHand"), ("R", "RightHand")):
            if driver.data_path == 'bones["%s"].use_inherit_rotation' % hand:
                for variable in driver.driver.variables:
                    variable.targets[0].data_path = 'pose.bones["Settings"]["HandFollow.%s"]' % (side if right else "RL"[side == "R"])
    obj.data.update_tag()


def use_own_switches(obj):
    """Let Mastery's FK / IK work the switches of AySplash's rig. Its bones, shapes and constraints stay: the IK controls
    get the names switching.py knows, and drivers turn its Settings."""
    settings, anim = obj.pose.bones["Settings"], obj.animation_data
    if any(curves.bone_of(fcurve) == "Settings" and any('["%s"]' % switch_name in fcurve.data_path for row in OWN_SWITCHES.values() for switch_name in (row[0], row[2]))
           for fcurve in curves.fcurves(obj)):
        raise RuntimeError("This animation keys the rig's own FK / IK switches. Use those")
    action = anim.action if anim is not None else None
    set_mode(obj, 'POSE')
    keep = {switch_name: bool(settings[switch_name]) for row in OWN_SWITCHES.values() for switch_name in (row[0], row[2])}
    names, snaps = {}, []
    for tag, (switch_, on, follow, with_it, hand, pole) in OWN_SWITCHES.items():
        names[hand], names[pole] = leg_ik.control_name("IK", tag), leg_ik.control_name("Pole", tag)
        parts = R15_LIMBS[tuple(tag.split("_"))]
        snaps += [[names[hand], parts[-1], tag], [names[pole], parts[0], tag]]
        _prop(obj, "rk_ik_" + tag, float(keep[switch_] == bool(on)), "IK on this limb")
    _rename(obj, names)
    for tag, (switch_, on, follow, with_it, _, _) in OWN_SWITCHES.items():
        for switch_name, yes in ((switch_, on), (follow, with_it)):
            _drive(obj, settings, "ik > 0.5" if yes else "ik < 0.5", '["%s"]' % switch_name, ik="rk_ik_" + tag)
    _cross_hands(obj, True)
    obj["rk_switches"] = json.dumps({"names": names, "keep": keep, "hidden": settings.hide})
    settings.hide = True   # its boxes say what Mastery does now
    obj["rk_snap"], obj["rk_limbs"] = json.dumps(snaps), json.dumps(list(OWN_SWITCHES))
    obj.update_tag()
    bpy.context.view_layer.update()
    if action is not None:
        switching.stamp(obj)


def _leave_own_switches(obj):
    """AySplash's rig as it came: every animation goes back to the modes it had before. -> 0, or what moved (studs)"""
    switching.drop_head(obj, _actions_of(obj))
    had, settings, anim, worst = json.loads(obj["rk_switches"]), obj.pose.bones["Settings"], obj.animation_data, 0.0
    modes = {"rk_ik_" + tag: float(had["keep"][row[0]] == bool(row[1])) for tag, row in OWN_SWITCHES.items()}
    open_one = (anim.action, anim.action_slot_handle) if curves.channelbag(obj) is not None else None
    for action, slot in _actions_of(obj) or [(None, 0)]:
        if action is not None:
            anim.action = action
            anim.action_slot_handle = slot
        try:
            worst = max(worst, switching.switch(obj, modes, True, limit=1e9, fill=True))
        finally:
            channelbag = curves.channelbag(obj)
            for fcurve in [fcurve for fcurve in channelbag.fcurves if fcurve.data_path.startswith('["rk_')] if channelbag is not None else []:
                channelbag.fcurves.remove(fcurve)
    if open_one is not None:
        anim.action, anim.action_slot_handle = open_one
    older.remove_drivers(obj, _is_ours)
    _cross_hands(obj, False)
    for switch_name, value in had["keep"].items():
        settings[switch_name] = value
    settings.hide = had["hidden"]
    _rename(obj, {new: old for old, new in had["names"].items()})
    for prop in [prop for prop in obj.keys() if prop.startswith("rk_")]:
        del obj[prop]
    obj.update_tag()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    return worst


def _give_back(obj, keep=True):
    """Take FK and Mastery's IK off again: the legs are back on the rig's own IK. keep: an animation that was changed
    meanwhile is keyed on that IK's controls; one that wasn't still has its keys.
    -> the furthest a leg is from where it was, in studs"""
    scene, now, arm, anim, pose_bones = bpy.context.scene, bpy.context.scene.frame_current, obj.data, obj.animation_data, obj.pose.bones
    set_mode(obj, 'POSE')
    ways, took = _ik_ways(obj), json.loads(obj["rk_took"])
    legs = [way["leg"] for way in ways.values()]
    bpy.context.view_layer.update()
    still = {leg: pose_bones[leg].matrix.copy() for leg in legs}
    open_one = (anim.action, anim.action_slot_handle) if anim is not None and curves.channelbag(obj) is not None else None
    todo = []

    def use(action, slot):
        anim.action = action
        anim.action_slot_handle = slot
    for action, slot in _actions_of(obj):
        use(action, slot)
        channelbag = curves.channelbag(obj)
        span = curves.key_range([fcurve for fcurve in channelbag.fcurves if curves.bone_of(fcurve) is not None])
        frames = range(math.floor(span[0]), math.ceil(span[1]) + 1) if span and keep else []
        keyed = {tag: switching._frames_of(channelbag, {ring_name(way["leg"]), leg_ik.control_name("IK", tag), leg_ik.control_name("Pole", tag)}) for tag, way in ways.items()}
        todo.append((action, slot, _poses(obj, legs, frames), keyed))
    for action, slot, _, _ in todo:
        use(action, slot)
        _from_controls(obj, set())

    older.remove_drivers(obj, _is_ours)
    for way in ways.values():
        for constraint in [constraint for constraint in pose_bones[way["end"]].constraints if constraint.name.startswith("RK-")]:
            pose_bones[way["end"]].constraints.remove(constraint)
    _old_look(obj, took["look"])
    arm.show_bone_custom_shapes, arm.display_type, obj.show_in_front = took["drawn"]
    for bone in took["hidden"]:
        if bone in pose_bones:
            pose_bones[bone].hide = False
    set_mode(obj, 'EDIT')
    for bone in [bone for bone in arm.edit_bones if _added(bone)]:
        arm.edit_bones.remove(bone)
    set_mode(obj, 'POSE')
    for collection in [collection for collection in arm.collections_all
                       if collection.name in ADDED and not len(collection.bones) and not len(collection.children)]:
        arm.collections.remove(collection)
    for prop in [prop for prop in obj.keys() if prop.startswith("rk_")]:
        del obj[prop]
    obj.update_tag()

    worst = 0.0
    for action, slot, was, keyed in todo:
        use(action, slot)
        for tag, way in ways.items() if was else ():
            worst = max(worst, _fit_own_ik(obj, tag, way, was, keyed[tag]))
    if open_one is not None:
        use(*open_one)
    scene.frame_set(now)
    if keep and (open_one is None or not todo or not todo[0][2]):   # nothing is animated: only this pose
        for tag, way in ways.items():
            bpy.context.view_layer.update()
            if switching.off(obj, {way["leg"]: still[way["leg"]]}, {way["leg"]: obj.pose.bones[way["leg"]].matrix}, stud(obj)) > switching.SAME:
                switching._apply(obj, _own_ik_at(obj, tag, way, still[way["leg"]]))
        bpy.context.view_layer.update()
    return worst


def _own_ik_at(obj, tag, way, pose):
    """Where the controls of the rig's own IK go for its leg to stand at pose."""
    targets = leg_ik.targets(obj, way["leg"], tag, pose, stud(obj), way)
    pose_bones = obj.pose.bones
    bases = {name: switching._basis(pose_bones[name], matrix, targets[way["foot"]] if name == way["pole"] and pose_bones[name].parent == pose_bones[way["foot"]] else None)
           for name, matrix in targets.items()}
    bases[way["hip"]] = Matrix.Translation(bases[way["hip"]].translation)
    return bases


def _fit_own_ik(obj, tag, way, was, hold):
    """Key the rig's own IK where a leg is not as it was. -> the furthest it still is from that"""
    scene, stud_size, pose_bones, leg, frames = bpy.context.scene, stud(obj), obj.pose.bones, way["leg"], sorted(was)

    def miss():
        distances = {}
        for frame in frames:
            scene.frame_set(frame)
            distances[frame] = switching.off(obj, {leg: was[frame][leg]}, {leg: pose_bones[leg].matrix}, stud_size)
        return distances
    far = miss()
    if max(far.values()) <= switching.SAME:
        return max(far.values())
    mine, rows = [pose_bones[bone] for bone in (way["foot"], way["pole"], way["hip"]) if bone], {}
    for frame in frames:
        scene.frame_set(frame)
        bases = _own_ik_at(obj, tag, way, was[frame][leg])
        for pose_bone in mine:
            row = rows.setdefault(pose_bone.name, [])
            row.append(switching._values(pose_bone, bases[pose_bone.name], row[-1] if row else None))
    cols, hold = {bone: list(zip(*values)) for bone, values in rows.items()}, set(hold)
    for _ in range(6):
        knots = switching._key(obj, mine, cols, frames, hold, stud_size)
        far = miss()
        more = {frame for frame, distance in far.items() if distance > switching.SAME and frame not in knots}
        if not more:
            break
        hold |= more
    return max(far.values())


def _reset(obj, names):
    for name in names:
        obj.pose.bones[name].matrix_basis = Matrix.Identity(4)


def _to_controls(obj):
    """Hand the rig's own curves to its rings. Same rest pose, same parents: the same numbers."""
    channelbag = curves.channelbag(obj)
    for fcurve in list(channelbag.fcurves) if channelbag is not None else []:
        bone = curves.bone_of(fcurve)
        if bone is None or ring_name(bone) not in obj.data.bones:
            continue
        path = fcurve.data_path.replace('pose.bones["%s"]' % bone, 'pose.bones["%s"]' % (ring_name(bone)), 1)
        there = channelbag.fcurves.find(path, index=fcurve.array_index)
        if there is not None:
            channelbag.fcurves.remove(there)
        fcurve.data_path = path
        fcurve.group = channelbag.groups.get(ring_name(bone)) or channelbag.groups.new(ring_name(bone))


@contextlib.contextmanager
def receiving(obj):
    """Around an import that keys the rig's own bones: on a rig with controls the keys end up on the controls."""
    if not has_controls(obj):
        yield
        return
    from .switching import switch as turn
    own = [pose_bone for pose_bone in obj.pose.bones if not pose_bone.bone.get(FLAG)]
    free = obj.get("rk_unparent", 0.0)
    head = obj.data.bones.get(ring_name("Head"))
    head_free = head is not None and not head.use_inherit_rotation
    if head_free and switching.HEAD not in obj:   # (its old animations keep a head that doesn't inherit)
        try:
            switching.add_head(obj)
        except SwitchError:
            pass
    if obj.animation_data is not None:
        switching.stamp(obj)   # its old animations were made in the mode it is in now
    cons = [constraint for pose_bone in own for constraint in pose_bone.constraints if constraint.name.startswith("RK-")]
    for constraint in cons:
        constraint.mute = True
    for prop in mode_props(obj):
        obj[prop] = 0.0
    if switching.HEAD in obj:
        obj[switching.HEAD] = 0.0
    elif head is not None:
        head.use_inherit_rotation = True
    try:
        yield
        for name in [bone.name for bone in joints(obj)]:
            if ring_name(name) in obj.pose.bones:
                obj.pose.bones[ring_name(name)].rotation_mode = obj.pose.bones[name].rotation_mode
        _to_controls(obj)
        channelbag = curves.channelbag(obj)
        ik_controls = [pose_bone.name for pose_bone in obj.pose.bones if pose_bone.name.startswith(IK_CTRL)]
        # the keys that just came in are FK ones; the importer also bakes something onto whatever an IK solver aims at
        for fcurve in [fcurve for fcurve in channelbag.fcurves if fcurve.data_path.startswith('["rk_') or curves.bone_of(fcurve) in ik_controls] if channelbag else []:
            channelbag.fcurves.remove(fcurve)
        _reset(obj, ik_controls)
        for prop in mode_props(obj):
            obj[prop] = 0.0
        if switching.HEAD in obj:
            obj[switching.HEAD] = 0.0
        switching.stamp(obj)
    finally:
        for constraint in cons:
            constraint.mute = False
        _reset(obj, [pose_bone.name for pose_bone in own if ring_name(pose_bone.name) in obj.data.bones])
        obj.update_tag()
        bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    if free > 0.5:
        turn(obj, {"rk_unparent": 1.0}, True)
    if head_free and switching.HEAD in obj:
        turn(obj, {switching.HEAD: 1.0}, True)


# ---------------------------------------------------------------- taking the controls off

def _actions_of(obj):
    """(action, slot handle) of every animation made on these controls: the open one first."""
    anim = obj.animation_data
    if anim is None:
        return []
    mine = (anim.action, anim.action_slot_handle) if curves.channelbag(obj) is not None else None
    used = {other.animation_data.action for other in bpy.data.objects if other != obj and other.animation_data}
    twins = any(other != obj and other.type == 'ARMATURE' and has_controls(other) for other in bpy.data.objects)
    own = {bone.name for bone in obj.data.bones if bone.name.startswith(CTRL) and _added(bone)}   # (a finger's keys don't make it one)
    found = [mine] if mine is not None else []
    for action in bpy.data.actions:
        if action.library is not None or action in used:
            continue
        names = {slot.handle: slot.identifier[2:] for slot in action.slots}
        for channelbag in switching._bags(action):
            if (action, channelbag.slot_handle) == mine or twins and names.get(channelbag.slot_handle) != obj.name:
                continue
            if any(fcurve.data_path.startswith('["rk_') or curves.bone_of(fcurve) in own for fcurve in channelbag.fcurves):
                found.append((action, channelbag.slot_handle))
    return found


def _poses(obj, names, frames):
    poses = {}
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        poses[frame] = {name: obj.pose.bones[name].matrix.copy() for name in names}
    return poses


def _from_controls(obj, names):
    """The rings' curves back on the rig's own bones; those of everything else this module added go."""
    channelbag = curves.channelbag(obj)
    flagged = {bone.name for bone in obj.data.bones if _added(bone)}
    for fcurve in list(channelbag.fcurves):
        control = curves.bone_of(fcurve)
        if control is None and not fcurve.data_path.startswith('["rk_') or control is not None and control not in flagged:
            continue
        own = bone_of_ring(control, obj.data.bones) if control is not None else None
        if own not in names:
            channelbag.fcurves.remove(fcurve)
            continue
        path = fcurve.data_path.replace('pose.bones["%s"]' % control, 'pose.bones["%s"]' % own, 1)
        there = channelbag.fcurves.find(path, index=fcurve.array_index)
        if there is not None:
            channelbag.fcurves.remove(there)
        fcurve.data_path = path
        fcurve.group = channelbag.groups.get(own) or channelbag.groups.new(own)
    for group in [group for group in channelbag.groups if not len(group.channels)]:
        channelbag.groups.remove(group)


def _hold(obj, names, was, keyed, sparse=()):
    """Key the bones that are not where was ({frame: {bone: matrix}}) has them, so that they are.
    sparse: bones keyed only on their keyed frames (an own rig's legs coming off IK): nothing baked, and they are
    measured there only."""
    stud_size, frames, scene, pose_bones = stud(obj), sorted(was), bpy.context.scene, obj.pose.bones
    sparse = {name: sorted(f for f in {round(frame) for frame in keyed.get(name, ())} if f in was) for name in sparse}

    def off(frame, name):
        return switching.off(obj, {name: was[frame][name]}, {name: pose_bones[name].matrix}, stud_size)

    def counts(frame, name):
        return name not in sparse or frame in sparse[name]
    bad = set()
    for frame in frames:
        scene.frame_set(frame)
        bad |= {name for name in names if name not in bad and counts(frame, name) and off(frame, name) > switching.SAME}

    def hold_sparse(name):
        pose_bone, rows, last = pose_bones[name], {}, None
        for frame in sparse[name]:
            scene.frame_set(frame)
            last = rows[frame] = switching._values(pose_bone, switching._basis(pose_bone, was[frame][name]), last)
        channelbag = curves.channelbag(obj)
        for channel, (data_path, index) in enumerate(switching._channels(pose_bone)):
            path = pose_bone.path_from_id(data_path)
            fcurve = channelbag.fcurves.find(path, index=index)
            if fcurve is None:
                fcurve = channelbag.fcurves.new(path, index=index)
                fcurve.group = channelbag.groups.get(name) or channelbag.groups.new(name)
            switching._set_keys(fcurve, {frame: row[channel] for frame, row in rows.items()})

    def hold_all(name):
        pose_bone, rows, hold = pose_bones[name], [], set(keyed.get(name, ()))
        for frame in frames:
            scene.frame_set(frame)
            parent_pose = was[frame].get(pose_bone.parent.name) if pose_bone.parent is not None else None
            rows.append(switching._values(pose_bone, switching._basis(pose_bone, was[frame][name], parent_pose), rows[-1] if rows else None))
        for _ in range(6):   # as a switch does it: keys, a look at them, and more where the frames between drift
            switching._key(obj, [pose_bone], {name: list(zip(*rows))}, frames, hold, stud_size)
            more = set()
            for frame in frames:
                scene.frame_set(frame)
                if off(frame, name) > switching.SAME:
                    more.add(frame)
            if not more - hold:
                break
            hold |= more

    def moved(name):   # it was right, but what it hangs on is somewhere else now
        for frame in frames:
            scene.frame_set(frame)
            if counts(frame, name) and off(frame, name) > switching.SAME:
                return True
        return False
    for name in sorted(names, key=lambda name: depth(obj.data.bones[name])):   # the torso before the limbs that hang on it
        if name in bad or any(parent.name in bad for parent in obj.data.bones[name].parent_recursive) and moved(name):
            bad.add(name)
            (hold_sparse if name in sparse else hold_all)(name)
    worst = 0.0
    for frame in frames:
        scene.frame_set(frame)
        worst = max([worst] + [off(frame, name) for name in names if counts(frame, name)])
    return worst


@noise.quiet
def remove(obj):
    """Take off everything Mastery added. The rig's own bones get the animation, of every action made on the controls.
    -> the furthest any part is from where it was, in studs"""
    rename_old_controls(obj)
    if switching.HEAD in obj and switching.head_name(obj) == "Head":   # the rig's own bone: it stays
        switching.drop_head(obj, _actions_of(obj))
    if "rk_took" in obj:
        return _give_back(obj)
    if "rk_switches" in obj:
        return _leave_own_switches(obj)
    scene, now, arm, anim = bpy.context.scene, bpy.context.scene.frame_current, obj.data, obj.animation_data
    set_mode(obj, 'POSE')
    # (an own rig's legs hang on nothing, so they are not among the joints)
    legs = [limb_bones[0] for limb_key, limb_bones in R6_LIMBS.items() if "rk_ik_%s_%s" % limb_key in obj and limb_bones[0] in arm.bones]
    names = [bone.name for bone in sorted({*joints(obj), *(arm.bones[name] for name in legs)}, key=lambda bone: (depth(bone), bone.name))]
    open_one = (anim.action, anim.action_slot_handle) if anim is not None and curves.channelbag(obj) is not None else None
    todo, modes = [], {limb_key: obj[limb_key] for limb_key in mode_props(obj)}
    still = {name: obj.pose.bones[name].matrix.copy() for name in names}

    def use(action, slot):
        anim.action = action
        anim.action_slot_handle = slot
    for action, slot in _actions_of(obj):
        use(action, slot)
        channelbag = curves.channelbag(obj)
        span = curves.key_range([fcurve for fcurve in channelbag.fcurves if curves.bone_of(fcurve) is not None])
        frames = range(math.floor(span[0]), math.ceil(span[1]) + 1) if span else []
        keyed = {name: switching._frames_of(channelbag, {name, ring_name(name)}) for name in names}
        for (side, limb), limb_bones in [*R6_LIMBS.items(), *R15_LIMBS.items()]:   # a limb in IK was keyed on its foot or hand
            tag = "%s_%s" % (side, limb)
            ik_keyed = switching._frames_of(channelbag, {leg_ik.control_name("IK", tag), leg_ik.control_name("Pole", tag)})
            for name in limb_bones:
                if name in keyed and "rk_ik_" + tag in obj:
                    keyed[name] = sorted({*keyed[name], *ik_keyed})
        todo.append((action, slot, _poses(obj, names, frames), keyed))
    for prop, value in modes.items():
        obj[prop] = value
    for action, slot, _, _ in todo:
        use(action, slot)
        _from_controls(obj, set(names))

    older.remove_drivers(obj, _is_ours)
    _give_back_follow(obj)
    colls = json.loads(obj.get("rk_colls", "{}"))
    for name in names:
        pose_bone = obj.pose.bones[name]
        for constraint in [constraint for constraint in pose_bone.constraints if constraint.name.startswith("RK-")]:
            pose_bone.constraints.remove(constraint)
        pose_bone.hide = False
        if ring_name(name) in obj.pose.bones:
            pose_bone.rotation_mode = obj.pose.bones[ring_name(name)].rotation_mode
            for collection in list(pose_bone.bone.collections):
                collection.unassign(pose_bone.bone)
            for collection_name in colls.get(name, []):
                (arm.collections_all.get(collection_name) or arm.collections.new(collection_name)).assign(pose_bone.bone)
    set_mode(obj, 'EDIT')
    for bone in [bone for bone in arm.edit_bones if _added(bone)]:
        arm.edit_bones.remove(bone)
    set_mode(obj, 'POSE')
    for collection in [collection for collection in arm.collections_all
                       if collection.name in ADDED and not len(collection.bones) and not len(collection.children)]:
        arm.collections.remove(collection)
    for limb_key in [limb_key for limb_key in obj.keys() if limb_key.startswith("rk_")]:
        del obj[limb_key]
    obj.update_tag()

    worst = 0.0
    for action, slot, was, keyed in todo:
        use(action, slot)
        if was:
            worst = max(worst, _hold(obj, names, was, keyed, legs))
        if action.name.endswith(" (controls)"):
            action.name = action.name[:-len(" (controls)")] + " (no controls)"
    if open_one is not None:
        use(*open_one)
    scene.frame_set(now)
    if open_one is None or not todo[0][2]:   # nothing is animated: only this pose
        for name in names:
            switching._apply(obj, {name: switching._basis(obj.pose.bones[name], still[name])})
            bpy.context.view_layer.update()
    return worst


# ---------------------------------------------------------------- switching without a jump

def capture(obj):
    return {bone.name: obj.pose.bones[bone.name].matrix.copy() for bone in joints(obj)}


def match(obj, pose_bone, target):
    """Pose a control so it ends up at target, whatever it follows (parents and Child Of multiply on the left)."""
    bpy.context.view_layer.update()
    try:
        basis = pose_bone.matrix_basis @ pose_bone.matrix.inverted() @ target
    except ValueError:
        return
    location, rotation, _ = basis.decompose()
    pose_bone.matrix_basis = Matrix.LocRotScale(location, rotation, None)
    bpy.context.view_layer.update()


def snap_ik(obj, limb, pose):
    """Line up the IK controls of a limb with a real knee or elbow to a captured pose."""
    rest = obj.data.bones
    for ctrl, part, tag in json.loads(obj["rk_snap"]):
        if tag != limb:
            continue
        there = pose[part] @ rest[part].matrix_local.inverted() @ rest[ctrl].matrix_local   # carried along by the part
        match(obj, obj.pose.bones[ctrl], there)
        if ctrl.startswith(CTRL + "Pole-") and obj["rk_ik_" + tag] > 0.5:
            # what is left is a roll about the line from hip to foot: measure it and take it out
            hip = pose[part].translation
            line = (obj.pose.bones[leg_ik.control_name("IK", tag)].head - hip).normalized()
            for _ in range(4):
                turn_left = (pose[part] @ obj.pose.bones[part].matrix.inverted()).to_quaternion()
                roll = 2 * math.atan2(Vector(turn_left[1:]).dot(line), turn_left.w)
                roll = (roll + math.pi) % math.tau - math.pi
                if abs(roll) < 1e-3:
                    break
                turn = Matrix.Translation(hip) @ Matrix.Rotation(roll, 4, line) @ Matrix.Translation(-hip)
                there = turn @ there
                match(obj, obj.pose.bones[ctrl], there)


def below_floor(obj, pose):
    """Whether a foot of this pose is under what Feet stop at the floor allows."""
    rest = obj.data.bones
    for ctrl, part, _ in json.loads(obj["rk_snap"]):
        constraint = obj.pose.bones[ctrl].constraints.get("RK-Floor")
        if constraint is not None:
            matrix = pose[part] @ rest[part].matrix_local.inverted() @ rest[ctrl].matrix_local
            if (obj.matrix_world @ matrix.translation).z < constraint.min_z - 1e-3:
                return True
    return False


def switch(obj, values, whole_clip):
    """switching.switch, letting feet through the floor where the animation has them there.
    -> False if it had to"""
    rename_old_controls(obj)
    ok = True
    if obj.get("rk_floor", 0.0) > 0.5 and any(value and prop.endswith("_leg") for prop, value in values.items()):
        scene, now = bpy.context.scene, bpy.context.scene.frame_current
        span = curves.key_range(curves.bone_fcurves(obj))
        frames = range(int(span[0]) if whole_clip else now, math.ceil(span[1]) + 1) if span else []
        with shared.alone(obj):
            for frame in frames or [now]:
                if span:
                    scene.frame_set(frame)
                if below_floor(obj, capture(obj)):
                    ok = False
                    break
        if span:
            scene.frame_set(now)
        if not ok:
            obj["rk_floor"] = 0.0
            obj.update_tag()
    try:
        switching.switch(obj, values, whole_clip)
    except Exception:
        if not ok:
            obj["rk_floor"] = 1.0
        raise
    return ok


def set_rig_mode(obj, mode, whole_clip, follow=None):
    """mode FK or IK; follow: FK legs ignore the torso (1, unparented) or go with it (0, parented), None = as they are."""
    rename_old_controls(obj)
    if (mode == 'IK' or follow is not None) and own_controls(obj):
        add_own_ik(obj)
    if follow is not None and "rk_own" in obj:
        add_own_follow(obj)
    _dress_old(obj)
    values = {}
    for prop in mode_props(obj):
        if prop.endswith("_leg"):
            values[prop] = 1.0 if mode == 'IK' else 0.0
        elif prop.endswith("_arm") and mode != 'IK':
            values[prop] = 0.0
    worst = switch(obj, values, whole_clip) if values else 0.0
    if follow is not None and "rk_unparent" in obj:   # on its own after: only the legs' own keys change, none are added
        worst = max(worst, switch(obj, {"rk_unparent": float(follow)}, whole_clip))
    return worst if values or follow is not None else True


def can_turn_head(obj):
    """Is there a head whose Inherit Rotation can be switched: on Mastery's controls, or on a rig with its own?"""
    return obj is not None and (has_controls(obj) or own_controls(obj)) and switching.head_name(obj) is not None


def head_free(obj):
    """Whether the head ignores the torso's rotation on this frame"""
    return switching.head_free_at(obj, switching.head_name(obj), bpy.context.scene.frame_current)


def turn_head(obj, free, whole_clip):
    """The head on its own (free) or turning with the torso, and the animation as it was on the head's keys."""
    set_mode(obj, 'POSE')
    switching.switch(obj, {switching.HEAD: float(free)}, whole_clip)
    return True


def current_mode(obj):
    return 'IK' if any(obj[prop] > 0.5 for prop in mode_props(obj) if prop != "rk_unparent") else 'FK'


# ---------------------------------------------------------------- prop bones

def add_prop(obj, hold, name):
    """A bone for something held, on a body part's grip. Studio makes a joint for it (Send joints)."""
    arm = obj.data
    stud_size = stud(obj)
    if hold in ("Right Arm", "Left Arm", "RightHand", "LeftHand") and "transform" in arm.bones[hold]:
        middle, up, front = part_frame(obj, hold)
        grip = middle - up * (stud_size if "Arm" in hold else 0.15 * stud_size)
    else:
        grip, front = arm.bones[hold].tail_local.copy(), Vector((0, -1, 0))
    base, number = name, 2
    while name in arm.bones:
        name, number = "%s%d" % (base, number), number + 1
    set_mode(obj, 'EDIT')
    bone = arm.edit_bones.new(name)
    bone.head, bone.tail = grip, grip + front * 0.6 * stud_size
    bone.parent = arm.edit_bones[hold]
    bone.use_deform = False
    bone["rigkit_prop"] = 1
    set_mode(obj, 'POSE')
    pose_bone = obj.pose.bones[name]
    pose_bone.rotation_mode = 'QUATERNION'
    _style(pose_bone, "prop", COLORS["PROP"], 1.6)
    _collection(arm, "Props", True).assign(arm.bones[name])
    for each in obj.pose.bones:
        each.select = each == pose_bone
    arm.bones.active = arm.bones[name]
    return name


def props_of(obj):
    return [bone.name for bone in obj.data.bones if bone.get("rigkit_prop")]


# ---------------------------------------------------------------- operators

class _RigOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return rig_of(context) is not None


class _ControlsOp(_RigOp):
    @classmethod
    def poll(cls, context):
        return has_controls(rig_of(context))


class RIGKIT_OT_controls_add(_RigOp, bpy.types.Operator):
    """Add controls to pose with, in FK. An animation on the rig moves onto them; what Studio gets stays the same"""
    bl_idname = "rig_kit.controls_add"
    bl_label = "Add Controls"

    def execute(self, context):
        obj = rig_of(context)
        if has_controls(obj):
            self.report({'INFO'}, "This rig already has controls")
            return {'CANCELLED'}
        try:
            kind = build(obj)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "Controls on %s (%s)" % (obj.name, kind))
        return {'FINISHED'}


def _turn(operator, context, go):
    """Run a switch from a button: nothing is left half done, and what happened is said."""
    whole = context.window_manager.rigkit_switch == 'CLIP'
    try:
        if not go(whole):
            operator.report({'INFO'}, FLOOR_NOTE)
    except SwitchError as error:
        operator.report({'ERROR'}, str(error))
        return {'CANCELLED'}
    return {'FINISHED'}


class RIGKIT_OT_controls_mode(_RigOp, bpy.types.Operator):
    """FK: you turn each arm and leg. IK: feet stay planted, and you move the feet and the body. The first click puts
    controls on the rig; after that it switches, and the animation stays the same. A leg without keys gets
    none: key it first if it has to keep how it moves"""
    bl_idname = "rig_kit.controls_mode"
    bl_label = "Rig Mode"

    mode: bpy.props.EnumProperty(items=[(k, v, "") for k, v in MODES] + [(k, v, "") for k, v, _u in FOLLOW_MODES])

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and (posed_by(obj) is None or own_ik_legs(obj) is not None or own_switches(obj))

    def execute(self, context):
        obj = rig_of(context)
        follow = next((free for mode_id, _label, free in FOLLOW_MODES if mode_id == self.mode), None)
        if follow is not None:
            if not can_follow(obj):
                self.report({'INFO'}, "This rig's legs can't be unparented here")
                return {'CANCELLED'}
            fresh = not has_controls(obj) and not own_controls(obj)
            if fresh:
                try:
                    build(obj)
                except RuntimeError as error:
                    self.report({'ERROR'}, str(error))
                    return {'CANCELLED'}
            done = _turn(self, context, lambda whole: set_rig_mode(obj, 'FK', whole or fresh, follow))
            return {'FINISHED'} if fresh else done
        if own_ik_legs(obj) is not None:
            if self.mode == 'IK':
                self.report({'INFO'}, "Its legs are on the rig's own IK already")
                return {'CANCELLED'}
            try:
                take_legs(obj)
            except RuntimeError as error:
                self.report({'ERROR'}, str(error))
                return {'CANCELLED'}
            return {'FINISHED'}
        if own_switches(obj):
            try:
                use_own_switches(obj)
            except RuntimeError as error:
                self.report({'ERROR'}, str(error))
                return {'CANCELLED'}
            _turn(self, context, lambda whole: set_rig_mode(obj, self.mode, True))
            return {'FINISHED'}
        fresh = not has_controls(obj) and not own_controls(obj)
        if fresh:
            try:
                build(obj)
            except RuntimeError as error:
                self.report({'ERROR'}, str(error))
                return {'CANCELLED'}
            if self.mode == 'FK':
                return {'FINISHED'}
        done = _turn(self, context, lambda whole: set_rig_mode(obj, self.mode, whole or fresh))
        return {'FINISHED'} if fresh else done   # the controls are on, whatever the switch said


class RIGKIT_OT_controls_remove(_ControlsOp, bpy.types.Operator):
    """Take Mastery's controls off this rig. The animation stays, on the rig's own bones"""
    bl_idname = "rig_kit.controls_remove"
    bl_label = "Remove Controls"

    def execute(self, context):
        worst = remove(rig_of(context))
        if worst > switching.LIMIT:
            self.report({'WARNING'}, "Controls removed, but a part moved by up to %.2f studs. Ctrl+Z brings them back" % worst)
        elif own_switches(rig_of(context)):
            self.report({'INFO'}, "The rig is back on its own switches")
        elif own_ik_legs(rig_of(context)) is not None:
            self.report({'INFO'}, "The legs are on the rig's own IK again")
        else:
            self.report({'INFO'}, "Controls removed; the animation is on the rig's own bones")
        return {'FINISHED'}


class RIGKIT_OT_rig_remove(bpy.types.Operator):
    """Take this rig out of the scene for good: the armature, its meshes and parts, and their data. Its animation stays in the file"""
    bl_idname = "rig_kit.rig_remove"
    bl_label = "Remove Rig"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return rig_of(context) is not None

    def invoke(self, context, event):
        return older.ask(context, self, event, title="Remove %s from the scene?" % rig_of(context).name,
                                                     message="The rig and its meshes leave the file. Its animation stays.",
                                                     confirm_text="Remove", icon='WARNING')

    def execute(self, context):
        from . import shared
        obj = rig_of(context)
        name = obj.name
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        objects, _removed, kept = shared.delete_whole(obj, take_actions=False)
        hud.tag_redraw()
        said = "Removed %s: %d object%s" % (name, objects, "" if objects == 1 else "s")
        if kept:
            said += "; %d action%s kept with a fake user" % (kept, "" if kept == 1 else "s")
        self.report({'INFO'}, said)
        return {'FINISHED'}


class RIGKIT_OT_controls_limb(_ControlsOp, bpy.types.Operator):
    """IK on or off for one limb; the animation stays the same"""
    bl_idname = "rig_kit.controls_limb"
    bl_label = "Limb IK"

    limb: bpy.props.StringProperty()

    def execute(self, context):
        obj = rig_of(context)
        prop = "rk_ik_" + self.limb
        return _turn(self, context, lambda whole: switch(obj, {prop: 0.0 if obj[prop] > 0.5 else 1.0}, whole))


class RIGKIT_OT_controls_follow(_ControlsOp, bpy.types.Operator):
    """Whether FK legs move with the torso; the animation stays the same"""
    bl_idname = "rig_kit.controls_follow"
    bl_label = "Legs Follow Torso"

    def execute(self, context):
        obj = rig_of(context)
        return _turn(self, context, lambda whole: switch(obj, {"rk_unparent": 0.0 if obj["rk_unparent"] > 0.5 else 1.0}, whole))


class RIGKIT_OT_controls_head(_RigOp, bpy.types.Operator):
    """On: the head turns with the torso. Off: it keeps its own turn, whatever the torso does. The head's keys keep the
    head where it is, and every animation remembers its own choice"""
    bl_idname = "rig_kit.controls_head"
    bl_label = "Head Inherits Rotation"

    @classmethod
    def poll(cls, context):
        return can_turn_head(rig_of(context))

    def execute(self, context):
        obj = rig_of(context)
        return _turn(self, context, lambda whole: turn_head(obj, not head_free(obj), whole or not has_controls(obj)))


class RIGKIT_OT_controls_option(_ControlsOp, bpy.types.Operator):
    """Turn this on or off"""
    bl_idname = "rig_kit.controls_option"
    bl_label = "Rig Option"

    prop: bpy.props.StringProperty()

    def execute(self, context):
        obj = rig_of(context)
        obj[self.prop] = 0.0 if obj[self.prop] > 0.5 else 1.0
        obj.update_tag()
        context.view_layer.update()
        return {'FINISHED'}


class RIGKIT_OT_prop_add(_RigOp, bpy.types.Operator):
    """Add a bone for a weapon or prop, held by the active body part (the right hand if none is).
    Send joints makes its joint in Studio"""
    bl_idname = "rig_kit.prop_add"
    bl_label = "Add Weapon Bone"

    name: bpy.props.StringProperty(name="Name", default="Handle")

    def invoke(self, context, event):
        return older.ask(context, self, width=240)

    def execute(self, context):
        obj = rig_of(context)
        pose_bone = context.active_pose_bone
        hold = pose_bone.name if pose_bone is not None and pose_bone.id_data == obj else ""
        hold = bone_of_ring(hold, obj.data.bones) or hold
        bones = obj.data.bones
        if hold not in bones or bones[hold].get(FLAG) or bones[hold].parent is None:
            hold = next((candidate for candidate in ("Right Arm", "RightHand") if candidate in bones), "")
        if not hold:
            self.report({'ERROR'}, "Click the bone that holds it first")
            return {'CANCELLED'}
        name = add_prop(obj, hold, self.name.strip() or "Handle")
        self.report({'INFO'}, "Added %s on %s" % (name, hold))
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel


# 44x46 boxes, y down: a torso turning off its legs, feet held by their boxes while the hip drops
PICS = {
    # FK with the legs off the torso: a gap between them
    'FK_FREE': [[(22, 6), (22, 18)], [(12, 18), (32, 18)], [(16, 25), (14, 41)], [(28, 25), (30, 41)],
                [(13, 22), (19, 22)], [(25, 22), (31, 22)]],
    # FK with the legs hanging from the torso: joined
    'FK_PARENT': [[(22, 6), (22, 18)], [(12, 18), (32, 18)], [(16, 18), (14, 41)], [(28, 18), (30, 41)],
                  [(14, 30), (17, 30)], [(26, 30), (29, 30)]],
    'FK': [[(25, 5), (23, 17)], [(12, 24), (32, 24)], [(14, 24), (12, 41)], [(30, 24), (32, 41)],
           [(14, 20), (17, 20)], [(21, 20), (24, 20)], [(28, 20), (31, 20)],
           [(35, 6), (37, 8.5), (37.8, 11), (37.4, 13.5), (36, 16)], [(33, 14), (36, 16), (39, 14)]],
    'IK': [[(22, 6), (22, 19)], [(22, 19), (15, 28), (13, 39)], [(22, 19), (29, 28), (31, 39)],
           [(7, 36), (18, 36), (18, 43), (7, 43), (7, 36)], [(26, 36), (37, 36), (37, 43), (26, 43), (26, 36)],
           [(33, 8), (33, 18)], [(30, 15), (33, 18), (36, 15)]],
}


def _mode_tiles(builder, obj, title, on, mode=None):
    """FK and IK, side by side. A rig that is neither R6 nor R15 has no limbs Mastery could put IK on."""
    mode = mode or current_mode(obj)
    has_ik = kind_of(obj) != "Custom"
    builder.block(title, 172.0 if on else 200.0)
    builder.tiles([("ctl:mode:" + mode_id, label, PICS[mode_id], ("op", "rig_kit.controls_mode", {"mode": mode_id}), on and mode_id == mode)
             for mode_id, label in MODES if mode_id == 'FK' or has_ik])
    return has_ik


# ---------------------------------------------------------------- jumps at a switch frame

_jumps_found = {}   # rig name: (its keys when looked at, [(tag, frame, now IK, studs)])


def _keys_now(obj):
    """Something that changes whenever any key of the rig does."""
    anim = obj.animation_data
    if anim is None or anim.action is None:
        return None
    sums = [anim.action.name, anim.action_slot_handle]
    for fcurve in curves.fcurves(obj):
        points = fcurve.keyframe_points
        values = [0.0] * (2 * len(points))
        total = 0.0
        for field in ("co", "handle_left", "handle_right"):
            points.foreach_get(field, values)
            total += sum(values)
        sums.append((fcurve.data_path, fcurve.array_index, fcurve.mute, len(points), round(total, 5)))
    return hash(tuple(sums))


def _look_for_jumps():
    """In a quiet moment after the keys or the frame change, with the Rig card open: playing other frames throws a
    pose that isn't keyed away, so not while one is, and not while you drag or play."""
    wm = bpy.context.window_manager
    if getattr(wm, "rigkit_tab", "") != "rig":   # only the Rig card shows them: it looks again when it opens
        _jumps_found.clear()
        return None
    if any(getattr(window, "modal_operators", ()) for window in wm.windows):
        return 0.5
    if any(window.screen is not None and window.screen.is_animation_playing for window in wm.windows):
        return 1.0
    obj = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
    if obj is None or obj.type != 'ARMATURE' or not has_controls(obj) or obj.mode == 'EDIT' or obj.library is not None:
        return None
    keys = _keys_now(obj)
    if keys is None:
        _jumps_found.pop(obj.name, None)
        return None
    if _jumps_found.get(obj.name, (None,))[0] == keys or switching.unkeyed(obj):
        return None
    try:
        found = switching.seams(obj)
    except Exception:   # never in the way of animating
        import traceback
        traceback.print_exc()
        return None
    _jumps_found[obj.name] = (keys, found)
    hud.tag_redraw()
    return None


@persistent
def _look_soon(*_args):
    if not bpy.app.timers.is_registered(_look_for_jumps):
        bpy.app.timers.register(_look_for_jumps, first_interval=0.3)


@persistent
def _on_load_jumps(*_args):
    _jumps_found.clear()


_WORDS = {"L_leg": "left leg", "R_leg": "right leg", "L_arm": "left arm", "R_arm": "right arm"}


def _limbs_said(tags):
    if set(tags) == {"L_leg", "R_leg"}:
        return "The legs"
    if set(tags) == {"L_arm", "R_arm"}:
        return "The arms"
    words = [_WORDS.get(tag, tag) for tag in tags]
    return (", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else words[0]).capitalize()


def _jumps(builder, obj):
    """A switch frame a limb jumps on, as after turning the torso in FK on it: what the mode before would have kept,
    with a button that makes the new mode carry on from it."""
    if obj.name not in _jumps_found:
        _look_soon()
    found = _jumps_found.get(obj.name, (None, []))[1]
    if not found:
        return
    by_frame = {}
    for tag, frame, to_ik, studs in found:
        by_frame.setdefault((frame, to_ik), []).append((tag, studs))
    builder.block("Jumps at a switch", 300.0)
    for (frame, to_ik), limbs in sorted(by_frame.items())[:3]:
        new, old = ("IK", "FK") if to_ik else ("FK", "IK")
        tags = [tag for tag, _ in limbs]
        builder.text("%s jump%s on %d (%.2f studs): %s there doesn't carry on from the %s before it." % (
            _limbs_said(tags), "" if len(tags) > 1 else "s", frame, max(studs for _, studs in limbs), new, old), color="warn")
        builder.buttons([("ctl:match:%d" % frame, "Match %s to the %s" % (new, old),
                          ("op", "rig_kit.controls_match", {"limbs": ",".join(tags), "frame": frame}), {})])
    if len(by_frame) > 3:
        builder.text("And %d more switch frames." % (len(by_frame) - 3))


class RIGKIT_OT_controls_match(_ControlsOp, bpy.types.Operator):
    """Make these limbs carry on from the mode before this switch, so they don't jump: their keys from here to the
    next switch are made again from where that mode would have kept them"""
    bl_idname = "rig_kit.controls_match"
    bl_label = "Match at Switch"

    limbs: bpy.props.StringProperty()
    frame: bpy.props.IntProperty()

    def execute(self, context):
        obj = rig_of(context)
        tags = [tag for tag in self.limbs.split(",") if tag in switching.limbs_of(obj)]
        try:
            for tag in tags:
                switching.match(obj, tag, self.frame)
        except SwitchError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        _jumps_found.pop(obj.name, None)
        _look_soon()
        self.report({'INFO'}, "%s carry on from frame %d now" % (_limbs_said(tags), self.frame) if len(tags) > 1 else
                    "%s carries on from frame %d now" % (_limbs_said(tags), self.frame))
        return {'FINISHED'}


def _this_rig(builder, context, obj):
    """What goes for any rig: a bone for its weapon, and the way back."""
    from . import roblox_hud
    props, disabled = props_of(obj), {"disabled": True}
    builder.block("This rig", 136.0)
    builder.buttons([("ctl:prop", "Add weapon bone", ("op", "rig_kit.prop_add", {}), {})])
    from . import blocky, body
    if body.is_r6(obj):
        builder.switch("ctl:blocky", "Blocky look", blocky.is_on(obj), ("op", "rig_kit.blocky", {}))
        from . import to_r15
        to_r15.buttons(builder, context)
    if props:
        builder.buttons([("ctl:joints", "Send it to Studio", ("op", "rig_kit.studio_joints", {}),
                    {} if roblox_hud.studio_status() == "connected" else disabled)])
    if has_controls(obj):
        builder.buttons([("ctl:remove", "Back to its own IK" if "rk_took" in obj else "Back to its own" if "rk_switches" in obj else "Remove IK legs" if "rk_own" in obj else "Remove controls",
                    ("op", "rig_kit.controls_remove", {}), {})])
    builder.buttons([("ctl:delete", "Remove rig", ("op", "rig_kit.rig_remove", {}), {})])
    if props:
        builder.note("Weapon bones: " + ", ".join(props))


def _legs_switch(builder, obj):
    """FK legs off the torso or hanging from it: a switch, not a rig mode (zter, 2026-12-20)."""
    free = obj.get("rk_unparent", 1.0 if "rk_own" in obj or own_controls(obj) else 1.0) > 0.5
    builder.segmented("ctl:legs", [(mode_id, label) for mode_id, label, _u in FOLLOW_MODES], 'FK_FREE' if free else 'FK_PARENT',
                      {mode_id: ("op", "rig_kit.controls_mode", {"mode": mode_id}) for mode_id, _label, _u in FOLLOW_MODES})


def _head_switch(builder, obj):
    if can_turn_head(obj):
        builder.switch("ctl:head", "Head inherits rotation", not head_free(obj), ("op", "rig_kit.controls_head", {}))


def _options(builder, context, obj):
    """Only what matters in this mode: three rows at most."""
    wm, mode = context.window_manager, current_mode(obj)
    builder.block("Options", 250.0)
    if mode == 'FK' and can_follow(obj):
        _legs_switch(builder, obj)
    if "rk_floor" in obj and mode == 'IK':
        builder.switch("ctl:floor", "Feet stop at the floor", obj["rk_floor"] > 0.5,
                 ("op", "rig_kit.controls_option", {"prop": "rk_floor"}))
    _head_switch(builder, obj)
    builder.segmented("ctl:scope", (('CLIP', "Switch whole clip"), ('HERE', "From this frame")), wm.rigkit_switch,
                lambda value: setattr(wm, "rigkit_switch", value))
    if "rk_bend" in obj and max(obj.get("rk_ik_L_arm", 0.0), obj.get("rk_ik_R_arm", 0.0)) > 0.5:
        builder.block("Arms in IK", 200.0)
        builder.switch("ctl:bend", "Lean with the elbow", obj["rk_bend"] > 0.5,
                 ("op", "rig_kit.controls_option", {"prop": "rk_bend"}))


def build_panel(builder, context):
    """One card in three cases: a rig something else poses, a plain one (the first click sets it up), and one with
    controls. Pick and options keep their place from the second to the third."""
    from . import roblox_hud
    obj = rig_of(context)
    if obj is None:
        builder.text("Select a rig, or make one with the Roblox tool.", color="text")
        return
    poser = posed_by(obj)
    if poser == obj and own_ik_legs(obj) is not None:
        _mode_tiles(builder, obj, "Animate the legs with", True, 'IK')
        builder.block("What they do", 300.0)
        builder.text("IK: the rig's own, as it is now.")
        builder.text("FK: you turn the legs. They ignore the torso.")
        builder.text("Your animation stays, and its own IK can come back.")
    elif own_switches(obj):
        settings = obj.pose.bones["Settings"]
        _mode_tiles(builder, obj, "Animate with", True, 'IK' if any(bool(settings[row[0]]) == bool(row[1]) for row in OWN_SWITCHES.values()) else 'FK')
        builder.block("What they do", 300.0)
        builder.text("IK: feet stay planted, you move feet and body.")
        builder.text("FK: you turn each arm and leg yourself.")
        builder.text("The rig keeps its own controls.")
    elif poser is not None:
        builder.block("Controls", 330.0)
        if poser == obj:
            builder.text("This rig has its own controls.", color="text")
            builder.text("Use those to pose it. Mastery won't add a second set on top.")
        else:
            builder.text("%s moves this rig." % poser.name, color="text")
            builder.text("Select that one and pose it there.")
        roblox_hud.build_limb_ik(builder, context)
    elif has_controls(obj):
        own_rig = "rk_own" in obj or "rk_took" in obj
        _mode_tiles(builder, obj, "Animate the legs with" if own_rig else "Animate with", True)
        limbs = json.loads(obj["rk_limbs"])
        if limbs:
            builder.block("IK per limb", 96.0)
            builder.figure({tag: ("ctl:" + tag, ("op", "rig_kit.controls_limb", {"limb": tag}),
                            obj.get("rk_ik_" + tag, 0.0) > 0.5) for tag in limbs})
        _jumps(builder, obj)
        _options(builder, context, obj)
    elif own_controls(obj):
        _mode_tiles(builder, obj, "Animate the legs with", True)
        if can_follow(obj):
            builder.block("Legs in FK", 220.0)
            _legs_switch(builder, obj)
        if can_turn_head(obj):
            builder.block("Head", 220.0)
            _head_switch(builder, obj)
        builder.block("What they do", 300.0)
        builder.text("FK: the rig's own legs, as they are now.")
        builder.text("IK: feet stay planted, you move feet and body.")
        builder.text("Its own controls stay, and so does your animation.")
    else:
        has_ik = _mode_tiles(builder, obj, "How do you want to animate?", False)
        builder.block("What they do", 300.0)
        builder.text("FK: you turn each arm and leg yourself." if has_ik else "FK: you turn each part yourself.")
        builder.text("IK: feet stay planted, you move feet and body." if has_ik else "IK needs an R6 or R15 rig.")
        builder.text("Switch any time. Your animation stays the same." if has_ik else "Your animation stays the same.")
    _this_rig(builder, context, obj)


CLASSES = (RIGKIT_OT_controls_add, RIGKIT_OT_controls_mode, RIGKIT_OT_controls_limb, RIGKIT_OT_controls_follow,
           RIGKIT_OT_controls_head, RIGKIT_OT_controls_option, RIGKIT_OT_controls_remove, RIGKIT_OT_rig_remove,
           RIGKIT_OT_prop_add, RIGKIT_OT_controls_match)
_JUMP_HANDLERS = ((bpy.app.handlers.frame_change_post, _look_soon), (bpy.app.handlers.depsgraph_update_post, _look_soon),
                  (bpy.app.handlers.load_post, _on_load_jumps))


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    switching.register()
    bpy.types.WindowManager.rigkit_switch = bpy.props.EnumProperty(
        name="A switch changes", items=[('HERE', "From this frame", ""), ('CLIP', "Whole clip", "")], default='CLIP')
    hud.add_panel("rig", "Rig Controls", "Rig", dock_icons.RIG, build_panel, order=10)
    if _rename_old_rigs not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_rename_old_rigs)
    bpy.app.timers.register(_rename_old_rigs, first_interval=0.0)   # the file that is open now
    for handlers, handler in _JUMP_HANDLERS:
        if handler not in handlers:
            handlers.append(handler)


def unregister():
    for handlers, handler in _JUMP_HANDLERS:
        if handler in handlers:
            handlers.remove(handler)
    if bpy.app.timers.is_registered(_look_for_jumps):
        bpy.app.timers.unregister(_look_for_jumps)
    if _rename_old_rigs in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_rename_old_rigs)
    hud.remove_panel("rig")
    switching.unregister()
    if hasattr(bpy.types.WindowManager, "rigkit_switch"):
        del bpy.types.WindowManager.rigkit_switch
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
