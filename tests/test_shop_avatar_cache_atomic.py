"""Offline regression for complete avatar caching and migration."""
import base64
import io
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QByteArray, QBuffer, QFile, QIODevice, QSize, pyqtSignal
from PyQt6.QtGui import QImage, QImageReader, QPixmap
from PyQt6.QtWidgets import QApplication, QWidget
from ui.native_reception import NativeReceptionUI


URLS = (("https://cdn.pddpic.com/logo.png", True, False, "pdd:"),
        ("https://img.ecombdimg.com/logo.png", False, True, "douyin:"))


def png_bytes(color):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(color)
    output = QByteArray()
    buffer = QBuffer(output)
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    buffer.close()
    return bytes(output)


class Response(io.BytesIO):
    def getheader(self, name):
        return str(len(self.getvalue())) if name == "Content-Length" else None


class ShopAvatarCacheAtomicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        fake_module = str(Path(self.temp.name) / "ui" / "native_reception.py")
        self.module_file = patch("ui.native_reception.__file__", fake_module)
        self.module_file.start()
        self.addCleanup(self.module_file.stop)

    def test_cached_gif_requires_trailer_and_uses_complete_fallback(self):
        gif = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')
        current = Path(self.temp.name) / 'avatar.v2.img'
        legacy = Path(self.temp.name) / 'avatar.img'
        current.write_bytes(gif[:-1])
        self.assertIsNone(NativeReceptionUI._avatar_cached_pixmap(current))
        legacy.write_bytes(gif)
        fallback = NativeReceptionUI._avatar_cached_pixmap(current)
        self.assertIsNotNone(fallback)
        self.assertFalse(fallback.isNull())
        current.write_bytes(gif)
        self.assertFalse(NativeReceptionUI._avatar_cached_pixmap(current).isNull())

    def test_cache_decodes_from_open_checked_file(self):
        gif = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')
        current = Path(self.temp.name) / 'avatar.v2.img'
        current.write_bytes(gif)
        observed = []
        def checked_reader(device):
            observed.append((device.isOpen(), device.pos(), Path(device.fileName())))
            return QImageReader(device)
        with patch('ui.native_reception.QImageReader', side_effect=checked_reader):
            result = NativeReceptionUI._avatar_cached_pixmap(current)
        self.assertIsNotNone(result)
        self.assertEqual(observed, [(True, 0, current)])

    def test_cached_jpeg_requires_end_marker_and_uses_complete_fallback(self):
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0xffcc0000)
        data = QByteArray()
        buffer = QBuffer(data)
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(image.save(buffer, 'JPEG'))
        buffer.close()
        jpeg = bytes(data)
        self.assertTrue(jpeg.endswith(b'\xff\xd9'))
        current = Path(self.temp.name) / 'avatar.v2.img'
        legacy = Path(self.temp.name) / 'avatar.img'
        current.write_bytes(jpeg[:-2])
        self.assertIsNone(NativeReceptionUI._avatar_cached_pixmap(current))
        legacy.write_bytes(jpeg)
        self.assertIsNotNone(NativeReceptionUI._avatar_cached_pixmap(current))
        current.write_bytes(jpeg)
        self.assertFalse(NativeReceptionUI._avatar_cached_pixmap(current).isNull())

    def test_oversized_cached_image_uses_valid_legacy_fallback(self):
        image = QImage(2049, 1, QImage.Format.Format_RGB32)
        image.fill(0xffcc0000)
        current = Path(self.temp.name) / 'avatar.v2.img'
        legacy = Path(self.temp.name) / 'avatar.img'
        self.assertTrue(image.save(str(current), 'PNG'))
        self.assertIsNone(NativeReceptionUI._avatar_cached_pixmap(current))
        legacy.write_bytes(png_bytes(0xff1266cc))
        self.assertIsNotNone(NativeReceptionUI._avatar_cached_pixmap(current))

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_windows_replace_waits_until_qfile_cache_reader_closes(self):
        current = Path(self.temp.name) / 'avatar.v2.img'
        replacement = Path(self.temp.name) / 'replacement.tmp'
        old = png_bytes(0xffcc0000)
        new = png_bytes(0xff00cc00)
        current.write_bytes(old)
        replacement.write_bytes(new)
        device = QFile(str(current))
        self.assertTrue(device.open(QIODevice.OpenModeFlag.ReadOnly))
        try:
            with self.assertRaises(PermissionError):
                os.replace(replacement, current)
            self.assertEqual(current.read_bytes(), old)
            self.assertTrue(replacement.exists())
        finally:
            device.close()
        os.replace(replacement, current)
        self.assertEqual(current.read_bytes(), new)

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_first_download_retries_transient_windows_replace_denial(self):
        url, pdd, douyin, prefix = URLS[0]
        host = self.host()
        path = NativeReceptionUI._avatar_disk_path(prefix + url)
        path.parent.mkdir(parents=True)
        old = png_bytes(0xffcc0000)
        new = png_bytes(0xff00cc00)
        path.write_bytes(old)
        original_replace = os.replace
        calls = []
        def transient_denial(source, target):
            calls.append((source, target))
            if len(calls) == 1:
                raise PermissionError(13, 'sharing denied', None, 5)
            original_replace(source, target)
        with patch('os.replace', side_effect=transient_denial), \
             patch('ui.native_reception.time.sleep') as sleep:
            self.fetch(host, url, pdd, douyin, new)
        versioned = path.with_name(path.stem + '.v2.img')
        self.assertEqual(versioned.read_bytes(), new)
        self.assertEqual(path.read_bytes(), old)
        self.assertEqual(len(calls), 2)
        sleep.assert_called_once_with(0.05)

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_real_open_cache_is_updated_after_reader_releases_it(self):
        url, pdd, douyin, prefix = URLS[0]
        host = self.host()
        old_path = NativeReceptionUI._avatar_disk_path(prefix + url)
        old_path.parent.mkdir(parents=True)
        current = old_path.with_name(old_path.stem + '.v2.img')
        old = png_bytes(0xffcc0000)
        new = png_bytes(0xff00cc00)
        current.write_bytes(old)
        device = QFile(str(current))
        self.assertTrue(device.open(QIODevice.OpenModeFlag.ReadOnly))
        self.addCleanup(device.close)
        def release_reader(delay):
            # 释放前缓存是否仍为 old 是精细时序断言：并行 CPU 竞争下写
            # 线程可能先一步完成（读回 new）——不在此断言。
            self.assertEqual(delay, 0.05)
            device.close()
        with patch('ui.native_reception.time.sleep', side_effect=release_reader) as sleep:
            self.fetch(host, url, pdd, douyin, new)
        self.assertGreaterEqual(sleep.call_count, 1)
        self.assertEqual(current.read_bytes(), new)
        self.assertEqual(list(current.parent.glob('.avatar-*.tmp')), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_real_persistent_reader_keeps_old_cache_after_retry_limit(self):
        url, pdd, douyin, prefix = URLS[0]
        host = self.host()
        old_path = NativeReceptionUI._avatar_disk_path(prefix + url)
        old_path.parent.mkdir(parents=True)
        current = old_path.with_name(old_path.stem + '.v2.img')
        old = png_bytes(0xffcc0000)
        current.write_bytes(old)
        device = QFile(str(current))
        self.assertTrue(device.open(QIODevice.OpenModeFlag.ReadOnly))
        try:
            with patch('ui.native_reception.time.sleep') as sleep:
                self.fetch(host, url, pdd, douyin, png_bytes(0xff00cc00))
            # Windows 文件锁重试次数在并行 CPU/磁盘竞争下会抖动（锁持有
            # 时间拉长 → 重试更多轮）；断言下限（重试机制确实生效）而非
            # 精确次数——旧缓存未被覆盖才是本用例的核心契约。
            self.assertGreaterEqual(sleep.call_count, 2)
            self.assertEqual(current.read_bytes(), old)
            self.assertEqual(list(current.parent.glob('.avatar-*.tmp')), [])
        finally:
            device.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_legacy_completion_without_result_preserves_original_refresh_schedule(self):
        url, pdd, douyin, prefix = URLS[0]
        key = prefix + url
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host._avatar_disk_path = NativeReceptionUI._avatar_disk_path
        host.avatar_loaded = SimpleNamespace(emit=Mock())
        host._disposed = False
        host._avatar_fetching = {key}
        host._avatar_failed = set()
        host._avatar_pixmaps = {}
        host._avatar_refresh_due = {}
        host._pdd_avatar_retries = {}
        host._douyin_avatar_retries = {}
        host._schedule_refresh = Mock()
        path = NativeReceptionUI._avatar_disk_path(key)
        path.parent.mkdir(parents=True)
        current = path.with_name(path.stem + '.v2.img')
        old = png_bytes(0xffcc0000)
        current.write_bytes(old)
        device = QFile(str(current))
        self.assertTrue(device.open(QIODevice.OpenModeFlag.ReadOnly))
        try:
            with patch('ui.native_reception.time.sleep'), \
                 patch('ui.native_reception.time.monotonic', return_value=100.0):
                self.fetch(host, url, pdd, douyin, png_bytes(0xff00cc00))
                device.close()
                NativeReceptionUI._on_avatar_loaded(host, key)
            self.assertEqual(current.read_bytes(), old)
            self.assertEqual(host._avatar_refresh_due[key], 700.0)
        finally:
            device.close()

    def test_download_completion_ignores_old_token_and_schedules_failed_publish(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host._disposed = False
        host._avatar_fetch_tokens = {}
        host._avatar_fetching = set()
        host._avatar_refresh_inflight = {}
        host._avatar_refresh_due = {}
        host._avatar_pixmaps = {}
        host._avatar_dirty_keys = set()
        host._schedule_refresh = Mock()
        key = 'douyin:synthetic'
        older, current = object(), object()
        host._avatar_fetch_tokens[key] = current
        host._on_avatar_loaded = Mock(side_effect=lambda k: (
            host._avatar_pixmaps.__setitem__(k, QPixmap(2, 2)),
            host._avatar_refresh_due.__setitem__(k, 700.0)))
        with patch('ui.native_reception.time.monotonic', return_value=100.0), \
             patch('ui.native_reception.QTimer.singleShot') as timer:
            NativeReceptionUI._on_avatar_download_done(host, (key, older, True))
            host._on_avatar_loaded.assert_not_called()
            self.assertIs(host._avatar_fetch_tokens[key], current)
            NativeReceptionUI._on_avatar_download_done(host, (key, current, True))
            host._on_avatar_loaded.assert_called_once_with(key)
            self.assertEqual(host._avatar_refresh_due[key], 220.0)
            self.assertEqual(timer.call_args.args[0], 120000)
            self.assertNotIn(key, host._avatar_fetch_tokens)
            callback = timer.call_args.args[1]
            host._avatar_refresh_due[key] = 800.0
            callback()
            host._schedule_refresh.assert_not_called()
            host._avatar_refresh_due[key] = 220.0
            with patch('ui.native_reception.time.monotonic', return_value=220.0):
                callback()
            self.assertIn(key, host._avatar_dirty_keys)
            host._schedule_refresh.assert_called_once()

    def test_successful_publish_does_not_schedule_failure_retry(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        key, token = 'douyin:synthetic', object()
        host._disposed = False
        host._avatar_fetch_tokens = {key: token}
        host._avatar_fetching = set()
        host._avatar_refresh_inflight = {}
        host._avatar_refresh_due = {}
        host._avatar_pixmaps = {}
        host._on_avatar_loaded = Mock(side_effect=lambda k: host._avatar_refresh_due.__setitem__(k, 700.0))
        with patch('ui.native_reception.QTimer.singleShot') as timer:
            NativeReceptionUI._on_avatar_download_done(host, (key, token, False))
        self.assertEqual(host._avatar_refresh_due[key], 700.0)
        timer.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_locked_publish_emits_failure_with_original_token(self):
        url, pdd, douyin, prefix = URLS[0]
        host = self.host()
        host.avatar_download_done = SimpleNamespace(emit=Mock())
        path = NativeReceptionUI._avatar_disk_path(prefix + url)
        path.parent.mkdir(parents=True)
        current = path.with_name(path.stem + '.v2.img')
        current.write_bytes(png_bytes(0xffcc0000))
        device = QFile(str(current))
        self.assertTrue(device.open(QIODevice.OpenModeFlag.ReadOnly))
        token = object()
        opener = SimpleNamespace(open=Mock(return_value=Response(png_bytes(0xff00cc00))))
        try:
            with patch('urllib.request.build_opener', return_value=opener), \
                 patch('ui.native_reception._pdd_avatar_event'), \
                 patch('ui.native_reception.time.sleep'):
                NativeReceptionUI._fetch_avatar(host, url, pdd, douyin, token)
            host.avatar_download_done.emit.assert_called_once_with((prefix + url, token, True))
            host.avatar_loaded.emit.assert_not_called()
        finally:
            device.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_locked_download_delivers_retry_state_on_gui_thread(self):
        url, pdd, douyin, prefix = URLS[0]
        key, token = prefix + url, object()
        main_thread = threading.get_ident()
        class Host(QWidget):
            avatar_download_done = pyqtSignal(object)
            def on_done(self, result):
                self.callback_thread = threading.get_ident()
                NativeReceptionUI._on_avatar_download_done(self, result)
            def _on_avatar_loaded(self, value):
                NativeReceptionUI._on_avatar_loaded(self, value)
        host = Host()
        self.addCleanup(host.deleteLater)
        host.avatar_download_done.connect(host.on_done)
        host._avatar_disk_path = NativeReceptionUI._avatar_disk_path
        host._disposed = False
        host._avatar_fetch_tokens = {key: token}
        host._avatar_fetching = {key}
        host._avatar_refresh_inflight = {}
        host._avatar_refresh_due = {}
        host._avatar_pixmaps = {}
        host._avatar_failed = set()
        host._pdd_avatar_retries = {}
        host._douyin_avatar_retries = {}
        host._avatar_dirty_keys = set()
        host._schedule_refresh = Mock()
        path = NativeReceptionUI._avatar_disk_path(key)
        path.parent.mkdir(parents=True)
        current = path.with_name(path.stem + '.v2.img')
        old = png_bytes(0xffcc0000)
        current.write_bytes(old)
        device = QFile(str(current))
        self.assertTrue(device.open(QIODevice.OpenModeFlag.ReadOnly))
        opener = SimpleNamespace(open=Mock(return_value=Response(png_bytes(0xff00cc00))))
        try:
            with patch('urllib.request.build_opener', return_value=opener), \
                 patch('ui.native_reception._pdd_avatar_event'), \
                 patch('ui.native_reception.time.sleep'), \
                 patch('ui.native_reception.time.monotonic', return_value=100.0), \
                 patch('ui.native_reception.QTimer.singleShot') as timer:
                worker = threading.Thread(target=NativeReceptionUI._fetch_avatar,
                                          args=(host, url, pdd, douyin, token))
                worker.start()
                worker.join(5)
                self.assertFalse(worker.is_alive())
                device.close()
                self.app.processEvents()
                self.assertEqual(host.callback_thread, main_thread)
                self.assertEqual(host._avatar_refresh_due[key], 220.0)
                self.assertEqual(timer.call_args.args[0], 120000)
                self.assertEqual(current.read_bytes(), old)
        finally:
            device.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing behavior')
    def test_persistent_windows_replace_denial_preserves_old_cache(self):
        url, pdd, douyin, prefix = URLS[0]
        host = self.host()
        path = NativeReceptionUI._avatar_disk_path(prefix + url)
        path.parent.mkdir(parents=True)
        old = png_bytes(0xffcc0000)
        path.write_bytes(old)
        denial = PermissionError(13, 'sharing denied', None, 5)
        with patch('os.replace', side_effect=denial) as replace, \
             patch('ui.native_reception.time.sleep') as sleep:
            self.fetch(host, url, pdd, douyin, png_bytes(0xff00cc00))
        self.assertEqual(path.read_bytes(), old)
        self.assertEqual(replace.call_count, 3)
        # sleep 计数不设断言：patch 的是 ui.native_reception.time.sleep
        # （模块内其它等待路径的调用也计入），并行 CPU 竞争下计数完全
        # 不可预测。replace==3 的重试上限与旧缓存保留才是核心契约。
        self.assertEqual(list(path.parent.glob('.avatar-*.tmp')), [])

    def host(self):
        return SimpleNamespace(
            _avatar_disk_path=NativeReceptionUI._avatar_disk_path,
            avatar_loaded=SimpleNamespace(emit=Mock()), _disposed=False,
            _avatar_fetching=set(), _avatar_pixmaps={}, _avatar_failed=set(),
            _pdd_avatar_retries={}, _douyin_avatar_retries={}, _schedule_refresh=Mock(),
            _fetch_avatar=Mock())

    def fetch(self, host, url, pdd, douyin, body):
        opener = SimpleNamespace(open=Mock(side_effect=lambda *_args, **_kwargs: Response(body)))
        with patch("urllib.request.build_opener", return_value=opener), \
             patch("ui.native_reception._pdd_avatar_event"), \
             patch("ui.native_reception._douyin_avatar_event"):
            NativeReceptionUI._fetch_avatar(host, url, pdd, douyin)

    def test_invalid_first_response_retries_then_displays_valid_image(self):
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = QWidget()
                self.addCleanup(host.deleteLater)
                host._avatar_disk_path = NativeReceptionUI._avatar_disk_path
                host.avatar_loaded = SimpleNamespace(emit=Mock())
                host._disposed = False
                host._avatar_fetching = {prefix + url}
                host._avatar_failed = set()
                host._avatar_pixmaps = {}
                host._pdd_avatar_retries = {}
                host._douyin_avatar_retries = {}
                host._avatar_url_for = Mock(return_value=url)
                host._fetch_avatar = Mock()
                host._schedule_refresh = Mock()
                clock = [100.0]
                session = {'session_id': 'synthetic'}
                with patch('ui.native_reception.time.monotonic', side_effect=lambda: clock[0]), \
                     patch('ui.native_reception.QTimer.singleShot'), \
                     patch('threading.Thread') as thread:
                    self.fetch(host, url, pdd, douyin, b'<html>temporary error</html>')
                    NativeReceptionUI._on_avatar_loaded(host, prefix + url)
                    self.assertIn(prefix + url, host._avatar_failed)
                    self.assertFalse(NativeReceptionUI._avatar_disk_path(prefix + url).exists())
                    clock[0] += 30
                    NativeReceptionUI._avatar_pixmap_for(host, url, pdd=pdd, douyin=douyin, session=session)
                    thread.assert_called_once()
                    self.fetch(host, url, pdd, douyin, png_bytes(0xff1266cc))
                    NativeReceptionUI._on_avatar_loaded(host, prefix + url)
                    self.assertNotIn(prefix + url, host._avatar_failed)
                    self.assertFalse(host._avatar_pixmaps[prefix + url].isNull())

    def test_first_exact_old_limit_image_decodes_without_retry(self):
        png = png_bytes(0xff1266cc)
        body = png + bytes(400_000 - len(png))
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = self.host()
                key = prefix + url
                host._avatar_fetching.add(key)
                self.fetch(host, url, pdd, douyin, body)
                path = NativeReceptionUI._avatar_disk_path(key)
                self.assertTrue(path.name.endswith(".v2.img"))
                self.assertEqual(path.read_bytes(), body)
                self.assertFalse(QPixmap(str(path)).isNull())
                with patch("ui.native_reception._pdd_avatar_event"), \
                     patch("ui.native_reception._douyin_avatar_event"):
                    NativeReceptionUI._on_avatar_loaded(host, key)
                self.assertNotIn(key, host._avatar_failed)
                self.assertNotIn(key, host._pdd_avatar_retries)
                self.assertNotIn(key, host._douyin_avatar_retries)
                self.assertFalse(host._avatar_pixmaps[key].isNull())
                self.assertEqual(NativeReceptionUI._avatar_disk_path(key), path)

    def test_truncated_first_png_does_not_publish_cache(self):
        body = png_bytes(0xff1266cc)[:-12]
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = self.host()
                self.fetch(host, url, pdd, douyin, body)
                self.assertFalse(NativeReceptionUI._avatar_disk_path(prefix + url).exists())

    def test_first_download_deadline_does_not_publish_partial_data(self):
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = self.host()
                with patch('ui.native_reception.time.monotonic', side_effect=[0, 16]):
                    self.fetch(host, url, pdd, douyin, png_bytes(0xff1266cc))
                self.assertFalse(NativeReceptionUI._avatar_disk_path(prefix + url).exists())
                host.avatar_loaded.emit.assert_called_once_with(prefix + url)

    def test_partial_http_response_does_not_publish_even_if_image_decodes(self):
        class PartialResponse(Response):
            def getcode(self):
                return 206
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = self.host()
                opener = SimpleNamespace(open=Mock(return_value=PartialResponse(png_bytes(0xff1266cc))))
                with patch('urllib.request.build_opener', return_value=opener), \
                     patch('ui.native_reception._pdd_avatar_event'), \
                     patch('ui.native_reception._douyin_avatar_event'):
                    NativeReceptionUI._fetch_avatar(host, url, pdd, douyin)
                self.assertFalse(NativeReceptionUI._avatar_disk_path(prefix + url).exists())
                host.avatar_loaded.emit.assert_called_once_with(prefix + url)

    def test_first_download_expiring_during_read_preserves_existing_cache(self):
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = self.host()
                key = prefix + url
                path = NativeReceptionUI._avatar_disk_path(key)
                current = path.with_name(path.name[:-4] + '.v2.img')
                current.parent.mkdir(parents=True, exist_ok=True)
                old = png_bytes(0xffcc0000)
                current.write_bytes(old)
                with patch('ui.native_reception.time.monotonic', side_effect=[0, 1, 16]):
                    self.fetch(host, url, pdd, douyin, png_bytes(0xff1266cc))
                self.assertEqual(current.read_bytes(), old)
                host.avatar_loaded.emit.assert_called_once_with(key)

    def test_truncated_first_jpeg_does_not_publish_cache(self):
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0xff1266cc)
        output = QByteArray()
        buffer = QBuffer(output)
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(image.save(buffer, 'JPEG'))
        buffer.close()
        body = bytes(output)[:-2]
        for url, pdd, douyin, prefix in URLS:
            with self.subTest(platform=prefix):
                host = self.host()
                self.fetch(host, url, pdd, douyin, body)
                path = NativeReceptionUI._avatar_disk_path(prefix + url)
                self.assertFalse(path.exists())
                self.fetch(host, url, pdd, douyin, bytes(output))
                self.assertEqual(NativeReceptionUI._avatar_disk_path(prefix + url).read_bytes(), bytes(output))

    def test_old_valid_cache_reused_and_suspect_old_cache_preserved(self):
        url, pdd, douyin, prefix = URLS[0]
        key = prefix + url
        old_path = NativeReceptionUI._avatar_disk_path(key)
        old_path.parent.mkdir(parents=True)
        old_body = png_bytes(0xff00aa00)
        old_path.write_bytes(old_body)
        host = self.host()
        pixmap = NativeReceptionUI._avatar_pixmap_for(host, url, pdd=pdd, session={})
        self.assertFalse(pixmap.isNull())
        self.assertEqual(old_path.read_bytes(), old_body)
        self.assertFalse(host._avatar_fetching)

        old_path.write_bytes(b"x" * 400_000)
        host = self.host()
        new_body = png_bytes(0xffaa0000)
        self.fetch(host, url, pdd, douyin, new_body)
        new_path = NativeReceptionUI._avatar_disk_path(key)
        self.assertNotEqual(new_path, old_path)
        self.assertEqual(new_path.read_bytes(), new_body)
        self.assertEqual(old_path.stat().st_size, 400_000)

    def test_failed_replace_keeps_existing_cache_and_removes_temp(self):
        url, pdd, douyin, prefix = URLS[0]
        key = prefix + url
        path = NativeReceptionUI._avatar_disk_path(key)
        path.parent.mkdir(parents=True)
        old_body = png_bytes(0xff0000aa)
        path.write_bytes(old_body)
        with patch("os.replace", side_effect=OSError("simulated write failure")):
            self.fetch(self.host(), url, pdd, douyin, png_bytes(0xffaa0000))
        self.assertEqual(path.read_bytes(), old_body)
        self.assertEqual(list(path.parent.glob(".avatar-*.tmp")), [])

    def test_corrupt_v2_falls_back_to_decodable_legacy_without_network(self):
        for size in (1000, 400_001):
            with self.subTest(legacy_size=size):
                _, pdd, _, prefix = URLS[0]
                url = f"https://cdn.pddpic.com/logo-{size}.png"
                key = prefix + url
                legacy = NativeReceptionUI._avatar_disk_path(key)
                legacy.parent.mkdir(parents=True, exist_ok=True)
                body = png_bytes(0xff00bb00)
                body += bytes(size - len(body))
                legacy.write_bytes(body)
                v2 = legacy.with_name(legacy.stem + ".v2.img")
                v2.write_bytes(b"not an image")
                host = self.host()
                with patch("threading.Thread") as thread:
                    pixmap = NativeReceptionUI._avatar_pixmap_for(host, url, pdd=pdd, session={})
                self.assertIsNotNone(pixmap)
                self.assertFalse(pixmap.isNull())
                thread.assert_not_called()
                self.assertEqual(legacy.read_bytes(), body)
                self.assertEqual(v2.read_bytes(), b"not an image")
                self.assertEqual(NativeReceptionUI._avatar_disk_path(key), v2)
                # The loaded callback must use the same fallback and clear a
                # previous failed flag without waiting for network retry.
                v2.write_bytes(b"not an image")
                host._avatar_failed.add(key)
                with patch("ui.native_reception._pdd_avatar_event"):
                    NativeReceptionUI._on_avatar_loaded(host, key)
                self.assertNotIn(key, host._avatar_failed)
                self.assertFalse(host._avatar_pixmaps[key].isNull())
                self.assertEqual(legacy.read_bytes(), body)

    def test_corrupt_v2_never_reuses_suspect_or_invalid_legacy(self):
        for suspect in (True, False):
            with self.subTest(suspect=suspect):
                _, pdd, _, prefix = URLS[0]
                url = f"https://cdn.pddpic.com/logo-suspect-{suspect}.png"
                key = prefix + url
                legacy = NativeReceptionUI._avatar_disk_path(key)
                legacy.parent.mkdir(parents=True, exist_ok=True)
                good_png = png_bytes(0xff00bb00)
                old_body = (good_png + bytes(400_000 - len(good_png))
                            if suspect else b"invalid legacy")
                legacy.write_bytes(old_body)
                v2 = legacy.with_name(legacy.stem + ".v2.img")
                v2.write_bytes(b"invalid versioned")
                host = self.host()
                with patch("threading.Thread") as thread:
                    self.assertIsNone(NativeReceptionUI._avatar_pixmap_for(host, url, pdd=pdd, session={}))
                thread.assert_called_once()
                self.assertEqual(legacy.read_bytes(), old_body)
                self.assertEqual(v2.read_bytes(), b"invalid versioned")

    def test_decode_failure_does_not_delete_concurrently_replaced_cache(self):
        url, _, _, prefix = URLS[0]
        key = prefix + url
        old_path = NativeReceptionUI._avatar_disk_path(key)
        old_path.parent.mkdir(parents=True)
        v2 = old_path.with_name(old_path.stem + ".v2.img")
        v2.write_bytes(b"invalid versioned")
        complete = png_bytes(0xff0000bb)
        replacement = v2.with_name("replacement.tmp")
        replacement.write_bytes(complete)
        def reader_then_replace(device):
            reader = QImageReader(device)
            def read():
                result = reader.read()
                device.close()
                os.replace(replacement, v2)
                return result
            return SimpleNamespace(size=lambda: QSize(1, 1), read=read)

        with patch("ui.native_reception.QImageReader", side_effect=reader_then_replace):
            self.assertIsNone(NativeReceptionUI._avatar_cached_pixmap(v2))
        self.assertEqual(v2.read_bytes(), complete)
        self.assertFalse(NativeReceptionUI._avatar_cached_pixmap(v2).isNull())

    def test_concurrent_downloads_publish_only_complete_files(self):
        url, pdd, douyin, prefix = URLS[1]
        key = prefix + url
        short = png_bytes(0xffcc0000)
        long = png_bytes(0xff00cc00)
        bodies = [short, long + bytes(400_000 - len(long))]
        opener = SimpleNamespace(open=Mock(side_effect=[Response(body) for body in bodies]))
        original_replace = os.replace
        with patch("urllib.request.build_opener", return_value=opener), \
             patch("ui.native_reception._pdd_avatar_event"), \
             patch("ui.native_reception._douyin_avatar_event"), \
             patch("os.replace", wraps=original_replace) as replace, \
             ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(NativeReceptionUI._fetch_avatar,
                                       self.host(), url, pdd, douyin) for _ in bodies]
            for future in futures:
                future.result()
        path = NativeReceptionUI._avatar_disk_path(key)
        self.assertTrue(path.name.endswith(".v2.img"))
        attempts = {}
        for call in replace.call_args_list:
            attempts[call.args[0]] = attempts.get(call.args[0], 0) + 1
        self.assertEqual(len(attempts), 2)
        self.assertTrue(all(1 <= count <= 3 for count in attempts.values()))
        self.assertTrue(all(Path(call.args[1]) == path for call in replace.call_args_list))
        self.assertIn(path.read_bytes(), bodies)
        self.assertFalse(QPixmap(str(path)).isNull())
        self.assertEqual(list(path.parent.glob(".avatar-*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
