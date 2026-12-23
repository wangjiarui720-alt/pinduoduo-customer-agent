"""Fresh registry reads retain validation without resolving identical paths."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.embedded_sessions import EmbeddedSessionRegistry


class RegistryReadPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.registry = EmbeddedSessionRegistry(self.folder / "sessions.json", self.folder / "profiles")
        self.first = self.registry.create("douyin")
        self.second = self.registry.create("pinduoduo")

    def payload(self):
        return json.loads(self.registry.path.read_text("utf-8"))

    def write(self, payload):
        self.registry.path.write_text(json.dumps(payload), "utf-8")

    def test_exact_written_paths_need_no_redundant_filesystem_resolution(self):
        original = self.registry.path.read_bytes()
        with patch.object(Path, "resolve", side_effect=AssertionError("unexpected path resolution")):
            self.assertEqual(self.registry.get(self.first["session_id"]), self.first)
            self.assertEqual(len(self.registry.list_sessions()), 2)
        self.assertEqual(self.registry.path.read_bytes(), original)

    def test_nonidentical_equivalent_spelling_is_resolved_on_full_read(self):
        payload = self.payload()
        record = payload["sessions"][self.first["session_id"]]
        expected = Path(record["profile_dir"])
        record["profile_dir"] = str(expected.parent / "extra" / ".." / expected.name)
        self.write(payload)
        original = Path.resolve
        calls = []

        def observed(path, *args, **kwargs):
            calls.append(str(path))
            return original(path, *args, **kwargs)

        with patch.object(Path, "resolve", observed):
            # 签名变化触发全量重读：等价拼写走 Path.resolve 校验（profile_dir 2 次）。
            self.assertEqual(self.registry.get(self.first["session_id"])["profile_dir"], record["profile_dir"])
            first_count = len(calls)
            self.assertEqual(first_count, 2)
            # 签名未变的缓存读不再重复解析；等价拼写已在全量重读时校验过。
            self.registry.get(self.first["session_id"])
            self.assertEqual(len(calls), first_count)

    def test_outside_or_other_store_paths_and_non_strings_remain_rejected(self):
        for value in (str(self.folder / "outside"), self.second["profile_dir"], 42, None, True):
            with self.subTest(kind=type(value).__name__):
                payload = self.payload()
                payload["sessions"][self.first["session_id"]]["profile_dir"] = value
                self.write(payload)
                with self.assertRaises(ValueError):
                    self.registry.get(self.first["session_id"])
                payload["sessions"][self.first["session_id"]]["profile_dir"] = self.first["profile_dir"]
                self.write(payload)

    def test_nonidentical_path_resolution_errors_are_not_suppressed(self):
        payload = self.payload()
        payload["sessions"][self.first["session_id"]]["cache_dir"] += "/."
        self.write(payload)
        with patch.object(Path, "resolve", side_effect=OSError("fixture unavailable")):
            with self.assertRaises(OSError):
                self.registry.get(self.first["session_id"])

    def test_same_length_identity_file_change_is_visible_without_cache_or_rebinding(self):
        self.registry.bind_verified_identity(self.first["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "101", "user_id": "202"})
        before = self.registry.get(self.first["session_id"])
        payload = self.payload()
        payload["sessions"][self.first["session_id"]]["shop_id"] = "303"
        self.write(payload)
        after = self.registry.get(self.first["session_id"])
        self.assertEqual((before["shop_id"], after["shop_id"]), ("101", "303"))
        self.assertEqual((before["profile_dir"], before["user_id"]), (after["profile_dir"], after["user_id"]))

    def test_all_records_and_full_schema_remain_validated_on_every_read(self):
        baseline = self.payload()
        for key, value in (("identity_verified", "true"), ("browser_engine", "foreign"),
                           ("auto_reply_enabled", 1), ("created_at", -1)):
            with self.subTest(field=key):
                payload = json.loads(json.dumps(baseline))
                payload["sessions"][self.second["session_id"]][key] = value
                self.write(payload)
                with self.assertRaises(ValueError):
                    self.registry.get(self.first["session_id"])
        self.write(baseline)
        self.assertEqual(self.registry.get(self.first["session_id"]), self.first)


if __name__ == "__main__":
    unittest.main()


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
