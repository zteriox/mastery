# SPDX-License-Identifier: GPL-3.0-or-later
"""A Driver in the game: the same handle, moved by a script while it runs, so rocks can react to the player (zter,
2026-12-22).

What the handle does is a formula on every channel of every piece (driver.py), and Luau can work those out as they are.
So Studio gets the formulas, not keys: a script on the rig (or on the model of loose parts) with side and up from -1 to 1
and the card's settings. Where a piece's bone stands is sent as seen from its part when the rig came from Studio, else
in the rig's own space, for the script to line up with the parts it finds.
"""
import re

import bpy
from mathutils import Matrix

from . import controls, curves, driver, hud


def _calls(text):
    """Every call in it with all that is between its brackets: tan(clamp(…)/2), clamp(…)…"""
    found = []
    for match in re.finditer(r"[a-z]+\(", text):
        depth, at = 1, match.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(text[at], 0)
            at += 1
        found.append(text[match.start():at])
    return found


def once(channels):
    """What several channels work out again is worked out once: ([(name, expression)], channels)."""
    first = []
    while True:
        calls = [call for text in channels for call in _calls(text)]
        again = [call for call in set(calls) if calls.count(call) > 1]
        if not again:
            return first, channels
        call, name = max(again, key=lambda call: (len(call), call)), "a%d" % (len(first) + 1)
        channels = [text.replace(call, name) for text in channels]
        first.append((name, call))


def read(context, obj, handle):
    """-> {name, fps, step, words, settings, moves, pieces}. Raises ValueError with what to do."""
    pose_bone = obj.pose.bones[handle]
    spec = driver.spec_of(pose_bone)
    if not spec["live"]:
        raise ValueError("Record the start and the end first")
    formulas = {}
    for fcurve in obj.animation_data.drivers:
        bone = curves.bone_of(fcurve)
        if bone in spec["bones"]:
            formulas[bone, fcurve.data_path.rsplit(".", 1)[-1], fcurve.array_index] = fcurve.driver.expression
    to_studio = driver_axes()
    stud = controls.stud(obj)
    pieces, skipped = [], False
    for name in spec["bones"]:
        bone, posed = obj.data.bones.get(name), obj.pose.bones.get(name)
        if bone is None:
            continue
        skipped = skipped or any((name, driver.SCALE, index) in formulas for index in range(3))
        channels = [formulas.get((name, driver.LOC, index), "%.6g" % posed.location[index]) for index in range(3)]
        channels += [formulas.get((name, driver.ROT, index), "%.6g" % posed.rotation_quaternion[index]) for index in range(4)]
        first, channels = once(channels)
        part = "transform" in bone
        if part:   # seen from its part, in studs: true wherever the part is
            stands = Matrix(bone["transform"]).inverted() @ to_studio @ bone.matrix_local
            stands.translation /= stud
        else:
            stands = to_studio @ bone.matrix_local
        rows = stands.to_3x3().normalized()
        pieces.append({"name": name, "part": part, "stands": [round(v, 5) for v in (*stands.translation, *(value for row in rows for value in row))],
                       "first": first, "channels": channels})
    words = driver.NAMES[spec["recipe"]]
    if not pieces:
        raise ValueError("This driver moves nothing")
    return {"name": handle, "fps": spec["fps"], "step": spec["step"], "stud": stud, "words": sorted(words),
            "settings": {word: [prop, round(float(pose_bone[prop]), 4)] for word, prop in words.items()},
            "reach": [list(pair) for pair in _reach(spec)], "moves": any("frame" in text for text in formulas.values()),
            "scales": skipped, "pieces": pieces}


def _reach(spec):
    if spec["recipe"] == 'RECORD':
        return ((0, 0), (0, 2)) if spec["way"] == 'UP' else ((0, 2), (0, 0))
    return driver.REACH[spec["recipe"]]


def driver_axes():
    """Blender's axes -> Roblox's."""
    from .roblox.core.constants import get_transform_to_blender
    return get_transform_to_blender().inverted()


class RIGKIT_OT_driver_send(driver._OnOne, bpy.types.Operator):
    """Send this driver to Studio as a script: in the game, code moves the handle and the pieces follow"""
    bl_idname = "rig_kit.driver_send"
    bl_label = "Send Driver to Studio"
    bl_options = {'REGISTER'}

    name: bpy.props.StringProperty(name="Name", default="", options={'SKIP_SAVE'})

    def invoke(self, context, event):
        obj, pose_bone = driver.current(context)
        self.name = driver._title(obj, pose_bone, driver.handles(context.scene)).strip("_") + " driver"
        return context.window_manager.invoke_props_dialog(self, width=280, confirm_text="Send")

    def on(self, context, obj, handle):
        from .roblox.server.requests import outbox, studio_said
        try:
            order = read(context, obj, handle)
        except ValueError as problem:
            raise RuntimeError(str(problem))
        name = self.name.strip() or "Driver"
        outbox.append({"type": "driver", "armature": obj.name, "name": name, "driver": order})
        studio_said.update(text="on its way…", bad=False)
        hud.tag_redraw()
        return "Studio saves %s in a moment%s" % (name, ". Sizes can't change in Roblox, so those stay" if order["scales"] else "")


def button():
    """For the Driver card, beside the handle's other buttons."""
    from .roblox.server.server import studio_status
    return ("driver:send", "To Studio…", ("op", "rig_kit.driver_send", {}), {} if studio_status() == "connected" else {"disabled": True})


def register():
    bpy.utils.register_class(RIGKIT_OT_driver_send)


def unregister():
    bpy.utils.unregister_class(RIGKIT_OT_driver_send)
