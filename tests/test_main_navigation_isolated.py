"""Run the real shell-navigation regression with inert business pages.

The subprocess receives temporary source copies, a throwaway profile and no
network, database, store runtime, or account credentials.
"""
import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


_EXTRA = r'''platform.platform=lambda *a,**k:'Windows-10'
import qframelesswindow.utils.win32_utils as win_utils
win_utils.isWin7=lambda:False
win_utils.isWin11=lambda:False
quota_module = types.ModuleType('core.quota_client')
quota_module.quota_client = denied
core.quota_client = quota_module
sys.modules['core.quota_client'] = quota_module
import importlib.util
spec=importlib.util.spec_from_file_location('nav_main_test',root/'nav_main_test.py')
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class Dashboard(m._View):
 enter_reception=pyqtSignal()
 open_shop=pyqtSignal(str)
 open_pending_reviews=pyqtSignal()
 def __init__(self,reception,parent=None):
  super().__init__(parent)
  from PyQt6.QtWidgets import QPushButton
  self.review_button = QPushButton("Review",self)
  self.review_button.clicked.connect(self.open_pending_reviews)
 def focus_pending_review_shortcut(self):
  self.review_button.setFocus()
class Help(m._View):
 return_requested=pyqtSignal()
class Quality(m._View):
 reconciliation_requested=pyqtSignal(object)
m._FAKES.update({
 'ui.reception_dashboard':('ReceptionDashboard',Dashboard),
 'ui.reception_help':('ReceptionHelpUI',Help),
 'ui.reply_quality_ui':('ReplyQualityUI',Quality),
 'ui.membership_plans':('MembershipPlansView',None),
 'ui.membership_orders':('MembershipOrdersView',None),
})
class QualityNavigation(m.MainNavigationTests):
 def test_quality_route_reuses_registered_page(self):
  window = self.window
  quality = window.reply_quality_view
  window.switchTo(quality)
  self.assertIs(window.stackedWidget.currentWidget(), quality)
  window.switchTo(window.native_reception_view)
  self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
  window.switchTo(quality)
  self.assertIs(window.stackedWidget.currentWidget(), quality)

 def test_pending_reviews_does_not_refresh_after_nested_navigation(self):
  window = self.window
  workspace = window.learning_workspace_view
  workspace.open_pending_reviews = m.Mock()
  original = window.switchTo

  def switch_and_interrupt(page):
   original(page)
   if page is workspace:
    original(window.native_reception_view)

  with m.patch.object(window, "switchTo", side_effect=switch_and_interrupt):
   window._open_pending_reviews()
  self.assertIs(window.stackedWidget.currentWidget(), window.native_reception_view)
  workspace.open_pending_reviews.assert_not_called()

suite=unittest.TestSuite([
 m.MainNavigationTests('test_more_menu_excludes_obsolete_login_and_shop_pages'),
 QualityNavigation('test_quality_route_reuses_registered_page'),
 QualityNavigation('test_pending_reviews_does_not_refresh_after_nested_navigation'),
 m.MainNavigationTests('test_dashboard_and_reception_open_pending_reviews'),
 m.MainNavigationTests('test_shop_products_shortcut_opens_the_exact_shop_product_tab'),
 m.MainNavigationTests('test_shop_reference_return_is_dismissed_by_newer_navigation'),
 m.MainNavigationTests('test_source_navigation_does_not_override_a_newer_page'),
 m.MainNavigationTests('test_source_navigation_returns_to_settings_if_target_changes_on_show'),
 m.MainNavigationTests('test_partial_duty_banner_opens_shop_attention_filter'),
 m.MainNavigationTests('test_settings_reception_attention_opens_the_same_shop_filter'),
 m.MainNavigationTests('test_network_diagnostics_followups_return_to_origin'),
])
result=unittest.TextTestRunner(verbosity=2).run(suite)
# Release native windows only after the last test, while Qt is still alive.
for window in m.MainNavigationTests.retained_windows:
 window.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
m.MainNavigationTests.retained_windows.clear()
raise SystemExit(not result.wasSuccessful())
'''


def isolated_runner(repo):
    # Reuse the already reviewed offline harness without importing its module.
    path = repo / 'tests' / 'test_more_visible_isolated.py'
    module = ast.parse(path.read_text(encoding='utf-8'))
    values = [node.value for node in module.body if isinstance(node, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == '_RUNNER' for t in node.targets)]
    if len(values) != 1:
        raise AssertionError('isolated titlebar harness not found')
    source = ast.literal_eval(values[0])
    prefix, separator, _ = source.partition('class MoreVisibleTest(unittest.TestCase):')
    if not separator:
        raise AssertionError('isolated titlebar harness has changed')
    needle = 'from PyQt6.QtCore import Qt,pyqtSignal,QPoint,QRect,QCoreApplication,QEvent'
    replacement = (needle + ',QSettings\n'
        'QSettings.setDefaultFormat(QSettings.Format.IniFormat)\n'
        'QSettings.setPath(QSettings.Format.IniFormat,QSettings.Scope.UserScope,str(root))\n'
        'QSettings.setPath(QSettings.Format.IniFormat,QSettings.Scope.SystemScope,str(root))')
    if prefix.count(needle) != 1:
        raise AssertionError('isolated Qt setup has changed')
    return prefix.replace(needle, replacement, 1) + _EXTRA


class MainNavigationIsolatedTests(unittest.TestCase):
    def test_more_menu_routes_at_standard_and_high_dpi(self):
        repo = Path(__file__).resolve().parents[1]
        source = isolated_runner(repo)
        for scale in ('1', '1.5'):
            with self.subTest(scale=scale), tempfile.TemporaryDirectory(prefix='nav-shell-qt-') as name:
                root = Path(name)
                (root / 'ui').mkdir()
                for file in ('main_ui.py', 'theme.py', 'membership_avatar.py', 'membership_quota_badge.py'):
                    shutil.copy2(repo / 'ui' / file, root / 'ui' / file)
                shutil.copy2(repo / 'tests' / 'test_main_navigation.py', root / 'nav_main_test.py')
                runner = root / 'runner.py'
                runner.write_text(source, encoding='utf-8')
                inherited = ('PATH', 'SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT')
                env = {key: os.environ[key] for key in inherited if key in os.environ}
                for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'TEMP', 'TMP',
                            'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
                    env[key] = str(root)
                env.update(QT_QPA_PLATFORM='offscreen', QT_SCALE_FACTOR=scale)
                completed = subprocess.run([sys.executable, '-I', '-X', 'utf8', str(runner)],
                    cwd=root, env=env, capture_output=True, text=True, encoding='utf8',
                    errors='replace', timeout=60, check=False)
                output = completed.stdout + completed.stderr
                self.assertEqual(completed.returncode, 0, output)
                self.assertIn('test_more_menu_excludes_obsolete_login_and_shop_pages', output)
                self.assertIn('test_quality_route_reuses_registered_page', output)
                self.assertIn('test_dashboard_and_reception_open_pending_reviews', output)
                self.assertIn('test_pending_reviews_does_not_refresh_after_nested_navigation', output)
                self.assertIn('test_shop_products_shortcut_opens_the_exact_shop_product_tab', output)
                self.assertIn('test_shop_reference_return_is_dismissed_by_newer_navigation', output)
                self.assertIn('test_source_navigation_does_not_override_a_newer_page', output)
                self.assertIn('test_source_navigation_returns_to_settings_if_target_changes_on_show', output)
                self.assertIn('test_partial_duty_banner_opens_shop_attention_filter', output)
                self.assertIn('test_settings_reception_attention_opens_the_same_shop_filter', output)
                self.assertIn('test_network_diagnostics_followups_return_to_origin', output)
                self.assertIn('Ran 11 tests', output)
                self.assertIn('OK', output)


if __name__ == '__main__':
    unittest.main()
