"""交付自检脚本的纯逻辑部分。"""
import unittest

from scripts import verify_delivery as vd


class VerifyDeliveryTests(unittest.TestCase):
    def setUp(self):
        vd.RESULTS.clear()

    def tearDown(self):
        vd.RESULTS.clear()

    def test_flat_collects_nested_keys(self):
        keys = vd._flat({"llm": {"api_key": 1, "model_name": "x"}, "db_path": ""})
        self.assertIn("llm", keys)
        self.assertIn("llm.api_key", keys)
        self.assertIn("db_path", keys)

    def test_record_appends_result(self):
        vd.record("PASS", "示例", "ok")
        self.assertEqual(vd.RESULTS, [("PASS", "示例", "ok")])

    def test_python_version_check_runs(self):
        vd.check_python()
        self.assertEqual(len(vd.RESULTS), 1)
        self.assertIn(vd.RESULTS[0][0], {"PASS", "FAIL"})

    def test_main_returns_exit_code(self):
        code = vd.main()
        self.assertIn(code, (0, 1))
        self.assertTrue(vd.RESULTS)


if __name__ == "__main__":
    unittest.main()
