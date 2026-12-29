"""Mastery: the meshes and images of a rig that Roblox won't hand to Blender, read by Studio instead.

Blender asks Roblox without an account, and Roblox refuses most newer uploads that way, your own too. Studio is signed
in, so it can open what is yours or shared with you. What it opens is put where a download would have been, so the
importer builds the rig from it like from any other (skin weights, texture coordinates, clothing).
Studio's side: studio_plugin/src/RigSend.lua.
"""
import struct
import zlib

from . import filemesh, textures

MAGIC = b"MPC1"
_left = {}         # the pictures Blender hasn't in full, {asset: whether it has Roblox's small public one}: until the rig comes
MOST = 4_000_000   # corners or faces of one mesh, pixels a side of 16384: more is not a mesh or an image of Roblox's


def _refs(meta):
    """(mesh ids, image ids) a parsed .rbxm needs from Roblox"""
    from ..operators.import_ops import _part_asset_refs

    parts = meta.get("partAux") or []
    meshes, images = _part_asset_refs(parts, own_only=True)
    for entry in parts:
        for wrap in (entry.get("wrap_layer"), entry.get("wrap_target")):
            meshes += [ref for ref in ((wrap or {}).get("reference_mesh_id"), (wrap or {}).get("cage_mesh_id")) if ref]
    images += [ref for ref in (meta.get("shirt_template"), meta.get("pants_template")) if ref]
    return meshes, images


def _once(refs, had):
    """One of each asset that comes from Roblox and isn't there yet."""
    found = {}
    for ref in refs:
        if filemesh.extract_asset_id(ref) is not None and not had(ref):
            found.setdefault(filemesh._filemesh_asset_key(ref), str(ref))
    return list(found.values())


def missing(data):
    """What Roblox won't give Blender of a rig (its .rbxm bytes). What it does give is kept for the import that follows.
    -> {"meshes": [ids], "images": [ids], "small": [those of the images it has Roblox's small public picture of]}"""
    from ..core.rbxm import parse_rbxm

    filemesh.release_import_cache()   # a refusal of an earlier try, or a rig that never followed
    textures.release_import_byte_cache()
    meshes, images = _refs(parse_rbxm(data))
    if filemesh._is_online_access_allowed():
        filemesh.prefetch_filemeshes(meshes, allow_local_paths=False)
        textures.prefetch_texture_bytes(images)
    images = _once(images, lambda ref: textures._texture_asset_key(ref) in textures._IMAGE_BYTES_CACHE
                   and textures._texture_asset_key(ref) not in textures._THUMBNAILS)
    _left.clear()
    _left.update((textures._texture_asset_key(ref), textures._texture_asset_key(ref) in textures._THUMBNAILS) for ref in images)
    return {
        "meshes": _once(meshes, lambda ref: filemesh._filemesh_asset_key(ref) in filemesh._FILEMESH_CACHE),
        "images": images,
        "small": [ref for ref in images if _left[textures._texture_asset_key(ref)]],
    }


def pictures_left():
    """What nobody handed over in full, asked once a rig. -> {"small": how many are the small public picture, "none": how many aren't there}"""
    small = sum(_left.values())
    found = {"small": small, "none": len(_left) - small}
    _left.clear()
    return found


def _read_mesh(data):
    """RigSend.lua's bytes as the dict the FileMesh reader makes."""
    import numpy as np

    corners, count, bones = struct.unpack_from("<III", data, 4)
    if not 0 < corners <= MOST or not 0 < count <= MOST or bones > 1024:
        raise ValueError("not a mesh")
    at = 16

    def rows(kind, width, many):
        nonlocal at
        found = np.frombuffer(data, kind, many * width, at).reshape(many, width)
        at += found.nbytes
        return found

    positions, normals, uvs = rows("<f4", 3, corners), rows("<f4", 3, corners), rows("<f4", 2, corners)
    colours, faces = rows("u1", 4, corners), rows("<u4", 3, count)
    if faces.max() >= corners or not np.isfinite(positions).all():
        raise ValueError("not a mesh")
    skin = [{} for _ in range(corners)]
    skeleton = []
    if bones:
        which, much = rows("<u2", 4, corners), rows("<f4", 4, corners)
        for _ in range(bones):
            length, parent = struct.unpack_from("<Hh", data, at)
            name = data[at + 4:at + 4 + length].decode("utf-8", "replace")
            at += 4 + length
            frame = struct.unpack_from("<12f", data, at)
            at += 48
            skeleton.append({"name": name, "resolved_name": name, "parent_index": parent if parent >= 0 else 0xFFFF,
                             "translation": frame[:3], "rotation": frame[3:]})
        for index, (some, weights) in enumerate(zip(which.tolist(), much.tolist())):
            total = sum(weights)
            for bone, weight in zip(some, weights):
                if weight > 0 and bone < bones:
                    name = skeleton[bone]["name"]
                    skin[index][name] = skin[index].get(name, 0.0) + weight / total
    return {
        "version": "Studio", "num_vertices": corners, "faces": [tuple(face) for face in faces.tolist()],
        "positions": [tuple(row) for row in positions.tolist()], "normals": [tuple(row) for row in normals.tolist()],
        "uvs": [tuple(row) for row in uvs.tolist()], "colors": [tuple(row) for row in (colours / 255.0).tolist()],
        "color_bytes": [tuple(row) for row in colours.tolist()],
        "tangents": [], "tangent_bytes": [], "tangent_signs": [], "tangent_sign_bytes": [],
        "vertex_weights": skin, "bones": skeleton, "bone_names": [bone["name"] for bone in skeleton],
        "has_skinning": bool(bones), "lod_type": None, "num_high_quality_lods": 0, "lod_offsets": [],
        **filemesh._empty_facs_metadata(),
    }


def _png(data):
    """RigSend.lua's pixels (4 bytes each) as a .png, which is what a download would be."""
    width, height = struct.unpack_from("<II", data, 4)
    if not 0 < width <= 16384 or not 0 < height <= 16384 or len(data) != 12 + width * height * 4:
        raise ValueError("not an image")
    lines = b"".join(b"\0" + data[12 + y * width * 4:12 + (y + 1) * width * 4] for y in range(height))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(lines, 1)) + chunk(b"IEND", b""))


def take(kind, ref, data):
    """Keep a mesh or an image Studio read, for the import that follows."""
    if data[:4] != MAGIC or len(data) < 16:
        raise ValueError("not something Mastery's Studio plugin made")
    key = filemesh._filemesh_asset_key(ref)
    if kind == "mesh":
        filemesh._FILEMESH_CACHE[key] = _read_mesh(data)
        for name in (key, ref):
            filemesh._FILEMESH_PREFETCH_FAILURES.pop(name, None)
    elif kind == "image":
        image = _png(data)
        for name in (key, ref):
            textures._IMAGE_BYTES_CACHE[name] = image
            textures._IMAGE_CACHE.pop(name, None)   # the small picture an earlier rig got instead
            textures._IMAGE_PREFETCH_FAILURES.pop(name, None)
            textures._PREFETCH_FAILED_REFS.discard(name)
        textures._THUMBNAILS.discard(key)
        _left.pop(key, None)
        textures._PART_MATERIAL_CACHE.clear()       # and the materials made with it
    else:
        raise ValueError("mesh or image")
