import asyncio

import pytest
from fakes import FakeTime

from mamaev_watchdog.snooze import Held, Snooze

LENGTH = 15 * 60


@pytest.fixture
def fake_time():
    return FakeTime()


@pytest.fixture
def ended():
    return []


def make(fake_time, length=LENGTH):
    return Snooze(length, clock=fake_time.clock, sleep=fake_time.sleep)


def recorder(ended):
    async def on_end(held):
        ended.append(held)

    return on_end


def test_not_snoozed_at_first(fake_time):
    snooze = make(fake_time)
    assert not snooze.active
    assert snooze.until is None and snooze.task is None
    assert snooze.hold_motion() is False
    assert snooze.hold_tamper(True) is False
    assert snooze.held == Held()


async def test_start_snoozes_for_the_length(fake_time, ended):
    snooze = make(fake_time)
    snooze.start(recorder(ended))
    assert snooze.active
    assert snooze.until == fake_time.now + LENGTH
    await fake_time.advance(LENGTH - 1)
    assert snooze.active and ended == []


async def test_timer_ends_the_snooze_and_reports_what_was_held(fake_time, ended):
    snooze = make(fake_time)
    snooze.start(recorder(ended))
    task = snooze.task
    assert snooze.hold_motion() and snooze.hold_motion()
    assert snooze.hold_tamper(True)
    await fake_time.advance(LENGTH)
    await task
    assert ended == [Held(motion=2, blocked=1, blind_open=True)]
    assert not snooze.active
    assert snooze.until is None and snooze.task is None and snooze.held == Held()


async def test_held_sees_pairs_with_held_blind(fake_time, ended):
    snooze = make(fake_time)
    snooze.start(recorder(ended))
    assert snooze.hold_tamper(False) is False  # no held blind: the "sees" goes out
    assert snooze.hold_tamper(True) is True
    assert snooze.hold_tamper(False) is True  # held back with its blind
    assert snooze.held == Held(blocked=1, blind_open=False)
    assert snooze.hold_tamper(False) is False


async def test_restart_keeps_what_was_held_and_restarts_the_time(fake_time, ended):
    snooze = make(fake_time)
    snooze.start(recorder(ended))
    first = snooze.task
    snooze.hold_motion()
    await fake_time.advance(LENGTH - 60)
    snooze.start(recorder(ended))
    assert snooze.until == fake_time.now + LENGTH
    await fake_time.advance(120)  # past the first snooze's end
    assert first.cancelled()
    assert ended == []
    task = snooze.task
    await fake_time.advance(LENGTH)
    await task
    assert ended == [Held(motion=1)]


async def test_start_after_it_ran_out_holds_nothing_old(fake_time, ended):
    snooze = make(fake_time)
    snooze.start(recorder(ended))
    snooze.hold_motion()
    fake_time.now += LENGTH  # ran out, the timer hasn't run yet
    assert not snooze.active
    assert snooze.hold_motion() is False
    snooze.start(recorder(ended))
    assert snooze.held == Held()


async def test_end_is_quiet(fake_time, ended):
    snooze = make(fake_time)
    snooze.start(recorder(ended))
    task = snooze.task
    snooze.hold_motion()
    snooze.end()
    await fake_time.advance(LENGTH * 2)
    assert task.cancelled()
    assert ended == []
    assert not snooze.active and snooze.held == Held() and snooze.task is None


async def test_end_inside_on_end_does_not_cancel_the_timer(fake_time):
    snooze = make(fake_time)
    finished = []

    async def on_end(held):
        snooze.end()  # stop_guarding while the summary is being sent
        await asyncio.sleep(0)
        finished.append(held)

    snooze.start(on_end)
    task = snooze.task
    await fake_time.advance(LENGTH)
    await task
    assert finished == [Held()]


def test_length_is_kept(fake_time):
    snooze = make(fake_time, length=20 * 60)
    assert snooze.length_s == 1200
