import sys
import types
from datetime import datetime

import numpy as np
import pytest
from PIL import Image

from mamaev_watchdog.camera import CameraManager, PiCamera
from mamaev_watchdog.light import Mode
from mamaev_watchdog.photo import Photo


class FakePicamera2:
    instances: list["FakePicamera2"] = []

    def __init__(self, tuning=None):
        self.closed = False
        FakePicamera2.instances.append(self)

    @staticmethod
    def load_tuning_file(name):
        return {}

    def create_still_configuration(self, main):
        return {}

    def configure(self, config):
        pass

    def start(self):
        pass

    def capture_metadata(self):
        return {"Lux": 200.0}

    def capture_image(self, name):
        raise RuntimeError("capture failed")

    def stop(self):
        raise RuntimeError("stop failed")

    def close(self):
        self.closed = True


@pytest.fixture
def fake_picamera2(monkeypatch):
    FakePicamera2.instances = []
    module = types.ModuleType("picamera2")
    module.Picamera2 = FakePicamera2
    monkeypatch.setitem(sys.modules, "picamera2", module)
    return FakePicamera2


def test_camera_is_closed_even_when_stop_fails(fake_picamera2):
    with pytest.raises(RuntimeError):
        PiCamera(lux_threshold=120.0, day_settle_s=0).capture()
    assert fake_picamera2.instances[0].closed


class GoodPicamera2(FakePicamera2):
    """A fake camera that works, for the camera manager."""

    def __init__(self, tuning=None):
        super().__init__(tuning)
        self.controls = {}
        self.stop_fails = False

    def create_video_configuration(self, main, lores=None, controls=None):
        return {"main": main, "lores": lores, "controls": controls}

    def capture_array(self, name):
        assert name == "lores"
        return np.zeros((180, 160), np.uint8)  # YUV420: Y plane is the first 120 rows

    def capture_image(self, name):
        return Image.new("RGB", (64, 48), (120, 120, 120))

    def capture_metadata(self):
        return {}

    def capture_request(self):
        outer = self

        class Request:
            def make_array(self, name):
                return outer.capture_array(name)

            def get_metadata(self):
                return {}

            def release(self):
                pass

        return Request()

    def stop(self):
        if self.stop_fails:
            raise RuntimeError("stop failed")


@pytest.fixture
def good_picamera2(monkeypatch):
    GoodPicamera2.instances = []
    FakePicamera2.instances = GoodPicamera2.instances
    module = types.ModuleType("picamera2")
    module.Picamera2 = GoodPicamera2
    monkeypatch.setitem(sys.modules, "picamera2", module)
    return GoodPicamera2


class OneShot:
    def __init__(self):
        self.calls = 0

    def capture(self):
        self.calls += 1
        return Photo(jpeg=b"one-shot", mode=Mode.DAY, taken_at=datetime.now())


def test_manager_one_shot_when_not_guarding(good_picamera2):
    one_shot = OneShot()
    manager = CameraManager(lux_threshold=120.0, one_shot=one_shot)
    assert manager.capture().jpeg == b"one-shot"
    assert one_shot.calls == 1
    assert good_picamera2.instances == []


def test_manager_frame_is_lores_y_plane(good_picamera2):
    manager = CameraManager(lux_threshold=120.0, one_shot=OneShot())
    manager.start_guarding()
    assert manager.guarding
    assert manager.frame().shape == (120, 160)


def test_manager_capture_uses_running_camera(good_picamera2):
    one_shot = OneShot()
    manager = CameraManager(lux_threshold=120.0, one_shot=one_shot)
    manager.start_guarding()
    photo = manager.capture()
    assert photo.jpeg.startswith(b"\xff\xd8")  # a JPEG
    assert one_shot.calls == 0
    assert len(good_picamera2.instances) == 1


def test_manager_stop_closes_even_if_stop_fails(good_picamera2):
    manager = CameraManager(lux_threshold=120.0, one_shot=OneShot())
    manager.start_guarding()
    good_picamera2.instances[0].stop_fails = True
    with pytest.raises(RuntimeError):
        manager.stop()
    assert good_picamera2.instances[0].closed
    assert not manager.guarding
    manager.stop()  # safe to call again


def test_frame_when_not_guarding_raises():
    with pytest.raises(RuntimeError):
        CameraManager(lux_threshold=120.0, one_shot=OneShot()).frame()


class LightPicamera2(GoodPicamera2):
    def capture_request(self):
        outer = self

        class Request:
            def make_array(self, name):
                return outer.capture_array(name)

            def get_metadata(self):
                return {"Lux": 333.0}

            def release(self):
                pass

        return Request()

    def capture_metadata(self):
        return {"Lux": 444.0}


@pytest.fixture
def light_picamera2(monkeypatch):
    module = types.ModuleType("picamera2")
    module.Picamera2 = LightPicamera2
    monkeypatch.setitem(sys.modules, "picamera2", module)
    return LightPicamera2


def test_frame_records_light(light_picamera2):
    manager = CameraManager(lux_threshold=120.0, one_shot=OneShot())
    assert manager.light() is None
    manager.start_guarding()
    manager.frame()
    assert manager.light() == 333.0


def test_light_is_kept_until_the_next_reading():
    clock = [100.0]
    manager = CameraManager(lux_threshold=120.0, one_shot=OneShot(), clock=lambda: clock[0])
    manager._record_light(55.0)
    clock[0] += 86_400  # a day later, resting with the camera off
    assert manager.light() == 55.0


def test_noticeable_light_change_calls_back_straight_away():
    seen = []
    manager = CameraManager(lux_threshold=120.0, one_shot=OneShot(), on_light_change=seen.append)
    manager._record_light(63.0)
    manager._record_light(66.0)  # small: no call
    manager._record_light(275.0)
    assert seen == [63.0, 275.0]


def test_one_shot_photo_records_light():
    class LuxShot(OneShot):
        def capture(self):
            return Photo(jpeg=b"x", mode=Mode.DAY, taken_at=datetime.now(), lux=55.0)

    manager = CameraManager(lux_threshold=120.0, one_shot=LuxShot())
    manager.capture()
    assert manager.light() == 55.0


def test_light_changes_are_logged(caplog):
    import logging

    manager = CameraManager(lux_threshold=120.0, one_shot=OneShot(), clock=lambda: 0.0)
    with caplog.at_level(logging.INFO, logger="mamaev_watchdog.camera"):
        manager._record_light(60.0)
        manager._record_light(62.0)  # small change: not logged again
        manager._record_light(250.0)
    lines = [r.getMessage() for r in caplog.records if "Light" in r.getMessage()]
    assert lines == ["Light level 60 lux", "Light level 250 lux"]


def test_camera_manager_passes_tuning_and_exposure_to_its_one_shot_camera():
    m = CameraManager(120, tuning_file="imx708.json", night_long_exposure=True)
    assert (m.tuning_file, m.one_shot.tuning_file, m.one_shot.night_long_exposure) == (
        "imx708.json",
        "imx708.json",
        True,
    )
