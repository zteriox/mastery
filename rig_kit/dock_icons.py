# SPDX-License-Identifier: GPL-3.0-or-later
"""The dock's icons: strokes in a 24 x 24 box, y down (hud._icon draws them). Roblox shapes where one fits: the R6 body,
the Explorer's tree, the tilted block. The Studio plugin has the same shapes in studio_plugin/src/Icons.lua: change both.
Corners are rounded here, because Blender draws a line's sharp corners with a gap."""
from math import cos, hypot, radians, sin


def arc(cx, cy, r, a0, a1):
    n = max(3, int(abs(a1 - a0) / 15))
    return [(cx + r * cos(radians(a0 + (a1 - a0) * i / n)), cy + r * sin(radians(a0 + (a1 - a0) * i / n)))
            for i in range(n + 1)]


def rounded(pts, r, closed=False):
    """A line with its corners rounded by r (less where a side is short)."""
    n, out = len(pts), []
    for i, (x, y) in enumerate(pts):
        if not closed and i in (0, n - 1):
            out.append((x, y))
            continue
        (ax, ay), (bx, by) = pts[i - 1], pts[(i + 1) % n]
        la, lb = hypot(ax - x, ay - y), hypot(bx - x, by - y)
        d = min(r, la / 2, lb / 2)
        sx, sy, ex, ey = x + (ax - x) * d / la, y + (ay - y) * d / la, x + (bx - x) * d / lb, y + (by - y) * d / lb
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            a, b, c = (1 - t) ** 2, 2 * t * (1 - t), t * t
            out.append((a * sx + b * x + c * ex, a * sy + b * y + c * ey))
    return out + out[:2] if closed else out   # a little past the start, so the join closes


def box(x0, y0, x1, y1, r):
    return rounded([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], r, True)


def turned(pts, deg):
    """Points around (0, 0), turned and moved to the middle of the icon."""
    c, s = cos(radians(deg)), sin(radians(deg))
    return [(12 + x * c - y * s, 12 + x * s + y * c) for x, y in pts]


def curve(a, b, c, d):
    out = []
    for i in range(13):
        t = i / 12
        u = 1 - t
        out.append(tuple(u ** 3 * a[k] + 3 * t * u * u * b[k] + 3 * t * t * u * c[k] + t ** 3 * d[k] for k in (0, 1)))
    return out


def _bone():
    end = arc(6.2, -2.3, 2.4, 165.5, 433) + arc(6.2, 2.3, 2.4, -73, 194.5)
    pts = end + [(-x, -y) for x, y in end]
    return turned(pts + pts[:2], -45)


# an R6 body: head, arms and torso and legs in one outline, the gap between the legs
RIG = [box(9.25, 1.5, 14.75, 6.5, 1.5),
       rounded([(4, 9), (20, 9), (20, 15.5), (16, 15.5), (16, 22), (8, 22), (8, 15.5), (4, 15.5)], 1.2, True),
       [(12, 16), (12, 22)]]
BONES = [_bone()]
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
# a stack of clips
LIBRARY = [[(7.5, 2.5), (16.5, 2.5)], [(5.5, 6), (18.5, 6)], box(3, 9.5, 21, 21.5, 2),
           rounded([(10, 12.3), (15, 15.5), (10, 18.7)], 0.7, True)]
ROBLOX = [turned(box(-8, -8, 8, 8, 1.2), 15), turned(box(-2.4, -2.4, 2.4, 2.4, 0.5), 15)]
