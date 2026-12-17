from mamaev_watchdog.alerts import ALERT_WINDOW_S, StrangerAlerts, format_alert


def test_window_is_an_hour():
    assert ALERT_WINDOW_S == 3600.0


def test_first_attempt_alerts():
    assert StrangerAlerts().record(7, 0.0) == 1


def test_alerts_rate_limited_per_stranger():
    a = StrangerAlerts()
    assert a.record(7, 0) == 1
    assert [a.record(7, t) for t in range(1, 100)] == [None] * 99
    assert a.record(7, 3601) == 100  # 99 suppressed + this one
    assert a.record(8, 5) == 1  # other strangers are separate


def test_count_restarts_after_an_alert():
    a = StrangerAlerts()
    a.record(7, 0)
    a.record(7, 10)
    assert a.record(7, 3601) == 2
    assert a.record(7, 3700) is None
    assert a.record(7, 7202) == 2


def test_format_alert_full():
    assert (
        format_alert(123, "someone", "Some One", 1)
        == "Someone else tried to use Watchdog. User ID: 123, username: @someone, name: Some One."
    )


def test_format_alert_minimal_with_count():
    assert (
        format_alert(123, None, None, 14)
        == "Someone else tried to use Watchdog. User ID: 123. Tried 14 times since the last alert."
    )


def test_format_alert_uses_name():
    assert format_alert(1, None, None, 1, name="Front Door").startswith(
        "Someone else tried to use Front Door."
    )
