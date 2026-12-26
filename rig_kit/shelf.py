# SPDX-License-Identifier: GPL-3.0-or-later
"""Shelf (shares the Pose tile): single poses kept with a picture, put on a rig in whole or in part (zter, 2026-12-24).

A pose is saved as a clip of one frame, in the Library's own format, so everything that lets a clip land on another rig
(controls, IK, bones with other names) works here too. Putting one on reads where it would put each control, on a copy
of the action, and moves the controls that far from where they are; nothing else of the animation changes.
"""
import contextlib
import json
import math
import os

import numpy as np

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Quaternion, Vector

from . import controls, curves, dock_icons, hud, library, noise, posing, shared, switching
from .controls import rig_of

SIZE = 192          # the picture, in pixels
_shelf = {"list": None, "offset": 0, "pick": ""}
_last = {}          # the pose put on last: the slider goes on from there
_said = {"it": ""}


def poses(again=False):
    if _shelf["list"] is None or again:
        found, root = [], library.folder("poses")
        for file_name in os.listdir(root):
            path = os.path.join(root, file_name)
            if file_name.lower().endswith(".json"):
                try:
                    with open(path, encoding="utf-8") as file:
                        data = json.load(file)
                    if data["curves"] and data.get("pose"):
                        found.append({"path": path, "name": str(data.get("name", file_name[:-5])), "when": os.path.getmtime(path)})
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue   # not a pose
        _shelf["list"] = sorted(found, key=lambda pose: -pose["when"])
    return _shelf["list"]


def picked():
    return next((pose for pose in poses() if pose["path"] == _shelf["pick"]), None)


def picture_of(path):
    return os.path.splitext(path)[0] + ".png"


# ---------------------------------------------------------------- the rig on an action of its own

def _bases(obj):
    return {pose_bone.name: pose_bone.matrix_basis.copy() for pose_bone in obj.pose.bones}


@contextlib.contextmanager
def _posed_copy(obj, names):
    """The rig on a new action with only these controls keyed, as they are, on this frame. All of it comes back after."""
    scene, anim = bpy.context.scene, obj.animation_data_create()
    frame, was, start = scene.frame_current, anim.action, _bases(obj)
    slot = anim.action_slot_handle if was is not None else None
    modes = {prop: obj[prop] for prop in switching.mode_props(obj)}
    drawn = {name: _values_of(obj.pose.bones[name]) for name in start}
    shared.begin_bake()
    anim.action = None
    try:
        curves.ensure_action(obj, "Pose")
        bag = curves.channelbag(obj, create=True)
        for prop, value in modes.items():
            switching._key_mode(bag, prop, frame, value)
        for name in names:
            pose_bone = obj.pose.bones[name]
            for path, index in switching._channels(pose_bone):
                curves.ensure_fcurve(obj, pose_bone.path_from_id(path), index, name).keyframe_points.insert(frame, getattr(pose_bone, path)[index])
        yield frame
    finally:
        temporary = anim.action
        anim.action = was
        if was is not None:
            anim.action_slot_handle = slot
        if temporary is not None and temporary != was:
            bpy.data.actions.remove(temporary)
        for prop, value in modes.items():
            obj[prop] = value
        scene.frame_set(frame)
        for name, values in drawn.items():
            _put_values(obj.pose.bones[name], values)
        bpy.context.view_layer.update()
        shared.end_bake()


def _values_of(pose_bone):
    path = switching._channels(pose_bone)[-1][0]
    return pose_bone.rotation_mode, path, tuple(pose_bone.location), tuple(getattr(pose_bone, path)), tuple(pose_bone.scale)


def _put_values(pose_bone, values):
    mode, path, location, rotation, scale = values
    pose_bone.rotation_mode = mode
    pose_bone.location, pose_bone.scale = location, scale
    setattr(pose_bone, path, rotation)


# ---------------------------------------------------------------- keep one

def _part_of_a_pose(obj):
    """What a pose is made of: not where the whole character stands."""
    masters = {name for prefix in ("", controls.CTRL) for name in (prefix + master for master in posing._MASTERS)}
    names = [pose_bone.name for pose_bone in obj.pose.bones if posing_free(pose_bone)] if controls.kind_of(obj) == "Custom" else posing.posable(obj)
    return [name for name in names if name not in masters]


def posing_free(pose_bone):
    return not any(item.type in {'COPY_TRANSFORMS', 'COPY_ROTATION', 'IK'} and not item.mute and item.influence > 0.5 for item in pose_bone.constraints)


@noise.quiet
def save(obj, name, only_selected=False):
    """-> the path of the new pose"""
    names = _part_of_a_pose(obj)
    if only_selected:
        chosen = {pose_bone.name for pose_bone in obj.pose.bones if pose_bone.select}
        if not chosen & set(names):
            raise RuntimeError("Select the parts first, or save the whole body")
    with _posed_copy(obj, names):
        path = library.save_clip(obj, name, "", only_selected, kind="poses")
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    data["pose"] = True
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file)
    return path


# ---------------------------------------------------------------- put one on

def _goal(obj, path, only_selected):
    """{control: its channels as a matrix} with the pose on"""
    names = _part_of_a_pose(obj)
    free = [name for name in names if not only_selected or obj.pose.bones[name].select]
    if not free:
        raise RuntimeError("Select the parts first, or use the whole body")
    with _posed_copy(obj, names) as frame:
        pasted, missing, _length = library.paste_clip(obj, path, frame, 'HERE', only_selected, match_fps=False)
        if not pasted:
            raise RuntimeError("This pose has none of this rig's parts" if not only_selected else "This pose has none of the selected parts")
        bpy.context.scene.frame_set(frame)
        goal = {name: obj.pose.bones[name].matrix_basis.copy() for name in free}
    return goal


def _blend(obj, start, goal, amount):
    """Part of the way from one set of channels to another. -> the controls that moved"""
    moved = []
    for name, end in goal.items():
        location, turn, scale = start[name].decompose()
        to_location, to_turn, to_scale = end.decompose()
        if (location - to_location).length < 1e-6 and abs(turn.dot(to_turn)) > 1 - 1e-9 and (scale - to_scale).length < 1e-6:
            continue
        pose_bone = obj.pose.bones[name]
        path = switching._channels(pose_bone)[-1][0]
        basis = Matrix.LocRotScale(location.lerp(to_location, amount), posing._part_way(turn, to_turn, amount), None)
        values = switching._values(pose_bone, basis, (*pose_bone.location, *getattr(pose_bone, path)))
        pose_bone.location = values[:3]
        setattr(pose_bone, path, values[3:])
        moved.append(name)
    return moved


@noise.quiet
def put_on(obj, path, amount, only_selected):
    """The pose on this frame, amount of the way (1 is all of it). -> how many controls moved"""
    from . import pins
    frame, start = bpy.context.scene.frame_current, _bases(obj)
    goal = _goal(obj, path, only_selected)
    names = _blend(obj, start, goal, amount)
    _last.clear()
    _last.update(rig=obj.name, frame=frame, path=path, selected=only_selected, start=start, goal=goal, before={name: start[name] for name in names})
    _key(obj, names, start, frame)
    _last["now"] = _bases(obj)
    return len(names)


def _key(obj, names, start, frame):
    from . import pins
    auto = bpy.context.scene.tool_settings.use_keyframe_insert_auto
    for name in names:
        if auto or posing._animated(obj, name):
            pins.put_key(obj, name, frame, start[name])
    if names:
        bpy.context.view_layer.update()


@noise.quiet
def more(obj, amount, only_selected):
    """The slider: the pose that was put on last, less or more of it, as long as nothing else has moved since. -> done"""
    from . import pins
    if not _last or _last["rig"] != obj.name or _last["frame"] != bpy.context.scene.frame_current or _last["selected"] != only_selected \
            or _last["path"] != _shelf["pick"] or not all(pins._same(obj.pose.bones[name].matrix_basis, _last["now"][name], 1e-4) for name in _last["goal"]):
        return False
    names = _blend(obj, _last["start"], _last["goal"], amount)
    _key(obj, names, _last["start"], _last["frame"])
    _last["now"] = _bases(obj)
    return True


# ---------------------------------------------------------------- the picture

def _shape(context, obj):
    """(triangle corners, their colours) of everything that is this character, lit from the front left"""
    from . import onion
    depsgraph = context.evaluated_depsgraph_get()
    corners, colors, light = [], [], Vector((-0.45, -0.75, 0.6)).normalized()
    for name in onion.rig_group(context.scene, obj):
        part = context.scene.objects.get(name)
        if part is None or part.type != 'MESH' or not part.visible_get():
            continue
        evaluated = part.evaluated_get(depsgraph)
        coords, tris, _edges = onion._mesh_arrays(evaluated)
        if not len(tris):
            continue
        matrix = np.array(evaluated.matrix_world)
        points = (coords @ matrix[:3, :3].T + matrix[:3, 3])[tris]
        normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-12)[:, None]
        material = part.active_material
        color = np.array(material.diffuse_color[:3] if material is not None else (0.6, 0.6, 0.6))
        if np.allclose(color, 0.8, atol=0.01):
            color = np.array((0.62, 0.6, 0.57))
        shade = 0.45 + 0.55 * np.clip(normals @ np.array(light), 0.0, 1.0) + 0.12 * np.clip(normals[:, 2], 0.0, 1.0)
        corners.append(points.reshape(-1, 3))
        colors.append(np.repeat(np.hstack([np.clip(color * shade[:, None], 0.0, 1.0) ** (1 / 2.2), np.ones((len(points), 1))]), 3, axis=0))
    if not corners:
        return None
    return np.concatenate(corners).astype(np.float32), np.concatenate(colors).astype(np.float32)


def take_picture(context, obj, path):
    """The rig as it stands, from where you look at it, on nothing. -> whether there is a picture"""
    if bpy.app.background:
        return False
    shape = _shape(context, obj)
    if shape is None:
        return False
    corners, colors = shape
    region = context.region_data
    turn = region.view_rotation.copy() if region is not None else Quaternion((0.8, 0.55, 0.1, 0.15))
    back = turn.inverted().to_matrix()
    seen = corners @ np.array(back).T
    low, high = seen.min(0), seen.max(0)
    half, middle = max(high[0] - low[0], high[1] - low[1]) * 0.54 + 1e-6, (low + high) / 2
    depth = (high[2] - low[2]) / 2 + 1e-3
    look = Matrix.Diagonal((1 / half, 1 / half, -1 / (depth * 1.1), 1.0)) @ Matrix.Translation(-Vector(middle)) @ back.to_4x4()
    offscreen = gpu.types.GPUOffScreen(SIZE * 2, SIZE * 2)
    try:
        with offscreen.bind():
            buffer = gpu.state.active_framebuffer_get()
            buffer.clear(color=(0.0, 0.0, 0.0, 0.0), depth=1.0)
            with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                gpu.matrix.load_matrix(Matrix.Identity(4))
                gpu.matrix.load_projection_matrix(look)
                gpu.state.depth_test_set('LESS_EQUAL')
                gpu.state.depth_mask_set(True)
                gpu.state.blend_set('NONE')
                shader = gpu.shader.from_builtin('SMOOTH_COLOR')
                batch_for_shader(shader, 'TRIS', {"pos": corners, "color": colors}).draw(shader)
                gpu.state.depth_mask_set(False)
                gpu.state.depth_test_set('NONE')
            pixels = buffer.read_color(0, 0, SIZE * 2, SIZE * 2, 4, 0, 'FLOAT')
    finally:
        offscreen.free()
    big = np.array(pixels.to_list(), dtype=np.float32).reshape(SIZE, 2, SIZE, 2, 4)
    small = big.mean((1, 3))   # drawn twice as big: smooth edges
    small[..., :3] = np.where(small[..., 3:] > 0, small[..., :3] / np.maximum(small[..., 3:], 1e-6), 0)
    image = bpy.data.images.new("rigkit_pose", SIZE, SIZE, alpha=True)
    try:
        image.pixels.foreach_set(small.ravel())
        image.filepath_raw, image.file_format = picture_of(path), 'PNG'
        image.save()
    finally:
        bpy.data.images.remove(image)
    hud.forget_pictures()
    return True


# ---------------------------------------------------------------- buttons

class RIGKIT_OT_shelf_save(bpy.types.Operator):
    """Keep this pose, with a picture from where you look at it now"""
    bl_idname = "rig_kit.shelf_save"
    bl_label = "Save Pose"

    name: bpy.props.StringProperty(name="Name", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and controls.posed_by(obj) in (None, obj)

    def invoke(self, context, event):
        self.name = self.name or "Pose %d" % (len(poses()) + 1)
        return context.window_manager.invoke_props_dialog(self, width=280)

    def execute(self, context):
        obj = rig_of(context)
        try:
            path = save(obj, self.name.strip() or "Pose", context.window_manager.rigkit_pose_selected)
        except (RuntimeError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        try:
            take_picture(context, obj, path)
        except Exception as error:   # a pose without its picture is still a pose
            print("Mastery: no picture of the pose:", error)
        poses(again=True)
        _shelf["pick"], _shelf["offset"] = path, 0
        _last.clear()
        self.report({'INFO'}, "Saved " + os.path.basename(path)[:-5])
        return {'FINISHED'}


class RIGKIT_OT_shelf_put(bpy.types.Operator):
    """Put this pose on the rig, on this frame. The slider beside it says how much of it"""
    bl_idname = "rig_kit.shelf_put"
    bl_label = "Put Pose On"
    bl_options = {'REGISTER', 'UNDO'}

    path: bpy.props.StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return RIGKIT_OT_shelf_save.poll(context)

    def execute(self, context):
        obj, wm = rig_of(context), context.window_manager
        path = self.path or _shelf["pick"]
        if not os.path.exists(path):
            self.report({'ERROR'}, "Pick a pose first")
            poses(again=True)
            return {'CANCELLED'}
        controls.set_mode(obj, 'POSE')
        try:
            count = put_on(obj, path, wm.rigkit_shelf_amount / 100.0, wm.rigkit_pose_selected)
        except (RuntimeError, OSError, ValueError, KeyError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        _shelf["pick"] = path
        self.report({'INFO'}, "%d parts moved" % count if count else "The rig is in this pose already")
        return {'FINISHED'}


class RIGKIT_OT_shelf_delete(bpy.types.Operator):
    """Delete the chosen pose from your computer"""
    bl_idname = "rig_kit.shelf_delete"
    bl_label = "Delete Pose"

    @classmethod
    def poll(cls, context):
        return picked() is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, title="Delete %s?" % picked()["name"], message="The pose goes from every file.", confirm_text="Delete")

    def execute(self, context):
        pose = picked()
        for path in (pose["path"], picture_of(pose["path"])):
            if os.path.exists(path):
                os.remove(path)
        poses(again=True)
        hud.forget_pictures()
        self.report({'INFO'}, "Deleted " + pose["name"])
        return {'FINISHED'}


def _scroll(step):
    _shelf["offset"] = max(0, _shelf["offset"] + step)
    hud.tag_redraw()


def _amount(step):
    context = bpy.context
    wm, obj = context.window_manager, rig_of(context)
    wm.rigkit_shelf_amount = wm.rigkit_shelf_amount + step * 5
    if obj is not None and more(obj, wm.rigkit_shelf_amount / 100.0, wm.rigkit_pose_selected):
        shared.undo_later("Pose, part of the way")
    hud.tag_redraw()


def build(builder, context):
    wm, obj = context.window_manager, rig_of(context)
    ready = RIGKIT_OT_shelf_put.poll(context)
    items = poses()
    if ready and picked() is not None:
        library.matching.build(builder, obj, picked()["path"])
    builder.pictures("Poses · %d" % len(items), "shelf", [
        {"text": pose["name"], "path": picture_of(pose["path"]), "on": pose["path"] == _shelf["pick"], "disabled": not ready,
         "pick": ("op", "rig_kit.shelf_put", {"path": pose["path"]})} for pose in items], _shelf["offset"], _scroll,
        empty="Pose the rig and save it: it shows up here with its picture.")
    builder.block("How much", 200.0)
    builder.steppers([("shelf:amount", "Of the pose", "%d%%" % wm.rigkit_shelf_amount, _amount)])
    builder.segmented("shelf:scope", ((False, "Whole body"), (True, "Selected")), wm.rigkit_pose_selected,
                      lambda value: setattr(wm, "rigkit_pose_selected", value))
    builder.block("Your poses", 190.0)
    builder.buttons([("shelf:save", "Save this pose", ("op", "rig_kit.shelf_save", {}), {"style": "primary"} if RIGKIT_OT_shelf_save.poll(context) else {"disabled": True})])
    builder.buttons([("shelf:folder", "Folder", ("op", "rig_kit.library_folder", {"kind": "poses"}), {}),
                     ("shelf:refresh", "Refresh", lambda: (poses(again=True), hud.forget_pictures()), {})], cols=2)
    builder.buttons([("shelf:delete", "Delete", ("op", "rig_kit.shelf_delete", {}), {} if picked() is not None else {"disabled": True})])
    builder.note("Another rig moves this one. Select that one." if obj is not None and not ready else
                 "Select a rig to put a pose on." if obj is None else
                 "Click a pose to put it on, then change how much of it. Selected: only the parts you have selected." if items else "")


CLASSES = (RIGKIT_OT_shelf_save, RIGKIT_OT_shelf_put, RIGKIT_OT_shelf_delete)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rigkit_shelf_amount = bpy.props.IntProperty(name="How much", default=100, min=-50, max=150, subtype='PERCENTAGE')
    hud.add_panel("shelf", "Pose Shelf", "Shelf", dock_icons.LIBRARY, build, order=47)


def unregister():
    hud.remove_panel("shelf")
    _last.clear()
    if hasattr(bpy.types.WindowManager, "rigkit_shelf_amount"):
        del bpy.types.WindowManager.rigkit_shelf_amount
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
