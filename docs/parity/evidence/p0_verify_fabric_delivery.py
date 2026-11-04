"""Fresh independent official-history check; no sends or ledger writes."""
import runpy,json,time,uuid,sqlite3,hashlib
from pathlib import Path
from core.reception_receipts import PddReceiptContext,PddReceiptRead,_history_proof,build_pdd_receipt_reconcile_script
ROOT=Path(__file__).resolve().parents[3]
p=runpy.run_path(str(ROOT/'docs/parity/evidence/p0_readonly_probe.py'))
p['ENV']['AGENT_BROWSER_SESSION']='pdd-tail-live-20261026'
with sqlite3.connect((ROOT/'runtime/reception_auto_reply.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
 rows=db.execute("SELECT r.context_json,r.state,r.created_at,r.submitted_at,m.status,m.updated_at FROM reception_receipts_v1 r JOIN reception_messages m ON m.message_key=r.message_key WHERE r.message_key LIKE ? ORDER BY r.created_at DESC LIMIT 1",("aca27ecedd32%",)).fetchall()
results=[]
for context_json,state,created,submitted,status,updated in rows:
 raw=json.loads(context_json);raw['baseline_message_ids']=tuple(raw['baseline_message_ids']);context=PddReceiptContext(**raw)
 live=p['identity']()
 assert (live['shop_id'],live['operator_id'],live['document_epoch'])==(context.shop_id,context.operator_id,context.baseline_document_epoch)
 now=time.time();ticket=PddReceiptRead(uuid.uuid4().hex,uuid.uuid4().hex,int(now*1000),context.shop_id,context.operator_id,context.customer_id,live['document_epoch'],now,now+25)
 script=build_pdd_receipt_reconcile_script(ticket)
 for _ in range(8):
  envelope=p['evaluate'](script)
  if envelope.get('status')!='PENDING':break
  time.sleep(.3)
 scoped=(p['identity']()==live and time.time()<ticket.expires_at and envelope.get('status')=='READY' and envelope.get('account_verified') is True and envelope.get('read_token')==ticket.read_token and envelope.get('request_id')==ticket.request_id and envelope.get('document_epoch')==ticket.document_epoch and envelope.get('identity')=={'shop_id':ticket.shop_id,'operator_id':ticket.operator_id})
 proof=_history_proof(context,envelope.get('raw'),ticket.request_id) if scoped else None
 binding=json.dumps({'source':context.source_message_id,'buyer':context.customer_id,'shop':context.shop_id,'operator':context.operator_id,'candidate':context.candidate_text},ensure_ascii=True)
 script="""(()=>{const b=BINDING,m=window.__duoduo_pdd_send_attempts_v1__;const a=m instanceof Map?[...m.values()].filter(x=>x&&x.baseline?.latest_inbound_id===b.source&&x.identity?.customer_id===b.buyer&&x.identity?.shop_id===b.shop&&x.identity?.operator_id===b.operator&&x.text===b.candidate):[];if(a.length!==1)return {matches:a.length};const x=a[0],h=x.history?.snapshot;return {matches:1,status:x.status,input_method:x.input_method,submitted_at:x.submitted_at,cached_snapshot:!!h,observation_source:h?.observation_source,outgoing_matches_fresh:h?.delivery_evidence?.outbound_id===OUTGOING,history_reads:x.history?.reads};})()""".replace('BINDING',binding).replace('OUTGOING',json.dumps(proof.outgoing_message_id if proof else None))
 attempt=p['evaluate'](script)
 results.append({'key_prefix':context.message_key[:12],'source_summary':context.source_text if not context.source_text.startswith('http') else '<product URL, query redacted>','candidate_text':context.candidate_text,'ledger_state':status,'receipt_state':state,'created_at':created,'submitted_at':submitted,'ledger_confirmed_at':updated,'submission_to_confirmation_seconds':round(updated-submitted,3) if submitted else None,'scope_verified':scoped,'proof_status':proof.status if proof else 'UNVERIFIED','proof_reason':proof.reason if proof else 'SCOPE_UNVERIFIED','outgoing_id_present':bool(proof and proof.outgoing_message_id),'outgoing_id_hash':hashlib.sha256(proof.outgoing_message_id.encode()).hexdigest()[:16] if proof and proof.outgoing_message_id else None,'original_attempt':attempt})
report={'at':time.time(),'checks':results,'send_actions':0,'ledger_writes':0}
(ROOT/'docs/parity/evidence/pdd-fabric-delivery-confirmed.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(report,ensure_ascii=False))
