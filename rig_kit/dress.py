# SPDX-License-Identifier: GPL-3.0-or-later
"""Clothes on a rig in Blender: a shirt, pants and a face from picture files (the templates you upload to Roblox).

A plain rig has nothing on, so the view's Texture colour had nothing to show. The importer already lays shirts and pants
over a character as Roblox does (roblox/rig/clothing.py); this does it for a rig that is here, and takes it off again.
R6 only: the plain R15 is boxes, and their UVs are not laid out as Roblox's own R15 parts are."""
import os

import bpy
from bpy_extras.io_utils import ImportHelper
from mathutils import Color

from . import blocky, body, hands, hud, rigs
from .controls import rig_of

WORN, BARE = "mastery_wears", "mastery_bare"   # on the rig: the pictures; on a part: the material it had
KINDS = (("SHIRT", "Shirt", "shirt_template"), ("PANTS", "Pants", "pants_template"), ("FACE", "Face", "face_texture"))
SHOWN_BY = {"SHIRT": ("arm", "torso"), "PANTS": ("leg", "torso"), "FACE": ("head",)}


def _clothing():
    from .roblox.rig import clothing
    return clothing


def parts(obj):
    """[(the part's name, its mesh)] of what clothes go on"""
    clothing, found = _clothing(), []
    for mesh in rigs.members(obj, bpy.context.scene, weapons=False):
        name = blocky._part_name(mesh.name) if mesh.type == 'MESH' else ""
        if name in obj.data.bones and clothing.is_clothing_limb(name) and mesh.data.uv_layers and hands.HAND not in mesh:
            found.append((name, mesh))
    return found


def _skin(mesh):
    """The body colour under the clothes, as on the screen"""
    colors = mesh.data.color_attributes.get("RBXColor")
    if colors is not None and len(colors.data):
        return (*colors.data[0].color_srgb[:3], 1.0)
    material = mesh.get(BARE) or mesh.active_material
    return (*Color(material.diffuse_color[:3]).from_scene_linear_to_srgb(), 1.0) if material is not None else (0.64, 0.64, 0.64, 1.0)


def _pixels(path):
    image = bpy.data.images.load(path)
    try:
        found = _clothing()._template_pixels_bpy(image)
    finally:
        bpy.data.images.remove(image)
    if found is None:
        raise RuntimeError("That picture could not be read")
    return found


def _material(name, image):
    material = bpy.data.materials.new("Clothes " + name)
    if material.node_tree is None:
        material.use_nodes = True
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED')
    picture = tree.nodes.new('ShaderNodeTexImage')
    picture.image, picture.location = image, (-300, 300)
    tree.links.new(picture.outputs["Color"], shader.inputs["Base Color"])
    shader.inputs["Roughness"].default_value = 0.8
    tree.nodes.active = picture   # what the Solid view shows
    return material


def worn(obj):
    return {kind: path for kind, path in dict(obj.get(WORN) or {}).items() if path}


def wear(obj, clothes):
    """clothes: {kind: picture file}. {} takes everything off. -> how many parts changed"""
    clothing, count, templates, olds = _clothing(), 0, {}, set()

    def template(path):
        if path not in templates:
            templates[path] = _pixels(path)
        return templates[path]
    for path in clothes.values():
        template(path)   # a picture that can't be read is said before anything changes
    clothing.set_clothing_context(**{key: clothes.get(kind) for kind, _label, key in KINDS})
    try:
        for name, mesh in parts(obj):
            on_it = any(any(word in name.lower() for word in SHOWN_BY[kind]) for kind in clothes)
            baked, limb = None, clothing._r6_limb(name)
            if on_it and name.lower() == "head":
                baked = clothing._bake_head_pixels(_skin(mesh), template)
            elif on_it and limb is not None:
                baked = clothing._bake_r6_limb_pixels(limb, _skin(mesh), template)
            old = mesh.active_material
            if baked is None:
                if BARE not in mesh:
                    continue
                mesh.active_material = mesh[BARE]
                del mesh[BARE]
            else:
                wide, high, pixels = baked
                image = clothing._new_bake_image("Clothes " + name, wide, high)
                clothing._write_image_pixels(image, pixels)
                image.pack()
                if BARE not in mesh and old is not None:
                    mesh[BARE] = old
                if not mesh.data.materials:
                    mesh.data.materials.append(None)
                mesh.active_material = _material(name, image)
            olds.add(old)
            count += 1
    finally:
        clothing.set_clothing_context()
    if clothes:
        obj[WORN] = clothes
    elif WORN in obj:
        del obj[WORN]
    hands.wear_again(obj)
    for old in olds:   # (the hands wore them too)
        if old is not None and old.users == 0 and old.name.startswith("Clothes "):
            pictures = [node.image for node in old.node_tree.nodes if node.type == 'TEX_IMAGE' and node.image is not None]
            bpy.data.materials.remove(old)
            for image in pictures:
                if image.users == 0:
                    bpy.data.images.remove(image)
    return count


TEMPLATE = (585, 559)   # what Roblox takes for a shirt or pants


def not_a_template(path):
    """What to say about a picture that isn't laid out as a shirt or pants template, by its shape. "" when it could be one"""
    image = bpy.data.images.load(path)
    wide, high = image.size
    bpy.data.images.remove(image)
    if not high or abs(wide / high * TEMPLATE[1] / TEMPLATE[0] - 1) < 0.03:
        return ""
    return "That picture is %d x %d, not a clothes template (%d x %d), so it looks scrambled. A texture from an exported rig is laid out differently" % (
        wide, high, *TEMPLATE)


def show_textures(context):
    """Solid views show the pictures, not one colour a part."""
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D' and area.spaces.active.shading.type == 'SOLID':
                area.spaces.active.shading.color_type = 'TEXTURE'


class RIGKIT_OT_wear(bpy.types.Operator, ImportHelper):
    """Put a picture on the rig: a shirt or pants template (585 x 559), or a face"""
    bl_idname = "rig_kit.wear"
    bl_label = "Wear"
    bl_options = {'REGISTER', 'UNDO'}

    kind: bpy.props.EnumProperty(items=[(kind, label, "") for kind, label, _key in KINDS], options={'HIDDEN', 'SKIP_SAVE'})
    filter_glob: bpy.props.StringProperty(default="*.png;*.jpg;*.jpeg;*.tga;*.webp", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and body.is_r6(obj) and bool(parts(obj))

    def execute(self, context):
        obj = rig_of(context)
        if not os.path.isfile(self.filepath):
            self.report({'ERROR'}, "Pick a picture file")
            return {'CANCELLED'}
        try:
            wear(obj, {**{kind: path for kind, path in worn(obj).items() if os.path.isfile(path)}, self.kind: self.filepath})
        except RuntimeError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        odd = not_a_template(self.filepath) if self.kind != "FACE" else ""
        if odd:
            self.report({'WARNING'}, odd)
        show_textures(context)
        hud.tag_redraw()
        return {'FINISHED'}


class RIGKIT_OT_wear_nothing(bpy.types.Operator):
    """Take off what Mastery put on this rig"""
    bl_idname = "rig_kit.wear_nothing"
    bl_label = "Take Clothes Off"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = rig_of(context)
        return obj is not None and bool(worn(obj))

    def execute(self, context):
        wear(rig_of(context), {})
        hud.tag_redraw()
        return {'FINISHED'}


def build(builder, context):
    obj = rig_of(context)
    can = {} if RIGKIT_OT_wear.poll(context) else {"disabled": True}
    builder.block("Clothes", 190.0)
    builder.buttons([("rbx:wear:" + kind, label + "…", ("op", "rig_kit.wear", {"kind": kind}), can) for kind, label, _key in KINDS], cols=3)
    builder.buttons([("rbx:wear:none", "Take off", ("op", "rig_kit.wear_nothing", {}), {} if RIGKIT_OT_wear_nothing.poll(context) else {"disabled": True})])
    if obj is not None and not body.is_r6(obj):
        builder.text("On an R6 rig.", color="dim")


CLASSES = (RIGKIT_OT_wear, RIGKIT_OT_wear_nothing)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
