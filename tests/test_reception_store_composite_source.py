"""CompositeStoreReceptionSource routing/signal/lifecycle, with pure mocks."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal

from ui.reception_store_composite_source import CompositeStoreReceptionSource


class _SignalBed(QObject):
    baseline = pyqtSignal(str, object, object)
    event = pyqtSignal(str, object, object)
    status = pyqtSignal(str, object, str)
    capability_changed = pyqtSignal(str)
    cleanup_finished = pyqtSignal(str)


class _FakeSource:
    """Real signal bed plus mocked routed methods."""

    def __init__(self, tag):
        self.tag = tag
        bed = _SignalBed()
        self.baseline, self.event, self.status = bed.baseline, bed.event, bed.status
        self.capability_changed, self.cleanup_finished = bed.capability_changed, bed.cleanup_finished
        self.bed = bed
        self.scope = Mock(return_value=(tag + ":scope", 1))
        self.cap = Mock(return_value={tag: "capability"})
        self.meta = Mock(return_value={tag: "meta"})
        self.starts, self.stops, self.controllers, self.preflights, self.disposes = [], [], [], [], []

    def current_scope(self, sid):
        return self.scope(sid)

    def capability(self, sid):
        return self.cap(sid)

    def metadata(self, sid):
        return self.meta(sid)

    def start(self, sid, run_token):
        self.starts.append((sid, run_token))
        return True

    def stop(self, sid, run_token):
        self.stops.append((sid, run_token))
        return True

    def bind_controller(self, controller):
        self.controllers.append(controller)

    def start_preflight(self):
        self.preflights.append(self.tag)
        return True

    def dispose(self):
        self.disposes.append(self.tag)
        return True


class CompositeRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication(["composite-tests"])

    def setUp(self):
        self.registry = Mock()
        self.records = {
            "dy": {"session_id": "dy", "platform": "douyin"},
            "pdd": {"session_id": "pdd", "platform": "pinduoduo"},
        }
        self.registry.get = lambda sid: self.records.get(sid)
        self.host = SimpleNamespace(registry=self.registry)
        self.dual = _FakeSource("dual")
        self.native = _FakeSource("native")
        self.composite = CompositeStoreReceptionSource(self.host, dual=self.dual, native=self.native)
        self.facade_rows = {"baseline": [], "event": [], "status": [], "capability_changed": [],
                            "cleanup_finished": []}
        self.composite.baseline.connect(lambda *a: self.facade_rows["baseline"].append(a))
        self.composite.event.connect(lambda *a: self.facade_rows["event"].append(a))
        self.composite.status.connect(lambda *a: self.facade_rows["status"].append(a))
        self.composite.capability_changed.connect(lambda *a: self.facade_rows["capability_changed"].append(a))
        self.composite.cleanup_finished.connect(lambda *a: self.facade_rows["cleanup_finished"].append(a))

    def test_pick_routes_both_supported_platforms_to_native(self):
        self.assertIs(self.composite._pick("pdd"), self.native)
        self.assertIs(self.composite._pick("dy"), self.native)
        self.assertIs(self.composite._pick("unknown-platform"), self.dual)

    def test_routed_methods_hit_only_the_chosen_source(self):
        self.composite.current_scope("pdd")
        self.composite.capability("pdd")
        self.composite.metadata("pdd")
        self.composite.start("pdd", "tok-pdd")
        self.composite.stop("pdd", "tok-pdd")
        self.native.scope.assert_called_once_with("pdd")
        self.native.cap.assert_called_once_with("pdd")
        self.native.meta.assert_called_once_with("pdd")
        self.assertEqual(self.native.starts, [("pdd", "tok-pdd")])
        self.assertEqual(self.native.stops, [("pdd", "tok-pdd")])
        self.dual.scope.assert_not_called()
        self.dual.cap.assert_not_called()
        self.dual.meta.assert_not_called()
        self.assertEqual(self.dual.starts, [])
        self.assertEqual(self.dual.stops, [])

        self.composite.current_scope("dy")
        self.composite.capability("dy")
        self.composite.metadata("dy")
        self.composite.start("dy", "tok-dy")
        self.composite.stop("dy", "tok-dy")
        self.dual.scope.assert_not_called()
        self.assertEqual(self.native.scope.call_args_list,
                         [unittest.mock.call("pdd"), unittest.mock.call("dy")])
        self.assertEqual(self.native.cap.call_args_list,
                         [unittest.mock.call("pdd"), unittest.mock.call("dy")])
        self.assertEqual(self.native.meta.call_args_list,
                         [unittest.mock.call("pdd"), unittest.mock.call("dy")])
        self.assertEqual(self.native.starts, [("pdd", "tok-pdd"), ("dy", "tok-dy")])
        self.assertEqual(self.native.stops, [("pdd", "tok-pdd"), ("dy", "tok-dy")])
        self.dual.cap.assert_not_called()
        self.dual.meta.assert_not_called()
        self.assertEqual(self.dual.starts, [])
        self.assertEqual(self.dual.stops, [])

    def test_signals_forward_from_both_sources_to_facade(self):
        # Dual emits baseline; facade observer receives the same payload.
        self.dual.baseline.emit("dy", "tok", {"x": 1})
        self.native.event.emit("pdd", "tok2", {"y": 2})
        self.dual.status.emit("dy", "tok", "READY")
        self.native.capability_changed.emit("pdd")
        self.dual.cleanup_finished.emit("dy")
        self.assertEqual(self.facade_rows["baseline"], [("dy", "tok", {"x": 1})])
        self.assertEqual(self.facade_rows["event"], [("pdd", "tok2", {"y": 2})])
        self.assertEqual(self.facade_rows["status"], [("dy", "tok", "READY")])
        self.assertEqual(self.facade_rows["capability_changed"], [("pdd",)])
        self.assertEqual(self.facade_rows["cleanup_finished"], [("dy",)])

    def test_bind_controller_and_preflight_fan_out_to_both(self):
        controller = object()
        self.composite.bind_controller(controller)
        self.assertEqual(self.dual.controllers, [controller])
        self.assertEqual(self.native.controllers, [controller])
        self.assertTrue(self.composite.start_preflight())
        self.assertEqual(self.dual.preflights, ["dual"])
        self.assertEqual(self.native.preflights, ["native"])

    def test_dispose_fans_out_and_requires_both_done(self):
        self.assertTrue(self.composite.dispose())
        self.assertEqual(self.dual.disposes, ["dual"])
        self.assertEqual(self.native.disposes, ["native"])
        # If either underlying source reports cleanup pending (False), the facade
        # must also report pending rather than True.
        self.native.disposes.clear()
        self.native.dispose = Mock(return_value=False)
        self.assertFalse(self.composite.dispose())

    def test_config_property_forwards_dual_config(self):
        cfg = SimpleNamespace(port=23456)
        self.dual.config = cfg
        self.assertIs(self.composite.config, cfg)

    def test_release_routes_exact_shop_and_preserves_pending_proof(self):
        self.dual.release_session = Mock(return_value=True)
        self.native.release_session = Mock(side_effect=[True, False, True])
        self.assertTrue(self.composite.release_session("dy"))
        self.native.release_session.assert_called_once_with("dy")
        self.dual.release_session.assert_not_called()
        self.assertFalse(self.composite.release_session("pdd"))
        self.assertEqual(self.native.release_session.call_args_list,
                         [unittest.mock.call("dy"), unittest.mock.call("pdd")])
        self.assertEqual(self.dual.disposes + self.native.disposes, [])
        self.assertTrue(self.composite.release_session("pdd"))

    def test_missing_release_is_not_treated_as_success(self):
        self.assertFalse(self.composite.release_session("pdd"))

    def test_unknown_platform_release_uses_dual_fallback(self):
        self.dual.release_session = Mock(return_value=True)
        self.native.release_session = Mock(return_value=False)
        self.assertTrue(self.composite.release_session("unknown-platform"))
        self.dual.release_session.assert_called_once_with("unknown-platform")
        self.native.release_session.assert_not_called()


if __name__ == "__main__":
    unittest.main()
