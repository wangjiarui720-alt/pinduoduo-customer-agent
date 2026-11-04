import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject, QCoreApplication, pyqtSignal
from PyQt6.QtWidgets import QApplication

from ui.message_media import MessageMediaLoader


class _Reply(QObject):
    finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.body = b""
        self.error_text = ""
        self.aborted = False

    def readAll(self):
        return self.body

    def errorString(self):
        return self.error_text

    def abort(self):
        self.aborted = True

    def deleteLater(self):
        pass

    def finish(self, body=b"", error=""):
        self.body = body
        self.error_text = error
        self.finished.emit()


class _Manager(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.replies = []
        self.urls = []

    def get(self, request):
        url = request.url().toString() if hasattr(request, "url") else str(request)
        reply = _Reply(self)
        self.urls.append(url)
        self.replies.append(reply)
        return reply


class MessageMediaLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.manager = _Manager()
        self.loader = MessageMediaLoader(
            manager=self.manager,
            max_concurrent=3,
            max_bytes=2 * 1024 * 1024,
            cache_bytes=32 * 1024 * 1024,
            cache_items=128,
        )
        self.loaded = []
        self.failed = []
        self.loader.loaded.connect(lambda url, data: self.loaded.append((url, bytes(data))))
        self.loader.failed.connect(lambda url, reason: self.failed.append((url, reason)))

    def tearDown(self):
        self.loader.dispose()
        self.app.processEvents()

    def _finish(self, index, body=b"data", error=""):
        self.manager.replies[index].finish(body, error)
        self.app.processEvents()

    def test_duplicate_requests_share_one_inflight_get(self):
        self.assertIsNone(self.loader.request("https://img.test/a.jpg"))
        self.assertIsNone(self.loader.request("https://img.test/a.jpg"))
        self.assertEqual(self.manager.urls, ["https://img.test/a.jpg"])
        self._finish(0, b"abc")
        self.assertEqual(self.loaded, [("https://img.test/a.jpg", b"abc")])

    def test_queue_respects_max_concurrent(self):
        for i in range(5):
            self.loader.request(f"https://img.test/{i}.jpg")
        self.assertEqual(len(self.manager.replies), 3)
        self._finish(0)
        self.assertEqual(len(self.manager.replies), 4)
        self._finish(1)
        self.assertEqual(len(self.manager.replies), 5)

    def test_oversize_payload_fails_and_is_not_cached(self):
        url = "https://img.test/large.jpg"
        self.loader.request(url)
        self._finish(0, b"x" * (2 * 1024 * 1024 + 1))
        self.assertEqual(self.loaded, [])
        self.assertEqual(self.failed[0][0], url)
        self.assertIn("size", self.failed[0][1].lower())
        self.loader.request(url)
        self.assertEqual(len(self.manager.replies), 2)

    def test_failure_is_not_cached_and_is_cooled_down(self):
        url = "https://img.test/fail.jpg"
        self.loader.request(url)
        self._finish(0, error="network down")
        self.assertEqual(len(self.failed), 1)
        self.loader.request(url)
        self.assertEqual(len(self.manager.replies), 1)
        # The implementation should expose a monotonic clock via the module;
        # advance it without sleeping for the 30-second retry cooldown.
        import ui.message_media as media
        original = media.time.monotonic
        try:
            media.time.monotonic = lambda: original() + 31
            self.loader.request(url)
            self.assertEqual(len(self.manager.replies), 2)
        finally:
            media.time.monotonic = original

    def test_dispose_aborts_pending_and_ignores_late_finish(self):
        url = "https://img.test/pending.jpg"
        self.loader.request(url)
        reply = self.manager.replies[0]
        self.loader.dispose()
        self.assertTrue(reply.aborted)
        reply.finish(b"late")
        self.app.processEvents()
        self.assertEqual(self.loaded, [])

    def test_cache_hit_emits_without_new_get(self):
        url = "https://img.test/cached.jpg"
        self.loader.request(url)
        self._finish(0, b"cached")
        self.loaded.clear()
        self.loader.request(url)
        self.app.processEvents()
        self.assertEqual(len(self.manager.replies), 1)
        self.assertEqual(self.loaded, [(url, b"cached")])


if __name__ == "__main__":
    unittest.main()
