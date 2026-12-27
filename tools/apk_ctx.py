# -*- coding: utf-8 -*-
"""打印 APK dex 中多仓关键字的上下文（定位真实解析字段）"""
import sys, io, zipfile, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

TARGETS = [
    (r'D:\PPT\TV点播软件\播放器\影视仓 6.2.8-电视版-64位.apk', ['storeHouse', 'sourceUrl', 'sourceName', 'jarCache']),
    (r'D:\PPT\TV点播软件\播放器\影视仓_5.0.28.1.apk', ['storeHouse', 'sourceUrl', 'sourceName', 'jarCache']),
    (r'D:\PPT\TV点播软件\播放器\OK影视-电视版-3.7.3.apk', ['sourceName', 'spider']),
]

def strings_near(data, kw, span=150, limit=6):
    out, i, n = [], 0, 0
    while n < limit:
        j = data.find(kw, i)
        if j < 0:
            break
        seg = data[max(0, j - span):j + span]
        # 只保留可打印 + 中文，便于阅读
        txt = seg.decode('utf-8', 'ignore')
        txt = ''.join(ch if (ch.isprintable() or ch == '\n') else '·' for ch in txt)
        out.append(txt)
        i = j + 1
        n += 1
    return out

for ap, kws in TARGETS:
    print('\n########', ap.split('\\')[-1])
    z = zipfile.ZipFile(ap)
    dexes = [n for n in z.namelist() if n.endswith('.dex')]
    blobs = {n: z.read(n) for n in dexes}
    for kw in kws:
        b = kw.encode()
        total = sum(d.count(b) for d in blobs.values())
        print('\n--- 关键字 %s（共 %d 处）---' % (kw, total))
        for n, d in blobs.items():
            for s in strings_near(d, b):
                print('  [%s] %s' % (n, s.replace('\n', ' ')[:300]))
