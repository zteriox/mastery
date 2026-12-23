# SPDX-License-Identifier: GPL-3.0-or-later
"""Camera to Studio: the camera's move as a character sees it, for a script to play in the game (zter, 2026-12-22).

Every frame of the scene is read where the camera and the character really are, so any camera does (the rig's, a plain
one, or several with timeline markers that cut between them). Studio gets it from the character's root part, in studs,
with the field of view up and down. Frames a straight line already gives are left out; a cut stays a cut.
"""
import math

import bpy
from mathutils import Matrix, Vector

from . import camera, controls, curves, hud, shared

ROOTS = ("HumanoidRootPart", "Torso", "LowerTorso")
NEAR_STUDS, NEAR_ANGLE, NEAR_FOV = 0.005, math.radians(0.03), 0.02   # less than a pixel on a full HD screen
CUT_STUDS, CUT_ANGLE, CUT_FOV = 0.25, math.radians(3.0), 2.0          # a frame's step that may be a cut


def the_camera(context):
    """The camera the scene looks through; a camera rig's own when the scene's is just one that was there."""
    scene = context.scene
    shown, rig = scene.camera, camera.the_camera_rig(context)
    if any(marker.camera for marker in scene.timeline_markers):
        return shown or next(marker.camera for marker in scene.timeline_markers if marker.camera)
    if rig is not None and camera.camera_of(rig) is not None and (shown is None or not camera.is_camera_rig(shown.parent)):
        return camera.camera_of(rig)
    return shown


def the_anchor(context):
    """(the character the move is seen from, the part it hangs on), or (None, "") for the world's middle."""
    character = camera.the_character(context)
    if character is None:
        found = camera.characters(context.scene)
        character = found[0] if found else None
    root = next((name for name in ROOTS if character is not None and name in character.data.bones), "")
    return (character, root) if root else (None, "")


def anchor_rest(character, root):
    """The root part in armature space, as Roblox has a part: X right, Y up, -Z front; one stud long."""
    if character is None:
        return Matrix(((-1, 0, 0), (0, 0, 1), (0, 1, 0))).to_4x4()   # a rig here faces -Y, up is Z
    middle, up, front = controls.part_frame(character, root)
    size = controls.stud(character)
    return Matrix.Translation(middle) @ Matrix((front.cross(up) * size, up * size, -front * size)).transposed().to_4x4()


def _apart(a, b):
    """(studs, angle, field of view) between two looks."""
    return (a[0] - b[0]).length, a[1].rotation_difference(b[1]).angle, abs(a[2] - b[2])


def _between(a, b, part):
    return a[0].lerp(b[0], part), a[1].slerp(b[1], part), a[2] + (b[2] - a[2]) * part


def _keep(looks, first, last):
    """The frames from first to last a straight line doesn't already give (first and last always)."""
    kept, todo = {first, last}, [(first, last)]
    while todo:
        low, high = todo.pop()
        worst, at = 1.0, None
        for i in range(low + 1, high):
            studs, angle, fov = _apart(looks[i], _between(looks[low], looks[high], (i - low) / (high - low)))
            off = max(studs / NEAR_STUDS, angle / NEAR_ANGLE, fov / NEAR_FOV)
            if off > worst:
                worst, at = off, i
        if at is not None:
            kept.add(at)
            todo += [(low, at), (at, high)]
    return kept


def read(context):
    """-> {fps, length, part, keys: [[t, x, y, z, qx, qy, qz, qw, fov, cut]]}. Raises ValueError with what to do."""
    scene, chosen = context.scene, the_camera(context)
    if chosen is None:
        raise ValueError("There is no camera to send")
    cuts_by_marker = any(marker.camera for marker in scene.timeline_markers)
    character, root = the_anchor(context)
    rest, fps = anchor_rest(character, root), curves.scene_fps(scene)
    first_frame, last_frame, was, was_part = scene.frame_start, scene.frame_end, scene.frame_current, scene.frame_subframe
    was_camera = scene.camera

    def look(frame, part=0.0):
        scene.frame_set(frame, subframe=part)
        graph = context.evaluated_depsgraph_get()
        eye = (scene.camera if cuts_by_marker else chosen).evaluated_get(graph)
        stand = (character.evaluated_get(graph).matrix_world if character is not None else Matrix()) @ rest
        seen = stand.inverted() @ eye.matrix_world
        turn = (stand.to_3x3().normalized().inverted() @ eye.matrix_world.to_3x3().normalized()).to_quaternion()
        return seen.translation.copy(), turn, math.degrees(camera.vertical_fov(eye)), scene.camera

    shared.begin_bake()
    try:
        looks = [look(frame) for frame in range(first_frame, last_frame + 1)]
        cuts = set()
        for i in range(1, len(looks)):
            step = _apart(looks[i - 1], looks[i])
            if cuts_by_marker and looks[i][3] != looks[i - 1][3]:
                cuts.add(i)
            elif step[0] > CUT_STUDS or step[1] > CUT_ANGLE or step[2] > CUT_FOV:
                half = _apart(looks[i - 1], look(first_frame + i - 1, 0.5))   # still where it was half a frame later: a cut
                if half[0] < step[0] * 0.02 + 1e-4 and half[1] < step[1] * 0.02 + 1e-3 and half[2] < step[2] * 0.02 + 1e-3:
                    cuts.add(i)
        if camera.is_camera_rig(chosen.parent) and not cuts_by_marker:   # to and from first person, however fast the head moves
            cuts |= {frame - first_frame for frame in camera.ride_cuts(chosen.parent) if first_frame < frame <= last_frame}
    finally:
        scene.frame_set(was, subframe=was_part)
        scene.camera = was_camera
        shared.end_bake()
    kept, start = set(), 0
    for end in sorted(cuts) + [len(looks)]:
        kept |= _keep(looks, start, end - 1)
        start = end
    keys, before = [], None
    for i in sorted(kept):
        place, turn, fov, _ = looks[i]
        if before is not None and turn.dot(before) < 0:
            turn = -turn
        before = turn
        keys.append([round(i / fps, 4), *(round(v, 4) for v in place), *(round(v, 6) for v in (turn.x, turn.y, turn.z, turn.w)),
                     round(min(120.0, max(1.0, fov)), 3), 1 if i in cuts else 0])
    return {"fps": fps, "length": round((len(looks) - 1) / fps, 4), "part": root, "keys": keys}


def ask(context, name):
    """What Studio is asked to do with it."""
    character, _ = the_anchor(context)
    return {"type": "camera", "armature": character.name if character is not None else "", "name": name, "shot": read(context)}


class RIGKIT_OT_camera_send(bpy.types.Operator):
    """Save the camera's move in Studio, on the rig selected there, as a script that plays it"""
    bl_idname = "rig_kit.camera_send"
    bl_label = "Send Camera to Studio"

    name: bpy.props.StringProperty(name="Name", default="", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return the_camera(context) is not None

    def invoke(self, context, event):
        character, _ = the_anchor(context)
        anim = character.animation_data if character is not None else None
        self.name = (anim.action.name if anim is not None and anim.action is not None else "Shot") + " camera"
        return context.window_manager.invoke_props_dialog(self, width=280, confirm_text="Send")

    def execute(self, context):
        from .roblox.server.requests import outbox, studio_said
        try:
            order = ask(context, self.name.strip() or "Camera")
        except ValueError as problem:
            self.report({'ERROR'}, str(problem))
            return {'CANCELLED'}
        outbox.append(order)
        studio_said.update(text="on its way…", bad=False)
        self.report({'INFO'}, "Studio saves %s in a moment" % order["name"])
        return {'FINISHED'}


def build_block(builder, context):
    """The Camera card's last block."""
    from .roblox.server.server import studio_status
    connected, chosen = studio_status() == "connected", the_camera(context)
    character, _ = the_anchor(context)
    builder.block("To Roblox", 200.0)
    builder.buttons([("cam:send", "Send to Studio…", ("op", "rig_kit.camera_send", {}), {} if connected and chosen else {"disabled": True})])
    if chosen is None:
        builder.text("No camera yet")
    elif not connected:
        builder.text("Connect Studio first, in Roblox")
    else:
        builder.text("%s, frames %d to %d, seen from %s" % (chosen.name, context.scene.frame_start, context.scene.frame_end,
                                                            character.name if character else "the middle"))


def register():
    bpy.utils.register_class(RIGKIT_OT_camera_send)


def unregister():
    bpy.utils.unregister_class(RIGKIT_OT_camera_send)
