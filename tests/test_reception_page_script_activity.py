"""Bounded page activity: no selected view, input, network, or lease extension."""
import unittest
from unittest.mock import patch
from ui.reception_native_input import run_owned_page_script
class Signal:
 def __init__(self):self.slots=[]
 def connect(self,cb):self.slots.append(cb)
 def disconnect(self,cb):self.slots.remove(cb)
 def emit(self):
  for cb in tuple(self.slots):cb()
class Page:
 def __init__(self):self.destroyed=Signal();self.callback=None;self.fail=False
 def runJavaScript(self,code,callback):
  if self.fail:raise RuntimeError('script unavailable')
  self.callback=callback
class Timer:
 instances=[]
 def __init__(self,parent):self.timeout=Signal();self.stopped=False;self.deleted=False;self.__class__.instances.append(self)
 def setSingleShot(self,x):pass
 def start(self,ms):self.ms=ms
 def stop(self):self.stopped=True
 def deleteLater(self):self.deleted=True
class ActivityTests(unittest.TestCase):
 def setUp(self):
  self.page=Page();self.releases=[];self.callbacks=[];Timer.instances=[]
  self.patches=[patch('PyQt6.QtWebEngineCore.QWebEnginePage',Page),patch('PyQt6.QtCore.QTimer',Timer),patch('ui.reception_native_input.hold_owned_page_active',side_effect=lambda page:lambda:self.releases.append(page))]
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def start(self):run_owned_page_script(self.page,'read-only',self.callbacks.append,timeout_ms=1200)
 def test_callback_releases_and_disconnects_without_leaking_page_handlers(self):
  for _ in range(3):
   self.start();self.assertEqual(len(self.page.destroyed.slots),1);self.page.callback('ok');self.assertEqual(self.page.destroyed.slots,[])
  self.assertEqual(len(self.releases),3);self.assertEqual(self.callbacks,['ok']*3)
 def test_timeout_releases_once_and_late_callback_reaches_original_checks(self):
  self.start();timer=Timer.instances[-1];timer.timeout.emit();self.assertEqual(len(self.releases),1)
  self.page.callback('late');self.assertEqual(self.callbacks,['late']);self.assertEqual(len(self.releases),1);self.assertTrue(timer.stopped)
 def test_exception_and_destroy_release(self):
  self.page.fail=True
  with self.assertRaises(RuntimeError):self.start()
  self.assertEqual(len(self.releases),1);self.page.fail=False;self.start();self.page.destroyed.emit();self.assertEqual(len(self.releases),2)
 def test_invalid_deadline_does_not_hold(self):
  for ms in (0,True,300001):
   with self.assertRaises(ValueError):run_owned_page_script(self.page,'',self.callbacks.append,timeout_ms=ms)
  self.assertEqual(self.releases,[])
if __name__=='__main__':unittest.main()
