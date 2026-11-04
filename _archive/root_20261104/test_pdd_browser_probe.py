import os
import tempfile
import unittest
from pathlib import Path
from tools.pdd_browser_probe import (
    configure_playwright_browser_path,
    pending_count_from_text,
    request_descriptor,
)


class BrowserProbeTests(unittest.TestCase):
    def test_request_descriptor_drops_query_and_other_hosts(self):
        self.assertEqual(
            request_descriptor("POST", "https://mms.pinduoduo.com/chat/list?token=secret"),
            {"method": "POST", "path": "/chat/list"},
        )
        self.assertIsNone(request_descriptor("GET", "https://example.com/chat/list"))

    def test_pending_count(self):
        self.assertEqual(pending_count_from_text("当前待回复人数： 12"), 12)
        self.assertIsNone(pending_count_from_text("没有相关字段"))

    def test_bundled_browser_path_is_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled = Path(tmp) / ".browsers"
            bundled.mkdir()
            previous = os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
            try:
                self.assertEqual(configure_playwright_browser_path(Path(tmp)), str(bundled.resolve()))
                self.assertEqual(os.environ.get("PLAYWRIGHT_BROWSERS_PATH"), str(bundled.resolve()))
            finally:
                os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
                if previous is not None:
                    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = previous


if __name__ == "__main__":
    unittest.main()
