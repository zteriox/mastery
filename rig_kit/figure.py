# SPDX-License-Identifier: GPL-3.0-or-later
"""A custom rig as joints and points over time: what Check measures one with (body.py is the same for R6).

Which bone is which comes from its name, then from where it is (matching.py). Everything is seen from the armature stood
upright, +Z up; lengths are in parts of how tall the rig is, so the limits fit any size.
"""
import re

import numpy as np

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import matching, shared

LIMBS = (("arm", "upperarm", "lowerarm", "hand"), ("leg", "upperleg", "lowerleg", "foot"))
TRUNK = ("hips", "torso", "chest", "neck", "head")
SIDES = {"L": "Left", "R": "Right"}
NAMES = {"upperarm": "upper arm", "lowerarm": "forearm", "upperleg": "thigh", "lowerleg": "shin"}
FINGER = re.compile(r"thumb|index|middle|mid|ring|pinky|little|finger|pointer|metacarpal", re.I)
TOE = re.compile(r"toe|ball", re.I)
TWIST = re.compile(r"twist|roll", re.I)
MOST_FACES = 400_000   # of the character: more, and the body isn't looked at for arms in it


def said(key):
    """A part's name on the card: ("lowerarm", "L") is the Left forearm. A bone goes by its own."""
    if isinstance(key, str):
        return key
    kind, side = key
    kind = NAMES.get(kind, kind)
    return "%s %s" % (SIDES[side], kind) if side else kind.capitalize()


class Figure:
    """What a rig is made of, at rest."""
    def __init__(self, obj):
        bones = obj.data.bones
        self.obj, self.turn = obj, matching._upright(obj)
        self.rest = {bone.name: self.turn @ bone.matrix_local for bone in bones}
        self.tail = {bone.name: self.turn @ bone.tail_local for bone in bones}
        self.above = {bone.name: bone.parent.name if bone.parent else "" for bone in bones}
        deform = [bone.name for bone in bones if bone.use_deform and not bone.get("rigkit_control")]
        self.bones = deform if len(deform) >= 2 else [bone.name for bone in bones]
        heights = [self.rest[name].translation.z for name in self.bones] + [self.tail[name].z for name in self.bones]
        self.low, self.tall = min(heights), max(max(heights) - min(heights), 1e-6)
        self.role = self._roles()
        self.points, self.body, self.room, self.floor = {}, None, {}, self.low
        self.right, self.front = self._way()

    # ------------------------------------------------------------ which bone is which
    def _under(self, name, top):
        while name:
            if name == top:
                return True
            name = self.above[name]
        return False

    def _roles(self):
        depth = {name: len(self.obj.data.bones[name].parent_recursive) for name in self.bones}
        found, spines = {}, []
        for name in sorted(self.bones, key=lambda name: (depth[name], len(name), name)):
            kind, side = matching._read(name)
            if kind == "torso" and not side:
                spines.append(name)
            elif kind and (side or kind in TRUNK):
                found.setdefault((kind, side), []).append(name)
        roles = {}
        for side in SIDES:
            for whole, upper, lower, end in LIMBS:
                uppers, lowers = list(found.get((upper, side), [])), list(found.get((lower, side), []))
                plain = found.get((whole, side), [])   # "Arm": the upper one, unless there is one already
                if plain and uppers and not lowers:
                    lowers = plain
                elif plain and not uppers:
                    uppers = plain
                    lowers = lowers or plain[1:]
                if not uppers and whole == "arm":
                    uppers = found.get(("shoulder", side), [])
                pair = next(((above, name) for name in lowers for above in sorted(uppers, key=lambda one: -depth[one])
                             if above != name and self._under(name, above)), None)
                if pair is None:
                    continue
                roles[upper, side], roles[lower, side] = pair
                ends = found.get((end, side), [])
                if ends:   # (an IK foot hangs on its control, not on the shin: the one where the shin ends)
                    tip = self.tail[pair[1]]
                    roles[end, side] = min(ends, key=lambda name: (not self._under(name, pair[1]), (self.rest[name].translation - tip).length))
        for kind in TRUNK:
            if (kind, "") in found:
                roles[kind, ""] = found[kind, ""][0]
        if spines:
            roles.setdefault(("hips", ""), spines[0])
            if roles["hips", ""] != spines[-1]:
                roles.setdefault(("chest", ""), spines[-1])
        self.spines = spines
        if not any(kind in ("upperarm", "upperleg") for kind, _ in roles):   # bones without names
            parents = {name: self._near(name) for name in self.bones}
            shape = matching._shape(matching._Rig(parents, {name: self.rest[name] for name in self.bones}))
            for key, name in shape.items():
                if matching._read(name)[0] is None:
                    roles.setdefault(key, name)
            ahead = sum(((self.tail[name] - self.rest[name].translation) for (kind, _), name in roles.items() if kind == "foot"), Vector())
            if ahead.y < 0:   # it looks along -Y: what is on that side is its left, not its right
                roles = {(kind, {"L": "R", "R": "L"}.get(side, "")): name for (kind, side), name in roles.items()}
        if ("chest", "") not in roles and ("upperarm", "L") in roles and ("upperarm", "R") in roles:   # what both arms hang on
            chest = self._near(roles["upperarm", "L"])
            while chest and not self._under(roles["upperarm", "R"], chest):
                chest = self._near(chest)
            if chest and chest != roles.get(("hips", "")):
                roles["chest", ""] = chest
        return roles

    def _near(self, name):
        """The bone above that counts."""
        name = self.above[name]
        while name and name not in self.bones:
            name = self.above[name]
        return name

    def _way(self):
        """Its right and its front, from where its left and right are."""
        across = Vector()
        for (kind, side), name in self.role.items():
            if side:
                across += self.rest[name].translation * (1.0 if side == "R" else -1.0)
        across.z = 0.0
        right = across.normalized() if across.length > 1e-3 * self.tall else Vector((-1, 0, 0))
        return right, Vector((0, 0, 1)).cross(right)

    def joint(self, limb, side):
        """The bones of a limb and its end: (upper, lower, end or ""), or None."""
        _, upper, lower, end = next(entry for entry in LIMBS if entry[0] == limb)
        if (upper, side) not in self.role or (lower, side) not in self.role:
            return None
        return self.role[upper, side], self.role[lower, side], self.role.get((end, side), "")

    def bone_for(self, key):
        """The bone to show for a part."""
        if isinstance(key, str):
            return key
        kind, side = {"arm": "hand", "leg": "lowerleg", "knee": "lowerleg", "elbow": "lowerarm"}.get(key[0], key[0]), key[1]
        return self.role.get((kind, side)) or self.role.get(({"hand": "lowerarm"}.get(kind, kind), side), "")

    def toes(self, side):
        foot = self.role.get(("foot", side))
        return next((name for name in self.bones if foot and TOE.search(name) and self._under(name, foot)), "")

    # ------------------------------------------------------------ its skin
    def _part(self, name):
        """What a bone's skin counts as: "arm.L", "body", "foot.R", or None (hair, a cape, what it holds)."""
        for (kind, side), bone in self.role.items():
            if bone == name:
                return {"lowerarm": "arm." + side, "hand": "arm." + side, "foot": "foot." + side, "upperleg": "leg." + side,
                        "lowerleg": "leg." + side, "upperarm": "upper." + side}.get(kind, "body")
        if name in self.spines:
            return "body"
        above = self.above.get(name)
        for (kind, side), bone in self.role.items():
            if kind == "hand" and FINGER.search(name) and self._under(name, bone):
                return "arm." + side
            if kind == "foot" and self._under(name, bone):
                return "foot." + side
        return self._part(above) if above and TWIST.search(name) else None

    def skin(self):
        """Reads the character's meshes once, at rest: points of its forearms, hands and feet on the bones that carry
        them, and the body as one surface that knows whose skin each face is."""
        obj, view = self.obj, bpy.context.view_layer
        into = self.turn @ obj.matrix_world.inverted()
        meshes = []
        for mesh in view.objects:
            if mesh.type != 'MESH' or not mesh.visible_get(view_layer=view):
                continue
            skinned = any(mod.type == 'ARMATURE' and mod.object == obj and mod.show_viewport for mod in mesh.modifiers)
            carried = mesh.parent_bone if mesh.parent == obj and mesh.parent_type == 'BONE' else next(
                (con.subtarget for con in mesh.constraints if getattr(con, "target", None) == obj and con.type in ('COPY_TRANSFORMS', 'CHILD_OF')), "")
            if skinned or carried:
                meshes.append((mesh, "" if skinned else carried))
        was = obj.data.pose_position
        clouds, places, faces, owners = {}, [], [], []
        shared.begin_bake()   # (nothing of Mastery's answers to the rest pose)
        try:
            obj.data.pose_position = 'REST'
            view.update()
            graph, count = bpy.context.evaluated_depsgraph_get(), 0
            for mesh, carried in meshes:
                shape = mesh.evaluated_get(graph)
                data = shape.data
                if not len(data.polygons):
                    continue
                count += len(data.polygons)
                if count > MOST_FACES:
                    return False
                co = np.empty(len(data.vertices) * 3, np.float32)
                data.vertices.foreach_get("co", co)
                matrix = np.array(into @ shape.matrix_world)
                co = co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
                names = [group.name for group in mesh.vertex_groups]
                if carried:
                    owner = [carried] * len(co)
                else:
                    owner = []
                    for vertex in data.vertices:
                        best, most = "", 0.0
                        for group in vertex.groups:
                            if group.weight > most and group.group < len(names) and names[group.group] in self.rest:
                                best, most = names[group.group], group.weight
                        owner.append(best)
                part = {name: self._part(name) for name in set(owner) if name}
                kinds = np.array([part.get(name) or "" for name in owner])
                for kind in {kind for kind in part.values() if kind and kind != "body" and kind[:5] != "upper"}:
                    for index in np.nonzero(kinds == kind)[0]:
                        clouds.setdefault(kind, {}).setdefault(owner[index], []).append(co[index])
                for face in data.polygons:   # a blocky limb has few corners: its sides count as well
                    kind, corners = kinds[face.vertices[0]], face.vertices
                    if kind[:4] in ("arm.", "leg."):
                        middle = sum(co[corner] for corner in corners) / len(corners)
                        spots = clouds[kind].setdefault(owner[corners[0]], [])
                        spots.append(middle)
                        if len(data.polygons) < 500:
                            spots.extend((middle + co[corner]) / 2 for corner in corners)
                start = len(places)   # the arms too: without them the skin has a hole at the shoulder, and no inside there
                places.extend(co.tolist())
                for face in data.polygons:
                    if all(kinds[corner] for corner in face.vertices):
                        faces.append([start + corner for corner in face.vertices])
                        one = face.vertices[0]
                        owners.append(owner[one] if kinds[one] == "body" or kinds[one][:4] in ("leg.", "foot") else "")
        finally:
            obj.data.pose_position = was
            view.update()
            shared.end_bake()
        for kind, bones in clouds.items():
            total = sum(len(points) for points in bones.values())
            for name, points in bones.items():
                points = np.array(points)
                if kind[:4] == "foot":   # only its sole
                    points = points[points[:, 2] < self.low_of(clouds, kind) + 0.015 * self.tall]
                    most = 40
                else:
                    most = max(4, int(100 * len(points) / total))
                if len(points):
                    self.points.setdefault(kind, []).append((name, _spread(points, most)))
        self.body = (BVHTree.FromPolygons(places, faces), owners) if len(faces) > 20 else None
        for name in set(owners) - {""}:
            corners = np.array([places[corner] for face, owner in zip(faces, owners) if owner == name for corner in face])
            self.room[name] = corners.min(axis=0), corners.max(axis=0)
        soles = [points[:, 2].min() for kind, bones in self.points.items() if kind[:4] == "foot" for _, points in bones]
        self.floor = float(min(soles)) if soles else self.low
        return True

    @staticmethod
    def low_of(clouds, kind):
        return min(point[2] for points in clouds[kind].values() for point in points)


def _spread(points, most):
    """About this many of the points, far from each other."""
    if len(points) <= most:
        return points
    points = points[np.linspace(0, len(points) - 1, min(len(points), 1500)).astype(int)]
    picked = [int(np.argmin(points[:, 2]))]
    far = np.linalg.norm(points - points[picked[0]], axis=1)
    while len(picked) < most:
        picked.append(int(np.argmax(far)))
        far = np.minimum(far, np.linalg.norm(points - points[picked[-1]], axis=1))
    return points[picked]


def sample(figure, times):
    """{bone: (frames, 4, 4)}, where its bones are. The scene goes back to where it was."""
    scene, obj, names = bpy.context.scene, figure.obj, figure.bones
    was, rows = (scene.frame_current, scene.frame_subframe), []
    try:
        for time in times:
            frame = int(np.floor(time + 1e-6))
            scene.frame_set(frame, subframe=max(0.0, min(0.999, time - frame)))
            rows.append([figure.turn @ obj.pose.bones[name].matrix for name in names])
    finally:
        scene.frame_set(was[0], subframe=was[1])
    stack = np.array([[list(map(tuple, matrix)) for matrix in row] for row in rows])
    return {name: stack[:, index] for index, name in enumerate(names)}


def turned(figure, moves, name):
    """How a bone is turned from its rest on each frame, (frames, 3, 3), without its scale."""
    pose = moves[name][:, :3, :3]
    pose = pose / np.maximum(np.linalg.norm(pose, axis=1, keepdims=True), 1e-9)
    rest = np.array(figure.rest[name].to_quaternion().to_matrix())
    return pose @ rest.T


def placed(figure, moves, name, points):
    """Points of its skin at rest, (points, 3) -> where they are, (frames, points, 3)."""
    carry = moves[name] @ np.array(figure.rest[name].inverted())
    return np.einsum('nij,kj->nki', carry[:, :3, :3], points) + carry[:, None, :3, 3]


def inside(figure, moves, kind, only=None):
    """How deep the points of an arm (or a leg) are in the body on each frame, in the rig's units; only: in the skin of
    these bones. What is in it at rest already doesn't count."""
    tree, owners = figure.body
    clouds = figure.points.get(kind, [])
    count = len(next(iter(moves.values())))
    deepest = np.zeros(count)
    back, room = {}, figure.room
    for name in (set(owners) if only is None else only & set(owners)) - {""}:   # from now to rest: the body stays, the arm goes to where it was on it
        if name in moves:
            back[name] = np.array(figure.rest[name]) @ np.linalg.inv(moves[name])

    def depth(point, name):
        spot, normal, index, _ = tree.find_nearest(point)
        if index is None or owners[index] != name:
            return 0.0
        return max(0.0, -((point[0] - spot[0]) * normal[0] + (point[1] - spot[1]) * normal[1] + (point[2] - spot[2]) * normal[2]))
    for name, points in clouds:
        if name not in moves:
            continue
        rest = np.array([max((depth(point, one) for one in back), default=0.0) for point in points])
        world = placed(figure, moves, name, points[rest < 0.01 * figure.tall])
        for one, matrices in back.items():
            local = np.einsum('nij,nkj->nki', matrices[:, :3, :3], world) + matrices[:, None, :3, 3]
            low, high = room[one]   # most points are nowhere near a part
            for frame, index in np.argwhere(((local > low) & (local < high)).all(axis=2)):
                deepest[frame] = max(deepest[frame], depth(local[frame, index], one))
    return deepest


