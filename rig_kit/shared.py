"""State the Mastery tools share."""
import contextlib

import bpy

_bake = [0]


def begin_bake():
    """Something is stepping through frames to read the rig (a path bake, a Bake): the per-frame
    handlers of the other tools (Pivot's cursor sync) should do nothing until end_bake()."""
    _bake[0] += 1


def end_bake():
    _bake[0] = max(0, _bake[0] - 1)


def baking():
    return _bake[0] > 0


@contextlib.contextmanager
def alone(rig):
    """Play frames for one rig only: what a switch costs is the frames it plays, and each would work out every other
    character, mesh and Mastery tool too. The rest of the scene is hidden meanwhile (Blender still works out what the
    rig hangs on), and is back as it was afterwards, whatever happens."""
    view_layer, lists = bpy.context.view_layer, (bpy.app.handlers.frame_change_pre, bpy.app.handlers.frame_change_post,
                                                 bpy.app.handlers.depsgraph_update_pre, bpy.app.handlers.depsgraph_update_post)
    kept = [list(handlers) for handlers in lists]
    chosen, active = [obj for obj in view_layer.objects if obj.select_get(view_layer=view_layer)], view_layer.objects.active
    hidden, off = [], rig.hide_viewport
    begin_bake()
    try:
        for handlers in lists:
            for handler in list(handlers):
                if (getattr(handler, "__module__", None) or "").split(__package__)[0] == "":   # Mastery's own
                    handlers.remove(handler)
        if off:   # only worked out because something that shows needs it
            rig.hide_viewport = False
        seen = rig.visible_get() or rig.hide_get()   # (one hidden with the eye is still worked out; one in a hidden collection isn't)
        for obj in list(view_layer.objects) if seen else ():
            if obj != rig and not obj.hide_viewport and obj.library is None and obj.mode != 'EDIT':
                try:
                    obj.hide_viewport = True
                    hidden.append(obj)
                except (AttributeError, RuntimeError):   # not ours to change (linked)
                    pass
        yield
    finally:
        for obj in hidden:
            obj.hide_viewport = False
        if off:
            rig.hide_viewport = True
        for obj in chosen:   # hiding deselects
            obj.select_set(True, view_layer=view_layer)
        view_layer.objects.active = active
        for handlers, had in zip(lists, kept):
            handlers[:] = had + [handler for handler in handlers if handler not in had]
        end_bake()


def _actions_of(ids):
    """Every action these objects (and their data) play: the open one and the NLA's."""
    found = []
    for owner in ids:
        anim = getattr(owner, "animation_data", None)
        if anim is None:
            continue
        for action in [anim.action] + [strip.action for track in anim.nla_tracks for strip in track.strips]:
            if action is not None and action not in found:
                found.append(action)
    return found


def belongings(rig):
    """The whole character (or camera) this armature is part of: the armatures it copies or that copy it (zter's _Rig
    follows _Rig.001 and wears its parts), every object parented to them, held by a constraint on them (zter's body
    parts are Child Of the rig) or deformed by them, with its children, and the bone shapes no other armature uses."""
    from .camera import linked
    rigs = set()
    for scene in rig.users_scene or [bpy.context.scene]:
        rigs |= linked(scene, rig)
    doomed = list(rigs)

    def held(obj):
        while obj is not None:
            if obj in rigs or any(getattr(c, "target", None) in rigs for c in obj.constraints) or \
                    any(m.type == 'ARMATURE' and m.object in rigs for m in obj.modifiers):
                return True
            obj = obj.parent
        return False

    doomed += [obj for obj in bpy.data.objects if obj not in rigs and held(obj)]
    shapes = {pb.custom_shape for r in rigs for pb in r.pose.bones if pb.custom_shape is not None}
    used_elsewhere = {pb.custom_shape for obj in bpy.data.objects if obj.type == 'ARMATURE' and obj not in rigs
                      for pb in obj.pose.bones if pb.custom_shape is not None}
    doomed += [shape for shape in shapes - used_elsewhere if shape not in doomed]
    return doomed


def delete_whole(rig, take_actions):
    """Take an armature out of the file with everything that belongs to it (belongings) and the data only they used.
    With take_actions the actions only they played go too; without, those actions get a fake user so saving keeps them.
    -> (objects removed, actions removed, actions kept)."""
    doomed = belongings(rig)
    datas = [obj.data for obj in doomed if obj.data is not None]
    actions = _actions_of(doomed + datas)
    for scene in bpy.data.scenes:
        if scene.camera in doomed:
            scene.camera = next((obj for obj in scene.objects if obj.type == 'CAMERA' and obj not in doomed), None)
    count = len(doomed)
    for obj in doomed:
        bpy.data.objects.remove(obj)
    materials = [slot for data in datas for slot in getattr(data, "materials", ()) if slot is not None]
    bpy.data.batch_remove([data for data in set(datas) if data.users == 0])
    bpy.data.batch_remove([material for material in set(materials) if material.users == 0])
    removed = kept = 0
    for action in actions:
        if action.users > (1 if action.use_fake_user else 0):
            continue   # another object still plays it
        if take_actions:
            bpy.data.actions.remove(action)
            removed += 1
        elif not action.use_fake_user:
            action.use_fake_user = True
            kept += 1
    return count, removed, kept


def undo_later(message):
    """One undo step for a run of clicks or a drag on a stepper."""
    def push():
        try:
            bpy.ops.ed.undo_push(message=message)
        except RuntimeError:
            pass
    if not bpy.app.background:
        drop_undo_later()
        undo_later.timer = push
        bpy.app.timers.register(push, first_interval=0.5)


undo_later.timer = None


def drop_undo_later():
    if undo_later.timer is not None and bpy.app.timers.is_registered(undo_later.timer):
        bpy.app.timers.unregister(undo_later.timer)
