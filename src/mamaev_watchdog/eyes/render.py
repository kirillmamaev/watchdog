"""Draw a scene (lid shape, gaze, overlay) as a fixed block of ASCII text."""

import math
from dataclasses import dataclass

from mamaev_watchdog.eyes.shapes import EYE_WIDTH, eye_rows

GAP = 3
BLOCK_WIDTH = EYE_WIDTH * 2 + GAP  # 77
OVERLAY_ROWS = 3
EYE_ROWS = 14  # the tallest shape (wide)
BLOCK_HEIGHT = OVERLAY_ROWS + EYE_ROWS  # 17

ASPECT = 2.0  # console cells are about twice as tall as they are wide
FIBRES = "-\\|/-\\|/"  # by angle: the radial lines of an iris
NO_IRIS = {"happy", "x"}
BIG_BANG = " ## \n ## \n () "  # a big exclamation mark, 3 rows high
BIG_QUESTION = "/^^\\\n  / \n () "  # a big question mark, 3 rows high


@dataclass(frozen=True)
class Scene:
    shape: str = "open"
    gx: float = 0.0  # gaze, -1 (left) .. 1 (right)
    gy: float = 0.0  # gaze, -1 (up) .. 1 (down)
    iris_r: float = 5.0
    pupil_r: float = 2.2
    colour: str = "normal"  # role: normal, dim, warning, error, flash
    overlay: str = ""  # text above the eyes, such as "z" or "?"; "\n" starts the next row
    overlay_colour: str = ""  # colour role for the overlay rows; empty = same as colour
    overlay_x: float = 0.5  # 0..1 across the block
    overlay_row: int = 0  # 0..2
    flash: bool = False


def _interior(rows: list[list[str]]) -> list[tuple[int, int]]:
    return [(x, y) for y, row in enumerate(rows) for x, c in enumerate(row) if c == "~"]


def _draw_iris(rows: list[list[str]], cells: list[tuple[int, int]], scene: Scene) -> None:
    xs = [x for x, _ in cells]
    ys = [y for _, y in cells]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span_x, span_y = (max(xs) - min(xs)) / 2, (max(ys) - min(ys)) / 2
    gx, gy = max(-1.0, min(1.0, scene.gx)), max(-1.0, min(1.0, scene.gy))
    ix = cx + gx * max(0.0, span_x - scene.iris_r * ASPECT + 2)
    # Vertically the pupil may go partly under a lid, like a real glance up or down;
    # otherwise narrow looks (stern, half) would leave it no room to move.
    iy = cy + gy * max(1.5, span_y)
    inside = set(cells)
    for x, y in cells:
        d = math.hypot((x - ix) / ASPECT, y - iy)
        if d <= scene.pupil_r:
            rows[y][x] = "@"
        elif d <= scene.iris_r - 1:
            angle = (math.atan2(y - iy, (x - ix) / ASPECT) + math.pi) % math.pi
            rows[y][x] = FIBRES[int(angle / (math.pi / 8) + 0.5) % 8]
        elif d <= scene.iris_r:
            rows[y][x] = "O"
    if not any(rows[y][x] == "@" for x, y in cells):
        # A pupil smaller than one character would vanish; keep at least one.
        nearest = min(cells, key=lambda c: ((c[0] - ix) / ASPECT) ** 2 + (c[1] - iy) ** 2)
        rows[nearest[1]][nearest[0]] = "@"
        return
    glint_y = round(iy - 1)
    for glint_x in (round(ix - 2), round(ix - 1)):
        if (glint_x, glint_y) in inside and rows[glint_y][glint_x] == "@":
            rows[glint_y][glint_x] = " "


def _draw_x(rows: list[list[str]], cells: list[tuple[int, int]]) -> None:
    xs = [x for x, _ in cells]
    ys = [y for _, y in cells]
    x0, x1, y0, y1 = min(xs) + 4, max(xs) - 4, min(ys), max(ys)
    inside = set(cells)
    for y in range(y0, y1 + 1):
        v = (y - y0) / max(1, y1 - y0)
        down = round(x0 + v * (x1 - x0))
        up = round(x1 - v * (x1 - x0))
        if abs(down - up) <= 2:  # where the lines cross
            marks = ((min(down, up), "X"), (min(down, up) + 1, "X"))
        else:
            marks = ((down, "\\"), (down + 1, "\\"), (up - 1, "/"), (up, "/"))
        for x, ch in marks:
            if (x, y) in inside:
                rows[y][x] = ch


def render_eye(scene: Scene, side: str = "left") -> list[str]:
    rows = [list(row) for row in eye_rows(scene.shape, side)]
    cells = _interior(rows)
    for x, y in cells:
        rows[y][x] = " "
    if cells and scene.shape == "x":
        _draw_x(rows, cells)
    elif cells and scene.shape not in NO_IRIS:
        _draw_iris(rows, cells, scene)
    return ["".join(row) for row in rows]


def render_scene(scene: Scene) -> list[str]:
    """Exactly BLOCK_HEIGHT lines of exactly BLOCK_WIDTH characters."""
    if scene.flash:
        return ["*" * BLOCK_WIDTH] * BLOCK_HEIGHT
    block = [[" "] * BLOCK_WIDTH for _ in range(BLOCK_HEIGHT)]
    left, right = render_eye(scene, "left"), render_eye(scene, "right")
    top = OVERLAY_ROWS + (EYE_ROWS - len(left)) // 2
    for i, (left_line, right_line) in enumerate(zip(left, right, strict=True)):
        block[top + i][:EYE_WIDTH] = left_line
        block[top + i][EYE_WIDTH + GAP :] = right_line
    if scene.overlay:
        first = max(0, min(OVERLAY_ROWS - 1, scene.overlay_row))
        for offset, text in enumerate(scene.overlay.split("\n")):
            row = first + offset
            if row >= OVERLAY_ROWS:
                break
            text = text[:BLOCK_WIDTH]
            start = round(max(0.0, min(1.0, scene.overlay_x)) * (BLOCK_WIDTH - len(text)))
            block[row][start : start + len(text)] = text
    return ["".join(row) for row in block]
