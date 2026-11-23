"""Unacknowledged cache race only; fake owned page/core, no sockets or sends."""
import copy
from types import SimpleNamespace as NS
import unittest

from tests.test_reception_fleet_reconnect import Harness
from tests import test_reception_store_dual_source as dual


def cache_blocked(**changes):
    return dict(status="BLOCKED", account_verified=True, document_matches=True,
        source_verified=False, active=False, loaded_id_exclusion_verified=False,
        loaded_id_count=0, event=None, diagnostics=["CDP_JOIN_CACHE_NOT_READY"], **changes)


class StartupCacheSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dual.StoreDualSourceTests.setUpClass()

    def fixture(self):
        fixture = dual.StoreDualSourceTests("test_default_off_and_shared_capability_do_not_arm_or_start_a_decoder")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f = fixture.f
        f.ready()
        self.assertTrue(f.source.start(f.sid, f.token))
        return f

    def test_exact_start_cache_refusal_has_current_run_proof_but_no_baseline_or_delivery(self):
        f = self.fixture()
        before = f.source.metadata(f.sid)["startup_retry"]
        self.assertFalse(before["cache_rejected_before_baseline"])
        f.respond("start", **cache_blocked())
        blocked = f.source.metadata(f.sid)["startup_retry"]
        self.assertEqual(blocked["run_key"], before["run_key"])
        self.assertEqual(blocked["generation"], before["generation"])
        self.assertTrue(blocked["cache_rejected_before_baseline"])
        self.assertEqual(f.baselines + f.events, [])
        self.assertEqual(f.decoder.all_work, [])
        # Reentrant runtime shutdown is the same cleanup, not a fresh cause.
        f.source.stop(f.sid, f.token)
        f.respond("stop")
        f.source.tick()
        f.respond("preflight")
        self.assertTrue(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
        self.assertEqual(f.source.metadata(f.sid)["reason"], "PREFLIGHT_READY")

    def test_wrong_or_ambiguous_start_result_never_grants_retry(self):
        cases = [dict(status="ERROR"), dict(account_verified=False), dict(document_matches=False),
            dict(document_epoch="999"), dict(active=True), dict(loaded_id_exclusion_verified=True),
            dict(loaded_id_count=1), dict(event={}), dict(diagnostics=[]),
            dict(diagnostics=["CDP_JOIN_SCOPE_CHANGED"]),
            dict(diagnostics=["CDP_JOIN_CACHE_NOT_READY", "CDP_JOIN_SCOPE_CHANGED"]),
            dict(schema_version=2), dict(action="preflight")]
        for changed in cases:
            with self.subTest(changed=changed):
                f = self.fixture()
                value = cache_blocked()
                value.update(changed)
                call = next(c for c in reversed(f.page.calls) if c[0] == "start")
                raw = f.raw(call)
                raw.update(value)
                call[2](raw)
                self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
                self.assertEqual(f.baselines + f.events, [])

    def test_queued_work_acknowledgement_changed_scope_or_deadline_never_grants_retry(self):
        for condition in ("queue", "pending", "joined", "acknowledged", "cut", "identity", "deadline"):
            with self.subTest(condition=condition):
                f = self.fixture()
                ctx = f.source._contexts[f.sid]
                pending = None
                if condition == "queue":
                    ctx.queue.append(object())
                elif condition == "pending":
                    # No real decoder item: keep the proof predicate exercised
                    # while avoiding fake work in the unrelated release path.
                    pending = NS(context=ctx)
                    f.source._binary_pending["fixture"] = pending
                    original = f.source._release
                    f.source._release = lambda item: f.source._binary_pending.pop("fixture", None) if item is pending else original(item)
                elif condition == "joined":
                    ctx.joined.add("fixture")
                elif condition == "acknowledged":
                    ctx.run.acknowledged = True
                elif condition == "cut":
                    ctx.run.cut = 0
                elif condition == "identity":
                    f.host._identity_epochs[f.sid] += 1
                else:
                    f.now += 9
                f.respond("start", **cache_blocked())
                self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
                self.assertEqual(f.baselines + f.events, [])

    def test_new_run_and_new_context_cannot_reuse_cached_start_refusal(self):
        f = self.fixture()
        f.respond("start", **cache_blocked())
        old = copy.deepcopy(f.source.metadata(f.sid)["startup_retry"])
        f.respond("stop")
        f.source.tick()
        f.respond("preflight")
        self.assertTrue(f.source.start(f.sid, object()))
        current = f.source.metadata(f.sid)["startup_retry"]
        self.assertNotEqual(old["run_key"], current["run_key"])
        self.assertFalse(current["cache_rejected_before_baseline"])
        # A successfully acknowledged run must not gain a startup exception
        # when its later poll has the very same diagnostic text.
        f.respond("start")
        f.source.tick()
        f.respond("poll", **cache_blocked())
        self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
        f.respond("stop")
        self.assertTrue(f.attach())
        self.assertIsNone(f.source.metadata(f.sid)["startup_retry"])

    def test_cleanup_failure_or_later_unrelated_failure_revokes_proof(self):
        for condition in ("cleanup", "preflight", "ownership"):
            with self.subTest(condition=condition):
                f = self.fixture()
                f.respond("start", **cache_blocked())
                if condition == "cleanup":
                    f.respond("stop", status="BLOCKED")
                elif condition == "preflight":
                    f.respond("stop")
                    f.source.tick()
                    f.respond("preflight", **cache_blocked())
                else:
                    f.source._retire(f.sid, f.source._contexts[f.sid], "SCOPE_CHANGED")
                self.assertFalse(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])

    def test_synchronous_start_refusal_never_reports_started(self):
        fixture = dual.StoreDualSourceTests("test_default_off_and_shared_capability_do_not_arm_or_start_a_decoder")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        f = fixture.f
        f.ready()
        original = f.page.runJavaScript
        def synchronous(code, callback):
            original(code, callback)
            if f.page.calls[-1][0] == "start":
                f.respond("start", **cache_blocked())
        f.page.runJavaScript = synchronous
        self.assertFalse(f.source.start(f.sid, f.token))
        self.assertTrue(f.source.metadata(f.sid)["startup_retry"]["cache_rejected_before_baseline"])
        self.assertEqual(f.baselines + f.events, [])


class FleetStartupRetryTests(unittest.TestCase):
    def harness(self):
        h = Harness()
        def starting(sid, enabled):
            if enabled:
                h.source[sid]["startup_retry"] = {"schema_version": 1, "generation": 7,
                    "run_key": format(h.adapter.runs[sid], "032x"), "cache_rejected_before_baseline": False}
                h.adapter.states[sid].update(ready=False, phase="STARTING", reason="BASELINE_PENDING")
        h.adapter.enable_hook = starting
        h.start()
        self.assertEqual(h.c._intents["a"]["startup_run"], (7, "0" * 31 + "1"))
        self.blocked(h)
        return h

    @staticmethod
    def blocked(h):
        h.adapter.states["a"].update(enabled=False, ready=False, phase="PAUSED", reason="SOURCE_NOT_READY")
        h.source["a"]["startup_retry"]["cache_rejected_before_baseline"] = True

    def test_current_unacknowledged_start_retries_with_cleanup_and_new_baseline(self):
        h = self.harness()
        waiting = h.c.tick()["stores"]["a"]
        self.assertTrue(waiting["desired"])
        self.assertTrue(waiting["reconnecting"])
        self.assertEqual(h.adapter.runs["a"], 1)
        h.finish_retry()
        self.assertEqual(h.adapter.runs["a"], 2)
        self.assertEqual(h.c._intents["a"]["startup_run"], (7, "0" * 31 + "2"))
        self.assertTrue(h.c._intents["a"]["recovering"])
        h.adapter.states["a"].update(ready=True, phase="RUNNING", reason="BACKEND_READY")
        state = h.c.tick()["stores"]["a"]
        self.assertTrue(state["ready"])
        self.assertFalse(state["reconnecting"])

    def test_missing_stale_different_run_or_generation_never_retries(self):
        for condition in ("missing", "old_report_only", "run", "generation", "not_rejected", "schema", "bool_generation", "missing_admission"):
            with self.subTest(condition=condition):
                h = self.harness()
                proof = h.source["a"]["startup_retry"]
                if condition in {"missing", "old_report_only"}:
                    h.source["a"].pop("startup_retry")
                    if condition == "old_report_only":
                        h.source["a"]["source_run_retirement"] = {"first_retire": {
                            "response_status": "BLOCKED", "first_diagnostic": "CDP_JOIN_CACHE_NOT_READY"}}
                elif condition == "run":
                    proof["run_key"] = "f" * 32
                elif condition == "generation":
                    proof["generation"] += 1
                elif condition == "not_rejected":
                    proof["cache_rejected_before_baseline"] = False
                elif condition == "schema":
                    proof["schema_version"] = 2
                elif condition == "bool_generation":
                    proof["generation"] = True
                else:
                    h.c._intents["a"]["startup_run"] = None
                h.finish_retry()
                # 2026-11-15 强制接管语义：proof 无效的原 intent 被
                # RECOVERY_CAUSE_REJECTED 拒绝（校验不放宽），随后 restore
                # 扫描重新走完整预检准入——新 intent 从零预检，不沿用旧
                # run 续命（与 test_reception_fleet_reconnect 同款改写）。
                self.assertEqual(h.adapter.runs["a"], 2)
                self.assertTrue(h.c.desired("a"))
                self.assertEqual(h.c._intents["a"]["attempts"], 0)

    def test_original_cleanup_identity_pending_and_delivery_protections_still_apply(self):
        for condition in ("unknown", "inflight", "pending", "cleanup_wait", "cleanup_failed", "binary_failed", "identity", "pause"):
            with self.subTest(condition=condition):
                h = self.harness()
                if condition == "unknown":
                    h.unknown["a"] = True
                elif condition in {"inflight", "pending"}:
                    h.shutdown["a"] = {"in_flight" if condition == "inflight" else "pending": True}
                elif condition == "cleanup_wait":
                    h.source["a"].update(cleanup_done=False, cleanup_confirmed=False)
                elif condition == "cleanup_failed":
                    h.source["a"]["cleanup_confirmed"] = False
                elif condition == "binary_failed":
                    h.source["a"]["binary_cleanup_confirmed"] = False
                elif condition == "identity":
                    h.host.account_states["a"] = "expired"
                else:
                    h.c.pause(["a"])
                h.finish_retry()
                if condition in {"cleanup_failed", "binary_failed"}:
                    # 2026-11-15 强制接管语义：清理未确认的恢复 proof 被
                    # RECOVERY_CLEANUP_UNCONFIRMED 拒绝（防护保持），随后
                    # restore 扫描重新走全量预检准入——不沿用旧 proof 续命
                    # （与 test_reception_fleet_reconnect 同款改写）。
                    self.assertEqual(h.adapter.runs["a"], 2)
                    self.assertTrue(h.c.desired("a"))
                else:
                    self.assertEqual(h.adapter.runs["a"], 1)

    def test_proof_revocation_during_backoff_or_after_new_attempt_is_not_general_retry(self):
        for stage in ("backoff", "new_attempt"):
            with self.subTest(stage=stage):
                h = self.harness()
                h.c.tick()
                if stage == "new_attempt":
                    h.finish_retry()
                    self.blocked(h)
                attempts = h.adapter.runs["a"]
                h.source["a"]["startup_retry"]["cache_rejected_before_baseline"] = False
                h.now += 10
                h.c.tick()
                self.assertFalse(h.c.desired("a"))
                self.assertEqual(h.adapter.runs["a"], attempts)
                # 2026-11-15 强制接管语义：proof 撤销不算一般重试（当前
                # intent 被 RECOVERY_CAUSE_REJECTED 拒绝、attempt 不推进），
                # 但 restore 扫描随后重新全量预检准入——新 intent 从零开始。
                h.c.tick()
                self.assertTrue(h.c.desired("a"))
                self.assertEqual(h.adapter.runs["a"], attempts + 1)

    def test_second_exact_cache_race_uses_new_admission_proof(self):
        h = self.harness()
        first = h.c._intents["a"]["startup_run"]
        h.finish_retry()
        self.assertNotEqual(h.c._intents["a"]["startup_run"], first)
        self.blocked(h)
        h.finish_retry()
        self.assertEqual(h.adapter.runs["a"], 3)
        self.assertTrue(h.c.desired("a"))
        self.assertTrue(h.c._intents["a"]["recovering"])

    def test_synchronous_admission_failure_cannot_use_unadmitted_proof(self):
        h = Harness()
        def rejected(sid, enabled):
            if enabled:
                h.source[sid]["startup_retry"] = {"schema_version": 1, "generation": 7,
                    "run_key": "1" * 32, "cache_rejected_before_baseline": True}
                h.adapter.states[sid].update(enabled=False, ready=False, phase="PAUSED", reason="SOURCE_NOT_READY")
        h.adapter.enable_hook = rejected
        h.start()
        h.now += 60
        h.c.tick()
        # 2026-11-15 强制接管语义：同步准入失败即拒绝（未准入 proof 从未被
        # 用于恢复——desired 保持 False），restore 扫描随后重准入仍被同一
        # enable 钩子拒绝，runs 记两次全量尝试。
        self.assertFalse(h.c.desired("a"))
        self.assertEqual(h.adapter.runs["a"], 2)


if __name__ == "__main__":
    unittest.main()
