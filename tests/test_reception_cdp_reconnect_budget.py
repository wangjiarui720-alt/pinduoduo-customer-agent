"""Consecutive unproven-open budget; no live sockets/pages/accounts/senders."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
_tree = ast.parse((ROOT / "ui/reception_cdp_ingress.py").read_text("utf-8"))
_owner = next(n for n in _tree.body if isinstance(n, ast.ClassDef) and n.name == "OwnedPageCdpObserver")
_cls = ast.ClassDef(name="OwnedPageCdpObserver", bases=[], keywords=[], decorator_list=[], body=[n for n in _owner.body
    if isinstance(n, ast.FunctionDef) and n.name in {"_mark_business_connection_healthy", "_same", "_failed"}])
_scope = {"math": math}
exec(compile(ast.fix_missing_locations(ast.Module(body=[_cls], type_ignores=[])), str(ROOT / "ui/reception_cdp_ingress.py"), "exec"), _scope)
Subject = _scope["OwnedPageCdpObserver"]
Subject._owned = lambda self: self.current_owned()  # pure stand-in for explicit base workspace proof


class HealthyBudgetProofTests(unittest.TestCase):
    def setUp(self):
        self.o = Subject(); o = self.o
        self.owned = (object(), object(), object(), 1, ("shop", "user"), "official-workspace", "endpoint", "target")
        o._owner_epoch, o._document_epoch = "owner", "document"
        self.lease = NS(owner_epoch="owner", document_epoch="document")
        self.core = NS(lease=self.lease, page=NS(owner_epoch="owner", document_epoch="document"),
                       metadata=lambda: {"network_enabled": True})
        self.context = {"owned": self.owned, "core": self.core, "lease": self.lease}
        self.pending = (object(), self.owned, 100.0, self.context, ())
        o._disposed, o._context, o._pending, o._binary_batch_proof = False, self.context, None, None
        o._attempts = 3
        o._current = lambda context: not o._disposed and o._context is context
        o.current_owned = lambda: self.owned
        self.now = 101.0; o.clock = lambda: self.now
    def mark(self):
        return self.o._mark_business_connection_healthy(self.pending, self.context, 5.0)
    def test_only_complete_current_fresh_business_proof_resets_budget(self):
        self.assertTrue(self.mark())
        self.assertEqual(self.o._attempts, 0)
        self.assertIs(self.o._context, self.context)
        self.assertIsNone(self.o._pending)
    def test_ack_workspace_current_lease_and_unexpired_account_are_each_required(self):
        for mode in ("no_ack", "not_workspace_ready", "lease", "core_doc", "owner", "new_pending", "batch",
                     "expired", "unopened_pending", "disposed"):
            with self.subTest(mode=mode):
                self.setUp()
                if mode == "no_ack": self.core.metadata = lambda: {"network_enabled": False}
                elif mode == "not_workspace_ready": self.o.current_owned = lambda: None
                elif mode == "lease": self.core.lease = object()
                elif mode == "core_doc": self.core.page.document_epoch = "changed"
                elif mode == "owner": self.o._owner_epoch = "changed"
                elif mode == "new_pending": self.o._pending = (object(),)
                elif mode == "batch": self.o._binary_batch_proof = object()
                elif mode == "expired": self.now = 105.0
                elif mode == "unopened_pending": self.pending = (*self.pending[:3], None, ())
                else: self.o._disposed = True
                self.assertFalse(self.mark())
                self.assertEqual(self.o._attempts, 3)
    def test_synchronous_ownership_read_replacement_cannot_reset_new_lifecycle_budget(self):
        for mode in ("context", "pending", "lease", "document", "owned", "disposed"):
            with self.subTest(mode=mode):
                self.setUp()
                def current():
                    if mode == "context": self.o._context = dict(self.context)
                    elif mode == "pending": self.o._pending = (object(),)
                    elif mode == "lease": self.context["lease"] = object()
                    elif mode == "document": self.o._document_epoch = "changed"
                    elif mode == "owned": self.context["owned"] = tuple(list(self.owned))
                    else: self.o._disposed = True
                    return self.owned
                self.o.current_owned = current
                self.assertFalse(self.mark())
                self.assertEqual(self.o._attempts, 3)
    def test_clock_reentry_after_owned_read_is_also_rechecked(self):
        def clock():
            self.o._pending = (object(),)
            return 101.0
        self.o.clock = clock
        self.assertFalse(self.mark())
        self.assertEqual(self.o._attempts, 3)
    def test_healthy_zero_keeps_original_minimum_retry_delay_and_failed_budget_backoff(self):
        self.o._retire = lambda _: None
        for attempts, delay in ((0, 2), (1, 2), (2, 4), (3, 8)):
            self.o._attempts = attempts
            self.o._failed(self.context, "SOCKET_ERROR")
            self.assertEqual(self.o._next_attempt, self.now + delay)


class ReconnectBudgetObserverTests(unittest.TestCase):
    def setUp(self):
        from tests import test_reception_cdp_binary_signal as fixtures
        self.fixtures = fixtures
        self.fx = fixtures.OwnedCdpPrivateBinarySignalTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.addCleanup(self.fx.tearDown)
    def healthy(self, f):
        socket = self.fx.open(f)
        self.assertGreaterEqual(f.observer._attempts, 1)  # ACK alone did not reset.
        f.observer.tick()
        f.host.page.requests[-1][1](self.fixtures.OK)
        self.assertEqual(f.observer._attempts, 0)
        return socket
    def test_more_than_three_successful_business_reconnects_do_not_exhaust_failed_open_budget(self):
        f = self.fx.fixture()
        for _ in range(5):
            socket = self.healthy(f)
            socket.errorOccurred.emit("synthetic disconnect")
            self.assertIsNone(f.observer._context)
            self.assertEqual(f.observer._next_attempt, f.now + 2)
            f.now += 2
        self.healthy(f)
        self.assertEqual(len(f.factory.sockets), 6)
        self.assertEqual(f.frames + f.parsed, [])
    def test_three_consecutive_ack_only_connections_still_stop(self):
        f = self.fx.fixture()
        for expected in (1, 2, 3):
            socket = self.fx.open(f)
            self.assertEqual(f.observer._attempts, expected)
            socket.errorOccurred.emit("synthetic disconnect")
            f.now = f.observer._next_attempt
        requests = len(f.host.page.requests)
        f.now += 100
        f.observer.tick()
        self.assertEqual(len(f.factory.sockets), 3)
        self.assertEqual(len(f.host.page.requests), requests)
        self.assertIsNone(f.observer._context)
    def test_expired_account_callback_never_renews_budget_even_with_ack(self):
        f = self.fx.fixture(); self.fx.open(f)
        f.observer.tick(); callback = f.host.page.requests[-1][1]
        f.now += 5
        callback(self.fixtures.OK)
        self.assertEqual(f.observer._attempts, 1)
        self.assertEqual(f.observer.metadata()["reason"], "ACCOUNT_CHECK_TIMEOUT")
        self.assertIsNone(f.observer._context)
    def test_superseded_success_callback_cannot_clear_new_failure_budget(self):
        f = self.fx.fixture(); self.fx.open(f)
        f.observer.tick(); callback = f.host.page.requests[-1][1]
        callback(self.fixtures.OK)
        self.assertEqual(f.observer._attempts, 0)
        f.observer._attempts = 2
        callback(self.fixtures.OK)
        self.assertEqual(f.observer._attempts, 2)
    def test_loading_or_login_transport_ack_is_not_ordinary_workspace_health(self):
        from tests import test_reception_cdp_login_transport as login
        fx = login.NormalLoginTransportTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        self.addCleanup(fx.tearDown)
        f = fx.fixture(); socket = fx.opened(f)
        for url in (login.LOGIN, login.MERCHANT):
            fx.move(f, url)
            fx.ack(socket)
            f.observer.tick()
            self.assertEqual(f.observer._attempts, 1)
            self.assertFalse(f.observer._account_bound)
        fx.move(f, login.WORKSPACE, ready=True)
        fx.ack(socket)
        f.observer.tick()
        f.host.page.requests[-1][1](login.OK)
        self.assertEqual(f.observer._attempts, 0)
        self.assertTrue(f.observer._account_bound)


if __name__ == "__main__":
    unittest.main()
