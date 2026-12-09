"""Read the seven OneDesk-parity global settings with conservative defaults."""
import unittest

from core import reception_settings


class _Store:
    def __init__(self, payload):
        self.payload = payload

    def get(self, key, default=None):
        value = self.payload
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value


class ReceptionSettingsTests(unittest.TestCase):
    def test_reply_time_clamps_out_of_range(self):
        self.assertEqual(reception_settings.reply_time(_Store({"reply_time": {"normal": 3, "first": 2}})),
                         {"normal": 3, "first": 2})
        self.assertEqual(reception_settings.reply_time(_Store({"reply_time": {"normal": 9, "first": -1}})),
                         {"normal": 3, "first": 2})
        self.assertEqual(reception_settings.reply_time(_Store({})), {"normal": 3, "first": 2})

    def test_human_coop_defaults_and_validation(self):
        self.assertEqual(reception_settings.human_coop(_Store({"human_coop": {"enabled": False, "wait": 60}})),
                         {"enabled": False, "wait": 60})
        self.assertEqual(reception_settings.human_coop(_Store({"human_coop": {"wait": 5}})),
                         {"enabled": True, "wait": 30})
        self.assertEqual(reception_settings.human_coop(_Store({})), {"enabled": True, "wait": 30})

    def test_auto_reply_marker_strips_and_truncates(self):
        self.assertEqual(reception_settings.auto_reply_marker(
            _Store({"auto_reply_marker": {"enabled": True, "text": "  AI  "}})),
            {"enabled": True, "text": "AI"})
        self.assertEqual(reception_settings.auto_reply_marker(
            _Store({"auto_reply_marker": {"enabled": True, "text": "x" * 30}})),
            {"enabled": True, "text": "x" * 16})
        self.assertEqual(reception_settings.auto_reply_marker(_Store({})), {"enabled": False, "text": ""})

    def test_keyword_handoff_dedupes_and_bounds(self):
        self.assertEqual(reception_settings.keyword_handoff(
            _Store({"keyword_handoff": {"keywords": ["人工", "客服", "人工", ""]}})),
            ("人工", "客服"))
        self.assertEqual(reception_settings.keyword_handoff(_Store({})), ())
        self.assertEqual(reception_settings.keyword_handoff(_Store({"keyword_handoff": {"keywords": "bad"}})), ())

    def test_handoff_notify_bools(self):
        self.assertEqual(reception_settings.handoff_notify(
            _Store({"handoff_notify": {"voice_enabled": True, "order_note_enabled": False}})),
            {"voice_enabled": True, "order_note_enabled": False})
        self.assertEqual(reception_settings.handoff_notify(_Store({})),
                         {"voice_enabled": False, "order_note_enabled": False})

    def test_cross_shop_notice_enum(self):
        self.assertEqual(reception_settings.cross_shop_notice(_Store({"cross_shop_notice": {"mode": "off"}})), "off")
        self.assertEqual(reception_settings.cross_shop_notice(_Store({"cross_shop_notice": {"mode": "bogus"}})), "30min")
        self.assertEqual(reception_settings.cross_shop_notice(_Store({})), "30min")

    def test_global_fallback_validation(self):
        self.assertEqual(reception_settings.global_fallback(_Store({"global_fallback": {
            "enabled": True, "start": "00:00:00", "end": "23:59:59",
            "delay": 30, "ai_fallback": True, "content": " 您好 "}})),
            {"enabled": True, "start": "00:00:00", "end": "23:59:59",
             "delay": 30, "ai_fallback": True, "content": "您好"})
        self.assertEqual(reception_settings.global_fallback(_Store({"global_fallback": {"delay": 3}})),
                         {"enabled": False, "start": "00:00:00", "end": "23:59:59",
                          "delay": 30, "ai_fallback": True, "content": ""})

    def test_global_earliest_send_at(self):
        store = _Store({"human_coop": {"enabled": True, "wait": 30},
                        "reply_time": {"first": 2, "normal": 3}})
        self.assertEqual(reception_settings.global_earliest_send_at(1000.0, is_first=True, config_store=store), 1032.0)
        self.assertEqual(reception_settings.global_earliest_send_at(1000.0, is_first=False, config_store=store), 1033.0)
        self.assertEqual(reception_settings.global_earliest_send_at(1000.0, config_store=_Store({"human_coop": {"enabled": False, "wait": 30}})), 1002.0)
        self.assertEqual(reception_settings.global_earliest_send_at("bad", config_store=store), "bad")


if __name__ == "__main__":
    unittest.main()
