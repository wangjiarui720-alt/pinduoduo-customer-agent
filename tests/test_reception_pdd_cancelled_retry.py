"""Re-admit proven unsent PDD targets, never uncertain/answered messages."""
import tempfile
import sqlite3
import unittest
from dataclasses import replace
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock
from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot


class PddCancelledRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.now = 1000.0
        self.engine = AsyncMock(return_value=dict(text='candidate', may_auto_send=True, reason='ready'))
        self.flow = ReceptionAutoReply(ledger_path=Path(self.folder.name)/'ledger.db',
            reply_engine=self.engine, clock=lambda:self.now)
        self.current = ReceptionSnapshot(platform='pinduoduo', session_id='session', shop_id='shop',
            operator_id='operator', customer_uid='buyer', conversation_id='conv', message_id='100',
            source_text='fabric?', page_epoch='page1', observed_at=self.now, identity_verified=True,
            direction='incoming', is_latest=True, is_unreplied=True, page_ready=True,
            observation_complete=True, route_mode='target', target_proof=True, baseline_message_ids=())

    def baseline(self):
        self.flow.set_enabled('session', True)
        self.assertIsNone(self.flow.observe(replace(self.current, message_id='', source_text='')))

    async def cancel_before_send(self):
        self.baseline()
        job=self.flow.observe(self.current)
        self.assertIsNotNone(job)
        self.flow.pause('session')
        self.assertEqual((await self.flow.prepare(job)).status, 'CANCELLED')
        self.assertEqual(self.flow.status_for(self.current), 'CANCELLED')

    async def test_fresh_authorized_target_retries_unsent_cancel_once(self):
        await self.cancel_before_send()
        self.baseline()
        self.assertIsNotNone(self.flow.observe(self.current))
        self.assertIsNone(self.flow.observe(self.current))
        self.assertEqual(self.flow.status_for(self.current), 'GENERATING')

    async def test_paused_stale_answered_or_unproven_cannot_retry(self):
        await self.cancel_before_send()
        self.assertIsNone(self.flow.observe(self.current))
        self.baseline()
        for changes in (dict(is_unreplied=False),dict(identity_verified=False),
                        dict(target_proof=False),dict(observed_at=900.0),dict(manual=True)):
            with self.subTest(changes=changes):
                self.assertIsNone(self.flow.observe(replace(self.current, **changes)))
                self.assertEqual(self.flow.status_for(self.current), 'CANCELLED')

    async def test_answered_unknown_and_history_states_are_not_reclaimed(self):
        await self.cancel_before_send()
        self.baseline()
        from core.reception_auto_reply import _message_key
        key=_message_key(self.current)
        for status in ('SENT_UNVERIFIED','BASELINE','SENT'):
            with self.subTest(status=status):
                # Set up each independent historical state directly in this
                # temporary fixture. Production's generic update intentionally
                # cannot downgrade SENT_UNVERIFIED without receipt evidence.
                with closing(sqlite3.connect(self.flow._ledger.path)) as db, db:
                    db.execute('UPDATE reception_messages SET status=? WHERE message_key=?', (status, key))
                self.assertIsNone(self.flow.observe(self.current))
                self.assertEqual(self.flow.status_for(self.current),status)

    async def test_other_platform_keeps_existing_cancellation_policy(self):
        self.current=replace(self.current,platform='douyin')
        await self.cancel_before_send()
        self.baseline()
        self.assertIsNone(self.flow.observe(self.current))
        self.assertEqual(self.flow.status_for(self.current),'CANCELLED')


if __name__=='__main__':unittest.main()
