"""Change 5: the webhook loop survives a failing event (and a broken subscription)."""
from __future__ import annotations

import asyncio
import contextlib
import io
import unittest
from pathlib import Path

from _support import tempdir

from agentickit.daemon import webhook_loop
from agentickit.events import EventLog
from agentickit.models import Event, EventType


async def _until(cond, timeout=3.0):
    t0 = asyncio.get_running_loop().time()
    while not cond():
        if asyncio.get_running_loop().time() - t0 > timeout:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


class WebhookLoopTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.log = EventLog(Path(self._tmp.name) / "events.db")

    def tearDown(self):
        self.log.close()   # through the lock: a background outcome-record thread may be reading (bare _conn.close() segfaulted)
        self._tmp.cleanup()

    def test_a_failing_event_does_not_end_the_loop(self):
        fired = []

        async def fire(e):
            if e.task_id == "boom":
                raise RuntimeError("webhook target unreachable")
            fired.append((e.type, e.task_id))

        async def scenario():
            task = asyncio.create_task(webhook_loop(self.log, fire))
            await _until(lambda: len(self.log._subscribers) == 1)
            self.log.append(Event(task_id="boom", type=EventType.task_completed))
            self.log.append(Event(task_id="t1", type=EventType.agent_thought))    # not terminal
            self.log.append(Event(task_id="t2", type=EventType.task_failed))
            self.log.append(Event(task_id="t3", type=EventType.task_cancelled))
            await _until(lambda: len(fired) == 2)
            alive = not task.done()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            return alive

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            alive = asyncio.run(scenario())
        self.assertTrue(alive, "the loop must still be running after a failed fire")
        self.assertEqual(fired, [(EventType.task_failed, "t2"), (EventType.task_cancelled, "t3")])
        self.assertIn("[webhook] fire failed for task.completed boom", out.getvalue())

    def test_a_broken_subscription_is_reopened(self):
        real = self.log.subscribe
        calls = {"n": 0}

        def flaky_subscribe():
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("subscription broke")
            return real()

        self.log.subscribe = flaky_subscribe
        fired = []

        async def fire(e):
            fired.append(e.task_id)

        async def scenario():
            task = asyncio.create_task(webhook_loop(self.log, fire))
            await _until(lambda: len(self.log._subscribers) == 1)
            self.log.append(Event(task_id="after", type=EventType.task_completed))
            await _until(lambda: fired == ["after"])
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        with contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(scenario())
        self.assertEqual(calls["n"], 2)
        self.assertEqual(fired, ["after"])


if __name__ == "__main__":
    unittest.main()
