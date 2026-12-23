"""Native input confined to the exact QWebEnginePage held by the host.

No desktop focus, global keyboard injection, page discovery, or platform API.
The renderer installs its context guard before this function may be called.
"""
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtGui import QKeyEvent


def hold_owned_page_active(page):
    """Keep a bounded host operation runnable without showing/focusing its view.

    Hidden Chromium views can delay script callbacks and native input past the
    renderer dispatch lease. This changes page visibility, not widget selection.
    The caller must release on completion/timeout. Nested reads share ownership.
    """
    from PyQt6.QtWebEngineCore import QWebEnginePage
    if not isinstance(page, QWebEnginePage):
        return lambda: None  # Injectable transports used by isolated unit tests.
    view, _ = owned_input_target(page)
    state = getattr(page, '_reception_activity_hold', None)
    if state is None:
        state = {'count': 0}
        page._reception_activity_hold = state
    state['count'] += 1
    released = False
    try:
        page.setVisible(True)
    except Exception:
        state['count'] -= 1
        raise

    def release():
        nonlocal released
        if released:
            return
        released = True
        state['count'] -= 1
        if state['count'] == 0:
            try:
                if view.page() is page:
                    page.setVisible(view.isVisible())
            except RuntimeError:
                pass  # The owned page/view was destroyed while work expired.
    return release


def owned_input_target(page):
    # WebView2 page：无 QWebEngineView，返回 (page, page) 作为 target，回车走
    # page.send_enter()（CDP Input.dispatchKeyEvent，替代 Qt focusProxy 注入）。
    if hasattr(page, "send_enter"):
        return page, page
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    view = QWebEngineView.forPage(page)
    if view is None or view.page() is not page:
        raise RuntimeError("owned_browser_view_unavailable")
    proxy = view.focusProxy()
    if proxy is None or not view.isAncestorOf(proxy):
        raise RuntimeError("owned_browser_input_unavailable")
    return view, proxy


def run_owned_page_script(page, script, callback, *, timeout_ms):
    """Bound script activity to its original deadline, without selecting a view.

    Late callbacks still reach the original token/deadline checks. Visibility
    does not extend a transport lease or grant any message/send permission.
    """
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWebEngineCore import QWebEnginePage
    if not isinstance(page, QWebEnginePage):
        return page.runJavaScript(script, callback)
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 300000:
        raise ValueError("owned_script_deadline_required")
    release = hold_owned_page_active(page)
    timer = QTimer(page)
    timer.setSingleShot(True)
    released = False

    def finish():
        nonlocal released
        if released:
            return
        released = True
        try:
            page.destroyed.disconnect(finish)
        except (RuntimeError, TypeError):
            pass
        try:
            timer.stop()
            timer.deleteLater()
        except RuntimeError:
            pass
        release()

    def received(raw):
        finish()
        callback(raw)

    timer.timeout.connect(finish)
    page.destroyed.connect(finish)
    try:
        timer.start(timeout_ms)
        return page.runJavaScript(script, received)
    except Exception:
        finish()
        raise


def send_owned_enter(page, target):
    view, proxy = target
    # WebView2 page：回车经 CDP Input.dispatchKeyEvent 注入。
    if view is page and hasattr(page, "send_enter"):
        page.send_enter()
        return
    if owned_input_target(page) != (view, proxy):
        raise RuntimeError("owned_browser_input_changed")
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(proxy, QKeyEvent(
            kind, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r"))
