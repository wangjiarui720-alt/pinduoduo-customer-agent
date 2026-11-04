"""Synthetic routing of cleanup witnesses through CompositeStoreReceptionSource."""
from types import SimpleNamespace
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication
from ui.reception_store_composite_source import CompositeStoreReceptionSource


class SourceWithoutWitness(QObject):
    baseline = pyqtSignal(str, object, object)
    event = pyqtSignal(str, object, object)
    status = pyqtSignal(str, object, str)
    capability_changed = pyqtSignal(str)
    cleanup_finished = pyqtSignal(str)


class CompositeCleanupWitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['composite-witness-tests'])

    def setUp(self):
        self.token, self.witness = object(), object()
        self.records = {'dy-one': {'platform': 'douyin'}, 'dy-two': {'platform': 'douyin'},
                        'pdd': {'platform': 'pinduoduo'}, 'unknown': {'platform': 'other'}}
        self.host = SimpleNamespace(registry=SimpleNamespace(get=lambda sid: self.records.get(sid)))
        self.native, self.dual = SourceWithoutWitness(), SourceWithoutWitness()
        def capture(sid, token):
            return self.witness if sid == 'dy-one' and token is self.token else None
        def verify(sid, token, witness):
            return sid == 'dy-one' and token is self.token and witness is self.witness
        self.native.capture_cleanup_witness = Mock(side_effect=capture)
        self.native.cleanup_witness_confirmed = Mock(side_effect=verify)
        self.native.release_cleanup_witness = Mock(side_effect=verify)
        self.facade = CompositeStoreReceptionSource(self.host, dual=self.dual, native=self.native)
        self.addCleanup(self.facade.deleteLater)

    def test_douyin_witness_is_forwarded_with_original_objects(self):
        witness = self.facade.capture_cleanup_witness('dy-one', self.token)
        self.assertIs(witness, self.witness)
        self.assertIs(self.facade.cleanup_witness_confirmed('dy-one', self.token, witness), True)
        self.assertIs(self.facade.release_cleanup_witness('dy-one', self.token, witness), True)
        self.native.capture_cleanup_witness.assert_called_once_with('dy-one', self.token)
        self.native.cleanup_witness_confirmed.assert_called_once_with('dy-one', self.token, witness)
        self.native.release_cleanup_witness.assert_called_once_with('dy-one', self.token, witness)

    def test_wrong_store_or_token_and_forged_proof_never_confirm(self):
        for sid, token, witness in (('dy-two', self.token, self.witness),
                ('dy-one', object(), self.witness), ('dy-one', self.token, object())):
            with self.subTest(sid=sid):
                self.assertIs(self.facade.cleanup_witness_confirmed(sid, token, witness), False)
                self.assertIs(self.facade.release_cleanup_witness(sid, token, witness), False)

    def test_pdd_fails_closed_when_native_source_rejects_it(self):
        self.assertIsNone(self.facade.capture_cleanup_witness('pdd', self.token))
        self.assertIs(self.facade.cleanup_witness_confirmed('pdd', self.token, self.witness), False)
        self.assertIs(self.facade.release_cleanup_witness('pdd', self.token, self.witness), False)

    def test_source_without_capability_fails_closed(self):
        self.assertIsNone(self.facade.capture_cleanup_witness('unknown', self.token))
        self.assertIs(self.facade.cleanup_witness_confirmed('unknown', self.token, self.witness), False)
        self.assertIs(self.facade.release_cleanup_witness('unknown', self.token, self.witness), False)

    def test_truthy_non_boolean_is_not_confirmation_or_release(self):
        self.native.cleanup_witness_confirmed.return_value = 1
        self.native.cleanup_witness_confirmed.side_effect = None
        self.native.release_cleanup_witness.return_value = 'yes'
        self.native.release_cleanup_witness.side_effect = None
        self.assertIs(self.facade.cleanup_witness_confirmed('dy-one', self.token, self.witness), False)
        self.assertIs(self.facade.release_cleanup_witness('dy-one', self.token, self.witness), False)

    def test_source_exception_fails_closed(self):
        self.native.capture_cleanup_witness.side_effect = RuntimeError('synthetic')
        self.native.cleanup_witness_confirmed.side_effect = RuntimeError('synthetic')
        self.native.release_cleanup_witness.side_effect = RuntimeError('synthetic')
        self.assertIsNone(self.facade.capture_cleanup_witness('dy-one', self.token))
        self.assertIs(self.facade.cleanup_witness_confirmed('dy-one', self.token, self.witness), False)
        self.assertIs(self.facade.release_cleanup_witness('dy-one', self.token, self.witness), False)

    def test_registry_failure_fails_closed(self):
        self.host.registry.get = Mock(side_effect=RuntimeError('synthetic'))
        self.assertIsNone(self.facade.capture_cleanup_witness('dy-one', self.token))
        self.assertIs(self.facade.cleanup_witness_confirmed('dy-one', self.token, self.witness), False)
        self.assertIs(self.facade.release_cleanup_witness('dy-one', self.token, self.witness), False)


if __name__ == '__main__':
    unittest.main()
