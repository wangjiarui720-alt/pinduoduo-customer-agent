import unittest
from unittest.mock import patch

from core.cdp_poller_integration import _on_messages_read


class CdpPollerIntegrationTests(unittest.TestCase):
    def test_unverified_dom_preview_is_ignored(self):
        with patch("core.cdp_poller_integration._debug_log") as debug_log:
            _on_messages_read([{"text": "买家昵称\n请问什么时候发货\n12:30"}])

        debug_log.assert_called_once()
        self.assertIn("忽略未核验", debug_log.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
