"""State the Mastery tools share."""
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
