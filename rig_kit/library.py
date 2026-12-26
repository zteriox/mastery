# SPDX-License-Identifier: GPL-3.0-or-later
"""Library: saved clips to paste on any rig, rig presets (rigs.py), and reference video that plays at real speed.

A clip is a .json of a rig's curves (the format of Draco's Roblox Blender Link add-on, 2026-12-15).
Curves go by bone name: one saved from a rig with controls also lands on a plain rig, and the other way round,
because a control rests where its bone does. On a rig with other bones they are matched first (matching.py).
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

from . import controls, curves, dock_icons, hud, matching, noise, rigs, switching
from .controls import CTRL, rig_of
from .rig_names import bone_of_ring, old_ring_name, ring_name

INTERP = ("CONSTANT", "LINEAR", "BEZIER")
VIDEO = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".gif")
IDEAS = ("sword slash combo", "punch combo", "kick combo", "spinning kick", "katana draw", "spear thrust",
         "boxing jab cross", "ground slam", "dash attack", "block and parry", "dodge roll", "parkour vault", "wall run",
         "backflip", "jump and land", "run cycle", "walk cycle", "idle stance", "hit reaction", "death fall",
         "throw object", "catch object", "pistol draw", "reload", "heavy lift", "wave hello", "victory pose", "sit down",
         "superhero landing", "charging energy blast")


def folder(kind):
    """kind: "clips", "poses", "rigs" or "references". The add-on's preference, or Documents/Mastery/<Kind>."""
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
        found, root = [], folder("clips")
        for file_name in os.listdir(root):
            path = os.path.join(root, file_name)
            if file_name.lower().endswith(".json"):
                try:
                    with open(path, encoding="utf-8") as file:
                        clip_data = json.load(file)
                    found.append({"path": path, "name": clip_data.get("name", file_name[:-5]), "fps": float(clip_data["fps"]),
                                "length": float(clip_data["length"]), "tags": clip_data.get("tags", ""), "when": os.path.getmtime(path),
                                "curves": len(clip_data["curves"])})
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue   # not a clip
        _clips["list"] = sorted(found, key=lambda clip: -clip["when"])
    return _clips["list"]


def picked():
    return next((clip for clip in clips() if clip["path"] == _clips["pick"]), None)


def save_clip(obj, name, tags="", only_selected=False, kind="clips"):
    if curves.key_range(curves.bone_fcurves(obj, only_selected)) is None:
        raise RuntimeError("Nothing to save: the rig has no keyframes.")
    if "rk_limbs" not in obj:
        return _write_clip(obj, name, tags, curves.bone_fcurves(obj, only_selected), kind=kind)
    # saved as FK, whatever mode the rig is in: a clip has to play on any rig
    names = set(curves.selected_names(obj)) if only_selected else set()
    for tag, parts in switching.limbs_of(obj).items():
        if names & set(switching.controls_for(obj, tag, True)):
            names |= {switching.fk_name(obj, part) for part in parts}

    def read():
        fcurve_list = [fcurve for fcurve in curves.bone_fcurves(obj) if not curves.bone_of(fcurve).startswith(controls.IK_CTRL)
               and (not names or curves.bone_of(fcurve) in names)]
        return _write_clip(obj, name, tags, fcurve_list, "rk_own" in obj, kind)
    return switching.as_fk(obj, read)


def stored(fcurve, first_frame):
    return [[round(key.co.x - first_frame, 4), key.co.y, INTERP.index(key.interpolation) if key.interpolation in INTERP else 2,
             round(key.handle_left.x - first_frame, 4), key.handle_left.y, round(key.handle_right.x - first_frame, 4), key.handle_right.y,
             key.handle_left_type, key.handle_right_type, key.easing] for key in fcurve.keyframe_points]


def fill(fcurve, keys, frame, time_scale):
    """Put a clip's keys on a curve, from this frame on."""
    for key in keys:
        point = fcurve.keyframe_points.insert(frame + key[0] * time_scale, key[1], options={'FAST'})
        point.interpolation = INTERP[key[2]]
        point.handle_left_type, point.handle_right_type = key[7], key[8]
        point.handle_left, point.handle_right = (frame + key[3] * time_scale, key[4]), (frame + key[5] * time_scale, key[6])
        point.easing = key[9]
    fcurve.update()


def _write_clip(obj, name, tags, fcurve_list, free=False, kind="clips"):
    span = curves.key_range(fcurve_list)
    if span is None:
        raise RuntimeError("Nothing to save: the rig has no keyframes.")
    first_frame = span[0]
    data = {"name": name, "tags": tags, "fps": curves.scene_fps(), "length": span[1] - first_frame,
            "legs": "free" if free or controls.own_controls(obj) else "torso",   # what they hang on
            "created": time.strftime("%Y-%m-%d %H:%M"), "curves": []}
    names = {curves.bone_of(fcurve) for fcurve in fcurve_list}
    data["rest"] = matching.rest_of(obj, names, data["legs"] == "free")   # for a rig with other bones
    data["modes"] = {bone_of_ring(name, obj.data.bones) or name: obj.pose.bones[name].rotation_mode for name in names
                     if name in obj.pose.bones and obj.pose.bones[name].rotation_mode not in {'QUATERNION', 'AXIS_ANGLE', 'XYZ'}}
    for fcurve in fcurve_list:
        data["curves"].append({
            "path": fcurve.data_path, "index": fcurve.array_index, "group": fcurve.group.name if fcurve.group else "",
            "keys": stored(fcurve, first_frame)})
    shakes = noise.carried(obj, first_frame, set(names) if len(names) < len({curves.bone_of(fcurve) for fcurve in curves.bone_fcurves(obj)}) else None)
    if shakes and kind == "clips":
        data["shakes"] = shakes
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or "Clip"
    path, number = os.path.join(folder(kind), safe + ".json"), 2
    while os.path.exists(path):
        path, number = os.path.join(folder(kind), "%s %d.json" % (safe, number)), number + 1
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file)
    return path


def _bone_here(obj, name):
    """The clip's bone on this rig: itself, or its control / the bone under it."""
    bones = obj.data.bones
    bone = name
    if name.startswith(CTRL):   # a ring: CTRL-Leg.L, or CTRL-Left Leg from before 0.17
        bone = bone_of_ring(name, bones) or name[len(CTRL):]
    if bone in bones:
        for ring in (ring_name(bone), old_ring_name(bone)):   # the rig has controls: those are what moves it
            if ring in bones:
                return ring
        return bone
    return name if name in bones else None


def paste_clip(obj, path, frame, mode, only_selected=False, match_fps=True):
    """mode: 'HERE' keys on top of what is there, 'REPLACE' clears those frames first, 'NEW' a fresh action.
    -> (curves pasted, bones this rig doesn't have, length in frames)"""
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    shakes = data.get("shakes", ())
    data, left_out = matching.fitted(obj, data)
    time_scale = curves.scene_fps() / float(data["fps"]) if match_fps else 1.0
    length = float(data["length"]) * time_scale
    wanted = curves.selected_names(obj) if only_selected else None
    if mode == 'NEW':
        anim = obj.animation_data_create()
        if anim.action is not None:
            anim.action.use_fake_user = True
        anim.action = None
        curves.ensure_action(obj, data.get("name", "Clip"))
    if "rk_limbs" in obj and not any(curve_data["path"].startswith('["rk_') for curve_data in data["curves"]):   # (clips up to 0.9 had modes)
        came = {_bone_here(obj, curve_data["path"].split('"')[1]) for curve_data in data["curves"] if curve_data["path"].startswith('pose.bones["')}
        tags = [tag for tag, parts in switching.limbs_of(obj).items()
                if any(switching.fk_name(obj, part) in came and (not wanted or switching.fk_name(obj, part) in wanted) for part in parts)]
        pasted, missing, length = switching.place(obj, lambda skip: _put_clip(obj, data, frame, mode, wanted, time_scale, length, skip), tags,
                                                  data.get("legs") == "free", int(math.floor(frame)), int(math.ceil(frame + length)))
    else:
        pasted, missing, length = _put_clip(obj, data, frame, mode, wanted, time_scale, length)
    noise.bring(obj, shakes, frame, time_scale, wanted)
    return pasted, left_out or missing, length


def _put_clip(obj, data, frame, mode, wanted, time_scale, length, skip=()):
    pasted, missing = 0, set()
    for curve_data in data["curves"]:
        data_path, bone = curve_data["path"], None
        if data_path.startswith('pose.bones["'):
            source_bone = data_path[len('pose.bones["'):].split('"]', 1)[0]
            bone = _bone_here(obj, source_bone)
            if bone is None:
                missing.add(source_bone)
                continue
            if wanted and bone not in wanted:
                continue
            if bone in skip:
                pasted += 1
                continue
            data_path = data_path.replace('pose.bones["%s"]' % source_bone, 'pose.bones["%s"]' % bone, 1)
            channel = data_path.rsplit(".", 1)[-1]
            if channel == "rotation_quaternion":
                obj.pose.bones[bone].rotation_mode = 'QUATERNION'
            elif channel == "rotation_euler" and obj.pose.bones[bone].rotation_mode == 'QUATERNION':
                obj.pose.bones[bone].rotation_mode = 'XYZ'
        elif not (data_path.startswith('["') and data_path[2:-2] in obj):
            continue
        fcurve = curves.ensure_fcurve(obj, data_path, curve_data["index"], bone or curve_data.get("group") or None)
        points = fcurve.keyframe_points
        if mode == 'REPLACE':
            for index in range(len(points) - 1, -1, -1):   # back to front: removing one moves the later ones
                if frame - 0.5 <= points[index].co.x <= frame + length + 0.5:
                    points.remove(points[index], fast=True)
            fcurve.update()
        fill(fcurve, curve_data["keys"], frame, time_scale)
        pasted += 1
    return pasted, sorted(missing), length


# ---------------------------------------------------------------- reference video

def _real_speed(owner, path, scene, fps, frames, start):
    """Drive an ImageUser's offset so the frame shown is the one for this moment."""
    owner.path_resolve(path).frame_duration = int(math.ceil(frames * 240.0 / fps)) + 1   # room for any scene rate
    driver = owner.driver_add(path + ".frame_offset").driver
    driver.type = 'SCRIPTED'
    for name, prop in (("fps", "render.fps"), ("base", "render.fps_base")):
        variable = driver.variables.new()
        variable.name = name
        variable.targets[0].id_type = 'SCENE'
        variable.targets[0].id = scene
        variable.targets[0].data_path = prop
    driver.expression = "min(floor((frame - %d) * %r * base / fps), %d) + %d - frame" % (start, fps, frames - 1, start)


def add_video(context, path, camera=False, sound=True, fit=True):
    """Put a video behind the rig (and behind the camera). -> (its fps, its length in scene frames, the empty)"""
    scene = context.scene
    clip = bpy.data.movieclips.load(path)
    fps, frames, (width, height) = float(clip.fps) or 30.0, int(clip.frame_duration), clip.size
    bpy.data.movieclips.remove(clip)
    if not width or not frames:
        raise RuntimeError("Blender can't read that video.")
    image = bpy.data.images.load(path, check_existing=True)
    image.source = 'MOVIE'
    start = scene.frame_start
    length = int(math.ceil(frames * curves.scene_fps(scene) / fps))
    empty = bpy.data.objects.new("REF " + os.path.splitext(os.path.basename(path))[0], None)
    empty.empty_display_type = 'IMAGE'
    empty.data = image
    empty.empty_display_size = 6.0 * max(1.0, width / height)
    empty.location, empty.rotation_euler = (0.0, 8.0, 3.0), (math.radians(90), 0.0, 0.0)
    empty.use_empty_image_alpha = True
    empty.color[3] = 0.85
    empty.image_user.frame_start = start
    empty.image_user.use_auto_refresh = True
    empty["rigkit_reference"] = path
    scene.collection.objects.link(empty)
    _real_speed(empty, "image_user", scene, fps, frames, start)
    if camera and scene.camera is not None:
        camera_data = scene.camera.data
        camera_data.show_background_images = True
        background = camera_data.background_images.new()
        background.image, background.alpha = image, 0.6
        background.image_user.frame_start = start
        background.image_user.use_auto_refresh = True
        _real_speed(camera_data, "background_images[%d].image_user" % (len(camera_data.background_images) - 1), scene, fps, frames, start)
    if sound:
        try:
            sequencer = scene.sequence_editor or scene.sequence_editor_create()
            sequencer.strips.new_sound(os.path.basename(path), path, 1, start)
            scene.sync_mode = 'AUDIO_SYNC'
        except RuntimeError:
            pass   # a video without sound
    if fit:
        scene.frame_end = max(scene.frame_end, start + length - 1)
    return fps, length, empty


def references():
    """Videos in the References folder and its sub-folders."""
    return sorted(os.path.join(root, file) for root, _, files in os.walk(folder("references")) for file in files if file.lower().endswith(VIDEO))


_ref = {"idea": "", "clip": ""}


def shuffle(context):
    """A new idea, and a video for it from the References folder. -> the video's path, or None with an empty folder"""
    _ref["idea"] = random.choice([i for i in IDEAS if i != _ref["idea"]])
    found = references()
    if not found:
        _ref["clip"] = ""
        return None
    words = [word for word in _ref["idea"].split() if len(word) > 3]
    fits = [video for video in found if any(word in os.path.basename(video).lower() for word in words)]
    path = random.choice([video for video in (fits or found) if os.path.basename(video) != _ref["clip"]] or found)
    for obj in [obj for obj in context.scene.objects if obj.get("rigkit_shuffled")]:
        image = obj.data
        bpy.data.objects.remove(obj)
        if image is not None and image.users == 0:
            bpy.data.images.remove(image)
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
        except (RuntimeError, OSError) as error:
            self.report({'ERROR'}, str(error))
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
            pasted, missing, length = paste_clip(obj, clip["path"], context.scene.frame_current, wm.rigkit_paste,
                                            match_fps=wm.rigkit_paste_fps)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            self.report({'ERROR'}, "Could not read %s: %s" % (clip["name"], error))
            return {'CANCELLED'}
        context.scene.frame_set(context.scene.frame_current)
        text = "Pasted %s: %d frames" % (clip["name"], round(length))
        if missing:
            text += ". Not on this rig: " + ", ".join(missing[:5])
        self.report({'WARNING' if missing else 'INFO'}, text)
        return {'FINISHED'} if pasted else {'CANCELLED'}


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
        except OSError as error:
            self.report({'ERROR'}, str(error))
        clips(again=True)
        return {'FINISHED'}


class RIGKIT_OT_library_folder(bpy.types.Operator):
    """Open this folder. What you put in it shows up here"""
    bl_idname = "rig_kit.library_folder"
    bl_label = "Open Folder"

    kind: bpy.props.StringProperty(default="clips")

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=folder(self.kind if self.kind in ("references", "rigs", "poses") else "clips"))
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
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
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
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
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


def _scroll(step):
    _clips["offset"] = max(0, _clips["offset"] + step)


def _pick(path):
    return lambda: _clips.update(pick=path)


def build(builder, context):
    wm = context.window_manager
    builder.pages("lib:page", (('CLIPS', "Clips"), ('RIGS', "Rigs"), ('REF', "Reference")), wm.rigkit_library,
            lambda value: setattr(wm, "rigkit_library", value))
    {'CLIPS': _build_clips, 'RIGS': rigs.build_page, 'REF': _build_reference}[wm.rigkit_library](builder, context)


def _build_clips(builder, context):
    wm = context.window_manager
    disabled = {"disabled": True}
    can_save = RIGKIT_OT_clip_save.poll(context)
    items = clips()
    clip = picked()
    rows = [{"text": i["name"] + ("  #" + i["tags"] if i["tags"] else ""), "note": "%.1fs" % (i["length"] / max(i["fps"], 1.0)),
             "on": i["path"] == _clips["pick"], "pick": _pick(i["path"])} for i in items]
    builder.listing("Clips · %d" % len(items), "lib", rows, 210.0, _clips["offset"], _scroll,
              empty="Saved clips show up here, ready to paste on any rig.")
    if clip is not None and rig_of(context) is not None:
        matching.build(builder, rig_of(context), clip["path"])
    builder.block("Paste", 276.0)
    builder.segmented("lib:paste", PASTE, wm.rigkit_paste, lambda value: setattr(wm, "rigkit_paste", value))
    builder.switch("lib:fps", "Keep its real speed", wm.rigkit_paste_fps,
             lambda: setattr(wm, "rigkit_paste_fps", not wm.rigkit_paste_fps))
    ready = clip is not None and rig_of(context) is not None
    builder.buttons([("lib:go", "Paste at frame %d" % context.scene.frame_current, ("op", "rig_kit.clip_paste", {}),
                {"style": "primary"} if ready else disabled)])
    builder.block("Your clips", 190.0)
    builder.buttons([("lib:save", "Save this animation", ("op", "rig_kit.clip_save", {}),
                ({} if ready else {"style": "primary"}) if can_save else disabled)])
    builder.buttons([("lib:folder", "Folder", ("op", "rig_kit.library_folder", {"kind": "clips"}), {}),
               ("lib:refresh", "Refresh", lambda: clips(again=True), {})], cols=2)
    builder.buttons([("lib:delete", "Delete", ("op", "rig_kit.clip_delete", {}), {} if clip is not None else disabled)])


def _build_reference(builder, context):
    builder.block("Reference video", 170.0)
    builder.buttons([("ref:add", "Add a video", ("op", "rig_kit.reference_add", {}), {"style": "primary"}),
               ("ref:folder", "References folder", ("op", "rig_kit.library_folder", {"kind": "references"}), {})])
    builder.block("Practise a move", 170.0)
    builder.buttons([("ref:shuffle", "Shuffle a move", ("op", "rig_kit.reference_shuffle", {}), {}),
               ("ref:search", "Find on YouTube", ("op", "rig_kit.reference_search", {}), {})])
    if _ref["idea"]:
        builder.block("Your move", 220.0)
        builder.text(_ref["idea"].capitalize(), color="text")
        if _ref["clip"]:
            builder.text(_ref["clip"])
    builder.note("Videos play at their real speed, whatever the frame rate.")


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
