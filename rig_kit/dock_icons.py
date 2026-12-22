# SPDX-License-Identifier: GPL-3.0-or-later
"""The dock's icons: strokes in a 24 x 24 box, y down (hud._icon draws them). Roblox shapes where one fits: the R6 body,
the Explorer's tree, the tilted block. The Studio plugin has the same shapes in studio_plugin/src/Icons.lua: change both.
Corners are rounded here, because Blender draws a line's sharp corners with a gap."""
from math import cos, hypot, radians, sin


def arc(middle_x, middle_y, radius, start_deg, end_deg):
    steps = max(6, int(abs(end_deg - start_deg) / 5))
    return [(middle_x + radius * cos(radians(start_deg + (end_deg - start_deg) * i / steps)), middle_y + radius * sin(radians(start_deg + (end_deg - start_deg) * i / steps)))
            for i in range(steps + 1)]


def rounded(points, radius, closed=False):
    """A line with its corners rounded by r (less where a side is short)."""
    count, line = len(points), []
    for i, (x, y) in enumerate(points):
        if not closed and i in (0, count - 1):
            line.append((x, y))
            continue
        (before_x, before_y), (after_x, after_y) = points[i - 1], points[(i + 1) % count]
        before_length, after_length = hypot(before_x - x, before_y - y), hypot(after_x - x, after_y - y)
        cut = min(radius, before_length / 2, after_length / 2)
        start_x, start_y, end_x, end_y = x + (before_x - x) * cut / before_length, y + (before_y - y) * cut / before_length, x + (after_x - x) * cut / after_length, y + (after_y - y) * cut / after_length
        for t in (i / 8 for i in range(9)):
            start_weight, corner_weight, end_weight = (1 - t) ** 2, 2 * t * (1 - t), t * t
            line.append((start_weight * start_x + corner_weight * x + end_weight * end_x, start_weight * start_y + corner_weight * y + end_weight * end_y))
    return line + line[:2] if closed else line   # a little past the start, so the join closes


def box(x0, y0, x1, y1, radius):
    return rounded([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], radius, True)


def turned(points, degrees):
    """Points around (0, 0), turned and moved to the middle of the icon."""
    cos_turn, sin_turn = cos(radians(degrees)), sin(radians(degrees))
    return [(12 + x * cos_turn - y * sin_turn, 12 + x * sin_turn + y * cos_turn) for x, y in points]


def curve(start, start_handle, end_handle, end):
    points = []
    for i in range(13):
        t = i / 12
        rest = 1 - t
        points.append(tuple(rest ** 3 * start[axis] + 3 * t * rest * rest * start_handle[axis] + 3 * t * t * rest * end_handle[axis] + t ** 3 * end[axis] for axis in (0, 1)))
    return points


def _bone():
    end = arc(6.2, -2.3, 2.4, 165.5, 433) + arc(6.2, 2.3, 2.4, -73, 194.5)
    pts = end + [(-x, -y) for x, y in end]
    return turned(pts + pts[:2], -45)


# an R6 body: head, arms and torso and legs in one outline, the gap between the legs
RIG = [box(9.25, 1.5, 14.75, 6.5, 1.5),
       rounded([(4, 9), (20, 9), (20, 15.5), (16, 15.5), (16, 22), (8, 22), (8, 15.5), (4, 15.5)], 1.2, True),
       [(12, 16), (12, 22)]]
BONES = [_bone()]
# a handle, and the line it bends
DRIVER = [("circle", 17.5, 6.5, 3.2), curve((4.5, 21.5), (4.5, 13), (6, 6.5), (14.3, 6.5)), [(1.8, 21.5), (7.2, 21.5)]]
# a turn around a point
PIVOT = [("circle", 12, 12, 2.2), arc(12, 12, 8.5, 8, 315) + [(20.5, 8.5)],
         rounded([(20.5, 3.2), (20.5, 8.5), (15.2, 8.5)], 0.5)]
# the Explorer's tree: a block and the one under it
PARENT = [box(3, 3, 10, 10, 1.5), box(14, 14, 21, 21, 1.5), rounded([(6.5, 10), (6.5, 17.5), (14, 17.5)], 2)]
# the R6 body with an arm up
POSE = [box(9.75, 2, 15.25, 7, 1.5),
        rounded([(3, 3.5), (6.8, 3.5), (6.8, 9.5), (21, 9.5), (21, 16), (17, 16), (17, 22), (8.5, 22), (8.5, 15.5), (3, 12)], 1.2, True),
        [(12.75, 16.5), (12.75, 22)]]
PATHS = [("circle", 4, 18, 2), ("circle", 12, 6, 2), ("circle", 20, 18, 2),
         curve((4.7, 16.1), (6, 11), (7.5, 7), (10.1, 6.3)), curve((13.9, 6.3), (16.5, 7), (18, 11), (19.3, 16.1))]
# the R6 body with the pose before it showing behind
ONION = [box(13, 1.5, 18, 6.5, 1.5),
         rounded([(8.5, 9), (22.5, 9), (22.5, 15.5), (19.2, 15.5), (19.2, 22), (11.8, 22), (11.8, 15.5), (8.5, 15.5)], 1.2, True),
         rounded([(9.5, 1.5), (8, 1.5), (8, 6.5), (9.5, 6.5)], 1.2),
         rounded([(5.2, 9), (2, 9), (2, 15.5), (5.3, 15.5), (5.3, 22), (8.3, 22)], 1.2)]
# a keyframe on a timeline
KEYS = [rounded([(12, 5.6), (18.4, 12), (12, 18.4), (5.6, 12)], 0.8, True), [(1.8, 12), (5.6, 12)], [(18.4, 12), (22.2, 12)],
        [(1.8, 8), (1.8, 16)], [(22.2, 8), (22.2, 16)]]
# ticked off
CHECK = [box(3, 3, 21, 21, 4), rounded([(7.6, 12.4), (10.8, 15.6), (16.6, 8.8)], 0.5)]
# a flag on a frame
EVENTS = [[(5, 2.5), (5, 21.5)], rounded([(5, 4), (19.5, 4), (15.5, 8.75), (19.5, 13.5), (5, 13.5)], 0.8)]
# a stack of clips
LIBRARY = [[(7.5, 2.5), (16.5, 2.5)], [(5.5, 6), (18.5, 6)], box(3, 9.5, 21, 21.5, 2),
           rounded([(10, 12.3), (15, 15.5), (10, 18.7)], 0.7, True)]
ROBLOX = [turned(box(-8, -8, 8, 8, 1.2), 15), turned(box(-2.4, -2.4, 2.4, 2.4, 0.5), 15)]
# a film camera: body, lens, and the hood in front
CAMERA = [box(2, 7, 15.5, 18, 2), ("circle", 8.75, 12.5, 2.4),
          rounded([(15.5, 10.5), (22, 7), (22, 18), (15.5, 14.5)], 0.8, True)]
