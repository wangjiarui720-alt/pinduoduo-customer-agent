"""Offline product-thumbnail safety and UI binding; never contacts a platform."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import io
import threading
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6 import sip
from PyQt6.QtCore import QObject, QBuffer, QIODevice, QThread, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox
from PyQt6.QtTest import QTest
from qfluentwidgets import PushButton

from ui import product_thumbnails as images
from ui.Knowledge_ui import KnowledgeUI


_test_application = None


def setUpModule():
    # Keep one QApplication alive for the whole subprocess. Repeatedly
    # destroying and recreating it between the transport and widget tests is
    # unsupported by Qt and can crash the Windows offscreen platform plugin.
    global _test_application
    _test_application = QApplication.instance() or QApplication([])


def png(color):
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, 'PNG')
    return bytes(buffer.data())


def wait_for_fake_workers():
    # Every worker in these tests uses an in-memory downloader. Wait until it
    # has released its process-wide slot before starting the next test.
    for worker in threading.enumerate():
        if worker.name == 'product-thumb':
            worker.join(timeout=2)


class FakeResponse:
    def __init__(self, content, length=None):
        self.source = io.BytesIO(content)
        self.length = length

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size):
        return self.source.read(size)

    def read1(self, size):
        return self.source.read(size)

    def getheader(self, key):
        return self.length if key == 'Content-Length' else None


class ThumbnailTransportTests(unittest.TestCase):
    def test_results_are_delivered_on_qt_thread(self):
        app = QApplication.instance()
        observed = []
        loader = images.ProductThumbnailLoader(downloader=lambda _url: b'pixels')
        loader.loaded.connect(lambda _url, data: observed.append((QThread.currentThread(), data)))
        try:
            loader.request('https://img.pddpic.com/gui-thread.png')
            for _ in range(100):
                app.processEvents()
                if observed:
                    break
                QTest.qWait(10)
            self.assertEqual(len(observed), 1)
            self.assertEqual(observed[0][0], app.thread())
            self.assertEqual(observed[0][1], b'pixels')
        finally:
            loader.dispose()

    def test_parent_destroyed_before_worker_finishes_has_no_callback(self):
        app = QApplication.instance()
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        def download(_url):
            started.set()
            release.wait(3)
            finished.set()
            return b'pixels'
        parent = QObject()
        loader = images.ProductThumbnailLoader(parent, downloader=download)
        observed = []
        loader.loaded.connect(lambda *_args: observed.append(True))
        try:
            loader.request('https://img.pddpic.com/deleted-parent.png')
            self.assertTrue(started.wait(1))
            sip.delete(parent)
            release.set()
            self.assertTrue(finished.wait(1))
            QTest.qWait(75)
            app.processEvents()
            self.assertEqual(observed, [])
        finally:
            release.set()
            wait_for_fake_workers()

    def test_repeated_disposal_before_worker_completion_is_bounded(self):
        app = QApplication.instance()
        observed = []
        for index in range(12):
            started, release, finished = threading.Event(), threading.Event(), threading.Event()
            def download(_url):
                started.set()
                release.wait(3)
                finished.set()
                return b'pixels'
            parent = QObject()
            loader = images.ProductThumbnailLoader(parent, downloader=download)
            loader.loaded.connect(lambda *_args: observed.append(True))
            self.assertEqual(loader._results.maxsize, 3)
            try:
                loader.request(f'https://img.pddpic.com/cycle-{index}.png')
                self.assertTrue(started.wait(1))
                loader.dispose()
                sip.delete(parent)
                release.set()
                self.assertTrue(finished.wait(1))
                QTest.qWait(10)
                app.processEvents()
            finally:
                release.set()
                wait_for_fake_workers()
        self.assertEqual(observed, [])

    def test_failure_cooldown_and_retry(self):
        app = QApplication.instance() or QApplication([])
        url = 'https://img.pddpic.com/retry.png'
        calls = []
        def download(_url):
            calls.append(_url)
            return b'' if len(calls) == 1 else b'valid-later'
        loader = images.ProductThumbnailLoader(downloader=download)
        failures = []
        loader.failed.connect(lambda: failures.append(True))
        try:
            loader.request(url)
            for _ in range(100):
                app.processEvents()
                if failures:
                    break
                QTest.qWait(10)
            self.assertEqual(len(failures), 1)
            self.assertGreater(loader._failed[url] - images.time.monotonic(), 29)
            loader.request(url)
            self.assertEqual(len(calls), 1)
            loader._failed[url] = images.time.monotonic() - 1
            loader.request(url)
            for _ in range(100):
                app.processEvents()
                if url in loader._cache:
                    break
                QTest.qWait(10)
            self.assertEqual(loader._cache[url], b'valid-later')
            self.assertEqual(len(calls), 2)
        finally:
            loader.dispose()

    def test_invalid_image_cache_is_dropped_and_can_retry(self):
        app = QApplication.instance() or QApplication([])
        url = 'https://img.pddpic.com/bad-image.png'
        calls = []
        def download(_url):
            calls.append(_url)
            return b'bad-data' if len(calls) == 1 else b'fresh-data'
        loader = images.ProductThumbnailLoader(downloader=download)
        loader.loaded.connect(lambda key, data: loader.reject_data(key) if data == b'bad-data' else None)
        try:
            loader.request(url)
            for _ in range(100):
                app.processEvents()
                if url in loader._failed:
                    break
                QTest.qWait(10)
            self.assertNotIn(url, loader._cache)
            self.assertEqual(loader._cache_bytes, 0)
            self.assertGreater(loader._failed[url] - images.time.monotonic(), 29)
            loader.request(url)
            self.assertEqual(len(calls), 1)
            loader._failed[url] = images.time.monotonic() - 1
            loader.request(url)
            for _ in range(100):
                app.processEvents()
                if url in loader._cache:
                    break
                QTest.qWait(10)
            self.assertEqual(loader._cache[url], b'fresh-data')
            self.assertEqual(len(calls), 2)
        finally:
            loader.dispose()

    def test_url_allowlist_rejects_unsafe_and_unobserved_domains(self):
        for value in ('https://pddpic.com/a', 'https://img.pddpic.com/a',
                      'https://img.pddpic.com:443/a'):
            self.assertTrue(images.valid_product_thumbnail_url(value), value)
        for value in ('http://img.pddpic.com/a', 'https://pddpic.com.evil.test/a',
                      'https://fakepddpic.com/a', 'https://a..pddpic.com/a',
                      'https://user:pass@pddpic.com/a', 'https://pddpic.com:444/a',
                      'https://127.0.0.1/a', 'https://other.test/a',
                      'https://pddpic.com./a', 'https://bad_.pddpic.com/a',
                      'https://pddpic.com/evil\nurl', 'file:///tmp/a', None, ''):
            self.assertFalse(images.valid_product_thumbnail_url(value), value)

    def test_bounded_download_no_redirect_and_declared_size(self):
        url = 'https://img.pddpic.com/goods.png'
        payload = b'image-data'
        opener = Mock()
        opener.open.return_value = FakeResponse(payload, str(len(payload)))
        with patch.object(images.urllib.request, 'build_opener', return_value=opener) as build:
            self.assertEqual(images._download_product_thumbnail(url), payload)
        self.assertIsInstance(build.call_args.args[0], images._NoRedirect)
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 6)
        self.assertIsNone(images._NoRedirect().redirect_request(None, None, 302, '', None, 'https://other.test/'))

        for response in (FakeResponse(payload, '999'),
                         FakeResponse(payload, 'invalid'),
                         FakeResponse(b'x' * (images.MAX_IMAGE_BYTES + 1))):
            opener.open.return_value = response
            with patch.object(images.urllib.request, 'build_opener', return_value=opener):
                self.assertEqual(images._download_product_thumbnail(url), b'')
        with patch.object(images.urllib.request, 'build_opener') as build:
            self.assertEqual(images._download_product_thumbnail('http://img.pddpic.com/a'), b'')
            build.assert_not_called()
        opener.open.side_effect = TimeoutError('synthetic timeout')
        with patch.object(images.urllib.request, 'build_opener', return_value=opener):
            self.assertEqual(images._download_product_thumbnail(url), b'')

    def test_loader_limits_inflight_and_does_not_emit_after_dispose(self):
        app = QApplication.instance() or QApplication([])
        gate = threading.Event()
        started = threading.Event()
        calls = []
        def download(url):
            calls.append(url)
            started.set()
            gate.wait(3)
            return b'x'
        loader = images.ProductThumbnailLoader(downloader=download)
        emitted = []
        loader.loaded.connect(lambda *args: emitted.append(args))
        try:
            for index in range(5):
                loader.request(f'https://img.pddpic.com/{index}.png')
            self.assertTrue(started.wait(1))
            self.assertEqual(len(loader._pending), 3)
            loader.dispose()
            gate.set()
            app.processEvents()
            self.assertEqual(emitted, [])
        finally:
            gate.set()
            loader.dispose()
            wait_for_fake_workers()

    def test_closed_loader_keeps_global_limit_until_workers_actually_finish(self):
        app = QApplication.instance() or QApplication([])
        gate = threading.Event()
        all_started = threading.Event()
        later_started = threading.Event()
        lock = threading.Lock()
        started = []

        def blocked(url):
            with lock:
                started.append(url)
                if len(started) == 3:
                    all_started.set()
            gate.wait(3)
            return b'x'

        first = images.ProductThumbnailLoader(downloader=blocked)
        second = images.ProductThumbnailLoader(downloader=lambda url: (later_started.set(), b'y')[1])
        deferred = []
        second.deferred.connect(lambda: deferred.append(True))
        try:
            for index in range(3):
                first.request(f'https://img.pddpic.com/original-{index}.png')
            self.assertTrue(all_started.wait(2))
            first.dispose()
            second.request('https://img.pddpic.com/new.png')
            self.assertTrue(deferred)
            self.assertFalse(later_started.is_set())
            gate.set()
            for _ in range(100):
                second.request('https://img.pddpic.com/new.png')
                app.processEvents()
                if later_started.is_set():
                    break
                QTest.qWait(10)
            self.assertTrue(later_started.is_set())
        finally:
            gate.set()
            first.dispose()
            second.dispose()
            wait_for_fake_workers()


class FakeLoader(QObject):
    loaded = pyqtSignal(str, bytes)
    available = pyqtSignal()
    failed = pyqtSignal()
    deferred = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.requests = []
        self.disposed = False

    def request(self, url):
        self.requests.append(url)
        return None

    def dispose(self):
        self.disposed = True

    def reject_data(self, url):
        pass


def product(record, goods, name, shop, url):
    return Row(id=record, goods_id=goods, goods_name=name, shop_id=shop,
               price='¥29', price_min=None, price_max=None, sold_quantity=None,
               specifications=None, created_at=None, updated_at=None,
               extracted_content='商品知识', last_extracted_at=None, thumb_url=url)


class ThumbnailUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.a = 'https://img.pddpic.com/a.png'
        self.b = 'https://img.pddpic.com/b.png'
        self.products = {
            1: [product(11, 101, 'A 商品', 1, self.a), product(12, 102, '无图商品', 1, None)],
            2: [product(21, 101, 'B 商品', 2, self.b)],
        }
        self.service = Mock()
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='A', channel_id=1, shop_id='shop-a'),
            Row(id=2, shop_name='B', channel_id=1, shop_id='shop-b')]
        self.service.list_base_rules.return_value = []
        self.service.list_products_by_shop.side_effect = lambda sid: list(self.products[sid])
        self.loader_patch = patch('ui.product_thumbnails.ProductThumbnailLoader', FakeLoader)
        self.loader_patch.start()
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page.resize(1100, 650)
        self.page.show()
        for _ in range(4):
            self.app.processEvents()
        self.loader = self.page._thumbnail_loader
        self.assertIsInstance(self.loader, FakeLoader)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.loader_patch.stop()

    def color(self, row=0):
        icon = self.page.product_table.item(row, 1).icon()
        return icon.pixmap(38, 38).toImage().pixelColor(19, 19).name()

    def test_placeholder_valid_image_and_identity_actions(self):
        table = self.page.product_table
        self.assertIn(self.a, self.loader.requests)
        self.assertFalse(table.item(1, 1).icon().isNull())
        before = self.color()
        self.loader.loaded.emit(self.a, png('#d02020'))
        self.assertNotEqual(self.color(), before)
        self.assertEqual(self.color(), '#d02020')
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 11)
        self.service.get_product_by_goods_id.return_value = self.products[1][0]
        with patch('ui.Knowledge_ui.ProductDetailDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Rejected
            buttons = table.cellWidget(0, 5).findChildren(PushButton)
            next(button for button in buttons if button.text() == '查看学习信息').click()
        self.service.get_product_by_goods_id.assert_called_once_with(1, 101)
        self.service.delete_product.assert_not_called()

    def test_late_image_does_not_cross_shop_with_same_goods_id(self):
        self.page.shop_combo.setCurrentIndex(1)
        for _ in range(4):
            self.app.processEvents()
        before = self.color()
        self.assertEqual(self.page.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 21)
        self.loader.loaded.emit(self.a, png('#d02020'))
        self.assertEqual(self.color(), before)
        self.loader.loaded.emit(self.b, png('#2060d0'))
        self.assertEqual(self.color(), '#2060d0')

    def test_filter_replacement_and_invalid_image_keep_placeholder(self):
        self.page.product_name_search.setText('无图')
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        self.assertEqual(self.page.product_table.rowCount(), 1)
        before = self.color()
        self.loader.loaded.emit(self.a, png('#d02020'))
        self.assertEqual(self.color(), before)
        self.page.product_name_search.clear()
        self.page._product_search_timer.stop()
        self.page._render_product_table()
        self.page._request_visible_product_thumbnails()
        before_invalid = self.color()
        self.loader.loaded.emit(self.a, b'not-an-image')
        self.assertEqual(self.color(), before_invalid)

    def test_record_url_replacement_and_delete_ignore_old_completion(self):
        self.products[1][0].thumb_url = self.b
        self.page._refresh_product_table()
        self.page._request_visible_product_thumbnails()
        before = self.color()
        self.loader.loaded.emit(self.a, png('#d02020'))
        self.assertEqual(self.color(), before)
        self.loader.loaded.emit(self.b, png('#2060d0'))
        self.assertEqual(self.color(), '#2060d0')

        self.service.get_product_by_goods_id.return_value = self.products[1][0]
        def delete(record_id):
            self.assertEqual(record_id, 11)
            self.products[1].pop(0)
            return True
        self.service.delete_product.side_effect = delete
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.page, '_show_message'):
            buttons = self.page.product_table.cellWidget(0, 5).findChildren(PushButton)
            next(button for button in buttons if button.text() == '删除').click()
        self.service.delete_product.assert_called_once_with(11)
        self.assertEqual(self.page.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 12)
        placeholder = self.color()
        self.loader.loaded.emit(self.b, png('#2060d0'))
        self.assertEqual(self.color(), placeholder)

    def test_close_and_reopen_rebinds_rows_without_stale_callback(self):
        before = self.color()
        old_loader = self.loader
        self.page.close()
        self.assertTrue(old_loader.disposed)
        self.page._product_thumbnail_loaded(self.a, png('#d02020'))
        self.assertEqual(self.color(), before)
        self.page.show()
        for _ in range(4):
            self.app.processEvents()
        new_loader = self.page._thumbnail_loader
        self.assertIsInstance(new_loader, FakeLoader)
        self.assertIsNot(new_loader, old_loader)
        self.assertIn(self.a, new_loader.requests)
        new_loader.loaded.emit(self.a, png('#2060d0'))
        self.assertEqual(self.color(), '#2060d0')


if __name__ == '__main__':
    unittest.main()
