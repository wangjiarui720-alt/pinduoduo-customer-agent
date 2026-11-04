'use strict';
// Pure bounded binary metadata. No filesystem, network, platform or sending API.
// Failure intentionally clears legacy paths; codec.format retains independent structural progress.
const zlib=require('node:zlib');
const LIMITS=Object.freeze({frame:262144,inflated:1048576,fields:4096,operations:2000000,metadata:128,keyBytes:128,contentBytes:16000});
const PATHS=Object.freeze([Object.freeze([8,6,500,5]),Object.freeze([6,2041,1,2])]);
const KEYS=Object.freeze(['s:client_message_id','sender_role','security_conversation_id','security_biz_conversation_id',
  'conversationId','pigeon_cid','talk_id','sender','receiver_id','security_sender_id','security_receiver_id','shop_id']);
const UTF8=new TextDecoder('utf-8',{fatal:true});
const row=path=>({path:path.join('/'),components_found:0,found:false,endpoint_fields:0,content_nonempty:null,
  metadata_entries:0,metadata_duplicate_keys:false,unknown_metadata_key_count:0,
  known_key_presence:Object.fromEntries(KEYS.map(k=>[k,false]))});
const result=()=>({schema_version:1,source:'onedesk_binary_layout_metadata',readonly:true,values_redacted:true,
  can_schedule:false,official_id_verified:false,status:'UNVERIFIED',diagnostics:[],
  header:{frame_size:0,heuristic_recognized:false,payload_offset:0,payload_offset_fallback:false,compression_code:null,decompressed_size:0},
  paths:PATHS.map(row)});
function inspectBinaryMetadata(input){
  const out=result();
  const fail=code=>{out.status='UNVERIFIED';out.diagnostics=[code];out.paths=PATHS.map(row);return out;};
  if(!Buffer.isBuffer(input))return fail('INPUT_INVALID');
  out.header.frame_size=Math.min(input.length,LIMITS.frame+1);
  if(input.length>LIMITS.frame)return fail('FRAME_LIMIT');
  if(input.length<10)return fail('FRAME_TOO_SHORT');
  let payload=input;
  if(input.length>20){
    const declared=input.readInt32BE(0);
    if(declared>0&&declared<=input.length+100&&declared>=input.length-100){
      out.header.heuristic_recognized=true;
      let offset=input.readInt16BE(4);
      if(offset<=0||offset>=input.length){offset=16;out.header.payload_offset_fallback=true;}
      out.header.payload_offset=offset;
      out.header.compression_code=input.readInt16BE(6);
      payload=input.subarray(offset);
    }
  }
  try{
    // Unlike the legacy permissive catch, decompression failure stays unknown.
    if(out.header.compression_code===2)payload=zlib.inflateSync(payload,{maxOutputLength:LIMITS.inflated});
    else if(out.header.compression_code===3)payload=zlib.brotliDecompressSync(payload,{maxOutputLength:LIMITS.inflated});
  }catch(_){return fail('DECOMPRESSION_UNVERIFIED');}
  if(payload.length>LIMITS.inflated)return fail('DECOMPRESSED_LIMIT');
  out.header.decompressed_size=payload.length;
  const budget={fields:0,operations:0};
  const tick=n=>{budget.operations+=n;if(budget.operations>LIMITS.operations)throw 'OPERATION_LIMIT';};
  function varint(buf,state){
    let value=0n;
    for(let n=0;n<10;n++){
      tick(1);if(state.at>=buf.length)throw 'PROTOBUF_INVALID';
      const byte=buf[state.at++];
      if(n===9&&byte>1)throw 'PROTOBUF_INVALID';
      value|=BigInt(byte&127)<<BigInt(7*n);
      if(!(byte&128))return value;
    }
    throw 'PROTOBUF_INVALID';
  }
  function fields(buf){
    const values=[],state={at:0};
    while(state.at<buf.length){
      tick(1);if(++budget.fields>LIMITS.fields)throw 'FIELD_LIMIT';
      const tag=varint(buf,state),number=Number(tag>>3n),wire=Number(tag&7n);
      if(!number||number>536870911)throw 'PROTOBUF_INVALID';
      let data=null;
      if(wire===0)varint(buf,state);
      else if(wire===1||wire===5){const n=wire===1?8:4;if(buf.length-state.at<n)throw 'PROTOBUF_INVALID';state.at+=n;}
      else if(wire===2){
        const length=varint(buf,state);
        if(length>BigInt(buf.length-state.at))throw 'PROTOBUF_INVALID';
        const n=Number(length);data=buf.subarray(state.at,state.at+n);state.at+=n;
      }else throw 'PROTOBUF_WIRE_UNVERIFIED';
      values.push({number,wire,data});
    }
    return values;
  }
  function text(bytes,limit){
    if(!Buffer.isBuffer(bytes)||bytes.length>limit)return null;
    tick(bytes.length);
    try{return UTF8.decode(bytes);}catch(_){return null;}
  }
  try{
    for(let index=0;index<PATHS.length;index++){
      const r=out.paths[index];let current=payload;
      for(const number of PATHS[index]){
        const next=fields(current).find(f=>f.number===number&&f.wire===2);
        if(!next){current=null;break;}
        r.components_found++;current=next.data;
      }
      if(current===null)continue;
      r.found=true;
      const endpoint=fields(current);r.endpoint_fields=endpoint.length;
      const content=endpoint.find(f=>f.number===8&&f.wire===2);
      if(content){const value=text(content.data,LIMITS.contentBytes);r.content_nonempty=value===null?null:value.length>0;}
      else r.content_nonempty=false;
      const seen=new Set();
      for(const f of endpoint){
        if(f.number!==9||f.wire!==2)continue;
        if(++r.metadata_entries>LIMITS.metadata)throw 'METADATA_LIMIT';
        const pair=fields(f.data),keyField=pair.find(p=>p.number===1&&p.wire===2);
        const key=keyField?text(keyField.data,LIMITS.keyBytes):null;
        if(key===null||!key){r.unknown_metadata_key_count++;continue;}
        if(seen.has(key))r.metadata_duplicate_keys=true;
        seen.add(key);
        if(Object.prototype.hasOwnProperty.call(r.known_key_presence,key))r.known_key_presence[key]=true;
        else r.unknown_metadata_key_count++;
        // Never export the key's arbitrary text or field-2 value/ID.
      }
    }
    if(!out.paths.some(p=>p.found))return fail('SCHEMA_PATH_NOT_FOUND');
    out.status='METADATA_READ';return out;
  }catch(code){
    return fail(['OPERATION_LIMIT','FIELD_LIMIT','PROTOBUF_INVALID','PROTOBUF_WIRE_UNVERIFIED','METADATA_LIMIT'].includes(code)?code:'READ_FAILED');
  }
}
module.exports={inspectBinaryMetadata,LIMITS,PATHS,KEYS};
