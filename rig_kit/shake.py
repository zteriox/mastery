# SPDX-License-Identifier: GPL-3.0-or-later
"""Camera shake: recorded handheld movement on the camera rig, after Camera Shakify (zter, 2026-12-22).

CamPart's last constraint adds an empty's movement to wherever the camera is by then: its keys, its aim, first person.
So the shake needs no key on the rig, comes off whole, and goes to Roblox in CamPart like any other movement. The empty
plays the recording as a looping action made for this scene's frame rate; no script has to run for it. How strong it is
is the constraint's influence, which can be keyed to fade it in and out.

The recordings (shakes.json) are Camera Shakify's, by Ian Hubert and Nathan Vegdahl, public domain (CC0); the code is new.
"""
import functools
import json
import os

import bpy

from . import camera, curves, hud, shared

STRONGEST = 2.0        # the constraint's full influence is this many times the recording
STUDS = 3.5            # a metre, for someone five studs tall
JOIN = 12              # frames of a recording's end that run into its start, so it loops without a jump
KIND, SPEED, SWAY = "rigkit_shake", "rigkit_shake_speed", "rigkit_shake_sway"   # on the empty
HINTS = (("THE_ZEEK_2D", "barely there"), ("THE_CLOSEUP", "a still hand"), ("THE_WEDDING", "slow drift"),
         ("SPACESHIP_SHAKE_2D", "rumble"), ("WALK_TO_THE_STORE", "walking"), ("OUT_CAR_WINDOW", "from a car"),
         ("HANDYCAM_RUN", "running"), ("INVESTIGATION", "searching, big moves"), ("BIKE_ON_GRAVEL_2D", "violent"))


@functools.lru_cache(maxsize=1)
def recordings():
    with open(os.path.join(os.path.dirname(__file__), "shakes.json"), encoding="utf-8") as f:
        return json.load(f)["shakes"]


def looped(values):
    """A recording that ends where it starts: its last frames fade into its first ones."""
    count = len(values) - JOIN
    out = [values[count + i] + (values[i] - values[count + i]) * i / JOIN if i < JOIN else values[i] for i in range(count)]
    return out + out[:1]


# ---------------------------------------------------------------- on the rig

def shaking(rig):
    """The constraint that shakes this camera rig, or None."""
    held = rig.pose.bones[camera.CAM_PART].constraints.get(camera.SHAKE) if rig is not None else None
    return held if held is not None and held.target is not None and KIND in held.target else None


def _strength_curve(rig):
    path = 'pose.bones["%s"].constraints["%s"].influence' % (camera.CAM_PART, camera.SHAKE)
    return next((curve for curve in curves.fcurves(rig) if curve.data_path == path), None)


def fades(rig):
    curve = _strength_curve(rig)
    return curve is not None and len(curve.keyframe_points) > 0


def _record(empty):
    """Write the empty's action: the recording, at this speed and this scene's frame rate."""
    shake = recordings()[empty[KIND]]
    step = curves.scene_fps() / shake["fps"] / empty[SPEED]
    for path, letter, size in (("location", "m", STUDS * empty[SWAY]), ("rotation_euler", "r", 1.0)):
        for i in range(3):
            values = looped(shake["channels"].get("%s%d" % (letter, i), [0] * (JOIN + 2)))
            curve = curves.ensure_fcurve(empty, path, i)
            curves.write_keys(curve, [frame * step for frame in range(len(values))], [value * 1e-6 * size * STRONGEST for value in values])
            if not any(modifier.type == 'CYCLES' for modifier in curve.modifiers):
                curve.modifiers.new('CYCLES')
    empty.update_tag()


def put_on(context, rig, kind):
    """Shake this camera rig, or change what it is shaken with. -> the constraint."""
    held = shaking(rig)
    if held is None:
        empty = bpy.data.objects.new("%s shake" % rig.name, None)
        (rig.users_collection or [context.scene.collection])[0].objects.link(empty)
        empty.empty_display_size, empty.hide_render = 0.1, True
        empty[SPEED], empty[SWAY] = 1.0, 1.0
        curves.ensure_action(empty, empty.name)
        constraints = rig.pose.bones[camera.CAM_PART].constraints
        held = constraints.get(camera.SHAKE) or constraints.new('COPY_TRANSFORMS')
        held.name, held.target, held.mix_mode, held.influence = camera.SHAKE, empty, 'AFTER_FULL', 1.0 / STRONGEST
        camera.put_last(rig, camera.SHAKE)
        context.view_layer.update()
        empty.hide_set(True)
    held = shaking(rig) or rig.pose.bones[camera.CAM_PART].constraints[camera.SHAKE]
    held.target[KIND] = kind
    _record(held.target)
    context.view_layer.update()
    return held


def take_off(rig):
    """The shake, its keys, its empty and its action go."""
    held, curve = rig.pose.bones[camera.CAM_PART].constraints.get(camera.SHAKE), _strength_curve(rig)
    if curve is not None:
        curves.channelbag(rig).fcurves.remove(curve)
    if held is None:
        return
    empty = held.target
    rig.pose.bones[camera.CAM_PART].constraints.remove(held)
    if empty is None or KIND not in empty or any(    # a copy of the rig still shakes with it
            constraint.target == empty for other in bpy.data.objects if camera.is_camera_rig(other)
            for constraint in other.pose.bones[camera.CAM_PART].constraints if constraint.type == 'COPY_TRANSFORMS'):
        return
    action = empty.animation_data.action if empty.animation_data else None
    bpy.data.objects.remove(empty)
    if action is not None and action.users == 0:
        bpy.data.actions.remove(action)


def set_strength(context, rig, strength, key=False):
    """1 is as it was recorded. Keyed on this frame when asked, or when it has keys already."""
    held = shaking(rig)
    held.influence = min(1.0, max(0.0, strength / STRONGEST))
    if key or fades(rig):
        held.keyframe_insert("influence", group=camera.CAM_PART)
    context.view_layer.update()


# ---------------------------------------------------------------- operators

_kinds = []


def _kind_items(_self, _context):
    if not _kinds:
        _kinds[:] = [(key, "%s  ·  %s" % (recordings()[key]["name"], hint), "", i) for i, (key, hint) in enumerate(HINTS)]
    return _kinds


class RIGKIT_OT_camera_shake(bpy.types.Operator):
    """Shake the camera rig like a camera held by hand; it goes to Roblox with the rig"""
    bl_idname = "rig_kit.camera_shake"
    bl_label = "Camera Shake"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "kind"

    kind: bpy.props.EnumProperty(name="Shake", items=_kind_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        rig = camera.the_camera_rig(context) or camera.add_camera_rig(context)
        new = shaking(rig) is None
        put_on(context, rig, self.kind)
        if new and camera.camera_of(rig) is not None:
            camera.look_through(context, camera.camera_of(rig))
        hud.tag_redraw()
        self.report({'INFO'}, "%s shakes: %s" % (rig.name, recordings()[self.kind]["name"]))
        return {'FINISHED'}


class RIGKIT_OT_camera_shake_remove(bpy.types.Operator):
    """Take the shake off the camera rig; its own animation was never changed"""
    bl_idname = "rig_kit.camera_shake_remove"
    bl_label = "Remove Shake"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return shaking(camera.the_camera_rig(context)) is not None

    def execute(self, context):
        rig = camera.the_camera_rig(context)
        take_off(rig)
        context.view_layer.update()
        hud.tag_redraw()
        self.report({'INFO'}, "%s doesn't shake any more" % rig.name)
        return {'FINISHED'}


class RIGKIT_OT_camera_shake_key(bpy.types.Operator):
    """Key how strong the shake is on this frame: 0% on one frame and 100% on a later one fades it in"""
    bl_idname = "rig_kit.camera_shake_key"
    bl_label = "Key Shake Strength"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return shaking(camera.the_camera_rig(context)) is not None

    def execute(self, context):
        rig = camera.the_camera_rig(context)
        strength = shaking(rig).influence * STRONGEST
        set_strength(context, rig, strength, key=True)
        hud.tag_redraw()
        self.report({'INFO'}, "Shake %.0f%% keyed on frame %d" % (strength * 100, context.scene.frame_current))
        return {'FINISHED'}


# ---------------------------------------------------------------- the Camera card's Shake page

def _nudge(name, change):
    def nudge(step):
        context = bpy.context
        rig = camera.the_camera_rig(context)
        held = shaking(rig)
        if held is None:
            return
        change(context, rig, held, step)
        hud.tag_redraw()
        shared.undo_later(name)
    return nudge


def _stronger(context, rig, held, step):
    set_strength(context, rig, round(held.influence * STRONGEST + step * 0.05, 2))


def _recorded(prop, low, high):
    def change(context, _rig, held, step):
        held.target[prop] = min(high, max(low, round(held.target[prop] + step * 0.1, 2)))
        _record(held.target)
        context.view_layer.update()
    return change


def build_page(builder, context, rig):
    held = shaking(rig)
    builder.block("Shake", 260.0)
    if held is None:
        builder.buttons([("cam:shake", "Add shake  ▾", ("op", "rig_kit.camera_shake", {}), {"style": "primary"})])
        builder.text("Adds a camera rig: there is none yet" if rig is None else
                     "Real handheld movement on top of %s; its own keys stay" % rig.name, color="dim")
        return
    shake = recordings()[held.target[KIND]]
    builder.buttons([("cam:shake", "%s  ▾" % shake["name"], ("op", "rig_kit.camera_shake", {}), {})])
    builder.buttons([("cam:shake_remove", "Remove shake", ("op", "rig_kit.camera_shake_remove", {}), {})])
    builder.text("%s: %s" % (rig.name, dict(HINTS)[held.target[KIND]]), color="dim")
    builder.block("How it shakes", 200.0)
    builder.steppers([("cam:shake_strength", "Strength", "%.0f%%" % (held.influence * STRONGEST * 100), _nudge("Shake strength", _stronger))])
    builder.buttons([("cam:shake_key", "Key it on frame %d" % context.scene.frame_current, ("op", "rig_kit.camera_shake_key", {}), {})])
    builder.steppers([("cam:shake_speed", "Speed", "%.0f%%" % (held.target[SPEED] * 100), _nudge("Shake speed", _recorded(SPEED, 0.1, 4.0)))])
    if any(channel[0] == "m" for channel in shake["channels"]):
        builder.steppers([("cam:shake_sway", "Sway", "%.0f%%" % (held.target[SWAY] * 100), _nudge("Shake sway", _recorded(SWAY, 0.0, 4.0)))])


CLASSES = (RIGKIT_OT_camera_shake, RIGKIT_OT_camera_shake_remove, RIGKIT_OT_camera_shake_key)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
