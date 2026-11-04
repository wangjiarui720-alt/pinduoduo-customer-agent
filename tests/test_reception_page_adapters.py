import json
import tempfile
import unittest
from pathlib import Path

from core.reception_page_adapters import (build_probe_script, diagnose, load_probe, parse_probe,
                                          save_probe, suggest_profile, PROBE_SCHEMA)


def probe_payload(**overrides):
    payload = {
        "schema_version": PROBE_SCHEMA,
        "platform": "taobao",
        "route": {"host": "qn.taobao.com", "path": "/home.htm"},
        "title": "千牛工作台",
        "counts": {"message_item:[data-message-id]": 12, "composer:[contenteditable=true]": 1},
        "signatures": {
            "message_item": "div.message-item[data-message-id]",
            "message_scope": "div.message-list",
            "message_id_attributes": "data-message-id",
            "composer": "div.editor[contenteditable]",
            "send_button": "button.send-btn",
        },
        "attributes": {
            "message_item": "[data-message-id]",
            "message_scope": "[class*=message-list]",
            "composer": "[contenteditable=true]",
            "send_button": "button[class*=send]",
        },
        "diagnostics": [],
    }
    payload.update(overrides)
    return payload


class ProbeScriptTests(unittest.TestCase):
    def test_script_embeds_platform_configuration(self):
        script = build_probe_script("taobao", session_verified=True)
        self.assertIn('"platform": "taobao"', script)
        self.assertIn('"session_verified": true', script)
        self.assertIn("page_probe_v1", script)

    def test_script_rejects_invalid_platform(self):
        with self.assertRaises(ValueError):
            build_probe_script("")
        with self.assertRaises(ValueError):
            build_probe_script("Taobao; drop")


class ParseProbeTests(unittest.TestCase):
    def test_accepts_well_formed_payload(self):
        parsed = parse_probe(probe_payload(), "taobao")
        self.assertEqual(parsed["platform"], "taobao")
        self.assertEqual(parsed["signatures"]["message_item"], "div.message-item[data-message-id]")

    def test_rejects_schema_mismatch_and_platform_mismatch(self):
        self.assertIsNone(parse_probe(probe_payload(schema_version="v2"), "taobao"))
        self.assertIsNone(parse_probe(probe_payload(), "jd"))
        self.assertIsNone(parse_probe("nope", "taobao"))

    def test_rejects_overlong_and_wrong_typed_fields(self):
        self.assertIsNone(parse_probe(probe_payload(diagnostics=["x" * 200]), "taobao"))
        self.assertIsNone(parse_probe(probe_payload(counts={"a" * 500: 1}), "taobao"))
        self.assertIsNone(parse_probe(probe_payload(counts={"a": True}), "taobao"))


class DiagnoseTests(unittest.TestCase):
    def test_reports_ready_when_all_parts_found(self):
        result = diagnose(parse_probe(probe_payload(), "taobao"))
        self.assertTrue(result["ok"], result["blockers"])
        self.assertTrue(any("消息项" in line for line in result["lines"]))

    def test_flags_missing_send_button_and_id_attribute(self):
        payload = probe_payload()
        payload["signatures"].pop("send_button")
        payload["signatures"].pop("message_id_attributes")
        result = diagnose(parse_probe(payload, "taobao"))
        self.assertFalse(result["ok"])
        joined = " ".join(result["blockers"])
        self.assertIn("发送按钮", joined)
        self.assertIn("稳定 id", joined)

    def test_flags_unverified_session(self):
        result = diagnose(parse_probe(probe_payload(diagnostics=["SESSION_IDENTITY_UNVERIFIED"]), "taobao"))
        self.assertFalse(result["ok"])
        self.assertIn("扫码登录", " ".join(result["blockers"]))


class ProfileSuggestionTests(unittest.TestCase):
    def test_profile_is_never_verified_and_carries_selectors(self):
        profile = suggest_profile(parse_probe(probe_payload(), "taobao"))
        self.assertFalse(profile["verified"])
        self.assertTrue(profile["read_only"])
        self.assertEqual(profile["messages"]["id_attribute"], "data-message-id")
        self.assertEqual(profile["composer"]["selector"], "[contenteditable=true]")
        self.assertTrue(profile["notes"])

    def test_missing_parts_are_recorded_as_notes(self):
        payload = probe_payload()
        payload["attributes"].pop("composer")
        payload["signatures"].pop("composer")
        profile = suggest_profile(parse_probe(payload, "taobao"))
        self.assertFalse(profile["verified"])


class ProbeStorageTests(unittest.TestCase):
    def test_round_trip_writes_diagnosis_and_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            probe = parse_probe(probe_payload(), "taobao")
            target = save_probe(folder, "taobao", probe)
            self.assertTrue(target.exists())
            saved = load_probe(folder, "taobao")
            self.assertEqual(saved["probe"]["platform"], "taobao")
            self.assertTrue(saved["diagnosis"]["ok"])
            self.assertFalse(saved["profile"]["verified"])
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["probe"]["platform"], "taobao")

    def test_load_missing_or_broken_file_returns_none(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(load_probe(folder, "jd"))
            folder_path = Path(folder) / "runtime" / "page_probe"
            folder_path.mkdir(parents=True)
            (folder_path / "jd.json").write_text("not json", encoding="utf-8")
            self.assertIsNone(load_probe(folder, "jd"))


if __name__ == "__main__":
    unittest.main()
