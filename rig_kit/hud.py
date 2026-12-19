"""Mastery's viewport HUD: a dock of tool icons and the open tool's card, drawn and clicked through one 2D gizmo.

How it works (read before changing it):
- One 2D gizmo (no '3D' option, so it draws in region pixels) covers the whole HUD. Its test_select hit-tests an
  immediate-mode layout rebuilt from the scene on every draw / hover, and returns -1 off the HUD, which is what
  keeps orbit, select and every other viewport click working.
- A click acts on release, only if the mouse is still over what it pressed. Buttons that run operators are
  deferred to a timer with the original window / area / region, so popups and undo steps behave as from a menu.
- Feature modules add their panel with add_panel(); the dock shows the registered panels in order. A panel's
  build(B, context) fills blocks, three rows high, that sit side by side: cards grow across the view, not down it.
- The dock lies along the bottom or top of the view, and stands up beside the left or right one: which it is
  (wm.rigkit_hud_side; kept in the preferences with its place) is decided while it is dragged (Interaction._side): by the mouse near an edge, or by the dock
  itself being pushed against one. It then swings round as one piece about the spot that is held (_swing, _pose): a
  spring, so it starts and stops softly and can be turned back halfway.
- A card's corners resize it (wm.rigkit_card_w, Interaction._resize): narrower, its blocks go on more lines, down to one
  tall column. Its blocks and its frame glide to their new places (_glide), on the same spring as the dock.
- Colours are THEMES; apply_theme() copies one into C, which everything draws from.
The 2D-gizmo pattern and the rounded-box SDF shader are adapted from Motion Path Pro's HUD (Hamdi Amer, GPL-3).
"""
import math
import os
import time
import traceback

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

# ---------------------------------------------------------------- panels registered by feature modules

PANELS = []   # dicts: id, name, short, icon (strokes in a 24x24 box, y down), build(B, context), order, header


def add_panel(pid, name, short, icon, build, order=50, header=None):
    """short: its name on the dock and the card. header: optional fn(context) -> {"on": bool, "action": action},
    a switch beside the card's title."""
    remove_panel(pid)
    PANELS.append({"id": pid, "name": name, "short": short, "icon": icon, "build": build, "order": order,
                   "header": header})
    PANELS.sort(key=lambda p: p["order"])


def remove_panel(pid):
    PANELS[:] = [p for p in PANELS if p["id"] != pid]


def panel(pid):
    return next((p for p in PANELS if p["id"] == pid), None)


# ---------------------------------------------------------------- look (sRGB, four colours to pick from)

def _hex(h, a=1.0):
    h = h.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, a)


def _mix(a, b, k):
    return tuple(x + (y - x) * k for x, y in zip(a, b))


_KEYS = ("bg", "well", "btn", "hot", "line", "text", "soft", "dim", "faint", "accent", "on", "sel")
THEMES = {
    'GRAY': ("Gray", "1d1e20 131415 323437 424448 404246 f7f7f8 d2d3d6 a0a2a7 707277 f1f1f3 17181a 505257"),
    'ORCHID': ("Orchid", "211a28 17121c 382d44 493b58 473a55 f8f1fd dacce5 aa98b8 7a6b87 d19af5 25093a 5a476c"),
    'YELLOW': ("Yellow", "201e18 151410 35322a 454135 433f34 fbf8ec ddd8c7 aca590 7a7463 f0c945 221b03 5b533b"),
    'RED': ("Red", "231a1a 181111 3a2b2b 4b3838 493737 fbf1ef dfcdca b49b98 826b69 c9665f 1d0504 614544"),
}
THEME_ITEMS = [(k, v[0], "") for k, v in THEMES.items()]
C = {}


def apply_theme(name='GRAY'):
    C.update(zip(_KEYS, (_hex(h) for h in THEMES.get(name, THEMES['GRAY'])[1].split())))
    C["down"] = _mix(C["hot"], C["text"], 0.14)
    C["accent_hot"] = _mix(C["accent"], C["text"], 0.18)
    C["shadow"] = (0.0, 0.0, 0.0, 0.35)
    C["warn"], C["bad"], C["good"] = _hex("f0c060"), _hex("f5978c"), _hex("8fd493")
    tag_redraw()


def prefs():
    """Mastery's add-on preferences, or None when it runs outside Blender's add-on list (the tests)."""
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon is not None else None


FS, FS_TITLE = 13.0, 21.0                    # text sizes; Blender draws its interface font in one weight only
R_CARD, R_DOCK, R_BTN = 12.0, 15.0, 6.0
ROW, GAP, LABEL_H, BLOCK_GAP = 30.0, 8.0, 26.0, 30.0   # a widget row, between rows, a block's title, between blocks
TALL = 3 * ROW + 2 * GAP                     # what fills a block: mode tiles, the figure, the curve
PAD_X, PAD_T, PAD_B, TITLE_H, CARD_MIN = 20.0, 16.0, 20.0, 44.0, 520.0   # the card; CARD_MIN is inside its padding
DOCK_H, SLOT, SLOT_H, SLOT_GAP, SPLIT = 68.0, 44.0, 52.0, 3.0, 14.0   # a tile: its icon over its name
OPEN_W, OPEN_H, RISE, CARD_GAP = 52.0, 60.0, 9.0, 18.0  # the open tool's tile, how far it leaves the dock, dock to card
REST = 18.0                                  # the gap between the dock and the edge it belongs to
NEAR = 90.0                                  # a drag this close to an edge of the view turns the dock to lie along it
PUSH = 24.0                                  # …and so does pushing the dock itself this far against the edge,
REACH = 0.28                                 # with the mouse no further from it than this part of the view
MIN_W = 180.0                                # the narrowest a card is asked to be; its widest block decides
GRIP = 18.0                                  # a card's corners: hold one to make the card wider or narrower
CORNER = 60.0                                # in a corner, how much nearer one edge must be than the other to win
GROUPS = (50, 70)                            # orders where the dock starts a new group: posing | animating | Roblox
STATUS = {"fn": None}                        # fn(context) -> (what is being edited, Studio: "on" / "waiting" / "off" or None)


# ---------------------------------------------------------------- font (Blender's own interface font, always loaded)

_FONT = 0


def font_size(size):
    blf.size(_FONT, size)


_metrics = {}


def text_w(text, size):
    key = (text, round(size, 2))
    w = _metrics.get(key)
    if w is None:
        font_size(size)
        w = blf.dimensions(_FONT, text)[0]
        if len(_metrics) > 4000:
            _metrics.clear()
        _metrics[key] = w
    return w


def cap_h(size):
    key = ("\0cap", round(size, 2))
    h = _metrics.get(key)
    if h is None:
        font_size(size)
        h = blf.dimensions(_FONT, "H")[1]
        _metrics[key] = h
    return h


def fit(text, size, max_w):
    """The text cut with an ellipsis so it fits in max_w."""
    if max_w <= 0:
        return ""
    if text_w(text, size) <= max_w:
        return text
    while len(text) > 1 and text_w(text + "…", size) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text, size, max_w):
    lines, line = [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if line and text_w(trial, size) > max_w:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


# ---------------------------------------------------------------- state (window manager: per session, not saved)

def hud_scale(context):
    wm = context.window_manager
    try:
        ui = context.preferences.system.ui_scale
    except Exception:
        ui = 1.0
    return (ui if ui > 0.0 else 1.0) * max(0.5, min(2.5, getattr(wm, "rigkit_hud_scale", 1.0)))


_DRAGGED = {"region": 0}   # the view the dock is being dragged in: only that one redraws meanwhile, so it keeps up


def _tag_region(context):
    try:
        context.area.tag_redraw()
    except Exception:
        tag_redraw()


def tag_redraw():
    only, found = _DRAGGED["region"], False
    for win in bpy.context.window_manager.windows:
        if win.screen is None:
            continue
        for area in win.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            if not only:
                area.tag_redraw()
                continue
            for region in area.regions:
                if region.as_pointer() == only:
                    region.tag_redraw()
                    found = True
    if only and not found:   # that view is gone
        _DRAGGED["region"] = 0


def _on_redraw(self, context):
    tag_redraw()


# ---------------------------------------------------------------- layout

class Item:
    __slots__ = ("kind", "key", "x", "y", "w", "h", "d")

    def __init__(self, kind, key, x, y, w, h, d):
        self.kind, self.key, self.x, self.y, self.w, self.h, self.d = kind, key, x, y, w, h, d


class Layout:
    """Everything the HUD shows this frame, in region pixels (origin bottom-left), plus its click zones."""

    def __init__(self, s, vw, vh):
        self.s, self.vw, self.vh = s, vw, vh
        self.items, self.zones, self.boxes, self.actions = [], [], [], {}
        self.card = 1 << 30   # where the card's items start
        self.way = (0, 1)     # from the dock to its card: up, down, or sideways from a dock that stands
        self.dock = (0.0, 0.0, 0.0, 0.0)   # where the dock belongs (its item is elsewhere while it turns)

    @property
    def down(self):
        return self.way == (0, -1)

    def add(self, kind, key, x, y, w, h, action=None, **d):
        it = Item(kind, key, x, y, w, h, d)
        self.items.append(it)
        if key is not None and not d.get("disabled"):
            self.zones.append((key, x, y, w, h))
            if action is not None:
                self.actions[key] = action
        return it

    def item(self, key):
        return next((it for it in self.items if it.key == key), None)

    def hit(self, mx, my):
        """(part, key) under the mouse: a zone, "bg" over a frame (swallowed), or None off the HUD."""
        for i in range(len(self.zones) - 1, -1, -1):
            key, x, y, w, h = self.zones[i]
            if x <= mx < x + w and y <= my < y + h:
                return i + 1, key
        for x, y, w, h in self.boxes:
            if x <= mx < x + w and y <= my < y + h:
                return 0, "bg"
        return None


class Builder:
    """A card's content: blocks side by side, each a title over rows. Widgets stack down the current block.
    Built around (0, 0); build_layout moves the blocks to their place once it knows their sizes."""

    def __init__(self, L):
        self.L, self.s = L, L.s
        self.blocks = []       # dicts: i0, i1 (items), z0, z1 (zones), w, h
        self.open = None
        self.w = self.cur = 0.0
        self.page = None       # (key, opts, current, action), drawn in the card's title row
        self.foot = []         # (text, colour) lines under the blocks
        self.max_w = None      # the widest a list may be, in a card made narrower by its corner
        self.fill = (0.0, 0.0)  # one tall column: (its width, how far the blocks have been drawn out to it, 0..1)

    # ---- structure
    def block(self, title="", w=200.0):
        self.end()
        w = self._filled(w)
        self.w, self.cur = w * self.s, (LABEL_H - GAP) * self.s
        self.open = {"i0": len(self.L.items), "z0": len(self.L.zones), "w": self.w}
        if title:
            self.L.add("label", None, 0.0, -17.0 * self.s, self.w, 16.0 * self.s, text=title)

    def _filled(self, w):
        return w + max(0.0, self.fill[0] - w) * self.fill[1]

    def end(self):
        if self.open is not None:
            self.open.update(i1=len(self.L.items), z1=len(self.L.zones), h=self.cur)
            self.blocks.append(self.open)
            self.open = None

    def pages(self, key, opts, current, action):
        self.page = (key, opts, current, action)

    def note(self, text, color="dim"):
        """A line across the bottom of the card, for something worth saying right now."""
        if text:
            self.foot.append((text, color))

    def _take(self, h):
        """The bottom y of the next widget, h pixels high."""
        if self.open is None:
            self.block("", 420.0)
        self.cur += GAP * self.s + h
        return -self.cur

    # ---- widgets
    def text(self, text, color="dim"):
        s = self.s
        if self.open is None:
            self.block("", 420.0)
        lines = wrap(text, FS * s, self.w)
        lh = 19.0 * s
        h = max(ROW * s, len(lines) * lh)
        top = self._take(h) + h - ((ROW * s - lh) * 0.5 if len(lines) == 1 else 0.0)
        for i, line in enumerate(lines):
            self.L.add("text", None, 0.0, top - (i + 1) * lh, self.w, lh, text=line, color=color)

    def buttons(self, specs, cols=1):
        """specs: (key, label, action, {style/disabled}); a grid of cols."""
        s = self.s
        gap = GAP * s
        bw = (self.w - gap * (cols - 1)) / cols
        y = 0.0
        for i, (key, label, action, opts) in enumerate(specs):
            if i % cols == 0:
                y = self._take(ROW * s)
            self.L.add("button", key, (i % cols) * (bw + gap), y, bw, ROW * s, action, text=label, **opts)

    def pair(self, label, value):
        """A label and its value."""
        self.L.add("pair", None, 0.0, self._take(ROW * self.s), self.w, ROW * self.s, text=label, value=value)

    def switch(self, key, label, on, action):
        """A row: label on the left, an on/off switch on the right. The whole row clicks."""
        self.L.add("switch", key, 0.0, self._take(ROW * self.s), self.w, ROW * self.s, action, on=on, text=label)

    def segmented(self, key, opts, current, action):
        """One of several: opts (value, label); action(value) picks one, or action is {value: action}.
        Items keyed key:value."""
        segments(self.L, key, opts, current, action, 0.0, self._take(ROW * self.s), self.w)

    def steppers(self, specs):
        """Side by side number boxes with - and +: specs (key, label, value, action(step)[, label colour name]).
        Shift steps 5."""
        s = self.s
        bh, gap, aw = ROW * s, GAP * s, 28.0 * s
        bw = (self.w - gap * (len(specs) - 1)) / max(1, len(specs))
        y = self._take(bh)
        for i, spec in enumerate(specs):
            key, label, value, action = spec[:4]
            x = i * (bw + gap)
            self.L.add("stepper", None, x, y, bw, bh, text=label, value=str(value), arrow=aw,
                       tint=spec[4] if len(spec) > 4 else "dim")
            self.L.add("step", f"{key}:-", x, y, aw, bh, (lambda a=action: a(-5 if MODS["shift"] else -1)), plus=False)
            self.L.add("step", f"{key}:+", x + bw - aw, y, aw, bh, (lambda a=action: a(5 if MODS["shift"] else 1)), plus=True)

    def tiles(self, specs, w=82.0):
        """Tall picture buttons: specs (key, label, picture strokes in a 44x46 box, action, on)."""
        s = self.s
        y = self._take(TALL * s)
        for i, (key, label, pic, action, on) in enumerate(specs):
            self.L.add("tile", key, i * (w + GAP) * s, y, w * s, TALL * s, action, text=label, pic=pic, on=on)

    def figure(self, limbs):
        """A little R6 body, 96 wide, whose limbs click: limbs {tag: (key, action, on)} for L_arm, R_arm, L_leg, R_leg."""
        k = TALL * self.s / 82.0
        y0 = self._take(TALL * self.s)
        for tag, x, y, w, h, r in FIGURE:
            key, action, on = limbs.get(tag, (None, None, False))
            self.L.add("limb", key, x * k, y0 + (82.0 - y - h) * k, w * k, h * k, action, on=on, r=r * k,
                       text=tag[0] if key else "")

    def picture(self, path, empty=""):
        """An image file, as tall as the block; empty is said when there is none."""
        h = TALL * self.s
        self.L.add("picture", None, 0.0, self._take(h), self.w, h, path=path, text=empty)

    def curve(self, curve, keys, now, rows=2, empty="", edit=None, key=None):
        """A drawn F-curve: curve points are (x, y) in 0..1, keys (x, y, is the current frame), now the playhead's x.
        edit: an object that takes the mouse on the graph (see CurveEdit), key: its zone's name."""
        h = (rows * ROW + (rows - 1) * GAP) * self.s
        live = edit is not None and bool(curve)
        self.L.add("curve", key if live else None, 0.0, self._take(h), self.w, h, curve=curve, keys=keys, now=now,
                   text=empty, edit=edit if live else None)

    def listing(self, title, key, rows, w, offset, scroll_action, empty="", cols=2):
        """A block of its own: up to cols columns of three rows. rows: dicts text, note (at the right), on, muted, dot (a
        colour's name),
        pick (action), eye (bool or None), eye_action. Scrolls by offset (rows), a column at a time."""
        s = self.s
        if self.max_w is not None and cols > 1 and len(rows) > 3 and cols * w + (cols - 1) * GAP + 26.0 > self.max_w:
            cols = 1
        n, room = len(rows), 3 * cols
        used = min(cols, max(1, -(-n // 3)))
        scroll = n > room
        offset = max(0, min(offset, -(-(n - room) // 3) * 3)) if scroll else 0
        if used == 1 and rows:
            w = max(w, self._filled(w + (26.0 if scroll else 0.0)) - (26.0 if scroll else 0.0))
        self.block(title, used * w + (used - 1) * GAP + (26.0 if scroll else 0.0))
        if not rows:
            self.text(empty)
            return
        L, cw, rh, gap, eye = self.L, w * s, ROW * s, GAP * s, 30.0 * s
        y0 = self._take(TALL * s)
        for vi, row in enumerate(rows[offset:offset + room]):
            x, y = (vi // 3) * (cw + gap), y0 + (2 - vi % 3) * (rh + gap)
            has_eye = row.get("eye") is not None
            L.add("row", f"{key}:row:{offset + vi}", x, y, cw - (eye if has_eye else 0.0), rh, row.get("pick"),
                  text=row["text"], note=row.get("note", ""), on=row.get("on", False), muted=row.get("muted", False),
                  eye=has_eye, dot=row.get("dot"))
            if has_eye:
                L.add("eye", f"{key}:eye:{offset + vi}", x + cw - eye, y, eye, rh, row.get("eye_action"), shown=row["eye"])
        if scroll:
            x = self.w - 18.0 * s
            for name, d, y in (("up", -3, y0 + TALL * s - rh), ("down", 3, y0)):
                end = offset <= 0 if d < 0 else offset + room >= n
                L.add("scroll", f"{key}:{name}", x, y, 18.0 * s, rh, None if end else (lambda d=d: scroll_action(d)),
                      up=d < 0, disabled=end)


def plain(name):
    """A bone's name without Mastery's own prefix for its controls."""
    return name.removeprefix("CTRL-")


def segments(L, key, opts, current, action, x, y, w):
    """The boxes of a segmented control, each as wide as its text needs."""
    s = L.s
    L.add("seg_bg", None, x, y, w, ROW * s)
    inset = 3.0 * s
    widths = [text_w(label, FS * s) for _, label in opts]
    spare = (w - 2.0 * inset - sum(widths)) / max(1, len(opts))
    cx = x + inset
    for (value, label), tw in zip(opts, widths):
        L.add("seg", f"{key}:{value}", cx, y + inset, tw + spare, ROW * s - 2.0 * inset,
              action[value] if isinstance(action, dict) else (lambda v=value: action(v)), text=label, on=value == current)
        cx += tw + spare


def segments_w(opts, s):
    return sum(text_w(label, FS * s) + 24.0 * s for _, label in opts) + 6.0 * s


# x, y, w, h, corner in a 74x82 box, y down
FIGURE = (("head", 29, 1, 16, 15, 4), ("torso", 22, 18, 30, 31, 2), ("L_arm", 5, 18, 15, 31, 2),
          ("R_arm", 54, 18, 15, 31, 2), ("L_leg", 22, 51, 14, 30, 2), ("R_leg", 38, 51, 14, 30, 2))


# ---------------------------------------------------------------- where the HUD may sit

def visible_rect(area, region):
    """(left, bottom, right, top) of the region not covered by overlapping toolbar / sidebar / headers."""
    l, b, r, t = 0.0, 0.0, float(region.width), float(region.height)
    if area is None:
        return l, b, r, t
    wx0, wy0 = region.x, region.y
    wx1, wy1 = wx0 + region.width, wy0 + region.height
    for reg in area.regions:
        if reg.type == 'WINDOW' or reg.width <= 1 or reg.height <= 1:
            continue
        ix0, iy0 = max(wx0, reg.x), max(wy0, reg.y)
        ix1, iy1 = min(wx1, reg.x + reg.width), min(wy1, reg.y + reg.height)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if reg.type in {'HEADER', 'TOOL_HEADER'} or reg.alignment == 'TOP':
            if iy0 - wy0 > region.height * 0.5:
                t = min(t, iy0 - wy0)
            else:
                b = max(b, iy1 - wy0)
        elif reg.alignment == 'BOTTOM' or reg.type == 'ASSET_SHELF':
            b = max(b, iy1 - wy0)
        elif reg.type == 'TOOLS' or reg.alignment == 'LEFT':
            l = max(l, ix1 - wx0)
        elif reg.type == 'UI' or reg.alignment == 'RIGHT':
            r = min(r, ix0 - wx0)
    return l, b, r, t


def hud_visible(context):
    wm = context.window_manager
    if not getattr(wm, "rigkit_hud_show", False):
        return False
    space, region = context.space_data, context.region
    if space is None or space.type != 'VIEW_3D' or region is None or region.type != 'WINDOW':
        return False
    try:
        if not space.show_gizmo or not space.overlay.show_overlays:
            return False
        if len(space.region_quadviews) and region.data.as_pointer() != space.region_3d.as_pointer():
            return False
    except Exception:
        pass
    return True


# when the open tool last changed (its tile rises, its card slides and fades in), when its card went back into it, and
# when everything is still again
_ANIM = {"start": -1.0, "card": -1.0, "close": -1.0, "until": 0.0}
ANIM_TIME, CARD_TIME, CLOSE_TIME = 0.24, 0.28, 0.22
_LAST = {}   # region pointer -> the last layout with a card: drawn while that card goes back into its tool
SPRING = 20.0                                         # how quickly the dock swings (1 / s); no overshoot at any value
SWUNG, STILL = 5.4 / SPRING, 9.0 / SPRING             # it is as good as there (3% left: the card comes), and really there
# the swing in one region: what is left of the way for (turn, scale, x, y of the held spot) and how fast that changes,
# at the time start. hold: the held spot, from the dock's middle (along it, across it)
_SWING = {"region": 0, "start": -1e9, "hold": (0.0, 0.0), "off": (0.0,) * 4, "vel": (0.0,) * 4}
MOVES = not bpy.app.background   # nothing is animated without a window
_LEAN = {}   # region pointer -> [the side the open tile leaves the dock on (1 up / right, -1 down / left), off, vel, start]


_GLIDE = {}   # region pointer -> {"sig": what the card shows, name: [where it belongs, off, vel, start]}
_SIZING = {"region": 0}   # the view whose card is held by a corner: its width keeps to the mouse


def _glide(st, name, to, held=False):
    """Where a part of the card is drawn on its way to `to`; held: it is there at once."""
    if st is None:
        return to
    now, g = time.perf_counter(), st.get(name)
    if g is None or held:
        st[name] = [to, 0.0, 0.0, -1e9]
        return to
    off, vel = _spring(g[1], g[2], now - g[3])
    if abs(g[0] - to) > 0.001:
        off += g[0] - to
        st[name] = [to, off, vel, now]
        _animate(STILL)
    return to + off


def _eased(start, length):
    """Fast at first, slowing softly to a stop."""
    k = max(0.0, min(1.0, (time.perf_counter() - start) / length))
    return 1.0 - (1.0 - k) ** 4


def _anim(what="start"):
    """0..1, eased: how far in the open tool's tile ("start") or card ("card") is."""
    return _eased(_ANIM[what], CARD_TIME if what == "card" else ANIM_TIME)


def _spring(off, vel, t):
    """A critically damped spring after t seconds: what is left of the way, and its speed."""
    if t >= STILL:
        return 0.0, 0.0
    c, e = vel + SPRING * off, math.exp(-SPRING * max(t, 0.0))
    return (off + c * t) * e, (vel - SPRING * c * t) * e


def _ptr(v):
    return v.as_pointer() if hasattr(v, "as_pointer") else 0


def _anim_tick():
    tag_redraw()
    return 0.007 if time.perf_counter() < _ANIM["until"] else None   # the screen's own rate is the limit


def _animate(seconds):
    if not MOVES:
        return
    _ANIM["until"] = max(_ANIM["until"], time.perf_counter() + seconds)
    if not bpy.app.timers.is_registered(_anim_tick):
        bpy.app.timers.register(_anim_tick, first_interval=0.0)


def _set_tab(wm, pid):
    wm.rigkit_tab = "" if wm.rigkit_tab == pid else pid
    if MOVES:
        now = time.perf_counter()
        _ANIM["start"] = _ANIM["card"] = now
        _ANIM["close"] = now if not wm.rigkit_tab else -1.0
        _ANIM["was"] = "tab:" + pid if not wm.rigkit_tab else None
        _LEAN.clear()
        _animate(CARD_TIME)


def _swing_time(region):
    """Seconds since the dock began to swing in this region; None when it is still there."""
    if _SWING["region"] != _ptr(region):
        return None
    t = time.perf_counter() - _SWING["start"]
    return t if t < STILL else None


def _lean(region, way):
    """The side the open tile leaves the dock on, moving over when that changes (its card then comes in again)."""
    if not MOVES:
        return way
    now, st = time.perf_counter(), _LEAN.get(_ptr(region))
    if st is None:
        _LEAN[_ptr(region)] = [way, 0.0, 0.0, -1e9]
        return way
    off, vel = _spring(st[1], st[2], now - st[3])
    if st[0] != way:
        off += st[0] - way
        _LEAN[_ptr(region)] = [way, off, vel, now]
        if _swing_time(region) is None:
            _ANIM["card"] = now
        _animate(STILL)
    return way + off


def _axes(turn):
    """The directions along the dock (first tool to last) and across it (to its card): turn 0 lies, 1 stands."""
    c, s = math.cos(turn * math.pi * 0.5), math.sin(turn * math.pi * 0.5)
    return (c, -s), (s, c)


def _at(turn, k, local):
    (ax, ay), (bx, by) = _axes(turn)
    return k * (local[0] * ax + local[1] * bx), k * (local[0] * ay + local[1] * by)


class _Place:
    """Where the dock belongs in a region: rect (the visible part), k (its scale), x, y, w, h."""

    def __init__(self, context, area, region):
        wm = context.window_manager
        s = self.s = hud_scale(context)
        l, b, r, t = self.rect = visible_rect(area, region)
        edge, n, side = 4.0 * s, len(PANELS), wm.rigkit_hud_side
        starts = {next((p["id"] for p in PANELS if p["order"] >= o), None) for o in GROUPS}
        self.starts = {p["id"] for p in PANELS[1:] if p["id"] in starts}
        long = self.long = 20.0 + n * SLOT + max(0, n - 1) * SLOT_GAP + len(self.starts) * SPLIT
        along, across = (t - b, r - l) if side else (r - l, t - b)
        k = self.k = s * max(0.3, min(1.0, (along - 2.0 * edge) / (long * s), (across - 2.0 * edge) / ((DOCK_H + RISE) * s)))
        # (0, 0) is the middle of the edge it belongs to; kept inside the visible part, smaller when that is small
        if side:
            dw, dh = DOCK_H * k, long * k
            off = (REST + wm.rigkit_hud_x) * s
            x = max(l + edge, min(l + off if side == 'L' else r - off - dw, r - edge - dw))
            y = max(b + edge, min((b + t - dh) * 0.5 + wm.rigkit_hud_y * s, t - edge - dh))
        else:
            dw, dh = long * k, DOCK_H * k
            x = max(l + edge, min((l + r - dw) * 0.5 + wm.rigkit_hud_x * s, r - edge - dw))
            y = max(b + edge, min(b + (REST + wm.rigkit_hud_y) * s, t - edge - dh))
        self.turn, self.x, self.y, self.w, self.h = 1.0 if side else 0.0, x, y, dw, dh

    @property
    def dock(self):
        return self.x, self.y, self.w, self.h

    def pose(self, region):
        """(turn, scale, middle x, y) as it is drawn now: its place, or on the way there."""
        cx, cy = self.x + self.w * 0.5, self.y + self.h * 0.5
        t = _swing_time(region)
        if t is None:
            return self.turn, self.k, cx, cy
        turn, k, px, py = (_spring(o, v, t)[0] for o, v in zip(_SWING["off"], _SWING["vel"]))
        hx, hy = _at(self.turn, self.k, _SWING["hold"])
        turn, k = self.turn + turn, self.k + k
        ox, oy = _at(turn, k, _SWING["hold"])
        cx, cy = cx + hx + px - ox, cy + hy + py - oy
        (ax, ay), (bx, by) = _axes(turn)   # no end of it leaves the view on the way
        l, b, r, t = self.rect
        hw = (abs(ax) * self.long + abs(bx) * DOCK_H) * k * 0.5 + 4.0 * self.s
        hh = (abs(ay) * self.long + abs(by) * DOCK_H) * k * 0.5 + 4.0 * self.s
        cx = max(l + hw, min(cx, r - hw)) if r - l > 2.0 * hw else (l + r) * 0.5
        cy = max(b + hh, min(cy, t - hh)) if t - b > 2.0 * hh else (b + t) * 0.5
        return turn, k, cx, cy


def _swing(context, change, hold=(0.0, 0.0)):
    """Run change(), which gives the dock another place, and have it swing there from where it is drawn now.
    hold: the spot on it that keeps to the mouse, from its middle (along it, across it; unscaled)."""
    if not MOVES:
        change()
        return
    region, now = context.region, time.perf_counter()
    turn, k, cx, cy = _Place(context, context.area, region).pose(region)
    t = _swing_time(region)
    vel = (0.0,) * 4 if t is None else tuple(_spring(o, v, t)[1] for o, v in zip(_SWING["off"], _SWING["vel"]))
    change()
    to = _Place(context, context.area, region)
    (px, py), (qx, qy) = _at(turn, k, hold), _at(to.turn, to.k, hold)
    off = (turn - to.turn, k - to.k, cx + px - (to.x + to.w * 0.5 + qx), cy + py - (to.y + to.h * 0.5 + qy))
    _SWING.update(region=_ptr(region), start=now, hold=hold, off=off, vel=vel)
    if turn != to.turn:
        _ANIM["card"] = now + SWUNG
    _animate(max(STILL, SWUNG + CARD_TIME))


def build_layout(context, area=None, region=None):
    """The HUD for this region: the dock, then the open tool's card built by its feature module."""
    wm = context.window_manager
    area = area if area is not None else context.area
    region = region if region is not None else context.region
    place = _Place(context, area, region)
    s, k, side, starts = place.s, place.k, wm.rigkit_hud_side, place.starts
    L = Layout(s, region.width, region.height)
    l, b, r, t = place.rect
    edge = 4.0 * s
    x, y, dw, dh = L.dock = place.dock
    L.add("dock", "move", x, y, dw, dh, r=R_DOCK * k)

    swung = _swing_time(region)
    swinging = swung is not None and abs(_SWING["off"][0]) > 0.0 and swung < SWUNG
    gap, room = CARD_GAP * s, r - l - 2.0 * edge
    if side:   # its card opens beside it, into the view; a view too narrow for that has it over the dock
        L.way = (1, 0) if side == 'L' else (-1, 0)
        beside = (r - edge - (x + dw) if side == 'L' else x - l - edge) - gap
        room = max(beside, min(room, 420.0 * s))
    p = panel(wm.rigkit_tab)
    up_room, down_room = t - (y + dh), y - b
    tall = (t - b if side else max(up_room, down_room) - gap) - 2.0 * edge
    card = _build_card(L, p, context, room, tall, _ptr(region)) if p is not None and not swinging else None   # none while the dock turns
    if not side:   # upward, unless there is no room there and more below
        high = card["h"] + gap if card is not None else 0.0
        if (_LEAN.get(_ptr(region)) or (1,))[0] < 0:
            high += 24.0 * s   # once below it stays there a little longer: no flipping back and forth on the line
        if p is not None and up_room < max(260.0 * s, high) and down_room > up_room:
            L.way = (0, -1)

    first, at, centre = len(L.items), 10.0 * k, 0.0   # at: how far along the dock, from its left or its top
    for q in PANELS:
        if q["id"] in starts:
            mid = at + (SPLIT - SLOT_GAP) * 0.5 * k
            if side:
                L.add("split", None, x + 16.0 * k, y + dh - mid, 30.0 * k, 1.0)
            else:
                L.add("split", None, x + mid, y + 16.0 * k, 1.0, 30.0 * k)
            at += SPLIT * k
        on = wm.rigkit_tab == q["id"]
        size, deep, out = (OPEN_W * k, OPEN_H * k, (8.0 + RISE) * k) if on else (SLOT * k, SLOT_H * k, 8.0 * k)
        mid = at + SLOT * 0.5 * k
        if side:
            tw, th, ty = deep, size, y + dh - mid - size * 0.5
            tx = x + out if side == 'L' else x + dw - out - tw
        else:
            tw, th, tx = size, deep, x + mid - size * 0.5
            ty = y + dh - out - th if L.down else y + out
        if on:
            centre = y + dh - mid if side else x + mid
        L.add("tab", "tab:" + q["id"], tx, ty, tw, th, (lambda pid=q["id"]: _set_tab(wm, pid)),
              on=on, icon=q["icon"], text=q["short"], k=k)
        at += (SLOT + SLOT_GAP) * k
    # the open tile overlaps its neighbours by a pixel: it wins the click there
    L.zones.sort(key=lambda z: z[0] == "tab:" + wm.rigkit_tab)
    way = L.way[0] + L.way[1]
    lean = _lean(region, way)
    late = (0.0, 0.0)   # how far the dock still is from its place: its card comes along
    if swung is not None or lean != way:   # drawn on the way there; the clicks already go to its place
        pose = place.pose(region)
        late = (pose[2] - x - dw * 0.5, pose[3] - y - dh * 0.5)
        _carry(L.items[:1] + L.items[first:], place, pose, lean * way)
    if card is None:
        return L
    # the dock's items were added after the card's: draw them first
    own = L.items[first:]
    del L.items[first:]
    L.items[1:1] = own
    L.card = 1 + len(own)

    w, h = card["w"], card["h"]
    if side:
        x0 = x + dw + gap if side == 'L' else x - gap - w
        y0 = centre - h * 0.5   # beside its tool: the dock is longer than most cards are high
    else:
        x0 = x + (dw - w) * 0.5
        y0 = y - gap - h if L.down else y + dh + gap
    x0 = max(l + edge, min(x0, r - edge - w))
    y0 = max(b + edge, min(y0, t - edge - h))
    for it in card["items"]:
        it.x += x0
        it.y += y0 + h
    moved = {id(z) for z in card["zones"]}
    L.zones = [(z[0], z[1] + x0, z[2] + y0 + h, z[3], z[4]) if id(z) in moved else z for z in L.zones]
    L.boxes.append((x0, y0, w, h))
    notch, half = card["items"][0], 10.0 * s
    if side:
        notch.x = (x0 if side == 'L' else x0 + w) - half
        notch.y = max(y0 + 14.0 * s, min(centre - half, y0 + h - 34.0 * s))
    else:
        notch.x = max(x0 + 14.0 * s, min(centre - half, x0 + w - 34.0 * s))
        notch.y = (y0 + h if L.down else y0) - half
    for it in card["items"]:
        it.x += late[0]
        it.y += late[1]
    return L


def _carry(items, at, pose, lean):
    """Move the dock's items from its place to where it is drawn: one stiff piece, turned. Each then has its size as
    if the dock lay (w along it, h across it) and d["turn"], the directions of those. lean: 1 = the open tile is out
    on its side, -1 on the other."""
    turn, k, cx, cy = pose
    axes, grow = _axes(turn), k / at.k
    (ax, ay), (bx, by) = _axes(at.turn)
    mx, my = at.x + at.w * 0.5, at.y + at.h * 0.5
    for it in items:
        x, y = (it.x + it.w * 0.5 - mx) / at.k, (it.y + it.h * 0.5 - my) / at.k
        ox, oy = _at(turn, k, (x * ax + y * ay, (x * bx + y * by) * lean))
        w, h = (it.h, it.w) if at.turn else (it.w, it.h)
        it.w, it.h = w * grow if it.kind != "split" else w, h * grow
        it.x, it.y = cx + ox - it.w * 0.5, cy + oy - it.h * 0.5
        it.d["turn"] = axes


def _flow(blocks, inner, s):
    """The blocks on lines no wider than inner: [(blocks, their width)], and how high they are together."""
    lines, line, lw = [], [], 0.0
    for bl in blocks:
        if line and lw + BLOCK_GAP * s + bl["w"] > inner + 0.5:
            lines.append((line, lw))
            line, lw = [], 0.0
        lw += bl["w"] + (BLOCK_GAP * s if line else 0.0)
        line.append(bl)
    if line:
        lines.append((line, lw))
    return lines, sum(max(bl["h"] for bl in line) for line, _ in lines) + 14.0 * s * max(0, len(lines) - 1)


def _build_card(L, p, context, room, tall, key):
    """The open tool's card around (0, 0) = its top-left corner. Blocks that don't fit in room, or in the width it was
    given by a corner, go on the next line. tall: how high it may get that way. key: the region, for what glides."""
    s, wm = L.s, context.window_manager
    inner, sizing = room - 2.0 * PAD_X * s, _SIZING["region"] == key and key != 0
    set_w = wm.rigkit_card_w * s
    i0, z0 = len(L.items), len(L.zones)
    L.add("notch", None, 0.0, 0.0, 20.0 * s, 20.0 * s)
    frame = L.add("frame", None, 0.0, 0.0, 0.0, 0.0)

    def fill_blocks(fill=(0.0, 0.0)):
        B = Builder(L)
        B.max_w, B.fill = min(inner, set_w) / s if set_w else None, fill
        try:
            p["build"](B, context)
        except Exception:
            traceback.print_exc()
            B.block("", 420.0)
            B.text("This panel hit an error; see the system console.", "text")
        B.end()
        return B

    i1, z1 = len(L.items), len(L.zones)
    B = fill_blocks()

    # what the title row holds: the name, the on/off switch, the pages; at the right what is being edited, and Studio
    hs = None
    if p.get("header") is not None:
        try:
            hs = p["header"](context)
        except Exception:
            traceback.print_exc()
    title = p["short"]
    title_w = text_w(title, FS_TITLE * s)
    page_w = segments_w(B.page[1], s) if B.page is not None else 0.0
    head = title_w + (52.0 * s if hs is not None else 0.0) + (20.0 * s + page_w if B.page is not None else 0.0)
    what, studio = None, None
    if STATUS["fn"] is not None:
        try:
            what, studio = STATUS["fn"](context)
        except Exception:
            traceback.print_exc()
    what = fit(what, FS * s, 220.0 * s) if what else ""
    link = "Studio " + studio if studio else ""
    what_w, link_w = text_w(what, FS * s), text_w(link, FS * s)
    side = (what_w + 18.0 * s if what else 0.0) + (link_w + 16.0 * s if link else 0.0)

    narrow = max([bl["w"] for bl in B.blocks] + [title_w + (52.0 * s if hs is not None else 0.0)])
    if B.page is not None:
        narrow = max(narrow, head)
    one_line = sum(bl["w"] for bl in B.blocks) + BLOCK_GAP * s * max(0, len(B.blocks) - 1)
    if set_w:   # as narrow as it was made, but never narrower than its widest block, nor higher than the view
        fit_w = max(narrow, min(inner, set_w))
        foot_h = 14.0 * s + 20.0 * s * sum(len(wrap(text, FS * s, fit_w)) for text, _ in B.foot) if B.foot else 0.0
        over = (PAD_T + TITLE_H + PAD_B) * s + foot_h
        while fit_w < inner and _flow(B.blocks, fit_w, s)[1] + over > tall:
            fit_w = min(inner, fit_w + 10.0 * s)
        lines, _ = _flow(B.blocks, fit_w, s)
        w = fit_w if sizing else min(inner, max([narrow, min(fit_w, head + 30.0 * s + side)] + [lw for _, lw in lines]))
    else:
        lines, _ = _flow(B.blocks, inner, s)
        w = min(inner, max([CARD_MIN * s, head + 30.0 * s + side] + [lw for _, lw in lines]))
    frame.d.update(least=narrow / s, most=max(CARD_MIN, one_line / s, (head + 30.0 * s + side) / s))
    if head + 30.0 * s + side > w:
        what = link = ""

    # what glides: the width, the height and each block, as long as the card shows the same blocks
    st = None
    if MOVES:
        sig = (p["id"], B.page[2] if B.page is not None else None, s, len(B.blocks))
        st = _GLIDE.get(key)
        if st is None or st["sig"] != sig:
            st = _GLIDE[key] = {"sig": sig}
    w = _glide(st, "w", w, sizing)
    column = _glide(st, "column", 1.0 if set_w and len(lines) == len(B.blocks) > 1 else 0.0)
    natural = [bl["w"] for bl in B.blocks]   # where they go is worked out from these: it must not move while they stretch
    if column > 0.001:   # the same blocks again, drawn out to the column's width
        del L.items[i1:], L.zones[z1:]
        B, n = fill_blocks((w / s, min(1.0, column))), 0
        for k, (line, _) in enumerate(lines):
            lines[k] = (B.blocks[n:n + len(line)], 0.0)
            n += len(line)
    y, n0 = -(PAD_T + TITLE_H) * s, 0
    for n, (line, _) in enumerate(lines):
        y -= 14.0 * s if n else 0.0
        x = PAD_X * s
        for bl in line:
            i = B.blocks.index(bl)
            bx, by = _glide(st, "x%d" % i, x), _glide(st, "y%d" % i, y)
            for it in L.items[bl["i0"]:bl["i1"]]:
                it.x += bx
                it.y += by
            for i in range(bl["z0"], bl["z1"]):
                k, zx, zy, zw, zh = L.zones[i]
                L.zones[i] = (k, zx + bx, zy + by, zw, zh)
            x += natural[n0] + BLOCK_GAP * s
            n0 += 1
        y -= max(bl["h"] for bl in line)
    if B.foot:
        y = _glide(st, "foot", y - 14.0 * s)
        for text, color in B.foot:
            for part in wrap(text, FS * s, w):
                y -= 20.0 * s
                L.add("text", None, PAD_X * s, y, w, 20.0 * s, text=part, color=color)
    h = _glide(st, "h", -y + PAD_B * s)
    frame.w, frame.h = w + 2.0 * PAD_X * s, h
    frame.y = -frame.h

    ty = -(PAD_T + ROW) * s
    L.add("move_head", "move", 0.0, ty - 6.0 * s, frame.w, (PAD_T + ROW + 6.0) * s)
    L.add("title", None, PAD_X * s, ty, title_w + 2.0, ROW * s, text=title)
    x = PAD_X * s + title_w + 20.0 * s
    if hs is not None:
        L.add("switch", "head_switch", x, ty, 32.0 * s, ROW * s, hs["action"], on=hs["on"], text="",
              disabled=hs.get("disabled", False))
        x += 52.0 * s
    if B.page is not None:
        segments(L, *B.page, x, ty, page_w)
    x = PAD_X * s + w
    if link:
        x -= link_w
        L.add("text", None, x, ty, link_w + 1.0, ROW * s, text=link, color="soft")
        x -= 16.0 * s
        L.add("led", None, x, ty + 11.0 * s, 8.0 * s, 8.0 * s, state=studio)
        x -= 18.0 * s
    if what:
        L.add("text", None, x - what_w, ty, what_w + 1.0, ROW * s, text=what, color="soft")
    g = GRIP * s
    for right in (False, True):
        for top in (False, True):
            L.add("grip", "size:" + "lr"[right] + "bt"[top], frame.w - g if right else 0.0, -g if top else -frame.h, g, g,
                  right=right, top=top)
    return {"w": frame.w, "h": frame.h, "items": L.items[i0:], "zones": L.zones[z0:]}


# ---------------------------------------------------------------- drawing

_SDF_VERT = """
void main()
{
  vec2 grow = vec2(u_params.z * 2.0 + 1.5);
  v_local = pos * (u_rect.zw + grow);
  vec2 p = u_rect.xy + v_local.x * u_turn.xy + v_local.y * u_turn.zw;
  gl_Position = vec4(p * u_xform.xy + u_xform.zw, 0.0, 1.0);
}
"""

_SDF_FRAG = """
float rk_round_box(vec2 p, vec2 b, float r)
{
  vec2 q = abs(p) - b + vec2(r);
  return min(max(q.x, q.y), 0.0) + length(max(q, vec2(0.0))) - r;
}

vec4 rk_to_framebuffer(vec4 col)
{
  if (srgbTarget) {
    /* Blender 5 shows the viewport with a plain 2.2 gamma: the sRGB curve here left dark colours too light */
    col.rgb = pow(max(col.rgb, vec3(0.0)), vec3(2.2));
  }
  return col;
}

void main()
{
  vec2 p = v_local;
  vec2 b = u_rect.zw;
  if (u_params.w > 0.5) {   /* a diamond that touches the box's sides */
    p = vec2(p.x + p.y, p.y - p.x) * 0.70710678;
    b *= 0.70710678;
  }
  float r = min(u_params.x, min(b.x, b.y));
  float d = rk_round_box(p, b, r);
  vec4 col;
  if (u_params.z > 0.0) {
    float a = 1.0 - smoothstep(-u_params.z, u_params.z, d);
    col = vec4(u_fill.rgb, u_fill.a * a * a);
  }
  else {
    float cover = clamp(0.5 - d, 0.0, 1.0);
    vec4 c = u_fill;
    if (u_params.y > 0.0) {
      float inner = clamp(0.5 - (d + u_params.y), 0.0, 1.0);
      float ba = u_border.a * (1.0 - inner);
      float oa = ba + c.a * (1.0 - ba);
      vec3 rgb = (u_border.rgb * ba + c.rgb * c.a * (1.0 - ba)) / max(oa, 1e-5);
      c = vec4(rgb, oa);
    }
    col = vec4(c.rgb, c.a * cover);
  }
  FragColor = rk_to_framebuffer(col);
}
"""


class _GPU:
    shader = None
    batch = None
    failed = False


def _sdf_shader():
    if _GPU.failed:
        return None
    if _GPU.shader is None:
        try:
            iface = gpu.types.GPUStageInterfaceInfo("rigkit_hud_iface")
            iface.smooth('VEC2', "v_local")
            info = gpu.types.GPUShaderCreateInfo()
            for name in ("u_xform", "u_rect", "u_params", "u_fill", "u_border", "u_turn"):
                info.push_constant('VEC4', name)
            info.push_constant('BOOL', "srgbTarget")
            info.vertex_in(0, 'VEC2', "pos")
            info.vertex_out(iface)
            info.fragment_out(0, 'VEC4', "FragColor")
            info.vertex_source(_SDF_VERT)
            info.fragment_source(_SDF_FRAG)
            shader = gpu.shader.create_from_info(info)
            _GPU.batch = batch_for_shader(shader, 'TRIS', {"pos": ((-1, -1), (1, -1), (1, 1), (-1, 1))},
                                          indices=((0, 1, 2), (0, 2, 3)))
            _GPU.shader = shader
        except Exception as e:
            _GPU.failed = True
            print("Mastery HUD: smooth shapes unavailable, using plain ones:", e)
    return _GPU.shader


class Painter:
    """Immediate drawing in region pixels."""

    def __init__(self):
        self.sdf = _sdf_shader()
        m = gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
        self.xform = (m[0][0], m[1][1], m[0][3], m[1][3])
        self.line = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        self.flat = gpu.shader.from_builtin('UNIFORM_COLOR')
        self.vp = gpu.state.viewport_get()[2:]
        self.ox = self.oy = 0.0   # everything drawn is moved by this: the open tool's tile and card sliding in
        self.alpha = 1.0          # …and this solid: the card fading in

    def shift(self, way=(0, 0), by=0.0):
        self.ox, self.oy = way[0] * by, way[1] * by

    def _faded(self, col):
        return col if self.alpha >= 1.0 else (col[0], col[1], col[2], col[3] * self.alpha)

    def box(self, x, y, w, h, r, fill, border=None, bw=1.0, soft=0.0, diamond=False, turn=None):
        """turn: the directions of its width and height, for a box that isn't upright; it turns about its middle."""
        if w <= 0.0 or h <= 0.0:
            return
        x, y = x + self.ox, y + self.oy
        fill = self._faded(fill)
        (ax, ay), (bx, by) = turn if turn is not None else ((1.0, 0.0), (0.0, 1.0))
        gpu.state.blend_set('ALPHA')
        sh = self.sdf
        if sh is None:
            if soft > 0.0:
                return
            pts = ([(x + w / 2, y, 0.0), (x + w, y + h / 2, 0.0), (x + w / 2, y + h, 0.0), (x, y + h / 2, 0.0)] if diamond
                   else [(x + w / 2 + (i * ax * w + j * bx * h) / 2, y + h / 2 + (i * ay * w + j * by * h) / 2, 0.0)
                         for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
            self.flat.bind()
            self.flat.uniform_float("color", fill)
            batch_for_shader(self.flat, 'TRI_FAN', {"pos": pts}).draw(self.flat)
            if border is not None:
                self.poly([(a - self.ox, c - self.oy) for a, c, _ in pts], border, bw, closed=True)
            return
        sh.bind()
        sh.uniform_float("u_xform", self.xform)
        sh.uniform_float("u_rect", (x + w * 0.5, y + h * 0.5, w * 0.5, h * 0.5))
        sh.uniform_float("u_params", (r, bw if border is not None else 0.0, soft, 1.0 if diamond else 0.0))
        sh.uniform_float("u_fill", fill)
        sh.uniform_float("u_border", self._faded(border) if border is not None else (0.0, 0.0, 0.0, 0.0))
        sh.uniform_float("u_turn", (ax, ay, bx, by))
        _GPU.batch.draw(sh)

    def poly(self, pts, col, width=1.5, closed=False):
        if len(pts) < 2:
            return
        gpu.state.blend_set('ALPHA')
        sh = self.line
        sh.bind()
        sh.uniform_float("viewportSize", self.vp)
        sh.uniform_float("lineWidth", width)
        sh.uniform_float("color", self._faded(col))
        try:
            sh.uniform_bool("lineSmooth", True)
        except Exception:
            pass
        coords = [(p[0] + self.ox, p[1] + self.oy, 0.0) for p in pts]
        if closed:
            coords.append(coords[0])
        batch_for_shader(sh, 'LINE_STRIP', {"pos": coords}).draw(sh)

    def image(self, tex, x, y, w, h, col=None):
        x, y = x + self.ox, y + self.oy
        gpu.state.blend_set('ALPHA')
        sh = gpu.shader.from_builtin('IMAGE_COLOR')
        sh.bind()
        sh.uniform_sampler("image", tex)
        sh.uniform_float("color", self._faded(col) if col is not None else (1.0, 1.0, 1.0, self.alpha))
        batch_for_shader(sh, 'TRI_FAN', {"pos": ((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
                                         "texCoord": ((0, 0), (1, 0), (1, 1), (0, 1))}).draw(sh)

    def text(self, x, y, text, size, col):
        fid = _FONT
        font_size(size)
        blf.color(fid, *self._faded(col))
        blf.position(fid, x + self.ox, y + self.oy, 0.0)
        blf.draw(fid, text)

    def text_mid(self, it, text, size, col, align="center", pad=8.0):
        s = size
        tw = text_w(text, s)
        ty = it.y + (it.h - cap_h(s)) * 0.5
        if align == "center":
            tx = it.x + (it.w - tw) * 0.5
        else:
            tx = it.x + pad
        self.text(round(tx), round(ty), text, s, col)


_ICONS = {}   # (strokes, pixels wide, high, line width) -> a white texture of the icon, its edges smoothed


def _raster(strokes, w, h, k, width):
    """The icon as coverage: each pixel is how far inside the strokes it is, from its distance to the nearest stroke,
    so lines have round ends and joins and soft edges at any size, like a vector icon."""
    import numpy as np
    segs = []
    for st in strokes:
        if st and st[0] == "circle":
            _, cx, cy, rr = st
            pts = [(cx + rr * math.cos(a * math.pi / 48), cy + rr * math.sin(a * math.pi / 48)) for a in range(97)]
        else:
            pts = st
        segs += [(a, b) for a, b in zip(pts, pts[1:])]
    if not segs:
        return None
    s = np.array(segs, dtype=np.float32) * k   # n x 2 x 2, pixels, y down
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
    px, py = xs.reshape(-1, 1), ys.reshape(-1, 1)
    ax, ay, bx, by = s[:, 0, 0], s[:, 0, 1], s[:, 1, 0], s[:, 1, 1]
    dx, dy = bx - ax, by - ay
    ll = np.maximum(dx * dx + dy * dy, 1e-9)
    u = np.clip(((px - ax) * dx + (py - ay) * dy) / ll, 0.0, 1.0)
    d = np.sqrt((px - ax - u * dx) ** 2 + (py - ay - u * dy) ** 2).min(axis=1)
    cover = np.clip(width * 0.5 - d + 0.5, 0.0, 1.0).reshape(h, w)[::-1]   # rows from the bottom, as Blender has them
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[..., 3] = cover
    return gpu.types.GPUTexture((w, h), format='RGBA16F', data=gpu.types.Buffer('FLOAT', w * h * 4, rgba.ravel()))


def _icon(P, x, y, size, strokes, col, width, box=(24.0, 24.0)):
    """Strokes in a box (y down) drawn size wide, with (x, y) the bottom-left corner."""
    k = size / box[0]
    w, h = int(math.ceil(box[0] * k)) + 2, int(math.ceil(box[1] * k)) + 2
    key = (id(strokes), w, h, round(width, 2), round(k, 3))
    tex = _ICONS.get(key, False)
    if tex is False:
        try:
            tex = _raster(strokes, w, h, k, width)
        except Exception:
            traceback.print_exc()
            tex = None
        if len(_ICONS) > 600:
            _ICONS.clear()
        _ICONS[key] = tex
    if tex is None:   # drawn as lines, as before
        top = y + box[1] * k
        for st in strokes:
            if st and st[0] == "circle":
                _, cx, cy, rr = st
                P.poly([(x + (cx + rr * math.cos(a * math.pi / 24)) * k, top - (cy + rr * math.sin(a * math.pi / 24)) * k)
                        for a in range(49)], col, width)
            else:
                P.poly([(x + px * k, top - py * k) for px, py in st], col, width)
        return
    # on whole pixels, so the edges stay crisp; the picture has a pixel of room round it
    P.image(tex, round(x) - 1.0, round(y + box[1] * k) - h + 1.0, w, h, col)


def _state(it, hot, down):
    return ("down" if down == it.key else "hot" if hot == it.key else "idle") if it.key else "idle"


def _fill(st):
    return C[{"idle": "btn", "hot": "hot", "down": "down"}[st]]


CLEAR = (0.0, 0.0, 0.0, 0.0)


def _d_frame(P, L, it, hot, down):
    s = L.s
    P.box(it.x, it.y - 3.0 * s, it.w, it.h, R_CARD * s, C["shadow"], soft=10.0 * s)
    n = L.items[L.card]   # the notch, pointing at the open tool
    P.box(n.x, n.y, n.w, n.h, 0.0, C["bg"], C["line"], 1.0, diamond=True)
    P.box(it.x, it.y, it.w, it.h, R_CARD * s, C["bg"], C["line"], 1.0)
    if L.way[0]:   # open the edge there
        P.box(it.x - 0.5 if L.way[0] > 0 else it.x + it.w - 1.5, n.y + 1.5, 2.0, n.h - 3.0, 0.0, C["bg"])
    else:
        P.box(n.x + 1.5, it.y + it.h - 1.5 if L.down else it.y - 0.5, n.w - 3.0, 2.0, 0.0, C["bg"])


def _d_grip(P, L, it, hot, down):
    """A corner of the card: a small bow along it, seen when the mouse is there; the two right ones are always there, faintly."""
    st = _state(it, hot, down)
    if st == "idle" and not it.d["right"]:
        return
    s, r = L.s, 7.0 * L.s
    sx, sy = 1 if it.d["right"] else -1, 1 if it.d["top"] else -1
    cx = it.x + (it.w - 5.0 * s - r if sx > 0 else 5.0 * s + r)
    cy = it.y + (it.h - 5.0 * s - r if sy > 0 else 5.0 * s + r)
    P.poly([(cx + sx * r * math.cos(a * math.pi / 12), cy + sy * r * math.sin(a * math.pi / 12)) for a in range(7)],
           C["faint"] if st == "idle" else C["accent"], (1.5 if st == "idle" else 2.5) * s)


def _d_dock(P, L, it, hot, down):
    s, turn = L.s, it.d.get("turn")
    P.box(it.x, it.y - 3.0 * s, it.w, it.h, it.d["r"], C["shadow"], soft=10.0 * s, turn=turn)
    P.box(it.x, it.y, it.w, it.h, it.d["r"], C["bg"], C["line"], 1.0, turn=turn)


def _d_split(P, L, it, hot, down):
    P.box(it.x, it.y, it.w, it.h, 0.0, C["line"], turn=it.d.get("turn"))


def _d_tab(P, L, it, hot, down):
    k, st, turn = it.d["k"], _state(it, hot, down), it.d.get("turn")   # its icon stays upright while the dock turns
    left = 1.0 - _eased(_ANIM["start"], ANIM_TIME)
    if not it.d["on"] and left > 0.0 and it.key == _ANIM.get("was"):   # the tool just closed: its tile settles back
        P.shift(L.way, -left * RISE * k)
        a = P.alpha
        P.alpha = a * left
        P.box(it.x, it.y, it.w, it.h, 10.0 * k, C["accent"], turn=turn)
        P.alpha = a
        P.shift(L.way, -left * RISE * k)
    if it.d["on"]:
        P.shift(L.way, -(1.0 - _anim()) * RISE * k)
        P.box(it.x, it.y, it.w, it.h, 10.0 * k, C["accent_hot"] if st != "idle" else C["accent"], turn=turn)
        size, col, width = 27.0 * k, C["on"], 2.0 * k
    else:
        if st != "idle":
            P.shift(L.way, 3.0 * k)
            P.box(it.x, it.y, it.w, it.h, 10.0 * k, _fill(st), turn=turn)
        size, col, width = 24.0 * k, C["text"] if st != "idle" else C["soft"], 1.7 * k
    _icon(P, it.x + (it.w - size) * 0.5, it.y + (it.h - size) * 0.5 + 7.0 * k, size, it.d["icon"], col, width)
    fs = 10.5 * k   # its name, under the icon
    name = fit(it.d["text"], fs, it.w - 4.0 * k)
    P.text(round(it.x + (it.w - text_w(name, fs)) * 0.5), round(it.y + 8.0 * k), name, fs,
           C["on"] if it.d["on"] else col)
    P.shift()


def _d_title(P, L, it, hot, down):
    P.text_mid(it, it.d["text"], FS_TITLE * L.s, C["text"], align="left", pad=0.0)


def _d_label(P, L, it, hot, down):
    P.text_mid(it, fit(it.d["text"], FS * L.s, it.w), FS * L.s, C["dim"], align="left", pad=0.0)


def _d_text(P, L, it, hot, down):
    P.text_mid(it, it.d["text"], FS * L.s, C[it.d.get("color", "dim")], align="left", pad=0.0)


def _d_led(P, L, it, hot, down):
    on = it.d["state"] == "on"
    col = _hex("4cc076") if on else C["warn"] if it.d["state"] == "waiting" else C["dim"]
    P.box(it.x, it.y, it.w, it.h, it.w * 0.5, col if on else CLEAR, col, 1.5 * L.s)


def _d_button(P, L, it, hot, down):
    s, st = L.s, _state(it, hot, down)
    fs = FS * s
    text = fit(it.d["text"], fs, it.w - 10.0 * s)
    if it.d.get("disabled"):
        P.box(it.x, it.y, it.w, it.h, R_BTN * s, CLEAR, C["line"], 1.0)
        P.text_mid(it, text, fs, C["faint"])
    elif it.d.get("style") == "primary":
        P.box(it.x, it.y, it.w, it.h, R_BTN * s, C["accent"] if st == "idle" else C["accent_hot"])
        P.text_mid(it, text, fs, C["on"])
    else:
        P.box(it.x, it.y, it.w, it.h, R_BTN * s, _fill(st))
        P.text_mid(it, text, fs, C["text"])


def _d_tile(P, L, it, hot, down):
    s, st, on = L.s, _state(it, hot, down), it.d["on"]
    P.box(it.x, it.y, it.w, it.h, 8.0 * s, (C["accent"] if st == "idle" else C["accent_hot"]) if on else _fill(st))
    col = C["on"] if on else C["text"] if st != "idle" else C["soft"]
    size, fs = 52.0 * s, FS * s
    _icon(P, it.x + (it.w - size) * 0.5, it.y + 38.0 * s, size, it.d["pic"], col, 1.7 * s, (44.0, 46.0))
    P.text(round(it.x + (it.w - text_w(it.d["text"], fs)) * 0.5), round(it.y + 13.0 * s), it.d["text"], fs, col)


def _d_limb(P, L, it, hot, down):
    st, on = _state(it, hot, down), it.d["on"]
    P.box(it.x, it.y, it.w, it.h, it.d["r"], (C["accent"] if st == "idle" else C["accent_hot"]) if on else _fill(st))
    if it.d["text"]:
        P.text_mid(it, it.d["text"], 12.0 * L.s, C["on"] if on else C["soft"])


def curve_rect(it, s):
    """The graph's own area inside a curve item: (x, y, w, h) in region pixels."""
    return it.x + 14.0 * s, it.y + 13.0 * s, it.w - 28.0 * s, it.h - 26.0 * s


MOUSE = {}   # region pointer -> where the mouse is over it (for the hover on an editable graph)


def _d_curve(P, L, it, hot, down):
    s = L.s
    edit = it.d.get("edit")
    P.box(it.x, it.y, it.w, it.h, R_BTN * s, C["well"])
    if not it.d["curve"]:
        P.text_mid(it, fit(it.d["text"], FS * s, it.w - 20.0 * s), FS * s, C["dim"])
        return
    x0, y0, w, h = curve_rect(it, s)
    for k in (0.0, 0.5, 1.0):
        P.box(x0, y0 + k * h, w, 1.0, 0.0, C["line"])
    was = gpu.state.scissor_get() if hasattr(gpu.state, "scissor_get") else None
    if was is not None:   # a zoomed graph, or a key pushed out of it, stays inside its box
        # the scissor box is in window pixels: the region's own one (what is set now) starts at its corner
        gpu.state.scissor_set(int(was[0] + it.x + P.ox), int(was[1] + it.y + P.oy), int(it.w), int(it.h))
        gpu.state.scissor_test_set(True)
    if it.d["now"] is not None:
        P.box(x0 + it.d["now"] * w - 0.5, it.y + 5.0 * s, 1.0, it.h - 10.0 * s, 0.0, C["text"])
    P.poly([(x0 + a * w, y0 + b * h) for a, b in it.d["curve"]], C["accent"], 2.0 * s)
    lit = None
    if edit is not None:
        try:
            m = MOUSE.get(bpy.context.region.as_pointer()) if hot == it.key or down == it.key else None
        except Exception:
            m = None
        lit = edit.lit(it.d["keys"], m, (x0, y0, w, h), s)
    d = 5.5 * s
    for i, (a, b, here) in enumerate(it.d["keys"]):
        big = d * 1.35 if i == lit else d
        P.box(x0 + a * w - big, y0 + b * h - big, 2 * big, 2 * big, 0.0,
              C["text"] if here or i == lit else C["accent"], diamond=True)
    if was is not None:
        gpu.state.scissor_set(*was)
        gpu.state.scissor_test_set(False)



_pictures = {}   # {path: its GPU texture, or None for a file that can't be read}


def forget_pictures():
    _pictures.clear()


def _texture(path):
    """Read through Blender's preview icons, so no image lands in the open file."""
    if path not in _pictures:
        _pictures[path] = None
        if os.path.exists(path):
            import bpy.utils.previews
            icons = bpy.utils.previews.new()
            try:
                icon = icons.load("it", path, 'IMAGE', True)
                (w, h), px = icon.image_size, icon.image_pixels_float[:]
                if w and h:
                    _pictures[path] = gpu.types.GPUTexture((w, h), format='RGBA16F', data=gpu.types.Buffer('FLOAT', len(px), px))
            except Exception as e:
                print("Mastery HUD: no picture from %s: %s" % (path, e))
            finally:
                bpy.utils.previews.remove(icons)
    return _pictures[path]


def _d_picture(P, L, it, hot, down):
    s = L.s
    P.box(it.x, it.y, it.w, it.h, R_BTN * s, C["well"], C["line"], 1.0)
    tex = _texture(it.d["path"])
    if tex is None:
        P.text_mid(it, it.d["text"], FS * s, C["dim"])
        return
    side = min(it.w, it.h) - 4.0 * s
    P.image(tex, it.x + (it.w - side) / 2, it.y + (it.h - side) / 2, side, side)


def _d_row(P, L, it, hot, down):
    s, st, on = L.s, _state(it, hot, down), it.d["on"]
    eye = 30.0 * s if it.d["eye"] else 0.0
    P.box(it.x, it.y, it.w + eye, it.h, R_BTN * s, C["sel"] if on else _fill(st))
    fs, note, dot = FS * s, it.d["note"], it.d.get("dot")
    if dot:
        P.box(it.x + 12.0 * s, it.y + (it.h - 7.0 * s) * 0.5, 7.0 * s, 7.0 * s, 3.5 * s, C[dot])
    nw = text_w(note, fs) if note else 0.0
    P.text_mid(it, fit(it.d["text"], fs, it.w - row_taken(it, s)), fs,
               C["faint"] if it.d["muted"] else C["text"] if on or st != "idle" else C["soft"], align="left", pad=(27.0 if dot else 12.0) * s)
    if note:
        P.text(round(it.x + it.w - nw - (2.0 if eye else 12.0) * s), round(it.y + (it.h - cap_h(fs)) * 0.5), note, fs,
               C["soft"] if on else C["dim"])


def row_taken(it, s):
    """How much of a list row its text can't use."""
    note = it.d["note"]
    return ((14.0 if it.d["eye"] else 24.0) + (15.0 if it.d.get("dot") else 0.0)) * s + (text_w(note, FS * s) + 8.0 * s if note else 0.0)


EYE_OPEN = [[(2, 12), (6, 7), (12, 5), (18, 7), (22, 12), (18, 17), (12, 19), (6, 17), (2, 12)], ("circle", 12, 12, 3)]
EYE_SHUT = [[(2, 12), (6, 7), (12, 5), (18, 7), (22, 12), (18, 17), (12, 19), (6, 17), (2, 12)], [(4, 20), (20, 4)]]


def _d_eye(P, L, it, hot, down):
    s, shown = L.s, it.d["shown"]
    sz = 15.0 * s
    _icon(P, it.x + (it.w - sz) * 0.5, it.y + (it.h - sz) * 0.5, sz, EYE_OPEN if shown else EYE_SHUT,
          C["text"] if _state(it, hot, down) != "idle" else C["soft"] if shown else C["faint"], 1.4 * s)


def _d_scroll(P, L, it, hot, down):
    col = C["faint"] if it.d.get("disabled") else C["text"] if _state(it, hot, down) != "idle" else C["soft"]
    k, mid, way = it.w / 24.0, it.y + it.h * 0.5, 4 if it.d["up"] else -4
    P.poly([(it.x + a * k, mid + b * k) for a, b in ((6, -way), (12, way), (18, -way))], col, 1.8 * L.s)


def _d_pair(P, L, it, hot, down):
    fs = FS * L.s
    P.text_mid(it, it.d["text"], fs, C["dim"], align="left", pad=0.0)
    x = text_w(it.d["text"], fs) + 8.0 * L.s
    P.text_mid(it, fit(it.d["value"], fs, it.w - x), fs, C["text"], align="left", pad=x)


def _d_switch(P, L, it, hot, down):
    s, st = L.s, _state(it, hot, down)
    on, off = it.d["on"], it.d.get("disabled")
    fs, w, h = FS * s, 32.0 * s, 18.0 * s
    x, y = it.x + it.w - w, it.y + (it.h - h) * 0.5
    if it.d["text"]:
        P.text_mid(it, fit(it.d["text"], fs, it.w - w - 8.0 * s), fs,
                   C["faint"] if off else C["text"] if st != "idle" else C["soft"], align="left", pad=0.0)
    if on:
        P.box(x, y, w, h, h * 0.5, C["accent"] if st == "idle" else C["accent_hot"])
    else:
        P.box(x, y, w, h, h * 0.5, C["well"], C["dim"] if st != "idle" else C["line"], 1.0)
    r = 6.0 * s
    cx = x + w - h * 0.5 if on else x + h * 0.5
    P.box(cx - r, y + h * 0.5 - r, 2 * r, 2 * r, r, C["on"] if on else C["faint"] if off else C["dim"])


def _d_seg_bg(P, L, it, hot, down):
    P.box(it.x, it.y, it.w, it.h, R_BTN * L.s, C["well"])


def _d_seg(P, L, it, hot, down):
    s, lit = L.s, it.d["on"] or _state(it, hot, down) != "idle"
    if it.d["on"]:
        P.box(it.x, it.y, it.w, it.h, 4.0 * s, C["sel"])
    P.text_mid(it, fit(it.d["text"], FS * s, it.w), FS * s, C["text"] if lit else C["dim"])


def _d_stepper(P, L, it, hot, down):
    s = L.s
    P.box(it.x, it.y, it.w, it.h, R_BTN * s, C["well"])
    aw, fs, v = it.d["arrow"], FS * s, it.d["value"]
    vw = text_w(v, fs)
    y = round(it.y + (it.h - cap_h(fs)) * 0.5)
    P.text(round(it.x + aw + 2.0 * s), y, fit(it.d["text"], fs, it.w - 2.0 * aw - vw - 8.0 * s), fs, C[it.d["tint"]])
    P.text(round(it.x + it.w - aw - 2.0 * s - vw), y, v, fs, C["text"])


def _d_step(P, L, it, hot, down):
    s, st = L.s, _state(it, hot, down)
    if st != "idle":
        P.box(it.x + 2.0 * s, it.y + 2.0 * s, it.w - 4.0 * s, it.h - 4.0 * s, 5.0 * s, _fill(st))
    col = C["text"] if st != "idle" else C["soft"]
    cx, cy, r = it.x + it.w * 0.5, it.y + it.h * 0.5, 4.0 * s
    P.poly([(cx - r, cy), (cx + r, cy)], col, 1.5 * s)
    if it.d["plus"]:
        P.poly([(cx, cy - r), (cx, cy + r)], col, 1.5 * s)


_DRAW = {"frame": _d_frame, "grip": _d_grip, "dock": _d_dock, "split": _d_split, "tab": _d_tab, "title": _d_title, "label": _d_label,
         "text": _d_text, "led": _d_led, "button": _d_button, "tile": _d_tile, "limb": _d_limb, "curve": _d_curve, "picture": _d_picture,
         "row": _d_row, "eye": _d_eye, "scroll": _d_scroll, "pair": _d_pair, "switch": _d_switch, "seg_bg": _d_seg_bg,
         "seg": _d_seg, "stepper": _d_stepper, "step": _d_step}   # the notch is drawn by its frame; move_head only clicks


def draw_layout(L, hot=None, down=None, gone=None):
    """gone: the layout of a card that is going back into its tool."""
    P = Painter()
    if gone is not None and gone.card < len(gone.items):
        c = max(0.0, min(1.0, (time.perf_counter() - _ANIM["close"]) / CLOSE_TIME))
        k = c * c * (3.0 - 2.0 * c)   # starts and ends softly
        for it in gone.items[gone.card:]:
            fn = _DRAW.get(it.kind)
            if fn is not None:
                P.shift(gone.way, -k * 8.0 * gone.s)
                P.alpha = 1.0 - k
                fn(P, gone, it, None, None)
        P.shift()
        P.alpha = 1.0
    come = _anim("card")
    slide = -(1.0 - come) * 10.0 * L.s
    for i, it in enumerate(L.items):
        fn = _DRAW.get(it.kind)
        if fn is not None:
            P.shift(L.way, slide if i >= L.card else 0.0)
            P.alpha = come if i >= L.card else 1.0
            fn(P, L, it, hot, down)
    P.shift()
    P.alpha = 1.0   # no tip by the tool: its name is on its tile
    gpu.state.blend_set('NONE')


# ---------------------------------------------------------------- running a click

def _ctx_pointers(context):
    def ptr(v):
        return v.as_pointer() if v is not None else 0
    return ptr(context.window), ptr(context.area), ptr(context.region)


def _find_context(ptrs):
    wp, ap, rp = ptrs
    for win in bpy.context.window_manager.windows:
        if win.as_pointer() != wp or win.screen is None:
            continue
        for area in win.screen.areas:
            if area.as_pointer() == ap:
                return win, area, next((r for r in area.regions if r.as_pointer() == rp), None)
        return win, None, None
    return None, None, None


def run_action(context, action, defer):
    """An action is a callable (UI state, runs now) or ("op", idname, kwargs) (deferred, with the click's context)."""
    if callable(action):
        action()
        tag_redraw()
        return
    _, idname, kwargs = action
    ptrs = _ctx_pointers(context)

    def run():
        try:
            win, area, region = _find_context(ptrs)
            kw = {}
            if win is not None:
                kw["window"] = win
                if area is not None:
                    kw["area"] = area
                if region is not None:
                    kw["region"] = region
            mod, name = idname.split(".")
            with bpy.context.temp_override(**kw):
                # True = its own undo step; without it one Ctrl+Z took back several clicks
                getattr(getattr(bpy.ops, mod), name)('INVOKE_DEFAULT', True, **kwargs)
        except Exception as e:
            print("Mastery HUD: %s: %s" % (idname, e))
        tag_redraw()
        return None

    if defer:
        bpy.app.timers.register(run, first_interval=0.0)
    else:
        run()


MODS = {"shift": False, "ctrl": False}  # modifier keys held when the current click was pressed


class Interaction:
    """Press / drag / release on the HUD, driven by the gizmo."""

    def __init__(self):
        self.active = None
        self.over = False
        self.drag = None
        self.size = None   # a corner of the card is held
        self.edit = None   # (the graph's editor, its rect): an editable graph is held

    def down_key(self):
        return self.active if self.active is not None and (self.drag is not None or self.size is not None
                                                           or self.edit is not None or self.over) else None

    def press(self, context, event):
        L = build_layout(context)
        mx, my = event.mouse_region_x, event.mouse_region_y
        hit = L.hit(mx, my)
        if hit is None:
            return {'PASS_THROUGH'}
        key = hit[1]
        MODS.update(shift=event.shift, ctrl=event.ctrl)
        self.active, self.over, self.drag = key, True, None
        self.size = self.edit = None
        it = next((i for i in L.items if i.key == key and i.kind == "curve"), None)
        if it is not None and it.d.get("edit") is not None:
            rect = curve_rect(it, L.s)
            self.edit = (it.d["edit"], rect)
            it.d["edit"].press(context, event, (mx - rect[0]) / rect[2], (my - rect[1]) / rect[3], rect, L.s)
            tag_redraw()
            return {'RUNNING_MODAL'}
        if key == "move":
            self.drag = self._grab(context, L, mx, my)
        elif key.startswith("size:"):
            self.size = self._hold(context, L, key, mx)
        tag_redraw()
        return {'RUNNING_MODAL'}

    @staticmethod
    def _hold(context, L, key, mx):
        """What resizing remembers. A card in the middle over its dock grows on both sides, so its corner goes half as
        far as its width."""
        f = next(it for it in L.items if it.kind == "frame")
        both = not context.window_manager.rigkit_hud_side and abs(f.x + f.w * 0.5 - L.dock[0] - L.dock[2] * 0.5) < 1.0
        _SIZING["region"] = _DRAGGED["region"] = _ptr(context.region)
        return {"was": context.window_manager.rigkit_card_w, "w": f.w / L.s - 2.0 * PAD_X, "mx": mx, "s": L.s,
                "way": (1.0 if key[5] == "r" else -1.0) * (2.0 if both else 1.0), "least": f.d["least"], "most": f.d["most"]}

    def _resize(self, context, d, mx):
        w = d["w"] + (mx - d["mx"]) * d["way"] / d["s"]
        # as wide as the card gets by itself: back to that, for every tool
        context.window_manager.rigkit_card_w = 0.0 if w >= d["most"] else max(MIN_W, w)

    @staticmethod
    def _walls(context, s, mx, my):
        """{edge of the view: how far the mouse is from it}, {edge: how close counts as near}"""
        l, b, r, t = visible_rect(context.area, context.region)
        nx, ny = min(NEAR * s, (r - l) * 0.2), min(NEAR * s, (t - b) * 0.2)
        return {"L": mx - l, "R": r - mx, "B": my - b, "T": t - my}, {"L": nx, "R": nx, "B": ny, "T": ny}

    def _grab(self, context, L, mx, my):
        """What a drag remembers: where the dock was, and the spot on it that is held (None: held by its card)."""
        wm = context.window_manager
        x, y, w, h = L.dock
        spot = None
        if x <= mx <= x + w and y <= my <= y + h:
            spot = ((y + h - my) / h, (mx - x) / w) if wm.rigkit_hud_side else ((mx - x) / w, (my - y) / h)
        _DRAGGED["region"] = _ptr(context.region)
        return {"x": wm.rigkit_hud_x, "y": wm.rigkit_hud_y, "side": wm.rigkit_hud_side, "s": L.s, "spot": spot,
                "off": (x - mx, y - my), "from": self._walls(context, L.s, mx, my)[0], "left": set(), "ahead": None}

    @staticmethod
    def _held(context, d):
        """{edge: how far the dock sticks out from the mouse towards it}"""
        _, _, w, h = _Place(context, context.area, context.region).dock
        if d["spot"] is None:
            (x, y) = d["off"]
            return {"L": -x, "R": w + x, "B": -y, "T": h + y}
        u, v = d["spot"]
        if context.window_manager.rigkit_hud_side:
            return {"L": v * w, "R": (1.0 - v) * w, "T": u * h, "B": (1.0 - u) * h}
        return {"L": u * w, "R": (1.0 - u) * w, "B": v * h, "T": (1.0 - v) * h}

    def _side(self, context, d, mx, my):
        """(which way the dock goes with the mouse here, the edge that turned it). An edge turns it when the mouse is
        near, or when the dock itself is pushed against it. In a corner the clearly nearer edge wins; near none, or
        with no clear winner, it stays as it is. An edge the drag began beside only counts once the mouse has left
        it, or goes for it."""
        side, s, meant = context.window_manager.rigkit_hud_side, d["s"], set()
        l, b, r, t = visible_rect(context.area, context.region)
        (far, near), held = self._walls(context, s, mx, my), self._held(context, d)
        at = d.get("turned_at")   # where pushing two walls at once meets, a shaking hand would turn it to and fro
        still = at is not None and math.hypot(mx - at[0], my - at[1]) < 2.0 * PUSH * s
        for e, dist in far.items():
            pushed = 0.0 if still else min(held[e] - PUSH * s, REACH * (r - l if e in "LR" else t - b))
            if dist > max(near[e], pushed):
                d["left"].add(e)
            elif e in d["left"] or d["from"][e] - dist > 20.0 * s:
                meant.add(e)

        def wins(e, others):
            return e in meant and all(far[o] > near[o] or far[e] + CORNER * s <= far[o] for o in others)

        past = mx - (l + r) * 0.5
        if side:
            e = next((e for e in "BT" if wins(e, "LR")), None)
            if e is not None:
                return "", e
            return (side if abs(past) < 20.0 * s else "L" if past < 0.0 else "R"), None   # on the mouse's half
        e = "L" if past < 0.0 else "R"
        return (e, e) if abs(past) >= 20.0 * s and wins(e, "BT") else (side, None)

    def _follow(self, context, d, mx, my):
        """Put the dock where the mouse holds it. When it was pushed against an edge and turned there, it is already at
        that edge and waits for the mouse to catch up, or to go back."""
        at = _Place(context, context.area, context.region)
        side, w, h, s = context.window_manager.rigkit_hud_side, at.w, at.h, d["s"]
        if d["spot"] is None:
            x, y = mx + d["off"][0], my + d["off"][1]
        else:
            u, v = d["spot"]
            x, y = (mx - v * w, my - (1.0 - u) * h) if side else (mx - u * w, my - v * h)
        if d["ahead"] is not None:
            l, b, r, t = at.rect
            e, rest = d["ahead"], REST * s
            gap = {"L": x - l, "R": r - x - w, "B": y - b, "T": t - y - h}[e]
            if gap <= rest:
                d["ahead"] = None
            elif e in "LR":
                x = l + rest if e == "L" else r - rest - w
            else:
                y = b + rest if e == "B" else t - rest - h
        _store_position(context, (x, y, w, h), s)

    def _drag_to(self, context, d, mx, my):
        wm = context.window_manager
        side, edge = self._side(context, d, mx, my)
        if edge is not None:
            far, near = self._walls(context, d["s"], mx, my)
            if d["spot"] is None:
                d["spot"] = (0.5, 0.5)   # held by the card, which goes elsewhere: the dock comes to the mouse
            d["from"], d["left"], d["turned"], d["turned_at"] = far, set(), far[edge], (mx, my)
            d["ahead"] = edge if far[edge] > near[edge] else None
        elif d["ahead"] is not None and self._walls(context, d["s"], mx, my)[0][d["ahead"]] > d["turned"] + PUSH * d["s"]:
            d["ahead"] = None   # pulled away again: back to the mouse
        elif side == wm.rigkit_hud_side:
            self._follow(context, d, mx, my)
            return

        def change():
            wm.rigkit_hud_side = side
            self._follow(context, d, mx, my)

        u, v = d["spot"] or (0.5, 0.5)
        _swing(context, change, ((u - 0.5) * _Place(context, context.area, context.region).long, (v - 0.5) * DOCK_H))

    def move(self, context, event):
        # The release can be lost: Alt-Tab (or any key that shows another app) mid-drag lets go of the mouse
        # outside Blender. Then the drag ends here, as if let go, instead of the key staying on the cursor.
        if event.type in {'WINDOW_DEACTIVATE', 'LEFTMOUSE'} and (event.type != 'LEFTMOUSE' or event.value == 'PRESS'):
            return {'FINISHED'}
        if event.type not in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            return {'RUNNING_MODAL'}
        mx, my = event.mouse_region_x, event.mouse_region_y
        MOUSE[_ptr(context.region)] = (mx, my)
        if self.edit is not None:   # no layout rebuilt per mouse move: the graph's rect is kept from the press
            edit, rect = self.edit
            edit.move(context, event, (mx - rect[0]) / rect[2], (my - rect[1]) / rect[3])
            _tag_region(context)
            return {'RUNNING_MODAL'}
        d = self.drag
        if d is not None:
            self._drag_to(context, d, mx, my)
        elif self.size is not None:
            self._resize(context, self.size, mx)
        else:
            hit = build_layout(context).hit(mx, my)
            over = hit is not None and hit[1] == self.active
            if over != self.over:
                self.over = over
        tag_redraw()
        return {'RUNNING_MODAL'}

    def release(self, context, cancel):
        key, d, over, size, edit = self.active, self.drag, self.over, self.size, self.edit
        self.active, self.drag, self.over, self.size, self.edit = None, None, False, None, None
        if edit is not None:
            edit[0].release(context, cancel)
        elif size is not None:
            if cancel:
                context.window_manager.rigkit_card_w = size["was"]
            _SIZING["region"] = _DRAGGED["region"] = 0
            _keep_card_w(context)
            _animate(STILL)
        elif d is not None:
            if cancel:
                wm = context.window_manager

                def back():
                    wm.rigkit_hud_side, wm.rigkit_hud_x, wm.rigkit_hud_y = d["side"], d["x"], d["y"]

                _swing(context, back)
            _clamp_position(context)
            _keep_card_w(context)
            _DRAGGED["region"] = 0   # the other views catch up
        elif not cancel and over and key not in (None, "bg", "move"):
            action = build_layout(context).actions.get(key)
            if action is not None:
                run_action(context, action, defer=True)
        tag_redraw()


def hit_window(area, wx, wy):
    """True if window point (wx, wy) is on the HUD in this 3D view area: other add-ons' modals (Pivot's
    click-to-place) let such clicks through to the HUD instead of acting under it."""
    if area is None or area.type != 'VIEW_3D':
        return False
    for region in area.regions:
        if region.type == 'WINDOW' and region.x <= wx < region.x + region.width and region.y <= wy < region.y + region.height:
            try:
                with bpy.context.temp_override(area=area, region=region, space_data=area.spaces.active):
                    if not hud_visible(bpy.context):
                        return False
                    return build_layout(bpy.context, area, region).hit(wx - region.x, wy - region.y) is not None
            except Exception:
                traceback.print_exc()
                return False
    return False


def _store_position(context, dock, s):
    """Remember this place for the dock: from the middle of the edge it belongs to."""
    wm = context.window_manager
    x, y, w, h = dock
    l, b, r, t = visible_rect(context.area, context.region)
    if wm.rigkit_hud_side:
        wm.rigkit_hud_x = (x - l if wm.rigkit_hud_side == 'L' else r - x - w) / s - REST
        wm.rigkit_hud_y = (y + h * 0.5 - (b + t) * 0.5) / s
    else:
        wm.rigkit_hud_x = (x + w * 0.5 - (l + r) * 0.5) / s
        wm.rigkit_hud_y = (y - b) / s - REST


def _keep_card_w(context):
    """The card's width and the dock's place are kept in the preferences, so they are the same next time."""
    pr, wm = prefs(), context.window_manager
    if pr is None:
        return
    now = (wm.rigkit_card_w, wm.rigkit_hud_x, wm.rigkit_hud_y, wm.rigkit_hud_side)
    if any(abs(a - b) > 0.5 for a, b in zip(now[:3], (pr.hud_card_w, pr.hud_x, pr.hud_y))) or now[3] != pr.hud_side:
        pr.hud_card_w, pr.hud_x, pr.hud_y, pr.hud_side = now
        context.preferences.is_dirty = True


def _clamp_position(context):
    """Store the position the HUD is really drawn at, so a drag past an edge doesn't leave slack."""
    at = _Place(context, context.area, context.region)
    _store_position(context, at.dock, at.s)


_HOVER = {}  # region pointer -> (hot key, pressed key), written by the gizmo, read by the draw handler
_HANDLER = {"handle": None}


def _draw_hud():
    """The HUD is drawn by a POST_PIXEL handler added after every other Mastery overlay (paths, key handles,
    pivot dots), so they all stay under it; gizmos draw before those handlers. The gizmo only takes the clicks."""
    context = bpy.context
    try:
        if not hud_visible(context):
            return
        key = context.region.as_pointer()
        hot, down = _HOVER.get(key, (None, None))
        L, gone = build_layout(context), None
        if L.card < len(L.items):
            _LAST[key] = L
        elif time.perf_counter() - _ANIM["close"] < CLOSE_TIME:
            gone = _LAST.get(key)
        draw_layout(L, hot, down, gone)
    except Exception as e:
        print("Mastery HUD: drawing error:", e)


def add_draw_handler():
    """Call once every feature module has registered its own overlays."""
    if _HANDLER["handle"] is None and not bpy.app.background:
        _HANDLER["handle"] = bpy.types.SpaceView3D.draw_handler_add(_draw_hud, (), 'WINDOW', 'POST_PIXEL')


def remove_draw_handler():
    if _HANDLER["handle"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_HANDLER["handle"], 'WINDOW')
        _HANDLER["handle"] = None
    _HOVER.clear()


class RIGKIT_GT_hud(bpy.types.Gizmo):
    """The HUD's hover and clicks (the drawing is _draw_hud)."""
    bl_idname = "RIGKIT_GT_hud"

    def setup(self):
        self.use_draw_modal = True
        try:
            self.use_tooltip = False
        except Exception:
            pass
        self.rk_hot = None
        self.rk_ui = Interaction()

    def _ui(self):
        if getattr(self, "rk_ui", None) is None:
            self.rk_ui = Interaction()
        return self.rk_ui

    def test_select(self, context, location):
        try:
            hit = build_layout(context).hit(location[0], location[1])
        except Exception:
            traceback.print_exc()
            hit = None
        key = hit[1] if hit is not None else None
        try:
            MOUSE[context.region.as_pointer()] = (location[0], location[1])
            if key is not None and key.startswith("graph:"):
                tag_redraw()   # the key under the mouse lights up as it moves over the graph
        except Exception:
            pass
        if key != getattr(self, "rk_hot", None):
            self.rk_hot = key
            tag_redraw()
        return hit[0] if hit is not None else -1

    def draw(self, context):
        ui = self._ui()
        hot = ui.down_key() if ui.active is not None else (getattr(self, "rk_hot", None) if self.is_highlight else None)
        try:
            _HOVER[context.region.as_pointer()] = (hot, ui.down_key())
        except Exception:
            pass

    def invoke(self, context, event):
        try:
            return self._ui().press(context, event)
        except Exception:
            traceback.print_exc()
            return {'PASS_THROUGH'}

    def modal(self, context, event, tweak):
        try:
            return self._ui().move(context, event)
        except Exception:
            traceback.print_exc()
            return {'RUNNING_MODAL'}

    def exit(self, context, cancel):
        try:
            self._ui().release(context, cancel)
        except Exception:
            traceback.print_exc()


class RIGKIT_GGT_hud(bpy.types.GizmoGroup):
    bl_idname = "RIGKIT_GGT_hud"
    bl_label = "Mastery HUD"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        try:
            return hud_visible(context)
        except Exception:
            return False

    def setup(self, context):
        self.gizmos.new(RIGKIT_GT_hud.bl_idname)


# ---------------------------------------------------------------- the sidebar tab: the way back if the HUD is hidden

class RIGKIT_OT_hud_wheel(bpy.types.Operator):
    """The mouse wheel over a HUD graph zooms it; anywhere else the wheel does what it always does"""
    bl_idname = "rig_kit.hud_wheel"
    bl_label = "HUD Graph Zoom"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        try:
            if context.area is None or context.area.type != 'VIEW_3D' or context.region is None \
                    or context.region.type != 'WINDOW' or not hud_visible(context):
                return {'PASS_THROUGH'}
            L = build_layout(context)
            mx, my = event.mouse_region_x, event.mouse_region_y
            hit = L.hit(mx, my)
            if hit is None:
                return {'PASS_THROUGH'}
            it = next((i for i in L.items if i.key == hit[1] and i.kind == "curve"), None)
            edit = it.d.get("edit") if it is not None else None
            if edit is None or not hasattr(edit, "wheel"):
                return {'PASS_THROUGH'}
            x0, y0, w, h = curve_rect(it, L.s)
            edit.wheel(context, event, (mx - x0) / w, (my - y0) / h, 1 if event.type == 'WHEELUPMOUSE' else -1)
            _tag_region(context)
            return {'FINISHED'}
        except Exception:
            traceback.print_exc()
            return {'PASS_THROUGH'}


_KEYMAPS = []


def _add_keymaps():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return
    km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')
    for t in ('WHEELUPMOUSE', 'WHEELDOWNMOUSE'):
        _KEYMAPS.append((km, km.keymap_items.new(RIGKIT_OT_hud_wheel.bl_idname, t, 'PRESS', any=True)))


def _remove_keymaps():
    for km, kmi in _KEYMAPS:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _KEYMAPS.clear()


class RIGKIT_OT_hud_reset(bpy.types.Operator):
    """Put the HUD back at the bottom of the view, at normal size, with its cards at their own width"""
    bl_idname = "rig_kit.hud_reset"
    bl_label = "Reset HUD"

    def execute(self, context):
        wm = context.window_manager
        wm.rigkit_hud_side = ""
        wm.rigkit_hud_x = wm.rigkit_hud_y = 0.0
        wm.rigkit_hud_scale = 1.0
        wm.rigkit_card_w = 0.0
        wm.rigkit_hud_show = True
        _keep_card_w(context)
        tag_redraw()
        return {'FINISHED'}


class RIGKIT_PT_sidebar(bpy.types.Panel):
    bl_label = "Mastery"
    bl_idname = "RIGKIT_PT_sidebar"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"

    def draw_header(self, context):
        from . import logo
        self.layout.label(text="", icon_value=logo.icon())

    def draw(self, context):
        wm = context.window_manager
        col = self.layout.column()
        col.prop(wm, "rigkit_hud_show", text="Show HUD")
        col.prop(wm, "rigkit_hud_scale", text="HUD Size", slider=True)
        pr = prefs()
        if pr is not None:
            col.label(text="HUD Colour")
            col.grid_flow(row_major=True, columns=2, even_columns=True, align=True).prop(pr, "hud_theme", expand=True)
        col.operator(RIGKIT_OT_hud_reset.bl_idname, icon='LOOP_BACK')
        sp = context.space_data
        if sp is not None and (not sp.show_gizmo or not sp.overlay.show_overlays):
            col.label(text="Turn on Overlays and Gizmos to see the HUD.", icon='INFO')


class RIGKIT_PT_credits(bpy.types.Panel):
    bl_label = "Credits"
    bl_idname = "RIGKIT_PT_credits"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_parent_id = "RIGKIT_PT_sidebar"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from . import credits
        credits.draw(self.layout)


CLASSES = (RIGKIT_GT_hud, RIGKIT_GGT_hud, RIGKIT_OT_hud_wheel, RIGKIT_OT_hud_reset, RIGKIT_PT_sidebar, RIGKIT_PT_credits)

PROPS = {
    "rigkit_hud_show": lambda: bpy.props.BoolProperty(name="Show HUD", default=True, update=_on_redraw),
    "rigkit_hud_scale": lambda: bpy.props.FloatProperty(name="HUD Size", default=1.0, min=0.5, max=2.0, update=_on_redraw),
    "rigkit_hud_x": lambda: bpy.props.FloatProperty(default=0.0, options={'SKIP_SAVE'}),
    "rigkit_hud_y": lambda: bpy.props.FloatProperty(default=0.0, options={'SKIP_SAVE'}),
    "rigkit_hud_side": lambda: bpy.props.StringProperty(default="", options={'SKIP_SAVE'}),   # "", "L" or "R"
    # how wide the cards are made by a corner, inside their padding; 0: as wide as they like
    "rigkit_card_w": lambda: bpy.props.FloatProperty(name="Card Width", default=0.0, min=0.0, options={'SKIP_SAVE'}, update=_on_redraw),
    "rigkit_tab": lambda: bpy.props.StringProperty(default="", update=_on_redraw),
}


def register():
    for name, make in PROPS.items():
        setattr(bpy.types.WindowManager, name, make())
    for c in CLASSES:
        bpy.utils.register_class(c)
    pr = prefs()
    apply_theme(pr.hud_theme if pr is not None else 'GRAY')
    _kept()
    _add_keymaps()


def _kept():
    """The card width and the dock's place from last time."""
    pr = prefs()
    if pr is not None:
        wm = bpy.context.window_manager
        wm.rigkit_card_w = pr.hud_card_w
        wm.rigkit_hud_x, wm.rigkit_hud_y = pr.hud_x, pr.hud_y
        wm.rigkit_hud_side = pr.hud_side if pr.hud_side in ("", "L", "R") else ""


def unregister():
    _remove_keymaps()
    remove_draw_handler()
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
    for name in PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    STATUS["fn"] = None
    _metrics.clear()
    if bpy.app.timers.is_registered(_anim_tick):
        bpy.app.timers.unregister(_anim_tick)
    _LEAN.clear()
    _GLIDE.clear()
    _LAST.clear()
    _ICONS.clear()
    _DRAGGED["region"] = _SIZING["region"] = 0
    _GPU.shader = _GPU.batch = None
    _GPU.failed = False
