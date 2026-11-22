"""Closing a knowledge page must not destroy unfinished learning workers."""
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication
from tests import test_knowledge_product_compact as fixture_module
from ui.Knowledge_ui import KnowledgeUI, LearnWorker, BatchLearnWorker


class LearningCloseSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_module.ProductCompactTests.setUpClass()
        cls.app = QApplication.instance()

    def setUp(self):
        self.fixture = fixture_module.ProductCompactTests(methodName='runTest')
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def test_all_child_workers_are_checked_even_if_latest_is_finished(self):
        page = self.fixture.page
        first = LearnWorker(1, 11, page)
        latest = LearnWorker(1, 12, page)
        page._learn_worker = latest
        with patch.object(first, 'isFinished', return_value=False), \
             patch.object(latest, 'isFinished', return_value=True):
            self.assertTrue(page._learning_is_busy())
            event = Mock()
            KnowledgeUI.closeEvent(page, event)
            event.ignore.assert_called_once_with()
            self.assertIn('学习', page._show_message.call_args.args[1])
        with patch.object(first, 'isFinished', return_value=True), \
             patch.object(latest, 'isFinished', return_value=True):
            self.assertFalse(page._learning_is_busy())
        with patch.object(first, 'isFinished', side_effect=RuntimeError('unavailable')):
            self.assertTrue(page._learning_is_busy())
        first.deleteLater()
        latest.deleteLater()

    def test_batch_worker_is_checked_even_after_pointer_cleared(self):
        page = self.fixture.page
        worker = BatchLearnWorker(1, [], page)
        page._batch_learn_worker = None
        with patch.object(worker, 'isFinished', return_value=False):
            self.assertTrue(page._learning_is_busy())
        worker.deleteLater()

