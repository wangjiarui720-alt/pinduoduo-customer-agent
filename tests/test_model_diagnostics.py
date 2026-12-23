import json
import unittest
from unittest.mock import patch

import httpx

from ui.model_diagnostics import check_model_generation


class ModelGenerationTests(unittest.TestCase):
    def check_with_transport(self, respond, *, expected_requests=1, **config):
        requests = []
        clients = []

        async def send(request):
            requests.append(request)
            return await respond(request)

        class TestClient(httpx.AsyncClient):
            def __init__(self, **options):
                super().__init__(transport=httpx.MockTransport(send), trust_env=False, **options)
                clients.append(self)

        draft = {"api_base": "https://model.example.invalid/v1", "api_key": "FAKE_KEY",
                 "model_name": "deepseek-chat", "timeout_seconds": 12.5}
        with patch("httpx.AsyncClient", TestClient):
            status = check_model_generation(**{**draft, **config})
        self.assertEqual(len(requests), expected_requests)
        self.assertTrue(clients[0].is_closed)
        self.assertNotIn("FAKE_KEY", status)
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", status)
        return status, requests[0] if requests else None

    def test_generates_a_fixed_sample_with_the_requested_endpoint_and_model(self):
        async def respond(_):
            return httpx.Response(200, json={"choices": [{"message": {"content": "PRIVATE_PROVIDER_DETAIL"}}]})

        status, request = self.check_with_transport(respond)
        self.assertRegex(status, r"^已生成样例（\d+ 毫秒）。$")
        self.assertEqual(str(request.url), "https://model.example.invalid/v1/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer FAKE_KEY")
        self.assertEqual(request.extensions["timeout"]["read"], 12.5)
        self.assertEqual(json.loads(request.content), {
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": "请只回复 OK。"}],
            "max_tokens": 64,
            "thinking": {"type": "disabled"},
        })

    def test_http_failures_neither_retry_nor_show_provider_text(self):
        cases = {302: "重定向", 400: "拒绝", 401: "验证", 402: "计费", 403: "无权",
                 404: "未找到", 429: "限流", 503: "模型服务暂时异常"}
        for code, expected in cases.items():
            with self.subTest(code=code):
                async def respond(_):
                    return httpx.Response(code, headers={"Location": "https://redirect.example.invalid/v1"},
                                          json={"error": {"message": "PRIVATE_PROVIDER_DETAIL"}})

                status, _ = self.check_with_transport(respond)
                self.assertIn(expected, status)
                self.assertIn(f"HTTP {code}", status)
                self.assertNotIn("PRIVATE_PROVIDER_DETAIL", status)
                if code == 402:
                    self.assertIn("模型服务商账户", status)
                    self.assertIn("用当前模型重新测试", status)

    def test_reasoning_and_whitespace_alone_do_not_count_as_generated_text(self):
        for content in (None, " \n"):
            with self.subTest(content=content):
                async def respond(_):
                    return httpx.Response(200, json={"choices": [{"message": {
                        "reasoning_content": "PRIVATE_PROVIDER_DETAIL", "content": content,
                    }}]})

                status, _ = self.check_with_transport(respond)
                self.assertIn("未返回可用文字", status)

    def test_incomplete_sample_reports_the_provider_finish_reason(self):
        for reason, expected in (("content_filter", "被模型服务过滤"), ("length", "达到输出上限")):
            with self.subTest(reason=reason):
                async def respond(_):
                    return httpx.Response(200, json={"choices": [{
                        "finish_reason": reason,
                        "message": {"content": "PRIVATE_PROVIDER_DETAIL"},
                    }]})

                status, _ = self.check_with_transport(respond)
                self.assertIn(expected, status)
                self.assertNotIn("已生成样例", status)

    def test_timeout_and_connection_errors_are_distinct(self):
        async def slow_reply(request):
            raise httpx.ReadTimeout("PRIVATE_PROVIDER_DETAIL", request=request)

        status, _ = self.check_with_transport(slow_reply)
        self.assertIn("超时", status)

        async def unavailable(request):
            raise httpx.ConnectError("PRIVATE_PROVIDER_DETAIL", request=request)

        status, _ = self.check_with_transport(unavailable)
        self.assertIn("无法连接", status)

    def test_form_timeout_is_the_total_request_deadline(self):
        async def expired(request, *, timeout):
            request.close()
            self.assertEqual(timeout, 7.5)
            raise TimeoutError

        async def unexpected(_):
            self.fail("The expired request should never reach the transport")

        with patch("asyncio.wait_for", new=expired):
            status, _ = self.check_with_transport(unexpected, expected_requests=0, timeout_seconds=7.5)
        self.assertIn("超时", status)

    def test_incomplete_form_or_invalid_address_does_not_open_a_client(self):
        with patch("httpx.AsyncClient", side_effect=AssertionError("Unexpected request")):
            self.assertIn("API Key和模型名称", check_model_generation(
                api_base="", api_key="", model_name="", timeout_seconds=20,
            ))
            for address in ("file:///v1", "https://model.example.invalid:bad/v1",
                            "https://model.example.invalid:65536/v1", "https://model.example.invalid:0/v1"):
                with self.subTest(address=address):
                    self.assertIn("有效的 HTTP 或 HTTPS", check_model_generation(
                        api_base=address, api_key="FAKE_KEY", model_name="sample", timeout_seconds=20,
                    ))


if __name__ == "__main__":
    unittest.main()
