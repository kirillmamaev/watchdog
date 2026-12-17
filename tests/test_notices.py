import asyncio

import pytest

from mamaev_watchdog.notices import Outbox


class FakeSend:
    """A send function: returns the results in turn (True delivered, False refused), then True.

    `during` is awaited while the first message is being sent, to add things meanwhile.
    """

    def __init__(self, *results, during=None):
        self.results = list(results)
        self.during = during
        self.tried = []
        self.delivered = []

    async def __call__(self, text):
        self.tried.append(text)
        if self.during is not None:
            during, self.during = self.during, None
            await during()
        ok = self.results.pop(0) if self.results else True
        if ok:
            self.delivered.append(text)
        return ok


GREETING = "Hello, Watchdog is online."
DISK = "Watchdog: the SD card is almost full"
DISK_OK = "Watchdog: the SD card has space again"
HEAT = "Watchdog: the Pi is too hot"


async def test_empty_outbox_sends_nothing():
    outbox, send = Outbox(), FakeSend()
    await outbox.flush(send)
    assert send.tried == []
    assert outbox.waiting == []


async def test_messages_go_out_in_the_order_they_were_added():
    outbox, send = Outbox(), FakeSend()
    outbox.add(GREETING)
    outbox.add_health("disk", "appear", DISK)
    outbox.add_notice("Snooze over.")
    await outbox.flush(send)
    assert send.delivered == [GREETING, DISK, "Snooze over."]
    assert outbox.waiting == []


async def test_refused_greeting_stays_first():
    outbox = Outbox()
    outbox.add(GREETING)
    await outbox.flush(FakeSend(False))
    outbox.add_health("disk", "appear", DISK)
    outbox.add_notice("Back online.")
    await outbox.flush(FakeSend(False))
    assert outbox.waiting == [GREETING, DISK, "Back online."]
    send = FakeSend()
    await outbox.flush(send)
    assert send.delivered == [GREETING, DISK, "Back online."]


async def test_notices_waiting_together_go_out_as_one_message():
    outbox, send = Outbox(), FakeSend()
    outbox.add_notice("Snooze over. Nothing happened.")
    outbox.add_notice("Back online after 5 minutes.")
    assert outbox.waiting == ["Snooze over. Nothing happened. Back online after 5 minutes."]
    await outbox.flush(send)
    assert send.delivered == ["Snooze over. Nothing happened. Back online after 5 minutes."]


async def test_a_later_notice_joins_the_waiting_one_in_its_place():
    outbox = Outbox()
    outbox.add_notice("First.")
    outbox.add_health("disk", "appear", DISK)
    outbox.add_notice("Second.")
    assert outbox.waiting == ["First. Second.", DISK]


async def test_plain_messages_are_never_merged():
    outbox = Outbox()
    outbox.add(GREETING)
    outbox.add_notice("Back online.")
    outbox.add("Another.")
    assert outbox.waiting == [GREETING, "Back online.", "Another."]


async def test_problem_that_cleared_before_its_alert_went_out_sends_nothing():
    outbox, send = Outbox(), FakeSend()
    outbox.add_health("disk", "appear", DISK)
    outbox.add_health("disk", "clear", DISK_OK)
    assert outbox.waiting == []
    await outbox.flush(send)
    assert send.tried == []


async def test_a_clear_only_drops_its_own_problem():
    outbox = Outbox()
    outbox.add_health("disk", "appear", DISK)
    outbox.add_health("heat", "clear", "Watchdog: the Pi has cooled down")
    outbox.add_health("power", "once", "Watchdog: the power dipped")
    assert outbox.waiting == [
        DISK,
        "Watchdog: the Pi has cooled down",
        "Watchdog: the power dipped",
    ]


async def test_a_clear_without_a_waiting_alert_is_queued():
    outbox = Outbox()
    outbox.add_health("disk", "clear", DISK_OK)
    assert outbox.waiting == [DISK_OK]


async def test_clear_arriving_while_its_alert_is_sent_is_sent_after_it():
    outbox = Outbox()

    async def meanwhile():
        outbox.add_health("disk", "clear", DISK_OK)
        await outbox.flush(FakeSend())  # the hourly check: a flush is already running

    outbox.add_health("disk", "appear", DISK)
    send = FakeSend(during=meanwhile)
    await outbox.flush(send)
    assert send.delivered == [DISK, DISK_OK]


async def test_clear_arriving_while_its_alert_is_refused_waits_behind_it():
    outbox = Outbox()

    async def meanwhile():
        outbox.add_health("disk", "clear", DISK_OK)

    outbox.add_health("disk", "appear", DISK)
    await outbox.flush(FakeSend(False, during=meanwhile))
    assert outbox.waiting == [DISK, DISK_OK]


async def test_message_added_during_a_send_never_overtakes_it():
    outbox = Outbox()

    async def meanwhile():
        outbox.add_health("heat", "appear", HEAT)

    outbox.add_health("disk", "appear", DISK)
    send = FakeSend(during=meanwhile)
    await outbox.flush(send)
    assert send.delivered == [DISK, HEAT]


async def test_refused_send_stays_first_and_stops_the_flush():
    outbox = Outbox()
    for text in ("a", "b", "c"):
        outbox.add(text)
    send = FakeSend(True, False)
    await outbox.flush(send)
    assert send.tried == ["a", "b"]
    assert outbox.waiting == ["b", "c"]
    send = FakeSend()
    await outbox.flush(send)  # the next good probe
    assert send.delivered == ["b", "c"]
    assert outbox.waiting == []


async def test_notice_added_while_one_is_sent_is_kept_and_sent_once():
    outbox = Outbox()

    async def meanwhile():
        outbox.add_notice("Later.")

    outbox.add_notice("First.")
    send = FakeSend(during=meanwhile)
    await outbox.flush(send)
    assert send.delivered == ["First.", "Later."]
    assert outbox.waiting == []


async def test_notice_added_while_one_is_refused_joins_it():
    outbox = Outbox()

    async def meanwhile():
        outbox.add_notice("Later.")

    outbox.add_notice("First.")
    await outbox.flush(FakeSend(False, during=meanwhile))
    assert outbox.waiting == ["First. Later."]
    send = FakeSend()
    await outbox.flush(send)
    assert send.delivered == ["First. Later."]


async def test_refused_notice_takes_a_later_notice_with_it_to_the_front():
    outbox = Outbox()

    async def meanwhile():
        outbox.add_health("disk", "appear", DISK)
        outbox.add_notice("Later.")

    outbox.add_notice("First.")
    await outbox.flush(FakeSend(False, during=meanwhile))
    assert outbox.waiting == ["First. Later.", DISK]


async def test_plain_message_added_during_a_send_is_not_merged():
    outbox = Outbox()

    async def meanwhile():
        outbox.add("Plain.")

    outbox.add_notice("First.")
    await outbox.flush(FakeSend(False, during=meanwhile))
    assert outbox.waiting == ["First.", "Plain."]


async def test_has_notice_counts_one_being_sent():
    outbox = Outbox()
    seen = []

    async def meanwhile():
        seen.append(outbox.has_notice)
        seen.append(outbox.waiting)

    assert outbox.has_notice is False
    outbox.add(GREETING)
    assert outbox.has_notice is False
    outbox.add_notice("Back online.")
    assert outbox.has_notice is True
    await outbox.flush(FakeSend())
    assert outbox.has_notice is False

    outbox.add_notice("Back online.")
    await outbox.flush(FakeSend(during=meanwhile))
    assert seen == [True, []]  # being sent: not waiting, but still a notice
    assert outbox.has_notice is False


async def test_second_flush_while_one_runs_returns_at_once():
    outbox = Outbox()
    second = FakeSend()

    async def meanwhile():
        outbox.add("b")
        await asyncio.wait_for(outbox.flush(second), 0.1)

    outbox.add("a")
    first = FakeSend(during=meanwhile)
    await outbox.flush(first)
    assert second.tried == []
    assert first.delivered == ["a", "b"]


async def test_a_bug_in_send_keeps_the_message():
    outbox = Outbox()
    outbox.add("a")

    async def broken(text):
        raise RuntimeError("bug")

    with pytest.raises(RuntimeError):
        await outbox.flush(broken)
    assert outbox.waiting == ["a"]
    send = FakeSend()
    await outbox.flush(send)  # not stuck "sending"
    assert send.delivered == ["a"]


async def test_cancelled_send_keeps_the_message():
    outbox = Outbox()
    outbox.add("a")
    started = asyncio.Event()

    async def hangs(text):
        started.set()
        await asyncio.sleep(3600)

    task = asyncio.create_task(outbox.flush(hangs))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert outbox.waiting == ["a"]


def test_notices_never_merge_past_the_length_limit():
    outbox = Outbox(max_length=20)
    outbox.add_notice("a" * 12)
    outbox.add_notice("b" * 7)  # 12 + 1 + 7 = 20: fits
    outbox.add_notice("c" * 3)  # would make 24: a notice of its own
    assert outbox.waiting == ["a" * 12 + " " + "b" * 7, "c" * 3]


def test_default_length_limit_is_telegrams():
    outbox = Outbox()
    outbox.add_notice("a" * 4000)
    outbox.add_notice("b" * 200)
    assert len(outbox.waiting) == 2


async def test_refused_notice_takes_along_a_later_one_only_if_it_fits():
    outbox = Outbox(max_length=20)
    outbox.add_notice("a" * 15)

    async def during():
        outbox.add_notice("b" * 10)

    await outbox.flush(FakeSend(False, during=during))
    assert outbox.waiting == ["a" * 15, "b" * 10]
