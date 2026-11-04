"""JevClient 决策客户端测试（MockTransport，不发起真实网络请求）。"""
import asyncio
import json
import os
import unittest
from unittest import mock

import httpx

from Agent.CustomerAgent.custom.jev_client import (
    JevClient,
    JevNotConfiguredError,
    JevResponseError,
)

ENV_PATCH = {
    "PDD_JEV_ENABLED": "1",
    "TYPESAFE_API_KEY": "sk-test-jev-key",
}


class JevClientGateTests(unittest.TestCase):
    def test_explicit_enable_works_without_changing_legacy_environment_gate(self):
        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": "test-native-key"}, clear=True):
            legacy = JevClient()
            native = JevClient(enabled=True)
            self.assertNotIn("PDD_JEV_ENABLED", os.environ)
        self.assertFalse(legacy.enabled)
        self.assertTrue(native.enabled)
        self.assertEqual(native.api_key, "test-native-key")

    def test_explicit_disable_overrides_enabled_environment(self):
        with mock.patch.dict(os.environ, ENV_PATCH, clear=True):
            client = JevClient(enabled=False)
            inherited = JevClient(enabled=None)
        self.assertFalse(client.enabled)
        self.assertTrue(inherited.enabled)

    def test_explicit_enabled_requires_boolean_or_none(self):
        for value in (0, 1, "1", "true", [], {}):
            with self.subTest(value=value), self.assertRaises(TypeError):
                JevClient(enabled=value)

    def test_explicit_enabled_still_requires_a_key_before_transport(self):
        transport = MockTransportThatMustNotRun()
        with mock.patch.dict(os.environ, {}, clear=True):
            client = JevClient(enabled=True, transport=transport)
        self.assertTrue(client.enabled)
        with self.assertRaises(JevNotConfiguredError):
            asyncio.get_event_loop().run_until_complete(
                client.decide("state", {"q": {"type": "noul", "instructions": "x"}})
            )

    def test_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            client = JevClient()
        self.assertFalse(client.enabled)
        with self.assertRaises(JevNotConfiguredError):
            asyncio.get_event_loop().run_until_complete(
                client.decide("state", {"q": {"type": "noul", "instructions": "x"}})
            )

    def test_enabled_but_no_key(self):
        with mock.patch.dict(os.environ, {"PDD_JEV_ENABLED": "1"}, clear=True):
            client = JevClient()
        self.assertTrue(client.enabled)
        self.assertEqual(client.api_key, "")
        with self.assertRaises(JevNotConfiguredError):
            asyncio.get_event_loop().run_until_complete(
                client.decide("state", {"q": {"type": "noul", "instructions": "x"}})
            )

    def test_key_read_from_env(self):
        with mock.patch.dict(os.environ, ENV_PATCH, clear=True):
            client = JevClient()
        self.assertEqual(client.api_key, "sk-test-jev-key")
        self.assertTrue(client.enabled)

    def test_provider_specific_key_is_not_sent_to_wrong_endpoint(self):
        with mock.patch.dict(
            os.environ,
            {"PDD_JEV_ENABLED": "1", "OPENROUTER_API_KEY": "sk-openrouter"},
            clear=True,
        ):
            client = JevClient()
        self.assertEqual(client.api_base, "https://api.typesafe.ai")
        self.assertEqual(client.api_key, "")

        with mock.patch.dict(
            os.environ,
            {"PDD_JEV_ENABLED": "1", "OPENROUTER_API_KEY": "sk-openrouter"},
            clear=True,
        ):
            client = JevClient(api_base="https://openrouter.ai/api")
        self.assertEqual(client.api_key, "sk-openrouter")


class MockTransportThatMustNotRun(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request):
        raise AssertionError("missing key must not make a request")


def _build_client(handler):
    transport = httpx.MockTransport(handler)
    return JevClient(transport=transport)


class JevClientRequestTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV_PATCH, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_builds_expected_request(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["auth"] = request.headers.get("Authorization")
            captured["ctype"] = request.headers.get("Content-Type")
            captured["body"] = json.loads(request.read())
            return httpx.Response(200, json={
                "model": "jev-1.13.0",
                "answers": {"q1": {"type": "noul", "noul": 0.96}},
                "usage": {"input_tokens": 120, "output_tokens": 0},
            })

        state = {"message": "能拍下就有货吗？"}
        questions = {"q1": {"type": "noul", "instructions": "是否询问有货？"}}
        answers = asyncio.get_event_loop().run_until_complete(
            _build_client(handler).decide(state, questions)
        )

        self.assertEqual(captured["url"], "https://api.typesafe.ai/v1/systemone")
        self.assertEqual(captured["auth"], "Bearer sk-test-jev-key")
        self.assertEqual(captured["ctype"], "application/json")
        self.assertEqual(captured["body"]["state"], state)
        self.assertEqual(captured["body"]["model"], "jev-latest")
        self.assertEqual(captured["body"]["questions"], questions)
        self.assertIn("q1", answers)
        self.assertAlmostEqual(answers["q1"].noul, 0.96)

    def test_switches_to_openrouter_base(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={
                "model": "jev-1.13.0",
                "answers": {"q": {"type": "noul", "noul": 0.5}},
            })

        transport = httpx.MockTransport(handler)
        client = JevClient(
            api_key="sk-or-123",
            api_base="https://openrouter.ai/api",
            transport=transport,
        )
        asyncio.get_event_loop().run_until_complete(
            client.decide("s", {"q": {"type": "noul", "instructions": "x"}})
        )
        self.assertEqual(seen["url"], "https://openrouter.ai/api/v1/systemone")


class JevClientParseTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV_PATCH, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def _decide(self, answers_json, status=200):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(status, json=answers_json))
        return asyncio.get_event_loop().run_until_complete(
            JevClient(transport=transport).decide(
                {"message": "hi"}, {"q": {"type": "noul", "instructions": "x"}}
            )
        )

    def test_parses_noul(self):
        answers = self._decide({
            "model": "jev-1.13.0",
            "answers": {"q": {"type": "noul", "noul": 0.96}},
            "usage": {"input_tokens": 10, "output_tokens": 0},
        })
        self.assertIn("q", answers)
        self.assertEqual(answers["q"].kind, "noul")
        self.assertAlmostEqual(answers["q"].noul, 0.96)
        self.assertTrue(answers["q"].is_yes)

    def test_parses_choice(self):
        answers = self._decide({
            "model": "jev-1.13.0",
            "answers": {
                "q": {
                    "type": "choice",
                    "choice": "billing",
                    "probabilities": {"billing": 0.91, "technical": 0.05, "account": 0.04},
                    "confidence": 0.88,
                }
            },
            "usage": {"input_tokens": 10, "output_tokens": 0},
        })
        self.assertEqual(answers["q"].kind, "choice")
        self.assertEqual(answers["q"].choice, "billing")
        self.assertAlmostEqual(answers["q"].probabilities["billing"], 0.91)
        self.assertAlmostEqual(answers["q"].confidence, 0.88)

    def test_parses_score(self):
        answers = self._decide({
            "model": "jev-1.13.0",
            "answers": {
                "q": {
                    "type": "score",
                    "score": 1.2,
                    "legend": ["Calm", "Frustrated", "Very angry"],
                    "probabilities": [0.1, 0.7, 0.2],
                    "confidence": 0.71,
                }
            },
            "usage": {"input_tokens": 10, "output_tokens": 0},
        })
        self.assertEqual(answers["q"].kind, "score")
        self.assertAlmostEqual(answers["q"].score, 1.2)
        self.assertEqual(answers["q"].legend, ["Calm", "Frustrated", "Very angry"])
        self.assertAlmostEqual(answers["q"].level_probabilities[1], 0.7)
        self.assertAlmostEqual(answers["q"].confidence, 0.71)

    def test_http_error_raises(self):
        with self.assertRaises(httpx.HTTPStatusError):
            self._decide({"error": "boom"}, status=401)

    def test_missing_answers_raises(self):
        with self.assertRaises(JevResponseError):
            self._decide({"model": "jev-1.13.0", "answers": None})

    def test_unknown_type_raises(self):
        with self.assertRaises(JevResponseError):
            self._decide({
                "model": "jev-1.13.0",
                "answers": {"q": {"type": "mystery"}},
            })

    def test_non_finite_noul_is_rejected(self):
        with self.assertRaises(JevResponseError):
            self._decide({
                "model": "jev-1.13.0",
                "answers": {"q": {"type": "noul", "noul": "NaN"}},
            })


if __name__ == "__main__":
    unittest.main()
