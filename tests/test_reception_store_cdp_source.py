"""Private V4 CDP source with temporary registry/fake page; no live IO."""
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_cdp_ingress import (CdpConnectionLease, CdpTransportEnvelope,
    OwnedCdpPage, OwnedPageCdpIngress)
from core.reception_ingress import OwnedIngressScope, normalize_douyin_ingress
from core.reception_store_dispatch import StoreInboundEvent, event_delivery_contract
from ui.reception_store_cdp_source import OwnedStoreCdpSource, CDP_DELIVERY_CONTRACT, build_cdp_join_script


class Page:
    def __init__(self, profile):
        self.held_profile, self.calls = profile, []
        self.address = "https://im.jinritemai.com/pc_seller_v2/main/workspace"

    def profile(self):
        return self.held_profile

    def url(self):
        return SimpleNamespace(toString=lambda: self.address)

    def runJavaScript(self, script, callback):
        action = re.search(r"owned_cdp_store_join:(\w+)", script).group(1)
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", script).group(1))
        self.calls.append((action, cfg, callback, script))


class StoreCdpSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["cdp-source-fixtures"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        r = self.registry.create("douyin", "Synthetic")
        self.sid = r["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin", "shop_id": "official-shop", "user_id": "official-operator"})
        self.record = self.registry.get(self.sid)
        self.profile = SimpleNamespace(persistentStoragePath=lambda: self.record["profile_dir"])
        self.page = Page(self.profile)
        self.browser = SimpleNamespace(profile=self.profile, session=self.record, current_route_kind="chat_url", _disposed=False,
            view=SimpleNamespace(page=lambda: self.page))
        self.host = QWidget()
        self.host.registry, self.host.browsers = self.registry, {self.sid: self.browser}
        self.host._disposed = self.host._host_lock_failed = False
        self.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.host._identity_epochs = {self.sid: 1}
        self.host.page_states, self.host.account_states = {self.sid: ("ready", "")}, {self.sid: "verified"}
        self.controller = SimpleNamespace(host=self.host, _epochs={self.sid: 0}, set_enabled=Mock())
        self.now = 1000.0
        self.source = OwnedStoreCdpSource(self.host, clock=lambda: self.now, reader_source="function(){return null}", account_script="({})")
        self.source.bind_controller(self.controller)
        self.scope = OwnedIngressScope(session_id=self.sid, shop_id="official-shop", operator_id="official-operator",
            document_epoch="transport-document", connection_epoch="transport-connection", page_url=self.page.address,
            session_exists=True, identity_verified=True, owned_page=True)
        self.lease = CdpConnectionLease(1, "transport-owner", self.scope.document_epoch, self.scope.connection_epoch)
        self.transport_lease, self.transport_sequence = self.lease, 10
        self.token = object()
        self.baselines, self.events, self.statuses = [], [], []
        self.source.baseline.connect(lambda *a: self.baselines.append(a))
        self.source.event.connect(lambda *a: self.events.append(a))
        self.source.status.connect(lambda *a: self.statuses.append(a))

    def tearDown(self):
        self.source.dispose()
        ctx = self.source._contexts.get(self.sid)
        if ctx and ctx.request_action == "stop" and ctx.request is not None:
            self.respond("stop")
        self.host._disposed = True
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def attach(self, **changes):
        return self.source.attach_transport(self.sid, self.scope, self.lease, current_sequence=changes.get("sequence", self.transport_sequence),
            network_enabled=changes.get("network", True), watermark_provider=changes.get("provider", lambda: (self.transport_lease, self.transport_sequence)))

    def raw(self, call, **changes):
        action, cfg = call[:2]
        data = {"schema_version": 1, "platform": "douyin", "source": "owned_cdp_mst_join", "delivery_contract": CDP_DELIVERY_CONTRACT,
            "private_payload": True, "readonly": True, "text_exported": False, "can_send": False, "action": action,
            "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "join": "PENDING", "stop": "STOPPED"}[action],
            "document_epoch": cfg["documentEpoch"] or "1234567.5", "account_verified": True, "source_verified": True,
            "document_matches": True, "active": action not in {"preflight", "stop"},
            "loaded_id_exclusion_verified": action != "preflight", "loaded_id_count": 3 if action != "preflight" else 0,
            "event": None, "diagnostics": []}
        data.update(changes)
        return data

    def respond(self, action, **changes):
        call = next(c for c in reversed(self.page.calls) if c[0] == action)
        data = self.raw(call, **changes)
        call[2](data)
        return data

    def ready(self):
        self.assertTrue(self.attach())
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")

    def start(self):
        self.ready()
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")

    def frame(self, sequence=11, message="official-new", **root_changes):
        root = {"serverId": message, "conversationId": "official-conversation", "sender": "official-buyer", "content": "PRIVATE_BODY",
            "ext": {"shop_id": "official-shop", "sender_role": "1"}}
        root.update(root_changes)
        text = json.dumps({"type": "Pigeon.Msg", "payload": root})
        f = CdpTransportEnvelope("TEXT_OBSERVED", "TEXT_OBSERVED", self.lease, sequence, self.now,
                                data_type="text", opcode=1, payload_bytes=len(text.encode("utf-8")), payload=text)
        self.transport_sequence = max(self.transport_sequence, sequence)
        return f, normalize_douyin_ingress(text, self.scope)

    def feed(self, *args, **kwargs):
        f, o = self.frame(*args, **kwargs)
        return self.source.accept_frame(f, o, self.scope)

    def joined(self, sequence=11, message="official-new", buyer="official-buyer"):
        return {"shop_id": "official-shop", "buyer_id": buyer, "conversation_id": "official-conversation", "message_id": message, "sequence": sequence}

    def test_default_off_and_no_network_ack_or_wrong_scope_cannot_attach(self):
        self.assertFalse(self.source.timer.isActive())
        self.source.tick()
        self.assertEqual(self.page.calls, [])
        self.assertFalse(self.attach(network=1))
        self.assertFalse(self.source.attach_transport(self.sid, replace(self.scope, shop_id="other"), self.lease, current_sequence=0, network_enabled=True))
        self.assertFalse(self.attach(provider=None))
        self.assertFalse(self.attach(provider=lambda: (self.lease, 11)))
        self.assertFalse(self.attach(provider=lambda: (self.lease, True)))
        self.assertFalse(self.attach(provider=lambda: (replace(self.lease, generation=True), 10)))
        self.controller.set_enabled.assert_not_called()

    def test_start_loaded_scan_ack_uses_real_transport_watermark_as_cut(self):
        self.ready()
        self.assertFalse(self.feed(sequence=11))
        self.assertTrue(self.source.start(self.sid, self.token))
        self.assertFalse(self.feed(sequence=12))
        self.assertEqual(self.baselines, [])
        self.respond("start")
        cohort = self.baselines[0][2]
        self.assertEqual(cohort.registration_sequence, 12)
        self.assertEqual(cohort.delivery_contract, CDP_DELIVERY_CONTRACT)
        self.assertFalse(cohort.complete)
        self.assertEqual(cohort.messages, ())
        self.assertEqual(self.events, [])
        self.assertTrue(self.feed(sequence=13))

    def test_undelivered_account_batch_frames_are_below_the_actual_core_cut(self):
        """A parsed observer signal can lag behind the actual CDP receive HWM."""
        core = OwnedPageCdpIngress(OwnedCdpPage(endpoint="ws://127.0.0.1:23456/devtools/page/OWNED_PAGE",
            devtools_id="OWNED_PAGE", owner_epoch="owned-core", document_epoch="transport-document"), clock=lambda: self.now)
        self.lease = core.connect()
        self.scope = replace(self.scope, connection_epoch=self.lease.connection_epoch)
        command = core.outbound_network_commands()[0]
        self.assertEqual(core.receive({"id": command.command_id, "result": {}}, generation=self.lease.generation,
            connection_epoch=self.lease.connection_epoch), "COMMAND_OK")
        self.assertTrue(self.source.attach_transport(self.sid, self.scope, self.lease, current_sequence=0,
            network_enabled=core.metadata()["network_enabled"], watermark_provider=lambda: (core.lease, core._sequence)))
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))

        def received(message):
            payload, _ = self.frame(message=message)
            self.assertEqual(core.receive({"method": "Network.webSocketFrameReceived", "params": {"response": {
                "opcode": 1, "payloadData": payload.payload}}}, generation=self.lease.generation,
                connection_epoch=self.lease.connection_epoch), "TEXT_OBSERVED")
            return core.drain()[0]

        delayed = received("official-before-cut")
        self.assertEqual(self.source.metadata(self.sid)["last_frame_sequence"], 0)
        self.respond("start")
        self.assertEqual(self.baselines[0][2].registration_sequence, delayed.sequence)
        self.assertFalse(self.source.accept_frame(delayed, normalize_douyin_ingress(delayed.payload, self.scope), self.scope))
        fresh = received("official-after-cut")
        self.assertTrue(self.source.accept_frame(fresh, normalize_douyin_ingress(fresh.payload, self.scope), self.scope))
        self.source.tick()
        self.respond("join", status="JOINED", event=self.joined(sequence=fresh.sequence, message="official-after-cut"))
        self.assertEqual(self.events[0][2].registration_sequence, fresh.sequence)
        self.assertEqual((delayed.sequence, fresh.sequence), (1, 2))
        core.disconnect()

    def test_core_lease_change_regression_or_unproved_future_sequence_fails_closed(self):
        for mode in ("changed", "regressed", "throw"):
            with self.subTest(mode=mode):
                self.transport_sequence = 10
                self.ready()
                self.assertTrue(self.source.start(self.sid, self.token))
                if mode == "changed":
                    self.transport_lease = replace(self.lease, connection_epoch="changed-core")
                elif mode == "regressed":
                    self.transport_sequence = 9
                else:
                    def unavailable():
                        raise RuntimeError("PRIVATE_TRANSPORT_DETAIL")
                    self.source._contexts[self.sid].watermark_provider = unavailable
                self.respond("start")
                self.assertEqual(self.baselines, [])
                self.assertFalse(self.source._contexts[self.sid].run.active)
                self.respond("stop")
                self.source._contexts.pop(self.sid)
                self.transport_lease = self.lease
        self.transport_sequence = 10
        self.start()
        frame, observation = self.frame(sequence=11)
        self.transport_sequence = 10
        self.assertFalse(self.source.accept_frame(frame, observation, self.scope))
        self.assertEqual(self.events, [])

    def test_joined_v4_event_keeps_frame_seq_and_none_stronger_semantics(self):
        self.start()
        self.assertTrue(self.feed())
        self.source.tick()
        self.respond("join", status="JOINED", event=self.joined())
        event = self.events[0][2]
        self.assertEqual((event.registration_sequence, event.source, event.delivery_contract), (11, "verified_cdp_text_delivery", CDP_DELIVERY_CONTRACT))
        self.assertTrue(event.cdp_delivery_verified and event.protocol_buyer_verified and event.loaded_id_exclusion_verified)
        self.assertFalse(event.realtime_verified or event.sdk_delivery_verified)
        self.assertIsNone(event.history)
        self.assertIsNone(event.automated_source)
        self.assertIsNone(event.suppressed)
        self.assertNotIn("official-", repr(event))
        self.assertIs(type(event), StoreInboundEvent)
        self.assertEqual(event_delivery_contract(event), CDP_DELIVERY_CONTRACT)
        self.assertNotIn("official-", json.dumps(self.source.metadata(self.sid)))
        self.controller.set_enabled.assert_not_called()

    def test_missing_wire_sender_is_independently_filled_by_current_mst_not_guessed(self):
        self.start()
        self.assertTrue(self.feed(sender=None))
        self.source.tick()
        self.respond("join", status="JOINED", event=self.joined())
        self.assertEqual(self.events[0][2].message.buyer_id, "official-buyer")

    def test_unknown_direct_method_binary_clientid_and_nonbuyer_never_queue(self):
        self.start()
        f, o = self.frame()
        variants = [replace(f, opcode=2, data_type="binary"), replace(f, opcode=True), replace(f, payload_bytes=0),
                    replace(f, lease=replace(self.lease, generation=True)), replace(f, lease=replace(self.lease, connection_epoch="stale")),
                    replace(f, payload="\ud800"), replace(f, received_monotonic=1 << 4096)]
        for bad in variants:
            self.assertFalse(self.source.accept_frame(bad, o, self.scope))
        for i, changes in enumerate(({"serverId": None, "clientId": "local"}, {"ext": {"shop_id": "official-shop", "sender_role": "2"}},
                                     {"isHistorySnapshot": True}, {"method": "unverified"}), 20):
            self.assertFalse(self.feed(sequence=i, **changes))
        self.assertEqual(len(self.source._contexts[self.sid].queue), 0)
        self.assertEqual(self.events, [])

    def test_mismatched_observation_and_old_sequence_are_never_repaired(self):
        self.start()
        f, o = self.frame()
        self.assertFalse(self.source.accept_frame(f, replace(o, platform_message_id="other"), self.scope))
        self.assertFalse(self.source.accept_frame(f, o, self.scope))
        self.assertEqual(self.events, [])

    def test_busy_pending_is_retained_then_ttl_expires_without_new_sequence(self):
        self.start()
        self.assertTrue(self.feed())
        self.source.tick()
        self.respond("join", status="BUSY")
        self.assertEqual(len(self.source._contexts[self.sid].queue), 1)
        self.now += 5.01
        self.source.tick()
        self.respond("poll")
        self.assertEqual(self.source.metadata(self.sid)["last_frame_sequence"], 11)
        self.assertEqual(self.events, [])

    def test_inflight_join_does_not_extend_the_independent_pending_deadline(self):
        self.start()
        self.assertTrue(self.feed())
        self.source.tick()
        self.now += 5.01  # Still before the separate eight-second JS timeout.
        self.respond("join", status="JOINED", event=self.joined())
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.source._contexts[self.sid].queue), 0)
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.source.metadata(self.sid)["reason"], "JOIN_EXPIRED")
        self.source.tick()
        self.assertEqual(self.page.calls[-1][0], "poll")

    def test_candidate_queue_is_bounded_and_overflow_retires_without_any_event(self):
        self.start()
        for i in range(32):
            self.assertTrue(self.feed(sequence=11+i, message="official-queued-"+str(i)))
        self.assertFalse(self.feed(sequence=43, message="official-overflow"))
        self.assertFalse(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.source._contexts[self.sid].queue), 0)

    def test_registry_page_identity_epoch_changes_revoke_pending_join(self):
        for mutation in ("registry", "page", "identity", "controller"):
            with self.subTest(mutation=mutation):
                self.transport_sequence = 10
                self.start()
                self.assertTrue(self.feed())
                self.source.tick()
                if mutation == "registry":
                    old = self.registry.get
                    self.registry.get = lambda _sid: None
                elif mutation == "page":
                    old = self.page
                    self.page = Page(self.profile)
                elif mutation == "identity":
                    old = self.host._identity_epochs[self.sid]
                    self.host._identity_epochs[self.sid] += 1
                else:
                    old = self.controller._epochs[self.sid]
                    self.controller._epochs[self.sid] += 1
                # Reply to the held old page's pending join.
                page = old if mutation == "page" else self.page
                call = next(c for c in reversed(page.calls) if c[0] == "join")
                call[2](self.raw(call, status="JOINED", event=self.joined()))
                self.assertEqual(self.events, [])
                if mutation == "registry":
                    self.registry.get = old
                elif mutation == "page":
                    self.page = old
                elif mutation == "identity":
                    self.host._identity_epochs[self.sid] = old
                else:
                    self.controller._epochs[self.sid] = old
                self.respond("stop")
                self.source._contexts.pop(self.sid)
                self.baselines.clear()

    def test_stop_retires_before_late_callback_and_new_on_is_explicit(self):
        self.start()
        self.assertTrue(self.feed())
        self.source.tick()
        old = self.page.calls[-1]
        self.assertTrue(self.source.stop(self.sid, self.token))
        old[2](self.raw(old, status="JOINED", event=self.joined()))
        self.assertEqual(self.events, [])
        self.respond("stop")
        self.assertIsNone(self.source.capability(self.sid))
        self.assertFalse(self.source.start(self.sid, object()))
        self.source.tick()
        self.respond("preflight")
        new = object()
        self.assertTrue(self.source.start(self.sid, new))
        self.respond("start")
        self.assertIs(self.baselines[-1][1], new)

    def test_repeated_stop_and_dispose_preserve_the_one_exact_cleanup_callback(self):
        self.start()
        cleanup = []
        self.source.cleanup_finished.connect(cleanup.append)
        self.assertTrue(self.source.stop(self.sid, self.token))
        old = self.page.calls[-1]
        request = self.source._contexts[self.sid].request
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.source.dispose()
        self.assertIs(self.source._contexts[self.sid].request, request)
        self.assertEqual(len([c for c in self.page.calls if c[0] == "stop"]), 1)
        old[2](self.raw(old))
        old[2](self.raw(old))  # Duplicate Qt callback cannot republish cleanup.
        self.assertEqual(cleanup, [self.sid])
        self.assertIsNone(self.source._contexts[self.sid].run)
        self.assertFalse(self.source.start(self.sid, object()))
        self.assertEqual(self.events, [])

    def test_timeout_cannot_accept_a_late_join_or_restore_a_retired_run(self):
        self.start()
        self.assertTrue(self.feed())
        self.source.tick()
        old = self.page.calls[-1]
        self.now += 8.01
        self.source.tick()
        old[2](self.raw(old, status="JOINED", event=self.joined()))
        self.assertEqual(self.events, [])
        self.assertFalse(self.source._contexts[self.sid].run.active)

    def test_queue_capacity_and_wrong_private_buyer_result_fail_closed(self):
        self.start()
        self.assertTrue(self.feed())
        self.source.tick()
        self.respond("join", status="JOINED", event=self.joined(buyer="other"))
        self.assertEqual(self.events, [])
        self.assertFalse(self.source._contexts[self.sid].run.active)

    @unittest.skipUnless(shutil.which("node"), "Node required")
    def test_actual_builder_and_js_preflight_projection_do_not_subscribe_or_export_text(self):
        from tests.test_reception_douyin_cdp_join import HARNESS, SOURCE
        cfg = {"shopId": "OFFICIAL_SHOP", "operatorId": "OFFICIAL_OPERATOR", "ownerToken": "a" * 32,
               "documentEpoch": None, "leaseMs": 30000}
        script = build_cdp_join_script("preflight", cfg, reader_source=SOURCE, account_script="account()")
        source = "(function(){return " + script + ";})"
        p = subprocess.run([shutil.which("node"), "-e", HARNESS], input=json.dumps({"source": source, "steps": [{"action": "preflight"}]}),
                           encoding="utf-8", capture_output=True, check=True, timeout=10)
        out = json.loads(p.stdout)
        self.assertEqual((out["getters"], out["business"], out["subscribeCalls"]), (0, 0, 0))
        self.assertEqual(out["results"][0]["status"], "READY")
        self.assertNotIn("PRIVATE_BODY", p.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node required")
    def test_renderer_projection_rejects_private_header_strings_before_the_bridge(self):
        from tests.test_reception_douyin_cdp_join import HARNESS
        cfg = {"shopId": "OFFICIAL_SHOP", "operatorId": "OFFICIAL_OPERATOR", "ownerToken": "a" * 32,
               "documentEpoch": None, "leaseMs": 30000}
        header = self.raw(("preflight", cfg))
        header["document_epoch"] = "1700000000000"
        for field in ("status", "source", "document_epoch", "account_verified"):
            with self.subTest(field=field):
                bad = dict(header, **{field: "PRIVATE_BODY_NOT_A_HEADER"})
                script = build_cdp_join_script("preflight", cfg, reader_source="function(){return " + json.dumps(bad) + ";}", account_script="({})")
                p = subprocess.run([shutil.which("node"), "-e", HARNESS],
                    input=json.dumps({"source": "(function(){return " + script + ";})", "steps": [{"action": "preflight"}]}),
                    encoding="utf-8", capture_output=True, check=True, timeout=10)
                self.assertEqual(json.loads(p.stdout)["results"], [None])
                self.assertNotIn("PRIVATE_BODY", p.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node required")
    def test_actual_js_loaded_scan_and_unique_join_feed_the_original_qt_v4_event(self):
        from tests.test_reception_douyin_cdp_join import HARNESS, SOURCE
        harness = HARNESS.replace("results.push(run(a.action,c,a.candidate||null,account));", "results.push(eval(a.script));")
        for old, new in (("OFFICIAL_SHOP", "official-shop"), ("OFFICIAL_OPERATOR", "official-operator"),
                         ("OFFICIAL_CONVERSATION", "official-conversation"), ("OFFICIAL_BUYER", "official-buyer"), ("OFFICIAL_MESSAGE_NEW", "official-new")):
            harness = harness.replace(old, new)
        cfg = {"shopId": "official-shop", "operatorId": "official-operator", "ownerToken": "a" * 32,
               "documentEpoch": None, "leaseMs": 30000}
        candidate = {"message_id": "official-new", "conversation_id": "official-conversation", "shop_id": "official-shop",
                     "wire_buyer_id": "official-buyer", "protocol_buyer": True, "text": "PRIVATE_BODY", "sequence": 11}
        scripts = [build_cdp_join_script("preflight", cfg, reader_source=SOURCE, account_script="account()")]
        cfg["documentEpoch"] = "1700000000000"
        scripts += [build_cdp_join_script("start", cfg, reader_source=SOURCE, account_script="account()"),
                    build_cdp_join_script("join", cfg, candidate, reader_source=SOURCE, account_script="account()")]
        steps = [{"action": "preflight", "script": scripts[0]}, {"action": "start", "script": scripts[1]},
                 {"kind": "model"}, {"action": "join", "script": scripts[2]}]
        p = subprocess.run([shutil.which("node"), "-e", harness], input=json.dumps({"source": SOURCE, "steps": steps}),
                           encoding="utf-8", capture_output=True, check=True, timeout=10)
        self.assertNotIn("PRIVATE_BODY", p.stdout)
        out = json.loads(p.stdout)
        self.assertEqual((out["getters"], out["business"], out["subscribeCalls"]), (0, 0, 0))
        ready, started, joined = out["results"]
        self.assertTrue(self.attach())
        self.source.start_preflight()
        self.source.tick()
        self.page.calls[-1][2](ready)
        self.assertTrue(self.source.start(self.sid, self.token))
        self.page.calls[-1][2](started)
        self.assertTrue(self.feed())
        self.source.tick()
        self.page.calls[-1][2](joined)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][2].message.message_id, "official-new")
        self.assertEqual(self.events[0][2].registration_sequence, 11)
        self.assertEqual(self.baselines[0][2].registration_sequence, 10)
        self.controller.set_enabled.assert_not_called()


if __name__ == "__main__":
    unittest.main()
