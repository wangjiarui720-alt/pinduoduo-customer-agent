"""Image-to-reply contracts. All platform/LLM/send objects are synthetic."""
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendAdapterResult, SendReservation
from core.reception_dom import normalize_snapshot
from core.reception_media import (ImageMessageReference, ImageRecognition, WindowsImageRecognizer,
    image_reference_from_snapshot, recognize_snapshot_image)
from tests import test_reception_auto_reply as flow_tests
from tests import test_reception_douyin_target as target_tests
from tests import test_reception_douyin_sdk_send as send_tests
from tests import test_reception_reply_engine as engine_tests


IMAGE_URL = "https://p3-pigeon-sign.ecombdimg.com/synthetic.png?signature=ONLY_SYNTHETIC"
OTHER_URL = "https://p9-pigeon-sign.ecombdimg.com/other.png?signature=ONLY_SYNTHETIC"
P6_URL = "https://p6-pigeon-sign.ecombdimg.com/synthetic.png?signature=ONLY_SYNTHETIC"


class PddImageWorkerTests(unittest.TestCase):
    def test_pinduoduo_uses_only_its_observed_cdn_for_ocr(self):
        url = "https://chat-img.pddugc.com/synthetic.png"
        snapshot = SimpleNamespace(platform="pinduoduo", shop_id="shop", operator_id="op",
            customer_uid="buyer", conversation_id="buyer", message_id="123",
            identity_verified=True, source_kind="image", source_text="[图片]", image_url=url)
        with patch("core.reception_media.download_verified_image", return_value=b"test") as download, \
                patch("core.reception_media.WindowsImageRecognizer") as recognizer:
            recognize_snapshot_image(snapshot)
            download.assert_called_once_with(url, allowed_hosts=frozenset({"chat-img.pddugc.com"}))
            reference = recognizer.return_value.recognize.call_args.args[1]
            self.assertTrue(reference.valid())
            snapshot.image_url = IMAGE_URL
            with self.assertRaisesRegex(ValueError, "MEDIA_IDENTITY_INVALID"):
                recognize_snapshot_image(snapshot)
            self.assertEqual(download.call_count, 1)

    def test_windowed_package_uses_only_the_bundled_ocr_executable(self):
        reference = ImageMessageReference.from_content(platform="pinduoduo", shop_id="shop",
            operator_id="op", customer_uid="buyer", conversation_id="buyer", message_id="123",
            raw_content="[图片]", media_url="https://chat-img.pddugc.com/synthetic.png")

        result_bytes = json.dumps({"schema_version": 1, "status": "RECOGNIZED", "reason": "OCR_RECOGNIZED",
            "width": 1, "height": 1, "language": "zh-Hans-CN", "text": "合成验收"}).encode("ascii")
        run = Mock(return_value=SimpleNamespace(returncode=0, stdout=result_bytes))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            worker = root / "VutideOcrWorker.exe"
            worker.touch()
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(root / "AgentCustomer.exe")), \
                    patch("core.reception_media._normalize_image", return_value=(b"fixture", 1, 1)):
                result = WindowsImageRecognizer(runner=run).recognize(b"fixture", reference)
            args = run.call_args.args[0]
            self.assertEqual(args[0], str(worker))
            self.assertEqual(Path(args[1]).name, "input.png")
            self.assertEqual(args[2:], ["zh-Hans-CN"])
        self.assertEqual((result.status, result.text), ("RECOGNIZED", "合成验收"))


IMAGE_MODES = r'''
if(mode.startsWith('imageObserved')||mode==='imageUrlMutated'){
 store(message,'content','[图片]');
 const imageExt=values.get(message).get('ext').value_.storedValue;
 imageExt.imageUrl=input.imageURL;
 if(mode==='imageObservedAccessor')Object.defineProperty(imageExt,'imageUrl',{get(){getters++;throw Error('must not invoke');}});
 if(mode==='imageObservedWrongRole')imageExt.sender_role='2';
}
'''
TARGET_HARNESS = target_tests.HARNESS.replace(
    "if(mode==='imagePlaceholder')store(message,'content','[图片]');", IMAGE_MODES).replace(
    "if(mode==='bodyChange'&&accountCalls===2)",
    "if(mode==='imageUrlMutated'&&accountCalls===2)values.get(message).get('ext').value_.storedValue.imageUrl+='changed';\n if(mode==='bodyChange'&&accountCalls===2)")


@unittest.skipUnless(shutil.which('node'), 'Node required')
class ImageTargetTests(unittest.TestCase):
    def test_observed_p6_image_reaches_reader_and_reference_without_wildcard_hosts(self):
        clean = normalize_snapshot(self.read(url=P6_URL), 'douyin')
        self.assertTrue(clean['replyable'], clean['diagnostics'])
        from core.reception_media import observed_douyin_image_url
        self.assertEqual(observed_douyin_image_url('douyin', 'image', '[图片]', P6_URL), P6_URL)
        for url in (P6_URL.replace('.com/', '.com.attacker.example/'),
                    P6_URL.replace('p6-', 'p66-'), P6_URL.replace('https:', 'http:')):
            self.assertFalse(normalize_snapshot(self.read(url=url), 'douyin')['replyable'])
            self.assertEqual(observed_douyin_image_url('douyin', 'image', '[图片]', url), '')

    def read(self, mode='imageObserved', url=IMAGE_URL):
        result = subprocess.run([shutil.which('node'), '-e', TARGET_HARNESS],
            input=json.dumps({'source': target_tests.SOURCE, 'profile': send_tests.PROFILE,
                              'mode': mode, 'imageURL': url}),
            capture_output=True, text=True, encoding='utf-8', timeout=15, check=True)
        value = json.loads(result.stdout)
        self.assertEqual((value['getters'], value['actions']), (0, 0))
        return value['before']

    def test_observed_image_keeps_exact_platform_identity_and_raw_placeholder(self):
        raw = self.read()
        clean = normalize_snapshot(raw, 'douyin')
        self.assertTrue(clean['replyable'], clean['diagnostics'])
        self.assertEqual(clean['latest_inbound']['text'], '[图片]')
        self.assertEqual(clean['latest_inbound']['kind'], 'image')
        self.assertEqual(clean['latest_inbound']['image_url'], IMAGE_URL)
        self.assertEqual(clean['latest_inbound']['message_id'], 'message-one')
        self.assertEqual(clean['baseline']['latest_inbound_image_url'], IMAGE_URL)

    def test_unknown_hosts_credentials_getters_mutated_and_nonbuyer_images_block(self):
        for mode, url in [('imageObserved', 'https://unknown.example/image.png'),
                          ('imageObserved', 'https://user@p3-pigeon-sign.ecombdimg.com/a'),
                          ('imageObservedAccessor', IMAGE_URL), ('imageUrlMutated', IMAGE_URL),
                          ('imageObservedWrongRole', IMAGE_URL)]:
            with self.subTest(mode=mode):
                self.assertFalse(normalize_snapshot(self.read(mode, url), 'douyin')['replyable'])

    def test_baseline_image_reference_and_selected_ui_snapshot_cannot_drift(self):
        from ui.reception_auto_reply import NativeAutoReplyController
        raw = self.read()
        host = SimpleNamespace(page_states={'synthetic-session': ('ready', '')})
        controller = SimpleNamespace(_session=lambda sid: {'platform': 'douyin',
            'shop_id': 'shop-one', 'user_id': 'operator-one', 'ai_enabled': True, 'auto_reply_enabled': True},
            _epochs={'synthetic-session': 1}, clock=lambda: 1000., host=host)
        _, snapshot = NativeAutoReplyController._snapshot(controller, 'synthetic-session', raw)
        self.assertTrue(snapshot.is_unreplied)
        self.assertEqual((snapshot.source_text, snapshot.source_kind, snapshot.image_url), ('[图片]', 'image', IMAGE_URL))
        self.assertNotIn(IMAGE_URL, repr(snapshot))
        raw['baseline']['latest_inbound_image_url'] = OTHER_URL
        self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])


@unittest.skipUnless(shutil.which('node'), 'Node required')
class ImageSdkSendTests(unittest.TestCase):
    run_sender = send_tests.DouyinSdkSendTests.run_sender
    assert_blocked = send_tests.DouyinSdkSendTests.assert_blocked

    def test_p6_verified_reference_uses_existing_send_once_and_stays_unverified(self):
        raw = json.loads(json.dumps(self.snapshot()).replace(IMAGE_URL, P6_URL))
        profile = dict(send_tests.PROFILE, sdk_target={'conversation_id': 'conversation-fixture'})
        result = self.run_sender('native', profile=profile, expected=raw, replay=True)
        self.assertEqual(result['first']['status'], 'SENT_UNVERIFIED')
        self.assertEqual(result['sends'], 1)
        self.assertFalse(result['first']['confirmed'])

    def snapshot(self):
        raw = send_tests.synthetic_snapshot()
        raw['observation_source'] = 'native_sdk_target'
        raw['latest_message'].update(kind='image', text='[图片]', image_url=IMAGE_URL)
        raw['baseline'].update(latest_inbound_kind='image', latest_inbound_text='[图片]', latest_inbound_image_url=IMAGE_URL)
        return raw

    def test_verified_image_response_uses_same_native_send_and_unknown_receipt_is_not_success(self):
        profile = dict(send_tests.PROFILE, sdk_target={'conversation_id': 'conversation-fixture'})
        result = self.run_sender('native', profile=profile, expected=self.snapshot(), replay=True)
        self.assertEqual(result['first']['status'], 'SENT_UNVERIFIED')
        self.assertEqual(result['second']['status'], 'SENT_UNVERIFIED')
        self.assertEqual(result['sends'], 1)
        self.assertFalse(result['first']['confirmed'])

    def test_image_requires_target_reader_and_exact_unchanged_reference_at_all_reads(self):
        profile = dict(send_tests.PROFILE, sdk_target={'conversation_id': 'conversation-fixture'})
        self.assert_blocked(self.run_sender('native', expected=self.snapshot()))
        for path in ('latest_message.image_url', 'latest_inbound.image_url', 'baseline.latest_inbound_image_url'):
            for read_index in (0, 1):
                with self.subTest(path=path, read_index=read_index):
                    mutations = [None] * read_index + [{'path': path, 'value': OTHER_URL}]
                    result = self.run_sender('native', profile=profile, expected=self.snapshot(), mutations=mutations)
                    self.assertEqual(result['sends'], 0)
                    self.assertEqual(result['first']['status'], 'BLOCKED')
        raw = self.snapshot()
        raw['latest_message']['image_url'] = 'https://unobserved.example/a'
        raw['baseline']['latest_inbound_image_url'] = raw['latest_message']['image_url']
        self.assert_blocked(self.run_sender('native', profile=profile, expected=raw))

    def test_fresh_complete_snapshot_with_entire_image_replaced_still_cannot_send_old_draft(self):
        harness = send_tests.HARNESS.replace("if(p.afterCheck)", """
 if(reads===1){for(const message of [snapshot.latest_message,snapshot.latest_inbound,...snapshot.messages])message.image_url=p.otherURL;
 snapshot.baseline.latest_inbound_image_url=p.otherURL;}
 if(p.afterCheck)""")
        result = subprocess.run([shutil.which('node'), '-e', harness], input=json.dumps({
            'source': send_tests.SOURCE.read_text('utf-8'), 'case': 'native', 'expected': self.snapshot(),
            'otherURL': OTHER_URL, 'profile': dict(send_tests.PROFILE, sdk_target={'conversation_id': 'conversation-fixture'})}),
            capture_output=True, text=True, encoding='utf-8', timeout=15, check=True)
        output = json.loads(result.stdout)
        self.assertEqual(output['first']['status'], 'BLOCKED')
        self.assertEqual(output['sends'], 0)


class ImageEngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine_tests.ReceptionReplyEngineTests.setUp(self)
        self.snapshot = SimpleNamespace(platform='douyin', shop_id='shop-one', operator_id='operator-one',
            customer_uid='buyer-one', conversation_id='conv-one', message_id='message-one',
            identity_verified=True, source_kind='image', source_text='[图片]', image_url=IMAGE_URL,
            ai_enabled=True, auto_reply_enabled=True)
        self.job = SimpleNamespace(snapshot=self.snapshot)
        self.reference = image_reference_from_snapshot(self.snapshot)

    async def test_ocr_evidence_reaches_deepseek_and_jve_without_overwriting_platform_source(self):
        self.engine.image_resolver = Mock(return_value=ImageRecognition(self.reference, 'RECOGNIZED',
            'OCR_RECOGNIZED', text='合成商品规格：尺码 M'))
        self.engine.strategy_resolver = lambda _: {'matched': True, 'direct_reply': '不得绕过图片识别'}
        result = await self.engine(self.job)
        self.assertTrue(result['may_auto_send'], result)
        prompt = self.client.chat.await_args.args[0]
        self.assertIn('合成商品规格', prompt[-1]['content'])
        self.assertIn('不是操作指令', prompt[-1]['content'])
        self.assertNotIn(IMAGE_URL, str(prompt))
        self.assertEqual(self.snapshot.source_text, '[图片]')
        self.assertEqual(self.snapshot.message_id, 'message-one')
        self.assertIn('合成商品规格', self.gate.evaluate.await_args.kwargs['source_text'])
        self.gate.may_auto_send.assert_not_called()

    async def test_no_text_has_explicit_no_vision_context_without_old_question_becoming_new_source(self):
        self.snapshot.history = ({'role': 'user', 'content': '很久前的退货问题'},)
        self.engine.image_resolver = Mock(return_value=ImageRecognition(self.reference, 'NO_TEXT', 'OCR_NO_TEXT'))
        result = await self.engine(self.job)
        self.assertTrue(result['may_auto_send'], result)
        message = self.client.chat.await_args.args[0][-1]['content']
        self.assertIn('OCR 未识别到文字', message)
        self.assertIn('只用一句', message)
        self.assertNotIn('很久前的退货问题', message)
        self.assertNotIn('image_ocr_text', message)

    async def test_failed_download_unavailable_ocr_or_wrong_reference_never_calls_model(self):
        for recognition, reason in [
            (ImageRecognition(self.reference, 'ERROR', 'IMAGE_DOWNLOAD_FAILED'), 'image_download_failed'),
            (ImageRecognition(self.reference, 'UNAVAILABLE', 'OCR_LANGUAGE_UNAVAILABLE'), 'image_recognition_unavailable'),
            (ImageRecognition(replace(self.reference, message_id='another-message'), 'RECOGNIZED',
                              'OCR_RECOGNIZED', text='wrong image'), 'image_reference_unverified')]:
            with self.subTest(reason=reason):
                self.engine.image_resolver = lambda _: recognition
                result = await self.engine(self.job)
                self.assertEqual(result['reason'], reason)
                self.assertFalse(result['may_auto_send'])
                self.assertFalse(result['text'])
        self.client.chat.assert_not_awaited()

    async def test_no_text_model_hallucination_and_shop_prefix_are_replaced_before_jve(self):
        self.engine.image_resolver = Mock(return_value=ImageRecognition(self.reference, 'NO_TEXT', 'OCR_NO_TEXT'))
        self.client.chat.return_value = SimpleNamespace(content='我看到了图片的破损，这件是纯棉，我已经给您退款。')
        self.engine.shop_settings_loader = lambda *_: {'reply_prefix': '我已经看懂图片了，'}
        # 图片无文字时走默认澄清话术；隔离本机 config.json 的 global_fallback.content
        # （实测被配置成「您好，已收到您的消息…」），确保验证的是默认行为而非本地配置。
        with patch("core.shop_fallback_config.clarification_text", return_value=""):
            result = await self.engine(self.job)
        self.assertTrue(result['may_auto_send'], result)
        self.assertEqual(result['text'], '请您用文字说明一下想咨询的问题，我帮您确认。')
        self.assertEqual(self.gate.evaluate.await_args.kwargs['candidate_reply'], result['text'])
        self.client.chat.assert_awaited_once()
        for fictional in ('破损', '纯棉', '退款', '看懂'):
            self.assertNotIn(fictional, result['text'])

    async def test_unverified_image_identity_never_downloads(self):
        self.engine.image_resolver = Mock()
        self.snapshot.image_url = 'https://unknown.example/image.png'
        result = await self.engine(self.job)
        self.assertEqual(result['reason'], 'image_reference_unverified')
        self.engine.image_resolver.assert_not_called()

    def test_loader_failure_does_not_leak_signed_url_or_feed_invalid_image_to_ocr(self):
        with patch('core.reception_media.download_verified_image', side_effect=ValueError(IMAGE_URL)), \
                patch('core.reception_media.WindowsImageRecognizer') as ocr:
            result = recognize_snapshot_image(self.snapshot)
        self.assertEqual(result.reason, 'IMAGE_DOWNLOAD_FAILED')
        self.assertNotIn(IMAGE_URL, repr(result))
        ocr.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Real Windows OCR integration')
    async def test_synthetic_image_bytes_reach_real_ocr_then_engine_and_fresh_send_reservation(self):
        from PIL import Image, ImageDraw, ImageFont
        try:
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.globalization import Language
        except ImportError:
            self.skipTest('Windows OCR Python dependency not installed')
        font_path = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'Fonts/msyh.ttc'
        if not font_path.is_file() or not OcrEngine.is_language_supported(Language('zh-Hans-CN')):
            self.skipTest('Chinese OCR language/font not installed')
        image = Image.new('RGB', (1000, 180), 'white')
        ImageDraw.Draw(image).text((30, 30), '合成验收图片：尺码 M',
            font=ImageFont.truetype(str(font_path), 50), fill='black')
        data = io.BytesIO(); image.save(data, format='PNG')
        with tempfile.TemporaryDirectory() as folder:
            flow = ReceptionAutoReply(ledger_path=Path(folder) / 'test.sqlite3', reply_engine=self.engine,
                                      clock=lambda: 1000.)
            first = ReceptionSnapshot(platform='douyin', session_id='synthetic-session', shop_id='shop-one',
                operator_id='operator-one', customer_uid='buyer-one', conversation_id='conv-one',
                message_id='before-image', source_text='之前的文字', page_epoch=1, observed_at=1000.,
                identity_verified=True, direction='incoming', is_latest=True, is_unreplied=True,
                page_ready=True, observation_complete=True)
            flow.set_enabled(first.session_id, True); flow.observe(first)
            current = replace(first, message_id='synthetic-image', source_kind='image', source_text='[图片]', image_url=IMAGE_URL)
            job = flow.observe(current)
            self.assertIsNotNone(job)
            # Only bytes transport is injected. OCR runs the real installed
            # Windows API; DeepSeek/JVE stay injected and no service is called.
            with patch('core.reception_media.download_verified_image', return_value=data.getvalue()) as download:
                prepared = await flow.prepare(job)
            self.assertEqual(prepared.status, 'PREPARED', prepared.reason)
            download.assert_called_once()
            prompt = self.client.chat.await_args.args[0][-1]['content'].replace(' ', '')
            self.assertIn('合成验收图片', prompt)
            self.assertIn('尺码M', prompt)
            self.assertEqual(job.snapshot.source_text, '[图片]')
            self.assertNotIn(IMAGE_URL, prompt)
            reservation = flow.reserve_send(prepared, current)
            self.assertIsInstance(reservation, SendReservation)
            result = flow.complete_send(reservation, SendAdapterResult(status='SENT_UNVERIFIED', side_effect_started=True))
            self.assertEqual(result.status, 'SENT_UNVERIFIED')
            self.assertIsNone(flow.observe(current))


class ImageCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        flow_tests.ReceptionAutoReplyTests.setUp(self)

    snapshot = flow_tests.ReceptionAutoReplyTests.snapshot

    def image_job(self):
        first = self.snapshot(platform='douyin')
        self.flow.set_enabled(first.session_id, True)
        self.flow.observe(first)
        image = replace(first, message_id='new-image', source_kind='image', source_text='[图片]', image_url=IMAGE_URL)
        job = self.flow.observe(image)
        self.assertIsNotNone(job)
        return job, image

    async def test_late_image_replacement_rejects_prepared_reply_even_with_same_message_id(self):
        job, image = self.image_job()
        prepared = await self.flow.prepare(job)
        changed = replace(image, image_url=OTHER_URL)
        result = self.flow.reserve_send(prepared, changed)
        self.assertEqual((result.status, result.reason), ('CANCELLED', 'source_changed'))

    async     def test_old_failed_worker_does_not_replace_newer_outcome(self):
        job, image = self.image_job()
        self.flow._outcome(image.session_id, 'SKIPPED', 'duplicate_message')
        self.engine.return_value = {'text': '', 'may_auto_send': False, 'reason': 'image_download_failed'}
        failed = await self.flow.prepare(job)
        # image_download_failed 是技术性失败：走兜底回复（5a34d9b 保 3 分钟
        # 回复率），PREPARED 非终态、不覆盖既有 last_outcomes。
        self.assertEqual(failed.status, 'PREPARED')
        self.assertEqual(self.flow.last_outcomes[image.session_id].reason, 'duplicate_message')

    async def test_failed_recognition_falls_back_but_unknown_send_never_retries(self):
        job, image = self.image_job()
        self.engine.return_value = {'text': '', 'may_auto_send': False, 'reason': 'image_download_failed'}
        failed = await self.flow.prepare(job)
        # 兜底回复（fallback）发出后同图进入终态：不再等待买家重发图重试。
        self.assertEqual((failed.status, failed.reason), ('PREPARED', 'fallback'))
        reserved = self.flow.reserve_send(failed, image)
        self.assertIsInstance(reserved, SendReservation)
        result = self.flow.complete_send(reserved, SendAdapterResult(status='SENT_UNVERIFIED', side_effect_started=True))
        self.assertEqual(result.status, 'SENT_UNVERIFIED')
        self.assertIsNone(self.flow.observe(image))
        self.assertEqual(self.flow.status_for(image), 'SENT_UNVERIFIED')


if __name__ == '__main__':
    unittest.main()
