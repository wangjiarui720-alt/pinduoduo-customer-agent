"""Production coordinator over pure fakes: no Qt import/app, DB, browser or sockets."""
import ast
import copy
import importlib.util
import math
from pathlib import Path
import re
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("_fleet_reconnect_core", ROOT / "core/reception_fleet.py")
_core = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _core
_spec.loader.exec_module(_core)


class Signal:
    def __init__(self, *_args):
        self.rows = []
    def connect(self, callback):
        self.callback = callback
    def emit(self, value):
        self.rows.append(copy.deepcopy(value))


class Object:
    def __init__(self, *_args):
        pass


class Timer(Object):
    timeout = Signal()
    def setInterval(self, interval):
        self.interval = interval
    def start(self):
        self.running = True
    def stop(self):
        self.running = False


_tree = ast.parse((ROOT / "ui/reception_fleet.py").read_text("utf-8"))
_tree.body = [n for n in _tree.body if not isinstance(n, ast.ImportFrom) or n.module not in
              {"PyQt6.QtCore", "core.reception_fleet"}]
_scope = {"QObject": Object, "QTimer": Timer, "pyqtSignal": Signal,
          "ReceptionFleet": _core.ReceptionFleet, "FLEET_REASONS": _core.FLEET_REASONS}
exec(compile(_tree, str(ROOT / "ui/reception_fleet.py"), "exec"), _scope)
Coordinator = _scope["ReceptionFleetCoordinator"]


def record(sid, shop=None, user=None, platform="douyin"):
    return {"session_id": sid, "platform": platform, "shop_id": shop or "shop-" + sid,
            "user_id": user or "user-" + sid, "profile_dir": "profiles/" + sid,
            "identity_verified": True, "auto_reply_enabled": False, "ai_enabled": False}


class Registry:
    def __init__(self, records):
        self.records = {r["session_id"]: r for r in records}
        self.writes, self.hook = [], None
    def get(self, sid):
        return self.records.get(sid)
    def list_sessions(self):
        return list(self.records.values())
    def set_reply_policy(self, sid, **policy):
        self.writes.append((sid, policy))
        self.records[sid].update(policy)
        if self.hook:
            self.hook(sid, policy)


class _DouyinShell:
    """douyin 槽能力声明：intent 链驱动（reconnect 语义依赖 _intents）。"""
    platform = "douyin"
    uses_intent = True
    supports_page_resume = True
    supports_receipt_resume = False
    pilot_enforced = True
    legacy_titan_intents = False
    def __init__(self, inner):
        self._inner = inner
    def __getattr__(self, name):
        return getattr(self._inner, name)


class _PddShell:
    """pinduoduo 槽能力声明：pending 重探测（embedded 无 Titan intent 链）。"""
    platform = "pinduoduo"
    uses_intent = False
    supports_page_resume = False
    supports_receipt_resume = True
    pilot_enforced = False
    legacy_titan_intents = True
    def __init__(self, inner):
        self._inner = inner
    def __getattr__(self, name):
        return getattr(self._inner, name)


class Adapter:
    # 2026-11-18 P0 泛化配套：Coordinator 按 adapter 能力声明驱动
    # intent/自愈/pilot 行为。fake adapter 装进 douyin/pinduoduo 两个槽时
    # 用 shell 声明各自平台语义（douyin=intent 链，pdd=pending 重探测）。
    def __init__(self, harness):
        self.h = harness
        self.prepares, self.enables, self.runs = [], [], {}
        self.ready, self.states = {}, {}
        self.prepare_hook = self.inspect_hook = self.enable_hook = None
        self.prepare_result = True
    def prepare(self, sid):
        self.prepares.append(sid)
        if self.prepare_hook:
            self.prepare_hook(sid)
        return self.prepare_result
    def inspect(self, sid):
        if self.inspect_hook:
            self.inspect_hook(sid)
        return {**self.h.registry.get(sid), "ready": self.ready.get(sid, True), "can_send": True}
    def set_enabled(self, sid, enabled):
        self.enables.append((sid, enabled))
        self.h.registry.set_reply_policy(sid, auto_reply_enabled=enabled)
        old = self.states.get(sid, {})
        reason = old.get("reason") if not enabled and old.get("reason") == "SOURCE_NOT_READY" else "BACKEND_READY" if enabled else "EXPLICIT_PAUSE"
        self.states[sid] = {**old, "enabled": enabled, "ready": enabled,
            "phase": "RUNNING" if enabled else "PAUSED", "reason": reason, "in_flight": 0}
        if enabled:
            self.runs[sid] = self.runs.get(sid, 0) + 1
        if self.enable_hook:
            self.enable_hook(sid, enabled)
        return True
    def metadata(self, sid):
        state = copy.deepcopy(self.states.get(sid, {"enabled": False, "ready": False,
            "phase": "OFF", "reason": "NOT_ENABLED", "in_flight": 0}))
        state.update(unverified_dispatch=self.h.unknown.get(sid, False),
                     dispatch_pending=self.h.confirming.get(sid, False))
        return state
    def backend_session_binding(self, sid):
        return self.inspect(sid)
    def dispose(self):
        return True


class Harness:
    def __init__(self, records=None):
        self.now = 0.0
        self.registry = Registry(records or [record("a"), record("b")])
        self.source, self.unknown, self.confirming, self.shutdown = {}, {}, {}, {}
        self.host = NS(registry=self.registry, _disposed=False, _deleting_sessions=set(),
            account_states={}, browsers={}, _identity_epochs={})
        self.host.store_source = NS(metadata=lambda sid: copy.deepcopy(self.source.get(sid, {})))
        self.host.auto_controller = NS(shutdown_state=self.shutdown_state,
            has_unverified_dispatch=lambda sid: self.unknown.get(sid, False), _epochs={},
            core=NS(store_guarded=lambda _platform, _shop: False))
        for sid in self.registry.records:
            self.host.account_states[sid] = "verified"
            self.host._identity_epochs[sid] = 1
            self.host.auto_controller._epochs[sid] = 1
            page = object()
            self.host.browsers[sid] = NS(view=NS(page=lambda page=page: page), profile=object())
            self.source[sid] = {"cleanup_done": True, "cleanup_confirmed": True,
                "binary_cleanup_done": True, "binary_cleanup_confirmed": True}
        self.adapter = Adapter(self)
        self.c = Coordinator(self.host, pdd_adapter=self.adapter, clock=lambda: self.now,
                             timeout=5.0, autostart=False)
        # The coordinator now builds its own PinduoduoFleetAdapter; inject the
        # shared fake adapter into both platform slots through platform shells
        # that declare the capability matrix each platform expects.
        self.c.adapters["douyin"] = _DouyinShell(self.adapter)
        self.c.adapters["pinduoduo"] = _PddShell(self.adapter)
        self.c.fleet.adapters["douyin"] = self.c.adapters["douyin"]
        self.c.fleet.adapters["pinduoduo"] = self.c.adapters["pinduoduo"]
    def shutdown_state(self, sid):
        return {"enabled": self.adapter.metadata(sid)["enabled"], "pending": False,
            "in_flight": False, "unverified_dispatch": self.unknown.get(sid, False),
            **self.shutdown.get(sid, {})}
    def start(self, ids=None):
        return self.c.start(["a"] if ids is None else ids)
    def retire(self, sid="a", reason="SOCKET_DISCONNECTED", sequence=1):
        self.adapter.states[sid] = {"enabled": False, "ready": False, "phase": "PAUSED",
            "reason": "SOURCE_NOT_READY", "in_flight": 0}
        cause = {"schema_version": 1, "retire_sequence": sequence, "reason": reason,
            **dict.fromkeys(("lease_present", "core_lease_same", "owner_epoch_same", "document_epoch_same",
                            "core_owner_epoch_same", "core_document_epoch_same"), True)}
        self.source[sid]["ownership_diagnostics"] = {"last_active_retire": {"run_active": True,
            "run_acknowledged": True, "proof_failure": "CONTEXT_MISSING", "observer_context_retire": cause}}
    def finish_retry(self):
        self.c.tick()
        self.now += 2.0
        self.c.tick()  # prepare
        return self.c.tick()  # inspect and original fleet admission


class FleetReconnectTests(unittest.TestCase):
    def test_reconnect_is_not_complete_until_new_source_baseline_is_ready(self):
        h = Harness()
        h.start()
        h.retire(reason="ACCOUNT_CHECK_TIMEOUT")
        def starting(sid, enabled):
            if enabled:
                h.adapter.states[sid].update(ready=False, phase="STARTING", reason="BASELINE_PENDING")
        h.adapter.enable_hook = starting
        pending = h.finish_retry()["stores"]["a"]
        self.assertTrue(pending["requested"])
        self.assertFalse(pending["ready"])
        self.assertTrue(pending["reconnecting"])
        self.assertNotEqual(pending["recovery_phase"], "ACTIVE")
        h.c.tick()
        self.assertTrue(h.c._intents["a"]["recovering"])
        h.adapter.states["a"].update(ready=True, phase="RUNNING", reason="BACKEND_READY")
        ready = h.c.tick()["stores"]["a"]
        self.assertTrue(ready["ready"])
        self.assertFalse(ready["reconnecting"])

    def test_reconnect_startup_loss_retries_only_after_confirmed_cleanup(self):
        h = Harness()
        h.start()
        h.retire(reason="ACCOUNT_CHECK_TIMEOUT")
        def starting(sid, enabled):
            if enabled:
                h.adapter.states[sid].update(ready=False, phase="STARTING", reason="BASELINE_PENDING")
        h.adapter.enable_hook = starting
        h.finish_retry()
        h.retire(reason="ACCOUNT_CHECK_TIMEOUT", sequence=2)
        h.source["a"]["ownership_diagnostics"]["last_active_retire"]["run_acknowledged"] = False
        h.source["a"].update(cleanup_done=False, cleanup_confirmed=False)
        waiting = h.c.tick()["stores"]["a"]
        self.assertTrue(waiting["desired"])
        self.assertEqual(waiting["recovery_phase"], "WAIT_CLEANUP")
        self.assertEqual(h.adapter.runs["a"], 2)
        h.source["a"].update(cleanup_done=True, cleanup_confirmed=True)
        h.adapter.enable_hook = None
        ready = h.finish_retry()["stores"]["a"]
        self.assertTrue(ready["ready"])
        self.assertEqual(h.adapter.runs["a"], 3)

    def test_ready_probe_waiting_for_stop_proof_expires_and_gets_a_fresh_probe(self):
        h = Harness()
        stopped = []
        h.adapter.stop_runtime = stopped.append
        h.start(["a", "b"])
        h.retire()
        h.c.tick()
        h.now = 2.0
        h.c.tick()  # Recovery prepared a new probe while stop proof was clean.
        original_probe = h.c._pending_tokens["a"]
        h.source["a"].update(cleanup_done=False, cleanup_confirmed=False)
        waiting = h.c.tick()["stores"]["a"]
        self.assertEqual(waiting["recovery_phase"], "WAIT_CLEANUP")
        self.assertIs(h.c._pending_tokens["a"], original_probe)

        stopped.clear()
        h.now += h.c.timeout + 1
        h.c.tick()
        self.assertNotIn("a", h.c._pending)
        self.assertNotIn("a", h.c._pending_tokens)
        self.assertEqual(stopped, ["a"])
        intent = h.c._intents["a"]
        self.assertTrue(intent["desired"])
        self.assertEqual(h.adapter.runs, {"a": 1, "b": 1})

        h.now = intent["next_retry"] + 1
        h.c.tick()
        self.assertNotIn("a", h.c._pending_tokens)
        h.source["a"].update(cleanup_done=True, cleanup_confirmed=True)
        h.c.tick()
        self.assertIsNot(h.c._pending_tokens["a"], original_probe)
        self.assertEqual(h.adapter.prepares.count("a"), 3)
        states = h.c.tick()["stores"]
        self.assertTrue(states["a"]["ready"])
        self.assertTrue(states["b"]["ready"])
        self.assertEqual(h.adapter.runs, {"a": 2, "b": 1})

    def test_expiring_probe_cannot_replace_an_operator_pause_during_cleanup(self):
        h = Harness()
        h.start()
        h.retire()
        h.c.tick()
        h.now = 2.0
        h.c.tick()
        h.source["a"].update(cleanup_done=False, cleanup_confirmed=False)

        def pause_during_stop(sid):
            h.c.pause([sid])
            raise RuntimeError("old stop no longer owns this admission")

        h.adapter.stop_runtime = pause_during_stop
        h.now += h.c.timeout + 1
        h.c.tick()
        self.assertIn("a", h.c._explicit_pause)
        self.assertNotIn("a", h.c._blocked)
        self.assertNotIn("a", h.c._pending_tokens)
        h.now += 31
        h.source["a"].update(cleanup_done=True, cleanup_confirmed=True)
        self.assertFalse(h.c.tick()["stores"]["a"]["desired"])
        self.assertEqual(h.adapter.runs["a"], 1)

    def test_failed_reconnect_enable_keeps_intent_but_waits_for_cleanup(self):
        h = Harness()
        h.start()
        h.retire(reason="ACCOUNT_CHECK_TIMEOUT")
        def failing(sid, enabled):
            if enabled:
                raise RuntimeError("injected enable failure")
        h.adapter.enable_hook = failing
        waiting = h.finish_retry()["stores"]["a"]
        self.assertTrue(waiting["desired"])
        self.assertTrue(waiting["reconnecting"])
        self.assertFalse(waiting["enabled"])
        self.assertEqual(waiting["recovery_reason"], "RECOVERY_RETRY_FAILED")
        attempts = h.adapter.runs["a"]
        h.source["a"].update(cleanup_done=False, cleanup_confirmed=False)
        h.now += 31
        h.c.tick()
        self.assertEqual(h.adapter.runs["a"], attempts)
        h.source["a"].update(cleanup_done=True, cleanup_confirmed=True)
        h.adapter.enable_hook = None
        ready = h.finish_retry()["stores"]["a"]
        self.assertTrue(ready["ready"])

    def _rejected_saved_douyin_start(self):
        shop = record("a")
        shop.update(auto_reply_enabled=True, ai_enabled=True)
        h = Harness([shop])

        def reject_source(sid, enabled):
            if enabled:
                h.source[sid].update(cleanup_done=False, cleanup_confirmed=False)
            h.adapter.states[sid].update(enabled=False, ready=False, phase="PAUSED",
                                         reason="SOURCE_START_REJECTED")

        h.adapter.enable_hook = reject_source
        return h, h.start()["stores"]["a"]

    def test_saved_douyin_start_rejection_defers_for_cleanup_then_readmits(self):
        h, waiting = self._rejected_saved_douyin_start()
        self.assertTrue(waiting["desired"])
        self.assertTrue(waiting["reconnecting"])
        self.assertEqual(waiting["recovery_phase"], "RETRY_WAIT")
        self.assertFalse(h.c._intents["a"]["admitted"])
        self.assertEqual(h.adapter.runs["a"], 1)

        h.now = 30
        h.c.tick()
        self.assertEqual(h.adapter.runs["a"], 1)
        self.assertEqual(h.adapter.prepares.count("a"), 1)
        h.source["a"].update(cleanup_done=True, cleanup_confirmed=True)
        h.adapter.enable_hook = None
        ready = h.finish_retry()["stores"]["a"]
        self.assertTrue(ready["ready"])
        self.assertEqual(h.adapter.runs["a"], 2)

    def test_saved_start_retry_cannot_override_pause_unknown_send_or_owner_change(self):
        for obstruction in ("pause", "unknown_send", "owner_change"):
            with self.subTest(obstruction=obstruction):
                h, _ = self._rejected_saved_douyin_start()
                h.source["a"].update(cleanup_done=True, cleanup_confirmed=True)
                h.adapter.enable_hook = None
                if obstruction == "pause":
                    h.c.pause(["a"])
                elif obstruction == "unknown_send":
                    h.unknown["a"] = True
                else:
                    h.host._identity_epochs["a"] += 1
                h.now = 30.0
                self.assertFalse(h.c.tick()["stores"]["a"]["desired"])
                self.assertEqual(h.adapter.runs["a"], 1)

    def test_saved_start_retry_uses_native_only_cleanup_proof(self):
        h, _ = self._rejected_saved_douyin_start()
        source = h.source["a"]
        source.pop("binary_cleanup_done")
        source.pop("binary_cleanup_confirmed")
        source.update(cleanup_done=True, cleanup_confirmed=True)
        h.now = 5.0
        self.assertEqual(h.c.tick()["stores"]["a"]["recovery_reason"], "WAIT_CLEANUP")
        self.assertEqual(h.adapter.runs["a"], 1)
        source["cleanup_requires_binary"] = False
        h.adapter.enable_hook = None
        self.assertTrue(h.finish_retry()["stores"]["a"]["ready"])
        self.assertEqual(h.adapter.runs["a"], 2)

    def test_native_cleanup_marker_cannot_override_an_unconfirmed_binary_stop(self):
        h, _ = self._rejected_saved_douyin_start()
        h.source["a"].update(cleanup_done=True, cleanup_confirmed=True,
                             cleanup_requires_binary=False,
                             binary_cleanup_done=True, binary_cleanup_confirmed=False)
        h.now = 5.0
        state = h.c.tick()["stores"]["a"]
        self.assertEqual(state["recovery_reason"], "RECOVERY_CLEANUP_UNCONFIRMED")
        self.assertEqual(h.adapter.runs["a"], 1)

    def test_initial_baseline_wait_uses_one_deadline(self):
        h = Harness()

        def wait_for_baseline(sid, enabled):
            if enabled:
                h.adapter.states[sid].update(ready=False, phase="STARTING", reason="BASELINE_PENDING")

        h.adapter.enable_hook = wait_for_baseline
        pending = h.start()["stores"]["a"]
        self.assertTrue(pending["desired"])
        self.assertEqual(pending["recovery_phase"], "PREPARING")
        h.now = 299.0
        self.assertTrue(h.c.tick()["stores"]["a"]["desired"])
        h.now = 301.0
        expired = h.c.tick()["stores"]["a"]
        self.assertFalse(expired["desired"])
        self.assertEqual(expired["recovery_reason"], "RECOVERY_BACKEND_STALLED")
        self.assertEqual(h.adapter.runs["a"], 1)

    def test_failed_enable_backoff_cannot_bypass_unknown_send_or_failed_cleanup(self):
        for blocker in ("unknown_send", "cleanup_failed", "manual_pause"):
            with self.subTest(blocker=blocker):
                h = Harness()
                h.start()
                h.retire(reason="ACCOUNT_CHECK_TIMEOUT")
                def failing(sid, enabled):
                    if enabled:
                        raise RuntimeError("injected enable failure")
                h.adapter.enable_hook = failing
                h.finish_retry()
                attempts = h.adapter.runs["a"]
                if blocker == "unknown_send":
                    h.unknown["a"] = True
                elif blocker == "cleanup_failed":
                    h.source["a"].update(cleanup_done=True, cleanup_confirmed=False)
                else:
                    h.c.pause(["a"])
                h.adapter.enable_hook = None
                h.now += 31
                state = h.c.tick()["stores"]["a"]
                self.assertFalse(state["desired"])
                self.assertEqual(h.adapter.runs["a"], attempts)

    def test_stop_unverified_entry_unlocks_for_readmission_once_guard_settles(self):
        # 漏回复死锁修复（2026-11-14）：一次停不干净的停用把 core entry 封在
        # STOP_UNVERIFIED，此后每轮自愈准入都在 core enable 的锁定检查弹回
        # ——店铺对买家消息永久沉默直到重启进程。durable 守卫已按 TTL 清空
        # 且非操作员显式暂停时，自愈先补一次确认停（此时必然干净确认，同
        # pdd 迟到回执的解锁模式）解锁 entry，再走正常准入（全新 preflight
        # 与发送前 replyable 重核，防重复回复保证不变）。
        h = Harness()
        h.start()
        h.c.fleet.disable(['a'])
        h.c.fleet._entries['a'].phase = 'STOP_UNVERIFIED'
        enables_before = len(h.adapter.enables)
        h.now += 31.0
        h.c.tick()
        self.assertNotEqual(h.c.fleet._entries['a'].phase, 'STOP_UNVERIFIED')
        h.now += 2.0
        h.c.tick()  # prepare
        h.c.tick()  # inspect 与重新准入
        self.assertIn(('a', True), h.adapter.enables[enables_before:])

    def test_default_off_saved_switches_cannot_create_desired(self):
        h = Harness()
        h.registry.records["a"].update(auto_reply_enabled=True, ai_enabled=True)
        h.c.tick()
        self.assertFalse(h.c.desired("a"))
        self.assertEqual(h.adapter.enables, [])
        self.assertEqual(h.registry.writes, [])
        with self.assertRaises(ValueError):
            h.c.set_enabled("a", 1)

    def test_five_transient_causes_reenter_original_enable_with_new_run_only(self):
        for reason in _scope["TRANSIENT_RETIRE_REASONS"]:
            with self.subTest(reason=reason):
                h = Harness()
                h.start()
                h.retire(reason=reason)
                waiting = h.c.tick()["stores"]["a"]
                self.assertTrue(waiting["desired"])
                self.assertTrue(waiting["reconnecting"])
                self.assertFalse(waiting["enabled"])
                self.assertEqual(waiting["phase"], "RECONNECTING")
                state = h.finish_retry()["stores"]["a"]
                self.assertTrue(state["enabled"])
                self.assertFalse(state["reconnecting"])
                self.assertEqual(h.adapter.runs["a"], 2)
                self.assertEqual(h.adapter.prepares.count("a"), 2)
                self.assertEqual(state["retry_count"], 1)

    def test_missing_stale_document_and_changed_epoch_evidence_never_recover(self):
        for change in ("missing", "stale", "DOCUMENT_CHANGED", "OWNERSHIP_CHANGED", "arbitrary",
                       "epoch_false", "unacknowledged", "wrong_schema"):
            with self.subTest(change=change):
                h = Harness()
                h.start()
                h.retire(reason=change if change.isupper() else "SOCKET_ERROR")
                row = h.source["a"]["ownership_diagnostics"]["last_active_retire"]
                cause = row["observer_context_retire"]
                if change == "missing":
                    del row["observer_context_retire"]
                elif change == "stale":
                    h.c._intents["a"]["retire_sequence"] = 1
                elif change == "arbitrary":
                    cause["reason"] = "UNREPORTED"
                elif change == "epoch_false":
                    cause["document_epoch_same"] = False
                elif change == "unacknowledged":
                    row["run_acknowledged"] = False
                elif change == "wrong_schema":
                    cause["schema_version"] = 2
                h.finish_retry()
                # 2026-11-15 强制接管语义：无效 cause 的原 intent 被
                # RECOVERY_CAUSE_REJECTED 拒绝（证据校验不放宽），随后由
                # restore 扫描重新走完整预检准入——新 intent 从零预检，
                # 不沿用旧 run 续命。
                self.assertEqual(h.adapter.runs["a"], 2)
                self.assertTrue(h.c.desired("a"))
                self.assertEqual(h.c._intents["a"]["attempts"], 0)

    def test_one_store_reconnect_preserves_other_running_store(self):
        h = Harness()
        h.start(["a", "b"])
        h.retire()
        state = h.c.tick()
        self.assertTrue(state["stores"]["b"]["enabled"])
        self.assertEqual(state["ready"], 1)
        self.assertEqual(state["reconnecting"], 1)
        h.finish_retry()
        self.assertEqual(h.adapter.runs, {"a": 2, "b": 1})
        self.assertNotIn(("b", False), h.adapter.enables)

    def test_cleanup_controller_pending_and_unknown_proofs_are_strict(self):
        for mode in ("pending", "in_flight", "enabled", "missing", "source_pending",
                     "binary_pending", "source_unknown", "binary_unknown", "dispatch_unknown"):
            with self.subTest(mode=mode):
                h = Harness()
                h.start()
                h.retire()
                if mode in {"pending", "in_flight", "enabled"}:
                    h.shutdown["a"] = {mode: True}
                elif mode == "missing":
                    h.host.auto_controller.shutdown_state = lambda _sid: {}
                elif mode == "dispatch_unknown":
                    h.unknown["a"] = True
                else:
                    prefix = "binary_" if mode.startswith("binary") else ""
                    h.source["a"][prefix + "cleanup_confirmed"] = False
                    h.source["a"][prefix + "cleanup_done"] = mode.endswith("unknown")
                h.finish_retry()
                if mode == "dispatch_unknown":
                    # unknown 会传染 source inspect：restore 扫描无法准入，
                    # intent 被拒后店保持 OFF，等证据恢复。
                    self.assertEqual(h.adapter.runs["a"], 1)
                    self.assertFalse(h.c.desired("a"))
                elif mode in {"missing", "source_unknown", "binary_unknown"}:
                    # proof 严格性保留：cleanup 证据缺失/未知的原 intent 被
                    # proof 校验拒绝，随后 restore 扫描重新走完整预检准入
                    # （强制接管），新 intent 从零预检，不沿用旧 run 续命。
                    self.assertEqual(h.adapter.runs["a"], 2)
                    self.assertTrue(h.c.desired("a"))
                    self.assertEqual(h.c._intents["a"]["attempts"], 0)
                else:
                    self.assertEqual(h.adapter.runs["a"], 1)
                    self.assertTrue(h.c.desired("a"))
                    h.shutdown["a"] = {}
                    h.source["a"].update(cleanup_done=True, cleanup_confirmed=True,
                        binary_cleanup_done=True, binary_cleanup_confirmed=True)
                    h.c.tick()
                    h.c.tick()
                    self.assertEqual(h.adapter.runs["a"], 2)

    def test_manual_pause_ai_off_delete_and_dispose_revoke_intent(self):
        for action in ("pause", "switch", "ai", "delete", "dispose"):
            with self.subTest(action=action):
                h = Harness()
                h.start()
                h.retire()
                h.c.tick()
                if action == "pause":
                    h.c.pause(["a"])
                elif action == "switch":
                    h.c.set_enabled("a", False)
                elif action == "ai":
                    h.c.set_ai_enabled("a", False)
                elif action == "delete":
                    h.host._deleting_sessions.add("a")
                else:
                    h.c.dispose()
                h.now = 100
                h.c.tick()
                h.c.tick()
                self.assertFalse(h.c.desired("a"))
                self.assertEqual(h.adapter.runs["a"], 1)

    def test_canonical_profile_page_identity_and_controller_epoch_changes_block(self):
        for field in ("shop_id", "user_id", "profile_dir", "identity_verified", "page", "browser",
                      "identity_epoch", "controller_epoch", "ai_external", "expired"):
            with self.subTest(field=field):
                h = Harness()
                h.start()
                h.retire()
                h.c.tick()
                if field in {"shop_id", "user_id", "profile_dir"}:
                    h.registry.records["a"][field] += "-changed"
                elif field == "identity_verified":
                    h.registry.records["a"][field] = False
                elif field == "page":
                    h.host.browsers["a"].view.page = lambda: object()
                elif field == "browser":
                    h.host.browsers["a"] = NS(view=NS(page=lambda: object()), profile=object())
                elif field == "identity_epoch":
                    h.host._identity_epochs["a"] += 1
                elif field == "controller_epoch":
                    h.host.auto_controller._epochs["a"] += 1
                elif field == "ai_external":
                    h.registry.records["a"]["ai_enabled"] = False
                else:
                    h.host.account_states["a"] = "expired"
                h.now = 10
                h.c.tick()
                self.assertFalse(h.c.desired("a"))
                self.assertEqual(h.adapter.runs["a"], 1)

    def test_non_source_failures_never_auto_rebuild(self):
        for mode in ("FOCUS_RECHECK_REJECTED", "JVE_REJECTED", "CONTROLLER_FAILED"):
            with self.subTest(mode=mode):
                r = record("a", platform="douyin")
                h = Harness([r])
                h.start()
                h.retire()
                h.adapter.states["a"]["reason"] = mode
                # Coordinator-side failures leave the source not ready; the
                # restore scan's inspect must fail so it never re-admits.
                h.adapter.ready["a"] = False
                h.finish_retry()
                self.assertEqual(h.adapter.runs["a"], 1)
                # 2026-11-14 起恢复 intent 在重接入失败时退避重试
                # （_retry_later），不再静默判死——店保持期望开启，
                # inspect 恢复后自动重试。
                self.assertTrue(h.c.desired("a"))

    def test_embedded_pinduoduo_self_heals_after_transient_source_stop(self):
        # Embedded pinduoduo (no legacy guard) is exactly like douyin: a
        # page-healthy store that was transiently stopped is re-admitted by the
        # source restore scan once inspect passes again.
        h = Harness([record("a", platform="pinduoduo")])
        h.start()
        h.retire()
        h.finish_retry()
        self.assertEqual(h.adapter.runs["a"], 2)
        self.assertTrue(h.c.desired("a"))

    def test_page_resume_expiry_returns_self_heal_to_restore_scan(self):
        """页面重载许可到期必须把自愈资格交还重准入扫描（2026-11-13
        「只能重启才恢复」第二例）：准入成功后 _restore_at 已 pop，页面
        重载许可（发放时 _cancel_intent）是恢复的唯一载体；许可到期若
        不重新排队 _restore_at，重准入扫描（for sid in self._restore_at）
        永远看不到该店，intent 又已 desired=False——页面哪怕 10 分钟后
        恢复也没人再去准入，店铺只能重启才能恢复。"""
        h = Harness()
        h.start()
        self.assertEqual(h.adapter.runs["a"], 1)
        # 死锁现场：页面重载许可已发放（intent 被取消 desired=False，
        # runtime 已暂停），_restore_at 已被准入成功时清空，许可 deadline
        # 即将到期，页面尚未恢复（inspect ready=False）。
        h.adapter.ready["a"] = False
        h.adapter.states["a"].update(enabled=False, ready=False,
            phase="PAUSED", reason="EXPLICIT_PAUSE")
        h.c._page_resumes["a"] = dict(
            binding=h.c._binding("a"), owner=h.c._owner_signature("a"),
            document="9", deadline=h.now + 120.0,
            identity_timeout=False, identity_refreshed=False)
        h.c._cancel_intent("a", "PAGE_RELOADING", phase="PREPARING")
        h.c._restore_at.pop("a", None)
        h.now += 130.0  # 许可 deadline（120s）到期
        h.c.tick()
        # 修复后：许可到期终止时必须重新排队自愈重试。
        self.assertNotIn("a", h.c._page_resumes)
        self.assertIn("a", h.c._restore_at)
        self.assertAlmostEqual(h.c._restore_at["a"], h.now + 30.0)
        # 页面恢复 ready：重准入扫描 30s 后自然准入。
        h.adapter.ready["a"] = True
        h.now += 30.0
        h.c.tick()
        for _ in range(4):
            h.now += 2.0
            h.c.tick()
        self.assertGreater(h.adapter.runs.get("a", 0), 1)

    def test_same_shop_standby_cannot_steal_offline_desired_seat(self):
        h = Harness([record("a", "same", "first"), record("b", "same", "backup")])
        h.start()
        h.retire()
        h.c.tick()
        state = h.c.start(["b"])
        self.assertEqual(state["stores"]["b"]["reason"], "SHOP_ALREADY_ACTIVE")
        self.assertNotIn(("b", True), h.adapter.enables)
        h.finish_retry()
        self.assertTrue(h.c.desired("a"))
        self.assertEqual(h.adapter.runs, {"a": 2})

    def test_reentrant_prepare_pause_cancels_old_pending_generation(self):
        h = Harness()
        h.adapter.prepare_hook = lambda sid: h.c.pause([sid])
        h.start()
        self.assertFalse(h.c.desired("a"))
        self.assertNotIn("a", h.c._pending)
        self.assertNotIn(("a", True), h.adapter.enables)

    def test_reentrant_retry_inspection_pause_does_not_admit_old_run(self):
        h = Harness()
        h.start()
        h.retire()
        h.c.tick()
        h.now = 2
        h.c.tick()
        h.adapter.inspect_hook = lambda sid: h.c.pause([sid])
        h.c.tick()
        self.assertFalse(h.c.desired("a"))
        self.assertEqual(h.adapter.runs["a"], 1)
        self.assertFalse(h.registry.records["a"]["auto_reply_enabled"])

    def test_reentrant_preference_pause_revokes_before_backend_enable(self):
        h = Harness()
        def pause(sid, policy):
            if policy.get("ai_enabled") is True:
                h.registry.hook = None
                h.c.pause([sid])
        h.registry.hook = pause
        h.start()
        self.assertFalse(h.c.desired("a"))
        self.assertFalse(h.registry.records["a"]["auto_reply_enabled"])
        self.assertNotIn(("a", True), h.adapter.enables)

    def test_enable_callback_pause_then_explicit_start_has_fresh_generation(self):
        h = Harness()
        def pause(sid, enabled):
            if enabled:
                h.adapter.enable_hook = None
                h.c.pause([sid])
        h.adapter.enable_hook = pause
        h.start()
        old = h.c._intents["a"]["generation"]
        self.assertFalse(h.c.desired("a"))
        self.assertFalse(h.c.store_metadata("a")["enabled"])
        h.start()
        self.assertGreater(h.c._intents["a"]["generation"], old)
        self.assertTrue(h.c.desired("a"))
        self.assertTrue(h.c.store_metadata("a")["enabled"])

    def test_retry_prepare_failure_uses_bounded_backoff_without_tick_spin(self):
        h = Harness()
        h.start()
        h.retire()
        h.c.tick()
        h.adapter.prepare_result = False
        h.now = 2
        h.c.tick()
        count = len(h.adapter.prepares)
        for _ in range(10):
            h.c.tick()
        self.assertEqual(len(h.adapter.prepares), count)
        self.assertEqual(h.c.store_metadata("a")["retry_in_seconds"], 4)
        for advance in (4, 8, 16, 30):
            h.now += advance
            h.c.tick()
        self.assertLessEqual(h.c.store_metadata("a")["retry_in_seconds"], 30)
        self.assertTrue(h.c.desired("a"))
        self.assertEqual(h.adapter.runs["a"], 1)

    def test_recovery_proof_callbacks_cannot_prepare_after_synchronous_pause(self):
        for callback in ("shutdown", "source", "runtime"):
            with self.subTest(callback=callback):
                h = Harness()
                h.start()
                h.retire()
                h.c.tick()
                h.now = 2
                before = list(h.adapter.prepares)
                if callback == "shutdown":
                    original = h.host.auto_controller.shutdown_state
                    def read(sid):
                        result = original(sid)
                        h.c.pause([sid])
                        return result
                    h.host.auto_controller.shutdown_state = read
                elif callback == "source":
                    original = h.host.store_source.metadata
                    def read(sid):
                        result = original(sid)
                        h.c.pause([sid])
                        return result
                    h.host.store_source.metadata = read
                else:
                    original = h.adapter.metadata
                    def read(sid):
                        result = original(sid)
                        h.c.pause([sid])
                        return result
                    h.adapter.metadata = read
                h.c.tick()
                self.assertFalse(h.c.desired("a"))
                self.assertEqual(h.adapter.prepares, before)
                self.assertNotIn("a", h.c._pending_tokens)
                self.assertNotIn("a", h.c._pending)
                self.assertEqual(h.adapter.runs["a"], 1)

    def test_preference_callback_cannot_adopt_changed_canonical_or_profile(self):
        for field in ("shop_id", "user_id", "profile_dir"):
            with self.subTest(field=field):
                h = Harness()
                frozen = h.c._binding("a")
                def change(sid, policy):
                    if policy.get("ai_enabled") is True:
                        h.registry.records[sid][field] += "-changed"
                        h.registry.hook = None
                h.registry.hook = change
                h.start()
                self.assertFalse(h.c.desired("a"))
                self.assertFalse(h.c.store_metadata("a")["enabled"])
                self.assertNotIn(("a", True), h.adapter.enables)
                self.assertEqual(h.c._intents["a"]["binding"], frozen)
                # Fault teardown no longer rewrites the saved preference: the
                # shop stays off for this process (asserted above), but the
                # self-heal scan may re-admit it once the fault clears.
                self.assertTrue(h.registry.records["a"]["auto_reply_enabled"])

    def test_enable_callback_cannot_adopt_changed_canonical_or_profile(self):
        for field in ("shop_id", "user_id", "profile_dir"):
            with self.subTest(field=field):
                h = Harness()
                frozen = h.c._binding("a")
                def change(sid, enabled):
                    if enabled:
                        h.registry.records[sid][field] += "-changed"
                        h.adapter.enable_hook = None
                h.adapter.enable_hook = change
                h.start()
                self.assertFalse(h.c.desired("a"))
                self.assertFalse(h.c.store_metadata("a")["enabled"])
                self.assertEqual(h.c._intents["a"]["binding"], frozen)
                self.assertFalse(h.registry.records["a"]["auto_reply_enabled"])

    def test_normal_committed_confirmation_wait_keeps_desired_run(self):
        h = Harness()
        h.start()
        h.unknown["a"] = True
        h.confirming["a"] = True
        # The core delivery-pending contract is independently tested by Root.
        # Isolate coordinator behavior from that simultaneously edited method.
        h.c.fleet.reconcile = lambda: h.c.fleet.metadata()
        h.c.tick()
        self.assertTrue(h.c.desired("a"))
        self.assertEqual(h.adapter.runs["a"], 1)
        self.assertNotIn(("a", False), h.adapter.enables)
        h.confirming["a"] = False
        h.c.tick()
        self.assertFalse(h.c.desired("a"))
        self.assertNotIn(("a", True), h.adapter.enables[1:])


if __name__ == "__main__":
    unittest.main(verbosity=2)
