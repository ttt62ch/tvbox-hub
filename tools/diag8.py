# -*- coding: utf-8 -*-
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.path.insert(0, r'D:\PPT\TV点播软件\tools')
import tvbox as T

for u, label in [('http://www.饭太硬.cc/tv', '饭太硬/tv 图片封装'),
                 ('https://kjsc0310.github.io/tvy/jk9.json', 'jk9(#注释)'),
                 ('https://pastebin.com/raw/gtbKvnE1', 'pastebin(#注释)'),
                 ('https://raw.liucn.cc/box/m.json', '老刘备m.json')]:
    st, body, ct, ms, err = T.fetch(u, timeout=20)
    info = T.classify(body)
    print('%-22s %-3s %8dB %-10s sites=%-4s %s' % (label, st, len(body), info['kind'],
          info.get('sites'), (info.get('detail') or '')[:70]))
    if info['kind'] == 'SINGLE':
        text = T.unwrap_image(body) or T.decode(body)
        j = T.load_json(text)
        print('     keys=%s  spider=%s' % (list(j.keys()), str(j.get('spider'))[:60]))
