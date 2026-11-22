"""The shell must not present reference-image values as real status."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QLabel, QWidget
from core.version import APP_VERSION
from ui.main_ui import VutideTitleBar


class TitlebarMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reference_percentage_and_executable_version_are_not_shown(self):
        # The placeholder status disc (blue circle with "—") was removed:
        # it had no data source and read as a broken metric.
        # Qt may infer the version from pythonw.exe, which is not our product.
        previous = QApplication.applicationVersion()
        QApplication.setApplicationVersion('99.88.77-python')
        parent = QWidget()
        bar = VutideTitleBar(parent)
        try:
            self.assertIsNone(bar.findChild(QLabel, 'shell-status-badge'))
            version = bar.findChild(QLabel, 'shell-version-label')
            self.assertEqual(version.text(), APP_VERSION)
            self.assertNotEqual(version.text(), '99.88.77-python')
        finally:
            bar.close()
            parent.close()
            parent.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QApplication.setApplicationVersion(previous)


if __name__ == '__main__':
    unittest.main()
