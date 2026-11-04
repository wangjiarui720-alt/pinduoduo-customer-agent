"""Original scheduler/controller with the SDK no-selection focus contract."""
import unittest
from tests import test_reception_store_focus as fixtures


class StoreSdkTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.StoreFocusAdapterTests.setUpClass()

    def setUp(self):
        self.case = fixtures.StoreFocusAdapterTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.case.controller._store_sdk_target_mode = True

    def test_target_is_proved_with_one_read_and_no_selection_action(self):
        c = self.case
        c.start()
        script = c.page.commands[0][0]
        self.assertIn('native_ordered_conversation_tail', script)
        self.assertNotIn('setCurrentTalkingBuyer', script)
        c.page.respond(c.case.raw())
        self.assertEqual(len(c.proofs), 1)
        self.assertTrue(c.proofs[0].association_verified)
        self.assertEqual(c.adapter.metadata(c.sid)['last_action_result'],
                         {'status': 'SDK_TARGET_READ', 'invoked': False})

    def test_wrong_target_is_not_admitted(self):
        c = self.case
        c.start()
        c.page.respond(c.case.raw(target='B'))
        self.assertEqual(c.proofs, [])

    def test_human_draft_blocks_without_any_selection_or_clearing(self):
        c = self.case
        c.start()
        raw = c.case.raw()
        raw['composer_empty'] = False
        c.page.respond(raw)
        self.assertFalse(any(p.association_verified for p in c.proofs))
        self.assertEqual(len(c.page.commands), 1)

    def test_page_change_discards_target_read(self):
        c = self.case
        c.start()
        c.f.host._identity_epochs[c.sid] += 1
        c.page.respond(c.case.raw())
        self.assertFalse(any(p.association_verified for p in c.proofs))

    def pending_model(self):
        raw = self.case.case.raw()
        raw.update(observation_source='native_sdk_target', render_pending=True,
            diagnostics=['SDK_TARGET_MODEL_PENDING'], account_diagnostics=[], baseline={}, messages=[],
            latest_message=None, latest_inbound=None, composer_empty=False,
            attachments_present=True, replyable=False, at_latest=False)
        raw['identity'] = {k: v for k, v in raw['identity'].items() if k in ('shop_id', 'operator_id')}
        return raw

    def test_pending_model_retries_only_read_then_requires_complete_proof(self):
        c = self.case
        c.start()
        deadline = c.adapter._pending[c.sid].deadline
        c.page.respond(self.pending_model())
        self.assertEqual(c.proofs, [])
        self.assertEqual(c.adapter.metadata(c.sid)['last_read_result'], 'SDK_MODEL_PENDING')
        c.f.now += .2
        c.adapter.tick()
        self.assertEqual(len(c.page.commands), 2)
        self.assertEqual(c.adapter._pending[c.sid].deadline, deadline)
        c.page.respond(c.case.raw())
        self.assertTrue(c.proofs[0].association_verified)
        c.assert_no_reply_work()

    def test_pending_model_deadline_is_not_extended(self):
        c = self.case
        c.start()
        deadline = c.adapter._pending[c.sid].deadline
        c.page.respond(self.pending_model())
        c.f.now = deadline
        c.adapter.tick()
        self.assertEqual(len(c.proofs), 1)
        self.assertFalse(c.proofs[0].can_send)
        self.assertEqual(len(c.page.commands), 1)

    def test_pending_marker_cannot_hide_account_failure(self):
        c = self.case
        c.start()
        raw = self.pending_model()
        raw['account_identity_verified'] = False
        c.page.respond(raw)
        self.assertEqual(len(c.proofs), 1)
        self.assertFalse(c.proofs[0].association_verified)

    def test_unknown_diagnostic_is_not_retried_or_exported(self):
        c = self.case
        c.start()
        raw = self.pending_model()
        raw['diagnostics'].append('PRIVATE_CUSTOMER_TEXT')
        c.page.respond(raw)
        self.assertEqual(len(c.proofs), 1)
        self.assertNotIn('PRIVATE_CUSTOMER_TEXT', str(c.adapter.metadata(c.sid)))


if __name__ == '__main__':
    unittest.main()
