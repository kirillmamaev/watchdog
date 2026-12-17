import numpy as np
import pytest

from mamaev_watchdog.tamper import (
    REFRESH_BLOCKED_MAX,
    SceneWatch,
    detail,
    tile_edges,
    tile_strength,
)

HAND = np.full((120, 160), 200, np.uint8)  # flat


def room() -> np.ndarray:  # detail about 3.0
    y, x = np.indices((120, 160))
    f = 60 + x * 0.5 + ((x // 20 + y // 24) % 2) * 70
    f[30:70, 100:130] = 220
    return f.clip(0, 255).astype(np.uint8)


def night() -> np.ndarray:  # same scene, darker
    return (room() * 0.6 + 40).astype(np.uint8)


def other() -> np.ndarray:  # a different detailed view
    y, x = np.indices((120, 160))
    return (80 + ((x // 7) % 2) * 60 + ((y // 9) % 2) * 50).astype(np.uint8)


def feed(watch, frame, start, seconds, step=0.5, last_motion=None):
    results = []
    for i in range(int(round(seconds / step))):
        results.append(watch.check(frame, start + i * step, last_motion))
    return results


def test_detail_of_flat_and_room():
    assert detail(HAND) == 0.0
    assert detail(room()) > 2.5


def test_tile_strength_shape_and_flat():
    assert tile_strength(tile_edges(HAND)).shape == (6, 8)
    assert tile_strength(tile_edges(HAND)).max() == 0.0


def test_tile_edges_shape():
    assert tile_edges(room()).shape == (6, 8, 25)


def test_normal_room_never_alerts():
    w = SceneWatch()
    results = feed(w, room(), 0, 60) + feed(w, night(), 60, 60)
    assert all(r.change == "none" and not r.blind for r in results)


def test_covered_for_10s_alerts_once():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    results = feed(w, HAND, 5, 30)
    assert [r.change for r in results].count("blind") == 1
    first = next(i for i, r in enumerate(results) if r.change == "blind")
    assert 10.0 <= first * 0.5 < 10.6
    assert w.alerted


def test_short_cover_sends_nothing():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    results = feed(w, HAND, 5, 9.5) + feed(w, room(), 14.5, 30)
    assert all(r.change == "none" for r in results)


def test_sees_again_after_5s():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    feed(w, HAND, 5, 15)
    results = feed(w, room(), 20, 10)
    changes = [r.change for r in results]
    assert changes.count("sees") == 1
    assert changes.index("sees") * 0.5 >= 5.0
    assert not w.alerted


def test_other_view_counts_as_blind():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    assert "blind" in [r.change for r in feed(w, other(), 5, 15)]


def test_flat_frames_never_become_the_map():
    w = SceneWatch()
    results = feed(w, HAND, 0, 15)  # resumed with the lens covered
    assert "blind" in [r.change for r in results]


def test_ignored_cells_dont_count():
    w = SceneWatch(ignored=frozenset({3, 4, 7, 8}))  # right half, rows 1-2
    feed(w, room(), 0, 5)
    tv = room()
    yy, xx = np.indices((80, 80))
    tv[0:80, 80:160] = (((xx // 8 + yy // 8) % 2) * 255).astype(np.uint8)
    assert all(r.change == "none" for r in feed(w, tv, 5, 30))


def test_all_cells_ignored_uses_flat_only():
    w = SceneWatch(ignored=frozenset(range(1, 13)))
    feed(w, room(), 0, 5)
    assert all(r.change == "none" for r in feed(w, other(), 5, 30))
    assert "blind" in [r.change for r in feed(w, HAND, 35, 15)]


def test_map_follows_slow_change_only_without_motion():
    w = SceneWatch()
    feed(w, room(), 0, 70)
    moved = room()
    moved[80:100, 20:40] = 230  # a chair moved: still a good match
    feed(w, moved, 70, 70)  # refreshes the map (no motion)
    assert w.check(moved, 140, None).blocked == 0.0


def test_map_not_refreshed_during_motion():
    w = SceneWatch()
    feed(w, room(), 0, 70)
    moved = room()
    moved[80:100, 20:40] = 230
    for i in range(140):  # 70 s with motion on every check
        t = 70 + i * 0.5
        w.check(moved, t, t)
    assert w.check(moved, 140.5, 140.5).blocked > 0.0


def test_reset_clears_alert_and_map():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    feed(w, other(), 5, 15)
    w.reset()
    assert not w.alerted
    assert all(r.change == "none" for r in feed(w, other(), 20, 30))


# -- final review fixes ---------------------------------------------------------


def test_map_waits_for_no_motion():
    w = SceneWatch()
    person = room()
    person[20:120, 40:110] = 150  # someone still in view
    for i in range(10):  # 5 s with motion: no map yet
        t = i * 0.5
        assert w.check(person, t, t).blocked is None
    feed(w, room(), 5, 4, last_motion=4.5)  # motion stopped at 4.5: map after 3 s quiet
    assert w.check(room(), 9, 4.5).blocked == 0.0


def test_reset_with_not_before_delays_the_map():
    w = SceneWatch()
    w.reset(not_before=10.0)
    person = room()
    person[20:120, 40:110] = 150
    feed(w, person, 0, 9.5)  # the owner at the camera after re-aiming it
    results = feed(w, room(), 10, 30)
    assert all(r.change == "none" for r in results)
    assert results[-1].blocked == 0.0


def test_restart_timers_after_a_camera_gap():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    feed(w, HAND, 5, 3)  # bad for 3 s, then the camera fails for 30 s
    w.restart_timers()
    assert w.check(HAND, 38, None).change == "none"


# -- tamper minor fixes ---------------------------------------------------------


def checker(amplitude=20) -> np.ndarray:  # a low-contrast room: detail about 2
    y, x = np.indices((120, 160))
    return (100 + ((x // 8 + y // 8) % 2) * amplitude).astype(np.uint8)


def test_ignored_cell_borders_dont_leak():
    w = SceneWatch(ignored=frozenset({4}))  # top-right cell: a TV
    tv_off = checker()
    tv_off[0:40, 120:160] = 110
    feed(w, tv_off, 0, 5)
    tv_on = checker()
    tv_on[0:40, 120:160] = 255
    assert w.check(tv_on, 5, None).blocked == 0.0


def test_plain_watched_area_uses_flat_check_only():
    rng = np.random.default_rng(1)
    ignored = frozenset(range(1, 12))  # only cell 12 (bottom right) is watched

    def frame():
        f = room().astype(np.int16)
        f[80:120, 120:160] = 150 + rng.integers(-1, 2, (40, 40))  # a plain wall with noise
        return f.astype(np.uint8)

    w = SceneWatch(ignored=ignored)
    results = [w.check(frame(), i * 0.5, None) for i in range(60)]
    assert all(r.change == "none" for r in results)


def test_unignoring_a_cell_retakes_the_map():
    w = SceneWatch(ignored=frozenset({3, 4, 7, 8}))  # a big TV, switched off at map time
    feed(w, room(), 0, 5)
    tv_on = room()
    yy, xx = np.indices((80, 80))
    tv_on[0:80, 80:160] = (((xx // 8 + yy // 8) % 2) * 255).astype(np.uint8)
    w.set_ignored(frozenset())  # the owner stops ignoring the TV while it's on
    assert all(r.change == "none" for r in feed(w, tv_on, 5, 30))


def test_unignoring_while_blind_does_not_rebaseline_on_the_blocked_view():
    w = SceneWatch(ignored=frozenset({4}))
    feed(w, room(), 0, 5)
    feed(w, other(), 5, 15)  # blocked: a detailed view that isn't the room (a torch, say)
    assert w.alerted
    w.set_ignored(frozenset())
    assert all(r.change == "none" for r in feed(w, other(), 20, 30))
    assert w.alerted
    assert "sees" in [r.change for r in feed(w, room(), 50, 10)]


# -- blocked share ----------------------------------------------------------------


def test_hand_blocks_everything_even_with_bare_walls():
    w = SceneWatch()
    feed(w, room(), 0, 5)  # room() has 17 plain tiles
    assert w.check(HAND, 5, None).blocked == 1.0


@pytest.mark.parametrize(
    "width, low, high", [(40, 0.2, 0.32), (100, 0.58, 0.72), (150, 0.82, 0.94)]
)
def test_flat_object_share_tracks_its_size(width, low, high):
    w = SceneWatch()
    feed(w, room(), 0, 5)
    f = room()
    f[:, 0:width] = 150
    assert low <= w.check(f, 5, None).blocked <= high


def person_frame() -> np.ndarray:  # about 36% of the picture, measured about 44%
    f = room()
    f[20:120, 40:110] = 150
    return f


def test_person_filling_a_third_does_not_alert():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    assert all(r.change == "none" for r in feed(w, person_frame(), 5, 30))


def test_threshold_is_inclusive():
    probe = SceneWatch()
    feed(probe, room(), 0, 5)
    share = probe.check(person_frame(), 5, None).blocked
    at = SceneWatch(blocked_share=share)
    feed(at, room(), 0, 5)
    assert "blind" in [r.change for r in feed(at, person_frame(), 5, 15)]
    above = SceneWatch(blocked_share=share + 0.01)
    feed(above, room(), 0, 5)
    assert all(r.change == "none" for r in feed(above, person_frame(), 5, 15))


def test_no_informative_tiles_gives_no_share():
    y, x = np.indices((120, 160))
    tiles = np.where(((x // 20) + (y // 20)) % 2 == 0, 100, 200).astype(np.uint8)
    w = SceneWatch()
    results = feed(w, tiles, 0, 30)
    assert all(r.blocked is None and r.change == "none" for r in results)


def test_blind_after_seconds_setting():
    w = SceneWatch(blind_after_s=30.0)
    feed(w, room(), 0, 5)
    results = feed(w, HAND, 5, 40)
    first = next(i for i, r in enumerate(results) if r.change == "blind")
    assert 30.0 <= first * 0.5 < 30.6


def test_blocked_share_setting():
    w = SceneWatch(blocked_share=0.25)
    feed(w, room(), 0, 5)
    assert "blind" in [r.change for r in feed(w, person_frame(), 5, 15)]


# -- sensor noise (final review) -----------------------------------------------


def noisy(frame: np.ndarray, sigma: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (
        (frame.astype(np.float32) + rng.normal(0, sigma, frame.shape)).clip(0, 255).astype(np.uint8)
    )


def bare_walls() -> np.ndarray:  # bare walls everywhere except one textured cell
    f = np.full((120, 160), 130, np.uint8)
    f[40:80, 40:80] = room()[40:80, 40:80]
    return f


@pytest.mark.parametrize("sigma", [1.0, 2.0, 3.0])
def test_noisy_bare_walls_never_alert(sigma):
    w = SceneWatch()
    results = [w.check(noisy(bare_walls(), sigma, i), i * 0.5, None) for i in range(120)]
    assert all(r.change == "none" for r in results)
    assert max(r.blocked or 0.0 for r in results) < 0.2


@pytest.mark.parametrize("sigma", [1.0, 3.0])
def test_noisy_room_day_and_night_stays_under_the_refresh_limit(sigma):
    w = SceneWatch()
    w.check(noisy(room(), sigma, 0), 0, None)
    shares = [w.check(noisy(night(), sigma, i), i * 0.5, None).blocked for i in range(1, 40)]
    assert max(shares) < REFRESH_BLOCKED_MAX


def test_noisy_hand_still_blocks_everything():
    w = SceneWatch()
    w.check(noisy(room(), 2.0, 0), 0, None)
    assert w.check(noisy(HAND, 2.0, 1), 0.5, None).blocked == 1.0


# -- security review: blur and gradual covering ---------------------------------


def blurred(frame: np.ndarray, passes: int = 3) -> np.ndarray:
    """A smeared or frosted lens: every pass averages each pixel with its neighbours."""
    f = frame.astype(np.float32)
    for _ in range(passes):
        f = (f + np.roll(f, 1, 0) + np.roll(f, -1, 0) + np.roll(f, 1, 1) + np.roll(f, -1, 1)) / 5
    return f.astype(np.uint8)


def test_smeared_lens_counts_as_blocked():
    w = SceneWatch()
    feed(w, room(), 0, 5)
    smear = (room().astype(np.float32) * 0.3 + 120).astype(np.uint8)  # outlines fade to 30%
    results = feed(w, noisy(smear, 1.0, 3), 5, 15)
    assert "blind" in [r.change for r in results]


def test_covering_step_by_step_is_not_absorbed():
    w = SceneWatch()
    feed(w, room(), 0, 70)
    t = 70.0
    covered = room()
    for width in (20, 40, 60, 80, 100, 120, 140, 160):  # a board pushed in, a tile column a minute
        covered[:, 0:width] = other()[:, 0:width]  # a patterned board, never flat
        results = feed(w, covered, t, 70)
        t += 70
        if "blind" in [r.change for r in results]:
            break
    assert w.alerted
