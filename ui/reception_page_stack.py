"""Keep store pages laid out while only the selected page accepts focus."""

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QApplication, QStackedLayout, QStackedWidget, QWidget


class ReceptionPageStack(QStackedWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout().setStackingMode(QStackedLayout.StackingMode.StackAll)
        self._redirecting_focus = False
        self._last_allowed_focus = None
        self._empty_page = None
        self.currentChanged.connect(self._sync_empty_page)
        # A window, rather than the intermediate stack, owns Qt's tab traversal.
        # Watch its final FocusIn target, including dynamically created renderer
        # focus proxies, without changing any page's focus policy or visibility.
        QApplication.instance().installEventFilter(self)

    def set_empty_page(self, page):
        """Hide the guide behind browser pages without hiding live browsers."""
        if self.indexOf(page) < 0:
            raise ValueError('empty page must belong to the stack')
        self._empty_page = page
        self._sync_empty_page()

    def _sync_empty_page(self, *_args):
        page = self._empty_page
        if page is not None:
            page.setVisible(self.currentWidget() is page)

    def _is_covered_page(self, widget):
        if not isinstance(widget, QWidget) or widget.window() is not self.window():
            return False
        page = widget
        while page is not None and page.parentWidget() is not self:
            page = page.parentWidget()
        return (page is not None and self.indexOf(page) >= 0
                and page is not self.currentWidget())

    def _next_allowed_focus(self, origin, forward):
        widget = origin
        seen = set()
        while widget not in seen:
            seen.add(widget)
            widget = widget.nextInFocusChain() if forward else widget.previousInFocusChain()
            if widget in seen:
                break
            if (widget.window() is self.window() and widget.isVisibleTo(self.window())
                    and widget.isEnabled()
                    and widget.focusPolicy() & Qt.FocusPolicy.TabFocus
                    and not self._is_covered_page(widget)):
                proxy = widget
                proxies = set()
                while proxy.focusProxy() is not None and proxy not in proxies:
                    proxies.add(proxy)
                    proxy = proxy.focusProxy()
                if (proxy.window() is self.window() and not self._is_covered_page(proxy)
                        and proxy.isEnabled() and proxy.isVisibleTo(self.window())):
                    return widget
        return None

    def _previous_allowed_focus(self):
        widget = self._last_allowed_focus
        try:
            if (widget is not None and widget.window() is self.window()
                    and widget.isEnabled() and widget.isVisibleTo(self.window())
                    and not self._is_covered_page(widget)):
                return widget
        except RuntimeError:
            # A removed page or tool may already have lost its C++ widget.
            self._last_allowed_focus = None
        return None

    def eventFilter(self, watched, event):
        if (event.type() != QEvent.Type.FocusIn or not isinstance(watched, QWidget)
                or watched.window() is not self.window()):
            return False
        if not self._is_covered_page(watched):
            # Retain the wrapper too: Chromium's internal proxy may otherwise
            # have no Python owner while its C++ widget is still alive.
            self._last_allowed_focus = watched
        elif not self._redirecting_focus:
            self._redirecting_focus = True
            try:
                if event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
                    target = self._next_allowed_focus(
                        watched, event.reason() == Qt.FocusReason.TabFocusReason)
                else:
                    # Background script/native focus must not redirect the
                    # user's next keystroke away from the current page/tools.
                    target = self._previous_allowed_focus() or self._next_allowed_focus(watched, True)
                if target is None:
                    watched.clearFocus()
                else:
                    target.setFocus(event.reason())
            finally:
                self._redirecting_focus = False
            return True
        return False
