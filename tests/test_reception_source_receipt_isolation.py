"""Owned-source receipt isolation with temporary registry and synthetic Qt."""
import os
import unittest
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import test_reception_store_source as fixtures


class ReceiptIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        self.f = fixtures.OwnedNativeStoreSourceTests(
            "test_stop_drops_late_poll_and_reentrant_stop_does_not_erase_cleanup_request")
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)

    def pending_stop(self):
        f = self.f
        f.start()
        self.assertTrue(f.source.stop(f.sid, f.token))
        return f, f.source._pending[f.sid]

    def test_normal_stop_keeps_exact_cleanup_confirmation(self):
        f, request = self.pending_stop()
        f.respond("stop")
        self.assertTrue(request.context.cleanup_confirmed)
        self.assertNotIn(f.sid, f.source._pending)

    def test_release_reentry_keeps_new_pending_and_does_not_confirm_old(self):
        f, request = self.pending_stop()
        new = object()
        request.release_activity = lambda: f.source._pending.__setitem__(f.sid, new)
        try:
            f.respond("stop")
            self.assertIs(f.source._pending[f.sid], new)
            self.assertFalse(request.context.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
        finally:
            f.source._pending.pop(f.sid, None)

    def test_release_reentry_replacing_run_does_not_confirm_replacement(self):
        f, request = self.pending_stop()
        ctx, original = request.context, request.context.run
        request.release_activity = lambda: setattr(ctx, "run", replace(original, token=object(), retired=True))
        try:
            f.respond("stop")
            self.assertFalse(ctx.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
        finally:
            ctx.run = original

    def test_scope_drift_before_stop_receipt_keeps_receive_warning(self):
        f, request = self.pending_stop()
        request.release_activity = lambda: f.host._identity_epochs.__setitem__(
            f.sid, f.host._identity_epochs[f.sid] + 1)
        f.respond("stop")
        self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])

    def test_timeout_release_reentry_keeps_new_request(self):
        f, request = self.pending_stop()
        new = object()
        request.release_activity = lambda: f.source._pending.__setitem__(f.sid, new)
        try:
            # Pass the request budget instead of a fixed number: it was widened
            # from 8s to 20s because a loaded host stalls the page for 14s.
            f.now += f.source.timeout + 1
            f.source._expire_request(f.sid, request)
            self.assertIs(f.source._pending[f.sid], new)
            self.assertFalse(request.context.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
        finally:
            f.source._pending.pop(f.sid, None)

    def test_warning_signal_reentry_cannot_erase_new_pending(self):
        f, request = self.pending_stop()
        new = object()
        def reenter(sid):
            f.source._pending.setdefault(sid, new)
        f.source.capability_changed.connect(reenter)
        try:
            f.respond("stop", pending_count=1)
            self.assertIs(f.source._pending[f.sid], new)
            self.assertFalse(request.context.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
        finally:
            f.source.capability_changed.disconnect(reenter)
            f.source._pending.pop(f.sid, None)

    def test_replaced_context_is_not_overwritten_by_old_stop(self):
        f, request = self.pending_stop()
        old = request.context
        new = type(old)(old.owned, old.generation + 1)
        request.release_activity = lambda: f.source._contexts.__setitem__(f.sid, new)
        try:
            f.respond("stop")
            self.assertIs(f.source._contexts[f.sid], new)
            self.assertFalse(old.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
        finally:
            f.source._contexts[f.sid] = old
