"""Explicit bundle construction and shutdown, no browser/model or live account."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_debugging import OwnedDebuggingConfig
from ui.native_reception import NativeReceptionUI
from ui.reception_store_binary_factory import create_binary_store_reception_bundle
from ui.reception_store_binary_transport import OwnedStoreBinaryTransportManager
from ui.reception_store_production import StoreProductionNativeAutoReplyController
# Keep constructor-failure mocks from becoming a module's cached class identity.
from ui.reception_store_focus import OwnedStoreFocusAdapter


class FakeDecoder(QObject):
    failure = pyqtSignal(str)
    capacity_changed = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self, parent=None, *_):
        super().__init__(parent)
        self.jobs = []
        self.closed = self.is_finished = self.delay = False
        self.capacity_available = 4

    def submit(self, frame, scope, *, guard, on_result, on_expired=None):
        if self.closed or self.capacity_available < 1 or guard() is not True: return False
        self.jobs.append((frame, scope, guard, on_result))
        self.capacity_available -= 1
        return True

    def complete(self, candidate):
        frame, scope, guard, callback = self.jobs.pop(0)
        self.capacity_available += 1
        if guard() is True: callback(frame, scope, candidate)
        self.capacity_changed.emit()

    def metadata(self):
        return {"closed": self.closed, "worker_ready": not self.closed, "counts": {"failures": 0}}

    def dispose(self):
        self.closed = True
        self.jobs.clear()
        self.capacity_available = 0
        if not self.delay: self.finish()
        return self.is_finished

    def finish(self):
        if not self.is_finished:
            self.is_finished = True
            self.finished.emit()


class BinaryFactoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["binary-bundle-fixtures"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.sid = self.registry.create("douyin", "Synthetic")["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-shop", "user_id": "official-operator"})
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True, ai_enabled=True)
        self.config = OwnedDebuggingConfig(23456, "http://127.0.0.1:23456")
        self.ui = None

    def tearDown(self):
        if self.ui is not None:
            self.assertTrue(self.ui.dispose())
            self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def build(self):
        with patch("ui.reception_binary_decoder.OwnedBinaryCandidateDecoder", FakeDecoder):
            self.ui = NativeReceptionUI(registry=self.registry, import_legacy=False, enable_identity_probe=False,
                store_runtime_factory=lambda host: create_binary_store_reception_bundle(host, self.config,
                    node_executable="EXPLICIT_TEST_NODE"))

    def test_actual_host_reuses_one_original_controller_scheduler_and_starts_off(self):
        self.build()
        source = self.ui.store_source
        self.assertIs(type(source), OwnedStoreBinaryTransportManager)
        self.assertIs(type(self.ui.auto_controller), StoreProductionNativeAutoReplyController)
        self.assertIs(self.ui.store_runtime.source, source)
        self.assertIs(source.controller, self.ui.auto_controller)
        self.assertIs(self.ui.store_runtime.scheduler, self.ui.auto_controller.scheduler)
        self.assertFalse(self.ui.store_runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.ui.auto_controller.is_enabled(self.sid))
        self.assertFalse(source.preload_transport)
        self.assertEqual(self.ui.browsers, {})
        self.assertEqual(source._transports, {})

    def test_host_does_not_release_resources_before_decoder_process_ack(self):
        self.build()
        decoder = self.ui.store_source._binary_decoder
        decoder.delay = True
        self.assertFalse(self.ui.dispose())
        self.assertFalse(self.ui._resources_disposed)
        self.assertFalse(decoder.is_finished)
        decoder.finish()
        self.assertTrue(self.ui.dispose())
        self.assertTrue(self.ui._resources_disposed)

    def test_failed_controller_construction_removes_browser_hook_and_closes_decoder(self):
        host = QWidget()
        host.browsers, host.browser_factory = {}, None
        decoder = FakeDecoder(host)
        with patch("ui.reception_binary_decoder.OwnedBinaryCandidateDecoder", return_value=decoder), patch(
                "ui.reception_store_production.StoreProductionNativeAutoReplyController", side_effect=ValueError("synthetic")):
            with self.assertRaises(ValueError):
                create_binary_store_reception_bundle(host, self.config, node_executable="EXPLICIT_TEST_NODE")
        self.assertIsNone(host.browser_factory)
        self.assertTrue(decoder.is_finished)
        host.deleteLater()

    def test_bad_flags_configuration_or_used_host_do_not_start_node(self):
        host = QWidget()
        host.browsers, host.browser_factory = {}, None
        with patch("ui.reception_binary_decoder.OwnedBinaryCandidateDecoder") as create:
            for flag in (None, 0, 1, "false"):
                with self.assertRaises(ValueError):
                    create_binary_store_reception_bundle(host, self.config, node_executable="unused", preload_transport=flag)
            with self.assertRaises(ValueError):
                create_binary_store_reception_bundle(host, None, node_executable="unused")
            host.browsers["foreign"] = object()
            with self.assertRaises(ValueError):
                create_binary_store_reception_bundle(host, self.config, node_executable="unused")
            create.assert_not_called()
        host.deleteLater()


if __name__ == "__main__": unittest.main()
