"""Controlled executor/future and synthetic thread tests; no Qt/DB/HTTP."""
import asyncio
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import replace
import json
import math
import threading
import unittest
from unittest.mock import Mock

from core.reception_pdd_pending import PddPendingObservation, PddPendingReference
from core.reception_pdd_pending_tail import FreshPddPendingProof, PddPendingTailObservation
from core.reception_pdd_pending_runtime import (PddPendingRuntime,
    PDD_PENDING_RUNTIME_PHASES, PDD_PENDING_RUNTIME_REASONS)


def reference(message="100", page=1):
    return PddPendingReference("private-shop", "private-user", "private-login", "private-buyer",
        message, "private-body", 123, 4, 0., page)


def page_result(page, refs=(), more=False):
    refs = tuple(refs)
    return PddPendingObservation("OBSERVED", "PDD_PENDING_PAGE_OBSERVED", refs,
                                 len(refs), 0, 0, more, page)


class ControlledExecutor(Executor):
    def __init__(self):
        self.jobs = []
    def submit(self, fn, /, *args, **kwargs):
        future = Future()
        future.set_running_or_notify_cancel()  # A running physical job cannot be cancelled.
        self.jobs.append((future, fn, args, kwargs))
        return future
    def pending(self):
        return [job for job in self.jobs if not job[0].done()]
    def complete(self, job=None):
        future, fn, args, kwargs = job or self.pending()[0]
        try:
            value = fn(*args, **kwargs)
        except BaseException as exc:
            future.set_exception(exc)
        else:
            future.set_result(value)


class ConstructorTests(unittest.TestCase):
    def test_inert_constructor_and_arm_requires_worker_loop(self):
        callback = Mock(side_effect=AssertionError("must not run"))
        runtime = PddPendingRuntime(is_current=callback, discover_page=callback,
            verify_tail=callback, eligible=callback, admit=callback)
        self.assertEqual(runtime.metadata()["phase"], "OFF")
        self.assertFalse(runtime.metadata()["can_send"])
        callback.assert_not_called()
        with self.assertRaises(RuntimeError): runtime.arm(object())
        runtime.dispose()
        callback.assert_not_called()


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.executor = ControlledExecutor()
        self.now, self.source, self.work = 10., True, True
        self.run = object()
        self.discoveries, self.verified, self.admitted = [], [], []
        self.pages = lambda page, run: page_result(page)
        self.tail_result = None
        self.eligibility = lambda ref, run: True
        self.admission = None
        self.runtime = self.make_runtime()
    def make_runtime(self, **changes):
        fields = dict(is_current=lambda run: self.source and run is self.run,
            discover_page=self.discover, verify_tail=self.verify, eligible=lambda ref, run: self.eligibility(ref, run),
            admit=self.admit, work_available=lambda run: self.work, clock=lambda: self.now,
            interval=.001, executor=self.executor)
        fields.update(changes)
        return PddPendingRuntime(**fields)
    def discover(self, page, run):
        self.discoveries.append((page, run))
        return self.pages(page, run)
    def verify(self, ref, run):
        self.verified.append((ref, run))
        if self.tail_result is not None:
            return self.tail_result(ref, run)
        proof = FreshPddPendingProof(ref, self.now, self.now, 7, 1, self.now + 12.)
        return PddPendingTailObservation("VERIFIED", "PDD_PENDING_TAIL_VERIFIED", proof, 4, 1)
    async def admit(self, ref, proof, run):
        self.admitted.append((ref, proof, run))
        return True if self.admission is None else await self.admission(ref, proof, run)
    async def spin(self, predicate=lambda: True, steps=100):
        for _ in range(steps):
            if predicate(): return
            await asyncio.sleep(0)
        self.fail("bounded synthetic event did not occur")
    async def flush(self, count=8):
        for _ in range(count): await asyncio.sleep(0)
    async def next_cycle(self):
        self.now += 1.
        await asyncio.sleep(.003)
        await self.flush()
    async def arm(self):
        self.runtime.arm(self.run)
        await self.spin(lambda: bool(self.executor.pending()))
    async def asyncTearDown(self):
        self.runtime.dispose()
        await self.flush()
        for job in self.executor.pending(): self.executor.complete(job)
        await self.flush()
        self.assertFalse(self.runtime.metadata()["io_busy"])
    async def test_empty_page_advances_and_does_not_fake_auto_send_readiness(self):
        self.pages = lambda page, run: page_result(page, more=True)
        await self.arm()
        self.executor.complete()
        await self.flush()
        meta = self.runtime.metadata()
        self.assertEqual(meta["page"], 2)
        self.assertEqual(meta["candidate_count"], 0)
        self.assertEqual(meta["read_count"], 1)
        self.assertEqual(meta["queued_total"], 0)
        self.assertFalse(meta["can_send"])
        self.assertEqual(self.verified, [])
    async def test_same_page_item_rotation_after_tail_failure_does_not_starve_next(self):
        refs = (reference("100"), reference("101"))
        self.pages = lambda page, run: page_result(page, refs)
        self.tail_result = lambda ref, run: PddPendingTailObservation("UNKNOWN", "PDD_PENDING_TAIL_PENDING_CHANGED")
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertIs(self.verified[0][0], refs[0])
        await self.next_cycle()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertIs(self.verified[1][0], refs[1])
        self.assertEqual(self.admitted, [])
    async def test_old_candidates_are_skipped_before_one_detailed_candidate(self):
        refs = (reference("100"), reference("101"), reference("102"))
        self.pages = lambda page, run: page_result(page, refs)
        self.eligibility = lambda ref, run: ref is refs[2]
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual([ref for ref, _ in self.verified], [refs[2]])
        self.assertEqual(len(self.admitted), 1)
        self.assertEqual(self.runtime.metadata()["queued_total"], 1)
        self.assertEqual(self.runtime.metadata()["blocked_count"], 2)
    async def test_all_old_head_page_moves_to_later_page(self):
        self.pages = lambda page, run: page_result(page, (reference(str(i), page) for i in (100, 101)), more=page == 1)
        self.eligibility = lambda ref, run: ref.page == 2
        await self.arm()
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["page"], 2)
        self.assertEqual(self.verified, [])
        await self.next_cycle()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.verified[0][0].page, 2)
        self.assertEqual(self.runtime.metadata()["page"], 1)
    async def test_unavailable_later_page_returns_to_head_and_admits_fresh_candidate(self):
        self.pages = lambda page, run: page_result(page, more=True)
        await self.arm()
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["page"], 2)

        ref = reference()
        self.pages = lambda page, run: (
            PddPendingObservation("UNKNOWN", "PDD_PENDING_RESPONSE_UNVERIFIED", page=page)
            if page > 1 else page_result(page, (ref,)))
        await self.next_cycle()
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["last_failure"], "PDD_PENDING_RUNTIME_DISCOVERY_UNVERIFIED")
        self.assertEqual(self.runtime.metadata()["page"], 1)
        self.assertFalse(self.admitted)

        await self.next_cycle()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual([page for page, _ in self.discoveries], [1, 2, 1])
        self.assertEqual([item for item, _, _ in self.admitted], [ref])

    async def test_page_256_wraps_without_claiming_complete(self):
        self.pages = lambda page, run: page_result(page, more=True)
        self.runtime.arm(self.run)
        self.runtime._page = 256
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.discoveries[0][0], 256)
        self.assertEqual(self.runtime.metadata()["page"], 1)
    async def test_stop_new_run_keeps_real_running_future_and_old_result_cannot_move_cursor(self):
        self.pages = lambda page, run: page_result(page, (reference(),), more=True)
        old = self.run
        await self.arm()
        real = self.executor.pending()[0][0]
        self.assertTrue(real.running())
        self.assertTrue(self.runtime.stop(old))
        self.run = object()
        self.runtime.arm(self.run)
        await self.flush()
        self.assertFalse(real.cancelled())
        self.assertTrue(self.runtime.metadata()["io_busy"])
        self.assertEqual(len(self.executor.jobs), 1)
        self.assertFalse(self.runtime.stop(old))
        self.executor.complete()
        await self.spin(lambda: len(self.executor.jobs) == 2)
        self.assertEqual(self.runtime.metadata()["page"], 1)
        self.assertEqual(self.runtime.metadata()["candidate_count"], 0)
        self.assertEqual(self.admitted, [])
        self.assertIs(self.executor.pending()[0][2][1], self.run)
    async def test_stop_during_tail_discards_proof_and_keeps_busy_until_done(self):
        self.pages = lambda page, run: page_result(page, (reference(),))
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.runtime.stop(self.run)
        await self.flush()
        self.assertTrue(self.runtime.metadata()["io_busy"])
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.admitted, [])
        self.assertFalse(self.runtime.metadata()["io_busy"])
    async def test_cross_thread_stop_revokes_before_worker_cancellation_and_retains_real_future(self):
        await self.arm()
        real = self.executor.pending()[0][0]
        results = []
        thread = threading.Thread(target=lambda: results.append(self.runtime.stop(self.run)))
        thread.start()
        thread.join(timeout=1.)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [True])
        self.assertFalse(self.runtime.metadata()["armed"])
        self.assertTrue(self.runtime.metadata()["io_busy"])
        self.assertTrue(real.running())
        await self.flush()
        self.executor.complete()
        await self.flush()
        self.assertFalse(self.runtime.metadata()["io_busy"])
    async def test_dispose_cannot_be_rearmed_by_an_old_real_io_completion(self):
        self.pages = lambda page, run: page_result(page, (reference(),), more=True)
        await self.arm()
        self.runtime.dispose()
        self.assertTrue(self.runtime.metadata()["io_busy"])
        self.assertFalse(self.runtime.arm(object()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(len(self.executor.jobs), 1)
        self.assertEqual(self.admitted, [])
        self.assertFalse(self.runtime.metadata()["armed"])
    async def test_eligibility_callback_switching_run_cannot_write_new_offset(self):
        self.pages = lambda page, run: page_result(page, (reference(),), more=True)
        def switch(ref, run):
            self.run = object()
            self.runtime.arm(self.run)
            return True
        self.eligibility = switch
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: len(self.executor.jobs) == 2)
        self.assertEqual(self.runtime.metadata()["page"], 1)
        self.assertEqual(self.runtime._offsets, {})
        self.assertEqual(self.verified, [])
    async def test_false_future_payload_is_rejected_after_actual_completion(self):
        self.pages = lambda page, run: False
        await self.arm()
        real = self.executor.pending()[0][0]
        self.runtime.stop(self.run)
        await self.flush()
        self.assertTrue(self.runtime.metadata()["io_busy"])
        self.assertFalse(real.done())
        self.executor.complete()
        await self.flush()
        self.assertFalse(self.runtime.metadata()["io_busy"])
        self.assertEqual(self.admitted, [])
        self.run = object()
        await self.arm()
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["last_failure"], "PDD_PENDING_RUNTIME_INVALID_DISCOVERY")
    async def test_live_work_gate_prevents_new_io_but_presend_reverify_can_use_slot(self):
        self.work = False
        self.runtime.arm(self.run)
        await self.flush()
        self.assertEqual(self.executor.jobs, [])
        ref = reference()
        pending = asyncio.create_task(self.runtime.reverify(ref, self.run))
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        self.assertTrue((await pending).tail_verified)
        self.assertEqual(self.admitted, [])
    async def test_reverify_inside_admit_shares_slot_sequentially_without_deadlock(self):
        ref = reference()
        self.pages = lambda page, run: page_result(page, (ref,))
        async def admission(item, proof, run):
            self.work = False
            checked = await self.runtime.reverify(item, run)
            return checked is not None and checked.tail_verified
        self.admission = admission
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.spin(lambda: len(self.executor.jobs) == 3)
        self.assertEqual(len(self.executor.pending()), 1)
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["queued_total"], 1)
        self.assertEqual(self.runtime.metadata()["read_count"], 3)
    async def test_cancelled_reverify_waiter_does_not_free_running_io_for_new_cycle(self):
        self.work = False
        self.runtime.arm(self.run)
        await self.flush()
        pending = asyncio.create_task(self.runtime.reverify(reference(), self.run))
        await self.spin(lambda: bool(self.executor.pending()))
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError): await pending
        self.assertTrue(self.runtime.metadata()["io_busy"])
        self.runtime.stop(self.run)
        self.run, self.work = object(), True
        self.runtime.arm(self.run)
        await self.flush()
        self.assertEqual(len(self.executor.jobs), 1)
        self.executor.complete()
        await self.spin(lambda: len(self.executor.jobs) == 2)
    async def test_expired_wrong_target_or_false_tail_never_admitted(self):
        ref = reference()
        self.pages = lambda page, run: page_result(page, (ref,))
        def expired(item, run):
            proof = FreshPddPendingProof(item, 1., 2., 7, 1, 3.)
            return PddPendingTailObservation("VERIFIED", "PDD_PENDING_TAIL_VERIFIED", proof)
        self.tail_result = expired
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.admitted, [])
        self.assertEqual(self.runtime.metadata()["last_failure"], "PDD_PENDING_RUNTIME_INVALID_TAIL")
        self.tail_result = lambda item, run: False
        await self.next_cycle()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.admitted, [])
    async def test_wrong_reference_in_late_tail_and_malformed_reason_are_rejected(self):
        ref = reference()
        self.pages = lambda page, run: page_result(page, (ref,))
        def wrong(item, run):
            proof = FreshPddPendingProof(replace(item), self.now, self.now, 7, 1, self.now + 12)
            return PddPendingTailObservation("VERIFIED", "PDD_PENDING_TAIL_VERIFIED", proof)
        self.tail_result = wrong
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.admitted, [])
        self.tail_result = lambda *_args: PddPendingTailObservation("UNKNOWN", {"private-body": "secret"})
        await self.next_cycle()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["last_failure"], "PDD_PENDING_RUNTIME_INVALID_TAIL")
        self.assertEqual(self.admitted, [])
    async def test_admit_callback_stopping_run_cannot_increment_queued_or_revive_it(self):
        self.pages = lambda page, run: page_result(page, (reference(),))
        async def stop(ref, proof, run):
            self.runtime.stop(run)
            return True
        self.admission = stop
        await self.arm()
        self.executor.complete()
        await self.spin(lambda: bool(self.executor.pending()))
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime.metadata()["queued_total"], 0)
        self.assertFalse(self.runtime.metadata()["armed"])
    async def test_clock_regression_or_nan_cannot_admit_old_callback(self):
        self.pages = lambda page, run: page_result(page, (reference(),))
        await self.arm()
        self.now = 9.
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.admitted, [])
        self.assertEqual(self.runtime.metadata()["last_failure"], "PDD_PENDING_RUNTIME_CLOCK_INVALID")
        self.runtime.dispose()
        self.runtime = self.make_runtime(clock=lambda: math.nan)
        self.runtime.arm(self.run)
        await self.flush()
        self.assertFalse(self.runtime.metadata()["armed"])
        self.assertEqual(len(self.executor.jobs), 1)
        self.runtime.dispose()
        self.runtime = self.make_runtime(clock=lambda: 1e308)
        self.runtime.arm(self.run)
        await self.flush()
        self.assertFalse(self.runtime.metadata()["armed"])
        self.assertEqual(self.runtime.metadata()["last_failure"], "PDD_PENDING_RUNTIME_CLOCK_INVALID")
        self.assertEqual(len(self.executor.jobs), 1)
    async def test_discovery_period_is_anchored_at_start_not_io_completion(self):
        self.runtime.dispose()
        self.runtime = self.make_runtime(interval=15.)
        await self.arm()
        self.now = 20.
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.runtime._next_start, 25.)
        self.assertEqual(len(self.executor.jobs), 1)
    async def test_invalid_strict_callback_values_and_metadata_privacy(self):
        self.pages = lambda page, run: page_result(page, (reference(),))
        self.eligibility = lambda ref, run: 1
        await self.arm()
        self.executor.complete()
        await self.flush()
        self.assertEqual(self.verified, [])
        meta = self.runtime.metadata()
        self.assertEqual(meta["last_failure"], "PDD_PENDING_RUNTIME_INVALID_ELIGIBILITY")
        self.assertIn(meta["phase"], PDD_PENDING_RUNTIME_PHASES)
        self.assertIn(meta["reason"], PDD_PENDING_RUNTIME_REASONS)
        for key in ("candidate_count", "queued_total", "read_count", "blocked_count", "page"):
            self.assertIs(type(meta[key]), int)
        for key in ("can_send", "io_busy", "busy", "in_flight", "armed", "running", "disposed"):
            self.assertIs(type(meta[key]), bool)
        for private in ("private-shop", "private-user", "private-buyer", "private-body", "private-login"):
            self.assertNotIn(private, json.dumps(meta))


class ActualThreadTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_and_new_arm_do_not_overlap_a_real_blocked_executor_thread(self):
        entered, release = threading.Event(), threading.Event()
        calls, current = [], [object()]
        def discover(page, run):
            calls.append(run)
            entered.set()
            release.wait(timeout=2.)
            return page_result(page)
        async def admit(*_args): return True
        executor = ThreadPoolExecutor(max_workers=2)
        runtime = PddPendingRuntime(is_current=lambda run: run is current[0], discover_page=discover,
            verify_tail=lambda *_args: None, eligible=lambda *_args: True, admit=admit, executor=executor)
        try:
            old = current[0]
            runtime.arm(old)
            for _ in range(100):
                if entered.is_set(): break
                await asyncio.sleep(.001)
            self.assertTrue(entered.is_set())
            runtime.stop(old)
            current[0] = object()
            runtime.arm(current[0])
            await asyncio.sleep(.01)
            self.assertEqual(calls, [old])
            self.assertTrue(runtime.metadata()["io_busy"])
            release.set()
            for _ in range(100):
                if len(calls) == 2: break
                await asyncio.sleep(.001)
            self.assertEqual(calls, [old, current[0]])
        finally:
            runtime.dispose()
            release.set()
            await asyncio.sleep(.01)
            executor.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
