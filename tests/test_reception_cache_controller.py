"""Actual read-only cache controller with temporary registry and owned fake pages.

No QApplication, QWebEnginePage/Profile, account, model, sender or database is
constructed. Page requests are stored as callbacks and never execute live JS.
"""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from PyQt6.QtCore import QObject

from core.embedded_sessions import EmbeddedSessionRegistry
from ui import reception_cache_observer as cache


WORKSPACE = "https://im.jinritemai.com/pc_seller_v2/main/workspace"
METADATA_KEYS = {"status", "reason", "total_groups", "sampled_groups", "sampled_messages", "retained_ids",
                 "first_seen_cache_ids", "truncated", "index_saturated", "can_schedule"}
SCAN_KEYS = {"schema_version", "persistent", "pass_index", "batch_index", "groups_target", "groups_started",
             "groups_finished", "messages_examined", "pending_groups", "finished", "reset"}


def frame(message_id="SYNTHETIC_SERVER", conversation_id="SYNTHETIC_CONVERSATION"):
    return {"schema_version": 1, "platform": "douyin", "source": "loaded_cache_current_model", "readonly": True,
            "status": "CACHE_READ", "cache_initialization_ready": True, "total_groups": 1,
            "groups": [{"conversation_id": conversation_id, "total_messages": 1,
                        "messages": [{"observed_server_id": message_id, "conversation_id": conversation_id}],
                        "truncated": False}], "truncated": False, "diagnostics": [],
            "account_identity_verified": True, "binding_matches": True}


def cursor_frame(message_id="SYNTHETIC_SERVER", *, batch=1, finished=True, reset=True):
    value = frame(message_id)
    value["schema_version"] = 2
    value["scan"] = {"schema_version": 1, "persistent": True, "pass_index": 1, "batch_index": batch,
                     "groups_target": 1, "groups_started": 1, "groups_finished": 1 if finished else 0,
                     "messages_examined": batch, "pending_groups": 0 if finished else 1,
                     "finished": finished, "reset": reset}
    if not finished:
        value.update(status="CACHE_PARTIAL", truncated=True, diagnostics=["CACHE_SWEEP_IN_PROGRESS"])
        value["groups"][0].update(total_messages=2, truncated=True)
    return value


class FakePage:
    def __init__(self, profile):
        self._profile = profile
        self.address = WORKSPACE
        self.requests = []

    def profile(self):
        return self._profile

    def url(self):
        return SimpleNamespace(toString=lambda: self.address)

    def runJavaScript(self, script, callback):
        self.requests.append((script, callback))

    @property
    def read_requests(self):
        return [request for request in self.requests if not request[0].startswith("/* owned_cache_cursor_cleanup */")]

    @property
    def cleanup_requests(self):
        return [request for request in self.requests if request[0].startswith("/* owned_cache_cursor_cleanup */")]


class FakeHost(QObject):
    def __init__(self, registry):
        super().__init__()
        self.registry = registry
        self.browsers, self.page_states, self.account_states, self._identity_epochs = {}, {}, {}, {}
        self._disposed = self._host_lock_failed = False
        self.current_session_id = None
        self.auto_controller = SimpleNamespace(_armed=set(), set_enabled=Mock(), tick=Mock(), core=Mock())
        self.sender, self.engine, self.workers = Mock(), Mock(), []


class ReadonlyCacheControllerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)
        self.registry = EmbeddedSessionRegistry(self.folder / "sessions.json")
        self.host = FakeHost(self.registry)
        self.now = 100.0
        self.events = []
        self.session, self.browser, self.page = self.add_store()
        self.sid = self.session["session_id"]
        self.host.current_session_id = self.sid
        self.observer = cache.ReadonlyCacheObserver(self.host, autostart=False, clock=lambda: self.now, timeout=8)
        self.observer.status_changed.connect(lambda sid, metadata: self.events.append((sid, copy.deepcopy(metadata))))

    def tearDown(self):
        self.observer.dispose()
        self.assertEqual(self.host.auto_controller._armed, set())
        self.host.auto_controller.set_enabled.assert_not_called()
        self.host.auto_controller.tick.assert_not_called()
        self.host.auto_controller.core.assert_not_called()
        self.host.sender.assert_not_called()
        self.host.engine.assert_not_called()
        self.assertEqual(self.host.auto_controller.core.mock_calls, [])
        self.assertEqual(self.host.sender.mock_calls, [])
        self.assertEqual(self.host.engine.mock_calls, [])
        self.assertEqual(self.host.workers, [])
        self.assertEqual(list(self.folder.rglob("*.sqlite*")), [])
        self.temporary.cleanup()

    def add_store(self, platform="douyin"):
        session = self.registry.create(platform, "Synthetic local label")
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": platform,
            "shop_id": "synthetic-shop-" + sid, "user_id": "synthetic-operator"})
        session = self.registry.get(sid)
        return self.attach_page(session)

    def attach_page(self, session):
        sid = session["session_id"]
        profile = object()
        page = FakePage(profile)
        browser = SimpleNamespace(profile=profile, _disposed=False, current_route_kind="chat_url")
        browser.pages = [page]
        browser.view = SimpleNamespace(page=lambda: browser.pages[0])
        self.host.browsers[sid] = browser
        self.host.page_states[sid] = ("ready", "")
        self.host.account_states[sid] = "verified"
        self.host._identity_epochs[sid] = 0
        return session, browser, page

    def add_capacity_fixture_stores(self, count):
        """One actual atomic write; capacity does not test repeated registration.

        The template was created and bound through the real public API in
        setUp. Every cloned record gets distinct owned paths and passes the
        actual registry validator; subsequent reads use the real registry.
        """
        sessions = self.registry._read()
        template = sessions[self.sid]
        added = []
        for _ in range(count):
            sid = uuid.uuid4().hex
            item = copy.deepcopy(template)
            profile_dir, cache_dir = self.registry._paths(item["platform"], sid)
            item.update(session_id=sid, shop_id="synthetic-shop-" + sid,
                        profile_dir=profile_dir, cache_dir=cache_dir)
            self.registry._validate_session(sid, item)
            sessions[sid] = item
            added.append(sid)
        self.registry._write(sessions)
        for sid in added:
            self.attach_page(self.registry.get(sid))

    def request(self, sid=None):
        sid = self.sid if sid is None else sid
        browser = self.host.browsers[sid]
        page = browser.view.page()
        before = len(page.read_requests)
        self.observer.tick()
        self.assertEqual(len(page.read_requests), before + 1)
        return page.read_requests[-1][1]

    def assert_safe_metadata(self, value):
        self.assertIn(set(value), (METADATA_KEYS, METADATA_KEYS | {"cache_scan"}))
        if "cache_scan" in value:
            self.assertEqual(set(value["cache_scan"]), SCAN_KEYS)
        self.assertIs(value["can_schedule"], False)
        text = json.dumps(value)
        self.assertNotIn("SYNTHETIC_SERVER", text)
        self.assertNotIn("SYNTHETIC_CONVERSATION", text)
        self.assertNotIn("PRIVATE_", text)
        self.assertNotIn("synthetic-shop-", text)

    def test_default_constructor_is_idle_and_never_arms_or_persists(self):
        before = self.registry.path.read_bytes()
        with patch.object(cache.QTimer, "start") as start:
            other = cache.ReadonlyCacheObserver(self.host, clock=lambda: self.now)
            try:
                start.assert_not_called()
                self.assertEqual(other._pending, {})
                self.assertEqual(other.states, {})
            finally:
                other.dispose()
        self.assertFalse(self.observer.timer.isActive())
        self.request()(frame())
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assert_safe_metadata(self.observer.states[self.sid])
        self.assertFalse(Path(self.session["profile_dir"]).exists())
        self.assertFalse(Path(self.session["cache_dir"]).exists())

    def test_same_cache_ids_are_observations_without_duplicate_first_seen_or_tasks(self):
        self.request()(frame())
        first = self.observer.states[self.sid]
        self.assertEqual(first["status"], "CACHE_READ")
        self.assertEqual(first["retained_ids"], 1)
        self.assertEqual(first["first_seen_cache_ids"], 1)
        self.assert_safe_metadata(first)
        self.request()(frame())
        repeated = self.observer.states[self.sid]
        self.assertEqual(repeated["retained_ids"], 1)
        self.assertEqual(repeated["first_seen_cache_ids"], 0)
        self.assertEqual(repeated["reason"], "UNCHANGED_CACHE")
        self.assert_safe_metadata(repeated)

    def test_switching_local_display_cannot_write_another_stores_result(self):
        session_b, browser_b, page_b = self.add_store()
        sid_b = session_b["session_id"]
        self.host.current_session_id = sid_b
        self.observer.tick()
        callback_a = self.page.read_requests[-1][1]
        callback_b = page_b.read_requests[-1][1]
        callback_a(frame())
        self.assertIn(self.sid, self.observer.states)
        self.assertNotIn(sid_b, self.observer.states)
        callback_b(frame())  # Same synthetic ID in a different shop stays isolated.
        self.assertEqual(self.observer.states[sid_b]["retained_ids"], 1)
        self.assertEqual(self.observer.states[self.sid]["retained_ids"], 1)
        self.assertEqual([event[0] for event in self.events], [self.sid, sid_b])
        for _, metadata in self.events:
            self.assert_safe_metadata(metadata)

    def test_page_browser_profile_epoch_and_route_changes_discard_late_results(self):
        for change in ("page", "page_missing", "browser", "browser_removed", "profile", "epoch", "url", "disposed_browser", "loading", "account_state"):
            with self.subTest(change=change):
                sid = self.sid
                callback = self.request()
                restore = []
                if change == "page":
                    self.browser.pages[0] = FakePage(self.browser.profile)
                    restore.append(lambda: self.browser.pages.__setitem__(0, self.page))
                elif change == "page_missing":
                    self.browser.pages[0] = None
                    restore.append(lambda: self.browser.pages.__setitem__(0, self.page))
                elif change == "browser":
                    self.host.browsers[sid] = copy.copy(self.browser)
                    restore.append(lambda: self.host.browsers.__setitem__(sid, self.browser))
                elif change == "browser_removed":
                    self.host.browsers.pop(sid)
                    restore.append(lambda: self.host.browsers.__setitem__(sid, self.browser))
                elif change == "profile":
                    original = self.browser.profile
                    self.browser.profile = object()
                    restore.append(lambda original=original: setattr(self.browser, "profile", original))
                elif change == "epoch":
                    self.host._identity_epochs[sid] += 1
                elif change == "url":
                    self.page.address = "https://fxg.jinritemai.com/login/common"
                    restore.append(lambda: setattr(self.page, "address", WORKSPACE))
                elif change == "disposed_browser":
                    self.browser._disposed = True
                    restore.append(lambda: setattr(self.browser, "_disposed", False))
                elif change == "loading":
                    self.host.page_states[sid] = ("loading", "")
                    restore.append(lambda: self.host.page_states.__setitem__(sid, ("ready", "")))
                else:
                    self.host.account_states[sid] = "unverified"
                    restore.append(lambda: self.host.account_states.__setitem__(sid, "verified"))
                callback(frame())
                self.assertNotIn(sid, self.observer.states)
                self.assertNotIn(sid, self.observer._pending)
                self.assertNotIn(sid, self.observer._contexts)
                for restore_action in restore:
                    restore_action()

    def test_registry_verification_and_exact_binding_rechecked_at_callback(self):
        original_get = self.registry.get
        for change in ({"identity_verified": False}, {"identity_verified": 1},
                       {"shop_id": "synthetic-other-shop"}, {"user_id": "synthetic-other-operator"}, None):
            with self.subTest(change=change):
                callback = self.request()
                modified = None if change is None else {**original_get(self.sid), **change}
                with patch.object(self.registry, "get", return_value=modified):
                    callback(frame())
                self.assertNotIn(self.sid, self.observer.states)
                self.assertNotIn(self.sid, self.observer._contexts)
                self.assertNotIn(self.sid, self.observer._pending)

    def test_tick_revocation_clears_previous_counts_and_rejects_in_flight_frame(self):
        self.request()(frame())
        callback = self.request()
        original = self.registry.get(self.sid)
        with patch.object(self.registry, "get", return_value={**original, "identity_verified": False}):
            self.observer.tick()
            self.assertNotIn(self.sid, self.observer.states)
            self.assertNotIn(self.sid, self.observer._pending)
            callback(frame("SYNTHETIC_LATE_SERVER"))
        self.assertNotIn(self.sid, self.observer.states)
        self.assertEqual(self.events[-1], (self.sid, {}))

    def test_dispatch_requires_actual_official_url_not_stale_route_label(self):
        for address in ("https://example.invalid/pc_seller_v2/main/workspace",
                        "https://im.jinritemai.com/login/", "http://im.jinritemai.com/pc_seller_v2/main/workspace",
                        "https://im.jinritemai.com:444/pc_seller_v2/main/workspace",
                        "https://synthetic:synthetic@im.jinritemai.com/pc_seller_v2/main/workspace"):
            with self.subTest(address=address):
                self.page.address = address
                self.browser.current_route_kind = "chat_url"
                self.observer.tick()
                self.assertEqual(self.page.read_requests, [])
                self.assertEqual(self.observer._pending, {})

    def test_not_ready_profile_mismatch_and_unverified_stores_are_not_read(self):
        for change in ("loading", "route", "account", "profile", "host_lock", "host_disposed"):
            with self.subTest(change=change):
                with patch.dict(self.host.page_states, {self.sid: ("loading" if change == "loading" else "ready", "")}), \
                        patch.dict(self.host.account_states, {self.sid: "unknown" if change == "account" else "verified"}), \
                        patch.object(self.browser, "current_route_kind", "login" if change == "route" else "chat_url"), \
                        patch.object(self.host, "_host_lock_failed", change == "host_lock"), \
                        patch.object(self.host, "_disposed", change == "host_disposed"):
                    if change == "profile":
                        with patch.object(self.page, "_profile", object()):
                            self.observer.tick()
                    else:
                        self.observer.tick()
                self.assertEqual(self.page.read_requests, [])
                self.assertEqual(self.observer._pending, {})
        session_b, _, page_b = self.add_store("pinduoduo")
        self.observer.tick()
        self.assertEqual(page_b.read_requests, [])
        self.assertNotIn(session_b["session_id"], self.observer._contexts)

    def test_missing_page_and_builder_or_dispatch_exception_clear_only_local_pending(self):
        self.browser.pages[0] = None
        self.observer.tick()
        self.assertEqual(self.observer._pending, {})
        self.assertEqual(self.page.read_requests, [])
        self.browser.pages[0] = self.page
        with patch.object(cache, "build_cache_snapshot_script", side_effect=RuntimeError("PRIVATE_BUILDER_EXCEPTION")):
            self.observer.tick()
        self.assertEqual(self.observer._pending, {})
        self.assertEqual(self.observer._contexts, {})
        with patch.object(self.page, "runJavaScript", side_effect=RuntimeError("PRIVATE_DISPATCH_EXCEPTION")):
            self.observer.tick()
        self.assertEqual(self.observer._pending, {})
        self.assertEqual(self.observer._contexts, {})
        self.assertEqual(self.observer.states, {})
        self.assertNotIn("PRIVATE_", json.dumps(self.events))

    def test_old_token_after_timeout_cannot_consume_successor_or_publish(self):
        old_callback = self.request()
        old_context = self.observer._contexts[self.sid]
        self.now += 8
        self.observer.tick()
        self.assertIsNot(self.observer._contexts[self.sid], old_context)
        current_pending = self.observer._pending[self.sid]
        new_callback = self.page.read_requests[-1][1]
        old_callback(frame("SYNTHETIC_OLD_CALLBACK"))
        self.assertIs(self.observer._pending[self.sid], current_pending)
        self.assertNotIn(self.sid, self.observer.states)
        new_callback(frame())
        self.assertEqual(self.observer.states[self.sid]["retained_ids"], 1)
        self.assert_safe_metadata(self.observer.states[self.sid])

    def test_callback_at_deadline_is_discarded_even_without_timeout_tick(self):
        callback = self.request()
        self.now += 8
        callback(frame())
        self.assertNotIn(self.sid, self.observer.states)
        self.assertNotIn(self.sid, self.observer._contexts)
        self.assertNotIn(self.sid, self.observer._pending)

    def test_invalidate_and_dispose_retire_pending_contexts_and_late_callbacks(self):
        callback = self.request()
        self.observer.invalidate(self.sid)
        callback(frame())
        self.assertNotIn(self.sid, self.observer.states)
        callback = self.request()
        count = len(self.events)
        self.observer.dispose()
        callback(frame())
        self.observer.tick()
        self.observer.dispose()
        self.assertEqual(len(self.events), count)
        self.assertEqual(self.observer._pending, {})
        self.assertEqual(self.observer._contexts, {})
        self.assertEqual(self.observer.states, {})
        self.assertFalse(self.observer.timer.isActive())

    def test_single_store_one_pending_four_requests_per_tick_and_sixteen_page_cap(self):
        self.observer.tick()
        self.observer.tick()
        self.assertEqual(len(self.page.read_requests), 1)
        self.add_capacity_fixture_stores(19)
        self.assertEqual(len(self.registry.list_sessions()), 20)
        previous = len(self.observer._pending)
        for _ in range(6):
            self.observer.tick()
            current = len(self.observer._pending)
            self.assertLessEqual(current - previous, 4)
            self.assertLessEqual(current, 16)
            previous = current
        self.assertEqual(len(self.observer._pending), 16)
        self.assertEqual(len(self.observer._contexts), 16)
        browsers = list(self.host.browsers.values())
        self.assertTrue(all(len(browser.view.page().read_requests) == 1 for browser in browsers[:16]))
        self.assertTrue(all(browser.view.page().read_requests == [] for browser in browsers[16:]))

    def test_persistent_scan_progress_keeps_one_context_and_does_not_reset_between_polls(self):
        callback = self.request()
        context = self.observer._contexts[self.sid]
        callback(cursor_frame(finished=False))
        self.assertIs(self.observer._contexts[self.sid], context)
        self.assertEqual(self.page.cleanup_requests, [])
        self.assertFalse(self.observer.states[self.sid]["cache_scan"]["finished"])
        second = cursor_frame("SYNTHETIC_SECOND_SERVER", batch=2, finished=True, reset=False)
        second.update(status="CACHE_PARTIAL", truncated=True, diagnostics=["CACHE_SAMPLE_TRUNCATED"])
        second["groups"][0].update(total_messages=2, truncated=True)
        self.request()(second)
        self.assertIs(self.observer._contexts[self.sid], context)
        metadata = self.observer.states[self.sid]
        self.assertEqual(metadata["retained_ids"], 2)
        self.assertEqual(metadata["first_seen_cache_ids"], 1)
        self.assertEqual(metadata["cache_scan"]["batch_index"], 2)
        self.assertTrue(metadata["cache_scan"]["finished"])
        self.assertEqual(self.page.cleanup_requests, [])
        self.assert_safe_metadata(metadata)

    def test_invalid_frame_cleans_exact_context_and_old_callback_never_cleans_new_context(self):
        old_callback = self.request()
        old_context = self.observer._contexts[self.sid]
        rejected = cursor_frame()
        rejected.update(account_identity_verified=False, binding_matches=False)
        old_callback(rejected)
        self.assertNotIn(self.sid, self.observer._contexts)
        self.assertEqual(len(self.page.cleanup_requests), 1)
        self.assertIn(old_context["epoch"], self.page.cleanup_requests[0][0])
        new_callback = self.request()
        new_context = self.observer._contexts[self.sid]
        self.assertNotEqual(new_context["epoch"], old_context["epoch"])
        cleanup_count = len(self.page.cleanup_requests)
        pending = self.observer._pending[self.sid]
        old_callback(cursor_frame())
        self.assertEqual(len(self.page.cleanup_requests), cleanup_count)
        self.assertIs(self.observer._pending[self.sid], pending)
        new_callback(cursor_frame())
        self.assertIs(self.observer._contexts[self.sid], new_context)
        self.assertEqual(self.observer.states[self.sid]["retained_ids"], 1)

    def test_index_rejected_same_batch_with_changed_records_cleans_consumed_cursor_context(self):
        self.request()(cursor_frame())
        context = self.observer._contexts[self.sid]
        # Both frames independently satisfy the v2 schema. The same scan batch
        # cannot later claim a different record set in the local RAM index.
        self.request()(cursor_frame("SYNTHETIC_DIFFERENT_SAME_BATCH"))
        self.assertNotIn(self.sid, self.observer._contexts)
        self.assertNotIn(self.sid, self.observer._pending)
        self.assertEqual(len(self.page.cleanup_requests), 1)
        self.assertIn(context["epoch"], self.page.cleanup_requests[0][0])
        metadata = self.observer.states[self.sid]
        self.assertNotIn(metadata["status"], {"CACHE_READ", "CACHE_PARTIAL"})
        self.assertEqual((metadata["retained_ids"], metadata["first_seen_cache_ids"]), (0, 0))
        self.assertEqual(self.observer._index.retained_count, 0)
        self.assert_safe_metadata(metadata)

    def test_cross_batch_same_server_different_conversation_clears_both_metadata_and_ram(self):
        self.request()(cursor_frame(finished=False))
        context = self.observer._contexts[self.sid]
        changed = cursor_frame(batch=2, reset=False)
        changed.update(status="CACHE_PARTIAL", truncated=True, diagnostics=["CACHE_SAMPLE_TRUNCATED"])
        group = changed["groups"][0]
        group.update(conversation_id="SYNTHETIC_OTHER_CONVERSATION", total_messages=2, truncated=True)
        group["messages"][0]["conversation_id"] = "SYNTHETIC_OTHER_CONVERSATION"
        self.request()(changed)
        self.assertNotIn(self.sid, self.observer._contexts)
        self.assertEqual(len(self.page.cleanup_requests), 1)
        self.assertIn(context["epoch"], self.page.cleanup_requests[0][0])
        metadata = self.observer.states[self.sid]
        self.assertEqual(metadata["status"], "CACHE_CONFLICT")
        self.assertEqual((metadata["retained_ids"], metadata["first_seen_cache_ids"]), (0, 0))
        self.assertEqual(self.observer._index.retained_count, 0)
        self.assert_safe_metadata(metadata)

    def test_reader_and_account_source_are_frozen_for_read_and_cleanup_lifetime(self):
        reader_source, account_source = self.observer._reader_source, self.observer._account_script
        original_read = Path.read_text

        def guarded_read(path, *args, **kwargs):
            if path.name == "reception_douyin_cache_reader.js":
                raise AssertionError("must use frozen reader source")
            return original_read(path, *args, **kwargs)

        with patch.object(Path, "read_text", guarded_read), \
                patch("core.reception_dom.build_account_identity_script", side_effect=AssertionError("must use frozen account source")):
            callback = self.request()
            callback(cursor_frame())
            self.observer.invalidate(self.sid)
        script = self.page.read_requests[-1][0]
        cleanup = self.page.cleanup_requests[-1][0]
        self.assertIn(reader_source, script)
        self.assertIn(account_source, script)
        self.assertIn(reader_source, cleanup)
        self.assertEqual(len(self.page.cleanup_requests), 1)

    def test_raw_auth_failure_or_malicious_metadata_cannot_schedule_or_leak(self):
        for flags in ({}, {"account_identity_verified": False}, {"account_identity_verified": 1},
                      {"binding_matches": False}, {"binding_matches": "true"}):
            with self.subTest(flags=flags):
                raw = frame()
                raw.update(flags)
                raw.update(private_body="PRIVATE_CUSTOMER_BODY", cookie="PRIVATE_CREDENTIAL",
                           metadata={"can_schedule": True, "private_body": "PRIVATE_METADATA"})
                raw["groups"][0]["messages"][0]["text"] = "PRIVATE_MESSAGE_BODY"
                self.request()(raw)
                metadata = self.observer.states[self.sid]
                self.assert_safe_metadata(metadata)
                if flags:
                    self.assertEqual(metadata["retained_ids"], 0)


WRAPPER_HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let accountCalls=0,readerCalls=0,getterCalls=0;
globalThis.__account=()=>{accountCalls++;const a={schema_version:1,platform:'douyin',account_identity_verified:true,
 account_diagnostics:[],identity:{shop_id:'SYNTHETIC_SHOP',operator_id:'SYNTHETIC_OPERATOR'}};
 if(p.case==='pre_unverified'&&accountCalls===1)a.account_identity_verified=false;
 if(p.case==='pre_mismatch'&&accountCalls===1)a.identity.shop_id='SYNTHETIC_OTHER';
 if(p.case==='post_unverified'&&accountCalls===2)a.account_identity_verified=false;
 if(p.case==='post_mismatch'&&accountCalls===2)a.identity.operator_id='SYNTHETIC_OTHER';
 return a;};
globalThis.__read=()=>{readerCalls++;const raw=p.raw;raw.text='PRIVATE_CUSTOMER_BODY';raw.cookie='PRIVATE_CREDENTIAL';
 raw.groups[0].messages[0].content='PRIVATE_BODY';
 Object.defineProperty(raw,'private_getter',{get(){getterCalls++;throw Error('PRIVATE_EXCEPTION');}});
 if(p.case==='message_accessor')Object.defineProperty(raw.groups[0].messages[0],'observed_server_id',{
 get(){getterCalls++;throw Error('PRIVATE_EXCEPTION');}});
 return raw;};
const result=eval(p.source);
process.stdout.write(JSON.stringify({result,accountCalls,readerCalls,getterCalls}));
"""


@unittest.skipUnless(shutil.which("node"), "Node required for owned renderer projection fixture")
class CacheSnapshotWrapperTests(unittest.TestCase):
    def run_wrapper(self, case="valid"):
        original_read = Path.read_text

        def read(path, *args, **kwargs):
            if path.name == "reception_douyin_cache_reader.js":
                return "(function(){return __read();})"
            return original_read(path, *args, **kwargs)

        with patch.object(Path, "read_text", read), \
                patch("core.reception_dom.build_account_identity_script", return_value="__account()"):
            script = cache.build_cache_snapshot_script("SYNTHETIC_SHOP", "SYNTHETIC_OPERATOR")
        process = subprocess.run([shutil.which("node"), "-e", WRAPPER_HARNESS],
            input=json.dumps({"source": script, "case": case, "raw": frame()}),
            text=True, encoding="utf-8", capture_output=True, timeout=10, check=True)
        self.assertNotIn("PRIVATE_", process.stdout)
        output = json.loads(process.stdout)
        self.assertEqual(output["getterCalls"], 0)
        return output

    def test_wrapper_projects_only_ids_and_fixed_schema_before_python_bridge(self):
        output = self.run_wrapper()
        self.assertEqual((output["accountCalls"], output["readerCalls"]), (2, 1))
        self.assertEqual(output["result"], frame())
        accessor = self.run_wrapper("message_accessor")
        self.assertIsNone(accessor["result"]["groups"][0]["messages"][0]["observed_server_id"])

    def test_wrapper_pre_failure_never_reads_and_post_change_drops_every_message(self):
        for case in ("pre_unverified", "pre_mismatch", "post_unverified", "post_mismatch"):
            with self.subTest(case=case):
                output = self.run_wrapper(case)
                self.assertEqual(output["readerCalls"], 0 if case.startswith("pre_") else 1)
                raw = output["result"]
                self.assertFalse(raw["account_identity_verified"])
                self.assertFalse(raw["binding_matches"])
                self.assertEqual(raw["groups"], [])
                self.assertEqual(raw["diagnostics"], ["CACHE_ACCOUNT_UNVERIFIED"])


if __name__ == "__main__":
    unittest.main()
