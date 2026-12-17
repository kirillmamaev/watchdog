import pytest

from mamaev_watchdog.eyes.settings import EyesSettings, load_eyes_settings, parse_env_file


def test_defaults_when_file_missing(tmp_path):
    assert load_eyes_settings(tmp_path / "nope.env") == (EyesSettings(), [])


def test_reads_both_settings(tmp_path):
    p = tmp_path / "w.env"
    p.write_text(
        "WATCHDOG_BOT_TOKEN=1:x\nWATCHDOG_EYES_SLEEP_MINUTES=2.5\nWATCHDOG_EYES_COLOUR=Light-Green\n"
    )
    assert load_eyes_settings(p) == (EyesSettings(sleep_minutes=2.5, colour="light-green"), [])


@pytest.mark.parametrize("value", ["0", "-3", "soon", "nan", "inf"])
def test_bad_sleep_minutes_uses_default_with_warning(tmp_path, value):
    p = tmp_path / "w.env"
    p.write_text(f"WATCHDOG_EYES_SLEEP_MINUTES={value}\n")
    settings, warnings = load_eyes_settings(p)
    assert settings.sleep_minutes == 10.0
    assert "WATCHDOG_EYES_SLEEP_MINUTES" in warnings[0]


@pytest.mark.parametrize("value", ["red", "yellow", "purple"])
def test_bad_colour_uses_default_with_warning(tmp_path, value):
    p = tmp_path / "w.env"
    p.write_text(f"WATCHDOG_EYES_COLOUR={value}\n")
    settings, warnings = load_eyes_settings(p)
    assert settings.colour == "light-blue"
    assert "WATCHDOG_EYES_COLOUR" in warnings[0]


def test_warnings_never_contain_other_values(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("WATCHDOG_BOT_TOKEN=1:secret\nWATCHDOG_EYES_COLOUR=red\n")
    assert "secret" not in " ".join(load_eyes_settings(p)[1])


def test_parse_env_file_handles_comments_quotes_and_junk():
    text = "# c\n\nA = \"1\"\nB='2'\njunk\nC=3=4\n"
    assert parse_env_file(text) == {"A": "1", "B": "2", "C": "3=4"}


def test_pupil_light_defaults(tmp_path):
    settings, _ = load_eyes_settings(tmp_path / "nope.env")
    assert (settings.pupil_dark_lux, settings.pupil_bright_lux) == (100.0, 300.0)


def test_reads_pupil_light_settings(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("WATCHDOG_EYES_PUPIL_DARK_LUX=50\nWATCHDOG_EYES_PUPIL_BRIGHT_LUX=500\n")
    settings, warnings = load_eyes_settings(p)
    assert (settings.pupil_dark_lux, settings.pupil_bright_lux, warnings) == (50.0, 500.0, [])


@pytest.mark.parametrize(
    "dark,bright", [("0", "300"), ("dim", "300"), ("100", "-1"), ("300", "100"), ("200", "200")]
)
def test_bad_pupil_light_settings_use_defaults(tmp_path, dark, bright):
    p = tmp_path / "w.env"
    p.write_text(f"WATCHDOG_EYES_PUPIL_DARK_LUX={dark}\nWATCHDOG_EYES_PUPIL_BRIGHT_LUX={bright}\n")
    settings, warnings = load_eyes_settings(p)
    assert (settings.pupil_dark_lux, settings.pupil_bright_lux) == (100.0, 300.0)
    assert any("PUPIL" in w for w in warnings)


def test_bright_size_defaults(tmp_path):
    settings, _ = load_eyes_settings(tmp_path / "nope.env")
    assert (settings.pupil_bright_size, settings.iris_bright_size) == (0.4, 0.7)


def test_reads_bright_sizes(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("WATCHDOG_EYES_PUPIL_BRIGHT_SIZE=0.5\nWATCHDOG_EYES_IRIS_BRIGHT_SIZE=0.8\n")
    settings, warnings = load_eyes_settings(p)
    assert (settings.pupil_bright_size, settings.iris_bright_size, warnings) == (0.5, 0.8, [])


@pytest.mark.parametrize(
    "key", ["WATCHDOG_EYES_PUPIL_BRIGHT_SIZE", "WATCHDOG_EYES_IRIS_BRIGHT_SIZE"]
)
@pytest.mark.parametrize("value", ["0", "1.5", "big", "-0.2"])
def test_bad_bright_size_uses_default(tmp_path, key, value):
    p = tmp_path / "w.env"
    p.write_text(f"{key}={value}\n")
    settings, warnings = load_eyes_settings(p)
    assert (settings.pupil_bright_size, settings.iris_bright_size) == (0.4, 0.7)
    assert any(key in w for w in warnings)


def test_log_level_default_and_value(tmp_path):
    assert load_eyes_settings(tmp_path / "nope.env")[0].log_level == "INFO"
    p = tmp_path / "w.env"
    p.write_text("WATCHDOG_LOG_LEVEL=debug\n")
    assert load_eyes_settings(p) == (EyesSettings(log_level="DEBUG"), [])


def test_bad_log_level_uses_default(tmp_path):
    p = tmp_path / "w.env"
    p.write_text("WATCHDOG_LOG_LEVEL=loud\n")
    settings, warnings = load_eyes_settings(p)
    assert settings.log_level == "INFO"
    assert "WATCHDOG_LOG_LEVEL" in warnings[0]
