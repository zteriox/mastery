# SPDX-License-Identifier: GPL-3.0-or-later
"""What Mastery calls the controls it adds, so Blender's own mirroring (Paste Pose Flipped, X-Axis Mirror) finds the
other side of each: the side is the end of the name. A rig's bone "Left Leg" gets the ring "CTRL-Leg.L", "LeftUpperLeg"
"CTRL-UpperLeg.L", a bone that already says its side at the end ("Hand.L") "CTRL-Hand.L", one in the middle ("Torso")
"CTRL-Torso". Before 0.17 every ring was "CTRL-" + the bone's name, which Blender can't flip: controls.rename_old_controls
renames those."""

CTRL = "CTRL-"
SIDES = (("Left ", ".L"), ("Right ", ".R"), ("Left_", ".L"), ("Right_", ".R"), ("Left", ".L"), ("Right", ".R"))


def ring_name(bone):
    """The FK ring of a rig's bone."""
    for prefix, suffix in SIDES:
        rest = bone[len(prefix):]
        if bone.startswith(prefix) and rest and (prefix[-1] in " _" or rest[0].isupper()):
            return CTRL + rest + suffix
    return CTRL + bone


def old_ring_name(bone):
    return CTRL + bone


def bone_of_ring(ring, bones):
    """The rig's bone an FK ring poses (bones: the names there are), or None when ring isn't a ring of one of them."""
    if not ring.startswith(CTRL):
        return None
    rest = ring[len(CTRL):]
    if rest in bones and ring_name(rest) == ring:
        return rest
    for prefix, suffix in SIDES:
        if rest.endswith(suffix):
            bone = prefix + rest[:-len(suffix)]
            if bone in bones and ring_name(bone) == ring:
                return bone
    return rest if rest in bones else None
