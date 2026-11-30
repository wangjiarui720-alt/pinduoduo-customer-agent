"""Pure, conservative comparison for a separately verified owned reader.

The caller independently verifies reader ownership and account identity on
both sides of the read. The outgoing message proves presence only.
"""
import hashlib

from core.reception_dom import normalize_snapshot
from core.reception_douyin_attempts import DouyinUnresolvedAttempt, _valid_dispatch_nonce, _valid_id


def _receipt_outgoing_id(context, identity, receipt):
    nonce = context.get('dispatch_nonce')
    if (not _valid_dispatch_nonce(nonce) or identity['document_epoch'] != context['document_epoch']
            or type(receipt) is not dict or set(receipt) != {'dispatch_nonce', 'outgoing_message_id'}
            or receipt['dispatch_nonce'] != nonce or not _valid_id(receipt['outgoing_message_id'])):
        return None
    return receipt['outgoing_message_id']


def _tail_strictly_after(source_id, message_ids):
    ids = [source_id, *message_ids]
    if (not message_ids or any(type(item) is not str or not item.isascii()
            or not item.isdecimal() or item.startswith('0') for item in ids)):
        return False
    order = [int(item) for item in ids]
    return all(earlier < later for earlier, later in zip(order, order[1:]))


def assess_answer_presence(attempt, raw, identity_before, identity_after, *,
                           reader_verified=False, sdk_receipt=None):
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
                or frame.get('render_pending') is not False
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
        position = frame.get('position_proof')
        native_ordered_tail = (
            frame.get('observation_source') == 'native_sdk_target'
            and type(position) is dict and position.get('kind') == 'native_ordered_conversation_tail'
            and not set(position) - {'kind', 'verified_sender_history'}
            and position.get('verified_sender_history', True) is True
        )
        if model_ids != message_ids:
            # The existing target reader removes only individually checked,
            # non-answer notification templates from the end. This exception
            # is valid solely for that verified reader's exact ordered suffix.
            ignored = frame['baseline'].get('ignored_notification_tail_ids')
            if (not native_ordered_tail
                    or type(ignored) is not list or not ignored or not message_ids
                    or any(type(i) is not str or not i for i in ignored)
                    or len(set(model_ids)) != len(model_ids)
                    or model_ids != message_ids + ignored
                    or frame['baseline'].get('business_tail_server_id') != message_ids[-1]):
                return rejected('HISTORY_INCOMPLETE')
        source_id = context['source_message_id']
        sdk_outgoing_id = _receipt_outgoing_id(context, identity_before, sdk_receipt)
        durable_sdk_id = attempt.sdk_outgoing_message_id
        if durable_sdk_id is not None:
            if (not _valid_dispatch_nonce(context.get('dispatch_nonce')) or not _valid_id(durable_sdk_id)
                    or durable_sdk_id in context['baseline_message_ids']
                    or sdk_outgoing_id is not None and sdk_outgoing_id != durable_sdk_id):
                return rejected('SDK_RECEIPT_CONFLICT')
            sdk_outgoing_id = durable_sdk_id

        def matches_candidate(message):
            return (message.get('id_kind') == 'platform' and message.get('direction') == 'outbound'
                    and message.get('kind') == 'text' and message['message_id'] not in context['baseline_message_ids']
                    and hashlib.sha256(message['text'].encode('utf-8', errors='strict')).hexdigest()
                        == context['candidate_sha256'])

        original = [i for i, m in enumerate(messages) if m['message_id'] == source_id
                    and m.get('direction') == 'inbound']
        if len(original) != 1:
            # A bound SDK receipt can identify the original send even when
            # the independently verified history window has moved forward.
            if (sdk_outgoing_id and native_ordered_tail and frame.get('read_only') is True
                    and _tail_strictly_after(source_id, model_ids)
                    and any(m['message_id'] == sdk_outgoing_id and matches_candidate(m) for m in messages)):
                return {'status': 'ANSWER_PRESENT', 'reason': 'MATCHING_OFFICIAL_SDK_OUTBOUND_AFTER_TRIM',
                        'outgoing_message_id': sdk_outgoing_id, 'sdk_attribution_verified': True}
            return rejected('SOURCE_NOT_PRESENT')
        candidates = [(index, message) for index, message in enumerate(messages)
                      if index > original[0] and matches_candidate(message)]
        if len(candidates) > 1 and sdk_outgoing_id is not None:
            # Text can repeat after delivery. Only this reservation's bound
            # SDK identifier can disambiguate it, and ordering still applies.
            candidates = [(index, message) for index, message in candidates
                          if message['message_id'] == sdk_outgoing_id]
        if not candidates:
            return rejected('OUTBOUND_MISSING')
        if len(candidates) != 1:
            return rejected('OUTBOUND_AMBIGUOUS')
        index, outgoing = candidates[0]
        if any(m.get('direction') == 'inbound' or (m.get('direction') == 'outbound'
                and not (context.get('official_pending') is True
                         and m['message_id'] in context['baseline_message_ids']))
               for m in messages[original[0] + 1:index]):
            return rejected('INTERVENING_CONVERSATION')
        result = {'status': 'ANSWER_PRESENT', 'reason': 'MATCHING_OFFICIAL_OUTBOUND',
                  'outgoing_message_id': outgoing['message_id']}
        if sdk_outgoing_id == outgoing['message_id']:
            result['sdk_attribution_verified'] = True
        return result
    except (ValueError, TypeError, KeyError, UnicodeError):
        return rejected('FRAME_INVALID')
