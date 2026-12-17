# SPDX-License-Identifier: GPL-3.0-or-later
"""Library: saved clips to paste on any rig, rig presets (rigs.py), and reference video that plays at real speed.

A clip is a .json of a rig's curves (the format of Draco's Roblox Blender Link add-on, 2026-12-15).
Curves go by bone name: one saved from a rig with controls also lands on a plain rig, and the other way round,
because a control rests where its bone does.
Blender shows one video frame per scene frame, so a 30 fps clip in a 60 fps scene plays twice too fast. A driver on
the video's frame offset shows the frame that belongs to the time instead, at any scene frame rate.
"""
import json
import math
import os
import random
import re
import time
import urllib.parse

import bpy
from bpy_extras.io_utils import ImportHelper

from . import controls, curves, dock_icons, hud, rigs, switching
from .controls import CTRL, rig_of

INTERP = ("CONSTANT", "LINEAR", "BEZIER")
VIDEO = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".gif")
IDEAS = ("sword slash combo", "punch combo", "kick combo", "spinning kick", "katana draw", "spear thrust",
         "boxing jab cross", "ground slam", "dash attack", "block and parry", "dodge roll", "parkour vault", "wall run",
         "backflip", "jump and land", "run cycle", "walk cycle", "idle stance", "hit reaction", "death fall",
         "throw object", "catch object", "pistol draw", "reload", "heavy lift", "wave hello", "victory pose", "sit down",
         "superhero landing", "charging energy blast")


def folder(kind):
    """kind: "clips", "rigs" or "references". The add-on's preference, or Documents/Mastery/<Kind>."""
    addon = bpy.context.preferences.addons.get(__package__)
    path = getattr(addon.preferences, kind + "_dir", "") if addon is not None else ""
    if path:
        path = bpy.path.abspath(path)
    else:
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        old = os.path.join(docs, "Rig Kit", kind.title())   # the add-on's name until 0.11: what was saved there stays there
        path = old if os.path.isdir(old) and os.listdir(old) else os.path.join(docs, "Mastery", kind.title())
    os.makedirs(path, exist_ok=True)
    return path


# ---------------------------------------------------------------- clips

_clips = {"list": None, "offset": 0, "pick": ""}   # read from disk once, then after each change


def clips(again=False):
    if _clips["list"] is None or again:
        out, root = [], folder("clips")
        for fn in os.listdir(root):
            path = os.path.join(root, fn)
            if fn.lower().endswith(".json"):
                try:
                    with open(path, encoding="utf-8") as f:
                        d = json.load(f)
                    out.append({"path": path, "name": d.get("name", fn[:-5]), "fps": float(d["fps"]),
                                "length": float(d["length"]), "tags": d.get("tags", ""), "when": os.path.getmtime(path),
                                "curves": len(d["curves"])})
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue   # not a clip
        _clips["list"] = sorted(out, key=lambda c: -c["when"])
    return _clips["list"]


def picked():
    return next((c for c in clips() if c["path"] == _clips["pick"]), None)


def save_clip(obj, name, tags="", only_selected=False):
    if curves.key_range(curves.bone_fcurves(obj, only_selected)) is None:
        raise RuntimeError("Nothing to save: the rig has no keyframes.")
    if "rk_limbs" not in obj:
        return _write_clip(obj, name, tags, curves.bone_fcurves(obj, only_selected))
    # saved as FK, whatever mode the rig is in: a clip has to play on any rig
    names = set(curves.selected_names(obj)) if only_selected else set()
    for tag, parts in switching.limbs_of(obj).items():
        if names & set(switching.controls_for(obj, tag, True)):
            names |= {switching.fk_name(obj, n) for n in parts}

    def read():
        fcs = [fc for fc in curves.bone_fcurves(obj) if not curves.bone_of(fc).startswith(controls.IK_CTRL)
               and (not names or curves.bone_of(fc) in names)]
        return _write_clip(obj, name, tags, fcs, "rk_own" in obj)
    return switching.as_fk(obj, read)


def _write_clip(obj, name, tags, fcs, free=False):
    span = curves.key_range(fcs)
    if span is None:
        raise RuntimeError("Nothing to save: the rig has no keyframes.")
    lo = span[0]
    data = {"name": name, "tags": tags, "fps": curves.scene_fps(), "length": span[1] - lo,
            "legs": "free" if free or controls.own_controls(obj) else "torso",   # what they hang on
            "created": time.strftime("%Y-%m-%d %H:%M"), "curves": []}
    for fc in fcs:
        data["curves"].append({
            "path": fc.data_path, "index": fc.array_index, "group": fc.group.name if fc.group else "",
            "keys": [[round(k.co.x - lo, 4), k.co.y, INTERP.index(k.interpolation) if k.interpolation in INTERP else 2,
                      round(k.handle_left.x - lo, 4), k.handle_left.y, round(k.handle_right.x - lo, 4), k.handle_right.y,
                      k.handle_left_type, k.handle_right_type, k.easing] for k in fc.keyframe_points]})
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or "Clip"
    path, i = os.path.join(folder("clips"), safe + ".json"), 2
    while os.path.exists(path):
        path, i = os.path.join(folder("clips"), "%s %d.json" % (safe, i)), i + 1
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def _bone_here(obj, name):
    """The clip's bone on this rig: itself, or its control / the bone under it."""
    bones = obj.data.bones
    other = name[len(CTRL):] if name.startswith(CTRL) else CTRL + name
    if CTRL + name in bones:    # the rig has controls: those are what moves it
        return CTRL + name
    return name if name in bones else other if other in bones else None


def paste_clip(obj, path, frame, mode, only_selected=False, match_fps=True):
    """mode: 'HERE' keys on top of what is there, 'REPLACE' clears those frames first, 'NEW' a fresh action.
    -> (curves pasted, bones this rig doesn't have, length in frames)"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    k = curves.scene_fps() / float(data["fps"]) if match_fps else 1.0
    length = float(data["length"]) * k
    wanted = curves.selected_names(obj) if only_selected else None
    if mode == 'NEW':
        ad = obj.animation_data_create()
        if ad.action is not None:
            ad.action.use_fake_user = True
        ad.action = None
        curves.ensure_action(obj, data.get("name", "Clip"))
    if "rk_limbs" in obj and not any(c["path"].startswith('["rk_') for c in data["curves"]):   # (clips up to 0.9 had modes)
        came = {_bone_here(obj, c["path"].split('"')[1]) for c in data["curves"] if c["path"].startswith('pose.bones["')}
        tags = [t for t, parts in switching.limbs_of(obj).items()
                if any(switching.fk_name(obj, p) in came and (not wanted or switching.fk_name(obj, p) in wanted) for p in parts)]
        return switching.place(obj, lambda skip: _put_clip(obj, data, frame, mode, wanted, k, length, skip), tags,
                               data.get("legs") == "free", int(math.floor(frame)), int(math.ceil(frame + length)))
    return _put_clip(obj, data, frame, mode, wanted, k, length)


def _put_clip(obj, data, frame, mode, wanted, k, length, skip=()):
    n, missing = 0, set()
    for c in data["curves"]:
        dp, bone = c["path"], None
        if dp.startswith('pose.bones["'):
            src = dp[len('pose.bones["'):].split('"]', 1)[0]
            bone = _bone_here(obj, src)
            if bone is None:
                missing.add(src)
                continue
            if wanted and bone not in wanted:
                continue
            if bone in skip:
                n += 1
                continue
            dp = dp.replace('pose.bones["%s"]' % src, 'pose.bones["%s"]' % bone, 1)
            rot = dp.rsplit(".", 1)[-1]
            if rot == "rotation_quaternion":
                obj.pose.bones[bone].rotation_mode = 'QUATERNION'
            elif rot == "rotation_euler" and obj.pose.bones[bone].rotation_mode == 'QUATERNION':
                obj.pose.bones[bone].rotation_mode = 'XYZ'
        elif not (dp.startswith('["') and dp[2:-2] in obj):
            continue
        fc = curves.ensure_fcurve(obj, dp, c["index"], bone or c.get("group") or None)
        pts = fc.keyframe_points
        if mode == 'REPLACE':
            for i in range(len(pts) - 1, -1, -1):   # back to front: removing one moves the later ones
                if frame - 0.5 <= pts[i].co.x <= frame + length + 0.5:
                    pts.remove(pts[i], fast=True)
            fc.update()
        for key in c["keys"]:
            p = pts.insert(frame + key[0] * k, key[1], options={'FAST'})
            p.interpolation = INTERP[key[2]]
            p.handle_left_type, p.handle_right_type = key[7], key[8]
            p.handle_left, p.handle_right = (frame + key[3] * k, key[4]), (frame + key[5] * k, key[6])
            p.easing = key[9]
        fc.update()
        n += 1
    return n, sorted(missing), length


# ---------------------------------------------------------------- reference video

def _real_speed(owner, path, scene, fps, frames, start):
    """Drive an ImageUser's offset so the frame shown is the one for this moment."""
    owner.path_resolve(path).frame_duration = int(math.ceil(frames * 240.0 / fps)) + 1   # room for any scene rate
    drv = owner.driver_add(path + ".frame_offset").driver
    drv.type = 'SCRIPTED'
    for name, prop in (("fps", "render.fps"), ("base", "render.fps_base")):
        v = drv.variables.new()
        v.name = name
        v.targets[0].id_type = 'SCENE'
        v.targets[0].id = scene
        v.targets[0].data_path = prop
    drv.expression = "min(floor((frame - %d) * %r * base / fps), %d) + %d - frame" % (start, fps, frames - 1, start)


def add_video(context, path, camera=False, sound=True, fit=True):
    """Put a video behind the rig (and behind the camera). -> (its fps, its length in scene frames, the empty)"""
    scene = context.scene
    clip = bpy.data.movieclips.load(path)
    fps, frames, (w, h) = float(clip.fps) or 30.0, int(clip.frame_duration), clip.size
    bpy.data.movieclips.remove(clip)
    if not w or not frames:
        raise RuntimeError("Blender can't read that video.")
    img = bpy.data.images.load(path, check_existing=True)
    img.source = 'MOVIE'
    start = scene.frame_start
    length = int(math.ceil(frames * curves.scene_fps(scene) / fps))
    e = bpy.data.objects.new("REF " + os.path.splitext(os.path.basename(path))[0], None)
    e.empty_display_type = 'IMAGE'
    e.data = img
    e.empty_display_size = 6.0 * max(1.0, w / h)
    e.location, e.rotation_euler = (0.0, 8.0, 3.0), (math.radians(90), 0.0, 0.0)
    e.use_empty_image_alpha = True
    e.color[3] = 0.85
    e.image_user.frame_start = start
    e.image_user.use_auto_refresh = True
    e["rigkit_reference"] = path
    scene.collection.objects.link(e)
    _real_speed(e, "image_user", scene, fps, frames, start)
    if camera and scene.camera is not None:
        cam = scene.camera.data
        cam.show_background_images = True
        bg = cam.background_images.new()
        bg.image, bg.alpha = img, 0.6
        bg.image_user.frame_start = start
        bg.image_user.use_auto_refresh = True
        _real_speed(cam, "background_images[%d].image_user" % (len(cam.background_images) - 1), scene, fps, frames, start)
    if sound:
        try:
            se = scene.sequence_editor or scene.sequence_editor_create()
            se.strips.new_sound(os.path.basename(path), path, 1, start)
            scene.sync_mode = 'AUDIO_SYNC'
        except RuntimeError:
            pass   # a video without sound
    if fit:
        scene.frame_end = max(scene.frame_end, start + length - 1)
    return fps, length, e


def references():
    """Videos in the References folder and its sub-folders."""
    return sorted(os.path.join(r, f) for r, _, fs in os.walk(folder("references")) for f in fs if f.lower().endswith(VIDEO))


_ref = {"idea": "", "clip": ""}


def shuffle(context):
    """A new idea, and a video for it from the References folder. -> the video's path, or None with an empty folder"""
    _ref["idea"] = random.choice([i for i in IDEAS if i != _ref["idea"]])
    found = references()
    if not found:
        _ref["clip"] = ""
        return None
    words = [w for w in _ref["idea"].split() if len(w) > 3]
    fits = [p for p in found if any(w in os.path.basename(p).lower() for w in words)]
    path = random.choice([p for p in (fits or found) if os.path.basename(p) != _ref["clip"]] or found)
    for o in [o for o in context.scene.objects if o.get("rigkit_shuffled")]:
        img = o.data
        bpy.data.objects.remove(o)
        if img is not None and img.users == 0:
            bpy.data.images.remove(img)
    add_video(context, path, sound=False)[2]["rigkit_shuffled"] = 1
    _ref["clip"] = os.path.basename(path)
    return path


# ---------------------------------------------------------------- operators

class RIGKIT_OT_clip_save(bpy.types.Operator):
    """Save this rig's animation as a clip you can paste on any rig, in any file"""
    bl_idname = "rig_kit.clip_save"
    bl_label = "Save Clip"

    name: bpy.props.StringProperty(name="Name", options={'SKIP_SAVE'})
    tags: bpy.props.StringProperty(name="Tags", options={'SKIP_SAVE'})
    only_selected: bpy.props.BoolProperty(name="Selected bones only", default=False)

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and bool(curves.bone_fcurves(obj))

    def invoke(self, context, event):
        self.name = self.name or rig_of(context).animation_data.action.name
        return context.window_manager.invoke_props_dialog(self, width=280)

    def execute(self, context):
        obj = rig_of(context)
        try:
            path = save_clip(obj, self.name.strip() or "Clip", self.tags.strip(), self.only_selected)
        except (RuntimeError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        clips(again=True)
        _clips["pick"], _clips["offset"] = path, 0
        self.report({'INFO'}, "Saved " + os.path.basename(path))
        return {'FINISHED'}


class RIGKIT_OT_clip_paste(bpy.types.Operator):
    """Paste the chosen clip on the rig, starting at this frame"""
    bl_idname = "rig_kit.clip_paste"
    bl_label = "Paste Clip"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return rig_of(context) is not None and picked() is not None

    def execute(self, context):
        wm, clip = context.window_manager, picked()
        obj = rig_of(context)
        try:
            n, missing, length = paste_clip(obj, clip["path"], context.scene.frame_current, wm.rigkit_paste,
                                            match_fps=wm.rigkit_paste_fps)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
            self.report({'ERROR'}, "Could not read %s: %s" % (clip["name"], e))
            return {'CANCELLED'}
        context.scene.frame_set(context.scene.frame_current)
        text = "Pasted %s: %d frames" % (clip["name"], round(length))
        if missing:
            text += ". Not on this rig: " + ", ".join(missing[:5])
        self.report({'WARNING' if missing else 'INFO'}, text)
        return {'FINISHED'} if n else {'CANCELLED'}


class RIGKIT_OT_clip_delete(bpy.types.Operator):
    """Delete the chosen clip's file"""
    bl_idname = "rig_kit.clip_delete"
    bl_label = "Delete Clip"

    @classmethod
    def poll(cls, context):
        return picked() is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, title="Delete " + picked()["name"] + "?",
                                                     message="The file is removed for good.", confirm_text="Delete")

    def execute(self, context):
        try:
            os.remove(picked()["path"])
        except OSError as e:
            self.report({'ERROR'}, str(e))
        clips(again=True)
        return {'FINISHED'}


class RIGKIT_OT_library_folder(bpy.types.Operator):
    """Open this folder. What you put in it shows up here"""
    bl_idname = "rig_kit.library_folder"
    bl_label = "Open Folder"

    kind: bpy.props.StringProperty(default="clips")

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=folder(self.kind if self.kind in ("references", "rigs") else "clips"))
        return {'FINISHED'}


class RIGKIT_OT_reference_add(bpy.types.Operator, ImportHelper):
    """A video behind the rig that plays at real speed, whatever the scene's frame rate"""
    bl_idname = "rig_kit.reference_add"
    bl_label = "Add Reference Video"
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: bpy.props.StringProperty(default=";".join("*" + e for e in VIDEO), options={'HIDDEN'})
    camera: bpy.props.BoolProperty(name="Behind the camera too", default=False)
    sound: bpy.props.BoolProperty(name="With its sound", default=True)
    fit: bpy.props.BoolProperty(name="Extend the timeline to fit", default=True)

    def execute(self, context):
        try:
            fps, length, _ = add_video(context, self.filepath, self.camera, self.sound, self.fit)
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        self.report({'INFO'}, "%.3g fps video, %d frames here" % (fps, length))
        return {'FINISHED'}


class RIGKIT_OT_reference_shuffle(bpy.types.Operator):
    """A move to practise, with a video for it from your References folder"""
    bl_idname = "rig_kit.reference_shuffle"
    bl_label = "Shuffle"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            path = shuffle(context)
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        if path is None:
            self.report({'INFO'}, "%s. Put videos in the References folder to see one here" % _ref["idea"].capitalize())
        elif context.screen is not None and not context.screen.is_animation_playing:
            bpy.ops.screen.animation_play()
        return {'FINISHED'}


class RIGKIT_OT_reference_search(bpy.types.Operator):
    """Look for this move on YouTube, in your browser"""
    bl_idname = "rig_kit.reference_search"
    bl_label = "Find on YouTube"

    def execute(self, context):
        bpy.ops.wm.url_open(url="https://www.youtube.com/results?" + urllib.parse.urlencode(
            {"search_query": (_ref["idea"] or "fighting") + " animation reference"}))
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel

PASTE = (('HERE', "Add here"), ('REPLACE', "Replace"), ('NEW', "New action"))


def _scroll(d):
    _clips["offset"] = max(0, _clips["offset"] + d)


def _pick(path):
    return lambda: _clips.update(pick=path)


def build(B, context):
    wm = context.window_manager
    B.pages("lib:page", (('CLIPS', "Clips"), ('RIGS', "Rigs"), ('REF', "Reference")), wm.rigkit_library,
            lambda v: setattr(wm, "rigkit_library", v))
    {'CLIPS': _build_clips, 'RIGS': rigs.build_page, 'REF': _build_reference}[wm.rigkit_library](B, context)


def _build_clips(B, context):
    wm = context.window_manager
    no = {"disabled": True}
    can = RIGKIT_OT_clip_save.poll(context)
    items = clips()
    c = picked()
    rows = [{"text": i["name"] + ("  #" + i["tags"] if i["tags"] else ""), "note": "%.1fs" % (i["length"] / max(i["fps"], 1.0)),
             "on": i["path"] == _clips["pick"], "pick": _pick(i["path"])} for i in items]
    B.listing("Clips · %d" % len(items), "lib", rows, 210.0, _clips["offset"], _scroll,
              empty="Saved clips show up here, ready to paste on any rig.")
    B.block("Paste", 276.0)
    B.segmented("lib:paste", PASTE, wm.rigkit_paste, lambda v: setattr(wm, "rigkit_paste", v))
    B.switch("lib:fps", "Keep its real speed", wm.rigkit_paste_fps,
             lambda: setattr(wm, "rigkit_paste_fps", not wm.rigkit_paste_fps))
    ready = c is not None and rig_of(context) is not None
    B.buttons([("lib:go", "Paste at frame %d" % context.scene.frame_current, ("op", "rig_kit.clip_paste", {}),
                {"style": "primary"} if ready else no)])
    B.block("Your clips", 190.0)
    B.buttons([("lib:save", "Save this animation", ("op", "rig_kit.clip_save", {}),
                ({} if ready else {"style": "primary"}) if can else no)])
    B.buttons([("lib:folder", "Folder", ("op", "rig_kit.library_folder", {"kind": "clips"}), {}),
               ("lib:refresh", "Refresh", lambda: clips(again=True), {})], cols=2)
    B.buttons([("lib:delete", "Delete", ("op", "rig_kit.clip_delete", {}), {} if c is not None else no)])


def _build_reference(B, context):
    B.block("Reference video", 170.0)
    B.buttons([("ref:add", "Add a video", ("op", "rig_kit.reference_add", {}), {"style": "primary"}),
               ("ref:folder", "References folder", ("op", "rig_kit.library_folder", {"kind": "references"}), {})])
    B.block("Practise a move", 170.0)
    B.buttons([("ref:shuffle", "Shuffle a move", ("op", "rig_kit.reference_shuffle", {}), {}),
               ("ref:search", "Find on YouTube", ("op", "rig_kit.reference_search", {}), {})])
    if _ref["idea"]:
        B.block("Your move", 220.0)
        B.text(_ref["idea"].capitalize(), color="text")
        if _ref["clip"]:
            B.text(_ref["clip"])
    B.note("Videos play at their real speed, whatever the frame rate.")


CLASSES = (RIGKIT_OT_clip_save, RIGKIT_OT_clip_paste, RIGKIT_OT_clip_delete, RIGKIT_OT_library_folder,
           RIGKIT_OT_reference_add, RIGKIT_OT_reference_shuffle, RIGKIT_OT_reference_search)

_WM_PROPS = {
    "rigkit_library": lambda: bpy.props.EnumProperty(items=[('CLIPS', "Clips", ""), ('RIGS', "Rigs", ""), ('REF', "Reference", "")]),
    "rigkit_paste": lambda: bpy.props.EnumProperty(items=[(k, v, "") for k, v in PASTE]),
    "rigkit_paste_fps": lambda: bpy.props.BoolProperty(default=True),
}


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    for name, make in _WM_PROPS.items():
        setattr(bpy.types.WindowManager, name, make())
    hud.add_panel("library", "Library", "Library", dock_icons.LIBRARY, build, order=66)


def unregister():
    hud.remove_panel("library")
    for name in _WM_PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
