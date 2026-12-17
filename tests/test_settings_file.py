import os
import stat

import pytest

from mamaev_watchdog.settings_file import read_value, update_value


def test_update_replaces_only_that_line(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("# c\nWATCHDOG_BOT_TOKEN=1:x\nWATCHDOG_GUARD_IGNORE_CELLS=1\nZ=2\n")
    p.chmod(0o600)
    update_value(p, "WATCHDOG_GUARD_IGNORE_CELLS", "9,10")
    assert p.read_text() == "# c\nWATCHDOG_BOT_TOKEN=1:x\nWATCHDOG_GUARD_IGNORE_CELLS=9,10\nZ=2\n"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_update_appends_when_missing_and_no_trailing_newline(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("A=1")
    update_value(p, "B", "2")
    assert p.read_text() == "A=1\nB=2\n"


def test_update_value_is_atomic_on_failure(tmp_path, monkeypatch):
    p = tmp_path / "w.env"
    p.write_text("A=1\n")

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        update_value(p, "A", "2")
    assert p.read_text() == "A=1\n"
    assert list(tmp_path.iterdir()) == [p]


def test_read_value(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("A = '1'\n")
    assert read_value(p, "A") == "1"
    assert read_value(p, "B") is None
    assert read_value(tmp_path / "x", "A") is None
