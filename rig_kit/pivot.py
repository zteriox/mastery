"""Pivot: Mastery's home for Bone Pivot Presets (was the standalone add-on, v1.3).

Save pivot points on a bone (heel, toe, sword tip, the edge of a box...) and switch
which one R, S and the transform gizmo turn the bone around. Each bone's list starts
with its Original Pivot (its head, Blender's normal pivot); added pivots go under it.

Switching never adds keyframes. A pivot only decides *how* you pose: an added pivot
moves the 3D cursor onto the chosen point and sets Blender's Pivot Point to it; the
Original Pivot sets Pivot Point to Individual Origins, so every selected bone turns
around its own head wherever the cursor is. While the add-on is off or you're out of
Pose Mode, your own Pivot Point setting and cursor are handed back.

Placing a pivot by clicking shows snap dots on the part that moves with the bone (its
corners, edge middles, face centres and centre) and on the bone (joint, middle, tail):
a click near a dot puts the pivot exactly there. Ctrl+click places it freely. The pose
you make is stored in the bone's own location / rotation like any other pose. Every
property this add-on adds is non-animatable, so neither auto-keying nor a keying
set can key it.
"""

# Moved into Mastery unchanged in behaviour: same operators (pose.bone_pivot_*), same saved data
# (PoseBone.bone_pivots, Scene.bone_pivots), same Alt+. pie, so pivots saved with the standalone add-on load as
# they were. Still runs standalone (the old tests load this file by path); the HUD panel only exists in Mastery.

import math

import blf
import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import AddonPreferences, Menu, Operator, Panel, PropertyGroup, UIList
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

ADDON_ID = __package__ or __name__

# Never animatable: nothing this add-on stores can be keyed, by hand, by auto-key or by a keying set.
NO_ANIM = set()

# Every bone's list starts with its own pivot (the head, where Blender normally turns it).
ORIGINAL_NAME = "Original Pivot"

PIE_MENU = "BPP_MT_pie"


# ---------------------------------------------------------------------------
# Where the pivot is
# ---------------------------------------------------------------------------

def active_pose_bone(obj):
    """The bone whose pivot is in use: the active bone of an armature in Pose Mode."""
    if obj is None or obj.type != 'ARMATURE' or obj.mode != 'POSE':
        return None
    bone = obj.data.bones.active
    return obj.pose.bones.get(bone.name) if bone else None


def has_original(pb):
    s = pb.bone_pivots
    return len(s.pivots) > 0 and s.pivots[0].is_original


def ensure_original(pb):
    """Make sure the bone's list starts with its Original Pivot. False if the bone can't be edited (linked)."""
    if has_original(pb):
        return True
    s = pb.bone_pivots
    try:
        old_count, old_active = len(s.pivots), s.active_index
        p = s.pivots.add()
        p.name = ORIGINAL_NAME
        p.is_original = True
        s.pivots.move(len(s.pivots) - 1, 0)
        # Pivots saved before the Original row existed keep the one that was in use.
        s.active_index = old_active + 1 if 0 <= old_active < old_count else 0
    except (AttributeError, RuntimeError, TypeError):
        return False
    return True


def custom_index(pb):
    """Index of the added pivot in use, or -1 when the Original Pivot is."""
    s = pb.bone_pivots
    i = s.active_index
    return i if 0 <= i < len(s.pivots) and not s.pivots[i].is_original else -1


def local_pivot(pb):
    """The pivot in use, in the bone's own space (Y runs along the bone).

    None means the Original Pivot (the head), where Blender already turns a bone, so nothing needs steering.
    """
    i = custom_index(pb)
    return Vector(pb.bone_pivots.pivots[i].offset) if i >= 0 else None


def pivot_name(pb):
    i = custom_index(pb)
    return pb.bone_pivots.pivots[i].name if i >= 0 else ORIGINAL_NAME


_cant_edit = set()
_ensure_queued = set()


def ensure_original_later(obj, pb):
    """From a draw call (which may not write data): add the Original row right after drawing."""
    key = (obj.name, pb.name)
    if key in _ensure_queued or key in _cant_edit:
        return
    _ensure_queued.add(key)

    def run():
        _ensure_queued.discard(key)
        o = bpy.data.objects.get(key[0])
        b = o.pose.bones.get(key[1]) if o is not None and o.pose else None
        if b is not None and not ensure_original(b):
            _cant_edit.add(key)
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
        return None

    bpy.app.timers.register(run, first_interval=0.0)


def to_world(obj, pb, local):
    return obj.matrix_world @ (pb.matrix @ Vector(local))


def to_bone_space(obj, pb, world):
    return pb.matrix.inverted_safe() @ (obj.matrix_world.inverted_safe() @ Vector(world))


def unique_name(s, base):
    names = {p.name for p in s.pivots}
    if base not in names:
        return base
    n = 2
    while f"{base} {n}" in names:
        n += 1
    return f"{base} {n}"


def add_pivot(context, pb, base_name, local):
    """Add a pivot under the Original Pivot and switch to it."""
    ensure_original(pb)
    s = pb.bone_pivots
    name = unique_name(s, base_name)
    p = s.pivots.add()
    p.name = name
    p.offset = local
    s.active_index = len(s.pivots) - 1
    context.scene.bone_pivots.enabled = True
    return p


# ---------------------------------------------------------------------------
# Steering Blender's pivot (the 3D cursor + Pivot Point setting)
# ---------------------------------------------------------------------------

_last_sig = None   # what the cursor was last put on; lets a hand-placed cursor stay until the pose changes
_busy = False


# ---------------------------------------------------------------------------
# Snap points: where pivots usually go
# ---------------------------------------------------------------------------

MAX_SCAN_VERTS = 200000  # skinned meshes bigger than this aren't scanned for snap points


def _side_of(name):
    n = name.lower().replace("_", ".").replace("-", ".")
    if n.startswith("right") or n.endswith((".r", ".right")) or " right" in n:
        return 'R'
    if n.startswith("left") or n.endswith((".l", ".left")) or " left" in n:
        return 'L'
    return None


def rig_facing(obj):
    """+1 when the character's right is +X and it faces +Y (Roblox imports); -1 for Blender's own (faces -Y)."""
    xs = {'R': [], 'L': []}
    for b in obj.data.bones:
        side = _side_of(b.name)
        if side:
            xs[side].append(b.head_local.x)
    if xs['R'] and xs['L']:
        r, l = sum(xs['R']) / len(xs['R']), sum(xs['L']) / len(xs['L'])
        if abs(r - l) > 1e-6:
            return 1 if r > l else -1
    return -1


def _follows_bone(o, obj, pb):
    if o.parent == obj and o.parent_type == 'BONE' and o.parent_bone == pb.name:
        return True
    return any(c.type in {'CHILD_OF', 'COPY_TRANSFORMS'} and not c.mute and c.influence > 0.5
               and getattr(c, "target", None) == obj and getattr(c, "subtarget", "") == pb.name
               for c in o.constraints)


def _box(cos):
    lo = Vector((min(c[0] for c in cos), min(c[1] for c in cos), min(c[2] for c in cos)))
    hi = Vector((max(c[0] for c in cos), max(c[1] for c in cos), max(c[2] for c in cos)))
    return lo, hi


def bone_parts(context, obj, pb):
    """The meshes that move with this bone, as (object, box space -> world matrix, box min, box max).

    A part is a mesh parented to the bone or held by a Child Of / Copy Transforms on it, or the
    vertices of a skinned mesh that mostly follow the bone (its vertex group, weight >= 0.5).
    """
    parts = []
    for o in context.view_layer.objects:
        if o.type != 'MESH' or not o.visible_get():
            continue
        if _follows_bone(o, obj, pb):
            parts.append((o, o.matrix_world.copy(), *_box([tuple(c) for c in o.bound_box])))
            continue
        vg = o.vertex_groups.get(pb.name)
        if vg is None or len(o.data.vertices) > MAX_SCAN_VERTS:
            continue
        if not any(m.type == 'ARMATURE' and m.object == obj and m.show_viewport for m in o.modifiers):
            continue
        gi = vg.index
        cos = [v.co for v in o.data.vertices if any(g.group == gi and g.weight >= 0.5 for g in v.groups)]
        if cos:
            # Rest-pose vertices, carried along the way the armature deforms them.
            deform = (obj.matrix_world @ pb.matrix @ pb.bone.matrix_local.inverted()
                      @ obj.matrix_world.inverted() @ o.matrix_world)
            parts.append((o, deform, *_box(cos)))
    return parts


def part_size(part):
    _o, m, lo, hi = part
    return ((m @ hi) - (m @ lo)).length


def _base_name(name):
    head, dot, tail = name.rpartition(".")
    return head if dot and tail.isdigit() else name


def part_rank(pb, part):
    """Which part's dots come up first: one named like the bone (Head.001 for Head), then the biggest."""
    return (_base_name(part[0].name).lower() != pb.name.lower(), -part_size(part))


def part_snap_points(obj, pb, part):
    """The part's box: centre, face centres, edge middles and corners, named the way a person would."""
    _o, m, lo, hi = part
    c, h = (lo + hi) * 0.5, (hi - lo) * 0.5
    to_rest = pb.bone.matrix_local @ pb.matrix.inverted() @ obj.matrix_world.inverted()
    facing = rig_facing(obj)
    pts = [m @ Vector((c.x + sx * h.x, c.y + sy * h.y, c.z + sz * h.z))
           for sx in (-1, 0, 1) for sy in (-1, 0, 1) for sz in (-1, 0, 1)]
    centre = to_rest @ (m @ c)
    offs = [(to_rest @ p) - centre for p in pts]
    ext = [max(abs(d[k]) for d in offs) for k in range(3)]
    out = []
    for p, d in zip(pts, offs):
        if any((p - q).length < 1e-5 for q, _n in out):
            continue  # a flat part: points that land on each other
        on = [ext[k] > 1e-5 and abs(d[k]) > 0.3 * ext[k] for k in range(3)]
        words = []
        if on[2]:
            words.append("top" if d.z > 0 else "bottom")
        if on[1]:
            words.append("front" if d.y * facing > 0 else "back")
        if on[0]:
            words.append("right" if d.x * facing > 0 else "left")
        if not words:
            name = "Center"
        else:
            name = " ".join(words) + ("", " face", " edge", " corner")[len(words)]
            name = name[0].upper() + name[1:]
        out.append((p, name))
    return out


def bone_snap_points(obj, pb):
    return [(to_world(obj, pb, (0.0, 0.0, 0.0)), "Joint"),
            (to_world(obj, pb, (0.0, pb.bone.length * 0.5, 0.0)), "Bone middle"),
            (to_world(obj, pb, (0.0, pb.bone.length, 0.0)), "Bone tail")]


def _upgrade_state(scene):
    """Files saved by 1.0 / 1.1 while steering: back then the cursor was always on the pivot."""
    st = scene.bone_pivots
    if st.overriding and not st.applied_pivot:
        st.applied_pivot = 'CURSOR'
        st.cursor_at = scene.cursor.location
        st.cursor_placed = True


def own_cursor(scene):
    """Where the user's 3D cursor is, also while it is lent to a bone's pivot."""
    st = scene.bone_pivots
    lent = st.cursor_placed and (scene.cursor.location - Vector(st.cursor_at)).length < 1e-5
    return Vector(st.saved_cursor) if lent else scene.cursor.location.copy()


def _give_back_cursor(scene):
    """Put the user's 3D cursor back where it was, unless they moved it themselves since."""
    st = scene.bone_pivots
    if st.cursor_placed and (scene.cursor.location - Vector(st.cursor_at)).length < 1e-5:
        scene.cursor.location = st.saved_cursor
    st.cursor_placed = False


def _release(scene):
    """Give the user back their own Pivot Point setting and 3D cursor."""
    st = scene.bone_pivots
    if not st.overriding:
        return
    st.overriding = False
    ts = scene.tool_settings
    if ts.transform_pivot_point == st.applied_pivot and st.saved_pivot:
        try:
            ts.transform_pivot_point = st.saved_pivot
        except TypeError:
            pass
    _give_back_cursor(scene)


def _sync(scene, refresh):
    global _last_sig
    st = scene.bone_pivots
    ts = scene.tool_settings
    _upgrade_state(scene)
    view_layer = bpy.context.view_layer if bpy.context.scene == scene else None
    obj = view_layer.objects.active if view_layer else None
    pb = active_pose_bone(obj)
    if pb is not None:
        ensure_original(pb)
    if not st.enabled:
        pb = None

    if pb is None:
        _last_sig = None
        _release(scene)
        return

    if st.overriding and ts.transform_pivot_point != st.applied_pivot:
        # The user picked another Pivot Point (e.g. from the "." pie): step aside instead of fighting them.
        st.overriding = False
        _give_back_cursor(scene)
        _last_sig = None
        st.enabled = False
        return

    local = local_pivot(pb)
    sig = (obj.name, pb.name, None if local is None else tuple(round(v, 6) for v in local))
    if st.overriding and not refresh and sig == _last_sig:
        return  # nothing about the pivot changed (e.g. the user only moved the 3D cursor)
    _last_sig = sig

    if not st.overriding:
        st.saved_pivot = ts.transform_pivot_point
        st.overriding = True

    if local is None:
        # Original Pivot: every selected bone turns around its own head, wherever the 3D cursor is.
        st.applied_pivot = 'INDIVIDUAL_ORIGINS'
        if ts.transform_pivot_point != 'INDIVIDUAL_ORIGINS':
            ts.transform_pivot_point = 'INDIVIDUAL_ORIGINS'
        _give_back_cursor(scene)
        return

    st.applied_pivot = 'CURSOR'
    if ts.transform_pivot_point != 'CURSOR':
        ts.transform_pivot_point = 'CURSOR'
    if not st.cursor_placed:
        st.saved_cursor = scene.cursor.location  # where the user had it, to put it back later
    target = to_world(obj, pb, local)
    if (scene.cursor.location - target).length > 1e-6:
        scene.cursor.location = target
    st.cursor_at = target
    st.cursor_placed = True


def sync(scene, refresh=True):
    """Steer Blender's pivot to the active bone's chosen pivot (or hand it back when the add-on is off)."""
    global _busy
    if _busy or scene is None or _baking():
        return
    _busy = True
    try:
        _sync(scene, refresh)
    finally:
        _busy = False


def _on_change(self, context):
    sync(context.scene)


def _redraw(self, context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


@persistent
def _on_depsgraph(scene, depsgraph):
    if _busy:
        return
    view_layer = bpy.context.view_layer
    obj = view_layer.objects.active if view_layer else None
    pose_changed = False
    if obj is not None and obj.type == 'ARMATURE':
        for update in depsgraph.updates:
            original = update.id.original
            if original == obj or original == obj.data:
                pose_changed = True
                break
    sync(scene, refresh=pose_changed)


@persistent
def _on_frame(scene, depsgraph=None):
    sync(scene)


@persistent
def _on_load(*_args):
    global _last_sig
    _last_sig = None


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

class BPP_Pivot(PropertyGroup):
    name: StringProperty(name="Name", default="Pivot", options=NO_ANIM)
    offset: FloatVectorProperty(
        name="Position",
        description="Where the pivot sits in the bone's own space (Y runs along the bone, from head to tail)",
        size=3, subtype='TRANSLATION', unit='LENGTH', options=NO_ANIM, update=_on_change,
    )
    # The first row of every list: the bone's own pivot (its head). Can't be moved, renamed or removed.
    is_original: BoolProperty(default=False, options={'HIDDEN'})


class BPP_BonePivots(PropertyGroup):
    pivots: CollectionProperty(type=BPP_Pivot, options=NO_ANIM)
    active_index: IntProperty(
        name="Pivot in Use", description="The pivot this bone turns around (0: its Original Pivot)",
        default=0, min=0, options=NO_ANIM, update=_on_change,
    )


class BPP_SceneSettings(PropertyGroup):
    enabled: BoolProperty(
        name="Use Bone Pivots",
        description="R, S and the gizmo turn the active bone around its chosen pivot",
        default=True, options=NO_ANIM, update=_on_change,
    )
    show_markers: BoolProperty(
        name="Show Pivots", description="Draw the active bone's pivots in the viewport",
        default=True, options=NO_ANIM, update=_redraw,
    )
    # Bookkeeping: what to hand back when the add-on stops steering the pivot.
    overriding: BoolProperty(default=False, options={'HIDDEN'})
    saved_pivot: StringProperty(default="", options={'HIDDEN'})
    applied_pivot: StringProperty(default="", options={'HIDDEN'})  # the Pivot Point the add-on last set
    saved_cursor: FloatVectorProperty(size=3, subtype='TRANSLATION', options={'HIDDEN'})
    cursor_placed: BoolProperty(default=False, options={'HIDDEN'})  # the add-on has the cursor on a pivot
    cursor_at: FloatVectorProperty(size=3, subtype='TRANSLATION', options={'HIDDEN'})


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class _BonePoll:
    @classmethod
    def poll(cls, context):
        return active_pose_bone(context.active_object) is not None


class BPP_OT_set(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_set"
    bl_label = "Use Pivot"
    bl_options = {'UNDO'}

    index: IntProperty(default=0, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, props):
        if props.index == 0:
            return "Turn the bone around its Original Pivot (its head), like Blender normally does"
        return "Turn the bone around this pivot. Switching adds no keyframes"

    def execute(self, context):
        pb = active_pose_bone(context.active_object)
        ensure_original(pb)
        s = pb.bone_pivots
        s.active_index = self.index if 0 <= self.index < len(s.pivots) else 0
        context.scene.bone_pivots.enabled = True
        sync(context.scene)
        self.report({'INFO'}, f"{pb.name} turns around: {pivot_name(pb)}")
        return {'FINISHED'}


class BPP_OT_place(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_place"
    bl_label = "Place Pivot"
    bl_description = ("Click in the viewport to put a pivot there. Dots on the bone's part (corners, edge "
                      "middles, face centres, joint) snap; Ctrl+click: no snapping; Shift+click: inside the mesh")
    bl_options = {'UNDO'}

    mode: EnumProperty(
        items=(('ADD', "Add", "Add a new pivot"), ('MOVE', "Move", "Move the selected pivot")),
        default='ADD', options={'SKIP_SAVE', 'HIDDEN'},
    )

    @classmethod
    def description(cls, context, props):
        if props.mode == 'MOVE':
            return ("Click in the viewport to move this pivot there. Dots on the bone's part snap; "
                    "Ctrl+click: no snapping; Shift+click: inside the mesh")
        return cls.bl_description

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        global _placing
        obj = context.active_object
        pb = active_pose_bone(obj)
        if self.mode == 'MOVE' and custom_index(pb) < 0:
            self.report({'WARNING'}, "The Original Pivot stays at the bone's head; pick an added pivot to move")
            return {'CANCELLED'}
        self._area = context.area
        self._what = f"'{pivot_name(pb)}'" if self.mode == 'MOVE' else "the new pivot"
        self._bone = pb.name
        # Snap dots: the box of each part that moves with the bone, plus the bone itself.
        self._parts = sorted(bone_parts(context, obj, pb), key=lambda p: part_rank(pb, p))
        self._part_points = [part_snap_points(obj, pb, p) for p in self._parts]
        self._bone_points = bone_snap_points(obj, pb)
        self._shown = 0  # which part's dots are up: the biggest until the mouse goes over another
        _placing = {"area": context.area, "dots": [], "hover": None, "box": None, "free": False}
        self._update(context, event)
        context.workspace.status_text_set(
            "Click: snap to the lit dot (or the surface)   Ctrl+Click: no snapping   "
            "Shift+Click: inside the mesh   Right-click / Esc: cancel")
        context.window.cursor_modal_set('CROSSHAIR')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _finish(self, context):
        global _placing
        _placing = None
        self._area.header_text_set(None)
        self._area.tag_redraw()
        context.workspace.status_text_set(None)
        context.window.cursor_modal_restore()

    def _update(self, context, event):
        """Show the dots of the part under the mouse and light the one the mouse is on."""
        region = self._region_under(event)
        st = _placing
        st["free"] = event.ctrl
        st["hover"] = None
        if region is None:
            st["dots"] = []
            self._area.tag_redraw()
            return
        rv3d = region.data
        co = Vector((event.mouse_x - region.x, event.mouse_y - region.y))
        scene, depsgraph = context.scene, context.evaluated_depsgraph_get()
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, co)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, co)
        hit, _loc, _n, _i, hit_obj, _m = scene.ray_cast(depsgraph, origin, direction)
        if hit:
            for i, part in enumerate(self._parts):
                if part[0] == hit_obj:
                    self._shown = i
                    break
        points = list(self._part_points[self._shown]) if self._parts else []
        for world, name in self._bone_points:
            same = next((i for i, (w, _n) in enumerate(points) if (w - world).length < 1e-4), None)
            if same is None:
                points.append((world, name))
            else:  # one dot, both names: e.g. "Top right edge · Joint"
                points[same] = (points[same][0], f"{points[same][1]} · {name}")
        st["box"] = self._parts[self._shown][1:] if self._parts else None

        dots = []
        for world, name in points:
            eye = view3d_utils.region_2d_to_origin_3d(
                region, rv3d, view3d_utils.location_3d_to_region_2d(region, rv3d, world) or co)
            ray = world - eye
            dist = ray.length
            seen = True
            if dist > 1e-6:
                h, loc, _n, _i, _o, _m = scene.ray_cast(depsgraph, eye, ray / dist, distance=dist)
                seen = not h or (loc - world).length < max(1e-3, dist * 1e-3)
            if seen or _inside_ok(name):
                dots.append((world, name, seen))  # surface dots hidden behind the mesh aren't offered
        st["dots"] = dots

        ui = context.preferences.system.ui_scale
        best = None
        for i, (world, _name, seen) in enumerate(dots):
            p = view3d_utils.location_3d_to_region_2d(region, rv3d, world)
            if p is None:
                continue
            d = (p - co).length
            if d <= SNAP_PX * ui:
                key = (not seen, d)  # a dot on the surface you see wins over one inside the mesh
                if best is None or key < best[0]:
                    best = (key, i)
        if best is not None and not event.ctrl:
            st["hover"] = best[1]
        if st["hover"] is not None:
            where = f"   Snap: {dots[st['hover']][1]}"
        else:
            where = "   Free (Ctrl)" if event.ctrl and best is not None else ""
        self._area.header_text_set(f"Click where {self._what} goes on {self._bone}{where}")
        self._area.tag_redraw()

    def _region_under(self, event):
        for region in self._area.regions:
            if (region.type == 'WINDOW'
                    and region.x <= event.mouse_x < region.x + region.width
                    and region.y <= event.mouse_y < region.y + region.height):
                return region
        return None

    def modal(self, context, event):
        if event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
            self._finish(context)
            return {'CANCELLED'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFT_CTRL', 'RIGHT_CTRL', 'TIMER_REPORT'} \
                or (event.type == 'LEFTMOUSE' and event.value == 'PRESS'):
            self._update(context, event)
        if event.type != 'LEFTMOUSE' or event.value != 'PRESS':
            return {'PASS_THROUGH'}  # let the view be orbited / zoomed while placing
        if _over_hud(self._area, event):
            return {'PASS_THROUGH'}  # a click on Mastery's HUD goes to the HUD, not under it
        region = self._region_under(event)
        if region is None:
            self._finish(context)
            return {'CANCELLED', 'PASS_THROUGH'}

        obj = context.active_object
        pb = active_pose_bone(obj)
        if pb is None:
            self._finish(context)
            return {'CANCELLED'}
        co = (event.mouse_x - region.x, event.mouse_y - region.y)
        hover = _placing["hover"] if _placing else None
        if hover is not None:
            point = _placing["dots"][hover][0]
        else:
            point = self._pick(context, region, region.data, co, obj, pb, inside=event.shift)
        local = to_bone_space(obj, pb, point)

        if self.mode == 'MOVE':
            pb.bone_pivots.pivots[custom_index(pb)].offset = local
            context.scene.bone_pivots.enabled = True
        else:
            add_pivot(context, pb, "Pivot", local)
        self._finish(context)
        sync(context.scene)
        if self.mode == 'ADD':
            bpy.ops.pose.bone_pivot_rename('INVOKE_DEFAULT')
        return {'FINISHED'}

    @staticmethod
    def _pick(context, region, rv3d, co, obj, pb, inside):
        scene = context.scene
        depsgraph = context.evaluated_depsgraph_get()
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, co)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, co)
        hit, location, _normal, _i, hit_obj, _m = scene.ray_cast(depsgraph, origin, direction)
        if hit:
            if inside:
                # Walk on through the mesh to where the ray leaves it, and take the middle.
                start = location + direction * 1e-4
                for _ in range(32):
                    hit2, loc2, normal2, _i, obj2, _m = scene.ray_cast(depsgraph, start, direction)
                    if not hit2:
                        break
                    if obj2 == hit_obj and normal2.dot(direction) > 0.0:
                        return (location + loc2) * 0.5
                    start = loc2 + direction * 1e-4
            return location
        # Nothing under the mouse: put it at the bone's depth.
        return view3d_utils.region_2d_to_location_3d(region, rv3d, co, to_world(obj, pb, (0.0, 0.0, 0.0)))


class BPP_OT_add_at_cursor(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_add_at_cursor"
    bl_label = "Add at 3D Cursor"
    bl_description = "Save a pivot where the 3D cursor is (Shift+Right-click places the cursor)"
    bl_options = {'UNDO'}

    def execute(self, context):
        obj = context.active_object
        pb = active_pose_bone(obj)
        add_pivot(context, pb, "Pivot", to_bone_space(obj, pb, context.scene.cursor.location))
        sync(context.scene)
        return {'FINISHED'}


class BPP_OT_add_on_bone(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_add_on_bone"
    bl_label = "Add on Bone"
    bl_options = {'UNDO'}

    where: EnumProperty(
        items=(('TAIL', "Tail", "Add a pivot at the tip of the bone"),
               ('MIDDLE', "Middle", "Add a pivot halfway along the bone")),
        default='TAIL', options={'SKIP_SAVE'},
    )

    @classmethod
    def description(cls, context, props):
        return "Add a pivot at the tip of the bone" if props.where == 'TAIL' else "Add a pivot halfway along the bone"

    def execute(self, context):
        pb = active_pose_bone(context.active_object)
        along = pb.bone.length * (1.0 if self.where == 'TAIL' else 0.5)
        add_pivot(context, pb, "Tail" if self.where == 'TAIL' else "Middle", (0.0, along, 0.0))
        sync(context.scene)
        return {'FINISHED'}


class BPP_OT_rename(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_rename"
    bl_label = "Name Pivot"
    bl_description = "Rename the selected pivot"
    bl_options = {'UNDO'}

    name: StringProperty(name="Name", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        pb = active_pose_bone(context.active_object)
        return pb is not None and custom_index(pb) >= 0

    def invoke(self, context, event):
        pb = active_pose_bone(context.active_object)
        self.name = pivot_name(pb)
        return context.window_manager.invoke_props_dialog(self, width=240, title="Name this pivot")

    def draw(self, context):
        self.layout.activate_init = True  # start typing straight away
        self.layout.prop(self, "name", text="")

    def execute(self, context):
        pb = active_pose_bone(context.active_object)
        if self.name.strip():
            pb.bone_pivots.pivots[custom_index(pb)].name = self.name.strip()
        return {'FINISHED'}


class BPP_OT_remove(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_remove"
    bl_label = "Remove Pivot"
    bl_description = "Delete the selected pivot"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        pb = active_pose_bone(context.active_object)
        return pb is not None and custom_index(pb) >= 0

    def execute(self, context):
        pb = active_pose_bone(context.active_object)
        s = pb.bone_pivots
        i = custom_index(pb)
        s.pivots.remove(i)
        s.active_index = min(i, len(s.pivots) - 1)  # the next one down, or the Original Pivot
        sync(context.scene)
        return {'FINISHED'}


class BPP_OT_clear(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_clear"
    bl_label = "Remove All Pivots"
    bl_description = "Delete every pivot you added to this bone (the Original Pivot stays)"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        pb = active_pose_bone(context.active_object)
        return pb is not None and any(not p.is_original for p in pb.bone_pivots.pivots)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        pb = active_pose_bone(context.active_object)
        s = pb.bone_pivots
        s.pivots.clear()
        ensure_original(pb)
        s.active_index = 0
        sync(context.scene)
        return {'FINISHED'}


class BPP_OT_reorder(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_reorder"
    bl_label = "Move Pivot in List"
    bl_description = "Move the selected pivot up or down the list (the pie follows this order)"
    bl_options = {'UNDO'}

    direction: EnumProperty(items=(('UP', "Up", ""), ('DOWN', "Down", "")), options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        pb = active_pose_bone(context.active_object)
        return pb is not None and custom_index(pb) >= 0 and len(pb.bone_pivots.pivots) > 2

    def execute(self, context):
        pb = active_pose_bone(context.active_object)
        s = pb.bone_pivots
        i = custom_index(pb)
        j = i - 1 if self.direction == 'UP' else i + 1
        if 0 <= j < len(s.pivots) and not s.pivots[j].is_original:  # the Original Pivot stays on top
            s.pivots.move(i, j)
            s.active_index = j
        return {'FINISHED'}


class BPP_OT_mirror(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_mirror"
    bl_label = "Mirror to Other Side"
    bl_description = ("Copy this bone's pivots to the bone on the other side (foot.L to foot.R), "
                      "mirrored across the armature's X axis")
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        pb = active_pose_bone(obj)
        if pb is None or not any(not p.is_original for p in pb.bone_pivots.pivots):
            return False
        other = bpy.utils.flip_name(pb.name)
        return other != pb.name and other in obj.pose.bones

    def execute(self, context):
        obj = context.active_object
        src = active_pose_bone(obj)
        dst = obj.pose.bones[bpy.utils.flip_name(src.name)]
        ensure_original(dst)
        to_dst = dst.bone.matrix_local.inverted_safe()
        existing = {p.name: p for p in dst.bone_pivots.pivots if not p.is_original}
        added = [p for p in src.bone_pivots.pivots if not p.is_original]
        for p in added:
            rest = src.bone.matrix_local @ Vector(p.offset)  # armature space, rest pose
            rest.x = -rest.x
            name = bpy.utils.flip_name(p.name)
            q = existing.get(name)
            if q is None:
                q = dst.bone_pivots.pivots.add()
                q.name = name
            q.offset = to_dst @ rest
        self.report({'INFO'}, f"Mirrored {len(added)} pivot(s) to {dst.name}")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def _hotkey_text(context):
    kc = context.window_manager.keyconfigs.user
    km = kc.keymaps.get('Pose') if kc else None
    if km:
        for kmi in km.keymap_items:
            if kmi.idname == 'wm.call_menu_pie' and kmi.properties.name == PIE_MENU and kmi.active:
                mods = [name for name, on in (("Ctrl", kmi.ctrl), ("Shift", kmi.shift), ("Alt", kmi.alt),
                                              ("Cmd", kmi.oskey)) if on == 1]
                key = bpy.types.Event.bl_rna.properties["type"].enum_items[kmi.type].name
                if not key.isalnum():
                    key = kmi.type.replace("_", " ").title()  # "Period" reads better than "."
                return " + ".join(mods + [key])
    return ""


class BPP_UL_pivots(UIList):
    bl_idname = "BPP_UL_pivots"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0):
        radio = 'RADIOBUT_ON' if data.active_index == index else 'RADIOBUT_OFF'
        if item.is_original:
            # Fixed row: shown as a label so it can't be renamed.
            row = layout.row(align=True)
            row.label(text=ORIGINAL_NAME, icon=radio)
            hint = row.row()
            hint.alignment = 'RIGHT'
            hint.active = False
            hint.label(text="head")
        else:
            layout.prop(item, "name", text="", emboss=False, icon=radio)


class BPP_MT_specials(Menu):
    bl_idname = "BPP_MT_specials"
    bl_label = "Pivot Specials"

    def draw(self, context):
        layout = self.layout
        pb = active_pose_bone(context.active_object)
        layout.operator(BPP_OT_add_on_bone.bl_idname, text="Add at Bone Tail", icon='BONE_DATA').where = 'TAIL'
        layout.operator(BPP_OT_add_on_bone.bl_idname, text="Add at Bone Middle", icon='BONE_DATA').where = 'MIDDLE'
        layout.operator(BPP_OT_add_at_cursor.bl_idname, icon='PIVOT_CURSOR')
        layout.separator()
        other = bpy.utils.flip_name(pb.name) if pb else ""
        layout.operator(BPP_OT_mirror.bl_idname, icon='MOD_MIRROR',
                        text=f"Mirror to {other}" if pb and other != pb.name else "Mirror to Other Side")
        layout.separator()
        layout.operator(BPP_OT_rename.bl_idname, icon='GREASEPENCIL', text="Rename Pivot")
        layout.operator(BPP_OT_clear.bl_idname, icon='X')


class BPP_PT_panel(Panel):
    bl_idname = "BPP_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_label = "Bone Pivots"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == 'ARMATURE'

    def draw_header(self, context):
        self.layout.prop(context.scene.bone_pivots, "enabled", text="")

    def draw(self, context):
        layout = self.layout
        st = context.scene.bone_pivots
        obj = context.active_object

        if obj.mode != 'POSE':
            col = layout.column(align=True)
            col.label(text="Bone pivots work in Pose Mode.", icon='INFO')
            col.operator("object.mode_set", text="Go to Pose Mode", icon='POSE_HLT').mode = 'POSE'
            return
        pb = active_pose_bone(obj)
        if pb is None:
            layout.label(text="Click a bone to pick its pivot.", icon='INFO')
            return

        layout.active = st.enabled
        s = pb.bone_pivots
        ci = custom_index(pb)
        if not has_original(pb):
            ensure_original_later(obj, pb)  # drawing can't add it; it shows on the next redraw

        row = layout.row(align=True)
        row.label(text=pb.name, icon='BONE_DATA')
        row.prop(st, "show_markers", text="", emboss=False,
                 icon='HIDE_OFF' if st.show_markers else 'HIDE_ON')

        warning = ("Connected to its parent," if pb.bone.use_connect
                   else "Its location is locked," if any(pb.lock_location) else "")
        if warning:
            col = layout.column(align=True)
            col.label(text=warning, icon='ERROR')
            col.label(text="so it can only turn at its head.", icon='BLANK1')

        layout.label(text="Turn around")
        row = layout.row()
        row.template_list(BPP_UL_pivots.bl_idname, "", s, "pivots", s, "active_index",
                          rows=3 if len(s.pivots) < 3 else 5)
        side = row.column(align=True)
        side.operator(BPP_OT_place.bl_idname, icon='ADD', text="").mode = 'ADD'
        side.operator(BPP_OT_remove.bl_idname, icon='REMOVE', text="")
        side.separator()
        side.menu(BPP_MT_specials.bl_idname, icon='DOWNARROW_HLT', text="")
        if len(s.pivots) > 2:
            side.separator()
            side.operator(BPP_OT_reorder.bl_idname, icon='TRIA_UP', text="").direction = 'UP'
            side.operator(BPP_OT_reorder.bl_idname, icon='TRIA_DOWN', text="").direction = 'DOWN'

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator(BPP_OT_place.bl_idname, text="Add Pivot", icon='ADD').mode = 'ADD'
        row.operator(BPP_OT_add_at_cursor.bl_idname, text="At Cursor", icon='PIVOT_CURSOR')

        if ci >= 0:
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Position on the bone")
            col.prop(s.pivots[ci], "offset", text="")
            box.operator(BPP_OT_place.bl_idname, text="Click a New Spot", icon='EYEDROPPER').mode = 'MOVE'

        col = layout.column(align=True)
        if not st.enabled:
            col.label(text="Off: R / S use Blender's own pivot", icon='PIVOT_MEDIAN')
        elif local_pivot(pb) is None:
            col.label(text=f"R / S use: {ORIGINAL_NAME}", icon='PIVOT_INDIVIDUAL')
        else:
            col.label(text=f"R / S use: {pivot_name(pb)}", icon='PIVOT_CURSOR')
        hotkey = _hotkey_text(context)
        if hotkey:
            col.label(text=f"Pivot pie: {hotkey}", icon='BLANK1')


class BPP_MT_all(Menu):
    bl_idname = "BPP_MT_all"
    bl_label = "All Pivots"

    def draw(self, context):
        pb = active_pose_bone(context.active_object)
        if pb is None:
            return
        active = pb.bone_pivots.active_index
        for i, p in enumerate(pb.bone_pivots.pivots):
            op = self.layout.operator(BPP_OT_set.bl_idname, text=ORIGINAL_NAME if p.is_original else p.name,
                                      icon='RADIOBUT_ON' if i == active else 'RADIOBUT_OFF')
            op.index = i


class BPP_MT_pie(Menu):
    bl_idname = PIE_MENU
    bl_label = "Bone Pivot"

    def draw(self, context):
        pie = self.layout.menu_pie()
        pb = active_pose_bone(context.active_object)
        if pb is None:
            pie.label(text="Click a bone in Pose Mode first")
            return
        s = pb.bone_pivots
        added = [i for i, p in enumerate(s.pivots) if not p.is_original]

        def item(i, name):
            op = pie.operator(BPP_OT_set.bl_idname, text=name,
                              icon='RADIOBUT_ON' if i == s.active_index else 'RADIOBUT_OFF')
            op.index = i

        # Pie slots fill in this order: left, right, bottom, top, top-left, top-right, bottom-left, bottom-right.
        item(0, ORIGINAL_NAME)  # the Original Pivot is always row 0 (or will be once the panel has run)
        if not added:
            pie.operator(BPP_OT_place.bl_idname, text="Add a Pivot", icon='ADD').mode = 'ADD'
        elif len(added) <= 7:
            for i in added:
                item(i, s.pivots[i].name)
        else:
            for i in added[:6]:
                item(i, s.pivots[i].name)
            pie.menu(BPP_MT_all.bl_idname, text=f"All {len(s.pivots)} Pivots", icon='THREE_DOTS')


class BPP_Prefs(AddonPreferences):
    bl_idname = ADDON_ID

    def draw(self, context):
        import rna_keymap_ui
        layout = self.layout
        layout.label(text="Pie menu hotkey (Pose Mode):")
        kc = context.window_manager.keyconfigs.user
        km = kc.keymaps.get('Pose')
        if km is None:
            return
        for kmi in km.keymap_items:
            if kmi.idname == 'wm.call_menu_pie' and kmi.properties.name == PIE_MENU:
                rna_keymap_ui.draw_kmi([], kc, km, kmi, layout, 0)


# ---------------------------------------------------------------------------
# Viewport markers
# ---------------------------------------------------------------------------

_draw_handle = None
_draw_place_handle = None
_shader = None
_placing = None  # while click-placing: {"area", "dots": [(world, name, seen)], "hover", "box", "free"}
SNAP_PX = 14  # how close (in pixels, at 100% UI scale) the mouse must be to a dot to snap to it

_INSIDE_DOTS = {"Center", "Joint", "Bone middle", "Bone tail"}  # points that may sit inside the mesh


def _inside_ok(name):
    return any(part in _INSIDE_DOTS for part in name.split(" · "))


_BOX_EDGES = ((0, 1), (0, 2), (1, 3), (2, 3), (4, 5), (4, 6), (5, 7), (6, 7), (0, 4), (1, 5), (2, 6), (3, 7))


def _disc(cx, cy, r, segments=20):
    verts = [(cx, cy)] + [(cx + r * math.cos(2 * math.pi * i / segments),
                          cy + r * math.sin(2 * math.pi * i / segments)) for i in range(segments)]
    tris = [(0, i + 1, (i + 1) % segments + 1) for i in range(segments)]
    return verts, tris


def _fill(verts, tris, color):
    batch = batch_for_shader(_shader, 'TRIS', {"pos": verts}, indices=tris)
    _shader.uniform_float("color", color)
    batch.draw(_shader)


def _hud_cover(context):
    """The Mastery HUD's layout in this region when it shows, so the overlays don't draw on top of it."""
    hud = _hud()
    if hud is None:
        return None
    try:
        return hud.build_layout(context, context.area, context.region) if hud.hud_visible(context) else None
    except Exception:
        return None


def _under(cover, *points):
    return cover is not None and any(cover.hit(x, y) is not None for x, y in points)


def _draw_markers():
    global _shader
    context = bpy.context
    st = context.scene.bone_pivots
    if not (st.enabled and st.show_markers):
        return
    space = context.space_data
    if space is None or not space.overlay.show_overlays:
        return
    obj = context.active_object
    pb = active_pose_bone(obj)
    region, rv3d = context.region, context.region_data
    if pb is None or rv3d is None:
        return

    s = pb.bone_pivots
    ci = custom_index(pb)
    points = [(to_world(obj, pb, p.offset), p.name, i == ci)
              for i, p in enumerate(s.pivots) if not p.is_original]
    if ci < 0:
        points.append((to_world(obj, pb, (0.0, 0.0, 0.0)), ORIGINAL_NAME, True))  # the head, in use
    if not points:
        return

    if _shader is None:
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    ui = context.preferences.system.ui_scale
    font = 0
    gpu.state.blend_set('ALPHA')
    _shader.bind()

    cover = _hud_cover(context)
    head = view3d_utils.location_3d_to_region_2d(region, rv3d, to_world(obj, pb, (0.0, 0.0, 0.0)))
    for world, name, active in sorted(points, key=lambda p: p[2]):  # the one in use on top
        co = view3d_utils.location_3d_to_region_2d(region, rv3d, world)
        if co is None:
            continue
        x, y = co
        r = (6.0 if active else 4.0) * ui
        blf.size(font, (12.0 if active else 11.0) * ui)
        lx = x + r + 5.0 * ui
        if _under(cover, (x, y), (lx, y), (lx + blf.dimensions(font, name)[0], y)):
            continue
        if active and head is not None and (co - head).length > 8 * ui and not _under(cover, tuple(head)):
            line = batch_for_shader(_shader, 'LINES', {"pos": [tuple(head), (x, y)]})
            _shader.uniform_float("color", (1.0, 0.63, 0.2, 0.55))
            line.draw(_shader)
        _fill(*_disc(x, y, r + 2.0 * ui), (0.0, 0.0, 0.0, 0.75))
        _fill(*_disc(x, y, r), (1.0, 0.63, 0.2, 1.0) if active else (0.85, 0.85, 0.85, 0.9))
        if active:
            _fill(*_disc(x, y, r * 0.35), (0.1, 0.1, 0.1, 1.0))

        blf.enable(font, blf.SHADOW)
        blf.shadow(font, 3, 0.0, 0.0, 0.0, 0.9)
        blf.shadow_offset(font, 1, -1)
        blf.color(font, *((1.0, 0.85, 0.6, 1.0) if active else (0.85, 0.85, 0.85, 0.85)))
        blf.position(font, lx, y - 4.0 * ui, 0.0)
        blf.draw(font, name)
        blf.disable(font, blf.SHADOW)
        _shader.bind()
    gpu.state.blend_set('NONE')


def _draw_placing():
    """While click-placing: the part's outline and its snap dots, the one under the mouse lit up and named."""
    global _shader
    st = _placing
    context = bpy.context
    if st is None or context.area != st["area"] or not st["dots"]:
        return
    region, rv3d = context.region, context.region_data
    if rv3d is None:
        return
    if _shader is None:
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    ui = context.preferences.system.ui_scale
    gpu.state.blend_set('ALPHA')
    _shader.bind()

    if st["box"] is not None:
        m, lo, hi = st["box"]
        corners = [view3d_utils.location_3d_to_region_2d(region, rv3d, m @ Vector((x, y, z)))
                   for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
        lines = [tuple(corners[k]) for a, b in _BOX_EDGES if corners[a] is not None and corners[b] is not None
                 for k in (a, b)]
        if lines:
            gpu.state.line_width_set(1.5)
            _shader.uniform_float("color", (0.25, 0.85, 0.7, 0.6))
            batch_for_shader(_shader, 'LINES', {"pos": lines}).draw(_shader)
            gpu.state.line_width_set(1.0)

    cover = _hud_cover(context)
    hover = st["hover"]
    label = None
    for i, (world, name, seen) in enumerate(st["dots"]):
        co = view3d_utils.location_3d_to_region_2d(region, rv3d, world)
        if co is None or _under(cover, (co.x, co.y)):
            continue
        bone_dot = any(part in ("Joint", "Bone middle", "Bone tail") for part in name.split(" · "))
        if i == hover:
            label = (co, name)
            continue
        r = (3.5 if seen else 2.5) * ui
        _fill(*_disc(co.x, co.y, r + 1.5 * ui, 12), (0.0, 0.0, 0.0, 0.7 if seen else 0.3))
        color = (0.45, 0.75, 1.0) if bone_dot else (0.95, 0.95, 0.95)
        _fill(*_disc(co.x, co.y, r, 12), (*color, 0.95 if seen else 0.4))
    if label is not None:
        co, name = label
        r = 6.5 * ui
        _fill(*_disc(co.x, co.y, r + 2.0 * ui), (0.0, 0.0, 0.0, 0.8))
        _fill(*_disc(co.x, co.y, r), (1.0, 0.63, 0.2, 1.0))
        _fill(*_disc(co.x, co.y, r * 0.35), (0.1, 0.1, 0.1, 1.0))
        font = 0
        blf.size(font, 13.0 * ui)
        blf.enable(font, blf.SHADOW)
        blf.shadow(font, 3, 0.0, 0.0, 0.0, 0.9)
        blf.shadow_offset(font, 1, -1)
        blf.color(font, 1.0, 0.85, 0.6, 1.0)
        blf.position(font, co.x + r + 6.0 * ui, co.y + 4.0 * ui, 0.0)
        blf.draw(font, name)
        blf.disable(font, blf.SHADOW)
    gpu.state.blend_set('NONE')


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------

classes = (
    BPP_Pivot,
    BPP_BonePivots,
    BPP_SceneSettings,
    BPP_OT_set,
    BPP_OT_place,
    BPP_OT_add_at_cursor,
    BPP_OT_add_on_bone,
    BPP_OT_rename,
    BPP_OT_remove,
    BPP_OT_clear,
    BPP_OT_reorder,
    BPP_OT_mirror,
    BPP_UL_pivots,
    BPP_MT_specials,
    BPP_MT_all,
    BPP_MT_pie,
    BPP_PT_panel,
    BPP_Prefs,
)

_keymaps = []
_handlers = (
    ("depsgraph_update_post", _on_depsgraph),
    ("frame_change_post", _on_frame),
    ("load_post", _on_load),
    ("undo_post", _on_load),
    ("redo_post", _on_load),
)


def _own_classes(hud):
    """Inside Mastery the add-on preferences are Mastery's (it draws the pie hotkey from draw_prefs)."""
    return tuple(c for c in classes if hud is None or c is not BPP_Prefs)


def draw_prefs(layout, context):
    BPP_Prefs.draw(type("P", (), {"layout": layout})(), context)


def _hud():
    try:
        from . import hud
        return hud
    except ImportError:  # loaded standalone
        return None


def _baking():
    """True while another Mastery tool steps through frames to read the rig (a motion path bake):
    the cursor must not jump to each frame's pivot."""
    try:
        from . import shared
        return shared.baking()
    except ImportError:  # loaded standalone
        return False


def _over_hud(area, event):
    hud = _hud()
    return hud is not None and hud.hit_window(area, event.mouse_x, event.mouse_y)


# ---------------------------------------------------------------------------
# Mastery HUD panel (same actions as the sidebar panel)
# ---------------------------------------------------------------------------

_view = {"offset": 0}
_skipped = False  # the standalone Bone Pivot Presets was on when Mastery registered


def _hud_scroll(delta):
    _view["offset"] = max(0, _view["offset"] + delta)


def _hud_header(context):
    st = context.scene.bone_pivots if hasattr(context.scene, "bone_pivots") else None
    if st is None or _skipped:
        return {"on": False, "action": None, "disabled": True}
    return {"on": st.enabled, "action": ("op", "wm.context_toggle", {"data_path": "scene.bone_pivots.enabled"})}


def _hud_build(B, context):
    if _skipped:
        B.text("The separate Bone Pivot Presets add-on is still on. Turn it off in Preferences > Add-ons, "
               "then turn Mastery off and on.", color="text")
        return
    obj = context.active_object
    if obj is None or obj.type != 'ARMATURE':
        B.text("Select an armature to use its pivots.", color="text")
        return
    if obj.mode != 'POSE':
        B.block("Pivots work in Pose Mode", 200.0)
        B.buttons([("pivot:pose", "Go to Pose Mode", ("op", "object.mode_set", {"mode": 'POSE'}), {"style": "primary"})])
        return
    pb = active_pose_bone(obj)
    if pb is None:
        B.text("Click a bone to pick its pivot.", color="text")
        return
    st = context.scene.bone_pivots
    s = pb.bone_pivots
    if not has_original(pb):
        ensure_original_later(obj, pb)  # drawing can't add it; it shows on the next redraw
    rows = []
    for i, p in enumerate(list(s.pivots) or [None]):
        rows.append({"text": ORIGINAL_NAME if p is None or p.is_original else p.name, "on": i == s.active_index or p is None,
                     "muted": not st.enabled, "pick": ("op", "pose.bone_pivot_set", {"index": i})})
    hud = _hud()
    name = hud.plain(pb.name)
    B.listing(name + " turns around", "pivot", rows, 190.0, _view["offset"], _hud_scroll)
    custom = custom_index(pb) >= 0
    other = bpy.utils.flip_name(pb.name)
    can_mirror = (other != pb.name and other in obj.pose.bones
                  and any(not p.is_original for p in s.pivots))
    no = {"disabled": True}
    B.block("Pivots", 208.0)
    B.buttons([
        ("pivot:add", "Add", ("op", "pose.bone_pivot_place", {"mode": 'ADD'}), {"style": "primary"}),
        ("pivot:rename", "Rename", ("op", "pose.bone_pivot_rename", {}), {} if custom else no),
        ("pivot:cursor", "At cursor", ("op", "pose.bone_pivot_add_at_cursor", {}), {}),
        ("pivot:mirror", "Mirror", ("op", "pose.bone_pivot_mirror", {}), {} if can_mirror else no),
        ("pivot:move", "Move", ("op", "pose.bone_pivot_place", {"mode": 'MOVE'}), {} if custom else no),
        ("pivot:remove", "Remove", ("op", "pose.bone_pivot_remove", {}), {} if custom else no),
    ], cols=2)
    B.block("View", 170.0)
    B.switch("pivot:dots", "Show pivot dots", st.show_markers,
             ("op", "wm.context_toggle", {"data_path": "scene.bone_pivots.show_markers"}))
    hotkey = _hotkey_text(context)
    if hotkey:
        B.pair("Pie menu", hotkey)
    if not st.enabled:
        B.note("Pivots are off: R and S use Blender's own pivot.")
    if pb.bone.use_connect or any(pb.lock_location):
        why = "connected to its parent" if pb.bone.use_connect else "locked in place"
        B.note("%s is %s, so it can only turn at its head." % (name, why), color="warn")


def register():
    global _draw_handle, _draw_place_handle, _skipped
    hud = _hud()
    _skipped = hud is not None and getattr(bpy.types, "BPP_PT_panel", None) is not None
    if _skipped:
        print("Mastery: the standalone Bone Pivot Presets add-on is on; turn it off to use Mastery's Pivot.")
        from . import dock_icons
        hud.add_panel("pivot", "Pivot", "Pivot", dock_icons.PIVOT, _hud_build, order=30, header=_hud_header)
        return
    for cls in _own_classes(hud):
        bpy.utils.register_class(cls)
    bpy.types.PoseBone.bone_pivots = PointerProperty(type=BPP_BonePivots, options=NO_ANIM)
    bpy.types.Scene.bone_pivots = PointerProperty(type=BPP_SceneSettings, options=NO_ANIM)

    for name, fn in _handlers:
        getattr(bpy.app.handlers, name).append(fn)
    _draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_markers, (), 'WINDOW', 'POST_PIXEL')
    _draw_place_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_placing, (), 'WINDOW', 'POST_PIXEL')

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name='Pose', space_type='EMPTY')
        kmi = km.keymap_items.new('wm.call_menu_pie', 'PERIOD', 'PRESS', alt=True)
        kmi.properties.name = PIE_MENU
        _keymaps.append((km, kmi))
    if hud is not None:
        from . import dock_icons
        hud.add_panel("pivot", "Pivot", "Pivot", dock_icons.PIVOT, _hud_build, order=30, header=_hud_header)


def unregister():
    global _draw_handle, _draw_place_handle, _shader, _placing, _skipped
    hud = _hud()
    if hud is not None:
        hud.remove_panel("pivot")
    if _skipped:
        _skipped = False
        return
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, 'WINDOW')
        _draw_handle = None
    if _draw_place_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_place_handle, 'WINDOW')
        _draw_place_handle = None
    _placing = None
    _shader = None
    for name, fn in _handlers:
        handlers = getattr(bpy.app.handlers, name)
        if fn in handlers:
            handlers.remove(fn)

    for scene in getattr(bpy.data, "scenes", ()):
        try:
            _release(scene)
        except (AttributeError, RuntimeError):
            pass

    del bpy.types.Scene.bone_pivots
    del bpy.types.PoseBone.bone_pivots
    for cls in reversed(_own_classes(hud)):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
