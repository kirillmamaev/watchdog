"""What the eyes do over time: idle, sleep, reactions and the bot-down state.

Pure logic with an injectable clock (every method takes `now`) and random
number generator, so it's testable without a terminal.
"""

import logging
import math
import random
from collections import deque
from dataclasses import dataclass, replace

from mamaev_watchdog.eyes.render import BIG_BANG, BIG_QUESTION, Scene
from mamaev_watchdog.eyes.settings import EyesSettings
from mamaev_watchdog.link import Event, Message, Status

logger = logging.getLogger(__name__)

STATUS_TIMEOUT_S = 15.0
MAX_QUEUE = 3
DOWN_SCENE = Scene(shape="x", colour="error")
Z_CYCLE_S = 3.0
SWEEP_S = 8.0  # one full left-right-left scan while guarding
SEARCH_DART_S = 0.6  # a new glance this often while the camera is blind
FOLLOW_HOLD_S = 3.0  # keep looking at motion this long after the last motion event
PUPIL_ADJUST_S = 1.0  # roughly how long pupils take to adjust to a light change
ANGRY_IRIS = {"iris_r": 3.4, "pupil_r": 1.5}  # small, focused pupils with room to move


@dataclass(frozen=True)
class Key:
    """One keyframe: show `scene` for `duration` seconds.

    With `ease`, the gaze moves smoothly from the previous keyframe's gaze.
    """

    duration: float
    scene: Scene
    ease: bool = False


def _smoothstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


class Animation:
    def __init__(self, keys: list[Key], start: float, from_scene: Scene) -> None:
        self.keys = keys
        self.start = start
        self.from_scene = from_scene
        self.length = sum(k.duration for k in keys)

    def done(self, now: float) -> bool:
        return now - self.start >= self.length

    def last_scene(self) -> Scene:
        return self.keys[-1].scene

    def scene(self, now: float) -> Scene:
        elapsed = now - self.start
        previous = self.from_scene
        for key in self.keys:
            if elapsed < key.duration:
                if not key.ease or key.duration <= 0:
                    return key.scene
                f = _smoothstep(elapsed / key.duration)
                return replace(
                    key.scene,
                    gx=previous.gx + (key.scene.gx - previous.gx) * f,
                    gy=previous.gy + (key.scene.gy - previous.gy) * f,
                )
            elapsed -= key.duration
            previous = key.scene
        return self.keys[-1].scene


def _blink(gx: float, gy: float, double: bool = False) -> list[Key]:
    half = Scene(shape="half", gx=gx, gy=gy)
    closed = Scene(shape="closed")
    opened = Scene(gx=gx, gy=gy)
    one = [Key(0.07, half), Key(0.1, closed), Key(0.07, half)]
    keys = one + ([Key(0.12, opened)] + one if double else [])
    return keys + [Key(0.05, opened)]


def _wake() -> list[Key]:
    return [
        Key(0.4, Scene(shape="closed")),
        Key(0.3, Scene(shape="half")),
        Key(0.3, Scene()),
    ] + _blink(0.0, 0.0, double=True)


def _fall_asleep(gx: float, gy: float) -> list[Key]:
    return [
        Key(0.5, Scene(gx=gx, gy=gy)),
        Key(0.8, Scene(shape="half", gx=gx * 0.5, gy=0.3), ease=True),
        Key(0.7, Scene(shape="closed")),
    ]


def _photo() -> list[Key]:
    return [
        Key(0.7, Scene(shape="wide", iris_r=5.6, pupil_r=1.2)),
        Key(0.15, Scene(flash=True, colour="flash")),
        Key(0.4, Scene(shape="closed")),
    ] + _blink(0.0, 0.0)


def _help() -> list[Key]:
    thinking = Scene(gx=-0.6, gy=-0.8)
    return [Key(0.4, thinking, ease=True), Key(0.6, thinking), Key(1.5, Scene(shape="happy"))]


def _unknown() -> list[Key]:
    keys = []
    steps = 16
    for i in range(1, steps + 1):  # two full circles
        angle = 2 * math.pi * 2 * i / steps
        keys.append(
            Key(
                2.0 / steps,
                Scene(
                    gx=0.6 * math.cos(angle), gy=0.6 * math.sin(angle), overlay="?", overlay_row=1
                ),
                ease=True,
            )
        )
    keys.append(Key(0.3, Scene(), ease=True))
    return keys


def _stranger() -> list[Key]:
    def squint(gx: float) -> Scene:
        return Scene(shape="squint", gx=gx, iris_r=4.2, pupil_r=2.0, colour="warning")

    return [
        Key(0.6, squint(-0.8), ease=True),
        Key(0.4, squint(-0.8)),
        Key(1.0, squint(0.8), ease=True),
        Key(0.4, squint(0.8)),
        Key(1.0, squint(-0.8), ease=True),
        Key(0.4, squint(-0.8)),
        Key(0.8, squint(0.0), ease=True),
        Key(0.4, squint(0.0)),
        Key(0.2, Scene(shape="half")),
    ]


def _stern(gx: float = 0.0, gy: float = 0.0, shape: str = "angry") -> Scene:
    return Scene(shape=shape, gx=gx, gy=gy, **ANGRY_IRIS)


def _stern_blink(gx: float, gy: float) -> list[Key]:
    half = _stern(gx, gy, "angry-half")
    return [
        Key(0.07, half),
        Key(0.1, Scene(shape="closed")),
        Key(0.07, half),
        Key(0.05, _stern(gx, gy)),
    ]


def _guard() -> list[Key]:
    """Getting serious: the brow drops and the lids lower."""
    return [Key(0.3, Scene(shape="half")), Key(0.3, _stern(0, 0, "angry-half")), Key(0.4, _stern())]


def _rest() -> list[Key]:
    return [Key(0.3, _stern(0, 0, "angry-half")), Key(0.3, Scene())] + _blink(0.0, 0.0)


def _ignore() -> list[Key]:
    return _blink(0.0, 0.0)


def _motion_burst(gx: float, gy: float) -> list[Key]:
    """Snap to the motion, flash for the photos, then keep looking there."""
    return [
        Key(0.15, _stern(gx, gy), ease=True),
        Key(0.3, _stern(gx, gy)),
        Key(0.15, Scene(flash=True, colour="flash")),
        Key(1.5, _stern(gx, gy)),
    ]


REACTIONS = {
    "status": _photo,
    "help": _help,
    "unknown": _unknown,
    "stranger": _stranger,
    "guard": _guard,
    "rest": _rest,
    "ignore": _ignore,
}


def _gaze(value: float | None) -> float:
    """Camera position 0..1 to gaze -1..1."""
    return 0.0 if value is None else max(-1.0, min(1.0, value * 2 - 1))


VERTICAL_GAIN = 2.0  # height changes of motion are small, so exaggerate them


def _gaze_y(value: float | None) -> float:
    return max(-1.0, min(1.0, _gaze(value) * VERTICAL_GAIN))


def _gaze_x(value: float | None) -> float:
    """Mirrored: something on the camera picture's right stands on the screen's left
    as seen from in front of it, so the pupils move left to look at it."""
    return -_gaze(value)


def light_amount(lux: float | None, dark_lux: float, bright_lux: float) -> float:
    """0.0 in the dark, 1.0 in bright light, smooth on a log scale in between."""
    if lux is None or lux <= dark_lux:
        return 0.0
    if lux >= bright_lux:
        return 1.0
    return math.log(lux / dark_lux) / math.log(bright_lux / dark_lux)


class Animator:
    def __init__(self, settings: EyesSettings, now: float, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.sleep_after_s = settings.sleep_minutes * 60
        self.dark_lux = settings.pupil_dark_lux
        self.bright_lux = settings.pupil_bright_lux
        self.pupil_bright_size = settings.pupil_bright_size
        self.iris_bright_size = settings.iris_bright_size
        self.last_event = now
        self.last_status = now
        self.telegram_ok = True
        self.guarding = False
        self.blind = False  # guarding, and the camera view is blocked
        self.next_dart_at = now
        self.light: float | None = None
        self.brightness = 0.0  # smoothed light_amount: 0 dark .. 1 bright
        self.brightness_at = now
        self.follow: tuple[float, float] | None = None
        self.follow_until = 0.0
        self.asleep = False
        self.was_down = False
        self.queue: deque[Event] = deque(maxlen=MAX_QUEUE)
        self.current: Animation | None = None
        self.gaze = (0.0, 0.0)
        self.next_gaze_at = now + self.rng.uniform(2, 6)
        self.next_blink_at = now + self.rng.uniform(3, 8)

    # -- inputs ------------------------------------------------------------

    def handle(self, message: Message, now: float) -> None:
        if isinstance(message, Status):
            self.last_status = now
            self.telegram_ok = message.telegram_ok
            self.guarding = message.guarding
            self.blind = message.blind
            if message.light is not None and (
                self.light is None or abs(message.light - self.light) >= 0.2 * max(self.light, 1.0)
            ):
                amount = light_amount(message.light, self.dark_lux, self.bright_lux)
                pupil = 1 - (1 - self.pupil_bright_size) * amount
                logger.info("Light level %.0f lux, pupils %.0f%%", message.light, pupil * 100)
            if message.light is not None:
                self.light = message.light
        elif isinstance(message, Event):
            self.last_event = now
            if message.name == "guard":
                self.guarding = True
            elif message.name == "rest":
                self.guarding = False
                self.blind = False
            if self._down(now):
                return
            if message.name == "motion" and not message.burst:
                # Following: just look there, no animation to queue.
                self.follow = (_gaze_x(message.x), _gaze_y(message.y))
                self.follow_until = now + FOLLOW_HOLD_S
                return
            self.queue.append(message)

    # -- outputs -----------------------------------------------------------

    def mode(self, now: float) -> str:
        if self._down(now):
            return "down"
        if self.guarding:
            return "guarding"
        return "asleep" if self.asleep else "awake"

    def animating(self, now: float) -> bool:
        if self._down(now) or (self.asleep and self.current is None):
            return False
        return self.current is not None and not self.current.done(now)

    def scene(self, now: float) -> Scene:
        scene = self._scene(now)
        # Pupils and iris adjust to the light gradually, like real eyes.
        step = min(1.0, max(0.0, now - self.brightness_at) / PUPIL_ADJUST_S)
        target = light_amount(self.light, self.dark_lux, self.bright_lux)
        self.brightness += (target - self.brightness) * step
        self.brightness_at = now
        if self.brightness > 0.001 and not scene.flash:
            scene = replace(
                scene,
                pupil_r=scene.pupil_r * (1 - (1 - self.pupil_bright_size) * self.brightness),
                iris_r=scene.iris_r * (1 - (1 - self.iris_bright_size) * self.brightness),
            )
        if self.guarding and not self.telegram_ok and not self._down(now):
            # Still guarding, but alerts can't reach the owner.
            scene = replace(
                scene, overlay=BIG_BANG, overlay_colour="error", overlay_x=0.5, overlay_row=0
            )
        return scene

    def _scene(self, now: float) -> Scene:
        if self._down(now):
            self.was_down = True
            self.current = None
            return DOWN_SCENE
        if self.was_down:
            self.was_down = False
            self.asleep = False
            self._play(_wake(), now)

        if self.current is not None and not self.current.done(now):
            return self.current.scene(now)
        if self.current is not None:
            last = self.current.last_scene()
            self.current = None
            if last.shape in ("open", "angry"):
                self.gaze = (last.gx, last.gy)

        if self.queue:
            event = self.queue.popleft()
            if event.name == "motion":
                gx, gy = _gaze_x(event.x), _gaze_y(event.y)
                self.follow, self.follow_until = (gx, gy), now + FOLLOW_HOLD_S
                keys = _motion_burst(gx, gy)
            else:
                keys = REACTIONS[event.name]()
                self.gaze = (0.0, 0.0)
            if self.asleep:
                self.asleep = False
                keys = _wake() + keys
            return self._play(keys, now)

        if self.guarding:
            self.asleep = False
            if self.blind:
                return self._blind_search(now)
            return self._guard_idle(now)

        if not self.asleep and now - self.last_event >= self.sleep_after_s:
            self.asleep = True
            return self._play(_fall_asleep(*self.gaze), now)

        if self.asleep:
            return self._sleeping(now)
        return self._idle(now)

    # -- internals ---------------------------------------------------------

    def _down(self, now: float) -> bool:
        """Red X X: the bot isn't running, or there's no internet while resting."""
        if now - self.last_status > STATUS_TIMEOUT_S:
            return True
        return not self.telegram_ok and not self.guarding

    def _guard_idle(self, now: float) -> Scene:
        """Stern look: follow recent motion, otherwise sweep slowly left and right."""
        if self.follow is not None and now < self.follow_until:
            target = _stern(*self.follow)
            if (target.gx, target.gy) != self.gaze:
                self.gaze = (target.gx, target.gy)
                return self._play([Key(0.3, target, ease=True)], now)
            return target
        self.follow = None
        if now >= self.next_blink_at:
            self.next_blink_at = now + self.rng.uniform(6, 12)
            return self._play(_stern_blink(*self.gaze), now)
        gx = 0.7 * math.sin(2 * math.pi * now / SWEEP_S)
        self.gaze = (gx, 0.0)
        return _stern(gx, 0.0)

    def _blind_search(self, now: float) -> Scene:
        """The camera can't see: glance quickly all around under a big question mark."""
        if now >= self.next_dart_at:
            self.next_dart_at = now + SEARCH_DART_S
            self.gaze = (self.rng.uniform(-0.9, 0.9), self.rng.uniform(-0.8, 0.8))
        return replace(_stern(*self.gaze), overlay=BIG_QUESTION, overlay_x=0.5, overlay_row=0)

    def _play(self, keys: list[Key], now: float) -> Scene:
        self.current = Animation(keys, now, Scene(gx=self.gaze[0], gy=self.gaze[1]))
        return self.current.scene(now)

    def _sleeping(self, now: float) -> Scene:
        phase = int((now % Z_CYCLE_S) / (Z_CYCLE_S / 3))
        overlay, row, x = (("z", 2, 0.86), ("z", 1, 0.9), ("Z", 0, 0.94))[phase]
        return Scene(shape="closed", colour="dim", overlay=overlay, overlay_row=row, overlay_x=x)

    def _idle(self, now: float) -> Scene:
        gx, gy = self.gaze
        if now >= self.next_blink_at:
            self.next_blink_at = now + self.rng.uniform(3, 8)
            return self._play(_blink(gx, gy, double=self.rng.random() < 0.2), now)
        if now >= self.next_gaze_at:
            self.next_gaze_at = now + self.rng.uniform(2, 6)
            # Biased towards the centre: the product of two uniforms.
            target = Scene(
                gx=self.rng.uniform(-0.7, 0.7) * self.rng.random() ** 0.5,
                gy=self.rng.uniform(-0.5, 0.5) * self.rng.random() ** 0.5,
            )
            return self._play([Key(0.4, target, ease=True)], now)
        return Scene(gx=gx, gy=gy)
