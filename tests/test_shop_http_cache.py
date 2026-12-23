import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QLocale, QLockFile
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.onedesk_settings_cards import CacheManageCard
from ui.shop_http_cache import ShopHttpCache, _regular_file_bytes


class ShopHttpCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["shop-http-cache-tests"])

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
        self.first = self.registry.create("douyin", "同名店铺")
        self.second = self.registry.create("pinduoduo", "同名店铺")
        self.host = QWidget()
        self.addCleanup(self._close_widget, self.host)
        self.host.registry = self.registry
        self.host.browsers = {}
        self.host._disposed = False
        self.host._deleting_sessions = set()
        self.host._host_lock_failed = False
        self.lock = QLockFile(str(Path(folder) / "host.lock"))
        self.assertTrue(self.lock.tryLock())
        self.addCleanup(self.lock.unlock)
        self.host._host_lock = self.lock
        self.maintenance = ShopHttpCache(self.host)
        self.journal = self.registry.path.with_name("shop_http_cache.json")

    @staticmethod
    def _close_widget(widget):
        widget.close()
        if not sip.isdeleted(widget):
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    @staticmethod
    def cache_file(session):
        return Path(session["cache_dir"]) / "Cache" / "Cache_Data" / "data_0"

    def populate(self, session):
        cache = self.cache_file(session)
        cookies = Path(session["profile_dir"]) / "Cookies"
        for path, content in ((cache, b"temporary web data"), (cookies, b"fixture cookie storage")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return cache, cookies

    def row(self, session):
        return next(row for row in self.maintenance.targets() if row["id"] == session["session_id"])

    def choice(self, session):
        row = self.row(session)
        return row["id"], row["binding"]

    def wait_status(self, session, text):
        deadline = monotonic() + 4
        while text not in self.row(session)["status"] and monotonic() < deadline:
            QTest.qWait(20)
        self.assertIn(text, self.row(session)["status"])

    def wait_usage(self, session, size):
        deadline = monotonic() + 4
        while self.row(session)["usage_bytes"] != size and monotonic() < deadline:
            QTest.qWait(20)
        self.assertEqual(self.row(session)["usage_bytes"], size)

    def test_unbound_cache_card_lists_shops_without_allowing_selection(self):
        with patch("ui.onedesk_settings_cards._store_names", return_value=["示例店铺"]):
            card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        self.assertFalse(card._store_checks["示例店铺"].isEnabled())
        self.assertFalse(card._clear_btn.isEnabled())

    def test_usage_card_reads_database_and_browser_storage_separately_from_http_cache(self):
        cache, cookies = self.populate(self.first)
        cache.write_bytes(b"x" * 1024)
        cookies.write_bytes(b"x" * 640)
        database = self.registry.path.with_name("knowledge.sqlite3")
        database.write_bytes(b"x" * 2048)
        database.with_name(database.name + "-wal").write_bytes(b"x" * 512)
        database.with_name(database.name + "-shm").write_bytes(b"x" * 256)
        database.with_name(database.name + ".bak").write_bytes(b"x" * 8192)
        extra_cache = Path(self.second["cache_dir"]) / "Code Cache" / "entry"
        extra_cache.parent.mkdir(parents=True)
        extra_cache.write_bytes(b"x" * 4096)
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        with patch("ui.shop_http_cache._configured_database_path", return_value=database):
            card.show()
            self.wait_usage(self.first, 1024)
        locale = QLocale()
        self.assertTrue(card._db_label.isVisible())
        self.assertTrue(card._account_label.isVisible())
        self.assertEqual(card._db_label.text(), f"本机知识库数据库：{locale.formattedDataSize(2816, 1)}")
        self.assertEqual(card._account_label.text(), f"店铺浏览器资料：合计 {locale.formattedDataSize(640, 1)}")
        self.assertEqual(card._usage_summary.text(), f"合计 {locale.formattedDataSize(1024, 1)}")
        self.assertFalse(self.journal.exists())

    def test_refresh_read_error_restores_only_matching_cache_targets(self):
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        original = self.maintenance.targets()
        first, second = original[:2]
        first_key = (first["id"], first["binding"])
        second_key = (second["id"], second["binding"])
        card._store_checks[first_key].setChecked(True)
        card._store_checks[second_key].setChecked(True)

        with patch.object(self.maintenance, "targets", side_effect=OSError):
            card._refresh_btn.click()
            card._refresh_btn.click()
            self.assertFalse(card._clear_btn.isEnabled())
            self.assertIn("无法读取", card.empty_label.text())
            self.assertIn(card._refresh_btn.text(), card.empty_label.text())
        with patch.object(self.maintenance, "targets", return_value=[first]):
            card._refresh_btn.click()
        self.assertEqual(card._selected_targets(), (first_key,))
        card.refresh()
        self.assertNotIn(second_key, card._selected_targets())

    def test_database_usage_still_updates_when_no_shop_is_registered(self):
        database = self.registry.path.with_name("knowledge.sqlite3")
        database.write_bytes(b"x" * 1024)
        subdirectory = database.parent / "path-alias"
        subdirectory.mkdir()
        configured_path = subdirectory / ".." / database.name
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        with patch.object(self.registry, "list_sessions", return_value=[]), \
             patch("ui.shop_http_cache._configured_database_path", return_value=configured_path):
            card.show()
            expected = f"本机知识库数据库：{QLocale().formattedDataSize(1024, 1)}"
            deadline = monotonic() + 4
            while card._db_label.text() != expected and monotonic() < deadline:
                QTest.qWait(20)
            self.assertEqual(card._db_label.text(), expected)
            self.assertIn("暂无可统计的店铺", card._account_label.text())
            self.assertTrue(card._usage_summary.isHidden())

    def test_unreadable_profile_preserves_http_measurement_and_partial_storage_total(self):
        first_cache, first_storage = self.populate(self.first)
        second_cache = self.cache_file(self.second)
        second_cache.parent.mkdir(parents=True)
        second_cache.write_bytes(b"other cached response")
        Path(self.second["profile_dir"]).write_bytes(b"invalid directory")
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        with patch("ui.shop_http_cache._configured_database_path", return_value=None):
            card.show()
            self.wait_usage(self.second, second_cache.stat().st_size)
        expected = QLocale().formattedDataSize(first_cache.stat().st_size + second_cache.stat().st_size, 1)
        self.assertEqual(card._usage_summary.text(), f"合计 {expected}")
        amount = QLocale().formattedDataSize(first_storage.stat().st_size, 1)
        self.assertEqual(card._account_label.text(), f"店铺浏览器资料：已统计 1/2 家 · {amount}")
        self.assertEqual(card._db_label.text(), "本机知识库数据库：无法统计")
        self.assertFalse(self.journal.exists())

    def test_usage_counts_only_each_owned_http_cache_and_displays_zero(self):
        cache, _ = self.populate(self.first)
        cache.write_bytes(b"x" * 1024)
        extra = cache.parent / "chunks" / "entry"
        extra.parent.mkdir()
        extra.write_bytes(b"x" * 256)
        sibling = Path(self.second["cache_dir"]) / "Code Cache" / "data_0"
        sibling.parent.mkdir(parents=True)
        sibling.write_bytes(b"x" * 2048)
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        self.assertIsNone(self.row(self.first)["usage_bytes"])
        self.assertFalse(self.row(self.first)["usage_pending"])
        card.resize(320, 460)
        card.show()
        self.wait_usage(self.first, 1280)
        self.wait_usage(self.second, 0)
        locale = QLocale()
        first_size = locale.formattedDataSize(1280, 1)
        second_size = locale.formattedDataSize(0, 1)
        self.assertEqual(card._usage_summary.text(), f"合计 {first_size}")
        self.assertIn(first_size, card._store_checks[self.choice(self.first)].accessibleName())
        self.assertIn(second_size, card._store_checks[self.choice(self.second)].accessibleName())
        self.assertEqual(sibling.stat().st_size, 2048)
        self.assertFalse(self.journal.exists())
        self.assertLessEqual(card._usage_summary.geometry().right(), card.width())

    def test_refresh_keeps_selected_shop_and_discards_superseded_sample(self):
        cache, _ = self.populate(self.first)
        cache.write_bytes(b"old")
        database = self.registry.path.with_name("knowledge.sqlite3")
        database.write_bytes(b"1234")
        started = Event()
        release = Event()
        samples = []
        self.maintenance.changed.connect(lambda: samples.append((
            self.row(self.first)["usage_bytes"], self.maintenance.database_usage()[0],
        )))

        def hold_first_sample(directory):
            value = _regular_file_bytes(directory)
            if directory == cache.parent.parent and not started.is_set():
                started.set()
                release.wait(8)
            return value

        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        with patch("ui.shop_http_cache._regular_file_bytes", side_effect=hold_first_sample), \
             patch("ui.shop_http_cache._configured_database_path", return_value=database):
            try:
                card.show()
                self.assertTrue(started.wait(4))
                key = self.choice(self.first)
                selected = card._store_checks[key]
                selected.setChecked(True)
                self.assertEqual(card._usage_summary.text(), "统计中…")
                cache.write_bytes(b"new sample")
                database.write_bytes(b"new database size")
                card._refresh_btn.click()
                self.assertIsNone(self.row(self.first)["usage_bytes"])
            finally:
                release.set()
            self.wait_usage(self.first, 10)
        self.assertIs(card._store_checks[key], selected)
        self.assertTrue(selected.isChecked())
        self.assertNotIn(3, [cache_bytes for cache_bytes, _ in samples])
        self.assertNotIn(4, [db_bytes for _, db_bytes in samples])
        self.assertIn((10, len(b"new database size")), samples)

    def test_usage_failure_labels_remaining_total_as_partial(self):
        invalid_cache = self.cache_file(self.first).parent.parent
        invalid_cache.parent.mkdir(parents=True)
        invalid_cache.write_bytes(b"unexpected file")
        valid_cache, _ = self.populate(self.second)
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        card.show()
        self.wait_usage(self.second, valid_cache.stat().st_size)
        first = self.row(self.first)
        self.assertIsNone(first["usage_bytes"])
        self.assertTrue(first["usage_unavailable"])
        self.assertIn("无法统计", card._store_checks[self.choice(self.first)].accessibleName())
        self.assertTrue(card._usage_summary.text().startswith("已统计 1/2 家"))

    def test_confirmed_checkbox_removes_only_the_selected_shop_http_cache(self):
        first_cache, first_cookies = self.populate(self.first)
        second_cache, second_cookies = self.populate(self.second)
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        card.resize(320, 460)
        card.show()
        initial_size = first_cache.stat().st_size
        self.wait_usage(self.first, initial_size)
        self.assertFalse(card._clear_btn.isEnabled())
        first_choice = self.choice(self.first)
        selected_check = card._store_checks[first_choice]
        selected_check.setChecked(True)
        self.assertTrue(card._clear_btn.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            card._clear_btn.click()
        self.assertTrue(first_cache.exists())
        self.assertFalse(self.journal.exists())
        card.refresh()
        self.assertIs(card._store_checks[first_choice], selected_check)
        self.assertTrue(card._store_checks[first_choice].isChecked())
        self.assertFalse(card._store_checks[self.choice(self.second)].isChecked())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Ok):
            card._clear_btn.click()
        self.wait_status(self.first, "浏览器缓存已清理")
        self.wait_usage(self.first, 0)
        self.wait_usage(self.second, initial_size)
        self.assertFalse(first_cache.exists())
        self.assertTrue(second_cache.exists())
        self.assertEqual(first_cookies.read_bytes(), b"fixture cookie storage")
        self.assertEqual(second_cookies.read_bytes(), b"fixture cookie storage")
        self.assertEqual(json.loads(self.journal.read_text(encoding="utf-8")), {})
        self.assertIn("浏览器缓存已清理", card._store_checks[first_choice].accessibleName())
        self.assertLessEqual(card._clear_btn.geometry().right(), card.width())

    def test_same_platform_same_name_has_distinct_labels_and_confirmation(self):
        duplicate = self.registry.create("douyin", self.first["display_name"])
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        first = card._store_checks[self.choice(self.first)]
        second = card._store_checks[self.choice(duplicate)]
        first_label = f"本机编号 {self.first['session_id'][-8:]}"
        second_label = f"本机编号 {duplicate['session_id'][-8:]}"
        self.assertIn(first_label, first.accessibleName())
        self.assertIn(second_label, second.accessibleName())
        second.setChecked(True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as confirm:
            card._clear_btn.click()
        prompt = confirm.call_args.args[2]
        self.assertIn(second_label, prompt)
        self.assertNotIn(first_label, prompt)
        self.assertNotIn(second.accessibleName().rsplit("\n", 1)[1], prompt)

    def test_profile_in_use_is_queued_until_the_next_browser_factory_call(self):
        from tests.test_native_reception import FakeBrowser
        from ui.native_reception import NativeReceptionUI

        sid = self.first["session_id"]
        cache, cookies = self.populate(self.first)
        self.host.browsers[sid] = object()
        self.assertEqual(self.maintenance.request((self.choice(self.first),)), (1, 0))
        self.maintenance.process_pending(self.first)
        self.assertIn("重新打开", self.row(self.first)["status"])
        self.assertTrue(cache.exists())

        def factory(session, parent):
            self.assertFalse(cache.exists())
            self.assertEqual(cookies.read_bytes(), b"fixture cookie storage")
            return FakeBrowser(session, parent)

        client = NativeReceptionUI(registry=self.registry, browser_factory=factory, import_legacy=False)
        self.addCleanup(self._close_widget, client)
        client._host_lock = self.lock
        client.cache_maintenance = ShopHttpCache(client)
        self.maintenance = client.cache_maintenance
        self.assertIsInstance(client.ensure_session_browser(sid), FakeBrowser)
        self.wait_status(self.first, "浏览器缓存已清理")

    def test_recovery_after_move_keeps_a_new_http_cache(self):
        sid = self.first["session_id"]
        cache, _ = self.populate(self.first)
        self.host.browsers[sid] = object()
        self.maintenance.request((self.choice(self.first),))
        token = json.loads(self.journal.read_text(encoding="utf-8"))[sid]["token"]
        cache_directory = cache.parent.parent
        trash = cache_directory.with_name(".vutide-http-cache-" + token)
        cache_directory.rename(trash)
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"new profile cache")
        self.host.browsers.clear()
        self.maintenance = ShopHttpCache(self.host)
        self.maintenance.process_pending(self.first)
        self.wait_status(self.first, "浏览器缓存已清理")
        self.assertFalse(trash.exists())
        self.assertEqual(cache.read_bytes(), b"new profile cache")

    def test_partial_purge_can_retry_without_touching_the_active_profile(self):
        sid = self.first["session_id"]
        cache, _ = self.populate(self.first)
        with patch("ui.shop_http_cache.shutil.rmtree", side_effect=FileNotFoundError("missing child")):
            self.maintenance.request((self.choice(self.first),))
            self.wait_status(self.first, "空间尚待回收")
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"active profile cache")
        self.host.browsers[sid] = object()
        self.maintenance.request((self.choice(self.first),))
        self.wait_status(self.first, "浏览器缓存已清理")
        self.assertEqual(cache.read_bytes(), b"active profile cache")

    def test_binding_change_during_confirmation_does_not_clear_the_cache(self):
        cache, _ = self.populate(self.first)
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        previous = self.choice(self.first)
        card._store_checks[previous].setChecked(True)

        def rebind(*args):
            self.registry.bind_verified_identity(self.first["session_id"], {
                "success": True, "platform": "douyin", "shop_id": "fixture-shop", "user_id": "fixture-user",
            })
            return QMessageBox.StandardButton.Ok

        with patch.object(QMessageBox, "question", side_effect=rebind):
            card._on_clear()
        self.assertTrue(cache.exists())
        self.assertFalse(self.journal.exists())
        self.assertNotIn(previous, card._store_checks)
        self.assertIn("未登记清理。1 家店铺", card._summary.text())
        self.assertFalse(card._store_checks[self.choice(self.first)].isChecked())

    def test_confirmation_names_shop_and_rechecks_selection(self):
        card = CacheManageCard()
        self.addCleanup(self._close_widget, card)
        card.bind_maintenance(self.maintenance)
        first = card._store_checks[self.choice(self.first)]
        second = card._store_checks[self.choice(self.second)]
        first.setAccessibleName("<店铺 A>")
        first.setChecked(True)

        def change_selection(_parent, _title, text, *_buttons):
            self.assertIn("&lt;店铺 A&gt;", text)
            first.setChecked(False)
            second.setChecked(True)
            return QMessageBox.StandardButton.Ok

        with patch.object(QMessageBox, "question", side_effect=change_selection), \
                patch.object(self.maintenance, "request") as request:
            card._on_clear()
        request.assert_not_called()
        self.assertTrue(second.isChecked())
        self.assertIn("所选店铺已变化", card._summary.text())

    def test_redirected_cache_directory_is_rejected(self):
        cache, _ = self.populate(self.first)
        redirect = cache.parent.parent
        sibling = redirect.with_name("other-directory")
        redirect.rename(sibling)
        try:
            redirect.symlink_to(sibling, target_is_directory=True)
        except OSError as err:
            self.skipTest(f"Directory links unavailable: {err.strerror}")
        self.assertEqual(self.maintenance.request((self.choice(self.first),)), (0, 1))
        self.assertFalse(self.journal.exists())
        self.assertTrue((sibling / "Cache_Data" / "data_0").is_file())

    def test_no_clear_without_profile_host_lock(self):
        cache, _ = self.populate(self.first)
        choice = self.choice(self.first)
        self.lock.unlock()
        self.assertFalse(self.row(self.first)["enabled"])
        with self.assertRaises(ValueError):
            self.maintenance.request((choice,))
        self.assertFalse(self.journal.exists())
        self.assertTrue(cache.exists())


if __name__ == "__main__":
    unittest.main()
