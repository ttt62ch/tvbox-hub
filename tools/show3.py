# -*- coding: utf-8 -*-
import json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
d = json.load(open(r'D:\PPT\TV点播软件\data\discover3.json', encoding='utf-8'))
order = ['MULTI','STOREHOUSE','SINGLE','ENCRYPTED','TEXT','JSON_BROKEN','JSON_OTHER','HTML','FAIL']
for k in order:
    items = d['by_kind'].get(k) or []
    if not items: continue
    print('\n### %s (%d)' % (k, len(items)))
    for i in items:
        print('  %-3s %6dB sites=%-4s %-28s %s :: %s' % (i['status'], i['bytes'], i['sites'],
              (i['label'] or '')[:28], i['url'][:78], (i['detail'] or '')[:60]))
