"""Decode .NET resource containers as bytes, without CLR deserialization."""
from pathlib import Path
import hashlib
import io
import json
import struct
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'temp/onedesk-rea/visual-20261026'
data = (OUT / 'OneDesk AI.g.resources').read_bytes()
pos = 0


def number():
    global pos
    value = struct.unpack_from('<I', data, pos)[0]
    pos += 4
    return value


def varint():
    global pos
    result = 0
    for shift in range(0, 35, 7):
        value = data[pos]; pos += 1
        result |= (value & 127) << shift
        if not value & 128: return result
    raise ValueError('invalid_varint')


def string(encoding='utf-8'):
    global pos
    length = varint()
    assert 0 <= length <= len(data) - pos
    value = data[pos:pos+length].decode(encoding)
    pos += length
    return value


assert number() == 0xBEEFCACE
assert number() == 1
header_length = number(); pos += header_length
assert number() == 2
count, type_count = number(), number()
assert count < 4096 and type_count < 256
for _ in range(type_count): string()
pos = (pos + 7) // 8 * 8
pos += count * 4
offsets = [number() for _ in range(count)]
data_offset = number(); names_offset = pos
rows = []
for offset in offsets:
    pos = names_offset + offset
    name = string('utf-16-le')
    entry_offset = number()
    pos = data_offset + entry_offset
    kind = varint()
    assert kind in (32, 33), (name, kind)
    length = number()
    assert 0 <= length <= len(data) - pos
    raw = data[pos:pos+length]
    destination = (OUT / 'resources' / name).resolve()
    assert destination.is_relative_to((OUT/'resources').resolve())
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(raw)
    row = {'name':name,'length':length,'sha256':hashlib.sha256(raw).hexdigest()}
    if destination.suffix.lower() in {'.png','.jpg','.jpeg','.gif','.ico','.bmp'}:
        try:
            with Image.open(io.BytesIO(raw)) as image:
                row.update(width=image.width,height=image.height,format=image.format)
        except Exception: row['image_decode']='unsupported'
    rows.append(row)
existing = []
by_hash = {r['sha256']:r['name'] for r in rows}
for p in sorted((ROOT/'icon/onedesk_icons').glob('*')):
    if p.is_file():
        existing.append({'file':p.name,'exact_resource_match':by_hash.get(hashlib.sha256(p.read_bytes()).hexdigest())})
report = {'resource_count':count,'resources':sorted(rows,key=lambda r:r['name']),
          'existing_icon_matches':existing,'target_executed':False}
(OUT/'visual-resource-index.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps({'resources':count,'images':sum('width' in r for r in rows),
    'baml':sum(r['name'].endswith('.baml') for r in rows),
    'existing_icons':len(existing),'exact_matches':sum(bool(r['exact_resource_match']) for r in existing),
    'font_files':[r['name'] for r in rows if r['name'].endswith(('.ttf','.otf','.woff','.woff2'))]},ensure_ascii=False))
