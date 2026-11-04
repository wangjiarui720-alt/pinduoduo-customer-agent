"""Strict worker exit proof using AST/fake I/O, without Qt or account imports.

The real-executor case blocks a threading.Event, never a socket. It verifies
that cancelling an asyncio awaiter cannot make a still-running HTTP executor
look stopped. All waiting belongs to the standard worker thread under test.
"""
import ast
import asyncio
import copy
from pathlib import Path
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock


_SOURCE = Path(__file__).resolve().parents[1] / "ui" / "auto_reply" / "threads.py"


def _method(name, *, async_api, default_channel=None):
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"), filename=str(_SOURCE))
    native = next(node for node in tree.body
                  if isinstance(node, ast.ClassDef) and node.name == "AutoReplyThread")
    method = copy.deepcopy(next(node for node in native.body
                               if isinstance(node, ast.FunctionDef) and node.name == name))
    # The imported PDDChannel only supplies the legacy constructor in run().
    # Replace it with the injected fake without importing its DB/Qt graph.
    method.body = [node for node in method.body if not isinstance(node, ast.ImportFrom)]
    scope = {"asyncio": async_api, "PDDChannel": default_channel,
             "get_logger": lambda *_: Mock(), "super": lambda: NS(__init__=lambda: None)}
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(_SOURCE), "exec"), scope)
    return scope[name]


class FakeTask:
    def __init__(self, events):
        self.events = events
    def done(self):
        return False
    def cancel(self):
        self.events.append("cancel-task")


class FakeLoop:
    def __init__(self, events, *, drain_error=False, close_error=False):
        self.events, self.closed = events, False
        self.drain_error, self.close_error = drain_error, close_error
    def create_task(self, value):
        self.events.append("create-task")
        return value
    def run_forever(self):
        self.events.append("run")
    def is_running(self):
        return False
    def is_closed(self):
        return self.closed
    def run_until_complete(self, awaitable):
        self.events.append(awaitable)
        if awaitable == "drain-executor" and self.drain_error:
            raise RuntimeError("injected executor shutdown failure")
    def shutdown_default_executor(self):
        self.events.append("request-executor-drain")
        return "drain-executor"
    def close(self):
        self.events.append("close-loop")
        if self.close_error:
            raise RuntimeError("injected loop close failure")
        self.closed = True


class StrictWorkerCleanupTests(unittest.TestCase):
    def make_fake(self, *, strict=True, pending=True, drain_error=False, close_error=False):
        events = []
        loop = FakeLoop(events, drain_error=drain_error, close_error=close_error)
        task = FakeTask(events)
        api = NS(new_event_loop=lambda: loop, set_event_loop=lambda _: None,
                 all_tasks=lambda _: [task] if pending else [],
                 gather=lambda *_, **__: "drain-tasks")
        channel = NS(start_account=lambda **_: "start-account")
        host = NS()
        initialize = _method("__init__", async_api=api)
        initialize(host, {"shop_id": "fake-shop", "user_id": "fake-user"},
                   channel_factory=(lambda: channel) if strict else None)
        host.connection_success = NS(emit=Mock())
        host.connection_failed = NS(emit=Mock())
        run = _method("run", async_api=api, default_channel=lambda: channel)
        return host, run, loop, events

    def test_strict_cleanup_drains_cancelled_tasks_then_executor_before_loop_close(self):
        host, run, loop, events = self.make_fake()
        self.assertFalse(host._reception_cleanup_confirmed)
        self.assertFalse(host._reception_cleanup_started)
        run(host)
        self.assertLess(events.index("cancel-task"), events.index("drain-tasks"))
        self.assertLess(events.index("drain-tasks"), events.index("drain-executor"))
        self.assertLess(events.index("drain-executor"), events.index("close-loop"))
        self.assertTrue(loop.closed)
        self.assertTrue(host._reception_cleanup_confirmed)
        self.assertTrue(host._reception_cleanup_started)

    def test_strict_executor_must_be_drained_even_without_remaining_asyncio_tasks(self):
        host, run, loop, events = self.make_fake(pending=False)
        run(host)
        self.assertIn("drain-executor", events)
        self.assertTrue(loop.closed)
        self.assertTrue(host._reception_cleanup_confirmed)

    def test_failed_executor_drain_does_not_confirm_cleanup_or_close_the_loop(self):
        host, run, loop, events = self.make_fake(drain_error=True)
        run(host)
        self.assertFalse(host._reception_cleanup_confirmed)
        self.assertFalse(loop.closed)
        self.assertNotIn("close-loop", events)
        host.logger.warning.assert_called_once()

    def test_failed_loop_close_does_not_confirm_cleanup(self):
        host, run, _loop, _events = self.make_fake(close_error=True)
        run(host)
        self.assertFalse(host._reception_cleanup_confirmed)
        host.logger.warning.assert_called_once()

    def test_legacy_default_keeps_its_existing_close_behavior(self):
        host, run, loop, events = self.make_fake(strict=False)
        run(host)
        self.assertTrue(loop.closed)
        self.assertNotIn("drain-executor", events)
        self.assertNotIn("cancel-task", events)
        self.assertFalse(hasattr(host, "_reception_cleanup_confirmed"))

    def test_stop_queued_before_cleanup_cannot_interrupt_cleanup_when_it_runs_late(self):
        host, _run, loop, _events = self.make_fake()
        host.loop = loop
        loop.is_running = lambda: True
        queued = []
        api = NS(run_coroutine_threadsafe=lambda coro, _: queued.append(coro))
        host.channel = NS(set_reply_enabled=Mock(), request_stop=Mock())
        _method("stop", async_api=api)(host)
        self.assertEqual(len(queued), 1)
        host._reception_cleanup_started = True
        asyncio.run(queued[0])
        host.channel.request_stop.assert_not_called()

    def test_real_executor_keeps_only_worker_alive_until_fake_network_io_finishes(self):
        entered, release, network_done, worker_done = (threading.Event() for _ in range(4))

        def fake_network_io():
            entered.set()
            release.wait(2.0)
            network_done.set()

        async def start_account(**_):
            asyncio.create_task(asyncio.to_thread(fake_network_io))
            while not entered.is_set():
                await asyncio.sleep(0.001)
            asyncio.get_running_loop().stop()
            await asyncio.sleep(3600)

        async def stop_connections():
            self.fail("a repeated stop must not interrupt executor drain")
        channel = NS(start_account=start_account, set_reply_enabled=Mock(),
                     request_stop=Mock(), stop_all_connections=stop_connections)
        host = NS()
        _method("__init__", async_api=asyncio)(
            host, {"shop_id": "fake-shop", "user_id": "fake-user"}, channel_factory=lambda: channel)
        host.connection_success, host.connection_failed = NS(emit=Mock()), NS(emit=Mock())
        run = _method("run", async_api=asyncio)
        def target():
            try:
                run(host)
            finally:
                worker_done.set()
        worker = threading.Thread(target=target, daemon=True)
        worker.start()
        try:
            self.assertTrue(entered.wait(1.0))
            self.assertFalse(worker_done.wait(0.05), "cancelled awaiter still owns pending executor I/O")
            self.assertFalse(host.loop.is_closed())
            self.assertFalse(host._reception_cleanup_confirmed)
            self.assertTrue(host._reception_cleanup_started)
            _method("stop", async_api=asyncio)(host)
            _method("stop", async_api=asyncio)(host)
            self.assertFalse(worker_done.wait(0.02), "UI close retries cannot stop the executor-drain loop")
            self.assertFalse(host._reception_cleanup_confirmed)
            channel.set_reply_enabled.assert_called_with(False)
            channel.request_stop.assert_not_called()
        finally:
            release.set()
            worker.join(2.0)
        self.assertFalse(worker.is_alive())
        self.assertTrue(network_done.is_set())
        self.assertTrue(worker_done.is_set())
        self.assertTrue(host.loop.is_closed())
        self.assertTrue(host._reception_cleanup_confirmed)


if __name__ == "__main__":
    unittest.main()
