import random

import pytest

from mamaev_watchdog.eyes.animator import MAX_QUEUE, STATUS_TIMEOUT_S, Animator
from mamaev_watchdog.eyes.render import Scene
from mamaev_watchdog.eyes.settings import EyesSettings
from mamaev_watchdog.link import Event, Status

SETTINGS = EyesSettings(sleep_minutes=10)


def make(now=0.0, seed=1):
    a = Animator(SETTINGS, now=now, rng=random.Random(seed))
    a.handle(Status(True), now)
    return a


def run(a, start, end, step=0.05, alive=True, guarding=False, telegram_ok=True):
    """Step time from start to end, sending a status every 5 s when alive."""
    scenes = []
    t = start
    next_status = start
    while t <= end + 1e-9:
        if alive and t >= next_status:
            a.handle(Status(telegram_ok, guarding=guarding), t)
            next_status += 5.0
        scenes.append((t, a.scene(t)))
        t = round(t + step, 6)
    return scenes


def signatures(scenes):
    """Collapse scenes into the sequence of recognisable reactions."""
    out = []
    for _, s in scenes:
        if s.shape == "squint" and s.colour == "warning":
            sig = "stranger"
        elif s.shape == "happy":
            sig = "help"
        elif s.overlay == "?":
            sig = "unknown"
        elif s.flash:
            sig = "photo"
        else:
            continue
        if not out or out[-1] != sig:
            out.append(sig)
    return out


def test_constants():
    assert (STATUS_TIMEOUT_S, MAX_QUEUE) == (15.0, 3)


def test_starts_awake_with_open_eyes():
    a = make()
    assert a.mode(0) == "awake"
    assert a.scene(0).shape == "open"


def test_blinks_within_8_seconds():
    assert any(s.shape == "closed" for _, s in run(make(), 0, 8))


def test_gaze_changes_within_6_seconds():
    gazes = {(round(s.gx, 2), round(s.gy, 2)) for _, s in run(make(), 0, 6) if s.shape == "open"}
    assert len(gazes) > 1


def test_falls_asleep_after_sleep_minutes():
    a = make()
    run(a, 0, 599, step=0.5)
    assert a.mode(599) == "awake"
    run(a, 599, 603, step=0.05)
    assert a.mode(603) == "asleep"
    assert a.scene(603).shape == "closed"


def test_asleep_shows_floating_z():
    a = make()
    run(a, 0, 603, step=0.5)
    scenes = run(a, 603, 610)
    assert any(s.overlay in ("z", "Z") and s.colour == "dim" for _, s in scenes)


def test_status_does_not_reset_sleep_timer():
    a = make()
    run(a, 0, 605, step=0.5)  # statuses every 5 s all along
    assert a.mode(605) == "asleep"


def test_event_wakes_and_plays_photo():
    a = make()
    run(a, 0, 603, step=0.5)
    a.handle(Event("status"), 603)
    scenes = run(a, 603, 610)
    shapes = [s.shape for _, s in scenes]
    assert "wide" in shapes
    wide_at = shapes.index("wide")
    assert any(s.flash for _, s in scenes[wide_at:])
    assert a.mode(610) == "awake"


def test_event_resets_sleep_timer():
    a = make()
    run(a, 0, 500, step=0.5)
    a.handle(Event("help"), 500)
    run(a, 500, 1000, step=0.5)
    assert a.mode(1000) == "awake"
    run(a, 1000, 1104, step=0.5)
    assert a.mode(1104) == "asleep"


def test_help_shows_happy_eyes():
    a = make()
    a.handle(Event("help"), 1)
    assert any(s.shape == "happy" for _, s in run(a, 1, 4))


def test_unknown_shows_question_mark():
    a = make()
    a.handle(Event("unknown"), 1)
    assert any(s.overlay == "?" for _, s in run(a, 1, 4))


def test_stranger_squints_in_warning_colour():
    a = make()
    a.handle(Event("stranger"), 1)
    assert any(s.shape == "squint" and s.colour == "warning" for _, s in run(a, 1, 3))


def test_queue_keeps_newest_three():
    a = make()
    a.handle(Event("status"), 1)
    run(a, 1, 1.2)
    for i, name in enumerate(["help", "unknown", "stranger", "help", "unknown"]):
        a.handle(Event(name), 1.2 + i * 0.01)
    assert signatures(run(a, 1.25, 30)) == ["photo", "stranger", "help", "unknown"]


def test_no_status_means_down_after_15_s():
    a = Animator(SETTINGS, now=0, rng=random.Random(1))
    run(a, 0, 14, alive=False)
    assert a.mode(14) == "awake"
    assert a.mode(16) == "down"
    assert a.scene(16) == Scene(shape="x", colour="error")


def test_status_down_shows_x_immediately():
    a = make()
    a.handle(Status(False), 3)
    assert a.mode(3) == "down"
    assert a.scene(3) == Scene(shape="x", colour="error")


def test_down_overrides_sleep():
    a = make()
    run(a, 0, 603, step=0.5)
    assert a.mode(603) == "asleep"
    run(a, 603, 620, alive=False)
    assert a.mode(620) == "down"


def test_status_ok_recovers_from_down():
    a = make()
    a.handle(Status(False), 3)
    a.scene(3)
    a.handle(Status(True), 4)
    run(a, 4, 6)
    assert a.mode(6) == "awake"
    assert a.scene(6).shape != "x"


def test_events_while_down_are_not_queued():
    a = make()
    a.handle(Status(False), 3)
    a.handle(Event("help"), 4)
    a.handle(Status(True), 5)
    assert "help" not in signatures(run(a, 5, 10))


def test_animating_false_sometimes_when_idle():
    a = make()
    flags = []
    for i in range(160):  # 0..8 s
        t = i * 0.05
        a.scene(t)
        flags.append(a.animating(t))
    assert not all(flags)
    assert any(flags)


# -- guard mode ----------------------------------------------------------------

from mamaev_watchdog.eyes.render import BIG_BANG  # noqa: E402

STERN = {"angry", "angry-half"}  # the guarding look


def guarding_animator(seed=1):
    a = make(seed=seed)
    a.handle(Status(True, guarding=True), 0)
    a.handle(Event("guard"), 0)
    run(a, 0, 2, guarding=True)
    return a


def test_guarding_shows_stern():
    a = guarding_animator()
    assert {s.shape for _, s in run(a, 2, 6, guarding=True)} <= STERN | {"closed"}
    assert a.mode(6) == "guarding"


def test_guarding_never_sleeps():
    a = guarding_animator()
    run(a, 2, 700, step=0.5, guarding=True)
    assert a.mode(700) == "guarding"


def test_guarding_sweeps():
    a = guarding_animator()
    gx = [s.gx for _, s in run(a, 2, 12, guarding=True) if s.shape == "angry"]
    assert min(gx) < -0.4 and max(gx) > 0.4


def test_telegram_down_while_guarding_shows_big_bang():
    a = guarding_animator()
    a.handle(Status(False, guarding=True), 2)
    scene = a.scene(2)
    assert a.mode(2) == "guarding"
    assert scene.overlay == BIG_BANG
    assert scene.overlay_colour == "error"


def test_telegram_down_while_resting_is_x():
    a = make()
    a.handle(Status(False, guarding=False), 2)
    assert a.mode(2) == "down"
    assert a.scene(2) == Scene(shape="x", colour="error")


def test_no_status_while_guarding_is_x():
    a = guarding_animator()
    run(a, 2, 18, alive=False)
    assert a.mode(18) == "down"


def test_motion_burst_flashes_and_looks():
    # Motion on the right of the camera picture is on the screen's left as seen
    # from in front of it, so the pupils move left (mirrored) to look at the person.
    a = guarding_animator()
    a.handle(Event("motion", x=0.9, y=0.5, burst=True), 2)
    scenes = run(a, 2, 5, guarding=True)
    flash_at = next(i for i, (_, s) in enumerate(scenes) if s.flash)
    assert any(s.gx < -0.5 for _, s in scenes[flash_at:])


def test_motion_follow_moves_pupils():
    a = guarding_animator()
    a.handle(Event("motion", x=0.1, y=0.5, burst=False), 2)
    assert any(s.gx > 0.5 for _, s in run(a, 2, 3, guarding=True))  # mirrored


def test_back_to_sweep_after_motion_stops():
    a = guarding_animator()
    a.handle(Event("motion", x=0.05, y=0.5, burst=False), 2)  # looks right (mirrored)
    run(a, 2, 6, guarding=True)
    gx = [s.gx for _, s in run(a, 6, 16, guarding=True) if s.shape == "angry"]
    assert min(gx) < -0.4


def test_events_still_play_with_big_bang():
    a = guarding_animator()
    a.handle(Status(False, guarding=True), 2)
    a.handle(Event("help"), 2)
    assert any(s.shape == "happy" for _, s in run(a, 2, 5, guarding=True, telegram_ok=False))


def test_rest_event_relaxes():
    a = guarding_animator()
    a.handle(Status(True, guarding=False), 2)
    a.handle(Event("rest"), 2)
    scenes = run(a, 2, 4)
    assert scenes[-1][1].shape in {"open", "half", "closed"}
    assert a.mode(4) == "awake"


def test_status_event_plays_photo_reaction():
    a = guarding_animator()
    a.handle(Event("status"), 2)
    assert any(s.flash for _, s in run(a, 2, 4, guarding=True))


def test_motion_low_in_the_picture_looks_clearly_down():
    a = guarding_animator()
    a.handle(Event("motion", x=0.5, y=0.75, burst=False), 2)
    assert any(s.gy > 0.8 for _, s in run(a, 2, 3, guarding=True))


def test_motion_high_in_the_picture_looks_clearly_up():
    a = guarding_animator()
    a.handle(Event("motion", x=0.5, y=0.25, burst=False), 2)
    assert any(s.gy < -0.8 for _, s in run(a, 2, 3, guarding=True))


# -- pupils and iris react to light ---------------------------------------------

from mamaev_watchdog.eyes.animator import ANGRY_IRIS, light_amount  # noqa: E402


def test_light_amount_curve():
    assert light_amount(None, 100, 300) == 0.0
    assert light_amount(63, 100, 300) == 0.0  # the owner's dark room
    assert light_amount(300, 100, 300) == 1.0  # the lamp is on
    assert light_amount(5000, 100, 300) == 1.0
    assert light_amount(173.2, 100, 300) == pytest.approx(0.5, abs=0.01)  # halfway on a log scale


def _settled(lux, guarding=True, settings=SETTINGS):
    a = Animator(settings, now=0, rng=random.Random(1))
    for t in range(0, 12):
        a.handle(Status(True, guarding=guarding, light=lux), t)
        a.scene(t)
    return a.scene(12)


def test_bright_room_shrinks_pupil_and_iris_while_guarding():
    scene = _settled(2000)
    assert scene.pupil_r == pytest.approx(ANGRY_IRIS["pupil_r"] * 0.4, abs=0.05)
    assert scene.iris_r == pytest.approx(ANGRY_IRIS["iris_r"] * 0.7, abs=0.05)


def test_dark_room_keeps_current_sizes():
    scene = _settled(63)
    assert scene.pupil_r == pytest.approx(ANGRY_IRIS["pupil_r"], abs=0.05)
    assert scene.iris_r == pytest.approx(ANGRY_IRIS["iris_r"], abs=0.05)


def test_resting_eyes_react_the_same_way():
    a = Animator(SETTINGS, now=0, rng=random.Random(1))
    open_scenes = []
    for i in range(240):
        t = i * 0.05
        a.handle(Status(True, guarding=False, light=2000), t)
        sc = a.scene(t)
        if sc.shape == "open":
            open_scenes.append(sc)
    scene = open_scenes[-1]
    assert scene.pupil_r == pytest.approx(2.2 * 0.4, abs=0.05)
    assert scene.iris_r == pytest.approx(5.0 * 0.7, abs=0.05)


def test_size_settings_are_used():
    settings = EyesSettings(pupil_bright_size=0.6, iris_bright_size=0.9)
    scene = _settled(2000, settings=settings)
    assert scene.pupil_r == pytest.approx(ANGRY_IRIS["pupil_r"] * 0.6, abs=0.05)
    assert scene.iris_r == pytest.approx(ANGRY_IRIS["iris_r"] * 0.9, abs=0.05)


def test_light_levels_settings_are_used():
    settings = EyesSettings(pupil_dark_lux=1000, pupil_bright_lux=5000)
    assert _settled(275, settings=settings).pupil_r == pytest.approx(
        ANGRY_IRIS["pupil_r"], abs=0.05
    )


def test_sizes_adjust_gradually():
    a = make()
    a.handle(Status(True, guarding=True, light=60), 0)
    run(a, 0, 3, guarding=True)
    a.handle(Status(True, guarding=True, light=2000), 3)
    assert a.scene(3.1).iris_r > a.scene(6).iris_r


def test_light_changes_are_logged(caplog):
    import logging

    a = make()
    with caplog.at_level(logging.INFO, logger="mamaev_watchdog.eyes.animator"):
        a.handle(Status(True, light=63), 1)
        a.handle(Status(True, light=64), 2)  # small change: not logged
        a.handle(Status(True, light=275), 3)
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0].startswith("Light level 63 lux")
    assert lines[1].startswith("Light level 275 lux")
    assert len(lines) == 2


# -- blind camera ---------------------------------------------------------------

from mamaev_watchdog.eyes.render import BIG_QUESTION  # noqa: E402


def blind_animator(telegram_ok=True, guarding=True):
    a = guarding_animator()
    a.handle(Status(telegram_ok, guarding=guarding, blind=True), 2.0)
    return a


def test_blind_guarding_shows_question_and_darts():
    a = blind_animator()
    s1, s2 = a.scene(3.0), a.scene(3.7)
    assert s1.overlay == BIG_QUESTION and s1.shape in STERN
    assert (s1.gx, s1.gy) != (s2.gx, s2.gy)


def test_blind_gaze_moves_vertically_too():
    a = blind_animator()
    gys = {round(a.scene(3.0 + t * 0.6 + 0.01).gy, 2) for t in range(20)}
    assert len(gys) > 3


def test_no_telegram_bang_beats_question():
    a = blind_animator(telegram_ok=False)
    assert a.scene(3.0).overlay == BIG_BANG


def test_blind_ignored_when_resting():
    a = make()
    a.handle(Status(True, guarding=False, blind=True), 0.0)
    assert a.scene(1.0).overlay != BIG_QUESTION


def test_seeing_again_returns_to_sweep():
    a = blind_animator()
    a.scene(3.0)
    a.handle(Status(True, guarding=True, blind=False), 4.0)
    assert a.scene(5.0).overlay == ""


def test_rest_clears_blind():
    a = blind_animator()
    a.handle(Event("rest"), 3.0)
    assert a.blind is False
