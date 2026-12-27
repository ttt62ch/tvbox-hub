# -*- coding: utf-8 -*-
import json, sys, os, collections
sys.stdout.reconfigure(encoding='utf-8')
D = r'D:\Program Files\TVBox Desktop\data'

def load(p):
    with open(p, encoding='utf-8-sig') as f:
        return json.load(f)

print('=== settings.json ===')
s = load(os.path.join(D, 'settings.json'))
print(json.dumps(s, ensure_ascii=False)[:900])

print('\n=== sites.json ===')
sj = load(os.path.join(D, 'sites.json'))
print('type:', type(sj).__name__, 'len:', len(sj))
if isinstance(sj, dict):
    print('keys:', list(sj.keys())[:12])
    for k, v in list(sj.items())[:3]:
        print('  %s -> %s' % (k, json.dumps(v, ensure_ascii=False)[:300]))
else:
    for v in sj[:4]:
        print(' ', json.dumps(v, ensure_ascii=False)[:300])

print('\n=== presets/public-cms.json ===')
pc = load(os.path.join(D, 'presets', 'public-cms.json'))
print('type:', type(pc).__name__, 'len:', len(pc))
print(json.dumps(pc if not isinstance(pc, list) else pc[:6], ensure_ascii=False)[:900])

print('\n=== sources.json 结构 ===')
src = load(os.path.join(D, 'sources.json'))
print('type:', type(src).__name__)
if isinstance(src, dict):
    print('keys:', list(src.keys()))
    for k, v in src.items():
        if isinstance(v, list):
            print('  %s: list len=%d' % (k, len(v)))
            for it in v[:3]:
                print('     ', json.dumps(it, ensure_ascii=False)[:260])
        else:
            print('  %s: %s' % (k, json.dumps(v, ensure_ascii=False)[:200]))
elif isinstance(src, list):
    print('len:', len(src))
    for it in src[:6]:
        print('  ', json.dumps(it, ensure_ascii=False)[:300])

print('\n=== live-health.json 结构 ===')
lh = load(os.path.join(D, 'live-health.json'))
print('type:', type(lh).__name__, 'len:', len(lh))
if isinstance(lh, dict):
    ks = list(lh.keys())[:3]
    for k in ks:
        print('  %s -> %s' % (k, json.dumps(lh[k], ensure_ascii=False)[:300]))
elif isinstance(lh, list):
    for it in lh[:3]:
        print('  ', json.dumps(it, ensure_ascii=False)[:300])
