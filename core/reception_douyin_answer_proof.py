"""Pure, conservative comparison for a separately verified owned reader.

No database write, platform call, send, retry or attribution to this software.
The caller must independently verify reader ownership and account identity on
both sides of the read. This module is not wired into the production client.
"""
import hashlib

from core.reception_dom import normalize_snapshot
from core.reception_douyin_attempts import DouyinUnresolvedAttempt


def assess_answer_presence(attempt, raw, identity_before, identity_after, *, reader_verified=False):
    def rejected(reason):
        return {'status': 'UNVERIFIED', 'reason': reason}

    if (type(attempt) is not DouyinUnresolvedAttempt or type(attempt.context) is not dict
            or reader_verified is not True or type(identity_before) is not dict
            or type(identity_after) is not dict or identity_before != identity_after):
        return rejected('READER_OR_IDENTITY_UNVERIFIED')
    context = attempt.context
    identity_keys = {'shop_id', 'operator_id', 'document_epoch', 'verified'}
    if (set(identity_before) != identity_keys or identity_before.get('verified') is not True
            or (identity_before.get('shop_id'), identity_before.get('operator_id'))
               != (context.get('shop_id'), context.get('operator_id'))):
        return rejected('ACCOUNT_CHANGED')
    try:
        frame = normalize_snapshot(raw, 'douyin')
        allowed = {'READ_ONLY_NATIVE_ADAPTER', 'MANUAL_INPUT_PRESENT'}
        if (frame.get('adapter_verified') is not True or frame.get('account_identity_verified') is not True
                or frame.get('account_diagnostics') or set(frame.get('diagnostics', ())) - allowed
                or tuple(frame['identity'].get(k) for k in ('shop_id', 'operator_id', 'customer_id', 'conversation_id'))
                   != tuple(context.get(k) for k in ('shop_id', 'operator_id', 'customer_id', 'conversation_id'))
                or frame['baseline'].get('document_epoch') != identity_before.get('document_epoch')):
            return rejected('FRAME_OR_SCOPE_UNVERIFIED')
        messages = frame['messages']
        model_ids = frame['baseline'].get('model_message_ids')
        message_ids = [m['message_id'] for m in messages]
        # A partial visible list cannot establish the order or absence of an
        # intervening buyer/agent message. Demand the whole verified model tail.
        if type(model_ids) is not list or len(set(message_ids)) != len(message_ids):
            return rejected('HISTORY_INCOMPLETE')
        if model_ids != message_ids:
            # The existing target reader removes only individually checked,
            # non-answer notification templates from the end. This exception
            # is valid solely for that verified reader's exact ordered suffix.
            ignored = frame['baseline'].get('ignored_notification_tail_ids')
            if (frame.get('observation_source') != 'native_sdk_target'
                    or frame.get('position_proof') != {'kind': 'native_ordered_conversation_tail'}
                    or type(ignored) is not list or not ignored or not message_ids
                    or any(type(i) is not str or not i for i in ignored)
                    or len(set(model_ids)) != len(model_ids)
                    or model_ids != message_ids + ignored
                    or frame['baseline'].get('business_tail_server_id') != message_ids[-1]):
                return rejected('HISTORY_INCOMPLETE')
        original = [i for i, m in enumerate(messages) if m['message_id'] == context.get('source_message_id')
                    and m.get('direction') == 'inbound']
        if len(original) != 1:
            return rejected('SOURCE_NOT_PRESENT')
        candidates = []
        for index, message in enumerate(messages):
            if (index > original[0] and message.get('id_kind') == 'platform'
                    and message.get('direction') == 'outbound' and message.get('kind') == 'text'
                    and message['message_id'] not in context['baseline_message_ids']
                    and hashlib.sha256(message['text'].encode('utf-8', errors='strict')).hexdigest()
                        == context['candidate_sha256']):
                candidates.append((index, message))
        if len(candidates) != 1:
            return rejected('OUTBOUND_AMBIGUOUS')
        index, outgoing = candidates[0]
        if any(m.get('direction') in {'inbound', 'outbound'} for m in messages[original[0] + 1:index]):
            return rejected('INTERVENING_CONVERSATION')
        return {'status': 'ANSWER_PRESENT', 'reason': 'MATCHING_OFFICIAL_OUTBOUND',
                'outgoing_message_id': outgoing['message_id']}
    except (ValueError, TypeError, KeyError, UnicodeError):
        return rejected('FRAME_INVALID')
