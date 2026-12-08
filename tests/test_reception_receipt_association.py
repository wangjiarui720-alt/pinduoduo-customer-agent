"""Synthetic receipt association; no platform or account access."""
import copy
from dataclasses import replace
import unittest
from unittest.mock import patch

from core import reception_receipts as receipts
from tests import test_reception_receipts as fixtures


class StrictReceiptAssociationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReceiptStoreTests('test_context_key_matches_original_durable_ledger_identity')
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.c = self.f.context()

    def proof(self, rows):
        raw = {'success': True, 'result': {'response': 'list', 'result': 'ok',
               'request_id': 123, 'messages': rows}}
        return receipts._history_proof(self.c, raw, 123)

    def new_inbound(self):
        return {'msg_id': 'later-question', 'type': 0, 'content': 'other question', 'ts': 2000,
                'from': {'role': 'user', 'uid': self.c.customer_id},
                'to': {'role': 'mall_cs', 'mall_id': self.c.shop_id}}

    def test_direct_adjacent_reference_still_confirms_answer_present(self):
        result = self.proof(self.f.rows(self.c))
        self.assertEqual((result.status, result.reason), ('CONFIRMED', 'RECEIPT_OFFICIAL_ANSWER_PRESENT'))

    def test_other_buyer_message_and_its_answer_do_not_confirm_old_source(self):
        sent, source = self.f.rows(self.c)
        sent['pre_msg_id'], sent['ts'] = 'later-question', 2001
        self.assertEqual(self.proof([sent, self.new_inbound(), source]).reason,
                         'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')

    def test_conflicting_or_missing_reference_is_not_rescued_by_timestamps(self):
        for value in ('unrelated-message', None, ''):
            with self.subTest(reference=value):
                sent, source = self.f.rows(self.c)
                if value is None:
                    sent.pop('pre_msg_id')
                else:
                    sent['pre_msg_id'] = value
                sent['ts'] = 2001
                self.assertEqual(self.proof([sent, source]).status, 'REJECTED')

    def test_any_intervening_row_blocks_even_if_reference_matches(self):
        sent, source = self.f.rows(self.c)
        for between in (self.new_inbound(), {'msg_id': 'unknown', 'from': None},
                        {'msg_id': 'unknown-role', 'from': {'role': 'unknown'}},
                        {'msg_id': 'staff', 'from': {'role': 'mall_cs'}},
                        {'msg_id': 'system', 'from': {'role': 'system'}}):
            with self.subTest(between=between['msg_id']):
                self.assertEqual(self.proof([sent, between, source]).status, 'REJECTED')

    def product_hint_chain(self, context):
        sent, source = self.f.rows(context)
        hint = {**source, 'msg_id': 'older-id', 'pre_msg_id': context.source_message_id,
                'type': 41, 'template_name': 'user_source', 'no_unreply_hint': 1,
                'is_aut': 0, 'ts': 1001, 'content': 'synthetic product entry'}
        sent.update(pre_msg_id=hint['msg_id'], ts=1002)
        return [sent, hint, source]

    def test_verified_product_hint_chain_settles_answer_without_counting_our_send(self):
        ledger, record = self.f.submitted_with_guard()
        context = record.context
        self.assertTrue(ledger.store_guarded(context.platform, context.shop_id))
        result = self.f.reconcile_idle(record, self.product_hint_chain(context))
        self.assertEqual((result.status, result.reason), ('CONFIRMED', 'RECEIPT_OFFICIAL_ANSWER_PRESENT'))
        self.assertEqual(self.f.status(context), 'ANSWER_PRESENT')
        self.assertFalse(ledger.store_guarded(context.platform, context.shop_id))

    def test_merchant_only_robot_notice_can_link_an_official_answer(self):
        ledger, record = self.f.submitted_with_guard()
        context = record.context
        rows = self.product_hint_chain(context)
        rows[1].update(type=31, template_name='merchant_robot_system_hint_to_merchant_alone_text')
        result = self.f.reconcile_idle(record, rows)
        self.assertEqual((result.status, result.reason), ('CONFIRMED', 'RECEIPT_OFFICIAL_ANSWER_PRESENT'))
        self.assertEqual(self.f.status(context), 'ANSWER_PRESENT')
        self.assertFalse(ledger.store_guarded(context.platform, context.shop_id))

    def test_old_buyer_hold_accepts_a_different_official_answer_linked_to_the_original(self):
        ledger, record = self.f.submitted_with_guard()
        context = record.context
        answer, notice, source = self.product_hint_chain(context)
        source_time = int(record.submitted_at)
        source["ts"] = source_time - 2
        notice.update(type=31, template_name="merchant_robot_system_hint_to_merchant_alone_text",
                      ts=source_time - 1)
        answer.update(msg_id="different-answer", content="a separate merchant answer", ts=source_time + 1)
        unlinked_draft = {**answer, "msg_id": "unlinked-draft", "content": context.candidate_text,
                          "pre_msg_id": "different-answer", "ts": source_time + 4}
        rows = [unlinked_draft, answer, notice, source]

        self.assertEqual(self.f.reconcile_idle(record, rows).status, "REJECTED")
        self.assertTrue(ledger.store_guarded(context.platform, context.shop_id))
        self.f.now += 181
        self.assertEqual(self.f.reconcile_idle(record, [source]).status, "ISOLATED")
        self.assertTrue(self.f.store.is_buyer_isolated(record))

        def read(history):
            ticket = self.f.store.begin_history_read(record.receipt_id, live_identity=self.f.live)
            envelope = self.f.envelope(ticket, context, history)
            return self.f.store.confirm_history(ticket, envelope, live_identity=self.f.live)

        for edit in ({"pre_msg_id": "new-question"}, {"ts": source_time - 0.5},
                     {"ts": source_time - 1}, {"manual_reply": 0}, {"conv_silent": True},
                     {"msg_id": "older-id"}, {"is_aut": 1},
                     {"to": {"role": "user", "uid": "another-buyer"}}):
            with self.subTest(edit=edit):
                invalid = [unlinked_draft, {**answer, **edit}, notice, source]
                self.assertEqual(read(invalid).status, "REJECTED")
                self.assertTrue(self.f.store.is_buyer_isolated(record))

        proof = read(rows)
        self.assertEqual((proof.status, proof.reason, proof.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ALTERNATE_ANSWER_PRESENT", "different-answer"))
        self.assertEqual(self.f.status(context), "ANSWER_PRESENT")
        self.assertEqual(self.f.store.get(record.receipt_id).outgoing_message_id, "different-answer")
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))

    def test_hosted_work_order_requires_both_baseline_notices_and_the_exact_buyer_answer(self):
        self.c = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, "ticket", "warning"))
        sent, source = self.f.rows(self.c)
        source["is_aut"] = 0
        notice = "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"
        ticket = dict(source, type=31, template_name="service_todo_system_hint", msg_id="ticket",
                      pre_msg_id=source["msg_id"], content=notice, no_unreply_hint=1, ts=1002,
                      info={"version": 1, "mall_content": notice,
                            "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]})
        warning = dict(source, type=8, template_name="aftersales_hosting_warning_card", msg_id="warning",
                       pre_msg_id="ticket", content="请尽快解决售后问题，避免平台介入退款", ts=1003,
                       info={"title": "售后提醒", "goods_info": {}, "mbtn_list": [], "text_list": []})
        sent.update(pre_msg_id="warning", ts=1004)
        rows = [sent, warning, ticket, source]
        proof = self.proof(rows)
        self.assertEqual((proof.status, proof.reason, proof.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", sent["msg_id"]))
        for index, fields in (
                (0, {"content": "不同答复"}), (0, {"pre_msg_id": "ticket"}),
                (0, {"conv_silent": True}), (1, {"pre_msg_id": source["msg_id"]}),
                (1, {"content": "其他警告"}), (1, {"info": {}}), (1, {"ts": 1005}),
                (2, {"pre_msg_id": "different-buyer-message"}), (2, {"manual_reply": 1}),
                (2, {"template_name": "unknown"}), (2, {"info": {"version": 1}}),
                (2, {"to": {"role": "mall_cs", "mall_id": "other-shop"}}),
                (3, {"from": {"role": "user", "uid": "other-buyer"}})):
            with self.subTest(index=index, fields=fields):
                changed = rows.copy()
                changed[index] = {**changed[index], **fields}
                self.assertEqual(self.proof(changed).status, "REJECTED")
        self.assertEqual(self.proof([sent, warning, ticket, ticket, source]).status, "REJECTED")
        self.assertEqual(self.proof([sent, warning, self.new_inbound(), ticket, source]).status, "REJECTED")
        self.c = replace(self.c, baseline_message_ids=(self.c.source_message_id, "warning"))
        self.assertEqual(self.proof(rows).status, "REJECTED")

    def test_robot_handoff_with_service_tickets_requires_a_continuous_baseline_chain(self):
        self.c = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, "robot", "ticket", "ticket2"))
        answer, source = self.f.rows(self.c)
        source["is_aut"] = 0
        robot_body = "机器人已转人工处理"
        robot = dict(source, type=31, msg_id="robot", pre_msg_id=source["msg_id"], ts=1001,
                     template_name="merchant_robot_system_hint_to_merchant_alone_text", no_unreply_hint=1,
                     content=robot_body, info={"version": 0, "mall_content": robot_body,
                                              "item_content": [], "mall_complaint_ts": 1001})
        ticket_body = "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"
        ticket = dict(source, type=31, msg_id="ticket", pre_msg_id="robot", ts=1002,
                      template_name="service_todo_system_hint", no_unreply_hint=1, content=ticket_body,
                      info={"version": 1, "mall_content": ticket_body, "mall_item_content":
                            [{"type": "text", "text": ticket_body}, {"type": "menu_item"}]})
        answer.update(pre_msg_id="ticket", ts=1004)
        rows = [answer, ticket, robot, source]
        result = self.proof(rows)
        self.assertEqual((result.status, result.reason, result.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", answer["msg_id"]))
        extra = dict(ticket, msg_id="ticket2", pre_msg_id="ticket", ts=1003)
        self.assertEqual(self.proof([{**answer, "pre_msg_id": "ticket2"}, extra, *rows[1:]]).status, "CONFIRMED")
        for index, edit in (
                (0, {"pre_msg_id": "outside-the-returned-history"}), (0, {"content": "a different answer"}),
                (0, {"conv_silent": True}), (1, {"pre_msg_id": source["msg_id"]}), (1, {"info": {}}),
                (1, {"to": {"role": "mall_cs", "mall_id": "another-shop"}}),
                (1, {"ts": 1008}), (2, {"from": {"role": "user", "uid": "another-buyer"}}),
                (2, {"info": {"version": 1}}), (2, {"pre_msg_id": "earlier-question"}),
                (2, {"template_name": "unknown"}), (2, {"conv_silent": True}), (2, {"manual_reply": 1}),
                (3, {"template_name": "user_goods_card"})):
            with self.subTest(index=index, edit=edit):
                changed = rows.copy()
                changed[index] = {**changed[index], **edit}
                self.assertEqual(self.proof(changed).status, "REJECTED")
        self.assertEqual(self.proof([answer, ticket, self.new_inbound(), robot, source]).status, "REJECTED")
        self.assertEqual(self.proof([answer, ticket, robot, robot, source]).status, "REJECTED")
        self.c = replace(self.c, baseline_message_ids=(self.c.source_message_id, "ticket"))
        self.assertEqual(self.proof(rows).status, "REJECTED")

    def test_repeat_answer_prompt_links_only_the_rewritten_answer_to_its_buyer(self):
        self.c = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, "robot", "repeat"))
        answer, source = self.f.rows(self.c)
        robot = dict(answer, msg_id="robot", ts=999, template_name="mall_robot_text_msg", content="previous robot reply")
        source.update(pre_msg_id="robot", is_aut=0)
        body = "机器人反复出现相同的答案内容，请人工检查并跟进"
        reminder = dict(source, msg_id="repeat", type=31, ts=1001, pre_msg_id=source["msg_id"],
                        template_name="mall_robot_same_answer", no_unreply_hint=1, content=body,
                        info={"version": 1, "mall_content": body, "mall_item_content": [{"type": "text"}]})
        answer.update(pre_msg_id="repeat", ts=1002)
        rows = [answer, reminder, source, robot]
        later = self.new_inbound()
        later_answer = dict(answer, msg_id="later-answer", ts=2001,
                            content="answer to later question", pre_msg_id=later["msg_id"])
        guide = dict(robot, type=74, msg_id="guide", pre_msg_id="robot", ts=999,
                     template_name="merchant_robot_open_guide_hint", no_unreply_hint=1, content="机器人接待设置",
                     info={"content": [{"type": "text"}]})
        guide.pop("manual_reply")
        direct_context = self.c
        self.c = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, "guide"))
        guided = [answer, reminder, {**source, "pre_msg_id": "guide"}, guide, robot]
        self.assertEqual(self.proof(guided).status, "CONFIRMED")
        for edit in ({"pre_msg_id": "missing"}, {"template_name": "other"}, {"conv_silent": True},
                     {"info": {}}, {"no_unreply_hint": 0}, {"manual_reply": 1},
                     {"from": {"role": "mall_cs", "mall_id": "another-shop", "uid": "another-shop"}}):
            with self.subTest(guide=edit):
                self.assertEqual(self.proof([*guided[:3], {**guide, **edit}, robot]).status, "REJECTED")
        self.c = direct_context
        self.assertEqual(self.proof(guided).status, "REJECTED")
        settled = self.proof([later_answer, later, *rows])
        self.assertEqual((settled.status, settled.reason, settled.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", answer["msg_id"]))
        for index, edit in (
                (0, {"content": "unrelated merchant reply"}), (0, {"pre_msg_id": "other"}),
                (1, {"content": "different reminder"}), (1, {"info": {"version": 1}}),
                (1, {"conv_silent": True}), (1, {"to": {"role": "mall_cs", "mall_id": "other"}}),
                (2, {"pre_msg_id": "different robot"}), (3, {"content": self.c.candidate_text}),
                (3, {"template_name": None}), (3, {"ts": 1010}), (3, {"is_aut": 1}),
                (3, {"to": {"role": "user", "uid": "another-buyer"}})):
            with self.subTest(index=index, edit=edit):
                changed = rows.copy()
                changed[index] = {**changed[index], **edit}
                self.assertEqual(self.proof(changed).status, "REJECTED")
        self.assertEqual(self.proof(rows[:-1]).status, "REJECTED")
        self.assertEqual(self.proof([*rows, robot]).status, "REJECTED")
        self.assertEqual(self.proof([answer, self.new_inbound(), reminder, source, robot]).status, "REJECTED")
        self.c = replace(self.c, baseline_message_ids=(self.c.source_message_id, "repeat"))
        self.assertEqual(self.proof(rows).status, "REJECTED")

    def test_single_non_hosted_notice_settles_only_the_linked_exact_draft(self):
        ledger, record = self.f.submitted_with_guard()
        context = record.context
        submitted = int(record.submitted_at)
        answer, source = self.f.rows(context)
        source["ts"] = submitted - 2
        notice = {**source, "msg_id": "older-id", "pre_msg_id": source["msg_id"],
                  "type": 8, "template_name": "no_aftersales_hosting_warning_card",
                  "content": "平台售后提示", "is_aut": 0, "ts": submitted - 1,
                  "info": {"title": "售后提醒", "goods_info": {}, "text_list": []}}
        answer.update(pre_msg_id=notice["msg_id"], ts=submitted + 1)
        self.f.now += 181
        self.assertEqual(self.f.reconcile_idle(record, [source]).status, "ISOLATED")

        for edits in (
                {"pre_msg_id": "different-question"}, {"type": 0}, {"manual_reply": 0},
                {"is_aut": 1}, {"no_unreply_hint": 1}, {"conv_silent": True},
                {"ts": submitted + 2}, {"from": {"role": "user", "uid": "another-buyer"}},
                {"to": {"role": "mall_cs", "mall_id": "another-shop"}},
                {"info": {**notice["info"], "mbtn_list": []}},
                {"info": {**notice["info"], "text_list": "new question"}},
                {"info": {**notice["info"], "goods_info": []}}):
            with self.subTest(edits=edits):
                rows = [answer, {**notice, **edits}, source]
                self.assertEqual(self.f.reconcile_idle(record, rows).status, "ISOLATED")

        for rows in (
                [{**answer, "pre_msg_id": "new-card"}, {**notice, "msg_id": "new-card"}, source],
                [{**answer, "pre_msg_id": source["msg_id"]}, notice, source],
                [{**answer, "content": "another merchant reply"}, notice, source],
                [{**answer, "conv_silent": True}, notice, source],
                [answer, {**notice, "pre_msg_id": "next-question"},
                 {**source, "msg_id": "next-question", "pre_msg_id": source["msg_id"]}, source],
                [answer, notice, source, dict(notice)]):
            self.assertEqual(self.f.reconcile_idle(record, rows).status, "ISOLATED")
        self.assertTrue(self.f.store.is_buyer_isolated(record))

        result = self.f.reconcile_idle(record, [answer, notice, source])
        self.assertEqual((result.status, result.reason, result.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", answer["msg_id"]))
        self.assertEqual(self.f.status(context), "ANSWER_PRESENT")
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id,
                                                       context.conversation_id))

    def test_aged_apology_after_hosting_warning_confirms_only_the_original_buyer_answer(self):
        ledger, record = self.f.submitted_with_guard()
        context = record.context
        submitted = int(record.submitted_at)
        candidate, source = self.f.rows(context)
        source["ts"] = submitted - 3
        hosting = {**source, "msg_id": "older-id", "pre_msg_id": source["msg_id"],
                   "type": 8, "template_name": "aftersales_hosting_warning_card",
                   "is_aut": 0, "ts": submitted - 2, "content": "平台售后托管提示",
                   "info": {"goods_info": {}, "title": "售后提示", "mbtn_list": [], "text_list": []}}
        apology = {**candidate, "msg_id": "apology", "template_name": "apology_msg_card",
                   "content": "另一条商家答复", "pre_msg_id": hosting["msg_id"], "ts": submitted + 1}
        explanation = {**apology, "msg_id": "explanation", "type": 64,
                       "template_name": "apology_msg_explain_hint", "pre_msg_id": apology["msg_id"],
                       "no_unreply_hint": 1}
        explanation.pop("manual_reply")
        candidate.update(pre_msg_id=explanation["msg_id"], ts=submitted + 8)
        rows = [candidate, explanation, apology, hosting, source]
        self.assertEqual(self.f.reconcile_idle(record, rows).status, "REJECTED")
        self.assertTrue(ledger.store_guarded(context.platform, context.shop_id))
        self.f.now += 181
        self.assertEqual(self.f.reconcile_idle(record, [source]).status, "ISOLATED")
        self.f.now += 120

        def read(history):
            ticket = self.f.store.begin_history_read(record.receipt_id, live_identity=self.f.live)
            return self.f.store.confirm_history(ticket, self.f.envelope(ticket, context, history),
                                               live_identity=self.f.live)

        for variant in ("before_submission", "future_answer", "automatic", "manual_missing",
                        "silent", "other_buyer", "other_shop", "missing_baseline",
                        "broken_link", "missing_card_field", "unknown_template", "new_buyer_question"):
            with self.subTest(variant=variant):
                invalid = copy.deepcopy(rows)
                answer, card = invalid[2], invalid[3]
                if variant == "before_submission":
                    answer["ts"] = submitted - 1
                elif variant == "future_answer":
                    answer["ts"] = int(self.f.now) + 1
                elif variant == "automatic":
                    answer["is_aut"] = 1
                elif variant == "manual_missing":
                    del answer["manual_reply"]
                elif variant == "silent":
                    answer["conv_silent"] = True
                elif variant == "other_buyer":
                    answer["to"]["uid"] = "another-buyer"
                elif variant == "other_shop":
                    answer["from"]["mall_id"] = "another-shop"
                elif variant == "missing_baseline":
                    card["msg_id"] = answer["pre_msg_id"] = "unobserved-card"
                elif variant == "broken_link":
                    card["pre_msg_id"] = "another-question"
                elif variant == "missing_card_field":
                    del card["info"]["title"]
                elif variant == "unknown_template":
                    card["template_name"] = "other-hosting-card"
                elif variant == "new_buyer_question":
                    extra = {**source, "msg_id": "next-question", "content": "另一问题",
                             "pre_msg_id": card["msg_id"]}
                    answer["pre_msg_id"] = extra["msg_id"]
                    invalid.insert(3, extra)
                self.assertNotEqual(read(invalid).status, "CONFIRMED")
                self.assertTrue(self.f.store.is_buyer_isolated(record))

        proof = read(rows)
        self.assertEqual((proof.status, proof.reason, proof.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ALTERNATE_ANSWER_PRESENT", "apology"))
        self.assertEqual(self.f.status(context), "ANSWER_PRESENT")
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))

    def robot_option_only_chain(self, context):
        rows = self.product_hint_chain(context)
        rows[1].update(type=64, template_name='merchant_robot_confirming_option_card')
        return rows

    def test_unverified_product_card_does_not_block_a_buyer_turn_after_its_matching_answer(self):
        start = int(self.f.now)
        self.f.now = start + 3.24
        original = replace(self.f.context(source="1000"), created_at=start + .76)
        with patch.object(self.f, "context", return_value=original):
            ledger, record = self.f.submitted_with_guard()
        ctx = record.context
        answer, card = self.f.rows(ctx, "1003")
        card.update(template_name="user_goods_card", is_aut=0, manual_reply=1, ts=start - 10)
        question = {"msg_id": "1001", "pre_msg_id": "1000", "type": 0, "is_aut": 0,
                    "content": "What fabric?", "ts": start + 2, "from": dict(card["from"]), "to": dict(card["to"])}
        hint = {**question, "msg_id": "1002", "pre_msg_id": "1001", "type": 41,
                "template_name": "user_source", "no_unreply_hint": 1, "content": "Product details"}
        answer.update(pre_msg_id="1002", ts=start + 3)
        follow = {**question, "msg_id": "1004", "pre_msg_id": "1003", "content": "What other colours?", "ts": start + 17}
        rows = [follow, answer, hint, question, card]

        self.f.now += 3600
        self.assertEqual(self.f.reconcile_idle(record, [card]).status, "ISOLATED")
        def held(source_id):
            return ledger.pdd_buyer_delivery_held(ctx.shop_id, ctx.customer_id, ctx.conversation_id,
                                                 source_message_id=source_id)

        for index, edits in ((0, {"pre_msg_id": "1001"}), (0, {"is_aut": 1}), (0, {"ts": start + 3}),
                             (0, {"from": {"role": "user", "uid": "different-buyer"}}),
                             (1, {"content": "unrelated answer"}), (1, {"manual_reply": 0}),
                             (1, {"from": {**answer["from"], "mall_id": "different-store"}}),
                             (1, {"ts": start + 2}), (2, {"pre_msg_id": "1000"}),
                             (2, {"no_unreply_hint": 0}), (2, {"template_name": "action_required"}),
                             (3, {"conv_silent": True}), (3, {"ts": start}), (3, {"ts": start + 3}),
                             (4, {"template_name": "unrelated_card"})):
            with self.subTest(index=index, edits=edits):
                changed = copy.deepcopy(rows)
                changed[index].update(edits)
                self.assertNotEqual(self.f.reconcile_idle(record, changed).status, "BOUNDED")
                self.assertTrue(held("1004"))
        duplicate = {**answer, "msg_id": "1005", "pre_msg_id": "unrelated", "ts": start + 18}
        for invalid in (rows[1:], [duplicate, *rows], [follow, answer, question, card]):
            self.assertNotEqual(self.f.reconcile_idle(record, invalid).status, "BOUNDED")
            self.assertTrue(held("1004"))

        result = self.f.reconcile_idle(record, rows)
        self.assertEqual((result.status, result.reason, result.outgoing_message_id),
                         ("BOUNDED", "RECEIPT_NEWER_EXCHANGE_VERIFIED", None))
        self.assertEqual(self.f.status(ctx), "SENT_UNVERIFIED")
        self.assertTrue(all(held(key) for key in ("1000", "1001", "1002", "1003", None)))
        self.assertFalse(held("1004"))

    def test_verified_later_exchange_only_admits_messages_after_its_outbound(self):
        with patch.object(self.f, "context", return_value=self.f.context(source="1000")):
            ledger, record = self.f.submitted_with_guard()
        context = record.context
        answer, source = self.f.rows(context, "1010")
        start = int(record.submitted_at)
        source["ts"] = start - 1
        later_source = {**source, "msg_id": "1008", "content": "new buyer question",
                        "ts": start + 60, "is_aut": 0}
        answer.update(pre_msg_id="1008", content="reply to the new question", ts=start + 61)

        self.f.now += 3600
        self.assertEqual(self.f.reconcile_idle(record, [source]).status, "ISOLATED")
        for rows in (
                [answer, source],
                [answer, {**later_source, "is_aut": 1}, source],
                [answer, {**later_source, "msg_id": "1011"}, source],
                [{**answer, "pre_msg_id": "1000"}, later_source, source],
                [{**answer, "manual_reply": 0}, later_source, source],
                [{**answer, "conv_silent": True}, later_source, source],
                [answer, later_source, {**source, "msg_id": "1009"}, source]):
            with self.subTest(rows=len(rows)):
                self.assertEqual(self.f.reconcile_idle(record, rows).status, "ISOLATED")
                self.assertTrue(ledger.pdd_buyer_delivery_held(
                    context.shop_id, context.customer_id, context.conversation_id))

        pending = {**later_source, "msg_id": "1011", "content": "latest still-open question", "ts": start + 62}
        result = self.f.reconcile_idle(record, [pending, answer, later_source, source])
        self.assertEqual((result.status, result.reason),
                         ("BOUNDED", "RECEIPT_NEWER_EXCHANGE_VERIFIED"))
        self.assertIsNone(result.outgoing_message_id)
        self.assertEqual(self.f.status(context), "SENT_UNVERIFIED")
        self.assertTrue(self.f.store.is_buyer_isolated(record))
        reopened = type(ledger)(self.f.path)
        self.assertFalse(reopened.legacy_unverified_present())
        for mid in ("1000", "1008", "1010", "1011", None, "unknown"):
            with self.subTest(incoming=mid):
                self.assertEqual(reopened.pdd_buyer_delivery_held(
                    context.shop_id, context.customer_id, context.conversation_id, source_message_id=mid),
                    mid != "1011")

        make_key = lambda mid: receipts.receipt_message_key(
            platform=context.platform, shop_id=context.shop_id, customer_id=context.customer_id,
            conversation_id=context.conversation_id, source_message_id=mid)
        with self.f.database() as db:
            for mid in ("1008", "1011"):
                db.execute("INSERT INTO reception_messages VALUES (?,'PREPARED',?)", (make_key(mid), self.f.now))
                db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (make_key(mid), "a" * 32))
        for mid in ("1008", "1011"):
            self.assertEqual(reopened.reserve_owned_store(make_key(mid), "a" * 32, "d" * 32,
                context.platform, context.shop_id, buyer_id=context.customer_id,
                conversation_id=context.conversation_id, source_message_id="1011"),
                "RESERVED" if mid == "1011" else "BUYER_BLOCKED")
        self.assertEqual(self.f.confirm(record).status, "CONFIRMED")
        with self.f.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reception_pdd_hold_boundaries_v1").fetchone(), (0,))
        self.assertTrue(reopened.store_guarded(context.platform, context.shop_id))

    def payment_safety_chain(self, context):
        sent, origin, source = self.product_hint_chain(context)
        safety = {**sent, "msg_id": "safety-id", "pre_msg_id": source["msg_id"],
                  "type": 31, "no_unreply_hint": 1, "ts": origin["ts"],
                  "content": "为保障您的购物权益和资金安全，请联系商家客服使用小额打款或小额收款。请勿在其他平台与商家进行资金往来！",
                  "info": {"version": 1, "mall_item_content": [{"type": "menu_item"}]}}
        safety.pop("manual_reply")
        origin["pre_msg_id"] = safety["msg_id"]
        return [sent, origin, safety, source]

    def test_exact_payment_safety_and_product_chain_releases_held_buyer(self):
        context = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, "safety-id"))
        with patch.object(self.f, "context", return_value=context):
            ledger, record = self.f.submitted_with_guard()
        self.f.now += 181
        sent, origin, safety, source = self.payment_safety_chain(context)
        before = int(record.submitted_at) - 1000
        source.update(ts=before)
        origin.update(ts=before + 1)
        safety.update(ts=before + 1)
        sent.update(content="merchant's actual reply", ts=int(record.submitted_at) + 1)
        self.assertEqual(self.f.reconcile_idle(record, [source]).status, "ISOLATED")
        for edit in ({"template_name": None}, {"content": "different payment notice"},
                     {"info": {"version": 2, "mall_item_content": [{"type": "menu_item"}]}},
                     {"info": {"version": 1, "mall_item_content": [{"type": "text"}]}},
                     {"manual_reply": 0}, {"is_aut": 1}, {"conv_silent": True},
                     {"no_unreply_hint": True}, {"pre_msg_id": "different-source"},
                     {"to": {"role": "user", "uid": "different-buyer"}}):
            with self.subTest(edit=edit):
                rows = [sent, origin, {**safety, **edit}, source]
                result = self.f.reconcile_idle(record, rows)
                self.assertEqual(result.status, "ISOLATED")
                self.assertTrue(self.f.store.is_buyer_isolated(record))
        result = self.f.reconcile_idle(record, [sent, origin, safety, source])
        self.assertEqual((result.status, result.reason, result.outgoing_message_id),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ALTERNATE_ANSWER_PRESENT", "outgoing-a"))
        self.assertEqual(self.f.status(context), "ANSWER_PRESENT")
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))

    def test_verified_single_robot_option_releases_original_buyer_hold(self):
        ledger, record = self.f.submitted_with_guard()
        context = record.context
        self.f.now += 181
        self.assertEqual(self.f.reconcile_idle(record, [self.f.rows(context)[1]]).status, 'ISOLATED')
        self.assertTrue(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))

        result = self.f.reconcile_idle(record, self.robot_option_only_chain(context))
        self.assertEqual((result.status, result.reason, result.outgoing_message_id),
                         ('CONFIRMED', 'RECEIPT_OFFICIAL_ANSWER_PRESENT', 'outgoing-a'))
        self.assertEqual(self.f.status(context), 'ANSWER_PRESENT')
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))

    def test_single_robot_option_rejects_unbound_or_actionable_card(self):
        for edit in (
                {'msg_id': 'not-in-baseline'}, {'pre_msg_id': 'unrelated-question'},
                {'manual_reply': 1}, {'is_aut': 1}, {'conv_silent': True},
                {'no_unreply_hint': 0}, {'ts': None},
                {'from': {'role': 'user', 'uid': 'another-buyer'}},
                {'to': {'role': 'mall_cs', 'mall_id': 'another-shop'}}):
            with self.subTest(edit=edit):
                rows = self.robot_option_only_chain(self.c)
                rows[1].update(edit)
                if 'msg_id' in edit:
                    rows[0]['pre_msg_id'] = edit['msg_id']
                self.assertEqual(self.proof(rows).reason, 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')

    def product_and_robot_card_chain(self, context):
        sent, origin, source = self.product_hint_chain(context)
        option = {**origin, 'msg_id': 'robot-option-id', 'pre_msg_id': origin['msg_id'],
                  'type': 64, 'template_name': 'merchant_robot_confirming_option_card', 'ts': 1002}
        sent.update(pre_msg_id=option['msg_id'], ts=1003)
        return [sent, option, origin, source]

    def test_exact_product_and_robot_card_chain_releases_the_original_guard(self):
        context = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, 'robot-option-id'))
        with patch.object(self.f, 'context', return_value=context):
            ledger, record = self.f.submitted_with_guard()
        result = self.f.reconcile_idle(record, self.product_and_robot_card_chain(record.context))
        self.assertEqual((result.status, result.reason), ('CONFIRMED', 'RECEIPT_OFFICIAL_ANSWER_PRESENT'))
        self.assertEqual(self.f.status(context), 'ANSWER_PRESENT')
        self.assertFalse(ledger.store_guarded(context.platform, context.shop_id))

    def test_two_card_link_rejects_altered_card_and_message_scope(self):
        self.c = replace(self.c, baseline_message_ids=(*self.c.baseline_message_ids, 'robot-option-id'))
        edits = (
            (1, {'template_name': 'apply_for_consultation_card_new'}),
            (1, {'type': 31}),
            (1, {'no_unreply_hint': 0}),
            (1, {'msg_id': 'new-option'}),
            (1, {'pre_msg_id': self.c.source_message_id}),
            (1, {'manual_reply': 1}),
            (1, {'conv_silent': True}),
            (1, {'is_aut': 1}),
            (1, {'ts': 999}),
            (2, {'conv_silent': 'false'}),
            (2, {'manual_reply': True}),
            (2, {'from': {'role': 'user', 'uid': 'different-buyer'}}),
            (2, {'to': {'role': 'mall_cs', 'mall_id': 'wrong-shop'}}),
            (0, {'pre_msg_id': 'older-id'}),
        )
        for index, fields in edits:
            with self.subTest(index=index, fields=fields):
                rows = self.product_and_robot_card_chain(self.c)
                rows[index].update(fields)
                if fields.get('msg_id') == 'new-option':
                    rows[0]['pre_msg_id'] = 'new-option'
                self.assertEqual(self.proof(rows).reason, 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')
        rows = self.product_and_robot_card_chain(self.c)
        rows.append(copy.deepcopy(rows[1]))
        self.assertEqual(self.proof(rows).reason, 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')
        rows = self.product_and_robot_card_chain(self.c)
        rows.insert(2, self.new_inbound())
        self.assertEqual(self.proof(rows).reason, 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')

    def test_merchant_robot_notice_requires_narrow_link_and_unmuted_platform_shape(self):
        for override in (
                {'template_name': 'merchant_robot_system_hint_to_merchant_button_middle'},
                {'manual_reply': 1}, {'conv_silent': True}, {'conv_silent': 'false'},
                {'is_aut': 1}, {'pre_msg_id': 'other-message'}, {'no_unreply_hint': 0}):
            with self.subTest(override=override):
                rows = self.product_hint_chain(self.c)
                rows[1].update(type=31, template_name='merchant_robot_system_hint_to_merchant_alone_text')
                rows[1].update(override)
                self.assertEqual(self.proof(rows).reason, 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')

    def test_product_hint_requires_recently_bound_scope_and_both_message_links(self):
        for invalid in ('new-hint', 'different-buyer', 'different-shop', 'unknown-card',
                        'wrong-predecessor', 'outbound-skips-hint', 'time-reversed',
                        'no-hint-time', 'duplicate-hint', 'other-turn'):
            with self.subTest(invalid=invalid):
                rows = self.product_hint_chain(self.c)
                sent, hint, _source = rows
                if invalid == 'new-hint':
                    hint['msg_id'] = sent['pre_msg_id'] = 'not-in-baseline'
                elif invalid == 'different-buyer':
                    hint['from'] = {'role': 'user', 'uid': 'foreign-buyer'}
                elif invalid == 'different-shop':
                    hint['to'] = {'role': 'mall_cs', 'uid': self.c.shop_id, 'mall_id': 'foreign-shop'}
                elif invalid == 'unknown-card':
                    hint['template_name'] = 'unrecognized_card'
                elif invalid == 'wrong-predecessor':
                    hint['pre_msg_id'] = 'different-question'
                elif invalid == 'outbound-skips-hint':
                    sent['pre_msg_id'] = self.c.source_message_id
                elif invalid == 'time-reversed':
                    hint['ts'] = sent['ts'] + 1
                elif invalid == 'no-hint-time':
                    hint.pop('ts')
                elif invalid == 'duplicate-hint':
                    rows.append(copy.deepcopy(hint))
                elif invalid == 'other-turn':
                    rows.insert(2, self.new_inbound())
                self.assertEqual(self.proof(rows).reason, 'RECEIPT_OUTBOUND_ORDER_UNVERIFIED')

    def test_direct_reference_with_reversed_or_malformed_time_blocks(self):
        for mode in ('reverse', 'sent-malformed', 'source-malformed'):
            with self.subTest(mode=mode):
                sent, source = self.f.rows(self.c)
                if mode == 'reverse':
                    sent['ts'] = 999
                elif mode == 'sent-malformed':
                    sent['ts'] = True
                else:
                    source['ts'] = 'not-a-timestamp'
                self.assertEqual(self.proof([sent, source]).status, 'REJECTED')

    def test_direct_adjacent_reference_with_equal_or_absent_times_is_allowed(self):
        for mode in ('equal', 'absent'):
            with self.subTest(mode=mode):
                sent, source = self.f.rows(self.c)
                if mode == 'equal':
                    sent['ts'] = source['ts']
                else:
                    sent.pop('ts')
                    source.pop('ts')
                self.assertEqual(self.proof([sent, source]).status, 'CONFIRMED')

    def test_duplicate_and_ambiguous_candidates_still_fail(self):
        sent, source = self.f.rows(self.c)
        for rows in ([sent, source, copy.deepcopy(source)],
                     [sent, copy.deepcopy(sent), source],
                     [sent, {**sent, 'msg_id': 'different-outbound'}, source]):
            self.assertEqual(self.proof(rows).status, 'REJECTED')

    def test_identity_content_and_order_remain_enforced(self):
        for mode in ('wrong-user', 'wrong-shop', 'wrong-text', 'reverse'):
            with self.subTest(mode=mode):
                sent, source = self.f.rows(self.c)
                if mode == 'wrong-user':
                    source['from']['uid'] = 'other'
                if mode == 'wrong-shop':
                    sent['from']['mall_id'] = 'other'
                if mode == 'wrong-text':
                    sent['content'] = 'other answer'
                rows = [source, sent] if mode == 'reverse' else [sent, source]
                self.assertEqual(self.proof(rows).status, 'REJECTED')

    def test_rejected_interleaving_preserves_unknown_in_sqlite(self):
        record = self.f.save()
        ticket = self.f.store.begin_history_read(record.receipt_id, live_identity=self.f.live)
        sent, source = self.f.rows(record.context)
        sent['pre_msg_id'], sent['ts'] = 'later-question', 2001
        envelope = self.f.envelope(ticket, record.context, [sent, self.new_inbound(), source])
        result = self.f.store.confirm_history(ticket, envelope, live_identity=self.f.live)
        self.assertEqual(result.status, 'REJECTED')
        self.assertEqual(self.f.status(record.context), 'SENT_UNVERIFIED')
        self.assertEqual(self.f.store.get(record.receipt_id).state, 'RESERVED')


if __name__ == '__main__':
    unittest.main()
