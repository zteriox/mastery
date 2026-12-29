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


def has_original(pose_bone):
    bone_pivots = pose_bone.bone_pivots
    return len(bone_pivots.pivots) > 0 and bone_pivots.pivots[0].is_original


def ensure_original(pose_bone):
    """Make sure the bone's list starts with its Original Pivot. False if the bone can't be edited (linked)."""
    if has_original(pose_bone):
        return True
    bone_pivots = pose_bone.bone_pivots
    try:
        old_count, old_active = len(bone_pivots.pivots), bone_pivots.active_index
        pivot = bone_pivots.pivots.add()
        pivot.name = ORIGINAL_NAME
        pivot.is_original = True
        bone_pivots.pivots.move(len(bone_pivots.pivots) - 1, 0)
        # Pivots saved before the Original row existed keep the one that was in use.
        bone_pivots.active_index = old_active + 1 if 0 <= old_active < old_count else 0
    except (AttributeError, RuntimeError, TypeError):
        return False
    return True


def custom_index(pose_bone):
    """Index of the added pivot in use, or -1 when the Original Pivot is."""
    bone_pivots = pose_bone.bone_pivots
    index = bone_pivots.active_index
    return index if 0 <= index < len(bone_pivots.pivots) and not bone_pivots.pivots[index].is_original else -1


def local_pivot(pose_bone):
    """The pivot in use, in the bone's own space (Y runs along the bone).

    None means the Original Pivot (the head), where Blender already turns a bone, so nothing needs steering.
    """
    index = custom_index(pose_bone)
    return Vector(pose_bone.bone_pivots.pivots[index].offset) if index >= 0 else None


def pivot_name(pose_bone):
    index = custom_index(pose_bone)
    return pose_bone.bone_pivots.pivots[index].name if index >= 0 else ORIGINAL_NAME


_cant_edit = set()
_ensure_queued = set()


def ensure_original_later(obj, pose_bone):
    """From a draw call (which may not write data): add the Original row right after drawing."""
    key = (obj.name, pose_bone.name)
    if key in _ensure_queued or key in _cant_edit:
        return
    _ensure_queued.add(key)

    def run():
        _ensure_queued.discard(key)
        armature = bpy.data.objects.get(key[0])
        pose_bone = armature.pose.bones.get(key[1]) if armature is not None and armature.pose else None
        if pose_bone is not None and not ensure_original(pose_bone):
            _cant_edit.add(key)
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
        return None

    bpy.app.timers.register(run, first_interval=0.0)


def to_world(obj, pose_bone, local):
    return obj.matrix_world @ (pose_bone.matrix @ Vector(local))


def to_bone_space(obj, pose_bone, world):
    return pose_bone.matrix.inverted_safe() @ (obj.matrix_world.inverted_safe() @ Vector(world))


def unique_name(bone_pivots, base):
    names = {pivot.name for pivot in bone_pivots.pivots}
    if base not in names:
        return base
    number = 2
    while f"{base} {number}" in names:
        number += 1
    return f"{base} {number}"


def add_pivot(context, pose_bone, base_name, local):
    """Add a pivot under the Original Pivot and switch to it."""
    ensure_original(pose_bone)
    bone_pivots = pose_bone.bone_pivots
    name = unique_name(bone_pivots, base_name)
    pivot = bone_pivots.pivots.add()
    pivot.name = name
    pivot.offset = local
    bone_pivots.active_index = len(bone_pivots.pivots) - 1
    context.scene.bone_pivots.enabled = True
    return pivot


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
    lower = name.lower().replace("_", ".").replace("-", ".")
    if lower.startswith("right") or lower.endswith((".r", ".right")) or " right" in lower:
        return 'R'
    if lower.startswith("left") or lower.endswith((".l", ".left")) or " left" in lower:
        return 'L'
    return None


def rig_facing(obj):
    """+1 when the character's right is +X and it faces +Y (Roblox imports); -1 for Blender's own (faces -Y)."""
    heads_x = {'R': [], 'L': []}
    for bone in obj.data.bones:
        side = _side_of(bone.name)
        if side:
            heads_x[side].append(bone.head_local.x)
    if heads_x['R'] and heads_x['L']:
        right, left = sum(heads_x['R']) / len(heads_x['R']), sum(heads_x['L']) / len(heads_x['L'])
        if abs(right - left) > 1e-6:
            return 1 if right > left else -1
    return -1


def _follows_bone(mesh, obj, pose_bone):
    if mesh.parent == obj and mesh.parent_type == 'BONE' and mesh.parent_bone == pose_bone.name:
        return True
    return any(constraint.type in {'CHILD_OF', 'COPY_TRANSFORMS'} and not constraint.mute and constraint.influence > 0.5
               and getattr(constraint, "target", None) == obj and getattr(constraint, "subtarget", "") == pose_bone.name
               for constraint in mesh.constraints)


def _box(coords):
    low = Vector((min(co[0] for co in coords), min(co[1] for co in coords), min(co[2] for co in coords)))
    high = Vector((max(co[0] for co in coords), max(co[1] for co in coords), max(co[2] for co in coords)))
    return low, high


def bone_parts(context, obj, pose_bone):
    """The meshes that move with this bone, as (object, box space -> world matrix, box min, box max).

    A part is a mesh parented to the bone or held by a Child Of / Copy Transforms on it, or the
    vertices of a skinned mesh that mostly follow the bone (its vertex group, weight >= 0.5).
    """
    parts = []
    for mesh in context.view_layer.objects:
        if mesh.type != 'MESH' or not mesh.visible_get():
            continue
        if _follows_bone(mesh, obj, pose_bone):
            parts.append((mesh, mesh.matrix_world.copy(), *_box([tuple(c) for c in mesh.bound_box])))
            continue
        group = mesh.vertex_groups.get(pose_bone.name)
        if group is None or len(mesh.data.vertices) > MAX_SCAN_VERTS:
            continue
        if not any(modifier.type == 'ARMATURE' and modifier.object == obj and modifier.show_viewport for modifier in mesh.modifiers):
            continue
        group_index = group.index
        coords = [vert.co for vert in mesh.data.vertices if any(weight.group == group_index and weight.weight >= 0.5 for weight in vert.groups)]
        if coords:
            # Rest-pose vertices, carried along the way the armature deforms them.
            deform = (obj.matrix_world @ pose_bone.matrix @ pose_bone.bone.matrix_local.inverted()
                      @ obj.matrix_world.inverted() @ mesh.matrix_world)
            parts.append((mesh, deform, *_box(coords)))
    return parts


def part_size(part):
    _mesh, matrix, low, high = part
    return ((matrix @ high) - (matrix @ low)).length


def _base_name(name):
    head, dot, tail = name.rpartition(".")
    return head if dot and tail.isdigit() else name


def part_rank(pose_bone, part):
    """Which part's dots come up first: one named like the bone (Head.001 for Head), then the biggest."""
    return (_base_name(part[0].name).lower() != pose_bone.name.lower(), -part_size(part))


def part_snap_points(obj, pose_bone, part):
    """The part's box: centre, face centres, edge middles and corners, named the way a person would."""
    _mesh, matrix, low, high = part
    middle, half = (low + high) * 0.5, (high - low) * 0.5
    to_rest = pose_bone.bone.matrix_local @ pose_bone.matrix.inverted() @ obj.matrix_world.inverted()
    facing = rig_facing(obj)
    points = [matrix @ Vector((middle.x + side_x * half.x, middle.y + side_y * half.y, middle.z + side_z * half.z))
           for side_x in (-1, 0, 1) for side_y in (-1, 0, 1) for side_z in (-1, 0, 1)]
    centre = to_rest @ (matrix @ middle)
    offsets = [(to_rest @ point) - centre for point in points]
    extent = [max(abs(offset[axis]) for offset in offsets) for axis in range(3)]
    named = []
    for point, offset in zip(points, offsets):
        if any((point - taken).length < 1e-5 for taken, _name in named):
            continue  # a flat part: points that land on each other
        on = [extent[axis] > 1e-5 and abs(offset[axis]) > 0.3 * extent[axis] for axis in range(3)]
        words = []
        if on[2]:
            words.append("top" if offset.z > 0 else "bottom")
        if on[1]:
            words.append("front" if offset.y * facing > 0 else "back")
        if on[0]:
            words.append("right" if offset.x * facing > 0 else "left")
        if not words:
            name = "Center"
        else:
            name = " ".join(words) + ("", " face", " edge", " corner")[len(words)]
            name = name[0].upper() + name[1:]
        named.append((point, name))
    return named


def bone_snap_points(obj, pose_bone):
    return [(to_world(obj, pose_bone, (0.0, 0.0, 0.0)), "Joint"),
            (to_world(obj, pose_bone, (0.0, pose_bone.bone.length * 0.5, 0.0)), "Bone middle"),
            (to_world(obj, pose_bone, (0.0, pose_bone.bone.length, 0.0)), "Bone tail")]


def _upgrade_state(scene):
    """Files saved by 1.0 / 1.1 while steering: back then the cursor was always on the pivot."""
    state = scene.bone_pivots
    if state.overriding and not state.applied_pivot:
        state.applied_pivot = 'CURSOR'
        state.cursor_at = scene.cursor.location
        state.cursor_placed = True


def own_cursor(scene):
    """Where the user's 3D cursor is, also while it is lent to a bone's pivot."""
    state = scene.bone_pivots
    lent = state.cursor_placed and (scene.cursor.location - Vector(state.cursor_at)).length < 1e-5
    return Vector(state.saved_cursor) if lent else scene.cursor.location.copy()


def _give_back_cursor(scene):
    """Put the user's 3D cursor back where it was, unless they moved it themselves since."""
    state = scene.bone_pivots
    if state.cursor_placed and (scene.cursor.location - Vector(state.cursor_at)).length < 1e-5:
        scene.cursor.location = state.saved_cursor
    state.cursor_placed = False


def _release(scene):
    """Give the user back their own Pivot Point setting and 3D cursor."""
    state = scene.bone_pivots
    if not state.overriding:
        return
    state.overriding = False
    tool_settings = scene.tool_settings
    if tool_settings.transform_pivot_point == state.applied_pivot and state.saved_pivot:
        try:
            tool_settings.transform_pivot_point = state.saved_pivot
        except TypeError:
            pass
    _give_back_cursor(scene)


def _sync(scene, refresh):
    global _last_sig
    state = scene.bone_pivots
    tool_settings = scene.tool_settings
    _upgrade_state(scene)
    view_layer = bpy.context.view_layer if bpy.context.scene == scene else None
    obj = view_layer.objects.active if view_layer else None
    pose_bone = active_pose_bone(obj)
    if pose_bone is not None:
        ensure_original(pose_bone)
    if not state.enabled:
        pose_bone = None

    if pose_bone is None:
        _last_sig = None
        _release(scene)
        return

    if state.overriding and tool_settings.transform_pivot_point != state.applied_pivot:
        # The user picked another Pivot Point (e.g. from the "." pie): step aside instead of fighting them.
        state.overriding = False
        _give_back_cursor(scene)
        _last_sig = None
        state.enabled = False
        return

    local = local_pivot(pose_bone)
    signature = (obj.name, pose_bone.name, None if local is None else tuple(round(value, 6) for value in local))
    if state.overriding and not refresh and signature == _last_sig:
        return  # nothing about the pivot changed (e.g. the user only moved the 3D cursor)
    _last_sig = signature

    if not state.overriding:
        state.saved_pivot = tool_settings.transform_pivot_point
        state.overriding = True

    if local is None:
        # Original Pivot: every selected bone turns around its own head, wherever the 3D cursor is.
        state.applied_pivot = 'INDIVIDUAL_ORIGINS'
        if tool_settings.transform_pivot_point != 'INDIVIDUAL_ORIGINS':
            tool_settings.transform_pivot_point = 'INDIVIDUAL_ORIGINS'
        _give_back_cursor(scene)
        return

    state.applied_pivot = 'CURSOR'
    if tool_settings.transform_pivot_point != 'CURSOR':
        tool_settings.transform_pivot_point = 'CURSOR'
    if not state.cursor_placed:
        state.saved_cursor = scene.cursor.location  # where the user had it, to put it back later
    target = to_world(obj, pose_bone, local)
    if (scene.cursor.location - target).length > 1e-6:
        scene.cursor.location = target
    state.cursor_at = target
    state.cursor_placed = True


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
        pose_bone = active_pose_bone(context.active_object)
        ensure_original(pose_bone)
        bone_pivots = pose_bone.bone_pivots
        bone_pivots.active_index = self.index if 0 <= self.index < len(bone_pivots.pivots) else 0
        context.scene.bone_pivots.enabled = True
        sync(context.scene)
        self.report({'INFO'}, f"{pose_bone.name} turns around: {pivot_name(pose_bone)}")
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
        pose_bone = active_pose_bone(obj)
        if self.mode == 'MOVE' and custom_index(pose_bone) < 0:
            self.report({'WARNING'}, "The Original Pivot stays at the bone's head; pick an added pivot to move")
            return {'CANCELLED'}
        self._area = context.area
        self._what = f"'{pivot_name(pose_bone)}'" if self.mode == 'MOVE' else "the new pivot"
        self._bone = pose_bone.name
        # Snap dots: the box of each part that moves with the bone, plus the bone itself.
        self._parts = sorted(bone_parts(context, obj, pose_bone), key=lambda part: part_rank(pose_bone, part))
        self._part_points = [part_snap_points(obj, pose_bone, part) for part in self._parts]
        self._bone_points = bone_snap_points(obj, pose_bone)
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
        state = _placing
        state["free"] = event.ctrl
        state["hover"] = None
        if region is None:
            state["dots"] = []
            self._area.tag_redraw()
            return
        rv3d = region.data
        mouse = Vector((event.mouse_x - region.x, event.mouse_y - region.y))
        scene, depsgraph = context.scene, context.evaluated_depsgraph_get()
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse)
        hit, _location, _normal, _index, hit_obj, _matrix = scene.ray_cast(depsgraph, origin, direction)
        if hit:
            for i, part in enumerate(self._parts):
                if part[0] == hit_obj:
                    self._shown = i
                    break
        points = list(self._part_points[self._shown]) if self._parts else []
        for world, name in self._bone_points:
            same = next((i for i, (dot_world, _name) in enumerate(points) if (dot_world - world).length < 1e-4), None)
            if same is None:
                points.append((world, name))
            else:  # one dot, both names: e.g. "Top right edge · Joint"
                points[same] = (points[same][0], f"{points[same][1]} · {name}")
        state["box"] = self._parts[self._shown][1:] if self._parts else None

        dots = []
        for world, name in points:
            eye = view3d_utils.region_2d_to_origin_3d(
                region, rv3d, view3d_utils.location_3d_to_region_2d(region, rv3d, world) or mouse)
            ray = world - eye
            distance_3d = ray.length
            seen = True
            if distance_3d > 1e-6:
                blocked, location, _normal, _index, _object, _matrix = scene.ray_cast(depsgraph, eye, ray / distance_3d, distance=distance_3d)
                seen = not blocked or (location - world).length < max(1e-3, distance_3d * 1e-3)
            if seen or _inside_ok(name):
                dots.append((world, name, seen))  # surface dots hidden behind the mesh aren't offered
        state["dots"] = dots

        ui_scale = context.preferences.system.ui_scale
        best = None
        for i, (world, _name, seen) in enumerate(dots):
            on_screen = view3d_utils.location_3d_to_region_2d(region, rv3d, world)
            if on_screen is None:
                continue
            distance = (on_screen - mouse).length
            if distance <= SNAP_PX * ui_scale:
                key = (not seen, distance)  # a dot on the surface you see wins over one inside the mesh
                if best is None or key < best[0]:
                    best = (key, i)
        if best is not None and not event.ctrl:
            state["hover"] = best[1]
        if state["hover"] is not None:
            where = f"   Snap: {dots[state['hover']][1]}"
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
        pose_bone = active_pose_bone(obj)
        if pose_bone is None:
            self._finish(context)
            return {'CANCELLED'}
        mouse = (event.mouse_x - region.x, event.mouse_y - region.y)
        hover = _placing["hover"] if _placing else None
        if hover is not None:
            point = _placing["dots"][hover][0]
        else:
            point = self._pick(context, region, region.data, mouse, obj, pose_bone, inside=event.shift)
        local = to_bone_space(obj, pose_bone, point)

        if self.mode == 'MOVE':
            pose_bone.bone_pivots.pivots[custom_index(pose_bone)].offset = local
            context.scene.bone_pivots.enabled = True
        else:
            add_pivot(context, pose_bone, "Pivot", local)
        self._finish(context)
        sync(context.scene)
        if self.mode == 'ADD':
            bpy.ops.pose.bone_pivot_rename('INVOKE_DEFAULT')
        return {'FINISHED'}

    @staticmethod
    def _pick(context, region, rv3d, mouse, obj, pose_bone, inside):
        scene = context.scene
        depsgraph = context.evaluated_depsgraph_get()
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse)
        hit, location, _normal, _index, hit_obj, _matrix = scene.ray_cast(depsgraph, origin, direction)
        if hit:
            if inside:
                # Walk on through the mesh to where the ray leaves it, and take the middle.
                start = location + direction * 1e-4
                for _ in range(32):
                    hit2, loc2, normal2, _index, obj2, _matrix = scene.ray_cast(depsgraph, start, direction)
                    if not hit2:
                        break
                    if obj2 == hit_obj and normal2.dot(direction) > 0.0:
                        return (location + loc2) * 0.5
                    start = loc2 + direction * 1e-4
            return location
        # Nothing under the mouse: put it at the bone's depth.
        return view3d_utils.region_2d_to_location_3d(region, rv3d, mouse, to_world(obj, pose_bone, (0.0, 0.0, 0.0)))


class BPP_OT_add_at_cursor(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_add_at_cursor"
    bl_label = "Add at 3D Cursor"
    bl_description = "Save a pivot where the 3D cursor is (Shift+Right-click places the cursor)"
    bl_options = {'UNDO'}

    def execute(self, context):
        obj = context.active_object
        pose_bone = active_pose_bone(obj)
        add_pivot(context, pose_bone, "Pivot", to_bone_space(obj, pose_bone, context.scene.cursor.location))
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
        pose_bone = active_pose_bone(context.active_object)
        along = pose_bone.bone.length * (1.0 if self.where == 'TAIL' else 0.5)
        add_pivot(context, pose_bone, "Tail" if self.where == 'TAIL' else "Middle", (0.0, along, 0.0))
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
        pose_bone = active_pose_bone(context.active_object)
        return pose_bone is not None and custom_index(pose_bone) >= 0

    def invoke(self, context, event):
        pose_bone = active_pose_bone(context.active_object)
        self.name = pivot_name(pose_bone)
        from . import older   # (here: this file is also read on its own)
        return older.ask(context, self, width=240, title="Name this pivot")

    def draw(self, context):
        self.layout.activate_init = True  # start typing straight away
        self.layout.prop(self, "name", text="")

    def execute(self, context):
        pose_bone = active_pose_bone(context.active_object)
        if self.name.strip():
            pose_bone.bone_pivots.pivots[custom_index(pose_bone)].name = self.name.strip()
        return {'FINISHED'}


class BPP_OT_remove(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_remove"
    bl_label = "Remove Pivot"
    bl_description = "Delete the selected pivot"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        pose_bone = active_pose_bone(context.active_object)
        return pose_bone is not None and custom_index(pose_bone) >= 0

    def execute(self, context):
        pose_bone = active_pose_bone(context.active_object)
        bone_pivots = pose_bone.bone_pivots
        index = custom_index(pose_bone)
        bone_pivots.pivots.remove(index)
        bone_pivots.active_index = min(index, len(bone_pivots.pivots) - 1)  # the next one down, or the Original Pivot
        sync(context.scene)
        return {'FINISHED'}


class BPP_OT_clear(_BonePoll, Operator):
    bl_idname = "pose.bone_pivot_clear"
    bl_label = "Remove All Pivots"
    bl_description = "Delete every pivot you added to this bone (the Original Pivot stays)"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        pose_bone = active_pose_bone(context.active_object)
        return pose_bone is not None and any(not pivot.is_original for pivot in pose_bone.bone_pivots.pivots)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        pose_bone = active_pose_bone(context.active_object)
        bone_pivots = pose_bone.bone_pivots
        bone_pivots.pivots.clear()
        ensure_original(pose_bone)
        bone_pivots.active_index = 0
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
        pose_bone = active_pose_bone(context.active_object)
        return pose_bone is not None and custom_index(pose_bone) >= 0 and len(pose_bone.bone_pivots.pivots) > 2

    def execute(self, context):
        pose_bone = active_pose_bone(context.active_object)
        bone_pivots = pose_bone.bone_pivots
        index = custom_index(pose_bone)
        new_index = index - 1 if self.direction == 'UP' else index + 1
        if 0 <= new_index < len(bone_pivots.pivots) and not bone_pivots.pivots[new_index].is_original:  # the Original Pivot stays on top
            bone_pivots.pivots.move(index, new_index)
            bone_pivots.active_index = new_index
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
        pose_bone = active_pose_bone(obj)
        if pose_bone is None or not any(not pivot.is_original for pivot in pose_bone.bone_pivots.pivots):
            return False
        other = bpy.utils.flip_name(pose_bone.name)
        return other != pose_bone.name and other in obj.pose.bones

    def execute(self, context):
        obj = context.active_object
        source = active_pose_bone(obj)
        target = obj.pose.bones[bpy.utils.flip_name(source.name)]
        ensure_original(target)
        to_target = target.bone.matrix_local.inverted_safe()
        existing = {pivot.name: pivot for pivot in target.bone_pivots.pivots if not pivot.is_original}
        added = [pivot for pivot in source.bone_pivots.pivots if not pivot.is_original]
        for pivot in added:
            rest = source.bone.matrix_local @ Vector(pivot.offset)  # armature space, rest pose
            rest.x = -rest.x
            name = bpy.utils.flip_name(pivot.name)
            copy = existing.get(name)
            if copy is None:
                copy = target.bone_pivots.pivots.add()
                copy.name = name
            copy.offset = to_target @ rest
        self.report({'INFO'}, f"Mirrored {len(added)} pivot(s) to {target.name}")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def _hotkey_text(context):
    keyconfig = context.window_manager.keyconfigs.user
    keymap = keyconfig.keymaps.get('Pose') if keyconfig else None
    if keymap:
        for item in keymap.keymap_items:
            if item.idname == 'wm.call_menu_pie' and item.properties.name == PIE_MENU and item.active:
                mods = [name for name, on in (("Ctrl", item.ctrl), ("Shift", item.shift), ("Alt", item.alt),
                                              ("Cmd", item.oskey)) if on == 1]
                key = bpy.types.Event.bl_rna.properties["type"].enum_items[item.type].name
                if not key.isalnum():
                    key = item.type.replace("_", " ").title()  # "Period" reads better than "."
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
        pose_bone = active_pose_bone(context.active_object)
        layout.operator(BPP_OT_add_on_bone.bl_idname, text="Add at Bone Tail", icon='BONE_DATA').where = 'TAIL'
        layout.operator(BPP_OT_add_on_bone.bl_idname, text="Add at Bone Middle", icon='BONE_DATA').where = 'MIDDLE'
        layout.operator(BPP_OT_add_at_cursor.bl_idname, icon='PIVOT_CURSOR')
        layout.separator()
        other = bpy.utils.flip_name(pose_bone.name) if pose_bone else ""
        layout.operator(BPP_OT_mirror.bl_idname, icon='MOD_MIRROR',
                        text=f"Mirror to {other}" if pose_bone and other != pose_bone.name else "Mirror to Other Side")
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
        state = context.scene.bone_pivots
        obj = context.active_object

        if obj.mode != 'POSE':
            col = layout.column(align=True)
            col.label(text="Bone pivots work in Pose Mode.", icon='INFO')
            col.operator("object.mode_set", text="Go to Pose Mode", icon='POSE_HLT').mode = 'POSE'
            return
        pose_bone = active_pose_bone(obj)
        if pose_bone is None:
            layout.label(text="Click a bone to pick its pivot.", icon='INFO')
            return

        layout.active = state.enabled
        bone_pivots = pose_bone.bone_pivots
        in_use = custom_index(pose_bone)
        if not has_original(pose_bone):
            ensure_original_later(obj, pose_bone)  # drawing can't add it; it shows on the next redraw

        row = layout.row(align=True)
        row.label(text=pose_bone.name, icon='BONE_DATA')
        row.prop(state, "show_markers", text="", emboss=False,
                 icon='HIDE_OFF' if state.show_markers else 'HIDE_ON')

        warning = ("Connected to its parent," if pose_bone.bone.use_connect
                   else "Its location is locked," if any(pose_bone.lock_location) else "")
        if warning:
            col = layout.column(align=True)
            col.label(text=warning, icon='ERROR')
            col.label(text="so it can only turn at its head.", icon='BLANK1')

        layout.label(text="Turn around")
        row = layout.row()
        row.template_list(BPP_UL_pivots.bl_idname, "", bone_pivots, "pivots", bone_pivots, "active_index",
                          rows=3 if len(bone_pivots.pivots) < 3 else 5)
        side = row.column(align=True)
        side.operator(BPP_OT_place.bl_idname, icon='ADD', text="").mode = 'ADD'
        side.operator(BPP_OT_remove.bl_idname, icon='REMOVE', text="")
        side.separator()
        side.menu(BPP_MT_specials.bl_idname, icon='DOWNARROW_HLT', text="")
        if len(bone_pivots.pivots) > 2:
            side.separator()
            side.operator(BPP_OT_reorder.bl_idname, icon='TRIA_UP', text="").direction = 'UP'
            side.operator(BPP_OT_reorder.bl_idname, icon='TRIA_DOWN', text="").direction = 'DOWN'

        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator(BPP_OT_place.bl_idname, text="Add Pivot", icon='ADD').mode = 'ADD'
        row.operator(BPP_OT_add_at_cursor.bl_idname, text="At Cursor", icon='PIVOT_CURSOR')

        if in_use >= 0:
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Position on the bone")
            col.prop(bone_pivots.pivots[in_use], "offset", text="")
            box.operator(BPP_OT_place.bl_idname, text="Click a New Spot", icon='EYEDROPPER').mode = 'MOVE'

        col = layout.column(align=True)
        if not state.enabled:
            col.label(text="Off: R / S use Blender's own pivot", icon='PIVOT_MEDIAN')
        elif local_pivot(pose_bone) is None:
            col.label(text=f"R / S use: {ORIGINAL_NAME}", icon='PIVOT_INDIVIDUAL')
        else:
            col.label(text=f"R / S use: {pivot_name(pose_bone)}", icon='PIVOT_CURSOR')
        hotkey = _hotkey_text(context)
        if hotkey:
            col.label(text=f"Pivot pie: {hotkey}", icon='BLANK1')


class BPP_MT_all(Menu):
    bl_idname = "BPP_MT_all"
    bl_label = "All Pivots"

    def draw(self, context):
        pose_bone = active_pose_bone(context.active_object)
        if pose_bone is None:
            return
        active = pose_bone.bone_pivots.active_index
        for i, pivot in enumerate(pose_bone.bone_pivots.pivots):
            props = self.layout.operator(BPP_OT_set.bl_idname, text=ORIGINAL_NAME if pivot.is_original else pivot.name,
                                      icon='RADIOBUT_ON' if i == active else 'RADIOBUT_OFF')
            props.index = i


class BPP_MT_pie(Menu):
    bl_idname = PIE_MENU
    bl_label = "Bone Pivot"

    def draw(self, context):
        pie = self.layout.menu_pie()
        pose_bone = active_pose_bone(context.active_object)
        if pose_bone is None:
            pie.label(text="Click a bone in Pose Mode first")
            return
        bone_pivots = pose_bone.bone_pivots
        added = [i for i, pivot in enumerate(bone_pivots.pivots) if not pivot.is_original]

        def item(i, name):
            props = pie.operator(BPP_OT_set.bl_idname, text=name,
                              icon='RADIOBUT_ON' if i == bone_pivots.active_index else 'RADIOBUT_OFF')
            props.index = i

        # Pie slots fill in this order: left, right, bottom, top, top-left, top-right, bottom-left, bottom-right.
        item(0, ORIGINAL_NAME)  # the Original Pivot is always row 0 (or will be once the panel has run)
        if not added:
            pie.operator(BPP_OT_place.bl_idname, text="Add a Pivot", icon='ADD').mode = 'ADD'
        elif len(added) <= 7:
            for i in added:
                item(i, bone_pivots.pivots[i].name)
        else:
            for i in added[:6]:
                item(i, bone_pivots.pivots[i].name)
            pie.menu(BPP_MT_all.bl_idname, text=f"All {len(bone_pivots.pivots)} Pivots", icon='THREE_DOTS')


class BPP_Prefs(AddonPreferences):
    bl_idname = ADDON_ID

    def draw(self, context):
        import rna_keymap_ui
        layout = self.layout
        layout.label(text="Pie menu hotkey (Pose Mode):")
        keyconfig = context.window_manager.keyconfigs.user
        keymap = keyconfig.keymaps.get('Pose')
        if keymap is None:
            return
        for item in keymap.keymap_items:
            if item.idname == 'wm.call_menu_pie' and item.properties.name == PIE_MENU:
                rna_keymap_ui.draw_kmi([], keyconfig, keymap, item, layout, 0)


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


def _disc(middle_x, middle_y, radius, segments=20):
    verts = [(middle_x, middle_y)] + [(middle_x + radius * math.cos(2 * math.pi * i / segments),
                          middle_y + radius * math.sin(2 * math.pi * i / segments)) for i in range(segments)]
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
    state = context.scene.bone_pivots
    if not (state.enabled and state.show_markers):
        return
    space = context.space_data
    if space is None or not space.overlay.show_overlays:
        return
    obj = context.active_object
    pose_bone = active_pose_bone(obj)
    region, rv3d = context.region, context.region_data
    if pose_bone is None or rv3d is None:
        return

    bone_pivots = pose_bone.bone_pivots
    in_use = custom_index(pose_bone)
    points = [(to_world(obj, pose_bone, pivot.offset), pivot.name, i == in_use)
              for i, pivot in enumerate(bone_pivots.pivots) if not pivot.is_original]
    if in_use < 0:
        points.append((to_world(obj, pose_bone, (0.0, 0.0, 0.0)), ORIGINAL_NAME, True))  # the head, in use
    if not points:
        return

    if _shader is None:
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    ui_scale = context.preferences.system.ui_scale
    font = 0
    gpu.state.blend_set('ALPHA')
    _shader.bind()

    cover = _hud_cover(context)
    head = view3d_utils.location_3d_to_region_2d(region, rv3d, to_world(obj, pose_bone, (0.0, 0.0, 0.0)))
    for world, name, active in sorted(points, key=lambda pivot: pivot[2]):  # the one in use on top
        on_screen = view3d_utils.location_3d_to_region_2d(region, rv3d, world)
        if on_screen is None:
            continue
        x, y = on_screen
        radius = (6.0 if active else 4.0) * ui_scale
        blf.size(font, (12.0 if active else 11.0) * ui_scale)
        label_x = x + radius + 5.0 * ui_scale
        if _under(cover, (x, y), (label_x, y), (label_x + blf.dimensions(font, name)[0], y)):
            continue
        if active and head is not None and (on_screen - head).length > 8 * ui_scale and not _under(cover, tuple(head)):
            line = batch_for_shader(_shader, 'LINES', {"pos": [tuple(head), (x, y)]})
            _shader.uniform_float("color", (1.0, 0.63, 0.2, 0.55))
            line.draw(_shader)
        _fill(*_disc(x, y, radius + 2.0 * ui_scale), (0.0, 0.0, 0.0, 0.75))
        _fill(*_disc(x, y, radius), (1.0, 0.63, 0.2, 1.0) if active else (0.85, 0.85, 0.85, 0.9))
        if active:
            _fill(*_disc(x, y, radius * 0.35), (0.1, 0.1, 0.1, 1.0))

        blf.enable(font, blf.SHADOW)
        blf.shadow(font, 3, 0.0, 0.0, 0.0, 0.9)
        blf.shadow_offset(font, 1, -1)
        blf.color(font, *((1.0, 0.85, 0.6, 1.0) if active else (0.85, 0.85, 0.85, 0.85)))
        blf.position(font, label_x, y - 4.0 * ui_scale, 0.0)
        blf.draw(font, name)
        blf.disable(font, blf.SHADOW)
        _shader.bind()
    gpu.state.blend_set('NONE')


def _draw_placing():
    """While click-placing: the part's outline and its snap dots, the one under the mouse lit up and named."""
    global _shader
    state = _placing
    context = bpy.context
    if state is None or context.area != state["area"] or not state["dots"]:
        return
    region, rv3d = context.region, context.region_data
    if rv3d is None:
        return
    if _shader is None:
        _shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    ui_scale = context.preferences.system.ui_scale
    gpu.state.blend_set('ALPHA')
    _shader.bind()

    if state["box"] is not None:
        matrix, low, high = state["box"]
        corners = [view3d_utils.location_3d_to_region_2d(region, rv3d, matrix @ Vector((x, y, z)))
                   for x in (low.x, high.x) for y in (low.y, high.y) for z in (low.z, high.z)]
        lines = [tuple(corners[corner]) for start, end in _BOX_EDGES if corners[start] is not None and corners[end] is not None
                 for corner in (start, end)]
        if lines:
            gpu.state.line_width_set(1.5)
            _shader.uniform_float("color", (0.25, 0.85, 0.7, 0.6))
            batch_for_shader(_shader, 'LINES', {"pos": lines}).draw(_shader)
            gpu.state.line_width_set(1.0)

    cover = _hud_cover(context)
    hover = state["hover"]
    label = None
    for i, (world, name, seen) in enumerate(state["dots"]):
        on_screen = view3d_utils.location_3d_to_region_2d(region, rv3d, world)
        if on_screen is None or _under(cover, (on_screen.x, on_screen.y)):
            continue
        bone_dot = any(part in ("Joint", "Bone middle", "Bone tail") for part in name.split(" · "))
        if i == hover:
            label = (on_screen, name)
            continue
        radius = (3.5 if seen else 2.5) * ui_scale
        _fill(*_disc(on_screen.x, on_screen.y, radius + 1.5 * ui_scale, 12), (0.0, 0.0, 0.0, 0.7 if seen else 0.3))
        color = (0.45, 0.75, 1.0) if bone_dot else (0.95, 0.95, 0.95)
        _fill(*_disc(on_screen.x, on_screen.y, radius, 12), (*color, 0.95 if seen else 0.4))
    if label is not None:
        on_screen, name = label
        radius = 6.5 * ui_scale
        _fill(*_disc(on_screen.x, on_screen.y, radius + 2.0 * ui_scale), (0.0, 0.0, 0.0, 0.8))
        _fill(*_disc(on_screen.x, on_screen.y, radius), (1.0, 0.63, 0.2, 1.0))
        _fill(*_disc(on_screen.x, on_screen.y, radius * 0.35), (0.1, 0.1, 0.1, 1.0))
        font = 0
        blf.size(font, 13.0 * ui_scale)
        blf.enable(font, blf.SHADOW)
        blf.shadow(font, 3, 0.0, 0.0, 0.0, 0.9)
        blf.shadow_offset(font, 1, -1)
        blf.color(font, 1.0, 0.85, 0.6, 1.0)
        blf.position(font, on_screen.x + radius + 6.0 * ui_scale, on_screen.y + 4.0 * ui_scale, 0.0)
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
    return tuple(cls for cls in classes if hud is None or cls is not BPP_Prefs)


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
    state = context.scene.bone_pivots if hasattr(context.scene, "bone_pivots") else None
    if state is None or _skipped:
        return {"on": False, "action": None, "disabled": True}
    return {"on": state.enabled, "action": ("op", "wm.context_toggle", {"data_path": "scene.bone_pivots.enabled"})}


def _hud_build(builder, context):
    if _skipped:
        builder.text("The separate Bone Pivot Presets add-on is still on. Turn it off in Preferences > Add-ons, "
               "then turn Mastery off and on.", color="text")
        return
    obj = context.active_object
    if obj is None or obj.type != 'ARMATURE':
        builder.text("Select an armature to use its pivots.", color="text")
        return
    if obj.mode != 'POSE':
        builder.block("Pivots work in Pose Mode", 200.0)
        builder.buttons([("pivot:pose", "Go to Pose Mode", ("op", "object.mode_set", {"mode": 'POSE'}), {"style": "primary"})])
        return
    pose_bone = active_pose_bone(obj)
    if pose_bone is None:
        builder.text("Click a bone to pick its pivot.", color="text")
        return
    state = context.scene.bone_pivots
    bone_pivots = pose_bone.bone_pivots
    if not has_original(pose_bone):
        ensure_original_later(obj, pose_bone)  # drawing can't add it; it shows on the next redraw
    rows = []
    for i, pivot in enumerate(list(bone_pivots.pivots) or [None]):
        rows.append({"text": ORIGINAL_NAME if pivot is None or pivot.is_original else pivot.name, "on": i == bone_pivots.active_index or pivot is None,
                     "muted": not state.enabled, "pick": ("op", "pose.bone_pivot_set", {"index": i})})
    hud = _hud()
    name = hud.plain(pose_bone.name)
    builder.listing(name + " turns around", "pivot", rows, 190.0, _view["offset"], _hud_scroll)
    custom = custom_index(pose_bone) >= 0
    other = bpy.utils.flip_name(pose_bone.name)
    can_mirror = (other != pose_bone.name and other in obj.pose.bones
                  and any(not pivot.is_original for pivot in bone_pivots.pivots))
    disabled = {"disabled": True}
    builder.block("Pivots", 208.0)
    builder.buttons([
        ("pivot:add", "Add", ("op", "pose.bone_pivot_place", {"mode": 'ADD'}), {"style": "primary"}),
        ("pivot:rename", "Rename", ("op", "pose.bone_pivot_rename", {}), {} if custom else disabled),
        ("pivot:cursor", "At cursor", ("op", "pose.bone_pivot_add_at_cursor", {}), {}),
        ("pivot:mirror", "Mirror", ("op", "pose.bone_pivot_mirror", {}), {} if can_mirror else disabled),
        ("pivot:move", "Move", ("op", "pose.bone_pivot_place", {"mode": 'MOVE'}), {} if custom else disabled),
        ("pivot:remove", "Remove", ("op", "pose.bone_pivot_remove", {}), {} if custom else disabled),
    ], cols=2)
    builder.block("View", 170.0)
    builder.switch("pivot:dots", "Show pivot dots", state.show_markers,
             ("op", "wm.context_toggle", {"data_path": "scene.bone_pivots.show_markers"}))
    hotkey = _hotkey_text(context)
    if hotkey:
        builder.pair("Pie menu", hotkey)
    if not state.enabled:
        builder.note("Pivots are off: R and S use Blender's own pivot.")
    if pose_bone.bone.use_connect or any(pose_bone.lock_location):
        why = "connected to its parent" if pose_bone.bone.use_connect else "locked in place"
        builder.note("%s is %s, so it can only turn at its head." % (name, why), color="warn")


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

    for name, handler in _handlers:
        getattr(bpy.app.handlers, name).append(handler)
    _draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_markers, (), 'WINDOW', 'POST_PIXEL')
    _draw_place_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_placing, (), 'WINDOW', 'POST_PIXEL')

    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig:
        keymap = keyconfig.keymaps.new(name='Pose', space_type='EMPTY')
        item = keymap.keymap_items.new('wm.call_menu_pie', 'PERIOD', 'PRESS', alt=True)
        item.properties.name = PIE_MENU
        _keymaps.append((keymap, item))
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
    for keymap, item in _keymaps:
        keymap.keymap_items.remove(item)
    _keymaps.clear()

    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, 'WINDOW')
        _draw_handle = None
    if _draw_place_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_place_handle, 'WINDOW')
        _draw_place_handle = None
    _placing = None
    _shader = None
    for name, handler in _handlers:
        handlers = getattr(bpy.app.handlers, name)
        if handler in handlers:
            handlers.remove(handler)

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
