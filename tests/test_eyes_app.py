import pytest

from mamaev_watchdog.eyes.app import EscTracker, colour_spec, layout


def test_esc_twice_within_window():
    t = EscTracker()
    assert not t.press(0.0)
    assert t.press(0.8)


def test_esc_twice_too_slow():
    t = EscTracker()
    assert not t.press(0.0)
    assert not t.press(1.5)
    assert t.press(2.0)


def test_layout_centres_block():
    assert layout(22, 80) == ((22 - 17) // 2, (80 - 77) // 2)


def test_layout_too_small_returns_none():
    assert layout(16, 80) is None
    assert layout(22, 76) is None


@pytest.mark.parametrize(
    "colour,role,expected",
    [
        ("light-blue", "normal", ("blue", True)),
        ("light-blue", "dim", ("blue", False)),
        ("cyan", "normal", ("cyan", False)),
        ("white", "normal", ("white", True)),
        ("white", "dim", ("white", False)),
        ("green", "error", ("red", True)),
        ("green", "warning", ("yellow", True)),
        ("green", "flash", ("white", True)),
    ],
)
def test_colour_spec(colour, role, expected):
    assert colour_spec(role, colour) == expected


def test_app_module_imports_without_a_terminal():
    import mamaev_watchdog.eyes.app  # noqa: F401


def test_overlay_rows_use_overlay_colour():
    from mamaev_watchdog.eyes.app import row_attr
    from mamaev_watchdog.eyes.render import Scene

    attrs = {"normal": 1, "error": 2}
    scene = Scene(overlay="!", overlay_colour="error")
    assert row_attr(0, scene, attrs) == 2
    assert row_attr(5, scene, attrs) == 1
    assert row_attr(0, Scene(), attrs) == 1


def test_logs_go_to_the_journal_not_a_file():
    import logging.handlers
    import socket
    import tempfile
    from pathlib import Path

    from mamaev_watchdog.eyes.app import SYSLOG_IDENT, make_log_handler

    path = Path(tempfile.mkdtemp(dir="/tmp")) / "log.sock"  # short path for a Unix socket
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(path))
    handler = make_log_handler(str(path))
    assert isinstance(handler, logging.handlers.SysLogHandler)
    assert handler.ident == SYSLOG_IDENT
    handler.close()
    sock.close()


def test_no_journal_socket_means_no_log_file(tmp_path):
    import logging

    from mamaev_watchdog.eyes.app import make_log_handler

    assert isinstance(make_log_handler(str(tmp_path / "missing")), logging.NullHandler)
