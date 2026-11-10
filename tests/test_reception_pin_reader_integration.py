"""Native reader -> normalizer -> SDK pin, using Node and Qt fakes only."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_dom import DEFAULT_PROFILES, build_snapshot_script, normalize_snapshot
from scripts.run_reception_auto_reply_test import EXPECTED_SOURCE, OneShotEngine, make_controller_factory
from tests.test_native_auto_reply import FakeBrowser, FakeTransport
from tests.test_reception_dom import HARNESS


def reader_fixture():
    """Reuse the descriptor/MST DOM fixture, varying only its data and viewport."""
    start, end = " const models=[", " const self=model({id:"
    if HARNESS.count(start) != 1 or HARNESS.count(end) != 1:
        raise AssertionError("The shared native model fixture changed")
    prefix, remainder = HARNESS.split(start, 1)
    _, suffix = remainder.split(end, 1)
    models = r"""
 const models=Array.from({length:16},(_,index)=>model({
  serverId:'reader-pin-server-'+index,conversationId:'conversation-actual-1',
  sender:index===1?'shop-actual-1':'customer-actual-1',
  content:index>=14?p.integrationMarker:'Older synthetic message '+index}));
"""
    fixture = prefix + models + end + suffix
    viewport = " list.children['.leaveMessage']=bubbles;"
    if fixture.count(viewport) != 1:
        raise AssertionError("The shared native viewport fixture changed")
    return fixture.replace(viewport, r"""
 if(p.integrationTail==='hidden'){
  bubbles.pop();bubbles.splice(0,6);  // Nine visible models, indices 6..14.
 }else if(p.integrationTail==='matching'){
  bubbles.splice(0,7);              // Nine visible models, indices 7..15.
 }else throw Error('Unknown synthetic viewport');
 list.children['.leaveMessage']=bubbles;
""", 1)


@unittest.skipUnless(shutil.which("node"), "Node is required for the actual native reader")
class ReceptionPinReaderIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["reader-sdk-pin-integration-tests"])
        cls.harness = reader_fixture()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        session = self.registry.create("douyin")
        self.sid = session["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "shop-actual-1", "user_id": "operator-actual-1"})
        self.session = self.registry.get(self.sid)
        self.registry_before = self.registry.path.read_bytes()
        self.host = QWidget()
        self.host.registry, self.host.workers = self.registry, []
        self.host.current_session_id = self.sid
        self.host.browsers = {self.sid: FakeBrowser(self.session)}
        self.host.page_states = {self.sid: ("ready", "")}
        self.host._restore_auto_controls = Mock()
        self.delegate = SimpleNamespace(prepare=AsyncMock())
        self.engine = OneShotEngine(self.sid, "Synthetic reviewed reply", reply_engine=self.delegate,
            permit_id="87654321876543218765432187654321", permit_dir=self.folder.name)
        self.controller = make_controller_factory(self.engine, send_protocol="native_sdk_v1")(self.host)
        self.host.auto_controller = self.controller
        self.controller.timer.stop()
        self.transport = FakeTransport()
        self.controller.transport = self.transport

    def tearDown(self):
        self.controller.dispose()
        self.assertTrue(self.controller.wait_for_workers(1000))
        self.app.processEvents()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def read(self, tail):
        profile = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        profile.update(read_only=False, allow_send=True, send_protocol="native_sdk_v1",
            evidence="Synthetic reader-to-pin fixture only", revision="synthetic-reader-pin-v1")
        proc = subprocess.run([shutil.which("node"), "-e", self.harness],
            input=json.dumps({"script": build_snapshot_script("douyin", profile),
                "nativeFixture": True, "nativeSendFixture": True,
                "integrationTail": tail, "integrationMarker": EXPECTED_SOURCE}),
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=True)
        output = json.loads(proc.stdout)
        self.assertEqual((output["clicks"], output["composer"], output["nativeSent"]), (0, "", []))
        raw = output["result"]
        current = normalize_snapshot(raw, "douyin")
        self.assertEqual(current["diagnostics"], [])
        self.assertTrue(current["account_identity_verified"])
        self.assertEqual(current["identity"]["shop_id"], self.session["shop_id"])
        self.assertEqual(current["identity"]["operator_id"], self.session["user_id"])
        self.assertEqual(current["position_proof"]["model_count"], 16)
        self.assertEqual(current["position_proof"]["rendered_message_count"], 9)
        self.assertEqual(current["position_proof"]["gap_to_bottom"], 0)
        self.assertEqual(current["latest_inbound"]["text"], EXPECTED_SOURCE)
        return raw, current

    def pin(self, raw):
        self.assertTrue(self.controller.lock_current_test_conversation())
        self.transport.respond(self.sid, raw)

    def assert_no_attempt(self):
        self.assertFalse(self.engine.attempted)
        self.assertEqual(self.engine.permit_state, "available")
        self.assertFalse(self.engine.permit_path.exists())
        self.delegate.prepare.assert_not_awaited()
        self.assertEqual(self.transport.sends, [])
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def observe_same_frame(self, raw):
        self.controller.tick()
        self.transport.respond(self.sid, raw)
        self.app.processEvents()

    def test_hidden_tail_from_real_reader_rejects_pin_before_any_attempt(self):
        raw, current = self.read("hidden")
        self.assertFalse(current["position_proof"]["rendered_tail_matches_model"])
        self.assertFalse(current["at_latest"])
        self.assertFalse(current["replyable"])
        self.assertEqual(current["eligibility_diagnostics"], ["LATEST_POSITION_UNVERIFIED"])
        self.pin(raw)  # The controller normalizes the actual reader output itself.
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertIsNone(self.engine._context_pin)
        self.assertEqual(self.controller.qa_pin_reject_code, "PIN_SNAPSHOT_GUARD_REJECTED")
        self.assertIn("NOT_AT_LATEST", self.controller.qa_observation["diagnostic_codes"])
        self.assert_no_attempt()

    def test_same_counts_with_matching_tail_pin_historical_marker_without_attempt(self):
        raw, current = self.read("matching")
        self.assertTrue(current["position_proof"]["rendered_tail_matches_model"])
        self.assertTrue(current["at_latest"])
        self.assertTrue(current["replyable"])
        self.pin(raw)
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertFalse(self.controller.core._states[self.sid].baseline_needed)
        # 观察消息不会改动回复偏好（create() 现默认在线，断言即“未被改写”）。
        self.assertTrue(self.registry.get(self.sid)["auto_reply_enabled"])
        self.assert_no_attempt()
        self.observe_same_frame(raw)
        self.assert_no_attempt()  # A marker already present when pinning is historical.

    def test_tail_recovery_requires_explicit_pin_and_baselines_the_existing_marker(self):
        hidden, _ = self.read("hidden")
        self.pin(hidden)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assert_no_attempt()
        recovered, current = self.read("matching")
        self.assertTrue(current["at_latest"])
        self.controller.tick()
        self.assertEqual(self.transport.pending, [])  # Recovery alone cannot arm/read again.
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.pin(recovered)
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertFalse(self.controller.core._states[self.sid].baseline_needed)
        self.assert_no_attempt()
        self.observe_same_frame(recovered)
        self.assert_no_attempt()


if __name__ == "__main__":
    unittest.main()
