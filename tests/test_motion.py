import numpy as np

from mamaev_watchdog.motion import THRESHOLDS, MotionDetector

still = np.full((120, 160), 100, np.uint8)


def with_box(r0, r1, c0, c1, value=200, base=still):
    frame = base.copy()
    frame[r0:r1, c0:c1] = value
    return frame


def test_thresholds():
    assert THRESHOLDS == {"low": 0.03, "medium": 0.01, "high": 0.005}


def test_first_frame_is_reference():
    assert not MotionDetector().check(still, 0).motion


def test_same_frame_no_motion():
    d = MotionDetector()
    d.check(still, 0)
    assert not d.check(still, 1).motion


def test_person_sized_change_is_motion_with_position():
    d = MotionDetector()
    d.check(still, 0)
    r = d.check(with_box(40, 100, 120, 150), 1)  # right side of the picture
    assert r.motion
    assert r.x > 0.7
    assert 0.4 < r.y < 0.75


def test_tiny_change_below_medium_threshold():
    d = MotionDetector()
    d.check(still, 0)
    assert not d.check(with_box(0, 5, 0, 5), 1).motion


def test_high_sensitivity_catches_smaller_change():
    box = with_box(0, 12, 0, 12)  # 144 px = 0.75% of 19200
    for sensitivity, expected in (("medium", False), ("high", True)):
        d = MotionDetector(sensitivity)
        d.check(still, 0)
        assert d.check(box, 1).motion is expected


def test_ignored_cells_are_not_watched():
    d = MotionDetector(ignored=frozenset({4, 8, 12}))  # right column
    d.check(still, 0)
    assert not d.check(with_box(0, 120, 125, 160), 1).motion


def test_all_cells_ignored_never_moves():
    d = MotionDetector(ignored=frozenset(range(1, 13)))
    d.check(still, 0)
    assert not d.check(with_box(0, 120, 0, 160, 255), 1).motion


def test_brightness_jump_is_light_change():
    d = MotionDetector()
    d.check(still, 0)
    r = d.check(np.full((120, 160), 160, np.uint8), 1)
    assert r.light_change
    assert not r.motion


def test_whole_frame_change_is_light_change():
    d = MotionDetector()
    d.check(still, 0)
    noisy = still.copy()
    noisy[:, ::2] = 200  # half the picture, mean +50
    assert d.check(noisy, 1).light_change


def test_settles_after_light_change():
    d = MotionDetector()
    d.check(still, 0)
    bright = np.full((120, 160), 160, np.uint8)
    d.check(bright, 1)
    assert not d.check(with_box(40, 100, 0, 40, 250, base=bright), 2).motion  # still settling
    d.check(bright, 4.5)
    assert d.check(with_box(40, 100, 0, 40, 250, base=bright), 5.5).motion


def test_set_ignored_applies_immediately():
    d = MotionDetector()
    d.check(still, 0)
    d.set_ignored(frozenset(range(1, 13)))
    assert not d.check(with_box(40, 100, 120, 150), 1).motion


def test_reset_takes_a_new_reference():
    d = MotionDetector()
    d.check(still, 0)
    d.reset()
    assert not d.check(with_box(40, 100, 120, 150), 1).motion


def test_motion_cell_is_the_busiest_watched_cell():
    from mamaev_watchdog.motion import MotionDetector

    still = np.full((120, 160), 100, np.uint8)
    moved = still.copy()
    moved[0:30, 0:35] = 200  # a big movement in cell 1
    moved[100:110, 140:160] = 200  # a smaller one in cell 12
    d = MotionDetector("high")
    d.check(still, 0.0)
    result = d.check(moved, 0.5)
    assert result.motion and result.cell == 1
    d = MotionDetector("high", ignored=frozenset({1}))
    d.check(still, 0.0)
    assert d.check(moved, 0.5).cell == 12
