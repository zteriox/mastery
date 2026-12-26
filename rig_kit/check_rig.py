# SPDX-License-Identifier: GPL-3.0-or-later
"""What Check looks for on a rig that isn't R6: joints that bend where a body can't, arms in the skin, feet that slide or
leave the ground with the weight on them, a back that is wrung.

What is worth a look, and most limits, are the Animation All Father's: measured on the clips of zter's own heavy rigs, the
ones that were turned down and the ones that weren't. Only what a rig has is looked at, and what wasn't is said.
"""
import numpy as np

from . import figure as figures
from .check import _busy, _collector, _flow, _motion, _scaled, strikes, turns

STRAIGHT, HINGE, KNEE_HINGE = 3.0, 40.0, 30.0   # degrees: a locked limb; how far off its hinge an elbow, a knee bends
FEW = 25.0             # a limb bent less than this has no way it bends
TOES, WRIST, WRIST_TURN, THIGH_TURN = 60.0, 75.0, 120.0, 75.0
TWIST, TIP = 60.0, 55.0    # the chest against the hips
IN, DEEP = 0.015, 0.04     # parts of its height
TOUCH, SLIDE, UNDER = 0.012, 0.01, 0.03
CARRIES = 0.6          # of the weight on a foot that leaves the ground
MOST_BONES = 60        # of a rig nothing is known of
MASS = {"hips": 0.142, "chest": 0.355, "torso": 0.355, "head": 0.081, "upperarm": 0.028, "lowerarm": 0.016, "hand": 0.006,
        "upperleg": 0.1, "lowerleg": 0.0465, "foot": 0.0145}   # of a body (Winter)


def _unit(vectors):
    return vectors / np.maximum(np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-9)


def _angle(one, other):
    return np.degrees(np.arccos(np.clip(np.einsum('...i,...i->...', _unit(one), _unit(other)), -1.0, 1.0)))


def _twist(turn, axis):
    """How far turns, (frames, 3, 3), screw round an axis, in degrees."""
    way = np.stack([turn[:, 2, 1] - turn[:, 1, 2], turn[:, 0, 2] - turn[:, 2, 0], turn[:, 1, 0] - turn[:, 0, 1]], 1)
    return np.degrees(2.0 * np.arctan2(way @ axis, 1.0 + np.trace(turn, axis1=1, axis2=2)))


class Look:
    """One clip on one rig: what is needed more than once."""
    def __init__(self, figure, moves):
        self.figure, self.moves, self.count = figure, moves, len(next(iter(moves.values())))
        self.turned = {}

    def turn(self, name):
        if name not in self.turned:
            self.turned[name] = figures.turned(self.figure, self.moves, name)
        return self.turned[name]

    def head(self, name):
        return self.moves[name][:, :3, 3]

    def tip(self, name, end=""):
        """Where a bone ends: at the next joint, or its own end."""
        if end:
            return self.head(end)
        return figures.placed(self.figure, self.moves, name, np.array([self.figure.tail[name]]))[:, 0]

    def bend(self, limb, side):
        """(degrees a knee or elbow is bent, degrees that is off its hinge)"""
        figure = self.figure
        upper, lower, end = figure.joint(limb, side)
        rest = np.array([figure.rest[upper].translation, figure.rest[lower].translation,
                         figure.rest[end].translation if end else figure.tail[lower]])
        along, on = _unit(rest[1] - rest[0]), _unit(rest[2] - rest[1])
        ahead = np.array(figure.front) * (1.0 if limb == "arm" else -1.0)   # a forearm folds forward, a shin back
        hinge, folds, at_rest = np.cross(along, on), np.cross(along, ahead), _angle(along, on)
        away = _angle(hinge, folds) if at_rest > 8.0 else 0.0
        now = [self.head(upper), self.head(lower), self.tip(lower, end)]
        thigh, shin = _unit(now[1] - now[0]), _unit(now[2] - now[1])
        if 45.0 < away < 135.0:   # bent sideways as it was made: that is where its joints lie (an R15 shoulder), not a bend
            thigh, hinge = np.einsum('nij,j->ni', self.turn(upper), on), np.cross(on, ahead)
        elif at_rest < 8.0 or away >= 135.0 and at_rest < FEW:   # (bent more, it is a leg that folds the other way)
            hinge = folds
        hinge = np.einsum('nij,j->ni', self.turn(upper), _unit(hinge))
        return _angle(thigh, shin), _angle(np.cross(thigh, shin), hinge)

    def against(self, name, other):
        """How a bone is turned against another, seen from the other at rest."""
        return np.einsum('nji,njk->nik', self.turn(other), self.turn(name))

    def sole(self, side):
        """The soles' points over time, or None."""
        clouds = self.figure.points.get("foot." + side)
        if not clouds:
            return None
        return np.concatenate([figures.placed(self.figure, self.moves, name, points) for name, points in clouds], axis=1)

    def weight(self):
        """Where its weight comes down, and where it would come to rest if it went on so: (frames, 2)"""
        figure, middle, total = self.figure, 0.0, 0.0
        for (kind, side), name in figure.role.items():
            if kind not in MASS or kind == "torso" and ("chest", "") in figure.role:
                continue
            joint = {"upperarm": "lowerarm", "lowerarm": "hand", "upperleg": "lowerleg", "lowerleg": "foot"}.get(kind)
            end = figure.role.get((joint, side), "") if joint else ""
            middle = middle + (self.head(name) + self.tip(name, end)) / 2 * MASS[kind]
            total += MASS[kind]
        middle = middle / total
        speed = np.gradient(middle, 1 / 60, axis=0) if self.count > 1 else middle * 0
        reach = np.sqrt(0.55 * figure.tall / (9.81 * figure.tall / 1.8))   # a body of its size falls like a person: slower the taller
        return middle[:, :2] + speed[:, :2] * reach


def joints(look, flag, busy):
    """Elbows, knees, wrists, thighs, the back."""
    figure = look.figure
    for side in figures.SIDES:
        for limb, code, limit in (("arm", 'ELBOW', HINGE), ("leg", 'KNEE', KNEE_HINGE)):
            names = figure.joint(limb, side)
            if names is None:
                continue
            bend, off = look.bend(limb, side)
            key = ("elbow" if limb == "arm" else "knee", side)
            if bend.max() > 15.0:   # one that never bends stands as the rig was made
                flag(code + '_LOCK', key, bend < STRAIGHT, bend, low=True)
            flag(code, key, (bend > FEW) & (off > limit), off, bad=(off[bend > FEW] > 90.0).any())
            if names[2]:
                along = np.array(_unit(np.array(figure.rest[names[2]].translation - figure.rest[names[1]].translation)))
                if limb == "arm":
                    turn = look.against(names[2], names[1])
                    bent = _angle(np.einsum('nij,j->ni', turn, along), along)
                    flag('WRIST', ("hand", side), bent > WRIST, bent, bad=bent.max() > 100.0)
                    screwed = np.abs(_twist(turn, along))
                    flag('WRIST_TWIST', ("hand", side), screwed > WRIST_TURN, screwed)
            if limb == "leg":
                if ("hips", "") in figure.role:
                    along = _unit(np.array(figure.rest[names[1]].translation - figure.rest[names[0]].translation))
                    screwed = np.abs(_twist(look.against(names[0], figure.role["hips", ""]), along))
                    flag('THIGH_TWIST', ("upperleg", side), screwed > THIGH_TURN, screwed)
                if names[2]:
                    _knee_toes(look, flag, side, names, bend)
    hips, chest = figure.role.get(("hips", "")), figure.role.get(("chest", ""))
    if hips and chest:
        turn, up = look.against(chest, hips), np.array([0.0, 0.0, 1.0])
        screwed, tipped = np.abs(_twist(turn, up)), _angle(np.einsum('nij,j->ni', turn, up), up)
        flag('SPINE_TWIST', ("chest", ""), screwed > TWIST, screwed)
        flag('SPINE_TIP', ("chest", ""), tipped > TIP, tipped)


def _knee_toes(look, flag, side, names, bend):
    """A bent knee points where its toes do (seen along the leg)."""
    figure, foot = look.figure, names[2]
    hip, knee, ankle = look.head(names[0]), look.head(names[1]), look.head(foot)
    along = _unit(ankle - hip)

    def across(way):
        return way - along * np.einsum('ni,ni->n', way, along)[:, None]
    front = across(np.einsum('nij,j->ni', look.turn(figure.toes(side) or foot), np.array(figure.front)))
    out = across(knee - hip)
    rest = np.array([figure.rest[name].translation for name in names])
    if (rest[1] - (rest[0] + rest[2]) / 2) @ np.array(figure.front) < -0.02 * figure.tall:   # knees that bend the other way
        out = -out
    off = _angle(out, front)
    sure = (bend > 40.0) & (np.linalg.norm(front, axis=1) > 0.5)
    flag('KNEE_TOES', ("knee", side), sure & (off > TOES), off)


def skin(look, flag, busy):
    """Arms in the body, legs in each other."""
    figure = look.figure
    if figure.body is None:
        return
    for side in figures.SIDES:
        if "arm." + side in figure.points:
            deep = figures.inside(figure, look.moves, "arm." + side) / figure.tall
            flag('ARM_IN', ("arm", side), deep > IN, deep * 100, bad=deep.max() > DEEP)
    if "leg.L" in figure.points and "leg.R" in figure.points:
        other = {name for (kind, side), name in figure.role.items() if side == "R" and kind in ("upperleg", "lowerleg")}
        deep = figures.inside(figure, look.moves, "leg.L", other) / figure.tall
        flag('LEG_IN', ("leg", "L"), (deep > IN) & ~busy, deep * 100)


def feet(look, flag, kind, around):
    """On the ground they stay where they are, not under it, and a foot leaves it once the other one carries."""
    figure, tall, down, middle = look.figure, look.figure.tall, {}, {}
    for side in figures.SIDES:
        sole = look.sole(side)
        if sole is None:
            continue
        height = (sole[:, :, 2] - figure.floor) / tall
        low = height.min(axis=1)
        down[side], middle[side] = low < TOUCH, sole.mean(axis=1)[:, :2]
        flag('FLOOR_IN', ("foot", side), low < -UNDER, -low * 100)
        if kind != 'LOOP' and look.count > 1:   # walking on the spot, feet slide by design
            step = np.linalg.norm(np.diff(sole[:, :, :2], axis=0), axis=2) / tall
            both = (height[1:] < TOUCH) & (height[:-1] < TOUCH)
            still = np.where(both, step, np.inf).min(axis=1)   # one that turns on its ball stands still there
            still = np.concatenate([[0.0], np.where(np.isfinite(still), still, 0.0)])
            planted = np.convolve(down[side], np.ones(9), 'same') >= 9   # not a step that skims the ground
            flag('SLIDE_IN', ("foot", side), (still > SLIDE) & planted & ~around, still * 100)
    if len(down) < 2 or kind == 'LOOP' or ("hips", "") not in figure.role:
        return
    weight = look.weight()
    for side, other in (("L", "R"), ("R", "L")):
        carried, where = np.zeros(look.count), np.zeros(look.count, bool)
        for index in range(6, look.count - 6):
            if down[side][index - 6:index].all() and not down[side][index:index + 6].any() and down[other][index - 3:index + 6].all():
                across = middle[side][index - 1] - middle[other][index - 1]
                apart = across @ across
                if apart > (0.08 * tall) ** 2:
                    carried[index] = np.clip((weight[index - 1] - middle[other][index - 1]) @ across / apart, 0.0, 1.0)
                    where[index] = carried[index] > CARRIES
        flag('WEIGHT', ("foot", side), where, carried * 100)


def look(figure, moves, kind):
    """-> (flags, total speed per step, strikes), like check.look. A part is a key of figure.role, or a bone's name."""
    seen, flags = Look(figure, moves), []
    flag, count, role = _collector(flags), seen.count, figure.role
    parts = {key: name for key, name in role.items() if key[0] not in ("neck", "torso")} or \
        {name: name for name in figure.bones[:MOST_BONES]}
    turn = {key: turns(seen.turn(name)) for key, name in parts.items()}
    speed = {key: np.linalg.norm(steps, axis=1) for key, steps in turn.items()}
    six = [key for key in parts if key[0] in ("chest", "head", "lowerarm", "lowerleg")]   # as many as an R6 rig has, for the same limits
    total = sum(speed[key] for key in six or parts) * (1.0 if six else 6.0 / len(parts)) if count > 1 else np.zeros(0)
    hits = strikes(total) if kind == 'ATTACK' else []
    inside, around = _busy(hits, count)
    joints(seen, flag, inside)
    skin(seen, flag, inside)
    feet(seen, flag, kind, around)
    _scaled(flag, moves)
    if count > 3:
        for key, name in parts.items():
            above = role.get(("hips", "")) if key[0] in ("upperleg", "lowerleg", "foot", "chest") else role.get(("chest", "")) or role.get(("hips", ""))
            own = turns(seen.against(name, above)) if above and above != name else turn[key]
            _motion(flag, key, turn[key], own, inside, around)
        base = role.get(("hips", "")) or next(iter(parts.values()))
        key = ("hips", "") if ("hips", "") in role else next(iter(parts))
        _flow(flag, key, turn, {key: seen.head(name) for key, name in parts.items()}, figure.tall, hits, kind)
        if kind == 'LOOP':
            seam_turn = max(np.linalg.norm(turns(np.stack([seen.turn(name)[-1], seen.turn(name)[0]]))[0]) for name in parts.values())
            ends = [np.array([seen.head(name)[index] - seen.head(base)[index] * (1, 1, 0) for name in parts.values()]) for index in (0, -1)]
            if seam_turn > 0.5 or np.linalg.norm(ends[1] - ends[0], axis=1).max() > 0.004 * figure.tall:   # (one that walks off is a loop too)
                flags.append({"code": 'SEAM', "part": key, "bad": True, "looks": [count - 1], "worst": count - 1, "value": float(seam_turn)})
    return flags, total, hits


def without(figure):
    """What couldn't be looked at on this rig, in a line, or ""."""
    role = figure.role
    lacks = [said for said, there in (
        ("arms", figure.joint("arm", "L") or figure.joint("arm", "R")), ("legs", figure.joint("leg", "L") or figure.joint("leg", "R")),
        ("a back", ("hips", "") in role and ("chest", "") in role), ("a skin", figure.points)) if not there]
    if len(lacks) == 4:
        return "Its bones could not be told apart: only the motion was checked."
    return "Not found on this rig, so not checked: %s." % ", ".join(lacks) if lacks else ""
