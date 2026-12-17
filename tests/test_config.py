import pytest

from mamaev_watchdog.config import Config, ConfigError, load_config

BASE = {"WATCHDOG_BOT_TOKEN": "123:abc", "WATCHDOG_ALLOWED_USER_ID": "42"}


def test_loads_required_and_defaults():
    assert load_config(BASE) == Config(
        bot_token="123:abc", allowed_user_id=42, night_lux_threshold=120.0, log_level="INFO"
    )


def test_loads_optional_values():
    cfg = load_config(
        {**BASE, "WATCHDOG_NIGHT_LUX_THRESHOLD": "12.5", "WATCHDOG_LOG_LEVEL": "debug"}
    )
    assert cfg.night_lux_threshold == 12.5
    assert cfg.log_level == "DEBUG"


def test_strips_whitespace():
    cfg = load_config({"WATCHDOG_BOT_TOKEN": " 123:abc ", "WATCHDOG_ALLOWED_USER_ID": " 42 "})
    assert cfg.bot_token == "123:abc"
    assert cfg.allowed_user_id == 42


@pytest.mark.parametrize("missing", ["WATCHDOG_BOT_TOKEN", "WATCHDOG_ALLOWED_USER_ID"])
def test_missing_required_key_names_it(missing):
    env = {k: v for k, v in BASE.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        load_config(env)


def test_blank_token_is_missing():
    with pytest.raises(ConfigError, match="WATCHDOG_BOT_TOKEN"):
        load_config({**BASE, "WATCHDOG_BOT_TOKEN": "  "})


@pytest.mark.parametrize(
    "key,value",
    [("WATCHDOG_ALLOWED_USER_ID", "abc"), ("WATCHDOG_NIGHT_LUX_THRESHOLD", "dark")],
)
def test_bad_number_names_key(key, value):
    with pytest.raises(ConfigError, match=key):
        load_config({**BASE, key: value})


def test_invalid_log_level_names_key():
    with pytest.raises(ConfigError, match="WATCHDOG_LOG_LEVEL"):
        load_config({**BASE, "WATCHDOG_LOG_LEVEL": "loud"})


@pytest.mark.parametrize("value", ["nan", "inf", "-1"])
def test_threshold_must_be_finite_and_not_negative(value):
    with pytest.raises(ConfigError, match="WATCHDOG_NIGHT_LUX_THRESHOLD"):
        load_config({**BASE, "WATCHDOG_NIGHT_LUX_THRESHOLD": value})


@pytest.mark.parametrize("value", ["0", "000000000", "-5"])
def test_user_id_must_be_positive(value):
    with pytest.raises(ConfigError, match="WATCHDOG_ALLOWED_USER_ID"):
        load_config({**BASE, "WATCHDOG_ALLOWED_USER_ID": value})


def test_example_token_placeholder_is_rejected():
    with pytest.raises(ConfigError, match="WATCHDOG_BOT_TOKEN"):
        load_config({**BASE, "WATCHDOG_BOT_TOKEN": "123456789:replace-with-your-bot-token"})


def test_guard_defaults():
    c = load_config(BASE)
    assert (c.guard_check_seconds, c.guard_sensitivity) == (0.5, "medium")


@pytest.mark.parametrize("value", ["0.1", "61", "fast", "nan"])
def test_bad_check_seconds(value):
    with pytest.raises(ConfigError, match="WATCHDOG_GUARD_CHECK_SECONDS"):
        load_config({**BASE, "WATCHDOG_GUARD_CHECK_SECONDS": value})


def test_bad_sensitivity():
    with pytest.raises(ConfigError, match="WATCHDOG_GUARD_SENSITIVITY"):
        load_config({**BASE, "WATCHDOG_GUARD_SENSITIVITY": "max"})


def test_sensitivity_case_insensitive():
    c = load_config({**BASE, "WATCHDOG_GUARD_SENSITIVITY": "High"})
    assert c.guard_sensitivity == "high"


def test_health_check_minutes_default():
    assert load_config(BASE).health_check_minutes == 60


def test_health_check_minutes_set():
    assert load_config({**BASE, "WATCHDOG_HEALTH_CHECK_MINUTES": "15"}).health_check_minutes == 15


@pytest.mark.parametrize("bad", ["0", "1441", "abc", "nan", "-5"])
def test_health_check_minutes_rejects_bad(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_HEALTH_CHECK_MINUTES"):
        load_config({**BASE, "WATCHDOG_HEALTH_CHECK_MINUTES": bad})


def test_tamper_settings_defaults():
    c = load_config(BASE)
    assert c.tamper_blocked_percent == 80 and c.tamper_seconds == 10


@pytest.mark.parametrize("value", ["20", "100", "65.5"])
def test_tamper_blocked_percent_accepts(value):
    c = load_config({**BASE, "WATCHDOG_TAMPER_BLOCKED_PERCENT": value})
    assert c.tamper_blocked_percent == float(value)


@pytest.mark.parametrize("bad", ["19", "101", "abc", "nan", "-1"])
def test_tamper_blocked_percent_rejects(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_TAMPER_BLOCKED_PERCENT"):
        load_config({**BASE, "WATCHDOG_TAMPER_BLOCKED_PERCENT": bad})


@pytest.mark.parametrize("value", ["10", "600", "45"])
def test_tamper_seconds_accepts(value):
    assert load_config({**BASE, "WATCHDOG_TAMPER_SECONDS": value}).tamper_seconds == float(value)


@pytest.mark.parametrize("bad", ["9", "601", "abc", "inf", "0"])
def test_tamper_seconds_rejects(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_TAMPER_SECONDS"):
        load_config({**BASE, "WATCHDOG_TAMPER_SECONDS": bad})


def test_snooze_minutes_default_and_set():
    assert load_config(BASE).snooze_minutes == 15
    assert load_config({**BASE, "WATCHDOG_SNOOZE_MINUTES": "45"}).snooze_minutes == 45


@pytest.mark.parametrize("bad", ["0", "1441", "abc", "nan"])
def test_snooze_minutes_rejects(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_SNOOZE_MINUTES"):
        load_config({**BASE, "WATCHDOG_SNOOZE_MINUTES": bad})


def test_camera_tuning_defaults_to_ov5647_noir():
    assert load_config(BASE).camera_tuning == "ov5647_noir.json"


def test_camera_tuning_is_read():
    config = load_config({**BASE, "WATCHDOG_CAMERA_TUNING": "imx708.json"})
    assert config.camera_tuning == "imx708.json"


@pytest.mark.parametrize("bad", ["imx708", "../x.json", "a b.json"])
def test_camera_tuning_must_be_a_json_file_name(bad):
    with pytest.raises(ConfigError, match="WATCHDOG_CAMERA_TUNING"):
        load_config({**BASE, "WATCHDOG_CAMERA_TUNING": bad})


@pytest.mark.parametrize(
    "raw,expected", [("", False), ("yes", True), ("NO", False), ("1", True), ("off", False)]
)
def test_night_long_exposure(raw, expected):
    config = load_config({**BASE, "WATCHDOG_NIGHT_LONG_EXPOSURE": raw})
    assert config.night_long_exposure is expected


def test_night_long_exposure_rejects_other_words():
    with pytest.raises(ConfigError, match="WATCHDOG_NIGHT_LONG_EXPOSURE"):
        load_config({**BASE, "WATCHDOG_NIGHT_LONG_EXPOSURE": "maybe"})
