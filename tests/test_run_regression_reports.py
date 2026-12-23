import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import run_regression


class RegressionReportTests(unittest.TestCase):
    def test_one_worker_starts_one_batch_at_a_time(self):
        with patch.object(run_regression.subprocess, "Popen") as spawn:
            batches = run_regression._start_batch_groups([["first"], ["second"]], Path("reports"), workers=1)
            self.assertEqual(next(batches)[:2], (0, ["first"]))
            spawn.assert_called_once()
            self.assertEqual(next(batches)[:2], (1, ["second"]))
            self.assertEqual(spawn.call_count, 2)

    def test_shop_card_isolation_uses_own_budget_and_requires_executed_test(self):
        module = run_regression.SHOP_CARD_ISOLATION
        rows = [{"module": module, "ran": 0, "fail": 0, "error": 0, "seconds": 0}]
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            with patch.object(run_regression, "run_batch", return_value=(rows, False)) as worker:
                self.assertEqual(run_regression._run_modules([module], 8, 240, output), 1)
            worker.assert_called_once_with([module], output / "shop_card_isolation.json", 960)

    def test_navigation_group_cannot_report_success_without_executing_case(self):
        module = "tests.test_main_navigation"
        name = module + ".Fixture.test_case"
        discovery = SimpleNamespace(stdout="RUNNER CASES " + json.dumps([name]))
        rows = [{"module": name, "ran": 0, "fail": 0, "error": 0, "seconds": 0}]
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(run_regression.subprocess, "run", return_value=discovery),
            patch.object(run_regression, "run_batch", return_value=(rows, False)),
        ):
            report = run_regression._run_navigation_cases(module, 10, Path(folder))
        self.assertEqual((report["ran"], report["error"]), (0, 1))
        self.assertEqual(report["cases"][0]["id"], name)

    def test_serial_failure_is_reported_without_repeating_same_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            module = "tests.current"
            worker = Mock()
            worker.wait.return_value = worker.poll.return_value = 1
            with (patch.object(run_regression.subprocess, "Popen", return_value=worker),
                  patch.object(run_regression, "run_batch", return_value=(None, True)) as serial):
                self.assertEqual(run_regression._run_modules([module], 1, 10, Path(folder)), 1)
            serial.assert_called_once()

    def test_interrupted_worker_reuses_only_the_reported_prefix(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            modules = ["tests.first", "tests.second"]
            prefix = [{"module": modules[0], "ran": 4, "fail": 0, "error": 0}]
            suffix = [{"module": modules[1], "ran": 2, "fail": 0, "error": 0}]
            report = output / "reg_batch0.json"
            report.write_text(json.dumps(prefix), encoding="utf-8")
            worker = Mock()
            worker.wait.return_value = worker.poll.return_value = 1
            with (patch.object(run_regression.subprocess, "Popen", return_value=worker),
                  patch.object(run_regression, "run_batch", return_value=(suffix, False)) as serial):
                self.assertEqual(run_regression._run_modules(modules, 2, 10, output), 0)
            serial.assert_called_once_with([modules[1]], str(report) + ".s", 10)
            self.assertIsNone(run_regression._read_batch_report(report, list(reversed(modules)), partial=True))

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
