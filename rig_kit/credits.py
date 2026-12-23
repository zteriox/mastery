# SPDX-License-Identifier: GPL-3.0-or-later
"""Who made what Mastery is built on. Shown in the sidebar and the preferences; pack.py writes CREDITS.txt from it.
The Studio plugin shows its own part of this list (studio_plugin/src/Credits.lua): change both."""

# name, who made it, its licence, a link, where it is in Mastery, how it was used
CREDITS = (
    ("Motion Path Pro 3.2.0", "Hamdi Amer", "GPL-3.0-or-later", "https://x.com/HamdiAmer16/",
     "Blender: the Paths tool, and how the dock and its cards are drawn",
     "Its code, with small changes: path_curves.py, path_ghosts.py, path_handles.py and parts of paths.py and hud.py"),
    ("RBXMonkey 3.0.1", "Cautioned", "GPL-3.0-or-later", "",
     "Blender: the Roblox tool (import, export, rigs, the link to Studio). Studio: the way it talks to Blender",
     "Its code, with small changes: everything in rig_kit/roblox. The Studio plugin is new code that follows its rules"),
    ("Blender rig exporter / animation importer", "Den_S", "",
     "https://devforum.roblox.com/t/blender-rig-exporteranimation-importer/34729",
     "Blender: under the Roblox tool",
     "The add-on that Cautioned's work started from, as a fork"),
    ("Dynamic Parent 2.1", "Roman Volodin", "GPL-3.0-or-later", "https://github.com/romanvolodin/dynamic_parent",
     "Blender: the Parent tool",
     "Its idea and its constraint names; the code is new (parent.py)"),
    ("Roblox Blender Link 1.0.0", "Draco", "used with Draco's permission", "",
     "Blender: the controls of the Rig tool, the Keys tool, the Library's clips and reference videos. "
     "Studio: avatars, props in a hand, the list of saved animations",
     "Its features and layout, its clip format and list of moves, and pieces of its code (controls.py, keys.py, library.py)"),
    ("Pose, Check and Keys > Section", "Josh", "", "",
     "Blender: those tools",
     "The ideas and the limits of the checks come from an R6 animation editor of his; no code"),
    ("Roblox FBX Exporter 2.0.0", "JOLLYShiginiii, with help from Boof", "none given", "https://discord.gg/U64fzRyHF8",
     "Blender: FBX export in the Roblox tool",
     "Its FBX settings and options; the code is new (roblox_fbx.py)"),
    ("Eclipse Animator", "riftkuro", "", "https://www.roblox.com/communities/116752232/Seventh-Eclipse",
     "Studio: Weld to… in the Sword tool",
     "The steps and the two previews of its weapon binder; no code"),
    ("Camera Shakify 0.5.1", "Ian Hubert and Nathan Vegdahl", "its shake data: CC0 1.0 (public domain)",
     "https://extensions.blender.org/add-ons/camera-shakify/",
     "Blender: Shake in the Camera tool",
     "Its recorded camera shakes (shakes.json) and its idea; the code is new (shake.py)"),
    ("Bezier Curve Editor", "IcedDog", "GPL-3.0-or-later",
     "https://extensions.blender.org/add-ons/bezier-curve-editor/",
     "Blender: Ease in the Keys tool",
     "The idea: draw an ease and give it to the selected keys. The code is new (ease.py)"),
    ("puff, from zlib", "Mark Adler", "zlib licence", "https://github.com/madler/zlib/tree/master/contrib/puff",
     "Studio: unpacking the animations Blender sends",
     "Written again in Luau after it (Inflate.lua)"),
)


def as_text():
    out = ["MASTERY: CREDITS", "", "Mastery is made by zter. It is built on the work of these people. Thank you!", ""]
    for name, who, licence, link, where, how in CREDITS:
        out += ["", "%s, by %s" % (name, who), "  Where:   " + where, "  How:     " + how]
        out += ["  Licence: " + licence] if licence else []
        out += ["  Link:    " + link] if link else []
    out += ["", "", "The Roblox body meshes and the face texture that came with RBXMonkey are Roblox's own.",
            "The Blender add-on as a whole is GPL-3.0-or-later: see LICENSE.txt.", ""]
    return "\n".join(out)


def draw(layout):
    """Each work, who made it and where it is, with its link. Short lines: labels don't wrap."""
    import textwrap
    for name, who, _, link, where, _ in CREDITS:
        col = layout.box().column(align=True)
        row = col.row()
        row.label(text=name)
        if link:
            row.operator("wm.url_open", text="", icon='URL', emboss=False).url = link
        for line in textwrap.wrap("by " + who, 38) + textwrap.wrap(where, 38):
            col.label(text=line)
