"""Dual bundle owns one pipeline, starts off and waits for real cleanup ACK."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QWidget
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_debugging import OwnedDebuggingConfig
from tests.test_reception_store_binary_factory import FakeDecoder
from ui.native_reception import NativeReceptionUI
from ui.reception_store_dual_factory import create_dual_store_reception_bundle
from ui.reception_store_dual_transport import OwnedStoreDualTransportManager
from ui.reception_store_composite_source import CompositeStoreReceptionSource
from ui.reception_store_production import StoreProductionNativeAutoReplyController
# Load strict class-identity dependencies before failure tests patch constructors.
from ui.reception_store_focus import OwnedStoreFocusAdapter


class DualFactoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["dual-bundle-fixtures"])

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
                store_runtime_factory=lambda host: create_dual_store_reception_bundle(host, self.config,
                    node_executable="EXPLICIT_TEST_NODE"))

    def test_one_dual_source_original_controller_scheduler_and_default_off(self):
        self.build()
        composite = self.ui.store_source
        # The bundle now exposes a platform-routing facade; the underlying douyin
        # dual transport manager is unchanged.
        self.assertIs(type(composite), CompositeStoreReceptionSource)
        source = composite.dual
        self.assertIs(type(source), OwnedStoreDualTransportManager)
        self.assertIs(type(self.ui.auto_controller), StoreProductionNativeAutoReplyController)
        self.assertIs(self.ui.store_runtime.source, composite)
        self.assertIs(source.controller, self.ui.auto_controller)
        self.assertIs(self.ui.store_runtime.scheduler, self.ui.auto_controller.scheduler)
        self.assertEqual(self.ui.store_runtime.pending_scanner.read_timeout, 30.0)
        self.assertFalse(self.ui.store_runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.ui.auto_controller.is_enabled(self.sid))
        self.assertFalse(source.preload_transport)
        self.assertEqual(self.ui.browsers, {})
        self.assertEqual(source._transports, {})

    def test_composite_routes_supported_platforms_to_native_and_unclassified_to_dual(self):
        self.build()
        composite = self.ui.store_source
        # Both supported platforms ride the embedded-page native reader: Douyin's
        # CDP Network cannot read Feige WS frames, so it subscribes to the page's
        # own _message$ Subject instead of the dual transport.
        self.assertIs(composite._pick(self.sid), composite.native)
        pdd_sid = self.registry.create("pinduoduo", "Pdd store")["session_id"]
        self.registry.bind_verified_identity(pdd_sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "348438542", "user_id": "185083077"})
        self.assertIs(composite._pick(pdd_sid), composite.native)
        # Any unclassified record stays on the dual transport path.
        self.assertIs(composite._pick("not-a-registered-session"), composite.dual)
        # Reporter's owned_debugging_port derives from the dual config.
        self.assertIs(composite.config, self.config)

    def test_host_waits_for_the_shared_decoder_exit(self):
        self.build()
        decoder = self.ui.store_source.dual._binary_decoder
        decoder.delay = True
        self.assertFalse(self.ui.dispose())
        self.assertFalse(self.ui._resources_disposed)
        decoder.finish()
        self.assertTrue(self.ui.dispose())
        self.assertTrue(self.ui._resources_disposed)

    def test_failed_construction_releases_browser_hook_and_decoder(self):
        host = QWidget()
        host.browsers, host.browser_factory = {}, None
        decoder = FakeDecoder(host)
        with patch("ui.reception_binary_decoder.OwnedBinaryCandidateDecoder", return_value=decoder), patch(
                "ui.reception_store_production.StoreProductionNativeAutoReplyController", side_effect=ValueError("synthetic")):
            with self.assertRaises(ValueError):
                create_dual_store_reception_bundle(host, self.config, node_executable="EXPLICIT_TEST_NODE")
        self.assertIsNone(host.browser_factory)
        self.assertTrue(decoder.is_finished)
        host.deleteLater()

    def test_invalid_host_or_flags_fail_before_creating_decoder(self):
        host = QWidget()
        host.browsers, host.browser_factory = {}, None
        with patch("ui.reception_binary_decoder.OwnedBinaryCandidateDecoder") as create:
            for flag in (None, 0, 1, "false"):
                with self.assertRaises(ValueError):
                    create_dual_store_reception_bundle(host, self.config, node_executable="unused", preload_transport=flag)
            with self.assertRaises(ValueError):
                create_dual_store_reception_bundle(host, None, node_executable="unused")
            host.browsers["foreign"] = object()
            with self.assertRaises(ValueError):
                create_dual_store_reception_bundle(host, self.config, node_executable="unused")
            create.assert_not_called()
        host.deleteLater()
