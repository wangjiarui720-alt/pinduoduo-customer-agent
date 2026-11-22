"""Let legacy interaction tests observe the next Qt event-loop turn."""
from unittest.mock import patch

from PyQt6.QtTest import QTest
from ui.reception_shop_manager import _ScopedWidePolicySwitch


def pump_policy_inputs(test, app):
    """Pump only after completed switch input, never between press and release."""
    original_click = _ScopedWidePolicySwitch.click

    def click(switch):
        original_click(switch)
        app.processEvents()

    patches = [patch.object(_ScopedWidePolicySwitch, 'click', click)]
    for name in ('mouseClick', 'mouseRelease', 'keyClick', 'keyRelease'):
        original = getattr(QTest, name)

        def run(widget, *args, _original=original, **kwargs):
            _original(widget, *args, **kwargs)
            if isinstance(widget, _ScopedWidePolicySwitch):
                app.processEvents()

        patches.append(patch.object(QTest, name, staticmethod(run)))
    for patcher in patches:
        patcher.start()
        test.addCleanup(patcher.stop)
