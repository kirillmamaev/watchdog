"""The outbox: messages waiting for Telegram, sent once it's reachable.

Kept in RAM only, to spare the SD card. It knows nothing about Telegram: `flush` gets
a send function that returns True when the message was delivered.
"""

from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

Send = Callable[[str], Awaitable[bool]]

MAX_LENGTH = 4096  # Telegram's limit for one message


@dataclass
class _Message:
    text: str
    notice: bool = False  # free text: joins any other notice waiting
    problem: str | None = None  # a health message: its problem and kind
    kind: str | None = None


class Outbox:
    """Messages in the order they were added, except that a notice joins the first notice
    still waiting (up to max_length). One flush at a time sends them.

    The message being sent is out of the queue, so nothing added meanwhile can change
    or remove it. If it's refused, it goes back first in line.
    """

    def __init__(self, max_length: int = MAX_LENGTH) -> None:
        self.max_length = max_length
        self._queue: deque[_Message] = deque()
        self._sending: _Message | None = None

    @property
    def waiting(self) -> list[str]:
        """The texts waiting, in order. Not the one being sent."""
        return [message.text for message in self._queue]

    @property
    def has_notice(self) -> bool:
        """A notice is waiting or being sent."""
        sending = self._sending is not None and self._sending.notice
        return sending or any(message.notice for message in self._queue)

    def add(self, text: str) -> None:
        """A message of its own, never joined to another (the greeting)."""
        self._queue.append(_Message(text))

    def add_notice(self, text: str) -> None:
        """Free text. It joins a notice already waiting, so they go out as one message,
        unless that would make the message too long for Telegram."""
        waiting = self._waiting_notice()
        if waiting is None or not self._fits(waiting.text, text):
            self._queue.append(_Message(text, notice=True))
        else:
            waiting.text = f"{waiting.text} {text}"

    def add_health(self, problem: str, kind: str, text: str) -> None:
        """A health message. A problem that cleared before its alert went out sends nothing."""
        if kind == "clear":
            for message in self._queue:
                if message.problem == problem and message.kind == "appear":
                    self._queue.remove(message)
                    return
        self._queue.append(_Message(text, problem=problem, kind=kind))

    async def flush(self, send: Send) -> None:
        """Send the waiting messages in order, stopping at the first one refused.

        A flush already running sends anything added meanwhile, so another returns at once.
        """
        if self._sending is not None:
            return
        while self._queue:
            message = self._queue.popleft()
            self._sending = message
            delivered = False
            try:
                delivered = await send(message.text)
            finally:
                self._sending = None
                if not delivered:
                    self._put_back(message)
            if not delivered:
                return

    def _waiting_notice(self) -> _Message | None:
        return next((message for message in self._queue if message.notice), None)

    def _put_back(self, message: _Message) -> None:
        """First in line again, taking along any notice added while it was being sent."""
        later = self._waiting_notice() if message.notice else None
        if later is not None and self._fits(message.text, later.text):
            self._queue.remove(later)
            message.text = f"{message.text} {later.text}"
        self._queue.appendleft(message)

    def _fits(self, first: str, second: str) -> bool:
        return len(first) + 1 + len(second) <= self.max_length
