"""Pure account callback ordering: no Qt, browser, socket, DB or platform IO."""
import ast
import copy
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load(owner, path, names, base=None):
    tree = ast.parse(path.read_text("utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner)
    cls = copy.deepcopy(cls)
    cls.body = [node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name in names]
    cls.bases = [ast.Name(id="OwnedPageCdpObserver", ctx=ast.Load())] if base else []
    scope = {"OwnedPageCdpObserver": base} if base else {}
    dependencies = [node for node in tree.body if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in {"OWNER_COMPARISON_STAGES", "_OWNER_COMPARISON_FLAGS", "CONTEXT_RETIRE_REASONS"}
                for t in node.targets)]
    exec(compile(ast.fix_missing_locations(ast.Module(body=dependencies + [cls], type_ignores=[])), str(path), "exec"), scope)
    return scope[owner]


Base = load("OwnedPageCdpObserver", ROOT / "ui/reception_cdp_ingress.py",
            {"_account_received", "_account_request_timeout", "_mark_business_connection_healthy", "_prepare_owner_comparison", "_same"})
Preloaded = load("PreloadedOwnedPageCdpObserver", ROOT / "ui/reception_cdp_bootstrap.py",
    {"_account_received", "_account_request_timeout", "_initial_account_current", "_discard_initial_wait", "_same"}, Base)


class Core:
    def __init__(self):
        self.drains = 0
    def drain(self):
        self.drains += 1
        return ()
    def metadata(self):
        return {"queued_frames": 0, "network_enabled": True}


class Case:
    def __init__(self, preloaded=False, normal=False, initial=False):
        self.now = 100.0
        self.o = (Preloaded if preloaded else Base)()
        o = self.o
        browser, page, profile = object(), object(), object()
        self.owned = (browser, page, profile, 7, ("synthetic-shop", "synthetic-user"),
                      "https://im.jinritemai.com/pc_seller_v2/main/workspace", "synthetic-endpoint", "synthetic-target")
        self.core = Core()
        self.lease = NS(document_epoch="synthetic-document")
        self.context = {"owned": self.owned, "lease": self.lease, "core": self.core}
        self.token = object()
        self.frames = ("synthetic-original-frame",)
        self.pending = (self.token, self.owned, self.now, self.context, self.frames)
        self.retired, self.drained, self.opened, self.published = [], [], [], []
        o._disposed, o._pending, o._context = False, self.pending, self.context
        o.timeout, o.clock = 5.0, lambda: self.now
        o._owned = lambda: self.owned
        o._retain_binary_payload, o._binary_batch_proof = True, None
        o._normal_login_transport, o._ever_account_bound = normal, not initial
        o._initial_account_stamp = (self.token, self.context, self.lease,
                                    "synthetic-document", self.owned) if initial else None
        o._document_epoch, o._renderer_stamp = "synthetic-document", self.owned
        o._account_bound, o._idle_account_interval = not initial, 0.0
        o.host, o.sid = NS(page_states={"synthetic-sid": ("ready", "ready")}), "synthetic-sid"
        o._binding_verified = lambda: True
        o._route_kind = lambda _: "chat_url"
        o._sync_transport_location = lambda *_: True
        o._business_ready = lambda: True
        o._business_owned = lambda: self.owned
        o._current = lambda context: not o._disposed and o._context is context
        def retire(reason):
            self.retired.append((reason, o._pending is self.pending))
            o._pending, o._context, o._renderer_stamp = None, None, None
        o._retire = retire
        o._publish = self.published.append
        o._drain = lambda context, frames: self.drained.append((context, frames))
        o._open = self.opened.append
        o._request_account = lambda _: self.fail("expired callback requested another account check")
    @staticmethod
    def fail(message):
        raise AssertionError(message)
    def receive(self, raw=None, token=None):
        self.o._account_received(self.token if token is None else token, raw if raw is not None else
            {"account_identity_verified": True, "binding_matches": True, "document_ready": True})


class AccountExpiryReasonTests(unittest.TestCase):
    def test_callback_before_timer_uses_timeout_only_for_unchanged_current_owner(self):
        for preloaded, normal in ((False, False), (True, False), (True, True)):
            for elapsed in (5.0, 6.0):
                with self.subTest(preloaded=preloaded, normal=normal, elapsed=elapsed):
                    c = Case(preloaded, normal)
                    c.now += elapsed
                    c.receive()
                    self.assertEqual(c.retired[0][0], "ACCOUNT_CHECK_TIMEOUT")
                    self.assertTrue(c.retired[0][1])  # Held token is still current at retirement.
                    self.assertEqual(c.drained, [])
                    self.assertEqual(c.opened, [])
                    self.assertIsNone(c.o._pending)
                    c.receive()
                    self.assertEqual(len(c.retired), 1)

    def test_expired_old_raw_cannot_authenticate_or_change_timeout_reason(self):
        for preloaded, normal in ((False, False), (True, False), (True, True)):
            for raw in (None, {}, {"account_identity_verified": True, "binding_matches": False},
                        {"account_identity_verified": False, "binding_matches": True}):
                with self.subTest(preloaded=preloaded, normal=normal, raw=raw):
                    c = Case(preloaded, normal)
                    c.now += 6
                    c.o._account_received(c.token, raw)
                    self.assertEqual(c.retired[0][0], "ACCOUNT_CHECK_TIMEOUT")
                    self.assertEqual(c.drained, [])
                    self.assertIsNone(c.o._renderer_stamp)
                    self.assertEqual(c.opened, [])

    def test_owner_epoch_route_target_page_and_profile_changes_stay_stale(self):
        for preloaded in (False, True):
            for field in range(8):
                with self.subTest(preloaded=preloaded, field=field):
                    c = Case(preloaded)
                    c.now += 6
                    values = list(c.owned)
                    values[field] = object() if field < 3 else "synthetic-changed"
                    c.owned = tuple(values)
                    c.receive()
                    self.assertEqual(c.retired[0][0], "STALE_ACCOUNT_CHECK")
                    self.assertEqual(c.drained, [])
                    self.assertEqual(c.opened, [])

    def test_replaced_or_missing_context_never_becomes_recoverable_timeout(self):
        for preloaded in (False, True):
            for replacement in (None, {"owned": None}):
                with self.subTest(preloaded=preloaded, replacement=replacement):
                    c = Case(preloaded)
                    c.now += 6
                    c.o._context = replacement
                    c.receive()
                    self.assertEqual(c.retired[0][0], "STALE_ACCOUNT_CHECK")
                    self.assertEqual(c.drained, [])
                    self.assertEqual(c.opened, [])

    def test_stale_token_is_ignored_without_retiring_current_pending(self):
        for preloaded in (False, True):
            c = Case(preloaded)
            c.now += 6
            replacement = (object(), *c.pending[1:])
            c.o._pending = replacement
            c.receive()
            self.assertIs(c.o._pending, replacement)
            self.assertIs(c.o._context, c.context)
            self.assertEqual(c.retired + c.drained + c.opened, [])

    def test_disposed_callback_never_reports_recoverable_timeout(self):
        for preloaded in (False, True):
            c = Case(preloaded)
            c.now += 6
            c.o._disposed = True
            c.receive()
            self.assertNotIn("ACCOUNT_CHECK_TIMEOUT", [r[0] for r in c.retired])
            self.assertEqual(c.drained + c.opened, [])

    def test_token_replaced_during_owner_read_cannot_retire_replacement(self):
        for preloaded in (False, True):
            c = Case(preloaded)
            c.now += 6
            replacement = (object(), *c.pending[1:])
            def changed():
                c.o._pending = replacement
                return c.owned
            c.o._owned = changed
            c.receive()
            self.assertIs(c.o._pending, replacement)
            self.assertEqual(c.retired + c.drained + c.opened, [])

    def test_super_callback_cannot_call_changed_context_or_owner_pure_expiry(self):
        for mode in ("context", "owner_epoch"):
            with self.subTest(mode=mode):
                c = Case(True)
                c.now += 4.9
                reads = [0]
                def changed():
                    reads[0] += 1
                    if reads[0] == 2:  # Parent re-read after preloaded proof.
                        c.now += 0.2
                        if mode == "context":
                            c.o._context = {"owned": c.owned, "lease": c.lease, "core": c.core}
                        else:
                            c.owned = (*c.owned[:3], c.owned[3] + 1, *c.owned[4:])
                    return c.owned
                c.o._owned = changed
                c.receive()
                self.assertEqual(c.retired[0][0], "STALE_ACCOUNT_CHECK")
                self.assertEqual(c.drained + c.opened, [])

    def test_not_expired_current_account_still_drains_exact_original_batch(self):
        for preloaded in (False, True):
            c = Case(preloaded)
            c.now += 4.9
            c.receive()
            self.assertEqual(c.retired, [])
            self.assertEqual(c.drained, [(c.context, c.frames)])
            self.assertIsNone(c.o._binary_batch_proof)

    def test_initial_wait_30_second_discard_keeps_context_and_drops_old_batch(self):
        c = Case(True, True, initial=True)
        c.now += 30
        c.receive()
        self.assertEqual(c.retired + c.drained + c.opened, [])
        self.assertEqual(c.core.drains, 1)
        self.assertIs(c.o._context, c.context)
        self.assertIsNone(c.o._pending)
        self.assertIsNone(c.o._initial_account_stamp)
        self.assertIsNone(c.o._renderer_stamp)
        self.assertEqual(c.published, ["WAITING_FOR_ACCOUNT"])
        c.receive()
        self.assertEqual(c.retired, [])

    def test_initial_wait_is_not_shortened_to_regular_five_second_limit(self):
        c = Case(True, True, initial=True)
        c.now += 6
        c.receive()
        self.assertEqual(c.retired, [])
        self.assertTrue(c.o._account_bound)
        self.assertEqual(c.drained, [(c.context, c.frames)])

    def test_initial_wait_with_changed_context_or_epoch_cannot_use_wait_exception(self):
        for mode in ("context", "epoch"):
            c = Case(True, False, initial=True)
            c.o._normal_login_transport = True
            c.now += 30
            if mode == "context":
                c.o._context = {"owned": c.owned, "lease": c.lease, "core": c.core}
            else:
                c.owned = (*c.owned[:3], c.owned[3] + 1, *c.owned[4:])
            c.receive()
            self.assertNotIn("WAITING_FOR_ACCOUNT", c.published)
            self.assertNotIn("ACCOUNT_CHECK_TIMEOUT", [r[0] for r in c.retired])
            self.assertEqual(c.drained + c.opened, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
