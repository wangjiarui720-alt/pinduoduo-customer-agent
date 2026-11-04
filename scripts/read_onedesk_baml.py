"""Bounded structural BAML reader, no WPF object construction or target code.

Record framing follows ILSpy BamlRecords.cs (MIT). Unsupported records stop
the file; unresolved known IDs/custom serializers are retained, not guessed.
"""
from pathlib import Path
import json
import struct

ROOT=Path(__file__).resolve().parents[1]/'temp/onedesk-rea/visual-20261026'
FIXED={1:6,2:0,3:3,4:0,7:2,8:0,9:2,10:0,11:2,12:0,13:2,14:0,
       26:0,33:4,34:4,35:6,37:4,39:9,40:9,41:0,42:0,43:0,44:2,
       45:4,46:2,48:3,49:0,50:2,53:8,54:4,55:3,56:4}
SIZED={5,6,15,16,17,18,20,25,27,28,29,30,31,32,36,38,51,52}
KNOWN={27:'Control.FontFamily',28:'Control.FontSize',31:'Control.FontWeight',32:'Control.Foreground',
       47:'Height',49:'Margin',50:'MaxHeight',51:'MaxWidth',52:'MinHeight',53:'MinWidth',54:'Name',57:'Width',
       13:'ColumnDefinition.Width',61:'Grid.Column',62:'Grid.ColumnSpan',63:'Grid.Row',64:'Grid.RowSpan'}


class Reader:
    def __init__(self,data):self.data,self.pos=data,0
    def take(self,n):
        assert 0<=n<=len(self.data)-self.pos
        value=self.data[self.pos:self.pos+n];self.pos+=n;return value
    def u16(self):return struct.unpack('<H',self.take(2))[0]
    def var(self):
        value=0
        for shift in range(0,35,7):
            b=self.take(1)[0];value|=(b&127)<<shift
            if not b&128:return value
        raise ValueError('bad_varint')
    def string(self):return self.take(self.var()).decode('utf-8')


def decode(path):
    r=Reader(path.read_bytes());assert r.take(16)==bytes.fromhex('0c0000004d005300420041004d004c00')
    assert r.take(12)==bytes.fromhex('000060000000600000006000')
    attrs,types,strings,records={},{},{},[]
    while r.pos<len(r.data):
        offset=r.pos;kind=r.take(1)[0]
        if kind in SIZED:
            start=r.pos;size=r.var();raw=r.take(size-(r.pos-start))
        elif kind in FIXED:raw=r.take(FIXED[kind])
        else:raise ValueError(f'unsupported_record_{kind}_at_{offset}')
        p=Reader(raw);record={'offset':offset,'kind':kind}
        if kind==31:
            key=p.u16();owner=p.u16();p.take(1);attrs[key]={'name':p.string(),'owner':owner}
        elif kind in (29,30):
            key=p.u16();p.u16();types[key]=p.string()
        elif kind==32:
            key=p.u16();strings[key]=p.string()
        elif kind in (3,48):record['type_id']=p.u16()
        elif kind in (5,36):record.update(attribute_id=p.u16(),value=p.string())
        elif kind==6:record.update(attribute_id=p.u16(),serializer=p.u16(),raw=p.take(len(raw)-4).hex())
        elif kind in (16,17):record['text']=p.string()
        elif kind==35:record.update(attribute_id=p.u16(),extension=p.u16(),value_id=p.u16())
        elif kind==38:record.update(key_id=p.u16(),deferred_offset=struct.unpack('<I',p.take(4))[0])
        records.append(record)
        if len(records)>100000:raise ValueError('record_limit')
    def attr(key):return attrs.get(key,{}).get('name',KNOWN.get(65536-key,f'known:{65536-key}'))
    for record in records:
        if 'attribute_id' in record:record['attribute']=attr(record['attribute_id'])
        if 'type_id' in record:record['type']=types.get(record['type_id'],f'known:{65536-record["type_id"]}')
        if 'key_id' in record:record['key']=strings.get(record['key_id'])
    return {'complete_record_framing':True,'attributes':attrs,'types':types,'strings':strings,'records':records}


if __name__=='__main__':
    index=[];out=ROOT/'decoded';out.mkdir(exist_ok=True)
    for path in sorted((ROOT/'resources').rglob('*.baml')):
        relative=str(path.relative_to(ROOT/'resources')).replace('\\','/')
        try:
            value=decode(path)
            (out/(relative.replace('/','__')+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf-8')
            index.append({'resource':relative,'records':len(value['records']),'status':'framed'})
        except Exception as e:index.append({'resource':relative,'status':'unresolved','reason':str(e)})
    (ROOT/'baml-coverage.json').write_text(json.dumps(index,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(index,ensure_ascii=False))
