# SPDX-License-Identifier: GPL-3.0-or-later
"""Mastery's logo in Blender's own interface: the sidebar's header and the preferences.
The pictures come from logo/ in the repo: the 32 px one is drawn simpler, for small places."""
import os

import bpy.utils.previews

FILES = {"small": "mastery-icon-32.png", "big": "mastery-icon-256.png"}
_previews = None


def icon(size="small"):
    """The icon_value for a label or template_icon; 0 (no icon) while the add-on is off or a picture is missing."""
    return _previews[size].icon_id if _previews is not None and size in _previews else 0


def register():
    global _previews
    _previews = bpy.utils.previews.new()
    folder = os.path.join(os.path.dirname(__file__), "icons")
    for size, name in FILES.items():
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            _previews.load(size, path, 'IMAGE')


def unregister():
    global _previews
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
