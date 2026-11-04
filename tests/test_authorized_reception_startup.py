"""Local authorization/arming tests; no QApplication, profile, model or send."""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from scripts import run_authorized_reception as launcher


class FakeProductionController:
    def __init__(self):
        self._disposed = False
        self.enabled = False
        self.calls = []
        self.status_changed = FakeSignal()

    def is_enabled(self, _sid):
        return self.enabled

    def capability(self, _sid):
        return {"mode": "send", "can_send": True}

    def set_enabled(self, sid, enabled):
        self.calls.append(enabled)
        self.enabled = enabled
        self.status_changed.emit(sid, "ARMED" if enabled else "PAUSED", "PRIVATE_UNUSED_TEXT")


class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in self.slots:
            slot(*args)


class FakeTimer:
    def __init__(self, _parent):
        self.timeout, self.running = FakeSignal(), False

    def setInterval(self, _value):
        pass

    def start(self):
        self.running = True

    def stop(self):
        self.running = False


class AuthorizedReceptionStartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now, self.monotonic = 1792600000.0, 0.0
        self.manifest = self.root / "manifest.json"
        self.authorization = self.root / "approval.json"
        files = {}
        for name in launcher.REQUIRED_MANIFEST_FILES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"SYNTHETIC_REVIEWED_SOURCE\n")
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.manifest.write_text(json.dumps({"schema_version": 1, "files": files}), encoding="utf-8")
        self.payload = {"schema_version": 1, "scope": launcher.AUTH_SCOPE, "platform": "douyin",
            "authorization_id": str(uuid.uuid4()), "authorization_ref": "SYNTHETIC_HUMAN_APPROVAL_REFERENCE",
            "session_uuid": str(uuid.uuid4()), "shop_id": "synthetic-official-shop",
            "operator_id": "synthetic-official-operator", "manifest_sha256": self.sha(self.manifest),
            "issued_at": self.utc(self.now - 10), "expires_at": self.utc(self.now + 600)}
        self.write_authorization()
        self.grant = self.load()
        self.sid = self.grant.session_uuid
        self.record = {"session_id": self.sid, "platform": "douyin", "identity_verified": True,
            "shop_id": self.grant.shop_id, "user_id": self.grant.operator_id,
            "auto_reply_enabled": True, "ai_enabled": True, "profile_dir": str(self.root / "profile")}
        self.profile = SimpleNamespace(persistentStoragePath=lambda: self.record["profile_dir"])
        self.page = SimpleNamespace(profile=lambda: self.profile)
        self.view = SimpleNamespace(page=lambda: self.page,
            url=lambda: SimpleNamespace(toString=lambda: "https://im.jinritemai.com/pc_seller_v2/main/workspace"))
        self.browser = SimpleNamespace(_disposed=False, profile=self.profile, _page=self.page, view=self.view,
            session={"session_id": self.sid, "platform": "douyin"}, current_route_kind="chat_url")
        self.controller = FakeProductionController()
        self.host = SimpleNamespace(_disposed=False, _host_lock_failed=False,
            _host_lock=SimpleNamespace(isLocked=lambda: True), registry=SimpleNamespace(get=lambda _sid: copy.deepcopy(self.record)),
            auto_controller=self.controller, current_session_id=self.sid, browsers={self.sid: self.browser},
            page_states={self.sid: ("ready", "PRIVATE_ERROR_BODY")}, account_states={self.sid: "verified"},
            _identity_epochs={self.sid: 1})

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def utc(timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")

    def write_authorization(self):
        self.authorization.write_text(json.dumps(self.payload), encoding="utf-8")

    def load(self):
        return launcher.load_authorization(self.authorization, self.manifest, project_root=self.root, now=self.now)

    def coordinator(self, **options):
        return launcher.AuthorizedArmOnce(self.host, self.grant, FakeProductionController,
            clock=lambda: self.monotonic, wall_clock=lambda: self.now, **options)

    def test_fresh_exact_authorization_is_readonly_and_repr_hides_private_fields(self):
        self.assertEqual(self.grant.scope, launcher.AUTH_SCOPE)
        self.assertFalse(self.grant.used_path.parent.exists())
        shown = repr(self.grant)
        for private in (self.sid, self.grant.shop_id, self.grant.operator_id, self.grant.authorization_ref,
                        str(self.authorization), self.grant.manifest_sha256):
            self.assertNotIn(private, shown)

    def test_old_qa_scope_invalid_schema_duplicate_and_missing_reference_are_refused(self):
        variants = [{"scope": "single_test_message"}, {"schema_version": True}, {"platform": "pinduoduo"},
            {"session_uuid": "not-a-uuid"}, {"authorization_ref": " "}, {"permit_id": str(uuid.uuid4())}]
        for values in variants:
            with self.subTest(values=list(values)):
                value = dict(self.payload, **values)
                self.authorization.write_text(json.dumps(value), encoding="utf-8")
                with self.assertRaises(launcher.AuthorizationError):
                    self.load()
        self.authorization.write_text('{"scope":"PRIVATE_VALUE","scope":"PRIVATE_VALUE_2"}', encoding="utf-8")
        with self.assertRaisesRegex(launcher.AuthorizationError, "^JSON_DUPLICATE_KEY$"):
            self.load()
        self.assertFalse(self.grant.used_path.exists())

    def test_expired_future_overlong_or_non_utc_authorizations_are_refused(self):
        for issued, expires in [(self.now-901, self.now+1), (self.now+1, self.now+600),
                                (self.now-10, self.now), (self.now-1, self.now+900)]:
            self.payload.update(issued_at=self.utc(issued), expires_at=self.utc(expires))
            self.write_authorization()
            with self.assertRaisesRegex(launcher.AuthorizationError, "AUTH_EXPIRED_OR_FUTURE"):
                self.load()
        self.payload["issued_at"] = "2026-10-22T08:00:00+08:00"
        self.write_authorization()
        with self.assertRaisesRegex(launcher.AuthorizationError, "AUTH_TIME_INVALID"):
            self.load()

    def test_manifest_bytes_coverage_source_hash_and_path_are_all_enforced(self):
        original = self.manifest.read_bytes()
        self.manifest.write_bytes(original + b" ")
        with self.assertRaisesRegex(launcher.AuthorizationError, "MANIFEST_HASH_MISMATCH"):
            self.load()
        self.manifest.write_bytes(original)
        (self.root / "core/reception_douyin_sdk_send.js").write_bytes(b"UNREVIEWED_SOURCE")
        with self.assertRaisesRegex(launcher.AuthorizationError, "MANIFEST_FILE_MISMATCH"):
            self.load()
        for files in ({"app.py": "0"*64}, {**json.loads(original)["files"], "../outside.py": "0"*64}):
            self.manifest.write_text(json.dumps({"schema_version": 1, "files": files}), encoding="utf-8")
            self.payload["manifest_sha256"] = self.sha(self.manifest)
            self.write_authorization()
            with self.assertRaises(launcher.AuthorizationError):
                self.load()

    def test_exclusive_durable_consumption_cannot_be_reused_even_after_auth_copy(self):
        with patch.object(launcher.os, "fsync", wraps=launcher.os.fsync) as fsync:
            launcher.consume_authorization(self.grant, now=self.now)
        fsync.assert_called_once()
        raw = self.grant.used_path.read_text("utf-8")
        self.assertEqual(json.loads(raw), {"schema_version": 1, "consumed": True})
        self.assertNotIn(self.sid, raw)
        copy_path = self.root / "copied-approval.json"
        copy_path.write_bytes(self.authorization.read_bytes())
        with self.assertRaisesRegex(launcher.AuthorizationError, "AUTH_ALREADY_CONSUMED"):
            launcher.load_authorization(copy_path, self.manifest, project_root=self.root, now=self.now)

    def test_consumption_fsync_failure_retains_blocking_file_and_never_arms(self):
        coordinator = self.coordinator()
        with patch.object(launcher.os, "fsync", side_effect=OSError("PRIVATE_FAILURE")):
            self.assertEqual(coordinator.tick(), "AUTH_CONSUMPTION_FAILED")
        self.assertTrue(self.grant.used_path.exists())
        self.assertEqual(coordinator.tick(), "AUTH_CONSUMPTION_FAILED")
        self.assertEqual(self.controller.calls, [])
        with self.assertRaisesRegex(launcher.AuthorizationError, "AUTH_ALREADY_CONSUMED"):
            self.load()

    def test_production_guard_requires_exact_binding_preferences_account_and_held_page(self):
        self.assertTrue(launcher.arm_guard(self.host, self.grant, FakeProductionController).ready)
        for key, value in [("identity_verified", False), ("shop_id", "other-official-shop"),
                           ("user_id", "other-operator"), ("auto_reply_enabled", False), ("ai_enabled", 1)]:
            old = self.record[key]
            self.record[key] = value
            self.assertFalse(launcher.arm_guard(self.host, self.grant, FakeProductionController).ready, key)
            self.record[key] = old
        self.host.page_states[self.sid] = ("loading", "")
        self.assertFalse(launcher.arm_guard(self.host, self.grant, FakeProductionController).ready)
        self.host.page_states[self.sid] = ("ready", "")
        self.host.account_states[self.sid] = "unverified"
        self.assertFalse(launcher.arm_guard(self.host, self.grant, FakeProductionController).ready)
        self.host.account_states[self.sid] = "verified"
        self.page.profile = lambda: object()
        self.assertEqual(launcher.arm_guard(self.host, self.grant, FakeProductionController).reason, "PAGE_NOT_OWNED")
        self.assertFalse(self.grant.used_path.exists())

    def test_controller_subclass_qa_style_and_foreign_routes_cannot_arm(self):
        class QaStyleController(FakeProductionController):
            pass
        self.host.auto_controller = QaStyleController()
        self.assertEqual(launcher.arm_guard(self.host, self.grant, FakeProductionController).reason,
                         "PRODUCTION_CONTROLLER_REQUIRED")
        self.host.auto_controller = self.controller
        for url in ("https://evil.invalid/pc_seller_v2/main/workspace",
                    "https://im.jinritemai.com/login", "http://im.jinritemai.com/pc_seller_v2/main/workspace"):
            self.view.url = lambda: SimpleNamespace(toString=lambda: url)
            self.assertEqual(launcher.arm_guard(self.host, self.grant, FakeProductionController).reason,
                             "OFFICIAL_CHAT_REQUIRED")

    def test_only_ready_target_arms_once_and_consumes_before_enabling_without_policy_write(self):
        original = copy.deepcopy(self.record)
        self.host.current_session_id = "another-store"
        coordinator = self.coordinator()
        self.assertEqual(coordinator.tick(), "TARGET_NOT_SELECTED")
        self.assertFalse(self.grant.used_path.exists())
        self.host.current_session_id = self.sid
        old_enable = self.controller.set_enabled
        def checked_enable(sid, enabled):
            self.assertTrue(self.grant.used_path.exists())
            return old_enable(sid, enabled)
        self.controller.set_enabled = checked_enable
        self.assertEqual(coordinator.tick(), "ARMED_ONCE")
        self.assertTrue(coordinator.finished)
        self.controller.set_enabled(self.sid, False)
        for _ in range(3):
            coordinator.tick()
        self.assertEqual(self.controller.calls, [True, False])
        self.assertEqual(self.record, original)

    def test_timeout_and_explicit_pause_before_readiness_never_consume_or_rearm(self):
        self.host.page_states[self.sid] = ("loading", "")
        coordinator = self.coordinator()
        self.assertEqual(coordinator.tick(), "PAGE_OR_ACCOUNT_NOT_READY")
        self.monotonic = 120
        self.assertEqual(coordinator.tick(), "STARTUP_TIMEOUT")
        self.host.page_states[self.sid] = ("ready", "")
        coordinator.tick()
        self.assertEqual(self.controller.calls, [])
        self.assertFalse(self.grant.used_path.exists())
        paused = self.coordinator()
        paused.stop()
        self.assertEqual(paused.tick(), "STARTUP_CANCELLED")
        self.assertFalse(self.grant.used_path.exists())

    def test_page_epoch_policy_pause_and_deadline_changes_during_consumption_never_arm(self):
        changes = [lambda c: self.host._identity_epochs.update({self.sid: 2}),
                   lambda c: self.record.update(identity_verified=False),
                   lambda c: self.record.update(ai_enabled=False), lambda c: c.stop(),
                   lambda c: setattr(self, "monotonic", 121)]
        for change in changes:
            self.host._identity_epochs[self.sid] = 1
            self.record.update(identity_verified=True, ai_enabled=True)
            self.monotonic = 0
            holder = {}
            def consume(_grant, *, now):
                change(holder["coordinator"])
            coordinator = self.coordinator(consumer=consume)
            holder["coordinator"] = coordinator
            self.assertEqual(coordinator.tick(), "CONSUMED_GUARD_CHANGED")
            self.assertEqual(self.controller.calls, [])
            coordinator.tick()
            self.assertTrue(coordinator.attempted)

    def test_source_changes_during_consumption_are_rejected_without_any_enable(self):
        def consume(_grant, *, now):
            (self.root / "app.py").write_bytes(b"CHANGED_DURING_CONSUME")
        coordinator = self.coordinator(consumer=consume)
        self.assertEqual(coordinator.tick(), "MANIFEST_FILE_MISMATCH")
        self.assertEqual(self.controller.calls, [])

    def test_slow_manifest_recheck_cannot_arm_after_authorization_expires(self):
        original_verify = launcher.verify_manifest
        def slow_verify(*args, **kwargs):
            original_verify(*args, **kwargs)
            self.now = self.grant.expires_at
        coordinator = self.coordinator(consumer=lambda _grant, **_kwargs: None)
        with patch.object(launcher, "verify_manifest", side_effect=slow_verify):
            self.assertEqual(coordinator.tick(), "AUTH_EXPIRED_OR_FUTURE")
        self.assertEqual(self.controller.calls, [])
        self.assertTrue(coordinator.finished)
        self.assertTrue(coordinator.attempted)

    def test_authorization_replacement_before_consume_and_synchronous_enable_reentry_never_duplicate(self):
        self.payload["authorization_ref"] = "DIFFERENT_SYNTHETIC_APPROVAL"
        self.write_authorization()
        coordinator = self.coordinator()
        self.assertEqual(coordinator.tick(), "AUTH_CHANGED")
        self.assertFalse(self.grant.used_path.exists())
        self.assertEqual(self.controller.calls, [])
        self.payload["authorization_ref"] = self.grant.authorization_ref
        self.write_authorization()
        coordinator = self.coordinator()
        original_enable = self.controller.set_enabled
        def reentrant_enable(sid, enabled):
            coordinator.tick()
            original_enable(sid, enabled)
        self.controller.set_enabled = reentrant_enable
        self.assertEqual(coordinator.tick(), "ARMED_ONCE")
        self.assertEqual(self.controller.calls, [True])
        self.assertTrue(self.grant.used_path.exists())

    def test_native_injection_preserves_base_construction_and_pause_or_close_retires_wait(self):
        host = self.host
        class Base:
            def __init__(inner, *args, **kwargs):
                inner.__dict__.update(host.__dict__)
                inner.args, inner.kwargs = args, kwargs
            def _restore_auto_controls(inner):
                pass
            def pause_native_auto(inner):
                inner.base_paused = True
            def dispose(inner):
                inner.base_disposed = True
                return True
        injected = launcher.authorized_native_class(Base, self.grant, FakeProductionController, FakeTimer)
        instance = injected("original-parent", enable_cache_observer=True)
        self.assertEqual(instance.args, ("original-parent",))
        self.assertEqual(instance.kwargs, {"enable_cache_observer": True})
        self.assertEqual(self.controller.calls, [])
        self.controller.status_changed.emit(self.sid, "PAUSED", "PRIVATE_TEXT")
        self.assertFalse(instance._authorized_startup_timer.running)
        instance._authorized_startup_tick()
        self.assertEqual(self.controller.calls, [])
        second = injected()
        second.pause_native_auto()
        self.assertTrue(second.base_paused)
        self.assertTrue(second._authorized_startup.cancelled)
        self.assertTrue(second.dispose())
        self.assertTrue(second.base_disposed)
        self.assertFalse(self.grant.used_path.exists())

    def test_main_reuses_real_entry_signature_and_restores_injection_on_exit(self):
        original_type = type("OriginalNative", (), {})
        native = SimpleNamespace(NativeReceptionUI=original_type)
        app = SimpleNamespace(_ensure_single_instance=Mock(return_value=True))
        def run_original():
            self.assertIsNot(native.NativeReceptionUI, original_type)
            self.assertEqual(sys.argv, [str(launcher.PROJECT_ROOT / "app.py")])
            self.assertEqual(Path.cwd(), launcher.PROJECT_ROOT)
            configure.assert_called_once_with()
            raise SystemExit(0)
        app.main = Mock(side_effect=run_original)
        original_argv = sys.argv
        original_cwd = Path.cwd()
        with patch.object(launcher, "load_authorization", return_value=self.grant), \
             patch.object(launcher, "PROJECT_ROOT", self.root), \
             patch("scripts.run_native_reception.configure_environment") as configure, \
             patch.object(launcher.importlib, "import_module", side_effect=lambda name: app if name == "app" else native), \
             patch.dict(sys.modules, {"PyQt6.QtCore": SimpleNamespace(QTimer=FakeTimer),
                 "ui.reception_production": SimpleNamespace(ProductionNativeAutoReplyController=FakeProductionController)}):
            with self.assertRaises(SystemExit) as exit_info:
                launcher.main(["--authorization-file", str(self.authorization), "--manifest", str(self.manifest)])
        self.assertEqual(exit_info.exception.code, 0)
        app._ensure_single_instance.assert_called_once_with()
        app.main.assert_called_once_with()
        self.assertIs(sys.argv, original_argv)
        self.assertEqual(Path.cwd(), original_cwd)
        self.assertIs(native.NativeReceptionUI, original_type)
        self.assertFalse(self.grant.used_path.exists())

    def test_invalid_or_duplicate_startup_never_invokes_application_main(self):
        app = SimpleNamespace(_ensure_single_instance=Mock(return_value=False), main=Mock())
        with patch.object(launcher, "load_authorization", side_effect=launcher.AuthorizationError("AUTH_ALREADY_CONSUMED")), \
             patch.object(launcher.importlib, "import_module") as imports, patch.object(sys, "stderr"):
            self.assertEqual(launcher.main(["--authorization-file", "unused", "--manifest", "unused"]), 2)
        imports.assert_not_called()
        with patch.object(launcher, "load_authorization", return_value=self.grant), \
             patch("scripts.run_native_reception.configure_environment"), \
             patch.object(launcher.importlib, "import_module", return_value=app) as imports, patch.object(sys, "stderr"):
            self.assertEqual(launcher.main(["--authorization-file", "unused", "--manifest", "unused"]), 3)
        imports.assert_called_once_with("app")
        app.main.assert_not_called()
        self.assertFalse(self.grant.used_path.exists())


if __name__ == "__main__":
    unittest.main()
