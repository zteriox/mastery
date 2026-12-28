# SPDX-License-Identifier: GPL-3.0-or-later
"""IK for an R6 leg, built the way zter's ikrig.blend does it.

An R6 leg is one stiff block, so it can't bend. It stands on the foot control and points at a tiny knee just under the
hip; the solver only moves that knee. So the sole never slides, the leg leans when the torso drops, and the top of the
leg leaves the hip when the torso goes too far.

  CTRL-IK-<tag>     the foot, under the rig's master     CTRL-Pole-<tag>   which way the leg leans, under the foot
  CTRL-Hip-<tag>    where the leg hangs, under the torso
  MCH-<tag>-Shin    the solver    -Knee   the point the leg aims at    -Stand   the foot, aimed    -Leg   the result

Any pose of the leg fits these controls exactly: the foot carried along with the leg, and the hip on the line the leg
points along. That is what lets a switch keep an animation (switching.py).
"""
import math

import bpy
from mathutils import Matrix

# studs from the middle of the leg, read off ikrig.blend: (up, front)
HIP, KNEE, FOOT, POLE = (1.05, 0.0), (0.8744, 0.0048), (-1.0145, 0.0), (-0.4473, 1.2733)
# How much further than it reaches a switch hangs the leg (studs). Just short of straight, a hair less distance throws the
# knee far out (2 mm gives 0.8 degrees), so the frames between two keys would wobble; pulled straight they can't.
REACH = 0.012


def control_name(kind, tag):
    """An IK control's name: kind "IK", "Pole" or "Hip", tag "L_leg" / "R_arm"... -> "CTRL-IK-Leg.L".
    The side goes last, as ".L" / ".R", so Blender's own mirroring (Paste Pose Flipped, X-Axis Mirror) finds the other one.
    Before 0.17 it was "CTRL-IK-L_leg", which Blender can't flip: old_control_name, and controls.rename_old_controls."""
    side, limb = tag.split("_", 1)
    return "CTRL-%s-%s.%s" % (kind, limb.title(), side)


def old_control_name(kind, tag):
    return "CTRL-%s-%s" % (kind, tag)


def names(tag):
    """The names of the bones the IK of the leg with this tag (L_leg / R_leg) is made of."""
    return {"ik": control_name("IK", tag), "pole": control_name("Pole", tag), "hip": control_name("Hip", tag),
            "shin": "MCH-%s-Shin" % tag,
            "knee": "MCH-%s-Knee" % tag, "stand": "MCH-%s-Stand" % tag, "leg": "MCH-%s-Leg" % tag}


def has(obj, tag):
    """Whether that leg has this IK."""
    return control_name("Hip", tag) in obj.data.bones


def add_bones(new, leg, tag, frame, stud_size, torso, master):
    """In Edit Mode. new(name, head, tail, parent, like) makes a bone; frame is the leg's (middle, up, front)."""
    middle, up, front = frame
    hip, knee, foot, pole = (middle + (up * up_studs + front * front_studs) * stud_size for up_studs, front_studs in (HIP, KNEE, FOOT, POLE))
    bone_names = names(tag)
    foot_control = new(bone_names["ik"], foot, foot + front * 0.5 * stud_size, master)
    new(bone_names["pole"], pole, pole + front * 0.46 * stud_size, foot_control)
    top = new(bone_names["hip"], hip, knee, torso)
    shin = new(bone_names["shin"], knee, foot, top)
    shin.use_connect = True
    shin.align_roll(front)   # the knee is a hinge: about the rig's own side, whatever way it looks
    new(bone_names["knee"], knee, knee - up * 0.49 * stud_size, top)
    stand = new(bone_names["stand"], foot, foot + (knee - foot).normalized() * 0.3 * stud_size, foot_control)
    new(bone_names["leg"], leg.head, leg.tail, stand, like=leg)


def signed_angle(x_axis, flat, axis):
    """How far the solver has to turn about axis so x_axis points along flat. (Two that point the same way are an angle
    too: Vector.angle of their cross product was an error, for every R6 rig that looks exactly along X.)"""
    return -math.atan2(x_axis.cross(flat).dot(axis.normalized()), x_axis.dot(flat))


def pole_angle(obj, tag):
    """The pole angle that leaves the shin as it rests when the solver turns on."""
    bone_names, bones = names(tag), obj.data.bones
    base, pole = bones[bone_names["hip"]], bones[bone_names["pole"]].head_local
    axis = base.tail_local - base.head_local
    flat = (bones[bone_names["shin"]].tail_local - base.head_local).cross(pole - base.head_local).cross(axis)
    return signed_angle(base.matrix_local.to_3x3().col[0], flat, axis)


def add_constraints(obj, tag):
    """In Pose Mode."""
    bone_names, pose_bones = names(tag), obj.pose.bones
    constraint = pose_bones[bone_names["shin"]].constraints.new('IK')
    constraint.name, constraint.target, constraint.pole_target = "RK-Solve", obj, obj
    constraint.subtarget, constraint.pole_subtarget = bone_names["ik"], bone_names["pole"]
    constraint.pole_angle, constraint.chain_count, constraint.use_stretch = pole_angle(obj, tag), 2, True
    shin = pose_bones[bone_names["shin"]]
    shin.ik_stretch = 0.1
    shin.lock_ik_y = shin.lock_ik_z = True   # the knee is a hinge
    constraint = pose_bones[bone_names["stand"]].constraints.new('DAMPED_TRACK')
    constraint.name, constraint.target, constraint.subtarget, constraint.track_axis = "RK-Aim", obj, bone_names["knee"], 'TRACK_Y'


def targets(obj, leg, tag, pose, stud_size, way=None):
    """Where the controls go for the leg to stand at pose (a matrix in armature space). The hip only counts as a place.
    way: the rig's own bones for it ({"foot", "pole", "hip"}) instead of Mastery's."""
    rest = obj.data.bones
    carry = pose @ rest[leg].matrix_local.inverted()
    bone_names = names(tag) if way is None else {"ik": way["foot"], "pole": way["pole"], "hip": way["hip"]}
    foot, hip = rest[bone_names["ik"]], rest[bone_names["hip"]]
    line = hip.tail_local - foot.head_local
    hip_at = hip.tail_local + line.normalized() * (hip.length + REACH * stud_size)
    placed = {bone_names["ik"]: carry @ foot.matrix_local, bone_names["hip"]: carry @ Matrix.Translation(hip_at)}
    if bone_names["pole"]:
        placed[bone_names["pole"]] = carry @ rest[bone_names["pole"]].matrix_local
    return placed
