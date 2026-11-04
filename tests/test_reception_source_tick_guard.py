"""Non-reentrant source ticks with fake Qt pages and a temporary registry."""
import os
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from tests import test_reception_store_source as fixtures


class SourceTickGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        self.case = fixtures.OwnedNativeStoreSourceTests(
            "test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(self.case.tearDown)
        source, host = self.case.source, self.case.host
        source.start_preflight()
        blocked = [f"blocked-{i:02}" for i in range(20)]
        source._blocked = set(blocked)
        host.browsers = {sid: object() for sid in blocked}
        source._owned = lambda sid, **kwargs: sid if sid in host.browsers else None
        source._same = lambda a, b: a == b
        source._new_context = lambda sid, owned: source._contexts.setdefault(sid,
            SimpleNamespace(run=None, owned=owned, ready=True,
                            last_checked=self.case.now, probing_block=False))
        self.addCleanup(self._clear_synthetic_state)

    def _clear_synthetic_state(self):
        self.case.source._blocked.clear()
        self.case.source._contexts.clear()
        self.case.source._pending.clear()

    def test_blocked_probe_callback_cannot_recursively_tick(self):
        source = self.case.source
        calls, depth = [], [0, 0]

        def request(sid, ctx, action):
            calls.append((sid, action))
            depth[0] += 1
            depth[1] = max(depth)
            source.tick()
            depth[0] -= 1

        source._request = request
        source.tick()
        self.assertEqual(depth[1], 1)
        self.assertEqual(len(calls), 20)
        self.assertEqual(len({sid for sid, _ in calls}), 20)

    def test_exception_resets_guard_for_later_timer_tick(self):
        source = self.case.source
        def fail(*_):
            raise RuntimeError("synthetic")
        source._request = fail
        with self.assertRaises(RuntimeError):
            source.tick()
        self.assertFalse(source._tick_in_progress)
        source._contexts.clear()
        calls = []
        source._request = lambda sid, ctx, action: calls.append(sid)
        source.tick()
        self.assertEqual(len(calls), 20)

    def test_later_timer_ticks_still_check_pending_timeouts(self):
        source = self.case.source
        source._blocked.clear()
        source._contexts.clear()
        source._pending["synthetic"] = object()
        self.case.host.browsers.clear()
        expired = []
        source._expire_request = lambda sid, request: expired.append(sid)
        source.tick()
        source.tick()
        self.assertEqual(expired, ["synthetic", "synthetic"])

    def test_verbose_tick_trace_is_opt_in(self):
        source = self.case.source
        source._preflight_started = False
        source._contexts.clear()
        source._pending.clear()
        # The trace walks the browser list even before preflight is enabled;
        # isolate that walk from the ordinary source processing below it.
        self.case.host.browsers = {"synthetic": SimpleNamespace(
            _disposed=False, current_route_kind="chat_url", session={"session_id": "synthetic"})}
        for trace_setting in (None, "1"):
            with self.subTest(trace_setting=trace_setting), patch.dict(os.environ, {}, clear=False):
                if trace_setting is None:
                    os.environ.pop("VUTIDE_SOURCE_TICK_TRACE", None)
                else:
                    os.environ["VUTIDE_SOURCE_TICK_TRACE"] = trace_setting
                source._tick_diag_count = 9
                with patch.object(self.case.host.registry, "get", return_value=None) as get_record, \
                        patch.object(Path, "open") as open_trace:
                    source.tick()
                if trace_setting is None:
                    get_record.assert_not_called()
                    open_trace.assert_not_called()
                else:
                    get_record.assert_called_once_with("synthetic")
                    open_trace.assert_called_once()


if __name__ == "__main__":
    unittest.main()
