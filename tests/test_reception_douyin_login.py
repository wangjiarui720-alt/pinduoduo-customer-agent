import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.reception_douyin_login import DouyinShopLabelController


URL = "https://im.jinritemai.com/pc_seller_v2/main/workspace"


class FakeProfile:
    def __init__(self, path):
        self.path = path

    def persistentStoragePath(self):
        return self.path


class FakePage:
    def __init__(self, profile):
        self.profile_object = profile
        self.current_url = URL
        self.calls = []
        self.callbacks = []

    def profile(self):
        return self.profile_object

    def url(self):
        return SimpleNamespace(toString=lambda: self.current_url)

    def runJavaScript(self, script, callback=None):
        arguments = script.rsplit(")(", 1)[1][:-1]
        cfg, end = json.JSONDecoder().raw_decode(arguments)
        action = json.loads(arguments[end + 1:])
        self.calls.append((action, cfg))
        if callback is not None:
            self.callbacks.append((action, cfg, callback))

    def reply(self, status, reason, *, action=None, **fields):
        index = next(i for i, (kind, _, _) in enumerate(self.callbacks) if action is None or kind == action)
        kind, cfg, callback = self.callbacks.pop(index)
        value = {"schema_version": 1, "nonce": cfg["nonce"], "document_epoch": "123",
                 "status": status, "reason": reason, **fields}
        callback(value)
        return value


class DouyinShopLabelControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.registry = EmbeddedSessionRegistry(root / "sessions.json", profile_root=root / "profiles")
        self.session = self.registry.create("douyin")
        self.sid = self.session["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "shop-A", "user_id": "operator-A"})
        self.host = QWidget()
        self.host.registry = self.registry
        self.host._disposed = False
        self.host._host_lock_failed = False
        self.host._deleting_sessions = set()
        self.host._identity_epochs = {self.sid: 1}
        self.host.account_states = {self.sid: "verified"}
        self.host.page_states = {self.sid: ("ready", "")}
        profile = FakeProfile(self.session["profile_dir"])
        self.page = FakePage(profile)
        self.browser = SimpleNamespace(_disposed=False, session=copy.deepcopy(self.registry.get(self.sid)),
            profile=profile, current_route_kind="chat_url", view=SimpleNamespace(page=lambda: self.page))
        self.host.browsers = {self.sid: self.browser}
        self.refreshes = []
        self.host.refresh_sessions = lambda: self.refreshes.append(True)
        self.now = [100.0]
        self.controller = DouyinShopLabelController(self.host, poll_ms=10,
            timeout_ms=1000, clock=lambda: self.now[0])
        self.completed, self.failed = [], []
        self.controller.completed.connect(lambda sid, label: self.completed.append((sid, label)))
        self.controller.failed.connect(lambda sid, reason: self.failed.append((sid, reason)))

    def tearDown(self):
        self.controller.dispose()
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def start(self):
        self.assertTrue(self.controller.authorize(self.sid))
        self.assertTrue(self.controller.probe(self.sid, self.browser))

    def started(self):
        self.page.reply("STARTED", "DY_LABEL_REQUEST_STARTED", action="start")
        self.controller._poll(self.controller._pending[self.sid])

    def success(self, **changes):
        fields = {"success": True, "identity_verified": True, "platform": "douyin",
            "session_id": self.sid, "shop_id": "shop-A", "user_id": "operator-A",
            "shop_name": "官方服饰店", "identity_source": "douyin_currentuser_v1"}
        fields.update(changes)
        return self.page.reply("READY", "DY_LABEL_OFFICIAL_VERIFIED", action="read", **fields)

    def test_authorization_and_current_identity_are_required_before_any_request(self):
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls, [])
        self.host.account_states[self.sid] = "unverified"
        self.assertTrue(self.controller.authorize(self.sid))
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls, [])

    def test_success_only_renames_default_and_stops_timer_without_changing_identity_or_policy(self):
        before = self.registry.get(self.sid)
        self.start()
        item = self.controller._pending[self.sid]
        self.assertTrue(item.timer.isActive())
        self.started()
        self.success()
        expected = {**before, "display_name": "官方服饰店"}
        actual = self.registry.get(self.sid)
        for key in ("display_name", "shop_id", "user_id", "identity_verified", "legacy_account",
                    "auto_reply_enabled", "ai_enabled", "profile_dir", "cache_dir"):
            self.assertEqual(actual[key], expected[key])
        self.assertEqual(self.browser.session["display_name"], "官方服饰店")
        self.assertEqual(self.completed, [(self.sid, "官方服饰店")])
        self.assertEqual(self.failed, [])
        self.assertNotIn(self.sid, self.controller._pending)
        self.assertEqual(self.page.calls[-1][0], "cancel")
        self.assertFalse(self.controller.authorize(self.sid))
        self.assertEqual(len(self.refreshes), 1)

    def test_manual_remark_before_start_never_requests(self):
        self.registry.rename(self.sid, "我的人工备注")
        self.assertFalse(self.controller.authorize(self.sid))
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls, [])

    def test_manual_remark_while_request_is_pending_is_preserved(self):
        self.start()
        self.started()
        self.registry.rename(self.sid, "处理中人工备注")
        self.success()
        self.assertEqual(self.registry.get(self.sid)["display_name"], "处理中人工备注")
        self.assertEqual(self.completed, [])

    def test_cancelled_late_success_cannot_rename_or_finish_a_new_page_request(self):
        self.start()
        self.started()
        self.controller.cancel(self.sid)
        self.host._identity_epochs[self.sid] += 1
        self.assertTrue(self.controller.authorize(self.sid))
        self.assertTrue(self.controller.probe(self.sid, self.browser))
        new_item = self.controller._pending[self.sid]
        self.success()
        self.assertIs(self.controller._pending[self.sid], new_item)
        self.assertEqual(self.completed, [])
        self.assertEqual(self.registry.get(self.sid)["display_name"], self.session["display_name"])

    def test_changed_profile_page_epoch_or_binding_rejects_the_old_result(self):
        for change in ("profile", "page", "epoch", "browser", "url", "deleting"):
            with self.subTest(change=change):
                self.start()
                self.started()
                original = (self.browser.profile, self.browser.view, self.page.current_url,
                            self.host._identity_epochs[self.sid])
                if change == "profile":
                    self.browser.profile = FakeProfile(self.session["profile_dir"])
                elif change == "page":
                    self.browser.view = SimpleNamespace(page=lambda: FakePage(self.browser.profile))
                elif change == "epoch":
                    self.host._identity_epochs[self.sid] += 1
                elif change == "browser":
                    self.host.browsers[self.sid] = copy.copy(self.browser)
                elif change == "url":
                    self.page.current_url = "https://im.jinritemai.com/login"
                else:
                    self.host._deleting_sessions.add(self.sid)
                self.success()
                self.assertEqual(self.completed, [])
                self.assertEqual(self.registry.get(self.sid)["display_name"], self.session["display_name"])
                self.browser.profile, self.browser.view, self.page.current_url, epoch = original
                self.host._identity_epochs[self.sid] = epoch + 1
                self.host.browsers[self.sid] = self.browser
                self.host._deleting_sessions.clear()

    def test_cross_account_or_unknown_source_success_cannot_supply_a_name(self):
        for changes in ({"shop_id": "other-shop"}, {"user_id": "other-user"},
                        {"identity_source": "page_nickname"}, {"session_id": "b" * 32}):
            with self.subTest(field=tuple(changes)):
                self.start()
                self.started()
                self.success(**changes)
                self.assertEqual(self.failed[-1], (self.sid, "DY_LABEL_PROTOCOL_INVALID"))
                self.assertEqual(self.completed, [])
                self.host._identity_epochs[self.sid] += 1

    def test_missing_callback_still_expires_and_cleans_up_once(self):
        self.start()
        item = self.controller._pending[self.sid]
        self.now[0] += 1.001
        self.controller._poll(item)
        self.assertEqual(self.failed, [(self.sid, "DY_LABEL_REQUEST_TIMEOUT")])
        self.assertNotIn(self.sid, self.controller._pending)
        self.assertEqual(self.page.calls[-1][0], "cancel")
        self.page.reply("STARTED", "DY_LABEL_REQUEST_STARTED", action="start")
        self.assertEqual(len(self.failed), 1)

    def test_same_failed_page_is_not_requested_repeatedly_by_identity_polling(self):
        self.start()
        self.page.reply("BLOCKED", "DY_LABEL_REQUEST_FAILED", action="start")
        self.assertTrue(self.controller.authorize(self.sid))
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual([action for action, _ in self.page.calls].count("start"), 1)
        self.assertEqual(self.completed, [])

    def test_unknown_failure_details_are_never_forwarded(self):
        self.start()
        self.page.reply("BLOCKED", "PRIVATE_COOKIE_ERROR", action="start", cookies="PRIVATE_COOKIE")
        self.assertEqual(self.failed, [(self.sid, "DY_LABEL_PROTOCOL_INVALID")])
        self.assertNotIn("PRIVATE", str(self.failed))

    def test_dispose_revokes_all_tickets_and_ignores_late_results(self):
        self.start()
        self.started()
        self.assertTrue(self.controller.dispose())
        self.success()
        self.assertEqual(self.completed, [])
        self.assertFalse(self.controller.authorize(self.sid))
        self.assertEqual(self.controller._pending, {})

    def test_best_effort_refresh_failure_cannot_revoke_identity_or_reception(self):
        self.host.refresh_sessions = lambda: (_ for _ in ()).throw(RuntimeError("refresh-error"))
        self.start()
        self.started()
        self.success()
        self.assertEqual(self.completed, [(self.sid, "官方服饰店")])
        self.assertEqual(self.host.account_states[self.sid], "verified")
        self.assertEqual(self.failed, [])


if __name__ == "__main__":
    unittest.main()
