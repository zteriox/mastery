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

import bpy
from mathutils import Matrix, Vector

from . import curves, dock_icons, fk_handles, hud, leg_ik, switching
from .switching import SwitchError, mode_props

CTRL, MCH = "CTRL-", "MCH-"
IK_CTRL = (CTRL + "IK-", CTRL + "Pole-", CTRL + "Hip-")
FLAG = "rigkit_control"   # on every bone this module adds: the exporter and Studio skip them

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
ADDED = {"Controls", "IK Controls", "Mechanism", "Roblox parts"}   # the bone collections this module makes


# ---------------------------------------------------------------- the rig

def rig_of(context):
    """The active armature, or the one picked for Studio."""
    ob = context.active_object
    if ob is not None and ob.type == 'ARMATURE':
        return ob
    if ob is not None and ob.find_armature() is not None:
        return ob.find_armature()
    s = getattr(context.scene, "rbx_anim_settings", None)
    ob = context.scene.objects.get(s.rbx_anim_armature) if s is not None and s.rbx_anim_armature else None
    return ob if ob is not None and ob.type == 'ARMATURE' else None


def has_controls(obj):
    return obj is not None and "rk_limbs" in obj


def own_controls(obj):
    """An R6 rig someone already made controls for: legs off the torso, or with shapes of their own. Its leg bones have
    to be what you pose, so a rig whose legs copy something else is not one."""
    if obj is None or has_controls(obj) or kind_of(obj) != "R6":
        return False
    legs = [obj.pose.bones.get(n) for n in ("Left Leg", "Right Leg")]
    return all(pb is not None and (pb.parent is None or pb.custom_shape is not None)
               and not any(c.type in {'COPY_TRANSFORMS', 'IK'} and not c.mute for c in pb.constraints) for pb in legs)


POSING = {'COPY_TRANSFORMS', 'COPY_ROTATION', 'COPY_LOCATION', 'IK', 'SPLINE_IK', 'DAMPED_TRACK', 'LOCKED_TRACK',
          'TRACK_TO', 'STRETCH_TO', 'TRANSFORM', 'ARMATURE'}


def posed_by(obj):
    """The armature that poses a rig Mastery should not add controls to: the rig itself when someone already made
    controls for it, or another one it copies. None for a plain rig, and for the ones Mastery knows."""
    if obj is None or has_controls(obj) or own_controls(obj):
        return None
    for pb in obj.pose.bones:
        for c in pb.constraints:
            if c.type not in POSING or c.mute or c.influence <= 0 or c.name.startswith("DP_"):   # Parent's own are fine
                continue
            aims = [t.target for t in c.targets] if c.type == 'ARMATURE' else [getattr(c, "target", None)]
            aim = next((a for a in aims if a is not None and a.type == 'ARMATURE'), None)
            if aim is not None:
                return aim
    return None


def _copied(obj, n):
    """The bone of the same rig that a bone copies, or None."""
    pb = obj.pose.bones.get(n)
    for c in pb.constraints if pb is not None else ():
        if c.type == 'COPY_TRANSFORMS' and not c.mute and c.influence > 0.99 and c.target == obj and c.subtarget in obj.pose.bones:
            return c.subtarget
    return None


def own_ik_legs(obj):
    """The IK someone already made for an R6 rig's legs (zter's ikrig.blend), or None:
    {tag: {"leg", "end": the bone the leg copies, "foot", "pole", "hip", "bones": all that is only there for it}}"""
    if obj is None or has_controls(obj) or kind_of(obj) != "R6":
        return None
    return _ik_ways(obj)


def _ik_ways(obj):
    pbs = obj.pose.bones
    if any(_copied(obj, n) for n in ("Torso", "Head", "Left Arm", "Right Arm")):
        return None   # the whole body follows something
    body = pbs.get("Torso")
    stop = {body.name, *(b.name for b in body.parent_recursive)} if body is not None else set()
    master = pbs.get(_master_of(obj)) if body is not None and all(ns[0] in pbs for ns in R6_LIMBS.values()) else None
    if master is not None:
        stop |= {master.name, *(b.name for b in master.parent_recursive)}
    out = {}
    for (side, limb), (leg,) in R6_LIMBS.items():
        if limb != "leg":
            continue
        end = _copied(obj, leg)
        if end is None or end.startswith((CTRL, MCH)):
            return None
        solvers = []
        for pb in pbs:
            for c in pb.constraints:
                if c.type == 'IK' and c.target == obj and not c.mute and not c.name.startswith("RK-"):
                    chain = [pb, *pb.parent_recursive]
                    solvers.append((c, [b.name for b in chain[:c.chain_count or len(chain)]]))
        found, todo = set(), [end]
        while todo:   # back from the end: parents, what constraints aim at, and the solvers that move any of it
            n = todo.pop()
            if n in found or n in stop or n not in pbs:
                continue
            found.add(n)
            todo += [pbs[n].parent.name] if pbs[n].parent is not None else []
            todo += [c.subtarget for c in pbs[n].constraints if getattr(c, "target", None) == obj and getattr(c, "subtarget", "")
                     and not c.name.startswith("RK-")]
            for c, chain in solvers:
                if n in chain:
                    todo += [*chain, c.subtarget, c.pole_subtarget]
        ik = next(((c, chain) for c, chain in solvers if found & set(chain)), None)
        if ik is None or ik[0].subtarget not in found:
            return None
        out["%s_%s" % (side, limb)] = {"leg": leg, "end": end, "foot": ik[0].subtarget, "pole": ik[0].pole_subtarget,
                                       "hip": ik[1][-1], "bones": sorted(found)}
    return out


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
    s = obj.pose.bones["Settings"]
    return all(a in s and b in s and h in obj.pose.bones and p in obj.pose.bones for a, _, b, _, h, p in OWN_SWITCHES.values())


def kind_of(obj):
    names = obj.data.bones.keys()
    if "UpperTorso" in names and "LowerTorso" in names:
        return "R15"
    if "Torso" in names and ("Left Leg" in names or "Left Arm" in names):
        return "R6"
    return "Custom"


def joints(obj):
    """The bones that get a ring: the ones Roblox animates. Not the root, accessories or prop bones."""
    return [b for b in obj.data.bones if b.parent is not None and not b.get(FLAG) and not b.get("rigkit_prop")
            and b.get("is_transformable", True)]


def depth(b):
    return len(b.parent_recursive)


def set_mode(obj, mode):
    cur = bpy.context.object
    if cur is not None and cur != obj and cur.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    vl = bpy.context.view_layer
    if vl.objects.active != obj:
        for o in list(vl.objects.selected):
            o.select_set(False)
        vl.objects.active = obj
    obj.select_set(True)
    if obj.mode != mode:
        bpy.ops.object.mode_set(mode=mode)


def part_frame(obj, name):
    """A part in armature space: (middle, up, front), from the CFrame the importer left on its bone."""
    from .roblox.core.constants import get_transform_to_blender
    b = obj.data.bones[name]
    if "transform" in b:
        m = get_transform_to_blender() @ Matrix(b["transform"])
        r = m.to_3x3()
        return m.translation.copy(), (r @ Vector((0, 1, 0))).normalized(), (r @ Vector((0, 0, -1))).normalized()
    return (b.head_local + b.tail_local) / 2, Vector((0, 0, 1)), Vector((0, -1, 0))


def stud(obj):
    """One stud in armature units, read off the rig: R6 legs stand one apart, an R15 ankle hangs 1.8 below the hip."""
    b = obj.data.bones
    if "Left Leg" in b and "Right Leg" in b:
        return max((part_frame(obj, "Left Leg")[0] - part_frame(obj, "Right Leg")[0]).length, 1e-3)
    if "LeftUpperLeg" in b and "LeftFoot" in b:
        return max((b["LeftUpperLeg"].head_local - b["LeftFoot"].head_local).length / 1.8, 1e-3)
    return 1.0


def ground(obj):
    """Height of the soles, in armature space."""
    inv = obj.matrix_world.inverted()
    low = [(inv @ o.matrix_world @ Vector(c)).z
           for o in bpy.context.scene.objects if o.type == 'MESH'
           and (o.parent == obj or any(getattr(c, "target", None) == obj for c in o.constraints))
           for c in o.bound_box]
    return min(low) if low else 0.0


# ---------------------------------------------------------------- the shapes you click

def widget(kind):
    name = "WGT-RigKit-" + kind
    obj = bpy.data.objects.get(name)
    if obj is not None:
        return obj
    v, e, f = [], [], []
    if kind in fk_handles.SHAPES:
        v, e, f = fk_handles.SHAPES[kind]
    elif kind in ("circle", "root"):
        n, r = 32, 1.0 if kind == "circle" else 1.6
        v = [(math.cos(2 * math.pi * i / n) * r, 0.0, math.sin(2 * math.pi * i / n) * r) for i in range(n)]
        e = [(i, (i + 1) % n) for i in range(n)]
        if kind == "root":
            v += [(0, 0, -r - 0.6), (-0.35, 0, -r - 0.15), (0.35, 0, -r - 0.15)]
            e += [(n, n + 1), (n, n + 2)]
    elif kind == "cube":   # solid, like the ones on ikrig.blend
        v = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
        f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    elif kind == "box":
        v = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.15, 0.8) for z in (-0.5, 0.5)]
        e = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
    elif kind == "pole":
        s = 0.4
        v = [(s, 0, 0), (-s, 0, 0), (0, s, 0), (0, -s, 0), (0, 0, s), (0, 0, -s)]
        e = [(0, 2), (2, 1), (1, 3), (3, 0), (0, 4), (4, 1), (1, 5), (5, 0), (2, 4), (4, 3), (3, 5), (5, 2)]
    else:  # prop: a cross at the grip and a line out of it
        v = [(-0.35, 0, 0), (0.35, 0, 0), (0, 0, -0.35), (0, 0, 0.35), (0, 0, 0), (0, 1, 0)]
        e = [(0, 1), (2, 3), (4, 5)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, e, f)
    obj = bpy.data.objects.new(name, me)  # in no collection: a custom shape needs none, and the scene stays clean
    obj.use_fake_user = True
    return obj


def _style(pb, shape, color, size):
    pb.custom_shape = widget(shape)
    pb.custom_shape_scale_xyz = (size, size, size)
    pb.use_custom_shape_bone_size = True
    pb.color.palette = color


def _collection(arm, name, visible):
    c = arm.collections_all.get(name) or arm.collections.new(name)
    c.is_visible = visible
    return c


def _side(name):
    n = name.lower()
    return "L" if n.startswith("left") else "R" if n.startswith("right") else "C"


# ---------------------------------------------------------------- building

def _pole_angle(base, ik, pole):
    normal = (ik.tail - base.head).cross(pole - base.head)
    axis = base.tail - base.head
    flat = normal.cross(axis)
    if flat.length < 1e-6:
        return 0.0
    a = base.x_axis.angle(flat)
    return -a if base.x_axis.cross(flat).angle(axis) < 1 else a


def _drive(obj, owner, expr, path="influence", **props):
    drv = owner.driver_add(path).driver
    drv.type = 'SCRIPTED'
    for name, prop in props.items():
        var = drv.variables.new()
        var.name = name
        var.targets[0].id = obj
        var.targets[0].data_path = '["%s"]' % prop
    drv.expression = expr


def _prop(obj, name, value, text):
    obj[name] = value
    obj.id_properties_ui(name).update(min=0.0, max=1.0, description=text)


def _maker(eb):
    def new(name, head, tail, parent=None, like=None):
        b = eb.new(name)
        b.head, b.tail = head, tail
        if like is not None:
            b.matrix = like.matrix.copy()
            b.length = like.length
        b.parent = parent
        b.use_deform = False
        b[FLAG] = 1
        return b
    return new


def _ring(obj, n, s):
    """A ring that lies flat whatever way the joint points, around the middle of the part."""
    pb = obj.pose.bones[CTRL + n]
    _style(pb, "circle", COLORS[_side(n)], (1.3 if "orso" in n else 0.8) * s / max(pb.bone.length, 1e-4))
    local = pb.bone.matrix_local
    pb.custom_shape_rotation_euler = (local.to_3x3().inverted() @ Matrix.Rotation(math.radians(90), 3, 'X')).to_euler()
    pb.custom_shape_translation = local.inverted() @ part_frame(obj, n)[0]


def _follow(obj, n, torso, root):
    """An FK leg goes with the torso, or with the rig's root: rk_unparent says which."""
    for sub, expr, label in ((torso, "1 - u", "Torso"), (root, "u", "Root")):
        if sub not in obj.pose.bones:
            continue
        c = obj.pose.bones[CTRL + n].constraints.new('CHILD_OF')
        c.name, c.target, c.subtarget = "RK-Follow " + label, obj, sub
        c.inverse_matrix = obj.data.bones[sub].matrix_local.inverted()
        _drive(obj, c, expr, u="rk_unparent")


def _copy(obj, owner, target, name):
    c = obj.pose.bones[owner].constraints.new('COPY_TRANSFORMS')
    c.name, c.target, c.subtarget = name, obj, target
    return c


def build(obj):
    """Add the controls. An animation already on the rig moves onto them (a copy: the old action is kept)."""
    if own_controls(obj):
        raise RuntimeError("This rig has controls of its own. Click IK and it gets IK legs.")
    by = posed_by(obj)
    if by is not None:
        raise RuntimeError("This rig has its own controls" if by == obj else "%s moves this rig: pose that one" % by.name)
    arm = obj.data
    kind = kind_of(obj)
    s = stud(obj)
    floor = ground(obj)
    limbs = {k: v for k, v in (R6_LIMBS if kind == "R6" else R15_LIMBS if kind == "R15" else {}).items()
             if all(n in arm.bones for n in v)}
    names = [b.name for b in sorted(joints(obj), key=depth)]
    if not names:
        raise RuntimeError("This armature has no bones to control.")
    legs = [n for n in names if "leg" in n.lower() and "leg" not in arm.bones[n].parent.name.lower()]
    parent_of = {n: arm.bones[n].parent.name for n in names}

    shape = {}
    for key, ns in limbs.items():
        start = arm.bones[ns[0]].head_local.copy()
        if kind == "R6":
            mid, up, front = part_frame(obj, ns[0])
            end = mid - up * s   # the sole, or the fist
            knee = (start + end) / 2
        else:
            end, knee = arm.bones[ns[2]].head_local.copy(), arm.bones[ns[1]].head_local.copy()
            front = part_frame(obj, ns[0])[2]
        bend = front if key[1] == "leg" else -front
        shape[key] = (start, knee + bend * NUDGE[kind] * s, end, bend)

    part_frames = {ns[0]: part_frame(obj, ns[0]) for ns in limbs.values()}
    action = obj.animation_data.action if obj.animation_data else None
    set_mode(obj, 'EDIT')
    eb = arm.edit_bones

    new = _maker(eb)
    g = Vector((0, 0, floor))
    root = new(CTRL + "Root", g, g + Vector((0, 0, s)))
    for n in names:
        b = eb[n]
        new(CTRL + n, b.head, b.tail, eb.get(CTRL + parent_of[n]) or root, like=b)
    for n in legs:
        eb[CTRL + n].parent = None   # follows the torso or the root, by constraint
    made = {}
    for (side, limb), ns in limbs.items():
        start, knee, end, bend = shape[(side, limb)]
        tag = "%s_%s" % (side, limb)
        top = eb.get(CTRL + parent_of[ns[0]]) or root
        if kind == "R6" and limb == "leg":
            leg_ik.add_bones(new, eb[ns[0]], tag, part_frames[ns[0]], s, top, root)
            continue
        ik = new(CTRL + "IK-" + tag, end, end + Vector((0, 0, 0.6 * s)), root)
        at = knee + bend * 2.5 * s
        pole = new(CTRL + "Pole-" + tag, at, at + Vector((0, 0, 0.3 * s)), ik)
        upper = new(MCH + tag + "-Upper", start, knee, top)
        lower = new(MCH + tag + "-Lower", knee, end, upper)
        lower.use_connect = True
        if kind == "R15":
            lower.align_roll(-bend)   # the shin folds back, the forearm forward: that is a turn about its own +X
        m = {"ik": ik.name, "pole": pole.name, "lower": lower.name, "angle": _pole_angle(upper, lower, at)}
        if kind == "R6":
            aim = new(MCH + tag + "-Aim", start, end, top)
            m.update(aim=aim.name, aim_angle=_pole_angle(aim, aim, at),
                     straight=new(MCH + tag + "-Straight", start, end, aim, like=eb[ns[0]]).name,
                     bent=new(MCH + tag + "-Bent", start, end, lower, like=eb[ns[0]]).name)
        else:
            m["blocks"] = [new(MCH + n + "-IK", start, end, p, like=eb[n]).name for n, p in zip(ns, (upper, lower, ik))]
        made[(side, limb)] = m

    set_mode(obj, 'POSE')
    bpy.context.view_layer.update()
    pbs = obj.pose.bones
    _prop(obj, "rk_unparent", 0.0, "Legs ignore the torso")
    _prop(obj, "rk_floor", 1.0, "IK feet stop at the ground")
    if kind == "R6":
        _prop(obj, "rk_bend", 1.0, "R6 arms lean with the elbow instead of pointing straight at the hand")
    for tag in ("%s_%s" % k for k in limbs):
        _prop(obj, "rk_ik_" + tag, 0.0, "IK on this limb")

    rings, ik_c, mch = (_collection(arm, "Controls", True), _collection(arm, "IK Controls", True),
                        _collection(arm, "Mechanism", False))
    hidden = _collection(arm, "Roblox parts", False)
    obj["rk_colls"] = json.dumps({n: [c.name for c in arm.bones[n].collections] for n in parent_of})   # for remove()
    for b in arm.bones:
        if b.name.startswith(IK_CTRL):
            ik_c.assign(b)
        elif b.name.startswith(CTRL):
            rings.assign(b)
        elif b.name.startswith(MCH):
            mch.assign(b)
        elif b.name in parent_of:
            for c in list(b.collections):   # a bone shows if any of its collections does
                c.unassign(b)
            hidden.assign(b)

    _style(pbs[CTRL + "Root"], "root", COLORS["ROOT"], 1.0)
    for n in names:
        pb = pbs[CTRL + n]
        pb.rotation_mode = pbs[n].rotation_mode
        _ring(obj, n, s)
        _copy(obj, n, CTRL + n, "RK-FK")
    for n in legs:
        _follow(obj, n, CTRL + parent_of[n], CTRL + "Root")
    snaps = []
    if kind == "R6":
        for (side, limb), ns in limbs.items():
            if limb == "leg":
                _finish_leg(obj, "%s_%s" % (side, limb), ns[0], True)
                snaps.append([CTRL + "IK-%s_%s" % (side, limb), ns[0], "%s_%s" % (side, limb)])
    for (side, limb), m in made.items():
        tag = "%s_%s" % (side, limb)
        ns, prop = limbs[(side, limb)], "rk_ik_" + tag
        _style(pbs[m["ik"]], "box", COLORS[side], 1.6)
        _style(pbs[m["pole"]], "pole", COLORS[side], 2.0)
        pbs[m["ik"]].rotation_mode = 'QUATERNION'
        if limb == "leg":   # the target is the ankle, and stops as high as it rests
            _stop_at(obj, m["ik"], (obj.matrix_world @ shape[(side, limb)][2]).z)

        def add_ik(bone, angle, chain):
            c = pbs[bone].constraints.new('IK')
            c.name = "RK-Solve"
            c.target = c.pole_target = obj
            c.subtarget, c.pole_subtarget = m["ik"], m["pole"]
            c.pole_angle, c.chain_count = angle, chain

        add_ik(m["lower"], m["angle"], 2)
        if kind == "R15":   # a hinge, as the joint is: the shoulder sits beside the arm, so a free elbow would roll it
            pb = pbs[m["lower"]]
            pb.lock_ik_y = pb.lock_ik_z = True
            pb.use_ik_limit_x = True
            pb.ik_min_x, pb.ik_max_x = math.radians(-4), math.radians(165)
        if kind == "R6":
            add_ik(m["aim"], m["aim_angle"], 1)
            _drive(obj, _copy(obj, ns[0], m["straight"], "RK-IK"), "ik", ik=prop)
            _drive(obj, _copy(obj, ns[0], m["bent"], "RK-IK bend"), "ik * b", ik=prop, b="rk_bend")
        else:
            for n, block in zip(ns, m["blocks"]):
                _drive(obj, _copy(obj, n, block, "RK-IK"), "ik", ik=prop)
        for n in ns:   # only the controls that move this limb right now are shown
            _drive(obj, pbs[CTRL + n], "ik > 0.5", "hide", ik=prop)
        for n in (m["ik"], m["pole"]):
            _drive(obj, pbs[n], "ik < 0.5", "hide", ik=prop)
        snaps += [[m["ik"], ns[-1], tag], [m["pole"], ns[0], tag]]
    arm.show_names = arm.show_axes = False   # on for imported rigs; over the rings they are only noise
    obj["rk_snap"] = json.dumps(snaps)
    obj["rk_limbs"] = json.dumps(["%s_%s" % k for k in limbs])
    if action is not None and any(curves.bone_of(fc) in parent_of for fc in curves.fcurves(obj)):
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
    c = obj.pose.bones[bone].constraints.new('LIMIT_LOCATION')
    c.name, c.owner_space, c.use_transform_limit = "RK-Floor", 'WORLD', True
    c.use_min_z, c.min_z = True, z
    _drive(obj, c, "f", f="rk_floor")


def _recolor(pb, like):
    for to, of in ((pb.color, like.color), (pb.bone.color, like.bone.color)):
        to.palette = of.palette
        if of.palette == 'CUSTOM':
            for k in ("normal", "select", "active"):
                setattr(to.custom, k, getattr(of.custom, k))


def _dress_leg(obj, tag, leg):
    """The IK controls of a leg: solid cubes, like the ones on ikrig.blend, in the colour of its FK control."""
    n, pbs, s = leg_ik.names(tag), obj.pose.bones, stud(obj)
    for key, size in (("ik", 0.28), ("hip", 0.2), ("pole", 0.2)):
        pb = pbs[n[key]]
        _recolor(pb, pbs[switching.fk_name(obj, leg)])
        pb.custom_shape, pb.custom_shape_transform = widget("cube"), None
        pb.use_custom_shape_bone_size = False
        pb.custom_shape_scale_xyz = (size * s,) * 3
        pb.custom_shape_translation = pb.custom_shape_rotation_euler = (0, 0, 0)


def _dress_old(obj):
    """Legs that got their IK from an older version: 0.10.0 made the cubes green, 0.10.1 made them copies of the FK
    control, with the hip's drawn at the leg."""
    if not has_controls(obj):
        return
    for (side, limb), ns in R6_LIMBS.items():
        tag = "%s_%s" % (side, limb)
        hip = obj.pose.bones.get(leg_ik.names(tag)["hip"])
        if hip is not None and (hip.custom_shape_transform is not None or
                                hip.custom_shape == widget("cube") and hip.color.palette == 'THEME03'):
            _dress_leg(obj, tag, ns[0])


def _finish_leg(obj, tag, leg, floor=False, onto=None):
    """An R6 leg's IK, once its bones are there: the solver, the shapes, and what shows in which mode.
    onto: the bone that gets the result, if the leg copies another one."""
    n, prop, pbs = leg_ik.names(tag), "rk_ik_" + tag, obj.pose.bones
    leg_ik.add_constraints(obj, tag)
    _dress_leg(obj, tag, leg)
    for key in ("ik", "hip", "pole"):
        pbs[n[key]].rotation_mode = 'QUATERNION'
        _drive(obj, pbs[n[key]], "ik < 0.5", "hide", ik=prop)
    if floor:
        _stop_at(obj, n["ik"], (obj.matrix_world @ obj.data.bones[n["ik"]].head_local).z)
    _drive(obj, _copy(obj, onto or leg, n["leg"], "RK-IK"), "ik", ik=prop)
    _drive(obj, pbs[switching.fk_name(obj, leg)], "ik > 0.5", "hide", ik=prop)


def _master_of(obj):
    """The bone an own rig is carried around by: what its legs, or else its torso, follow besides the torso."""
    for n in ("Left Leg", "Right Leg", "Torso"):
        for c in obj.pose.bones[n].constraints:
            if c.type == 'CHILD_OF' and c.target == obj and c.subtarget not in ("", "Torso") and c.influence > 0:
                return c.subtarget
    return ""


def add_own_ik(obj):
    """IK legs for a rig with its own controls. Nothing of the rig changes: in FK its legs are posed as ever."""
    arm, s, master = obj.data, stud(obj), _master_of(obj)
    limbs = {"%s_%s" % k: ns[0] for k, ns in R6_LIMBS.items() if k[1] == "leg"}
    frames = {n: part_frame(obj, n) for n in limbs.values()}
    set_mode(obj, 'EDIT')
    eb = arm.edit_bones
    for tag, n in limbs.items():
        leg_ik.add_bones(_maker(eb), eb[n], tag, frames[n], s, eb["Torso"], eb.get(master))
    set_mode(obj, 'POSE')
    for tag in limbs:
        _prop(obj, "rk_ik_" + tag, 0.0, "IK on this leg")
    shown, mch = _collection(arm, "IK Controls", True), _collection(arm, "Mechanism", False)
    for b in arm.bones:
        if b.get(FLAG):
            for c in list(b.collections):
                c.unassign(b)
            (shown if b.name.startswith(IK_CTRL) else mch).assign(b)
    for tag, n in limbs.items():
        _finish_leg(obj, tag, n)
    obj["rk_own"] = 1
    obj["rk_snap"] = "[]"
    obj["rk_limbs"] = json.dumps(list(limbs))
    obj.update_tag()
    bpy.context.view_layer.update()
    switching.stamp(obj)


def _sort_added(obj):
    """The bones this module added, each in its collection."""
    arm = obj.data
    shown, mch = _collection(arm, "IK Controls", True), _collection(arm, "Mechanism", False)
    for b in arm.bones:
        if b.get(FLAG):
            for c in list(b.collections):
                c.unassign(b)
            (shown if b.name.startswith(IK_CTRL) else mch if b.name.startswith(MCH)
             else _collection(arm, "Controls", True)).assign(b)


def _fk_look(obj, master):
    """The handles of zter's FK rig on one that came with others. -> what was there, for _old_look"""
    s, was = stud(obj), {}
    held = [pb.name for pb in obj.pose.bones if is_weapon_bone(pb)]
    todo = [(n, n) for n in ("Torso", "Head", "Right Arm", "Left Arm")] + [(master, "Master")]
    todo += [(CTRL + n, n) for n in ("Right Leg", "Left Leg")] + [(n, "Handle") for n in held]
    for n, key in todo:
        pb = obj.pose.bones.get(n)
        if pb is None:
            continue
        if not pb.bone.get(FLAG):
            was[n] = [list(pb.custom_shape_scale_xyz), list(pb.custom_shape_translation), list(pb.custom_shape_rotation_euler),
                      pb.use_custom_shape_bone_size, pb.color.palette, pb.bone.color.palette, pb.bone.show_wire]
            if pb.custom_shape is not None:
                obj["rk_shape " + n] = pb.custom_shape   # a pointer: an unused shape would be gone after a save
        shape, scale, at, turn, pose, bone = fk_handles.LOOK[key]
        pb.custom_shape, pb.use_custom_shape_bone_size, pb.bone.show_wire = widget(shape), True, False
        pb.custom_shape_scale_xyz, pb.custom_shape_rotation_euler = scale, turn
        # the master's ring lies at a height of the rig, wherever its bone is
        pb.custom_shape_translation = pb.bone.matrix_local.inverted() @ (Vector(at) * s) if key == "Master" else at
        if key == "Master":
            pb.custom_shape_scale_xyz = [k * s / max(pb.bone.length, 1e-4) for k in scale]
        pb.color.palette, pb.bone.color.palette = pose, bone
    return was


def _old_look(obj, was):
    for n, (scale, at, turn, sized, pose, bone, wire) in was.items():
        pb = obj.pose.bones.get(n)
        if pb is not None:
            pb.custom_shape = obj.get("rk_shape " + n)
            pb.custom_shape_scale_xyz, pb.custom_shape_translation, pb.custom_shape_rotation_euler = scale, at, turn
            pb.use_custom_shape_bone_size, pb.bone.show_wire = sized, wire
            pb.color.palette, pb.bone.color.palette = pose, bone


def is_weapon_bone(pb):
    """A bone that is only there to hold something: named so, made by Add weapon bone, or put in a hand by the Parent tool."""
    n = pb.name
    if n in R6_PARTS or n.startswith((CTRL, MCH)):
        return False
    return n.lower().startswith(("handle", "grip", "weapon")) or bool(pb.bone.get("rigkit_prop")) or any(
        c.name.startswith("DP_") and getattr(c, "target", None) == pb.id_data and any(a in c.subtarget for a in ("Arm", "Hand"))
        for c in pb.constraints)


def take_legs(obj):
    """FK legs, and Mastery's IK, for a rig whose legs are on an IK of its own. Both go on the bone its legs copy, so
    whatever else copies that bone follows too. Its own IK and its keys stay as they are, out of sight, and the handles
    become those of zter's FK rig."""
    ways = own_ik_legs(obj)
    if ways is None:
        raise RuntimeError("This rig's legs have no IK of their own.")
    arm, s, master = obj.data, stud(obj), _master_of(obj)
    frames = {w["leg"]: part_frame(obj, w["leg"]) for w in ways.values()}
    set_mode(obj, 'EDIT')
    eb = arm.edit_bones
    new = _maker(eb)
    for tag, w in ways.items():
        leg = eb[w["leg"]]
        new(CTRL + w["leg"], leg.head, leg.tail, like=leg)
        leg_ik.add_bones(new, leg, tag, frames[w["leg"]], s, eb["Torso"], eb.get(master))
    set_mode(obj, 'POSE')
    _prop(obj, "rk_unparent", 1.0, "Legs ignore the torso")
    for tag in ways:
        _prop(obj, "rk_ik_" + tag, 0.0, "IK on this leg")
    _sort_added(obj)
    pbs, hidden, look = obj.pose.bones, [], _fk_look(obj, master)
    drawn = [arm.show_bone_custom_shapes, arm.display_type, obj.show_in_front]   # ikrig.blend shows blocks, not its shapes
    arm.show_bone_custom_shapes, arm.display_type, obj.show_in_front = True, 'OCTAHEDRAL', True
    for tag, w in ways.items():
        n = w["leg"]
        pbs[CTRL + n].rotation_mode = pbs[n].rotation_mode
        _follow(obj, n, "Torso", master)
        _copy(obj, w["end"], CTRL + n, "RK-FK")
        _finish_leg(obj, tag, n, onto=w["end"])
        hidden += [b for b in w["bones"] if not pbs[b].hide]
    for b in hidden:
        pbs[b].hide = True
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
    scene, now, pbs = bpy.context.scene, bpy.context.scene.frame_current, obj.pose.bones
    ways = _ik_ways(obj)
    legs = [w["leg"] for w in ways.values()]
    cb = curves.channelbag(obj)
    span = curves.key_range([fc for fc in cb.fcurves if curves.bone_of(fc) is not None]) if cb is not None else None
    frames = range(math.floor(span[0]), math.ceil(span[1]) + 1) if span else []
    ours = [c for w in ways.values() for c in pbs[w["end"]].constraints if c.name.startswith("RK-")]
    muted = [c.mute for c in ours]
    for c in ours:
        c.mute = True
    try:
        bpy.context.view_layer.update()
        still = {CTRL + n: pbs[n].matrix.copy() for n in legs}
        was = {f: {CTRL + n: m for n, m in pose.items()} for f, pose in _poses(obj, legs, frames).items()}
    finally:
        for c, m in zip(ours, muted):
            c.mute = m
    for fc in [fc for fc in cb.fcurves if fc.data_path.startswith('["rk_')] if cb is not None else []:
        cb.fcurves.remove(fc)
    for k in mode_props(obj):
        obj[k] = 1.0 if k == "rk_unparent" else 0.0
    obj.update_tag()
    if cb is not None:
        switching.stamp(obj)
    if span:
        keyed = {CTRL + w["leg"]: switching._frames_of(cb, set(w["bones"])) for w in ways.values()}
        worst = _hold(obj, list(still), was, keyed)
        scene.frame_set(now)
        return worst
    bpy.context.view_layer.update()
    for n, m in still.items():
        switching._apply(obj, {n: switching._basis(pbs[n], m)})
    bpy.context.view_layer.update()
    return 0.0


def _rename(obj, names):
    """Rename bones, in the animations too: Blender only does that in the ones that are open."""
    others = {o.animation_data.action for o in bpy.data.objects if o != obj and o.animation_data}
    for old, new in names.items():
        obj.data.bones[old].name = new
    for action in bpy.data.actions:
        if action.library is None and action not in others:
            for cb in switching._bags(action):
                for fc in cb.fcurves:
                    n = curves.bone_of(fc)
                    if n in names:
                        fc.data_path = fc.data_path.replace('pose.bones["%s"]' % n, 'pose.bones["%s"]' % names[n], 1)


def _cross_hands(obj, right):
    """That rig's HandFollow switches each free the other hand from its arm (a slip in the rig). right: undo the mix-up."""
    ad = obj.data.animation_data
    for d in ad.drivers if ad is not None else ():
        for side, n in (("L", "LeftHand"), ("R", "RightHand")):
            if d.data_path == 'bones["%s"].use_inherit_rotation' % n:
                for v in d.driver.variables:
                    v.targets[0].data_path = 'pose.bones["Settings"]["HandFollow.%s"]' % (side if right else "RL"[side == "R"])
    obj.data.update_tag()


def use_own_switches(obj):
    """Let Mastery's FK / IK work the switches of AySplash's rig. Its bones, shapes and constraints stay: the IK controls
    get the names switching.py knows, and drivers turn its Settings."""
    s, ad = obj.pose.bones["Settings"], obj.animation_data
    if any(curves.bone_of(fc) == "Settings" and any('["%s"]' % k in fc.data_path for row in OWN_SWITCHES.values() for k in (row[0], row[2]))
           for fc in curves.fcurves(obj)):
        raise RuntimeError("This animation keys the rig's own FK / IK switches. Use those")
    action = ad.action if ad is not None else None
    set_mode(obj, 'POSE')
    keep = {k: bool(s[k]) for row in OWN_SWITCHES.values() for k in (row[0], row[2])}
    names, snaps = {}, []
    for tag, (switch_, on, follow, with_it, hand, pole) in OWN_SWITCHES.items():
        names[hand], names[pole] = CTRL + "IK-" + tag, CTRL + "Pole-" + tag
        parts = R15_LIMBS[tuple(tag.split("_"))]
        snaps += [[names[hand], parts[-1], tag], [names[pole], parts[0], tag]]
        _prop(obj, "rk_ik_" + tag, float(keep[switch_] == bool(on)), "IK on this limb")
    _rename(obj, names)
    for tag, (switch_, on, follow, with_it, _, _) in OWN_SWITCHES.items():
        for k, yes in ((switch_, on), (follow, with_it)):
            _drive(obj, s, "ik > 0.5" if yes else "ik < 0.5", '["%s"]' % k, ik="rk_ik_" + tag)
    _cross_hands(obj, True)
    obj["rk_switches"] = json.dumps({"names": names, "keep": keep, "hidden": s.hide})
    s.hide = True   # its boxes say what Mastery does now
    obj["rk_snap"], obj["rk_limbs"] = json.dumps(snaps), json.dumps(list(OWN_SWITCHES))
    obj.update_tag()
    bpy.context.view_layer.update()
    if action is not None:
        switching.stamp(obj)


def _leave_own_switches(obj):
    """AySplash's rig as it came: every animation goes back to the modes it had before. -> 0, or what moved (studs)"""
    had, s, ad, worst = json.loads(obj["rk_switches"]), obj.pose.bones["Settings"], obj.animation_data, 0.0
    modes = {"rk_ik_" + tag: float(had["keep"][row[0]] == bool(row[1])) for tag, row in OWN_SWITCHES.items()}
    open_one = (ad.action, ad.action_slot_handle) if curves.channelbag(obj) is not None else None
    for action, slot in _actions_of(obj) or [(None, 0)]:
        if action is not None:
            ad.action = action
            ad.action_slot_handle = slot
        try:
            worst = max(worst, switching.switch(obj, modes, True, limit=1e9))
        finally:
            cb = curves.channelbag(obj)
            for fc in [fc for fc in cb.fcurves if fc.data_path.startswith('["rk_')] if cb is not None else []:
                cb.fcurves.remove(fc)
    if open_one is not None:
        ad.action, ad.action_slot_handle = open_one
    for d in list(ad.drivers):
        if any(t.data_path.startswith('["rk_') for v in d.driver.variables for t in v.targets):
            ad.drivers.remove(d)
    _cross_hands(obj, False)
    for k, v in had["keep"].items():
        s[k] = v
    s.hide = had["hidden"]
    _rename(obj, {new: old for old, new in had["names"].items()})
    for k in [k for k in obj.keys() if k.startswith("rk_")]:
        del obj[k]
    obj.update_tag()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    return worst


def _give_back(obj, keep=True):
    """Take FK and Mastery's IK off again: the legs are back on the rig's own IK. keep: an animation that was changed
    meanwhile is keyed on that IK's controls; one that wasn't still has its keys.
    -> the furthest a leg is from where it was, in studs"""
    scene, now, arm, ad, pbs = bpy.context.scene, bpy.context.scene.frame_current, obj.data, obj.animation_data, obj.pose.bones
    set_mode(obj, 'POSE')
    ways, took = _ik_ways(obj), json.loads(obj["rk_took"])
    legs = [w["leg"] for w in ways.values()]
    bpy.context.view_layer.update()
    still = {n: pbs[n].matrix.copy() for n in legs}
    open_one = (ad.action, ad.action_slot_handle) if ad is not None and curves.channelbag(obj) is not None else None
    todo = []

    def use(action, slot):
        ad.action = action
        ad.action_slot_handle = slot
    for action, slot in _actions_of(obj):
        use(action, slot)
        cb = curves.channelbag(obj)
        span = curves.key_range([fc for fc in cb.fcurves if curves.bone_of(fc) is not None])
        frames = range(math.floor(span[0]), math.ceil(span[1]) + 1) if span and keep else []
        keyed = {tag: switching._frames_of(cb, {CTRL + w["leg"], CTRL + "IK-" + tag, CTRL + "Pole-" + tag}) for tag, w in ways.items()}
        todo.append((action, slot, _poses(obj, legs, frames), keyed))
    for action, slot, _, _ in todo:
        use(action, slot)
        _from_controls(obj, set())

    for d in list(obj.animation_data.drivers) if obj.animation_data is not None else []:
        if any(t.data_path.startswith('["rk_') for v in d.driver.variables for t in v.targets):
            obj.animation_data.drivers.remove(d)
    for w in ways.values():
        for c in [c for c in pbs[w["end"]].constraints if c.name.startswith("RK-")]:
            pbs[w["end"]].constraints.remove(c)
    _old_look(obj, took["look"])
    arm.show_bone_custom_shapes, arm.display_type, obj.show_in_front = took["drawn"]
    for b in took["hidden"]:
        if b in pbs:
            pbs[b].hide = False
    set_mode(obj, 'EDIT')
    for b in [b for b in arm.edit_bones if b.get(FLAG)]:
        arm.edit_bones.remove(b)
    set_mode(obj, 'POSE')
    for c in [c for c in arm.collections_all if c.name in ADDED and not len(c.bones) and not len(c.children)]:
        arm.collections.remove(c)
    for k in [k for k in obj.keys() if k.startswith("rk_")]:
        del obj[k]
    obj.update_tag()

    worst = 0.0
    for action, slot, was, keyed in todo:
        use(action, slot)
        for tag, w in ways.items() if was else ():
            worst = max(worst, _fit_own_ik(obj, tag, w, was, keyed[tag]))
    if open_one is not None:
        use(*open_one)
    scene.frame_set(now)
    if keep and (open_one is None or not todo or not todo[0][2]):   # nothing is animated: only this pose
        for tag, w in ways.items():
            bpy.context.view_layer.update()
            if switching.off(obj, {w["leg"]: still[w["leg"]]}, {w["leg"]: obj.pose.bones[w["leg"]].matrix}, stud(obj)) > switching.SAME:
                switching._apply(obj, _own_ik_at(obj, tag, w, still[w["leg"]]))
        bpy.context.view_layer.update()
    return worst


def _own_ik_at(obj, tag, w, pose):
    """Where the controls of the rig's own IK go for its leg to stand at pose."""
    at = leg_ik.targets(obj, w["leg"], tag, pose, stud(obj), w)
    pbs = obj.pose.bones
    out = {n: switching._basis(pbs[n], m, at[w["foot"]] if n == w["pole"] and pbs[n].parent == pbs[w["foot"]] else None)
           for n, m in at.items()}
    out[w["hip"]] = Matrix.Translation(out[w["hip"]].translation)
    return out


def _fit_own_ik(obj, tag, w, was, hold):
    """Key the rig's own IK where a leg is not as it was. -> the furthest it still is from that"""
    scene, s, pbs, n, frames = bpy.context.scene, stud(obj), obj.pose.bones, w["leg"], sorted(was)

    def miss():
        out = {}
        for f in frames:
            scene.frame_set(f)
            out[f] = switching.off(obj, {n: was[f][n]}, {n: pbs[n].matrix}, s)
        return out
    far = miss()
    if max(far.values()) <= switching.SAME:
        return max(far.values())
    mine, rows = [pbs[b] for b in (w["foot"], w["pole"], w["hip"]) if b], {}
    for f in frames:
        scene.frame_set(f)
        bases = _own_ik_at(obj, tag, w, was[f][n])
        for pb in mine:
            row = rows.setdefault(pb.name, [])
            row.append(switching._values(pb, bases[pb.name], row[-1] if row else None))
    cols, hold = {b: list(zip(*r)) for b, r in rows.items()}, set(hold)
    for _ in range(6):
        knots = switching._key(obj, mine, cols, frames, hold, s)
        far = miss()
        more = {f for f, m in far.items() if m > switching.SAME and f not in knots}
        if not more:
            break
        hold |= more
    return max(far.values())


def _reset(obj, names):
    for n in names:
        obj.pose.bones[n].matrix_basis = Matrix.Identity(4)


def _to_controls(obj):
    """Hand the rig's own curves to its rings. Same rest pose, same parents: the same numbers."""
    cb = curves.channelbag(obj)
    for fc in list(cb.fcurves) if cb is not None else []:
        n = curves.bone_of(fc)
        if n is None or CTRL + n not in obj.data.bones:
            continue
        path = fc.data_path.replace('pose.bones["%s"]' % n, 'pose.bones["%s"]' % (CTRL + n), 1)
        there = cb.fcurves.find(path, index=fc.array_index)
        if there is not None:
            cb.fcurves.remove(there)
        fc.data_path = path
        fc.group = cb.groups.get(CTRL + n) or cb.groups.new(CTRL + n)


@contextlib.contextmanager
def receiving(obj):
    """Around an import that keys the rig's own bones: on a rig with controls the keys end up on the controls."""
    if not has_controls(obj):
        yield
        return
    from .switching import switch as turn
    own = [pb for pb in obj.pose.bones if not pb.bone.get(FLAG)]
    free = obj.get("rk_unparent", 0.0)
    cons = [c for pb in own for c in pb.constraints if c.name.startswith("RK-")]
    for c in cons:
        c.mute = True
    for k in mode_props(obj):
        obj[k] = 0.0
    head = obj.data.bones.get(CTRL + "Head")
    if head is not None:
        head.use_inherit_rotation = True
    try:
        yield
        for n in [b.name for b in joints(obj)]:
            if CTRL + n in obj.pose.bones:
                obj.pose.bones[CTRL + n].rotation_mode = obj.pose.bones[n].rotation_mode
        _to_controls(obj)
        cb = curves.channelbag(obj)
        ik = [pb.name for pb in obj.pose.bones if pb.name.startswith(IK_CTRL)]
        # the keys that just came in are FK ones; the importer also bakes something onto whatever an IK solver aims at
        for fc in [fc for fc in cb.fcurves if fc.data_path.startswith('["rk_') or curves.bone_of(fc) in ik] if cb else []:
            cb.fcurves.remove(fc)
        _reset(obj, ik)
        for k in mode_props(obj):
            obj[k] = 0.0
        switching.stamp(obj)
    finally:
        for c in cons:
            c.mute = False
        _reset(obj, [pb.name for pb in own if CTRL + pb.name in obj.data.bones])
        obj.update_tag()
        bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    if free > 0.5:
        turn(obj, {"rk_unparent": 1.0}, True)


# ---------------------------------------------------------------- taking the controls off

def _actions_of(obj):
    """(action, slot handle) of every animation made on these controls: the open one first."""
    ad = obj.animation_data
    if ad is None:
        return []
    mine = (ad.action, ad.action_slot_handle) if curves.channelbag(obj) is not None else None
    used = {o.animation_data.action for o in bpy.data.objects if o != obj and o.animation_data}
    twins = any(o != obj and o.type == 'ARMATURE' and has_controls(o) for o in bpy.data.objects)
    out = [mine] if mine is not None else []
    for action in bpy.data.actions:
        if action.library is not None or action in used:
            continue
        names = {s.handle: s.identifier[2:] for s in action.slots}
        for cb in switching._bags(action):
            if (action, cb.slot_handle) == mine or twins and names.get(cb.slot_handle) != obj.name:
                continue
            if any(fc.data_path.startswith('["rk_') or (curves.bone_of(fc) or "").startswith(CTRL) for fc in cb.fcurves):
                out.append((action, cb.slot_handle))
    return out


def _poses(obj, names, frames):
    out = {}
    for f in frames:
        bpy.context.scene.frame_set(f)
        out[f] = {n: obj.pose.bones[n].matrix.copy() for n in names}
    return out


def _from_controls(obj, names):
    """The rings' curves back on the rig's own bones; those of everything else this module added go."""
    cb = curves.channelbag(obj)
    flagged = {b.name for b in obj.data.bones if b.get(FLAG)}
    for fc in list(cb.fcurves):
        n = curves.bone_of(fc)
        if n is None and not fc.data_path.startswith('["rk_') or n is not None and n not in flagged:
            continue
        own = n[len(CTRL):] if n is not None and n.startswith(CTRL) else None
        if own not in names:
            cb.fcurves.remove(fc)
            continue
        path = fc.data_path.replace('pose.bones["%s"]' % n, 'pose.bones["%s"]' % own, 1)
        there = cb.fcurves.find(path, index=fc.array_index)
        if there is not None:
            cb.fcurves.remove(there)
        fc.data_path = path
        fc.group = cb.groups.get(own) or cb.groups.new(own)
    for g in [g for g in cb.groups if not len(g.channels)]:
        cb.groups.remove(g)


def _hold(obj, names, was, keyed):
    """Key the bones that are not where was ({frame: {bone: matrix}}) has them, so that they are."""
    s, frames, scene, pbs = stud(obj), sorted(was), bpy.context.scene, obj.pose.bones

    def off(f, n):
        return switching.off(obj, {n: was[f][n]}, {n: pbs[n].matrix}, s)
    bad = set()
    for f in frames:
        scene.frame_set(f)
        bad |= {n for n in names if n not in bad and off(f, n) > switching.SAME}
    for n in sorted(bad, key=lambda n: depth(obj.data.bones[n])):
        pb, rows, hold = pbs[n], [], set(keyed.get(n, ()))
        for f in frames:
            scene.frame_set(f)
            up = was[f].get(pb.parent.name) if pb.parent is not None else None
            rows.append(switching._values(pb, switching._basis(pb, was[f][n], up), rows[-1] if rows else None))
        for _ in range(6):   # as a switch does it: keys, a look at them, and more where the frames between drift
            switching._key(obj, [pb], {n: list(zip(*rows))}, frames, hold, s)
            more = set()
            for f in frames:
                scene.frame_set(f)
                if off(f, n) > switching.SAME:
                    more.add(f)
            if not more - hold:
                break
            hold |= more
    worst = 0.0
    for f in frames:
        scene.frame_set(f)
        worst = max([worst] + [off(f, n) for n in names])
    return worst


def remove(obj):
    """Take off everything Mastery added. The rig's own bones get the animation, of every action made on the controls.
    -> the furthest any part is from where it was, in studs"""
    if "rk_took" in obj:
        return _give_back(obj)
    if "rk_switches" in obj:
        return _leave_own_switches(obj)
    scene, now, arm, ad = bpy.context.scene, bpy.context.scene.frame_current, obj.data, obj.animation_data
    set_mode(obj, 'POSE')
    # (an own rig's legs hang on nothing, so they are not among the joints)
    legs = [ns[0] for k, ns in R6_LIMBS.items() if "rk_ik_%s_%s" % k in obj and ns[0] in arm.bones]
    names = [b.name for b in sorted({*joints(obj), *(arm.bones[n] for n in legs)}, key=lambda b: (depth(b), b.name))]
    open_one = (ad.action, ad.action_slot_handle) if ad is not None and curves.channelbag(obj) is not None else None
    todo, modes = [], {k: obj[k] for k in mode_props(obj)}
    still = {n: obj.pose.bones[n].matrix.copy() for n in names}

    def use(action, slot):
        ad.action = action
        ad.action_slot_handle = slot
    for action, slot in _actions_of(obj):
        use(action, slot)
        cb = curves.channelbag(obj)
        span = curves.key_range([fc for fc in cb.fcurves if curves.bone_of(fc) is not None])
        frames = range(math.floor(span[0]), math.ceil(span[1]) + 1) if span else []
        keyed = {n: switching._frames_of(cb, {n, CTRL + n}) for n in names}
        for (side, limb), ns in [*R6_LIMBS.items(), *R15_LIMBS.items()]:   # a limb in IK was keyed on its foot or hand
            tag = "%s_%s" % (side, limb)
            at = switching._frames_of(cb, {CTRL + "IK-" + tag, CTRL + "Pole-" + tag})
            for n in ns:
                if n in keyed and "rk_ik_" + tag in obj:
                    keyed[n] = sorted({*keyed[n], *at})
        todo.append((action, slot, _poses(obj, names, frames), keyed))
    for k, v in modes.items():
        obj[k] = v
    for action, slot, _, _ in todo:
        use(action, slot)
        _from_controls(obj, set(names))

    for d in list(ad.drivers) if ad is not None else []:
        if any(t.data_path.startswith('["rk_') for v in d.driver.variables for t in v.targets):
            ad.drivers.remove(d)
    colls = json.loads(obj.get("rk_colls", "{}"))
    for n in names:
        pb = obj.pose.bones[n]
        for c in [c for c in pb.constraints if c.name.startswith("RK-")]:
            pb.constraints.remove(c)
        pb.hide = False
        if CTRL + n in obj.pose.bones:
            pb.rotation_mode = obj.pose.bones[CTRL + n].rotation_mode
            for c in list(pb.bone.collections):
                c.unassign(pb.bone)
            for c in colls.get(n, []):
                (arm.collections_all.get(c) or arm.collections.new(c)).assign(pb.bone)
    set_mode(obj, 'EDIT')
    for b in [b for b in arm.edit_bones if b.get(FLAG)]:
        arm.edit_bones.remove(b)
    set_mode(obj, 'POSE')
    for c in [c for c in arm.collections_all if c.name in ADDED and not len(c.bones) and not len(c.children)]:
        arm.collections.remove(c)
    for k in [k for k in obj.keys() if k.startswith("rk_")]:
        del obj[k]
    obj.update_tag()

    worst = 0.0
    for action, slot, was, keyed in todo:
        use(action, slot)
        if was:
            worst = max(worst, _hold(obj, names, was, keyed))
        if action.name.endswith(" (controls)"):
            action.name = action.name[:-len(" (controls)")] + " (no controls)"
    if open_one is not None:
        use(*open_one)
    scene.frame_set(now)
    if open_one is None or not todo[0][2]:   # nothing is animated: only this pose
        for n in names:
            switching._apply(obj, {n: switching._basis(obj.pose.bones[n], still[n])})
            bpy.context.view_layer.update()
    return worst


# ---------------------------------------------------------------- switching without a jump

def capture(obj):
    return {b.name: obj.pose.bones[b.name].matrix.copy() for b in joints(obj)}


def match(obj, pb, target):
    """Pose a control so it ends up at target, whatever it follows (parents and Child Of multiply on the left)."""
    bpy.context.view_layer.update()
    try:
        m = pb.matrix_basis @ pb.matrix.inverted() @ target
    except ValueError:
        return
    loc, rot, _ = m.decompose()
    pb.matrix_basis = Matrix.LocRotScale(loc, rot, None)
    bpy.context.view_layer.update()


def snap_ik(obj, limb, pose):
    """Line up the IK controls of a limb with a real knee or elbow to a captured pose."""
    rest = obj.data.bones
    for ctrl, a, tag in json.loads(obj["rk_snap"]):
        if tag != limb:
            continue
        there = pose[a] @ rest[a].matrix_local.inverted() @ rest[ctrl].matrix_local   # carried along by the part
        match(obj, obj.pose.bones[ctrl], there)
        if ctrl.startswith(CTRL + "Pole-") and obj["rk_ik_" + tag] > 0.5:
            # what is left is a roll about the line from hip to foot: measure it and take it out
            hip = pose[a].translation
            line = (obj.pose.bones[CTRL + "IK-" + tag].head - hip).normalized()
            for _ in range(4):
                q = (pose[a] @ obj.pose.bones[a].matrix.inverted()).to_quaternion()
                roll = 2 * math.atan2(Vector(q[1:]).dot(line), q.w)
                roll = (roll + math.pi) % math.tau - math.pi
                if abs(roll) < 1e-3:
                    break
                turn = Matrix.Translation(hip) @ Matrix.Rotation(roll, 4, line) @ Matrix.Translation(-hip)
                there = turn @ there
                match(obj, obj.pose.bones[ctrl], there)


def below_floor(obj, pose):
    """Whether a foot of this pose is under what Feet stop at the floor allows."""
    rest = obj.data.bones
    for ctrl, a, _ in json.loads(obj["rk_snap"]):
        c = obj.pose.bones[ctrl].constraints.get("RK-Floor")
        if c is not None:
            m = pose[a] @ rest[a].matrix_local.inverted() @ rest[ctrl].matrix_local
            if (obj.matrix_world @ m.translation).z < c.min_z - 1e-3:
                return True
    return False


def switch(obj, values, whole_clip):
    """switching.switch, letting feet through the floor where the animation has them there.
    -> False if it had to"""
    ok = True
    if obj.get("rk_floor", 0.0) > 0.5 and any(v and k.endswith("_leg") for k, v in values.items()):
        scene, now = bpy.context.scene, bpy.context.scene.frame_current
        span = curves.key_range(curves.bone_fcurves(obj))
        frames = range(int(span[0]) if whole_clip else now, math.ceil(span[1]) + 1) if span else []
        for f in frames or [now]:
            if span:
                scene.frame_set(f)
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


def set_rig_mode(obj, mode, whole_clip):
    if mode == 'IK' and own_controls(obj):
        add_own_ik(obj)
    _dress_old(obj)
    values = {}
    for k in mode_props(obj):
        if k.endswith("_leg"):
            values[k] = 1.0 if mode == 'IK' else 0.0
        elif k.endswith("_arm") and mode != 'IK':
            values[k] = 0.0
    return switch(obj, values, whole_clip) if values else True


def current_mode(obj):
    return 'IK' if any(obj[k] > 0.5 for k in mode_props(obj) if k != "rk_unparent") else 'FK'


# ---------------------------------------------------------------- prop bones

def add_prop(obj, hold, name):
    """A bone for something held, on a body part's grip. Studio makes a joint for it (Send joints)."""
    arm = obj.data
    s = stud(obj)
    if hold in ("Right Arm", "Left Arm", "RightHand", "LeftHand") and "transform" in arm.bones[hold]:
        mid, up, front = part_frame(obj, hold)
        at = mid - up * (s if "Arm" in hold else 0.15 * s)
    else:
        at, front = arm.bones[hold].tail_local.copy(), Vector((0, -1, 0))
    base, i = name, 2
    while name in arm.bones:
        name, i = "%s%d" % (base, i), i + 1
    set_mode(obj, 'EDIT')
    b = arm.edit_bones.new(name)
    b.head, b.tail = at, at + front * 0.6 * s
    b.parent = arm.edit_bones[hold]
    b.use_deform = False
    b["rigkit_prop"] = 1
    set_mode(obj, 'POSE')
    pb = obj.pose.bones[name]
    pb.rotation_mode = 'QUATERNION'
    _style(pb, "prop", COLORS["PROP"], 1.6)
    _collection(arm, "Props", True).assign(arm.bones[name])
    for o in obj.pose.bones:
        o.select = o == pb
    arm.bones.active = arm.bones[name]
    return name


def props_of(obj):
    return [b.name for b in obj.data.bones if b.get("rigkit_prop")]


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
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        self.report({'INFO'}, "Controls on %s (%s)" % (obj.name, kind))
        return {'FINISHED'}


def _turn(op, context, go):
    """Run a switch from a button: nothing is left half done, and what happened is said."""
    whole = context.window_manager.rigkit_switch == 'CLIP'
    try:
        if not go(whole):
            op.report({'INFO'}, FLOOR_NOTE)
    except SwitchError as e:
        op.report({'ERROR'}, str(e))
        return {'CANCELLED'}
    return {'FINISHED'}


class RIGKIT_OT_controls_mode(_RigOp, bpy.types.Operator):
    """FK: you turn each arm and leg. IK: feet stay planted, and you move the feet and the body. The first click puts
    controls on the rig; after that it switches, and the animation stays the same"""
    bl_idname = "rig_kit.controls_mode"
    bl_label = "Rig Mode"

    mode: bpy.props.EnumProperty(items=[(k, v, "") for k, v in MODES])

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and (posed_by(obj) is None or own_ik_legs(obj) is not None or own_switches(obj))

    def execute(self, context):
        obj = rig_of(context)
        if own_ik_legs(obj) is not None:
            if self.mode == 'IK':
                self.report({'INFO'}, "Its legs are on the rig's own IK already")
                return {'CANCELLED'}
            try:
                take_legs(obj)
            except RuntimeError as e:
                self.report({'ERROR'}, str(e))
                return {'CANCELLED'}
            return {'FINISHED'}
        if own_switches(obj):
            try:
                use_own_switches(obj)
            except RuntimeError as e:
                self.report({'ERROR'}, str(e))
                return {'CANCELLED'}
            _turn(self, context, lambda whole: set_rig_mode(obj, self.mode, True))
            return {'FINISHED'}
        fresh = not has_controls(obj) and not own_controls(obj)
        if fresh:
            try:
                build(obj)
            except RuntimeError as e:
                self.report({'ERROR'}, str(e))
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


class RIGKIT_OT_controls_limb(_ControlsOp, bpy.types.Operator):
    """IK on or off for one limb; the animation stays the same"""
    bl_idname = "rig_kit.controls_limb"
    bl_label = "Limb IK"

    limb: bpy.props.StringProperty()

    def execute(self, context):
        obj = rig_of(context)
        k = "rk_ik_" + self.limb
        return _turn(self, context, lambda whole: switch(obj, {k: 0.0 if obj[k] > 0.5 else 1.0}, whole))


class RIGKIT_OT_controls_follow(_ControlsOp, bpy.types.Operator):
    """Whether FK legs move with the torso; the animation stays the same"""
    bl_idname = "rig_kit.controls_follow"
    bl_label = "Legs Follow Torso"

    def execute(self, context):
        obj = rig_of(context)
        return _turn(self, context, lambda whole: switch(obj, {"rk_unparent": 0.0 if obj["rk_unparent"] > 0.5 else 1.0}, whole))


class RIGKIT_OT_controls_head(_ControlsOp, bpy.types.Operator):
    """Whether the head turns with the torso"""
    bl_idname = "rig_kit.controls_head"
    bl_label = "Head Follows Torso"

    def execute(self, context):
        obj = rig_of(context)
        b = obj.data.bones[CTRL + "Head"]
        set_mode(obj, 'POSE')
        pose = capture(obj)
        b.use_inherit_rotation = not b.use_inherit_rotation
        match(obj, obj.pose.bones[b.name], pose["Head"])
        return {'FINISHED'}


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
        return context.window_manager.invoke_props_dialog(self, width=240)

    def execute(self, context):
        obj = rig_of(context)
        pb = context.active_pose_bone
        hold = pb.name if pb is not None and pb.id_data == obj else ""
        hold = hold[len(CTRL):] if hold.startswith(CTRL) else hold
        bones = obj.data.bones
        if hold not in bones or bones[hold].get(FLAG) or bones[hold].parent is None:
            hold = next((n for n in ("Right Arm", "RightHand") if n in bones), "")
        if not hold:
            self.report({'ERROR'}, "Click the bone that holds it first")
            return {'CANCELLED'}
        name = add_prop(obj, hold, self.name.strip() or "Handle")
        self.report({'INFO'}, "Added %s on %s" % (name, hold))
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel


# 44x46 boxes, y down: a torso turning off its legs, feet held by their boxes while the hip drops
PICS = {
    'FK': [[(25, 5), (23, 17)], [(12, 24), (32, 24)], [(14, 24), (12, 41)], [(30, 24), (32, 41)],
           [(14, 20), (17, 20)], [(21, 20), (24, 20)], [(28, 20), (31, 20)],
           [(35, 6), (37, 8.5), (37.8, 11), (37.4, 13.5), (36, 16)], [(33, 14), (36, 16), (39, 14)]],
    'IK': [[(22, 6), (22, 19)], [(22, 19), (15, 28), (13, 39)], [(22, 19), (29, 28), (31, 39)],
           [(7, 36), (18, 36), (18, 43), (7, 43), (7, 36)], [(26, 36), (37, 36), (37, 43), (26, 43), (26, 36)],
           [(33, 8), (33, 18)], [(30, 15), (33, 18), (36, 15)]],
}


def _mode_tiles(B, obj, title, on, mode=None):
    """FK and IK, side by side. A rig that is neither R6 nor R15 has no limbs Mastery could put IK on."""
    mode = mode or current_mode(obj)
    B.block(title, 172.0 if on else 200.0)
    ik = kind_of(obj) != "Custom"
    B.tiles([("ctl:mode:" + k, label, PICS[k], ("op", "rig_kit.controls_mode", {"mode": k}), on and k == mode)
             for k, label in MODES if k == 'FK' or ik])
    return ik


def _this_rig(B, context, obj):
    """What goes for any rig: a bone for its weapon, and the way back."""
    from . import roblox_hud
    props, off = props_of(obj), {"disabled": True}
    B.block("This rig", 136.0)
    B.buttons([("ctl:prop", "Add weapon bone", ("op", "rig_kit.prop_add", {}), {})])
    if props:
        B.buttons([("ctl:joints", "Send it to Studio", ("op", "rig_kit.studio_joints", {}),
                    {} if roblox_hud.studio_status() == "connected" else off)])
    if has_controls(obj):
        B.buttons([("ctl:remove", "Back to its own IK" if "rk_took" in obj else "Back to its own" if "rk_switches" in obj else "Remove IK legs" if "rk_own" in obj else "Remove controls",
                    ("op", "rig_kit.controls_remove", {}), {})])
    if props:
        B.note("Weapon bones: " + ", ".join(props))


def _options(B, context, obj):
    """Only what matters in this mode: three rows at most."""
    wm, mode, head = context.window_manager, current_mode(obj), obj.data.bones.get(CTRL + "Head")
    B.block("Options", 250.0)
    if "rk_unparent" in obj and mode == 'FK':
        B.switch("ctl:follow", "Legs follow the torso", obj["rk_unparent"] < 0.5, ("op", "rig_kit.controls_follow", {}))
    if "rk_floor" in obj and mode == 'IK':
        B.switch("ctl:floor", "Feet stop at the floor", obj["rk_floor"] > 0.5,
                 ("op", "rig_kit.controls_option", {"prop": "rk_floor"}))
    if head is not None:
        B.switch("ctl:head", "Head follows the torso", head.use_inherit_rotation, ("op", "rig_kit.controls_head", {}))
    B.segmented("ctl:scope", (('CLIP', "Switch whole clip"), ('HERE', "From this frame")), wm.rigkit_switch,
                lambda v: setattr(wm, "rigkit_switch", v))
    if "rk_bend" in obj and max(obj.get("rk_ik_L_arm", 0.0), obj.get("rk_ik_R_arm", 0.0)) > 0.5:
        B.block("Arms in IK", 200.0)
        B.switch("ctl:bend", "Lean with the elbow", obj["rk_bend"] > 0.5,
                 ("op", "rig_kit.controls_option", {"prop": "rk_bend"}))


def build_panel(B, context):
    """One card in three cases: a rig something else poses, a plain one (the first click sets it up), and one with
    controls. Pick and options keep their place from the second to the third."""
    from . import roblox_hud
    obj = rig_of(context)
    if obj is None:
        B.text("Select a rig, or make one with the Roblox tool.", color="text")
        return
    by = posed_by(obj)
    if by == obj and own_ik_legs(obj) is not None:
        _mode_tiles(B, obj, "Animate the legs with", True, 'IK')
        B.block("What they do", 300.0)
        B.text("IK: the rig's own, as it is now.")
        B.text("FK: you turn the legs. They ignore the torso.")
        B.text("Your animation stays, and its own IK can come back.")
    elif own_switches(obj):
        s = obj.pose.bones["Settings"]
        _mode_tiles(B, obj, "Animate with", True, 'IK' if any(bool(s[r[0]]) == bool(r[1]) for r in OWN_SWITCHES.values()) else 'FK')
        B.block("What they do", 300.0)
        B.text("IK: feet stay planted, you move feet and body.")
        B.text("FK: you turn each arm and leg yourself.")
        B.text("The rig keeps its own controls.")
    elif by is not None:
        B.block("Controls", 330.0)
        if by == obj:
            B.text("This rig has its own controls.", color="text")
            B.text("Use those to pose it. Mastery won't add a second set on top.")
        else:
            B.text("%s moves this rig." % by.name, color="text")
            B.text("Select that one and pose it there.")
        roblox_hud.build_limb_ik(B, context)
    elif has_controls(obj):
        own = "rk_own" in obj or "rk_took" in obj
        _mode_tiles(B, obj, "Animate the legs with" if own else "Animate with", True)
        limbs = json.loads(obj["rk_limbs"])
        if limbs:
            B.block("IK per limb", 96.0)
            B.figure({tag: ("ctl:" + tag, ("op", "rig_kit.controls_limb", {"limb": tag}),
                            obj.get("rk_ik_" + tag, 0.0) > 0.5) for tag in limbs})
        _options(B, context, obj)
    elif own_controls(obj):
        _mode_tiles(B, obj, "Animate the legs with", True)
        B.block("What they do", 300.0)
        B.text("FK: the rig's own legs, as they are now.")
        B.text("IK: feet stay planted, you move feet and body.")
        B.text("Its own controls stay, and so does your animation.")
    else:
        ik = _mode_tiles(B, obj, "How do you want to animate?", False)
        B.block("What they do", 300.0)
        B.text("FK: you turn each arm and leg yourself." if ik else "FK: you turn each part yourself.")
        B.text("IK: feet stay planted, you move feet and body." if ik else "IK needs an R6 or R15 rig.")
        B.text("Switch any time. Your animation stays the same." if ik else "Your animation stays the same.")
    _this_rig(B, context, obj)


CLASSES = (RIGKIT_OT_controls_add, RIGKIT_OT_controls_mode, RIGKIT_OT_controls_limb, RIGKIT_OT_controls_follow,
           RIGKIT_OT_controls_head, RIGKIT_OT_controls_option, RIGKIT_OT_controls_remove,
           RIGKIT_OT_prop_add)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    switching.register()
    bpy.types.WindowManager.rigkit_switch = bpy.props.EnumProperty(
        name="A switch changes", items=[('HERE', "From this frame", ""), ('CLIP', "Whole clip", "")], default='CLIP')
    hud.add_panel("rig", "Rig Controls", "Rig", dock_icons.RIG, build_panel, order=10)


def unregister():
    hud.remove_panel("rig")
    switching.unregister()
    if hasattr(bpy.types.WindowManager, "rigkit_switch"):
        del bpy.types.WindowManager.rigkit_switch
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
