import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
const base='file:///C:/Users/Administrator/AppData/Local/npm-cache/_npx/af752b90495482d7/node_modules/rea-agents/dist/dotnet/';
const {readManagedPeLayout}=await import(base+'ManagedPeReader.js');
const {readManagedMetadataLayout}=await import(base+'ManagedMetadataLayout.js');
const {metadataRowCursor,readMetadataString}=await import(base+'ManagedMetadataHeaps.js');
const {readTypeMemberListFacts}=await import(base+'ManagedTypeMemberLists.js');
const {memberDeclaringTypeRowLookup}=await import(base+'ManagedMemberOwnership.js');
const {methodBody}=await import(base+'ManagedMethodBodyReader.js');
const {decodeInstructions}=await import(base+'ManagedMemberInstructionDecoder.js');
const b=await readFile('G:/客服软件/OneDesk AI.dll');
const hash=createHash('sha256').update(b).digest('hex');
if(hash!=='ba86ae7cecb8c3e99355b0ce95cecb24ea04254290fb25af8b415af4ecf88db9') throw Error('target changed');
const pe=readManagedPeLayout(b), c=pe.cli;
const m=readManagedMetadataLayout(b,pe.rvaToOffset(c.metadata.rva,c.metadata.size,'cli.metadata'),c.metadata.size);
const facts=readTypeMemberListFacts(b,m); const owner=memberDeclaringTypeRowLookup(b,m,6,facts)(0x0ed9);
const hits=[]; let errors=0;
for(let row=1; row<=m.table(2).rowCount; row++) {
  try { const q=metadataRowCursor(b,m,2,row); q.readUInt32(); const n=readMetadataString(b,m,q.readIndex(m.stringIndexSize),m.strings.size); const ns=readMetadataString(b,m,q.readIndex(m.stringIndexSize),m.strings.size); if(row>=565 && row<=581) hits.push({row,name:ns?ns+'.'+n:n}); } catch { errors++; }
}
const q=metadataRowCursor(b,m,6,0x0ed9), rva=q.readUInt32(), implFlags=q.readUInt16(), flags=q.readUInt16();
const body=methodBody(b,pe,rva,{implFlags,flags}).body;
const first=b[body.file_offset], header=(first&3)===2?1:(b.readUInt16LE(body.file_offset)>>>12)*4;
const il=decodeInstructions(b.subarray(body.file_offset+header,body.file_offset+header+body.il_size));
console.log(JSON.stringify({sha256:hash,rows:m.table(2).rowCount,errors,owner,instruction_count:body.instruction_count,il}));
