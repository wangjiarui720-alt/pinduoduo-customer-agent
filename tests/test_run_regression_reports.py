import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import run_regression


class RegressionReportTests(unittest.TestCase):
    def test_single_worker_cannot_return_a_report_for_different_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "report.json"
            report.write_text(json.dumps([{"module": "tests.old", "ran": 10, "fail": 0, "error": 0}]),
                              encoding="utf-8")
            result = SimpleNamespace(returncode=0, stdout="RUNNER DONE")
            with patch.object(run_regression.subprocess, "run", return_value=result):
                self.assertEqual(run_regression.run_batch(["tests.current"], report, 10), (None, False))

    def test_failed_parallel_worker_cannot_reuse_a_previous_run_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            temp = root / "temp"
            temp.mkdir()
            previous = temp / "reg_batch0.json"
            previous.write_text(json.dumps([{"module": "tests.old", "ran": 10, "fail": 0, "error": 0}]),
                                encoding="utf-8")
            report = [{"module": "tests.current", "ran": 1, "fail": 0, "error": 0}]
            worker = Mock(returncode=1)
            worker.wait.return_value = 1
            with (
                patch.object(run_regression, "ROOT", root),
                patch.object(run_regression, "all_test_modules", return_value={"tests.current"}),
                patch.object(run_regression.sys, "argv", ["run_regression.py"]),
                patch.object(run_regression.subprocess, "Popen", return_value=worker) as spawn,
                patch.object(run_regression, "run_batch", return_value=(report, False)) as serial,
            ):
                self.assertEqual(run_regression.main(), 0)
            self.assertTrue(previous.is_file())
            self.assertNotEqual(Path(spawn.call_args.args[0][4]), previous)
            serial.assert_called_once()
            self.assertEqual(serial.call_args.args[0], ["tests.current"])
