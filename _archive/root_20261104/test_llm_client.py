"""LLM 请求策略的离线回归测试。"""

import types
import unittest

from Agent.CustomerAgent.custom.llm_client import LLMClient


class LLMThinkingPolicyTests(unittest.TestCase):
    def test_deepseek_disables_thinking_explicitly(self):
        self.assertEqual(
            LLMClient._thinking_disabled_extra_body_for(
                "https://api.deepseek.com/v1", "deepseek-chat"
            ),
            {"thinking": {"type": "disabled"}},
        )

    def test_deepseek_model_name_is_enough_for_custom_endpoint(self):
        self.assertEqual(
            LLMClient._thinking_disabled_extra_body_for(
                "https://llm-gateway.internal/v1", "deepseek-chat"
            ),
            {"thinking": {"type": "disabled"}},
        )

    def test_local_template_compatibility_is_preserved(self):
        self.assertEqual(
            LLMClient._thinking_disabled_extra_body_for(
                "http://127.0.0.1:8000/v1", "qwen2.5"
            ),
            {"chat_template_kwargs": {"enable_thinking": False}},
        )

    def test_unknown_provider_receives_no_vendor_extension(self):
        self.assertIsNone(
            LLMClient._thinking_disabled_extra_body_for(
                "https://api.example.invalid/v1", "example-chat"
            )
        )


class LLMRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_deepseek_thinking_returns_final_content_only(self):
        client = LLMClient(api_key="test-key", api_base="https://api.deepseek.com/v1",
                           model_name="deepseek-flash", temperature=.3, max_tokens=2048,
                           thinking_mode="enabled", reasoning_effort="low")
        client._client = object()
        captured = {}

        async def fake_create(_client, payload, model_name, timeout_seconds):
            captured.update(payload)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(
                content="这款是短袖。", tool_calls=None, reasoning_content="private-internal-reasoning"))], usage=None)

        client._create_completion = fake_create
        response = await client.chat([{"role": "user", "content": "这款是长袖吗"}], tools=[], tool_choice="none")
        self.assertEqual(captured["extra_body"], {"thinking": {"type": "enabled"}})
        self.assertEqual(captured["reasoning_effort"], "low")
        self.assertEqual(captured["max_tokens"], 2048)
        self.assertNotIn("tools", captured)
        self.assertEqual(response.content, "这款是短袖。")
        self.assertNotIn("private-internal", response.content)

    async def test_deepseek_chat_payload_disables_thinking(self):
        client = LLMClient(
            api_key="test-key",
            api_base="https://api.deepseek.com/v1",
            model_name="deepseek-chat",
            temperature=0.3,
            max_tokens=60,
        )
        client._client = object()
        captured = {}

        async def fake_create(_client, payload, model_name, timeout_seconds):
            captured.update(payload)
            message = types.SimpleNamespace(
                content="已收到",
                tool_calls=None,
                reasoning_content=None,
            )
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=message)],
                usage=None,
            )

        client._create_completion = fake_create
        response = await client.chat([{"role": "user", "content": "你好"}])

        self.assertEqual(response.content, "已收到")
        self.assertEqual(captured["extra_body"], {"thinking": {"type": "disabled"}})

    async def test_fallback_does_not_receive_primary_provider_extension(self):
        client = LLMClient(
            api_key="test-key",
            api_base="https://api.deepseek.com/v1",
            model_name="deepseek-chat",
            temperature=0.3,
            max_tokens=60,
            fallback_api_key="fallback-key",
            fallback_api_base="https://api.example.invalid/v1",
            fallback_model_name="example-chat",
            fallback_enabled=True,
            thinking_mode="enabled",
            reasoning_effort="low",
        )
        client._client = object()
        client._fallback_client = object()
        calls = []

        async def fake_create(_client, payload, model_name, timeout_seconds):
            calls.append((model_name, dict(payload)))
            if model_name == "deepseek-chat":
                raise RuntimeError("primary unavailable")
            message = types.SimpleNamespace(
                content="兜底回复",
                tool_calls=None,
                reasoning_content=None,
            )
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=message)],
                usage=None,
            )

        client._create_completion = fake_create
        response = await client.chat([{"role": "user", "content": "你好"}])

        self.assertEqual(response.content, "兜底回复")
        self.assertEqual(len(calls), 2)
        self.assertNotIn("extra_body", calls[1][1])
        self.assertNotIn("reasoning_effort", calls[1][1])


if __name__ == "__main__":
    unittest.main()
