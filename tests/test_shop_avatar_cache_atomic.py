"""Offline regression for complete avatar caching and migration."""
import io
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QByteArray, QBuffer, QIODevice
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QApplication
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
        original_pixmap = QPixmap

        def decode_then_replace(path):
            result = original_pixmap(path)
            if Path(path) == v2:
                os.replace(replacement, v2)
            return result

        with patch("ui.native_reception.QPixmap", side_effect=decode_then_replace):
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
        self.assertEqual(replace.call_count, 2)
        self.assertTrue(all(Path(call.args[1]) == path for call in replace.call_args_list))
        self.assertIn(path.read_bytes(), bodies)
        self.assertFalse(QPixmap(str(path)).isNull())
        self.assertEqual(list(path.parent.glob(".avatar-*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
