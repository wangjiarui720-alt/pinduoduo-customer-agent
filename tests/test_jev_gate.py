import unittest

from Agent.CustomerAgent.custom.jev_client import JevClient
from Agent.CustomerAgent.custom.jev_gate import JevGate, JevVerdict
from core.reception_reply_engine import _wants_jev_advice


def make_verdict(intent="other", conf=.99, auto=.9, anger=0.0, refund=.02, available=True):
    return JevVerdict(
        available=available, intent=intent, intent_conf=conf,
        can_auto_reply=auto, anger=anger, refund_risk=refund,
    )


class JevAdviceMarkerTests(unittest.TestCase):
    """early JEV 只为值得判断的话题触发（2026-11 实测收窄后的契约）。

    5547 条真实买家消息里"发货"占触发的 52%，而常规发货已有直答链路
    （卡片标题/订单进度）+ 写作指令强制谨慎措辞，不应为它多等 5~11s。
    """

    def test_routine_shipping_and_price_questions_do_not_trigger(self):
        for text in ("什么时候发货", "几天发货", "快递到哪了", "多久能到",
                     "现货吗", "什么面料"):
            self.assertFalse(_wants_jev_advice(text), text)

    def test_logistics_anomaly_and_risk_topics_still_trigger(self):
        for text in ("催发货", "还没收到货", "物流卡住了", "延误了好几天",
                     "质量太差了", "我要退款", "投诉你们", "转人工"):
            self.assertTrue(_wants_jev_advice(text), text)


class JevGateAdvisoryTests(unittest.TestCase):
    """Historical score/risk inputs remain advice, not a send veto."""

    def setUp(self):
        # enabled=False：不联网，仅验证 may_auto_send 的本地确定性规则。
        self.gate = JevGate(client=JevClient(enabled=False))

    def test_high_score_pre_sales_passes(self):
        ok, reason = self.gate.may_auto_send(make_verdict(auto=.9), auto_send=True)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "jev_advisory_only")

    def test_size_advice_grey_zone_is_advisory(self):
        # 真实案例："穿到多少斤" -> "2XL适合125到135斤"，实测 auto 0.56~0.68。
        ok, reason = self.gate.may_auto_send(
            make_verdict(intent="other", conf=.99, auto=.56, anger=.01, refund=.02),
            auto_send=True)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "jev_advisory_only")

    def test_inventory_grey_zone_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(intent="inventory", conf=.95, auto=.6, anger=.0, refund=.02),
            auto_send=True)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "jev_advisory_only")

    def test_old_grey_zone_lower_bound_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(auto=.45, anger=.0, refund=.02), auto_send=True)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "jev_advisory_only")

    def test_low_auto_score_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(auto=.44, anger=.0, refund=.02), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "jev_advisory_only")

    def test_grey_zone_elevated_refund_risk_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(auto=.6, refund=.15), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "jev_advisory_only")

    def test_grey_zone_elevated_anger_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(auto=.6, anger=.8), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "jev_advisory_only")

    def test_grey_zone_low_intent_conf_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(auto=.6, conf=.5), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "jev_advisory_only")

    def test_risk_intent_is_advisory(self):
        for intent in ("aftersale", "refund", "complaint"):
            ok, reason = self.gate.may_auto_send(
                make_verdict(intent=intent, auto=.6, refund=.02), auto_send=True)
            self.assertTrue(ok, intent)
            self.assertEqual(reason, "jev_advisory_only")

    def test_high_refund_risk_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(intent="refund", auto=.99, refund=.9), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "jev_advisory_only")

    def test_angry_customer_high_score_is_advisory(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(intent="other", auto=.9, anger=1.5), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "jev_advisory_only")

    def test_auto_send_disabled(self):
        ok, reason = self.gate.may_auto_send(make_verdict(), auto_send=False)
        self.assertFalse(ok)
        self.assertEqual(reason, "auto_send_disabled")

    def test_jev_unavailable(self):
        ok, reason = self.gate.may_auto_send(
            make_verdict(available=False), auto_send=True)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("jev_unavailable"), reason)


if __name__ == "__main__":
    unittest.main()
