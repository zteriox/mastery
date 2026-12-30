# SPDX-License-Identifier: GPL-3.0-or-later
"""The colours of a rig's FBX, the way Studio takes them: one picture per mesh.

Studio gives a MeshPart one picture. A mesh with several materials, or with a plain colour, came in grey. On the copy that
is exported such a mesh gets one material with one picture: its own picture with a strip of colour patches beside it, or
patches only, and its UVs moved to match. A mesh that already has one picture keeps it. The pictures go inside the FBX."""
import math
import os
import shutil
import tempfile

import bpy
import numpy as np

STRIP = 1.0 / 32   # how much of the picture's width the colour patches take
PATCHES = 256      # side of a picture with patches only
LARGEST = 4096


def _principled(material):
    tree = material.node_tree if material is not None else None
    return next((node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED'), None) if tree is not None else None


def _first_image(socket):
    """The first picture that feeds a socket, however far back. -> (image, whether it is plugged straight in)"""
    links, seen, straight = [link.from_node for link in socket.links], set(), True
    while links:
        node = links.pop(0)
        if node in seen:
            continue
        seen.add(node)
        if node.type == 'TEX_IMAGE' and node.image is not None:
            return node.image, straight
        straight = False
        links += [link.from_node for own in node.inputs for link in own.links]
    return None, False


def look_of(material):
    """-> (picture or None, plain colour, whether the picture is plugged straight in)"""
    if material is None:
        return None, (0.8, 0.8, 0.8), False
    shader = _principled(material)
    if shader is None:
        return None, tuple(material.diffuse_color[:3]), False
    socket = shader.inputs["Base Color"]
    image, straight = _first_image(socket)
    return image, tuple(socket.default_value[:3]), straight


def _srgb(value):
    value = min(max(value, 0.0), 1.0)
    return value * 12.92 if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def _pixels(image, width, height):
    """The picture at that size, as bytes would hold it (rows from the bottom up)."""
    copy = image.copy()
    try:
        if tuple(copy.size) != (width, height):
            copy.scale(width, height)
        pixels = np.empty(width * height * 4, np.float32)
        copy.pixels.foreach_get(pixels)
    finally:
        bpy.data.images.remove(copy)
    pixels = pixels.reshape(height, width, 4)
    if image.is_float:
        colour = np.clip(pixels[..., :3], 0.0, 1.0)
        pixels[..., :3] = np.where(colour <= 0.0031308, colour * 12.92, 1.055 * np.power(colour, 1 / 2.4) - 0.055)
    return pixels


class Look:
    """Gives the meshes of an export copy their one picture each. close() takes away what it made."""

    def __init__(self, meshes, name):
        self.made, self.folder, self.painted, self.lost = [], tempfile.mkdtemp(prefix="mastery_fbx_"), 0, []
        try:
            self._dress(meshes, name)
        except Exception:
            self.close()
            raise

    def _dress(self, meshes, name):
        wanted = {}   # the pictures a mesh uses -> its meshes
        for mesh in meshes:
            if not mesh.data.polygons or not any(slot.material for slot in mesh.material_slots):
                continue
            used = np.empty(len(mesh.data.polygons), np.int32)
            mesh.data.polygons.foreach_get("material_index", used)
            slots = [slot.material for slot in mesh.material_slots]
            used = np.minimum(used, len(slots) - 1)
            looks = {int(index): look_of(slots[index]) for index in np.unique(used)}
            looks = {index: (look[0] if look[0] is not None and min(look[0].size) > 0 else None,) + look[1:] for index, look in looks.items()}
            for index, look in looks.items():
                shader = _principled(slots[index])
                if look[0] is None and shader is not None and shader.inputs["Base Color"].is_linked and slots[index].name not in self.lost:
                    self.lost.append(slots[index].name)
            pictures = tuple(sorted({look[0] for look in looks.values() if look[0] is not None}, key=lambda image: image.name))
            wanted.setdefault(pictures, []).append((mesh, used, looks))
        for number, (pictures, group) in enumerate(wanted.items()):
            if len(pictures) == 1 and all(look[0] is not None and look[2] for _mesh, _used, looks in group for look in looks.values()) \
                    and all(len(looks) == 1 for _mesh, _used, looks in group):
                for mesh, _used, looks in group:
                    self._only(mesh, mesh.material_slots[next(iter(looks))].material)
                continue
            colours = sorted({look[1] for _mesh, _used, looks in group for look in looks.values() if look[0] is None})
            material, places, patches = self._paint("%s %d" % (name, number + 1), pictures, colours)
            for mesh, used, looks in group:
                self._move_uvs(mesh, used, looks, places, patches)
                self._only(mesh, material)
                self.painted += 1

    def _only(self, mesh, material):
        """That one material on the whole mesh"""
        for slot in mesh.material_slots:
            slot.link = 'DATA'
        mesh.data.materials.clear()   # (every face goes to the first one)
        mesh.data.materials.append(material)

    def _paint(self, name, pictures, colours):
        """-> (material, {picture: (x, y, width, height)}, {colour: (x, y)}), places in UVs"""
        width = height = min(LARGEST, max([PATCHES] + [max(image.size) for image in pictures]))
        canvas = np.ones((height, width, 4), np.float32)
        strip = 0 if not colours else width if not pictures else max(8, int(width * STRIP))
        side, places, patches = max(1, math.ceil(math.sqrt(len(pictures)))), {}, {}
        cell_width, cell_height = (width - strip) // side, height // side
        for i, image in enumerate(pictures):
            x, y = i % side * cell_width, i // side * cell_height
            canvas[y:y + cell_height, x:x + cell_width] = _pixels(image, cell_width, cell_height)
            places[image] = (x / width, y / height, cell_width / width, cell_height / height)
        across = math.ceil(math.sqrt(len(colours))) if not pictures and colours else 1
        down = math.ceil(len(colours) / across)
        for i, colour in enumerate(colours):
            left, right = width - strip + strip * (i % across) // across, width - strip + strip * (i % across + 1) // across
            low, high = height * (i // across) // down, height * (i // across + 1) // down
            canvas[low:high, left:right, :3] = [_srgb(channel) for channel in colour]
            patches[colour] = ((left + right) / 2 / width, (low + high) / 2 / height)
        image = bpy.data.images.new(name, width, height, alpha=False)
        self.made.append((bpy.data.images, image))
        canvas[..., 3] = 1.0
        image.pixels.foreach_set(canvas.ravel())
        image.filepath_raw = os.path.join(self.folder, bpy.path.clean_name(name) + ".png")
        image.file_format = 'PNG'
        image.save()
        material = bpy.data.materials.new(name)
        self.made.append((bpy.data.materials, material))
        material.use_nodes = True
        node = material.node_tree.nodes.new('ShaderNodeTexImage')
        node.image = image
        shader = _principled(material)
        material.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
        return material, places, patches

    def _move_uvs(self, mesh, used, looks, places, patches):
        data = mesh.data
        layer = next((own for own in data.uv_layers if own.active_render), None) or (data.uv_layers[0] if data.uv_layers else data.uv_layers.new(name="UVMap"))
        uvs = np.empty(len(data.loops) * 2, np.float32)
        layer.data.foreach_get("uv", uvs)
        uvs = uvs.reshape(-1, 2)
        starts, totals = np.empty(len(data.polygons), np.int32), np.empty(len(data.polygons), np.int32)
        data.polygons.foreach_get("loop_start", starts)
        data.polygons.foreach_get("loop_total", totals)
        face_of = np.empty(len(data.loops), np.int32)
        face_of[np.concatenate([np.arange(start, start + total) for start, total in zip(starts, totals)])] = np.repeat(np.arange(len(starts)), totals)
        material_of = used[face_of]
        low = np.full((len(starts), 2), np.inf, np.float32)
        np.minimum.at(low, face_of, uvs)
        tile = np.floor(low + 1e-4)[face_of]   # a face on a repeat of the picture goes back to the picture itself
        for index, (image, colour, _straight) in looks.items():
            mine = material_of == index
            if image is None:
                uvs[mine] = patches[colour]
            else:
                x, y, width, height = places[image]
                inside = np.clip(uvs[mine] - tile[mine], 0.0, 1.0)
                uvs[mine] = inside * (width, height) + (x, y)
        # On a layer of its own: Blender 4.0 lets a copied mesh share its UVs with the original, and writing changed both
        while data.uv_layers:
            data.uv_layers.remove(data.uv_layers[0])
        data.uv_layers.new(name="UVMap").data.foreach_set("uv", uvs.ravel())

    def close(self):
        for collection, thing in reversed(self.made):
            collection.remove(thing)
        self.made = []
        shutil.rmtree(self.folder, ignore_errors=True)
