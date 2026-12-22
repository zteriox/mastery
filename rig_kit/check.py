# SPDX-License-Identifier: GPL-3.0-or-later
"""Check: plays an R6 animation and lists what usually looks wrong: arms in the body, legs through each other, feet that
slide, jolts, a loop that doesn't close. Click one to go to the frame with the part selected.

The idea, what is worth checking and most of the limits are from Josh's R6 animation editor, where they were measured on
a pro's attacks; the code is new, and the limits are loosened to where zter's own finished M1s pass. They are hints: a
check can say a pose is odd, not that an animation is good. How long a strike takes is only shown: that is style.
Speeds are measured 60 times a second whatever the scene's frame rate, so the limits mean the same everywhere.
"""
import math

import numpy as np

import bpy
from bpy.app.handlers import persistent

from . import body, controls, curves, dock_icons, hud, leg_ik, switching
from .controls import rig_of

KINDS = (('ATTACK', "Attack"), ('LOOP', "Loop"), ('OTHER', "Other"))
MOST = 1800          # looks at one go: 30 seconds
DEEP, SUNK = 0.25, 0.1   # how much of a limb is in another part: wrong, and worth a look (zter's finished M1s: 0.03 at most)
_found = {"rig": "", "action": "", "flags": [], "speed": [], "span": (0, 0), "strikes": [], "pick": -1, "turn": 0,
          "offset": 0, "stale": False}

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
    'BUMP': ("%s changes speed at once", "%.1f times faster from one frame to the next. Smooth the key there."),
    'SEAM': ("The loop doesn't close", "The last pose is %.1f° from the first: there is a jump when it repeats."),
}


# ---------------------------------------------------------------- measuring

def _turns(matrices):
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


def look(parts, kind, floor=0.0):
    """-> (flags, total speed per step, strikes). A flag: {code, part, bad, looks (indices), worst (an index), value}"""
    look_count, flags = len(parts["Torso"]), []
    turn = {part: _turns(matrices) for part, matrices in parts.items()}
    speed = {part: np.linalg.norm(turn_steps, axis=1) for part, turn_steps in turn.items()}
    total = sum(speed.values()) if look_count > 1 else np.zeros(0)
    hits = strikes(total) if kind == 'ATTACK' else []
    inside = np.zeros(look_count, bool)    # a strike is meant to be violent
    around = np.zeros(look_count, bool)
    for first, last, _ in hits:
        inside[max(0, first - 1):last + 2] = True
        around[max(0, first - 3):last + 4] = True

    def flag(code, part, where, value, bad=False, low=False):
        """where: bool per look; value: a number per look, the worst one is said"""
        looks_at = np.nonzero(where)[0]
        if len(looks_at):
            worst = looks_at[np.argmin(value[looks_at]) if low else np.argmax(value[looks_at])]
            flags.append({"code": code, "part": part, "bad": bad, "looks": looks_at.tolist(), "worst": int(worst), "value": float(value[worst])})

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
        part_speed, turn_steps = speed[part], turn[part]
        jump = np.concatenate([[0.0], np.abs(np.diff(part_speed)), [0.0]])
        flag('JOLT', part, (jump > 120.0) & ~around, jump, bad=True)
        back = np.einsum('ni,ni->n', turn_steps[1:], turn_steps[:-1]) < 0.0
        zigzag = np.zeros(look_count, bool)
        zigzag[1:look_count - 2] = back[:-1] & back[1:] & (part_speed[1:-1] > 2.0)
        flag('JITTER', part, zigzag & ~inside, np.concatenate([part_speed, [0.0]]))
        seen = turn_steps if part == "Torso" else _turns(np.linalg.inv(parts["Torso"]) @ parts[part])   # the limb's own motion
        part_speed = np.linalg.norm(seen, axis=1)
        slower, faster = np.minimum(part_speed[1:], part_speed[:-1]), np.maximum(part_speed[1:], part_speed[:-1])
        ratio = np.concatenate([[0.0], np.where(slower > 5.0, faster / np.maximum(slower, 1e-6), 0.0), [0.0]])
        flag('BUMP', part, (ratio > 3.6) & ~inside, ratio)

    if kind == 'LOOP' and look_count > 2:
        seam_turn = max(np.linalg.norm(_turns(np.stack([matrices[-1], matrices[0]]))[0]) for matrices in parts.values())
        seam_move = max(np.linalg.norm(matrices[-1][:3, 3] - matrices[0][:3, 3]) for matrices in parts.values())
        if seam_turn > 0.5 or seam_move > 0.02:
            flags.append({"code": 'SEAM', "part": "Torso", "bad": True, "looks": [look_count - 1], "worst": look_count - 1, "value": float(seam_turn)})
    flags.sort(key=lambda f: (not f["bad"], list(SAYS).index(f["code"]), f["worst"]))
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
    parts = body.sample(obj, times)
    to_box, stud_size = body.boxes(obj)
    rest = min((np.array(obj.data.bones[part].matrix_local) @ to_box[part])[2, 3] / stud_size - 1.0 for part in body.LEGS)
    flags, total, hits = look(parts, kind, rest)
    for flag in flags:
        flag["frames"] = _stretches([int(round(times[index])) for index in flag["looks"]], int(round(times[flag["worst"]])))
    line = []
    if len(total):
        fastest = max(total.max(), 1.0)
        keep = np.linspace(0, len(total) - 1, min(len(total), 96)).astype(int)
        line = [(float(index / max(len(total) - 1, 1)), float(total[max(0, index - 1):index + 2].max() / fastest)) for index in keep]
    _found.update(rig=obj.name, action=obj.animation_data.action.name, flags=flags, speed=line, span=span, pick=-1, turn=0, offset=0,
                  stale=False, strikes=[tuple(int(round(times[index])) for index in h) + (h[1] - h[0] + 1,) for h in hits])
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
        return body.is_r6(obj) and bool(curves.bone_fcurves(obj))

    def execute(self, context):
        try:
            count = run(rig_of(context), context.window_manager.rigkit_check_kind)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, "%d things to look at" % count if count else "Nothing found")
        return {'FINISHED'}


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
            tag = next(("%s_%s" % limb_key for limb_key, limb_bones in controls.R6_LIMBS.items() if limb_bones[0] == flag["part"]), "")
            control = leg_ik.control_name("IK", tag) if obj.get("rk_ik_" + tag, 0.0) > 0.5 else switching.fk_name(obj, flag["part"])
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
    if not body.is_r6(obj):
        builder.text("Select an R6 rig to check its animation.", color="text")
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
        builder.text("Finds arms in the body, sliding feet, jolts." if ok else "Open an animation first.")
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
    builder.listing("Worth a look · %d" % len(flags), "check", rows, 270.0, _found["offset"], _scroll,
              empty="Nothing found. Still watch it: this catches slips, not taste.")
    if _found["stale"]:
        builder.note("Changed since: check again.", "warn")
    elif 0 <= _found["pick"] < len(flags):
        flag = flags[_found["pick"]]
        builder.note(SAYS[flag["code"]][1] % flag["value"] if "%" in SAYS[flag["code"]][1] else SAYS[flag["code"]][1])
        if flag["code"] == 'SEAM':
            builder.buttons([("check:close", "Close the loop", ("op", "rig_kit.keys_close_loop", {}), {"style": "primary"})])


@persistent
def _on_change(scene, depsgraph):
    """What was found is about the keys as they were."""
    if _found["action"] and not _found["stale"]:
        _found["stale"] = any(isinstance(u.id, bpy.types.Action) and u.id.name == _found["action"] for u in depsgraph.updates)


@persistent
def _on_load(*_args):
    _found.update(rig="", action="", flags=[], speed=[], strikes=[], pick=-1, offset=0, stale=False)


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
