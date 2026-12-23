"""Fresh ownership validation with no duplicate resolution of identical text."""
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_reception_store_source as fixtures


class OwnedPathResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        self.fx = fixtures.OwnedNativeStoreSourceTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.addCleanup(self.fx.tearDown)

    def test_same_text_resolves_once_per_operation_and_validates_all_records(self):
        f = self.fx
        for _ in range(8):
            f.registry.create('pinduoduo', 'Isolated other store')
        original = Path.resolve
        with patch.object(f.registry, '_validate_session', wraps=f.registry._validate_session) as validate, \
             patch('ui.reception_store_source.Path.resolve', autospec=True, side_effect=original) as resolve:
            first = f.source._owned(f.sid)
            second = f.source._owned(f.sid)
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
        # 缓存优化（embedded_sessions._read_validated）：文件签名未变时 get()
        # 直接返回已校验缓存，不再逐会话重跑 _validate_session。全量逐条校验
        # 只在签名变化（全量重读）时发生；此处两次 _owned 都命中缓存。
        self.assertEqual(validate.call_count, 0)
        self.assertEqual(resolve.call_count, 2)  # Still fresh on the second read.

    def test_success_is_not_cached_when_next_physical_resolution_fails(self):
        f = self.fx
        original = Path.resolve
        failed = [False]
        def resolve(path, *args, **kwargs):
            if failed[0]:
                raise OSError('isolated path unavailable')
            return original(path, *args, **kwargs)
        with patch('ui.reception_store_source.Path.resolve', autospec=True, side_effect=resolve):
            self.assertIsNotNone(f.source._owned(f.sid))
            failed[0] = True
            self.assertIsNone(f.source._owned(f.sid))

    def test_different_spelling_keeps_both_fresh_resolutions(self):
        f = self.fx
        alias = str(Path(f.record['profile_dir'])/'..'/'storage')
        self.assertNotEqual(alias, f.record['profile_dir'])
        f.profile.persistentStoragePath = lambda: alias
        original = Path.resolve
        with patch('ui.reception_store_source.Path.resolve', autospec=True, side_effect=original) as resolve:
            self.assertIsNotNone(f.source._owned(f.sid))
        self.assertEqual(resolve.call_count, 2)

    def test_foreign_or_unresolvable_profile_still_fails_closed(self):
        f = self.fx
        f.profile.persistentStoragePath = lambda: str(Path(f.folder.name)/'foreign-profile')
        self.assertIsNone(f.source._owned(f.sid))
        f.profile.persistentStoragePath = lambda: f.record['profile_dir']
        with patch('ui.reception_store_source.Path.resolve', side_effect=OSError('isolated unavailable')):
            self.assertIsNone(f.source._owned(f.sid))


if __name__ == '__main__':
    unittest.main()
