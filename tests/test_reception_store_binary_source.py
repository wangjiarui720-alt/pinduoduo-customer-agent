"""V5 actor with actual CDP sequence/HWM, fake decoder and owned Qt page."""
import base64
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
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_cdp_ingress import OwnedCdpPage, OwnedPageCdpIngress
from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import CDP_BINARY_DELIVERY_CONTRACT, event_delivery_contract
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_BINARY_V5
from ui import reception_store_binary_source as binary_source


class BinaryPage:
    def __init__(self, profile):
        self.profile_object, self.calls = profile, []
        self.address = "https://im.jinritemai.com/pc_seller_v2/main/workspace"

    def profile(self): return self.profile_object
    def url(self): return SimpleNamespace(toString=lambda: self.address)

    def runJavaScript(self, code, callback):
        action = re.search(r"owned_cdp_binary_join:(\w+)", code).group(1)
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", code).group(1))
        self.calls.append((action, cfg, callback, code))


class FakeDecoder(QObject):
    capacity_changed = pyqtSignal()
    failure = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.work, self.all_work, self.sequence = {}, [], 100
        self.closed, self.ready, self.is_finished, self.failures = False, True, False, 0
        self.auto_finish, self.dispose_calls, self.sync_unknown = True, 0, False
        self.limit = 4

    @property
    def capacity_available(self): return 0 if self.closed else max(0, self.limit - len(self.work))

    def metadata(self):
        return {"closed": self.closed, "worker_ready": self.ready, "counts": {"failures": self.failures}}

    def submit(self, frame, scope, *, guard, on_result, on_expired=None):
        if not self.capacity_available or guard() is not True:
            return False
        self.sequence += 1
        item = SimpleNamespace(local_sequence=self.sequence, frame=frame, scope=scope, guard=guard,
            callback=on_result, expired_callback=on_expired)
        self.work[self.sequence] = item
        self.all_work.append(item)
        if self.sync_unknown:
            self.complete(self.sequence)
        return True

    def complete(self, local_sequence=None, candidate=None, *, frame=None, scope=None):
        local_sequence = next(iter(self.work)) if local_sequence is None else local_sequence
        item = self.work.pop(local_sequence)
        item.callback(item.frame if frame is None else frame, item.scope if scope is None else scope, candidate)
        self.capacity_changed.emit()
        return item

    def expire(self, local_sequence=None):
        local_sequence = next(iter(self.work)) if local_sequence is None else local_sequence
        item = self.work.pop(local_sequence)
        if item.guard() is True and item.expired_callback is not None:
            item.expired_callback(item.frame, item.scope)
        self.capacity_changed.emit()
        return item

    def dispose(self):
        self.dispose_calls += 1
        self.closed = True
        self.work.clear()
        if self.auto_finish:
            self.finish()
        return self.is_finished

    def finish(self):
        self.is_finished = True
        self.finished.emit()
        self.capacity_changed.emit()


def candidate(target="A", **changes):
    data = {"client_message_id": "PRIVATE_CLIENT_" + target, "shop_id": "official-shop", "sender_role": "1",
        "security_conversation_id": "conversation-" + target, "security_biz_conversation_id": "conversation-" + target,
        "wire_type": "text", "content": "PRIVATE_BODY"}
    data.update(changes)
    return data


class StoreBinarySourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["private-binary-source-fixtures"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        record = self.registry.create("douyin", "Synthetic")
        self.sid = record["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-shop", "user_id": "official-operator"})
        self.record = self.registry.get(self.sid)
        self.profile = SimpleNamespace(persistentStoragePath=lambda: self.record["profile_dir"])
        self.page = BinaryPage(self.profile)
        self.browser = SimpleNamespace(profile=self.profile, session=self.record, current_route_kind="chat_url",
            _disposed=False, view=SimpleNamespace(page=lambda: self.page))
        self.host = QWidget()
        self.host.registry, self.host.browsers = self.registry, {self.sid: self.browser}
        self.host._disposed = self.host._host_lock_failed = False
        self.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.host._identity_epochs = {self.sid: 1}
        self.host.page_states, self.host.account_states = {self.sid: ("ready", "")}, {self.sid: "verified"}
        self.controller = SimpleNamespace(host=self.host, _epochs={self.sid: 2}, set_enabled=Mock())
        self.now, self.token = 1000., object()
        self.decoder = FakeDecoder(self.host)
        self.source = binary_source.OwnedStoreBinarySource(self.host, decoder=self.decoder, clock=lambda: self.now,
            reader_source="function(){return null}", account_script="({})")
        self.source.bind_controller(self.controller)
        self.core = OwnedPageCdpIngress(OwnedCdpPage("ws://127.0.0.1:23456/devtools/page/OWNED_PAGE", "OWNED_PAGE",
            "owned-owner", "owned-document"), retain_binary_payload=True, clock=lambda: self.now)
        self.lease = self.core.connect()
        command = self.core.outbound_network_commands()[0]
        self.core.receive({"id": command.command_id, "result": {}}, generation=self.lease.generation, connection_epoch=self.lease.connection_epoch)
        self.scope = OwnedIngressScope(session_id=self.sid, shop_id="official-shop", operator_id="official-operator",
            document_epoch=self.lease.document_epoch, connection_epoch=self.lease.connection_epoch, page_url=self.page.address,
            session_exists=True, identity_verified=True, owned_page=True)
        self.baselines, self.events, self.statuses = [], [], []
        self.source.baseline.connect(lambda *args: self.baselines.append(args))
        self.source.event.connect(lambda *args: self.events.append(args))
        self.source.status.connect(lambda *args: self.statuses.append(args))

    def tearDown(self):
        self.source.dispose()
        ctx = self.source._contexts.get(self.sid)
        if ctx and ctx.request_action == "stop" and ctx.request is not None:
            self.respond("stop")
        self.decoder.finish()
        self.assertTrue(self.source.dispose())
        self.assertEqual(self.controller.set_enabled.mock_calls, [])
        safe = json.dumps(self.source.metadata(self.sid))
        self.assertNotIn("PRIVATE", safe)
        self.assertNotIn("official-shop", safe)
        self.assertNotIn("conversation-", safe)
        self.core.disconnect()
        self.host._disposed = True
        self.host.close(); self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def attach(self):
        return self.source.attach_transport(self.sid, self.scope, self.lease, current_sequence=self.core.delivery_watermark[1],
            network_enabled=True, watermark_provider=lambda: self.core.delivery_watermark)

    def raw(self, call, **changes):
        action, cfg = call[:2]
        data = {"schema_version": 1, "platform": "douyin", "source": "owned_cdp_mst_binary_join",
            "delivery_contract": CDP_BINARY_DELIVERY_CONTRACT, "private_payload": True, "readonly": True,
            "text_exported": False, "can_send": False, "action": action,
            "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "join": "PENDING", "stop": "STOPPED"}[action],
            "document_epoch": cfg["documentEpoch"] or "1234567.5", "account_verified": True,
            "source_verified": True, "document_matches": True, "active": action not in {"preflight", "stop"},
            "loaded_id_exclusion_verified": action != "preflight", "loaded_id_count": 3 if action != "preflight" else 0,
            "event": None, "diagnostics": []}
        data.update(changes)
        return data

    def respond(self, action, **changes):
        ctx = self.source._contexts.get(self.sid)
        page = ctx.owned[1] if ctx else self.page
        call = next(c for c in reversed(page.calls) if c[0] == action)
        raw = self.raw(call, **changes)
        call[2](raw)
        return call

    def ready(self):
        self.assertTrue(self.attach())
        self.source.start_preflight(); self.source.tick(); self.respond("preflight")

    def start(self):
        self.ready()
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")

    def frame(self, payload=b"PRIVATE_BINARY"):
        raw = {"method": "Network.webSocketFrameReceived", "params": {"response": {
            "opcode": 2, "payloadData": base64.b64encode(payload).decode("ascii")}}}
        self.core.receive(raw, generation=self.lease.generation, connection_epoch=self.lease.connection_epoch)
        return self.core.drain()[0]

    def feed(self, payload=b"PRIVATE_BINARY"):
        frame = self.frame(payload)
        return frame, self.source.accept_binary_frame(frame, self.scope)

    def joined(self, frame, target="A", **changes):
        data = {"shop_id": "official-shop", "buyer_id": "buyer-" + target, "conversation_id": "conversation-" + target,
            "message_id": "server-" + target, "sequence": frame.sequence}
        data.update(changes)
        self.source.tick()
        self.respond("join", status="JOINED", event=data)

    def test_default_off_v5_capability_and_full_renderer_scope(self):
        self.assertFalse(self.source.timer.isActive())
        self.source.tick()
        self.assertEqual(self.page.calls, [])
        self.assertIsNone(self.source.capability(self.sid))
        self.ready()
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_CDP_BINARY_V5)
        self.assertEqual(self.source.current_scope(self.sid)[0].document_epoch, "2:1234567.5")
        self.assertFalse(self.source.accept_frame(None, None, self.scope))
        self.assertEqual(self.decoder.all_work, [])

    def test_start_cut_uses_actual_core_hwm_before_delayed_delivery(self):
        self.ready()
        self.assertTrue(self.source.start(self.sid, self.token))
        delayed = self.frame()
        self.respond("start")
        cut = self.baselines[0][2]
        self.assertEqual(cut.registration_sequence, delayed.sequence)
        self.assertEqual(cut.delivery_contract, CDP_BINARY_DELIVERY_CONTRACT)
        self.assertFalse(cut.complete or cut.messages or cut.message_identity_verified)
        self.assertFalse(self.source.accept_binary_frame(delayed, self.scope))
        fresh, accepted = self.feed()
        self.assertTrue(accepted)
        self.assertEqual(self.decoder.all_work[-1].frame.sequence, fresh.sequence)
        self.assertNotEqual(self.decoder.all_work[-1].local_sequence, fresh.sequence)

    def test_join_only_emits_independent_official_id_with_original_binary_proofs(self):
        self.start()
        frame, accepted = self.feed()
        self.assertTrue(accepted)
        self.decoder.complete(candidate=candidate())
        self.now += .1
        self.joined(frame)
        event = self.events[0][2]
        self.assertEqual(event.message.message_id, "server-A")
        self.assertNotEqual(event.message.message_id, candidate()["client_message_id"])
        self.assertEqual((event.registration_sequence, event.observed_at), (frame.sequence, frame.received_monotonic))
        self.assertEqual(event_delivery_contract(event), CDP_BINARY_DELIVERY_CONTRACT)
        self.assertTrue(event.cdp_binary_delivery_verified)
        self.assertFalse(event.cdp_delivery_verified or event.sdk_delivery_verified or event.realtime_verified)
        self.assertIsNone(event.history); self.assertIsNone(event.automated_source); self.assertIsNone(event.suppressed)
        self.assertNotIn("server-A", repr(event))

    def test_normal_batch_larger_than_worker_capacity_is_buffered_and_unknowns_release_fifo(self):
        self.start()
        for _ in range(12): self.assertTrue(self.feed()[1])
        self.assertEqual((len(self.decoder.work), len(self.source._binary_pending)), (4, 12))
        while self.decoder.work:
            self.decoder.complete()
            self.assertLessEqual(len(self.decoder.work), 4)
        self.assertEqual(len(self.decoder.all_work), 12)
        self.assertEqual(self.source.metadata(self.sid)["buffered_bytes"], 0)
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.events, [])

    def test_out_of_order_decoding_keeps_cross_customer_original_sequences(self):
        self.start()
        first, _ = self.feed(); second, _ = self.feed()
        ids = list(self.decoder.work)
        self.decoder.complete(ids[1], candidate("B")); self.joined(second, "B")
        self.decoder.complete(ids[0], candidate("A")); self.joined(first, "A")
        self.assertEqual([args[2].registration_sequence for args in self.events], [second.sequence, first.sequence])
        self.assertEqual([args[2].message.buyer_id for args in self.events], ["buyer-B", "buyer-A"])

    def test_buffer_count_overflow_retires_instead_of_losing_and_continuing(self):
        self.start(); self.decoder.limit = 0
        for _ in range(32): self.assertTrue(self.feed()[1])
        self.assertFalse(self.feed()[1])
        self.assertFalse(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.source.metadata(self.sid)["buffered_frames"], 0)
        self.assertEqual(self.decoder.all_work, [])

    def test_decoded_byte_budget_includes_inflight_worker_slots(self):
        self.start()
        for _ in range(4): self.assertTrue(self.feed(b"x" * 262144)[1])
        self.assertEqual(self.source.metadata(self.sid)["buffered_bytes"], 1048576)
        self.assertFalse(self.feed(b"x")[1])
        self.assertFalse(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.source.metadata(self.sid)["buffered_bytes"], 0)

    def test_waiting_for_capacity_does_not_reset_receipt_deadline(self):
        self.start(); self.decoder.limit = 0
        frame, _ = self.feed()
        self.now = frame.received_monotonic + 8
        self.decoder.limit = 4; self.decoder.capacity_changed.emit()
        self.assertEqual(self.decoder.all_work, [])
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertEqual(len(self.source._binary_pending), 0)

    def test_source_timer_before_expired_decoder_response_preserves_exact_registration(self):
        self.start(); old, _ = self.feed()
        self.now += 2
        fresh, _ = self.feed()
        local_ids = list(self.decoder.work)
        self.now = old.received_monotonic + 8.1
        self.source.tick()
        self.assertIn(id(old), self.source._binary_pending)
        self.assertTrue(self.decoder.work[local_ids[0]].guard())  # Ownership excludes TTL.
        self.decoder.expire(local_ids[0])
        self.assertNotIn(id(old), self.source._binary_pending)
        self.assertIn(id(fresh), self.source._binary_pending)
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.decoder.complete(local_ids[1])
        self.assertEqual(self.source.metadata(self.sid)["buffered_frames"], 0)
        self.assertEqual(self.events, [])

    def test_expired_frame_does_not_hide_ownership_revocation(self):
        self.start(); frame, _ = self.feed()
        self.now = frame.received_monotonic + 8.1
        self.core.disconnect()
        self.source.tick()
        self.assertFalse(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.events, [])
        self.assertEqual(self.source.metadata(self.sid)["diagnostics"]["counts"]["expired"], 0)

    def test_already_expired_receipt_is_dropped_without_changing_cut_or_replaying(self):
        self.start(); frame = self.frame()
        ctx = self.source._contexts[self.sid]
        cut = ctx.run.cut
        self.now = frame.received_monotonic + 8
        self.assertFalse(self.source.accept_binary_frame(frame, self.scope))
        self.assertTrue(ctx.run.active)
        self.assertEqual(ctx.run.cut, cut)
        self.assertEqual(ctx.last_sequence, frame.sequence)
        self.assertEqual(self.decoder.all_work, [])
        fresh, accepted = self.feed()
        self.assertTrue(accepted)
        self.assertIs(self.decoder.all_work[-1].frame, fresh)

    def test_expired_join_token_cannot_consume_new_queue_head(self):
        self.start(); first, _ = self.feed()
        self.decoder.complete(candidate=candidate())
        self.source.tick()
        old_call = self.page.calls[-1]
        self.assertEqual(old_call[0], "join")
        self.now += 8.1
        self.source.tick()
        self.assertNotIn(id(first), self.source._binary_pending)
        # Finish the new heartbeat before preparing the next distinct join.
        if self.page.calls[-1][0] == "poll": self.respond("poll")
        second, _ = self.feed()
        self.decoder.complete(candidate=candidate("B"))
        self.source.tick()
        ctx = self.source._contexts[self.sid]
        new_token = ctx.request
        old_call[2](self.raw(old_call, status="JOINED", event={"shop_id": "official-shop",
            "buyer_id": "buyer-A", "conversation_id": "conversation-A", "message_id": "server-A", "sequence": first.sequence}))
        self.assertIs(ctx.request, new_token)
        self.assertIs(ctx.queue[0].frame, second)
        self.assertEqual(self.events, [])
        self.respond("join", status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-B",
            "conversation_id": "conversation-B", "message_id": "server-B", "sequence": second.sequence})
        self.assertEqual([e[2].registration_sequence for e in self.events], [second.sequence])

    def test_invalid_clock_is_not_treated_as_soft_receipt_expiry(self):
        self.start(); self.feed()
        self.source.clock = lambda: float("nan")
        self.source.tick()
        self.assertFalse(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.events, [])
        self.assertEqual(self.source.metadata(self.sid)["diagnostics"]["counts"]["expired"], 0)

    def test_guard_io_crossing_deadline_prevents_join_and_event(self):
        self.start(); self.feed()
        original = self.source._owned
        def slow_owned(sid):
            self.now += 9
            return original(sid)
        self.source._owned = slow_owned
        self.decoder.complete(candidate=candidate())
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertEqual(len(self.source._binary_pending), 0)
        self.assertFalse(any(call[0] == "join" for call in self.page.calls))
        self.assertEqual(self.events, [])

    def test_candidate_and_callback_identity_cannot_be_relabelled(self):
        self.start(); frame, _ = self.feed()
        self.decoder.complete(candidate=candidate(message_id="FORGED_OFFICIAL_ID"))
        self.assertEqual(self.events, [])
        self.assertFalse(self.source._contexts[self.sid].run.active)

    def test_current_lease_or_binding_revocation_blocks_late_decoder_result(self):
        self.start(); self.feed()
        work = next(iter(self.decoder.work.values()))
        self.core.disconnect()
        self.decoder.complete(candidate=candidate())
        self.assertFalse(work.guard())
        self.assertEqual(self.events, [])
        self.assertFalse(self.source._contexts[self.sid].run.active)

    def test_page_replacement_blocks_join_callback(self):
        self.start(); frame, _ = self.feed(); self.decoder.complete(candidate=candidate())
        self.source.tick()
        call = self.page.calls[-1]
        self.page = BinaryPage(self.profile)
        call[2](self.raw(call, status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-A",
            "conversation_id": "conversation-A", "message_id": "server-A", "sequence": frame.sequence}))
        self.assertEqual(self.events, [])
        self.assertFalse(self.source._contexts[self.sid].run.active)

    def test_join_callback_after_original_deadline_drops_without_retiring(self):
        self.start(); frame, _ = self.feed(); self.decoder.complete(candidate=candidate())
        self.now += 7; self.source.tick()
        self.now += 1
        self.respond("join", status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-A",
            "conversation_id": "conversation-A", "message_id": "server-A", "sequence": frame.sequence})
        self.assertEqual(self.events, [])
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertEqual(len(self.source._binary_pending), 0)
        self.assertEqual(self.source._binary_official, {})

    def test_loaded_exclusion_removes_pending_without_creating_event(self):
        self.start(); self.feed(); self.decoder.complete(candidate=candidate())
        self.source.tick(); self.respond("join", status="EXCLUDED")
        self.assertEqual(self.events, [])
        self.assertEqual(self.source.metadata(self.sid)["buffered_frames"], 0)
        self.assertTrue(self.source._contexts[self.sid].run.active)

    def test_synchronous_decoder_completion_and_pause_reentry_cannot_revive_work(self):
        self.start(); self.decoder.sync_unknown = True
        self.assertTrue(self.feed()[1])
        self.assertEqual(self.source.metadata(self.sid)["buffered_frames"], 0)
        self.decoder.sync_unknown = False
        def pause(_sid):
            if self.source.metadata(self.sid)["reason"] == "BINARY_BUFFERED":
                self.source.stop(self.sid, self.token)
        self.source.capability_changed.connect(pause)
        self.assertFalse(self.feed()[1])
        self.assertEqual(len(self.decoder.all_work), 1)
        self.assertFalse(self.source._contexts[self.sid].run.active)

    def test_stop_confirmed_then_explicit_new_run_ignores_old_worker_callback(self):
        self.start(); self.feed()
        old_work = next(iter(self.decoder.work.values()))
        self.source.stop(self.sid, self.token)
        stop = self.respond("stop")
        self.source.tick(); self.respond("preflight")
        self.token = object(); self.assertTrue(self.source.start(self.sid, self.token)); self.respond("start")
        old_work.callback(old_work.frame, old_work.scope, candidate())
        stop[2](self.raw(stop))
        self.assertEqual(self.events, [])
        self.assertTrue(self.source._contexts[self.sid].run.active)

    def test_unknown_cleanup_blocks_restart_but_disposal_can_finish_unconfirmed(self):
        self.start(); self.source.stop(self.sid, self.token)
        self.now += 8; self.source.tick()
        self.assertFalse(self.source.start(self.sid, object()))
        self.assertIsNone(self.source.capability(self.sid))
        self.assertTrue(self.source.metadata(self.sid)["binary_cleanup_done"])
        self.assertFalse(self.source.metadata(self.sid)["binary_cleanup_confirmed"])

    def test_dispose_waits_for_stop_and_decoder_and_rejects_synchronous_start(self):
        self.start(); self.feed(); self.decoder.auto_finish = False
        attempted = []
        self.source.status.connect(lambda *_: attempted.append(self.source.start(self.sid, object())))
        self.assertFalse(self.source.dispose())
        self.respond("stop")
        self.assertFalse(self.source.dispose())
        self.decoder.finish()
        self.assertTrue(self.source.dispose())
        self.assertTrue(all(value is False for value in attempted))
        self.assertEqual(self.decoder.dispose_calls, 1)

    def test_decoder_unready_or_failed_before_signal_binding_cannot_claim_capability(self):
        self.decoder.ready = False
        self.ready()
        self.assertIsNone(self.source.capability(self.sid))
        self.assertFalse(self.source.start(self.sid, self.token))
        self.decoder.ready = True; self.decoder.capacity_changed.emit()
        self.assertIsNotNone(self.source.capability(self.sid))
        self.decoder.closed = True; self.decoder.failures = 1
        self.assertIsNone(self.source.capability(self.sid))
        self.assertFalse(self.source.start(self.sid, self.token))

    def test_decoder_failure_revokes_all_pending_and_never_restarts(self):
        self.start(); self.feed()
        self.decoder.failures = 1; self.decoder.closed = True
        self.decoder.failure.emit("WORKER_EXITED")
        self.assertFalse(self.source._contexts[self.sid].run.active)
        self.assertEqual(self.source.metadata(self.sid)["buffered_frames"], 0)
        self.assertIsNone(self.source.capability(self.sid))
        self.decoder.closed = False; self.decoder.failures = 0; self.decoder.capacity_changed.emit()
        self.assertFalse(self.source.start(self.sid, object()))

    def test_decoder_closed_during_start_cannot_emit_baseline_or_ready(self):
        self.ready(); self.assertTrue(self.source.start(self.sid, self.token))
        self.decoder.closed = True
        self.respond("start")
        self.assertEqual(self.baselines, [])
        self.assertFalse(self.source._contexts[self.sid].run.active)

    def test_decoder_dispose_error_is_fixed_unconfirmed_state_without_callback_exception(self):
        self.start()
        def failed_cleanup():
            raise RuntimeError("PRIVATE_EXCEPTION_TOKEN")
        self.decoder.dispose = failed_cleanup
        self.assertFalse(self.source.dispose())
        self.respond("stop")
        self.assertFalse(self.source.dispose())
        self.assertNotIn("PRIVATE", json.dumps(self.source.metadata(self.sid)))
        self.decoder.finish()
        self.assertTrue(self.source.dispose())

    def test_join_script_build_crossing_original_deadline_never_dispatches(self):
        self.start(); self.feed(); self.decoder.complete(candidate=candidate())
        original = binary_source.build_binary_join_script
        def slow_build(action, *args, **kwargs):
            code = original(action, *args, **kwargs)
            if action == "join": self.now += 9
            return code
        with patch.object(binary_source, "build_binary_join_script", side_effect=slow_build):
            self.source.tick()
        self.assertFalse(any(call[0] == "join" for call in self.page.calls))
        self.assertEqual(self.events, [])
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertEqual(len(self.source._binary_pending), 0)

    def test_diagnostics_retain_first_deadline_failure_without_private_values(self):
        self.start(); frame, _ = self.feed()
        self.now = frame.received_monotonic + 8
        self.source.tick()
        report = self.source.metadata(self.sid)["diagnostics"]
        failure = report["first_failures"][0]
        self.assertEqual((failure["kind"], failure["stage"], failure["age_bucket"]),
                         ("PENDING_LIVE_FALSE", "decoding", "gte8"))
        self.assertIs(failure["existing_guard_valid"], True)
        self.assertIs(failure["deadline_expired"], True)
        self.assertIs(failure["flags"]["run_active"], True)
        self.assertTrue(self.source._contexts[self.sid].run.active)
        self.assertIn(id(frame), self.source._binary_pending)  # Decoder still owns its in-flight response.
        self.decoder.expire()
        self.assertNotIn(id(frame), self.source._binary_pending)
        self.assertEqual(self.source.metadata(self.sid)["diagnostics"]["first_failures"], report["first_failures"])
        encoded = json.dumps(report)
        for private in ("PRIVATE", "official-shop", "conversation-", "owned-owner", "epoch", "sequence", "timestamp"):
            self.assertNotIn(private, encoded)

    def test_diagnostic_failure_storage_is_first_sixteen_and_once_per_pending_item(self):
        self.start()
        ctx = self.source._contexts[self.sid]
        for _ in range(20):
            frame = self.frame()
            item = binary_source._PendingBinary(self.sid, ctx, ctx.run, frame, self.scope, self.now + 8)
            self.assertFalse(self.source._pending_live(item))  # Not registered; no guard IO follows.
            self.assertFalse(self.source._pending_live(item))
        report = self.source.metadata(self.sid)["diagnostics"]
        self.assertEqual(len(report["first_failures"]), 16)
        self.assertEqual(report["counts"]["first_failures_dropped"], 4)
        self.assertTrue(all(row["age_bucket"] == "not_measured" for row in report["first_failures"]))
        report["first_failures"].clear()
        self.assertEqual(len(self.source.metadata(self.sid)["diagnostics"]["first_failures"]), 16)

    def test_pending_guard_takes_one_fresh_scope_and_diagnostics_add_no_io(self):
        self.start(); frame, _ = self.feed()
        item = self.source._binary_pending[id(frame)]
        with patch.object(self.source, "clock", wraps=self.source.clock) as clock, \
             patch.object(self.source, "_valid", wraps=self.source._valid) as valid, \
             patch.object(self.source, "current_scope", wraps=self.source.current_scope) as scope:
            self.assertTrue(self.source._pending_live(item))
            self.assertEqual((clock.call_count, valid.call_count, scope.call_count), (1, 1, 1))
            item.run.active = False
            self.assertFalse(self.source._pending_live(item))
            self.source.metadata(self.sid)
            self.assertEqual((clock.call_count, valid.call_count, scope.call_count), (1, 1, 1))

    def test_scope_io_revoking_run_decoder_or_pending_cannot_pass_local_recheck(self):
        self.start(); frame, _ = self.feed()
        item = self.source._binary_pending[id(frame)]
        original = self.source.current_scope
        original_lease = item.context.lease
        for revoke, restore in (
                (lambda: setattr(item.run, "active", False), lambda: setattr(item.run, "active", True)),
                (lambda: setattr(self.decoder, "closed", True), lambda: setattr(self.decoder, "closed", False)),
                (lambda: setattr(item.context, "lease", replace(original_lease, connection_epoch="REVOKED")),
                 lambda: setattr(item.context, "lease", original_lease)),
                (lambda: self.source._contexts.pop(self.sid),
                 lambda: self.source._contexts.__setitem__(self.sid, item.context)),
                (lambda: self.source._binary_pending.pop(id(frame)),
                 lambda: self.source._binary_pending.__setitem__(id(frame), item))):
            def scope(sid):
                proof = original(sid)
                revoke()
                return proof
            try:
                with patch.object(self.source, "current_scope", side_effect=scope):
                    self.assertFalse(self.source._pending_live(item))
                self.assertEqual(self.events, [])
            finally:
                restore()

    def test_lightweight_readiness_avoids_full_metadata_and_keeps_strict_values(self):
        good = {"closed": False, "worker_ready": True, "counts": {"failures": 0}}
        with patch.object(self.decoder, "readiness_metadata", create=True, return_value=good) as ready, \
             patch.object(self.decoder, "metadata", side_effect=AssertionError("full diagnostics on guard path")):
            self.assertTrue(self.source._decoder_ready())
            for invalid in (
                    {**good, "closed": 0}, {**good, "worker_ready": 1},
                    {**good, "counts": {"failures": False}}, {**good, "counts": {"failures": 1}},
                    {**good, "counts": []}, None):
                ready.return_value = invalid
                self.assertFalse(self.source._decoder_ready())

    def test_stage_counts_show_already_aged_receipt_and_unknown_decode_without_new_join(self):
        self.start(); frame = self.frame()
        self.now += 6
        self.assertTrue(self.source.accept_binary_frame(frame, self.scope))
        self.decoder.complete()
        report = self.source.metadata(self.sid)["diagnostics"]
        self.assertGreater(report["age_checks"]["held"]["5_8"], 0)
        self.assertGreater(report["age_checks"]["decoding"]["5_8"], 0)
        self.assertEqual({name: report["counts"][name] for name in
            ("receipt", "buffered", "decode_submitted", "decode_callbacks", "decode_unknown", "join_submitted")},
            {"receipt": 1, "buffered": 1, "decode_submitted": 1, "decode_callbacks": 1, "decode_unknown": 1, "join_submitted": 0})
        self.assertEqual(report["first_failures"], [])

    @unittest.skipUnless(shutil.which("node"), "Node required for actual owned helper composition")
    def test_actual_binary_builder_and_current_lazy_helper_return_closed_private_official_event(self):
        from tests.test_reception_douyin_binary_join import HARNESS, SOURCE, candidate as wire_candidate
        cfg = {"shopId": "OFFICIAL_SHOP", "operatorId": "OFFICIAL_OPERATOR", "ownerToken": "a" * 32,
               "documentEpoch": "1700000000000", "leaseMs": 30000}
        codes = {action: binary_source.build_binary_join_script(action, cfg,
            wire_candidate() if action == "join" else None, reader_source=SOURCE, account_script="readAccount()")
            for action in ("start", "join")}
        wrapper = "(function(action,cfg,candidate,readAccount){const scripts=" + json.dumps(codes) + ";return eval(scripts[action]);})"
        process = subprocess.run([shutil.which("node"), "-e", HARNESS], input=json.dumps({"source": wrapper,
            "steps": [{"action": "start"}, {"kind": "model"}, {"kind": "lazyModels"}, {"kind": "lazyConversation"},
                      {"action": "join", "candidate": wire_candidate()}]}), text=True, encoding="utf-8",
            capture_output=True, timeout=15, check=True)
        raw = json.loads(process.stdout)
        self.assertEqual([raw[k] for k in ("getters", "business", "subscribeCalls", "unsubscribeCalls")], [0] * 4)
        self.assertNotIn("PRIVATE", process.stdout)
        self.assertEqual([row["status"] for row in raw["results"]], ["STARTED", "JOINED"])
        result = binary_source.OwnedStoreBinarySource._parse(raw["results"][-1], "join")
        self.assertEqual(result["event"]["message_id"], "OFFICIAL_MESSAGE_NEW")
        self.assertNotEqual(result["event"]["message_id"], wire_candidate()["client_message_id"])


if __name__ == "__main__":
    unittest.main()
