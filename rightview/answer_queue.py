from dataclasses import dataclass

from anyio import Event, current_time, move_on_after


MAX_WAITING = 4
QUEUE_TIMEOUT = 300
BUSY = "Rightview is busy. Try again in a minute."
STOPPED = "Rightview was stopped. Try again when it's back."


class QueueBusy(Exception):
    pass


class QueueStopped(Exception):
    pass


@dataclass(eq=False)
class _Ticket:
    expires_at: float
    ready_at: float | None = None
    running_json: bool = False


class AnswerQueue:
    """A FIFO used only on the app's event loop."""

    def __init__(self):
        self._tickets = []
        self._changed = None
        self._closed_signal = None
        self.closed = False

    def join(self):
        if self.closed:
            raise QueueStopped
        if len(self._tickets) >= 1 + MAX_WAITING:
            raise QueueBusy
        now = current_time()
        ticket = _Ticket(now + QUEUE_TIMEOUT)
        if not self._tickets:
            ticket.ready_at = now
            self._changed = Event()
        self._tickets.append(ticket)
        return ticket

    def close(self):
        self.closed = True
        if self._changed is not None:
            self._changed.set()
        if self._closed_signal is not None:
            self._closed_signal.set()
        return sum(not ticket.running_json for ticket in self._tickets)

    async def wait_closed(self):
        if not self.closed:
            if self._closed_signal is None:
                self._closed_signal = Event()
            await self._closed_signal.wait()

    def leave(self, ticket):
        if ticket not in self._tickets:
            return
        ahead = self._tickets.index(ticket)
        self._tickets.pop(ahead)
        if ahead == 0 and self._tickets:
            self._tickets[0].ready_at = current_time()
        self._changed.set()
        self._changed = Event()

    async def positions(self, ticket):
        last = None
        while True:
            if self.closed:
                raise QueueStopped
            ahead = self._tickets.index(ticket)
            if ahead == 0 and ticket.ready_at <= ticket.expires_at:
                return
            remaining = ticket.expires_at - current_time()
            if remaining <= 0:
                self.leave(ticket)
                raise QueueBusy
            if ahead != last:
                last = ahead
                yield ahead
                continue
            with move_on_after(remaining):
                await self._changed.wait()
