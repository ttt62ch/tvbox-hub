# -*- coding: utf-8 -*-
"""扫描本机影视仓/OK影视 APK：找多仓解析关键字与加固特征"""
import sys, io, os, zipfile, re, collections
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

APKS = [
    r'D:\PPT\TV点播软件\播放器\影视仓 6.2.8-电视版-64位.apk',
    r'D:\PPT\TV点播软件\播放器\影视仓 6.2.8-电视版-32位.apk',
    r'D:\PPT\TV点播软件\播放器\影视仓_6.1.9_opt_sign.apk',
    r'D:\PPT\TV点播软件\播放器\影视仓_5.0.28.1.apk',
    r'D:\PPT\TV点播软件\播放器\影视仓-3.0.9.1.apk',
    r'D:\PPT\TV点播软件\播放器\OK影视-电视版-3.7.3.apk',
]
KW = [b'storeHouse', b'sourceUrl', b'sourceName', b'"urls"', b'apiCollection',
      b'parseApiCollection', b'LIVE_API_URL', b'csp_', b'spider', b'jarCache']
HARD = [b'libjiagu', b'libshell', b'StubApp', b'libDexHelper', b'libmobisec']

for ap in APKS:
    if not os.path.exists(ap):
        print('缺失', ap); continue
    size = os.path.getsize(ap)
    print('\n=== %s  %.1fMB ===' % (os.path.basename(ap), size / 1048576))
    try:
        z = zipfile.ZipFile(ap)
    except Exception as e:
        print('  打不开:', e); continue
    names = z.namelist()
    dex = [n for n in names if n.endswith('.dex')]
    libs = [n for n in names if n.startswith('lib/') and n.endswith('.so')]
    print('  条目 %d · dex %d (%s) · so %d' % (len(names), len(dex), ','.join(dex[:6]), len(libs)))
    hard = [l for l in libs if any(h.decode() in l for h in HARD)]
    print('  加固特征:', hard if hard else '未发现')
    cnt = collections.Counter()
    for n in dex + [x for x in names if x.endswith('.xml') or x.endswith('.json')][:6]:
        try:
            data = z.read(n)
        except Exception:
            continue
        for k in KW:
            c = data.count(k)
            if c:
                cnt[k.decode('utf-8', 'ignore')] += c
    print('  关键字命中:', dict(cnt) if cnt else '（dex 中未命中任何关键字）')
    # 版本/包名
    try:
        ax = z.read('AndroidManifest.xml')
        m = re.search(rb'([a-z]\.){2,}[a-zA-Z0-9_.]{4,}', ax)
        print('  疑似包名片段:', m.group(0)[:60].decode('utf-8', 'ignore') if m else '—')
    except Exception:
        pass
