"""Original physical receipt/generation fences over pure channel AST fixtures."""
import ast
from pathlib import Path
import unittest

from tests.test_reception_pdd_recovery import Harness, Context, ROOT


class ReceiptCutTests(unittest.IsolatedAsyncioTestCase):
    async def queue(self, h, context, stamp):
        await h.ch._reception_bind_receipt(h.ch._queue_message_with_debounce('q', context), stamp)

    async def test_old_context_cannot_be_whitened_by_same_id_new_receipt(self):
        h = Harness(); h.start(); old = Context()
        stamp = h.ch._reception_capture_frame('titan', h.ch.titan_ws)
        await self.queue(h, old, stamp)
        self.assertTrue(h.ch._receipts_admitted(old, ('message-A',)))
        old_socket = h.loss(); h.c.tick(); h.fresh(); h.c.tick()
        self.assertIsNone(h.ch._reception_capture_frame('titan', old_socket))
        fresh = Context()  # Deliberately bypass upstream Inbox dedup in this fixture.
        await self.queue(h, fresh, h.ch._reception_capture_frame('titan', h.ch.titan_ws))
        self.assertFalse(h.ch._receipts_admitted(old, ('message-A',)))
        self.assertTrue(h.ch._receipts_admitted(fresh, ('message-A',)))

    async def test_preloaded_and_pre_semaphore_old_stamp_never_retagged(self):
        h = Harness(); h.start()
        self.assertIsNone(h.ch._reception_capture_frame('m_ws', h.ch.ws, preloaded=True))
        self.assertIsNone(h.ch._reception_capture_frame('titan', h.ch.titan_ws, preloaded=True))
        old_stamp = h.ch._reception_capture_frame('m_ws', h.ch.ws)
        context = Context('old-queued')
        # Its processing coroutine has not entered the semaphore yet.
        pending = h.ch._reception_bind_receipt(h.ch._queue_message_with_debounce('q', context), old_stamp)
        h.loss(); h.c.tick(); h.fresh(); h.c.tick()
        await pending
        self.assertFalse(h.ch._receipts_admitted(context, ('old-queued',)))
        self.assertEqual(h.ch._pdd_reply_buffers, {})
        tree = ast.parse((ROOT / 'Channel/pinduoduo/core/pdd_lifecycle.py').read_text('utf-8'))
        for name in ('schedule_frame', 'schedule_titan_frame'):
            fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
            receipt = next(n for n in fn.body if isinstance(n, ast.Assign)
                           and any(isinstance(t, ast.Name) and t.id == 'receipt' for t in n.targets))
            awaits = [n.lineno for n in ast.walk(fn) if isinstance(n, ast.Await)]
            self.assertTrue(not awaits or receipt.lineno < min(awaits))
            self.assertIn('websocket', ast.unparse(receipt))
        preloaded = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Name) and n.func.id in {'schedule_frame','schedule_titan_frame'}
                     and any(k.arg == 'preloaded' and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords)]
        self.assertEqual(len(preloaded), 2)

    async def test_new_cut_discards_old_buffer_and_merged_proof_keeps_cohort(self):
        h = Harness(); h.start(); old = Context('old')
        await self.queue(h, old, h.ch._reception_capture_frame('titan', h.ch.titan_ws))
        h.loss(); h.c.tick(); h.fresh(); h.c.tick()
        first, second = Context('fresh-1'), Context('fresh-2')
        for item in (first, second):
            await self.queue(h, item, h.ch._reception_capture_frame('titan', h.ch.titan_ws))
        key = h.ch._conversation_key('q', first)
        self.assertEqual(h.ch._pdd_reply_buffers[key]['contexts'], [first, second])
        merged = h.ch._merge_contexts_for_queue(key, [first, second])
        self.assertTrue(h.ch._receipts_admitted(merged, ('fresh-1', 'fresh-2')))
        invalid = h.ch._merge_contexts_for_queue(key, [old, second])
        self.assertFalse(h.ch._receipts_admitted(invalid, ('old', 'fresh-2')))

    async def test_arm_cas_revocation_and_legacy_nohook_contract(self):
        h = Harness(); h.start(); h.loss(); h.c.tick(); h.fresh()
        before = h.ch.recovery_snapshot()
        def revoked():
            h.ch.set_reply_enabled(False)
            return True
        self.assertFalse(h.ch.arm_reply_if_current(before['generation'], before['titan_epoch'], revoked))
        self.assertFalse(h.ch._strict_enabled)
        source = (ROOT / 'Channel/pinduoduo/core/pdd_lifecycle.py').read_text('utf-8')
        self.assertIn('if callable(bind) else processing', source)
        self.assertIn('preloaded=preloaded) if callable(capture) else None', source)


if __name__ == '__main__':
    unittest.main()


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
