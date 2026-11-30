"""Worker-loop pending polling with one retained, shielded executor IO slot.

Callbacks own discovery proof, source/epoch authorization and the original
dispatcher. This coordinator never generates, sends, writes Inbox or invents a
receipt. Construction starts no task/executor/IO. Metadata contains no targets.
"""
from __future__ import annotations

import asyncio
import inspect
import math
import threading
import time

from core.reception_pdd_pending import PddPendingObservation, PddPendingReference
from core.reception_pdd_pending_tail import PddPendingTailObservation, FreshPddPendingProof, _REASONS as _TAIL_REASONS


PDD_PENDING_RUNTIME_PHASES = frozenset({"OFF", "WAIT", "READING", "READY", "UNVERIFIED",
    "VERIFYING", "ADMITTING", "WAIT_IO"})
PDD_PENDING_RUNTIME_REASONS = frozenset({"PDD_PENDING_RUNTIME_OFF", "PDD_PENDING_RUNTIME_ARMED",
    "PDD_PENDING_RUNTIME_STOPPED", "PDD_PENDING_RUNTIME_DISPOSED", "PDD_PENDING_RUNTIME_WAIT_IO",
    "PDD_PENDING_RUNTIME_INTERVAL_WAIT", "PDD_PENDING_RUNTIME_WORK_BUSY", "PDD_PENDING_RUNTIME_READING_PAGE",
    "PDD_PENDING_RUNTIME_PAGE_OBSERVED", "PDD_PENDING_RUNTIME_VERIFYING_TAIL", "PDD_PENDING_RUNTIME_ADMITTING",
    "PDD_PENDING_RUNTIME_QUEUED", "PDD_PENDING_RUNTIME_SOURCE_NOT_CURRENT", "PDD_PENDING_RUNTIME_CLOCK_INVALID",
    "PDD_PENDING_RUNTIME_INVALID_WORK_GATE", "PDD_PENDING_RUNTIME_INVALID_DISCOVERY",
    "PDD_PENDING_RUNTIME_DISCOVERY_UNVERIFIED", "PDD_PENDING_RUNTIME_NO_ELIGIBLE",
    "PDD_PENDING_RUNTIME_ELIGIBILITY_REJECTED", "PDD_PENDING_RUNTIME_INVALID_ELIGIBILITY",
    "PDD_PENDING_RUNTIME_INVALID_TAIL", "PDD_PENDING_RUNTIME_TAIL_UNVERIFIED", "PDD_PENDING_RUNTIME_TAIL_VERIFIED",
    "PDD_PENDING_RUNTIME_ADMISSION_REJECTED", "PDD_PENDING_RUNTIME_INVALID_ADMISSION",
    "PDD_PENDING_RUNTIME_CALLBACK_FAILED", "PDD_PENDING_RUNTIME_IO_FAILED"})
_NO_RESULT = object()
_MAX_COUNT = 100000000


class PddPendingRuntime:
    def __init__(self, *, is_current, discover_page, verify_tail, eligible, admit,
                 work_available=None, clock=time.monotonic, interval=15.0, executor=None):
        if (any(not callable(value) for value in (is_current, discover_page, verify_tail, eligible, admit, clock))
                or work_available is not None and not callable(work_available)
                or type(interval) not in (int, float) or not math.isfinite(interval) or not 0 < interval <= 3600):
            raise ValueError("PDD_PENDING_RUNTIME_CONFIGURATION_INVALID")
        self._is_current, self._discover, self._verify = is_current, discover_page, verify_tail
        self._eligible, self._admit, self._work = eligible, admit, work_available
        self._clock, self._interval, self._executor = clock, float(interval), executor
        self._lock = threading.RLock()
        self._loop = self._task = self._run = self._lease = self._io_future = None
        self._disposed, self._active = False, 0
        self._page, self._offsets, self._candidate_count = 1, {}, 0
        self._last_clock, self._next_start = None, None
        self._phase, self._reason = "OFF", "PDD_PENDING_RUNTIME_OFF"
        self._last_failure = "PDD_PENDING_RUNTIME_OFF"
        self._queued_total = self._read_count = self._blocked_count = 0

    def _local(self, run, lease):
        with self._lock:
            return not self._disposed and self._run is run and self._lease is lease and run is not None

    def _state(self, run, lease, phase, reason, *, failure=False):
        with self._lock:
            if not self._local(run, lease):
                return
            self._phase, self._reason = phase, reason
            if failure:
                self._last_failure = reason
                self._blocked_count = min(_MAX_COUNT, self._blocked_count + 1)

    def _guard(self, run, lease):
        if not self._local(run, lease):
            return False
        try:
            current = self._is_current(run)
        except Exception:
            current = False
        if not self._local(run, lease):
            return False
        if current is not True:
            self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_SOURCE_NOT_CURRENT", failure=True)
            return False
        try:
            now = self._clock()
        except Exception:
            now = None
        with self._lock:
            if not self._local(run, lease):
                return False
            if (type(now) not in (int, float) or not math.isfinite(now) or now < 0
                    or self._last_clock is not None and now < self._last_clock):
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_CLOCK_INVALID", failure=True)
                return False
            self._last_clock = float(now)
        return True

    def _available(self, run, lease):
        if not self._guard(run, lease):
            return False
        try:
            value = True if self._work is None else self._work(run)
        except Exception:
            self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_CALLBACK_FAILED", failure=True)
            return False
        if not self._guard(run, lease):
            return False
        if type(value) is not bool:
            self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_WORK_GATE", failure=True)
            return False
        if not value:
            self._state(run, lease, "WAIT", "PDD_PENDING_RUNTIME_WORK_BUSY")
        return value

    def arm(self, opaque_run):
        """Arm a fresh opaque source-run identity; revoked identities are not reused."""
        loop = asyncio.get_running_loop()  # Only the original worker may arm.
        if opaque_run is None:
            raise ValueError("PDD_PENDING_RUNTIME_RUN_REQUIRED")
        with self._lock:
            if self._disposed:
                return False
            if self._loop is not None and self._loop is not loop:
                raise RuntimeError("PDD_PENDING_RUNTIME_WRONG_LOOP")
            if self._run is opaque_run and self._task is not None and not self._task.done():
                return True
            old = self._task
            self._loop, self._run, self._lease = loop, opaque_run, object()
            lease = self._lease
            self._page, self._offsets, self._candidate_count = 1, {}, 0
            self._last_clock = self._next_start = None
            self._phase, self._reason = "WAIT", "PDD_PENDING_RUNTIME_ARMED"
            self._last_failure = "PDD_PENDING_RUNTIME_OFF"
            self._task = loop.create_task(self._runner(opaque_run, lease))
        if old is not None and not old.done():
            old.cancel()
        return True

    def _revoke(self, expected_run, expected_lease=None, *, disposed=False):
        with self._lock:
            if disposed:
                self._disposed = True
            if (not disposed and (self._run is not expected_run
                    or expected_lease is not None and self._lease is not expected_lease)):
                return False
            self._run = self._lease = None  # Revoke before scheduling cancellation.
            task, loop = self._task, self._loop
            self._task = None
            self._phase = "OFF"
            self._reason = "PDD_PENDING_RUNTIME_DISPOSED" if disposed else "PDD_PENDING_RUNTIME_STOPPED"
        if task is not None and not task.done() and loop is not None and not loop.is_closed():
            try:
                current_loop = asyncio.get_running_loop()
            except RuntimeError:
                current_loop = None
            if current_loop is loop:
                task.cancel()
            else:
                loop.call_soon_threadsafe(task.cancel)
        return True

    def stop(self, expected_run):
        return self._revoke(expected_run)

    def dispose(self):
        self._revoke(None, disposed=True)

    def _io_done(self, future):
        # Only this exact actual executor future can free its slot. Never
        # touch a run's cursors/admission from a completion callback.
        if not future.done():
            return
        try:
            if not future.cancelled():
                future.exception()
        except Exception:
            pass
        with self._lock:
            if self._io_future is future:
                self._io_future = None

    async def _io(self, callback, args, run, lease, *, phase, reason, new_work):
        while self._guard(run, lease):
            if new_work and not self._available(run, lease):
                return _NO_RESULT
            with self._lock:
                future = self._io_future
            if future is not None and future.done():
                self._io_done(future)
                continue
            if future is not None:
                self._state(run, lease, "WAIT_IO", "PDD_PENDING_RUNTIME_WAIT_IO")
                try:
                    await asyncio.shield(future)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
                continue
            if not self._guard(run, lease) or new_work and not self._available(run, lease):
                return _NO_RESULT
            self._state(run, lease, phase, reason)
            try:
                future = self._loop.run_in_executor(self._executor, callback, *args)
            except Exception:
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_IO_FAILED", failure=True)
                return _NO_RESULT
            with self._lock:
                self._io_future = future
                self._read_count = min(_MAX_COUNT, self._read_count + 1)
            future.add_done_callback(self._io_done)
            try:
                value = await asyncio.shield(future)
            except asyncio.CancelledError:
                # Do not cancel/forget the actual thread when its waiter stops.
                raise
            except Exception:
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_IO_FAILED", failure=True)
                return _NO_RESULT
            if not self._guard(run, lease):
                return _NO_RESULT
            if new_work and not self._available(run, lease):
                return _NO_RESULT
            return value
        return _NO_RESULT

    @staticmethod
    def _reference(ref, page=None):
        return (type(ref) is PddPendingReference and type(ref.page) is int and 1 <= ref.page <= 256
                and type(ref.generation) is int and 0 < ref.generation <= 1000000000
                and (page is None or ref.page == page))

    @staticmethod
    def _tail(observation, ref, now):
        if (type(observation) is not PddPendingTailObservation or type(observation.reason) is not str
                or observation.reason not in _TAIL_REASONS):
            return False
        if observation.state == "UNKNOWN":
            return observation.proof is None
        proof = observation.proof
        return (observation.state == "VERIFIED" and observation.reason == "PDD_PENDING_TAIL_VERIFIED"
                and type(proof) is FreshPddPendingProof and proof.reference is ref
                and all(type(value) in (int, float) and math.isfinite(value)
                        for value in (proof.started_at, proof.observed_at, proof.expires_at))
                and proof.started_at <= proof.observed_at <= now < proof.expires_at
                and 0 < proof.expires_at - proof.started_at <= 12
                and type(proof.receipt_watermark) is int and 0 <= proof.receipt_watermark <= 9007199254740991
                and type(proof.history_message_count) is int and 1 <= proof.history_message_count <= 11)

    async def reverify(self, ref, run):
        """Original admitted job's presend recheck, not gated by live idleness.

        Returns the reader's typed observation, or None after runtime rejection.
        It shares the same physical IO slot with polling, including after stop.
        """
        with self._lock:
            lease, loop = self._lease, self._loop
        if not self._reference(ref) or not self._guard(run, lease):
            return None
        if asyncio.get_running_loop() is not loop:
            raise RuntimeError("PDD_PENDING_RUNTIME_WRONG_LOOP")
        with self._lock:
            self._active += 1
        try:
            value = await self._io(self._verify, (ref, run), run, lease, phase="VERIFYING",
                reason="PDD_PENDING_RUNTIME_VERIFYING_TAIL", new_work=False)
            if value is _NO_RESULT or not self._guard(run, lease):
                return None
            if not self._tail(value, ref, self._last_clock):
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_TAIL", failure=True)
                return None
            self._state(run, lease, "READY" if value.tail_verified else "UNVERIFIED",
                "PDD_PENDING_RUNTIME_TAIL_VERIFIED" if value.tail_verified else "PDD_PENDING_RUNTIME_TAIL_UNVERIFIED",
                failure=not value.tail_verified)
            return value
        finally:
            with self._lock:
                self._active -= 1

    async def _cycle(self, run, lease):
        with self._lock:
            self._active += 1
            page = self._page
        try:
            if not self._available(run, lease):
                return
            observation = await self._io(self._discover, (page, run), run, lease, phase="READING",
                reason="PDD_PENDING_RUNTIME_READING_PAGE", new_work=True)
            if observation is _NO_RESULT or not self._guard(run, lease):
                return
            if (type(observation) is not PddPendingObservation or type(observation.state) is not str
                    or observation.state not in {"OBSERVED", "UNKNOWN"}):
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_DISCOVERY", failure=True)
                return
            if observation.state != "OBSERVED":
                # The platform's pending list can shrink during a sweep. An
                # unavailable later page must not pin discovery to that page.
                with self._lock:
                    if self._local(run, lease):
                        self._page = 1
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_DISCOVERY_UNVERIFIED", failure=True)
                return
            refs = observation.candidates
            if (type(refs) is not tuple or len(refs) > 100 or type(observation.page) is not int
                    or observation.page != page or type(observation.has_more) is not bool
                    or type(observation.observed_count) is not int or not len(refs) <= observation.observed_count <= 100
                    or any(not self._reference(ref, page) for ref in refs)):
                self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_DISCOVERY", failure=True)
                return
            with self._lock:
                if not self._local(run, lease):
                    return
                self._candidate_count = len(refs)
                self._page = page + 1 if observation.has_more and page < 256 else 1
                start = self._offsets.get(page, 0) % len(refs) if refs else 0
            self._state(run, lease, "READY", "PDD_PENDING_RUNTIME_PAGE_OBSERVED")
            for step in range(len(refs)):
                index = (start + step) % len(refs)
                ref = refs[index]
                if not self._available(run, lease):
                    return
                try:
                    eligible = self._eligible(ref, run)
                except Exception:
                    self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_CALLBACK_FAILED", failure=True)
                    eligible = False
                if not self._guard(run, lease):
                    return
                with self._lock:
                    if not self._local(run, lease):
                        return
                    self._offsets[page] = (index + 1) % len(refs)
                if eligible is not True:
                    self._state(run, lease, "WAIT", "PDD_PENDING_RUNTIME_ELIGIBILITY_REJECTED"
                        if type(eligible) is bool else "PDD_PENDING_RUNTIME_INVALID_ELIGIBILITY", failure=True)
                    continue
                if not self._available(run, lease):
                    return
                tail = await self._io(self._verify, (ref, run), run, lease, phase="VERIFYING",
                    reason="PDD_PENDING_RUNTIME_VERIFYING_TAIL", new_work=True)
                if tail is _NO_RESULT or not self._guard(run, lease):
                    return
                if not self._tail(tail, ref, self._last_clock):
                    self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_TAIL", failure=True)
                    return
                if not tail.tail_verified:
                    self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_TAIL_UNVERIFIED", failure=True)
                    return
                if not self._available(run, lease):
                    return
                if not self._tail(tail, ref, self._last_clock):
                    self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_TAIL", failure=True)
                    return
                self._state(run, lease, "ADMITTING", "PDD_PENDING_RUNTIME_ADMITTING")
                try:
                    pending = self._admit(ref, tail.proof, run)
                    if not inspect.isawaitable(pending):
                        self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_INVALID_ADMISSION", failure=True)
                        return
                    admitted = await pending
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_CALLBACK_FAILED", failure=True)
                    return
                if not self._guard(run, lease):
                    return
                if admitted is True:
                    with self._lock:
                        if self._local(run, lease):
                            self._queued_total = min(_MAX_COUNT, self._queued_total + 1)
                    self._state(run, lease, "WAIT", "PDD_PENDING_RUNTIME_QUEUED")
                else:
                    self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_ADMISSION_REJECTED", failure=True)
                return  # At most one detailed candidate/admission per cycle.
            if refs:
                self._state(run, lease, "WAIT", "PDD_PENDING_RUNTIME_NO_ELIGIBLE")
        finally:
            with self._lock:
                self._active -= 1

    async def _runner(self, run, lease):
        task = asyncio.current_task()
        try:
            while self._local(run, lease):
                if not self._guard(run, lease):
                    self._revoke(run, lease)
                    return
                with self._lock:
                    now, due = self._last_clock, self._next_start
                if due is not None and now < due:
                    self._state(run, lease, "WAIT", "PDD_PENDING_RUNTIME_INTERVAL_WAIT")
                    await asyncio.sleep(due - now)
                    continue
                with self._lock:
                    if not self._local(run, lease):
                        return
                    next_start = now + self._interval
                    if not math.isfinite(next_start) or next_start <= now:
                        self._state(run, lease, "UNVERIFIED", "PDD_PENDING_RUNTIME_CLOCK_INVALID", failure=True)
                        self._revoke(run, lease)
                        return
                    self._next_start = next_start
                await self._cycle(run, lease)
        except asyncio.CancelledError:
            pass
        finally:
            with self._lock:
                if self._task is task:
                    self._task = None

    def metadata(self):
        with self._lock:
            busy = self._io_future is not None and not self._io_future.done()
            armed = self._run is not None and not self._disposed
            phase = "WAIT_IO" if not armed and busy else self._phase if armed else "OFF"
            reason = "PDD_PENDING_RUNTIME_WAIT_IO" if not armed and busy else self._reason
            return {"phase": phase, "reason": reason, "last_failure": self._last_failure,
                "can_send": False, "candidate_count": self._candidate_count, "queued_total": self._queued_total,
                "read_count": self._read_count, "blocked_count": self._blocked_count,
                "io_busy": bool(busy), "busy": bool(busy), "in_flight": self._active > 0,
                "page": self._page, "armed": bool(armed),
                "running": self._task is not None and not self._task.done(), "disposed": self._disposed}
