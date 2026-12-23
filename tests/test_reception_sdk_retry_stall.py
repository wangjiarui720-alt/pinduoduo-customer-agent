"""Bounded observations of retrying after a proved history-init failure."""
import unittest
from unittest.mock import Mock, patch

from tests import test_reception_sdk_health as health


class SdkRetryStallTests(unittest.TestCase):
    def fixture(self):
        return health.SdkInitializationRecoveryTests().fixture()

    @staticmethod
    def response(reason, idle=False, **extra):
        result = dict(reason=reason, document_epoch='1000', idle=idle)
        result.update(extra)
        return result

    def observe(self, h, now, raw):
        h.now = now
        before = h.page.runJavaScript.call_count
        h.health.tick()
        self.assertEqual(h.page.runJavaScript.call_count, before + 1)
        callback = h.page.runJavaScript.call_args.args[1]
        callback(raw)
        return callback

    def test_three_same_document_observations_then_normal_idle_recovery(self):
        h = self.fixture()
        pending = self.response('SDK_HISTORY_RETRY_PENDING')
        self.observe(h, 0, pending)
        self.observe(h, 120, pending)
        h.host.browsers['a'].reload.assert_not_called()
        callback = self.observe(h, 240, self.response('SDK_HISTORY_RETRY_STALLED', True))
        callback(self.response('SDK_HISTORY_RETRY_STALLED', True))
        h.host.browsers['a'].reload.assert_called_once_with()
        self.assertIn('a', h.c._page_resumes)
        self.assertTrue(h.registry.get('a')['auto_reply_enabled'])

    def test_unknown_or_changed_scope_breaks_the_observation_series(self):
        for case in ('unknown', 'epoch', 'pending_work'):
            with self.subTest(case=case):
                h = self.fixture()
                self.observe(h, 0, self.response('SDK_HISTORY_RETRY_PENDING'))
                if case == 'unknown':
                    self.observe(h, 120, None)
                elif case == 'epoch':
                    h.host._identity_epochs['a'] += 1
                    self.observe(h, 120, self.response('SDK_HISTORY_RETRY_PENDING'))
                else:
                    h.shutdown['a'] = {'pending': True}
                    h.now = 120
                    h.health.tick()
                    h.shutdown.clear()
                self.observe(h, 240, self.response('SDK_HISTORY_RETRY_STALLED', True))
                h.host.browsers['a'].reload.assert_not_called()

    def test_stalled_result_without_sufficient_history_cannot_reload(self):
        for raw in (self.response('SDK_HISTORY_RETRY_STALLED', True),
                    self.response('SDK_HISTORY_RETRY_PENDING', True),
                    self.response('SDK_HISTORY_RETRY_PENDING', document_epoch='other')):
            with self.subTest(raw=raw):
                h = self.fixture()
                self.observe(h, 0, raw)
                h.host.browsers['a'].reload.assert_not_called()
                self.assertNotIn('a', h.c._page_resumes)

    def test_selected_page_requires_explicit_empty_workbench_proof(self):
        for empty in (None, False, 1, True):
            with self.subTest(empty=empty):
                h = self.fixture()
                h.host.current_session_id = 'a'
                h.host.browsers['a'].view.hasFocus = Mock(return_value=False)
                raw = health.SdkInitializationRecoveryTests.result()
                if empty is not None:
                    raw['empty_workbench'] = empty
                with patch('ui.reception_sdk_health._focus_epoch', return_value=0):
                    self.observe(h, 0, raw)
                self.assertEqual(h.host.browsers['a'].reload.call_count, int(empty is True))

    def test_foreground_activity_before_or_during_capture_prevents_reload(self):
        for stage in ('before', 'during'):
            with self.subTest(stage=stage):
                h = self.fixture()
                h.host.current_session_id = 'a'
                h.host.browsers['a'].view.hasFocus = Mock(return_value=False)
                epoch = [0]
                with patch('ui.reception_sdk_health._focus_epoch', side_effect=lambda: epoch[0]):
                    h.health.tick()
                    callback = h.page.runJavaScript.call_args.args[1]
                    if stage == 'before':
                        epoch[0] += 1  # User focused the page and then left it.
                    else:
                        original = h.c.capture_page_resume
                        def capture(sid):
                            result = original(sid)
                            epoch[0] += 1
                            return result
                        h.c.capture_page_resume = capture
                    callback(dict(health.SdkInitializationRecoveryTests.result(), empty_workbench=True))
                h.host.browsers['a'].reload.assert_not_called()
                self.assertNotIn('a', h.c._page_resumes)
                if stage == 'during':
                    self.assertIn('a', h.c._restore_at)

    def test_focused_page_is_not_probed(self):
        h = self.fixture()
        h.host.current_session_id = 'a'
        h.host.browsers['a'].view.hasFocus = Mock(return_value=True)
        h.health.tick()
        h.page.runJavaScript.assert_not_called()

    def test_late_or_replayed_retry_status_cannot_record_a_new_series(self):
        h = self.fixture()
        h.health.tick()
        callback = h.page.runJavaScript.call_args.args[1]
        h.now = 10
        callback(self.response('SDK_HISTORY_RETRY_PENDING'))
        self.observe(h, 120, self.response('SDK_HISTORY_RETRY_STALLED', True))
        h.host.browsers['a'].reload.assert_not_called()

    def test_missing_callback_or_long_observation_gap_requires_a_new_series(self):
        for gap in (240, 360):
            with self.subTest(gap=gap):
                h = self.fixture()
                self.observe(h, 0, self.response('SDK_HISTORY_RETRY_PENDING'))
                h.now = 120
                h.health.tick()  # Deliberately no renderer result.
                self.observe(h, gap, self.response('SDK_HISTORY_RETRY_STALLED', True))
                h.host.browsers['a'].reload.assert_not_called()


class SdkRetryScriptTests(unittest.TestCase):
    @staticmethod
    def run_script(mutation='', **options):
        from tests import test_reception_sdk_empty_workbench as empty
        return empty.EmptyWorkbenchRecoveryTests().run_reader(
            "ctx.im={pigeonIM:{initResult:5,_coreIM:{ctx:{initResult:1}},"
            "_initPromise:{},_initOrFallbackLock:true}};" + mutation,
            pending=True, **options)

    def test_pending_is_only_a_status_not_permission_to_reload(self):
        self.assertEqual(self.run_script(), {'reason': 'SDK_HISTORY_RETRY_PENDING',
            'document_epoch': '1000', 'idle': False})
        self.assertEqual(self.run_script(allow_retry=True), {'reason': 'SDK_HISTORY_RETRY_STALLED',
            'document_epoch': '1000', 'idle': True})

    def test_fresh_success_unknown_fields_or_drafts_are_never_stalled_proof(self):
        for mutation in ('ctx.im.pigeonIM.initResult=0',
                         'ctx.im.pigeonIM._coreIM.ctx.initResult=3',
                         'ctx.im.pigeonIM._initPromise=null',
                         'ctx.im.pigeonIM._initOrFallbackLock=false', "input.value='draft'"):
            with self.subTest(mutation=mutation):
                self.assertIsNone(self.run_script(mutation, allow_retry=True))

    def test_foreground_idle_proof_is_distinct_from_a_chat_composer(self):
        self.assertEqual(self.run_script(allow_retry=True, require_empty=True), {
            'reason': 'SDK_HISTORY_RETRY_STALLED', 'document_epoch': '1000',
            'idle': True, 'empty_workbench': True})
        self.assertIsNone(self.run_script("nodes['.messageList,#im-input-box,textarea,[contenteditable],[role=dialog],[aria-modal=true],dialog[open]']=[{}]",
                                        allow_retry=True, require_empty=True))


class SdkFocusEpochTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PyQt6.QtWidgets import QApplication

        # The batch runner imports later UI modules in this process.
        cls.app = QApplication.instance() or QApplication([])

    def test_qt_focus_notifications_revoke_previous_foreground_observation(self):
        from PyQt6.QtWidgets import QWidget
        from ui.reception_sdk_health import _focus_epoch

        app = self.app
        first = _focus_epoch()
        self.assertEqual(_focus_epoch(), first)  # Installs the listeners once.
        old, new = QWidget(), QWidget()
        app.focusChanged.emit(old, new)
        self.assertEqual(_focus_epoch(), first + 1)
        app.focusWindowChanged.emit(None)
        self.assertEqual(_focus_epoch(), first + 2)
        old.deleteLater()
        new.deleteLater()
        app.processEvents()
