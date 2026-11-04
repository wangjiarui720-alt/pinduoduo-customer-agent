// REA static metadata/resource extraction; never loads or executes OneDesk.
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import path from 'node:path';
const rea='file:///C:/Users/Administrator/AppData/Local/npm-cache/_npx/af752b90495482d7/node_modules/rea-agents/dist/dotnet/';
const {inspectManagedArtifactBytes}=await import(rea+'ManagedArtifactInspector.js');
const {readManagedPeLayout}=await import(rea+'ManagedPeReader.js');
const {readManagedResourceDirectory}=await import(rea+'ManagedMetadataInventory.js');
const input='G:/客服软件/OneDesk AI.dll',out='temp/onedesk-rea/visual-20261026';
const bytes=await readFile(input),hash=b=>createHash('sha256').update(b).digest('hex');
const sha=hash(bytes),pe=readManagedPeLayout(bytes),directory=readManagedResourceDirectory(pe,[]);
const inspection=inspectManagedArtifactBytes(bytes,{path:input,sha256:sha});
await mkdir(out,{recursive:true});
const resources=[];
for(const r of inspection.resources){
 if(!r.embedded||!r.name.endsWith('.g.resources'))continue;
 const start=directory.offset+r.declared_offset,n=bytes.readUInt32LE(start);
 if(n<0||start+4+n>directory.offset+directory.size)throw Error('invalid_resource_bounds');
 const data=bytes.subarray(start+4,start+4+n),name=path.basename(r.name);
 await writeFile(path.join(out,name),data);
 resources.push({name,bytes:n,sha256:hash(data)});
}
await writeFile(path.join(out,'rea-visual-provenance.json'),JSON.stringify({source:input,sha256:sha,
 provider:'REA managed static reader',target_executed:false,resources},null,2));
console.log(JSON.stringify({sha256:sha,resources}));
