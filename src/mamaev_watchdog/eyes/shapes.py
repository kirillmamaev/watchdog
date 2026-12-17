"""Eyelid outlines.

Each shape is stored as its left half; the last character is the centre column.
The right half is the mirror image. '~' marks the inside of the eye, where the
iris is drawn.
"""

EYE_WIDTH = 37
_MIRROR = str.maketrans("/\\<>()", "\\/><)(")

_OPEN = [
    "         \\    \\   |",
    "       __..--''''''",
    "   _.-'~~~~~~~~~~~~",
    "  .'~~~~~~~~~~~~~~~",
    " /~~~~~~~~~~~~~~~~~",
    "|~~~~~~~~~~~~~~~~~~",
    "<~~~~~~~~~~~~~~~~~~",
    "|~~~~~~~~~~~~~~~~~~",
    " \\~~~~~~~~~~~~~~~~~",
    "  '.~~~~~~~~~~~~~~~",
    "   '-._~~~~~~~~~~~~",
    "       ''--..______",
]

SHAPES: dict[str, list[str]] = {
    "open": _OPEN,
    "half": [
        "         \\    \\   |",
        "    _..--''''''''''",
        "  .'~~~~~~~~~~~~~~~",
        " /~~~~~~~~~~~~~~~~~",
        "<~~~~~~~~~~~~~~~~~~",
        " \\~~~~~~~~~~~~~~~~~",
        "  '-.~~~~~~~~~~~~~~",
        "     ''--..________",
    ],
    "squint": [
        "    \\   \\   \\     |",
        " _.--''''''''''''''",
        "<~~~~~~~~~~~~~~~~~~",
        " '--.._____________",
    ],
    "closed": [
        "<--..______________",
        "    /   /    /    |",
    ],
    "wide": [
        "    \\    \\    \\   |",
        "      _..--''''''''",
        "   .-'~~~~~~~~~~~~~",
        "  /~~~~~~~~~~~~~~~~",
        " /~~~~~~~~~~~~~~~~~",
        "|~~~~~~~~~~~~~~~~~~",
        "|~~~~~~~~~~~~~~~~~~",
        "<~~~~~~~~~~~~~~~~~~",
        "|~~~~~~~~~~~~~~~~~~",
        "|~~~~~~~~~~~~~~~~~~",
        " \\~~~~~~~~~~~~~~~~~",
        "  \\~~~~~~~~~~~~~~~~",
        "   '-.~~~~~~~~~~~~~",
        "      ''--.._______",
    ],
    # Happy, smiling eyes: an arch like '^'.
    "happy": [
        "         \\    \\   |",
        "        _..--''''''",
        "     .-'           ",
        "   .'              ",
        "  /                ",
        " /                 ",
    ],
    # Same outline as open; the renderer draws an X inside instead of an iris.
    "x": _OPEN,
}

# Asymmetric shapes: the left eye drawn in full (outer corner on the left, nose
# side on the right). The right eye is its mirror image.
ASYMMETRIC: dict[str, list[str]] = {
    # Guard mode: brows angled down to the middle, eyes squeezed narrower.
    "angry": [
        "  ##########                         ",
        "      ##############                 ",
        "                ##############       ",
        "  _.--.._                ######      ",
        " /~~~~~~~~``--.._                    ",
        "|~~~~~~~~~~~~~~~~~``--.._            ",
        "<~~~~~~~~~~~~~~~~~~~~~~~~~``-._      ",
        "|~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~`.    ",
        " \\~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~/    ",
        "  '-.~~~~~~~~~~~~~~~~~~~~~~~~_.'     ",
        "     ''--..____________..--''        ",
    ],
    # The angry look half blinking.
    "angry-half": [
        "  ##########                         ",
        "      ##############                 ",
        "                ##############       ",
        "                         ######      ",
        "                                     ",
        "                                     ",
        "  _.--..__                           ",
        " /~~~~~~~~``--..__                   ",
        "<~~~~~~~~~~~~~~~~~~``--..__          ",
        "  '-.~~~~~~~~~~~~~~~~~~~~~~~``-.     ",
        "     ''--..____________..--''        ",
    ],
}


def full_shape(name: str) -> list[str]:
    """Both halves of a shape, each row EYE_WIDTH characters."""
    return [left + left[:-1][::-1].translate(_MIRROR) for left in SHAPES[name]]


def eye_rows(name: str, side: str) -> list[str]:
    """One eye's rows. Symmetric shapes look the same on both sides."""
    if name in ASYMMETRIC:
        left = ASYMMETRIC[name]
        return left if side == "left" else [row[::-1].translate(_MIRROR) for row in left]
    return full_shape(name)
