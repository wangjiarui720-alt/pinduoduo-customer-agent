"""Private worker IPC; only synthetic content ever enters this subprocess."""
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tests.test_reception_binary_codec import body, endpoint, PRIVATE, NODE, field

ROOT = Path(__file__).resolve().parents[1] / "core"
WORKER = ROOT / "reception_binary_worker.cjs"


def request(seq=1, data=None, **changes):
    value = {"schema_version": 1, "sequence": seq, "payload_base64": base64.b64encode(body() if data is None else data).decode()}
    value.update(changes)
    return value


@unittest.skipUnless(NODE, "Explicit Node executable required for offline worker fixtures")
class ReceptionBinaryWorkerTests(unittest.TestCase):
    def run_worker(self, requests, worker=WORKER):
        process = subprocess.run([NODE, str(worker)], input=b"".join(json.dumps(row).encode() + b"\n" for row in requests),
                                 capture_output=True, timeout=10)
        for value in PRIVATE:
            self.assertNotIn(value.encode(), process.stderr)
        rows = [json.loads(line) for line in process.stdout.splitlines()]
        for row in rows:
            self.assertEqual(set(row), {"schema_version", "sequence", "status", "reason", "private_payload", "metadata", "private_candidate"})
            self.assertIs(row["private_payload"], True)
            for value in PRIVATE:
                self.assertNotIn(value, json.dumps(row["metadata"]))
            if row["metadata"] is not None:
                self.assertIs(row["metadata"]["can_schedule"], False)
                self.assertIs(row["metadata"]["official_id_verified"], False)
        return process, rows

    def test_persistent_worker_separates_private_candidate_from_sanitized_metadata(self):
        process, rows = self.run_worker([request(1), request(2, body(endpoint(**{"sender_role": "2"}))), request(3)])
        self.assertEqual(process.returncode, 0)
        self.assertEqual(process.stderr, b"")
        self.assertEqual([row["sequence"] for row in rows], [1, 2, 3])
        self.assertEqual(rows[0]["private_candidate"]["client_message_id"], PRIVATE[0])
        self.assertTrue(rows[0]["metadata"]["candidate_present"])
        self.assertIsNone(rows[1]["private_candidate"])
        self.assertEqual(rows[1]["metadata"]["diagnostics"], ["ROLE_UNVERIFIED"])

    def test_unknown_format_has_fingerprint_but_no_private_or_official_identity(self):
        process, rows = self.run_worker([request(1, field(3, PRIVATE[3].encode()))])
        self.assertEqual(process.returncode, 0)
        self.assertIsNone(rows[0]["private_candidate"])
        self.assertTrue(rows[0]["metadata"]["format"]["root_tlv_valid"])
        self.assertEqual(rows[0]["metadata"]["metadata"]["diagnostics"], ["SCHEMA_PATH_NOT_FOUND"])
        process, rows = self.run_worker([request(2, field(8, field(6, field(7, PRIVATE[3].encode()))))])
        self.assertEqual(process.returncode, 0)
        self.assertIsNone(rows[0]["private_candidate"])
        fmt = rows[0]["metadata"]["format"]
        self.assertEqual(set(fmt), {"layer", "available", "root_tlv_valid", "root_field_count", "root_field_shapes",
            "shape_truncated", "utf8_json", "gzip_magic", "zlib_magic", "known_paths_basis", "known_paths_status", "known_paths", "structural_root_field8"})
        self.assertEqual([level["parse_status"] for level in fmt["known_paths"][0]["levels"]], ["MATCHED", "MATCHED", "FIELD_NOT_FOUND", "NOT_ATTEMPTED"])
        self.assertEqual([row["components_found"] for row in rows[0]["metadata"]["metadata"]["paths"]], [0, 0])

    def test_strict_input_rejections_keep_worker_alive_and_never_echo_private_values(self):
        process, rows = self.run_worker([request(True), request(2, extra=PRIVATE[5]), request(3, payload_base64="bad$"), request(4, bytes(262145)), request(5)])
        self.assertEqual(process.returncode, 0)
        self.assertEqual([row["reason"] for row in rows], ["REQUEST_INVALID", "REQUEST_INVALID", "BASE64_INVALID", "FRAME_LIMIT", "NONE"])
        self.assertTrue(all(row["private_candidate"] is None for row in rows[:4]))
        self.assertEqual(process.stderr, b"")

    def test_both_parser_hashes_are_locked_before_private_module_execution(self):
        self.assertEqual(hashlib.sha256((ROOT / "reception_binary_metadata.cjs").read_bytes()).hexdigest(),
                         "59b0be3f5a3c4ed9403bd0fac54f4325cc63135e75fc55abc26cde8b16ab8a57")
        for changed in ("reception_binary_metadata.cjs", "reception_binary_codec.cjs"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as folder:
                target = Path(folder)
                for name in (WORKER.name, "reception_binary_metadata.cjs", "reception_binary_codec.cjs"):
                    shutil.copyfile(ROOT / name, target / name)
                (target / changed).write_text("process.stderr.write('PRIVATE_SECRET');throw Error('PRIVATE_BODY');", "utf-8")
                process, rows = self.run_worker([request(1)], target / WORKER.name)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(process.stderr, b"BINARY_WORKER_PARSER_UNVERIFIED\n")
                self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
