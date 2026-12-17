"""Motion detection by comparing small greyscale frames between checks.

Pure numpy, so it's testable with synthetic frames. Grid cells can be ignored.
A whole-picture change (lamp switched on, sun through a window) counts as a
light change, not motion: the detector takes a new reference and settles.
"""

from dataclasses import dataclass

import numpy as np

from mamaev_watchdog.cells import GRID_COLUMNS, GRID_ROWS

THRESHOLDS = {"low": 0.03, "medium": 0.01, "high": 0.005}
PIXEL_DELTA = 25  # grey levels; smaller changes are camera noise
LIGHT_CHANGE_SHARE = 0.5
LIGHT_CHANGE_MEAN = 30.0
LIGHT_SETTLE_S = 3.0


@dataclass(frozen=True)
class MotionResult:
    motion: bool
    x: float = 0.5  # centre of the motion, 0..1 across the picture
    y: float = 0.5  # 0..1 down the picture
    light_change: bool = False
    share: float = 0.0  # share of watched pixels that changed
    cell: int = 0  # the watched grid cell (1-12) with the most change, 0 without motion


def cell_map(height: int, width: int) -> np.ndarray:
    """The grid cell number (1-12) of every pixel."""
    rows = np.arange(height)[:, None] * GRID_ROWS // height
    cols = np.arange(width)[None, :] * GRID_COLUMNS // width
    return rows * GRID_COLUMNS + cols + 1


class MotionDetector:
    def __init__(self, sensitivity: str = "medium", ignored: frozenset[int] = frozenset()):
        self.threshold = THRESHOLDS[sensitivity]
        self.ignored = ignored
        self.reference: np.ndarray | None = None
        self.settle_until = 0.0
        self._mask_key: tuple | None = None
        self._watched: np.ndarray | None = None

    def set_ignored(self, ignored: frozenset[int]) -> None:
        self.ignored = ignored

    def reset(self) -> None:
        self.reference = None
        self.settle_until = 0.0

    def _watched_mask(self, shape: tuple[int, int]) -> np.ndarray:
        key = (shape, self.ignored)
        if key != self._mask_key:
            cells = cell_map(*shape)
            self._watched = ~np.isin(cells, list(self.ignored))
            self._mask_key = key
        return self._watched

    def check(self, frame: np.ndarray, now: float) -> MotionResult:
        reference, self.reference = self.reference, frame
        if reference is None or reference.shape != frame.shape or now < self.settle_until:
            return MotionResult(False)

        changed = np.abs(frame.astype(np.int16) - reference.astype(np.int16)) > PIXEL_DELTA
        if (
            changed.mean() > LIGHT_CHANGE_SHARE
            or abs(float(frame.mean()) - float(reference.mean())) > LIGHT_CHANGE_MEAN
        ):
            self.settle_until = now + LIGHT_SETTLE_S
            return MotionResult(False, light_change=True)

        watched = self._watched_mask(frame.shape)
        watched_count = int(watched.sum())
        if watched_count == 0:
            return MotionResult(False)
        moving = changed & watched
        share = int(moving.sum()) / watched_count
        if share < self.threshold:
            return MotionResult(False, share=share)
        rows, cols = np.nonzero(moving)
        height, width = frame.shape
        # The busiest cell, not the cell under the centre: with two things moving, the centre
        # can fall in a quiet cell (or an ignored one) between them.
        counts = np.bincount(
            cell_map(height, width)[moving], minlength=GRID_COLUMNS * GRID_ROWS + 1
        )
        return MotionResult(
            True,
            x=float(cols.mean()) / width,
            y=float(rows.mean()) / height,
            share=share,
            cell=int(counts[1:].argmax()) + 1,
        )
