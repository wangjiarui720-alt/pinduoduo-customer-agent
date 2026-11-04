import importlib.util,sys,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from ui import reception_shop_actions as m
def response(done):return dict(status='DELETED' if done else 'BLOCKED',reason='SYNTHETIC',deleted=done,retryable=not done,profile_archived=False,archive_path=None,can_send=False)
class QtRetry(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
 def make(self):
  a=m.NativeShopActions.__new__(m.NativeShopActions);a.clock=time.monotonic;a._deadlines={};a._delete_tokens={};a.host=SimpleNamespace(_disposed=False,status=SimpleNamespace(setText=Mock()));a.lifecycle=SimpleNamespace(delete=Mock(side_effect=[response(False),response(True)]));return a
 def wait_until(self, predicate):
  deadline=time.monotonic()+3.0
  while not predicate() and time.monotonic()<deadline:
   QTest.qWait(30)
  self.assertTrue(predicate(), 'Qt timer did not complete within 3 seconds')
 def test_real_timer_duplicate_does_not_overwrite_completion(self):
  a=self.make();a.delete('synthetic');a.delete('synthetic');self.wait_until(lambda: not a._delete_tokens)
  self.assertEqual(a.lifecycle.delete.call_count,2);self.assertEqual(a.host.status.setText.call_args.args[0],'店铺已删除，可点击 + 重新添加');self.assertFalse(a._deadlines);self.assertFalse(a._delete_tokens)
 def test_real_timer_dispose_cannot_continue(self):
  a=self.make();a.delete('synthetic');a.host._disposed=True;self.wait_until(lambda: not a._delete_tokens)
  self.assertEqual(a.lifecycle.delete.call_count,1);self.assertFalse(a._delete_tokens)
if __name__=='__main__':unittest.main(verbosity=2)
