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

from . import dock_icons, hud, shared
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

    def __init__(self, name, rigid, co, tris, edges):
        self.name, self.rigid = name, rigid
        self.nverts = len(co)
        self.tris, self.edges = tris, edges
        self.co = co if rigid else None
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

def _targets(ob):
    """Objects ob follows: parent, constraint targets (its own, and its bones' for an armature), Armature
    modifier objects."""
    out = []
    if ob.parent is not None:
        out.append(ob.parent)
    for c in getattr(ob, "constraints", ()):
        t = getattr(c, "target", None)
        if t is not None:
            out.append(t)
    if ob.type == 'ARMATURE' and ob.pose is not None:
        for pb in ob.pose.bones:
            for c in pb.constraints:
                t = getattr(c, "target", None)
                if t is not None and t is not ob:
                    out.append(t)
    for m in getattr(ob, "modifiers", ()):
        t = getattr(m, "object", None)
        if m.type == 'ARMATURE' and t is not None:
            out.append(t)
    return out


def _leader(arm):
    """The rig an armature follows, climbing (a cape rig Child Of the body rig gives the body rig)."""
    seen = {arm.name}
    for _ in range(6):
        up = next((t for t in _targets(arm) if t.type == 'ARMATURE' and t.name not in seen), None)
        if up is None:
            return arm
        seen.add(up.name)
        arm = up
    return arm


def find_rig(context):
    """The rig to ghost: from the active object, else the one in use."""
    ob = getattr(context, "active_object", None)
    if ob is None:
        vl = getattr(context, "view_layer", None)
        ob = vl.objects.active if vl is not None else None
    arm = None
    if ob is not None:
        if ob.type == 'ARMATURE':
            arm = ob
        else:
            arm = next((t for t in _targets(ob) if t.type == 'ARMATURE'), None)
    if arm is None:
        arm = bpy.data.objects.get(_S.rig) if _S.rig else None
        if arm is not None and arm.type != 'ARMATURE':
            arm = None
    return _leader(arm) if arm is not None else None


def rig_group(scene, rig):
    """rig plus every object in the scene that moves with it, by name."""
    group = {rig.name}
    objs = list(scene.objects)
    changed = True
    while changed:
        changed = False
        for o in objs:
            if o.name in group:
                continue
            if any(t.name in group for t in _targets(o)):
                group.add(o.name)
                changed = True
    return sorted(group)


def _is_rigid(ob):
    keys = getattr(ob.data, "shape_keys", None)
    if keys is not None and keys.animation_data is not None:
        return False
    return not any(m.show_viewport and m.type in DEFORMERS for m in ob.modifiers)


def _bone_visible(arm, pb):
    b = pb.bone
    if b.hide:
        return False
    cols = list(b.collections)
    if not cols:
        return True
    return any(getattr(c, "is_visible_effectively", c.is_visible) for c in cols)


def _signature(scene, rig):
    group = rig_group(scene, rig)
    meshes = []
    for n in group:
        o = bpy.data.objects.get(n)
        if o is not None and o.type == 'MESH' and o.visible_get():
            meshes.append((n, _is_rigid(o), len(o.data.vertices)))
    arms = tuple((n, tuple(pb.name for pb in bpy.data.objects[n].pose.bones
                           if _bone_visible(bpy.data.objects[n], pb)))
                 for n in group if bpy.data.objects[n].type == 'ARMATURE' and bpy.data.objects[n].visible_get())
    return group, (rig.name, tuple(meshes), arms)


def _mesh_arrays(ev):
    """Points (object space), triangles and edges of an evaluated mesh object."""
    me = ev.to_mesh()
    try:
        n = len(me.vertices)
        co = np.empty(n * 3, np.float32)
        me.vertices.foreach_get("co", co)
        try:
            me.calc_loop_triangles()
        except Exception:
            pass
        t = len(me.loop_triangles)
        tris = np.empty(t * 3, np.int32)
        me.loop_triangles.foreach_get("vertices", tris)
        e = len(me.edges)
        edges = np.empty(e * 2, np.int32)
        me.edges.foreach_get("vertices", edges)
    finally:
        ev.to_mesh_clear()
    return co.reshape(n, 3), tris.reshape(t, 3), edges.reshape(e, 2)


def _build_parts(sig, dg):
    parts = {}
    for name, rigid, _n in sig[1]:
        ob = bpy.data.objects.get(name)
        if ob is None:
            continue
        try:
            co, tris, edges = _mesh_arrays(ob.evaluated_get(dg))
        except Exception:
            continue
        if len(tris):
            parts[name] = _Part(name, rigid, co, tris, edges)
    return parts


# ---------------------------------------------------------------- keys, fingerprint, ghost frames

def _selected_bones(rig):
    out = []
    for pb in rig.pose.bones:
        sel = getattr(pb, "select", None)
        if sel is None:
            sel = pb.bone.select
        if sel:
            out.append(pb.name)
    return tuple(out)


def key_frames(rig, bones=None):
    """Sorted frames that have a key on the rig (only on these bones, when given)."""
    fcurves = curve.get_anim_fcurves(rig) or []
    prefixes = tuple('pose.bones["%s"]' % bpy.utils.escape_identifier(b) for b in bones) if bones else None
    found = set()
    for fc in fcurves:
        if prefixes is not None and not fc.data_path.startswith(prefixes):
            continue
        n = len(fc.keyframe_points)
        if not n:
            continue
        co = np.empty(n * 2, np.float32)
        fc.keyframe_points.foreach_get("co", co)
        found.update(np.round(co[0::2], 3).tolist())
    return sorted(found)


def _fingerprint(group):
    """Changes when any key, handle, interpolation or constraint setting of the group changes."""
    h = hashlib.blake2b(digest_size=16)
    for name in group:
        ob = bpy.data.objects.get(name)
        if ob is None:
            continue
        ad = ob.animation_data
        h.update(("%s|%s|" % (name, ad.action.name if ad is not None and ad.action is not None else "")).encode())
        for fc in curve.get_anim_fcurves(ob) or []:
            kps = fc.keyframe_points
            n = len(kps)
            h.update(("%s%d%d%d" % (fc.data_path, fc.array_index, fc.mute, n)).encode())
            if n:
                buf = np.empty(n * 2, np.float32)
                for prop in ("co", "handle_left", "handle_right"):
                    kps.foreach_get(prop, buf)
                    h.update(buf.tobytes())
                ib = np.empty(n, np.int32)
                kps.foreach_get("interpolation", ib)
                h.update(ib.tobytes())
        cons = list(getattr(ob, "constraints", ()))
        if ob.type == 'ARMATURE':
            for pb in ob.pose.bones:
                cons.extend(pb.constraints)
        for c in cons:
            h.update(("%s%s%d%.4f%s" % (c.name, c.type, c.mute, c.influence,
                                         getattr(getattr(c, "target", None), "name", ""))).encode())
    return h.hexdigest()


def wanted_frames(scene, rig, st=None):
    """(before, after) ghost frames for the current frame, each ordered nearest first."""
    st = st if st is not None else _st(scene)
    c = round(scene.frame_current + scene.frame_subframe, 3)
    if st.mode == 'FRAMES':
        before = [round(c - st.step * i, 3) for i in range(1, st.before + 1)]
        after = [round(c + st.step * i, 3) for i in range(1, st.after + 1)]
        return before, after
    sel = _selected_bones(rig) if st.selected_keys else None
    stamp = (rig.name, _S.version, _S.fp, sel)
    if _S.keys[0] != stamp:
        _S.keys = (stamp, key_frames(rig, sel))
    keys = _S.keys[1]
    before = [k for k in keys if k < c - 1e-3][::-1][:st.before]
    after = [k for k in keys if k > c + 1e-3][:st.after]
    return before, after


# ---------------------------------------------------------------- reading the rig at other frames

def _animated_values(group):
    """(owner, attribute, index, value) of every animated channel of the group, as it is now."""
    out = []
    for name in group:
        ob = bpy.data.objects.get(name)
        if ob is None:
            continue
        for fc in curve.get_anim_fcurves(ob) or []:
            path = fc.data_path
            if path.endswith("]") or "." not in path:
                owner_path, attr = "", path
            else:
                owner_path, attr = path.rsplit(".", 1)
            try:
                owner = ob.path_resolve(owner_path) if owner_path else ob
                value = getattr(owner, attr)
                if hasattr(value, "__len__") and not isinstance(value, str):
                    out.append((owner, attr, fc.array_index, value[fc.array_index]))
                elif not owner_path and path.endswith("]"):
                    continue   # custom properties: left to the keys
                else:
                    out.append((owner, attr, -1, value))
            except Exception:
                continue
    return out


def _put_back(values):
    changed = False
    for owner, attr, index, value in values:
        try:
            if index >= 0:
                arr = getattr(owner, attr)
                if arr[index] != value:
                    arr[index] = value
                    changed = True
            elif getattr(owner, attr) != value:
                setattr(owner, attr, value)
                changed = True
        except Exception:
            pass
    return changed


def _snapshot(dg, frame):
    g = _Ghost(frame)
    for name, part in _S.parts.items():
        ob = bpy.data.objects.get(name)
        if ob is None:
            continue
        ev = ob.evaluated_get(dg)
        if part.rigid:
            g.rigid[name] = ev.matrix_world.copy()
            continue
        try:
            co, _t, _e = _mesh_arrays(ev)
        except Exception:
            continue
        if len(co) != part.nverts:
            continue
        m = np.array(ev.matrix_world, np.float32)
        g.skin[name] = co @ m[:3, :3].T + m[:3, 3]
    lines, ids = [], []
    for arm_name, names in _S.bone_names.items():
        arm = bpy.data.objects.get(arm_name)
        if arm is None:
            continue
        ev = arm.evaluated_get(dg)
        mw = ev.matrix_world
        for n in names:
            pb = ev.pose.bones.get(n)
            if pb is not None:
                lines.append((tuple(mw @ pb.head), tuple(mw @ pb.tail)))
                ids.append((arm_name, n))
    g.bones = np.array(lines, np.float32).reshape(-1, 2, 3)
    g.bone_ids = ids
    return g


def _read_frames(scene, frames):
    """Ghosts of the rig at these frames. The scene is put back as it was, unkeyed changes included."""
    out = {}
    saved = _animated_values(_S.group)
    f0, s0 = scene.frame_current, scene.frame_subframe
    shared.begin_bake()
    try:
        with curve.ctx_override():
            for f in frames:
                fi = math.floor(f)
                scene.frame_set(int(fi), subframe=float(f - fi))
                out[f] = _snapshot(bpy.context.evaluated_depsgraph_get(), f)
    finally:
        try:
            with curve.ctx_override():
                scene.frame_set(f0, subframe=s0)
                if _put_back(saved):
                    bpy.context.view_layer.update()
        finally:
            shared.end_bake()
    return out


def _clear_frames():
    _S.frames.clear()
    _S.version += 1


def prepare(scene, rig):
    """Point the cache at this rig; throw it away when its parts, keys or constraints changed."""
    if rig.name != _S.rig:
        _S.rig, _S.sig, _S.fp = rig.name, None, None
        _S.parts, _S.bone_names = {}, {}
        _clear_frames()
    group, sig = _signature(scene, rig)
    if sig != _S.sig:
        _S.group = group
        _S.bone_names = {n: names for n, names in sig[2]}
        with curve.ctx_override():
            _S.parts = _build_parts(sig, bpy.context.evaluated_depsgraph_get())
        _S.sig = sig
        _clear_frames()
    fp = _fingerprint(group)
    if fp != _S.fp:
        _S.fp = fp
        _clear_frames()


def refresh(context=None, force=False):
    """Bring the cache up to date and read the missing ghost frames (at most PER_TICK unless force).
    Returns True when frames are still missing."""
    context = context if context is not None else bpy.context
    scene = context.scene
    st = _st(scene)
    if st is None or not st.on:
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
    before, after = wanted_frames(scene, rig, st)
    want = before + after
    missing = [f for f in want if f not in _S.frames]
    todo = missing if force else missing[:PER_TICK]
    if todo:
        _S.frames.update(_read_frames(scene, todo))
        if len(_S.frames) > MAX_CACHE:
            c = scene.frame_current
            keep = set(want)
            for f in sorted(_S.frames, key=lambda k: -abs(k - c)):
                if len(_S.frames) <= MAX_CACHE:
                    break
                if f not in keep:
                    del _S.frames[f]
        hud.tag_redraw()
    return len(missing) > len(todo)


def _tick():
    try:
        if time.monotonic() - _S.last_poke < SETTLE:
            return 0.05
        for win in bpy.context.window_manager.windows:
            scr = win.screen
            if scr is not None and scr.is_animation_playing and not _st().show_playback:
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
    st = _st(scene)
    if st is not None and st.on:
        _S.last_poke = time.monotonic()
        request()


@persistent
def _on_depsgraph(scene, *_args):
    if shared.baking():
        return
    st = _st(scene)
    if st is not None and st.on:
        request()


@persistent
def _on_load(*_args):
    _drop_gpu()
    _S.reset()


# ---------------------------------------------------------------- pinned poses

def _pose_values(rig):
    out = {}
    for pb in rig.pose.bones:
        d = {"rotation_mode": pb.rotation_mode}
        for p in POSE_PROPS:
            d[p] = tuple(getattr(pb, p))
        out[pb.name] = d
    return out


def pin(context):
    """Pin the pose the rig has now (unkeyed changes included). Returns the pin count."""
    rig = find_rig(context)
    if rig is None:
        return 0
    prepare(context.scene, rig)
    dg = context.evaluated_depsgraph_get()
    g = _snapshot(dg, None)
    _S.pins.append({"ghost": g, "rig": rig.name, "pose": _pose_values(rig)})
    del _S.pins[:-MAX_PINS]
    hud.tag_redraw()
    return len(_S.pins)


def paste(context):
    """Put the last pinned pose on the selected bones (all bones when none is selected). Keys them when
    auto-keying is on. Returns the bones changed."""
    if not _S.pins:
        return []
    p = _S.pins[-1]
    rig = bpy.data.objects.get(p["rig"])
    if rig is None:
        return []
    sel = set(_selected_bones(rig))
    auto = context.scene.tool_settings.use_keyframe_insert_auto
    done = []
    for name, vals in p["pose"].items():
        pb = rig.pose.bones.get(name)
        if pb is None or (sel and name not in sel):
            continue
        pb.rotation_mode = vals["rotation_mode"]
        for prop in POSE_PROPS:
            setattr(pb, prop, vals[prop])
        if auto:
            rot = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
                pb.rotation_mode, "rotation_euler")
            for prop in ("location", rot, "scale"):
                try:
                    pb.keyframe_insert(prop, group=name)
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
            iface = gpu.types.GPUStageInterfaceInfo("rigkit_onion_iface")
            iface.smooth('FLOAT', "v_shade")
            info = gpu.types.GPUShaderCreateInfo()
            info.push_constant('MAT4', "mvp")
            info.push_constant('VEC4', "nrow")
            info.push_constant('VEC4', "color")
            info.push_constant('BOOL', "srgbTarget")
            info.vertex_in(0, 'VEC3', "pos")
            info.vertex_in(1, 'VEC3', "nor")
            info.vertex_out(iface)
            info.fragment_out(0, 'VEC4', "FragColor")
            info.vertex_source(_SOLID_VERT)
            info.fragment_source(_SOLID_FRAG)
            _GPU.solid = gpu.shader.create_from_info(info)
        except Exception as e:
            _GPU.failed = True
            print("Mastery Onion: solid ghosts unavailable, drawing wires:", e)
    return _GPU.solid


def _drop_gpu():
    for part in _S.parts.values():
        part.batches.clear()
    for g in list(_S.frames.values()) + [p["ghost"] for p in _S.pins]:
        g.batches.clear()


def _tri_arrays(co, tris):
    """Flat-shaded corners: positions and face normals, one per triangle corner."""
    p = co[tris]                                   # (t, 3, 3)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    return p.reshape(-1, 3), np.repeat(n, 3, axis=0)


def _batch(look, co, part):
    if look == 'SOLID':
        pos, nor = _tri_arrays(co, part.tris)
        return batch_for_shader(_solid_shader(), 'TRIS', {"pos": pos, "nor": nor})
    return batch_for_shader(gpu.shader.from_builtin('UNIFORM_COLOR'), 'LINES', {"pos": co}, indices=part.edges)


def current_matrices():
    """World matrices of the rigid parts as they are now."""
    out = {}
    for name, part in _S.parts.items():
        ob = bpy.data.objects.get(name) if part.rigid else None
        if ob is not None:
            out[name] = ob.matrix_world
    return out


def _same(a, b, eps=1e-4):
    return all(abs(x - y) < eps for ra, rb in zip(a, b) for x, y in zip(ra, rb))


def moved_parts(g, now):
    """Rigid parts of a ghost that are not where they are now (the others would only tint the rig)."""
    return [n for n, m in g.rigid.items() if n in _S.parts and not (n in now and _same(m, now[n]))]


def moved_bones(g):
    """Bone lines of a ghost that are not where the bones are now."""
    if g.bones is None or not len(g.bones):
        return np.zeros((0, 2, 3), np.float32)
    cur = np.empty_like(g.bones)
    for i, (arm_name, n) in enumerate(g.bone_ids):
        arm = bpy.data.objects.get(arm_name)
        pb = arm.pose.bones.get(n) if arm is not None else None
        if pb is None:
            cur[i] = np.inf
            continue
        mw = arm.matrix_world
        cur[i] = (tuple(mw @ pb.head), tuple(mw @ pb.tail))
    keep = np.abs(g.bones - cur).reshape(len(cur), -1).max(axis=1) > 1e-4
    return g.bones[keep]


def _items(g, look, now):
    """(batch, model matrix or None) of every part of a ghost that moved."""
    out = []
    for name in moved_parts(g, now):
        part = _S.parts[name]
        mat = g.rigid[name]
        b = part.batches.get(look)
        if b is None:
            b = part.batches[look] = _batch(look, part.co, part)
        out.append((b, mat))
    for name, co in g.skin.items():
        part = _S.parts.get(name)
        if part is None or len(co) != part.nverts:
            continue
        b = g.batches.get((name, look))
        if b is None:
            b = g.batches[(name, look)] = _batch(look, co, part)
        out.append((b, None))
    return out


def _ghost_list(context, st, rig):
    """(ghost, rgba) to draw, back to front: pins, then the farthest frames first."""
    out = []
    op = st.opacity / 100.0
    for p in _S.pins:
        out.append((p["ghost"], (*st.color_pin, op)))
    playing = context.screen is not None and context.screen.is_animation_playing
    if playing and not st.show_playback:
        return out
    before, after = wanted_frames(context.scene, rig, st)
    missing = False
    ordered = []
    for frames, col in ((before, st.color_before), (after, st.color_after)):
        n = len(frames)
        for i, f in enumerate(frames):
            g = _S.frames.get(f)
            if g is None:
                missing = True
                continue
            fade = 1.0 - 0.55 * (i / max(1, n - 1)) if n > 1 else 1.0
            ordered.append((i, g, (*col, op * fade)))
    if missing:
        request()
    ordered.sort(key=lambda t: -t[0])
    return out + [(g, c) for _i, g, c in ordered]


def _draw_solid(ghosts, rv3d, in_front, now):
    sh = _solid_shader()
    if sh is None:
        return False
    V, P = rv3d.view_matrix, rv3d.window_matrix
    VP = P @ V
    far = P.copy()
    far[2] = P[3] * 0.999999   # every point lands on the far plane
    VPfar = far @ V
    ident = V.copy()
    ident.identity()

    def run(items, vp, color=None):
        for b, m in items:
            m = m if m is not None else ident
            mv = (V @ m).to_3x3().inverted_safe().transposed()
            row = mv[2]
            sh.uniform_float("mvp", vp @ m)
            sh.uniform_float("nrow", (row[0], row[1], row[2], row.length))
            if color is not None:
                sh.uniform_float("color", color)
            b.draw(sh)

    sh.bind()
    gpu.state.blend_set('ALPHA')
    for g, col in ghosts:
        items = _items(g, 'SOLID', now)
        if not items:
            continue
        gpu.state.color_mask_set(False, False, False, False)
        gpu.state.depth_mask_set(True)
        if in_front:
            gpu.state.depth_test_set('ALWAYS')
            run(items, VPfar, col)
        gpu.state.depth_test_set('LESS_EQUAL')
        run(items, VP, col)
        gpu.state.color_mask_set(True, True, True, True)
        gpu.state.depth_mask_set(False)
        run(items, VP, col)
    return True


def _draw_wire(ghosts, in_front, now):
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE' if in_front else 'LESS_EQUAL')
    gpu.state.depth_mask_set(False)
    for g, col in ghosts:
        sh.bind()
        sh.uniform_float("color", (col[0], col[1], col[2], min(0.9, col[3] * 1.8)))
        for b, m in _items(g, 'WIRE', now):
            if m is None:
                b.draw(sh)
            else:
                with gpu.matrix.push_pop():
                    gpu.matrix.multiply_matrix(m)
                    b.draw(sh)


def _draw_bones(ghosts, region):
    sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    for g, col in ghosts:
        lines = moved_bones(g)   # the current pose changes while you work: not cached
        if not len(lines):
            continue
        b = batch_for_shader(sh, 'LINES', {"pos": lines.reshape(-1, 3)})
        sh.bind()
        sh.uniform_float("viewportSize", (region.width, region.height))
        sh.uniform_float("lineWidth", 3.0)
        sh.uniform_float("color", (col[0], col[1], col[2], min(0.95, col[3] * 2.4)))
        b.draw(sh)


def _draw():
    context = bpy.context
    st = _st(context.scene)
    if st is None or not st.on:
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
        ghosts = [(p["ghost"], (*st.color_pin, st.opacity / 100.0)) for p in _S.pins]
    else:
        ghosts = _ghost_list(context, st, rig)
    if not ghosts:
        return
    try:
        now = current_matrices()
        if st.look == 'BONES':
            _draw_bones(ghosts, context.region)
        elif st.look == 'WIRE' or not _draw_solid(ghosts, rv3d, st.in_front, now):
            _draw_wire(ghosts, st.in_front, now)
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
        n = pin(context)
        if not context.scene.rigkit_onion.on:
            context.scene.rigkit_onion.on = True
        self.report({'INFO'}, "Pinned (%d)" % n)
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
        st = context.scene.rigkit_onion
        col = self.layout.column()
        col.prop(st, "mode", text="")
        row = col.row(align=True)
        row.prop(st, "before")
        row.prop(st, "after")
        if st.mode == 'FRAMES':
            col.prop(st, "step")
        else:
            col.prop(st, "selected_keys")
        col.prop(st, "look", text="")
        col.prop(st, "opacity", slider=True)
        col.prop(st, "in_front")
        col.prop(st, "show_playback")
        row = col.row(align=True)
        row.prop(st, "color_before", text="")
        row.prop(st, "color_after", text="")
        row.prop(st, "color_pin", text="")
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
        st = _st()
        setattr(st, prop, not getattr(st, prop))
    return run


def _step(prop, scale=1):
    def run(step):
        st = _st()
        rna = st.bl_rna.properties[prop]
        setattr(st, prop, max(rna.hard_min, min(rna.hard_max, getattr(st, prop) + step * scale)))
    return run


def header(context):
    return {"on": _st(context.scene).on, "action": _flip("on")}


def build(B, context):
    st = _st(context.scene)
    rig = find_rig(context)
    B.block("Ghosts at", 264.0)
    B.segmented("onion:mode", MODE_OPTS, st.mode, _set("mode"))
    B.steppers([("onion:before", "Before", st.before, _step("before"), "bad"),
                ("onion:after", "After", st.after, _step("after"), "good")])
    if st.mode == 'FRAMES':
        B.steppers([("onion:step", "Every", "%d frames" % st.step, _step("step"))])
    else:
        B.switch("onion:sel", "Only the selected bones' keys", st.selected_keys, _flip("selected_keys"))
    B.block("Look", 206.0)
    B.segmented("onion:look", LOOK_OPTS, st.look, _set("look"))
    B.steppers([("onion:opacity", "Opacity", "%d%%" % st.opacity, _step("opacity", 5))])
    B.switch("onion:front", "Draw in front", st.in_front, _flip("in_front"))
    B.block("Pinned poses · %d" % len(_S.pins), 130.0)
    no = {"disabled": True}
    B.buttons([
        ("onion:pin", "Pin this pose", ("op", "rig_kit.onion_pin", {}), {"style": "primary"} if rig is not None else no),
        ("onion:paste", "Paste", ("op", "rig_kit.onion_paste", {}), {} if _S.pins else no),
        ("onion:clear", "Clear", ("op", "rig_kit.onion_clear_pins", {}), {} if _S.pins else no),
    ])
    if rig is None:
        B.note("Select a rig to see its ghosts.")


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
    for lst, fn in _HANDLERS:
        if fn not in lst:
            lst.append(fn)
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
    for lst, fn in _HANDLERS:
        if fn in lst:
            lst.remove(fn)
    _drop_gpu()
    _S.reset()
    _GPU.solid = None
    _GPU.failed = False
    del bpy.types.Scene.rigkit_onion
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
