from dataclasses import dataclass

from anyio import Event, current_time, move_on_after


MAX_WAITING = 4
QUEUE_TIMEOUT = 300
BUSY = "Rightview is busy. Try again in a minute."


class QueueBusy(Exception):
    pass


@dataclass(eq=False)
class _Ticket:
    expires_at: float
    ready_at: float | None = None


class AnswerQueue:
    """A FIFO used only on the app's event loop."""

    def __init__(self):
        self._tickets = []
        self._changed = None

    def join(self):
        if len(self._tickets) >= 1 + MAX_WAITING:
            raise QueueBusy
        now = current_time()
        ticket = _Ticket(now + QUEUE_TIMEOUT)
        if not self._tickets:
            ticket.ready_at = now
            self._changed = Event()
        self._tickets.append(ticket)
        return ticket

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
