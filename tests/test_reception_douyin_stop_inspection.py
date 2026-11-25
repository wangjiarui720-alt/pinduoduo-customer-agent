"""Synthetic Node reader + Qt source fixture; no network or real database."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from tests import test_reception_douyin_native_ingress as js_fixture
from tests import test_reception_store_source as qt_fixture
from ui import reception_store_source as candidate

ROOT = Path(__file__).resolve().parents[1]
READER = (ROOT / 'core/reception_douyin_native_ingress_v2.js').read_text(encoding='utf8')
LEGACY = (ROOT / 'tests/fixtures/reception_douyin_stop_v0.js').read_text(encoding='utf8')


class StopInspection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_fixture.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', '_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
            guard = patch.object(candidate, name, set()); guard.start(); self.addCleanup(guard.stop)
        a = patch.object(qt_fixture, 'OwnedNativeStoreSource', candidate.OwnedNativeStoreSource)
        a.start(); self.addCleanup(a.stop)
        self.f = qt_fixture.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        self.f.setUp(); self.addCleanup(self.f.doCleanups); self.addCleanup(self.f.tearDown); self.f.start()

    def js(self, steps, **options):
        harness = js_fixture.HARNESS.replace('const run=eval(p.source),results=[];',
            'let run=eval(p.source),results=[];').replace("if(a.kind==='clock'){",
            "if(a.kind==='reader'){run=eval(a.source);continue;}\n if(a.kind==='clock'){")
        proc = subprocess.run([shutil.which('node'), '-e', harness],
            input=json.dumps({'source':READER, 'steps':steps, **options}), capture_output=True,
            encoding='utf8', timeout=10, check=True)
        out = json.loads(proc.stdout)
        self.assertEqual((out['getters'], out['business']), (0,0))
        self.assertNotIn('PRIVATE_', proc.stdout)
        return out['results']

    def mark_stop(self, value):
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.f.respond('stop', pending_count=value)
        return self.f.source.metadata(self.f.sid)

    def test_callback_after_last_poll_is_reported_by_stop(self):
        js = self.js([{'action':'start'}, {'action':'poll'}, {'kind':'callback'}, {'action':'stop'}])
        self.assertEqual(js[1]['pending_count'], 0)
        self.assertEqual(js[-1]['pending_count'], 1)
        self.assertEqual(js[-1]['stop_inspection'], 'owned-stop-inspection-v2')
        self.assertTrue(self.mark_stop(js[-1]['pending_count'])['receive_result_unverified'])

    def test_queued_remainder_reported_by_stop(self):
        steps = [{'action':'start'}]
        for i in range(17):
            steps.extend([{'kind':'callback','id':'NEW_'+str(i)}, {'kind':'model','id':'NEW_'+str(i)}])
        steps.extend([{'action':'poll'}, {'action':'stop'}])
        js = self.js(steps)
        self.assertEqual(len(js[-2]['events']), 16)
        self.assertEqual(js[-1]['pending_count'], 1)
        self.assertTrue(self.mark_stop(js[-1]['pending_count'])['receive_result_unverified'])

    def test_stop_empty_and_proven_keeps_clear(self):
        js = self.js([{'action':'start'}, {'action':'stop'}])
        self.assertEqual(js[-1]['pending_count'], 0)
        self.assertFalse(self.mark_stop(0).get('receive_result_unverified', False))

    def test_old_reader_without_capability_is_not_success(self):
        old = self.js([{'kind':'reader','source':LEGACY}, {'action':'start'}, {'action':'poll'},
                       {'kind':'callback'}, {'action':'stop'}])[-1]
        self.assertEqual(old['pending_count'], 0)
        self.assertNotIn('stop_inspection', old)
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        call = self.f.page.calls[-1]
        raw = self.f.result(call, pending_count=0); raw.pop('stop_inspection')
        call[2](raw)
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_old_state_with_new_reader_has_no_capability(self):
        result = self.js([{'kind':'reader','source':LEGACY}, {'action':'start'},
                          {'kind':'callback'}, {'kind':'reader','source':READER}, {'action':'stop'}])
        self.assertIsNone(result[-1]['stop_inspection'])
        self.assertIsNone(result[-1]['pending_count'])

    def test_missing_wrong_or_malformed_marker_is_rejected(self):
        for value in (None, '', True, 1, 'owned-stop-inspection-v0', 'OWNED-STOP-INSPECTION-V1'):
            with self.subTest(value=value):
                candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear()
                candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
                f = qt_fixture.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
                f.setUp(); self.addCleanup(f.doCleanups); self.addCleanup(f.tearDown); f.start()
                self.assertTrue(f.source.stop(f.sid, f.token))
                f.respond('stop', stop_inspection=value)
                self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_marker_alone_does_not_override_identity_or_cleanup(self):
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.f.respond('stop', owner_token='b'*32)
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_callback_during_unsubscribe_is_reported(self):
        js = self.js([{'action':'start'}, {'action':'stop'}], unsubscribeCallback=True)
        self.assertEqual(js[-1]['pending_count'], 1)
        self.assertTrue(self.mark_stop(1)['receive_result_unverified'])

    def test_callback_finding_navigation_or_account_change_is_reported(self):
        for change in ({'kind':'route'}, {'kind':'account','value':False}):
            with self.subTest(change=change):
                js = self.js([{'action':'start'}, change, {'kind':'callback'}, {'action':'stop'}])
                self.assertEqual(js[-1]['pending_count'], 1)
        js = self.js([{'action':'start'}, {'kind':'epoch'}, {'kind':'callback'}, {'action':'stop'}])
        self.assertIsNone(js[-1]['stop_inspection'])

    def test_stop_timeout_marks_uncertain(self):
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        # Follow the request budget: it was widened from 8s to 20s because a
        # loaded host stalls the page for 14s.
        self.f.now += self.f.source.timeout + 1; self.f.source.tick()
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_start_response_lost_but_renderer_started_does_not_hide_discard(self):
        candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear()
        candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
        f = qt_fixture.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        f.setUp(); self.addCleanup(f.doCleanups); self.addCleanup(f.tearDown)
        f.preflight(); f.controller._epochs[f.sid] = 1
        self.assertTrue(f.source.start(f.sid, f.token))
        self.assertFalse(f.source._contexts[f.sid].run.acknowledged)
        # A real renderer may already have started and received events while
        # the host is still waiting for the start IPC response.
        js = self.js([{'action':'start'}, {'kind':'callback'}, {'action':'stop'}])
        self.assertEqual(js[-1]['pending_count'], 1)
        self.assertTrue(f.source.stop(f.sid, f.token)); f.respond('stop', pending_count=1)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_actual_builder_projection_and_qt_actor_retain_stop_capability(self):
        f = qt_fixture.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear()
        candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
        f.setUp(); self.addCleanup(f.doCleanups); self.addCleanup(f.tearDown)
        f.source.start_preflight(); f.source.tick(); cfg = f.page.calls[-1][1]
        wrapped = "function(action,cfg,readAccount){const r=(" + READER + ")(action,cfg,readAccount);" \
            "r.unknown_private='PRIVATE_BRIDGE_FIELD';for(const e of r.events)e.unknown_private='PRIVATE_EVENT_FIELD';return r;}"
        scripts = {action: candidate.build_source_script(action, f.record['shop_id'], f.record['user_id'],
            cfg['ownerToken'], None if action == 'preflight' else '1700000000000',
            reader_source=wrapped, account_script='account()') for action in ('preflight','start','poll','stop')}
        harness = js_fixture.HARNESS.replace('const run=eval(p.source),results=[];',
            'const run=(action,_cfg,_account)=>eval(p.scripts[action]),results=[];')
        harness = harness.replace("const shop='OFFICIAL_SHOP',operator='OFFICIAL_OPERATOR'",
            'const shop=' + json.dumps(f.record['shop_id']) + ',operator=' + json.dumps(f.record['user_id']))
        proc = subprocess.run([shutil.which('node'), '-e', harness], input=json.dumps({'scripts':scripts,
            'steps':[{'action':'preflight'}, {'action':'start'}, {'action':'poll'},
                     {'kind':'callback'}, {'action':'stop'}]}), capture_output=True,
            encoding='utf8', timeout=10, check=True)
        self.assertNotIn('PRIVATE_', proc.stdout)
        data = json.loads(proc.stdout)['results']
        self.assertEqual(data[-1]['stop_inspection'], 'owned-stop-inspection-v2')
        self.assertEqual(data[-1]['pending_count'], 1)
        f.page.calls[-1][2](data[0]); self.assertTrue(f.source.start(f.sid, f.token))
        f.page.calls[-1][2](data[1]); f.source.tick(); f.page.calls[-1][2](data[2])
        self.assertTrue(f.source.stop(f.sid, f.token)); f.page.calls[-1][2](data[3])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_stop_invalid_or_page_slot_missing_marks_uncertain(self):
        for malformed in (True, False):
            with self.subTest(malformed=malformed):
                candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear()
                candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
                f = qt_fixture.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
                f.setUp(); self.addCleanup(f.doCleanups); self.addCleanup(f.tearDown); f.start()
                self.assertTrue(f.source.stop(f.sid, f.token))
                if malformed:
                    f.respond('stop', pending_count='unknown')
                else:
                    f.respond('stop', subscription_installed=False, handle_verified=False,
                              start_acknowledged=False, unsubscribe_called=False,
                              cleanup_reason='not_started')
                self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_discarded_count_survives_timer_close_before_stop(self):
        js = self.js([{'action':'start'}, {'kind':'callback'},
                      {'kind':'clock','value':30001}, {'kind':'timer'}, {'action':'stop'}])
        self.assertEqual(js[-1]['pending_count'], 1)
        self.assertTrue(self.mark_stop(1)['receive_result_unverified'])

    def test_zero_pending_expired_or_changed_stop_is_not_proof_of_continuity(self):
        # 2026-11-25 新契约：程序性轮换/超时清理（expired/capacity/
        # invalid_state/explicit_cleanup/focus_switch）且无未投递批次、订阅
        # 确认拆除时不再打「接收结果未验证」标——原实现 proven 条件过严，
        # 多候选轮换店每次 stop 回执恒 not proven → 锁店 → 扫描器 OFF →
        # 积压（服务态度预警）无人接管；消息在页面会话中由全店扫描器兜底。
        # 页面/账号/来源真实变化仍打标。
        result = self.js([{'action':'start'}, {'kind':'clock','value':30001},
                          {'kind':'timer'}, {'action':'stop'}])[-1]
        self.assertEqual(result['pending_count'], 0)
        self.assertEqual(result['cleanup_reason'], 'expired')
        self.assertEqual(result['stop_inspection'], 'owned-stop-inspection-v2')
        for reason in ('expired','document_changed','account_changed','source_changed','capacity','invalid_state'):
            with self.subTest(reason=reason):
                candidate._PROCESS_RECEIVE_UNVERIFIED_SESSIONS.clear()
                candidate._PROCESS_RECEIVE_UNVERIFIED_SHOPS.clear()
                f = qt_fixture.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
                f.setUp(); self.addCleanup(f.doCleanups); self.addCleanup(f.tearDown); f.start()
                self.assertTrue(f.source.stop(f.sid, f.token))
                f.respond('stop', pending_count=0, cleanup_reason=reason)
                benign = reason in ('expired','capacity','invalid_state','explicit_cleanup','focus_switch')
                marked = bool(f.source.metadata(f.sid).get('receive_result_unverified', False))
                self.assertEqual(marked, not benign, reason)


class PddStopIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_fixture.OwnedNativeStorePinduoduoSourceTests.setUpClass()

    def setUp(self):
        for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', '_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
            guard = patch.object(candidate, name, set()); guard.start(); self.addCleanup(guard.stop)
        a = patch.object(qt_fixture, 'OwnedNativeStoreSource', candidate.OwnedNativeStoreSource)
        a.start(); self.addCleanup(a.stop)
        self.f = qt_fixture.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts')
        self.f.setUp(); self.addCleanup(self.f.doCleanups); self.addCleanup(self.f.tearDown)
        self.f.source.start_preflight(); self.f.source.tick(); self.f.respond('preflight')
        self.f.controller._epochs[self.f.sid] = 1
        self.assertTrue(self.f.source.start(self.f.sid, self.f.token)); self.f.respond('start')

    def test_pdd_stop_count_does_not_mark_douyin_warning(self):
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.f.respond('stop', pending_count=1)
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_pdd_stop_timeout_does_not_mark_douyin_warning(self):
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.f.now += 9; self.f.source.tick()
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))


if __name__ == '__main__':
    unittest.main()
