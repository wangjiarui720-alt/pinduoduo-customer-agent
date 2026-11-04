import importlib.util
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

module_path = Path(__file__).resolve().parents[1] / "ui" / "log_ui.py"
spec = importlib.util.spec_from_file_location("staged_log_ui", module_path)
log_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = log_module
spec.loader.exec_module(log_module)


class RuntimeLogPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = log_module.LogUI()
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.app.processEvents()

    def test_batch_limit_filter_and_pause(self):
        def add(level, text):
            self.panel._sink(SimpleNamespace(record={
                "time": datetime.now(), "level": SimpleNamespace(name=level),
                "extra": {"module": "test"}, "name": "test", "message": text,
            }))
        for number in range(3100):
            add("INFO", f"批量日志 {number}")
        self.panel._flush()
        self.assertEqual(len(self.panel._logs), 3000)
        self.assertEqual(self.panel.model.rowCount(), 1000)
        self.panel.level_combo.setCurrentText("ERROR")
        self.panel._render()
        self.assertEqual(self.panel.model.rowCount(), 0)
        self.panel._toggle_pause()
        add("ERROR", "暂停后到达")
        self.panel._flush()
        self.assertEqual(self.panel.model.rowCount(), 0)
        self.panel._toggle_pause()
        self.assertEqual(self.panel.model.rowCount(), 1)


if __name__ == "__main__":
    unittest.main()
