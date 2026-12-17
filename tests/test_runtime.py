import asyncio
from unittest.mock import MagicMock

import pytest
from fakes import OWNER, FakeManager, FakeSender

from mamaev_watchdog.config import Config
from mamaev_watchdog.guard import guard_loop
from mamaev_watchdog.motion import THRESHOLDS
from mamaev_watchdog.names import DEFAULT_NAME
from mamaev_watchdog.photo import CAMERA_TIMEOUT_S
from mamaev_watchdog.runtime import (
    PI_READ_TIMEOUT_S,
    STATE_KEY,
    BotState,
    bot_state,
    new_bot_state,
)
from mamaev_watchdog.snooze import Snooze


def make(**overrides) -> BotState:
    config = Config(
        bot_token="1:x",
        allowed_user_id=OWNER,
        guard_check_seconds=2.0,
        health_check_minutes=15,
        tamper_blocked_percent=60,
        tamper_seconds=30,
        snooze_minutes=20,
        guard_sensitivity="high",
    )
    return new_bot_state(config, FakeManager(), MagicMock(), **overrides)


def test_new_bot_state_takes_the_settings():
    state = make()
    assert state.allowed_user_id == OWNER
    assert state.check_seconds == 2.0
    assert state.health_check_s == 900
    assert state.watch.blocked_share == 0.6
    assert state.watch.blind_after_s == 30
    assert state.snooze.length_s == 1200
    assert state.detector.threshold == THRESHOLDS["high"]


def test_new_bot_state_starts_resting_with_defaults():
    state = make()
    assert state.guard_state.guarding is False
    assert state.guard_task is None and state.guard_ctx is None
    assert state.heartbeat_task is None and state.health_task is None
    assert state.blind_retry_task is None and state.snooze.task is None
    assert state.name == DEFAULT_NAME
    assert state.ignored == frozenset()
    assert state.ignore_warning == "" and state.name_warning == ""
    assert state.new_boot is False
    assert state.outbox.waiting == []
    assert state.capture_timeout_s == CAMERA_TIMEOUT_S
    assert state.pi_read_timeout_s == PI_READ_TIMEOUT_S
    assert state.guard_loop is guard_loop
    assert isinstance(state.capture_lock, asyncio.Lock)


def test_overrides_replace_fields():
    eyes, snooze = FakeSender(), Snooze(60)
    state = make(eyes=eyes, snooze=snooze, capture_timeout_s=0.05)
    assert state.eyes is eyes and state.snooze is snooze
    assert state.capture_timeout_s == 0.05


def test_unknown_override_is_an_error():
    with pytest.raises(TypeError):
        make(snooze_s=60)


def test_each_state_gets_its_own_parts():
    first, second = make(), make()
    assert first.outbox is not second.outbox
    assert first.capture_lock is not second.capture_lock
    assert first.guard_state is not second.guard_state


def test_bot_state_reads_the_one_key():
    state = make()
    holder = MagicMock()
    holder.bot_data = {STATE_KEY: state}
    assert bot_state(holder) is state


def test_a_field_the_bot_does_not_have_cannot_be_set():
    state = make()
    with pytest.raises(AttributeError):
        state.snooze_s = 60
