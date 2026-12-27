# -*- coding: utf-8 -*-
import sys, io, json, re, base64
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

print('=== 图片封装配置解码验证（饭太硬 /tv）===')
st, body, ct, ms, err = T.fetch('http://www.饭太硬.cc/tv', timeout=15)
print('  bytes=%d, 含 ** = %s' % (len(body), b'**' in body))
k = body.find(b'**')
pay = body[k + 2:]
txt = pay.decode('ascii', 'ignore').strip()
pad = '=' * (-len(txt) % 4)
try:
    raw = base64.b64decode(txt + pad)
    j = json.loads(raw.decode('utf-8', 'replace').lstrip('\ufeff'))
    print('  解码成功 %dB -> keys=%s sites=%d spider=%s' % (len(raw), list(j.keys())[:8],
          len(j.get('sites') or []), str(j.get('spider'))[:60]))
    s0 = (j.get('sites') or [{}])[0]
    print('  首个站点样例:', json.dumps(s0, ensure_ascii=False)[:300])
except Exception as e:
    print('  解码失败:', str(e)[:120])
    print('  前 120 字符:', txt[:120])

print('\n=== jk9 / pastebin 断点真正的上下文 ===')
for u in ['https://kjsc0310.github.io/tvy/jk9.json', 'https://pastebin.com/raw/gtbKvnE1']:
    st, body, ct, ms, err = T.fetch(u, timeout=15)
    t = T.decode(body)
    t2 = '\n'.join(l for l in t.splitlines() if not l.strip().startswith('//'))
    t2 = re.sub(r',(\s*[}\]])', r'\1', t2)
    try:
        json.loads(t2)
    except Exception as e:
        pos = getattr(e, 'pos', 0)
        print('\n%s\n  %s' % (u[-40:], e))
        print('  前 100: %r' % t2[max(0, pos - 100):pos])
        print('  后 60 : %r' % t2[pos:pos + 60])
