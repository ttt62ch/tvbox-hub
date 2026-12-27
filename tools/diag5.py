# -*- coding: utf-8 -*-
import sys, io, json, re, base64
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

print('=== 1) load_json 宽容解析是否能救 jk9 / pastebin ===')
for u in ['https://kjsc0310.github.io/tvy/jk9.json', 'https://pastebin.com/raw/gtbKvnE1']:
    st, body, ct, ms, err = T.fetch(u, timeout=15)
    t = T.decode(body)
    try:
        j = T.load_json(t)
        print('  %-50s load_json OK sites=%d' % (u[-50:], len(j.get('sites') or [])))
    except Exception as e:
        print('  %-50s load_json FAIL %s' % (u[-50:], str(e)[:70]))
        # 逐行剥离 // 注释后再试
        t2 = '\n'.join(l for l in t.splitlines() if not l.strip().startswith('//'))
        try:
            j = json.loads(re.sub(r',(\s*[}\]])', r'\1', t2))
            print('       逐行剥离注释后 OK sites=%d' % len(j.get('sites') or []))
        except Exception as e2:
            print('       逐行剥离注释后仍 FAIL %s' % str(e2)[:80])
            # 找是否多行注释块
            n_c = sum(1 for l in t.splitlines() if l.strip().startswith('//'))
            print('       // 注释行数 =', n_c, ' 总行数 =', len(t.splitlines()))

print('\n=== 2) 饭太硬 JPEG 里到底藏了什么 ===')
st, body, ct, ms, err = T.fetch('http://www.饭太硬.cc/tv', timeout=15)
print('  status=%s bytes=%d head=%r tail=%r' % (st, len(body), body[:12], body[-24:]))
i = body.rfind(b'\xff\xd9')  # JPEG EOI
print('  EOI 位置=%d，其后还有 %d 字节' % (i, len(body) - (i + 2) if i > 0 else 0))
if i > 0 and len(body) > i + 2:
    tail = body[i + 2:]
    print('  EOI 之后前 80 字节: %r' % tail[:80])
# 找 base64/JSON 痕迹
for pat, name in [(rb'\{', 'JSON {'), (rb'urls', 'urls'), (rb'sites', 'sites'), (rb'BASE64', 'BASE64标记')]:
    idx = body.find(pat)
    print('  查找 %-10s -> 位置 %d' % (name, idx))
# EXIF / 注释段里找可打印长串
segs = re.findall(rb'[\x20-\x7e]{40,}', body)
print('  长可打印片段 %d 段，前 3 段：' % len(segs))
for s in segs[:3]:
    print('    %r' % s[:110])
