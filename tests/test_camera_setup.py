from pathlib import Path

import pytest

from mamaev_watchdog.camera_setup import LightSuggestion, run, suggest_light, suggest_tuning
from mamaev_watchdog.settings_file import parse_env_file

FAKE_TOKEN = "123456:fake-token-for-tests"
EXAMPLE = Path(__file__).resolve().parents[1] / "deploy" / "watchdog.env.example"
START = f"# comment\nWATCHDOG_BOT_TOKEN={FAKE_TOKEN}\nWATCHDOG_BOT_OWNER_ID=1\n"


def test_owner_measurements_give_todays_defaults():
    assert suggest_light(60, 251) == LightSuggestion(120, 100, 300)


def test_readings_too_close_give_no_suggestion():
    assert suggest_light(100, 140) is None


def test_dark_zero_still_suggests():
    s = suggest_light(0, 200)
    assert s.night_threshold >= 10 and s.eyes_dark == 10 and s.eyes_bright == 240


def test_eyes_bright_is_kept_above_eyes_dark():
    s = suggest_light(0, 5)
    assert s.eyes_bright == s.eyes_dark + 10


@pytest.mark.parametrize(
    "model,noir,files,expected",
    [
        ("ov5647", True, ["ov5647.json", "ov5647_noir.json"], "ov5647_noir.json"),
        ("imx708", False, ["imx708.json", "imx708_noir.json"], "imx708.json"),
        ("imx708", True, ["imx708.json"], "imx708.json"),
        ("unknown", False, [], "ov5647_noir.json"),
    ],
)
def test_suggest_tuning(model, noir, files, expected):
    assert suggest_tuning(model, noir, files) == expected


class FakeCamera:
    def __init__(self, model="ov5647", files=("ov5647.json", "ov5647_noir.json"), lux=(60, 251)):
        self._model = model
        self._files = list(files)
        self._lux = list(lux)
        self.lux_calls = []

    def model(self):
        return self._model

    def tuning_files(self):
        return self._files

    def lux(self, tuning_file):
        self.lux_calls.append(tuning_file)
        return self._lux.pop(0)


class FakeService:
    def __init__(self):
        self.calls = []

    def stop(self):
        self.calls.append("stop")

    def start(self):
        self.calls.append("start")


def scripted(answers):
    remaining = list(answers)
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return remaining.pop(0)

    ask.prompts = prompts
    return ask


@pytest.fixture
def settings(tmp_path):
    path = tmp_path / "watchdog.env"
    path.write_text(START)
    return path


def test_accepting_everything_writes_the_suggestions(settings):
    camera, service = FakeCamera(lux=(30, 400)), FakeService()
    # NoIR, tuning, IR lights, dark reading, bright reading, save
    ask = scripted(["n", "", "y", "", "", "y"])
    assert run(ask, camera, service, settings) == 0
    assert parse_env_file(settings.read_text()) == {
        "WATCHDOG_BOT_TOKEN": FAKE_TOKEN,
        "WATCHDOG_BOT_OWNER_ID": "1",
        "WATCHDOG_CAMERA_TUNING": "ov5647.json",
        "WATCHDOG_NIGHT_LUX_THRESHOLD": "110",
        "WATCHDOG_EYES_PUPIL_DARK_LUX": "50",
        "WATCHDOG_EYES_PUPIL_BRIGHT_LUX": "480",
    }
    assert settings.read_text().startswith(START)
    assert camera.lux_calls == ["ov5647.json", "ov5647.json"]
    assert service.calls == ["stop", "start"]


def test_example_file_with_todays_readings_has_nothing_to_change(tmp_path, capsys):
    path = tmp_path / "watchdog.env"
    path.write_bytes(EXAMPLE.read_bytes())
    before = path.read_bytes()
    # NoIR yes, tuning default, IR lights yes, readings 60 and 251
    ask = scripted(["y", "", "y", "60", "251"])
    assert run(ask, FakeCamera(lux=()), FakeService(), path) == 0
    out = capsys.readouterr().out
    assert "Nothing to change." in out
    assert "->" not in out
    assert path.read_bytes() == before


def test_unset_keys_equal_to_the_defaults_are_not_changes(settings, capsys):
    before = settings.read_bytes()
    assert run(scripted(["y", "", "y", "", ""]), FakeCamera(), FakeService(), settings) == 0
    assert "Nothing to change." in capsys.readouterr().out
    assert settings.read_bytes() == before


def test_a_different_number_is_a_change(settings, capsys):
    settings.write_text(START + "WATCHDOG_NIGHT_LUX_THRESHOLD=90.0\n")
    ask = scripted(["y", "", "y", "", "", "y"])
    assert run(ask, FakeCamera(), FakeService(), settings) == 0
    assert "WATCHDOG_NIGHT_LUX_THRESHOLD: 90.0 -> 120" in capsys.readouterr().out
    assert parse_env_file(settings.read_text())["WATCHDOG_NIGHT_LUX_THRESHOLD"] == "120"


def test_tuning_files_are_listed_before_asking(settings, capsys):
    camera = FakeCamera(files=("imx708.json", "ov5647.json", "ov5647_noir.json"))
    run(scripted(["y", "", "y", "", ""]), camera, FakeService(), settings)
    out = capsys.readouterr().out
    assert "ov5647.json" in out and "ov5647_noir.json" in out
    assert "imx708.json" not in out  # only the detected sensor's files


@pytest.mark.parametrize("bad", ["imx708", "../x.json", "a b.json", "x.json.bak"])
def test_a_bad_typed_tuning_name_is_asked_again(settings, capsys, bad):
    ask = scripted(["y", bad, "ov5647.json", "y", "", "", "y"])
    assert run(ask, FakeCamera(), FakeService(), settings) == 0
    assert sum("Tuning file" in p for p in ask.prompts) == 2
    assert "ending in .json" in capsys.readouterr().out
    assert parse_env_file(settings.read_text())["WATCHDOG_CAMERA_TUNING"] == "ov5647.json"


def test_a_valid_tuning_name_not_in_the_list_is_kept_with_a_warning(settings, capsys):
    ask = scripted(["y", "my_custom.json", "y", "", "", "y"])
    assert run(ask, FakeCamera(), FakeService(), settings) == 0
    assert sum("Tuning file" in p for p in ask.prompts) == 1
    assert "not in the list" in capsys.readouterr().out
    assert parse_env_file(settings.read_text())["WATCHDOG_CAMERA_TUNING"] == "my_custom.json"


def test_with_no_tuning_files_the_name_is_checked_by_the_rule(settings):
    ask = scripted(["y", "imx708", "imx708.json", "y", "", "", "y"])
    assert run(ask, FakeCamera(files=()), FakeService(), settings) == 0
    assert sum("Tuning file" in p for p in ask.prompts) == 2
    assert parse_env_file(settings.read_text())["WATCHDOG_CAMERA_TUNING"] == "imx708.json"


def test_declining_writes_nothing(settings):
    before = settings.read_bytes()
    assert run(scripted(["y", "", "y", "", "", "n"]), FakeCamera(), FakeService(), settings) == 0
    assert settings.read_bytes() == before


def test_no_ir_lights_suggests_long_exposure(settings):
    ask = scripted(["y", "", "n", "", "", "y"])
    assert run(ask, FakeCamera(), FakeService(), settings) == 0
    assert parse_env_file(settings.read_text())["WATCHDOG_NIGHT_LONG_EXPOSURE"] == "yes"


def test_typed_readings_replace_measuring(settings):
    camera = FakeCamera(lux=())
    ask = scripted(["y", "", "y", "10", "200", "y"])
    assert run(ask, camera, FakeService(), settings) == 0
    values = parse_env_file(settings.read_text())
    assert values["WATCHDOG_EYES_PUPIL_DARK_LUX"] == "20"
    assert values["WATCHDOG_EYES_PUPIL_BRIGHT_LUX"] == "240"
    assert camera.lux_calls == []


def test_close_readings_leave_light_levels_alone(settings):
    camera = FakeCamera(lux=(100, 120))
    assert run(scripted(["n", "", "y", "", "", "y"]), camera, FakeService(), settings) == 0
    values = parse_env_file(settings.read_text())
    assert "WATCHDOG_NIGHT_LUX_THRESHOLD" not in values
    assert values["WATCHDOG_CAMERA_TUNING"] == "ov5647.json"


def test_no_camera_exits_1_and_restarts_service(settings):
    service = FakeService()
    assert run(scripted([]), FakeCamera(model=None), service, settings) == 1
    assert service.calls == ["stop", "start"]


def test_camera_error_exits_1_and_restarts_service(settings):
    camera = FakeCamera(lux=())  # no readings left: the fake raises
    service = FakeService()
    before = settings.read_bytes()
    assert run(scripted(["y", "", "y", "", ""]), camera, service, settings) == 1
    assert service.calls == ["stop", "start"]
    assert settings.read_bytes() == before


def test_service_restarted_after_interrupt(settings):
    service = FakeService()
    before = settings.read_bytes()

    def ask(prompt):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(ask, FakeCamera(), service, settings)
    assert service.calls == ["stop", "start"]
    assert settings.read_bytes() == before


def test_never_prints_the_token(settings, capsys):
    run(scripted(["y", "", "y", "", "", "y"]), FakeCamera(), FakeService(), settings)
    out = capsys.readouterr()
    assert FAKE_TOKEN not in out.out + out.err


def test_a_yes_no_word_with_the_same_meaning_is_not_a_change(settings, capsys):
    settings.write_text(START + "WATCHDOG_NIGHT_LONG_EXPOSURE=Off\n")
    before = settings.read_bytes()
    assert run(scripted(["y", "", "y", "", ""]), FakeCamera(), FakeService(), settings) == 0
    assert "Nothing to change." in capsys.readouterr().out
    assert settings.read_bytes() == before
