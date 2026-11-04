"""Real finish closures and small Qt event loop; no WebEngine or profiles."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from scripts import run_reception_readonly_diagnostics as readonly
from tests import test_reception_readonly_completion as completion
from core.reception_routes import reception_page_kind


def bind_context(ctx):
    namespace={**readonly.__dict__, "time":SimpleNamespace(monotonic=lambda:ctx.now),
               "reception_page_kind":reception_page_kind}
    exec(compile(completion.actual_callback_closures(), "<actual-finish-with-owned-observer>", "exec"),namespace)
    return namespace["offline_factory"](ctx)


class ReadonlyFinishLifecycleTests(unittest.TestCase):
    def context(self):
        ctx,_=completion.ReadonlyCompletionTests().context()
        ctx.events=[]
        ctx.app.quit=Mock(side_effect=lambda:ctx.events.append("quit"))
        ctx.timer.stop=Mock(side_effect=lambda:ctx.events.append("timer_stop"))
        return ctx

    def test_finish_retires_pending_before_dispose_and_quit_and_never_reenters(self):
        ctx=self.context()
        def dispose():
            ctx.events.append("observer_start")
            functions["poll"]()  # The nested cleanup event loop must not sample.
            pending_callback(completion.ReadonlyCompletionTests.raw())
            functions["finish"]("nested_wrong_status")
            functions["dispose_observer_once"]()
            ctx.events.append("observer_done")
        ctx.observer=SimpleNamespace(dispose=Mock(side_effect=dispose))
        functions=bind_context(ctx)
        functions["poll"]()
        pending_callback=ctx.queue.pop()[1]
        functions["finish"]("duration_complete")
        functions["finish"]("duplicate_wrong_status")
        functions["dispose_observer_once"]()  # Same gate as finally fallback.
        self.assertEqual(ctx.events,["timer_stop","observer_start","observer_done","quit"])
        self.assertEqual(ctx.result["status"],"duration_complete")
        self.assertEqual(ctx.result["samples"],[])
        self.assertEqual(ctx.queue,[])
        ctx.observer.dispose.assert_called_once()
        ctx.app.quit.assert_called_once()

    def test_throwing_observer_records_fixed_failure_but_quit_and_fallback_do_not_retry(self):
        ctx=self.context()
        ctx.observer=SimpleNamespace(dispose=Mock(side_effect=RuntimeError("PRIVATE_CALLBACK_TOKEN")))
        functions=bind_context(ctx)
        functions["finish"]("sample_complete")
        functions["dispose_observer_once"]()
        self.assertEqual(ctx.result["cleanup_status"],"partial")
        self.assertEqual(ctx.result["cleanup_failures"],["OBSERVER_DISPOSE_FAILED"])
        ctx.observer.dispose.assert_called_once()
        ctx.app.quit.assert_called_once()
        self.assertNotIn("PRIVATE",json.dumps(ctx.result)+json.dumps(ctx.saved))

    def test_timer_exception_does_not_skip_observer_or_escape_qt_slot(self):
        ctx=self.context()
        ctx.timer.stop.side_effect=RuntimeError("PRIVATE_TIMER")
        ctx.observer=SimpleNamespace(dispose=Mock())
        functions=bind_context(ctx)
        functions["finish"]("duration_complete")
        self.assertEqual(ctx.result["cleanup_failures"],["TIMER_STOP_FAILED"])
        ctx.observer.dispose.assert_called_once()
        ctx.app.quit.assert_called_once()

    def test_every_active_finish_reason_runs_the_same_before_quit_cleanup(self):
        for reason in ("duration_complete","sample_complete","completion_check_failed",
                       "verified_account_binding_mismatch","owned_page_or_binding_changed"):
            with self.subTest(reason=reason):
                ctx=self.context()
                ctx.observer=SimpleNamespace(dispose=Mock(side_effect=lambda:ctx.events.append("observer")))
                functions=bind_context(ctx)
                functions["finish"](reason)
                self.assertEqual(ctx.events,["timer_stop","observer","quit"])


QT_SCRIPT=r"""
import importlib.util,json,tempfile
from pathlib import Path
from types import SimpleNamespace
from PyQt6.QtCore import QCoreApplication,QTimer
from tests.test_reception_readonly_finish_lifecycle import bind_context
from tests.test_reception_readonly_completion import ReadonlyCompletionTests

folder=Path('temp/onedesk-rea/reception-semantics-live-20261022')
load=importlib.util.spec_from_file_location('actual_subject_cleanup_lifecycle',folder/'run_native_subject_observer.py')
runner=importlib.util.module_from_spec(load);load.loader.exec_module(runner)
app=QCoreApplication([]);events=[]
class Page:
 def __init__(self):self.disposed=False
 def runJavaScript(self,script,callback):
  events.append('cleanup_request')
  if self.disposed:raise RuntimeError('PRIVATE_ALREADY_DISPOSED')
  def completed():
   events.append('cleanup_callback')
   callback({'subscription_installed':True,'handle_verified':True,'unsubscribe_called':True,
    'cleanup_verified':True,'cleanup_reason':'explicit_cleanup','diagnostics':[]})
  QTimer.singleShot(10,completed)
page=Page()
def destroy_page():
 page.disposed=True;events.append('page_dispose')
# Mirrors NativeReceptionUI's existing aboutToQuit->dispose connection.
app.aboutToQuit.connect(destroy_page)
ctx,_=ReadonlyCompletionTests().context();ctx.app=app;ctx.timer=QTimer(app)
with tempfile.TemporaryDirectory() as directory:
 spec=json.loads((folder/'native-subject-observer-schema.json').read_text(encoding='utf-8'))
 ctx.observer=runner.SubjectCleanupObserver(page,'OWNED_CLEANUP',spec,Path(directory)/'cleanup.json')
 functions=bind_context(ctx)
 manual=__import__('sys').argv[1]=='manual'
 QTimer.singleShot(0,app.quit if manual else lambda:functions['finish']('duration_complete'))
 app.exec()
 functions['dispose_observer_once']()
 functions['dispose_observer_once']()
 saved=json.loads((Path(directory)/'cleanup.json').read_text(encoding='utf-8'))
 print(json.dumps({'events':events,'cleanup':saved,'framework':ctx.result}))
"""


class ReadonlyFinishQtTests(unittest.TestCase):
    def qt(self, mode):
        environment=dict(os.environ);environment["QT_QPA_PLATFORM"]="offscreen"
        run=subprocess.run([sys.executable,"-X","utf8","-c",QT_SCRIPT,mode],
            cwd=Path(__file__).resolve().parents[1],env=environment,text=True,encoding="utf-8",
            capture_output=True,check=True,timeout=10)
        self.assertNotIn("PRIVATE",run.stdout)
        return json.loads(run.stdout)

    def test_real_qt_cleanup_callback_happens_before_about_to_quit_page_disposal(self):
        result=self.qt("normal")
        self.assertEqual(result["events"],["cleanup_request","cleanup_callback","page_dispose"])
        self.assertEqual(result["cleanup"]["status"],"confirmed")
        self.assertTrue(result["cleanup"]["callback_received"])
        self.assertTrue(result["cleanup"]["unsubscribe_called"])
        self.assertTrue(result["cleanup"]["cleanup_verified"])

    def test_manual_early_page_disposal_remains_unconfirmed_not_fabricated_unsubscribe(self):
        result=self.qt("manual")
        self.assertEqual(result["events"],["page_dispose","cleanup_request"])
        self.assertEqual(result["cleanup"]["status"],"failed")
        self.assertFalse(result["cleanup"]["callback_received"])
        self.assertFalse(result["cleanup"]["unsubscribe_called"])
        self.assertFalse(result["cleanup"]["cleanup_verified"])


if __name__=="__main__":
    unittest.main()
