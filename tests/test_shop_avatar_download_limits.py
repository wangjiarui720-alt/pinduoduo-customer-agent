"""Offline checks for bounded, complete shop-avatar downloads."""
import base64
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QByteArray, QBuffer, QIODevice
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QApplication

from ui.native_reception import NativeReceptionUI


LIMIT = 2 * 1024 * 1024
URLS = (("https://cdn.pddpic.com/logo.png", True, False, "pdd:"),
        ("https://img.ecombdimg.com/logo.png", False, True, "douyin:"))


class Response(io.BytesIO):
    def __init__(self, data, content_length=None, max_chunk=None):
        super().__init__(data)
        self.content_length = content_length
        self.max_chunk = max_chunk
        self.read_sizes = []

    def getheader(self, name):
        return self.content_length if name == "Content-Length" else None

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(min(size, self.max_chunk) if self.max_chunk is not None else size)

    def read1(self, size=-1):
        # BytesIO.read1 bypasses our read override; route it through the fake
        # response's accounting and short-read behaviour used by the tests.
        return self.read(size)


class ShopAvatarDownloadLimitsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "image"
        self.host = SimpleNamespace(_avatar_disk_path=lambda _key: self.path,
                                    avatar_loaded=SimpleNamespace(emit=Mock()))

    def fetch(self, body, *, length=None, platform=0, max_chunk=None):
        url, pdd, douyin, prefix = URLS[platform]
        response = Response(body, length, max_chunk)
        opener = SimpleNamespace(open=Mock(return_value=response))
        with patch("urllib.request.build_opener", return_value=opener), \
             patch("ui.native_reception._pdd_avatar_event"), \
             patch("ui.native_reception._douyin_avatar_event"):
            NativeReceptionUI._fetch_avatar(self.host, url, pdd, douyin)
        self.assertTrue(response.read_sizes)
        self.assertTrue(all(0 < size <= 64 * 1024 for size in response.read_sizes))
        self.host.avatar_loaded.emit.assert_called_once_with(prefix + url)

    def png_bytes(self):
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0xff1266cc)
        data = QByteArray()
        buffer = QBuffer(data)
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(image.save(buffer, 'PNG'))
        buffer.close()
        return bytes(data)

    def test_truncated_gif_is_not_cached_and_complete_gif_recovers(self):
        gif = base64.b64decode('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')
        for platform in (0, 1):
            with self.subTest(platform=platform):
                self.fetch(gif[:-1], platform=platform)
                self.assertFalse(self.path.exists())
                self.host.avatar_loaded.emit.reset_mock()
                self.fetch(gif, platform=platform)
                self.assertEqual(self.path.read_bytes(), gif)
                self.path.unlink()
                self.host.avatar_loaded.emit.reset_mock()

    def test_complete_png_larger_than_old_limit_is_cached_and_decodable(self):
        raw = os.urandom(500 * 500 * 3)
        image = QImage(raw, 500, 500, 1500, QImage.Format.Format_RGB888)
        data = QByteArray()
        buffer = QBuffer(data)
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(image.save(buffer, "PNG"))
        buffer.close()
        png = bytes(data)
        self.assertGreater(len(png), 400_000)
        self.assertLess(len(png), LIMIT)
        self.fetch(png, length=str(len(png)))
        self.assertEqual(self.path.read_bytes(), png)
        self.assertFalse(QPixmap(str(self.path)).isNull())

    def test_exact_limit_is_accepted(self):
        png = self.png_bytes()
        payload = png + bytes(LIMIT - len(png))
        self.fetch(payload, length=str(LIMIT), platform=1)
        self.assertEqual(self.path.read_bytes(), payload)

    def test_over_limit_is_rejected_without_writing(self):
        for platform in range(2):
            with self.subTest(platform=platform):
                self.host.avatar_loaded.emit.reset_mock()
                self.fetch(b"x" * (LIMIT + 1), platform=platform)
                self.assertFalse(self.path.exists())

    def test_short_response_with_declared_length_is_rejected(self):
        self.fetch(b"partial", length="100")
        self.assertFalse(self.path.exists())

    def test_short_reads_are_accumulated_until_eof(self):
        png = self.png_bytes()
        for length in (None, str(len(png))):
            with self.subTest(content_length=length):
                self.host.avatar_loaded.emit.reset_mock()
                self.fetch(png, length=length, max_chunk=3)
                self.assertEqual(self.path.read_bytes(), png)

    def test_invalid_response_does_not_replace_existing_cache(self):
        previous = self.png_bytes()
        self.path.write_bytes(previous)
        self.fetch(b'<html>temporarily unavailable</html>')
        self.assertEqual(self.path.read_bytes(), previous)

    def test_legacy_truncated_size_isolated_but_new_same_size_reused(self):
        # The actual application path function stays inside this temporary tree.
        fake_module = str(Path(self.temp.name) / "ui" / "native_reception.py")
        key = "pdd:https://cdn.pddpic.com/logo.png"
        with patch("ui.native_reception.__file__", fake_module):
            old_path = NativeReceptionUI._avatar_disk_path(key)
            old_path.parent.mkdir(parents=True)
            old_path.write_bytes(b"x" * 400_000)
            new_path = NativeReceptionUI._avatar_disk_path(key)
            self.assertNotEqual(old_path, new_path)
            self.assertTrue(new_path.name.endswith(".v2.img"))

            image = QImage(4, 4, QImage.Format.Format_RGB32)
            image.fill(0xFF1266CC)
            data = QByteArray()
            buffer = QBuffer(data)
            self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
            self.assertTrue(image.save(buffer, "PNG"))
            buffer.close()
            png = bytes(data)
            new_path.write_bytes(png + b"\x00" * (400_000 - len(png)))
            self.assertEqual(NativeReceptionUI._avatar_disk_path(key), new_path)
            host = SimpleNamespace(_avatar_pixmaps={}, _avatar_failed=set(),
                                   _avatar_fetching=set(), _pdd_avatar_retries={},
                                   _avatar_disk_path=NativeReceptionUI._avatar_disk_path)
            pixmap = NativeReceptionUI._avatar_pixmap_for(
                host, URLS[0][0], pdd=True, session={})
            self.assertIsNotNone(pixmap)
            self.assertFalse(pixmap.isNull())
            self.assertEqual(host._avatar_fetching, set())
            self.assertEqual(old_path.stat().st_size, 400_000)


if __name__ == "__main__":
    unittest.main()
