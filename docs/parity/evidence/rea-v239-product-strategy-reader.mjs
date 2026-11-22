import {readFile,writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
const base='file:///C:/Users/Administrator/AppData/Local/npm-cache/_npx/af752b90495482d7/node_modules/rea-agents/dist/dotnet/';
const {readManagedPeLayout}=await import(base+'ManagedPeReader.js');
const {methodBody}=await import(base+'ManagedMethodBodyReader.js');
const {decodeInstructions}=await import(base+'ManagedMemberInstructionDecoder.js');
const bytes=await readFile('G:/客服软件/OneDesk AI.dll');
const hash=createHash('sha256').update(bytes).digest('hex');
if(hash!=='02f7a1c7c2c6a41698cbf8a4e3581bb21467f17ba4ad84b73f247a6eb4d4e741') throw Error('target changed');
const data=JSON.parse((await readFile(process.env.TEMP+'/onedesk239-product-strategy.json','utf8')).replace(/^\uFEFF/,''));
if(data.subject?.digest?.sha256!==hash || data.evidence_id!=='ev_bfaf0057cd5e60618b10d0dc581dfd275e0644759855ebd99a548e268455daef') throw Error('evidence does not match target');
const pe=readManagedPeLayout(bytes),results=[];
for(const method of data.normalized_result.methods.filter(m=>m.token==='0x06000f32' && m.name==='MoveNext')){
 const body=methodBody(bytes,pe,method.rva,{implFlags:method.impl_flags,flags:method.flags}).body;
 if(body.status!=='present') throw Error('body unavailable');
 const offset=body.file_offset,first=bytes[offset],header=(first&3)===2?1:(bytes.readUInt16LE(offset)>>>12)*4;
 const decoded=decodeInstructions(bytes.subarray(offset+header,offset+header+body.il_size));
 results.push({evidence_id:data.evidence_id,type:method.declaring_type,token:method.token,il_sha256:body.il_sha256,
               instruction_count:body.instruction_count,decoded_count:decoded.parsed.length,issues:decoded.issues,instructions:decoded.parsed});
}
if(results.length!==1 || results[0].instruction_count!==results[0].decoded_count || results[0].issues?.length) throw Error('incomplete or ambiguous decoding');
await writeFile('docs/parity/evidence/rea-v239-product-strategy-il-20261117.json',JSON.stringify({reader:'REA 6.7.0 static PE/CIL parsers',sha256:hash,results},null,2));
console.log(JSON.stringify(results.map(({type,token,instruction_count,decoded_count,issues})=>({type,token,instruction_count,decoded_count,issues}))));



