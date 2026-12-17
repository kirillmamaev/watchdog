import pytest

from mamaev_watchdog.eyes.render import BLOCK_HEIGHT, BLOCK_WIDTH, Scene, render_scene


@pytest.mark.parametrize(
    "scene",
    [
        Scene(),
        Scene(shape="closed"),
        Scene(shape="wide", pupil_r=1.2),
        Scene(gx=1, gy=1),
        Scene(gx=-1, gy=-1),
        Scene(shape="x"),
        Scene(shape="happy"),
        Scene(shape="half"),
        Scene(shape="squint", gx=0.8),
        Scene(overlay="z", overlay_x=0.9),
    ],
)
def test_block_is_always_77_by_17(scene):
    lines = render_scene(scene)
    assert (BLOCK_WIDTH, BLOCK_HEIGHT) == (77, 17)
    assert len(lines) == 17
    assert {len(line) for line in lines} == {77}


def test_output_is_ascii():
    assert all(line.isascii() for line in render_scene(Scene(gx=0.5)))


def test_pupil_present_when_open():
    assert "@" in "".join(render_scene(Scene()))


def test_no_iris_when_closed():
    assert not set("@O") & set("".join(render_scene(Scene(shape="closed"))))


def test_extreme_gaze_keeps_outline_intact():
    centred, looking = render_scene(Scene()), render_scene(Scene(gx=1, gy=-1))
    # the iris draws '|', '/', '\\' and '-' inside the eye, so compare the outer columns only
    assert [line[0] for line in centred] == [line[0] for line in looking]
    assert [line[-1] for line in centred] == [line[-1] for line in looking]


def test_gaze_moves_pupil_right():
    def first_pupil_col(lines):
        return min(i for line in lines for i, c in enumerate(line) if c == "@")

    assert first_pupil_col(render_scene(Scene(gx=0.8))) > first_pupil_col(render_scene(Scene()))


def test_flash_fills_block():
    assert set("".join(render_scene(Scene(flash=True)))) == {"*"}


def test_overlay_drawn_in_top_rows():
    lines = render_scene(Scene(overlay="?", overlay_x=0.5, overlay_row=1))
    assert "?" in lines[1]
    assert "?" not in "".join(lines[3:])


def test_x_shape_has_no_pupil():
    text = "".join(render_scene(Scene(shape="x")))
    assert "@" not in text
    assert "\\" in text and "/" in text


def test_happy_shape_has_no_pupil():
    assert "@" not in "".join(render_scene(Scene(shape="happy")))


def test_multiline_overlay():
    from mamaev_watchdog.eyes.render import BIG_BANG

    lines = render_scene(Scene(overlay=BIG_BANG, overlay_x=0.5))
    assert "##" in lines[0] and "##" in lines[1] and "()" in lines[2]
    assert {len(line) for line in lines} == {77}


def test_angry_brows_slant_to_the_middle_on_both_eyes():
    lines = render_scene(Scene(shape="angry", iris_r=3.4, pupil_r=1.5))
    top = next(line for line in lines if "#" in line)  # the top brow row
    assert top.index("#") < 5  # left eye: brow starts at the outer (left) edge
    assert top.rstrip().endswith("#")  # right eye: mirrored, starts at the outer (right) edge


def test_angry_both_pupils_follow_the_same_gaze():
    lines = render_scene(Scene(shape="angry", gx=0.8, iris_r=3.4, pupil_r=1.5))
    left = [i for line in lines for i, c in enumerate(line[:37]) if c == "@"]
    right = [i for line in lines for i, c in enumerate(line[40:]) if c == "@"]
    assert sum(left) / len(left) > 18 and sum(right) / len(right) > 18  # both look right


def test_smaller_pupil_draws_fewer_cells():
    def pupil_cells(r):
        return "".join(render_scene(Scene(pupil_r=r))).count("@")

    assert pupil_cells(1.1) < pupil_cells(2.2)


def _pupil_rows(lines):
    return [i for i, line in enumerate(lines) if "@" in line]


def test_angry_pupil_moves_up_and_down():
    up = _pupil_rows(render_scene(Scene(shape="angry", gy=-1, iris_r=3.4, pupil_r=1.5)))
    down = _pupil_rows(render_scene(Scene(shape="angry", gy=1, iris_r=3.4, pupil_r=1.5)))
    assert sum(down) / len(down) - sum(up) / len(up) >= 2


def test_open_pupil_moves_up_and_down():
    up = _pupil_rows(render_scene(Scene(gy=-1)))
    down = _pupil_rows(render_scene(Scene(gy=1)))
    assert sum(down) / len(down) - sum(up) / len(up) >= 3


def test_angry_pupils_have_wide_horizontal_travel():
    from mamaev_watchdog.eyes.animator import ANGRY_IRIS

    def pupil_centre(gx):
        lines = render_scene(Scene(shape="angry", gx=gx, **ANGRY_IRIS))
        cols = [i for line in lines for i, c in enumerate(line[:37]) if c == "@"]
        return sum(cols) / len(cols)

    assert pupil_centre(1) - pupil_centre(-1) >= 18


@pytest.mark.parametrize("pupil_r", [0.1, 0.3, 0.45])
def test_tiny_pupil_still_shows_one_character(pupil_r):
    lines = render_scene(Scene(shape="angry", iris_r=2.4, pupil_r=pupil_r))
    assert "".join(line[:37] for line in lines).count("@") >= 1
    assert "".join(line[40:] for line in lines).count("@") >= 1
