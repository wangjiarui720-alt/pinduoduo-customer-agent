"""P-001 evidence only: fresh official history; no ledger writes or sends."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from core.reception_dom import build_account_identity_script, normalize_account_identity
from core.reception_receipts import (
    PddReceiptContext, PddReceiptRead, _history_proof,
    build_pdd_receipt_reconcile_script, receipt_message_key,
)

CLI = Path(os.environ['APPDATA']) / 'npm/node_modules/agent-browser/bin/agent-browser-win32-x64.exe'
ENV = dict(os.environ, AGENT_BROWSER_SESSION='reception-audit-dy2-20261026')

def evaluate(script):
    run = subprocess.run([str(CLI), 'eval', '-b', base64.b64encode(script.encode()).decode(), '--json'],
        cwd=ROOT, env=ENV, capture_output=True, encoding='utf-8', timeout=15)
    if run.returncode:
        raise RuntimeError('owned_browser_read_failed')
    data = json.loads(run.stdout.lstrip('\ufeff'))
    if data.get('success') is not True:
        raise RuntimeError('owned_browser_read_rejected')
    return data['data']['result']

IDENTITY = ("(()=>{if(location.origin!=='https://mms.pinduoduo.com'||location.pathname!=="
    "'/chat-merchant/index.html')return null;return {account:(" + build_account_identity_script('pinduoduo')
    + "),document_epoch:String(performance.timeOrigin)}})()")

def identity():
    data = evaluate(IDENTITY)
    if type(data) is not dict:
        raise RuntimeError('owned_page_route_changed')
    account = normalize_account_identity(data['account'], 'pinduoduo')
    if account['verified'] is not True:
        raise RuntimeError('current_account_unverified')
    return dict(shop_id=account['shop_id'], operator_id=account['user_id'], document_epoch=data['document_epoch'])

def main():
    capture = json.loads((ROOT/'temp/owned-pdd-receipt-context-20261026.json').read_text('utf-8-sig'))['data']['result']
    connection = sqlite3.connect((ROOT/'runtime/reception_auto_reply.sqlite3').as_uri()+'?mode=ro', uri=True)
    candidates = []
    for raw in capture['records']:
        i,b = raw['identity'],raw['baseline']
        key = receipt_message_key(platform='pinduoduo',shop_id=i['shop_id'],customer_id=i['customer_id'],
                                  conversation_id=i['conversation_id'],source_message_id=b['latest_inbound_id'])
        row = connection.execute('select status,updated_at from reception_messages where message_key=?',(key,)).fetchone()
        if row and row[0]=='SENT_UNVERIFIED':
            candidates.append((raw,key,row[1]))
    connection.close()
    if len(candidates)!=1:
        raise RuntimeError('single_unknown_context_required')
    raw,key,ledger_at=candidates[0];i,b=raw['identity'],raw['baseline'];live=identity()
    if (live['shop_id'],live['operator_id'])!=(i['shop_id'],i['operator_id']):
        raise RuntimeError('current_account_changed')
    attempt_script=("(()=>{const a=window.__duoduo_pdd_send_attempts_v1__?.get("+
        json.dumps(raw['renderer_attempt_id'])+
        ");if(!a)return {present:false};return {present:true,status:a.status,submitted_at:a.submitted_at,"
        "attempt_keys:Object.keys(a),history_keys:Object.keys(a.history||{}),reads:a.history?.reads,"
        "history_busy:a.history?.busy,next_at:a.history?.next_at,cached_snapshot:!!a.history?.snapshot,"
        "cached_source:a.history?.snapshot?.observation_source,"
        "cached_official_id_present:!!a.history?.snapshot?.delivery_evidence?.outbound_id}})()")
    attempt=evaluate(attempt_script)
    now=time.time()
    ticket=PddReceiptRead(uuid.uuid4().hex,uuid.uuid4().hex,int(now*1000),i['shop_id'],i['operator_id'],
        i['customer_id'],live['document_epoch'],now,now+25)
    script=build_pdd_receipt_reconcile_script(ticket)
    envelope=None
    for _ in range(6):
        envelope=evaluate(script)
        if envelope.get('status')!='PENDING':break
        time.sleep(0.35)
    current=identity()
    scoped=(current==live and time.time()<ticket.expires_at and envelope.get('status')=='READY'
        and envelope.get('account_verified') is True and envelope.get('read_token')==ticket.read_token
        and envelope.get('request_id')==ticket.request_id and envelope.get('document_epoch')==ticket.document_epoch
        and envelope.get('identity')=={'shop_id':ticket.shop_id,'operator_id':ticket.operator_id})
    context=PddReceiptContext(key,None,'pinduoduo',i['shop_id'],i['operator_id'],i['customer_id'],
        i['conversation_id'],b['latest_inbound_id'],b['latest_inbound_text'],raw['candidate_text'],
        tuple(dict.fromkeys(b.get('message_ids',[])+b.get('model_message_ids',[]))),raw['submitted_at']/1000,
        b.get('document_epoch',''))
    proof=_history_proof(context,envelope.get('raw'),ticket.request_id) if scoped else None
    report={'captured_at':time.time(),'platform_read_only':True,'business_db_mode':'ro',
        'ledger_updates':0,'send_actions':0,'message_key_hash_prefix':key[:12],
        'submitted_at':raw['submitted_at']/1000,'unknown_recorded_at':ledger_at,
        'submission_to_unknown_seconds':round(ledger_at-raw['submitted_at']/1000,3),
        'original_attempt':attempt,'fresh_history_state':envelope.get('status'),
        'fresh_scope_valid':scoped,'proof_status':proof.status if proof else 'UNVERIFIED',
        'proof_reason':proof.reason if proof else 'FRESH_SCOPE_NOT_VERIFIED',
        'official_outgoing_id_present':bool(proof and proof.outgoing_message_id),
        'outgoing_id_hash':hashlib.sha256(proof.outgoing_message_id.encode()).hexdigest()[:16] if proof and proof.outgoing_message_id else None,
        'original_auto_send_attribution':'UNKNOWN_WITHOUT_SEND_ACK'}
    (ROOT/'docs/parity/evidence/p0-round2-official-history.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
    print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()
