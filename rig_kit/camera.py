# SPDX-License-Identifier: GPL-3.0-or-later
"""Camera: a cutscene camera rig, and one click that frames a character's face with it.

The camera rig is the one zter's cutscenes use: an armature with RootPart, CamPart (the camera, a Track To at
CamTarget), CamTarget and FovPart. A camera hangs on CamPart; CamPart["CamMM"] drives its lens (lens = CamMM * 40,
on a 100 mm vertical sensor), the camera's angle drives FovPart's height (-FOV in degrees) and CamPart["CamFov"],
and CamPart["Track to"] turns the aim on and off. Any armature with CamPart and CamTarget counts as one.

Face shot: CamTarget goes on the face (or the chest, or the middle of the body) and CamPart in front of it, as far
away as the camera's own field of view needs for that framing. Both are keyed on the current frame; nothing follows
the head afterwards, so the camera stays free to animate by hand. Indoors a wall is often nearer than that distance:
then the camera comes in to just before it and the lens is keyed wider (CamMM) to keep the same framing.
"""
import math

import bpy
from mathutils import Matrix, Vector

from . import controls, dock_icons, hud, shared

CAM_PART, CAM_TARGET, FOV_PART, ROOT_PART = "CamPart", "CamTarget", "FovPart", "RootPart"
DEFAULT_MM = 1.7851849794387817   # lens 71.4 mm on the 100 mm sensor: Roblox's default 70° field of view
UP_REST = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0))).to_4x4()   # the rig's bones stand up the world's +Z

# How much of the character is in the frame, in studs from the face: (frame height, aim below the face's middle)
SHOTS = (("CLOSE", "Close-up", 1.8, 0.0), ("MEDIUM", "Medium", 3.6, 0.9), ("WIDE", "Wide", 6.6, 2.0))
SIDES = (("FRONT", "Front", 0.0), ("LEFT", "¾ left", 40.0), ("RIGHT", "¾ right", -40.0))   # left = the character's left


# ---------------------------------------------------------------- finding things

def is_camera_rig(obj):
    return obj is not None and obj.type == 'ARMATURE' and CAM_PART in obj.data.bones and CAM_TARGET in obj.data.bones


def camera_rigs(scene):
    return [obj for obj in scene.objects if is_camera_rig(obj)]


def camera_of(rig):
    """The camera that hangs on this rig's CamPart."""
    return next((obj for obj in rig.children if obj.type == 'CAMERA'), None)


def the_camera_rig(context):
    """The selected camera rig, else the one whose camera the scene looks through, else the only one."""
    active = context.active_object
    if is_camera_rig(active):
        return active
    rigs = camera_rigs(context.scene)
    scene_camera = context.scene.camera
    for rig in rigs:
        if scene_camera is not None and camera_of(rig) == scene_camera:
            return rig
    return rigs[0] if rigs else None


def has_head(obj):
    return obj is not None and obj.type == 'ARMATURE' and not is_camera_rig(obj) and "Head" in obj.data.bones


def characters(scene):
    return [obj for obj in scene.objects if has_head(obj)]


def the_character(context):
    """The character picked on the card, else the selected one, else the only one."""
    picked = context.scene.objects.get(context.window_manager.rigkit_cam_face)
    if has_head(picked):
        return picked
    active = controls.rig_of(context)
    if has_head(active):
        return active
    found = characters(context.scene)
    return found[0] if len(found) == 1 else None


def face(obj):
    """(middle of the head, its up, its front, one stud), in the world, on the evaluated frame."""
    middle, up, front = controls.part_frame(obj, "Head")
    rest = obj.data.bones["Head"].matrix_local
    now = obj.matrix_world @ obj.pose.bones["Head"].matrix @ rest.inverted()   # the head's rest -> its pose, in the world
    turn = now.to_3x3().normalized()
    stud = controls.stud(obj) * obj.matrix_world.to_scale().length / math.sqrt(3.0)
    return now @ middle, (turn @ up).normalized(), (turn @ front).normalized(), stud


def vertical_fov(camera):
    """The camera's field of view up and down, in radians, on the evaluated frame."""
    data, render = camera.data, bpy.context.scene.render
    aspect = (render.resolution_x * render.pixel_aspect_x) / max(1e-6, render.resolution_y * render.pixel_aspect_y)
    fit = data.sensor_fit
    if fit == 'AUTO':
        fit = 'HORIZONTAL' if aspect >= 1.0 else 'VERTICAL'
    if fit == 'VERTICAL':   # data.angle is the fitted side's angle
        return data.angle
    return 2.0 * math.atan(math.tan(data.angle / 2.0) / aspect)


# ---------------------------------------------------------------- the face shot

def look_matrix(eye, target, up_hint):
    """A bone at eye with its -Z on target and its Y as near up_hint as it can be (what CamPart's Track To does)."""
    back = (eye - target).normalized()              # the bone's +Z
    side = up_hint.cross(back)
    if side.length < 1e-6:
        side = Vector((1.0, 0.0, 0.0))
    side.normalize()
    up = back.cross(side).normalized()
    return Matrix.Translation(eye) @ Matrix((side, up, back)).transposed().to_4x4()


def _belongs(obj, owners):
    """Is obj part of one of these armatures (parented to it, or held by a constraint on it)?"""
    while obj is not None:
        if obj in owners or any(getattr(constraint, "target", None) in owners for constraint in obj.constraints):
            return True
        obj = obj.parent
    return False


def _targets(armature):
    return {getattr(constraint, "target", None) for pose_bone in armature.pose.bones for constraint in pose_bone.constraints}


def linked(scene, obj):
    """obj and the armatures it copies or that copy it (zter's _Rig follows _Rig.001, whose meshes it wears)."""
    found, todo = {obj}, [obj]
    while todo:
        current = todo.pop()
        for other in scene.objects:
            if other.type == 'ARMATURE' and other not in found and (current in _targets(other) or other in _targets(current)):
                found.add(other)
                todo.append(other)
    return found


def blocked_at(context, start, direction, reach, owners, skip=0.0):
    """How far from start, along direction, the first thing that isn't part of owners is (not counting what is nearer
    than skip: the head itself, hair, a hat); None if nothing is."""
    depsgraph, travelled = context.evaluated_depsgraph_get(), 0.0
    while travelled < reach:
        hit, where, _normal, _index, obj, _matrix = context.scene.ray_cast(
            depsgraph, start + direction * travelled, direction, distance=reach - travelled)
        if not hit:
            return None
        travelled = (where - start).length
        if travelled >= skip and not _belongs(obj.original if obj else None, owners):
            return travelled, obj.name
        travelled += 1e-3
    return None


MIN_DISTANCE, WALL_GAP, WIDEST = 0.8, 0.4, math.radians(100.0)   # studs; studs; the widest the lens goes
HEAD_ROOM = 0.8   # studs from the face's middle that are the character's own (head, hair, a hat), never a wall


def _widen(rig, camera, fov_now, fov_new):
    """Key the lens wider: CamMM when it drives the lens (zter's rig), else the lens itself."""
    scale = math.tan(fov_now / 2.0) / math.tan(fov_new / 2.0)
    drivers = camera.data.animation_data.drivers if camera.data.animation_data else ()
    camera_bone = rig.pose.bones[CAM_PART]
    if "CamMM" in camera_bone and any(curve.data_path == "lens" and "CamMM" in curve.driver.expression for curve in drivers):
        camera_bone["CamMM"] = camera_bone["CamMM"] * scale
        camera_bone.keyframe_insert('["CamMM"]', group=CAM_PART)
        rig.update_tag()
    else:
        camera.data.lens = camera.data.lens * scale
        camera.data.keyframe_insert("lens")


def frame_face(context, rig, character, shot="CLOSE", side="FRONT"):
    """Put CamTarget on character's face and CamPart in front of it; key both on this frame.
    When something stands in the way (a wall), the camera comes in in front of it and the lens is keyed wider, so the
    framing stays. -> (distance in studs, the lens's new up-down angle in degrees or None, what was in the way)"""
    camera = camera_of(rig)
    if camera is None:
        raise ValueError("%s has no camera on it" % rig.name)
    height, below = next((h, b) for key, _label, h, b in SHOTS if key == shot)
    turn = next(degrees for key, _label, degrees in SIDES if key == side)
    middle, up, front, stud = face(character)
    world_up = Vector((0.0, 0.0, 1.0))
    level_front = (front - world_up * front.dot(world_up))
    level_front = level_front.normalized() if level_front.length > 1e-4 else front
    look_from = Matrix.Rotation(math.radians(turn), 3, world_up) @ level_front
    target = middle - world_up * below * stud
    fov = vertical_fov(camera)
    distance = height * stud / 2.0 / math.tan(fov / 2.0)
    widened, blocker = None, None
    owners = linked(context.scene, character) | {rig}
    walls = [wall for wall in (blocked_at(context, start, look_from, distance, owners, HEAD_ROOM * stud)
                               for start in {target.freeze(), middle.freeze()})
             if wall is not None]   # at the aim's height and the face's
    if walls:
        room, blocker = min(walls)
        near = room - WALL_GAP * stud
        fov_new = 2.0 * math.atan(height * stud / 2.0 / max(near, 1e-3))
        if near < MIN_DISTANCE * stud or fov_new > WIDEST:
            label = next(name for key, name, _h, _b in SHOTS if key == shot)
            raise ValueError("No room for a %s here: %s is %.1f studs in front of the face. Try a closer shot or "
                             "another side" % (label, blocker, room / stud))
        _widen(rig, camera, fov, fov_new)
        widened, distance = math.degrees(fov_new), near
    eye = target + look_from * distance

    to_rig = rig.matrix_world.inverted()
    target_bone, camera_bone = rig.pose.bones[CAM_TARGET], rig.pose.bones[CAM_PART]
    keep = target_bone.matrix.to_3x3().to_4x4()
    target_bone.matrix = Matrix.Translation(to_rig @ target) @ keep
    camera_bone.matrix = to_rig @ look_matrix(eye, target, world_up)
    for bone, paths in ((target_bone, ("location",)), (camera_bone, ("location", "rotation_quaternion"
                                                                          if camera_bone.rotation_mode == 'QUATERNION'
                                                                          else "rotation_euler"))):
        for path in paths:
            bone.keyframe_insert(path, group=bone.name)
    context.view_layer.update()
    return distance / stud, widened, blocker


# ---------------------------------------------------------------- a new camera rig

def _driver(owner, path, expression, variables, index=-1):
    owner.driver_remove(path, index)
    curve = owner.driver_add(path, index) if index >= 0 else owner.driver_add(path)
    driver = curve.driver
    driver.type = 'SCRIPTED' if expression else 'AVERAGE'
    for name, id_type, target_id, data_path in variables:
        variable = driver.variables.new()
        variable.name, variable.type = name, 'SINGLE_PROP'
        variable.targets[0].id_type = id_type
        variable.targets[0].id = target_id
        variable.targets[0].data_path = data_path
    if expression:
        driver.expression = expression
    return curve


def add_camera_rig(context):
    """zter's cutscene camera rig, built new, at the 3D cursor. -> the rig."""
    scene = context.scene
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    armature = bpy.data.armatures.new("Camera Rig")
    rig = bpy.data.objects.new("Camera Rig", armature)
    scene.collection.objects.link(rig)
    rig.location = scene.cursor.location
    rig.show_in_front = True
    for obj in context.selected_objects:
        obj.select_set(False)
    context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    edit = armature.edit_bones
    up = Vector((0.0, 0.0, 1.0))
    for name, length, parent in ((ROOT_PART, 0.01, None), (FOV_PART, 0.25, ROOT_PART),
                                 (CAM_PART, 0.25, ROOT_PART), (CAM_TARGET, 0.25, ROOT_PART)):
        bone = edit.new(name)   # every rest at the root standing up, as in zter's rig: the place is all in the pose
        bone.head, bone.tail, bone.roll = Vector(), up * length, 0.0
        if parent:
            bone.parent = edit[parent]
    bpy.ops.object.mode_set(mode='POSE')
    places = {FOV_PART: (0, 0, -70.0), CAM_PART: (0, -6, 4.5), CAM_TARGET: (0, 0, 4.5)}
    for pose_bone in rig.pose.bones:
        pose_bone.rotation_mode = 'QUATERNION'
        if pose_bone.name in places:
            pose_bone.matrix = Matrix.Translation(places[pose_bone.name]) @ UP_REST
    context.view_layer.update()
    camera_bone = rig.pose.bones[CAM_PART]
    camera_bone["CamMM"], camera_bone["CamFov"], camera_bone["Track to"] = DEFAULT_MM, 70.0, 1.0
    for key, (low, high) in (("CamMM", (0.01, 100.0)), ("Track to", (0.0, 1.0))):
        camera_bone.id_properties_ui(key).update(min=low, max=high, soft_min=low, soft_max=high)
    aim = camera_bone.constraints.new('TRACK_TO')
    aim.name, aim.target, aim.subtarget = "Track To", rig, CAM_TARGET
    aim.track_axis, aim.up_axis = 'TRACK_NEGATIVE_Z', 'UP_Y'
    bpy.ops.object.mode_set(mode='OBJECT')

    data = bpy.data.cameras.new("Camera Rig")
    data.sensor_fit, data.sensor_width, data.sensor_height = 'VERTICAL', 100.0, 100.0
    data.clip_start, data.clip_end = 0.1, 1000.0
    camera = bpy.data.objects.new("Camera Rig Camera", data)
    scene.collection.objects.link(camera)
    camera.parent, camera.parent_type, camera.parent_bone = rig, 'BONE', CAM_PART
    context.view_layer.update()
    camera.matrix_world = rig.matrix_world @ camera_bone.matrix
    camera["prop"] = 70.0
    _driver(camera, '["prop"]', "angle*57.296", [("angle", 'OBJECT', camera, "data.angle")])
    _driver(data, "lens", "CamMM*40", [("CamMM", 'OBJECT', rig, 'pose.bones["%s"]["CamMM"]' % CAM_PART)])
    _driver(rig, 'pose.bones["%s"].location' % FOV_PART, "-prop", [("prop", 'OBJECT', camera, '["prop"]')], index=1)
    _driver(rig, 'pose.bones["%s"]["CamFov"]' % CAM_PART, "", [("prop", 'OBJECT', camera, '["prop"]')])
    _driver(rig, 'pose.bones["%s"].constraints["Track To"].influence' % CAM_PART, "",
            [("Track_to", 'OBJECT', rig, 'pose.bones["%s"]["Track to"]' % CAM_PART)])
    if scene.camera is None:
        scene.camera = camera
    context.view_layer.update()
    return rig


# ---------------------------------------------------------------- operators

class RIGKIT_OT_camera_add(bpy.types.Operator):
    """Add a cutscene camera rig (CamPart aimed at CamTarget, FOV from CamMM); with a character selected it starts on its face"""
    bl_idname = "rig_kit.camera_add"
    bl_label = "Add Camera Rig"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        character = the_character(context)
        rig = add_camera_rig(context)
        said = "Added %s" % rig.name
        if character is not None:
            context.window_manager.rigkit_cam_face = character.name
            try:
                frame_face(context, rig, character, context.window_manager.rigkit_cam_shot, context.window_manager.rigkit_cam_side)
                said += " on %s's face" % character.name
            except ValueError as problem:
                said += ". %s" % problem
        hud.tag_redraw()
        self.report({'INFO'}, said)
        return {'FINISHED'}


class RIGKIT_OT_camera_face(bpy.types.Operator):
    """Aim the camera rig at the character's face and key it on this frame"""
    bl_idname = "rig_kit.camera_face"
    bl_label = "Aim at Face"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return the_camera_rig(context) is not None and the_character(context) is not None

    def execute(self, context):
        wm, rig, character = context.window_manager, the_camera_rig(context), the_character(context)
        was_mode, was_active = context.mode, context.view_layer.objects.active
        if was_mode not in ('OBJECT', 'POSE'):
            bpy.ops.object.mode_set(mode='OBJECT')
        try:
            distance, widened, blocker = frame_face(context, rig, character, wm.rigkit_cam_shot, wm.rigkit_cam_side)
        except ValueError as problem:
            self.report({'WARNING'}, str(problem))
            return {'CANCELLED'}
        context.view_layer.objects.active = was_active
        hud.tag_redraw()
        said = "%s on %s's face, %.1f studs away, keyed on frame %d" % (rig.name, character.name, distance,
                                                                         context.scene.frame_current)
        if blocker:
            said += (" · came in front of %s, lens keyed wider (%.0f°)" % (blocker, widened) if widened
                     else " · came in front of %s" % blocker)
        self.report({'INFO'}, said)
        return {'FINISHED'}


class RIGKIT_OT_camera_look(bpy.types.Operator):
    """Look through the camera rig's camera"""
    bl_idname = "rig_kit.camera_look"
    bl_label = "Look Through"

    @classmethod
    def poll(cls, context):
        rig = the_camera_rig(context)
        return rig is not None and camera_of(rig) is not None

    def execute(self, context):
        context.scene.camera = camera_of(the_camera_rig(context))
        area = context.area if context.area and context.area.type == 'VIEW_3D' else \
            next((a for a in context.screen.areas if a.type == 'VIEW_3D'), None)
        if area is not None:
            space = area.spaces.active
            if space.region_3d.view_perspective != 'CAMERA':
                space.region_3d.view_perspective = 'CAMERA'
        return {'FINISHED'}


class RIGKIT_OT_camera_remove(bpy.types.Operator):
    """Take the camera rig out of the scene for good: the rig, its camera, their data and their animation"""
    bl_idname = "rig_kit.camera_remove"
    bl_label = "Remove Camera Rig"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return the_camera_rig(context) is not None

    def invoke(self, context, event):
        rig = the_camera_rig(context)
        return context.window_manager.invoke_confirm(self, event, title="Remove %s?" % rig.name,
                                                     message="The rig, its camera and their animation leave the file.",
                                                     confirm_text="Remove", icon='WARNING')

    def execute(self, context):
        rig = the_camera_rig(context)
        name = rig.name
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        objects, actions, _kept = shared.delete_whole(rig, take_actions=True)
        hud.tag_redraw()
        self.report({'INFO'}, "Removed %s: %d object%s, %d action%s" % (name, objects, "" if objects == 1 else "s",
                                                                       actions, "" if actions == 1 else "s"))
        return {'FINISHED'}


_character_items = []


def _character_enum(_self, context):
    _character_items[:] = [(obj.name, "%s  ·  %s" % (obj.name, controls.kind_of(obj)), "", 'ARMATURE_DATA', i)
                           for i, obj in enumerate(characters(context.scene))]
    return _character_items or [("", "No character in this scene", "", 'ERROR', 0)]


class RIGKIT_OT_camera_pick_face(bpy.types.Operator):
    """Pick whose face the camera aims at"""
    bl_idname = "rig_kit.camera_pick_face"
    bl_label = "Character"
    bl_property = "rig"

    rig: bpy.props.EnumProperty(name="Character", items=_character_enum)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if not self.rig or self.rig not in context.scene.objects:
            return {'CANCELLED'}
        context.window_manager.rigkit_cam_face = self.rig
        hud.tag_redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- HUD panel

def _setter(name):
    def pick(value):
        setattr(bpy.context.window_manager, name, value)
        hud.tag_redraw()
    return pick


def build(builder, context):
    from . import camera_send
    wm, rig, character = context.window_manager, the_camera_rig(context), the_character(context)
    builder.block("Camera rig", 180.0)
    if rig is None:
        builder.buttons([("cam:add", "Add camera rig", ("op", "rig_kit.camera_add", {}), {"style": "primary"})])
        builder.text("Starts on the face below" if character else "Lands at the 3D cursor", color="dim")
    else:
        looking = camera_of(rig) is not None and context.scene.camera == camera_of(rig)
        builder.pair("Rig", rig.name)
        builder.buttons([("cam:look", "Looking through it" if looking else "Look through", ("op", "rig_kit.camera_look", {}),
                          {} if camera_of(rig) else {"disabled": True}),
                         ("cam:add", "Add another", ("op", "rig_kit.camera_add", {}), {})])
        builder.buttons([("cam:remove", "Remove camera rig", ("op", "rig_kit.camera_remove", {}), {})])
    builder.block("Aim at a face", 240.0)
    builder.buttons([("cam:who", "Face: %s  ▾" % character.name if character else "Pick a character  ▾",
                      ("op", "rig_kit.camera_pick_face", {}), {})])
    builder.segmented("cam:shot", tuple((key, label) for key, label, _h, _b in SHOTS), wm.rigkit_cam_shot,
                      _setter("rigkit_cam_shot"))
    builder.segmented("cam:side", tuple((key, label) for key, label, _t in SIDES), wm.rigkit_cam_side,
                      _setter("rigkit_cam_side"))
    builder.block("", 150.0)
    builder.buttons([("cam:face", "Aim at face", ("op", "rig_kit.camera_face", {}),
                      {"style": "primary"} if rig and character else {"disabled": True})])
    builder.text("Keys the camera on frame %d" % context.scene.frame_current if rig else "Add a camera rig first",
                 color="dim")
    camera_send.build_block(builder, context)


CLASSES = (RIGKIT_OT_camera_add, RIGKIT_OT_camera_face, RIGKIT_OT_camera_look, RIGKIT_OT_camera_remove,
           RIGKIT_OT_camera_pick_face)
_WM_PROPS = {
    "rigkit_cam_face": lambda: bpy.props.StringProperty(default=""),
    "rigkit_cam_shot": lambda: bpy.props.EnumProperty(items=[(key, label, "") for key, label, _h, _b in SHOTS], default="CLOSE"),
    "rigkit_cam_side": lambda: bpy.props.EnumProperty(items=[(key, label, "") for key, label, _t in SIDES], default="FRONT"),
}


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    for name, make in _WM_PROPS.items():
        setattr(bpy.types.WindowManager, name, make())
    hud.add_panel("camera", "Camera", "Camera", dock_icons.CAMERA, build, order=64)


def unregister():
    hud.remove_panel("camera")
    for name in _WM_PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
