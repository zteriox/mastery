# SPDX-License-Identifier: GPL-3.0-or-later
"""Ease: draw how a move speeds up and slows down once, and give it to many keys (zter, 2026-12-22).

The Keys tool's Ease page. Its graph is a move from one key to the next, from the bottom left to the top right, with the
two bezier handles on it; the thin line is the speed. Drag a handle, or pick a preset, and the moves it stands for (around
the playhead, or between the selected keys) ease like that, each over its own length and height. The poses and their
frames stay. Bounce and Elastic are Blender's own, which Roblox has too.
The idea is IcedDog's Bezier Curve Editor; the code is new.
"""
import functools
import json
import math
from typing import NamedTuple

import bpy

from . import curves, hud, keys
from .controls import rig_of


class Shape(NamedTuple):
    """kind: BEZIER (x1, y1, x2, y2: its handles, a move being 0..1 both ways), ELASTIC or BOUNCE (backwards: at the start)."""
    kind: str = 'BEZIER'
    x1: float = 0.35
    y1: float = 0.0
    x2: float = 0.65
    y2: float = 1.0
    backwards: bool = False


PRESETS = (("Smooth", Shape()), ("Strong smooth", Shape('BEZIER', .7, 0, .3, 1)), ("Even speed", Shape('BEZIER', 1 / 3, 1 / 3, 2 / 3, 2 / 3)),
           ("Start slow", Shape('BEZIER', .55, 0, .85, .5)), ("End slow", Shape('BEZIER', .15, .5, .45, 1)),
           ("Snap", Shape('BEZIER', .05, .85, .2, 1)), ("Wind up", Shape('BEZIER', .4, -.45, .6, 1)),
           ("Overshoot", Shape('BEZIER', .3, .4, .5, 1.45)), ("Bounce", Shape('BOUNCE')), ("Elastic", Shape('ELASTIC')))
POINTS = 96   # steps of the drawn line


# ---------------------------------------------------------------- the shape

def _bounce(t):
    for end, middle, low in ((1, 0, 0), (2, 1.5, .75), (2.5, 2.25, .9375), (2.75, 2.625, .984375)):
        if t < end / 2.75:
            return 7.5625 * (t - middle / 2.75) ** 2 + low
    return 1.0


def value_at(shape, x):
    """How far the move is (0..1, or past it) when x of its time has gone."""
    if x <= 0.0 or x >= 1.0:
        return float(x >= 1.0)
    if shape.kind != 'BEZIER':
        t = 1.0 - x if shape.backwards else x
        out = _bounce(t) if shape.kind == 'BOUNCE' else 2 ** (-10 * t) * math.sin((t - .075) * 2 * math.pi / .3) + 1
        return 1.0 - out if shape.backwards else out

    def along(a, b, t):
        return 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t ** 3
    low, high = 0.0, 1.0
    for _ in range(30):
        middle = (low + high) / 2
        low, high = (middle, high) if along(shape.x1, shape.x2, middle) < x else (low, middle)
    return along(shape.y1, shape.y2, (low + high) / 2)


@functools.lru_cache(maxsize=64)
def drawn(shape):
    """-> (its values, its speed from 0 to 1) at even steps."""
    values = [value_at(shape, i / POINTS) for i in range(POINTS + 1)]
    speeds = [abs(b - a) for a, b in zip(values, values[1:])]
    fastest = max(speeds) or 1.0
    return values, [speed / fastest for speed in speeds]


def flipped(shape):
    """The same ease from the other end: a slow start becomes a slow end."""
    if shape.kind != 'BEZIER':
        return shape._replace(backwards=not shape.backwards)
    return Shape('BEZIER', 1 - shape.x2, 1 - shape.y2, 1 - shape.x1, 1 - shape.y1)


def current():
    settings = bpy.context.window_manager.rigkit_ease
    return Shape(settings.kind, settings.x1, settings.y1, settings.x2, settings.y2, settings.backwards)


def choose(shape):
    settings = bpy.context.window_manager.rigkit_ease
    for name, value in shape._asdict().items():
        setattr(settings, name, value)


def _same(a, b):
    if a.kind != b.kind or a.kind != 'BEZIER':
        return a.kind == b.kind and a.backwards == b.backwards
    return all(abs(x - y) < 0.006 for x, y in zip(a[1:5], b[1:5]))


# ---------------------------------------------------------------- your own presets

_UNSAVED = {"text": ""}   # where they go when Mastery runs without its preferences


def _prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon is not None else None


def saved():
    """{name: Shape}: the ones you saved."""
    preferences = _prefs()
    found = {}
    try:
        for name, values in json.loads((preferences.eases if preferences is not None else _UNSAVED["text"]) or "{}").items():
            found[str(name)] = Shape(str(values[0]), *(float(value) for value in values[1:5]), bool(values[5]))
    except (ValueError, TypeError, IndexError, AttributeError) as error:
        print("Mastery: the saved eases could not be read:", error)
    return found


def _save(eases):
    text, preferences = json.dumps(eases), _prefs()
    if preferences is not None:
        preferences.eases = text   # (keep.py writes it to its file)
    else:
        _UNSAVED["text"] = text


def named(shape):
    """-> (the preset's name or "", whether it is one of yours)"""
    for own, eases in ((True, saved().items()), (False, PRESETS)):
        for name, ease in eases:
            if _same(ease, shape):
                return name, own
    return "", False


# ---------------------------------------------------------------- the keys

def moves(context):
    """What the ease goes on: [(curve, the index of the key it starts at)]."""
    obj = rig_of(context)
    if obj is None or keys.is_stepped(obj):
        return []
    found, frame, here = [], context.scene.frame_current_final, context.window_manager.rigkit_ease.where == 'HERE'
    for fcurve in curves.bone_fcurves(obj, context.window_manager.rigkit_keys.selected):
        points = fcurve.keyframe_points
        if fcurve.lock or len(points) < 2:
            continue
        if here:
            if points[0].co.x <= frame <= points[-1].co.x:
                found.append((fcurve, max(0, min(len(points) - 2, sum(key.co.x <= frame for key in points) - 1))))
            continue
        chosen = [i for i, key in enumerate(points) if key.select_control_point]
        if len(chosen) == 1 and chosen[0] < len(points) - 1:   # one key: the move that leaves it
            found.append((fcurve, chosen[0]))
        found += [(fcurve, i) for i, following in zip(chosen, chosen[1:]) if following == i + 1]
    return found


def give(context, on, shape):
    """Ease these moves like that. The keys stay where they are, and so does the motion on either side."""
    for fcurve, i in on:
        key, following = fcurve.keyframe_points[i], fcurve.keyframe_points[i + 1]
        key.interpolation = shape.kind
        if shape.kind != 'BEZIER':
            key.easing = 'EASE_IN' if shape.backwards else 'EASE_OUT'
            key.amplitude, key.period = abs(following.co.y - key.co.y), 0.0   # its swing goes by the move's own height and length
            continue
        for handled in (key, following):
            handled.handle_left_type = handled.handle_right_type = 'FREE'
        (x, y), (x_to, y_to) = key.co, following.co
        key.handle_right = (x + shape.x1 * (x_to - x), y + shape.y1 * (y_to - y))
        following.handle_left = (x + shape.x2 * (x_to - x), y + shape.y2 * (y_to - y))
    for fcurve in {curve.as_pointer(): curve for curve, _i in on}.values():
        fcurve.update()
    keys.KeyGraph._changed(context, rig_of(context))


def _as_it_was(on):
    """The keys of these moves, to put them back."""
    def one(key):
        return (key.interpolation, key.easing, key.amplitude, key.period, key.handle_left_type, key.handle_right_type, tuple(key.handle_left), tuple(key.handle_right))
    return [(fcurve, j, one(fcurve.keyframe_points[j])) for fcurve, i in on for j in (i, i + 1)]


def _put_back(context, was):
    for fcurve, i, (interpolation, easing, amplitude, period, left_type, right_type, left, right) in was:
        key = fcurve.keyframe_points[i]
        key.interpolation, key.easing, key.handle_left_type, key.handle_right_type = interpolation, easing, left_type, right_type
        key.amplitude, key.period, key.handle_left, key.handle_right = amplitude, period, left, right
    for fcurve, _i, _was in was:
        fcurve.update()
    keys.KeyGraph._changed(context, rig_of(context))


def read(on):
    """The ease the biggest of these moves has now, or None when it isn't one the graph can show."""
    def reach(move):
        points = move[0].keyframe_points
        return abs(points[move[1] + 1].co.y - points[move[1]].co.y)
    move = max(on, key=reach, default=None)
    if move is None or reach(move) < 1e-6:
        return None
    key, following = move[0].keyframe_points[move[1]], move[0].keyframe_points[move[1] + 1]
    if key.interpolation in {'BOUNCE', 'ELASTIC'}:
        return Shape(key.interpolation, backwards=key.easing == 'EASE_IN')
    if key.interpolation == 'LINEAR':
        return dict(PRESETS)["Even speed"]
    if key.interpolation != 'BEZIER':
        return None
    (x, y), wide, tall = key.co, following.co.x - key.co.x, following.co.y - key.co.y
    return Shape('BEZIER', min(1.0, max(0.0, (key.handle_right.x - x) / wide)), (key.handle_right.y - y) / tall,
                 min(1.0, max(0.0, (following.handle_left.x - x) / wide)), (following.handle_left.y - y) / tall)


# ---------------------------------------------------------------- the graph

class EaseGraph:
    """The Ease page's graph for the mouse (hud.py gives it presses as keys.KeyGraph gets them). Press anywhere: the
    nearest handle comes there and follows. Shift: finer. Ctrl: in steps of a tenth. Esc or right-click: put it back."""

    PICK = 12.0   # pixels: this near a handle, it is held where it is

    def __init__(self):
        self.held = None   # while a handle is dragged

    def view(self, shape):
        """The values from the graph's bottom to its top."""
        values = drawn(shape)[0] + ([shape.y1, shape.y2] if shape.kind == 'BEZIER' else [])
        low, high = min(-0.12, min(values) - 0.05), max(1.12, max(values) + 0.05)
        return (min(low, self.held["view"][0]), max(high, self.held["view"][1])) if self.held else (low, high)

    def picture(self, shape):
        """-> (the line, the handles, what else is drawn, the levels of the two keys), all in 0..1"""
        low, high = self.view(shape)

        def up(value):
            return (value - low) / (high - low)
        values, speeds = drawn(shape)
        lines = [([((i + .5) / POINTS, up(0) + speed * (up(1) - up(0)) * .6) for i, speed in enumerate(speeds)], "faint", 1.0)]
        handles = []
        if shape.kind == 'BEZIER':
            handles = [(shape.x1, up(shape.y1), False), (shape.x2, up(shape.y2), False)]
            lines += [([(0.0, up(0)), handles[0][:2]], "soft", 1.0), ([(1.0, up(1)), handles[1][:2]], "soft", 1.0)]
        return [(i / POINTS, up(value)) for i, value in enumerate(values)], handles, lines, (up(0), up(1))

    def lit(self, handles, mouse, rect, scale):
        if self.held is not None:
            return self.held["which"]
        if mouse is None or not handles:
            return None
        return self._nearest(handles, mouse, rect)[1]

    @staticmethod
    def _nearest(handles, mouse, rect):
        left, bottom, width, height = rect
        return min((math.hypot(left + x * width - mouse[0], bottom + y * height - mouse[1]), i) for i, (x, y, _now) in enumerate(handles))

    def press(self, context, event, across, up, rect, scale):
        shape = current()
        before, low_high = shape, self.view(shape)
        if shape.kind != 'BEZIER':   # a press on Bounce or Elastic: a curve to draw on again
            shape = dict(PRESETS)["Smooth"]
            choose(shape)
        handles = self.picture(shape)[1]
        distance, which = self._nearest(handles, (event.mouse_region_x, event.mouse_region_y), rect)
        value = low_high[0] + up * (low_high[1] - low_high[0])
        at = shape[1 + 2 * which:3 + 2 * which] if distance < self.PICK * scale else (across, value)
        on = moves(context) if context.window_manager.rigkit_ease.live else []
        self.held = {"which": which, "view": low_high, "before": before, "on": on, "was": _as_it_was(on), "moved": False,
                     "span": low_high[1] - low_high[0], "anchor": (across, up, *at), "at": at, "fine": False}
        if at == (across, value):
            self._to(context, at)

    def _to(self, context, at):
        held = self.held
        held["at"], held["moved"] = at, True
        x, y = min(1.0, max(0.0, at[0])), min(3.0, max(-2.0, at[1]))
        choose(current()._replace(**({"x1": x, "y1": y} if held["which"] == 0 else {"x2": x, "y2": y})))
        if held["on"]:
            give(context, held["on"], current())

    def move(self, context, event, across, up):
        held = self.held
        if held is None:
            return
        if event.shift != held["fine"]:   # the drag carries on from where it is
            held["fine"], held["anchor"] = event.shift, (across, up, *held["at"])
        from_across, from_up, x, y = held["anchor"]
        gain = 0.1 if held["fine"] else 1.0
        x, y = x + (across - from_across) * gain, y + (up - from_up) * held["span"] * gain
        self._to(context, (round(x, 1), round(y, 1)) if event.ctrl else (x, y))
        hud.tag_redraw()

    def release(self, context, cancel):
        held, self.held = self.held, None
        if held is None:
            return
        if cancel:
            choose(held["before"])
            _put_back(context, held["was"])
        elif held["moved"] and held["on"]:
            keys._undo("Ease keys")
        hud.tag_redraw()


GRAPH = EaseGraph()


# ---------------------------------------------------------------- operators

def _use(context, shape):
    """Show this ease, and with Live on give it to the keys. -> how many moves got it"""
    choose(shape)
    on = moves(context) if context.window_manager.rigkit_ease.live else []
    give(context, on, shape) if on else None
    hud.tag_redraw()
    return len(on)


_items = []


def _preset_items(_self, _context):
    _items[:] = [(name, name, "") for name, _shape in PRESETS] + [("*" + name, "%s  ·  yours" % name, "") for name in saved()]
    return _items


class RIGKIT_OT_ease_preset(bpy.types.Operator):
    """Pick an ease: ready ones, and the ones you saved"""
    bl_idname = "rig_kit.ease_preset"
    bl_label = "Ease Presets"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "preset"

    preset: bpy.props.EnumProperty(name="Ease", items=_preset_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        own = self.preset.startswith("*")
        _use(context, saved()[self.preset[1:]] if own else dict(PRESETS)[self.preset])
        return {'FINISHED'}


class RIGKIT_OT_ease_apply(bpy.types.Operator):
    """Ease these moves like the graph. The keys keep their poses and frames"""
    bl_idname = "rig_kit.ease_apply"
    bl_label = "Ease Keys"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(moves(context))

    def execute(self, context):
        on = moves(context)
        give(context, on, current())
        self.report({'INFO'}, "Eased %d parts" % len({curves.bone_of(fcurve) for fcurve, _i in on}))
        return {'FINISHED'}


class RIGKIT_OT_ease_flip(bpy.types.Operator):
    """Turn the ease around: a slow start becomes a slow end"""
    bl_idname = "rig_kit.ease_flip"
    bl_label = "Flip Ease"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        _use(context, flipped(current()))
        return {'FINISHED'}


class RIGKIT_OT_ease_read(bpy.types.Operator):
    """Put the ease these keys have now on the graph, to change it or give it to others"""
    bl_idname = "rig_kit.ease_read"
    bl_label = "Ease From Keys"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return bool(moves(context))

    def execute(self, context):
        shape = read(moves(context))
        if shape is None:
            self.report({'WARNING'}, "These keys hold still or jump: there is no ease to read")
            return {'CANCELLED'}
        choose(shape)
        hud.tag_redraw()
        return {'FINISHED'}


class RIGKIT_OT_ease_save(bpy.types.Operator):
    """Keep this ease as a preset of yours, in every file"""
    bl_idname = "rig_kit.ease_save"
    bl_label = "Save Ease"

    name: bpy.props.StringProperty(name="Name", default="My ease")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=240, confirm_text="Save")

    def execute(self, context):
        name = self.name.strip()
        if not name:
            return {'CANCELLED'}
        if name in saved():
            self.report({'WARNING'}, "You have an ease called %s already" % name)
            return {'CANCELLED'}
        _save({**saved(), name: current()})
        hud.tag_redraw()
        self.report({'INFO'}, "Saved %s" % name)
        return {'FINISHED'}


class RIGKIT_OT_ease_forget(bpy.types.Operator):
    """Delete this preset of yours. Keys that have it keep it"""
    bl_idname = "rig_kit.ease_forget"
    bl_label = "Delete Ease"

    @classmethod
    def poll(cls, context):
        return named(current())[1]

    def execute(self, context):
        name = named(current())[0]
        _save({other: shape for other, shape in saved().items() if other != name})
        hud.tag_redraw()
        self.report({'INFO'}, "Deleted %s" % name)
        return {'FINISHED'}


class RigKitEase(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(items=[(kind, kind.title(), "") for kind in ('BEZIER', 'ELASTIC', 'BOUNCE')])
    x1: bpy.props.FloatProperty(default=Shape().x1)
    y1: bpy.props.FloatProperty(default=Shape().y1)
    x2: bpy.props.FloatProperty(default=Shape().x2)
    y2: bpy.props.FloatProperty(default=Shape().y2)
    backwards: bpy.props.BoolProperty()
    live: bpy.props.BoolProperty(name="Live", default=True, description="The keys follow the graph while you change it")
    where: bpy.props.EnumProperty(items=[('HERE', "At playhead", ""), ('KEYS', "Selected keys", "")])


# ---------------------------------------------------------------- the Keys card's Ease page

def build(builder, context, scope):
    settings, obj, shape = context.window_manager.rigkit_ease, rig_of(context), current()
    on = moves(context)
    name, own = named(shape)
    line, handles, lines, levels = GRAPH.picture(shape)
    numbers = "%.2f, %.2f, %.2f, %.2f" % shape[1:5]
    builder.block("Ease · " + (numbers if GRAPH.held or not name else name), 250.0)
    builder.curve(line, handles, None, rows=4, edit=GRAPH, key="graph:ease", lines=lines, levels=levels)
    builder.block("Shape", 200.0)
    builder.buttons([("ease:preset", "Presets  ▾", ("op", "rig_kit.ease_preset", {}), {})])
    builder.buttons([("ease:flip", "Flip it", ("op", "rig_kit.ease_flip", {}), {})])
    builder.buttons([("ease:read", "Take it from the keys", ("op", "rig_kit.ease_read", {}), {} if on else {"disabled": True})])
    if own:
        builder.buttons([("ease:forget", "Delete preset", ("op", "rig_kit.ease_forget", {}), {})])
    else:
        builder.buttons([("ease:save", "Save as preset", ("op", "rig_kit.ease_save", {}), {"disabled": True} if name else {})])
    parts = len({curves.bone_of(fcurve) for fcurve, _i in on})
    if on:
        first = min(fcurve.keyframe_points[i].co.x for fcurve, i in on)
        last = max(fcurve.keyframe_points[i + 1].co.x for fcurve, i in on)
        title = "On %d %s, frames %d to %d" % (parts, "part" if parts == 1 else "parts", round(first), round(last))
    else:
        title = "Stepped is on" if obj is not None and keys.is_stepped(obj) else "On no keys"
    builder.block(title, 250.0)
    builder.segmented("ease:where", (('HERE', "At playhead"), ('KEYS', "Selected keys")), settings.where,
                      lambda value: setattr(settings, "where", value))
    builder.segmented(*scope)
    builder.switch("ease:live", "Keys follow the graph", settings.live, lambda: setattr(settings, "live", not settings.live))
    builder.buttons([("ease:apply", "Ease these keys", ("op", "rig_kit.ease_apply", {}), {"style": "primary"} if on else {"disabled": True})])
    if not on:
        builder.note("Put the playhead between two keys of the rig." if settings.where == 'HERE' else
                     "Select two or more keys in the Dope Sheet or the Graph Editor.")


CLASSES = (RigKitEase, RIGKIT_OT_ease_preset, RIGKIT_OT_ease_apply, RIGKIT_OT_ease_flip, RIGKIT_OT_ease_read,
           RIGKIT_OT_ease_save, RIGKIT_OT_ease_forget)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.rigkit_ease = bpy.props.PointerProperty(type=RigKitEase)


def unregister():
    if hasattr(bpy.types.WindowManager, "rigkit_ease"):
        del bpy.types.WindowManager.rigkit_ease
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
