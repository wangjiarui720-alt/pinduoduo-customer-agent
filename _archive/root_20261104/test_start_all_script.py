import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class StartAllLauncherTests(unittest.TestCase):
    def test_launcher_uses_read_only_probe_and_preserves_all_shop_registration(self):
        script = (ROOT / "start_all.bat").read_text(encoding="utf-8")

        self.assertIn("PDD_TITAN_REGISTER_SHOPS=*", script)
        self.assertIn('set "ROOT=%~dp0"', script)
        self.assertNotIn("C:\\Users\\Administrator\\pinduoduo-customer-agent", script)
        self.assertIn("detect_running_app.ps1", script)
        self.assertNotIn("wmic process", script.lower())
        self.assertNotIn("taskkill", script.lower())
        self.assertNotIn("pause", script.lower())
        self.assertNotIn('set "TYPESAFE_API_KEY=', script)
        self.assertNotIn("apikey_", script.lower())

    def test_probe_uses_mutex_and_strict_process_identity(self):
        script = (ROOT / "tools" / "detect_running_app.ps1").read_text(encoding="utf-8")

        self.assertIn("OpenExisting", script)
        self.assertIn("Get-CimInstance Win32_Process", script)
        self.assertIn("CommandLine", script)
        self.assertIn("ExecutablePath", script)
        self.assertIn("app\\.py", script)
        self.assertIn(".venv\\Scripts\\pythonw.exe", script)
        self.assertIn("exit 1", script)
        self.assertIn("exit 0", script)

    def test_hidden_launcher_is_portable_and_keeps_titan_scope(self):
        script = (ROOT / "start_hidden.vbs").read_text(encoding="utf-8")

        self.assertIn("GetParentFolderName", script)
        self.assertIn("PDD_TITAN_REGISTER_SHOPS", script)
        self.assertIn('= "*"', script)
        self.assertNotIn("C:\\Users\\Administrator\\pinduoduo-customer-agent", script)


if __name__ == "__main__":
    unittest.main()
