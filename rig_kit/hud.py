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
from dataclasses import dataclass, field
from typing import NamedTuple

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

# ---------------------------------------------------------------- panels registered by feature modules

PANELS = []   # dicts: id, name, short, icon (strokes in a 24x24 box, y down), build(B, context), order, header


def add_panel(panel_id, name, short, icon, build, order=50, header=None, pages=None):
    """short: its name on the dock and the card. header: optional fn(context) -> {"on": bool, "action": action},
    a switch beside the card's title. pages: optional (key, opts, current() , action), the card's own pages, for a tool
    that shares its tile with others (its builder doesn't call Builder.pages then)."""
    remove_panel(panel_id)
    PANELS.append({"id": panel_id, "name": name, "short": short, "icon": icon, "build": build, "order": order,
                   "header": header, "pages": pages})
    PANELS.sort(key=lambda entry: entry["order"])


def remove_panel(panel_id):
    PANELS[:] = [entry for entry in PANELS if entry["id"] != panel_id]


def panel(panel_id):
    """The registered panel with this id, or None."""
    return next((entry for entry in PANELS if entry["id"] == panel_id), None)


# Tools for the same job share a tile: one tile a tool made 13 of them with Driver, more than fits a view at full size
# (zter, 2026-12-21). (tile id, its name, its tools as (panel id, page name)); every other tool is a tile of its own.
TILES = (("rig", "Rig", (("rig", "Controls"), ("bones", "Bones"), ("parent", "Parent"))),
         ("pose", "Pose", (("pose", "Pose"), ("pins", "Pins"), ("shelf", "Shelf"), ("hands", "Hands"), ("pivot", "Pivot"))),
         ("motion", "Motion", (("paths", "Paths"), ("onion", "Onion"), ("layers", "Layers"), ("limb_shake", "Shake"))),
         ("roblox", "Roblox", (("roblox", "Rig"), ("events", "Events"), ("check", "Check"))))
_TILE_OF = {tool: tile for tile, _short, tools in TILES for tool, _page in tools}


def tile_id(panel_id):
    """The tile a tool is on."""
    return _TILE_OF.get(panel_id, panel_id)


def tiles():
    """The dock's tiles in order: dicts id, short, icon, order, tools (the panels on it, in the order of its pages)."""
    found, shared = [], {tile: (short, tools) for tile, short, tools in TILES}
    for entry in PANELS:
        tile = tile_id(entry["id"])
        if any(other["id"] == tile for other in found):
            continue
        short, tools = shared.get(tile, (entry["short"], ((entry["id"], ""),)))
        on_it = [(panel(tool), page) for tool, page in tools if panel(tool) is not None]
        found.append({"id": tile, "short": short, "icon": on_it[0][0]["icon"], "order": on_it[0][0]["order"], "tools": on_it})
    return sorted(found, key=lambda tile: tile["order"])


def last_page(wm, tile):
    """The tool a tile opens: the one used last, else its first."""
    used = dict(part.split(":") for part in wm.rigkit_hud_pages.split(",") if ":" in part)
    ids = [entry["id"] for entry, _page in tile["tools"]]
    return used[tile["id"]] if used.get(tile["id"]) in ids else ids[0]


def _use_page(wm, panel_id):
    """Remember this tool as its tile's last one."""
    used = dict(part.split(":") for part in wm.rigkit_hud_pages.split(",") if ":" in part)
    if used.get(tile_id(panel_id)) != panel_id and tile_id(panel_id) in {tile for tile, _short, _tools in TILES}:
        used[tile_id(panel_id)] = panel_id
        wm.rigkit_hud_pages = ",".join("%s:%s" % pair for pair in used.items())


def _tile_pages(entry):
    """The page buttons of the tile this tool is on, as Builder.pages takes them; None for a tile with one tool."""
    tile = next((tile for tile in tiles() if tile["id"] == tile_id(entry["id"])), None)
    if tile is None or len(tile["tools"]) < 2:
        return None
    key, opts, own = tile["id"] + ":page", [], {}
    for tool, page in tile["tools"]:
        if tool["pages"] is None:
            opts.append((tool["id"], page))
            continue
        key, tool_opts, current, action = tool["pages"]
        opts += tool_opts
        own.update({value: (tool["id"], action) for value, _name in tool_opts})
        if tool is entry:
            shown = current()

    def go(value):
        wm = bpy.context.window_manager
        tool_id, action = own.get(value, (value, None))
        if action is not None:
            action(value)
        if wm.rigkit_tab != tool_id:
            wm.rigkit_tab = wm.rigkit_hud_pick = tool_id
            _use_page(wm, tool_id)
            _keep_card_w(bpy.context)
    return key, tuple(opts), shown if entry["pages"] is not None else entry["id"], go


# ---------------------------------------------------------------- look (sRGB, four colours to pick from)

def _hex(hex_code, alpha=1.0):
    """"#rrggbb" -> (r, g, b, alpha), 0..1."""
    hex_code = hex_code.lstrip("#")
    return (int(hex_code[0:2], 16) / 255.0, int(hex_code[2:4], 16) / 255.0, int(hex_code[4:6], 16) / 255.0, alpha)


def _mix(start, end, factor):
    """The colour factor (0..1) of the way from start to end."""
    return tuple(low + (high - low) * factor for low, high in zip(start, end))


_KEYS = ("bg", "well", "btn", "hot", "line", "text", "soft", "dim", "faint", "accent", "on", "sel")
THEMES = {
    'GRAY': ("Gray", "1d1e20 131415 323437 424448 404246 f7f7f8 d2d3d6 a0a2a7 707277 f1f1f3 17181a 505257"),
    'ORCHID': ("Orchid", "211a28 17121c 382d44 493b58 473a55 f8f1fd dacce5 aa98b8 7a6b87 d19af5 25093a 5a476c"),
    'YELLOW': ("Yellow", "201e18 151410 35322a 454135 433f34 fbf8ec ddd8c7 aca590 7a7463 f0c945 221b03 5b533b"),
    'RED': ("Red", "231a1a 181111 3a2b2b 4b3838 493737 fbf1ef dfcdca b49b98 826b69 c9665f 1d0504 614544"),
}
THEME_ITEMS = [(key, theme[0], "") for key, theme in THEMES.items()]
C = {}


def apply_theme(name='GRAY'):
    C.update(zip(_KEYS, (_hex(hex_code) for hex_code in THEMES.get(name, THEMES['GRAY'])[1].split())))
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
CARD_LIMIT = 756.0                            # a card wraps its blocks past this, unless a corner made it wider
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
    """The text's width in pixels at this size (remembered)."""
    key = (text, round(size, 2))
    width = _metrics.get(key)
    if width is None:
        font_size(size)
        width = blf.dimensions(_FONT, text)[0]
        if len(_metrics) > 4000:
            _metrics.clear()
        _metrics[key] = width
    return width


def cap_h(size):
    """The height of a capital letter at this size (remembered): what text is centred by."""
    key = ("\0cap", round(size, 2))
    height = _metrics.get(key)
    if height is None:
        font_size(size)
        height = blf.dimensions(_FONT, "H")[1]
        _metrics[key] = height
    return height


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
    """The text as lines no wider than max_w, broken between words."""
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
    """Pixels per HUD unit: Blender's interface scale times the HUD Size setting."""
    wm = context.window_manager
    try:
        ui_scale = context.preferences.system.ui_scale
    except Exception:
        ui_scale = 1.0
    return (ui_scale if ui_scale > 0.0 else 1.0) * max(0.5, min(2.5, getattr(wm, "rigkit_hud_scale", 1.0)))


_DRAGGED = {"region": 0}   # the view the dock is being dragged in: only that one redraws meanwhile, so it keeps up


def _tag_region(context):
    try:
        context.area.tag_redraw()
    except Exception:
        tag_redraw()


def tag_redraw():
    """Redraw every 3D view, or only the one the dock is dragged in."""
    dragged_region, found = _DRAGGED["region"], False
    for window in bpy.context.window_manager.windows:
        if window.screen is None:
            continue
        for area in window.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            if not dragged_region:
                area.tag_redraw()
                continue
            for region in area.regions:
                if region.as_pointer() == dragged_region:
                    region.tag_redraw()
                    found = True
    if dragged_region and not found:   # that view is gone
        _DRAGGED["region"] = 0


def _on_redraw(self, context):
    tag_redraw()


def _on_scale(self, context):
    """The size is kept in the preferences, so it is the same in every file and after an update."""
    preferences = prefs()
    if preferences is not None and abs(preferences.hud_scale - self.rigkit_hud_scale) > 1e-4:
        preferences.hud_scale = self.rigkit_hud_scale
        bpy.context.preferences.is_dirty = True
    tag_redraw()


# ---------------------------------------------------------------- layout

class Item:
    """One thing the HUD draws: its kind (which _d_ function draws it), its click key, its rect in region pixels
    and d, what its kind needs (text, on, icon…)."""
    __slots__ = ("kind", "key", "x", "y", "w", "h", "d")

    def __init__(self, kind, key, x, y, width, height, data):
        self.kind, self.key, self.x, self.y, self.w, self.h, self.d = kind, key, x, y, width, height, data


class Zone(NamedTuple):
    """Where a click goes to the item with this key."""
    key: str
    x: float
    y: float
    width: float
    height: float


class Layout:
    """Everything the HUD shows this frame, in region pixels (origin bottom-left), plus its click zones.
    s: its scale (pixels per unit); vw, vh: the view's size."""

    def __init__(self, scale, view_width, view_height):
        self.s, self.vw, self.vh = scale, view_width, view_height
        self.items, self.zones, self.boxes, self.actions = [], [], [], {}   # zones: Zone, boxes: (x, y, w, h)
        self.card = 1 << 30   # where the card's items start
        self.way = (0, 1)     # from the dock to its card: up, down, or sideways from a dock that stands
        self.dock = (0.0, 0.0, 0.0, 0.0)   # where the dock belongs (its item is elsewhere while it turns)

    @property
    def down(self):
        return self.way == (0, -1)

    def add(self, kind, key, x, y, width, height, action=None, **data):
        """A new Item; with a key (and not disabled) it also gets a click zone, and action runs on a click."""
        item = Item(kind, key, x, y, width, height, data)
        self.items.append(item)
        if key is not None and not data.get("disabled"):
            self.zones.append(Zone(key, x, y, width, height))
            if action is not None:
                self.actions[key] = action
        return item

    def item(self, key):
        return next((item for item in self.items if item.key == key), None)

    def hit(self, mouse_x, mouse_y):
        """(part, key) under the mouse: a zone, "bg" over a frame (swallowed), or None off the HUD."""
        for i in range(len(self.zones) - 1, -1, -1):
            zone = self.zones[i]
            if zone.x <= mouse_x < zone.x + zone.width and zone.y <= mouse_y < zone.y + zone.height:
                return i + 1, zone.key
        for x, y, width, height in self.boxes:
            if x <= mouse_x < x + width and y <= mouse_y < y + height:
                return 0, "bg"
        return None


@dataclass
class Block:
    """A block of a card: the items and zones it added (from first to end, not including end), its size."""
    first_item: int
    first_zone: int
    width: float
    end_item: int = 0
    end_zone: int = 0
    height: float = 0.0


class Builder:
    """A card's content: blocks side by side, each a title over rows. Widgets stack down the current block.
    Built around (0, 0); build_layout moves the blocks to their place once it knows their sizes."""

    def __init__(self, layout):
        self.layout, self.scale = layout, layout.s
        self.blocks = []       # Block
        self.current = None    # the Block being filled
        self.width = self.used = 0.0   # the current block's width, and how far down it is filled
        self.page = None       # (key, opts, current, action), drawn in the card's title row
        self.footer = []       # (text, colour) lines under the blocks
        self.max_w = None      # the widest a list may be, in a card made narrower by its corner
        self.fill = (0.0, 0.0)  # one tall column: (its width, how far the blocks have been drawn out to it, 0..1)

    # ---- structure
    def block(self, title="", w=200.0):
        """Start a new block w units wide (wider in a stretched column), with its title on top."""
        self.end()
        w = self._filled(w)
        self.width, self.used = w * self.scale, (LABEL_H - GAP) * self.scale
        self.current = Block(len(self.layout.items), len(self.layout.zones), self.width)
        if title:
            self.layout.add("label", None, 0.0, -17.0 * self.scale, self.width, 16.0 * self.scale, text=title)

    def _filled(self, width):
        """A block's width, drawn part of the way out to a tall column's width."""
        return width + max(0.0, self.fill[0] - width) * self.fill[1]

    def end(self):
        """Close the current block."""
        if self.current is not None:
            self.current.end_item, self.current.end_zone = len(self.layout.items), len(self.layout.zones)
            self.current.height = self.used
            self.blocks.append(self.current)
            self.current = None

    def pages(self, key, opts, current, action):
        self.page = (key, opts, current, action)

    def note(self, text, color="dim"):
        """A line across the bottom of the card, for something worth saying right now."""
        if text:
            self.footer.append((text, color))

    def _take(self, height):
        """The bottom y of the next widget, height pixels high."""
        if self.current is None:
            self.block("", 420.0)
        self.used += GAP * self.scale + height
        return -self.used

    # ---- widgets
    def text(self, text, color="dim"):
        scale = self.scale
        if self.current is None:
            self.block("", 420.0)
        lines = wrap(text, FS * scale, self.width)
        line_height = 19.0 * scale
        height = max(ROW * scale, len(lines) * line_height)
        top = self._take(height) + height - ((ROW * scale - line_height) * 0.5 if len(lines) == 1 else 0.0)
        for i, line in enumerate(lines):
            self.layout.add("text", None, 0.0, top - (i + 1) * line_height, self.width, line_height, text=line, color=color)

    def buttons(self, specs, cols=1):
        """specs: (key, label, action, {style/disabled}); a grid of cols."""
        scale = self.scale
        gap = GAP * scale
        button_width = (self.width - gap * (cols - 1)) / cols
        y = 0.0
        for i, (key, label, action, opts) in enumerate(specs):
            if i % cols == 0:
                y = self._take(ROW * scale)
            self.layout.add("button", key, (i % cols) * (button_width + gap), y, button_width, ROW * scale, action,
                            text=label, **opts)

    def pair(self, label, value):
        """A label and its value."""
        self.layout.add("pair", None, 0.0, self._take(ROW * self.scale), self.width, ROW * self.scale, text=label, value=value)

    def switch(self, key, label, on, action):
        """A row: label on the left, an on/off switch on the right. The whole row clicks."""
        self.layout.add("switch", key, 0.0, self._take(ROW * self.scale), self.width, ROW * self.scale, action, on=on, text=label)

    def segmented(self, key, opts, current, action):
        """One of several: opts (value, label); action(value) picks one, or action is {value: action}.
        Items keyed key:value."""
        segments(self.layout, key, opts, current, action, 0.0, self._take(ROW * self.scale), self.width)

    def steppers(self, specs):
        """Side by side number boxes with - and +: specs (key, label, value, action(step)[, label colour name]).
        Shift steps 5. Dragging the box sideways steps it too, one step every STEPPER_PX pixels (Interaction.press)."""
        scale = self.scale
        box_height, gap, arrow_width = ROW * scale, GAP * scale, 28.0 * scale
        box_width = (self.width - gap * (len(specs) - 1)) / max(1, len(specs))
        y = self._take(box_height)
        for i, spec in enumerate(specs):
            key, label, value, action = spec[:4]
            x = i * (box_width + gap)
            self.layout.add("stepper", f"{key}:drag", x, y, box_width, box_height, text=label, value=str(value),
                            arrow=arrow_width, tint=spec[4] if len(spec) > 4 else "dim", slide=action)
            self.layout.add("step", f"{key}:-", x, y, arrow_width, box_height,
                            (lambda run=action: run(-5 if MODS["shift"] else -1)), plus=False)
            self.layout.add("step", f"{key}:+", x + box_width - arrow_width, y, arrow_width, box_height,
                            (lambda run=action: run(5 if MODS["shift"] else 1)), plus=True)

    def tiles(self, specs, w=82.0):
        """Tall picture buttons: specs (key, label, picture strokes in a 44x46 box, action, on)."""
        scale = self.scale
        y = self._take(TALL * scale)
        for i, (key, label, picture, action, on) in enumerate(specs):
            self.layout.add("tile", key, i * (w + GAP) * scale, y, w * scale, TALL * scale, action, text=label,
                            pic=picture, on=on)

    def figure(self, limbs):
        """A little R6 body, 96 wide, whose parts click: limbs {tag: (key, action, on)} for L_arm, R_arm, L_leg, R_leg, head, torso."""
        factor = TALL * self.scale / 82.0   # FIGURE units -> pixels
        bottom = self._take(TALL * self.scale)
        for tag, x, y, width, height, corner in FIGURE:
            key, action, on = limbs.get(tag, (None, None, False))
            self.layout.add("limb", key, x * factor, bottom + (82.0 - y - height) * factor, width * factor,
                            height * factor, action, on=on, r=corner * factor, text=tag[0] if key and tag[1] == "_" else "")

    def picture(self, path, empty=""):
        """An image file, as tall as the block; empty is said when there is none."""
        height = TALL * self.scale
        self.layout.add("picture", None, 0.0, self._take(height), self.width, height, path=path, text=empty)

    def pictures(self, title, key, items, offset, scroll_action, empty="", w=92.0, cols=4):
        """A block of its own: a row of pictures to click, as tall as a block, with their names. items: dicts text, path,
        on, pick (action), disabled. Scrolls by offset, a picture at a time."""
        scale = self.scale
        if self.max_w is not None:
            cols = max(1, min(cols, int((self.max_w - 26.0 + GAP) // (w + GAP))))
        count = len(items)
        scrolls = count > cols
        offset = max(0, min(offset, count - cols)) if scrolls else 0
        shown = max(1, min(cols, count))
        self.block(title, max(200.0, shown * w + (shown - 1) * GAP + (26.0 if scrolls else 0.0)) if count else 200.0)
        if not count:
            self.text(empty)
            return
        bottom, height = self._take(TALL * scale), TALL * scale
        for i, item in enumerate(items[offset:offset + cols]):
            self.layout.add("thumb", f"{key}:pic:{offset + i}", i * (w + GAP) * scale, bottom, w * scale, height, item.get("pick"),
                            text=item["text"], path=item["path"], on=item.get("on", False), disabled=item.get("disabled", False))
        if scrolls:
            x, row_height = self.width - 18.0 * scale, ROW * scale
            for name, step, y in (("up", -1, bottom + height - row_height), ("down", 1, bottom)):
                at_end = offset <= 0 if step < 0 else offset + cols >= count
                self.layout.add("scroll", f"{key}:{name}", x, y, 18.0 * scale, row_height,
                                None if at_end else (lambda step=step: scroll_action(max(-offset, step))), up=step < 0, disabled=at_end)

    def curve(self, curve, keys, now, rows=2, empty="", edit=None, key=None, lines=(), levels=(0.0, 0.5, 1.0)):
        """A drawn F-curve: curve points are (x, y) in 0..1, keys (x, y, is the current frame), now the playhead's x.
        edit: an object that takes the mouse on the graph (see keys.KeyGraph), key: its zone's name.
        lines: more lines under the curve, (points, a colour's name, width); levels: where the level lines are."""
        height = (rows * ROW + (rows - 1) * GAP) * self.scale
        live = edit is not None and bool(curve)
        self.layout.add("curve", key if live else None, 0.0, self._take(height), self.width, height, curve=curve,
                        keys=keys, now=now, text=empty, edit=edit if live else None, lines=lines, levels=levels)

    def listing(self, title, key, rows, w, offset, scroll_action, empty="", cols=2):
        """A block of its own: up to cols columns of three rows. rows: dicts text, note (at the right), on, muted, dot (a
        colour's name),
        pick (action), eye (bool or None), eye_action. Scrolls by offset (rows), a column at a time."""
        scale = self.scale
        if self.max_w is not None and cols > 1 and len(rows) > 3 and cols * w + (cols - 1) * GAP + 26.0 > self.max_w:
            cols = 1
        row_count, room = len(rows), 3 * cols
        used_cols = min(cols, max(1, -(-row_count // 3)))
        scrolls = row_count > room
        offset = max(0, min(offset, -(-(row_count - room) // 3) * 3)) if scrolls else 0
        bar = 26.0 if scrolls else 0.0   # the scroll arrows' room
        if used_cols == 1 and rows:
            w = max(w, self._filled(w + bar) - bar)
        self.block(title, used_cols * w + (used_cols - 1) * GAP + bar)
        if not rows:
            self.text(empty)
            return
        layout = self.layout
        col_width, row_height, gap, eye_width = w * scale, ROW * scale, GAP * scale, 30.0 * scale
        bottom = self._take(TALL * scale)
        for shown_index, row in enumerate(rows[offset:offset + room]):
            x = (shown_index // 3) * (col_width + gap)
            y = bottom + (2 - shown_index % 3) * (row_height + gap)
            has_eye = row.get("eye") is not None
            layout.add("row", f"{key}:row:{offset + shown_index}", x, y, col_width - (eye_width if has_eye else 0.0),
                       row_height, row.get("pick"), text=row["text"], note=row.get("note", ""), on=row.get("on", False),
                       muted=row.get("muted", False), eye=has_eye, dot=row.get("dot"))
            if has_eye:
                layout.add("eye", f"{key}:eye:{offset + shown_index}", x + col_width - eye_width, y, eye_width,
                           row_height, row.get("eye_action"), shown=row["eye"])
        if scrolls:
            x = self.width - 18.0 * scale
            for name, step, y in (("up", -3, bottom + TALL * scale - row_height), ("down", 3, bottom)):
                at_end = offset <= 0 if step < 0 else offset + room >= row_count
                layout.add("scroll", f"{key}:{name}", x, y, 18.0 * scale, row_height,
                           None if at_end else (lambda step=step: scroll_action(step)), up=step < 0, disabled=at_end)


def plain(name):
    """A bone's name without Mastery's own prefix for its controls."""
    return name.removeprefix("CTRL-")


def segments(layout, key, opts, current, action, x, y, width):
    """The boxes of a segmented control, each as wide as its text needs."""
    scale = layout.s
    layout.add("seg_bg", None, x, y, width, ROW * scale)
    inset = 3.0 * scale
    widths = [text_w(label, FS * scale) for _, label in opts]
    spare = (width - 2.0 * inset - sum(widths)) / max(1, len(opts))
    left = x + inset
    for (value, label), text_width in zip(opts, widths):
        layout.add("seg", f"{key}:{value}", left, y + inset, text_width + spare, ROW * scale - 2.0 * inset,
                   action[value] if isinstance(action, dict) else (lambda value=value: action(value)), text=label,
                   on=value == current)
        left += text_width + spare


def segments_w(opts, scale):
    """How wide a segmented control with these options likes to be."""
    return sum(text_w(label, FS * scale) + 24.0 * scale for _, label in opts) + 6.0 * scale


# x, y, w, h, corner in a 74x82 box, y down
FIGURE = (("head", 29, 1, 16, 15, 4), ("torso", 22, 18, 30, 31, 2), ("L_arm", 5, 18, 15, 31, 2),
          ("R_arm", 54, 18, 15, 31, 2), ("L_leg", 22, 51, 14, 30, 2), ("R_leg", 38, 51, 14, 30, 2))


# ---------------------------------------------------------------- where the HUD may sit

def visible_rect(area, region):
    """(left, bottom, right, top) of the region not covered by overlapping toolbar / sidebar / headers."""
    left, bottom, right, top = 0.0, 0.0, float(region.width), float(region.height)
    if area is None:
        return left, bottom, right, top
    region_x0, region_y0 = region.x, region.y
    region_x1, region_y1 = region_x0 + region.width, region_y0 + region.height
    for other in area.regions:
        if other.type == 'WINDOW' or other.width <= 1 or other.height <= 1:
            continue
        overlap_x0, overlap_y0 = max(region_x0, other.x), max(region_y0, other.y)
        overlap_x1, overlap_y1 = min(region_x1, other.x + other.width), min(region_y1, other.y + other.height)
        if overlap_x1 <= overlap_x0 or overlap_y1 <= overlap_y0:
            continue
        if other.type in {'HEADER', 'TOOL_HEADER'} or other.alignment == 'TOP':
            if overlap_y0 - region_y0 > region.height * 0.5:
                top = min(top, overlap_y0 - region_y0)
            else:
                bottom = max(bottom, overlap_y1 - region_y0)
        elif other.alignment == 'BOTTOM' or other.type == 'ASSET_SHELF':
            bottom = max(bottom, overlap_y1 - region_y0)
        elif other.type == 'TOOLS' or other.alignment == 'LEFT':
            left = max(left, overlap_x1 - region_x0)
        elif other.type == 'UI' or other.alignment == 'RIGHT':
            right = min(right, overlap_x0 - region_x0)
    return left, bottom, right, top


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


class _Motion(NamedTuple):
    """One value on a spring: where it belongs, what was left of the way and its speed at the time start."""
    target: float
    offset: float
    velocity: float
    start: float


_LEAN = {}   # region pointer -> _Motion of the side the open tile leaves the dock on (1 up / right, -1 down / left)


_GLIDE = {}   # region pointer -> {"sig": what the card shows, name: _Motion of where that part of the card is}
_SIZING = {"region": 0}   # the view whose card is held by a corner: its width keeps to the mouse


def _glide(state, name, target, held=False):
    """Where a part of the card is drawn on its way to `target`; held: it is there at once."""
    if state is None:
        return target
    now, motion = time.perf_counter(), state.get(name)
    if motion is None or held:
        state[name] = _Motion(target, 0.0, 0.0, -1e9)
        return target
    offset, velocity = _spring(motion.offset, motion.velocity, now - motion.start)
    if abs(motion.target - target) > 0.001:
        offset += motion.target - target
        state[name] = _Motion(target, offset, velocity, now)
        _animate(STILL)
    return target + offset


def _eased(start, length):
    """Fast at first, slowing softly to a stop."""
    progress = max(0.0, min(1.0, (time.perf_counter() - start) / length))
    return 1.0 - (1.0 - progress) ** 4


def _anim(what="start"):
    """0..1, eased: how far in the open tool's tile ("start") or card ("card") is."""
    return _eased(_ANIM[what], CARD_TIME if what == "card" else ANIM_TIME)


def _spring(offset, velocity, seconds):
    """A critically damped spring after `seconds`: what is left of the way, and its speed."""
    if seconds >= STILL:
        return 0.0, 0.0
    carry, decay = velocity + SPRING * offset, math.exp(-SPRING * max(seconds, 0.0))
    return (offset + carry * seconds) * decay, (velocity - SPRING * carry * seconds) * decay


def _ptr(thing):
    """A Blender struct's pointer, the key per region; 0 for None."""
    return thing.as_pointer() if hasattr(thing, "as_pointer") else 0


def _anim_tick():
    tag_redraw()
    return 0.007 if time.perf_counter() < _ANIM["until"] else None   # the screen's own rate is the limit


def _animate(seconds):
    """Keep redrawing for this long."""
    if not MOVES:
        return
    _ANIM["until"] = max(_ANIM["until"], time.perf_counter() + seconds)
    if not bpy.app.timers.is_registered(_anim_tick):
        bpy.app.timers.register(_anim_tick, first_interval=0.0)


FOLD_SLOT = 30.0   # the fold / unfold tile at the dock's end, along it
LOGO_SLOT = 56.0   # …folded, the logo is the whole dock: this long (SLOT_H square, its gaps)


def _fold_slot():
    """How long the fold tile's place is now: the arrow's, growing to the logo's as the dock folds."""
    return FOLD_SLOT + folded_by() * (LOGO_SLOT - FOLD_SLOT)
FOLD_ICON = [[(9, 5), (16, 12), (9, 19)]]     # folded: one arrow along it, opens it out
UNFOLD_ICON = [[(15, 5), (8, 12), (15, 19)]]   # open: the arrow back, folds it up
_FOLD = {"target": 0.0, "off": 0.0, "vel": 0.0, "start": -1e9}   # how folded the dock is, on the dock's spring
_PEEK = {"on": False}   # opened out from folded by its arrow: a click on the background folds it again


def folded_by():
    """0 open .. 1 folded to one tool, on its way there."""
    offset = _spring(_FOLD["off"], _FOLD["vel"], time.perf_counter() - _FOLD["start"])[0]
    return max(0.0, min(1.0, _FOLD["target"] + offset))


def fold(context, folded):
    """Fold the dock down to the Mastery logo (its tool closes), or open it out again: it glides there."""
    wm, now = context.window_manager, time.perf_counter()
    offset, velocity = _spring(_FOLD["off"], _FOLD["vel"], now - _FOLD["start"])
    target = 1.0 if folded else 0.0
    if MOVES:
        _FOLD.update(off=_FOLD["target"] + offset - target, vel=velocity, start=now, target=target)
        _animate(STILL)
    else:
        _FOLD.update(off=0.0, vel=0.0, start=-1e9, target=target)
    if folded and wm.rigkit_tab:
        _set_tab(wm, wm.rigkit_tab)
    wm.rigkit_hud_folded = folded
    _PEEK["on"] = False
    _keep_card_w(context)
    tag_redraw()


def _click_tile(wm, tile):
    """A tile of the dock: close its tool, or open the one used last on it."""
    is_open = wm.rigkit_tab and tile_id(wm.rigkit_tab) == tile["id"]
    _open_tab(wm, wm.rigkit_tab if is_open else last_page(wm, tile))


def _open_tab(wm, panel_id):
    """A tool's tile: on a folded dock it also opens the dock out, until a click on the background."""
    if wm.rigkit_hud_folded:
        peek(bpy.context)
        if wm.rigkit_tab == panel_id:
            return
    _set_tab(wm, panel_id)


def peek(context):
    """The logo on a folded dock: open it out, with the tool that was open before it folded, until a click on the
    background folds it again."""
    wm = context.window_manager
    fold(context, False)
    _PEEK["on"] = True
    if not wm.rigkit_tab and panel(wm.rigkit_hud_pick) is not None:
        _set_tab(wm, wm.rigkit_hud_pick)


def summon(context, panel_id):
    """A tool's shortcut: open it, from a folded dock too, or close it again (and fold the dock it opened out)."""
    wm = context.window_manager
    if wm.rigkit_tab != panel_id:
        _open_tab(wm, panel_id)
    elif _PEEK["on"]:
        fold(context, True)
    else:
        _set_tab(wm, panel_id)
    tag_redraw()


def shown_tool(wm):
    """The one tool a folded dock shows: the open one, else the one last used or scrolled to."""
    for panel_id in (wm.rigkit_tab, wm.rigkit_hud_pick):
        if panel(panel_id) is not None:
            return panel_id
    return PANELS[0]["id"] if PANELS else ""


def _slots(wm):
    """[(panel, how much of its place it takes: 1, or less while it folds away)], and how much of each split is left."""
    left = 1.0 - folded_by()   # folded, the dock is the logo alone: every tool goes
    return [(tile, left) for tile in tiles()], left


def scroll_tool(context, way):
    """The wheel over a folded dock: the next or previous tool (opened, if one is open)."""
    wm = context.window_manager
    ids = [entry["id"] for entry in PANELS]
    if not ids:
        return
    now = shown_tool(wm)
    pick = ids[(ids.index(now) + way) % len(ids)] if now in ids else ids[0]
    wm.rigkit_hud_pick = pick
    if wm.rigkit_tab:
        _set_tab(wm, pick)
    _keep_card_w(context)
    tag_redraw()


def _set_tab(wm, panel_id):
    """Open this tool, or close it if it is open."""
    wm.rigkit_tab = "" if wm.rigkit_tab == panel_id else panel_id
    if wm.rigkit_tab:
        wm.rigkit_hud_pick = panel_id   # a folded dock shows the tool last used
        _use_page(wm, panel_id)
    if MOVES:
        now = time.perf_counter()
        _ANIM["start"] = _ANIM["card"] = now
        _ANIM["close"] = now if not wm.rigkit_tab else -1.0
        _ANIM["was"] = "tab:" + tile_id(panel_id) if not wm.rigkit_tab else None
        _LEAN.clear()
        _animate(CARD_TIME)


def _swing_time(region):
    """Seconds since the dock began to swing in this region; None when it is still there."""
    if _SWING["region"] != _ptr(region):
        return None
    seconds = time.perf_counter() - _SWING["start"]
    return seconds if seconds < STILL else None


def _lean(region, way):
    """The side the open tile leaves the dock on, moving over when that changes (its card then comes in again)."""
    if not MOVES:
        return way
    now, motion = time.perf_counter(), _LEAN.get(_ptr(region))
    if motion is None:
        _LEAN[_ptr(region)] = _Motion(way, 0.0, 0.0, -1e9)
        return way
    offset, velocity = _spring(motion.offset, motion.velocity, now - motion.start)
    if motion.target != way:
        offset += motion.target - way
        _LEAN[_ptr(region)] = _Motion(way, offset, velocity, now)
        if _swing_time(region) is None:
            _ANIM["card"] = now
        _animate(STILL)
    return way + offset


def _axes(turn):
    """The directions along the dock (first tool to last) and across it (to its card): turn 0 lies, 1 stands."""
    cos_turn, sin_turn = math.cos(turn * math.pi * 0.5), math.sin(turn * math.pi * 0.5)
    return (cos_turn, -sin_turn), (sin_turn, cos_turn)


def _at(turn, scale, local):
    """A point given along / across the dock (unscaled), in pixels from its middle, for a dock turned this far."""
    (along_x, along_y), (across_x, across_y) = _axes(turn)
    return (scale * (local[0] * along_x + local[1] * across_x),
            scale * (local[0] * along_y + local[1] * across_y))


class _Place:
    """Where the dock belongs in a region: rect (the visible part), s (the HUD's scale), k (the dock's own, smaller
    in a small view), long (its length, unscaled), starts (tools that begin a group), turn, x, y, w, h."""

    def __init__(self, context, area, region):
        wm = context.window_manager
        scale = self.s = hud_scale(context)
        left, bottom, right, top = self.rect = visible_rect(area, region)
        margin, side = 4.0 * scale, wm.rigkit_hud_side
        self.slots, self.split_left = _slots(wm)   # folding: the tools going away take less of the dock
        on_dock = [tile for tile, _weight in self.slots]
        starts = {next((tile["id"] for tile in on_dock if tile["order"] >= order), None) for order in GROUPS}
        self.starts = {tile["id"] for tile in on_dock[1:] if tile["id"] in starts}
        length = self.long = 20.0 + sum(weight * (SLOT + SLOT_GAP) for _entry, weight in self.slots) \
            + len(self.starts) * SPLIT * self.split_left + _fold_slot()
        along, across = (top - bottom, right - left) if side else (right - left, top - bottom)
        dock_scale = self.k = scale * max(0.3, min(1.0, (along - 2.0 * margin) / (length * scale),
                                                   (across - 2.0 * margin) / ((DOCK_H + RISE) * scale)))
        # (0, 0) is the middle of the edge it belongs to; kept inside the visible part, smaller when that is small
        if side:
            dock_width, dock_height = DOCK_H * dock_scale, length * dock_scale
            from_edge = (REST + wm.rigkit_hud_x) * scale
            x = max(left + margin, min(left + from_edge if side == 'L' else right - from_edge - dock_width,
                                       right - margin - dock_width))
            y = max(bottom + margin, min((bottom + top - dock_height) * 0.5 + wm.rigkit_hud_y * scale,
                                         top - margin - dock_height))
        else:
            dock_width, dock_height = length * dock_scale, DOCK_H * dock_scale
            x = max(left + margin, min((left + right - dock_width) * 0.5 + wm.rigkit_hud_x * scale,
                                       right - margin - dock_width))
            y = max(bottom + margin, min(bottom + (REST + wm.rigkit_hud_y) * scale, top - margin - dock_height))
        self.turn, self.x, self.y, self.w, self.h = 1.0 if side else 0.0, x, y, dock_width, dock_height

    @property
    def dock(self):
        return self.x, self.y, self.w, self.h

    def pose(self, region):
        """(turn, scale, middle x, y) as it is drawn now: its place, or on the way there."""
        middle_x, middle_y = self.x + self.w * 0.5, self.y + self.h * 0.5
        seconds = _swing_time(region)
        if seconds is None:
            return self.turn, self.k, middle_x, middle_y
        turn_left, scale_left, x_left, y_left = (_spring(offset, velocity, seconds)[0]
                                                 for offset, velocity in zip(_SWING["off"], _SWING["vel"]))
        held_x, held_y = _at(self.turn, self.k, _SWING["hold"])
        turn, scale = self.turn + turn_left, self.k + scale_left
        held_now_x, held_now_y = _at(turn, scale, _SWING["hold"])
        middle_x, middle_y = middle_x + held_x + x_left - held_now_x, middle_y + held_y + y_left - held_now_y
        (along_x, along_y), (across_x, across_y) = _axes(turn)   # no end of it leaves the view on the way
        left, bottom, right, top = self.rect
        half_width = (abs(along_x) * self.long + abs(across_x) * DOCK_H) * scale * 0.5 + 4.0 * self.s
        half_height = (abs(along_y) * self.long + abs(across_y) * DOCK_H) * scale * 0.5 + 4.0 * self.s
        middle_x = max(left + half_width, min(middle_x, right - half_width)) if right - left > 2.0 * half_width \
            else (left + right) * 0.5
        middle_y = max(bottom + half_height, min(middle_y, top - half_height)) if top - bottom > 2.0 * half_height \
            else (bottom + top) * 0.5
        return turn, scale, middle_x, middle_y


def _swing(context, change, hold=(0.0, 0.0)):
    """Run change(), which gives the dock another place, and have it swing there from where it is drawn now.
    hold: the spot on it that keeps to the mouse, from its middle (along it, across it; unscaled)."""
    if not MOVES:
        change()
        return
    region, now = context.region, time.perf_counter()
    turn, scale, middle_x, middle_y = _Place(context, context.area, region).pose(region)
    seconds = _swing_time(region)
    velocity = (0.0,) * 4 if seconds is None else tuple(
        _spring(part_offset, part_velocity, seconds)[1] for part_offset, part_velocity in zip(_SWING["off"], _SWING["vel"]))
    change()
    target = _Place(context, context.area, region)
    (held_x, held_y), (target_held_x, target_held_y) = _at(turn, scale, hold), _at(target.turn, target.k, hold)
    offset = (turn - target.turn, scale - target.k,
              middle_x + held_x - (target.x + target.w * 0.5 + target_held_x),
              middle_y + held_y - (target.y + target.h * 0.5 + target_held_y))
    _SWING.update(region=_ptr(region), start=now, hold=hold, off=offset, vel=velocity)
    if turn != target.turn:
        _ANIM["card"] = now + SWUNG
    _animate(max(STILL, SWUNG + CARD_TIME))


def _is_on(tile, context):
    """Whether something of this tile's tools shows in the view: its switch may be on a page you don't see."""
    try:
        return any(tool["header"] is not None and tool["header"](context)["on"] for tool, _page in tile["tools"])
    except Exception:
        return False


class Card(NamedTuple):
    """The open tool's card, built around its top-left corner: its size and the items and zones it added."""
    width: float
    height: float
    items: list
    zones: list


def build_layout(context, area=None, region=None):
    """The HUD for this region: the dock, then the open tool's card built by its feature module."""
    wm = context.window_manager
    area = area if area is not None else context.area
    region = region if region is not None else context.region
    place = _Place(context, area, region)
    scale, dock_scale, side, starts = place.s, place.k, wm.rigkit_hud_side, place.starts
    layout = Layout(scale, region.width, region.height)
    left, bottom, right, top = place.rect
    margin = 4.0 * scale
    x, y, dock_width, dock_height = layout.dock = place.dock
    layout.add("dock", "move", x, y, dock_width, dock_height, r=R_DOCK * dock_scale)

    swing_seconds = _swing_time(region)
    swinging = swing_seconds is not None and abs(_SWING["off"][0]) > 0.0 and swing_seconds < SWUNG
    card_gap, card_room = CARD_GAP * scale, right - left - 2.0 * margin
    if side:   # its card opens beside it, into the view; a view too narrow for that has it over the dock
        layout.way = (1, 0) if side == 'L' else (-1, 0)
        beside = (right - margin - (x + dock_width) if side == 'L' else x - left - margin) - card_gap
        card_room = max(beside, min(card_room, 420.0 * scale))
    open_panel = panel(wm.rigkit_tab)
    up_room, down_room = top - (y + dock_height), y - bottom
    max_card_height = (top - bottom if side else max(up_room, down_room) - card_gap) - 2.0 * margin
    card = _build_card(layout, open_panel, context, card_room, max_card_height, _ptr(region)) \
        if open_panel is not None and not swinging else None   # none while the dock turns
    if not side:   # upward, unless there is no room there and more below
        needed = card.height + card_gap if card is not None else 0.0
        lean_motion = _LEAN.get(_ptr(region))
        if lean_motion is not None and lean_motion.target < 0:
            needed += 24.0 * scale   # once below it stays there a little longer: no flipping back and forth on the line
        if open_panel is not None and up_room < max(260.0 * scale, needed) and down_room > up_room:
            layout.way = (0, -1)

    first_dock_item, along, open_middle = len(layout.items), 10.0 * dock_scale, 0.0   # along: from its left or its top
    for entry, weight in place.slots:
        if entry["id"] in starts:
            split = place.split_left
            if split > 0.01:
                middle = along + (SPLIT - SLOT_GAP) * 0.5 * split * dock_scale
                if side:
                    layout.add("split", None, x + 16.0 * dock_scale, y + dock_height - middle, 30.0 * dock_scale, 1.0, fade=split)
                else:
                    layout.add("split", None, x + middle, y + 16.0 * dock_scale, 1.0, 30.0 * dock_scale, fade=split)
            along += SPLIT * split * dock_scale
        if weight < 0.01:   # folded away
            continue
        is_open = wm.rigkit_tab != "" and tile_id(wm.rigkit_tab) == entry["id"]
        if is_open:
            tile_along, tile_across, tile_out = OPEN_W * dock_scale, OPEN_H * dock_scale, (8.0 + RISE) * dock_scale
        else:
            tile_along, tile_across, tile_out = SLOT * dock_scale, SLOT_H * dock_scale, 8.0 * dock_scale
        shrink = 0.4 + 0.6 * weight   # a tile folding away shrinks as it slides in under its neighbour
        tile_along, tile_across, tile_out = tile_along * shrink, tile_across * shrink, tile_out + (1.0 - shrink) * SLOT_H * 0.5 * dock_scale
        middle = along + SLOT * 0.5 * weight * dock_scale
        if side:
            tile_width, tile_height = tile_across, tile_along
            tile_y = y + dock_height - middle - tile_along * 0.5
            tile_x = x + tile_out if side == 'L' else x + dock_width - tile_out - tile_width
        else:
            tile_width, tile_height, tile_x = tile_along, tile_across, x + middle - tile_along * 0.5
            tile_y = y + dock_height - tile_out - tile_height if layout.down else y + tile_out
        if is_open:
            open_middle = y + dock_height - middle if side else x + middle
        layout.add("tab", "tab:" + entry["id"] if weight > 0.5 else None, tile_x, tile_y, tile_width, tile_height,
                   (lambda tile=entry: _click_tile(wm, tile)), dot=entry["id"] == "motion" and _is_on(entry, context),
                   on=is_open, icon=entry["icon"], text=entry["short"] if weight > 0.95 else "", k=dock_scale * shrink, fade=weight, shrink=shrink)
        along += (SLOT + SLOT_GAP) * weight * dock_scale
    is_folded = wm.rigkit_hud_folded   # the end of the dock: fold it up / open it out; folded, the logo is all of it
    fold_along, fold_across = (_fold_slot() - 4.0) * dock_scale, SLOT_H * dock_scale
    middle = along + (_fold_slot() - 4.0) * 0.5 * dock_scale
    layout.items[0].d["fade"] = 1.0 - folded_by()   # the dock's own plate goes: only the logo is left
    if side:
        fold_x = x + 8.0 * dock_scale if side == 'L' else x + dock_width - 8.0 * dock_scale - fold_across
        fold_box = (fold_x, y + dock_height - middle - fold_along * 0.5, fold_across, fold_along)
    else:
        fold_box = (x + middle - fold_along * 0.5,
                    y + dock_height - 8.0 * dock_scale - fold_across if layout.down else y + 8.0 * dock_scale, fold_along, fold_across)
    layout.add("fold", "fold", *fold_box, (lambda: peek(bpy.context) if is_folded else fold(bpy.context, True)),
               icon=UNFOLD_ICON if not is_folded else FOLD_ICON, k=dock_scale, side=side, logo=is_folded)
    # what folds away goes under what stays: drawn first
    layout.items[first_dock_item:] = sorted(layout.items[first_dock_item:], key=lambda item: item.d.get("fade", 1.0))
    # the open tile overlaps its neighbours by a pixel: it wins the click there
    layout.zones.sort(key=lambda zone: zone.key == "tab:" + tile_id(wm.rigkit_tab))
    way = layout.way[0] + layout.way[1]
    lean = _lean(region, way)
    card_lag = (0.0, 0.0)   # how far the dock still is from its place: its card comes along
    if swing_seconds is not None or lean != way:   # drawn on the way there; the clicks already go to its place
        pose = place.pose(region)
        card_lag = (pose[2] - x - dock_width * 0.5, pose[3] - y - dock_height * 0.5)
        _carry(layout.items[:1] + layout.items[first_dock_item:], place, pose, lean * way)
    if card is None:
        return layout
    # the dock's items were added after the card's: draw them first
    dock_items = layout.items[first_dock_item:]
    del layout.items[first_dock_item:]
    layout.items[1:1] = dock_items
    layout.card = 1 + len(dock_items)

    card_width, card_height = card.width, card.height
    if side:
        card_x = x + dock_width + card_gap if side == 'L' else x - card_gap - card_width
        card_y = open_middle - card_height * 0.5   # beside its tool: the dock is longer than most cards are high
    else:
        card_x = x + (dock_width - card_width) * 0.5
        card_y = y - card_gap - card_height if layout.down else y + dock_height + card_gap
    card_x = max(left + margin, min(card_x, right - margin - card_width))
    card_y = max(bottom + margin, min(card_y, top - margin - card_height))
    for item in card.items:
        item.x += card_x
        item.y += card_y + card_height
    card_zones = {id(zone) for zone in card.zones}
    layout.zones = [zone._replace(x=zone.x + card_x, y=zone.y + card_y + card_height) if id(zone) in card_zones else zone
                    for zone in layout.zones]
    layout.boxes.append((card_x, card_y, card_width, card_height))
    notch, notch_half = card.items[0], 10.0 * scale
    if side:
        notch.x = (card_x if side == 'L' else card_x + card_width) - notch_half
        notch.y = max(card_y + 14.0 * scale, min(open_middle - notch_half, card_y + card_height - 34.0 * scale))
    else:
        notch.x = max(card_x + 14.0 * scale, min(open_middle - notch_half, card_x + card_width - 34.0 * scale))
        notch.y = (card_y + card_height if layout.down else card_y) - notch_half
    for item in card.items:
        item.x += card_lag[0]
        item.y += card_lag[1]
    return layout


def _carry(items, place, pose, lean):
    """Move the dock's items from its place to where it is drawn: one stiff piece, turned. Each then has its size as
    if the dock lay (w along it, h across it) and d["turn"], the directions of those. lean: 1 = the open tile is out
    on its side, -1 on the other."""
    turn, scale, middle_x, middle_y = pose
    axes, grow = _axes(turn), scale / place.k
    (along_x, along_y), (across_x, across_y) = _axes(place.turn)
    place_middle_x, place_middle_y = place.x + place.w * 0.5, place.y + place.h * 0.5
    for item in items:
        local_x = (item.x + item.w * 0.5 - place_middle_x) / place.k
        local_y = (item.y + item.h * 0.5 - place_middle_y) / place.k
        offset_x, offset_y = _at(turn, scale, (local_x * along_x + local_y * along_y,
                                               (local_x * across_x + local_y * across_y) * lean))
        along_size, across_size = (item.h, item.w) if place.turn else (item.w, item.h)
        item.w, item.h = along_size * grow if item.kind != "split" else along_size, across_size * grow
        item.x, item.y = middle_x + offset_x - item.w * 0.5, middle_y + offset_y - item.h * 0.5
        item.d["turn"] = axes


def _flow(blocks, inner, scale):
    """The blocks on lines no wider than inner: [(blocks, their width)], and how high they are together."""
    lines, line, line_width = [], [], 0.0
    for block in blocks:
        if line and line_width + BLOCK_GAP * scale + block.width > inner + 0.5:
            lines.append((line, line_width))
            line, line_width = [], 0.0
        line_width += block.width + (BLOCK_GAP * scale if line else 0.0)
        line.append(block)
    if line:
        lines.append((line, line_width))
    height = sum(max(block.height for block in line) for line, _ in lines) + 14.0 * scale * max(0, len(lines) - 1)
    return lines, height


def _build_card(layout, entry, context, room, tall, key):
    """The open tool's card around (0, 0) = its top-left corner. Blocks that don't fit in room, or in the width it was
    given by a corner, go on the next line. tall: how high it may get that way. key: the region, for what glides.
    -> Card"""
    scale, wm = layout.s, context.window_manager
    inner, is_sizing = room - 2.0 * PAD_X * scale, _SIZING["region"] == key and key != 0
    set_width = wm.rigkit_card_w * scale
    first_item, first_zone = len(layout.items), len(layout.zones)
    layout.add("notch", None, 0.0, 0.0, 20.0 * scale, 20.0 * scale)
    frame = layout.add("frame", None, 0.0, 0.0, 0.0, 0.0)

    def fill_blocks(fill=(0.0, 0.0)):
        builder = Builder(layout)
        builder.max_w, builder.fill = min(inner, set_width) / scale if set_width else None, fill
        try:
            entry["build"](builder, context)
        except Exception:
            traceback.print_exc()
            builder.block("", 420.0)
            builder.text("This panel hit an error; see the system console.", "text")
        builder.end()
        builder.page = _tile_pages(entry) or builder.page
        return builder

    blocks_item, blocks_zone = len(layout.items), len(layout.zones)
    builder = fill_blocks()

    # what the title row holds: the name, the on/off switch, the pages; at the right what is being edited, and Studio
    header_switch = None
    if entry.get("header") is not None:
        try:
            header_switch = entry["header"](context)
        except Exception:
            traceback.print_exc()
    title = next((short for tile, short, _tools in TILES if tile == tile_id(entry["id"])), entry["short"])
    title_width = text_w(title, FS_TITLE * scale)
    switch_width = 52.0 * scale if header_switch is not None else 0.0
    page_width = segments_w(builder.page[1], scale) if builder.page is not None else 0.0
    head_width = title_width + switch_width + (20.0 * scale + page_width if builder.page is not None else 0.0)
    what, studio = None, None
    if STATUS["fn"] is not None:
        try:
            what, studio = STATUS["fn"](context)
        except Exception:
            traceback.print_exc()
    what = fit(what, FS * scale, 220.0 * scale) if what else ""
    link = "Studio " + studio if studio else ""
    what_width, link_width = text_w(what, FS * scale), text_w(link, FS * scale)
    status_width = (what_width + 18.0 * scale if what else 0.0) + (link_width + 16.0 * scale if link else 0.0)
    title_row_width = head_width + 30.0 * scale + status_width

    narrowest = max([block.width for block in builder.blocks] + [title_width + switch_width])
    if builder.page is not None:
        narrowest = max(narrowest, head_width)
    one_line_width = sum(block.width for block in builder.blocks) + BLOCK_GAP * scale * max(0, len(builder.blocks) - 1)
    if set_width:   # as narrow as it was made, but never narrower than its widest block, nor higher than the view
        fit_width = max(narrowest, min(inner, set_width))
        footer_height = 14.0 * scale + 20.0 * scale * sum(len(wrap(text, FS * scale, fit_width)) for text, _ in builder.footer) \
            if builder.footer else 0.0
        chrome_height = (PAD_T + TITLE_H + PAD_B) * scale + footer_height
        while fit_width < inner and _flow(builder.blocks, fit_width, scale)[1] + chrome_height > tall:
            fit_width = min(inner, fit_width + 10.0 * scale)
        lines, _ = _flow(builder.blocks, fit_width, scale)
        width = fit_width if is_sizing else min(inner, max([narrowest, min(fit_width, title_row_width)]
                                                           + [line_width for _, line_width in lines]))
    else:
        fit_width = min(inner, max(narrowest, CARD_LIMIT * scale))
        chrome_height = (PAD_T + TITLE_H + PAD_B + (34.0 if builder.footer else 0.0)) * scale
        while fit_width < inner and _flow(builder.blocks, fit_width, scale)[1] + chrome_height > tall:
            fit_width = min(inner, fit_width + 10.0 * scale)
        lines, _ = _flow(builder.blocks, fit_width, scale)
        width = min(inner, max([CARD_MIN * scale, title_row_width] + [line_width for _, line_width in lines]))
    frame.d.update(least=narrowest / scale, most=max(CARD_MIN, one_line_width / scale, title_row_width / scale))
    if title_row_width > width:
        what = link = ""

    # what glides: the width, the height and each block, as long as the card shows the same blocks
    glide = None
    if MOVES:
        signature = (entry["id"], builder.page[2] if builder.page is not None else None, scale, len(builder.blocks))
        glide = _GLIDE.get(key)
        if glide is None or glide["sig"] != signature:
            glide = _GLIDE[key] = {"sig": signature}
    width = _glide(glide, "w", width, is_sizing)
    column = _glide(glide, "column", 1.0 if set_width and len(lines) == len(builder.blocks) > 1 else 0.0)
    natural_widths = [block.width for block in builder.blocks]   # where they go is worked out from these: it must not move while they stretch
    if column > 0.001:   # the same blocks again, drawn out to the column's width
        del layout.items[blocks_item:], layout.zones[blocks_zone:]
        builder, taken = fill_blocks((width / scale, min(1.0, column))), 0
        for line_index, (line, _) in enumerate(lines):
            lines[line_index] = (builder.blocks[taken:taken + len(line)], 0.0)
            taken += len(line)
    y, natural_index = -(PAD_T + TITLE_H) * scale, 0
    for line_index, (line, _) in enumerate(lines):
        y -= 14.0 * scale if line_index else 0.0
        x = PAD_X * scale
        for block in line:
            block_index = builder.blocks.index(block)
            block_x, block_y = _glide(glide, "x%d" % block_index, x), _glide(glide, "y%d" % block_index, y)
            for item in layout.items[block.first_item:block.end_item]:
                item.x += block_x
                item.y += block_y
            for zone_index in range(block.first_zone, block.end_zone):
                zone = layout.zones[zone_index]
                layout.zones[zone_index] = zone._replace(x=zone.x + block_x, y=zone.y + block_y)
            x += natural_widths[natural_index] + BLOCK_GAP * scale
            natural_index += 1
        y -= max(block.height for block in line)
    if builder.footer:
        y = _glide(glide, "foot", y - 14.0 * scale)
        for text, color in builder.footer:
            for part in wrap(text, FS * scale, width):
                y -= 20.0 * scale
                layout.add("text", None, PAD_X * scale, y, width, 20.0 * scale, text=part, color=color)
    height = _glide(glide, "h", -y + PAD_B * scale)
    frame.w, frame.h = width + 2.0 * PAD_X * scale, height
    frame.y = -frame.h

    title_y = -(PAD_T + ROW) * scale
    layout.add("move_head", "move", 0.0, title_y - 6.0 * scale, frame.w, (PAD_T + ROW + 6.0) * scale)
    layout.add("title", None, PAD_X * scale, title_y, title_width + 2.0, ROW * scale, text=title)
    x = PAD_X * scale + title_width + 20.0 * scale
    if header_switch is not None:
        layout.add("switch", "head_switch", x, title_y, 32.0 * scale, ROW * scale, header_switch["action"],
                   on=header_switch["on"], text="", disabled=header_switch.get("disabled", False))
        x += 52.0 * scale
    if builder.page is not None:
        segments(layout, *builder.page, x, title_y, page_width)
    x = PAD_X * scale + width
    if link:
        x -= link_width
        layout.add("text", None, x, title_y, link_width + 1.0, ROW * scale, text=link, color="soft")
        x -= 16.0 * scale
        layout.add("led", None, x, title_y + 11.0 * scale, 8.0 * scale, 8.0 * scale, state=studio)
        x -= 18.0 * scale
    if what:
        layout.add("text", None, x - what_width, title_y, what_width + 1.0, ROW * scale, text=what, color="soft")
    grip = GRIP * scale
    for right in (False, True):
        for top in (False, True):
            layout.add("grip", "size:" + "lr"[right] + "bt"[top], frame.w - grip if right else 0.0,
                       -grip if top else -frame.h, grip, grip, right=right, top=top)
    return Card(frame.w, frame.h, layout.items[first_item:], layout.zones[first_zone:])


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
            interface = gpu.types.GPUStageInterfaceInfo("rigkit_hud_iface")
            interface.smooth('VEC2', "v_local")
            info = gpu.types.GPUShaderCreateInfo()
            for name in ("u_xform", "u_rect", "u_params", "u_fill", "u_border", "u_turn"):
                info.push_constant('VEC4', name)
            info.push_constant('BOOL', "srgbTarget")
            info.vertex_in(0, 'VEC2', "pos")
            info.vertex_out(interface)
            info.fragment_out(0, 'VEC4', "FragColor")
            info.vertex_source(_SDF_VERT)
            info.fragment_source(_SDF_FRAG)
            shader = gpu.shader.create_from_info(info)
            _GPU.batch = batch_for_shader(shader, 'TRIS', {"pos": ((-1, -1), (1, -1), (1, 1), (-1, 1))},
                                          indices=((0, 1, 2), (0, 2, 3)))
            _GPU.shader = shader
        except Exception as error:
            _GPU.failed = True
            print("Mastery HUD: smooth shapes unavailable, using plain ones:", error)
    return _GPU.shader


_BATCHES = {}   # (shape, its points) -> what the GPU has of it: the dock stands still while the view turns under it


def _batch(shader, shape, points, **more):
    """batch_for_shader, kept: a new one for every icon and line was a good part of what the dock cost a frame.
    points: a tuple; more: what goes with them, always the same for the same points"""
    batch = _BATCHES.get((shape, points))
    if batch is None:
        if len(_BATCHES) > 1500:   # (a dock that slides has new places every frame)
            _BATCHES.clear()
        batch = _BATCHES[(shape, points)] = batch_for_shader(shader, shape, {"pos": points, **more})
    return batch


class Painter:
    """Immediate drawing in region pixels."""

    def __init__(self):
        self.sdf = _sdf_shader()
        matrix = gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
        self.xform = (matrix[0][0], matrix[1][1], matrix[0][3], matrix[1][3])
        self.line = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        self.flat = gpu.shader.from_builtin('UNIFORM_COLOR')
        self.vp = gpu.state.viewport_get()[2:]
        self.ox = self.oy = 0.0   # everything drawn is moved by this: the open tool's tile and card sliding in
        self.alpha = 1.0          # …and this solid: the card fading in

    def shift(self, way=(0, 0), by=0.0):
        self.ox, self.oy = way[0] * by, way[1] * by

    def _faded(self, color):
        return color if self.alpha >= 1.0 else (color[0], color[1], color[2], color[3] * self.alpha)

    def box(self, x, y, width, height, corner, fill, border=None, border_width=1.0, soft=0.0, diamond=False, turn=None):
        """turn: the directions of its width and height, for a box that isn't upright; it turns about its middle."""
        if width <= 0.0 or height <= 0.0:
            return
        x, y = x + self.ox, y + self.oy
        fill = self._faded(fill)
        (along_x, along_y), (across_x, across_y) = turn if turn is not None else ((1.0, 0.0), (0.0, 1.0))
        gpu.state.blend_set('ALPHA')
        shader = self.sdf
        if shader is None:
            if soft > 0.0:
                return
            points = ([(x + width / 2, y, 0.0), (x + width, y + height / 2, 0.0), (x + width / 2, y + height, 0.0), (x, y + height / 2, 0.0)] if diamond
                   else [(x + width / 2 + (i * along_x * width + j * across_x * height) / 2, y + height / 2 + (i * along_y * width + j * across_y * height) / 2, 0.0)
                         for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
            self.flat.bind()
            self.flat.uniform_float("color", fill)
            batch_for_shader(self.flat, 'TRI_FAN', {"pos": points}).draw(self.flat)
            if border is not None:
                self.poly([(point_x - self.ox, point_y - self.oy) for point_x, point_y, _ in points], border, border_width, closed=True)
            return
        shader.bind()
        shader.uniform_float("u_xform", self.xform)
        shader.uniform_float("u_rect", (x + width * 0.5, y + height * 0.5, width * 0.5, height * 0.5))
        shader.uniform_float("u_params", (corner, border_width if border is not None else 0.0, soft, 1.0 if diamond else 0.0))
        shader.uniform_float("u_fill", fill)
        shader.uniform_float("u_border", self._faded(border) if border is not None else (0.0, 0.0, 0.0, 0.0))
        shader.uniform_float("u_turn", (along_x, along_y, across_x, across_y))
        _GPU.batch.draw(shader)

    def poly(self, points, color, width=1.5, closed=False):
        if len(points) < 2:
            return
        gpu.state.blend_set('ALPHA')
        shader = self.line
        shader.bind()
        shader.uniform_float("viewportSize", self.vp)
        shader.uniform_float("lineWidth", width)
        shader.uniform_float("color", self._faded(color))
        try:
            shader.uniform_bool("lineSmooth", True)
        except Exception:
            pass
        coords = tuple((point[0] + self.ox, point[1] + self.oy, 0.0) for point in points)
        if closed:
            coords += coords[:1]
        _batch(shader, 'LINE_STRIP', coords).draw(shader)

    def image(self, texture, x, y, width, height, color=None):
        x, y = x + self.ox, y + self.oy
        gpu.state.blend_set('ALPHA')
        shader = gpu.shader.from_builtin('IMAGE_COLOR')
        shader.bind()
        shader.uniform_sampler("image", texture)
        shader.uniform_float("color", self._faded(color) if color is not None else (1.0, 1.0, 1.0, self.alpha))
        _batch(shader, 'TRI_FAN', ((x, y), (x + width, y), (x + width, y + height), (x, y + height)),
               texCoord=((0, 0), (1, 0), (1, 1), (0, 1))).draw(shader)

    def text(self, x, y, text, size, color):
        font = _FONT
        font_size(size)
        blf.color(font, *self._faded(color))
        blf.position(font, x + self.ox, y + self.oy, 0.0)
        blf.draw(font, text)

    def text_mid(self, item, text, size, color, align="center", pad=8.0):
        """Text centred on the item's height; across it centred, or pad from its left."""
        text_width = text_w(text, size)
        text_y = item.y + (item.h - cap_h(size)) * 0.5
        if align == "center":
            text_x = item.x + (item.w - text_width) * 0.5
        else:
            text_x = item.x + pad
        self.text(round(text_x), round(text_y), text, size, color)


_ICONS = {}   # (strokes, pixels wide, high, line width) -> a white texture of the icon, its edges smoothed


def _raster(strokes, width, height, scale, line_width):
    """The icon as coverage: each pixel is how far inside the strokes it is, from its distance to the nearest stroke,
    so lines have round ends and joins and soft edges at any size, like a vector icon."""
    import numpy as np
    segments = []
    for stroke in strokes:
        if stroke and stroke[0] == "circle":
            _, circle_x, circle_y, radius = stroke
            points = [(circle_x + radius * math.cos(step * math.pi / 48), circle_y + radius * math.sin(step * math.pi / 48))
                      for step in range(97)]
        else:
            points = stroke
        segments += list(zip(points, points[1:]))
    if not segments:
        return None
    ends = np.array(segments, dtype=np.float32) * scale   # n x 2 x 2, pixels, y down
    # pixel centres, from the icon's own corner: the picture has a pixel of room round it
    pixel_ys, pixel_xs = np.mgrid[0:height, 0:width].astype(np.float32) - 0.5
    pixel_x, pixel_y = pixel_xs.reshape(-1, 1), pixel_ys.reshape(-1, 1)
    start_x, start_y, end_x, end_y = ends[:, 0, 0], ends[:, 0, 1], ends[:, 1, 0], ends[:, 1, 1]
    span_x, span_y = end_x - start_x, end_y - start_y
    length_squared = np.maximum(span_x * span_x + span_y * span_y, 1e-9)
    along = np.clip(((pixel_x - start_x) * span_x + (pixel_y - start_y) * span_y) / length_squared, 0.0, 1.0)
    distance = np.sqrt((pixel_x - start_x - along * span_x) ** 2 + (pixel_y - start_y - along * span_y) ** 2).min(axis=1)
    cover = np.clip(line_width * 0.5 - distance + 0.5, 0.0, 1.0).reshape(height, width)[::-1]   # rows from the bottom, as Blender has them
    rgba = np.ones((height, width, 4), dtype=np.float32)
    rgba[..., 3] = cover
    return gpu.types.GPUTexture((width, height), format='RGBA16F', data=gpu.types.Buffer('FLOAT', width * height * 4, rgba.ravel()))


def _icon(painter, x, y, size, strokes, color, line_width, box=(24.0, 24.0), shrink=1.0):
    """Strokes in a box (y down) drawn size wide, with (x, y) the bottom-left corner. shrink: how small the icon is of
    its own size right now. Its full-size picture is scaled then: a new picture for every size on the way was most of
    what a frame of the folding dock cost."""
    if shrink < 0.999:
        size, line_width = size / shrink, line_width / shrink
    scale = size / box[0]
    texture_width, texture_height = int(math.ceil(box[0] * scale)) + 2, int(math.ceil(box[1] * scale)) + 2
    cache_key = (id(strokes), texture_width, texture_height, round(line_width, 2), round(scale, 3))
    texture = _ICONS.get(cache_key, False)
    if texture is False:
        try:
            texture = _raster(strokes, texture_width, texture_height, scale, line_width)
        except Exception:
            traceback.print_exc()
            texture = None
        if len(_ICONS) > 600:
            _ICONS.clear()
        _ICONS[cache_key] = texture
    if texture is None:   # drawn as lines, as before
        top = y + box[1] * scale
        for stroke in strokes:
            if stroke and stroke[0] == "circle":
                _, circle_x, circle_y, radius = stroke
                painter.poly([(x + (circle_x + radius * math.cos(step * math.pi / 24)) * scale, top - (circle_y + radius * math.sin(step * math.pi / 24)) * scale)
                        for step in range(49)], color, line_width)
            else:
                painter.poly([(x + point_x * scale, top - point_y * scale) for point_x, point_y in stroke], color, line_width)
        return
    if shrink < 0.999:
        painter.image(texture, x - shrink, y - shrink, texture_width * shrink, texture_height * shrink, color)
        return
    # on whole pixels, so the edges stay crisp; the picture has a pixel of room round it
    painter.image(texture, round(x) - 1.0, round(y + box[1] * scale) - texture_height + 1.0, texture_width, texture_height, color)


def _state(item, hot, down):
    return ("down" if down == item.key else "hot" if hot == item.key else "idle") if item.key else "idle"


def _fill(state):
    return C[{"idle": "btn", "hot": "hot", "down": "down"}[state]]


CLEAR = (0.0, 0.0, 0.0, 0.0)


def _d_frame(painter, layout, item, hot, down):
    scale = layout.s
    painter.box(item.x, item.y - 3.0 * scale, item.w, item.h, R_CARD * scale, C["shadow"], soft=10.0 * scale)
    notch = layout.items[layout.card]   # the notch, pointing at the open tool
    painter.box(notch.x, notch.y, notch.w, notch.h, 0.0, C["bg"], C["line"], 1.0, diamond=True)
    painter.box(item.x, item.y, item.w, item.h, R_CARD * scale, C["bg"], C["line"], 1.0)
    if layout.way[0]:   # open the edge there
        painter.box(item.x - 0.5 if layout.way[0] > 0 else item.x + item.w - 1.5, notch.y + 1.5, 2.0, notch.h - 3.0, 0.0, C["bg"])
    else:
        painter.box(notch.x + 1.5, item.y + item.h - 1.5 if layout.down else item.y - 0.5, notch.w - 3.0, 2.0, 0.0, C["bg"])


def _d_grip(painter, layout, item, hot, down):
    """A corner of the card: a small bow along it, seen when the mouse is there; the two right ones are always there, faintly."""
    state = _state(item, hot, down)
    if state == "idle" and not item.d["right"]:
        return
    scale, radius = layout.s, 7.0 * layout.s
    side_x, side_y = 1 if item.d["right"] else -1, 1 if item.d["top"] else -1
    middle_x = item.x + (item.w - 5.0 * scale - radius if side_x > 0 else 5.0 * scale + radius)
    middle_y = item.y + (item.h - 5.0 * scale - radius if side_y > 0 else 5.0 * scale + radius)
    painter.poly([(middle_x + side_x * radius * math.cos(step * math.pi / 12), middle_y + side_y * radius * math.sin(step * math.pi / 12)) for step in range(7)],
           C["faint"] if state == "idle" else C["accent"], (1.5 if state == "idle" else 2.5) * scale)


def _d_dock(painter, layout, item, hot, down):
    scale, turn = layout.s, item.d.get("turn")
    painter.box(item.x, item.y - 3.0 * scale, item.w, item.h, item.d["r"], C["shadow"], soft=10.0 * scale, turn=turn)
    painter.box(item.x, item.y, item.w, item.h, item.d["r"], C["bg"], C["line"], 1.0, turn=turn)


def _d_split(painter, layout, item, hot, down):
    painter.box(item.x, item.y, item.w, item.h, 0.0, C["line"], turn=item.d.get("turn"))


def _d_tab(painter, layout, item, hot, down):
    dock_scale, state, turn = item.d["k"], _state(item, hot, down), item.d.get("turn")   # its icon stays upright while the dock turns
    closing = 1.0 - _eased(_ANIM["start"], ANIM_TIME)
    if not item.d["on"] and closing > 0.0 and item.key == _ANIM.get("was"):   # the tool just closed: its tile settles back
        painter.shift(layout.way, -closing * RISE * dock_scale)
        alpha = painter.alpha
        painter.alpha = alpha * closing
        painter.box(item.x, item.y, item.w, item.h, 10.0 * dock_scale, MASTERY_YELLOW, turn=turn)
        painter.alpha = alpha
        painter.shift(layout.way, -closing * RISE * dock_scale)
    if item.d["on"]:
        painter.shift(layout.way, -(1.0 - _anim()) * RISE * dock_scale)
        painter.box(item.x, item.y, item.w, item.h, 10.0 * dock_scale,
                    _mix(MASTERY_YELLOW, (1.0, 1.0, 1.0, 1.0), 0.15) if state != "idle" else MASTERY_YELLOW, turn=turn)
        size, color, line_width = 27.0 * dock_scale, MASTERY_DARK, 2.0 * dock_scale
    else:
        if state != "idle":
            painter.shift(layout.way, 3.0 * dock_scale)
            painter.box(item.x, item.y, item.w, item.h, 10.0 * dock_scale, _fill(state), turn=turn)
        size, color, line_width = 24.0 * dock_scale, C["text"] if state != "idle" else C["soft"], 1.7 * dock_scale
    _icon(painter, item.x + (item.w - size) * 0.5, item.y + (item.h - size) * 0.5 + 7.0 * dock_scale, size, item.d["icon"], color, line_width,
          shrink=item.d.get("shrink", 1.0))
    if item.d.get("dot") and turn is None and item.d.get("fade", 1.0) > 0.95:
        dot = 7.0 * dock_scale
        painter.box(item.x + item.w - 3.5 * dock_scale - dot, item.y + item.h - 3.5 * dock_scale - dot, dot, dot, dot * 0.5,
                    MASTERY_DARK if item.d["on"] else C["good"])
    name_size = 10.5 * dock_scale   # its name, under the icon
    name = fit(item.d["text"], name_size, item.w - 4.0 * dock_scale)
    painter.text(round(item.x + (item.w - text_w(name, name_size)) * 0.5), round(item.y + 8.0 * dock_scale), name, name_size,
           MASTERY_DARK if item.d["on"] else color)
    painter.shift()


MASTERY_YELLOW, MASTERY_DARK = _hex("#f0c945"), _hex("#1a1a1a")   # the logo's tile: the open tool in every theme
# logo/mastery-icon.svg, in its box of 100: each zigzag's points, its colour, its width. Studio has the same in Logo.lua.
LOGO_LINES = (((25, 60), (25, 23), (50, 43), (75, 23), (75, 60)), "#cb9f22", 12), \
             (((25, 70), (25, 35), (50, 55), (75, 35), (75, 70)), "#8a6c14", 12), \
             (((25, 78), (25, 47), (50, 67), (75, 47), (75, 78)), "#f0c945", 18), \
             (((25, 78), (25, 47), (50, 67), (75, 47), (75, 78)), "#221b03", 12)


def _logo(size):
    """The Mastery logo drawn for exactly this many pixels, so its edges are smooth (Draco, 2026-12-22: "it has like
    pixels"): the 256 px picture shrunk on the graphics card skipped most of its pixels."""
    texture = _ICONS.get(("logo", size), False)
    if texture is not False:
        return texture
    import numpy as np
    unit = size / 100.0
    ys, xs = (np.mgrid[0:size, 0:size].astype(np.float32) + 0.5) / unit
    rgba = np.empty((size, size, 4), dtype=np.float32)
    rgba[..., :3] = MASTERY_YELLOW[:3]
    # the tile: 100 wide, its corners rounded by 22
    out_x, out_y = np.abs(xs - 50.0) - 28.0, np.abs(ys - 50.0) - 28.0
    outside = np.hypot(np.maximum(out_x, 0.0), np.maximum(out_y, 0.0)) + np.minimum(np.maximum(out_x, out_y), 0.0) - 22.0
    rgba[..., 3] = np.clip(0.5 - outside * unit, 0.0, 1.0)
    for points, color, width in LOGO_LINES:
        distance = np.full((size, size), 1e9, dtype=np.float32)
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            span_x, span_y = x1 - x0, y1 - y0
            along = np.clip(((xs - x0) * span_x + (ys - y0) * span_y) / (span_x * span_x + span_y * span_y), 0.0, 1.0)
            distance = np.minimum(distance, np.hypot(xs - x0 - along * span_x, ys - y0 - along * span_y))
        cover = np.clip((width * 0.5 - distance) * unit + 0.5, 0.0, 1.0)[..., None]
        rgba[..., :3] += (np.array(_hex(color)[:3], dtype=np.float32) - rgba[..., :3]) * cover
    rgba = np.ascontiguousarray(rgba[::-1])   # rows from the bottom, as Blender has them
    texture = _ICONS["logo", size] = gpu.types.GPUTexture((size, size), format='RGBA16F', data=gpu.types.Buffer('FLOAT', size * size * 4, rgba.ravel()))
    return texture


def _d_fold(painter, layout, item, hot, down):
    dock_scale, state, turn = item.d["k"], _state(item, hot, down), item.d.get("turn")
    if item.d.get("logo"):   # folded: the arrow is the Mastery logo, yellow and black (Draco / zter, 2026-12-20)
        size = min(item.w, item.h) * (0.96 if state == "idle" else 1.0)
        if folded_by() < 1.0:   # on its way: one picture at its full size, scaled, not a new one for every frame
            logo = _logo(max(1, round(max(item.w, item.h))))
        else:   # on whole pixels
            size = max(1, round(size))
            logo = _logo(size)
        painter.image(logo, round(item.x + (item.w - size) * 0.5), round(item.y + (item.h - size) * 0.5), size, size)
        return
    if state != "idle":
        painter.box(item.x, item.y, item.w, item.h, 8.0 * dock_scale, _fill(state), turn=turn)
    strokes = item.d["icon"]
    if turn is not None and abs(turn[0][1]) > 0.5 or turn is None and item.d.get("side"):   # a standing dock: the arrows point along it
        strokes = [[(py, px) for px, py in stroke] for stroke in strokes]
    size = 18.0 * dock_scale
    _icon(painter, item.x + (item.w - size) * 0.5, item.y + (item.h - size) * 0.5, size, strokes,
          C["text"] if state != "idle" else C["soft"], 1.7 * dock_scale)


def _d_title(painter, layout, item, hot, down):
    painter.text_mid(item, item.d["text"], FS_TITLE * layout.s, C["text"], align="left", pad=0.0)


def _d_label(painter, layout, item, hot, down):
    painter.text_mid(item, fit(item.d["text"], FS * layout.s, item.w), FS * layout.s, C["dim"], align="left", pad=0.0)


def _d_text(painter, layout, item, hot, down):
    painter.text_mid(item, item.d["text"], FS * layout.s, C[item.d.get("color", "dim")], align="left", pad=0.0)


def _d_led(painter, layout, item, hot, down):
    on = item.d["state"] == "on"
    color = _hex("4cc076") if on else C["warn"] if item.d["state"] == "waiting" else C["dim"]
    painter.box(item.x, item.y, item.w, item.h, item.w * 0.5, color if on else CLEAR, color, 1.5 * layout.s)


def _d_button(painter, layout, item, hot, down):
    scale, state = layout.s, _state(item, hot, down)
    text_size = FS * scale
    text = fit(item.d["text"], text_size, item.w - 10.0 * scale)
    if item.d.get("disabled"):
        painter.box(item.x, item.y, item.w, item.h, R_BTN * scale, CLEAR, C["line"], 1.0)
        painter.text_mid(item, text, text_size, C["faint"])
    elif item.d.get("style") == "primary":
        painter.box(item.x, item.y, item.w, item.h, R_BTN * scale, C["accent"] if state == "idle" else C["accent_hot"])
        painter.text_mid(item, text, text_size, C["on"])
    else:
        painter.box(item.x, item.y, item.w, item.h, R_BTN * scale, _fill(state))
        painter.text_mid(item, text, text_size, C["text"])


def _d_tile(painter, layout, item, hot, down):
    scale, state, on = layout.s, _state(item, hot, down), item.d["on"]
    painter.box(item.x, item.y, item.w, item.h, 8.0 * scale, (C["accent"] if state == "idle" else C["accent_hot"]) if on else _fill(state))
    color = C["on"] if on else C["text"] if state != "idle" else C["soft"]
    size, text_size = 52.0 * scale, FS * scale
    _icon(painter, item.x + (item.w - size) * 0.5, item.y + 38.0 * scale, size, item.d["pic"], color, 1.7 * scale, (44.0, 46.0))
    painter.text(round(item.x + (item.w - text_w(item.d["text"], text_size)) * 0.5), round(item.y + 13.0 * scale), item.d["text"], text_size, color)


def _d_limb(painter, layout, item, hot, down):
    state, on = _state(item, hot, down), item.d["on"]
    painter.box(item.x, item.y, item.w, item.h, item.d["r"], (C["accent"] if state == "idle" else C["accent_hot"]) if on else _fill(state))
    if item.d["text"]:
        painter.text_mid(item, item.d["text"], 12.0 * layout.s, C["on"] if on else C["soft"])


def curve_rect(item, scale):
    """The graph's own area inside a curve item: (x, y, w, h) in region pixels."""
    return item.x + 14.0 * scale, item.y + 13.0 * scale, item.w - 28.0 * scale, item.h - 26.0 * scale


MOUSE = {}   # region pointer -> where the mouse is over it (for the hover on an editable graph)


def _d_curve(painter, layout, item, hot, down):
    scale = layout.s
    edit = item.d.get("edit")
    painter.box(item.x, item.y, item.w, item.h, R_BTN * scale, C["well"])
    if not item.d["curve"]:
        painter.text_mid(item, fit(item.d["text"], FS * scale, item.w - 20.0 * scale), FS * scale, C["dim"])
        return
    left, bottom, width, height = curve_rect(item, scale)
    for level in item.d["levels"]:
        painter.box(left, bottom + level * height, width, 1.0, 0.0, C["line"])
    scissor = gpu.state.scissor_get() if hasattr(gpu.state, "scissor_get") else None
    if scissor is not None:   # a zoomed graph, or a key pushed out of it, stays inside its box
        # the scissor box is in window pixels: the region's own one (what is set now) starts at its corner
        gpu.state.scissor_set(int(scissor[0] + item.x + painter.ox), int(scissor[1] + item.y + painter.oy), int(item.w), int(item.h))
        gpu.state.scissor_test_set(True)
    if item.d["now"] is not None:
        painter.box(left + item.d["now"] * width - 0.5, item.y + 5.0 * scale, 1.0, item.h - 10.0 * scale, 0.0, C["text"])
    for points, color, line_width in item.d["lines"]:
        painter.poly([(left + across * width, bottom + up * height) for across, up in points], C[color], line_width * scale)
    painter.poly([(left + across * width, bottom + up * height) for across, up in item.d["curve"]], C["accent"], 2.0 * scale)
    lit = None
    if edit is not None:
        try:
            mouse = MOUSE.get(bpy.context.region.as_pointer()) if hot == item.key or down == item.key else None
        except Exception:
            mouse = None
        lit = edit.lit(item.d["keys"], mouse, (left, bottom, width, height), scale)
    key_half = 5.5 * scale
    for i, (across, up, is_now) in enumerate(item.d["keys"]):
        half = key_half * 1.35 if i == lit else key_half
        painter.box(left + across * width - half, bottom + up * height - half, 2 * half, 2 * half, 0.0,
              C["text"] if is_now or i == lit else C["accent"], diamond=True)
    if scissor is not None:
        gpu.state.scissor_set(*scissor)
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
                (width, height), pixels = icon.image_size, icon.image_pixels_float[:]
                if width and height:
                    _pictures[path] = gpu.types.GPUTexture((width, height), format='RGBA16F', data=gpu.types.Buffer('FLOAT', len(pixels), pixels))
            except Exception as error:
                print("Mastery HUD: no picture from %s: %s" % (path, error))
            finally:
                bpy.utils.previews.remove(icons)
    return _pictures[path]


def _d_picture(painter, layout, item, hot, down):
    scale = layout.s
    painter.box(item.x, item.y, item.w, item.h, R_BTN * scale, C["well"], C["line"], 1.0)
    texture = _texture(item.d["path"])
    if texture is None:
        painter.text_mid(item, item.d["text"], FS * scale, C["dim"])
        return
    side = min(item.w, item.h) - 4.0 * scale
    painter.image(texture, item.x + (item.w - side) / 2, item.y + (item.h - side) / 2, side, side)


def _d_thumb(painter, layout, item, hot, down):
    scale, state, on = layout.s, _state(item, hot, down), item.d["on"]
    painter.box(item.x, item.y, item.w, item.h, 8.0 * scale, _fill(state) if state != "idle" else C["well"],
                C["accent"] if on else C["line"], 2.0 * scale if on else 1.0)
    texture, name_height = _texture(item.d["path"]), 24.0 * scale
    side = min(item.w - 8.0 * scale, item.h - name_height - 6.0 * scale)
    if texture is not None:
        painter.image(texture, item.x + (item.w - side) / 2, item.y + name_height + 1.0 * scale, side, side)
    size = 12.0 * scale
    text = fit(item.d["text"], size, item.w - 12.0 * scale)
    painter.text(round(item.x + (item.w - text_w(text, size)) * 0.5), round(item.y + 9.0 * scale), text, size, C["text"] if on or state != "idle" else C["soft"])


def _d_row(painter, layout, item, hot, down):
    scale, state, on = layout.s, _state(item, hot, down), item.d["on"]
    eye_width = 30.0 * scale if item.d["eye"] else 0.0
    painter.box(item.x, item.y, item.w + eye_width, item.h, R_BTN * scale, C["sel"] if on else _fill(state))
    text_size, note, dot = FS * scale, item.d["note"], item.d.get("dot")
    if dot:
        painter.box(item.x + 12.0 * scale, item.y + (item.h - 7.0 * scale) * 0.5, 7.0 * scale, 7.0 * scale, 3.5 * scale, C[dot])
    note_width = text_w(note, text_size) if note else 0.0
    painter.text_mid(item, fit(item.d["text"], text_size, item.w - row_taken(item, scale)), text_size,
               C["faint"] if item.d["muted"] else C["text"] if on or state != "idle" else C["soft"], align="left", pad=(27.0 if dot else 12.0) * scale)
    if note:
        painter.text(round(item.x + item.w - note_width - (2.0 if eye_width else 12.0) * scale), round(item.y + (item.h - cap_h(text_size)) * 0.5), note, text_size,
               C["soft"] if on else C["dim"])


def row_taken(item, scale):
    """How much of a list row its text can't use."""
    note = item.d["note"]
    return ((14.0 if item.d["eye"] else 24.0) + (15.0 if item.d.get("dot") else 0.0)) * scale + (text_w(note, FS * scale) + 8.0 * scale if note else 0.0)


EYE_OPEN = [[(2, 12), (6, 7), (12, 5), (18, 7), (22, 12), (18, 17), (12, 19), (6, 17), (2, 12)], ("circle", 12, 12, 3)]
EYE_SHUT = [[(2, 12), (6, 7), (12, 5), (18, 7), (22, 12), (18, 17), (12, 19), (6, 17), (2, 12)], [(4, 20), (20, 4)]]


def _d_eye(painter, layout, item, hot, down):
    scale, shown = layout.s, item.d["shown"]
    size = 15.0 * scale
    _icon(painter, item.x + (item.w - size) * 0.5, item.y + (item.h - size) * 0.5, size, EYE_OPEN if shown else EYE_SHUT,
          C["text"] if _state(item, hot, down) != "idle" else C["soft"] if shown else C["faint"], 1.4 * scale)


def _d_scroll(painter, layout, item, hot, down):
    color = C["faint"] if item.d.get("disabled") else C["text"] if _state(item, hot, down) != "idle" else C["soft"]
    factor, middle, tip = item.w / 24.0, item.y + item.h * 0.5, 4 if item.d["up"] else -4
    painter.poly([(item.x + point_x * factor, middle + point_y * factor) for point_x, point_y in ((6, -tip), (12, tip), (18, -tip))], color, 1.8 * layout.s)


def _d_pair(painter, layout, item, hot, down):
    text_size = FS * layout.s
    painter.text_mid(item, item.d["text"], text_size, C["dim"], align="left", pad=0.0)
    value_x = text_w(item.d["text"], text_size) + 8.0 * layout.s
    painter.text_mid(item, fit(item.d["value"], text_size, item.w - value_x), text_size, C["text"], align="left", pad=value_x)


def _d_switch(painter, layout, item, hot, down):
    scale, state = layout.s, _state(item, hot, down)
    on, disabled = item.d["on"], item.d.get("disabled")
    text_size, track_width, track_height = FS * scale, 32.0 * scale, 18.0 * scale
    track_x, track_y = item.x + item.w - track_width, item.y + (item.h - track_height) * 0.5
    if item.d["text"]:
        painter.text_mid(item, fit(item.d["text"], text_size, item.w - track_width - 8.0 * scale), text_size,
                   C["faint"] if disabled else C["text"] if state != "idle" else C["soft"], align="left", pad=0.0)
    if on:
        painter.box(track_x, track_y, track_width, track_height, track_height * 0.5, C["accent"] if state == "idle" else C["accent_hot"])
    else:
        painter.box(track_x, track_y, track_width, track_height, track_height * 0.5, C["well"], C["dim"] if state != "idle" else C["line"], 1.0)
    radius = 6.0 * scale
    knob_x = track_x + track_width - track_height * 0.5 if on else track_x + track_height * 0.5
    painter.box(knob_x - radius, track_y + track_height * 0.5 - radius, 2 * radius, 2 * radius, radius, C["on"] if on else C["faint"] if disabled else C["dim"])


def _d_seg_bg(painter, layout, item, hot, down):
    painter.box(item.x, item.y, item.w, item.h, R_BTN * layout.s, C["well"])


def _d_seg(painter, layout, item, hot, down):
    scale, is_lit = layout.s, item.d["on"] or _state(item, hot, down) != "idle"
    if item.d["on"]:
        painter.box(item.x, item.y, item.w, item.h, 4.0 * scale, C["sel"])
    painter.text_mid(item, fit(item.d["text"], FS * scale, item.w), FS * scale, C["text"] if is_lit else C["dim"])


def _d_stepper(painter, layout, item, hot, down):
    scale = layout.s
    state = _state(item, hot, down)   # lighter while the mouse can drag it
    painter.box(item.x, item.y, item.w, item.h, R_BTN * scale, C["well"] if state == "idle" else _fill(state))
    arrow_width, text_size, value = item.d["arrow"], FS * scale, item.d["value"]
    value_width = text_w(value, text_size)
    text_y = round(item.y + (item.h - cap_h(text_size)) * 0.5)
    painter.text(round(item.x + arrow_width + 2.0 * scale), text_y, fit(item.d["text"], text_size, item.w - 2.0 * arrow_width - value_width - 8.0 * scale), text_size, C[item.d["tint"]])
    painter.text(round(item.x + item.w - arrow_width - 2.0 * scale - value_width), text_y, value, text_size, C["text"])


def _d_step(painter, layout, item, hot, down):
    scale, state = layout.s, _state(item, hot, down)
    if state != "idle":
        painter.box(item.x + 2.0 * scale, item.y + 2.0 * scale, item.w - 4.0 * scale, item.h - 4.0 * scale, 5.0 * scale, _fill(state))
    color = C["text"] if state != "idle" else C["soft"]
    middle_x, middle_y, half = item.x + item.w * 0.5, item.y + item.h * 0.5, 4.0 * scale
    painter.poly([(middle_x - half, middle_y), (middle_x + half, middle_y)], color, 1.5 * scale)
    if item.d["plus"]:
        painter.poly([(middle_x, middle_y - half), (middle_x, middle_y + half)], color, 1.5 * scale)


_DRAW = {"frame": _d_frame, "grip": _d_grip, "dock": _d_dock, "split": _d_split, "tab": _d_tab, "fold": _d_fold, "title": _d_title, "label": _d_label,
         "text": _d_text, "led": _d_led, "button": _d_button, "tile": _d_tile, "thumb": _d_thumb, "limb": _d_limb, "curve": _d_curve, "picture": _d_picture,
         "row": _d_row, "eye": _d_eye, "scroll": _d_scroll, "pair": _d_pair, "switch": _d_switch, "seg_bg": _d_seg_bg,
         "seg": _d_seg, "stepper": _d_stepper, "step": _d_step}   # the notch is drawn by its frame; move_head only clicks


def draw_layout(layout, hot=None, down=None, gone=None):
    """gone: the layout of a card that is going back into its tool."""
    painter = Painter()
    if gone is not None and gone.card < len(gone.items):
        progress = max(0.0, min(1.0, (time.perf_counter() - _ANIM["close"]) / CLOSE_TIME))
        eased = progress * progress * (3.0 - 2.0 * progress)   # starts and ends softly
        for item in gone.items[gone.card:]:
            draw = _DRAW.get(item.kind)
            if draw is not None:
                painter.shift(gone.way, -eased * 8.0 * gone.s)
                painter.alpha = 1.0 - eased
                draw(painter, gone, item, None, None)
        painter.shift()
        painter.alpha = 1.0
    come = _anim("card")
    slide = -(1.0 - come) * 10.0 * layout.s
    for i, item in enumerate(layout.items):
        draw = _DRAW.get(item.kind)
        if draw is not None:
            painter.shift(layout.way, slide if i >= layout.card else 0.0)
            painter.alpha = come if i >= layout.card else item.d.get("fade", 1.0) ** 4   # folding away: gone before it is under
            draw(painter, layout, item, hot, down)
    painter.shift()
    painter.alpha = 1.0   # no tip by the tool: its name is on its tile
    gpu.state.blend_set('NONE')


# ---------------------------------------------------------------- running a click

def _ctx_pointers(context):
    def pointer_of(thing):
        return thing.as_pointer() if thing is not None else 0
    return pointer_of(context.window), pointer_of(context.area), pointer_of(context.region)


def _find_context(pointers):
    window_ptr, area_ptr, region_ptr = pointers
    for window in bpy.context.window_manager.windows:
        if window.as_pointer() != window_ptr or window.screen is None:
            continue
        for area in window.screen.areas:
            if area.as_pointer() == area_ptr:
                return window, area, next((found for found in area.regions if found.as_pointer() == region_ptr), None)
        return window, None, None
    return None, None, None


def run_action(context, action, defer):
    """An action is a callable (UI state, runs now) or ("op", idname, kwargs) (deferred, with the click's context)."""
    if callable(action):
        action()
        tag_redraw()
        return
    _, idname, kwargs = action
    pointers = _ctx_pointers(context)

    def run():
        try:
            window, area, region = _find_context(pointers)
            override = {}
            if window is not None:
                override["window"] = window
                if area is not None:
                    override["area"] = area
                if region is not None:
                    override["region"] = region
            module, name = idname.split(".")
            with bpy.context.temp_override(**override):
                # True = its own undo step; without it one Ctrl+Z took back several clicks
                getattr(getattr(bpy.ops, module), name)('INVOKE_DEFAULT', True, **kwargs)
        except Exception as error:
            print("Mastery HUD: %s: %s" % (idname, error))
        tag_redraw()
        return None

    if defer:
        bpy.app.timers.register(run, first_interval=0.0)
    else:
        run()


MODS = {"shift": False, "ctrl": False}  # modifier keys held when the current click was pressed


@dataclass
class DockDrag:
    """What a drag of the dock remembers."""
    x: float              # wm.rigkit_hud_x / _y / _side at the press: Esc goes back there
    y: float
    side: str
    scale: float
    spot: tuple           # the held spot on the dock, 0..1 (along, across), or None: held by its card
    offset: tuple         # from the mouse to the dock's corner at the press
    start_distances: dict   # {edge: the mouse's distance from it} where the drag began, or the dock last turned
    left_edges: set = field(default_factory=set)   # edges the mouse has gone away from since then
    ahead: str = None     # the edge the dock was pushed against and waits at for the mouse
    turned_distance: float = 0.0   # the mouse's distance from that edge when it turned
    turned_at: tuple = None   # where the mouse was when it last turned


@dataclass
class CardResize:
    """What holding a corner of the card remembers."""
    width_before: float   # wm.rigkit_card_w at the press: Esc goes back to it
    width: float          # the card's inner width at the press, unscaled
    mouse_x: float
    scale: float
    way: float            # how the width follows the mouse: 1 or -1 by the corner's side, twice that for a centred card
    least: float
    most: float


STEPPER_PX = 10.0   # how far (pixels, unscaled) a stepper is dragged for one step


@dataclass
class StepperSlide:
    """A stepper's box held and dragged sideways: each STEPPER_PX the mouse goes is one step of run(step)."""
    run: object
    start_x: float
    scale: float
    done: int = 0      # mouse steps made so far in this drag
    applied: int = 0   # what was handed to run() in all (Shift steps count 5): Esc takes it back


class Interaction:
    """Press / drag / release on the HUD, driven by the gizmo."""

    def __init__(self):
        self.active = None
        self.over = False
        self.drag = None
        self.size = None   # a corner of the card is held
        self.edit = None   # (the graph's editor, its rect): an editable graph is held
        self.slide = None  # StepperSlide: a stepper's box is dragged sideways

    def down_key(self):
        return self.active if self.active is not None and (self.drag is not None or self.size is not None
                                                           or self.edit is not None or self.slide is not None
                                                           or self.over) else None

    def press(self, context, event):
        layout = build_layout(context)
        mouse_x, mouse_y = event.mouse_region_x, event.mouse_region_y
        hit = layout.hit(mouse_x, mouse_y)
        if hit is None:
            return {'PASS_THROUGH'}
        key = hit[1]
        MODS.update(shift=event.shift, ctrl=event.ctrl)
        self.active, self.over, self.drag = key, True, None
        self.size = self.edit = self.slide = None
        stepper = next((candidate for candidate in layout.items if candidate.key == key and candidate.kind == "stepper"), None)
        if stepper is not None and stepper.d.get("slide") is not None:
            self.slide = StepperSlide(run=stepper.d["slide"], start_x=mouse_x, scale=layout.s)
            tag_redraw()
            return {'RUNNING_MODAL'}
        item = next((candidate for candidate in layout.items if candidate.key == key and candidate.kind == "curve"), None)
        if item is not None and item.d.get("edit") is not None:
            rect = curve_rect(item, layout.s)
            self.edit = (item.d["edit"], rect)
            item.d["edit"].press(context, event, (mouse_x - rect[0]) / rect[2], (mouse_y - rect[1]) / rect[3], rect, layout.s)
            tag_redraw()
            return {'RUNNING_MODAL'}
        self.logo_at = None
        if key == "move":
            self.drag = self._grab(context, layout, mouse_x, mouse_y)
        elif key == "fold" and context.window_manager.rigkit_hud_folded:
            self.logo_at = (mouse_x, mouse_y)   # the logo: a click opens the dock, a drag moves it
        elif key.startswith("size:"):
            self.size = self._hold(context, layout, key, mouse_x)
        tag_redraw()
        return {'RUNNING_MODAL'}

    @staticmethod
    def _hold(context, layout, key, mouse_x):
        """What resizing remembers. A card in the middle over its dock grows on both sides, so its corner goes half as
        far as its width."""
        frame = next(item for item in layout.items if item.kind == "frame")
        dock_x, _dock_y, dock_width, _dock_height = layout.dock
        both = not context.window_manager.rigkit_hud_side and abs(frame.x + frame.w * 0.5 - dock_x - dock_width * 0.5) < 1.0
        _SIZING["region"] = _DRAGGED["region"] = _ptr(context.region)
        return CardResize(width_before=context.window_manager.rigkit_card_w, width=frame.w / layout.s - 2.0 * PAD_X,
                          mouse_x=mouse_x, scale=layout.s,
                          way=(1.0 if key[5] == "r" else -1.0) * (2.0 if both else 1.0),
                          least=frame.d["least"], most=frame.d["most"])

    def _resize(self, context, resize, mouse_x):
        width = resize.width + (mouse_x - resize.mouse_x) * resize.way / resize.scale
        # as wide as the card gets by itself: back to that, for every tool
        context.window_manager.rigkit_card_w = 0.0 if width >= resize.most and resize.most <= CARD_LIMIT else max(MIN_W, width)

    @staticmethod
    def _walls(context, scale, mouse_x, mouse_y):
        """{edge of the view: how far the mouse is from it}, {edge: how close counts as near}"""
        left, bottom, right, top = visible_rect(context.area, context.region)
        near_x, near_y = min(NEAR * scale, (right - left) * 0.2), min(NEAR * scale, (top - bottom) * 0.2)
        return ({"L": mouse_x - left, "R": right - mouse_x, "B": mouse_y - bottom, "T": top - mouse_y},
                {"L": near_x, "R": near_x, "B": near_y, "T": near_y})

    def _grab(self, context, layout, mouse_x, mouse_y):
        """What a drag remembers: where the dock was, and the spot on it that is held (None: held by its card)."""
        wm = context.window_manager
        x, y, width, height = layout.dock
        spot = None
        if x <= mouse_x <= x + width and y <= mouse_y <= y + height:
            spot = ((y + height - mouse_y) / height, (mouse_x - x) / width) if wm.rigkit_hud_side \
                else ((mouse_x - x) / width, (mouse_y - y) / height)
        _DRAGGED["region"] = _ptr(context.region)
        return DockDrag(x=wm.rigkit_hud_x, y=wm.rigkit_hud_y, side=wm.rigkit_hud_side, scale=layout.s, spot=spot,
                        offset=(x - mouse_x, y - mouse_y), start_distances=self._walls(context, layout.s, mouse_x, mouse_y)[0])

    @staticmethod
    def _held(context, drag):
        """{edge: how far the dock sticks out from the mouse towards it}"""
        _, _, width, height = _Place(context, context.area, context.region).dock
        if drag.spot is None:
            offset_x, offset_y = drag.offset
            return {"L": -offset_x, "R": width + offset_x, "B": -offset_y, "T": height + offset_y}
        along, across = drag.spot
        if context.window_manager.rigkit_hud_side:
            return {"L": across * width, "R": (1.0 - across) * width, "T": along * height, "B": (1.0 - along) * height}
        return {"L": along * width, "R": (1.0 - along) * width, "B": across * height, "T": (1.0 - across) * height}

    def _side(self, context, drag, mouse_x, mouse_y):
        """(which way the dock goes with the mouse here, the edge that turned it). An edge turns it when the mouse is
        near, or when the dock itself is pushed against it. In a corner the clearly nearer edge wins; near none, or
        with no clear winner, it stays as it is. An edge the drag began beside only counts once the mouse has left
        it, or goes for it."""
        side, scale, meant = context.window_manager.rigkit_hud_side, drag.scale, set()
        left, bottom, right, top = visible_rect(context.area, context.region)
        (distance, near), held = self._walls(context, scale, mouse_x, mouse_y), self._held(context, drag)
        turned_at = drag.turned_at   # where pushing two walls at once meets, a shaking hand would turn it to and fro
        still = turned_at is not None and math.hypot(mouse_x - turned_at[0], mouse_y - turned_at[1]) < 2.0 * PUSH * scale
        for edge, edge_distance in distance.items():
            pushed = 0.0 if still else min(held[edge] - PUSH * scale,
                                           REACH * (right - left if edge in "LR" else top - bottom))
            if edge_distance > max(near[edge], pushed):
                drag.left_edges.add(edge)
            elif edge in drag.left_edges or drag.start_distances[edge] - edge_distance > 20.0 * scale:
                meant.add(edge)

        def wins(edge, others):
            return edge in meant and all(distance[other] > near[other] or distance[edge] + CORNER * scale <= distance[other]
                                         for other in others)

        past_middle = mouse_x - (left + right) * 0.5
        if side:
            edge = next((edge for edge in "BT" if wins(edge, "LR")), None)
            if edge is not None:
                return "", edge
            return (side if abs(past_middle) < 20.0 * scale else "L" if past_middle < 0.0 else "R"), None   # on the mouse's half
        edge = "L" if past_middle < 0.0 else "R"
        return (edge, edge) if abs(past_middle) >= 20.0 * scale and wins(edge, "BT") else (side, None)

    def _follow(self, context, drag, mouse_x, mouse_y):
        """Put the dock where the mouse holds it. When it was pushed against an edge and turned there, it is already at
        that edge and waits for the mouse to catch up, or to go back."""
        place = _Place(context, context.area, context.region)
        side, width, height, scale = context.window_manager.rigkit_hud_side, place.w, place.h, drag.scale
        if drag.spot is None:
            x, y = mouse_x + drag.offset[0], mouse_y + drag.offset[1]
        else:
            along, across = drag.spot
            x, y = (mouse_x - across * width, mouse_y - (1.0 - along) * height) if side \
                else (mouse_x - along * width, mouse_y - across * height)
        if drag.ahead is not None:
            left, bottom, right, top = place.rect
            edge, rest = drag.ahead, REST * scale
            gap = {"L": x - left, "R": right - x - width, "B": y - bottom, "T": top - y - height}[edge]
            if gap <= rest:
                drag.ahead = None
            elif edge in "LR":
                x = left + rest if edge == "L" else right - rest - width
            else:
                y = bottom + rest if edge == "B" else top - rest - height
        _store_position(context, (x, y, width, height), scale)

    def _drag_to(self, context, drag, mouse_x, mouse_y):
        wm = context.window_manager
        side, edge = self._side(context, drag, mouse_x, mouse_y)
        if edge is not None:
            distance, near = self._walls(context, drag.scale, mouse_x, mouse_y)
            if drag.spot is None:
                drag.spot = (0.5, 0.5)   # held by the card, which goes elsewhere: the dock comes to the mouse
            drag.start_distances, drag.left_edges = distance, set()
            drag.turned_distance, drag.turned_at = distance[edge], (mouse_x, mouse_y)
            drag.ahead = edge if distance[edge] > near[edge] else None
        elif drag.ahead is not None and \
                self._walls(context, drag.scale, mouse_x, mouse_y)[0][drag.ahead] > drag.turned_distance + PUSH * drag.scale:
            drag.ahead = None   # pulled away again: back to the mouse
        elif side == wm.rigkit_hud_side:
            self._follow(context, drag, mouse_x, mouse_y)
            return

        def change():
            wm.rigkit_hud_side = side
            self._follow(context, drag, mouse_x, mouse_y)

        along, across = drag.spot or (0.5, 0.5)
        _swing(context, change, ((along - 0.5) * _Place(context, context.area, context.region).long, (across - 0.5) * DOCK_H))

    def move(self, context, event):
        # The release can be lost: Alt-Tab (or any key that shows another app) mid-drag lets go of the mouse
        # outside Blender. Then the drag ends here, as if let go, instead of the key staying on the cursor.
        if event.type in {'WINDOW_DEACTIVATE', 'LEFTMOUSE'} and (event.type != 'LEFTMOUSE' or event.value == 'PRESS'):
            return {'FINISHED'}
        if event.type not in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            return {'RUNNING_MODAL'}
        mouse_x, mouse_y = event.mouse_region_x, event.mouse_region_y
        MOUSE[_ptr(context.region)] = (mouse_x, mouse_y)
        if self.slide is not None:
            self._slide_to(event, mouse_x)
            tag_redraw()
            return {'RUNNING_MODAL'}
        if self.edit is not None:   # no layout rebuilt per mouse move: the graph's rect is kept from the press
            edit, rect = self.edit
            edit.move(context, event, (mouse_x - rect[0]) / rect[2], (mouse_y - rect[1]) / rect[3])
            _tag_region(context)
            return {'RUNNING_MODAL'}
        logo_at = getattr(self, "logo_at", None)
        if logo_at is not None and self.drag is None and math.hypot(mouse_x - logo_at[0], mouse_y - logo_at[1]) > 4.0 * hud_scale(context):
            self.drag = self._grab(context, build_layout(context), *logo_at)   # held from where it was pressed
        drag = self.drag
        if drag is not None:
            self._drag_to(context, drag, mouse_x, mouse_y)
        elif self.size is not None:
            self._resize(context, self.size, mouse_x)
        else:
            hit = build_layout(context).hit(mouse_x, mouse_y)
            over = hit is not None and hit[1] == self.active
            if over != self.over:
                self.over = over
        tag_redraw()
        return {'RUNNING_MODAL'}

    def _slide_to(self, event, mouse_x):
        """Step the dragged stepper by as many steps as the mouse has gone past the last one (Shift: 5 a step)."""
        slide = self.slide
        steps = int((mouse_x - slide.start_x) / (STEPPER_PX * slide.scale))
        change = steps - slide.done
        if change:
            slide.done = steps
            step = change * (5 if event.shift else 1)
            slide.applied += step
            try:
                slide.run(step)
            except Exception:
                traceback.print_exc()

    def release(self, context, cancel):
        key, drag, over, size, edit, slide = self.active, self.drag, self.over, self.size, self.edit, self.slide
        self.active, self.drag, self.over, self.size, self.edit, self.slide = None, None, False, None, None, None
        if slide is not None:
            if cancel and slide.applied:   # Esc / right-click: back to where the drag began
                try:
                    slide.run(-slide.applied)
                except Exception:
                    traceback.print_exc()
        elif edit is not None:
            edit[0].release(context, cancel)
        elif size is not None:
            if cancel:
                context.window_manager.rigkit_card_w = size.width_before
            _SIZING["region"] = _DRAGGED["region"] = 0
            _keep_card_w(context)
            _animate(STILL)
        elif drag is not None:
            if cancel:
                wm = context.window_manager

                def back():
                    wm.rigkit_hud_side, wm.rigkit_hud_x, wm.rigkit_hud_y = drag.side, drag.x, drag.y

                _swing(context, back)
            _clamp_position(context)
            _keep_card_w(context)
            _DRAGGED["region"] = 0   # the other views catch up
        elif not cancel and over and key not in (None, "bg", "move"):
            action = build_layout(context).actions.get(key)
            if action is not None:
                run_action(context, action, defer=True)
        tag_redraw()


def hit_window(area, window_x, window_y):
    """True if window point (wx, wy) is on the HUD in this 3D view area: other add-ons' modals (Pivot's
    click-to-place) let such clicks through to the HUD instead of acting under it."""
    if area is None or area.type != 'VIEW_3D':
        return False
    for region in area.regions:
        if region.type == 'WINDOW' and region.x <= window_x < region.x + region.width and region.y <= window_y < region.y + region.height:
            try:
                with bpy.context.temp_override(area=area, region=region, space_data=area.spaces.active):
                    if not hud_visible(bpy.context):
                        return False
                    return build_layout(bpy.context, area, region).hit(window_x - region.x, window_y - region.y) is not None
            except Exception:
                traceback.print_exc()
                return False
    return False


def _store_position(context, dock, scale):
    """Remember this place for the dock: from the middle of the edge it belongs to."""
    wm = context.window_manager
    x, y, width, height = dock
    left, bottom, right, top = visible_rect(context.area, context.region)
    if wm.rigkit_hud_side:
        wm.rigkit_hud_x = (x - left if wm.rigkit_hud_side == 'L' else right - x - width) / scale - REST
        wm.rigkit_hud_y = (y + height * 0.5 - (bottom + top) * 0.5) / scale
    else:
        wm.rigkit_hud_x = (x + width * 0.5 - (left + right) * 0.5) / scale
        wm.rigkit_hud_y = (y - bottom) / scale - REST


def _keep_card_w(context):
    """The card's width and the dock's place are kept in the preferences, so they are the same next time."""
    preferences, wm = prefs(), context.window_manager
    if preferences is None:
        return
    now = (wm.rigkit_card_w, wm.rigkit_hud_x, wm.rigkit_hud_y, wm.rigkit_hud_side)
    if any(abs(current - saved) > 0.5 for current, saved in zip(now[:3], (preferences.hud_card_w, preferences.hud_x, preferences.hud_y))) or now[3] != preferences.hud_side:
        preferences.hud_card_w, preferences.hud_x, preferences.hud_y, preferences.hud_side = now
        context.preferences.is_dirty = True
    if (wm.rigkit_hud_folded, wm.rigkit_hud_pick, wm.rigkit_hud_pages) != (preferences.hud_folded, preferences.hud_pick, preferences.hud_pages):
        preferences.hud_folded, preferences.hud_pick, preferences.hud_pages = wm.rigkit_hud_folded, wm.rigkit_hud_pick, wm.rigkit_hud_pages
        context.preferences.is_dirty = True


def _clamp_position(context):
    """Store the position the HUD is really drawn at, so a drag past an edge doesn't leave slack."""
    place = _Place(context, context.area, context.region)
    _store_position(context, place.dock, place.s)


_HOVER = {}  # region pointer -> (hot key, pressed key), written by the gizmo, read by the draw handler
_HANDLER = {"handle": None}


def _draw_hud():
    """The HUD is drawn by a POST_PIXEL handler added after every other Mastery overlay (paths, key handles,
    pivot dots), so they all stay under it; gizmos draw before those handlers. The gizmo only takes the clicks."""
    context = bpy.context
    try:
        if not hud_visible(context):
            return
        folded = 1.0 if context.window_manager.rigkit_hud_folded else 0.0
        if _FOLD["target"] != folded:   # never half of each: that drew the arrow alone, with no dock
            _FOLD.update(target=folded, off=0.0, vel=0.0, start=-1e9)
        region_key = context.region.as_pointer()
        hot, down = _HOVER.get(region_key, (None, None))
        layout, gone = build_layout(context), None
        if layout.card < len(layout.items):
            _LAST[region_key] = layout
        elif time.perf_counter() - _ANIM["close"] < CLOSE_TIME:
            gone = _LAST.get(region_key)
        draw_layout(layout, hot, down, gone)
    except Exception as error:
        print("Mastery HUD: drawing error:", error)


def add_draw_handler():
    """Call once every feature module has registered its own overlays."""
    if _HANDLER["handle"] is None and not bpy.app.background:
        _HANDLER["handle"] = bpy.types.SpaceView3D.draw_handler_add(_draw_hud, (), 'WINDOW', 'POST_PIXEL')


def remove_draw_handler():
    if _HANDLER["handle"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_HANDLER["handle"], 'WINDOW')
        _HANDLER["handle"] = None
    _HOVER.clear()
    _BATCHES.clear()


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
        interaction = self._ui()
        hot = interaction.down_key() if interaction.active is not None else (getattr(self, "rk_hot", None) if self.is_highlight else None)
        try:
            _HOVER[context.region.as_pointer()] = (hot, interaction.down_key())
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
            layout = build_layout(context)
            mouse_x, mouse_y = event.mouse_region_x, event.mouse_region_y
            hit = layout.hit(mouse_x, mouse_y)
            if hit is None:
                return {'PASS_THROUGH'}
            item = next((candidate for candidate in layout.items if candidate.key == hit[1] and candidate.kind == "curve"), None)
            edit = item.d.get("edit") if item is not None else None
            if edit is None or not hasattr(edit, "wheel"):
                return {'PASS_THROUGH'}
            left, bottom, width, height = curve_rect(item, layout.s)
            edit.wheel(context, event, (mouse_x - left) / width, (mouse_y - bottom) / height, 1 if event.type == 'WHEELUPMOUSE' else -1)
            _tag_region(context)
            return {'FINISHED'}
        except Exception:
            traceback.print_exc()
            return {'PASS_THROUGH'}


class RIGKIT_OT_hud_away(bpy.types.Operator):
    """A click in the view off a folded dock and its card closes the tool, so the dock is one tile again; the click
    itself goes on to whatever is under it"""
    bl_idname = "rig_kit.hud_away"
    bl_label = "HUD Click Away"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        try:
            wm = context.window_manager
            if (wm.rigkit_hud_folded and wm.rigkit_tab or _PEEK["on"]) and context.area is not None \
                    and context.area.type == 'VIEW_3D' and context.region is not None and context.region.type == 'WINDOW' \
                    and hud_visible(context) and build_layout(context).hit(event.mouse_region_x, event.mouse_region_y) is None:
                if wm.rigkit_tab:
                    _set_tab(wm, wm.rigkit_tab)
                if _PEEK["on"]:
                    fold(context, True)   # opened by its arrow: back to one tile
                tag_redraw()
        except Exception:
            traceback.print_exc()
        return {'PASS_THROUGH'}


_KEYMAPS = []


def _add_keymaps():
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None:
        return
    keymap = keyconfig.keymaps.new(name="3D View", space_type='VIEW_3D')
    for event_type in ('WHEELUPMOUSE', 'WHEELDOWNMOUSE'):
        _KEYMAPS.append((keymap, keymap.keymap_items.new(RIGKIT_OT_hud_wheel.bl_idname, event_type, 'PRESS', any=True)))
    for event_type in ('LEFTMOUSE', 'RIGHTMOUSE'):
        _KEYMAPS.append((keymap, keymap.keymap_items.new(RIGKIT_OT_hud_away.bl_idname, event_type, 'PRESS', any=True)))


def _remove_keymaps():
    for keymap, keymap_item in _KEYMAPS:
        try:
            keymap.keymap_items.remove(keymap_item)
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
        fold(context, False)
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
        preferences = prefs()
        if preferences is not None:
            col.label(text="HUD Colour")
            col.grid_flow(row_major=True, columns=2, even_columns=True, align=True).prop(preferences, "hud_theme", expand=True)
        col.operator(RIGKIT_OT_hud_reset.bl_idname, icon='LOOP_BACK')
        space = context.space_data
        if space is not None and (not space.show_gizmo or not space.overlay.show_overlays):
            col.label(text="Turn on Overlays and Gizmos to see the HUD.", icon='INFO')


class RIGKIT_PT_credits(bpy.types.Panel):
    bl_label = "Credits"
    bl_idname = "RIGKIT_PT_credits"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_parent_id = "RIGKIT_PT_sidebar"
    bl_order = 1   # under Shortcuts
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from . import credits
        credits.draw(self.layout)


CLASSES = (RIGKIT_GT_hud, RIGKIT_GGT_hud, RIGKIT_OT_hud_wheel, RIGKIT_OT_hud_away, RIGKIT_OT_hud_reset, RIGKIT_PT_sidebar, RIGKIT_PT_credits)

PROPS = {
    "rigkit_hud_show": lambda: bpy.props.BoolProperty(name="Show HUD", default=True, update=_on_redraw),
    "rigkit_hud_scale": lambda: bpy.props.FloatProperty(name="HUD Size", default=1.0, min=0.5, max=2.0, update=_on_scale),
    "rigkit_hud_x": lambda: bpy.props.FloatProperty(default=0.0, options={'SKIP_SAVE'}),
    "rigkit_hud_y": lambda: bpy.props.FloatProperty(default=0.0, options={'SKIP_SAVE'}),
    "rigkit_hud_side": lambda: bpy.props.StringProperty(default="", options={'SKIP_SAVE'}),   # "", "L" or "R"
    # how wide the cards are made by a corner, inside their padding; 0: as wide as they like
    "rigkit_card_w": lambda: bpy.props.FloatProperty(name="Card Width", default=0.0, min=0.0, options={'SKIP_SAVE'}, update=_on_redraw),
    "rigkit_tab": lambda: bpy.props.StringProperty(default="", update=_on_redraw),
    "rigkit_hud_folded": lambda: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'}),   # use fold() to change it
    "rigkit_hud_pick": lambda: bpy.props.StringProperty(default="", options={'SKIP_SAVE'}),   # the tool a folded dock shows
    "rigkit_hud_pages": lambda: bpy.props.StringProperty(default="", options={'SKIP_SAVE'}),   # the last tool of each tile: rig:bones,…
}


def register():
    for name, make in PROPS.items():
        setattr(bpy.types.WindowManager, name, make())
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    preferences = prefs()
    apply_theme(preferences.hud_theme if preferences is not None else 'GRAY')
    _kept()
    bpy.app.handlers.load_post.append(_on_load)
    _add_keymaps()


def _kept():
    """The card width and the dock's place from last time."""
    preferences = prefs()
    if preferences is not None:
        wm = bpy.context.window_manager
        if preferences.hud_scale > 0.0:
            wm.rigkit_hud_scale = preferences.hud_scale
        elif abs(wm.rigkit_hud_scale - 1.0) > 1e-4:   # until 0.19.2 only the running window knew the size: take that one over
            preferences.hud_scale = wm.rigkit_hud_scale
        wm.rigkit_card_w = preferences.hud_card_w
        wm.rigkit_hud_x, wm.rigkit_hud_y = preferences.hud_x, preferences.hud_y
        wm.rigkit_hud_side = preferences.hud_side if preferences.hud_side in ("", "L", "R") else ""
        wm.rigkit_hud_folded, wm.rigkit_hud_pick = preferences.hud_folded, preferences.hud_pick
        wm.rigkit_hud_pages = preferences.hud_pages
        _FOLD.update(target=1.0 if preferences.hud_folded else 0.0, off=0.0, vel=0.0, start=-1e9)


@bpy.app.handlers.persistent
def _on_load(_path):
    """Opening a file gives Blender a new window manager, with none of the dock's settings: put them back."""
    _kept()
    tag_redraw()


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    _remove_keymaps()
    remove_draw_handler()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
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
