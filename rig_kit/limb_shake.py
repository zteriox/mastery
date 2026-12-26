# SPDX-License-Identifier: GPL-3.0-or-later
"""Shake (shares the Motion tile): ready-made shakes for the body, on one limb, some or all of it, as strong and as fast as
you want (zter, 2026-12-26, after "the noise graph editor: it automates shakes and u can scale it").

The work is in noise.py: Blender's own Noise on the curves, so the keys stay as they are and the Graph Editor shows it.
Without a shake picked, the page sets up the next one; with one picked, everything on it changes that one as you look.
"""
import bpy

from . import controls, curves, hud, keys, dock_icons, noise, shared
from .controls import rig_of
from .rig_names import bone_of_ring

_page = {"pick": 0, "parts": list(noise.BODY), "offset": 0}
ALL = "Whole body"


def picked(obj):
    """The shake the page is on, or None"""
    return next((shake for shake in noise.of(obj) if shake["id"] == _page["pick"]), None)


def _has_body(obj):
    return controls.kind_of(obj) != "Custom"


def _selected(obj):
    """The bones that are selected: a ring stands for the bone it moves, so the shake outlives the controls"""
    if obj.mode != 'POSE':
        return []
    return [bone_of_ring(name, obj.data.bones) or name for name in sorted(curves.selected_names(obj))]


def _parts(obj):
    shake = picked(obj)
    return shake["parts"] if shake is not None else [part for part in _page["parts"] if part in noise.BODY and _has_body(obj) or part in obj.pose.bones]


def said(obj, parts):
    """What to call these parts"""
    names = {"head": "Head", "torso": "Torso", **dict(controls.LIMB_NAMES)}
    if set(noise.BODY) <= set(parts):
        return ALL
    if not parts:
        return "nothing"
    return names.get(parts[0], hud.plain(parts[0])) if len(parts) == 1 else "%d parts" % len(parts)


def _problem(obj):
    if obj is None:
        return "Select a rig to shake"
    if controls.posed_by(obj) not in (None, obj):
        return "Another rig moves this one. Select that one"
    if keys.is_stepped(obj):
        return "Go back to smooth first: stepped keys are made from your smooth ones"
    return ""


def _span(obj):
    scene, found = bpy.context.scene, curves.key_range(curves.bone_fcurves(obj))
    return (round(found[0]), round(found[1])) if found and found[1] > found[0] else (scene.frame_start, scene.frame_end)


# ---------------------------------------------------------------- operators

_items = [(key, preset.label, preset.hint[0].upper() + preset.hint[1:]) for key, preset in noise.KINDS.items()]


class _ShakeOp:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return not _problem(rig_of(context))

    def execute(self, context):
        obj = rig_of(context)
        try:
            told = self.go(context, obj)
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        context.scene.frame_set(context.scene.frame_current)
        hud.tag_redraw()
        if told:
            self.report({'INFO'}, told)
        return {'FINISHED'}


class RIGKIT_OT_limb_shake_add(_ShakeOp, bpy.types.Operator):
    """Shake these parts from this frame on. Your keys stay as they are"""
    bl_idname = "rig_kit.limb_shake_add"
    bl_label = "Add Shake"

    kind: bpy.props.EnumProperty(name="Shake", items=_items, options={'SKIP_SAVE'})

    def go(self, context, obj):
        parts = _parts(obj)
        _page["pick"] = 0
        if not parts:
            raise RuntimeError("Pick what shakes first: click the body, or select bones and press Use selected")
        cannot = noise.cannot(obj, parts)
        parts = [part for part in parts if part not in cannot]
        if not parts:
            raise RuntimeError("%s follows something else here. Select the control that moves it, and press Use selected" % said(obj, cannot))
        now = context.scene.frame_current
        _page["pick"] = noise.put(obj, self.kind, parts, now)
        shake = picked(obj)
        return "%s on %s, frames %d to %d%s" % (noise.KINDS[self.kind].label, said(obj, parts).lower(), shake["start"], shake["end"],
                                               ". %s can't: something else moves it" % said(obj, cannot) if cannot else "")


class RIGKIT_OT_limb_shake_kind(_ShakeOp, bpy.types.Operator):
    """Another preset for this shake, on the same parts and frames"""
    bl_idname = "rig_kit.limb_shake_kind"
    bl_label = "Change Shake"

    kind: bpy.props.EnumProperty(name="Shake", items=_items, options={'SKIP_SAVE'})

    def go(self, context, obj):
        noise.change(obj, _page["pick"], kind=self.kind)


class RIGKIT_OT_limb_shake_remove(_ShakeOp, bpy.types.Operator):
    """Take this shake off. The animation is as it was before it"""
    bl_idname = "rig_kit.limb_shake_remove"
    bl_label = "Remove Shake"

    def go(self, context, obj):
        noise.remove(obj, _page["pick"])
        _page["pick"] = 0


class RIGKIT_OT_limb_shake_eye(_ShakeOp, bpy.types.Operator):
    """This shake on or off. Off is easier to pose under, and what you don't see isn't sent"""
    bl_idname = "rig_kit.limb_shake_eye"
    bl_label = "Show Shake"

    number: bpy.props.IntProperty(options={'SKIP_SAVE'})

    def go(self, context, obj):
        shake = next((shake for shake in noise.of(obj) if shake["id"] == self.number), None)
        if shake is not None:
            noise.change(obj, self.number, on=not shake["on"])


class RIGKIT_OT_limb_shake_part(_ShakeOp, bpy.types.Operator):
    """Whether this shakes"""
    bl_idname = "rig_kit.limb_shake_part"
    bl_label = "Shake This Part"

    part: bpy.props.StringProperty(options={'SKIP_SAVE'})   # one of noise.BODY, "all", "none" or "selected"

    def go(self, context, obj):
        parts = list(_parts(obj))
        if self.part == "all":
            parts = list(noise.BODY)
        elif self.part == "selected":
            parts = _selected(obj)
            if not parts:
                raise RuntimeError("Select bones first, in Pose Mode")
        elif self.part in parts:
            parts.remove(self.part)
        else:
            parts.append(self.part)
        cannot = noise.cannot(obj, [self.part] if self.part in noise.BODY else [part for part in parts if part not in noise.BODY])
        if cannot and self.part in parts + ["selected"]:
            raise RuntimeError("%s follows something else here. Select the control that moves it, and press Use selected" % said(obj, cannot))
        if picked(obj) is None:
            _page["parts"] = parts
        elif parts:
            noise.change(obj, _page["pick"], parts=parts)
        else:
            raise RuntimeError("Something has to shake. Remove takes the shake off")


class RIGKIT_OT_limb_shake_when(_ShakeOp, bpy.types.Operator):
    """Which frames shake"""
    bl_idname = "rig_kit.limb_shake_when"
    bl_label = "Shake Frames"

    which: bpy.props.StringProperty(options={'SKIP_SAVE'})   # "start" or "end" on this frame, or "clip"

    def go(self, context, obj):
        shake, now = picked(obj), context.scene.frame_current
        if shake is None:
            return
        if self.which == "clip":
            first_frame, last_frame = _span(obj)
            noise.change(obj, shake["id"], start=first_frame, end=last_frame)
        elif self.which == "start":
            noise.change(obj, shake["id"], start=now, end=max(shake["end"], now + 1))
        else:
            noise.change(obj, shake["id"], end=now, start=min(shake["start"], now - 1))


# ---------------------------------------------------------------- the page

def _pick(number):
    def go():
        _page["pick"] = 0 if _page["pick"] == number else number
        hud.tag_redraw()
    return go


def _scroll(step):
    _page["offset"] = max(0, _page["offset"] + step)
    hud.tag_redraw()


def _nudge(entry, by, low, high):
    """A stepper of the shake that is picked"""
    def run(change):
        obj = rig_of(bpy.context)
        shake = picked(obj)
        if shake is None or _problem(obj):
            return
        value = round(min(high, max(low, shake[entry] + change * by)), 2)
        if entry == "start":
            value = min(value, shake["end"] - 1)
        noise.change(obj, shake["id"], **{entry: value})
        scene = bpy.context.scene
        if not (bpy.context.screen and bpy.context.screen.is_animation_playing):
            scene.frame_set(scene.frame_current)
        shared.undo_later("Shake")
        hud.tag_redraw()
    return run


def _presets(operator, on, others):
    return [("limbshake:kind:" + key, preset.label, ("op", operator, {"kind": key}), {"style": "primary"} if key == on else others)
            for key, preset in noise.KINDS.items()]


def build(builder, context):
    obj = rig_of(context)
    problem = _problem(obj)
    if problem:
        builder.text(problem + ".", color="text")
        return
    shakes, shake, parts = noise.of(obj), picked(obj), _parts(obj)
    rows = [{"text": noise.KINDS[each["kind"]].label, "note": "%s · %d–%d" % (said(obj, each["parts"]), each["start"], each["end"]),
             "on": shake is not None and each["id"] == shake["id"], "muted": not each["on"], "pick": _pick(each["id"]),
             "eye": each["on"], "eye_action": ("op", "rig_kit.limb_shake_eye", {"number": each["id"]})}
            for each in sorted(shakes, key=lambda each: each["start"])]
    if rows:
        builder.listing("Shakes · %d" % len(rows), "limbshake", rows, 250.0, _page["offset"], _scroll, cols=1)
    if _has_body(obj):
        builder.block("What shakes", 96.0)
        builder.figure({part: ("limbshake:" + part, ("op", "rig_kit.limb_shake_part", {"part": part}), part in parts) for part in noise.BODY})
        builder.block(said(obj, parts) if parts else "Nothing yet", 150.0)
        builder.buttons([("limbshake:all", "All of it", ("op", "rig_kit.limb_shake_part", {"part": "all"}), {"disabled": True} if said(obj, parts) == ALL else {})])
    else:
        builder.block("What shakes", 200.0)
        builder.pair("Bones", said(obj, parts))
    builder.buttons([("limbshake:selected", "Use selected", ("op", "rig_kit.limb_shake_part", {"part": "selected"}), {} if _selected(obj) else {"disabled": True})])
    if shake is None:
        builder.block("Put on a shake", 230.0)
        builder.buttons(_presets("rig_kit.limb_shake_add", "", {} if parts else {"disabled": True}), cols=2)
        builder.note("Click the body for what shakes, then a preset. It starts on frame %d; your keys stay." % context.scene.frame_current
                     if _has_body(obj) else "Select the bones that shake and press Use selected, then pick a preset.")
        return
    builder.block("Preset", 230.0)
    builder.buttons(_presets("rig_kit.limb_shake_kind", shake["kind"], {}), cols=2)
    builder.block("How much", 200.0)
    builder.steppers([("limbshake:strength", "Strength", "%.0f%%" % (shake["strength"] * 100), _nudge("strength", 0.05, 0.05, 4.0))])
    builder.steppers([("limbshake:speed", "Speed", "%.0f%%" % (shake["speed"] * 100), _nudge("speed", 0.05, 0.1, 4.0))])
    builder.block("When", 300.0)
    builder.steppers([("limbshake:start", "From", "%d" % shake["start"], _nudge("start", 1, -100000, 100000)),
                      ("limbshake:end", "To", "%d" % shake["end"], _nudge("end", 1, -100000, 100000))])
    builder.steppers([("limbshake:in", "Fade in", "%d" % shake["fade_in"], _nudge("fade_in", 1, 0, 100000)),
                      ("limbshake:out", "Fade out", "%d" % shake["fade_out"], _nudge("fade_out", 1, 0, 100000))])
    builder.buttons([("limbshake:here", "Start here", ("op", "rig_kit.limb_shake_when", {"which": "start"}), {}),
                     ("limbshake:there", "End here", ("op", "rig_kit.limb_shake_when", {"which": "end"}), {}),
                     ("limbshake:clip", "Whole clip", ("op", "rig_kit.limb_shake_when", {"which": "clip"}), {})], cols=3)
    builder.block("This shake", 200.0)
    builder.buttons([("limbshake:done", "New shake", _pick(shake["id"]), {})])
    builder.buttons([("limbshake:remove", "Remove", ("op", "rig_kit.limb_shake_remove", {}), {})])
    builder.note("Hide it with the eye while you pose under it.")


CLASSES = (RIGKIT_OT_limb_shake_add, RIGKIT_OT_limb_shake_kind, RIGKIT_OT_limb_shake_remove, RIGKIT_OT_limb_shake_eye, RIGKIT_OT_limb_shake_part,
           RIGKIT_OT_limb_shake_when)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hud.add_panel("limb_shake", "Body Shake", "Shake", dock_icons.ONION, build, order=61)


def unregister():
    hud.remove_panel("limb_shake")
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
