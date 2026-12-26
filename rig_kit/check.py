# SPDX-License-Identifier: GPL-3.0-or-later
"""Check: plays an animation and lists what usually looks wrong: arms in the body, legs through each other, feet that
slide, jolts, a loop that doesn't close. Click one to go to the frame with the part selected. R6 rigs are looked at as six
boxes, any other rig by its joints and its skin (check_rig.py).

The idea, what is worth checking and most of the limits are from Josh's R6 animation editor, where they were measured on
a pro's attacks; the code is new, and the limits are loosened to where zter's own finished M1s pass. They are hints: a
check can say a pose is odd, not that an animation is good. How long a strike takes is only shown: that is style.
Speeds are measured 60 times a second whatever the scene's frame rate, so the limits mean the same everywhere.
"""
import math

import numpy as np

import bpy
from bpy.app.handlers import persistent

from . import body, controls, curves, dock_icons, figure, hud, leg_ik, switching
from .controls import rig_of

KINDS = (('ATTACK', "Attack"), ('LOOP', "Loop"), ('OTHER', "Other"))
MOST = 1800          # looks at one go: 30 seconds
HOLD = 20            # looks at which nothing moves: a third of a second
DEEP, SUNK = 0.25, 0.1   # how much of a limb is in another part: wrong, and worth a look (zter's finished M1s: 0.03 at most)
_found = {"rig": "", "action": "", "flags": [], "speed": [], "span": (0, 0), "strikes": [], "pick": -1, "turn": 0,
          "offset": 0, "stale": False, "without": ""}

# what a flag is called on the card, and what to do about it
SAYS = {
    'ARM_BODY': ("%s in the body", "%d%% of it is inside. Pose > Arms out of the body slides it out."),
    'ARM_LEG': ("%s in a leg", "%d%% of it is inside."),
    'ARM_HEAD': ("%s in the head", "Its middle is %.2f studs from the head's."),
    'LEGS': ("Legs in each other", "%d%% of one is inside the other."),
    'SLIDE': ("%s slides", "A foot on the ground moves up to %.2f studs a frame. Plant it, or lift it."),
    'FLOOR': ("%s under the floor", "Up to %.2f studs."),
    'JOLT': ("%s jolts", "Its speed jumps by %.0f° a frame from one frame to the next."),
    'JITTER': ("%s jitters", "It turns back and forth within 3 frames. A key too many?"),
    'BUMP': ("%s hitches", "%.1f times faster from one frame to the next. Smooth the key there."),
    # a rig that isn't R6
    'ARM_IN': ("%s in the body", "It goes in by %.1f%% of the character's height."),
    'LEG_IN': ("Legs in each other", "One goes into the other by %.1f%% of the character's height."),
    'ELBOW': ("%s bent wrong", "It bends %.0f° off the way an elbow folds. Turn the upper arm, or move the elbow's pole."),
    'KNEE': ("%s bent wrong", "It bends %.0f° off the way a knee folds. Turn the thigh, or move the knee's pole."),
    'KNEE_TOES': ("%s off the toes", "The knee points %.0f° away from the foot. Turn the foot or the knee's pole."),
    'WRIST': ("%s bent too far", "The wrist is bent %.0f°: a real one stops near 75°."),
    'WRIST_TWIST': ("%s twisted off", "It is screwed %.0f° against the forearm. Share the turn with the upper arm."),
    'THIGH_TWIST': ("%s twisted off", "It is screwed %.0f° in the hip. Turn the hips, or bring the knee along."),
    'SPINE_TWIST': ("The back is wrung", "The chest is turned %.0f° against the hips. Let the hips and feet turn with it."),
    'SPINE_TIP': ("The back is folded", "The chest leans %.0f° off the hips. Lean the hips too."),
    'WEIGHT': ("%s lifts too early", "It still carries %.0f%% of the weight. Move the hips over the other foot first."),
    'SLIDE_IN': ("%s slides", "On the ground it moves %.1f%% of the character's height a frame. Plant it, or lift it."),
    'FLOOR_IN': ("%s under the floor", "Up to %.1f%% of the character's height."),
    'ELBOW_LOCK': ("%s locked straight", "The elbow has no bend left (%.0f°). Leave a little, or it looks like a stick."),
    'KNEE_LOCK': ("%s locked straight", "The knee has no bend left (%.0f°): that is where a leg pops. Leave a little."),
    # any rig
    'DEAD': ("Nothing moves", "Everything stands still for %.1f seconds. Let the pose drift or breathe."),
    'BOUNCE': ("It bobs after the hit", "The hips turn round %.0f times on the way up. Once down, let them come up in one go."),
    'SCALE': ("%s is scaled", "To %.2f of its size. Roblox drops bone scale: move bones instead."),
    'HITCH': ("The loop hitches", "The pose fits, but the speed jumps by %.1f° a frame where it repeats. Match the last keys' slope to the first."),
    'SEAM': ("The loop doesn't close", "The last pose is %.1f° from the first: there is a jump when it repeats."),
}


# ---------------------------------------------------------------- measuring

def turns(matrices):
    """How each step turns a part: vectors as long as the angle, in degrees."""
    steps = np.einsum('nij,nkj->nik', matrices[1:, :3, :3], matrices[:-1, :3, :3])
    axes = np.stack([steps[:, 2, 1] - steps[:, 1, 2], steps[:, 0, 2] - steps[:, 2, 0], steps[:, 1, 0] - steps[:, 0, 1]], 1) / 2
    sin, cos = np.linalg.norm(axes, axis=1), (np.trace(steps, axis1=1, axis2=2) - 1) / 2
    angle = np.degrees(np.arctan2(sin, cos))
    return axes * (angle / np.maximum(sin, 1e-9))[:, None]


def strikes(total):
    """[(first frame, last frame, fastest)] of every hit: where the whole body goes at least half as fast as it ever
    does, out to where it is down to a fifth of that."""
    hits, fastest = [], total.max() if len(total) else 0.0
    if fastest < 60.0:
        return hits
    for peak in np.argsort(-total):
        if total[peak] < 0.5 * fastest:
            break
        if any(first <= peak + 1 <= last for first, last, _ in hits):
            continue
        first = last = peak
        while first > 0 and total[first - 1] > 0.2 * total[peak]:
            first -= 1
        while last + 1 < len(total) and total[last + 1] > 0.2 * total[peak]:
            last += 1
        hits.append((int(first), int(last) + 1, int(peak) + 1))
    return sorted(hits)


def _collector(flags):
    def flag(code, part, where, value, bad=False, low=False):
        """where: bool per look; value: a number per look, the worst one is said"""
        looks_at = np.nonzero(where)[0]
        if len(looks_at):
            worst = looks_at[np.argmin(value[looks_at]) if low else np.argmax(value[looks_at])]
            flags.append({"code": code, "part": part, "bad": bool(bad), "looks": looks_at.tolist(), "worst": int(worst), "value": float(value[worst])})
    return flag


def _busy(hits, look_count):
    """(the looks inside a strike, and a bit around it): a strike is meant to be violent"""
    inside, around = np.zeros(look_count, bool), np.zeros(look_count, bool)
    for first, last, _ in hits:
        inside[max(0, first - 1):last + 2] = True
        around[max(0, first - 3):last + 4] = True
    return inside, around


def _motion(flag, part, turn_steps, own_steps, inside, around):
    """Jolts, jitters and sudden changes of speed of one part. own_steps: how it turns against the body."""
    look_count, part_speed = len(turn_steps) + 1, np.linalg.norm(turn_steps, axis=1)
    jump = np.concatenate([[0.0], np.abs(np.diff(part_speed)), [0.0]])
    flag('JOLT', part, (jump > 120.0) & ~around, jump, bad=True)
    back = np.einsum('ni,ni->n', turn_steps[1:], turn_steps[:-1]) < 0.0
    zigzag = np.zeros(look_count, bool)
    zigzag[1:look_count - 2] = back[:-1] & back[1:] & (part_speed[1:-1] > 2.0)
    flag('JITTER', part, zigzag & ~inside, np.concatenate([part_speed, [0.0]]))
    part_speed = np.linalg.norm(own_steps, axis=1)
    slower, faster = np.minimum(part_speed[1:], part_speed[:-1]), np.maximum(part_speed[1:], part_speed[:-1])
    ratio = np.concatenate([[0.0], np.where(slower > 5.0, faster / np.maximum(slower, 1e-6), 0.0), [0.0]])
    flag('BUMP', part, (ratio > 3.6) & ~inside, ratio)


def _turning_points(heights, least):
    """Where a height turns round, by more than this: [index], with both ends."""
    found, way = [0], 0
    for index, height in enumerate(heights):
        ahead = height - heights[found[-1]]
        if way and ahead * way > 0 or len(found) > 1 and not ahead:
            found[-1] = index
        elif abs(ahead) > least:
            way = 1 if ahead > 0 else -1
            found.append(index)
    return found


def _flow(flag, key, turn, places, tall, hits, kind):
    """The whole clip: nothing moves, the body bobs after a hit, the loop starts at another speed than it ends.
    turn: {part: its steps}; places: {part: where it is}; key: the part that carries the body."""
    look_count = len(places[key])
    turning = np.max([np.linalg.norm(steps, axis=1) for steps in turn.values()], axis=0)
    going = np.max([np.linalg.norm(np.diff(place, axis=0), axis=1) for place in places.values()], axis=0) / tall
    still = np.concatenate([[False], (turning < 0.05) & (going < 1e-4)])
    if not still[1:].all():
        for first, last, _ in _stretches(np.nonzero(still)[0].tolist(), -1):
            if last - first + 1 >= HOLD:
                where = np.zeros(look_count, bool)
                where[first:last + 1] = True
                flag('DEAD', key, where, np.full(look_count, (last - first + 1) / 60))
    if hits:
        after = places[key][hits[-1][1]:, 2]
        low = int(np.argmin(after))
        turns_round = _turning_points(after[low:], 0.004 * tall)[1:-1]
        if 1 < len(turns_round) < 4:   # (more: it is doing something else by then)
            where = np.zeros(look_count, bool)
            where[hits[-1][1] + low + np.array(turns_round)] = True
            flag('BOUNCE', key, where, np.full(look_count, float(len(turns_round))))
    if kind == 'LOOP' and look_count > 8:
        jumps = {part: np.linalg.norm(steps[-1] - steps[0]) for part, steps in turn.items()}
        inside = max(np.linalg.norm(np.diff(steps, axis=0), axis=1).max() for steps in turn.values())
        part = max(jumps, key=jumps.get)
        if jumps[part] > max(1.5, 1.2 * inside):   # the sharpest change there is
            where = np.zeros(look_count, bool)
            where[-1] = True
            flag('HITCH', part, where, np.full(look_count, jumps[part]))


def _scaled(flag, matrices_of):
    """Bone scale, which Roblox drops: the first bone that has any."""
    for part, matrices in matrices_of.items():
        size = np.linalg.norm(matrices[:, :3, :3], axis=1)
        off = np.abs(size - 1.0)
        if off.max() > 0.02:
            size = size[np.arange(len(size)), off.argmax(axis=1)]
            off = off.max(axis=1)
            flag('SCALE', part, off > 0.02, size, low=size[off.argmax()] < 1.0)
            return


def look(parts, kind, floor=0.0):
    """-> (flags, total speed per step, strikes). A flag: {code, part, bad, looks (indices), worst (an index), value}"""
    look_count, flags = len(parts["Torso"]), []
    flag = _collector(flags)
    turn = {part: turns(matrices) for part, matrices in parts.items()}
    speed = {part: np.linalg.norm(turn_steps, axis=1) for part, turn_steps in turn.items()}
    total = sum(speed.values()) if look_count > 1 else np.zeros(0)
    hits = strikes(total) if kind == 'ATTACK' else []
    inside, around = _busy(hits, look_count)

    for part in body.ARMS:
        measure = body.share(parts[part], parts["Torso"], body.TORSO)
        flag('ARM_BODY', part, measure > SUNK, measure * 100, bad=measure.max() > DEEP)
        measure = np.maximum(*(body.share(parts[part], parts[leg], body.LIMB) for leg in body.LEGS))
        flag('ARM_LEG', part, measure > SUNK, measure * 100)
        shoulder, hand_end = (np.einsum('nij,j->ni', parts[part][:, :3, :3], np.array([0.0, 0.0, z])) + parts[part][:, :3, 3]
                              for z in (0.5, -1.0))
        along, head = hand_end - shoulder, parts["Head"][:, :3, 3]
        along_t = np.clip(np.einsum('ni,ni->n', head - shoulder, along) / np.einsum('ni,ni->n', along, along), 0, 1)
        measure = np.linalg.norm(shoulder + along * along_t[:, None] - head, axis=1)
        flag('ARM_HEAD', part, measure < 0.9, measure, low=True)
    measure = body.share(parts["Left Leg"], parts["Right Leg"], body.LIMB)
    flag('LEGS', "Left Leg", (measure > SUNK) & ~inside, measure * 100)

    for part in body.LEGS:
        sole = np.einsum('nij,j->ni', parts[part][:, :3, :3], np.array([0.0, 0.0, -1.0])) + parts[part][:, :3, 3]
        height = sole[:, 2] - floor
        flag('FLOOR', part, height < -0.15, -height)
        if kind != 'LOOP' and look_count > 1:   # walking on the spot, feet slide by design
            move = np.concatenate([[0.0], np.linalg.norm(np.diff(sole[:, :2], axis=0), axis=1)])
            down = np.abs(height) < 0.15
            flag('SLIDE', part, (move > 0.05) & down & np.concatenate([[False], down[:-1]]) & ~around, move)

    for part in body.PARTS if look_count > 3 else ():
        own = turn[part] if part == "Torso" else turns(np.linalg.inv(parts["Torso"]) @ parts[part])   # the limb's own motion
        _motion(flag, part, turn[part], own, inside, around)
    if look_count > 3:
        _flow(flag, "Torso", turn, {part: matrices[:, :3, 3] for part, matrices in parts.items()}, 5.0, hits, kind)
    _scaled(flag, parts)

    if kind == 'LOOP' and look_count > 2:
        seam_turn = max(np.linalg.norm(turns(np.stack([matrices[-1], matrices[0]]))[0]) for matrices in parts.values())
        seam_move = max(np.linalg.norm(matrices[-1][:3, 3] - matrices[0][:3, 3]) for matrices in parts.values())
        if seam_turn > 0.5 or seam_move > 0.02:
            flags.append({"code": 'SEAM', "part": "Torso", "bad": True, "looks": [look_count - 1], "worst": look_count - 1, "value": float(seam_turn)})
    return flags, total, hits


def run(obj, kind):
    """Check the open animation of a rig. -> how many flags"""
    span = curves.key_range(curves.bone_fcurves(obj))
    if span is None or span[1] - span[0] < 1:
        raise RuntimeError("Nothing to check: the rig has no animation open.")
    step = curves.scene_fps() / 60.0
    count = max(2, int(round((span[1] - span[0]) / step)) + 1)
    if count > MOST:
        raise RuntimeError("That is over 30 seconds. Check it in shorter clips.")
    step = (span[1] - span[0]) / (count - 1)   # so the last look is the last frame, which a loop has to close on
    times = [span[0] + index * step for index in range(count)]
    without = ""
    if body.is_r6(obj):
        parts = body.sample(obj, times)
        to_box, stud_size = body.boxes(obj)
        rest = min((np.array(obj.data.bones[part].matrix_local) @ to_box[part])[2, 3] / stud_size - 1.0 for part in body.LEGS)
        flags, total, hits = look(parts, kind, rest)
        for flag in flags:
            flag["bone"] = flag["part"]
    else:
        from . import check_rig
        rig = figure.Figure(obj)
        rig.skin()
        flags, total, hits = check_rig.look(rig, figure.sample(rig, times), kind)
        for flag in flags:
            flag["bone"], flag["part"] = rig.bone_for(flag["part"]), figure.said(flag["part"])
        without = check_rig.without(rig)
    flags.sort(key=lambda f: (not f["bad"], list(SAYS).index(f["code"]), f["worst"]))
    for flag in flags:
        flag["frames"] = _stretches([int(round(times[index])) for index in flag["looks"]], int(round(times[flag["worst"]])))
    line = []
    if len(total):
        fastest = max(total.max(), 1.0)
        keep = np.linspace(0, len(total) - 1, min(len(total), 96)).astype(int)
        line = [(float(index / max(len(total) - 1, 1)), float(total[max(0, index - 1):index + 2].max() / fastest)) for index in keep]
    _found.update(rig=obj.name, action=obj.animation_data.action.name, flags=flags, speed=line, span=span, pick=-1, turn=0, offset=0,
                  stale=False, without=without, strikes=[tuple(int(round(times[index])) for index in h) + (h[1] - h[0] + 1,) for h in hits])
    return len(flags)


def _stretches(frames, worst):
    """[(first, last, the frame to show)]: the one with the worst look comes first."""
    stretches = []
    for frame in sorted(set(frames)):
        if stretches and frame - stretches[-1][1] <= 1:
            stretches[-1][1] = frame
        else:
            stretches.append([frame, frame])
    runs = [(first, last, worst if first <= worst <= last else (first + last) // 2) for first, last in stretches]
    return sorted(runs, key=lambda entry: not entry[0] <= worst <= entry[1])


# ---------------------------------------------------------------- operators

class RIGKIT_OT_check(bpy.types.Operator):
    """Play this animation through and list what looks off. Nothing is changed"""
    bl_idname = "rig_kit.check"
    bl_label = "Check Animation"

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and bool(curves.bone_fcurves(obj))

    def execute(self, context):
        try:
            count = run(rig_of(context), context.window_manager.rigkit_check_kind)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "%d things to look at" % count if count else "Nothing found")
        return {'FINISHED'}


def _control(obj, name):
    """What to take hold of to move a bone: its IK handle, its ring, or on a rig with its own controls what it follows."""
    tag = next(("%s_%s" % limb_key for limb_key, limb_bones in controls.R6_LIMBS.items() if limb_bones[0] == name), "")
    if tag and obj.get("rk_ik_" + tag, 0.0) > 0.5:
        return leg_ik.control_name("IK", tag)
    name = switching.fk_name(obj, name)
    for _ in range(4):
        pose_bone = obj.pose.bones.get(name)
        led = pose_bone and next((constraint.subtarget for constraint in reversed(pose_bone.constraints) if not constraint.mute
                                  and constraint.influence > 0.5 and getattr(constraint, "target", None) == obj
                                  and constraint.type in ('IK', 'COPY_TRANSFORMS', 'COPY_ROTATION', 'CHILD_OF')
                                  and constraint.subtarget in obj.pose.bones), "")
        if not led:
            break
        name = led
    return name


class RIGKIT_OT_check_go(bpy.types.Operator):
    """Go to where this is, with the part selected. Again: the next place"""
    bl_idname = "rig_kit.check_go"
    bl_label = "Show"
    bl_options = {'REGISTER', 'UNDO'}

    index: bpy.props.IntProperty(options={'HIDDEN'})

    def execute(self, context):
        obj = bpy.data.objects.get(_found["rig"])
        if obj is None or not 0 <= self.index < len(_found["flags"]):
            return {'CANCELLED'}
        flag = _found["flags"][self.index]
        _found["turn"] = _found["turn"] + 1 if _found["pick"] == self.index else 0
        _found["pick"] = self.index
        context.scene.frame_set(flag["frames"][_found["turn"] % len(flag["frames"])][2])
        if obj.visible_get():
            controls.set_mode(obj, 'POSE')
            control = _control(obj, flag["bone"])
            for pose_bone in obj.pose.bones:
                pose_bone.select = pose_bone.name == control
            obj.data.bones.active = obj.data.bones.get(control)
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel

def _scroll(step):
    _found["offset"] = max(0, _found["offset"] + step)


def _set_kind(value):
    bpy.context.window_manager.rigkit_check_kind = value
    _found["stale"] = True


def build(builder, context):
    wm, obj = context.window_manager, rig_of(context)
    if obj is None:
        builder.text("Select a rig to check its animation.", color="text")
        return
    ok = RIGKIT_OT_check.poll(context)
    action = obj.animation_data.action.name if ok else ""
    mine = _found["rig"] == obj.name and _found["action"] == action and ok
    builder.block("This clip is", 216.0)
    builder.segmented("check:kind", KINDS, wm.rigkit_check_kind, _set_kind)
    again = mine and not _found["stale"]
    builder.buttons([("check:go", "Check again" if mine else "Check it", ("op", "rig_kit.check", {}),
                {"disabled": True} if not ok else {} if again else {"style": "primary"})])
    if not mine:
        builder.text("Open an animation first." if not ok else "Finds arms in the body, sliding feet, jolts." if body.is_r6(obj)
                     else "Finds bad elbows and knees, a wrung back, arms in the body, sliding feet, jolts.")
        return
    first_frame, last_frame = _found["span"]
    if _found["strikes"]:
        first, last, peak, _length = _found["strikes"][0]
        more = len(_found["strikes"]) - 1
        builder.pair("Strike" + (" (+%d)" % more if more else ""), "%d frames, fastest %d" % (last - first + 1, peak))
    builder.block("Speed", 200.0)
    now = context.scene.frame_current
    builder.curve(_found["speed"], [], (now - first_frame) / (last_frame - first_frame) if first_frame <= now <= last_frame else None)
    flags = _found["flags"]
    rows = []
    for index, flag in enumerate(flags):
        runs = flag["frames"]
        first = "f%d" % runs[0][0] if runs[0][0] == runs[0][1] else "f%d–%d" % runs[0][:2]
        text = SAYS[flag["code"]][0]
        rows.append({"text": text % flag["part"] if "%" in text else text, "note": first + (" +%d" % (len(runs) - 1) if len(runs) > 1 else ""),
                     "on": index == _found["pick"], "dot": "bad" if flag["bad"] else "warn", "pick": ("op", "rig_kit.check_go", {"index": index})})
    builder.listing("Worth a look · %d" % len(flags), "check", rows, 278.0, _found["offset"], _scroll,
              empty="Nothing found. Still watch it: this catches slips, not taste.")
    if _found["stale"]:
        builder.note("Changed since: check again.", "warn")
    elif 0 <= _found["pick"] < len(flags):
        flag = flags[_found["pick"]]
        builder.note(SAYS[flag["code"]][1] % flag["value"] if "%" in SAYS[flag["code"]][1] else SAYS[flag["code"]][1])
        if flag["code"] == 'SEAM':
            builder.buttons([("check:close", "Close the loop", ("op", "rig_kit.keys_close_loop", {}), {"style": "primary"})])
    elif _found["without"]:
        builder.note(_found["without"])


@persistent
def _on_change(scene, depsgraph):
    """What was found is about the keys as they were."""
    if _found["action"] and not _found["stale"]:
        _found["stale"] = any(isinstance(u.id, bpy.types.Action) and u.id.name == _found["action"] for u in depsgraph.updates)


@persistent
def _on_load(*_args):
    _found.update(rig="", action="", flags=[], speed=[], strikes=[], pick=-1, offset=0, stale=False, without="")


CLASSES = (RIGKIT_OT_check, RIGKIT_OT_check_go)
_HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _on_change), (bpy.app.handlers.load_post, _on_load))


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rigkit_check_kind = bpy.props.EnumProperty(items=[(k, v, "") for k, v in KINDS])
    for handlers, handler in _HANDLERS:
        handlers.append(handler)
    hud.add_panel("check", "Check", "Check", dock_icons.CHECK, build, order=68)


def unregister():
    hud.remove_panel("check")
    for handlers, handler in _HANDLERS:
        if handler in handlers:
            handlers.remove(handler)
    if hasattr(bpy.types.WindowManager, "rigkit_check_kind"):
        del bpy.types.WindowManager.rigkit_check_kind
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
