"""Controlled P-001 acceptance using the normal app, profiles and sender.

One verified PDD shop only. Other shops stay paused during this acceptance.
Imports only the audited original UNKNOWN context; never replays that send.
The normal durable recovery reads official history before admitting reception.
"""
import hashlib
import json
import os
import sqlite3
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from scripts.run_integrated_reception import main as integrated_main


def application_main(*, store_runtime_factory):
    from PyQt6.QtCore import QTimer
    import app

    def factory(host):
        bundle = store_runtime_factory(host)
        state = {"phase": "CREATED", "pid": os.getpid(), "started_at": time.time(),
                 "reference_auto_reply_disabled_by_user": True, "scope": "one_pinduoduo_shop",
                 "old_send_replayed": False, "build": {}}
        for relative in ("ui/reception_fleet.py", "ui/reception_auto_reply.py", "ui/reception_receipt_recovery.py",
                         "ui/reception_store_production.py", "ui/reception_store_source.py", "ui/reception_native_input.py", "core/reception_fleet.py", "core/reception_receipts.py", "core/reception_pdd_receipt_reconcile.js"):
            state["build"][relative] = hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
        destination = ROOT / 'docs/parity/evidence/p0-source-diagnostic-live.json'

        def publish(phase, **fields):
            state.update(phase=phase, updated_at=time.time(), **fields)
            destination.write_text(json.dumps(state, ensure_ascii=False, indent=2), 'utf-8')

        def setup():
            try:
                host._fleet_start_timer.stop()
                records = host.registry.list_sessions()
                host.fleet.pause([row['session_id'] for row in records])
                candidates = [row for row in records if row.get('platform') == 'pinduoduo']
                if len(candidates) != 1:
                    publish('BLOCKED', reason='ONE_PDD_BINDING_REQUIRED')
                    return
                sid = candidates[0]['session_id']
                recovery = bundle.controller._receipt_recovery
                if recovery is None:
                    publish('BLOCKED', reason='DURABLE_RECOVERY_UNAVAILABLE')
                    return
                capture = json.loads((ROOT / 'temp/owned-pdd-receipt-context-20261026.json').read_text('utf-8-sig'))['data']['result']
                holder = {'receipt': None, 'imported': False, 'done': False}
                timer = QTimer(host)
                host._parity_acceptance_timer = timer
                timer.setInterval(1000)

                def step():
                    if host._disposed or holder['done']:
                        timer.stop()
                        return
                    if time.time() - state['started_at'] > 180:
                        timer.stop()
                        publish('BLOCKED', reason='IDENTITY_OR_RECEIPT_TIMEOUT')
                        return
                    current = host.registry.get(sid) or {}
                    if (host.account_states.get(sid) != 'verified' or current.get('identity_verified') is not True
                            or host.page_states.get(sid, ('',))[0] != 'ready'):
                        publish('WAIT_IDENTITY')
                        return
                    try:
                        if not holder['imported']:
                            from core.reception_receipts import receipt_message_key
                            matching = []
                            for raw in capture['records']:
                                identity, baseline = raw['identity'], raw['baseline']
                                if (identity['shop_id'], identity['operator_id']) != (current.get('shop_id'), current.get('user_id')):
                                    continue
                                key = receipt_message_key(platform='pinduoduo', shop_id=identity['shop_id'],
                                    customer_id=identity['customer_id'], conversation_id=identity['conversation_id'],
                                    source_message_id=baseline['latest_inbound_id'])
                                if key.startswith('bf97c98e02cf'):
                                    matching.append((key, raw))
                            if len(matching) != 1:
                                raise ValueError('ORIGINAL_CONTEXT_SCOPE_CHANGED')
                            key, original = matching[0]
                            record = recovery.store.register_recovery(original, captured_identity={
                                'shop_id': current['shop_id'], 'operator_id': current['user_id']})
                            if record is None:
                                # Recovery can finish before this timer callback
                                # after restart. Reuse only its exact durable proof.
                                with sqlite3.connect((ROOT / 'runtime/reception_auto_reply.sqlite3').as_uri() + '?mode=ro', uri=True) as db:
                                    row = db.execute("SELECT receipt_id FROM reception_receipts_v1 WHERE message_key=? AND state='CONFIRMED'", (key,)).fetchone()
                                record = recovery.store.get(row[0]) if row else None
                                if record is None:
                                    raise ValueError('ORIGINAL_LEDGER_NOT_UNKNOWN')
                            holder.update(receipt=record.receipt_id, imported=True)
                            publish('WAIT_OFFICIAL_HISTORY', original_context_imported=True)
                            return
                        receipt = recovery.store.get(holder['receipt'])
                        if receipt.state != 'CONFIRMED':
                            publish('WAIT_OFFICIAL_HISTORY', recovery_phase=recovery.phase, recovery_reason=recovery.reason)
                            return
                        # This is an explicitly authorized fresh acceptance run,
                        # not an old receipt's permission to restart reception.
                        holder['done'] = True
                        timer.stop()
                        publish('ORIGINAL_ANSWER_PRESENT', original_outgoing_id_present=bool(receipt.outgoing_message_id),
                                original_send_attribution='UNKNOWN_WITHOUT_SEND_ACK')
                        host.fleet.start([sid])
                        publish('PDD_RECEPTION_REQUESTED')
                        def inspect_background():
                            browser = host.browsers.get(sid)
                            if browser is None or host._disposed: return
                            page = browser.view.page()
                            started = time.monotonic()
                            visible_before = page.isVisible()
                            def observed(raw):
                                publish('PDD_RECEPTION_REQUESTED', background_probe={
                                    'elapsed_ms': round((time.monotonic()-started)*1000),
                                    'page_visible_before': visible_before,
                                    'widget_visible_after': browser.view.isVisible(),
                                    'page_visible_after': page.isVisible(),
                                    'result': raw, 'send_actions': 0})
                            bundle.controller.transport._pdd_read(page,
                                "({route_ok:location.origin==='https://mms.pinduoduo.com'&&location.pathname==='/chat-merchant/index.html',visibility:document.visibilityState})", observed)
                        QTimer.singleShot(12000, inspect_background)
                    except Exception as error:
                        timer.stop()
                        publish('BLOCKED', reason='RECEIPT_ACCEPTANCE_FAILED', error_type=type(error).__name__)

                timer.timeout.connect(step)
                timer.start()
                publish('WAIT_IDENTITY', paused_shop_count=len(records))
            except Exception as error:
                publish('BLOCKED', reason='ACCEPTANCE_SETUP_FAILED', error_type=type(error).__name__)

        QTimer.singleShot(0, setup)
        return bundle

    return app.main(store_runtime_factory=factory)


if __name__ == '__main__':
    raise SystemExit(integrated_main(application_main=application_main))
