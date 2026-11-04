"""Two fresh owned snapshots with real CDP core and fake page/socket only."""
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch, PropertyMock

from tests import test_reception_cdp_login_transport as fixtures
from tests.test_reception_cdp_controller import SID, WORKSPACE, wire, FakePage
from core.reception_cdp_ingress import OwnedPageCdpIngress
from ui.reception_cdp_ingress import OwnedPageCdpObserver


class CdpScopeProofTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.NormalLoginTransportTests("test_opt_in_preserves_exact_socket_across_login_merchant_and_workspace")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(self.case.tearDown)

    def fixture(self):
        f = self.case.fixture()
        self.case.bound(f)
        return f

    def read_scope(self, f, change=None):
        original = f.host.registry.get
        reads = []
        def fresh(sid):
            reads.append(sid)
            if change is not None:
                change(len(reads))
            return original(sid)
        with patch.object(f.host.registry, "get", side_effect=fresh):
            result = f.observer.current_transport_scope()
        return result, reads

    def test_success_reads_exactly_twice_and_next_call_reads_again_without_io_actions(self):
        f = self.fixture()
        requests, sockets = len(f.host.page.requests), len(f.factory.sockets)
        sent = sum(len(s.sent) for s in f.factory.sockets)
        for _ in range(2):
            (scope, lease, sequence), reads = self.read_scope(f)
            self.assertEqual(reads, [SID, SID])
            self.assertIs(lease, f.observer._context["lease"])
            self.assertEqual(sequence, f.observer._context["core"].delivery_watermark[1])
            self.assertEqual(scope.shop_id, "PRIVATE_SHOP")
        self.assertEqual((len(f.host.page.requests), len(f.factory.sockets)), (requests, sockets))
        self.assertEqual(sum(len(s.sent) for s in f.factory.sockets), sent)
        self.assertEqual(sum(s.closed for s in f.factory.sockets), 0)

    def test_entry_and_exit_binding_and_session_revocation_fail_closed(self):
        for phase in (1, 2):
            for mode in ("verified", "shop", "operator", "session", "platform", "browser_session", "account", "registry_error"):
                with self.subTest(phase=phase, mode=mode):
                    f = self.fixture()
                    def change(number):
                        if number != phase:
                            return
                        if mode == "verified": f.host.registry.session["identity_verified"] = False
                        elif mode == "shop": f.host.registry.session["shop_id"] = "PRIVATE_CHANGED"
                        elif mode == "operator": f.host.registry.session["user_id"] = "PRIVATE_CHANGED"
                        elif mode == "session": f.host.registry.session["session_id"] = "PRIVATE_CHANGED"
                        elif mode == "platform": f.host.registry.session["platform"] = "pinduoduo"
                        elif mode == "browser_session": f.host.browser.session["session_id"] = "PRIVATE_CHANGED"
                        elif mode == "account": f.host.account_states[SID] = "unverified"
                        else: f.host.registry.fail = True
                    expected = {
                        "verified": "owned_cdp_scope_owner_record_unverified",
                        "shop": "owned_cdp_scope_local_state_changed",
                        "operator": "owned_cdp_scope_local_state_changed",
                        "session": "owned_cdp_scope_owner_record_unverified",
                        "platform": "owned_cdp_scope_owner_record_unverified",
                        "browser_session": "owned_cdp_scope_owner_record_unverified",
                        "account": "owned_cdp_scope_owner_record_unverified",
                        "registry_error": "owned_cdp_business_stream_unverified",
                    }[mode]
                    with self.assertRaisesRegex(ValueError, "^" + expected + "$"):
                        self.read_scope(f, change)

    def test_exit_page_profile_route_context_lease_and_epochs_cannot_change(self):
        for mode in ("page", "profile", "route", "context", "lease", "owner", "document", "identity_epoch", "renderer", "profile_path"):
            with self.subTest(mode=mode):
                f = self.fixture()
                old = f.observer._context
                def change(number):
                    if number != 2:
                        return
                    if mode == "page": f.host.browser.view.current_page = FakePage(f.host.browser.profile)
                    elif mode == "profile":
                        profile = SimpleNamespace(persistentStoragePath=lambda: "C:/synthetic-reception-cdp-profile")
                        f.host.browser.profile, f.host.page._profile = profile, profile
                    elif mode == "route": f.host.page.address = fixtures.LOGIN
                    elif mode == "context": f.observer._context = dict(old)
                    elif mode == "lease": old["lease"] = replace(old["lease"], generation=old["lease"].generation + 1)
                    elif mode == "owner": f.observer._owner_epoch = "PRIVATE_CHANGED"
                    elif mode == "document": f.observer._document_epoch = "PRIVATE_CHANGED"
                    elif mode == "identity_epoch": f.host._identity_epochs[SID] += 1
                    elif mode == "renderer": f.observer._renderer_stamp = tuple(list(f.observer._renderer_stamp))
                    else: f.host.registry.session["profile_dir"] = "C:/synthetic-changed-cdp-profile"
                expected = {
                    "page": "owned_cdp_scope_local_state_changed",
                    "profile": "owned_cdp_scope_local_state_changed",
                    "route": "owned_cdp_scope_owner_record_unverified",
                    "context": "owned_cdp_scope_local_state_changed",
                    "lease": "owned_cdp_scope_local_state_changed",
                    "owner": "owned_cdp_scope_local_state_changed",
                    "document": "owned_cdp_scope_local_state_changed",
                    "identity_epoch": "owned_cdp_scope_local_state_changed",
                    "renderer": "owned_cdp_scope_local_state_changed",
                    "profile_path": "owned_cdp_scope_snapshot_changed",
                }[mode]
                with self.assertRaisesRegex(ValueError, "^" + expected + "$"):
                    self.read_scope(f, change)

    def test_loading_needs_the_exact_existing_renderer_proof(self):
        f = self.fixture()
        f.host.page_states[SID] = ("loading", "")
        scope, reads = self.read_scope(f)
        self.assertEqual(reads, [SID, SID])
        self.assertEqual(scope[0].page_url, WORKSPACE)
        f.observer._renderer_stamp = None
        with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_owner_record_unverified$"):
            self.read_scope(f)

    def test_last_registry_read_new_frame_is_included_in_final_actual_hwm(self):
        f = self.fixture()
        context = f.observer._context
        before = context["core"].delivery_watermark[1]
        def change(number):
            if number == 2:
                lease = context["lease"]
                context["core"].receive(wire(), generation=lease.generation, connection_epoch=lease.connection_epoch)
        (_, lease, sequence), reads = self.read_scope(f, change)
        self.assertEqual(reads, [SID, SID])
        self.assertIs(lease, context["lease"])
        self.assertEqual(sequence, before + 1)
        self.assertEqual(sequence, context["core"].delivery_watermark[1])

    def test_network_ack_must_be_exact_true(self):
        for value in (False, None, 1, "PRIVATE_TRUE"):
            f = self.fixture()
            with self.subTest(value=type(value).__name__), patch.object(f.observer._context["core"], "metadata",
                    return_value={"network_enabled": value}):
                with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_network_not_ack$"):
                    self.read_scope(f)

    def test_reentrant_dispose_during_final_hwm_read_is_rejected(self):
        f = self.fixture()
        core = f.observer._context["core"]
        watermark = core.delivery_watermark
        def final_read():
            f.observer.dispose()
            return watermark
        with patch.object(OwnedPageCdpIngress, "delivery_watermark", new_callable=PropertyMock, side_effect=final_read):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_local_state_changed$"):
                self.read_scope(f)

    def test_final_qt_accessor_reentry_cannot_revoke_after_the_first_local_check(self):
        f = self.fixture()
        original = f.host.page.devToolsId
        calls = []
        def target_id():
            calls.append(True)
            # Entry/exit capture each call this accessor in the owned builder
            # and local check. The fifth call is after the final HWM read.
            if len(calls) == 5:
                f.observer.dispose()
            return original()
        with patch.object(f.host.page, "devToolsId", side_effect=target_id):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_local_state_changed$"):
                self.read_scope(f)
        self.assertEqual(len(calls), 5)

    def test_delivery_stamp_must_be_same_context_lease_and_owned_page(self):
        f = self.fixture()
        context = f.observer._context
        stamp = (context, context["lease"], context["owned"])
        f.observer._delivery_stamp = stamp
        self.assertEqual(len(self.read_scope(f)[1]), 2)
        def change(number):
            if number == 2:
                f.observer._delivery_stamp = (dict(context), stamp[1], stamp[2])
        with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_local_state_changed$"):
            self.read_scope(f, change)

    def test_base_owned_dispatch_cannot_be_widened_by_a_subclass_record_helper(self):
        f = self.fixture()
        with patch.object(f.observer, "_owned_from_record", return_value=None) as overridden:
            self.assertIsNotNone(OwnedPageCdpObserver._owned(f.observer))
            self.assertEqual(len(self.read_scope(f)[1]), 2)
            overridden.assert_not_called()
        self.assertNotIn("PRIVATE", json.dumps(f.observer.metadata()))


if __name__ == "__main__":
    unittest.main()
