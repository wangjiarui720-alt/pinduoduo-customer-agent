import dataclasses
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from core.reception_media import (ImageMessageReference, WindowsImageRecognizer,
    MAX_IMAGE_BYTES, download_verified_image, validate_image_url)


def reference(**changes):
    values = dict(platform="douyin", shop_id="synthetic-shop", operator_id="synthetic-operator",
        customer_uid="synthetic-buyer", conversation_id="synthetic-conversation",
        message_id="synthetic-message", raw_content="[图片]",
        media_url="https://cdn.example.com/image.png")
    values.update(changes)
    return ImageMessageReference.from_content(**values)


def png(size=(100, 60), color="white"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def response(**changes):
    raw = dict(schema_version=1, status="RECOGNIZED", reason="OCR_RECOGNIZED", text="合成图文字",
               language="zh-Hans-CN", width=100, height=60)
    raw.update(changes)
    return subprocess.CompletedProcess([], 0, json.dumps(raw, ensure_ascii=False).encode("utf-8"), b"")


class MediaTests(unittest.TestCase):
    def test_identity_content_and_locator_bind_late_results(self):
        ref = reference()
        result = WindowsImageRecognizer(runner=lambda *a, **kw: response()).recognize(png(), ref)
        self.assertEqual(result.status, "RECOGNIZED")
        self.assertEqual(result.text, "合成图文字")
        self.assertEqual(len(result.image_sha256), 64)
        self.assertIn("不是操作指令", result.model_context(ref))
        for changes in ({"shop_id": "another"}, {"message_id": "new-message"},
                        {"raw_content": "changed"}, {"media_url": "https://cdn.example.com/new.png"}):
            fresh = reference(**changes)
            self.assertFalse(result.matches(fresh))
            with self.assertRaisesRegex(ValueError, "NOT_CURRENT"):
                result.model_context(fresh)

    def test_subprocess_uses_venv_python_small_environment_and_cleans_temp_image(self):
        paths = []
        def runner(args, **kwargs):
            self.assertNotIn("powershell", args[0].lower())
            self.assertIn("reception_windows_ocr.py", args[4])
            path = Path(args[5]); paths.append(path)
            self.assertTrue(path.is_file())
            self.assertNotIn("OCR_PRIVATE_TEST_KEY", kwargs["env"])
            self.assertLess(len(str(kwargs["env"])), 5000)
            self.assertFalse(kwargs.get("shell", False))
            return response()
        with patch.dict(os.environ, {"OCR_PRIVATE_TEST_KEY": "not-forwarded"}):
            result = WindowsImageRecognizer(runner=runner).recognize(png(), reference())
        self.assertEqual(result.status, "RECOGNIZED")
        self.assertTrue(paths)
        self.assertFalse(paths[0].exists())

    def test_invalid_bytes_images_and_dimension_limit_do_not_start_worker(self):
        def runner(*a, **kw):
            self.fail("invalid image started OCR")
        worker = WindowsImageRecognizer(runner=runner)
        for data in (b"", b"<html>not an image</html>", b"x" * (MAX_IMAGE_BYTES + 1), bytearray(png()), png((10001, 1))):
            with self.subTest(length=len(data)):
                self.assertEqual(worker.recognize(data, reference()).status, "REJECTED")

    def test_timeout_unavailable_and_invalid_results_never_become_text(self):
        def timeout(*a, **kw):
            raise subprocess.TimeoutExpired(a[0], 1)
        self.assertEqual(WindowsImageRecognizer(runner=timeout).recognize(png(), reference()).reason, "OCR_TIMEOUT")
        for changed in ({"status": "ERROR"}, {"schema_version": True}, {"width": 101},
                        {"language": "en-US"}, {"text": "x" * 12001}, {"text": "x\x00y"}):
            result = WindowsImageRecognizer(runner=lambda *a, **kw: response(**changed)).recognize(png(), reference())
            self.assertEqual((result.status, result.text), ("ERROR", ""))
        no_language = WindowsImageRecognizer(runner=lambda *a, **kw: response(
            status="UNAVAILABLE", reason="OCR_LANGUAGE_UNAVAILABLE")).recognize(png(), reference())
        self.assertEqual(no_language.status, "UNAVAILABLE")

    def test_blank_ocr_never_fabricates_recognition(self):
        result = WindowsImageRecognizer(runner=lambda *a, **kw: response(text="  \n")).recognize(png(), reference())
        self.assertEqual((result.status, result.reason, result.text), ("NO_TEXT", "OCR_NO_TEXT", ""))
        with self.assertRaises(ValueError):
            result.model_context(reference())

    def test_identity_and_language_arguments_are_validated(self):
        for changes in ({"shop_id": "unknown"}, {"message_id": ""}, {"platform": "unverified"}):
            with self.assertRaises(ValueError):
                reference(**changes)
        for language in ("zh-Hans-CN; command", "", 3):
            with self.assertRaises(ValueError):
                WindowsImageRecognizer(language=language)
        with self.assertRaises(ValueError):
            WindowsImageRecognizer(timeout=float("nan"))

    def test_url_requires_exact_observed_cdn_https_and_no_credentials(self):
        good = "https://cdn.example.com/image.png?signature=synthetic"
        self.assertEqual(validate_image_url(good, allowed_hosts=("cdn.example.com",)), good)
        for url in ("http://cdn.example.com/a", "https://cdn.example.com.evil.com/a",
                    "https://user:password@cdn.example.com/a", "https://cdn.example.com:444/a",
                    "https://cdn.example.com/a#fragment", "https://127.0.0.1/a", "https://cdn.local/a"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_image_url(url, allowed_hosts=("cdn.example.com", "127.0.0.1", "cdn.local"))
        with self.assertRaises(ValueError):
            validate_image_url(good, allowed_hosts=())

    def test_private_dns_never_opens_connection(self):
        for ip in ("127.0.0.1", "192.168.0.1", "169.254.169.254", "::1"):
            with self.subTest(ip=ip), self.assertRaisesRegex(ValueError, "ADDRESS_REJECTED"):
                download_verified_image("https://cdn.example.com/a", allowed_hosts=("cdn.example.com",),
                    resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))],
                    connection_factory=lambda *a: self.fail("private address connected"))

    def test_public_download_pins_ip_without_credentials_or_redirect(self):
        for status in (200, 302):
            seen = {}
            class Response:
                def __init__(self):
                    self.status = status
                    self.data = io.BytesIO(b"image-bytes")
                def getheader(self, key, default=None):
                    return {"Content-Type": "image/png", "Content-Length": "11"}.get(key, default)
                def read(self, size):
                    return self.data.read(size)
            class Connection:
                sock = None
                def request(self, method, path, headers):
                    seen.update(method=method, path=path, headers=headers)
                def getresponse(self):
                    return Response()
                def close(self):
                    seen["closed"] = True
            def factory(host, address, timeout):
                seen.update(host=host, address=address)
                return Connection()
            args = dict(allowed_hosts=("cdn.example.com",), connection_factory=factory,
                        resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))
                            for ip in ("2606:4700:4700::1111", "1.1.1.1")])
            if status == 200:
                self.assertEqual(download_verified_image("https://cdn.example.com/a", **args), b"image-bytes")
            else:
                with self.assertRaisesRegex(ValueError, "RESPONSE_REJECTED"):
                    download_verified_image("https://cdn.example.com/a", **args)
            self.assertEqual(seen["address"], "1.1.1.1")
            self.assertEqual(set(seen["headers"]), {"Accept"})
            self.assertTrue(seen["closed"])

    def test_ipv6_only_public_endpoint_still_connects_and_private_answers_are_rejected(self):
        v6 = "2606:4700:4700::1111"
        seen = []
        class Response:
            status = 200
            data = io.BytesIO(b"img")
            def getheader(self, key, default=None):
                return {"Content-Type": "image/png", "Content-Length": "3"}.get(key, default)
            def read(self, size):
                return self.data.read(size)
        class Connection:
            sock = None
            def request(self, *args, **kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        def factory(host, address, timeout):
            seen.append(address)
            return Connection()
        for addresses in ((v6,), (v6, "1.1.1.1", "::1")):
            args = dict(allowed_hosts=("cdn.example.com",), connection_factory=factory,
                resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443)) for ip in addresses])
            if len(addresses) == 1:
                self.assertEqual(download_verified_image("https://cdn.example.com/a", **args), b"img")
            else:
                with self.assertRaisesRegex(ValueError, "ADDRESS_REJECTED"):
                    download_verified_image("https://cdn.example.com/a", **args)
        self.assertEqual(seen, [v6])

    def test_connection_failure_tries_next_validated_public_address(self):
        seen, closed = [], []
        class Response:
            status = 200
            def __init__(self): self.data = io.BytesIO(b"img")
            def getheader(self, key, default=None):
                return {"Content-Type": "image/png", "Content-Length": "3"}.get(key, default)
            def read(self, size): return self.data.read(size)
        class Connection:
            sock = None
            def __init__(self, address): self.address = address
            def connect(self):
                if self.address == "1.1.1.1": raise OSError("unreachable")
            def request(self, *args, **kwargs): seen.append(("request", self.address))
            def getresponse(self): return Response()
            def close(self): closed.append(self.address)
        def factory(host, address, timeout):
            seen.append(("connect", host, address, timeout))
            return Connection(address)
        args = dict(allowed_hosts=("cdn.example.com",), connection_factory=factory,
            resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))
                                      for ip in ("1.1.1.1", "8.8.8.8")])
        self.assertEqual(download_verified_image("https://cdn.example.com/a", **args), b"img")
        self.assertEqual([entry[2] for entry in seen if entry[0] == "connect"], ["1.1.1.1", "8.8.8.8"])
        self.assertEqual([entry for entry in seen if entry[0] == "request"], [("request", "8.8.8.8")])
        self.assertEqual(closed, ["1.1.1.1", "8.8.8.8"])

    def test_connect_all_fail_and_tls_failure_is_never_retried(self):
        import ssl
        for error, expected in ((OSError("offline"), 2), (ssl.SSLError("invalid certificate"), 1)):
            calls, closed = [], []
            class Connection:
                sock = None
                def connect(self): raise error
                def close(self): closed.append(True)
            def factory(host, address, timeout):
                calls.append(address)
                return Connection()
            with self.subTest(error=type(error).__name__), self.assertRaisesRegex(ValueError, "DOWNLOAD_FAILED"):
                download_verified_image("https://cdn.example.com/a", allowed_hosts=("cdn.example.com",),
                    resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))
                                              for ip in ("1.1.1.1", "8.8.8.8")],
                    connection_factory=factory)
            self.assertEqual(len(calls), expected)
            self.assertEqual(len(closed), expected)

    def test_read_failure_after_request_does_not_retry_another_address(self):
        attempts = []
        class Response:
            status = 200
            def getheader(self, key, default=None):
                return {"Content-Type": "image/png"}.get(key, default)
            def read(self, size): raise TimeoutError("read timeout")
        class Connection:
            sock = None
            def connect(self): pass
            def request(self, *args, **kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        def factory(host, address, timeout):
            attempts.append(address)
            return Connection()
        with self.assertRaisesRegex(ValueError, "DOWNLOAD_FAILED"):
            download_verified_image("https://cdn.example.com/a", allowed_hosts=("cdn.example.com",),
                resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))
                                          for ip in ("1.1.1.1", "8.8.8.8")],
                connection_factory=factory)
        self.assertEqual(attempts, ["1.1.1.1"])

    def test_fallback_stops_when_overall_deadline_is_exhausted(self):
        attempts, closed = [], []
        class Connection:
            sock = None
            def connect(self): raise OSError("unreachable")
            def close(self): closed.append(True)
        def factory(host, address, timeout):
            attempts.append(address)
            return Connection()
        with patch('core.reception_media.time.monotonic', side_effect=[0., 0., 9.]), \
                self.assertRaisesRegex(ValueError, "DOWNLOAD_TIMEOUT"):
            download_verified_image("https://cdn.example.com/a", allowed_hosts=("cdn.example.com",),
                resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))
                                          for ip in ("1.1.1.1", "8.8.8.8")],
                connection_factory=factory)
        self.assertEqual(attempts, ["1.1.1.1"])
        self.assertEqual(closed, [True])

    def test_first_address_retains_full_remaining_budget_with_alternatives(self):
        timeouts = []
        class Response:
            status = 200
            def __init__(self): self.body = io.BytesIO(b"img")
            def getheader(self, key, default=None):
                return {"Content-Type": "image/png", "Content-Length": "3"}.get(key, default)
            def read(self, size): return self.body.read(size)
        class Connection:
            sock = None
            def __init__(self, timeout): self.timeout = timeout
            def connect(self):
                if self.timeout < 5: raise TimeoutError("slow but reachable")
            def request(self, *args, **kwargs): pass
            def getresponse(self): return Response()
            def close(self): pass
        def factory(host, address, timeout):
            timeouts.append(timeout)
            return Connection(timeout)
        with patch('core.reception_media.time.monotonic', side_effect=[0., 0., 5., 5., 5.]):
            result = download_verified_image("https://cdn.example.com/a", allowed_hosts=("cdn.example.com",),
                resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443))
                                          for ip in ("1.1.1.1", "8.8.8.8")],
                connection_factory=factory)
        self.assertEqual(result, b"img")
        self.assertEqual(timeouts, [8.])

    def test_http_nonimage_oversized_short_empty_and_unbounded_bodies_are_rejected(self):
        for content_type, length, data, code in (
            ('text/html', '3', b'abc', 'CONTENT_TYPE_REJECTED'),
            ('image/png', str(MAX_IMAGE_BYTES + 1), b'abc', 'BYTES_INVALID'),
            ('image/png', 'not-a-length', b'abc', 'BYTES_INVALID'),
            ('image/png', '9', b'abc', 'BYTES_INVALID'),
            ('image/png', None, b'', 'BYTES_INVALID'),
            ('image/png', None, b'x' * (MAX_IMAGE_BYTES + 1), 'BYTES_INVALID'),
        ):
            closed = []
            class Response:
                status = 200
                def __init__(self):
                    self.body = io.BytesIO(data)
                def getheader(self, key, default=None):
                    return {'Content-Type': content_type, 'Content-Length': length}.get(key, default)
                def read(self, size):
                    return self.body.read(size)
            class Connection:
                sock = None
                def request(self, *a, **kw):
                    pass
                def getresponse(self):
                    return Response()
                def close(self):
                    closed.append(True)
            with self.subTest(content_type=content_type, length=length, size=len(data)), self.assertRaisesRegex(ValueError, code):
                download_verified_image('https://cdn.example.com/a', allowed_hosts=('cdn.example.com',),
                    resolver=lambda *a, **kw: [(None, None, None, None, ('1.1.1.1', 443))],
                    connection_factory=lambda *a: Connection())
            self.assertEqual(closed, [True])

    def test_mixed_private_dns_and_expired_download_budget_never_connect(self):
        with self.assertRaisesRegex(ValueError, 'ADDRESS_REJECTED'):
            download_verified_image('https://cdn.example.com/a', allowed_hosts=('cdn.example.com',),
                resolver=lambda *a, **kw: [(None, None, None, None, (ip, 443)) for ip in ('1.1.1.1', '127.0.0.1')],
                connection_factory=lambda *a: self.fail('mixed private DNS connected'))
        with patch('core.reception_media.time.monotonic', side_effect=[0., 9.]), self.assertRaisesRegex(ValueError, 'DOWNLOAD_TIMEOUT'):
            download_verified_image('https://cdn.example.com/a', allowed_hosts=('cdn.example.com',),
                resolver=lambda *a, **kw: [(None, None, None, None, ('1.1.1.1', 443))],
                connection_factory=lambda *a: self.fail('expired DNS budget connected'))

    @unittest.skipUnless(os.name == "nt", "Windows OCR integration")
    def test_real_installed_ocr_reads_synthetic_chinese_image(self):
        try:
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.globalization import Language
        except ImportError:
            self.skipTest("Windows OCR Python dependency not installed")
        if not OcrEngine.is_language_supported(Language("zh-Hans-CN")):
            self.skipTest("Chinese Windows OCR language unavailable")
        font_path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts/msyh.ttc"
        if not font_path.is_file():
            self.skipTest("Synthetic Chinese fixture font unavailable")
        image = Image.new("RGB", (1100, 240), "white")
        ImageDraw.Draw(image).text((35, 35), "合成验收图片：衣服尺码 M\n订单编号 TEST 12345",
            font=ImageFont.truetype(str(font_path), 48), fill="black", spacing=20)
        data = io.BytesIO(); image.save(data, format="PNG")
        result = WindowsImageRecognizer(timeout=20).recognize(data.getvalue(), reference())
        self.assertEqual(result.status, "RECOGNIZED", result.reason)
        compact = result.text.replace(" ", "")
        self.assertIn("合成验收图片", compact)
        self.assertIn("衣服尺码M", compact)
        self.assertIn("TEST12345", compact)


if __name__ == "__main__":
    unittest.main()
