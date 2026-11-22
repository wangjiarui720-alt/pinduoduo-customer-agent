import { readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
const base='file:///C:/Users/Administrator/AppData/Local/npm-cache/_npx/af752b90495482d7/node_modules/rea-agents/dist/dotnet/';
const {readManagedPeLayout}=await import(base+'ManagedPeReader.js');
const b=await readFile('G:/客服软件/OneDesk AI.dll');
if(createHash('sha256').update(b).digest('hex')!=='02f7a1c7c2c6a41698cbf8a4e3581bb21467f17ba4ad84b73f247a6eb4d4e741') throw Error('target changed');
const pe=readManagedPeLayout(b), r=pe.cli.resources;
const start=pe.rvaToOffset(r.rva,r.size,'cli.resources')+0;
const len=b.readUInt32LE(start);
if(len!==31747674) throw Error('resource length mismatch');
const data=b.subarray(start+4,start+4+len);
if(createHash('sha256').update(data).digest('hex')!=='619317dc5b66e67edb22325e30f850b2d5aaf0786f7cad4d79fbce315b563e8c') throw Error('resource hash mismatch');
await writeFile(process.env.TEMP+'/codex-onedesk-v239.resources',data);
console.log('Verified resource container copied to temporary storage');

