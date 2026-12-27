# -*- coding: utf-8 -*-
import json, collections, sys, os, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding='utf-8')
import tvbox as T

d = json.load(open(os.path.join(T.ROOT, 'data', 'discover2.json'), encoding='utf-8'))
print('=== 失败原因聚合 (kind=FAIL) ===')
c = collections.Counter()
for it in d['items']:
    if it['kind'] != 'FAIL':
        continue
    e = it['detail'] or ''
    k = re.sub(r'\[Errno.*|WinError.*|:.*', '', e)[:34]
    for pat, name in [('URLError', 'URLError(连不上/DNS/超时)'), ('timed out', '超时'),
                      ('getaddrinfo', 'DNS解析失败'), ('Connection refused', '端口拒绝'),
                      ('CERTIFICATE', '证书错误'), ('SSL', 'SSL错误'),
                      ('HTTP 403', '403'), ('HTTP 404', '404'), ('HTTP 5', '5xx')]:
        if pat.lower() in e.lower():
            k = name
            break
    c[k] += 1
for k, v in c.most_common():
    print('  %-26s %d' % (k, v))

print('\n=== TEXT 类（17 条）样本 ===')
for it in d['items']:
    if it['kind'] == 'TEXT':
        print('  %-16s %-58s %s' % (it['label'][:16], it['url'][:58], (it['detail'] or '')[:40].replace('\n', ' ')))

print('\n=== HTML 类（15 条）样本 ===')
for it in d['items']:
    if it['kind'] == 'HTML':
        print('  %-16s st=%-4s %-50s %s' % (it['label'][:16], it['status'], it['url'][:50], (it['detail'] or '')[:36]))

print('\n=== 直连 vs 镜像对照（GitHub raw） ===')
gh = [it['url'] for it in d['items'] if 'raw.githubusercontent.com' in it['url']][:6]
proxies = ['https://ghfast.top/', 'https://gh-proxy.com/', 'https://cdn.jsdelivr.net/gh/']
for u in gh:
    line = ['  %-52s' % u.split('/main/')[-1][:52]]
    for p in proxies:
        if p.endswith('/gh/'):
            m = re.match(r'https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.*)', u)
            pu = 'https://cdn.jsdelivr.net/gh/%s/%s@%s/%s' % m.groups() if m else ''
        else:
            pu = p + u
        st, body, ct, ms, err = T.fetch(pu, timeout=12)
        info = T.classify(body) if body else {'kind': 'FAIL'}
        line.append('%s=%s' % (p.split('//')[1].split('/')[0][:8], info['kind'][:6]))
    print(' '.join(line))
