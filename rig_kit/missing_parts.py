# SPDX-License-Identifier: GPL-3.0-or-later
"""The parts of a rig that came as blocks, put in from a file Studio exports (zter, 2026-12-27).

Roblox opens the mesh of a cape or a belt only for who uploaded it, so Send rig to Blender leaves a block there. Studio's
own Export Selection does write them to an .obj, with their textures. The Studio plugin (RigSend.lua) hands that export
copies of the missing parts, each at the middle of the world and named after its block ("Mastery" + key + "x"). Here
each mesh goes where its block is, on the same bone. The file is found by itself when it is saved in Documents,
Desktop or Downloads; anywhere else it is picked by hand.
"""
import contextlib
import os
import re
import time

import bpy
import numpy as np
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix

from . import hud

MARK = re.compile(r"Mastery([0-9a-f]{8})x")   # Studio adds a number of its own behind it
WAIT = 300.0     # seconds to look for the file; RigSend.lua waits as long
SETTLE = 20.0    # seconds for a texture the file names to be written too

_watch = {"until": 0.0, "since": 0.0, "seen": {}, "folder": ""}
_found = {"names": [], "problem": ""}   # what Studio asks about


def blocks():
    """The parts still waiting for their mesh."""
    return [ob for ob in bpy.context.scene.objects if ob.type == 'MESH' and ob.get("rk_stand_in") and ob.get("rk_key")]


def _named(names):
    """Which parts, in a few words"""
    names = [re.sub(r"^Accessory \((.*)\)$", r"\1", name) for name in names]
    return ", ".join(names[:3]) + (" and %d more" % (len(names) - 3) if len(names) > 3 else "")


# ---------------------------------------------------------------- from the file onto the rig

def _place(block):
    """Where a point of the part (studs from its middle, as in Roblox) is in the block's mesh, or None: it was edited."""
    from .roblox.rig.primitive_shapes import _build_primitive_mesh_data

    corners = _build_primitive_mesh_data({"shape": "block", "part_size": list(block["rk_size"])}, False)["positions"]
    if len(block.data.vertices) != len(corners):
        return None
    here = np.empty(len(corners) * 3, dtype=np.float32)
    block.data.vertices.foreach_get("co", here)
    there = np.hstack((np.array(corners, dtype=np.float64), np.ones((len(corners), 1))))
    solved, _, rank, _ = np.linalg.lstsq(there, here.reshape(-1, 3).astype(np.float64), rcond=None)
    if rank < 4 or np.abs(there @ solved - here.reshape(-1, 3)).max() > 0.01:
        return None
    return Matrix([*solved.T.tolist(), (0, 0, 0, 1)])


def _unread(mesh, block):
    """Whether Studio wrote a plain box: it hadn't loaded the mesh yet."""
    if len(mesh.polygons) not in (6, 12):
        return False
    spots = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", spots)
    spots = spots.reshape(-1, 3)
    return np.abs(spots.max(0) - spots.min(0) - np.array(block["rk_size"])).max() < 0.01


def _tidy(material, clear):
    """Only what the picture says: Studio's file calls the parts nearly see-through, as the plugin shows them that way."""
    if material is None or not material.node_tree:
        return
    tree = material.node_tree
    shader = next((node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED'), None)
    if shader is None:
        return
    alpha = shader.inputs["Alpha"]
    for link in list(alpha.links):
        image = getattr(link.from_node, "image", None)
        holes = False
        if image is not None and image.size[0]:
            pixels = np.empty(len(image.pixels), dtype=np.float32)
            image.pixels.foreach_get(pixels)
            holes = image.channels == 4 and pixels[3::4].min() < 0.99
        if not holes:
            tree.links.remove(link)
    for node in list(tree.nodes):
        if node.type == 'TEX_IMAGE' and node.image is not None:
            if not any(output.is_linked for output in node.outputs):
                tree.nodes.remove(node)
            elif not node.image.packed_file:
                node.image.pack()   # so the exported files can be thrown away
    alpha.default_value = 1.0 - clear
    material.diffuse_color = (*shader.inputs["Base Color"].default_value[:3], 1.0 - clear)


@contextlib.contextmanager
def _window():
    """The importer wants a window, and a timer has none."""
    windows = bpy.context.window_manager.windows
    if bpy.context.window is None and windows:
        with bpy.context.temp_override(window=windows[0]):
            yield
    else:
        yield


def fill(path):
    """Put the meshes of an exported .obj on the blocks they belong to. -> (names put in, names Studio wrote as a box)"""
    waiting = {}
    for block in blocks():
        waiting.setdefault(block["rk_key"], []).append(block)
    layer = bpy.context.view_layer
    active, picked = layer.objects.active, [ob for ob in layer.objects if ob is not None and ob.select_get()]
    before, materials = set(bpy.data.objects), set(bpy.data.materials)
    done, unread = [], []
    try:
        with _window():
            bpy.ops.wm.obj_import(filepath=path, forward_axis='Y', up_axis='Z', use_split_groups=True)
        for piece in [ob for ob in bpy.data.objects if ob not in before and ob.type == 'MESH']:
            key = MARK.match(piece.name)
            for block in waiting.get(key.group(1), ()) if key else ():
                if _unread(piece.data, block):
                    unread.append(block["rk_part"])
                    continue
                place = _place(block)
                if place is None:
                    continue
                old, mesh = block.data, piece.data.copy()
                mesh.name = old.name
                mesh.transform(place)
                block.data = mesh
                for material in mesh.materials:
                    if material not in materials:
                        _tidy(material, float(block.get("rk_clear", 0.0)))
                done.append(block["rk_part"])
                for name in ("rk_stand_in", "rk_key", "rk_size", "rk_clear"):
                    if name in block:
                        del block[name]
                block.hide_render = False
                if block.name in layer.objects:
                    block.hide_set(False)
                if not old.users:
                    bpy.data.meshes.remove(old)
    finally:
        for piece in [ob for ob in bpy.data.objects if ob not in before]:
            mesh = piece.data if piece.type == 'MESH' else None
            bpy.data.objects.remove(piece)
            if mesh is not None and not mesh.users:
                bpy.data.meshes.remove(mesh)
        for material in [one for one in bpy.data.materials if one not in materials and not one.users]:
            bpy.data.materials.remove(material)
        layer.update()   # (until then the layer still lists the ones just removed, as None)
        for ob in layer.objects:
            if ob is not None:
                ob.select_set(ob in picked)
        layer.objects.active = active
    hud.tag_redraw()
    return done, unread


# ---------------------------------------------------------------- finding the file

def _folders():
    """Where people save: Documents, Desktop, Downloads (Windows says where they really are), and the last one picked."""
    home = os.path.expanduser("~")
    found = [os.path.join(home, name) for name in ("Documents", "Desktop", "Downloads")]
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                for name in ("Personal", "Desktop", "{374DE290-123F-4565-9164-39C4925E467B}"):
                    try:
                        found.append(os.path.expandvars(winreg.QueryValueEx(key, name)[0]))
                    except OSError:
                        pass
        except OSError:
            pass
    return [folder for folder in dict.fromkeys(map(os.path.normpath, filter(None, found + [_watch["folder"]]))) if os.path.isdir(folder)]


def _ours(path):
    """Whether an .obj has a block's name in it. (Studio writes the first one at the top.)"""
    with open(path, encoding="utf-8", errors="replace") as file:
        return bool(MARK.search(file.read(4000)))


def _whole(path):
    """Whether everything the .obj names is there: its .mtl, and the textures."""
    folder, listed = os.path.dirname(path), os.path.splitext(path)[0] + ".mtl"
    if not os.path.isfile(listed):
        return False
    with open(listed, encoding="utf-8", errors="replace") as file:
        names = {line.split(None, 1)[1].strip() for line in file if line.startswith("map_") and len(line.split(None, 1)) == 2}
    return all(os.path.isfile(os.path.join(folder, name)) for name in names)


def _look():
    """One look round the folders: a file that is ours, new, and no longer growing. -> its path, or None"""
    for folder in _folders():
        with os.scandir(folder) as entries:
            files = [entry for entry in entries if entry.name.lower().endswith(".obj") and entry.is_file()]
        for entry in files:
            about = os.stat(entry.path)
            if about.st_mtime < _watch["since"]:
                continue
            stamp, last = (about.st_size, about.st_mtime), _watch["seen"].get(entry.path)
            if last is None or last[0] != stamp:
                _watch["seen"][entry.path] = (stamp, time.time())
            elif last[1] and (_whole(entry.path) or time.time() - last[1] > SETTLE):
                _watch["seen"][entry.path] = (stamp, 0.0)   # looked at: once is enough
                if about.st_size and _ours(entry.path):
                    return entry.path
    return None


def _tick():
    if time.time() > _watch["until"]:
        return None
    try:
        path = _look()
        if path is None:
            return 0.5
        _answer(*fill(path))
        with _window():
            bpy.ops.ed.undo_push(message="Add missing parts")
    except Exception as error:   # a folder that can't be read, a broken file: say it once, and stop
        _found["problem"] = str(error).strip() or type(error).__name__
    _watch["until"] = 0.0
    return None


def _answer(done, unread):
    _found["names"] = done
    _found["problem"] = "" if done else "Studio hadn't loaded " + _named(unread) + " yet; try once more" if unread \
        else "that file has none of this rig's missing parts"


def watch():
    """Studio opens its save window: look for the file from now on."""
    _watch.update(until=time.time() + WAIT, since=time.time() - 2.0, seen={})
    _found.update(names=[], problem="")
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)
    return {"parts": len(blocks())}


def state():
    return {"waiting": time.time() < _watch["until"], "names": _found["names"], "problem": _found["problem"]}


# ---------------------------------------------------------------- by hand

class RIGKIT_OT_add_missing_parts(bpy.types.Operator, ImportHelper):
    """Put the file Studio saved (Get missing parts, in its Mastery plugin) on this rig"""
    bl_idname = "rig_kit.add_missing_parts"
    bl_label = "Add Missing Parts"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".obj"
    filter_glob: bpy.props.StringProperty(default="*.obj", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return bool(blocks())

    def execute(self, context):
        try:
            done, unread = fill(self.filepath)
        except (OSError, RuntimeError) as error:
            self.report({'ERROR'}, "Could not read that file: " + str(error).strip())
            return {'CANCELLED'}
        _answer(done, unread)
        if not done:
            self.report({'ERROR'}, _found["problem"][:1].upper() + _found["problem"][1:])
            return {'CANCELLED'}
        _watch.update(until=0.0, folder=os.path.dirname(self.filepath))
        self.report({'INFO'}, "On the rig: " + _named(done))
        return {'FINISHED'}


def build(builder):
    """The card's lines, when something is missing."""
    names = [block["rk_part"] for block in blocks()]
    if not names:
        return
    builder.block("Missing parts", 230.0)
    builder.text(_named(names) + ". Press Get missing parts in Studio's Mastery plugin, and save.")
    builder.buttons([("rbx:missing", "Pick the saved .obj", ("op", "rig_kit.add_missing_parts", {}), {})])


def register():
    bpy.utils.register_class(RIGKIT_OT_add_missing_parts)


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    bpy.utils.unregister_class(RIGKIT_OT_add_missing_parts)
