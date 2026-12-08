"""Real Qt/Chromium value bridge, isolated profile and blocked network."""
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

started = time.monotonic()
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'windows' if os.name == 'nt' else 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-gpu --disable-logging --log-level=3'
os.environ.pop('QTWEBENGINE_REMOTE_DEBUGGING', None)
from PyQt6.QtCore import Qt, QObject
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor
from tests.test_reception_receipts import ReceiptStoreTests
from ui.reception_receipt_recovery import PddReceiptRecovery
from ui.reception_native_input import run_owned_page_script


class DenyNetwork(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().scheme() not in {'data', 'about'}:
            info.block(True)


QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication([sys.argv[0]])
profile = QWebEngineProfile()
deny = DenyNetwork(profile)
profile.setUrlRequestInterceptor(deny)
view = QWebEngineView()
view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
page = QWebEnginePage(profile, view)
view.setPage(page)
view.resize(800, 600)
view.show()
browser_ready_at = time.monotonic()


def spin(predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('isolated_receipt_browser_timeout')


fixture = ReceiptStoreTests()
fixture.setUp()
try:
    record = fixture.save()
    ready = []
    page.loadFinished.connect(ready.append)
    page.setHtml('<html><body>isolated receipt bridge</body></html>')
    spin(lambda: bool(ready))
    values = []
    page.runJavaScript('({request_id:1800000000000})', values.append)
    spin(lambda: bool(values))
    sid = 'synthetic-session'
    session = {'session_id': sid, 'platform': 'pinduoduo', 'identity_verified': True,
               'shop_id': 'shop-a', 'user_id': 'operator-a', 'auto_reply_enabled': False}
    controller = QObject()
    controller._sends = {}
    controller._page = lambda browser: page
    controller.host = SimpleNamespace(registry=SimpleNamespace(get=lambda _: session, list_sessions=lambda: [session]),
        browsers={sid: object()}, account_states={sid: 'verified'}, page_states={sid: ('ready', '')})
    recovery = PddReceiptRecovery(controller, store=fixture.store, autostart=False,
        clock=lambda: fixture.now, wall_clock=lambda: fixture.now)
    results = []
    recovery.receipt_confirmed.connect(lambda *args: results.append(args))
    account = {'schema_version': 1, 'platform': 'pinduoduo', 'account_identity_verified': True,
        'account_diagnostics': [], 'identity': {'shop_id': 'shop-a', 'operator_id': 'operator-a'},
        'identity_sources': {key: {'kind': 'window_descriptor', 'global_key': 'synthetic', 'path': [key],
            'evidence': 'synthetic owned account'} for key in ('shop_id', 'operator_id')},
        'account_state': {'login_expired': False, 'network_error': False}}
    changed_account = '--changed-account-after-history' in sys.argv
    account_script = ('(()=>{const account=' + json.dumps(account)
        + ';if(window.__receiptFixtureAccountChanged)account.identity.operator_id="other-operator";'
          'return account;})()')

    def history_script(ticket, *, extended_timeout=False):
        assert extended_timeout is False
        prefix = 'window.__receiptFixtureAccountChanged=true,' if changed_account else ''
        return '(' + prefix + json.dumps(fixture.envelope(ticket, record.context)) + ');'
    with patch('ui.reception_receipt_recovery.build_account_identity_script', return_value=account_script), \
            patch('ui.reception_receipt_recovery.build_pdd_receipt_reconcile_script', side_effect=history_script), \
            patch('ui.reception_receipt_recovery.run_owned_page_script', wraps=run_owned_page_script) as reads:
        recovery.tick()
        spin(lambda: bool(results) or recovery.phase == 'WAIT')
    report = {'qt_object_request_id_type': type(values[0]['request_id']).__name__,
        'production_recovery_phase': recovery.phase, 'reason': recovery.reason,
        'ledger': fixture.status(record.context), 'network_allowed': False, 'send_count': 0,
        'browser_reads': reads.call_count,
        'browser_start_seconds': browser_ready_at - started,
        'receipt_check_seconds': time.monotonic() - browser_ready_at}
    print(json.dumps(report))
    assert len(results) == (0 if changed_account else 1), report
    assert fixture.status(record.context) == ('SENT_UNVERIFIED' if changed_account else 'ANSWER_PRESENT'), report
    assert session['auto_reply_enabled'] is False
    recovery.dispose()
finally:
    fixture.doCleanups()
    view.close()
    page.deleteLater()
    app.processEvents()
    app.quit()
