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

from . import controls, hud, pivot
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
        out = [{"path": os.path.join(root, f), "name": f[:-6], "when": os.path.getmtime(os.path.join(root, f))}
               for f in os.listdir(root) if f.lower().endswith(".blend")]
        _rigs["list"] = sorted(out, key=lambda r: -r["when"])
        hud.forget_pictures()
    return _rigs["list"]


def picked():
    return next((r for r in rigs() if r["path"] == _rigs["pick"]), None)


def _picture(path):
    return os.path.splitext(path)[0] + ".png"


def _free(name, but=""):
    """A path in the folder for this name that isn't taken."""
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")[:60] or "Rig"
    path, i = os.path.join(folder(), safe + ".blend"), 2
    while os.path.exists(path) and path.lower() != but.lower() or any(j["path"] == path for j in _jobs):
        path, i = os.path.join(folder(), "%s %d.blend" % (safe, i)), i + 1
    return path


# ---------------------------------------------------------------- what belongs to a rig

def lead_of(obj):
    """The armature you pose: the one given, or the one it copies."""
    seen = [obj]
    while True:
        by = controls.posed_by(obj)
        if by == obj:   # through bones of its own that follow another rig?
            by = next((o for o, held in _needs(obj).items() if not held and o.type == 'ARMATURE' and o != obj
                       and controls.kind_of(o) != "Custom"), None)
        if by is None or by in seen:
            return obj
        seen.append(by)
        obj = by


def _needs(o):
    """What an object can't do without: {object: whether only the Parent tool ties them}"""
    out = {o.parent: False} if o.parent is not None else {}
    for owner in (o, *(o.pose.bones if o.type == 'ARMATURE' else ())):
        for c in owner.constraints:
            for t in (c.targets if c.type == 'ARMATURE' else (c,)):
                ob = getattr(t, "target", None)
                if isinstance(ob, bpy.types.Object):
                    out[ob] = out.get(ob, True) and c.name.startswith("DP_")
    for m in o.modifiers:
        for p in m.bl_rna.properties:
            ob = getattr(m, p.identifier, None) if p.type == 'POINTER' else None
            if isinstance(ob, bpy.types.Object):
                out[ob] = False
    return out


def members(obj, scene, weapons=False):
    """The rig and everything that belongs to it: its meshes, the armatures it copies or that copy it, hair, capes, and
    with weapons what it holds. Someone else's character that it only holds on to (the Parent tool) stays out."""
    needs = {o: _needs(o) for o in scene.objects if o.type not in KEEP_OUT and not o.get("rigkit_reference")}

    def character(o):
        return o.type == 'ARMATURE' and controls.kind_of(o) != "Custom"
    out, todo = {obj}, [obj]
    while todo:
        o = todo.pop()
        near = [*(needs.get(o) or _needs(o)).items(), *((p, ties[o]) for p, ties in needs.items() if o in ties)]
        for n, held in near:
            if n not in out and n.type not in KEEP_OUT and not (held and character(n) and character(o)):
                out.add(n)
                todo.append(n)
    return out if weapons else out - _held(out, {o: needs.get(o) or _needs(o) for o in out}, character)


def _held(group, needs, character):
    """What is in its hands: on a weapon bone, or put there with the Parent tool, and all that hangs on that."""
    def on_weapon_bone(o):
        ties = [(o.parent, o.parent_bone)] if o.parent_type == 'BONE' else []
        for owner in (o, *(o.pose.bones if o.type == 'ARMATURE' else ())):
            ties += [(c.target, c.subtarget) for c in owner.constraints if getattr(c, "target", None) not in (None, o) and getattr(c, "subtarget", "")]
        return any(a.type == 'ARMATURE' and character(a) and b in a.pose.bones and controls.is_weapon_bone(a.pose.bones[b])
                   for a, b in ties if a is not None)

    def ties(o):
        return [(n, dp) for n, dp in needs[o].items() if n in group and n != o]
    out = {o for o in group if not character(o) and (on_weapon_bone(o) or ties(o) and all(dp for _, dp in ties(o)))}
    while True:
        more = {o for o in group - out if not character(o) and ties(o) and all(n in out for n, _ in ties(o))}
        if not more:
            return out
        out |= more


# ---------------------------------------------------------------- saving

def _look(obj):
    """For the picture: which way the rig looks, the middle of its body, and how much to show (0: all of it).
    A body fills the picture, whatever sword it holds."""
    n = next((n for n in ("Torso", "UpperTorso") if n in obj.data.bones), None)
    if n is None:
        return {"front": [0, -1, 0], "middle": [0, 0, 0], "room": 0}
    mid, _, front = controls.part_frame(obj, n)
    return {"front": list(obj.matrix_world.to_3x3() @ front), "middle": list(obj.matrix_world @ mid),
            "room": 6.6 * controls.stud(obj) * max(obj.matrix_world.to_scale())}


def save(obj, name, context, weapons=False, mode='FK'):
    """Start making a preset that opens in mode. -> the job, for finish() once its process is done"""
    obj = lead_of(obj)
    group = members(obj, context.scene, weapons)
    linked = next((o for o in group if o.library is not None or o.override_library is not None), None)
    if linked is not None:
        raise RuntimeError("%s is linked from another file. Make it local first" % linked.name)
    if context.mode.startswith('EDIT'):
        bpy.ops.object.mode_set(mode='OBJECT')   # what is being edited only counts once you leave Edit Mode
    path = _free(name)
    title = os.path.basename(path)[:-6]
    tmp = tempfile.mkdtemp(prefix="mastery_rig_")
    raw, job, out, png = (os.path.join(tmp, f) for f in ("raw.blend", "job.json", "rig.blend", "rig.png"))
    try:
        bpy.data.libraries.write(raw, group, path_remap='ABSOLUTE', fake_user=False)
        with open(job, "w", encoding="utf-8") as f:
            json.dump({"name": title, "main": obj.name, "kind": controls.kind_of(obj), "mode": mode, **_look(obj),
                       "objects": [o.name for o in group], "hidden": [o.name for o in group if obj.visible_get() and not o.visible_get()]}, f)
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
        with open(os.path.join(tmp, "log.txt"), encoding="utf-8", errors="replace") as f:
            text = f.read()
        line = next((l for l in text.splitlines() if l.startswith("MADE ")), None)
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
        except (RuntimeError, OSError) as e:
            _rigs["said"] = (str(e), "bad")
        hud.tag_redraw()
    return 0.2 if _jobs else None


# ---------------------------------------------------------------- adding

def _share_widgets(new):
    """Mastery's own shapes are one set for the whole file: use the ones that are there already."""
    for o in [o for o in new if o.name.startswith("WGT-RigKit-")]:
        first = bpy.data.objects.get(re.sub(r"\.\d{3,}$", "", o.name))
        if first is None or first == o:
            o.use_fake_user = True
            continue
        me = o.data
        o.user_remap(first)
        bpy.data.objects.remove(o)
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)


def _share_images(new):
    """A second copy of a rig uses the textures of the first."""
    def key(img):
        return (img.packed_file.size, hashlib.md5(img.packed_file.data).digest(), img.colorspace_settings.name, img.alpha_mode)
    new = [img for img in new if img.packed_file is not None and img.source == 'FILE']
    sizes = {img.packed_file.size for img in new}
    there = {key(img): img for img in bpy.data.images if img not in new and img.source == 'FILE'
             and img.packed_file is not None and img.packed_file.size in sizes}
    for img in new:
        first = there.get(key(img))
        if first is not None:
            img.user_remap(first)
            bpy.data.images.remove(img)


def _layer(layer, col):
    if layer.collection == col:
        return layer
    return next((f for f in (_layer(c, col) for c in layer.children) if f is not None), None)


def _move(objs, lead, to):
    """Carry the rig to a place as one piece."""
    def where():
        bpy.context.view_layer.update()
        inv = lead.matrix_world.inverted()
        return {o: inv @ o.matrix_world for o in objs}
    was, shift = where(), Matrix.Translation(to - lead.matrix_world.translation)
    before = {o: o.matrix_basis.copy() for o in objs if o.parent is None}
    for o in before:
        o.matrix_basis = shift @ o.matrix_basis
    now = where()
    for o, m in before.items():   # one that a constraint carries along already would go twice as far
        if o != lead and (now[o].translation - was[o].translation).length > 1e-3:
            o.matrix_basis = m
    for o in objs:
        for pb in o.pose.bones if o.type == 'ARMATURE' else ():
            c = pb.constraints.get("RK-Floor")
            if c is not None:
                c.min_z += shift.translation.z
    bpy.context.view_layer.update()


def add(path, context):
    """Append a preset at the 3D cursor. -> (the armature you pose, what went wrong with its FK or "")"""
    at = pivot.own_cursor(context.scene)
    had = {k: set(getattr(bpy.data, k)) for k in ("objects", "images", "scenes")}

    def new(kind):
        return set(getattr(bpy.data, kind)) - had[kind]
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.collections = list(src.collections)
    cols = [c for c in dst.collections if c is not None]
    col = next((c for c in cols if "rigkit_rig" in c), None)
    lead = col.get("rigkit_main") if col is not None else None
    for s in new("scenes"):
        bpy.data.scenes.remove(s)
    if lead is None or lead.type != 'ARMATURE':
        for c in cols:
            bpy.data.collections.remove(c)
        for o in new("objects"):
            bpy.data.objects.remove(o)
        raise RuntimeError("That file isn't a rig preset. Make them with Save this rig")
    _share_widgets(new("objects"))
    _share_images(new("images"))
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    context.scene.collection.children.link(col)
    for sub in col.children:
        _layer(context.view_layer.layer_collection, sub).exclude = True
    for o in context.selected_objects:
        o.select_set(False)
    objs = list(col.objects)
    for o in objs:
        if o.get("rigkit_hidden"):
            del o["rigkit_hidden"]
            if o != lead:
                o.hide_set(True)
    _move(objs, lead, at)
    del col["rigkit_main"]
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
    except RuntimeError as e:
        return str(e)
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
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        lead = lead_of(rig_of(context))
        group = members(lead, context.scene, self.weapons)
        meshes, more = sum(o.type == 'MESH' for o in group), sum(o.type == 'ARMATURE' for o in group) - 1
        self.layout.prop(self, "name")
        if controls.kind_of(lead) != "Custom":
            self.layout.row().prop(self, "mode", expand=True)
        self.layout.prop(self, "weapons")
        self.layout.label(text="%s, %d mesh%s%s" % (lead.name, meshes, "" if meshes == 1 else "es",
                                                   ", %d more armature%s" % (more, "" if more == 1 else "s") if more else ""))

    def execute(self, context):
        try:
            save(rig_of(context), self.name, context, self.weapons, self.mode)
        except (RuntimeError, OSError) as e:
            self.report({'ERROR'}, str(e))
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
        except (RuntimeError, OSError) as e:
            self.report({'ERROR'}, str(e))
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
        return context.window_manager.invoke_props_dialog(self, width=280)

    def execute(self, context):
        old = picked()["path"]
        new = _free(self.name, but=old)
        try:
            if new != old:
                os.rename(old, new)
                if os.path.exists(_picture(old)):
                    os.replace(_picture(old), _picture(new))
        except OSError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        rigs(again=True)
        _rigs["pick"] = new
        return {'FINISHED'}


class RIGKIT_OT_rig_delete(bpy.types.Operator):
    """Delete the chosen preset's files. Rigs already in a scene stay"""
    bl_idname = "rig_kit.rig_delete"
    bl_label = "Delete Preset"

    @classmethod
    def poll(cls, context):
        return picked() is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, title="Delete " + picked()["name"] + "?",
                                                     message="The preset is removed for good.", confirm_text="Delete")

    def execute(self, context):
        path = picked()["path"]
        try:
            os.remove(path)
            if os.path.exists(_picture(path)):
                os.remove(_picture(path))
        except OSError as e:
            self.report({'ERROR'}, str(e))
        _rigs["said"] = ("", "dim")
        rigs(again=True)
        return {'FINISHED'}


# ---------------------------------------------------------------- the Library's page

def _scroll(d):
    _rigs["offset"] = max(0, _rigs["offset"] + d)


def _pick(path):
    return lambda: _rigs.update(pick=path, said=("", "dim"))


def build_page(B, context):
    items, r, no = rigs(), picked(), {"disabled": True}
    rows = [{"text": i["name"], "on": i["path"] == _rigs["pick"], "pick": _pick(i["path"])} for i in items]
    B.listing("Rigs · %d" % len(items), "rigs", rows, 170.0, _rigs["offset"], _scroll,
              empty="Saved rigs show up here, ready to add to any scene.")
    if r is not None:
        B.block("Preview", 130.0)
        B.picture(_picture(r["path"]), empty="No picture")
    have = {} if r is not None else no
    B.block("This preset", 190.0)
    B.buttons([("rigs:add", "Add to scene", ("op", "rig_kit.rig_add", {}), {"style": "primary"} if r is not None else no)])
    B.buttons([("rigs:rename", "Rename", ("op", "rig_kit.rig_rename", {}), have),
               ("rigs:delete", "Delete", ("op", "rig_kit.rig_delete", {}), have)], cols=2)
    B.block("Your rigs", 190.0)
    can = RIGKIT_OT_rig_save.poll(context) and not _jobs
    B.buttons([("rigs:save", "Saving…" if _jobs else "Save this rig", ("op", "rig_kit.rig_save", {}),
                ({} if r is not None else {"style": "primary"}) if can else no)])
    B.buttons([("rigs:folder", "Folder", ("op", "rig_kit.library_folder", {"kind": "rigs"}), {}),
               ("rigs:refresh", "Refresh", lambda: rigs(again=True), {})], cols=2)
    B.note(*_rigs["said"])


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
