# -*- coding: utf-8 -*-
"""对比 影视仓 6.2.8 / 5.0.28.1 / OK影视 的解析相关字面量与类名"""
import sys, io, zipfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

APKS = {
    '6.2.8-64': r'D:\PPT\TV点播软件\播放器\影视仓 6.2.8-电视版-64位.apk',
    '6.1.9': r'D:\PPT\TV点播软件\播放器\影视仓_6.1.9_opt_sign.apk',
    '5.0.28.1': r'D:\PPT\TV点播软件\播放器\影视仓_5.0.28.1.apk',
    'OK3.7.3': r'D:\PPT\TV点播软件\播放器\OK影视-电视版-3.7.3.apk',
}
KW = ['"urls"', '"sites"', 'storeHouse', 'sourceUrl', 'sourceName', 'jarCache',
      'spider', 'apiCollection', 'com.github.tvbox', 'com.fongmi', 'com.github.catvod',
      'csp_', 'py_', 'quickSearch', 'filterable', 'wallpaper', 'parses']

print('%-10s %s' % ('关键词', '  '.join('%-9s' % k for k in APKS)))
data = {}
for k, p in APKS.items():
    z = zipfile.ZipFile(p)
    blob = b''.join(z.read(n) for n in z.namelist() if n.endswith('.dex'))
    data[k] = blob
    print('%-10s %.1fMB dex' % (k, len(blob) / 1048576))
print()
for kw in KW:
    row = []
    for k in APKS:
        row.append('%-9d' % data[k].count(kw.encode()))
    print('%-22s %s' % (kw, '  '.join(row)))
