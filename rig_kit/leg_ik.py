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
import bpy
from mathutils import Matrix

# studs from the middle of the leg, read off ikrig.blend: (up, front)
HIP, KNEE, FOOT, POLE = (1.05, 0.0), (0.8744, 0.0048), (-1.0145, 0.0), (-0.4473, 1.2733)
# How much further than it reaches a switch hangs the leg (studs). Just short of straight, a hair less distance throws the
# knee far out (2 mm gives 0.8 degrees), so the frames between two keys would wobble; pulled straight they can't.
REACH = 0.012


def names(tag):
    return {"ik": "CTRL-IK-" + tag, "pole": "CTRL-Pole-" + tag, "hip": "CTRL-Hip-" + tag, "shin": "MCH-%s-Shin" % tag,
            "knee": "MCH-%s-Knee" % tag, "stand": "MCH-%s-Stand" % tag, "leg": "MCH-%s-Leg" % tag}


def has(obj, tag):
    return "CTRL-Hip-" + tag in obj.data.bones


def add_bones(new, leg, tag, frame, s, torso, master):
    """In Edit Mode. new(name, head, tail, parent, like) makes a bone; frame is the leg's (middle, up, front)."""
    mid, up, front = frame
    hip, knee, foot, pole = (mid + (up * u + front * f) * s for u, f in (HIP, KNEE, FOOT, POLE))
    n = names(tag)
    ik = new(n["ik"], foot, foot + front * 0.5 * s, master)
    new(n["pole"], pole, pole + front * 0.46 * s, ik)
    top = new(n["hip"], hip, knee, torso)
    shin = new(n["shin"], knee, foot, top)
    shin.use_connect = True
    new(n["knee"], knee, knee - up * 0.49 * s, top)
    stand = new(n["stand"], foot, foot + (knee - foot).normalized() * 0.3 * s, ik)
    new(n["leg"], leg.head, leg.tail, stand, like=leg)


def pole_angle(obj, tag):
    n, b = names(tag), obj.data.bones
    base, pole = b[n["hip"]], b[n["pole"]].head_local
    axis = base.tail_local - base.head_local
    flat = (b[n["shin"]].tail_local - base.head_local).cross(pole - base.head_local).cross(axis)
    x = base.matrix_local.to_3x3().col[0]
    a = x.angle(flat)
    return -a if x.cross(flat).angle(axis) < 1 else a


def add_constraints(obj, tag):
    """In Pose Mode."""
    n, pbs = names(tag), obj.pose.bones
    c = pbs[n["shin"]].constraints.new('IK')
    c.name, c.target, c.pole_target = "RK-Solve", obj, obj
    c.subtarget, c.pole_subtarget = n["ik"], n["pole"]
    c.pole_angle, c.chain_count, c.use_stretch = pole_angle(obj, tag), 2, True
    shin = pbs[n["shin"]]
    shin.ik_stretch = 0.1
    shin.lock_ik_y = shin.lock_ik_z = True   # the knee is a hinge
    c = pbs[n["stand"]].constraints.new('DAMPED_TRACK')
    c.name, c.target, c.subtarget, c.track_axis = "RK-Aim", obj, n["knee"], 'TRACK_Y'


def targets(obj, leg, tag, pose, s, way=None):
    """Where the controls go for the leg to stand at pose (a matrix in armature space). The hip only counts as a place.
    way: the rig's own bones for it ({"foot", "pole", "hip"}) instead of Mastery's."""
    rest = obj.data.bones
    carry = pose @ rest[leg].matrix_local.inverted()
    n = names(tag) if way is None else {"ik": way["foot"], "pole": way["pole"], "hip": way["hip"]}
    foot, hip = rest[n["ik"]], rest[n["hip"]]
    line = hip.tail_local - foot.head_local
    at = hip.tail_local + line.normalized() * (hip.length + REACH * s)
    out = {n["ik"]: carry @ foot.matrix_local, n["hip"]: carry @ Matrix.Translation(at)}
    if n["pole"]:
        out[n["pole"]] = carry @ rest[n["pole"]].matrix_local
    return out
