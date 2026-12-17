"""Pi camera capture. The only module that uses picamera2.

picamera2 is installed from apt on the Pi and doesn't exist on the Mac, so it
is imported inside methods, never at module level.
"""

import io
import logging
import threading
import time
from datetime import datetime

from mamaev_watchdog.config import DEFAULT_CAMERA_TUNING
from mamaev_watchdog.light import Mode, choose_mode
from mamaev_watchdog.photo import Camera, Photo

logger = logging.getLogger(__name__)

JPEG_QUALITY = 85
NIGHT_MIN_FRAME_US = 33_333
PHOTO_SIZE = (1296, 972)
LORES_SIZE = (160, 120)  # (width, height) for motion checks
GUARD_FRAME_US = 200_000  # about 5 frames per second while guarding


def encode_jpeg(image, mode: Mode) -> bytes:
    """Black and white at night, colour by day."""
    buffer = io.BytesIO()
    image.convert("L" if mode is Mode.NIGHT else "RGB").save(
        buffer, format="JPEG", quality=JPEG_QUALITY
    )
    return buffer.getvalue()


class PiCamera:
    def __init__(
        self,
        lux_threshold: float,
        size: tuple[int, int] = PHOTO_SIZE,
        tuning_file: str = DEFAULT_CAMERA_TUNING,
        day_settle_s: float = 1.0,
        night_long_exposure: bool = False,
        night_max_frame_us: int = 1_000_000,
        night_settle_s: float = 4.0,
    ) -> None:
        self.lux_threshold = lux_threshold
        self.size = size
        self.tuning_file = tuning_file
        self.day_settle_s = day_settle_s
        # The IR LEDs light the view well enough for the normal exposure, so by
        # default night mode only switches to black and white. Turn this on if
        # night photos come out too dark.
        self.night_long_exposure = night_long_exposure
        self.night_max_frame_us = night_max_frame_us
        self.night_settle_s = night_settle_s

    def capture(self) -> Photo:
        """Start the camera, pick day or night settings, take one photo, stop."""
        from picamera2 import Picamera2

        started = time.monotonic()
        picam2 = Picamera2(tuning=Picamera2.load_tuning_file(self.tuning_file))
        try:
            picam2.configure(picam2.create_still_configuration(main={"size": self.size}))
            picam2.start()
            time.sleep(self.day_settle_s)
            metadata = picam2.capture_metadata()
            mode = choose_mode(metadata, self.lux_threshold)
            if mode is Mode.NIGHT and self.night_long_exposure:
                picam2.set_controls(
                    {"FrameDurationLimits": (NIGHT_MIN_FRAME_US, self.night_max_frame_us)}
                )
                time.sleep(self.night_settle_s)
            image = picam2.capture_image("main")
        finally:
            try:
                picam2.stop()
            finally:
                picam2.close()

        jpeg = encode_jpeg(image, mode)
        logger.info(
            "Captured %s photo in %.1f s (lux %s)",
            mode.value,
            time.monotonic() - started,
            metadata.get("Lux"),
        )
        return Photo(jpeg=jpeg, mode=mode, taken_at=datetime.now(), lux=metadata.get("Lux"))


class CameraManager:
    """The one owner of the camera: off (one photo at a time) or running while guarding.

    Methods block on the camera, so callers run them in a worker thread.
    """

    def __init__(
        self,
        lux_threshold: float,
        one_shot: Camera | None = None,
        tuning_file: str = DEFAULT_CAMERA_TUNING,
        night_long_exposure: bool = False,
        clock=time.monotonic,
        on_light_change=None,
    ) -> None:
        self.lux_threshold = lux_threshold
        self.one_shot = one_shot or PiCamera(
            lux_threshold, tuning_file=tuning_file, night_long_exposure=night_long_exposure
        )
        self.tuning_file = tuning_file
        self.clock = clock
        self.on_light_change = on_light_change  # called with lux on a noticeable change
        self._picam2 = None
        self._lock = threading.Lock()
        self._lux: float | None = None
        self._lux_at = 0.0

    def _record_light(self, lux) -> None:
        if not isinstance(lux, int | float):
            return
        previous = self._lux
        self._lux, self._lux_at = float(lux), self.clock()
        # Noticeable changes (20% or more) are logged and passed on straight away,
        # so the eyes' pupils react quickly.
        if previous is None or abs(lux - previous) >= 0.2 * max(previous, 1.0):
            logger.info("Light level %.0f lux", lux)
            if self.on_light_change is not None:
                try:
                    self.on_light_change(float(lux))
                except Exception:
                    logger.exception("Light change callback failed")

    def light(self) -> float | None:
        """The last light reading in lux, kept until the next one (None before any)."""
        return self._lux

    @property
    def guarding(self) -> bool:
        return self._picam2 is not None

    def start_guarding(self) -> None:
        from picamera2 import Picamera2

        with self._lock:
            if self._picam2 is not None:
                return
            picam2 = Picamera2(tuning=Picamera2.load_tuning_file(self.tuning_file))
            try:
                picam2.configure(
                    picam2.create_video_configuration(
                        main={"size": PHOTO_SIZE},
                        lores={"size": LORES_SIZE, "format": "YUV420"},
                        controls={"FrameDurationLimits": (GUARD_FRAME_US, GUARD_FRAME_US)},
                    )
                )
                picam2.start()
            except BaseException:
                picam2.close()
                raise
            self._picam2 = picam2
            logger.info("Camera running for guard mode")

    def stop(self) -> None:
        with self._lock:
            picam2, self._picam2 = self._picam2, None
            if picam2 is None:
                return
            try:
                picam2.stop()
            finally:
                picam2.close()
                logger.info("Camera off")

    def frame(self):
        """Greyscale low-resolution frame (the Y plane of the lores stream)."""
        with self._lock:
            if self._picam2 is None:
                raise RuntimeError("the camera isn't running")
            width, height = LORES_SIZE
            request = self._picam2.capture_request()
            try:
                frame = request.make_array("lores")[:height, :width]
                self._record_light(request.get_metadata().get("Lux"))
            finally:
                request.release()
            return frame

    def capture(self) -> Photo:
        with self._lock:
            picam2 = self._picam2
            if picam2 is None:
                photo = self.one_shot.capture()
                self._record_light(photo.lux)
                return photo
            metadata = picam2.capture_metadata()
            self._record_light(metadata.get("Lux"))
            mode = choose_mode(metadata, self.lux_threshold)
            jpeg = encode_jpeg(picam2.capture_image("main"), mode)
            return Photo(jpeg=jpeg, mode=mode, taken_at=datetime.now(), lux=metadata.get("Lux"))
