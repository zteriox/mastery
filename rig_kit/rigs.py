# SPDX-License-Identifier: GPL-3.0-or-later
"""Rig presets, the Library's Rigs page: save a rig as it is built, and add it to any scene with one click.

A preset is <name>.blend (one collection: the rig, all that belongs to it, its widgets in a hidden collection, textures
packed) and <name>.png (the picture on the card). The .blend alone is enough: one from someone else goes in the folder.
Saving writes a raw copy of the rig and hands it to a second Blender without a window (rigs_make.py), which takes the
animation off and the picture; the open file is only read.
Adding appends the collection at the 3D cursor; the rig is in FK or IK, as it was saved for, and the Rig tool switches it.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

import bpy
from mathutils import Matrix, Vector

from . import controls, hud, older, pivot
from .controls import rig_of

KEEP_OUT = {'CAMERA', 'LIGHT', 'SPEAKER', 'LIGHT_PROBE'}
_rigs = {"list": None, "offset": 0, "pick": "", "said": ("", "dim")}
_jobs = []   # presets being made


def folder():
    from . import library
    return library.folder("rigs")


def rigs(again=False):
    if _rigs["list"] is None or again:
        root = folder()
        found = [{"path": os.path.join(root, file_name), "name": file_name[:-6], "when": os.path.getmtime(os.path.join(root, file_name))}
               for file_name in os.listdir(root) if file_name.lower().endswith(".blend")]
        _rigs["list"] = sorted(found, key=lambda rig: -rig["when"])
        hud.forget_pictures()
    return _rigs["list"]


def picked():
    return next((rig for rig in rigs() if rig["path"] == _rigs["pick"]), None)


def _picture(path):
    return os.path.splitext(path)[0] + ".png"


def _free(name, but=""):
    """A path in the folder for this name that isn't taken."""
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")[:60] or "Rig"
    path, number = os.path.join(folder(), safe + ".blend"), 2
    while os.path.exists(path) and path.lower() != but.lower() or any(job["path"] == path for job in _jobs):
        path, number = os.path.join(folder(), "%s %d.blend" % (safe, number)), number + 1
    return path


# ---------------------------------------------------------------- what belongs to a rig

def lead_of(obj):
    """The armature you pose: the one given, or the one it copies."""
    seen = [obj]
    while True:
        poser = controls.posed_by(obj)
        if poser == obj:   # through bones of its own that follow another rig?
            poser = next((other for other, held in _needs(obj).items() if not held and other.type == 'ARMATURE' and other != obj
                       and controls.kind_of(other) != "Custom"), None)
        if poser is None or poser in seen:
            return obj
        seen.append(poser)
        obj = poser


def _needs(obj):
    """What an object can't do without: {object: whether only the Parent tool ties them}"""
    needed = {obj.parent: False} if obj.parent is not None else {}
    for owner in (obj, *(obj.pose.bones if obj.type == 'ARMATURE' else ())):
        for constraint in owner.constraints:
            for target_holder in (constraint.targets if constraint.type == 'ARMATURE' else (constraint,)):
                target = getattr(target_holder, "target", None)
                if isinstance(target, bpy.types.Object):
                    needed[target] = needed.get(target, True) and constraint.name.startswith("DP_")
    for modifier in obj.modifiers:
        for prop in modifier.bl_rna.properties:
            target = getattr(modifier, prop.identifier, None) if prop.type == 'POINTER' else None
            if isinstance(target, bpy.types.Object):
                needed[target] = False
    return needed


def members(obj, scene, weapons=False):
    """The rig and everything that belongs to it: its meshes, the armatures it copies or that copy it, hair, capes, and
    with weapons what it holds. Someone else's character that it only holds on to (the Parent tool) stays out."""
    needs = {member: _needs(member) for member in scene.objects if member.type not in KEEP_OUT and not member.get("rigkit_reference")
             and not member.get("rigkit_blocky")}

    def character(member):
        return member.type == 'ARMATURE' and controls.kind_of(member) != "Custom"
    out, todo = {obj}, [obj]
    while todo:
        member = todo.pop()
        near = [*(needs.get(member) or _needs(member)).items(), *((other, ties[member]) for other, ties in needs.items() if member in ties)]
        for neighbour, held in near:
            if neighbour not in out and neighbour.type not in KEEP_OUT and not (held and character(neighbour) and character(member)):
                out.add(neighbour)
                todo.append(neighbour)
    return out if weapons else out - _held(out, {member: needs.get(member) or _needs(member) for member in out}, character)


def _held(group, needs, character):
    """What is in its hands: on a weapon bone, or put there with the Parent tool, and all that hangs on that."""
    def on_weapon_bone(member):
        ties = [(member.parent, member.parent_bone)] if member.parent_type == 'BONE' else []
        for owner in (member, *(member.pose.bones if member.type == 'ARMATURE' else ())):
            ties += [(constraint.target, constraint.subtarget) for constraint in owner.constraints if getattr(constraint, "target", None) not in (None, member) and getattr(constraint, "subtarget", "")]
        return any(armature.type == 'ARMATURE' and character(armature) and bone_name in armature.pose.bones and controls.is_weapon_bone(armature.pose.bones[bone_name])
                   for armature, bone_name in ties if armature is not None)

    def ties(member):
        return [(other, only_parent_tool) for other, only_parent_tool in needs[member].items() if other in group and other != member]
    held = {member for member in group if not character(member) and (on_weapon_bone(member) or ties(member) and all(dp for _, dp in ties(member)))}
    while True:
        more = {member for member in group - held if not character(member) and ties(member) and all(other in held for other, _ in ties(member))}
        if not more:
            return held
        held |= more


# ---------------------------------------------------------------- saving

def _look(obj):
    """For the picture: which way the rig looks, the middle of its body, and how much to show (0: all of it).
    A body fills the picture, whatever sword it holds."""
    torso = next((torso for torso in ("Torso", "UpperTorso") if torso in obj.data.bones), None)
    if torso is None:
        return {"front": [0, -1, 0], "middle": [0, 0, 0], "room": 0}
    middle, _, front = controls.part_frame(obj, torso)
    return {"front": list(obj.matrix_world.to_3x3() @ front), "middle": list(obj.matrix_world @ middle),
            "room": 6.6 * controls.stud(obj) * max(obj.matrix_world.to_scale())}


def save(obj, name, context, weapons=False, mode='FK'):
    """Start making a preset that opens in mode. -> the job, for finish() once its process is done"""
    obj = lead_of(obj)
    group = members(obj, context.scene, weapons)
    linked = next((member for member in group if member.library is not None or member.override_library is not None), None)
    if linked is not None:
        raise RuntimeError("%s is linked from another file. Make it local first" % linked.name)
    if context.mode.startswith('EDIT'):
        bpy.ops.object.mode_set(mode='OBJECT')   # what is being edited only counts once you leave Edit Mode
    path = _free(name)
    title = os.path.basename(path)[:-6]
    tmp = tempfile.mkdtemp(prefix="mastery_rig_")
    raw, job, out, png = (os.path.join(tmp, file) for file in ("raw.blend", "job.json", "rig.blend", "rig.png"))
    try:
        bpy.data.libraries.write(raw, group, path_remap='ABSOLUTE', fake_user=False)
        with open(job, "w", encoding="utf-8") as file:
            json.dump({"name": title, "main": obj.name, "kind": controls.kind_of(obj), "mode": mode, **_look(obj),
                       "objects": [member.name for member in group], "hidden": [member.name for member in group if obj.visible_get() and not member.visible_get()]}, file)
        with open(os.path.join(tmp, "log.txt"), "w", encoding="utf-8") as log:
            proc = subprocess.Popen(
                [bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "1", "--python",
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "rigs_make.py"), "--", raw, job, out, png],
                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    _jobs.append({"proc": proc, "tmp": tmp, "path": path, "name": title, "start": time.time()})
    return _jobs[-1]


def finish(job):
    """Put a finished preset in the folder. -> what rigs_make.py says about it"""
    _jobs.remove(job)
    tmp = job["tmp"]
    try:
        with open(os.path.join(tmp, "log.txt"), encoding="utf-8", errors="replace") as file:
            text = file.read()
        line = next((each_line for each_line in text.splitlines() if each_line.startswith("MADE ")), None)
        if job["proc"].returncode or line is None:
            print("Mastery: saving %s failed:\n%s" % (job["name"], text[-3000:]))
            raise RuntimeError("Couldn't save %s. Blender's console says why" % job["name"])
        shutil.move(os.path.join(tmp, "rig.blend"), job["path"])
        if os.path.exists(os.path.join(tmp, "rig.png")):
            shutil.move(os.path.join(tmp, "rig.png"), _picture(job["path"]))
        return json.loads(line[5:])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _wait():
    """A timer, while presets are being made."""
    for job in list(_jobs):
        if job["proc"].poll() is None:
            if time.time() - job["start"] < 300:
                continue
            job["proc"].kill()
            job["proc"].wait()
        try:
            gone = finish(job)["missing"]
            rigs(again=True)
            _rigs["pick"], _rigs["offset"] = job["path"], 0
            _rigs["said"] = ("Saved " + job["name"], "dim") if not gone else \
                ("Saved, but %d textures weren't found, like %s" % (len(gone), gone[0]), "warn")
        except (RuntimeError, OSError) as error:
            _rigs["said"] = (str(error), "bad")
        hud.tag_redraw()
    return 0.2 if _jobs else None


# ---------------------------------------------------------------- adding

def _share_widgets(new):
    """Mastery's own shapes are one set for the whole file: use the ones that are there already."""
    for widget in [widget for widget in new if widget.name.startswith("WGT-RigKit-")]:
        first = bpy.data.objects.get(re.sub(r"\.\d{3,}$", "", widget.name))
        if first is None or first == widget:
            widget.use_fake_user = True
            continue
        mesh = widget.data
        widget.user_remap(first)
        bpy.data.objects.remove(widget)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _share_images(new):
    """A second copy of a rig uses the textures of the first."""
    def key(image):
        return (image.packed_file.size, hashlib.md5(image.packed_file.data).digest(), image.colorspace_settings.name, image.alpha_mode)
    new = [image for image in new if image.packed_file is not None and image.source == 'FILE']
    sizes = {image.packed_file.size for image in new}
    there = {key(image): image for image in bpy.data.images if image not in new and image.source == 'FILE'
             and image.packed_file is not None and image.packed_file.size in sizes}
    for image in new:
        first = there.get(key(image))
        if first is not None:
            image.user_remap(first)
            bpy.data.images.remove(image)


def _layer(layer, collection):
    if layer.collection == collection:
        return layer
    return next((found for found in (_layer(child, collection) for child in layer.children) if found is not None), None)


def _move(objs, lead, to):
    """Carry the rig to a place as one piece."""
    def where():
        bpy.context.view_layer.update()
        to_lead = lead.matrix_world.inverted()
        return {member: to_lead @ member.matrix_world for member in objs}
    was, shift = where(), Matrix.Translation(to - lead.matrix_world.translation)
    before = {member: member.matrix_basis.copy() for member in objs if member.parent is None}
    for member in before:
        member.matrix_basis = shift @ member.matrix_basis
    now = where()
    for member, basis in before.items():   # one that a constraint carries along already would go twice as far
        if member != lead and (now[member].translation - was[member].translation).length > 1e-3:
            member.matrix_basis = basis
    for member in objs:
        for pose_bone in member.pose.bones if member.type == 'ARMATURE' else ():
            constraint = pose_bone.constraints.get("RK-Floor")
            if constraint is not None:
                constraint.min_z += shift.translation.z
    bpy.context.view_layer.update()


def add(path, context):
    """Append a preset at the 3D cursor. -> (the armature you pose, what went wrong with its FK or "")"""
    cursor = pivot.own_cursor(context.scene)
    had = {kind: set(getattr(bpy.data, kind)) for kind in ("objects", "images", "scenes")}

    def new(kind):
        return set(getattr(bpy.data, kind)) - had[kind]
    with bpy.data.libraries.load(path, link=False) as (source, target):
        target.collections = list(source.collections)
    if bpy.app.version >= (5, 0, 0):
        older.move_hiders()
    collections = [each for each in target.collections if each is not None]
    collection = next((each for each in collections if "rigkit_rig" in each), None)
    lead = collection.get("rigkit_main") if collection is not None else None
    for scene in new("scenes"):
        bpy.data.scenes.remove(scene)
    if lead is None or lead.type != 'ARMATURE':
        for each in collections:
            bpy.data.collections.remove(each)
        for member in new("objects"):
            bpy.data.objects.remove(member)
        raise RuntimeError("That file isn't a rig preset. Make them with Save this rig")
    _share_widgets(new("objects"))
    _share_images(new("images"))
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    context.scene.collection.children.link(collection)
    for child in collection.children:
        _layer(context.view_layer.layer_collection, child).exclude = True
    for member in context.selected_objects:
        member.select_set(False)
    objs = list(collection.objects)
    for member in objs:
        if member.get("rigkit_hidden"):
            del member["rigkit_hidden"]
            if member != lead:
                member.hide_set(True)
    _move(objs, lead, cursor)
    del collection["rigkit_main"]
    controls.set_mode(lead, 'POSE')
    return lead, start(lead)


def start(obj, mode=None):
    """On FK or IK, with the switch ready. -> what went wrong, or "". rigs_make.py does it, with the mode, when a preset
    is made; add() only for a preset that has no controls yet."""
    if mode is None and (controls.has_controls(obj) or controls.own_controls(obj)):
        return ""
    try:
        if controls.has_controls(obj):
            pass
        elif controls.own_switches(obj):
            controls.use_own_switches(obj)
        elif controls.own_ik_legs(obj) is not None:
            controls.take_legs(obj)
        elif controls.posed_by(obj) is None and controls.kind_of(obj) != "Custom" and not controls.own_controls(obj):
            controls.build(obj)
        if controls.has_controls(obj) or controls.own_controls(obj):
            controls.set_rig_mode(obj, mode or 'FK', True)
    except RuntimeError as error:
        return str(error)
    return ""


# ---------------------------------------------------------------- operators

class RIGKIT_OT_rig_save(bpy.types.Operator):
    """Save this rig with its handles, meshes and textures, without its weapon, to add it to any scene. Its animation isn't saved"""
    bl_idname = "rig_kit.rig_save"
    bl_label = "Save Rig"

    name: bpy.props.StringProperty(name="Name", options={'SKIP_SAVE'})
    weapons: bpy.props.BoolProperty(name="With its weapon", default=False, options={'SKIP_SAVE'},
                                    description="Save what it holds too")
    mode: bpy.props.EnumProperty(name="Starts in", items=[(k, v, "") for k, v in controls.MODES], default='FK', options={'SKIP_SAVE'},
                                 description="How it is when you add it; the Rig tool switches it any time")

    @classmethod
    def poll(cls, context):
        return rig_of(context) is not None

    def invoke(self, context, event):
        self.name = self.name or lead_of(rig_of(context)).name.strip("_")
        return older.ask(context, self, width=300)

    def draw(self, context):
        lead = lead_of(rig_of(context))
        group = members(lead, context.scene, self.weapons)
        meshes, more = sum(member.type == 'MESH' for member in group), sum(member.type == 'ARMATURE' for member in group) - 1
        self.layout.prop(self, "name")
        if controls.kind_of(lead) != "Custom":
            self.layout.row().prop(self, "mode", expand=True)
        self.layout.prop(self, "weapons")
        self.layout.label(text="%s, %d mesh%s%s" % (lead.name, meshes, "" if meshes == 1 else "es",
                                                   ", %d more armature%s" % (more, "" if more == 1 else "s") if more else ""))

    def execute(self, context):
        try:
            save(rig_of(context), self.name, context, self.weapons, self.mode)
        except (RuntimeError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        _rigs["said"] = ("", "dim")
        if not bpy.app.timers.is_registered(_wait):
            bpy.app.timers.register(_wait, first_interval=0.2)
        return {'FINISHED'}


class RIGKIT_OT_rig_add(bpy.types.Operator):
    """Put a copy of the chosen rig at the 3D cursor, ready to pose"""
    bl_idname = "rig_kit.rig_add"
    bl_label = "Add Rig"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return picked() is not None

    def execute(self, context):
        try:
            obj, wrong = add(picked()["path"], context)
        except (RuntimeError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'WARNING' if wrong else 'INFO'}, "Added %s%s" % (obj.name, ". " + wrong if wrong else ""))
        return {'FINISHED'}


class RIGKIT_OT_rig_rename(bpy.types.Operator):
    """Give the chosen preset another name"""
    bl_idname = "rig_kit.rig_rename"
    bl_label = "Rename Preset"

    name: bpy.props.StringProperty(name="Name", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return picked() is not None

    def invoke(self, context, event):
        self.name = picked()["name"]
        return older.ask(context, self, width=280)

    def execute(self, context):
        old_path = picked()["path"]
        new_path = _free(self.name, but=old_path)
        try:
            if new_path != old_path:
                os.rename(old_path, new_path)
                if os.path.exists(_picture(old_path)):
                    os.replace(_picture(old_path), _picture(new_path))
        except OSError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        rigs(again=True)
        _rigs["pick"] = new_path
        return {'FINISHED'}


class RIGKIT_OT_rig_delete(bpy.types.Operator):
    """Delete the chosen preset's files. Rigs already in a scene stay"""
    bl_idname = "rig_kit.rig_delete"
    bl_label = "Delete Preset"

    @classmethod
    def poll(cls, context):
        return picked() is not None

    def invoke(self, context, event):
        return older.ask(context, self, event, title="Delete " + picked()["name"] + "?",
                                                     message="The preset is removed for good.", confirm_text="Delete")

    def execute(self, context):
        path = picked()["path"]
        try:
            os.remove(path)
            if os.path.exists(_picture(path)):
                os.remove(_picture(path))
        except OSError as error:
            self.report({'ERROR'}, str(error))
        _rigs["said"] = ("", "dim")
        rigs(again=True)
        return {'FINISHED'}


# ---------------------------------------------------------------- the Library's page

def _scroll(step):
    _rigs["offset"] = max(0, _rigs["offset"] + step)


def _pick(path):
    return lambda: _rigs.update(pick=path, said=("", "dim"))


def build_page(builder, context):
    items, rig, disabled = rigs(), picked(), {"disabled": True}
    rows = [{"text": i["name"], "on": i["path"] == _rigs["pick"], "pick": _pick(i["path"])} for i in items]
    builder.listing("Rigs · %d" % len(items), "rigs", rows, 170.0, _rigs["offset"], _scroll,
              empty="Saved rigs show up here, ready to add to any scene.")
    if rig is not None:
        builder.block("Preview", 130.0)
        builder.picture(_picture(rig["path"]), empty="No picture")
    have = {} if rig is not None else disabled
    builder.block("This preset", 190.0)
    builder.buttons([("rigs:add", "Add to scene", ("op", "rig_kit.rig_add", {}), {"style": "primary"} if rig is not None else disabled)])
    builder.buttons([("rigs:rename", "Rename", ("op", "rig_kit.rig_rename", {}), have),
               ("rigs:delete", "Delete", ("op", "rig_kit.rig_delete", {}), have)], cols=2)
    builder.block("Your rigs", 190.0)
    can_save = RIGKIT_OT_rig_save.poll(context) and not _jobs
    builder.buttons([("rigs:save", "Saving…" if _jobs else "Save this rig", ("op", "rig_kit.rig_save", {}),
                ({} if rig is not None else {"style": "primary"}) if can_save else disabled)])
    builder.buttons([("rigs:folder", "Folder", ("op", "rig_kit.library_folder", {"kind": "rigs"}), {}),
               ("rigs:refresh", "Refresh", lambda: rigs(again=True), {})], cols=2)
    builder.note(*_rigs["said"])


CLASSES = (RIGKIT_OT_rig_save, RIGKIT_OT_rig_add, RIGKIT_OT_rig_rename, RIGKIT_OT_rig_delete)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    if bpy.app.timers.is_registered(_wait):
        bpy.app.timers.unregister(_wait)
    for job in _jobs:
        job["proc"].kill()
        job["proc"].wait()
        shutil.rmtree(job["tmp"], ignore_errors=True)
    _jobs.clear()
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
