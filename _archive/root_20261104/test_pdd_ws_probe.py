import unittest
import base64
import gzip
import json
import tempfile
from pathlib import Path

from tools.pdd_ws_probe import (
    auth_summary,
    bundled_chromium_executable,
    frame_descriptor,
    observation_status,
    sanitize_ws_url,
    structure_digest,
)


class WebSocketProbeSanitizationTests(unittest.TestCase):
    def test_url_keeps_only_query_keys(self):
        descriptor = sanitize_ws_url(
            "wss://titan-ws.pinduoduo.com/?access_token=super-secret&role=mall_cs"
        )
        self.assertEqual(descriptor["scheme"], "wss")
        self.assertEqual(descriptor["host"], "titan-ws.pinduoduo.com")
        self.assertEqual(descriptor["query_keys"], ["access_token", "role"])
        self.assertNotIn("super-secret", repr(descriptor))

    def test_auth_summary_drops_all_unneeded_fields(self):
        text = '{"response":"auth","auth":{"result":"ok","uid":"secret"},"token":"x"}'
        self.assertEqual(auth_summary(text), {"response": "auth", "auth_result": "ok"})
        self.assertNotIn("secret", repr(auth_summary(text)))

    def test_binary_frame_contains_size_and_gzip_flag_only(self):
        payload = base64.b64encode(b"\x1f\x8b\x08secret-body").decode()
        descriptor = frame_descriptor(payload, "received", opcode=2)
        self.assertEqual(descriptor["kind"], "binary")
        self.assertEqual(descriptor["size"], 14)
        self.assertTrue(descriptor["gzip_marker_present"])
        self.assertNotIn("secret-body", repr(descriptor))

    def test_text_frame_does_not_retain_body(self):
        descriptor = frame_descriptor('{"response":"auth","auth":{"result":"failed"}}', "received", opcode=1)
        self.assertEqual(descriptor["control"], {"response": "auth", "auth_result": "failed"})
        self.assertNotIn("auth", descriptor.get("body", ""))

    def test_bundled_executable_is_optional(self):
        self.assertIsNone(bundled_chromium_executable(Path("C:/does-not-exist")))

    def test_bundled_executable_uses_available_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / ".browsers/chromium-2000/chrome-win64/chrome.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()
            self.assertEqual(bundled_chromium_executable(Path(tmp)), str(executable))

    def test_url_path_unknown_keys_and_host_are_redacted(self):
        descriptor = sanitize_ws_url("wss://private-token.example.com/token-in-path?secret-key=x&role=mall_cs")
        serialized = json.dumps(descriptor)
        for secret in ("private-token", "token-in-path", "secret-key", "mall_cs"):
            self.assertNotIn(secret, serialized)
        self.assertEqual(descriptor["other_query_key_count"], 1)

    def test_titan_gzip_marker_can_follow_protocol_prefix(self):
        payload = base64.b64encode(b"protocol-prefix\x1f\x8b\x08body").decode()
        self.assertTrue(frame_descriptor(payload, "received", opcode=2)["gzip_marker_present"])

    def test_invalid_base64_remains_unknown_not_empty_frame(self):
        descriptor = frame_descriptor("not-base64?", "received", opcode=2)
        self.assertIsNone(descriptor["size"])
        self.assertIsNone(descriptor["gzip_marker_present"])
        self.assertEqual(descriptor["decode_status"], "UNKNOWN")

    def test_binary_control_frame_is_not_mistaken_for_text(self):
        descriptor = frame_descriptor(base64.b64encode(b"\x03\xe8").decode(), "received", opcode=8)
        self.assertEqual(descriptor["kind"], "control")
        self.assertEqual(descriptor["size"], 2)
        self.assertNotIn("control", descriptor)

    def test_large_or_unrelated_auth_payload_is_not_interpreted(self):
        self.assertIsNone(auth_summary('{"response":"chat","auth":{"result":"ok"}}'))
        self.assertIsNone(auth_summary("x" * 65537))

    def test_capture_absence_is_not_platform_no_messages(self):
        self.assertEqual(observation_status("/login/", []), "LOGIN_REQUIRED")
        self.assertEqual(observation_status("/chat-service/status", []), "NO_SOCKET_OBSERVED")
        self.assertEqual(
            observation_status("/chat-service/status", [{"handshake_status": 101, "frame_error": False}]),
            "SOCKETS_OBSERVED",
        )
        self.assertEqual(
            observation_status("/chat-service/status", [{"handshake_status": None, "frame_error": False}]),
            "SOCKET_CAPTURE_UNKNOWN",
        )

    def test_missing_or_unknown_opcode_stays_unknown(self):
        descriptor = frame_descriptor("AQI=", "received")
        self.assertEqual(descriptor["kind"], "unknown")
        self.assertEqual(descriptor["decode_status"], "UNKNOWN")
        self.assertEqual(frame_descriptor("AQI=", "received", opcode=0)["kind"], "unknown")


class WebSocketProbeStructureDigestTests(unittest.TestCase):
    def test_digest_keeps_control_words_and_drops_values(self):
        digest = structure_digest(
            '{"response":"auth","auth":{"result":"ok","uid":"secret-uid"},'
            '"token":"super-secret-token","role":"mall_cs"}',
            is_binary=False,
        )
        serialized = json.dumps(digest)
        self.assertIn('"value": "auth"', serialized)
        self.assertIn('"value": "ok"', serialized)
        self.assertNotIn("secret-uid", serialized)
        self.assertNotIn("super-secret-token", serialized)
        self.assertNotIn("mall_cs", serialized)
        # uid/token 只保留长度；uid 在 auth 对象内
        keys = {entry["key"]: entry["value"] for entry in digest["keys"]}
        self.assertEqual(keys["token"], {"type": "str", "len": 18})
        auth_keys = {entry["key"]: entry["value"] for entry in keys["auth"]["keys"]}
        self.assertEqual(auth_keys["uid"], {"type": "str", "len": 10})

    def test_digest_preserves_key_order(self):
        digest = structure_digest('{"b":1,"a":2,"c":3}', is_binary=False)
        self.assertEqual([entry["key"] for entry in digest["keys"]], ["b", "a", "c"])

    def test_digest_from_gzip_binary_with_protocol_prefix(self):
        body = json.dumps({"response": "auth", "auth": {"result": "failed"}}).encode()
        raw = b"PROTO\x02\x00" + gzip.compress(body)
        payload = base64.b64encode(raw).decode()
        digest = structure_digest(payload, is_binary=True)
        serialized = json.dumps(digest)
        self.assertIn('"value": "failed"', serialized)
        self.assertNotIn("PROTO", serialized)

    def test_digest_rejects_non_json(self):
        self.assertIsNone(structure_digest("not-json", is_binary=False))
        self.assertIsNone(structure_digest("AAAA", is_binary=True))

    def test_digest_respects_depth_and_node_limits(self):
        deep = '{"a":{"b":{"c":{"d":{"e":{"f":{"g":{"h":{"i":{"j":{"k":1}}}}}}}}}}}'
        digest = structure_digest(deep, is_binary=False)
        self.assertEqual(digest["type"], "object")
        self.assertTrue(any(_contains_truncated(digest) for _ in [0]))

    def test_frame_descriptor_structure_is_opt_in(self):
        plain = frame_descriptor('{"response":"auth","auth":{"result":"ok"}}', "received", opcode=1)
        self.assertNotIn("structure", plain)
        rich = frame_descriptor(
            '{"response":"auth","auth":{"result":"ok","uid":"u1"}}',
            "received", opcode=1, with_structure=True,
        )
        self.assertIn("structure", rich)
        self.assertNotIn("u1", json.dumps(rich))

    def test_binary_auth_control_surfaced_from_gzip(self):
        body = json.dumps({"response": "auth", "auth": {"result": "ok"}}).encode()
        raw = gzip.compress(body)
        payload = base64.b64encode(raw).decode()
        descriptor = frame_descriptor(payload, "received", opcode=2, with_structure=True)
        self.assertEqual(descriptor["control"], {"response": "auth", "auth_result": "ok"})

    def test_digest_numbers_and_bools_keep_no_secrets(self):
        digest = structure_digest('{"shop_id":849168409,"flag":true,"none":null}', is_binary=False)
        serialized = json.dumps(digest)
        self.assertNotIn("849168409", serialized)
        self.assertIn('"value": true', serialized)
        by_key = {entry["key"]: entry["value"] for entry in digest["keys"]}
        self.assertEqual(by_key["shop_id"], {"type": "int"})
        self.assertEqual(by_key["none"], {"type": "null"})


def _contains_truncated(node) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("type") == "truncated":
        return True
    for value in node.values():
        if isinstance(value, list):
            if any(_contains_truncated(v) for v in value):
                return True
        elif isinstance(value, dict):
            if _contains_truncated(value):
                return True
    return False


if __name__ == "__main__":
    unittest.main()
