"""The numbered ignore grid drawn on a photo, for /ignore without cells."""

import io

from PIL import Image, ImageDraw, ImageFont

from mamaev_watchdog.cells import GRID_COLUMNS, GRID_ROWS, format_cells

LINE = (255, 255, 0)  # yellow lines and numbers stand out by day and at night
LABEL_BOX = (0, 0, 0)
IGNORED_TINT = (255, 40, 40)
IGNORED_ALPHA = 0.4  # how strongly ignored cells are tinted; the photo still shows through


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow without sizes
        return ImageFont.load_default()


def draw_grid(jpeg: bytes, ignored: frozenset[int]) -> bytes:
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    width, height = image.size
    cell_w, cell_h = width / GRID_COLUMNS, height / GRID_ROWS

    # Tint ignored cells light red; the photo still shows through.
    mask = Image.new("L", image.size, 0)
    mask_draw = ImageDraw.Draw(mask)
    for cell in ignored:
        row, col = divmod(cell - 1, GRID_COLUMNS)
        box = (col * cell_w, row * cell_h, (col + 1) * cell_w, (row + 1) * cell_h)
        mask_draw.rectangle(box, fill=round(255 * IGNORED_ALPHA))
    image = Image.composite(Image.new("RGB", image.size, IGNORED_TINT), image, mask)

    draw = ImageDraw.Draw(image)
    line_width = max(1, width // 400)
    for col in range(1, GRID_COLUMNS):
        draw.line((col * cell_w, 0, col * cell_w, height), fill=LINE, width=line_width)
    for row in range(1, GRID_ROWS):
        draw.line((0, row * cell_h, width, row * cell_h), fill=LINE, width=line_width)

    font = _font(max(12, int(cell_h / 5)))
    pad = max(2, line_width * 2)
    for cell in range(1, GRID_COLUMNS * GRID_ROWS + 1):
        row, col = divmod(cell - 1, GRID_COLUMNS)
        x, y = col * cell_w + pad, row * cell_h + pad
        left, top, right, bottom = draw.textbbox((x, y), str(cell), font=font)
        draw.rectangle((left - pad, top - pad, right + pad, bottom + pad), fill=LABEL_BOX)
        draw.text((x, y), str(cell), fill=LINE, font=font)

    out = io.BytesIO()
    image.save(out, format="JPEG", quality=85)
    return out.getvalue()


def grid_caption(ignored: frozenset[int]) -> str:
    return f"Ignored cells: {format_cells(ignored)}"
