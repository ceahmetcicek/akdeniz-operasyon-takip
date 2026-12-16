# -*- coding: utf-8 -*-
"""VDI ekran kodegi + ajan yükleyicisi (ağsız, VDI'siz testler).

Kapsanan:
  - kare üret/çöz (tek ve çok kare, ölçek, gürültü)
  - gzip aktarımı
  - ajan bootstrap komutlarının bütünlüğü (ASCII, base64, gzip, kaynak)
  - echo(n, seed) üretecinin Python/JS uyumu (altın checksum)
"""
import base64
import gzip
import json
import os
import struct
import sys
import zlib

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import vdi_agent  # noqa: E402
import vdi_link as L  # noqa: E402

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

passed = failed = 0


def check(label, got, want):
    global passed, failed
    if got == want:
        passed += 1
        print('  OK   %s' % label)
    else:
        failed += 1
        print('  FAIL %s: %r != %r' % (label, got, want))


def background(w=1400, h=1100):
    arr = np.full((h, w, 3), 230, dtype=np.uint8)
    arr[0:60, :, :] = (245, 245, 245)
    arr[60:110, :, :] = (32, 33, 36)
    return Image.fromarray(arr)


def gz_frame(obj, tid=0x2A2A):
    raw = gzip.compress(json.dumps(obj, ensure_ascii=False).encode('utf-8'))
    frames = L.split_payload(raw, tid, L.FLAG_GZIP)
    return frames[0], raw


print('--- kare üret/çöz ---')
obj = {'ok': True, 'text': 'Türkçe ğüşiöç — 0123456789', 'n': list(range(40))}
frame, _ = gz_frame(obj)
img = L.render_overlay(background(), frame, 200, 20)
dec = L.decode_frame_image(img)
check('sihir/imza', dec.version, L.VERSION)
check('bayrak gzip', dec.is_gzip, True)
check('içerik', json.loads(gzip.decompress(dec.payload).decode('utf-8')), obj)

print('--- ölçek ---')
for scale in (0.95, 1.0, 1.08):
    img = L.render_overlay(background(), frame, 40, 30, scale=scale)
    d = L.decode_frame_image(img)
    check('ölçek %.2f' % scale,
          json.loads(gzip.decompress(d.payload).decode('utf-8')), obj)

print('--- gürültü ---')
arr = np.asarray(img).astype(np.int16)
rng = np.random.default_rng(11)
arr = np.clip(arr + rng.integers(-10, 11, arr.shape, dtype=np.int16), 0, 255).astype(np.uint8)
d = L.decode_frame_image(Image.fromarray(arr))
check('gürültülü çözüm',
      json.loads(gzip.decompress(d.payload).decode('utf-8')), obj)

print('--- çok kare ---')
big = {'ok': True, 'rows': [{'i': i, 't': 'x' * 100} for i in range(200)]}
raw = json.dumps(big, ensure_ascii=False).encode('utf-8')
frames = L.split_payload(raw, 0x3333)
check('kare sayısı > 1', len(frames) > 1, True)
merged = b''
for i, fr in enumerate(frames):
    f = L.parse_frame(fr)
    check('kare %d sıra' % i, (f.idx, f.total), (i, len(frames)))
    merged += f.payload
check('birleşik yük', merged, raw)

print('--- toplama (ekran simülasyonu) ---')
seq = []
for fr in frames:
    seq.append(L.render_overlay(background(), fr, 100, 20))
    seq.append(None)
it = iter(seq)


def capture():
    try:
        return next(it)
    except StopIteration:
        return None


res = L.collect_transfer(capture, timeout=20, min_repeats=2, poll=0.001)
check('toplama ok', res.ok, True)
check('toplama içerik', res.json, big)

print('--- ajan bootstrap ---')
cmds = vdi_agent.bootstrap_commands()
check('komut sayısı', len(cmds) > 2, True)
check('tümü ASCII', all(all(ord(ch) < 128 for ch in c) for c in cmds), True)
check('ilk komut', cmds[0].startswith("globalThis.__vdib='"), True)
check('son komut', 'DecompressionStream' in cmds[-1], True)
b64 = ''.join(c.split("='", 1)[1][:-1] if i == 0 else c.split("+='", 1)[1][:-1]
              for i, c in enumerate(cmds[:-1]))
check('base64 birleşimi', b64, vdi_agent.bootstrap_b64())
src = gzip.decompress(base64.b64decode(b64)).decode('utf-8')
check('kaynak aynı', src, vdi_agent.agent_source())
check('sürüm 3', 'var VER=3' in src, True)
check('mml/topo var', ('function mml(' in src) and ('function topo(' in src), True)
check('echo var', 'data:bulkData' in src, True)

print('--- echo üreteci (JS/Python uyumu) ---')
s, sm = vdi_agent._echo_bulk_expected(12000, 7)
check('uzunluk', len(s), 12000)
check('altın checksum', sm, 2187248742)
check('başlangıç', s[:12], 'k$yT]*-<Eb]:')
check('tümü ASCII', all(33 <= ord(ch) <= 122 for ch in s[:2000]), True)

print('--- JsCall ---')
js = vdi_agent.JsCall('1+1', vdi={'op': 'status'})
check('str davranışı', js + '!', '1+1!')
check('vdi alanı', js.vdi['op'], 'status')

print('\nSONUC: %d/%d PASS' % (passed, passed + failed))
if failed:
    raise SystemExit(1)
