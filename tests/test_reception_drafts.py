"""Embedded reception assistance tests; all model boundaries are mocked."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from core import reception_drafts


class ReceptionDraftTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.llm = AsyncMock(return_value="您好，我先帮您核实。")
        self.gate = Mock()
        self.gate.evaluate = AsyncMock(return_value=SimpleNamespace(
            available=True, summary="intent=shipping auto=0.90",
        ))
        for target, replacement in (
            ("core.reception_drafts.ReplyWorkflow._generate_with_existing_llm", self.llm),
            ("core.reception_drafts.JevGate", Mock(return_value=self.gate)),
            ("core.reception_drafts.JevClient", Mock(return_value=SimpleNamespace(enabled=True))),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_platform_label_and_operator_text_forwarded(self):
        result = await reception_drafts.generate_reception_draft(
            "  什么时候发货？\n人工补充：页面未显示承诺时间。  ", " 抖音飞鸽 ", " 店铺 A ",
        )
        source = "什么时候发货？\n人工补充：页面未显示承诺时间。"
        self.llm.assert_awaited_once_with(source, None, {"platform_label": "抖音飞鸽"})
        self.gate.evaluate.assert_awaited_once_with(
            source_text=source, candidate_reply=result["text"], shop_name="店铺 A",
        )
        self.assertEqual(set(result), {"text", "jev_summary", "jev_available"})
        self.assertTrue(result["jev_available"])
        self.assertIn("人工核对", result["jev_summary"])
        self.gate.may_auto_send.assert_not_called()
        reception_drafts.JevClient.assert_called_once_with(enabled=True)
        reception_drafts.JevGate.assert_called_once_with(client=reception_drafts.JevClient.return_value)

    async def test_sanitizes_candidate_before_judgement(self):
        self.llm.return_value = " 原始模型回复 "
        with patch("core.reception_drafts.sanitize_final_reply", return_value="已清理回复") as clean:
            result = await reception_drafts.generate_reception_draft("您好", "拼多多")
        clean.assert_called_once_with("原始模型回复")
        self.assertEqual(result["text"], "已清理回复")
        self.assertEqual(self.gate.evaluate.await_args.kwargs["candidate_reply"], "已清理回复")

    async def test_disabled_jev_returns_draft_without_fabricated_approval(self):
        self.gate.evaluate.return_value = SimpleNamespace(available=False, error="disabled")
        result = await reception_drafts.generate_reception_draft("请问有货吗", "淘宝千牛")
        self.assertEqual(result["text"], "您好，我先帮您核实。")
        self.assertFalse(result["jev_available"])
        self.assertIn("未经该判断", result["jev_summary"])

    async def test_jev_evaluation_failure_preserves_draft_and_hides_exception(self):
        self.gate.evaluate.side_effect = RuntimeError("secret-key-and-customer-data")
        result = await reception_drafts.generate_reception_draft("订单在哪里", "京东咚咚")
        self.assertFalse(result["jev_available"])
        self.assertIn("判断失败", result["jev_summary"])
        self.assertNotIn("secret-key", result["jev_summary"])
        self.assertTrue(result["text"])

    async def test_jev_constructor_failure_is_unavailable(self):
        with patch("core.reception_drafts.JevGate", side_effect=RuntimeError("bad-config")):
            result = await reception_drafts.generate_reception_draft("你好", "其他平台")
        self.assertFalse(result["jev_available"])
        self.assertNotIn("bad-config", result["jev_summary"])

    async def test_empty_source_rejected_before_models(self):
        for value in ("", " \n "):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "source_text_required"):
                await reception_drafts.generate_reception_draft(value, "拼多多")
        self.llm.assert_not_awaited()
        self.gate.evaluate.assert_not_awaited()

    async def test_overlong_source_rejected_before_models(self):
        text = "文" * (reception_drafts.MAX_RECEPTION_SOURCE_CHARS + 1)
        with self.assertRaisesRegex(ValueError, "source_text_too_long"):
            await reception_drafts.generate_reception_draft(text, "拼多多")
        self.llm.assert_not_awaited()

    async def test_source_at_limit_is_preserved(self):
        source = "文" * reception_drafts.MAX_RECEPTION_SOURCE_CHARS
        await reception_drafts.generate_reception_draft(source, "拼多多")
        self.assertEqual(self.llm.await_args.args[0], source)

    async def test_platform_and_shop_labels_are_bounded(self):
        invalid_inputs = (
            ("", "", "platform_label_required"),
            ("平" * 81, "", "platform_label_too_long"),
            ("拼多多", "店" * 201, "shop_name_too_long"),
        )
        for platform, shop, reason in invalid_inputs:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                await reception_drafts.generate_reception_draft("你好", platform, shop)
        self.llm.assert_not_awaited()

    async def test_empty_ai_candidate_fails_without_jev(self):
        for candidate in (None, " \n"):
            self.llm.return_value = candidate
            with self.subTest(candidate=candidate), self.assertRaisesRegex(RuntimeError, "empty_ai_draft"):
                await reception_drafts.generate_reception_draft("你好", "拼多多")
        self.gate.evaluate.assert_not_awaited()

    async def test_model_failure_propagates_without_fallback_or_jev(self):
        self.llm.side_effect = RuntimeError("model_unavailable")
        with self.assertRaisesRegex(RuntimeError, "model_unavailable"):
            await reception_drafts.generate_reception_draft("你好", "拼多多")
        self.gate.evaluate.assert_not_awaited()

    async def test_no_sender_registry_or_database_observation_path(self):
        forbidden = {
            name: Mock(side_effect=AssertionError(f"forbidden side effect: {name}"))
            for name in ("__init__", "_observe", "_record_result", "_record_chat",
                         "_default_sender_factory", "confirm_and_send")
        }
        forbidden["generate_draft"] = AsyncMock(side_effect=AssertionError("draft registry forbidden"))
        with patch.multiple(reception_drafts.ReplyWorkflow, **forbidden):
            result = await reception_drafts.generate_reception_draft("你好", "其他平台")
        self.assertTrue(result["text"])
        for method in forbidden.values():
            method.assert_not_called()


if __name__ == "__main__":
    unittest.main()
