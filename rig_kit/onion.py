# SPDX-License-Identifier: GPL-3.0-or-later
"""Onion skin: see-through ghosts of the rig at the keys (or every N frames) around the current frame, and
pinned poses (pin the pose you have, try another, paste the pinned one back).

How it works (read before changing it):
- The rig is the active armature, or the armature the active object follows. A rig that itself follows another
  (a cape rig whose root bone is Child Of the body) hands over to that one. Everything that moves with the rig
  is part of the ghost: children, objects with a constraint on it (R6 parts with Child Of), meshes with its
  Armature modifier, and rigs that follow it, recursively.
- Rigid parts (no deforming modifier) keep one GPU batch and are drawn with their matrix at each ghost frame.
  Skinned parts store their deformed points per ghost frame.
- Ghost frames are read by stepping the scene to each frame (so IK and constraints are right), in a timer,
  never while you drag, scrub or play. Before stepping, the value of every animated channel is saved, and put
  back after, so unkeyed changes on the current frame are kept. Pivot and the other per-frame tools sleep
  meanwhile (shared.begin_bake). Read frames are cached until a key, handle or constraint changes.
- Draw in front: each ghost first sets the depth under it to far, then draws with its own depth, so it shows
  over the rig and never over itself.
"""
import hashlib
import math
import time
import traceback

import bpy
import gpu
import numpy as np
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

from . import dock_icons, hud, noise, shared
from . import path_curves as curve

MAX_CACHE = 48      # ghost frames kept
PER_TICK = 6        # frames read per timer tick
SETTLE = 0.08       # seconds after the last frame change before reading
MAX_PINS = 4
DEFORMERS = {'ARMATURE', 'LATTICE', 'MESH_DEFORM', 'SURFACE_DEFORM', 'HOOK', 'CURVE', 'CLOTH', 'SOFT_BODY',
             'CAST', 'WAVE', 'SIMPLE_DEFORM', 'LAPLACIANDEFORM', 'SHRINKWRAP', 'SMOOTH', 'CORRECTIVE_SMOOTH',
             'LAPLACIANSMOOTH', 'DISPLACE', 'WARP', 'NODES', 'MESH_CACHE', 'MESH_SEQUENCE_CACHE', 'EXPLODE',
             'OCEAN', 'DYNAMIC_PAINT', 'PARTICLE_INSTANCE', 'SKIN', 'VOLUME_DISPLACE'}
POSE_PROPS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")


# ---------------------------------------------------------------- state

class _Part:
    """One mesh that moves with the rig: its topology, and for a rigid part its points in its own space."""

    def __init__(self, name, rigid, coords, tris, edges):
        self.name, self.rigid = name, rigid
        self.nverts = len(coords)
        self.tris, self.edges = tris, edges
        self.co = coords if rigid else None
        self.batches = {}   # rigid only: look -> batch


class _Ghost:
    """The rig at one frame (or a pinned pose): rigid part matrices, skinned part points, bone lines."""

    def __init__(self, frame):
        self.frame = frame
        self.rigid = {}     # part name -> world Matrix
        self.skin = {}      # part name -> (n, 3) float32 world points
        self.bones = None   # (k, 2, 3) float32 head / tail, world
        self.bone_ids = []  # (armature, bone) of each line
        self.batches = {}   # (part name, look) -> batch, skinned parts and bones


class _State:
    def __init__(self):
        self.reset()

    def reset(self):
        self.rig = ""           # rig the cache belongs to
        self.sig = None         # which parts, and their vertex counts
        self.fp = None          # keys / handles / constraints fingerprint
        self.version = 0        # bumps when the cache is thrown away
        self.parts = {}         # name -> _Part
        self.group = []         # names of the objects that move with the rig
        self.bone_names = {}    # armature name -> visible bone names
        self.frames = {}        # frame -> _Ghost
        self.pins = []          # dicts: ghost, rig, pose {bone: {prop: value}}
        self.keys = (None, [])  # ((rig, version, selection), sorted key frames)
        self.last_poke = 0.0


_S = _State()


def _st(scene=None):
    scene = scene if scene is not None else bpy.context.scene
    return getattr(scene, "rigkit_onion", None)


# ---------------------------------------------------------------- the rig and what moves with it

def _targets(obj):
    """Objects ob follows: parent, constraint targets (its own, and its bones' for an armature), Armature
    modifier objects."""
    followed = []
    if obj.parent is not None:
        followed.append(obj.parent)
    for constraint in getattr(obj, "constraints", ()):
        target = getattr(constraint, "target", None)
        if target is not None:
            followed.append(target)
    if obj.type == 'ARMATURE' and obj.pose is not None:
        for pose_bone in obj.pose.bones:
            for constraint in pose_bone.constraints:
                target = getattr(constraint, "target", None)
                if target is not None and target is not obj:
                    followed.append(target)
    for modifier in getattr(obj, "modifiers", ()):
        target = getattr(modifier, "object", None)
        if modifier.type == 'ARMATURE' and target is not None:
            followed.append(target)
    return followed


def _leader(armature):
    """The rig an armature follows, climbing (a cape rig Child Of the body rig gives the body rig)."""
    seen = {armature.name}
    for _ in range(6):
        leader = next((target for target in _targets(armature) if target.type == 'ARMATURE' and target.name not in seen), None)
        if leader is None:
            return armature
        seen.add(leader.name)
        armature = leader
    return armature


def find_rig(context):
    """The rig to ghost: from the active object, else the one in use."""
    obj = getattr(context, "active_object", None)
    if obj is None:
        view_layer = getattr(context, "view_layer", None)
        obj = view_layer.objects.active if view_layer is not None else None
    armature = None
    if obj is not None:
        if obj.type == 'ARMATURE':
            armature = obj
        else:
            armature = next((target for target in _targets(obj) if target.type == 'ARMATURE'), None)
    if armature is None:
        armature = bpy.data.objects.get(_S.rig) if _S.rig else None
        if armature is not None and armature.type != 'ARMATURE':
            armature = None
    return _leader(armature) if armature is not None else None


def rig_group(scene, rig):
    """rig plus every object in the scene that moves with it, by name."""
    group = {rig.name}
    objs = list(scene.objects)
    changed = True
    while changed:
        changed = False
        for other in objs:
            if other.name in group:
                continue
            if any(target.name in group for target in _targets(other)):
                group.add(other.name)
                changed = True
    return sorted(group)


def _is_rigid(obj):
    keys = getattr(obj.data, "shape_keys", None)
    if keys is not None and keys.animation_data is not None:
        return False
    return not any(modifier.show_viewport and modifier.type in DEFORMERS for modifier in obj.modifiers)


def _bone_visible(armature, pose_bone):
    bone = pose_bone.bone
    if bone.hide:
        return False
    collections = list(bone.collections)
    if not collections:
        return True
    return any(getattr(collection, "is_visible_effectively", collection.is_visible) for collection in collections)


def _signature(scene, rig):
    group = rig_group(scene, rig)
    meshes = []
    for name in group:
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.type == 'MESH' and obj.visible_get():
            meshes.append((name, _is_rigid(obj), len(obj.data.vertices)))
    arms = tuple((name, tuple(pose_bone.name for pose_bone in bpy.data.objects[name].pose.bones
                           if _bone_visible(bpy.data.objects[name], pose_bone)))
                 for name in group if bpy.data.objects[name].type == 'ARMATURE' and bpy.data.objects[name].visible_get())
    return group, (rig.name, tuple(meshes), arms)


def _mesh_arrays(evaluated):
    """Points (object space), triangles and edges of an evaluated mesh object."""
    mesh = evaluated.to_mesh()
    try:
        vert_count = len(mesh.vertices)
        coords = np.empty(vert_count * 3, np.float32)
        mesh.vertices.foreach_get("co", coords)
        try:
            mesh.calc_loop_triangles()
        except Exception:
            pass
        tri_count = len(mesh.loop_triangles)
        tris = np.empty(tri_count * 3, np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        edge_count = len(mesh.edges)
        edges = np.empty(edge_count * 2, np.int32)
        mesh.edges.foreach_get("vertices", edges)
    finally:
        evaluated.to_mesh_clear()
    return coords.reshape(vert_count, 3), tris.reshape(tri_count, 3), edges.reshape(edge_count, 2)


def _build_parts(signature, depsgraph):
    parts = {}
    for name, rigid, _vert_count in signature[1]:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        try:
            coords, tris, edges = _mesh_arrays(obj.evaluated_get(depsgraph))
        except Exception:
            continue
        if len(tris):
            parts[name] = _Part(name, rigid, coords, tris, edges)
    return parts


# ---------------------------------------------------------------- keys, fingerprint, ghost frames

def _selected_bones(rig):
    selected = []
    for pose_bone in rig.pose.bones:
        is_selected = getattr(pose_bone, "select", None)
        if is_selected is None:
            is_selected = pose_bone.bone.select
        if is_selected:
            selected.append(pose_bone.name)
    return tuple(selected)


def key_frames(rig, bones=None):
    """Sorted frames that have a key on the rig (only on these bones, when given)."""
    fcurves = curve.get_anim_fcurves(rig) or []
    prefixes = tuple('pose.bones["%s"]' % bpy.utils.escape_identifier(bone) for bone in bones) if bones else None
    found = set()
    for fcurve in fcurves:
        if prefixes is not None and not fcurve.data_path.startswith(prefixes):
            continue
        key_count = len(fcurve.keyframe_points)
        if not key_count:
            continue
        coords = np.empty(key_count * 2, np.float32)
        fcurve.keyframe_points.foreach_get("co", coords)
        found.update(np.round(coords[0::2], 3).tolist())
    return sorted(found)


def _fingerprint(group):
    """Changes when any key, handle, interpolation or constraint setting of the group changes."""
    hasher = hashlib.blake2b(digest_size=16)
    for name in group:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        anim = obj.animation_data
        hasher.update(("%s|%s|" % (name, anim.action.name if anim is not None and anim.action is not None else "")).encode())
        for fcurve in curve.get_anim_fcurves(obj) or []:
            keys = fcurve.keyframe_points
            key_count = len(keys)
            hasher.update(("%s%d%d%d%s" % (fcurve.data_path, fcurve.array_index, fcurve.mute, key_count, noise.mark(fcurve) or "")).encode())
            if key_count:
                buffer = np.empty(key_count * 2, np.float32)
                for prop in ("co", "handle_left", "handle_right"):
                    keys.foreach_get(prop, buffer)
                    hasher.update(buffer.tobytes())
                interpolations = np.empty(key_count, np.int32)
                keys.foreach_get("interpolation", interpolations)
                hasher.update(interpolations.tobytes())
        cons = list(getattr(obj, "constraints", ()))
        if obj.type == 'ARMATURE':
            for pose_bone in obj.pose.bones:
                cons.extend(pose_bone.constraints)
        for constraint in cons:
            hasher.update(("%s%s%d%.4f%s" % (constraint.name, constraint.type, constraint.mute, constraint.influence,
                                         getattr(getattr(constraint, "target", None), "name", ""))).encode())
    return hasher.hexdigest()


def wanted_frames(scene, rig, settings=None):
    """(before, after) ghost frames for the current frame, each ordered nearest first."""
    settings = settings if settings is not None else _st(scene)
    now = round(scene.frame_current + scene.frame_subframe, 3)
    if settings.mode == 'FRAMES':
        before = [round(now - settings.step * i, 3) for i in range(1, settings.before + 1)]
        after = [round(now + settings.step * i, 3) for i in range(1, settings.after + 1)]
        return before, after
    selected = _selected_bones(rig) if settings.selected_keys else None
    stamp = (rig.name, _S.version, _S.fp, selected)
    if _S.keys[0] != stamp:
        _S.keys = (stamp, key_frames(rig, selected))
    keys = _S.keys[1]
    before = [frame for frame in keys if frame < now - 1e-3][::-1][:settings.before]
    after = [frame for frame in keys if frame > now + 1e-3][:settings.after]
    return before, after


# ---------------------------------------------------------------- reading the rig at other frames

def _animated_values(group):
    """(owner, attribute, index, value) of every animated channel of the group, as it is now."""
    values = []
    for name in group:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        for fcurve in curve.get_anim_fcurves(obj) or []:
            path = fcurve.data_path
            if path.endswith("]") or "." not in path:
                owner_path, attr = "", path
            else:
                owner_path, attr = path.rsplit(".", 1)
            try:
                owner = obj.path_resolve(owner_path) if owner_path else obj
                value = getattr(owner, attr)
                if hasattr(value, "__len__") and not isinstance(value, str):
                    values.append((owner, attr, fcurve.array_index, value[fcurve.array_index]))
                elif not owner_path and path.endswith("]"):
                    continue   # custom properties: left to the keys
                else:
                    values.append((owner, attr, -1, value))
            except Exception:
                continue
    return values


def _put_back(values):
    changed = False
    for owner, attr, index, value in values:
        try:
            if index >= 0:
                array = getattr(owner, attr)
                if array[index] != value:
                    array[index] = value
                    changed = True
            elif getattr(owner, attr) != value:
                setattr(owner, attr, value)
                changed = True
        except Exception:
            pass
    return changed


def _snapshot(depsgraph, frame):
    ghost = _Ghost(frame)
    for name, part in _S.parts.items():
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        evaluated = obj.evaluated_get(depsgraph)
        if part.rigid:
            ghost.rigid[name] = evaluated.matrix_world.copy()
            continue
        try:
            coords, _tris, _edges = _mesh_arrays(evaluated)
        except Exception:
            continue
        if len(coords) != part.nverts:
            continue
        matrix = np.array(evaluated.matrix_world, np.float32)
        ghost.skin[name] = coords @ matrix[:3, :3].T + matrix[:3, 3]
    lines, ids = [], []
    for arm_name, names in _S.bone_names.items():
        armature = bpy.data.objects.get(arm_name)
        if armature is None:
            continue
        evaluated = armature.evaluated_get(depsgraph)
        matrix_world = evaluated.matrix_world
        for bone_name in names:
            pose_bone = evaluated.pose.bones.get(bone_name)
            if pose_bone is not None:
                lines.append((tuple(matrix_world @ pose_bone.head), tuple(matrix_world @ pose_bone.tail)))
                ids.append((arm_name, bone_name))
    ghost.bones = np.array(lines, np.float32).reshape(-1, 2, 3)
    ghost.bone_ids = ids
    return ghost


def _read_frames(scene, frames):
    """Ghosts of the rig at these frames. The scene is put back as it was, unkeyed changes included."""
    ghosts = {}
    saved = _animated_values(_S.group)
    frame_before, subframe_before = scene.frame_current, scene.frame_subframe
    shared.begin_bake()
    try:
        with curve.ctx_override():
            for frame in frames:
                whole = math.floor(frame)
                scene.frame_set(int(whole), subframe=float(frame - whole))
                ghosts[frame] = _snapshot(bpy.context.evaluated_depsgraph_get(), frame)
    finally:
        try:
            with curve.ctx_override():
                scene.frame_set(frame_before, subframe=subframe_before)
                if _put_back(saved):
                    bpy.context.view_layer.update()
        finally:
            shared.end_bake()
    return ghosts


def _clear_frames():
    _S.frames.clear()
    _S.version += 1


def prepare(scene, rig):
    """Point the cache at this rig; throw it away when its parts, keys or constraints changed."""
    if rig.name != _S.rig:
        _S.rig, _S.sig, _S.fp = rig.name, None, None
        _S.parts, _S.bone_names = {}, {}
        _clear_frames()
    group, signature = _signature(scene, rig)
    if signature != _S.sig:
        _S.group = group
        _S.bone_names = {name: names for name, names in signature[2]}
        with curve.ctx_override():
            _S.parts = _build_parts(signature, bpy.context.evaluated_depsgraph_get())
        _S.sig = signature
        _clear_frames()
    fingerprint = _fingerprint(group)
    if fingerprint != _S.fp:
        _S.fp = fingerprint
        _clear_frames()


def refresh(context=None, force=False):
    """Bring the cache up to date and read the missing ghost frames (at most PER_TICK unless force).
    Returns True when frames are still missing."""
    context = context if context is not None else bpy.context
    scene = context.scene
    settings = _st(scene)
    if settings is None or not settings.on:
        return False
    rig = find_rig(context)
    if rig is None:
        return False
    if not force:
        if curve.is_busy() or shared.baking():
            return True
        if getattr(context, "mode", "OBJECT") not in {'OBJECT', 'POSE'}:
            return False
    prepare(scene, rig)
    before, after = wanted_frames(scene, rig, settings)
    want = before + after
    missing = [frame for frame in want if frame not in _S.frames]
    todo = missing if force else missing[:PER_TICK]
    if todo:
        _S.frames.update(_read_frames(scene, todo))
        if len(_S.frames) > MAX_CACHE:
            now = scene.frame_current
            keep = set(want)
            for frame in sorted(_S.frames, key=lambda ghost_frame: -abs(ghost_frame - now)):
                if len(_S.frames) <= MAX_CACHE:
                    break
                if frame not in keep:
                    del _S.frames[frame]
        hud.tag_redraw()
    return len(missing) > len(todo)


def _tick():
    try:
        if time.monotonic() - _S.last_poke < SETTLE:
            return 0.05
        for window in bpy.context.window_manager.windows:
            screen = window.screen
            if screen is not None and screen.is_animation_playing and not _st().show_playback:
                return None
        return 0.02 if refresh() else None
    except Exception:
        traceback.print_exc()
        return None


def request():
    if not bpy.app.background and not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=0.05)


@persistent
def _on_frame(scene, *_args):
    if shared.baking():
        return
    settings = _st(scene)
    if settings is not None and settings.on:
        _S.last_poke = time.monotonic()
        request()


@persistent
def _on_depsgraph(scene, *_args):
    if shared.baking():
        return
    settings = _st(scene)
    if settings is not None and settings.on:
        request()


@persistent
def _on_load(*_args):
    _drop_gpu()
    _S.reset()


# ---------------------------------------------------------------- pinned poses

def _pose_values(rig):
    pose = {}
    for pose_bone in rig.pose.bones:
        values = {"rotation_mode": pose_bone.rotation_mode}
        for prop in POSE_PROPS:
            values[prop] = tuple(getattr(pose_bone, prop))
        pose[pose_bone.name] = values
    return pose


def pin(context):
    """Pin the pose the rig has now (unkeyed changes included). Returns the pin count."""
    rig = find_rig(context)
    if rig is None:
        return 0
    prepare(context.scene, rig)
    depsgraph = context.evaluated_depsgraph_get()
    ghost = _snapshot(depsgraph, None)
    _S.pins.append({"ghost": ghost, "rig": rig.name, "pose": _pose_values(rig)})
    del _S.pins[:-MAX_PINS]
    hud.tag_redraw()
    return len(_S.pins)


def paste(context):
    """Put the last pinned pose on the selected bones (all bones when none is selected). Keys them when
    auto-keying is on. Returns the bones changed."""
    if not _S.pins:
        return []
    pinned = _S.pins[-1]
    rig = bpy.data.objects.get(pinned["rig"])
    if rig is None:
        return []
    selected = set(_selected_bones(rig))
    auto = context.scene.tool_settings.use_keyframe_insert_auto
    done = []
    for name, values in pinned["pose"].items():
        pose_bone = rig.pose.bones.get(name)
        if pose_bone is None or (selected and name not in selected):
            continue
        pose_bone.rotation_mode = values["rotation_mode"]
        for prop in POSE_PROPS:
            setattr(pose_bone, prop, values[prop])
        if auto:
            rotation = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
                pose_bone.rotation_mode, "rotation_euler")
            for prop in ("location", rotation, "scale"):
                try:
                    pose_bone.keyframe_insert(prop, group=name)
                except Exception:
                    pass
        done.append(name)
    context.view_layer.update()
    return done


def clear_pins():
    _S.pins.clear()
    hud.tag_redraw()


# ---------------------------------------------------------------- drawing

_SOLID_VERT = """
void main()
{
  gl_Position = mvp * vec4(pos, 1.0);
  v_shade = 0.55 + 0.45 * abs(dot(nrow.xyz, nor)) / max(nrow.w, 1e-6);
}
"""

_SOLID_FRAG = """
void main()
{
  vec4 col = vec4(color.rgb * v_shade, color.a);
  if (srgbTarget) {
    vec3 c = max(col.rgb, vec3(0.0));
    col.rgb = mix(c * (1.0 / 12.92), pow((c + 0.055) * (1.0 / 1.055), vec3(2.4)), step(vec3(0.04045), c));
  }
  FragColor = col;
}
"""


class _GPU:
    solid = None
    failed = False


def _solid_shader():
    if _GPU.failed:
        return None
    if _GPU.solid is None:
        try:
            interface = gpu.types.GPUStageInterfaceInfo("rigkit_onion_iface")
            interface.smooth('FLOAT', "v_shade")
            info = gpu.types.GPUShaderCreateInfo()
            info.push_constant('MAT4', "mvp")
            info.push_constant('VEC4', "nrow")
            info.push_constant('VEC4', "color")
            info.push_constant('BOOL', "srgbTarget")
            info.vertex_in(0, 'VEC3', "pos")
            info.vertex_in(1, 'VEC3', "nor")
            info.vertex_out(interface)
            info.fragment_out(0, 'VEC4', "FragColor")
            info.vertex_source(_SOLID_VERT)
            info.fragment_source(_SOLID_FRAG)
            _GPU.solid = gpu.shader.create_from_info(info)
        except Exception as error:
            _GPU.failed = True
            print("Mastery Onion: solid ghosts unavailable, drawing wires:", error)
    return _GPU.solid


def _drop_gpu():
    for part in _S.parts.values():
        part.batches.clear()
    for ghost in list(_S.frames.values()) + [pinned["ghost"] for pinned in _S.pins]:
        ghost.batches.clear()


def _tri_arrays(coords, tris):
    """Flat-shaded corners: positions and face normals, one per triangle corner."""
    corners = coords[tris]                                   # (t, 3, 3)
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    return corners.reshape(-1, 3), np.repeat(normals, 3, axis=0)


def _batch(look, coords, part):
    if look == 'SOLID':
        positions, normals = _tri_arrays(coords, part.tris)
        return batch_for_shader(_solid_shader(), 'TRIS', {"pos": positions, "nor": normals})
    return batch_for_shader(gpu.shader.from_builtin('UNIFORM_COLOR'), 'LINES', {"pos": coords}, indices=part.edges)


def current_matrices():
    """World matrices of the rigid parts as they are now."""
    matrices = {}
    for name, part in _S.parts.items():
        obj = bpy.data.objects.get(name) if part.rigid else None
        if obj is not None:
            matrices[name] = obj.matrix_world
    return matrices


def _same(first, second, tolerance=1e-4):
    return all(abs(x - y) < tolerance for row_a, row_b in zip(first, second) for x, y in zip(row_a, row_b))


def moved_parts(ghost, now):
    """Rigid parts of a ghost that are not where they are now (the others would only tint the rig)."""
    return [name for name, matrix in ghost.rigid.items() if name in _S.parts and not (name in now and _same(matrix, now[name]))]


def moved_bones(ghost):
    """Bone lines of a ghost that are not where the bones are now."""
    if ghost.bones is None or not len(ghost.bones):
        return np.zeros((0, 2, 3), np.float32)
    current = np.empty_like(ghost.bones)
    for i, (arm_name, name) in enumerate(ghost.bone_ids):
        armature = bpy.data.objects.get(arm_name)
        pose_bone = armature.pose.bones.get(name) if armature is not None else None
        if pose_bone is None:
            current[i] = np.inf
            continue
        matrix_world = armature.matrix_world
        current[i] = (tuple(matrix_world @ pose_bone.head), tuple(matrix_world @ pose_bone.tail))
    keep = np.abs(ghost.bones - current).reshape(len(current), -1).max(axis=1) > 1e-4
    return ghost.bones[keep]


def _items(ghost, look, now):
    """(batch, model matrix or None) of every part of a ghost that moved."""
    items = []
    for name in moved_parts(ghost, now):
        part = _S.parts[name]
        matrix = ghost.rigid[name]
        batch = part.batches.get(look)
        if batch is None:
            batch = part.batches[look] = _batch(look, part.co, part)
        items.append((batch, matrix))
    for name, coords in ghost.skin.items():
        part = _S.parts.get(name)
        if part is None or len(coords) != part.nverts:
            continue
        batch = ghost.batches.get((name, look))
        if batch is None:
            batch = ghost.batches[(name, look)] = _batch(look, coords, part)
        items.append((batch, None))
    return items


def _ghost_list(context, settings, rig):
    """(ghost, rgba) to draw, back to front: pins, then the farthest frames first."""
    ghosts = []
    opacity = settings.opacity / 100.0
    for pinned in _S.pins:
        ghosts.append((pinned["ghost"], (*settings.color_pin, opacity)))
    playing = context.screen is not None and context.screen.is_animation_playing
    if playing and not settings.show_playback:
        return ghosts
    before, after = wanted_frames(context.scene, rig, settings)
    missing = False
    ordered = []
    for frames, color in ((before, settings.color_before), (after, settings.color_after)):
        count = len(frames)
        for i, frame in enumerate(frames):
            ghost = _S.frames.get(frame)
            if ghost is None:
                missing = True
                continue
            fade = 1.0 - 0.55 * (i / max(1, count - 1)) if count > 1 else 1.0
            ordered.append((i, ghost, (*color, opacity * fade)))
    if missing:
        request()
    ordered.sort(key=lambda entry: -entry[0])
    return ghosts + [(ghost, rgba) for _i, ghost, rgba in ordered]


def _draw_solid(ghosts, rv3d, in_front, now):
    shader = _solid_shader()
    if shader is None:
        return False
    view, projection = rv3d.view_matrix, rv3d.window_matrix
    view_projection = projection @ view
    far_projection = projection.copy()
    far_projection[2] = projection[3] * 0.999999   # every point lands on the far plane
    view_far_projection = far_projection @ view
    identity = view.copy()
    identity.identity()

    def run(items, view_proj, color=None):
        for batch, model in items:
            model = model if model is not None else identity
            normal_matrix = (view @ model).to_3x3().inverted_safe().transposed()
            row = normal_matrix[2]
            shader.uniform_float("mvp", view_proj @ model)
            shader.uniform_float("nrow", (row[0], row[1], row[2], row.length))
            if color is not None:
                shader.uniform_float("color", color)
            batch.draw(shader)

    shader.bind()
    gpu.state.blend_set('ALPHA')
    for ghost, rgba in ghosts:
        items = _items(ghost, 'SOLID', now)
        if not items:
            continue
        gpu.state.color_mask_set(False, False, False, False)
        gpu.state.depth_mask_set(True)
        if in_front:
            gpu.state.depth_test_set('ALWAYS')
            run(items, view_far_projection, rgba)
        gpu.state.depth_test_set('LESS_EQUAL')
        run(items, view_projection, rgba)
        gpu.state.color_mask_set(True, True, True, True)
        gpu.state.depth_mask_set(False)
        run(items, view_projection, rgba)
    return True


def _draw_wire(ghosts, in_front, now):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE' if in_front else 'LESS_EQUAL')
    gpu.state.depth_mask_set(False)
    for ghost, color in ghosts:
        shader.bind()
        shader.uniform_float("color", (color[0], color[1], color[2], min(0.9, color[3] * 1.8)))
        for batch, model in _items(ghost, 'WIRE', now):
            if model is None:
                batch.draw(shader)
            else:
                with gpu.matrix.push_pop():
                    gpu.matrix.multiply_matrix(model)
                    batch.draw(shader)


def _draw_bones(ghosts, region):
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    for ghost, color in ghosts:
        lines = moved_bones(ghost)   # the current pose changes while you work: not cached
        if not len(lines):
            continue
        batch = batch_for_shader(shader, 'LINES', {"pos": lines.reshape(-1, 3)})
        shader.bind()
        shader.uniform_float("viewportSize", (region.width, region.height))
        shader.uniform_float("lineWidth", 3.0)
        shader.uniform_float("color", (color[0], color[1], color[2], min(0.95, color[3] * 2.4)))
        batch.draw(shader)


def _draw():
    context = bpy.context
    settings = _st(context.scene)
    if settings is None or not settings.on:
        return
    space = context.space_data
    rv3d = context.region_data
    if space is None or rv3d is None or not space.overlay.show_overlays:
        return
    rig = find_rig(context)
    if rig is None:
        return
    if rig.name != _S.rig:
        request()
        ghosts = [(pinned["ghost"], (*settings.color_pin, settings.opacity / 100.0)) for pinned in _S.pins]
    else:
        ghosts = _ghost_list(context, settings, rig)
    if not ghosts:
        return
    try:
        now = current_matrices()
        if settings.look == 'BONES':
            _draw_bones(ghosts, context.region)
        elif settings.look == 'WIRE' or not _draw_solid(ghosts, rv3d, settings.in_front, now):
            _draw_wire(ghosts, settings.in_front, now)
    except Exception:
        traceback.print_exc()
    finally:
        gpu.state.color_mask_set(True, True, True, True)
        gpu.state.depth_mask_set(False)
        gpu.state.depth_test_set('NONE')
        gpu.state.blend_set('NONE')


_HANDLER = {"handle": None}


# ---------------------------------------------------------------- settings

def _changed(self, context):
    hud.tag_redraw()
    request()


def _toggled(self, context):
    if not self.on:
        _drop_gpu()
        _S.frames.clear()
    _changed(self, context)


class RIGKIT_PG_onion(bpy.types.PropertyGroup):
    on: bpy.props.BoolProperty(name="Onion Skin", description="Show ghosts of the rig at other frames",
                               default=False, update=_toggled)
    mode: bpy.props.EnumProperty(
        name="Ghosts At", items=[('KEYS', "Keys", "Ghosts at the keys before and after this frame"),
                                 ('FRAMES', "Every N frames", "Ghosts every Step frames around this frame")],
        default='KEYS', update=_changed)
    before: bpy.props.IntProperty(name="Before", description="Ghosts before this frame", default=2, min=0, max=20,
                                  update=_changed)
    after: bpy.props.IntProperty(name="After", description="Ghosts after this frame", default=2, min=0, max=20,
                                 update=_changed)
    step: bpy.props.IntProperty(name="Step", description="Frames between ghosts", default=2, min=1, max=50,
                                update=_changed)
    look: bpy.props.EnumProperty(
        name="Look", items=[('SOLID', "Solid", "See-through shaded ghosts"),
                            ('WIRE', "Wire", "The ghosts' edges"),
                            ('BONES', "Bones", "Only the bones, as lines (light on big meshes)")],
        default='SOLID', update=_changed)
    opacity: bpy.props.IntProperty(name="Opacity", subtype='PERCENTAGE', default=25, min=5, max=80,
                                   update=_changed)
    selected_keys: bpy.props.BoolProperty(
        name="Keys of Selected Bones", description="Ghosts only at keys of the selected bones", default=False,
        update=_changed)
    in_front: bpy.props.BoolProperty(name="Draw in Front", description="Ghosts show over the rig",
                                     default=True, update=_changed)
    show_playback: bpy.props.BoolProperty(name="While Playing", description="Keep the ghosts while playing",
                                          default=False, update=_changed)
    color_before: bpy.props.FloatVectorProperty(name="Before", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                                                default=(0.94, 0.54, 0.50), update=_changed)
    color_after: bpy.props.FloatVectorProperty(name="After", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                                               default=(0.56, 0.83, 0.58), update=_changed)
    color_pin: bpy.props.FloatVectorProperty(name="Pinned", subtype='COLOR_GAMMA', size=3, min=0.0, max=1.0,
                                             default=(0.55, 0.72, 0.95), update=_changed)


# ---------------------------------------------------------------- operators

class RIGKIT_OT_onion_pin(bpy.types.Operator):
    """Pin the rig's pose as a ghost that stays (unkeyed changes included)"""
    bl_idname = "rig_kit.onion_pin"
    bl_label = "Pin Pose"

    @classmethod
    def poll(cls, context):
        return find_rig(context) is not None

    def execute(self, context):
        pin_count = pin(context)
        if not context.scene.rigkit_onion.on:
            context.scene.rigkit_onion.on = True
        self.report({'INFO'}, "Pinned (%d)" % pin_count)
        return {'FINISHED'}


class RIGKIT_OT_onion_paste(bpy.types.Operator):
    """Put the last pinned pose on the selected bones (all bones when none is selected)"""
    bl_idname = "rig_kit.onion_paste"
    bl_label = "Paste Pinned Pose"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(_S.pins)

    def execute(self, context):
        done = paste(context)
        if not done:
            self.report({'WARNING'}, "No bone to paste on")
            return {'CANCELLED'}
        self.report({'INFO'}, "Pasted on %d bone%s" % (len(done), "" if len(done) == 1 else "s"))
        return {'FINISHED'}


class RIGKIT_OT_onion_clear_pins(bpy.types.Operator):
    """Remove the pinned poses"""
    bl_idname = "rig_kit.onion_clear_pins"
    bl_label = "Clear Pinned Poses"

    def execute(self, context):
        clear_pins()
        return {'FINISHED'}


class RIGKIT_OT_onion_refresh(bpy.types.Operator):
    """Read the ghosts again (after editing a mesh, say)"""
    bl_idname = "rig_kit.onion_refresh"
    bl_label = "Refresh Ghosts"

    def execute(self, context):
        _drop_gpu()
        pins = _S.pins
        _S.reset()
        _S.pins = pins
        request()
        hud.tag_redraw()
        return {'FINISHED'}


class RIGKIT_PT_onion(bpy.types.Panel):
    bl_label = "Onion Skin"
    bl_idname = "RIGKIT_PT_onion"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mastery"
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.scene.rigkit_onion, "on", text="")

    def draw(self, context):
        settings = context.scene.rigkit_onion
        col = self.layout.column()
        col.prop(settings, "mode", text="")
        row = col.row(align=True)
        row.prop(settings, "before")
        row.prop(settings, "after")
        if settings.mode == 'FRAMES':
            col.prop(settings, "step")
        else:
            col.prop(settings, "selected_keys")
        col.prop(settings, "look", text="")
        col.prop(settings, "opacity", slider=True)
        col.prop(settings, "in_front")
        col.prop(settings, "show_playback")
        row = col.row(align=True)
        row.prop(settings, "color_before", text="")
        row.prop(settings, "color_after", text="")
        row.prop(settings, "color_pin", text="")
        row = col.row(align=True)
        row.operator(RIGKIT_OT_onion_pin.bl_idname, text="Pin", icon='PINNED')
        row.operator(RIGKIT_OT_onion_paste.bl_idname, text="Paste", icon='PASTEDOWN')
        row.operator(RIGKIT_OT_onion_clear_pins.bl_idname, text="", icon='X')
        col.operator(RIGKIT_OT_onion_refresh.bl_idname, icon='FILE_REFRESH')


# ---------------------------------------------------------------- HUD panel

MODE_OPTS = (('KEYS', "Keys"), ('FRAMES', "Every N frames"))
LOOK_OPTS = (('SOLID', "Solid"), ('WIRE', "Wire"), ('BONES', "Bones"))


def _set(prop):
    def run(value):
        setattr(_st(), prop, value)
    return run


def _flip(prop):
    def run():
        settings = _st()
        setattr(settings, prop, not getattr(settings, prop))
    return run


def _step(prop, scale=1):
    def run(step):
        settings = _st()
        prop_rna = settings.bl_rna.properties[prop]
        setattr(settings, prop, max(prop_rna.hard_min, min(prop_rna.hard_max, getattr(settings, prop) + step * scale)))
    return run


def header(context):
    return {"on": _st(context.scene).on, "action": _flip("on")}


def build(builder, context):
    settings = _st(context.scene)
    rig = find_rig(context)
    builder.block("Ghosts at", 264.0)
    builder.segmented("onion:mode", MODE_OPTS, settings.mode, _set("mode"))
    builder.steppers([("onion:before", "Before", settings.before, _step("before"), "bad"),
                ("onion:after", "After", settings.after, _step("after"), "good")])
    if settings.mode == 'FRAMES':
        builder.steppers([("onion:step", "Every", "%d frames" % settings.step, _step("step"))])
    else:
        builder.switch("onion:sel", "Only the selected bones' keys", settings.selected_keys, _flip("selected_keys"))
    builder.block("Look", 206.0)
    builder.segmented("onion:look", LOOK_OPTS, settings.look, _set("look"))
    builder.steppers([("onion:opacity", "Opacity", "%d%%" % settings.opacity, _step("opacity", 5))])
    builder.switch("onion:front", "Draw in front", settings.in_front, _flip("in_front"))
    builder.block("Pinned poses · %d" % len(_S.pins), 130.0)
    disabled = {"disabled": True}
    builder.buttons([
        ("onion:pin", "Pin this pose", ("op", "rig_kit.onion_pin", {}), {"style": "primary"} if rig is not None else disabled),
        ("onion:paste", "Paste", ("op", "rig_kit.onion_paste", {}), {} if _S.pins else disabled),
        ("onion:clear", "Clear", ("op", "rig_kit.onion_clear_pins", {}), {} if _S.pins else disabled),
    ])
    if rig is None:
        builder.note("Select a rig to see its ghosts.")


# ---------------------------------------------------------------- register

classes = (RIGKIT_PG_onion, RIGKIT_OT_onion_pin, RIGKIT_OT_onion_paste, RIGKIT_OT_onion_clear_pins,
           RIGKIT_OT_onion_refresh, RIGKIT_PT_onion)
_HANDLERS = ((bpy.app.handlers.frame_change_post, _on_frame),
             (bpy.app.handlers.depsgraph_update_post, _on_depsgraph),
             (bpy.app.handlers.load_post, _on_load))


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.rigkit_onion = bpy.props.PointerProperty(type=RIGKIT_PG_onion)
    for handlers, handler in _HANDLERS:
        if handler not in handlers:
            handlers.append(handler)
    if not bpy.app.background and _HANDLER["handle"] is None:
        _HANDLER["handle"] = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')
    hud.add_panel("onion", "Onion Skin", "Onion", dock_icons.ONION, build, order=60, header=header)


def unregister():
    hud.remove_panel("onion")
    if _HANDLER["handle"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_HANDLER["handle"], 'WINDOW')
        _HANDLER["handle"] = None
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for handlers, handler in _HANDLERS:
        if handler in handlers:
            handlers.remove(handler)
    _drop_gpu()
    _S.reset()
    _GPU.solid = None
    _GPU.failed = False
    del bpy.types.Scene.rigkit_onion
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
