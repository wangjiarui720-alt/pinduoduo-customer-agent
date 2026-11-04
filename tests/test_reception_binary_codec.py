"""Synthetic private protobuf fixtures; no platform/account/model or persistence."""
import base64
import json
from pathlib import Path
import subprocess
import shutil
import unittest
import zlib



def varint(value):
    result = bytearray()
    while True:
        byte, value = value & 127, value >> 7
        result.append(byte | (128 if value else 0))
        if not value:
            return bytes(result)


def field(number, value):
    return varint(number * 8 + 2) + varint(len(value)) + value


def framed(payload, code):
    return (len(payload) + 16).to_bytes(4, "big", signed=True) + (16).to_bytes(2, "big", signed=True) + code.to_bytes(2, "big", signed=True) + bytes(8) + payload


PARSER = Path(__file__).resolve().parents[1] / "core/reception_binary_codec.cjs"
NODE = shutil.which("node")
NODE = str(Path(NODE).resolve()) if NODE else None
PRIVATE = ["PRIVATE_CLIENT", "PRIVATE_SHOP", "PRIVATE_CONVERSATION", "PRIVATE_BODY", "PRIVATE_UNKNOWN_KEY", "PRIVATE_SECRET"]
HARNESS = r"""
'use strict';
const fs=require('node:fs'), p=JSON.parse(fs.readFileSync(0,'utf8'));
const {inspectBinaryCandidate,publicCandidateMetadata}=require(process.argv[1]);
const value=inspectBinaryCandidate(Buffer.from(p.payload,'base64'));
let rejected=false;try{publicCandidateMetadata({status:'PRIVATE_SECRET',diagnostics:['PRIVATE_BODY']});}catch(_){rejected=true;}
process.stdout.write(JSON.stringify({private:value,public:publicCandidateMetadata(value),
 frozen:Object.isFrozen(value)&&Object.isFrozen(value.metadata)&&(value.candidate===null||Object.isFrozen(value.candidate)),forged_rejected:rejected}));
"""


def pair(key, value):
    return field(9, field(1, key.encode()) + field(2, value.encode()))


def endpoint(**changes):
    values = {"s:client_message_id": PRIVATE[0], "shop_id": PRIVATE[1], "sender_role": "1",
        "security_conversation_id": PRIVATE[2], "security_biz_conversation_id": PRIVATE[2], "type": "text"}
    values.update(changes)
    return field(8, ("\n" + PRIVATE[3] + "\n").encode()) + b"".join(pair(k, v) for k, v in values.items() if v is not None)


def body(data=None, path=(8, 6, 500, 5)):
    result = endpoint() if data is None else data
    for number in reversed(path):
        result = field(number, result)
    return result


@unittest.skipUnless(NODE, "Explicit Node executable required for offline codec fixtures")
class ReceptionBinaryCodecTests(unittest.TestCase):
    def inspect(self, data):
        process = subprocess.run([NODE, "-e", HARNESS, str(PARSER)],
            input=json.dumps({"payload": base64.b64encode(data).decode()}).encode(), capture_output=True, timeout=10, check=True)
        self.assertEqual(process.stderr, b"")
        result = json.loads(process.stdout)
        public = json.dumps(result["public"])
        for value in PRIVATE:
            self.assertNotIn(value, public)
        self.assertTrue(result["frozen"] and result["forged_rejected"])
        self.assertIs(result["private"]["official_id_verified"], False)
        self.assertIs(result["private"]["can_schedule"], False)
        self.assertNotIn("candidate", result["public"])
        return result

    def test_both_proven_paths_extract_exact_private_seven_fields_without_official_id(self):
        for path in ((8, 6, 500, 5), (6, 2041, 1, 2)):
            result = self.inspect(body(path=path))
            candidate = result["private"]["candidate"]
            self.assertEqual(result["private"]["status"], "CANDIDATE_READ")
            self.assertEqual(set(candidate), {"client_message_id", "shop_id", "sender_role", "security_conversation_id", "security_biz_conversation_id", "wire_type", "content"})
            self.assertEqual(candidate["client_message_id"], PRIVATE[0])
            self.assertEqual(candidate["content"], "\n" + PRIVATE[3] + "\n")
            self.assertNotIn("buyer_id", candidate)
            self.assertTrue(result["public"]["candidate_present"])

    def test_explicit_role_type_and_both_conversations_are_required_without_fallback(self):
        for changes, code in [({"sender_role": None}, "REQUIRED_METADATA_MISSING"), ({"type": None}, "REQUIRED_METADATA_MISSING"),
                ({"sender_role": "2"}, "ROLE_UNVERIFIED"), ({"type": "TEXT"}, "TYPE_UNVERIFIED"),
                ({"security_biz_conversation_id": None}, "REQUIRED_METADATA_MISSING"),
                ({"security_biz_conversation_id": "PRIVATE_OTHER"}, "CONVERSATION_CONFLICT")]:
            with self.subTest(changes=changes):
                result = self.inspect(body(endpoint(**changes)))
                self.assertEqual(result["private"]["diagnostics"], [code])
                self.assertIsNone(result["private"]["candidate"])
        data = endpoint(**{"s:client_message_id": None}) + pair("clientId", PRIVATE[0]) + pair("serverId", PRIVATE[0]) + pair("conversationId", PRIVATE[2])
        self.assertEqual(self.inspect(body(data))["private"]["diagnostics"], ["REQUIRED_METADATA_MISSING"])

    def test_duplicate_content_key_path_and_multiple_endpoints_are_rejected(self):
        examples = [(body(endpoint() + field(8, PRIVATE[3].encode())), "DUPLICATE_CONTENT"),
                    (body(endpoint() + pair("s:client_message_id", PRIVATE[0])), "DUPLICATE_METADATA_KEY"),
                    (body() + body(), "DUPLICATE_PATH_FIELD"),
                    (body() + body(path=(6, 2041, 1, 2)), "MULTIPLE_PATHS_UNVERIFIED")]
        for data, code in examples:
            with self.subTest(code=code):
                self.assertEqual(self.inspect(data)["private"]["diagnostics"], [code])

    def test_numeric_variant_and_duplicate_pair_key_are_not_stringified_or_guessed(self):
        numeric = field(9, field(1, b"s:client_message_id") + varint(2 * 8) + varint(123456))
        duplicate = field(9, field(1, b"s:client_message_id") + field(1, b"s:client_message_id") + field(2, PRIVATE[0].encode()))
        prefix = endpoint(**{"s:client_message_id": None})
        self.assertEqual(self.inspect(body(prefix + numeric))["private"]["diagnostics"], ["METADATA_VALUE_UNVERIFIED"])
        self.assertEqual(self.inspect(body(prefix + duplicate))["private"]["diagnostics"], ["METADATA_ENTRY_UNVERIFIED"])

    def test_plain_zlib_brotli_and_unknown_compression_do_not_use_heuristic_fallback(self):
        compressed = subprocess.run([NODE, "-e", "process.stdout.write(require('node:zlib').brotliCompressSync(Buffer.from(process.argv[1],'base64')))",
            base64.b64encode(body()).decode()], capture_output=True, check=True, timeout=5).stdout
        for payload in (framed(body(), 0), framed(zlib.compress(body()), 2), framed(compressed, 3)):
            result = self.inspect(payload)
            self.assertEqual(result["private"]["status"], "CANDIDATE_READ")
            self.assertEqual(result["public"]["format"]["known_paths_basis"], "known_header_payload")
            self.assertEqual([row["parse_status"] for row in result["public"]["format"]["known_paths"][0]["levels"]], ["MATCHED"] * 4)
        result = self.inspect(framed(body(), 4))
        self.assertEqual(result["private"]["diagnostics"], ["COMPRESSION_UNVERIFIED"])
        self.assertEqual(result["public"]["format"]["known_paths_status"], "COMPRESSION_UNVERIFIED")
        self.assertTrue(all(level["parse_status"] == "NOT_ATTEMPTED" for row in result["public"]["format"]["known_paths"] for level in row["levels"]))

    def test_limits_invalid_utf8_and_malformed_wire_keep_fixed_metadata_only(self):
        examples = [bytes(262145), framed(zlib.compress(b"A" * 1048577), 2), b"\x0b" * 40]
        for data in examples:
            result = self.inspect(data)
            self.assertEqual(result["private"]["status"], "UNVERIFIED")
            self.assertEqual(result["private"]["diagnostics"], ["METADATA_UNVERIFIED"])
        invalid = endpoint().replace(field(8, ("\n" + PRIVATE[3] + "\n").encode()), field(8, b"\xff"))
        self.assertEqual(self.inspect(body(invalid))["private"]["diagnostics"], ["CONTENT_UNVERIFIED"])

    def test_strict_identifier_and_content_bounds_do_not_leak_bad_values(self):
        for value in (" ", "x" * 257, "null", "none", "bad\nvalue"):
            result = self.inspect(body(endpoint(**{"shop_id": value})))
            self.assertIsNone(result["private"]["candidate"])
        too_long = endpoint().replace(field(8, ("\n" + PRIVATE[3] + "\n").encode()), field(8, b"A" * 16001))
        self.assertEqual(self.inspect(body(too_long))["private"]["diagnostics"], ["CONTENT_UNVERIFIED"])

    def test_unknown_metadata_keys_values_are_ignored_privately_and_redacted_publicly(self):
        result = self.inspect(body(endpoint() + pair(PRIVATE[4], PRIVATE[5])))
        self.assertEqual(result["private"]["status"], "CANDIDATE_READ")
        self.assertNotIn(PRIVATE[4], json.dumps(result["private"]))
        self.assertNotIn(PRIVATE[5], json.dumps(result["private"]))

    def test_unknown_raw_formats_only_export_fixed_fingerprints_without_new_candidate_paths(self):
        unknown = self.inspect(field(3, PRIVATE[3].encode()))
        self.assertEqual(unknown["private"]["metadata"]["diagnostics"], ["SCHEMA_PATH_NOT_FOUND"])
        self.assertIsNone(unknown["private"]["candidate"])
        fmt = unknown["public"]["format"]
        self.assertTrue(fmt["root_tlv_valid"])
        self.assertEqual(fmt["root_field_shapes"], [{"field_number": 3, "wire_type": 2, "count": 1}])
        self.assertEqual(fmt["root_field_count"], 1)
        plain = self.inspect(json.dumps({PRIVATE[4]: PRIVATE[5]}).encode())
        self.assertTrue(plain["public"]["format"]["utf8_json"])
        self.assertFalse(plain["public"]["format"]["root_tlv_valid"])
        self.assertIsNone(plain["private"]["candidate"])
        for data, key in [(b"\x1f\x8b" + bytes(20), "gzip_magic"), (zlib.compress(PRIVATE[3].encode()), "zlib_magic")]:
            result = self.inspect(data)
            self.assertTrue(result["public"]["format"][key])
            self.assertIsNone(result["private"]["candidate"])

    def test_fingerprint_shape_sample_is_bounded_and_invalid_tlv_has_no_partial_claim(self):
        data = b"".join(varint(index * 8) + varint(123456) for index in range(1, 21))
        fmt = self.inspect(data)["public"]["format"]
        self.assertTrue(fmt["root_tlv_valid"] and fmt["shape_truncated"])
        self.assertEqual(fmt["root_field_count"], 20)
        self.assertEqual(len(fmt["root_field_shapes"]), 16)
        fmt = self.inspect(data + b"\xff")["public"]["format"]
        self.assertFalse(fmt["root_tlv_valid"])
        self.assertEqual(fmt["root_field_count"], 0)
        self.assertEqual(fmt["root_field_shapes"], [])

    def test_known_path_progress_survives_original_failure_without_candidate_promotion(self):
        partial = field(8, field(6, field(7, PRIVATE[5].encode())))
        result = self.inspect(partial)
        self.assertEqual(result["private"]["metadata"]["diagnostics"], ["SCHEMA_PATH_NOT_FOUND"])
        self.assertEqual([row["components_found"] for row in result["private"]["metadata"]["paths"]], [0, 0])
        self.assertIsNone(result["private"]["candidate"])
        fmt = result["public"]["format"]
        self.assertEqual(fmt["known_paths_basis"], "raw_frame")
        self.assertEqual(fmt["known_paths_status"], "READY")
        self.assertEqual(fmt["known_paths"][0], {"path": "8/6/500/5", "levels": [
            {"field_number": 8, "found_count": 1, "parse_status": "MATCHED"},
            {"field_number": 6, "found_count": 1, "parse_status": "MATCHED"},
            {"field_number": 500, "found_count": 0, "parse_status": "FIELD_NOT_FOUND"},
            {"field_number": 5, "found_count": 0, "parse_status": "NOT_ATTEMPTED"}]})
        malformed = self.inspect(field(8, b"\xff"))["public"]["format"]["known_paths"][0]["levels"]
        self.assertEqual([row["parse_status"] for row in malformed], ["MATCHED", "PROTOBUF_INVALID", "NOT_ATTEMPTED", "NOT_ATTEMPTED"])
        duplicate = self.inspect(partial + partial)["public"]["format"]["known_paths"][0]["levels"]
        self.assertEqual(duplicate[0], {"field_number": 8, "found_count": 2, "parse_status": "DUPLICATE_FIELD"})
        self.assertTrue(all(row["parse_status"] == "NOT_ATTEMPTED" for row in duplicate[1:]))
        wrong_wire = self.inspect(varint(8 * 8) + varint(1))["public"]["format"]["known_paths"][0]["levels"]
        self.assertEqual(wrong_wire[0], {"field_number": 8, "found_count": 1, "parse_status": "FIELD_WIRE_UNVERIFIED"})

    def test_structural_root_field8_format_booleans_never_decompress_or_guess_business(self):
        for payload, flag in [(b"\x1f\x8b" + PRIVATE[5].encode(), "gzip_magic"),
                (zlib.compress(PRIVATE[5].encode()), "zlib_magic"),
                (json.dumps({PRIVATE[4]: PRIVATE[5]}).encode(), "utf8_json")]:
            result = self.inspect(field(8, payload))
            fmt = result["public"]["format"]
            self.assertEqual(fmt["structural_root_field8"], {"found_count": 1,
                **{key: key == flag for key in ("gzip_magic", "zlib_magic", "utf8_json")}})
            self.assertEqual(fmt["known_paths"][0]["levels"][0]["parse_status"], "MATCHED")
            self.assertIsNone(result["private"]["candidate"])
            self.assertEqual(result["private"]["diagnostics"], ["METADATA_UNVERIFIED"])
        bounded = self.inspect(b"".join(varint(3 * 8) + varint(1) for _ in range(4097)))["public"]["format"]
        self.assertFalse(bounded["root_tlv_valid"])
        self.assertEqual(bounded["structural_root_field8"]["found_count"], 0)
        self.assertEqual(bounded["known_paths"][0]["levels"][0]["parse_status"], "FIELD_LIMIT")


if __name__ == "__main__":
    unittest.main()
