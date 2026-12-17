import pytest
from telegram.error import InvalidToken

import mamaev_watchdog.__main__ as entry

ENV = {"WATCHDOG_BOT_TOKEN": "123:secret-token", "WATCHDOG_ALLOWED_USER_ID": "42"}


class FakeApp:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.kwargs: dict = {}

    def run_polling(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error


@pytest.fixture
def run_main(monkeypatch):
    def run(app: FakeApp, env: dict | None = None) -> int:
        monkeypatch.setattr(entry.os, "environ", dict(env or ENV))
        monkeypatch.setattr(entry, "build_application", lambda config, camera: app)
        return entry.main()

    return run


def test_polling_waits_for_network_at_boot(run_main):
    app = FakeApp()
    assert run_main(app) == 0
    assert app.kwargs["bootstrap_retries"] == -1
    assert app.kwargs["timeout"] == 30
    assert app.kwargs["allowed_updates"] == ["message", "callback_query"]


def test_main_passes_camera_settings(run_main, monkeypatch):
    built: dict = {}

    class RecordingCamera:
        def __init__(self, lux_threshold, **kwargs):
            built["lux_threshold"] = lux_threshold
            built.update(kwargs)

    monkeypatch.setattr(entry, "CameraManager", RecordingCamera)
    env = {
        **ENV,
        "WATCHDOG_CAMERA_TUNING": "imx708.json",
        "WATCHDOG_NIGHT_LONG_EXPOSURE": "yes",
    }
    assert run_main(FakeApp(), env) == 0
    assert built["tuning_file"] == "imx708.json"
    assert built["night_long_exposure"] is True


def test_rejected_token_exits_2_without_printing_it(run_main, capsys):
    app = FakeApp(InvalidToken("The token `123:secret-token` was rejected by the server."))
    assert run_main(app) == 2
    err = capsys.readouterr().err
    assert "WATCHDOG_BOT_TOKEN" in err
    assert "secret-token" not in err


def test_debug_logging_never_logs_telegram_internals(run_main, monkeypatch):
    import logging

    root = logging.getLogger()
    monkeypatch.setattr(root, "level", logging.DEBUG)  # as on the Pi, where basicConfig sets it
    for name in ("telegram", "httpx", "httpcore"):
        monkeypatch.setattr(logging.getLogger(name), "level", logging.NOTSET)
    monkeypatch.setattr(entry.os, "environ", {**ENV, "WATCHDOG_LOG_LEVEL": "DEBUG"})
    monkeypatch.setattr(entry, "build_application", lambda config, camera: FakeApp())
    assert entry.main() == 0
    # python-telegram-bot logs the API URL (with the token) and full replies at DEBUG.
    for name in ("telegram", "httpx", "httpcore"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.INFO


def test_polling_asks_for_button_taps(run_main):
    app = FakeApp()
    assert run_main(app) == 0
    assert app.kwargs["allowed_updates"] == ["message", "callback_query"]
