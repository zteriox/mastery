"""State the Mastery tools share."""

_bake = [0]


def begin_bake():
    """Something is stepping through frames to read the rig (a path bake, a Bake): the per-frame
    handlers of the other tools (Pivot's cursor sync) should do nothing until end_bake()."""
    _bake[0] += 1


def end_bake():
    _bake[0] = max(0, _bake[0] - 1)


def baking():
    return _bake[0] > 0
