"""Tamper check: is the camera view still clear?

Pure numpy, so it's testable with synthetic frames. A frame is "bad" when it's
flat (a hand, a cloth or a close wall over the lens) or when most of it no
longer looks like the reference picture kept in RAM (a torch at the lens, a turned
camera, something big right in front of it). Bad for long enough means blind;
good for long enough after that means the camera sees again.

"Most of it" is measured in tiles: the 160x120 frame is split into 8x6 tiles of
20x20 pixels, each compared with the same tile of the reference picture. Tiles that
are plain (a bare wall) in both pictures say nothing and are left out, and so are
tiles too close to the plain line to judge. The blocked share is the blocked
tiles over the tiles that have something to see. Plainness uses 4x4 block means,
so ordinary sensor noise on a bare wall doesn't count as detail.

The flat line comes from real frames recorded on the Pi (see the tamper alert
design doc): a normal view has detail 3.2 or more, day or night; a covered lens
or a close wall has 0.6 or less.
"""

import logging
from dataclasses import dataclass

import numpy as np

from mamaev_watchdog.cells import GRID_COLUMNS

logger = logging.getLogger(__name__)

FLAT_DETAIL = 1.2  # below this a picture (or a tile) is plain
BLIND_AFTER_S = 10.0
CLEAR_AFTER_S = 5.0
REFRESH_EVERY_S = 60.0
STILL_FOR_REFRESH_S = 60.0
STILL_FOR_MAP_S = 3.0  # nobody moving in view when the map is taken
REFRESH_BLOCKED_MAX = 0.20  # the reference picture follows slow changes only while this matches
TILE = 20  # pixels: 8x6 tiles on a 160x120 frame, each grid cell is 2x2 tiles
BLOCK = 4  # tile outlines use 4x4 pixel block means: 5x5 per tile
TILE_LOST_SIMILARITY = 0.5
# Tile outline strength (mean of its 25 block-level edge values). Block means are about 4x
# less noisy than pixels: sensor noise of sigma 3 stays under 1.9, while one sharp edge of
# 20 grey levels across a tile gives 4. Between the two lines a tile is uncertain and left out.
PLAIN_EDGE = 2.0
DETAILED_EDGE = 4.0
FADED = 0.5  # a detailed tile that lost over half its outline strength is blocked (a smear)
# The reference picture taken when guarding starts is kept as an anchor, compared with the same
# blocked share. The working picture follows slow changes, so a view blocked bit by bit
# could be absorbed one step at a time: the anchor still sees how much differs from the start.


@dataclass(frozen=True)
class TamperResult:
    change: str  # "none", "blind" or "sees"
    blind: bool  # this frame looks blocked
    detail: float
    blocked: float | None  # share of tiles that look blocked, None without a reference picture


def detail(frame: np.ndarray) -> float:
    """Mean difference between neighbouring pixels: near 0 for a flat picture."""
    f = frame.astype(np.int16)
    across = float(np.abs(np.diff(f, axis=1)).mean())
    down = float(np.abs(np.diff(f, axis=0)).mean())
    return (across + down) / 2


def _tiles(a: np.ndarray, size: int) -> np.ndarray:
    """Split a 2-D array into (rows, columns, size, size) tiles."""
    rows, cols = a.shape[0] // size, a.shape[1] // size
    return a[: rows * size, : cols * size].reshape(rows, size, cols, size).swapaxes(1, 2)


def tile_strength(edges: np.ndarray) -> np.ndarray:
    """Outline strength per tile from tile_edges(), shape (6, 8)."""
    return edges.mean(axis=2)


def tile_edges(frame: np.ndarray) -> np.ndarray:
    """Outlines inside each tile, shape (6, 8, 25): 5x5 block means, then neighbour differences."""
    t = _tiles(frame.astype(np.float32), TILE)
    n = TILE // BLOCK
    blocks = t.reshape(*t.shape[:2], n, BLOCK, n, BLOCK).mean(axis=(3, 5))
    across = np.abs(np.diff(blocks, axis=3, append=blocks[..., -1:]))
    down = np.abs(np.diff(blocks, axis=2, append=blocks[..., -1:, :]))
    return (across + down).reshape(*t.shape[:2], n * n)


def tile_similarity(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Normalised cross-correlation per tile of two tile_edges() arrays, -1..1 (0 if flat)."""
    x = a - a.mean(axis=2, keepdims=True)
    y = b - b.mean(axis=2, keepdims=True)
    norm = np.sqrt((x * x).sum(axis=2) * (y * y).sum(axis=2))
    with np.errstate(invalid="ignore", divide="ignore"):
        score = (x * y).sum(axis=2) / norm
    return np.where(norm > 0, score, 0.0)


class SceneWatch:
    def __init__(
        self,
        ignored: frozenset[int] = frozenset(),
        blocked_share: float = 0.8,
        blind_after_s: float = BLIND_AFTER_S,
    ) -> None:
        self.ignored = ignored
        self.blocked_share = blocked_share
        self.blind_after_s = blind_after_s
        self._mask_key: tuple | None = None
        self._mask: np.ndarray | None = None
        self.reset()

    @property
    def alerted(self) -> bool:
        return self._alerted

    def set_ignored(self, ignored: frozenset[int]) -> None:
        if not ignored >= self.ignored:
            # A cell is watched again: the map holds what it looked like back then, so retake it.
            # Not while blind, though: the blocked view must never become the reference picture.
            if self._alerted:
                self._retake_after_blind = True
            else:
                self._map = self._anchor = None
        self.ignored = ignored

    def reset(self, not_before: float = 0.0) -> None:
        """Forget everything. No new map before `not_before` (time to step away from the camera)."""
        self._map: np.ndarray | None = None  # tile_edges() of the reference picture
        self._anchor: np.ndarray | None = None  # the first reference picture since the reset
        self._retake_after_blind = False
        self._map_at = 0.0
        self._map_not_before = not_before
        self._alerted = False
        self.restart_timers()

    def restart_timers(self) -> None:
        """After a gap in frames (camera restart): time blind or clear spells afresh."""
        self._bad_since: float | None = None
        self._good_since: float | None = None

    def _watched(self, shape: tuple[int, int]) -> np.ndarray:
        """Watched tiles: those not in an ignored grid cell."""
        key = (shape, self.ignored)
        if key != self._mask_key:
            rows, cols = np.indices(shape)
            cells = (rows // 2) * GRID_COLUMNS + (cols // 2) + 1
            self._mask = ~np.isin(cells, list(self.ignored))
            self._mask_key = key
        return self._mask

    def _blocked(self, edges: np.ndarray, reference: np.ndarray) -> float | None:
        """Share of watched tiles that no longer look like the reference picture."""
        then, now = tile_strength(reference), tile_strength(edges)
        detailed_then = then >= DETAILED_EDGE
        appeared = (then < PLAIN_EDGE) & (now >= DETAILED_EDGE)  # an object or a torch on a wall
        # A detailed tile is blocked when its outlines changed or faded (covered, smeared).
        lost = (now < FADED * then) | (tile_similarity(edges, reference) < TILE_LOST_SIMILARITY)
        counted = self._watched(edges.shape[:2]) & (detailed_then | appeared)
        if not counted.any():
            return None
        changed = appeared | (detailed_then & lost)
        return float((changed & counted).sum() / counted.sum())

    def check(self, frame: np.ndarray, now: float, last_motion: float | None) -> TamperResult:
        flat_detail = detail(frame)
        flat = flat_detail < FLAT_DETAIL
        edges = tile_edges(frame)
        if (
            self._map is None
            and not flat
            and now >= self._map_not_before
            and (last_motion is None or now - last_motion >= STILL_FOR_MAP_S)
        ):
            self._map, self._map_at = edges, now
            if self._anchor is None:
                self._anchor = edges
        blocked = self._blocked(edges, self._map) if self._map is not None else None
        anchor = self._blocked(edges, self._anchor) if self._anchor is not None else None
        lost = (blocked is not None and blocked >= self.blocked_share) or (
            anchor is not None and anchor >= self.blocked_share
        )
        bad = flat or lost

        if bad:
            self._good_since = None
            if self._bad_since is None:
                self._bad_since = now
        else:
            self._bad_since = None
            if self._good_since is None:
                self._good_since = now

        change = "none"
        if not self._alerted and bad and now - self._bad_since >= self.blind_after_s:
            self._alerted, change = True, "blind"
        elif self._alerted and not bad and now - self._good_since >= CLEAR_AFTER_S:
            self._alerted, change = False, "sees"
            if self._retake_after_blind:
                self._retake_after_blind = False
                self._map = self._anchor = None  # retake now that the camera sees again

        if (
            not bad
            and blocked is not None
            and blocked < REFRESH_BLOCKED_MAX
            and (last_motion is None or now - last_motion >= STILL_FOR_REFRESH_S)
            and now - self._map_at >= REFRESH_EVERY_S
        ):
            self._map, self._map_at = edges, now
        logger.debug(
            "Tamper check: detail %.1f, blocked %s",
            flat_detail,
            "unknown" if blocked is None else f"{blocked:.0%}",
        )
        return TamperResult(change, bad, flat_detail, blocked)
