from mamaev_watchdog.guard import (
    BURST_GAP_S,
    BURST_SIZE,
    QUIET_S,
    START_DELAY_S,
    Action,
    GuardLogic,
)
from mamaev_watchdog.motion import MotionResult

M = MotionResult(True, 0.8, 0.5)
N = MotionResult(False)


def test_constants():
    assert (START_DELAY_S, BURST_SIZE, BURST_GAP_S, QUIET_S) == (10.0, 3, 1.0, 60.0)


def test_nothing_during_start_delay():
    assert GuardLogic(started=0).on_result(M, 9.9) == Action("none")


def test_first_motion_bursts():
    assert GuardLogic(started=0).on_result(M, 10) == Action("burst", 0.8, 0.5)


def test_no_burst_during_quiet_period():
    g = GuardLogic(0)
    g.on_result(M, 10)
    assert g.on_result(M, 11) == Action("follow", 0.8, 0.5)
    assert g.on_result(M, 60).kind == "follow"


def test_quiet_period_restarts_while_motion_continues():
    g = GuardLogic(0)
    g.on_result(M, 10)
    g.on_result(M, 60)
    assert g.on_result(M, 115).kind == "follow"


def test_new_burst_after_quiet_period():
    g = GuardLogic(0)
    g.on_result(M, 10)
    g.on_result(N, 30)
    assert g.on_result(M, 70).kind == "burst"


def test_no_motion_is_none():
    assert GuardLogic(0).on_result(N, 20) == Action("none")
