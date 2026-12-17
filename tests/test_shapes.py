import pytest

from mamaev_watchdog.eyes.shapes import EYE_WIDTH, SHAPES, eye_rows, full_shape

ALL = ["open", "half", "squint", "closed", "wide", "happy", "x"]  # symmetric shapes


@pytest.mark.parametrize("name", ALL)
def test_every_shape_row_is_37_wide(name):
    assert EYE_WIDTH == 37
    assert {len(row) for row in full_shape(name)} == {37}


@pytest.mark.parametrize("name", ALL)
def test_shapes_are_mirror_symmetric(name):
    table = str.maketrans("/\\<>()", "\\/><)(")
    for left, row in zip(SHAPES[name], full_shape(name), strict=True):
        assert row == left + left[:-1][::-1].translate(table)


@pytest.mark.parametrize("name", ["angry", "angry-half"])
@pytest.mark.parametrize("side", ["left", "right"])
def test_angry_shapes_37_wide(name, side):
    assert {len(row) for row in eye_rows(name, side)} == {37}


def test_angry_right_eye_mirrors_left():
    table = str.maketrans("/\\<>()", "\\/><)(")
    left, right = eye_rows("angry", "left"), eye_rows("angry", "right")
    assert right == [row[::-1].translate(table) for row in left]
    assert left[0].startswith("  #")  # brow starts high on the outer side
    assert right[0].endswith("#  ")


def test_symmetric_shapes_same_both_sides():
    assert eye_rows("open", "left") == eye_rows("open", "right") == full_shape("open")
