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

from . import body, controls, curves, dock_icons, hud, switching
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

def _turns(m):
    """How each step turns a part: vectors as long as the angle, in degrees."""
    d = np.einsum('nij,nkj->nik', m[1:, :3, :3], m[:-1, :3, :3])
    w = np.stack([d[:, 2, 1] - d[:, 1, 2], d[:, 0, 2] - d[:, 2, 0], d[:, 1, 0] - d[:, 0, 1]], 1) / 2
    sin, cos = np.linalg.norm(w, axis=1), (np.trace(d, axis1=1, axis2=2) - 1) / 2
    angle = np.degrees(np.arctan2(sin, cos))
    return w * (angle / np.maximum(sin, 1e-9))[:, None]


def strikes(total):
    """[(first frame, last frame, fastest)] of every hit: where the whole body goes at least half as fast as it ever
    does, out to where it is down to a fifth of that."""
    out, top = [], total.max() if len(total) else 0.0
    if top < 60.0:
        return out
    for pk in np.argsort(-total):
        if total[pk] < 0.5 * top:
            break
        if any(a <= pk + 1 <= b for a, b, _ in out):
            continue
        a = b = pk
        while a > 0 and total[a - 1] > 0.2 * total[pk]:
            a -= 1
        while b + 1 < len(total) and total[b + 1] > 0.2 * total[pk]:
            b += 1
        out.append((int(a), int(b) + 1, int(pk) + 1))
    return sorted(out)


def look(parts, kind, floor=0.0):
    """-> (flags, total speed per step, strikes). A flag: {code, part, bad, looks (indices), worst (an index), value}"""
    n, flags = len(parts["Torso"]), []
    turn = {p: _turns(m) for p, m in parts.items()}
    speed = {p: np.linalg.norm(w, axis=1) for p, w in turn.items()}
    total = sum(speed.values()) if n > 1 else np.zeros(0)
    hits = strikes(total) if kind == 'ATTACK' else []
    inside = np.zeros(n, bool)    # a strike is meant to be violent
    around = np.zeros(n, bool)
    for a, b, _ in hits:
        inside[max(0, a - 1):b + 2] = True
        around[max(0, a - 3):b + 4] = True

    def flag(code, part, where, value, bad=False, low=False):
        """where: bool per look; value: a number per look, the worst one is said"""
        at = np.nonzero(where)[0]
        if len(at):
            worst = at[np.argmin(value[at]) if low else np.argmax(value[at])]
            flags.append({"code": code, "part": part, "bad": bad, "looks": at.tolist(), "worst": int(worst), "value": float(value[worst])})

    for p in body.ARMS:
        d = body.share(parts[p], parts["Torso"], body.TORSO)
        flag('ARM_BODY', p, d > SUNK, d * 100, bad=d.max() > DEEP)
        d = np.maximum(*(body.share(parts[p], parts[q], body.LIMB) for q in body.LEGS))
        flag('ARM_LEG', p, d > SUNK, d * 100)
        top, low = (np.einsum('nij,j->ni', parts[p][:, :3, :3], np.array([0.0, 0.0, z])) + parts[p][:, :3, 3] for z in (0.5, -1.0))
        along, head = low - top, parts["Head"][:, :3, 3]
        t = np.clip(np.einsum('ni,ni->n', head - top, along) / np.einsum('ni,ni->n', along, along), 0, 1)
        d = np.linalg.norm(top + along * t[:, None] - head, axis=1)
        flag('ARM_HEAD', p, d < 0.9, d, low=True)
    d = body.share(parts["Left Leg"], parts["Right Leg"], body.LIMB)
    flag('LEGS', "Left Leg", (d > SUNK) & ~inside, d * 100)

    for p in body.LEGS:
        sole = np.einsum('nij,j->ni', parts[p][:, :3, :3], np.array([0.0, 0.0, -1.0])) + parts[p][:, :3, 3]
        high = sole[:, 2] - floor
        flag('FLOOR', p, high < -0.15, -high)
        if kind != 'LOOP' and n > 1:   # walking on the spot, feet slide by design
            move = np.concatenate([[0.0], np.linalg.norm(np.diff(sole[:, :2], axis=0), axis=1)])
            down = np.abs(high) < 0.15
            flag('SLIDE', p, (move > 0.05) & down & np.concatenate([[False], down[:-1]]) & ~around, move)

    for p in body.PARTS if n > 3 else ():
        s, w = speed[p], turn[p]
        jump = np.concatenate([[0.0], np.abs(np.diff(s)), [0.0]])
        flag('JOLT', p, (jump > 120.0) & ~around, jump, bad=True)
        back = np.einsum('ni,ni->n', w[1:], w[:-1]) < 0.0
        zig = np.zeros(n, bool)
        zig[1:n - 2] = back[:-1] & back[1:] & (s[1:-1] > 2.0)
        flag('JITTER', p, zig & ~inside, np.concatenate([s, [0.0]]))
        seen = w if p == "Torso" else _turns(np.linalg.inv(parts["Torso"]) @ parts[p])   # the limb's own motion
        s = np.linalg.norm(seen, axis=1)
        low, high = np.minimum(s[1:], s[:-1]), np.maximum(s[1:], s[:-1])
        ratio = np.concatenate([[0.0], np.where(low > 5.0, high / np.maximum(low, 1e-6), 0.0), [0.0]])
        flag('BUMP', p, (ratio > 3.6) & ~inside, ratio)

    if kind == 'LOOP' and n > 2:
        gap = max(np.linalg.norm(_turns(np.stack([m[-1], m[0]]))[0]) for m in parts.values())
        off = max(np.linalg.norm(m[-1][:3, 3] - m[0][:3, 3]) for m in parts.values())
        if gap > 0.5 or off > 0.02:
            flags.append({"code": 'SEAM', "part": "Torso", "bad": True, "looks": [n - 1], "worst": n - 1, "value": float(gap)})
    flags.sort(key=lambda f: (not f["bad"], list(SAYS).index(f["code"]), f["worst"]))
    return flags, total, hits


def run(obj, kind):
    """Check the open animation of a rig. -> how many flags"""
    span = curves.key_range(curves.bone_fcurves(obj))
    if span is None or span[1] - span[0] < 1:
        raise RuntimeError("Nothing to check: the rig has no animation open.")
    step = curves.scene_fps() / 60.0
    count = int(round((span[1] - span[0]) / step)) + 1
    if count > MOST:
        raise RuntimeError("That is over 30 seconds. Check it in shorter clips.")
    times = [span[0] + i * step for i in range(count)]
    parts = body.sample(obj, times)
    at, s = body.boxes(obj)
    rest = min((np.array(obj.data.bones[p].matrix_local) @ at[p])[2, 3] / s - 1.0 for p in body.LEGS)
    flags, total, hits = look(parts, kind, rest)
    for f in flags:
        f["frames"] = _stretches([int(round(times[i])) for i in f["looks"]], int(round(times[f["worst"]])))
    line = []
    if len(total):
        top = max(total.max(), 1.0)
        keep = np.linspace(0, len(total) - 1, min(len(total), 96)).astype(int)
        line = [(float(i / max(len(total) - 1, 1)), float(total[max(0, i - 1):i + 2].max() / top)) for i in keep]
    _found.update(rig=obj.name, action=obj.animation_data.action.name, flags=flags, speed=line, span=span, pick=-1, turn=0, offset=0,
                  stale=False, strikes=[tuple(int(round(times[i])) for i in h) + (h[1] - h[0] + 1,) for h in hits])
    return len(flags)


def _stretches(frames, worst):
    """[(first, last, the frame to show)]: the one with the worst look comes first."""
    out = []
    for f in sorted(set(frames)):
        if out and f - out[-1][1] <= 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    runs = [(a, b, worst if a <= worst <= b else (a + b) // 2) for a, b in out]
    return sorted(runs, key=lambda r: not r[0] <= worst <= r[1])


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
            n = run(rig_of(context), context.window_manager.rigkit_check_kind)
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        self.report({'INFO'}, "%d things to look at" % n if n else "Nothing found")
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
        f = _found["flags"][self.index]
        _found["turn"] = _found["turn"] + 1 if _found["pick"] == self.index else 0
        _found["pick"] = self.index
        context.scene.frame_set(f["frames"][_found["turn"] % len(f["frames"])][2])
        if obj.visible_get():
            controls.set_mode(obj, 'POSE')
            tag = next(("%s_%s" % k for k, ns in controls.R6_LIMBS.items() if ns[0] == f["part"]), "")
            n = "CTRL-IK-" + tag if obj.get("rk_ik_" + tag, 0.0) > 0.5 else switching.fk_name(obj, f["part"])
            for pb in obj.pose.bones:
                pb.select = pb.name == n
            obj.data.bones.active = obj.data.bones.get(n)
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel

def _scroll(d):
    _found["offset"] = max(0, _found["offset"] + d)


def _set_kind(v):
    bpy.context.window_manager.rigkit_check_kind = v
    _found["stale"] = True


def build(B, context):
    wm, obj = context.window_manager, rig_of(context)
    if not body.is_r6(obj):
        B.text("Select an R6 rig to check its animation.", color="text")
        return
    ok = RIGKIT_OT_check.poll(context)
    action = obj.animation_data.action.name if ok else ""
    mine = _found["rig"] == obj.name and _found["action"] == action and ok
    B.block("This clip is", 216.0)
    B.segmented("check:kind", KINDS, wm.rigkit_check_kind, _set_kind)
    again = mine and not _found["stale"]
    B.buttons([("check:go", "Check again" if mine else "Check it", ("op", "rig_kit.check", {}),
                {"disabled": True} if not ok else {} if again else {"style": "primary"})])
    if not mine:
        B.text("Finds arms in the body, sliding feet, jolts." if ok else "Open an animation first.")
        return
    a, b = _found["span"]
    if _found["strikes"]:
        first, last, peak, n = _found["strikes"][0]
        more = len(_found["strikes"]) - 1
        B.pair("Strike" + (" (+%d)" % more if more else ""), "%d frames, fastest %d" % (last - first + 1, peak))
    B.block("Speed", 200.0)
    now = context.scene.frame_current
    B.curve(_found["speed"], [], (now - a) / (b - a) if a <= now <= b else None)
    flags = _found["flags"]
    rows = []
    for i, f in enumerate(flags):
        runs = f["frames"]
        first = "f%d" % runs[0][0] if runs[0][0] == runs[0][1] else "f%d–%d" % runs[0][:2]
        text = SAYS[f["code"]][0]
        rows.append({"text": text % f["part"] if "%" in text else text, "note": first + (" +%d" % (len(runs) - 1) if len(runs) > 1 else ""),
                     "on": i == _found["pick"], "dot": "bad" if f["bad"] else "warn", "pick": ("op", "rig_kit.check_go", {"index": i})})
    B.listing("Worth a look · %d" % len(flags), "check", rows, 270.0, _found["offset"], _scroll,
              empty="Nothing found. Still watch it: this catches slips, not taste.")
    if _found["stale"]:
        B.note("Changed since: check again.", "warn")
    elif 0 <= _found["pick"] < len(flags):
        f = flags[_found["pick"]]
        B.note(SAYS[f["code"]][1] % f["value"] if "%" in SAYS[f["code"]][1] else SAYS[f["code"]][1])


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
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.rigkit_check_kind = bpy.props.EnumProperty(items=[(k, v, "") for k, v in KINDS])
    for at, fn in _HANDLERS:
        at.append(fn)
    hud.add_panel("check", "Check", "Check", dock_icons.CHECK, build, order=68)


def unregister():
    hud.remove_panel("check")
    for at, fn in _HANDLERS:
        if fn in at:
            at.remove(fn)
    if hasattr(bpy.types.WindowManager, "rigkit_check_kind"):
        del bpy.types.WindowManager.rigkit_check_kind
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
