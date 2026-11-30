"""Public reads and write snapshots must not share mutable registry records."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.embedded_sessions import EmbeddedSessionRegistry


class RegistryReadIsolationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.registry = EmbeddedSessionRegistry(root / 'sessions.json', root / 'profiles')
        self.first = self.registry.create('pinduoduo', legacy_account={
            'channel_name': 'pinduoduo', 'shop_id': 'legacy-fixture-shop', 'user_id': 'legacy-fixture-user'})
        self.second = self.registry.create('douyin')

    def test_public_nested_records_are_detached_on_cold_and_cached_reads(self):
        for cached in (False, True):
            with self.subTest(cached=cached):
                if not cached:
                    self.registry = EmbeddedSessionRegistry(self.registry.path, self.registry.profile_root)
                else:
                    self.registry.get(self.first['session_id'])
                row = self.registry.get(self.first['session_id'])
                row['legacy_account']['shop_id'] = 'caller-change'
                row['display_name'] = 'caller-name'
                rows = self.registry.list_sessions(platform='pinduoduo')
                rows[0]['legacy_account']['user_id'] = 'caller-user'
                self.assertEqual(self.registry.get(self.first['session_id']), self.first)

    def test_transaction_snapshot_is_detached_from_public_read_cache(self):
        before = self.registry.path.read_bytes()
        snapshot = self.registry._read()
        snapshot[self.first['session_id']]['legacy_account']['user_id'] = 'transaction-user'
        snapshot.pop(self.second['session_id'])
        self.assertEqual(self.registry.get(self.first['session_id']), self.first)
        self.assertEqual(self.registry.get(self.second['session_id']), self.second)
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_rejected_write_preserves_cached_policy_and_disk(self):
        before = self.registry.path.read_bytes()
        self.registry.get(self.first['session_id'])
        with patch.object(self.registry, '_write', side_effect=OSError('isolated write failure')):
            with self.assertRaises(OSError):
                self.registry.set_reply_policy(self.first['session_id'], auto_reply_enabled=False)
        self.assertEqual(self.registry.get(self.first['session_id']), self.first)
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_missing_and_filtered_reads_still_validate_other_stores(self):
        payload = json.loads(self.registry.path.read_text(encoding='utf-8'))
        payload['sessions'][self.second['session_id']]['auto_reply_enabled'] = 1
        self.registry.path.write_text(json.dumps(payload), encoding='utf-8')
        for read in (lambda: self.registry.get(self.first['session_id']),
                     lambda: self.registry.get('f' * 32),
                     lambda: self.registry.list_sessions(platform='pinduoduo')):
            with self.subTest(read=read), self.assertRaises(ValueError):
                read()
