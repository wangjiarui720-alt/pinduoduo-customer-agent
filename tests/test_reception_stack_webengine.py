"""Offline Chromium smoke test for the reception stack; no accounts or network."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = r'''
import sys, time
sys.path.insert(0, sys.argv[1])
from PyQt6.QtCore import Qt, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor
from PyQt6.QtWebEngineWidgets import QWebEngineView
from ui.reception_page_stack import ReceptionPageStack

class DenyNetwork(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, request):
        if request.requestUrl().scheme() not in ('about', 'data'):
            request.block(True)

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
def qt_log(level, context, message):
    print('qt:', message, file=sys.stderr, flush=True)
qInstallMessageHandler(qt_log)
app = QApplication([sys.argv[0]])
print('stage: app', flush=True)
window = QWidget()
print('stage: window', flush=True)
window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
layout = QVBoxLayout(window)
stack = ReceptionPageStack(window)
print('stage: stack', flush=True)
layout.addWidget(stack)
empty = QWidget()
stack.addWidget(empty)
stack.set_empty_page(empty)
print('stage: empty', flush=True)
profile = QWebEngineProfile()
print('stage: profile', flush=True)
interceptor = DenyNetwork(profile)
profile.setUrlRequestInterceptor(interceptor)
views = []
loaded = []
for number in range(2):
    view = QWebEngineView()
    page = QWebEnginePage(profile, view)
    view.setPage(page)
    page.loadFinished.connect(lambda ok, n=number: loaded.append((n, ok)))
    stack.addWidget(view)
    view.setHtml('<html><body>演示<script>window.ticks=0;setInterval(()=>window.ticks++,50)</script></body></html>')
    views.append(view)
window.resize(800, 600)
window.show()
print('stage: shown', flush=True)
stack.setCurrentWidget(views[0])
def spin(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('browser test timed out')
spin(lambda: len(loaded) == 2)
print('stage: loaded', flush=True)
assert all(ok for _, ok in loaded), loaded
assert empty.isHidden() and all(view.isVisible() and view.width() > 0 for view in views)
values = {}
for index, view in enumerate(views):
    view.page().runJavaScript('window.ticks', lambda value, n=index: values.update({n:value}))
spin(lambda: len(values) == 2)
initial = dict(values)
stack.setCurrentWidget(views[1])
end = time.monotonic() + .8
while time.monotonic() < end:
    app.processEvents()
    time.sleep(.01)
values.clear()
for index, view in enumerate(views):
    view.page().runJavaScript('window.ticks', lambda value, n=index: values.update({n:value}))
spin(lambda: len(values) == 2)
assert all(isinstance(values[n], (int, float)) and values[n] > initial[n] for n in range(2)), (initial, values)
assert empty.isHidden() and all(view.isVisible() and view.width() > 0 for view in views)
stack.setCurrentWidget(empty)
app.processEvents()
assert empty.isVisible() and all(view.isVisible() for view in views)
before_empty = dict(values)
end = time.monotonic() + .8
while time.monotonic() < end:
    app.processEvents()
    time.sleep(.01)
values.clear()
for index, view in enumerate(views):
    view.page().runJavaScript('window.ticks', lambda value, n=index: values.update({n:value}))
spin(lambda: len(values) == 2)
assert all(isinstance(values[n], (int, float)) and values[n] > before_empty[n] for n in range(2)), (before_empty, values)
print('stage: verified', flush=True)
window.close()
window.deleteLater()
app.processEvents()
print('STACK_WEBENGINE_OFFLINE_PASS')
'''


class ReceptionStackWebEngineTests(unittest.TestCase):
    def test_two_offrecord_pages_continue_after_switch(self):
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix='reception-stack-offline-',
                                     ignore_cleanup_errors=True) as directory:
            root = Path(directory)
            script = root / 'run.py'
            script.write_text(SCRIPT, encoding='utf-8')
            env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'PATH', 'COMSPEC', 'PATHEXT')
                   if key in os.environ}
            for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME'):
                env[key] = str(root)
            env.update(QT_QPA_PLATFORM='windows' if os.name == 'nt' else 'offscreen',
                       QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu --disable-logging',
                       PYTHONDONTWRITEBYTECODE='1')
            for scale in ('1', '1.5'):
                with self.subTest(scale=scale):
                    env['QT_SCALE_FACTOR'] = scale
                    result = subprocess.run([sys.executable, '-I', '-X', 'utf8', '-X', 'faulthandler', str(script), str(repo)],
                                            cwd=root, env=env, capture_output=True, text=True, encoding='utf-8',
                                            errors='replace', timeout=40)
                    self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
                    self.assertIn('STACK_WEBENGINE_OFFLINE_PASS', result.stdout)
