import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_directory import ReceptionShopDirectory


class ShopDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / "sessions.json")
        self.a = self.registry.create("douyin", "同名店")
        self.b = self.registry.create("pinduoduo", "同名店")
        self.directory = ReceptionShopDirectory(self.registry)

    def bind(self, record):
        return self.registry.bind_verified_identity(record["session_id"], {
            "success": True, "platform": record["platform"], "shop_id": "same-official-id", "user_id": "operator",
        })

    def test_numbers_persist_across_reorder_rename_reopen_and_never_change_registry(self):
        before = self.registry.path.read_bytes()
        ids = self.directory.synchronize(self.registry.list_sessions())
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertNotEqual(ids[self.a["session_id"]], ids[self.b["session_id"]])
        self.registry.rename(self.a["session_id"], "新备注")
        self.registry.touch(self.a["session_id"])
        other = ReceptionShopDirectory(EmbeddedSessionRegistry(self.registry.path))
        self.assertEqual(other.synchronize(list(reversed(self.registry.list_sessions()))), ids)
        self.assertEqual(other.resolve(ids[self.a["session_id"]])["display_name"], "新备注")

    def test_deleted_number_cannot_target_replacement_and_is_not_reused(self):
        ids = self.directory.synchronize(self.registry.list_sessions())
        self.registry.remove(self.a["session_id"])
        replacement = self.registry.create("douyin", "同名店")
        fresh = self.directory.synchronize(self.registry.list_sessions())
        self.assertGreater(fresh[replacement["session_id"]], max(ids.values()))
        with self.assertRaisesRegex(ValueError, "已删除"):
            self.directory.resolve(ids[self.a["session_id"]])

    def test_scope_requires_verified_identity_and_disambiguates_platforms(self):
        ids = self.directory.synchronize(self.registry.list_sessions())
        with self.assertRaisesRegex(ValueError, "尚未核验"):
            self.directory.resolve(ids[self.a["session_id"]], require_verified=True)
        self.bind(self.a)
        self.bind(self.b)
        for record in (self.a, self.b):
            found = self.directory.resolve(ids[record["session_id"]], require_verified=True)
            self.assertEqual(found["platform"], record["platform"])
            self.assertEqual(found["shop_id"], "same-official-id")

    def test_concurrent_allocations_share_one_number_per_record(self):
        sessions = self.registry.list_sessions()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: ReceptionShopDirectory(self.registry).synchronize(sessions), range(8)))
        self.assertTrue(all(item == results[0] for item in results))
        with closing(sqlite3.connect(self.directory.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM shops").fetchone()[0], 2)

    def test_invalid_lookup_does_not_create_or_overwrite_number_file(self):
        for number in (True, -1, 0, "01", "1 OR 1=1", "一", "1.0", 2**63):
            with self.subTest(number=number), self.assertRaises(ValueError):
                self.directory.resolve(number)
        with self.assertRaises(ValueError):
            self.directory.resolve(1)
        self.assertFalse(self.directory.path.exists())
        self.directory.path.write_bytes(b"invalid sqlite data")
        with self.assertRaises(sqlite3.DatabaseError):
            self.directory.synchronize(self.registry.list_sessions())
        self.assertEqual(self.directory.path.read_bytes(), b"invalid sqlite data")

    def test_identity_record_collision_rolls_back_without_reassigning(self):
        ids = self.directory.synchronize(self.registry.list_sessions())
        changed = dict(self.a, platform="pinduoduo")
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.directory.synchronize([changed])
        self.assertEqual(self.directory.resolve(ids[self.a["session_id"]])["platform"], "douyin")
