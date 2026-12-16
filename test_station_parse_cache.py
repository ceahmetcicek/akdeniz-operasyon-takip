# -*- coding: utf-8 -*-
"""Saha Excel'i ayrıştırma önbelleği (yol + boyut + mtime anahtarlı).

Neden: uygulama 3 dakikada bir yeniliyor; her yenilemede aynı Excel'i baştan
okumak ~0,45 s CPU + disk/OneDrive trafiğiydi. Önbellek dosya kimliğiyle
anahtarlandığı için dosya değişirse (veya başka dosya seçilirse) kendiliğinden
tazelenir.

Kendi kendine yeten test: kullanıcı dosyasına ihtiyaç duymaz, geçici bir Excel
üretir (aynı kolon adlarıyla).
"""
import os, sys, json, hashlib, tempfile, shutil, time
from datetime import datetime, timedelta

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import pandas as pd
import app as appmod

import outage_sources
results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


def make_excel(path, n=40):
    rows = []
    for i in range(n):
        rows.append({
            'Saha İsmi': 'EN%02d_%05d_TEST_%d' % (i % 7, 1000 + i, i),
            'İl': ['ANTALYA', 'KONYA', 'AFYONKARAHİSAR'][i % 3],
            'İlçe': ['Alanya', 'Selçuklu', 'Dinar'][i % 3],
            'Mahalle': ['Konaklı', 'Akademi', 'Aktoprak'][i % 3],
            'Ek Kolon': 'değer-%d' % i,
        })
    pd.DataFrame(rows).to_excel(path, index=False)


def station_hash(stations):
    h = hashlib.sha1()
    for s in stations:
        h.update(('\x1f'.join([s.get('saha', ''), s.get('il', ''), s.get('ilce', ''),
                               s.get('mahalle', '')]) + '\x1e').encode('utf-8'))
    return h.hexdigest()[:12]


tmpdir = tempfile.mkdtemp(prefix='saha_cache_')
try:
    src = os.path.join(tmpdir, 'Saha_Listesi.xlsx')
    make_excel(src)

    reads = {'n': 0}
    real_read_excel = appmod.pd.read_excel

    def counting_read_excel(*a, **k):
        reads['n'] += 1
        return real_read_excel(*a, **k)

    appmod.pd.read_excel = counting_read_excel
    try:
        api = appmod.Api()

        r1 = api.load_stations_only(src)
        check('T1 soğuk okuma başarılı', r1.get('success') and r1.get('totalStations') == 40,
              'istasyon=%s' % r1.get('totalStations'))
        check('T1b Excel bir kez okundu', reads['n'] == 1, 'okuma=%d' % reads['n'])
        h1 = station_hash(r1['stations'])

        r2 = api.load_stations_only(src)
        check('T2 sıcak okuma önbellekten', reads['n'] == 1, 'okuma=%d' % reads['n'])
        check('T2b aynı sonuç', r2.get('success') and station_hash(r2['stations']) == h1,
              'hash=%s/%s' % (h1, station_hash(r2.get('stations') or [])))
        check('T2c ek kolon adları korundu', r2.get('extraCols') == ['Ek Kolon'], str(r2.get('extraCols')))

        # analyze() yolu da önbelleği kullanmalı (ağ çağrıları taklit edilir)
        orig = {n: getattr(appmod, n) for n in
                ('fetch_aedas_map_data', 'fetch_medas_outages', 'fetch_medas_active_outages',
                 'fetch_all_oedas_outages')}
        api._save_location_cache = lambda: None
        api.fetch_all_aedas_outages = lambda: []
        outage_sources.fetch_aedas_map_data = lambda cache: ([], [])
        outage_sources.fetch_medas_outages = lambda: []
        outage_sources.fetch_medas_active_outages = lambda: []
        outage_sources.fetch_all_oedas_outages = lambda *a, **k: []
        try:
            res = api.analyze(src)
        finally:
            for n, fn in orig.items():
                setattr(appmod, n, fn)
        check('T3 analyze önbellekten çalıştı', res.get('success') and reads['n'] == 1,
              'okuma=%d hata=%s' % (reads['n'], res.get('error')))
        if res.get('success'):
            d = res['data']
            check('T3b analyze saha sayısı', d['totalStations'] == 40, 'istasyon=%d' % d['totalStations'])
            check('T3c analiz ek kolonları gördü', d.get('extraColNames') == ['Ek Kolon'],
                  str(d.get('extraColNames')))
            check('T3d saha listesi ek kolon taşıyor',
                  all('Ek Kolon' in s.get('extra', {}) for s in d['stations']))

        # Dosya içeriği değişince (mtime + boyut) önbellek tazelenmeli
        time.sleep(0.01)
        make_excel(src, n=41)
        r3 = api.load_stations_only(src)
        check('T4 dosya değişti -> yeniden okundu', reads['n'] == 2, 'okuma=%d' % reads['n'])
        check('T4b yeni içerik yansıdı', r3.get('success') and r3.get('totalStations') == 41,
              'istasyon=%s' % r3.get('totalStations'))

        # Aynı içerik ama farklı mtime (kopya) -> yeni anahtar
        copy = os.path.join(tmpdir, 'Kopya.xlsx')
        shutil.copy2(src, copy)
        later = datetime.now() + timedelta(seconds=5)
        os.utime(copy, (later.timestamp(), later.timestamp()))
        r4 = api.load_stations_only(copy)
        check('T5 kopya dosya ayrı anahtar -> yeniden okundu', reads['n'] == 3, 'okuma=%d' % reads['n'])
        check('T5b kopya sonucu doğru', r4.get('success') and r4.get('totalStations') == 41,
              'istasyon=%s' % r4.get('totalStations'))

        # Önbellekte tam DataFrame tutulmuyor (bellek): df yalnızca kolon adları
        key, light = api._station_parse
        check('T6 önbellekte DataFrame yok (yalnız kolonlar)',
              type(light['df']).__name__ == '_ColumnsOnly' and 'Ek Kolon' in light['df'].columns,
              'df=%s' % type(light['df']).__name__)
        check('T6b anahtar yol+boyut+mtime',
              key[0] == os.path.abspath(copy) and key[1] == os.path.getsize(copy), str(key))

        # Bozuk/olmayan dosya: önbellek zehirlenmemeli
        bad = os.path.join(tmpdir, 'yok.xlsx')
        r5 = api.load_stations_only(bad)
        check('T7 olmayan dosya hata verir', not r5.get('success'), str(r5.get('error'))[:60])
    finally:
        appmod.pd.read_excel = real_read_excel
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

ok = sum(1 for r in results if r)
print('\nSONUC: %d/%d PASS' % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
