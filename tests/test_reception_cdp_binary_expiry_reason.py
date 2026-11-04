"""Binary batch expiry classification; pure local proofs and fake Qt observer."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
_tree = ast.parse((ROOT / "ui/reception_cdp_ingress.py").read_text("utf-8"))
_owner = next(n for n in _tree.body if isinstance(n, ast.ClassDef) and n.name == "OwnedPageCdpObserver")
_cls = ast.ClassDef(name="OwnedPageCdpObserver", bases=[], keywords=[], decorator_list=[], body=[n for n in _owner.body
    if isinstance(n, ast.FunctionDef) and n.name in {"_binary_proof_current", "_binary_proof_failure_reason", "_same"}])
_scope = {"math": math}
exec(compile(ast.fix_missing_locations(ast.Module(body=[_cls], type_ignores=[])), str(ROOT / "ui/reception_cdp_ingress.py"), "exec"), _scope)


class BinaryProofReasonTests(unittest.TestCase):
    def setUp(self):
        self.o = _scope["OwnedPageCdpObserver"]()
        o = self.o
        self.now = 105.0
        self.owned = (object(), object(), object(), 1, ("synthetic-shop", "synthetic-user"),
                      "https://im.jinritemai.com/pc_seller_v2/main/workspace", "endpoint", "target")
        o._owner_epoch, o._document_epoch = "owner", "document"
        self.lease = NS(owner_epoch="owner", document_epoch="document")
        self.core = NS(lease=self.lease, page=NS(owner_epoch="owner", document_epoch="document"),
                       metadata=lambda: {"network_enabled": True})
        self.context = {"owned": self.owned, "lease": self.lease, "core": self.core}
        self.frames = (object(), object())
        self.proof = (self.context, self.frames, 100.0, 105.0)
        o._disposed, o._context, o._binary_batch_proof = False, self.context, self.proof
        o._owned = lambda: self.owned
        o._current = lambda context: not o._disposed and o._context is context
        o.clock = lambda: self.now
    def reason(self):
        return self.o._binary_proof_failure_reason(self.proof, self.context, self.frames, self.lease)

    def test_exact_original_deadline_expires_without_extending_or_replacing_proof(self):
        self.assertFalse(self.o._binary_proof_current(self.proof, self.context, self.frames))
        self.assertEqual(self.reason(), "ACCOUNT_CHECK_TIMEOUT")
        self.assertIs(self.o._binary_batch_proof, self.proof)
        self.assertEqual(self.proof[2:], (100.0, 105.0))
        self.now = 104.999
        self.assertTrue(self.o._binary_proof_current(self.proof, self.context, self.frames))
        self.assertEqual(self.reason(), "STALE_ACCOUNT_CHECK")

    def test_changed_core_lease_epochs_network_or_physical_owner_are_never_timeout(self):
        for change in ("lease", "core_owner", "core_document", "owner_epoch", "document_epoch", "network", "physical"):
            with self.subTest(change=change):
                self.setUp()
                if change == "lease": self.core.lease = object()
                elif change == "core_owner": self.core.page.owner_epoch = "other"
                elif change == "core_document": self.core.page.document_epoch = "other"
                elif change == "owner_epoch": self.o._owner_epoch = "other"
                elif change == "document_epoch": self.o._document_epoch = "other"
                elif change == "network": self.core.metadata = lambda: {"network_enabled": False}
                else: self.owned = (*self.owned[:3], 2, *self.owned[4:])
                self.assertEqual(self.reason(), "STALE_ACCOUNT_CHECK")

    def test_reentrant_owned_read_replacement_is_checked_after_io(self):
        for change in ("proof", "context", "frames", "owned", "lease", "dispose"):
            with self.subTest(change=change):
                self.setUp()
                def owned():
                    if change == "proof": self.o._binary_batch_proof = tuple(list(self.proof))
                    elif change == "context": self.o._context = dict(self.context)
                    elif change == "frames": self.o._binary_batch_proof = (self.context, tuple(list(self.frames)), 100., 105.)
                    elif change == "owned": self.context["owned"] = tuple(list(self.owned))
                    elif change == "lease": self.context["lease"] = object()
                    else: self.o._disposed = True
                    return self.owned
                self.o._owned = owned
                self.assertEqual(self.reason(), "STALE_ACCOUNT_CHECK")

    def test_nonfinite_reversed_truthy_or_malformed_deadline_never_becomes_timeout(self):
        for bounds in ((100., float("nan")), (100., float("inf")), (106., 105.), (True, 105.), (100., False)):
            with self.subTest(bounds=bounds):
                self.proof = (self.context, self.frames, *bounds)
                self.o._binary_batch_proof = self.proof
                self.assertEqual(self.reason(), "STALE_ACCOUNT_CHECK")
        self.o._binary_batch_proof = None
        self.assertEqual(self.reason(), "STALE_ACCOUNT_CHECK")

    def test_context_or_proof_supersession_revokes_even_unexpired_local_batch(self):
        self.now = 101.
        self.o._binary_batch_proof = tuple(list(self.proof))
        self.assertFalse(self.o._binary_proof_current(self.proof, self.context, self.frames))
        self.o._binary_batch_proof = self.proof
        self.o._context = dict(self.context)
        self.assertFalse(self.o._binary_proof_current(self.proof, self.context, self.frames))


class BinaryExpiryObserverTests(unittest.TestCase):
    def setUp(self):
        from tests import test_reception_cdp_binary_signal as fixtures
        self.fixtures = fixtures
        self.fx = fixtures.OwnedCdpPrivateBinarySignalTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.addCleanup(self.fx.tearDown)
    def assert_expired(self, f, emitted):
        self.assertEqual(len(f.frames), emitted)
        self.assertEqual(f.observer.metadata()["reason"], "ACCOUNT_CHECK_TIMEOUT")
        evidence = f.observer.last_context_retire()
        self.assertFalse(evidence["pending_present"])
        for key in ("lease_present", "core_lease_same", "owner_epoch_same", "document_epoch_same",
                    "core_owner_epoch_same", "core_document_epoch_same"):
            self.assertIs(evidence[key], True)
        self.assertIsNone(f.observer._context)
        self.assertIsNone(f.observer._binary_batch_proof)

    def test_synchronous_listener_expiry_drops_remaining_frames_and_reports_only_timeout(self):
        f, socket, callback = self.fx.queued_batch()
        f.observer.private_binary_frame.connect(lambda *_: setattr(f, "now", f.now + 6))
        callback(self.fixtures.OK)
        self.assert_expired(f, 1)

    def test_real_postlogin_owned_io_crossing_deadline_emits_no_old_frame(self):
        with patch.object(self.fixtures.bootstrap.QTimer, "singleShot", side_effect=lambda *_: None):
            f, socket = self.fx.postlogin_bound()
            socket.textMessageReceived.emit(self.fixtures.binary())
            original_drain, original_owned = f.observer._drain, f.observer._owned
            f.in_drain = f.delayed_once = False
            def owned():
                value = original_owned()
                if f.in_drain and not f.delayed_once:
                    f.now += 6
                    f.delayed_once = True
                return value
            def drain(context, frames):
                f.in_drain = True
                try: return original_drain(context, frames)
                finally: f.in_drain = False
            f.observer._owned, f.observer._drain = owned, drain
            f.host.page.requests[-1][1]({**self.fixtures.OK, "document_ready": True})
            self.assert_expired(f, 0)

    def test_real_physical_revoke_does_not_get_timeout_reason(self):
        f, socket, callback = self.fx.queued_batch()
        f.observer.private_binary_frame.connect(lambda *_: f.host._identity_epochs.update({self.fixtures.SID: 9}))
        callback(self.fixtures.OK)
        self.assertEqual(len(f.frames), 1)
        self.assertEqual(f.observer.metadata()["reason"], "OWNERSHIP_CHANGED")


if __name__ == "__main__":
    unittest.main()
