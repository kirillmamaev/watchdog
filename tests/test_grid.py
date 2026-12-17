import io

from PIL import Image, ImageStat

from mamaev_watchdog.grid import draw_grid, grid_caption


def jpeg(w=1296, h=972, value=128, mode="RGB"):
    buf = io.BytesIO()
    colour = value if mode == "L" else (value,) * 3
    Image.new(mode, (w, h), colour).save(buf, "JPEG")
    return buf.getvalue()


def test_same_size():
    out = Image.open(io.BytesIO(draw_grid(jpeg(), frozenset())))
    assert out.size == (1296, 972)


def test_ignored_cell_has_light_red_tint():
    out = Image.open(io.BytesIO(draw_grid(jpeg(), frozenset({1})))).convert("RGB")

    def mean(x0, y0):  # (r, g, b) inside a 324 x 324 cell, away from lines and labels
        return ImageStat.Stat(out.crop((x0 + 120, y0 + 120, x0 + 240, y0 + 240))).mean

    r1, g1, _ = mean(0, 0)  # cell 1, ignored
    r2, g2, _ = mean(324, 0)  # cell 2, watched
    assert r1 - g1 > 40  # clearly red
    assert abs(r2 - g2) < 5  # untouched grey
    assert g1 > 50  # the photo still shows through


def test_caption():
    assert grid_caption(frozenset({4, 8, 10, 11, 12})) == "Ignored cells: 4, 8, 10-12"


def test_caption_none():
    assert grid_caption(frozenset()) == "Ignored cells: none"


def test_greyscale_input_works():
    out = Image.open(io.BytesIO(draw_grid(jpeg(mode="L"), frozenset({12}))))
    assert out.size == (1296, 972)
