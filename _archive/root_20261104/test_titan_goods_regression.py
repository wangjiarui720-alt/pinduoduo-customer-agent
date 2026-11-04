import ast
import asyncio
import gzip
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from core.titan_ws_parser import normalize_push, extract_message_metadata
from Channel.pinduoduo.pdd_message import PDDChatMessage


def payload(kind=41, **extra):
    message = dict(type=kind, msg_id='card1', ts=123,
                   info={'data': {'goods_id': 'goods1', 'goods_name': '衬衫'}},
                   **{'from': {'uid': 'buyer', 'role': 'user'},
                      'to': {'uid': 'shop', 'role': 'mall_cs'}})
    message.update(extra)
    return dict(push_type=2, target_id='agent', push_data={'data': [{'message': message}]})


class GoodsRegressionTests(TestCase):
    def test_known_cards_without_text_preserve_goods(self):
        for kind, extra in [(41, {}), (64, {}), (0, {'sub_type': 0})]:
            with self.subTest(kind=kind):
                accepted, rejected = normalize_push(payload(kind, **extra), 'shop', 'agent')
                self.assertEqual(rejected, [])
                parsed = PDDChatMessage(accepted[0])
                self.assertEqual(parsed.content['goods_id'], 'goods1')
                self.assertEqual(parsed.content['goods_name'], '衬衫')

    def test_invalid_and_system_cards_stay_blocked(self):
        for extra in ({'info': {}}, {'template_name': 'aftersale'}, {'type': 999}):
            accepted, rejected = normalize_push(payload(**extra), 'shop', 'agent')
            self.assertEqual(accepted, [])
            self.assertEqual(rejected, ['UNSUPPORTED_CONTENT'])
        self.assertEqual(normalize_push(payload(), 'other-shop', 'agent')[0], [])

    def test_known_goods_card_is_not_downgraded_to_unsupported(self):
        events = extract_message_metadata(payload(), 'shop', 'agent')
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]['supported'])

    def test_binary_batch_dispatches_all_envelopes_in_order(self):
        path = Path(__file__).parent / 'Channel/pinduoduo/core/pdd_message_handler.py'
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)
                      and n.name == '_process_websocket_message')
        namespace = {'json': json}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), 'exec'), namespace)
        received = []
        async def collect(raw, *args):
            received.append(json.loads(raw)['message']['msg_id'])
        owner = SimpleNamespace(logger=Mock(), _process_websocket_message=collect)
        batch = payload()
        second = payload()['push_data']['data'][0]
        second['message']['msg_id'] = 'card2'
        batch['push_data']['data'].append(second)
        binary = b'prefix' + gzip.compress(json.dumps(batch).encode())
        asyncio.run(namespace['_process_websocket_message'](owner, memoryview(binary), 'shop', 'agent', 'account', 'queue'))
        self.assertEqual(received, ['card1', 'card2'])
