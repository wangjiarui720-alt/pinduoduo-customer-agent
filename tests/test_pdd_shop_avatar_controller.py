"""Avatar lookup uses fake sessions/pages and never accesses platform accounts."""
import copy
import gc
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QWidget
from PyQt6.QtCore import QCoreApplication, QElapsedTimer, QEvent
from PyQt6.QtTest import QTest

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.pdd_shop_avatar import PddShopAvatarController, normalize_pdd_logo_url, valid_pdd_logo_url

URL = "https://mms.pinduoduo.com/chat-merchant/index.html"
LOGO = "https://cdn.pddpic.com/a/logo.png?key=opaque"


class FakeProfile:
    def __init__(self, path): self.path = path
    def persistentStoragePath(self): return self.path


class FakeBrowser(SimpleNamespace):
    pass


class FakePage:
    def __init__(self, profile):
        self.profile_object, self.current_url, self.callbacks, self.calls = profile, URL, [], []
    def profile(self): return self.profile_object
    def url(self): return SimpleNamespace(toString=lambda: self.current_url)
    def runJavaScript(self, script, callback=None):
        args = script.rsplit(")(", 1)[1][:-1]
        cfg, end = json.JSONDecoder().raw_decode(args)
        action = json.loads(args[end + 1:])
        self.calls.append(action)
        if callback is not None: self.callbacks.append((cfg, action, callback))
    def reply(self, status, reason, **fields):
        cfg, action, callback = self.callbacks.pop(0)
        callback({"schema_version": 1, "nonce": cfg["nonce"], "document_epoch": "42",
                  "status": status, "reason": reason, **fields})


class PddAvatarControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        registry = EmbeddedSessionRegistry(root / "sessions.json", profile_root=root / "profiles")
        session = registry.create("pinduoduo")
        self.sid = session["session_id"]
        registry.bind_verified_identity(self.sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "shop-A", "user_id": "operator-A"})
        self.host = QWidget()
        self.addCleanup(QCoreApplication.sendPostedEvents, self.host, QEvent.Type.DeferredDelete)
        self.addCleanup(self.host.deleteLater)
        self.host.registry, self.host._disposed, self.host._host_lock_failed = registry, False, False
        self.host._deleting_sessions = set()
        self.host._identity_epochs = {self.sid: 1}
        self.host.account_states = {self.sid: "verified"}
        self.host.page_states = {self.sid: ("ready", "")}
        self.profile = FakeProfile(session["profile_dir"])
        self.page = FakePage(self.profile)
        self.browser = FakeBrowser(_disposed=False, session=copy.deepcopy(registry.get(self.sid)),
            profile=self.profile, current_route_kind="chat_url",
            view=SimpleNamespace(page=lambda: self.page, url=lambda: self.page.url()))
        self.host.browsers = {self.sid: self.browser}
        self.now = [100.0]
        self.controller = PddShopAvatarController(self.host, poll_ms=10, timeout_ms=1000, clock=lambda: self.now[0])
        self.received = []
        self.controller.completed.connect(lambda *result: self.received.append(result))
        self.addCleanup(self.controller.dispose)

    def begin_read(self):
        self.assertTrue(self.controller.probe(self.sid, self.browser))
        self.page.reply("STARTED", "STARTED")
        self.controller._poll(self.controller._pending[self.sid])

    def send_ready(self, **overrides):
        fields = {"session_id": self.sid, "shop_id": "shop-A", "user_id": "operator-A", "logo_url": LOGO}
        fields.update(overrides)
        self.page.reply("READY", "VERIFIED", **fields)

    def test_early_watchdog_does_not_read_before_start_callback(self):
        self.assertTrue(self.controller.probe(self.sid, self.browser))
        item = self.controller._pending[self.sid]
        self.now[0] = item.deadline - 0.01
        item.timer.stop()
        self.controller._poll(item)
        self.assertTrue(item.timer.isActive())
        self.assertEqual(self.page.calls, ["start"])

        self.now[0] = item.deadline
        self.controller._poll(item)
        self.assertNotIn(self.sid, self.controller._pending)
        self.assertTrue(self.controller._attempted[self.sid]["retryable"])

    def test_early_watchdog_rearms_while_read_is_in_flight(self):
        self.begin_read()
        item = self.controller._pending[self.sid]
        self.now[0] = item.deadline - 0.01
        item.timer.stop()  # A single-shot timer is inactive when its slot runs.
        self.controller._poll(item)
        self.assertTrue(item.timer.isActive())
        self.assertEqual(self.page.calls.count("read"), 1)

        self.now[0] = item.deadline
        self.controller._poll(item)
        self.assertNotIn(self.sid, self.controller._pending)
        self.assertTrue(self.controller._attempted[self.sid]["retryable"])

    def test_verified_result_only_once(self):
        self.begin_read()
        self.send_ready()
        self.assertEqual(self.received, [(self.sid, "shop-A", "operator-A", 1, LOGO)])
        self.assertFalse(self.controller.probe(self.sid, self.browser))

    def test_verified_result_after_previous_production_deadline(self):
        self.controller.timeout_ms = 15_000
        self.begin_read()
        self.now[0] += 12
        self.send_ready()
        self.assertEqual(self.received, [(self.sid, "shop-A", "operator-A", 1, LOGO)])

    def test_mismatched_identity_or_bad_url_is_not_delivered(self):
        self.begin_read()
        self.send_ready(shop_id="another-shop")
        self.assertEqual(self.received, [])
        self.assertNotIn(self.sid, self.controller._pending)

    def test_changed_url_epoch_or_deletion_discards_late_reply(self):
        for change in (lambda: setattr(self.page, "current_url", "https://example.org/"),
                       lambda: self.host._identity_epochs.__setitem__(self.sid, self.host._identity_epochs[self.sid] + 1),
                       lambda: self.host._deleting_sessions.add(self.sid)):
            with self.subTest(change=change):
                self.begin_read()
                change()
                self.send_ready()
                self.assertEqual(self.received, [])
                self.assertNotIn(self.sid, self.controller._pending)
                self.page.current_url = URL
                self.host._deleting_sessions.clear()
                self.host._identity_epochs[self.sid] += 1

    def test_timeout_and_empty_result_never_deliver(self):
        self.begin_read()
        self.now[0] += 2
        self.send_ready()
        self.assertEqual(self.received, [])
        self.host._identity_epochs[self.sid] += 1
        self.begin_read()
        self.page.reply("BLOCKED", "EMPTY")
        self.assertEqual(self.received, [])

    def test_network_retry_is_delayed_and_limited_to_two_attempts(self):
        self.begin_read()
        self.page.reply("BLOCKED", "REQUEST")
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.now[0] += 29.9
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.now[0] += .1
        self.begin_read()
        self.page.reply("BLOCKED", "REQUEST")
        self.now[0] += 60
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls.count("start"), 2)
        self.assertEqual(self.received, [])

    def test_production_retry_recovers_after_cooldown(self):
        self.controller.retry_after_cooldown = True
        self.begin_read()
        self.page.reply("BLOCKED", "TIMEOUT")
        self.now[0] += 31
        self.begin_read()
        self.page.reply("BLOCKED", "TIMEOUT")
        self.now[0] += 599
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.now[0] += 1
        self.begin_read()
        self.send_ready()
        self.assertEqual(len(self.received), 1)

    def test_timeout_can_retry_and_success_does_not_retry_again(self):
        self.begin_read()
        self.now[0] += 2
        self.send_ready()
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.now[0] += 28
        self.begin_read()
        self.send_ready()
        self.now[0] += 60
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual(len(self.received), 1)

    def test_empty_and_identity_mismatch_are_not_retried(self):
        for reason in ("EMPTY", "IDENTITY"):
            with self.subTest(reason=reason):
                self.begin_read()
                self.page.reply("BLOCKED", reason)
                self.now[0] += 60
                self.assertFalse(self.controller.probe(self.sid, self.browser))
                self.host._identity_epochs[self.sid] += 1

    def test_binding_change_resets_retry_budget(self):
        self.begin_read()
        self.page.reply("BLOCKED", "REQUEST")
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.host._identity_epochs[self.sid] += 1
        self.begin_read()
        self.send_ready()
        self.assertEqual(len(self.received), 1)

    def test_attempt_history_does_not_keep_detached_objects_alive(self):
        self.begin_read()
        self.page.reply("BLOCKED", "REQUEST")
        references = [weakref.ref(obj) for obj in (self.browser, self.page, self.profile)]
        self.host.browsers.clear()
        self.browser = self.page = self.profile = None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        gc.collect()
        self.assertTrue(all(ref() is None for ref in references))
        self.assertIn(self.sid, self.controller._attempted)
        self.controller.cancel(self.sid)
        self.assertNotIn(self.sid, self.controller._attempted)

    def test_finished_lookup_does_not_wait_for_qtimer_deferred_deletion(self):
        self.begin_read()
        lookup = self.controller._pending[self.sid]
        reference = weakref.ref(lookup)
        self.page.reply("BLOCKED", "REQUEST")
        del lookup
        gc.collect()
        self.assertIsNone(reference())

    def _assert_queued_callback_does_not_hold_detached_objects(self):
        callback = self.page.callbacks[0][2]
        references = [weakref.ref(obj) for obj in
                      (self.controller._pending[self.sid], self.browser, self.page, self.profile)]
        self.controller.cancel(self.sid)
        self.host.browsers.clear()
        self.browser = self.page = self.profile = None
        # No DeferredDelete event is required to release the owned objects.
        gc.collect()
        self.assertTrue(all(ref() is None for ref in references))
        callback({'schema_version': 1, 'nonce': 'late', 'document_epoch': '42',
                  'status': 'READY', 'reason': 'VERIFIED', 'logo_url': LOGO})
        self.assertEqual(self.received, [])

    def test_unanswered_start_callback_does_not_keep_detached_page(self):
        self.assertTrue(self.controller.probe(self.sid, self.browser))
        self._assert_queued_callback_does_not_hold_detached_objects()

    def test_unanswered_read_callback_does_not_keep_detached_page(self):
        self.begin_read()
        self._assert_queued_callback_does_not_hold_detached_objects()

    def test_pending_lookup_remains_alive_and_qtimer_drives_read(self):
        self.assertTrue(self.controller.probe(self.sid, self.browser))
        self.page.reply('STARTED', 'STARTED')
        timer = QElapsedTimer()
        timer.start()
        while not self.page.callbacks and timer.elapsed() < 1000:
            QTest.qWait(10)
        self.assertTrue(self.page.callbacks)
        self.assertEqual(self.page.callbacks[0][1], 'read')
        self.send_ready()
        self.assertEqual(len(self.received), 1)

    def test_ordinary_cancel_keeps_budget_and_deleted_cancel_forgets_it(self):
        self.begin_read()
        self.controller.cancel(self.sid)
        self.now[0] += 60
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertIn(self.sid, self.controller._attempted)
        self.host._deleting_sessions.add(self.sid)
        self.controller.cancel(self.sid)
        self.assertNotIn(self.sid, self.controller._attempted)

    def test_transient_identity_cancel_allows_one_delayed_retry(self):
        self.begin_read()
        self.controller.cancel(self.sid, transient=True)
        self.send_ready()  # the interrupted callback must not be delivered
        self.assertEqual(self.received, [])
        self.now[0] += 29.9
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.now[0] += .1
        self.begin_read()
        self.send_ready()
        self.assertEqual(len(self.received), 1)
        self.now[0] += 60
        self.assertFalse(self.controller.probe(self.sid, self.browser))

    def test_transient_cancel_after_binding_change_does_not_grant_retry(self):
        self.begin_read()
        self.host.account_states[self.sid] = 'unverified'
        self.controller.cancel(self.sid, transient=True)
        self.send_ready()
        self.host.account_states[self.sid] = 'verified'
        self.now[0] += 60
        self.assertFalse(self.controller.probe(self.sid, self.browser))

    def test_unverified_account_or_wrong_profile_cannot_start(self):
        self.host.account_states[self.sid] = "unverified"
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.host.account_states[self.sid] = "verified"
        self.profile.path += "-different"
        self.assertFalse(self.controller.probe(self.sid, self.browser))
        self.assertEqual(self.page.calls, [])

    def test_cancel_blocks_late_callbacks(self):
        self.begin_read()
        self.controller.cancel(self.sid)
        self.send_ready()
        self.assertEqual(self.received, [])

    def test_logo_url_restricts_hosts_and_userinfo(self):
        self.assertTrue(valid_pdd_logo_url(LOGO))
        for value in ("http://cdn.pddpic.com/logo", "https://pddpic.com.example.org/x",
                      "https://pddpic.com@127.0.0.1/x", "https://127.0.0.1/x",
                      "https://cdn.pddpic.com:444/x", "https://cdn.pddpic.com./x", "data:image/png;x"):
            with self.subTest(value=value): self.assertFalse(valid_pdd_logo_url(value))

    def test_legacy_http_logo_is_upgraded_without_losing_path_or_query(self):
        self.assertEqual(normalize_pdd_logo_url("http://t16img.yangkeduo.com:80/a/b.png?k=a%2Fb"),
                         "https://t16img.yangkeduo.com/a/b.png?k=a%2Fb")
        self.assertEqual(normalize_pdd_logo_url(LOGO), LOGO)
        for value in ("http://yangkeduo.com.example.org/x", "http://user@yangkeduo.com/x",
                      "http://yangkeduo.com:81/x", "http://127.0.0.1/x", "http://yangkeduo.com./x",
                      "http://cdn.yang keduo.com/x", "http://yangkeduo.com\\@example.org/x"):
            with self.subTest(value=value): self.assertEqual(normalize_pdd_logo_url(value), "")

    def test_legacy_page_result_is_delivered_only_as_https(self):
        self.begin_read()
        self.send_ready(logo_url="http://cdn.pddpic.com/shop.png?foo=bar")
        self.assertEqual(self.received, [(self.sid, "shop-A", "operator-A", 1,
                                          "https://cdn.pddpic.com/shop.png?foo=bar")])


if __name__ == "__main__": unittest.main()
