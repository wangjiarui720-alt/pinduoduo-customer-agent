from types import SimpleNamespace
import unittest

from core.reception_pdd_legacy import PddLegacyReceptionAdapter, legacy_binding, MODE


SID = "a" * 32
OTHER = "b" * 32


class Channel:
    reception_mode = MODE
    def __init__(self):
        self.meta = {"enabled": False, "ready": False, "identity_verified": False,
                     "phase": "STARTING", "reason": "AUTH_PENDING"}
    def reception_metadata(self):
        return dict(self.meta)
    def set_reply_enabled(self, enabled):
        self.meta["enabled"] = enabled


class Manager:
    def __init__(self):
        self.threads = {}
        self.starts = 0
        self.stop_ok = True
    def key(self, row):
        return tuple(row[key] for key in ("channel_name", "shop_id", "user_id"))
    def get_thread(self, account):
        return self.threads.get(self.key(account))
    def start_auto_reply(self, account, *, channel_factory, mode):
        self.starts += 1
        thread = SimpleNamespace(channel=channel_factory(), reception_mode=mode, running=True)
        thread.isRunning = lambda: thread.running
        thread.stop = lambda: setattr(thread, "running", False) if self.stop_ok else None
        self.threads[self.key(account)] = thread
        return True
    def stop_auto_reply(self, account):
        if self.stop_ok:
            self.threads.pop(self.key(account), None)
        return self.stop_ok


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.reference = {"channel_name": "pinduoduo", "shop_id": "official-shop-A", "user_id": "operator-A", "username": "old name"}
        self.sessions = {SID: {"session_id": SID, "platform": "pinduoduo", "legacy_account": dict(self.reference),
                               "auto_reply_enabled": False, "ai_enabled": False}}
        self.registry = SimpleNamespace(get=lambda sid: self.sessions.get(sid))
        self.accounts = [dict(self.reference, username="renamed operator", cookies="must-never-export", password="secret")]
        self.manager = Manager()
        self.flags = []
        self.channel = Channel()
        self.adapter = PddLegacyReceptionAdapter(self.registry, manager=self.manager,
            account_loader=lambda: self.accounts, account_flags_writer=lambda *args, **kw: (self.flags.append((args, kw)) or True),
            channel_factory=lambda *_: self.channel)

    def ready(self):
        self.adapter.prepare(SID)
        self.channel.meta.update(identity_verified=True, ready=True, phase="MONITORING", reason="READY")

    def test_constructor_does_not_start_or_authenticate(self):
        self.assertEqual(self.manager.starts, 0)
        self.assertFalse(self.adapter.inspect(SID)["ready"])
        self.assertIsNone(self.adapter.backend_session_binding(SID))

    def test_prepare_only_observes_and_reference_never_proves_login(self):
        self.assertTrue(self.adapter.prepare(SID)["started"])
        self.assertFalse(self.adapter.metadata(SID)["enabled"])
        self.assertFalse(self.adapter.inspect(SID)["identity_verified"])
        self.assertEqual(self.flags, [])

    def test_backend_ack_binding_is_exact_and_does_not_export_credentials(self):
        self.ready()
        self.assertEqual(self.adapter.backend_session_binding(SID), {
            "session_id": SID, "platform": "pinduoduo", "shop_id": "official-shop-A",
            "user_id": "operator-A", "identity_verified": True})
        self.assertNotIn("cookies", repr(self.adapter.inspect(SID)))
        record = self.adapter._records[SID]
        self.assertNotIn("password", repr(record["account"]))
        self.assertEqual(record["account"]["username"], "renamed operator")

    def test_wrong_or_ambiguous_account_does_not_prepare(self):
        self.accounts.append(dict(self.accounts[0]))
        self.adapter._accounts_cache = None  # 行集变化对下一次解析立即生效
        self.assertFalse(self.adapter.prepare(SID)["started"])
        self.assertEqual(self.manager.starts, 0)

    def test_new_browser_without_legacy_reference_stays_unavailable(self):
        self.sessions[SID]["legacy_account"] = None
        self.assertFalse(self.adapter.prepare(SID)["started"])
        self.assertFalse(self.adapter.inspect(SID)["can_send"])

    def test_existing_legacy_worker_cannot_be_adopted_as_strict(self):
        self.manager.threads[self.manager.key(self.reference)] = SimpleNamespace(reception_mode="legacy")
        self.assertEqual(self.adapter.prepare(SID)["reason"], "PDD_ACCOUNT_ENGINE_CONFLICT")
        self.assertEqual(self.manager.starts, 0)

    def test_two_sessions_cannot_start_the_same_account(self):
        self.sessions[OTHER] = dict(self.sessions[SID], session_id=OTHER)
        self.ready()
        self.assertFalse(self.adapter.prepare(OTHER)["started"])
        self.assertEqual(self.manager.starts, 1)

    def test_enable_requires_current_ack_and_both_saved_switches(self):
        self.adapter.prepare(SID)
        self.assertFalse(self.adapter.set_enabled(SID, True))
        self.channel.meta.update(identity_verified=True, ready=True)
        self.assertFalse(self.adapter.set_enabled(SID, True))
        self.sessions[SID].update(auto_reply_enabled=True, ai_enabled=True)
        self.assertTrue(self.adapter.set_enabled(SID, True))
        self.assertTrue(self.channel.meta["enabled"])
        self.assertEqual(self.flags[-1], (("pinduoduo", "official-shop-A", "operator-A"),
                                        {"auto_reply_enabled": True, "ai_enabled": True}))

    def test_disable_revokes_channel_before_failed_db_write(self):
        self.ready()
        self.channel.meta["enabled"] = True
        self.adapter.account_flags_writer = lambda *args, **kw: False
        self.assertFalse(self.adapter.set_enabled(SID, False))
        self.assertFalse(self.channel.meta["enabled"])

    def test_live_binding_change_blocks_and_revokes(self):
        self.ready()
        self.channel.meta["enabled"] = True
        self.sessions[SID]["legacy_account"] = dict(self.reference, shop_id="other-shop")
        self.accounts = [dict(self.accounts[0], shop_id="other-shop")]
        self.adapter._accounts_cache = None  # 行集变化对下一次解析立即生效
        self.assertFalse(self.adapter.inspect(SID)["ready"])
        self.assertFalse(self.channel.meta["enabled"])

    def test_account_cache_bounds_reload_and_flags_write_invalidates(self):
        """店铺列表每次刷新都会对每个店解析绑定；账号行集极少变化，
        DB 读必须走短 TTL 缓存，写开关立即失效。"""
        loads = []
        adapter = PddLegacyReceptionAdapter(self.registry, manager=self.manager,
            account_loader=lambda: loads.append(1) or self.accounts,
            account_flags_writer=lambda *a, **kw: True,
            channel_factory=lambda *_: self.channel, account_cache_ttl=60.0)
        adapter._resolve(SID)
        adapter._resolve(SID)
        adapter._resolve(SID)
        self.assertEqual(len(loads), 1)  # 同一行集只读一次库
        adapter.account_flags_writer("pinduoduo", "shop", "user", auto_reply_enabled=True)
        adapter._resolve(SID)
        self.assertEqual(len(loads), 2)  # 写开关使缓存失效
        adapter._resolve(SID)
        self.assertEqual(len(loads), 2)

    def test_expired_cache_reloads(self):
        loads = []
        adapter = PddLegacyReceptionAdapter(self.registry, manager=self.manager,
            account_loader=lambda: loads.append(1) or self.accounts,
            account_flags_writer=lambda *a, **kw: True,
            channel_factory=lambda *_: self.channel, account_cache_ttl=0.0)
        adapter._resolve(SID)
        adapter._resolve(SID)
        self.assertEqual(len(loads), 2)  # TTL=0 每次都读

    def test_ack_without_business_source_exposes_identity_but_not_send_capability(self):
        self.adapter.prepare(SID)
        self.channel.meta.update(identity_verified=True, ready=False)
        self.assertIsNotNone(self.adapter.backend_session_binding(SID))
        self.assertFalse(self.adapter.inspect(SID)["can_send"])

    def test_auth_expired_backend_metadata_is_exposed_without_readiness(self):
        self.adapter.prepare(SID)
        self.channel.meta.update(identity_verified=False, ready=False, enabled=False,
                                 phase="AUTH_EXPIRED", reason="PDD_AUTH_EXPIRED")
        self.assertEqual(self.adapter.metadata(SID)["phase"], "AUTH_EXPIRED")
        self.assertEqual(self.adapter.inspect(SID)["reason"], "PDD_AUTH_EXPIRED")
        self.assertFalse(self.adapter.inspect(SID)["ready"])
        self.assertFalse(self.adapter.inspect(SID)["can_send"])
        self.assertIsNone(self.adapter.backend_session_binding(SID))

    def test_worker_replaced_by_another_generation_is_not_ready(self):
        self.ready()
        self.manager.threads[self.manager.key(self.reference)] = SimpleNamespace(reception_mode=MODE)
        self.assertFalse(self.adapter.inspect(SID)["ready"])

    def test_stop_failure_is_reported_and_retains_ownership(self):
        self.ready()
        self.manager.stop_ok = False
        self.assertFalse(self.adapter.dispose())
        self.assertFalse(self.channel.meta["enabled"])
        self.assertIn(SID, self.adapter._records)

    def test_dispose_confirms_stop_and_prevents_restart(self):
        self.ready()
        self.assertTrue(self.adapter.dispose())
        self.assertFalse(self.adapter.prepare(SID)["started"])
        self.assertEqual(self.adapter._records, {})

    def test_dispose_never_calls_blocking_manager_stop_until_owned_worker_exits(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        stop_requests = []
        manager_requests = []
        owned.stop = lambda: stop_requests.append("stop")
        owned.wait = lambda *_: self.fail("UI teardown must not wait for a worker")
        def release(account):
            manager_requests.append(account)
            self.assertFalse(owned.isRunning(), "manager stop may synchronously wait on a running worker")
            self.manager.threads.pop(self.manager.key(account), None)
            return True
        self.manager.stop_auto_reply = release

        self.assertFalse(self.adapter.dispose())
        self.assertFalse(self.adapter.dispose())
        self.assertEqual(stop_requests, ["stop", "stop"])
        self.assertEqual(manager_requests, [])
        self.assertIs(self.adapter._records[SID]["thread"], owned)
        self.assertEqual(self.adapter.metadata(SID)["phase"], "STOPPING")
        self.assertFalse(self.adapter.inspect(SID)["ready"])
        self.assertFalse(self.adapter.inspect(SID)["can_send"])
        self.assertFalse(self.adapter.set_enabled(SID, True))

        owned.running = False
        self.assertTrue(self.adapter.dispose())
        self.assertEqual(len(manager_requests), 1)
        self.assertNotIn(SID, self.adapter._records)
        self.assertIsNone(self.manager.get_thread(self.reference))

    def test_dispose_requests_every_owned_worker_when_one_store_is_still_stopping(self):
        self.ready()
        self.sessions[OTHER] = dict(self.sessions[SID], session_id=OTHER, legacy_account=dict(
            self.reference, shop_id="official-shop-B", user_id="operator-B"))
        self.accounts.append(dict(self.sessions[OTHER]["legacy_account"]))
        self.assertTrue(self.adapter.prepare(OTHER)["started"])
        first = self.adapter._records[SID]["thread"]
        second = self.adapter._records[OTHER]["thread"]
        requests = []
        first.stop = lambda: requests.append(SID)
        def stop_second():
            requests.append(OTHER)
            second.running = False
        second.stop = stop_second

        self.assertFalse(self.adapter.dispose())
        self.assertEqual(requests, [SID, OTHER])
        self.assertIn(SID, self.adapter._records)
        self.assertNotIn(OTHER, self.adapter._records)
        self.assertIsNone(self.manager.get_thread(self.accounts[-1]))

    def test_dispose_stops_owned_orphan_but_never_stops_or_adopts_replacement(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        foreign = SimpleNamespace(reception_mode=MODE, running=True)
        foreign.isRunning = lambda: foreign.running
        foreign.stop = lambda: self.fail("replacement is owned by another runtime")
        self.manager.threads[self.manager.key(self.reference)] = foreign
        self.manager.stop_auto_reply = lambda *_: self.fail("replacement must not reach manager stop")

        self.assertFalse(self.adapter.dispose())
        self.assertFalse(owned.running)
        self.assertTrue(foreign.running)
        self.assertIs(self.adapter._records[SID]["thread"], owned)
        self.assertIs(self.manager.get_thread(self.reference), foreign)
        self.assertEqual(self.flags, [])

    def test_dispose_rechecks_manager_identity_after_owned_stop_callback(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        foreign = SimpleNamespace(reception_mode=MODE, running=True)
        def replace_during_stop():
            owned.running = False
            self.manager.threads[self.manager.key(self.reference)] = foreign
        owned.stop = replace_during_stop
        self.manager.stop_auto_reply = lambda *_: self.fail("late replacement must not be stopped")

        self.assertFalse(self.adapter.dispose())
        self.assertIs(self.manager.get_thread(self.reference), foreign)
        self.assertIs(self.adapter._records[SID]["thread"], owned)

    def test_dispose_can_close_stopped_unknown_worker_but_keeps_dispatch_fact(self):
        self.ready()
        self.channel.meta.update(enabled=True, unverified_dispatch=True,
                                 last_reply_phase="SENT_UNVERIFIED", last_reply_reason="NO_RECEIPT")
        self.assertTrue(self.adapter.dispose())
        self.assertIn(SID, self.adapter._records)
        self.assertIsNone(self.manager.get_thread(self.reference))
        meta = self.adapter.metadata(SID)
        self.assertTrue(meta["unverified_dispatch"])
        self.assertFalse(meta["ready"])
        self.assertFalse(meta["enabled"])
        self.assertEqual(meta["phase"], "SEND_UNVERIFIED")
        self.assertEqual(meta["last_reply_phase"], "SENT_UNVERIFIED")
        self.assertEqual(meta["last_reply_reason"], "NO_RECEIPT")
        self.assertFalse(self.adapter.release_session(SID))
        self.assertFalse(self.adapter.prepare(SID)["started"])
        self.assertFalse(self.adapter.set_enabled(SID, True))
        self.assertTrue(self.adapter.dispose())

    def test_dispose_captures_unknown_reported_while_owned_worker_stops(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        def stop_with_unknown():
            self.channel.meta["unverified_dispatch"] = True
            owned.running = False
        owned.stop = stop_with_unknown
        self.assertTrue(self.adapter.dispose())
        self.assertTrue(self.adapter.metadata(SID)["unverified_dispatch"])
        self.assertFalse(self.adapter.release_session(SID))

    def test_dispose_waits_for_manager_release_after_owned_worker_exits(self):
        self.ready()
        self.adapter._records[SID]["thread"].running = False
        self.manager.stop_ok = False
        self.assertFalse(self.adapter.dispose())
        self.assertIn(SID, self.adapter._records)
        self.manager.stop_ok = True
        self.assertTrue(self.adapter.dispose())
        self.assertNotIn(SID, self.adapter._records)

    def test_dispose_stops_network_even_when_account_flag_write_raises(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        def fail_flags(*_, **__):
            raise RuntimeError("database unavailable")
        self.adapter.account_flags_writer = fail_flags
        self.assertFalse(self.adapter.dispose())
        self.assertFalse(owned.running)
        self.assertIsNone(self.manager.get_thread(self.reference))
        self.assertIn(SID, self.adapter._records)
        self.adapter.account_flags_writer = lambda *_, **__: True
        self.assertTrue(self.adapter.dispose())

    def test_dispose_preserves_record_if_channel_shutdown_state_cannot_be_read(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        self.channel.reception_metadata = lambda: (_ for _ in ()).throw(RuntimeError("unknown state"))
        self.assertFalse(self.adapter.dispose())
        self.assertFalse(owned.running)
        self.assertIn(SID, self.adapter._records)
        self.channel.reception_metadata = lambda: dict(self.channel.meta)
        self.assertTrue(self.adapter.dispose())

    def test_dispose_does_not_call_manager_stop_for_an_unmapped_live_owned_worker(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        self.manager.threads.clear()
        requests = []
        owned.stop = lambda: requests.append("stop")
        self.manager.stop_auto_reply = lambda *_: self.fail("an unmapped worker is not manager-owned")
        self.assertFalse(self.adapter.dispose())
        self.assertEqual(requests, ["stop"])
        self.assertIs(self.adapter._records[SID]["thread"], owned)
        owned.running = False
        self.assertTrue(self.adapter.dispose())
        self.assertNotIn(SID, self.adapter._records)

    def test_stopped_strict_worker_without_executor_cleanup_proof_cannot_be_released(self):
        self.ready()
        owned = self.adapter._records[SID]["thread"]
        owned.running = False
        owned._reception_cleanup_confirmed = False
        self.assertFalse(self.adapter.dispose())
        self.assertFalse(self.adapter.release_session(SID))
        self.assertIn(SID, self.adapter._records)
        self.assertIs(self.manager.get_thread(self.reference), owned)
        self.assertEqual(self.adapter.metadata(SID)["reason"], "CLEANUP_UNCONFIRMED")
        self.assertTrue(self.adapter.metadata(SID)["stop_unverified"])
        owned._reception_cleanup_confirmed = True
        self.assertTrue(self.adapter.dispose())
        self.assertNotIn(SID, self.adapter._records)

    def test_legacy_binding_never_accepts_wrong_platform_or_display_name(self):
        self.assertIsNone(legacy_binding(dict(self.sessions[SID], platform="douyin")))
        self.assertIsNone(legacy_binding(dict(self.sessions[SID], legacy_account="old name")))

    def test_release_only_current_owned_session_and_keeps_unrelated_worker(self):
        self.ready()
        unrelated_key = ("pinduoduo", "other-shop", "other-operator")
        unrelated = SimpleNamespace(reception_mode=MODE, running=True)
        self.manager.threads[unrelated_key] = unrelated
        before = self.adapter._records[SID]["generation"]
        self.assertTrue(self.adapter.release_session(SID))
        self.assertNotIn(SID, self.adapter._records)
        self.assertIs(self.manager.threads[unrelated_key], unrelated)
        self.assertTrue(unrelated.running)
        self.assertFalse(self.channel.meta["enabled"])

    def test_release_is_nonblocking_pending_then_retry_confirms_removal(self):
        self.ready()
        self.manager.stop_ok = False
        before = self.adapter._records[SID]["generation"]
        self.assertFalse(self.adapter.release_session(SID))
        self.assertGreater(self.adapter._records[SID]["generation"], before)
        self.assertEqual(self.adapter.metadata(SID)["phase"], "STOPPING")
        self.assertFalse(self.adapter.metadata(SID)["enabled"])
        self.assertFalse(self.adapter.prepare(SID)["started"])
        self.assertFalse(self.adapter.inspect(SID)["ready"])
        self.manager.stop_ok = True
        self.assertTrue(self.adapter.release_session(SID))
        self.assertNotIn(SID, self.adapter._records)

    def test_release_cannot_erase_unverified_dispatch_after_worker_exits(self):
        self.ready()
        self.channel.meta["unverified_dispatch"] = True
        self.assertFalse(self.adapter.release_session(SID))
        self.assertIn(SID, self.adapter._records)
        self.assertIsNone(self.manager.get_thread(self.reference))
        self.assertTrue(self.adapter.metadata(SID)["unverified_dispatch"])
        self.assertEqual(self.adapter.metadata(SID)["phase"], "SEND_UNVERIFIED")
        self.assertFalse(self.adapter.release_session(SID))
        self.assertFalse(self.adapter.prepare(SID)["started"])
        self.assertFalse(self.adapter.set_enabled(SID, True))
        self.assertEqual(self.manager.starts, 1)

    def test_release_does_not_stop_or_disable_replacement_manager_worker(self):
        self.ready()
        foreign = SimpleNamespace(reception_mode=MODE)
        self.manager.threads[self.manager.key(self.reference)] = foreign
        self.assertFalse(self.adapter.release_session(SID))
        self.assertIs(self.manager.get_thread(self.reference), foreign)
        self.assertEqual(self.flags, [])
        self.assertIn(SID, self.adapter._records)

    def test_release_missing_session_is_idempotent(self):
        self.assertTrue(self.adapter.release_session(SID))
        self.assertEqual(self.flags, [])

    def test_release_requires_account_switch_revocation_confirmation(self):
        self.ready()
        self.adapter.account_flags_writer = lambda *args, **kw: False
        self.assertFalse(self.adapter.release_session(SID))
        self.assertIn(SID, self.adapter._records)
        self.assertFalse(self.channel.meta["enabled"])


if __name__ == "__main__":
    unittest.main()
