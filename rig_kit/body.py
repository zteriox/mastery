# SPDX-License-Identifier: GPL-3.0-or-later
"""An R6 rig as six boxes over time, in studs: what the Check and Pose tools measure with.

Everything is seen from the armature: +X the character's right, +Y its front, +Z up, whatever way its bones point.
A part is a (frames, 4, 4) stack: the middle of its box and the directions of its sides.
"""
import numpy as np

import bpy

from . import controls

PARTS = ("Torso", "Head", "Left Arm", "Right Arm", "Left Leg", "Right Leg")
ARMS, LEGS = ("Left Arm", "Right Arm"), ("Left Leg", "Right Leg")
TORSO = np.array([1.0, 0.5, 1.0])    # half sizes, in studs
LIMB = np.array([0.5, 0.5, 1.0])
GRID = np.array([(x, y, z) for x in (-0.5, 0.0, 0.5) for y in (-0.5, 0.0, 0.5) for z in np.linspace(-1.0, 1.0, 9)])

FILL = np.array([(x, y, z) for x in np.arange(-0.4, 0.5, 0.2) for y in np.arange(-0.4, 0.5, 0.2) for z in np.arange(-0.9, 1.0, 0.2)])


def is_r6(obj):
    return obj is not None and controls.kind_of(obj) == "R6" and all(part in obj.pose.bones for part in PARTS)


def boxes(obj):
    """{part: what turns its bone's matrix into its box}"""
    to_box, stud_size = {}, controls.stud(obj)
    for part in PARTS:
        middle, up, front = controls.part_frame(obj, part)
        box = np.eye(4)
        box[:3, 0], box[:3, 1], box[:3, 2], box[:3, 3] = front.cross(up), front, up, middle
        to_box[part] = np.array(obj.data.bones[part].matrix_local.inverted()) @ box
    return to_box, stud_size


def now(obj, to_box=None):
    """{part: its box on the frame that is evaluated}"""
    to_box, stud_size = to_box or boxes(obj)
    parts = {}
    for part in PARTS:
        box = np.array(obj.pose.bones[part].matrix) @ to_box[part]
        box[:3, 3] /= stud_size
        parts[part] = box
    return parts


def sample(obj, times):
    """{part: its boxes} at these scene times (frames, can be between two). The scene goes back to where it was."""
    scene, to_box = bpy.context.scene, boxes(obj)
    was, rows = (scene.frame_current, scene.frame_subframe), []
    try:
        for time in times:
            frame = int(np.floor(time + 1e-6))
            scene.frame_set(frame, subframe=max(0.0, min(0.999, time - frame)))
            rows.append(now(obj, to_box))
    finally:
        scene.frame_set(was[0], subframe=was[1])
    return {part: np.array([row[part] for row in rows]) for part in PARTS}


def depth(limb, other, half):
    """How deep a limb is inside another part's box on each frame, in studs."""
    points = np.einsum('nij,kj->nki', limb[:, :3, :3], GRID) + limb[:, None, :3, 3]
    local = np.einsum('nji,nkj->nki', other[:, :3, :3], points - other[:, None, :3, 3])
    return np.clip((half - np.abs(local)).min(2).max(1), 0.0, None)


def share(limb, other, half):
    """How much of a limb is inside another part's box on each frame, 0 to 1."""
    points = np.einsum('nij,kj->nki', limb[:, :3, :3], FILL) + limb[:, None, :3, 3]
    local = np.einsum('nji,nkj->nki', other[:, :3, :3], points - other[:, None, :3, 3])
    return (np.abs(local) < half).all(2).mean(1)


def slide_out(arm, torso, allowed):
    """The shortest way (a vector, in studs) an arm has to slide to be no deeper in the body than allowed, with its
    shoulder no higher than it can look attached. None if there is none nearby."""
    torso_turn = torso[:3, :3]
    side = 1.0 if (torso_turn.T @ (arm[:3, 3] - torso[:3, 3]))[0] >= 0.0 else -1.0
    points = (torso_turn.T @ (arm[:3, :3] @ GRID.T + (arm[:3, 3] - torso[:3, 3])[:, None])).T
    top = (torso_turn.T @ (arm[:3, :3] @ np.array([0.0, 0.0, 1.0]) + arm[:3, 3] - torso[:3, 3]))[2]
    for step, centre, reach in ((0.1, np.zeros(3), 0.9), (0.02, None, 0.1)):   # roughly, then exactly
        base = centre if centre is not None else best
        grid = np.arange(-reach, reach + 1e-6, step)
        offsets = np.array(np.meshgrid(grid, grid, grid)).reshape(3, -1).T + base
        offsets = offsets[offsets[:, 0] * side >= -0.1]
        offsets = offsets[np.argsort(np.linalg.norm(offsets, axis=1))]
        found = None
        for part in np.array_split(offsets, max(1, len(offsets) // 600)):   # nearest first, so most arms are done after one
            deep = (TORSO - np.abs(points[None] + part[:, None])).min(2).max(1)
            fits = np.nonzero((deep <= allowed) & (top + part[:, 2] <= max(1.15, top) + 1e-6))[0]
            if len(fits):
                found = part[fits[0]]
                break
        if found is None:
            return None if centre is not None else torso_turn @ base
        best = found
    return torso_turn @ best
