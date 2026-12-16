# -*- coding: utf-8 -*-
"""Demo veri üreticisi — gerçek şebeke verisi YERİNE sentetik veri.

Uygulamanın RTN / topoloji ekranları ve testleri `bench/` altındaki dosyaları
okur. Bu repo herkese açık olduğu için bu dosyalar gerçek kaynaktan değil,
buradaki sabit tohumlu (deterministik) üreticiden gelir:

    bench/stations_demo.json    saha listesi (il / ilçe / saha adı / ek alanlar)
    bench/rtn_nes_demo.json     RTN kasa anlık görüntüsü (nativeId|ad|model|IP)
    bench/rtn_links_demo.json   kasalar arası örnek link listesi
    bench/rtn_topo_region.json  bölge topoloji grafiği (düğüm / link / dış uç)

Saha adları, kodlar, koordinatlar ve IP'ler UYDURMADIR. IP'ler RFC 5737
dokümantasyon bloklarından (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24)
seçilir. İl / ilçe adları yalnızca kamuya açık coğrafi adlardır.

Kullanım:  python tools/make_demo_data.py      (aynı çıktıyı her seferinde üretir)
"""
import json
import math
import os
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, 'bench')
SEED = 2026

ILLER = {
    'ANTALYA': ('07', ['MURATPASA', 'KONYAALTI', 'KEPEZ', 'ALANYA', 'MANAVGAT', 'SERIK', 'KAS',
                       'KEMER', 'KUMLUCA', 'FINIKE', 'DEMRE', 'GAZIPASA', 'ELMALI', 'KORKUTELI']),
    'BURDUR': ('15', ['MERKEZ', 'BUCAK', 'GOLHISAR', 'TEFENNI']),
    'ISPARTA': ('32', ['MERKEZ', 'EGIRDIR', 'YALVAC', 'SENIRKENT']),
    'KONYA': ('42', ['SELCUKLU', 'KARATAY', 'MERAM', 'EREGLI', 'BEYSEHIR']),
    'KARAMAN': ('70', ['MERKEZ', 'ERMENEK']),
    'AFYONKARAHISAR': ('03', ['MERKEZ', 'DINAR', 'BOLVADIN', 'SANDIKLI']),
}
YER = ['CAMLIK', 'YESILTEPE', 'GUNEYKOY', 'KIRAZLI', 'ORTA', 'SAHIL', 'LIMAN', 'CARSI', 'SANAYI',
       'TEPE', 'PINAR', 'OVACIK', 'YAYLA', 'KOPRU', 'ESKIKOY', 'YENIMAHALLE', 'BAHCELI', 'DERE',
       'KAYALI', 'BELEN', 'ARDIC', 'GOKCE', 'ILICA', 'KUMSAL', 'CINAR', 'ZEYTINLI', 'MERKEZ']
EK = ['', '', '', '_MOB', '_SVA', '_OD', '_ATN', '_2']
MODELLER = ['OptiX RTN 905', 'OptiX RTN 950', 'OptiX RTN 950A', 'OptiX RTN 980', 'OptiX RTN 910A']
TIP_AD = {'310': 'Fiber', '312': 'Cable', '313': 'MicrowaveLink', '303': 'Extended ECC',
          '105': 'L2 Link', '306': 'Network Link'}
# Topoloji alt ağları (saha grupları) — ad, şehir, ağırlık
ALT_AGLAR = [('ANTALYA_MERKEZ', 'ANTALYA', 6), ('ALANYA', 'ANTALYA', 4), ('MANAVGAT', 'ANTALYA', 4),
             ('KAS_KALKAN', 'ANTALYA', 2), ('KUMLUCA', 'ANTALYA', 2), ('KEMER', 'ANTALYA', 2),
             ('SERIK_BELEK', 'ANTALYA', 3), ('ELMALI', 'ANTALYA', 1), ('KORKUTELI', 'ANTALYA', 1),
             ('GAZIPASA', 'ANTALYA', 1)]

# Testlerin ve dokümantasyonun başvurduğu sabit örnekler (biçim kuralı örnekleri)
SABIT_SAHALAR = [
    # (saha adı, ilçe, SAHA KODU alanı)
    ('GL07_02416_TEPEKOY', 'KEPEZ', '02416'),          # sıfırlı 5 hane ↔ kasa 2416
    ('GL07_A4153_KARAHISAR', 'ELMALI', ''),            # harfli güçlü kod
    ('GL07_01907_KEMER_SAHIL_MOB', 'KEMER', '01907'),  # örnek kasa 1907-RTN…
    ('GL07_03766_CAMLITEPE', 'MURATPASA', '03766'),    # topoloji etiket örneği
]
SABIT_KASALAR = [
    ('2416-RTN2321325_TEPEKOY', 'ANTALYA_MERKEZ'),
    ('A4153-RTN2582115_ELMALI_KARAHISAR', 'ELMALI'),
    ('1907-RTN2420295_KEMER_SAHIL_MOBIL', 'KEMER'),
    ('3766-RTN2483159_CAMLITEPE', 'ANTALYA_MERKEZ'),
]


def _ip(n):
    blok = ('192.0.2', '198.51.100', '203.0.113')[n // 254 % 3]
    return '%s.%d' % (blok, n % 254 + 1)


def make_stations(rnd):
    """Saha listesi: Antalya'da kasalarla eşleşen kodlu sahalar + diğer iller."""
    st = []
    used = set()

    def add(saha, il, ilce, kod=''):
        st.append({'saha': saha, 'il': il, 'ilce': ilce, 'mahalle': '',
                   'extra': {'Site ID': '', 'Lokasyon': '', 'SAHA KODU': kod, 'İşletme': 'AKDENIZ',
                             'Gerilim': 'OG', 'Durum': 'Aktif', 'Excel Satır': str(len(st) + 2)}})

    for saha, ilce, kod in SABIT_SAHALAR:
        add(saha, 'ANTALYA', ilce, kod)
        used.add(saha.split('_')[1].lstrip('0'))
    codes = []
    for il, (plaka, ilceler) in ILLER.items():
        n = {'ANTALYA': 620}.get(il, 90)
        for _ in range(n):
            ilce = rnd.choice(ilceler)
            while True:
                if rnd.random() < 0.45:
                    kod = '%s%04d' % (rnd.choice('ABKMVYG'), rnd.randint(1000, 9999))
                    saha_kod, key = kod, kod
                else:
                    num = rnd.randint(1100, 9999)
                    saha_kod, key = '%05d' % num, str(num)
                if key not in used:
                    break
            used.add(key)
            yer = rnd.choice(YER)
            saha = 'GL%s_%s_%s_%s%s' % (plaka, saha_kod, ilce if rnd.random() < 0.5 else yer,
                                        yer if rnd.random() < 0.3 else '', rnd.choice(EK))
            saha = saha.replace('__', '_').rstrip('_')
            add(saha, il, ilce, saha_kod if saha_kod.isdigit() else '')
            if il == 'ANTALYA':
                codes.append((key, saha, ilce))
    # aynı koda iki saha (ör. mobil + kalıcı): ilk 25 Antalya kodunu ikinci sahayla çoğalt
    for key, saha, ilce in codes[:25]:
        add(saha + '_YENI', 'ANTALYA', ilce, '')
    return st, codes


def make_kasalar(rnd, codes):
    """RTN kasa listesi: çoğu sahaya bağlı, bir kısmı ayrık (müşteri / kodsuz)."""
    rows = []
    rtn_no = 2420000

    def add(ad, alt):
        rows.append({'ad': ad, 'alt': alt, 'model': rnd.choice(MODELLER), 'ip': _ip(len(rows))})

    alt_names = [a for a, _, w in ALT_AGLAR for _ in range(w)]
    for ad, alt in SABIT_KASALAR:
        add(ad, alt)
    for key, saha, ilce in codes:
        adet = rnd.choices([1, 2, 3], weights=[70, 22, 8])[0]
        yer = saha.split('_', 2)[2]
        for _ in range(adet):
            rtn_no += rnd.randint(1, 40)
            add('%s-RTN%d_%s' % (key, rtn_no, yer), rnd.choice(alt_names))
    # sahası listede olmayan kasalar
    for i in range(60):
        rtn_no += rnd.randint(1, 40)
        add('%s%04d-RTN%d_%s' % (rnd.choice('NPRT'), rnd.randint(1000, 9999), rtn_no, rnd.choice(YER)),
            rnd.choice(alt_names))
    # müşteri ve kodsuz kasalar
    for i in range(18):
        add('CUS%04d_CUSTOMER_DEMO_%s' % (9000 + i, rnd.choice(YER)), rnd.choice(alt_names))
    for i in range(6):
        add('NE(191-%d)' % (39000 + i), rnd.choice(alt_names))
    return rows


def make_snapshot(kasalar):
    names = ['NE=%d|%s|%s|%s' % (3100000 + i * 7, k['ad'], k['model'], k['ip'])
             for i, k in enumerate(kasalar)]
    return {'total': len(names), 'chunks': (len(names) + 99) // 100, 'names': names,
            'aborted': None, 'kaynak': 'demo veri (tools/make_demo_data.py)',
            'bolge': 'AKDENIZ(ANTALYA)', 'root': '2849681', 'kapsam': 'akdeniz',
            'cekim': '2026-10-12 06:12:45'}


def make_topology(rnd, kasalar):
    sahalar, nodes, links, ext = [], {}, [], {}
    by_alt = {}
    for i, k in enumerate(kasalar):
        by_alt.setdefault(k['alt'], []).append((i, k))
    link_id = 6900000
    for si, (alt, sehir, _w) in enumerate(ALT_AGLAR):
        sid = str(2500000 + si * 1111)
        uyeler = by_alt.get(alt, [])
        cx, cy = (si % 4) * 1400, (si // 4) * 1100
        ids, pos, yon, parent_of, cocuk = [], [], [], [], []
        # (Arayüz kasa-kasa linkini yalnız a <= b sırasında çizer; uçlar sıralı yazılır.)
        # Ağaç düzeni: merkez (hub) kasadan dallar çıkar; her kasa ebeveyninin
        # yönünde ±40° sapmayla 110-150 birim uzağa konur (NMS haritasına benzer).
        n_kok = 6
        for j, (i, k) in enumerate(uyeler):
            if j == 0:
                p, x, y, a = -1, float(cx), float(cy), 0.0
            else:
                adaylar = [q for q in range(j) if cocuk[q] < (n_kok if q == 0 else 3)]
                p = adaylar[-1] if (adaylar and rnd.random() < 0.3) else rnd.choice(adaylar[-12:] or [0])
                if p == 0:
                    a = 2 * math.pi * cocuk[0] / n_kok + rnd.uniform(-0.2, 0.2)
                else:
                    a = yon[p] + rnd.uniform(-0.7, 0.7)
                d = rnd.uniform(95, 130)
                x, y = pos[p][0] + d * math.cos(a), pos[p][1] + d * math.sin(a)
                cocuk[p] += 1
            nid = str(1000000 + i * 13)
            nodes[nid] = [k['ad'], str(167770000 + i), '15-%d' % (1000 + i), int(x), int(y), k['model'], sid]
            ids.append(nid); pos.append((x, y)); yon.append(a); parent_of.append(p); cocuk.append(0)
        say = 0
        for j in range(1, len(ids)):
            link_id += 1
            tip = rnd.choices(['', '313', '310', '312', '105'], weights=[88, 5, 3, 3, 1])[0]
            links.append([str(link_id)] + sorted((ids[j], ids[parent_of[j]])) + [tip])
            say += 1
            # halka/yedek link: yalnız yakın bir kasaya (uzun çapraz çizgi olmasın)
            if rnd.random() < 0.55:
                yakin = [q for q in range(j) if q != parent_of[j]
                         and math.hypot(pos[q][0] - pos[j][0], pos[q][1] - pos[j][1]) < 260]
                if yakin:
                    link_id += 1
                    links.append([str(link_id)] + sorted((ids[j], ids[rnd.choice(yakin)])) + [''])
                    say += 1
        dis = 0
        if ids:
            for d in range(rnd.randint(0, 2)):
                eid = str(3000000 + si * 10 + d)
                ext[eid] = ['T-CUS%04d-RTN%d_CUSTOMER_DEMO' % (2800 + si * 10 + d, 3321700 + si * 10 + d),
                            'NE=%d' % (3180000 + si * 10 + d)]
                link_id += 1
                links.append([str(link_id), rnd.choice(ids), eid, '313'])
                say += 1
                dis += 1
        sahalar.append({'id': sid, 'ad': alt, 'sehir': sehir, 'kasa': len(ids), 'link': say, 'dis': dis})
    link_ic = sum(1 for l in links if l[1] in nodes and l[2] in nodes)
    return {'kaynak': 'pasif yakalama biçiminde DEMO veri (tools/make_demo_data.py)',
            'olusturma': '2026-10-17 23:32:42',
            'bolge': {'id': '2849681', 'ad': 'AKDENIZ(ANTALYA)'},
            'ozet': {'kasa': len(nodes), 'link': len(links), 'saha': len(sahalar), 'link_ic': link_ic,
                     'link_karisik': len(links) - link_ic, 'harici_uc': len(ext)},
            'tip_ad': TIP_AD, 'sahalar': sahalar, 'nodes': nodes, 'links': links, 'ext': ext}


def make_links(topo):
    """rtn_overview.links biçimi: kasa adlarıyla iki uç (grafik görünümü bunu çizer)."""
    nodes = topo['nodes']
    out = []
    for lid, a, b, tip in topo['links'][:400]:
        if a in nodes and b in nodes:
            out.append({'id': lid, 'source': nodes[a][0], 'target': nodes[b][0],
                        'name': TIP_AD.get(tip, 'link-%s' % lid[-3:])})
    return {'kaynak': 'demo veri (tools/make_demo_data.py)', 'links': out}


def _write(name, obj):
    os.makedirs(BENCH, exist_ok=True)
    p = os.path.join(BENCH, name)
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    print('yazıldı: %-24s %7.1f KB' % (name, os.path.getsize(p) / 1024.0))


def main():
    try:
        import sys
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    rnd = random.Random(SEED)
    stations, codes = make_stations(rnd)
    kasalar = make_kasalar(rnd, codes)
    topo = make_topology(rnd, kasalar)
    _write('stations_demo.json', stations)
    _write('rtn_nes_demo.json', make_snapshot(kasalar))
    _write('rtn_topo_region.json', topo)
    _write('rtn_links_demo.json', make_links(topo))
    print('saha=%d kasa=%d link=%d alt_ag=%d' % (len(stations), len(kasalar), len(topo['links']),
                                                 len(topo['sahalar'])))
    make_demo_excel(random.Random(SEED + 1))


# İlçe merkezleri (yaklaşık, kamuya açık) — demo sahalar bunların çevresine dağıtılır
ILCE_MERKEZ = {
    ('ANTALYA', 'MURATPASA'): (36.885, 30.710), ('ANTALYA', 'KONYAALTI'): (36.870, 30.630),
    ('ANTALYA', 'KEPEZ'): (36.930, 30.710), ('ANTALYA', 'ALANYA'): (36.545, 32.000),
    ('ANTALYA', 'MANAVGAT'): (36.790, 31.440), ('ANTALYA', 'SERIK'): (36.920, 31.100),
    ('ANTALYA', 'KAS'): (36.200, 29.640), ('ANTALYA', 'KEMER'): (36.600, 30.560),
    ('ANTALYA', 'KUMLUCA'): (36.370, 30.290), ('ANTALYA', 'FINIKE'): (36.300, 30.150),
    ('ANTALYA', 'DEMRE'): (36.245, 29.985), ('ANTALYA', 'GAZIPASA'): (36.270, 32.310),
    ('ANTALYA', 'ELMALI'): (36.740, 29.920), ('ANTALYA', 'KORKUTELI'): (37.065, 30.200),
    ('ANTALYA', 'AKSEKI'): (37.050, 31.790), ('ANTALYA', 'AKSU'): (36.950, 30.840),
    ('ANTALYA', 'DOSEMEALTI'): (37.020, 30.600), ('ANTALYA', 'GUNDOGMUS'): (36.810, 32.010),
    ('ANTALYA', 'IBRADI'): (37.100, 31.600),
    ('BURDUR', 'MERKEZ'): (37.720, 30.290), ('BURDUR', 'BUCAK'): (37.460, 30.590),
    ('BURDUR', 'GOLHISAR'): (37.140, 29.510), ('BURDUR', 'TEFENNI'): (37.310, 29.780),
    ('ISPARTA', 'MERKEZ'): (37.765, 30.555), ('ISPARTA', 'EGIRDIR'): (37.870, 30.850),
    ('ISPARTA', 'YALVAC'): (38.295, 31.180), ('ISPARTA', 'SENIRKENT'): (38.105, 30.550),
    ('KONYA', 'SELCUKLU'): (37.950, 32.500), ('KONYA', 'KARATAY'): (37.880, 32.520),
    ('KONYA', 'MERAM'): (37.850, 32.430), ('KONYA', 'EREGLI'): (37.510, 34.050),
    ('KONYA', 'BEYSEHIR'): (37.680, 31.730),
    ('KARAMAN', 'MERKEZ'): (37.180, 33.220), ('KARAMAN', 'ERMENEK'): (36.640, 32.890),
    ('AFYONKARAHISAR', 'MERKEZ'): (38.760, 30.540), ('AFYONKARAHISAR', 'DINAR'): (38.065, 30.165),
    ('AFYONKARAHISAR', 'BOLVADIN'): (38.710, 31.050), ('AFYONKARAHISAR', 'SANDIKLI'): (38.465, 30.270),
}
IL_MERKEZ = {'ANTALYA': (36.900, 30.700), 'BURDUR': (37.720, 30.290), 'ISPARTA': (37.765, 30.555),
             'KONYA': (37.870, 32.480), 'KARAMAN': (37.180, 33.220), 'AFYONKARAHISAR': (38.760, 30.540)}


KENTSEL = {'MURATPASA', 'KONYAALTI', 'KEPEZ', 'SELCUKLU', 'KARATAY', 'MERAM'}
SAHIL = {('ANTALYA', x) for x in ('MURATPASA', 'KONYAALTI', 'ALANYA', 'MANAVGAT', 'SERIK', 'KAS', 'KEMER',
                                  'KUMLUCA', 'FINIKE', 'DEMRE', 'GAZIPASA', 'AKSU')}
# (Construction_Type, olası kule boyları) — arayüzün 3B sınıflandırmasının tanıdığı değerler
YAPI_TIPLERI = [('Tower', (30, 36, 42, 48, 54)), ('Tower on Building', (9, 12, 15)), ('Building', (6, 9)),
                ('On Ground', (4, 6)), ('Mobile', (12, 15, 18)), ('Lamp Pole', (10, 12, 15))]


def _ascii(s):
    return (str(s or '').upper().replace('İ', 'I').replace('Ş', 'S').replace('Ğ', 'G')
            .replace('Ü', 'U').replace('Ö', 'O').replace('Ç', 'C').strip())


def make_demo_excel(rnd):
    """demo/Demo_Saha_Listesi.xlsx — uygulamayı ilk açışta denemek için uydurma saha listesi.

    İl / ilçe / mahalle üçlüleri testdata/match_inputs.json'daki demo sahalardan
    alınır (kamuya açık yer adları); saha adları, kodlar, koordinatlar uydurmadır.
    """
    try:
        import pandas as pd
    except ImportError:
        print('pandas yok — demo Excel atlandı')
        return
    src = os.path.join(ROOT, 'testdata', 'match_inputs.json')
    with open(src, encoding='utf-8') as f:
        inp = json.load(f)
    c = inp['station_cols']
    rows = []
    for s in inp['stations']:
        il, ilce = s[c['il']], s[c['ilce']]
        key = (_ascii(il), _ascii(ilce))
        merk = ILCE_MERKEZ.get(key)
        yay = (0.025 if key[1] in KENTSEL else 0.06) if merk else 0.25
        lat0, lon0 = merk or IL_MERKEZ.get(_ascii(il), (37.3, 31.0))
        # sahil ilçelerinde saha denize düşmesin: yalnız kuzeye (iç kesime) dağıt
        dlat = rnd.uniform(0.004, yay) if key in SAHIL else rnd.uniform(-yay, yay)
        tip, boy = rnd.choices(YAPI_TIPLERI, weights=[50, 20, 10, 5, 5, 10])[0]
        rows.append({
            'Saha İsmi': s[c['saha']], 'İl': il, 'İlçe': ilce, 'Mahalle': s[c['mahalle']],
            'Enlem': round(lat0 + dlat, 5),
            'Boylam': round(lon0 + rnd.uniform(-yay, yay) * 1.2, 5),
            'İşletme': 'AKDENIZ', 'Durum': 'Aktif',
            'Construction_Type': tip,
            'Site_Sector_Type': rnd.choice(['Outdoor', 'Outdoor', 'Indoor']),
            'Tower_Height': rnd.choice(boy),
        })
    out_dir = os.path.join(ROOT, 'demo')
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, 'Demo_Saha_Listesi.xlsx')
    pd.DataFrame(rows).to_excel(p, index=False)
    print('yazıldı: demo/Demo_Saha_Listesi.xlsx (%d saha)' % len(rows))


if __name__ == '__main__':
    main()
