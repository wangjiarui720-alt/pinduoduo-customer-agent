"""Explicit CDP bundle wiring only, no browser/profile construction or model."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_debugging import OwnedDebuggingConfig
from ui.native_reception import NativeReceptionUI
from ui.reception_store_cdp_factory import create_cdp_store_reception_bundle
from ui.reception_store_cdp_transport import OwnedStoreCdpTransportManager
from ui.reception_store_production import StoreProductionNativeAutoReplyController


class StoreCdpFactoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["cdp-factory-fixtures"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        record = self.registry.create("douyin", "Synthetic")
        self.sid = record["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin", "shop_id": "official-shop", "user_id": "official-operator"})
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True, ai_enabled=True)
        self.config = OwnedDebuggingConfig(23456, "http://127.0.0.1:23456")
        self.ui = None

    def tearDown(self):
        if self.ui is not None:
            self.assertTrue(self.ui.dispose())
            self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_actual_native_host_explicit_bundle_starts_paused_despite_saved_preferences(self):
        self.ui = NativeReceptionUI(registry=self.registry, import_legacy=False, enable_identity_probe=False,
            store_runtime_factory=lambda host: create_cdp_store_reception_bundle(host, self.config))
        source, runtime, controller = self.ui.store_source, self.ui.store_runtime, self.ui.auto_controller
        self.assertIs(type(source), OwnedStoreCdpTransportManager)
        self.assertIs(type(controller), StoreProductionNativeAutoReplyController)
        self.assertIs(runtime.source, source)
        self.assertIs(runtime.controller, controller)
        self.assertIs(runtime.scheduler, controller.scheduler)
        self.assertIs(source.controller, controller)
        self.assertIs(runtime.focus_adapter, self.ui.store_focus)
        self.assertFalse(controller.is_enabled(self.sid))
        self.assertFalse(runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.ui.browsers, {})
        self.assertEqual(source._transports, {})
        self.assertIsNone(source.capability(self.sid))
        self.assertTrue(source.timer.isActive())  # Read-only preflight, not reply arm.

    def test_factory_failure_restores_only_its_own_browser_hook(self):
        host = QWidget()
        host.browsers, host.browser_factory = {}, None
        with patch("ui.reception_store_production.StoreProductionNativeAutoReplyController", side_effect=ValueError("synthetic")):
            self.assertRaises(ValueError, create_cdp_store_reception_bundle, host, self.config)
        self.assertIsNone(host.browser_factory)
        host.deleteLater()

    def test_normal_product_factory_is_not_replaced(self):
        from ui import reception_store_factory
        self.assertNotEqual(reception_store_factory.create_store_reception_bundle, create_cdp_store_reception_bundle)
        self.ui = NativeReceptionUI(registry=self.registry, import_legacy=False, enable_identity_probe=False,
                                    enable_auto_reply=False)
        self.assertIsNone(self.ui.browser_factory)
        self.assertIsNone(self.ui.store_source)

    def test_explicit_post_login_option_reaches_manager_without_starting_or_arming(self):
        self.ui = NativeReceptionUI(registry=self.registry, import_legacy=False, enable_identity_probe=False,
            store_runtime_factory=lambda host: create_cdp_store_reception_bundle(host, self.config, preload_transport=False))
        from ui.platform_browser import PlatformBrowser
        self.assertIs(self.ui.store_source.preload_transport, False)
        self.assertIs(self.ui.store_source._browser_class, PlatformBrowser)
        self.assertEqual(self.ui.store_source._transports, {})
        self.assertFalse(self.ui.auto_controller.is_enabled(self.sid))
        self.assertFalse(self.ui.store_runtime.metadata(self.sid)["enabled"])

    def test_factory_rejects_non_boolean_attachment_mode_without_installing_hook(self):
        host = QWidget()
        host.browsers, host.browser_factory = {}, None
        for value in (None, 0, 1, "false"):
            with self.assertRaisesRegex(ValueError, "owned_cdp_preload_flag_must_be_bool"):
                create_cdp_store_reception_bundle(host, self.config, preload_transport=value)
            self.assertIsNone(host.browser_factory)
        host.deleteLater()
