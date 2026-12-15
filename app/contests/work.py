"""One bounded, actor-ordered queue per bot process."""
import asyncio
import logging
from collections import deque
from contextvars import ContextVar

received = ContextVar("contest_received", default=None)
log = logging.getLogger(__name__)


class Work:
    def __init__(self, limit=4, capacity=64):
        self.limit, self.capacity = limit, capacity
        self.waiting = deque()
        self.pending = {}
        self.active = {}
        self.notices = set()
        self.closed = False

    def submit(self, actor, action, when, job, *, run=None):
        key = actor, action
        if key in self.pending:
            return "duplicate"
        if self.closed or len(self.pending) >= self.capacity:
            return "full"
        self.pending[key] = (when, run)
        self.waiting.append((key, job))
        self._pump()
        return "accepted"

    def _pump(self):
        while not self.closed and len(self.active) < self.limit:
            item = next((x for x in self.waiting if x[0][0] not in self.active), None)
            if item is None:
                return
            self.waiting.remove(item)
            key, job = item
            task = asyncio.create_task(self._run(key, job))
            self.active[key[0]] = task
            task.add_done_callback(lambda _, k=key: self._done(k))

    async def _run(self, key, job):
        received.set(self.pending[key][0])
        try:
            await job()
        except Exception as exc:
            log.warning("Contest job failed (%s)", type(exc).__name__)

    def _done(self, key):
        self.active.pop(key[0])
        self.pending.pop(key)
        self._pump()

    def notice(self, factory):
        # A slow Telegram response must not stall moderation either.
        if self.closed or len(self.notices) >= 16:
            return

        async def send():
            try:
                async with asyncio.timeout(3):
                    await factory()
            except Exception:
                log.warning("Contest acknowledgement unavailable")

        task = asyncio.create_task(send())
        self.notices.add(task)
        task.add_done_callback(self.notices.discard)

    def joining(self, run, end):
        # Zero is a referral whose contest is only known after a DB lookup.
        return any(r in (0, run) and when < end for when, r in self.pending.values())

    async def shutdown(self):
        self.closed = True
        while self.waiting:
            key, _ = self.waiting.popleft()
            self.pending.pop(key)
        tasks = [*self.active.values(), *self.notices]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
