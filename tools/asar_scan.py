# -*- coding: utf-8 -*-
"""扫描 Electron app.asar（无需 npm）：列出文件、抽取指定文件、检索关键字。"""
import json, struct, sys, os, re

def load(path):
    f = open(path, 'rb')
    # asar: 4B uint32 = 4 (size pickle), 4B header pickle size, 4B json len, 4B json str len, json
    f.read(4)
    hdr_size = struct.unpack('<I', f.read(4))[0]
    json_len = struct.unpack('<I', f.read(4))[0]
    struct.unpack('<I', f.read(4))[0]
    raw = f.read(json_len + 3).decode('utf-8', 'ignore')
    header, _ = json.JSONDecoder().raw_decode(raw)
    base = 8 + hdr_size
    return f, header, base

def walk(node, prefix=''):
    for name, info in node.get('files', {}).items():
        p = prefix + '/' + name
        if 'files' in info:
            yield from walk(info, p)
        else:
            yield p, info

def read_file(f, base, info):
    f.seek(base + int(info['offset']))
    return f.read(int(info['size']))

if __name__ == '__main__':
    ap = sys.argv[1]
    outdir = sys.argv[2] if len(sys.argv) > 2 else ''
    kw = sys.argv[3:] if len(sys.argv) > 3 else []
    f, header, base = load(ap)
    files = list(walk(header))
    print('files=%d base=%d' % (len(files), base))
    for p, info in files[:0]:
        pass
    total = sum(int(i['size']) for _, i in files)
    print('raw_bytes=%.1fMB' % (total / 1048576.0))
    js = [(p, i) for p, i in files if p.lower().endswith(('.js', '.json'))]
    print('js/json files=%d' % len(js))
    for p, i in sorted(js, key=lambda x: -int(x[1]['size']))[:12]:
        print('  %8d %s' % (int(i['size']), p))
    if kw:
        pat = re.compile('|'.join(kw).encode())
        print('--- keyword hits ---')
        for p, i in files:
            if int(i['size']) > 8_000_000:
                continue
            data = read_file(f, base, i)
            hits = pat.findall(data)
            if hits:
                from collections import Counter
                c = Counter(h.decode('utf-8', 'ignore') for h in hits)
                print('  %-60s %s' % (p, dict(c)))
    if outdir:
        os.makedirs(outdir, exist_ok=True)
        for p, i in js:
            if int(i['size']) > 12_000_000:
                continue
            dst = os.path.join(outdir, p.strip('/').replace('/', '__'))
            with open(dst, 'wb') as o:
                o.write(read_file(f, base, i))
        print('extracted to', outdir)
