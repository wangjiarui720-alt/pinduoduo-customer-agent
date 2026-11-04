import os
import unittest
from unittest.mock import patch

from core.jev_decision import (
    LocalRuleJevProvider,
    UnavailableJevProvider,
    get_jev_provider,
)


class JevProviderContractTests(unittest.TestCase):
    def test_default_provider_keeps_local_shadow_behavior(self):
        provider = get_jev_provider(mode="local_shadow")
        self.assertIsInstance(provider, LocalRuleJevProvider)
        recommendation = provider.recommend_next_action(text="我要投诉", risk_level="high", problem_type="service")
        self.assertEqual(recommendation.provider, "local_rules")
        self.assertEqual(recommendation.execution_mode, "shadow")
        self.assertEqual(recommendation.action, "transfer_after_sales_human")

    def test_external_mode_is_explicitly_unavailable_without_protocol(self):
        provider = get_jev_provider(mode="external")
        self.assertIsInstance(provider, UnavailableJevProvider)
        recommendation = provider.recommend_next_action(text="退款", risk_level="medium", problem_type="refund")
        self.assertEqual(recommendation.action, "jev_unavailable")
        self.assertEqual(recommendation.execution_mode, "unavailable")
        self.assertEqual(recommendation.confidence, 0.0)

    def test_environment_mode_never_triggers_network_access(self):
        with patch.dict(os.environ, {"PDD_JEV_MODE": "external"}, clear=False):
            provider = get_jev_provider()
        self.assertIsInstance(provider, UnavailableJevProvider)


if __name__ == "__main__":
    unittest.main()
