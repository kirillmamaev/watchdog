from mamaev_watchdog.online import recovery_message, startup_message


def start(**kw):
    args = dict(problem=None, guarding=True, rebooted=True, froze=False, paused=False, warnings=[])
    args.update(kw)
    return startup_message(**args)


def test_reboot():
    assert start() == "Hello, Watchdog restarted and is back online. Guard mode is on."


def test_reboot_resting():
    assert (
        start(guarding=False) == "Hello, Watchdog restarted and is back online. Guard mode is off."
    )


def test_first_run():
    assert start(problem="missing", rebooted=False, guarding=False) == (
        "Hello, Watchdog is online. Guard mode is off."
    )


def test_damaged_state():
    assert start(problem="damaged", guarding=False) == (
        "Hello, Watchdog is back online. It couldn't read its saved guard mode, so it's "
        "resting. Send /guard to start guarding again."
    )


def test_same_boot_restart_with_a_reason():
    assert start(rebooted=False, froze=True) == (
        "Hello, Watchdog is back online. Guard mode is on. "
        "Watchdog restarted after the camera froze."
    )


def test_froze_paused_and_warnings_in_order():
    text = start(guarding=False, froze=True, paused=True, warnings=["Ignore list is invalid."])
    assert text.endswith(
        "Guard mode is off. Watchdog restarted after the camera froze. The camera keeps "
        "freezing, so guard mode is paused. Send /guard to try again. Ignore list is invalid."
    )


def test_no_offline_times_in_messages():
    for text in (start(), start(rebooted=False, froze=True), start(problem="damaged")):
        assert "offline" not in text and ":" not in text.split("Hello,")[1][:40]


def test_recovery():
    assert recovery_message(8, True, 0) == (
        "Watchdog is back online after 8 minutes without internet. Guard mode is on."
    )


def test_recovery_singulars_and_missed_motion():
    assert recovery_message(0, False, 1) == (
        "Watchdog is back online after 1 minute without internet. Guard mode is off. "
        "Motion was detected 1 time while offline."
    )
    assert recovery_message(5, True, 2).endswith("Motion was detected 2 times while offline.")


def test_names_are_used_everywhere():
    text = start(name="Front Door", froze=True)
    assert text.startswith("Hello, Front Door restarted and is back online.")
    assert "Front Door restarted after the camera froze." in text
    assert recovery_message(3, True, 0, name="Front Door").startswith("Front Door is back online")


def test_recovery_mentions_blocked_camera():
    text = recovery_message(5, True, 0, name="Rex", missed_blind=1)
    assert "The camera was blocked 1 time while offline." in text


def test_recovery_without_blocked_camera_says_nothing_about_it():
    assert "blocked" not in recovery_message(5, True, 2, name="Rex")
