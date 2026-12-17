import os
import stat
from datetime import UTC, datetime, timedelta

import pytest

from mamaev_watchdog.state import (
    FREEZE_LIMIT,
    FREEZE_WINDOW_S,
    GuardState,
    load_state,
    recent_freezes,
    record_freeze,
    save_state,
)


def test_constants():
    assert (FREEZE_LIMIT, FREEZE_WINDOW_S) == (3, 900.0)


def test_missing_is_resting(tmp_path):
    assert load_state(tmp_path / "s.json") == (GuardState(), "missing")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        '{"guarding": "yes"}',
        '{"guarding": true, "boot_id": 5}',
        '{"guarding": true, "freezes": ["x"]}',
    ],
)
def test_damaged_is_resting(tmp_path, text):
    p = tmp_path / "s.json"
    p.write_text(text)
    assert load_state(p) == (GuardState(), "damaged")


def test_round_trip(tmp_path):
    p = tmp_path / "d" / "s.json"
    t = datetime(2026, 12, 14, 21, 3, tzinfo=UTC)
    s = GuardState(guarding=True, freezes=[t], boot_id="b1")
    save_state(p, s)
    assert load_state(p) == (s, None)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_save_state_is_atomic_on_failure(tmp_path, monkeypatch):
    p = tmp_path / "s.json"
    save_state(p, GuardState(guarding=True))
    before = p.read_text()

    def fail(*args):
        raise OSError("x")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        save_state(p, GuardState())
    assert p.read_text() == before
    assert sorted(x.name for x in tmp_path.iterdir()) == ["s.json"]


def test_freezes_window():
    t0 = datetime(2026, 12, 14, 21, 0, tzinfo=UTC)
    s = GuardState()
    for minutes in (0, 5, 10):
        record_freeze(s, t0 + timedelta(minutes=minutes))
    assert recent_freezes(s, t0 + timedelta(minutes=10)) == 3
    assert recent_freezes(s, t0 + timedelta(minutes=16)) == 2  # minutes 5 and 10
    assert recent_freezes(s, t0 + timedelta(minutes=21)) == 1  # minute 10 only


def test_record_freeze_drops_old_entries():
    t0 = datetime(2026, 12, 14, 21, 0, tzinfo=UTC)
    s = GuardState(freezes=[t0 - timedelta(hours=2)])
    record_freeze(s, t0)
    assert s.freezes == [t0]


def test_boot_id_round_trip_and_old_files(tmp_path):
    p = tmp_path / "s.json"
    save_state(p, GuardState(boot_id="abc-123"))
    assert load_state(p)[0].boot_id == "abc-123"
    p.write_text('{"guarding": false, "last_seen": "2026-12-14T21:00:00+00:00", "freezes": []}')
    assert load_state(p) == (GuardState(), None)  # older files with last_seen still load


def test_last_seen_is_no_longer_saved(tmp_path):
    p = tmp_path / "s.json"
    save_state(p, GuardState(guarding=True))
    assert "last_seen" not in p.read_text()


def test_current_boot_id(tmp_path):
    from mamaev_watchdog.state import current_boot_id

    f = tmp_path / "boot_id"
    f.write_text("1234-abcd\n")
    assert current_boot_id(f) == "1234-abcd"
    assert current_boot_id(tmp_path / "missing") is None
