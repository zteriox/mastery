# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender 4.0 to 4.5: what Mastery uses of Blender 5, under the same names, so the tools are written once.

In Blender 5 this does nothing. Before it: selected and hidden were on the bone, not on the pose bone; before 4.4 an action
had no slots, layers or channelbags, only curves: it is shown here as an action with one of each. Read before every other file."""
import re

import bpy
from bpy_extras import anim_utils

OWNER = "mastery_rig"
_ADDED = []   # (class or module, name): taken away again when Mastery is turned off
SEES_MODALS = "modal_operators" in bpy.types.Window.bl_rna.properties   # 4.2 and up
HANDLE = 1    # the one slot an old action has


class _Slot:
    handle, active = HANDLE, True

    def __init__(self, action):
        self.action = action

    def __eq__(self, other):
        return isinstance(other, _Slot) and other.action == self.action

    def __hash__(self):
        return hash(self.action)

    @property
    def target_id_type(self):
        return self.action.id_root

    @property
    def name_display(self):
        """Whose animation it is: said before, or who has it open, or as Blender named it ("<rig>Action")"""
        said = self.action.get(OWNER)
        if said is None:
            said = next((obj.name for obj in bpy.data.objects if obj.animation_data is not None and obj.animation_data.action == self.action), None)
        return said or re.sub(r"Action(\.\d+)?$", "", self.action.name)

    @name_display.setter
    def name_display(self, name):
        self.action[OWNER] = name

    @property
    def identifier(self):
        return "OB" + self.name_display


class _Bag:
    slot_handle = HANDLE

    def __init__(self, action):
        self.action, self.id_data = action, action

    def __eq__(self, other):
        return isinstance(other, _Bag) and other.action == self.action

    def __hash__(self):
        return hash(self.action)

    @property
    def slot(self):
        return _Slot(self.action)

    def as_pointer(self):
        return self.action.as_pointer()

    @property
    def fcurves(self):
        return self.action.fcurves

    @property
    def groups(self):
        return self.action.groups


class _One(list):
    """A collection with one thing in it, which is what making a new one gives too"""

    def new(self, *_args, **_options):
        return self[0]

    def get(self, _name, default=None):
        return self[0]

    @property
    def active(self):
        return self[0]


class _Strip:
    type = 'KEYFRAME'

    def __init__(self, action):
        self.channelbags = _One([_Bag(action)])

    def channelbag(self, _slot, ensure=False):
        return self.channelbags[0]


class _Layer:
    def __init__(self, action):
        self.strips = _One([_Strip(action)])


def _put(owner, name, value):
    if name not in getattr(getattr(owner, "bl_rna", None), "properties", ()) and not hasattr(owner, name):
        setattr(owner, name, value)
        _ADDED.append((owner, name))


def _nothing(_self, _value):
    pass


def _bag_for(action, slot):
    if action is None or slot is None:
        return None
    for layer in action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(slot)
            if bag is not None:
                return bag
    return None


def _ensure_bag(action, slot):
    layer = action.layers[0] if len(action.layers) else action.layers.new("Layer")
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type='KEYFRAME')
    return strip.channelbag(slot, ensure=True)


def ask(context, operator, event=None, **options):
    """A dialog, with what this Blender knows of its texts (4.0 has no title and no name for its button).
    event: a yes / no question instead"""
    wm = context.window_manager
    function = wm.bl_rna.functions["invoke_props_dialog" if event is None else "invoke_confirm"]
    options = {name: value for name, value in options.items() if name in function.parameters}
    return wm.invoke_props_dialog(operator, **options) if event is None else wm.invoke_confirm(operator, event, **options)


def hider(obj, name):
    """What has the switch that hides this bone in Pose Mode, for a driver on "hide\""""
    return obj.pose.bones[name] if bpy.app.version >= (5, 0, 0) else obj.data.bones[name]


def drivers(obj):
    """[(its holder, driver)] of a rig: the ones on the armature are the hide switches made before Blender 5"""
    return [(owner, driver) for owner in (obj, obj.data) if owner is not None and owner.animation_data is not None for driver in owner.animation_data.drivers]


def remove_drivers(obj, which):
    for owner, driver in drivers(obj):
        if which(driver):
            owner.animation_data.drivers.remove(driver)


def move_hiders(*_args):
    """A rig whose controls were made in an older Blender, opened in 5: hidden is the pose bone's there, so the switches go over."""
    for obj in bpy.data.objects:
        if obj.type != 'ARMATURE' or obj.library is not None or obj.data.library is not None or obj.data.animation_data is None:
            continue
        for driver in list(obj.data.animation_data.drivers):
            target = next((target for variable in driver.driver.variables for target in variable.targets), None)
            if not driver.data_path.startswith('bones["') or not driver.data_path.endswith('"].hide') or target is None or target.id != obj or not target.data_path.startswith('["rk_'):
                continue
            bone = obj.data.path_resolve(driver.data_path[:-len(".hide")])
            made = obj.pose.bones[bone.name].driver_add("hide").driver
            made.type = 'SCRIPTED'
            for variable in driver.driver.variables:
                new = made.variables.new()
                new.name = variable.name
                new.targets[0].id, new.targets[0].data_path = obj, variable.targets[0].data_path
            made.expression = driver.driver.expression
            obj.data.animation_data.drivers.remove(driver)
            bone.hide = False


move_hiders = bpy.app.handlers.persistent(move_hiders)


def start():
    if bpy.app.version >= (5, 0, 0):
        return
    types = bpy.types
    _put(types.PoseBone, "select", property(lambda self: self.bone.select, lambda self, on: setattr(self.bone, "select", on)))
    _put(types.PoseBone, "hide", property(lambda self: self.bone.hide, lambda self, on: setattr(self.bone, "hide", on)))
    _put(types.PoseBone, "custom_shape_wire_width", property(lambda self: 1.0, _nothing))
    _put(types.Armature, "collections_all", property(lambda self: self.collections))   # (4.0 has no collections in collections)
    _put(types.BoneCollection, "children", property(lambda self: ()))
    _put(types.BoneCollection, "is_visible_effectively", property(lambda self: self.is_visible))
    _put(types.Window, "modal_operators", property(lambda self: ()))
    _put(types.SequenceEditor, "strips", property(lambda self: self.sequences))
    _put(types.SequenceEditor, "strips_all", property(lambda self: self.sequences_all))
    _put(types.Action, "slots", property(lambda self: _One([_Slot(self)])))
    _put(types.Action, "layers", property(lambda self: _One([_Layer(self)])))
    _put(types.AnimData, "action_slot", property(lambda self: _Slot(self.action) if self.action is not None else None, _nothing))
    _put(types.AnimData, "action_slot_handle", property(lambda self: HANDLE if self.action is not None else 0, _nothing))
    _put(types.AnimData, "action_suitable_slots", property(lambda self: [_Slot(self.action)] if self.action is not None else []))
    _put(anim_utils, "action_get_channelbag_for_slot", _bag_for)
    _put(anim_utils, "action_ensure_channelbag_for_slot", _ensure_bag)


def stop():
    while _ADDED:
        owner, name = _ADDED.pop()
        if name in vars(owner):
            delattr(owner, name)


start()


def register():
    start()
    if bpy.app.version >= (5, 0, 0) and move_hiders not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(move_hiders)


def unregister():
    if move_hiders in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(move_hiders)
    stop()
