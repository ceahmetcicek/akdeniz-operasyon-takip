# -*- coding: utf-8 -*-
"""🛰️ RTN Kasaları sekmesi testleri — tarayıcı/CDP/AĞ GEREKMEZ.

Kapsanan:
  - `_rtn_strip_zeros`: `03249` → `3249`, `A0415` → `A415` (RTN ile saha adı
    arasındaki sıfır başlangıcı farkı kapatılır)
  - `rtn_terms`: 4-6 haneli sayısal kodlar + güçlü kodlar; bölüm önekleri atlanır;
    saha adı TEK KOD olsa bile terim üretilir
  - `rtn_parse_name` / `rtn_parse_snapshot`: kasa adı ayrıştırma + anlık görüntü okuma
  - `rtn_station_index` / `rtn_match_kasalar`: demo 1.099 saha × 954 kasa ile
    eşleştirme (Akdeniz kapsamı = eşleşenler), çoklu kasa, bölge alanı
  - `Api.rtn_overview`: saha kaynağı okuma, ağ isteği OLMADIĞI kanıtlı, hata yolları
  - arayüz kancaları: üst RTN ana sekmesi → 🏷️ Saha = `rtn-pane-saha`;
    alt kategori `tab-rtn` kaldırıldı, `TAB_DEFS`/`selectCategory` temiz
"""
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding='utf-8')

import app

passed = 0
failed = 0

FIX_STATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bench', 'stations_demo.json')
FIX_SNAPSHOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bench', 'rtn_nes_demo.json')
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src', 'app.js')
HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')


def check(label, got, want):
    global passed, failed
    if got == want:
        passed += 1
        print(f"  OK   {label}: {got!r}")
    else:
        failed += 1
        print(f"  FAIL {label}: {got!r} != {want!r}")


print("--- _rtn_strip_zeros ---")
check("sıfır başlangıçlı sayı", app._rtn_strip_zeros('03249'), '3249')
check("sıfırsız sayı aynen kalır", app._rtn_strip_zeros('3249'), '3249')
check("harfli kodda rakam kırpılır", app._rtn_strip_zeros('A04153'), 'A4153')
check("harfli kod aynen kalır", app._rtn_strip_zeros('A4153'), 'A4153')
check("rakamsız token", app._rtn_strip_zeros('TEPEKOY'), 'TEPEKOY')
check("tümü sıfır", app._rtn_strip_zeros('0000'), '0')

print("--- rtn_terms ---")
check("kullanıcı örneği: saha tek kod olsa bile terim üretir",
      app.rtn_terms('GL35_02416_TEPEKOY'), ['2416'])
check("kullanıcı örneği: RTN kasa adı aynı koda iner",
      app.rtn_terms('2416-RTN2321325_TEPEKOY'), ['2416'])
check("saha adında sıfırlı yazım eşleşir",
      app.rtn_terms('GL35_03249_TEPEKOY'), ['3249'])
check("harfli koda sıfır kırpma", app.rtn_terms('GL42_A04153_TAVAS'), ['A4153'])
check("bölüm öneki kod sayılmaz (yalnız A4153 döner)",
      app.rtn_terms('SR42_A5346_Busan_VRD'), ['A5346'])
check("4 haneli sayısal kod da aday (yeni kural)", app.rtn_terms('3388-RTN2561787_SOKE_3'), ['3388'])
check("3 haneli sayı aday değil (çok yaygın olurdu)", app.rtn_terms('123-RTN1_ALIKOY'), [])
check("kod yoksa boş liste", app.rtn_terms('CUS9428_CUSTOMER_XYZ_SIGORTA'), [])
check("boş metin güvenli", app.rtn_terms(''), [])
check("Türkçe karakterli ad + sıfırlı kod", app.rtn_terms('ŞÖĞLE_04321_ODB'), ['4321'])
check("aynı kod iki kez eklenmez", app.rtn_terms('A4153-RTN1_A4153'), ['A4153'])

print("--- rtn_parse_name ---")
p = app.rtn_parse_name('A4153-RTN2582115_TAVAS_KARAHISAR')
check("kod", p['kod'], 'A4153')
check("RTN no", p['no'], '2582115')
check("yer", p['yer'], 'TAVAS_KARAHISAR')
check("RTN'li mi", p['is_rtn'], True)
q = app.rtn_parse_name('CUS9428_CUSTOMER_XYZ_SIGORTA')
check("RTN içermeyen ad", q['is_rtn'], False)
check("RTN içermeyen ad aynen döner", q['kod'], 'CUS9428_CUSTOMER_XYZ_SIGORTA')
r = app.rtn_parse_name('NE(191-39068)')
check("parantezli bozuk ad", r['is_rtn'], False)
check("boş ad güvenli", app.rtn_parse_name('')['is_rtn'], False)

print("--- rtn_parse_snapshot (demo anlık görüntü — tools/make_demo_data.py) ---")
snap = app.rtn_parse_snapshot(FIX_SNAPSHOT)
check("kasa sayısı (yalnız AKDENIZ(ANTALYA) alt ağı)", snap['total'], 954)
check("çocuk sayısı", snap['children'], 954)
check("kapsam bölgesi dosyada saklanıyor", snap['bolge'], 'AKDENIZ(ANTALYA)')
check("kapsam alt ağ objId'si dosyada saklanıyor", snap['root'], '2849681')
check("her kasa alanları dolu",
      sorted(snap['kasalar'][0].keys()),
      ['ad', 'cihaz', 'id', 'ip', 'kod', 'no', 'rtn', 'yer'])
check("IP alanı boş değil", all(k['ip'] for k in snap['kasalar']), True)
check("RTN içermeyen adlar da saklanır", len([k for k in snap['kasalar'] if not k['rtn']]) > 0, True)
check("kapsam sabiti AKDENIZ(ANTALYA) alt ağı", app.RTN_REGION_SUBNET_DEFAULT, '2849681')
check("kapsam adı sabiti", app.RTN_REGION_NAME_DEFAULT, 'AKDENIZ(ANTALYA)')
check("tüm Türkiye kökü ayrı tutuluyor", app.RTN_ROOT_SUBNET, '102')
check("ortam değişkeni kapsam alt ağını değiştirir",
      (os.environ.__setitem__('RTN_REGION_SUBNET', '999'), app._rtn_region_subnet(),
       os.environ.pop('RTN_REGION_SUBNET', None))[1], '999')

print("--- rtn_station_index (demo saha listesi) ---")
with open(FIX_STATIONS, encoding='utf-8') as f:
    stations = json.load(f)
check("saha sayısı", len(stations), 1099)
sidx = app.rtn_station_index(stations)
check("sıfır başlangıçlı SAHA KODU indekse giriyor (02416 → 2416)", '2416' in sidx, True)
check("harfli kod indekste (A4153)", 'A4153' in sidx, True)
check("bölüm öneki indekse girmiyor", any(app._REGION_PREFIX_RE.match(k) for k in sidx), False)
check("aynı koda birden çok saha", any(len(v) > 1 for v in sidx.values()), True)

print("--- rtn_match_kasalar (954 demo kasa × 1.099 demo saha) ---")
res = app.rtn_match_kasalar(snap['kasalar'], stations)
oz = res['ozet']
rows = res['kasalar']
check("tüm kasalar çıktıda", len(rows), 954)
check("sayılar toplamı kasa sayısına eşit",
      oz['eslesen'] + oz['eslesmeyen'] + oz['kodsuz'], 954)
check("sahaya bağlı kasa sayısı", oz['eslesen'], 870)
check("sahaya bağlanamayan", oz['ayrik'], 84)
check("farklı saha sayısı", oz['saha_sayisi'], 624)
check("birden çok kasası olan saha var", oz['coklu_saha'] > 0, True)
check("çoklu sahalardaki kasa toplamı saha sayısından büyük",
      oz['coklu_kasa'] > oz['coklu_saha'], True)
check("bağlı kasaların tamamı Akdeniz işletmesinde", list(oz['bolgeler'].keys()), ['AKDENIZ'])
check("bağlı kasaların tamamının ili ANTALYA",
      sorted(set(r['il'] for r in rows if r['saha'])), ['ANTALYA'])
# Örnek kasa: 1907-RTN2420295_KEMER_SAHIL_MOBIL → GL07_01907_KEMER_SAHIL_MOB
hit = [r for r in rows if r['ad'].startswith('1907-RTN')]
check("örnek kasa bulundu", len(hit) >= 1, True)
check("örnek kasa sahaya bağlandı", hit[0]['saha'], 'GL07_01907_KEMER_SAHIL_MOB')
check("örnek kasanın bölge bilgisi", hit[0]['bolge'], 'AKDENIZ')
check("örnek kasanın ili dolu", bool(hit[0]['il']), True)
# Çoklu kasa kuralı: bir sahada birden fazla kasa olabilir
from collections import Counter
cnt = Counter(r['saha'] for r in rows if r['saha'])
top = cnt.most_common(1)[0]
check("en çok kasası olan sahada birden fazla kasa var", top[1] > 1, True)
check("o satırda kasa adedi yazılı", [r for r in rows if r['saha'] == top[0]][0]['saha_kasa'], top[1])
# Ayrık kasalar saha alanı olmadan gelir
ayrik = [r for r in rows if not r['saha']]
check("ayrık kasanın sahası boş", all(r['saha'] == '' for r in ayrik), True)
check("ayrık kasanın bölgesi AYRIK", ayrik[0]['bolge'], 'AYRIK')
check("kodsuz kasa sayısı == eşleştirme kodu olmayanlar",
      len([r for r in rows if not r['kod_eslestirme']]), oz['kodsuz'])
# Kapsam daraldığı için eşleşmeyen sayısı da küçük: bunlar Akdeniz'de olup saha
# listesinde karşılığı olmayan kasalar (Müşteri "CUSTOMER/TEM" adlılar vb.).
check("eşleşmeyen kasalar var", len(ayrik) > 50, True)
check("kapsam dışı bölge adı kalmadı (Tokat/Samsun/İzmir kasası yok)",
      [r for r in rows if 'TOKAT' in r['ad'].upper() or 'SAMSUN' in r['ad'].upper()], [])

print("--- rtn_match_kasalar: sentetik uçlar ---")
syn_st = [{'saha': 'GL77_02416_TESTMAHALLESI', 'il': 'ANTALYA', 'ilce': 'TEST', 'mahalle': '',
           'extra': {'SAHA KODU': '02416', 'İşletme': 'AKDENIZ'}}]
syn = [{'id': 'NE=1', 'ad': '2416-RTN11111_TEST', 'kod': '2416', 'no': '11111',
        'yer': 'TEST', 'rtn': True, 'cihaz': 'OptiX RTN 950', 'ip': '10.0.0.1'}]
sres = app.rtn_match_kasalar(syn, syn_st)
check("sıfırlı kod (02416 ↔ 2416) eşleşir", sres['kasalar'][0]['saha'], 'GL77_02416_TESTMAHALLESI')
check("sahaya bağlı sayıldı", sres['ozet']['eslesen'], 1)
check("ayrıksız", sres['ozet']['ayrik'], 0)
syn2 = [{'id': 'NE=2', 'ad': 'BASKASISEHIRI-RTN12345', 'kod': 'BASKASISEHIRI', 'no': '12345',
         'yer': '', 'rtn': True, 'cihaz': '', 'ip': ''}]
sres2 = app.rtn_match_kasalar(syn2, syn_st)
check("saha listesinde olmayan kasa ayrık sayılır", sres2['kasalar'][0]['bolge'], 'AYRIK')
check("boş kasa listesi güvenli", app.rtn_match_kasalar([], syn_st)['ozet']['eslesen'], 0)
# Saha Excel'i işletme alanı vermezse bölge TOPOLOJİDEN (kapsam adından) gelir
syn_st3 = [{'saha': 'GL77_02416_TESTMAHALLESI', 'il': 'ANTALYA', 'ilce': '', 'extra': {}}]
sres3 = app.rtn_match_kasalar(syn, syn_st3)
check("işletme alanı yoksa bölge kapsam adı olur",
      sres3['kasalar'][0]['bolge'], app.RTN_REGION_NAME_DEFAULT)


class FakeRtnApi(app.Api):
    """_parse_station_excel sahte: gerçek Excel/CDP/AĞ gerekmez.

    rtn_overview'nin AĞ TRAFİĞİ OLMADIĞINI kanıtlamak için _topo_eval ve
    _mml_eval çağrılmaya gelince patlar.
    """

    def __init__(self, stations=None, station_path=None, snapshot_path=None):
        super().__init__()
        self._rtn_stations = stations if stations is not None else []
        self._active_filepath = station_path
        self._last_station_excel = None
        self._snapshot_path = snapshot_path
        self.eval_calls = 0

    def _parse_station_excel(self, filepath):
        return {'station_list': self._rtn_stations,
                'filename': os.path.basename(filepath),
                'extra_cols': []}, None

    def _topo_eval(self, *a, **k):
        self.eval_calls += 1
        raise AssertionError('rtn_overview topo_eval çağırmamalı!')

    def _mml_eval(self, *a, **k):
        self.eval_calls += 1
        raise AssertionError('rtn_overview mml_eval çağırmamalı!')


print("--- Api.rtn_overview ---")
api = FakeRtnApi(stations=stations, station_path=FIX_STATIONS)
ov = api.rtn_overview()
check("başarılı", ov['success'], True)
check("toplam", ov['total'], 954)
check("saha kaynağı dosya adı", ov['station_source'], os.path.basename(FIX_STATIONS))
check("saha sayısı", ov['station_count'], 1099)
check("anlık görüntü dosyası", ov['snapshot_file'], os.path.basename(FIX_SNAPSHOT))
check("anlık görüntü zamanı dolu", bool(ov['snapshot_at']), True)
check("KAPSAM arayüze taşınıyor (bölge)", ov['bolge'], 'AKDENIZ(ANTALYA)')
check("KAPSAM arayüze taşınıyor (alt ağ objId)", ov['root'], '2849681')
check("KAPSAM arayüze taşınıyor (kapsam anahtarı)", ov['kapsam'], 'akdeniz')
check("AĞ İSTEK YOK (topo/mml eval çağrılmadı)", api.eval_calls, 0)
check("kasalar geldi", len(ov['kasalar']), 954)
check("ozet geldi", ov['ozet']['eslesen'], 870)

# Saha listesi seçili değilse eşleşme yok ama uygulama çökmez
api2 = FakeRtnApi(stations=stations, station_path=None)
ov2 = api2.rtn_overview()
check("saha dosyası yoksa success True kalır", ov2['success'], True)
check("saha kaynağı boş", ov2['station_source'], '')
check("saha dosyası yoksa hiçbir kasa bağlanmaz", ov2['ozet']['eslesen'], 0)
check("kullanıcı uyarabiliriz (kodsuz+kodlu ayrık)", ov2['ozet']['ayrik'], 954)

# RTN_SNAPSHOT_FILE ile yol değiştirilebilir + olmayan dosya anlaşılır hata verir
os.environ['RTN_SNAPSHOT_FILE'] = '/yok/böyle/dosya.json'
ov3 = api.rtn_overview()
check("olmayan anlık görüntü success False", ov3['success'], False)
check("olmayan anlık görüntüde hata var", 'bulunamadı' in ov3['error'], True)
del os.environ['RTN_SNAPSHOT_FILE']

# Ortam değişkeni gerçekten yolu değiştiriyor mu?
os.environ['RTN_SNAPSHOT_FILE'] = FIX_SNAPSHOT
ov4 = api.rtn_overview()
check("ortam değişkeni yolu kullanıyor", ov4['snapshot_file'], os.path.basename(FIX_SNAPSHOT))
del os.environ['RTN_SNAPSHOT_FILE']

print("--- Api.rtn_refresh_snapshot (ağa ÇIKMADAN, cdp sahte) ---")
import shutil as _shutil
import tempfile
from unittest import mock


class FakeRefreshApi(app.Api):
    """0.2.20 sekmesi varmış gibi davranır; gerçek CDP/ağ çağrısı yok."""

    def __init__(self, tab=True):
        super().__init__()
        self._has_tab = tab

    def _rtn_find_tab(self):
        if not self._has_tab:
            return None
        return {'url': 'https://192.0.2.20:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html',
                'webSocketDebuggerUrl': 'ws://sahte'}


def _payload(names=None, aborted=None, err=None, chunks=1, requests=103):
    d = {'total': len(names or []), 'chunks': chunks, 'names': names or [],
         'aborted': aborted, 'requests': requests,
         'lastStatus': 401 if aborted else 200}
    if err:
        d = {'err': err, 'requests': requests}
    return json.dumps(d, ensure_ascii=False)


tmpdir = tempfile.mkdtemp(prefix='rtn_refresh_')
snap = os.path.join(tmpdir, 'rtn_snap.json')
backup = os.path.join(tmpdir, 'rtn_prev.json')
with open(snap, 'w', encoding='utf-8') as f:
    json.dump({'total': 1, 'names': ['NE=1|ESKI_KASA|OptiX RTN 950|1.1.1.1']}, f)
_eski = os.environ.get('RTN_SNAPSHOT_FILE')
os.environ['RTN_SNAPSHOT_FILE'] = snap

try:
    with mock.patch('rtn.RTN_SNAPSHOT_BACKUP', backup):
        api_r = FakeRefreshApi()

        # 1) Başarılı tazeleme → dosya yazılır, eski dosya YEDEKLENİR
        with mock.patch('live_sources.cdp_evaluate_js',
                        lambda *a, **k: _payload(['NE=5|A4153-RTN1_X|OptiX RTN 950|10.0.0.5'])):
            r1 = api_r.rtn_refresh_snapshot()
        check("tazeleme başarılı", r1['success'], True)
        check("okunan kasa", r1['okunan'], 1)
        check("yedek adı döner", r1['yedek'], 'rtn_prev.json')
        yeni = json.load(open(snap, encoding='utf-8'))
        check("yeni dosyada yeni kasa var", yeni['names'][0].startswith('NE=5|A4153'), True)
        check("yeni dosyada çekim zamanı var", bool(yeni.get('cekim')), True)
        check("eski dosya yedeklendi",
              json.load(open(backup, encoding='utf-8'))['names'][0].startswith('NE=1|ESKI'), True)
        check("atomik yazma (tmp dosya kalmadı)", os.path.exists(snap + '.tmp'), False)

        # 2) 401 → DUR, dosya DEĞİŞMEZ (oturum riski)
        with mock.patch('live_sources.cdp_evaluate_js',
                        lambda *a, **k: _payload(['NE=9|YENI_AMA_YAZILMAMALI|X|1.1.1.1'],
                                                 aborted='/rest/phyinvmgrservice/v1/nes -> 401')):
            r2 = api_r.rtn_refresh_snapshot()
        check("401'de success False", r2['success'], False)
        check("401 işaretlendi", r2.get('aborted'), True)
        check("401'de oturum riski uyarısı", 'OTURUM RİSKİ' in r2['error'], True)
        check("401'de dosya DEĞİŞMEDİ",
              json.load(open(snap, encoding='utf-8'))['names'][0].startswith('NE=5|A4153'), True)

        # 3) Kuru çalıştırma → dosya yazılmaz
        with mock.patch('live_sources.cdp_evaluate_js',
                        lambda *a, **k: _payload(['NE=7|DENEME|X|1.1.1.1'], chunks=1, requests=2)):
            r3 = api_r.rtn_refresh_snapshot(dry_run=True)
        check("kuru çalıştırma başarılı", r3['success'], True)
        check("kuru çalıştırma işaretli", r3.get('dry_run'), True)
        check("kuru çalıştırma dosyaya yazmadı",
              json.load(open(snap, encoding='utf-8'))['names'][0].startswith('NE=5|A4153'), True)

        # 4) Jeton yok / boş yanıt → dosya değişmez
        with mock.patch('live_sources.cdp_evaluate_js',
                        lambda *a, **k: _payload(err='jeton yok (homePageCsrfToken)')):
            r4 = api_r.rtn_refresh_snapshot()
        check("jeton yoksa success False", r4['success'], False)
        check("jeton uyarısı anlaşılır", 'jeton yok' in r4['error'], True)
        with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: _payload([])):
            r5 = api_r.rtn_refresh_snapshot()
        check("boş okuma yazmaz", r5['success'], False)
        check("boş okuma uyarısı", 'boş' in r5['error'], True)
        check("boş okuma sonrası dosya değişmedi",
              json.load(open(snap, encoding='utf-8'))['names'][0].startswith('NE=5|A4153'), True)

        # 5) Sekme yok → anlaşılır hata (ağ hiç denenmez)
        with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: (_ for _ in ()).throw(AssertionError('çağrılmamalı'))):
            r6 = FakeRefreshApi(tab=False).rtn_refresh_snapshot()
        check("sekme yoksa success False", r6['success'], False)
        check("sekme yoksa chrome_unavailable", r6.get('chrome_unavailable'), True)
        check("sekme yoksa anlaşılır mesaj", 'Chrome' in r6['error'], True)

        # 6) KAPSAM: varsayılan = AKDENIZ(ANTALYA) alt ağı; 'tum' = tüm Türkiye kökü
        gonderilen = {}

        def _yakala(ws, js, **k):
            gonderilen['js'] = js
            return _payload(['NE=5|A4153-RTN1_X|OptiX RTN 950|10.0.0.5'])

        with mock.patch('live_sources.cdp_evaluate_js', _yakala):
            r7 = api_r.rtn_refresh_snapshot()
        check("varsayılan kapsam akdeniz", r7['kapsam'], 'akdeniz')
        check("varsayılan kapsamda bölge adı döner", r7['bolge'], 'AKDENIZ(ANTALYA)')
        check("varsayılan kapsamda alt ağ objId JS'e gömülür",
              "var ROOT = '2849681';" in gonderilen['js'], True)
        check("kapsam alt ağı dosyaya yazılır",
              json.load(open(snap, encoding='utf-8'))['bolge'], 'AKDENIZ(ANTALYA)')
        check("kapsam alt ağı dosyada objId olarak durur",
              json.load(open(snap, encoding='utf-8'))['root'], '2849681')

        with mock.patch('live_sources.cdp_evaluate_js', _yakala):
            r8 = api_r.rtn_refresh_snapshot(kapsam='tum')
        check("tüm Türkiye kapsamı seçilebilir", r8['kapsam'], 'tum')
        check("tüm Türkiye kapsamında kök 102 gömülür",
              "var ROOT = '102';" in gonderilen['js'], True)
        check("tüm Türkiye kapsamında bölge etiketi", r8['bolge'], 'TÜM TÜRKİYE')
        # Kapsamı bilinmeyen değer → güvenli varsayılan (bölge)
        with mock.patch('live_sources.cdp_evaluate_js', _yakala):
            r9 = api_r.rtn_refresh_snapshot(kapsam='bilinmeyen')
        check("bilinmeyen kapsam bölgeye düşer",
              (r9['kapsam'], "var ROOT = '2849681';" in gonderilen['js']), ('akdeniz', True))
finally:
    if _eski is None:
        os.environ.pop('RTN_SNAPSHOT_FILE', None)
    else:
        os.environ['RTN_SNAPSHOT_FILE'] = _eski
    _shutil.rmtree(tmpdir, ignore_errors=True)

check("değişken dosyası yoksa varsayılan anlık görüntüye yazılır",
      app.RTN_SNAPSHOT_DEFAULT.endswith(os.path.join('bench', 'rtn_nes_demo.json')), True)
check("yedek dosyası ayrı ad (tek dosya döner)",
      app.RTN_SNAPSHOT_BACKUP.endswith('rtn_nes_prev.json'), True)
check("tazeleme JS'i 401/403'te DURUR",
      "if (r.status === 401 || r.status === 403)" in app.RTN_SNAPSHOT_JS, True)
check("tazeleme JS'i yalnız kanıtlanmış uçları kullanır",
      sorted(set(re.findall(r"/rest/[a-z]+/v1/[a-z.]+", app.RTN_SNAPSHOT_JS))),
      ['/rest/phyinvmgrservice/v1/nes', '/rest/topowebsite/v1/commands'])
check("tazeleme JS'i kuru çalıştırma bayrağını taşır", '__DRY__' in app.RTN_SNAPSHOT_JS, True)
check("tazeleme JS'i kök objId için yer tutucu taşır", '__ROOT__' in app.RTN_SNAPSHOT_JS, True)
check("kapsam alt ağı varsayılanı AKDENIZ(ANTALYA)",
      app._rtn_region_subnet(), '2849681')
check("Api sınıfında tüm-Türkiye kökü kalmadı (kapsam modül düzeyinde)",
      hasattr(app.Api, 'RTN_ROOT_SUBNET'), False)
check("sekme işareti değişmedi", app.Api.RTN_TAB_MARK, 'indexforwebswing')
check("RTN ana makinesi sabitlendi (ATN 0.2.30 karışmasın)",
      app.Api.RTN_HOST_MARK, '192.0.2.20')

print("--- sekme bulma: yalnız 0.2.20 (ATN 0.2.30 + Login dışlanır) ---")


class _FakeJsonResp:
    def __init__(self, items):
        self.status_code = 200
        self._items = items

    def json(self):
        return self._items


_TAB_ATN = {'type': 'page', 'title': 'ATN',
            'url': 'https://192.0.2.30:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html#page=x',
            'webSocketDebuggerUrl': 'ws://atn'}
_TAB_RTN = {'type': 'page', 'title': 'RTN',
            'url': 'https://192.0.2.20:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html#page=x',
            'webSocketDebuggerUrl': 'ws://rtn'}
_TAB_LOGIN = {'type': 'page', 'title': 'Login',
              'url': 'https://192.0.2.20:31943/unisso/login.action?service=x',
              'webSocketDebuggerUrl': 'ws://login'}
_secme_api = app.Api()
with mock.patch('api_rtn.requests.get',
                lambda *a, **k: _FakeJsonResp([_TAB_LOGIN, _TAB_ATN, _TAB_RTN])):
    _t = _secme_api._rtn_find_tab()
check("_rtn_find_tab Login ve ATN'i atlar, RTN'i seçer",
      (_t or {}).get('webSocketDebuggerUrl'), 'ws://rtn')
with mock.patch('api_rtn.requests.get',
                lambda *a, **k: _FakeJsonResp([_TAB_LOGIN, _TAB_ATN])):
    _t2 = _secme_api._rtn_find_tab()
check("_rtn_find_tab yalnız ATN/Login varken None döner (yanlış NMS'e istek gitmez)",
      _t2, None)
with mock.patch('api_rtn.requests.get',
                lambda *a, **k: _FakeJsonResp([_TAB_ATN, _TAB_RTN, _TAB_ATN])):
    _tabs = _secme_api._rtn_alarm_tabs()
check("_rtn_alarm_tabs yalnız RTN sekmelerini toplar",
      sorted(set(x['webSocketDebuggerUrl'] for x in _tabs)), ['ws://rtn'])
# 401 → oturum düşüyor; kanıtlanmış kara liste kodda dursun ve tazeleme JS'i
# YALNIZ kanıtlanmış güvenli komutları kullansın.
# Kara liste güncellendi: `query.children.link.info` (401 → oturum düştü) ve
# `query.link.info` (geçersiz komut: "iemp.topo.ui.operate.name.illegal").
check("kara liste tanımlı (401 dönen + geçersiz komut)",
      sorted(app.RTN_BLACKLIST_CMDS), ['query.children.link.info', 'query.link.info'])
check("kara liste yolları tanımlı (fiber/topo)",
      app.RTN_BLACKLIST_PATHS, ('/rest/transmsgadapter/v1/fiber/topo',))
check("tazeleme JS'i kara listedeki komutu ASLA kullanmaz",
      [c for c in app.RTN_BLACKLIST_CMDS if c in app.RTN_SNAPSHOT_JS], [])
check("tazeleme JS'i kara listedeki yola dokunmaz",
      [p for p in app.RTN_BLACKLIST_PATHS if p in app.RTN_SNAPSHOT_JS], [])
check("kod link komutunun durumunu belgeliyor (status=3, 200)",
      'query.link.info' in open(os.path.join(os.path.dirname(app.__file__), 'rtn.py'), encoding='utf-8').read(), True)

print("--- arayüz kancaları ---")
with open(SRC, encoding='utf-8') as f:
    js = f.read()
with open(HTML, encoding='utf-8') as f:
    html = f.read()

def_m = re.search(r'const TAB_DEFS = \[(.*?)\n    \];', js, re.S)
tab_keys = re.findall(r"key: '([a-z]+)'", def_m.group(1)) if def_m else []
check("TAB_DEFS rtn İÇERMEZ (alt kategori sekmesi kaldırıldı)", 'rtn' not in tab_keys, True)
check("index.html'de alt tab-rtn düğmesi YOK", 'id="tab-rtn"' not in html, True)
check("üst RTN ana sekmesi duruyor", 'id="master-tab-rtn"' in html, True)
check("RTN Kasaları üst RTN > Saha paneline taşındı",
      'id="rtn-pane-saha"' in html and 'id="rtn-count"' in html, True)
check("eski rtn-section kaldırıldı", 'id="rtn-section"' not in html, True)
map_m = re.search(r'const tabs = \{([^}]*)\};', js)
check("selectCategory haritasında rtn YOK", "rtn: 'tab-rtn'" not in (map_m.group(1) if map_m else ''), True)
check("selectCategory'de rtn paneli kalmadı", "cat === 'rtn'" not in js, True)
check("RTN Kasaları Saha alt sekmesinde yükleniyor",
      "if (key === 'saha')" in js and "rtnInitTab()" in js, True)
check("bölge sayacı (rtn-count) dolduruluyor",
      "document.getElementById('rtn-count')" in js, True)

for fn in ('rtnInitTab', 'rtnReload', 'rtnLoad', 'rtnRender', 'rtnSearch', 'rtnSetFilter',
           'rtnSort', 'rtnMore', '_rtnFilteredRows', 'rtnExportCsv',
           'rtnRefreshSnapshot', 'rtnSnapshotBusy'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)

check("veri rtn_overview'dan geliyor", "_apiCall('rtn_overview')" in js, True)
check("saha dosyası yokken varsayılan filtre boş tablo göstermez",
      "if (!res.station_source && _rtnFilter === 'bagli') _rtnFilter = 'tumu';" in js, True)
check("varsayılan filtre Akdeniz kapsamı", "let _rtnFilter = 'bagli';" in js, True)
check("tablo satır sınırı var (10.000 satır DOM'u yormaz)", 'RTN_ROW_LIMIT' in js, True)
check("arama normalize ederek yapılıyor", 'normalizeTr(_rtnQuery' in js, True)
check("CSV dışa aktarma var", "function rtnExportCsv(" in js, True)
check("index.html'de tazeleme düğmesi var", 'id="rtn-snapshot-btn"' in html, True)
check("tazeleme düğmesi onay ister", 'if (!window.confirm(msg)) return;' in js, True)
check("tazeleme onayı 401 davranışını söyler", '401/403 gelirse okuma HEMEN durur' in js, True)
check("tazeleme onayı KAPSAMI yazar (tüm Türkiye değil)",
      'KAPSAM: AKDENIZ(ANTALYA) alt ağı' in js, True)
check("üst satır bölge kapsamını gösterir",
      "Bölge: " in js and "_esc(data.bolge || 'AKDENIZ(ANTALYA)')" in js, True)
check("arayüz kapsamı index.html'de de yazılı",
      'Kapsam: AKDENIZ(ANTALYA)' in html, True)
check("eşleşmeyen kasa etiketi 'Sahaya bağlanamayan'",
      "label: '⚪ Sahaya bağlanamayan'" in js, True)
check("Bölge sütunu uzun kapsam adını kısaltır (AKDENIZ(ANTALYA) → AKDENIZ)",
      'function rtnRegionShort(' in js and 'rtnRegionShort(r.bolge)' in js, True)
check("eski 'Diğer bölge' filtresi kaldırıldı", 'Diğer bölge' in js, False)
check("tazeleme sunucu yöntemini çağırır", "_apiCall('rtn_refresh_snapshot')" in js, True)
check("tazeleme sırasında düğme kilitlenir (çift çalışmaz)",
      'function rtnSnapshotBusy(' in js and 'if (_rtnRefreshing) return;' in js, True)
check("tazeleme sonrası veri yeniden yüklenir", 'await rtnLoad(true);' in js, True)
check("tazeleme durumu kullanıcıya gösterilir", 'id="rtn-snapshot-status"' in html, True)
check("sıralanabilir sütun başlıkları", "function rtnSort(" in js, True)
print("--- 🔗 Api.rtn_fetch_links (gerçek linkler, ağa ÇIKMADAN) ---")

check("link komutu KANITLANMIŞ komut", app.RTN_LINK_CMD, 'search.topo.ne.subnet.link')
check("query.link.info KARA LİSTEDE (geçersiz: iemp.topo.ui.operate.name.illegal)",
      'query.link.info' in app.RTN_BLACKLIST_CMDS, True)
check("link JS'i yalnız o komutu kullanır",
      sorted(set(re.findall(r'/rest/[a-z]+/v1/[a-z]+', app.RTN_LINK_JS))),
      ['/rest/topowebsite/v1/commands'])
check("link JS'i type=link ile sorar", "type: 'link'" in app.RTN_LINK_JS, True)
check("link JS'i topoId=101 (Physical Topology) kullanır", "topoId: '101'" in app.RTN_LINK_JS, True)
check("link JS'i 401/403'te durur",
      "if (r.status === 401 || r.status === 403)" in app.RTN_LINK_JS, True)
check("link JS'i kara listedeki komuta dokunmaz",
      [c for c in app.RTN_BLACKLIST_CMDS if c in app.RTN_LINK_JS], [])

_ltmp = tempfile.mkdtemp(prefix='rtn_links_')
_lpath = os.path.join(_ltmp, 'links.json')
_lprev = os.environ.get('RTN_LINKS_FILE')
os.environ['RTN_LINKS_FILE'] = _lpath


class FakeLinkApi(app.Api):
    def _rtn_find_tab(self):
        return {'url': 'https://192.0.2.20:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html',
                'webSocketDebuggerUrl': 'ws://sahte'}


def _link_payload(obj):
    return json.dumps(obj)


try:
    _lk = FakeLinkApi()
    with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: _link_payload({
            'http': 200, 'kosullar': [{'kosul': '', 'status': 1, 'amountLink': 2, 'link': 2}],
            'links': [{'id': 1, 'name': 'A-B', 'aEndNativeId': 'NE=1', 'zEndNativeId': 'NE=2'}],
            'ornekLink': {'id': 1, 'name': 'A-B', 'aEndNativeId': 'NE=1', 'zEndNativeId': 'NE=2'}})):
        rl = _lk.rtn_fetch_links()
    check("link çekme başarılı", rl['success'], True)
    check("link sayısı", rl['link_sayisi'], 1)
    check("dosyaya yazıldı", os.path.exists(_lpath), True)
    check("yerel link okuma", len(app.rtn_read_links()), 1)
    check("örnek link alanları döner (alan adlarını öğrenmek için)",
          sorted(rl['ornekLink'].keys()), ['aEndNativeId', 'id', 'name', 'zEndNativeId'])

    with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: _link_payload(
            {'http': 200, 'kosullar': [{'kosul': '', 'status': 3, 'amountLink': 0, 'hataKodu': 'x'}]})):
        rl2 = _lk.rtn_fetch_links()
    check("link dönmezse success False", rl2['success'], False)
    check("link dönmezse anlaşılır hata", 'link dönmedi' in rl2['error'], True)

    with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: _link_payload(
            {'aborted': 'search.topo.ne.subnet.link -> 401'})):
        rl3 = _lk.rtn_fetch_links()
    check("401'de durur", rl3.get('aborted'), True)
    check("401'de dosya KORUNUR", len(app.rtn_read_links()), 1)

    with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: _link_payload(
            {'err': 'jeton yok (giris yapilmamis)'})):
        rl4 = _lk.rtn_fetch_links()
    check("jeton yoksa anlaşılır hata", 'jeton yok' in rl4['error'], True)

    with mock.patch('live_sources.cdp_evaluate_js', lambda *a, **k: (_ for _ in ()).throw(AssertionError('çağrılmamalı'))):
        class _NoTab(app.Api):
            def _rtn_find_tab(self):
                return None
        rl5 = _NoTab().rtn_fetch_links()
    check("sekme yoksa chrome_unavailable", rl5.get('chrome_unavailable'), True)
    check("varsayılan link dosyası bench altında",
          app.RTN_LINKS_DEFAULT.endswith(os.path.join('bench', 'rtn_links_demo.json')), True)
    check("rtn_overview linkleri de taşır", 'rtn_read_links()' in open(os.path.join(os.path.dirname(app.__file__), 'api_rtn.py'), encoding='utf-8').read(), True)
finally:
    if _lprev is None:
        os.environ.pop('RTN_LINKS_FILE', None)
    else:
        os.environ['RTN_LINKS_FILE'] = _lprev
    _shutil.rmtree(_ltmp, ignore_errors=True)

print("--- 🕸️ grafik görünümü (arayüz kancaları) ---")
for fn in ('rtnSetView', 'rtnGraphBuild', 'rtnGraphDraw', 'rtnGraphFit', 'rtnGraphZoom',
           'rtnGraphPick', 'rtnGraphDetail', 'rtnGraphCloseDetail', '_rtnGraphBind',
           'rtnClusterRadius', 'rtnClustersOf', 'rtnRowSection', 'rtnModelColor',
           'rtnModelTag', 'rtnSetSection', 'rtnGraphSections', 'rtnFillSectionSelect'):
    check(f"JS grafik fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("grafik canvas'ı var", 'id="rtn-graph"' in html, True)
check("grafik bölüm seçicisi var", 'id="rtn-graph-section"' in html, True)
check("tablo/grafik düğmesi var", 'id="rtn-view-btn"' in html, True)
check("düğme rtnSetView'e bağlı", "rtnSetView(_rtnView === 'grafik' ? 'tablo' : 'grafik')" in html, True)
check("detay paneli var", 'id="rtn-graph-detail"' in html, True)
check("saha adı etiketi kapatılabilir", 'id="rtn-graph-labels"' in html, True)

_graf = js[js.index('🕸️ GRAFİK GÖRÜNÜMÜ'):js.index('function rtnExportCsv')]
check("grafik bloğu ayrı bulundu", len(_graf) > 6000, True)
check("grafikte SARI renk YOK (kullanıcı istisnası)",
      ('#fbbf24' in _graf) or ('#f59e0b' in _graf) or ('#facc15' in _graf), False)
check("model renkleri tanımlı (950/380AX/910/905/310)",
      all(c in _graf for c in ('#22d3ee', '#f472b6', '#a78bfa', '#fb923c', '#94a3b8')), True)
check("uydurma link çizilmediği açıkça yazılı",
      'gerçek radyo linki DEĞİL' in _graf, True)
check("link verisinin 401 döndüğü kullanıcıya söyleniyor",
      'wavelink' in _graf.lower() and '401' in _graf, True)
check("bölüm (section) algılama saha adından", 'rtnSectionOf(r.saha)' in js, True)
check("bölüm öneki kuralı (EN/B/GL/SR/TN + 2 rakam)",
      '/^(?:EN|B|GL|SR|TN)\\d{2}$/' in js, True)
check("kullanıcı 'Tüm bölümler' derse otomatik seçim yapılmaz",
      '_rtnSectionChosen = true;' in js, True)
check("otomatik bölüm seçimi kullanıcıya bildirilir", '(otomatik)' in js, True)
check("etiket çakışması engellenir (measureText + kutu)",
      'measureText(label).width' in js and 'cakisik' in js, True)
check("fare ile kaydırma + tekerlek zoom + seçim",
      ("addEventListener('wheel'" in _graf) and ("addEventListener('pointerdown'" in _graf)
      and ('setPointerCapture' in _graf), True)
check("çift tık = sığdır", "addEventListener('dblclick', () => rtnGraphFit())" in _graf, True)
for fn in ('rtnFetchLinks', 'rtnBuildLinkPairs', 'rtnLinkEnd', 'rtnKasaIndex'):
    check(f"JS link fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("canlı link düğmesi var", 'id="rtn-links-btn"' in html, True)
check("link düğmesi KAPALI ve gerekçeli (17.10: doğrudan çağrı oturumu düşürdü)",
      'id="rtn-links-btn" disabled' in html and 'KAPATILDI' in html
      and 'oturumunu düşürdü' in html, True)
check("UI'dan doğrudan link çağrısı KALDIRILDI (artık pasif yakalama)",
      "_apiCall('rtn_fetch_links'" not in js and 'pasif yakalama ile derlenir' in js, True)
check("bulunan linkler grafiğe yeşil çizilir", 'rgba(52,211,153,0.62)' in js, True)
check("gerçek link lejantı var", 'yeşil kalın çizgi = GERÇEK link' in js, True)
check("aynı link çifti iki kez çizilmez", 'gorulen.has(anahtar)' in js, True)
check("link ucu YALNIZ tam eşleşmeyle bağlanır (yanlış link çizilmez)",
      'const na = idx.get(normalizeTr(String(a)).trim());' in js, True)
check("tablodan grafiğe geçerken veri yüklenir",
      'if (_rtnView === \'grafik\') { _rtnGraphBind(); rtnGraphBuild(); return; }' in js, True)

rtn_block = js[js.index('🛰️ RTN KASALARI'):js.index('🗺️ RTN MAIN TOPOLOGY')]
check("RTN UI bloğunda ağ isteği yok (fetch/XHR yok)",
      ('fetch(' in rtn_block) or ('XMLHttpRequest' in rtn_block), False)
check("RTN UI bloğu tanımlı ve yeterince büyük", len(rtn_block) > 3000, True)

print("--- 🗺️ RTN Main Topology (pasif yakalanan bölge grafiği) ---")
TOPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bench', 'rtn_topo_region.json')
check("topoloji veri dosyası var", os.path.exists(TOPO), True)
with open(TOPO, encoding='utf-8') as f:
    topo = json.load(f)
check("topoloji kaynağı pasif yakalama", 'pasif yakalama' in (topo.get('kaynak') or ''), True)
ozt = topo.get('ozet') or {}
nodes_t = topo.get('nodes') or {}
links_t = topo.get('links') or []
ext_t = topo.get('ext') or {}
check("özet kasa sayısı = düğüm sayısı", ozt.get('kasa'), len(nodes_t))
check("özet link sayısı = link sayısı", ozt.get('link'), len(links_t))
check("kapsam: tüm demo kasalar grafikte", ozt.get('kasa', 0) >= 900, True)
check("bölge grafiği için yeterli link (≥1.200)", len(links_t) >= 1200, True)
check("saha sayısı özetle uyumlu", ozt.get('saha'), len(topo.get('sahalar') or []))
check("sahalar dolu (≥10)", len(topo.get('sahalar') or []) >= 10, True)
check("her sahanın kasası > 0", all(s['kasa'] > 0 for s in topo['sahalar']), True)
check("sahalar şehir bilgisi taşır", all(s['sehir'] for s in topo['sahalar']), True)
check("her link ucu: düğüm VEYA dış uç sözlüğünde",
      all(l[1] in nodes_t and (l[2] == '' or l[2] in nodes_t or l[2] in ext_t)
          for l in links_t), True)
check("her kasa saha bilgisi taşır (dizi 7 alan)",
      all(len(n) >= 7 and n[6] for n in nodes_t.values()), True)
check("konum verisi (posX/posY) sayısal",
      all(isinstance(n[3], (int, float)) and isinstance(n[4], (int, float))
          for n in list(nodes_t.values())), True)
check("link tipi adları: 310=Fiber, 312=Cable",
      [topo.get('tip_ad', {}).get('310'), topo.get('tip_ad', {}).get('312')],
      ['Fiber', 'Cable'])
check("bölge adı AKDENIZ(ANTALYA)", (topo.get('bolge') or {}).get('ad'), 'AKDENIZ(ANTALYA)')
check("iki ucu kasa içi link oranı yüksek (≥1.200)", ozt.get('link_ic', 0) >= 1200, True)

print("--- Api.rtn_topology (yalnız disk, ağa ÇIKMAZ) ---")
_ap_t = FakeRtnApi(stations=stations)
_rt = _ap_t.rtn_topology()
check("rtn_topology başarılı", _rt['success'], True)
check("rtn_topology AĞ İSTEĞİ YOK", _ap_t.eval_calls, 0)
check("rtn_topology kasa sayısı", len(_rt['nodes']) >= 900, True)
check("rtn_topology link taşır", len(_rt['links']) >= 1200, True)
check("rtn_topology saha listesi", len(_rt['sahalar']) >= 10, True)
os.environ['RTN_TOPO_FILE'] = '/yok/böyle/topo.json'
_rt2 = _ap_t.rtn_topology()
check("olmayan topoloji dosyası success False", _rt2['success'], False)
check("olmayan topoloji dosyası anlaşılır hata", 'bulunamadı' in _rt2['error'], True)
del os.environ['RTN_TOPO_FILE']
check("varsayılan topoloji dosyası bench altında",
      app.RTN_TOPO_DEFAULT.endswith(os.path.join('bench', 'rtn_topo_region.json')), True)

print("--- 🗺️ Main Topology arayüz kancaları ---")
for fn in ('rtnTopoActivate', 'rtnTopoLoad', 'rtnTopoRenderAll', 'rtnTopoFillSahas',
           'rtnTopoCityChange', 'rtnTopoSahaChange', 'rtnTopoBuildView', 'rtnTopoCanvas',
           'rtnTopoFit', 'rtnTopoEtiket', 'rtnTopoModelKisa', 'rtnTopoK', 'rtnTopoDraw', 'rtnTopoLegend', 'rtnTopoAlarmOverlay',
           'rtnTopoSearch', 'rtnTopoDetail', 'rtnTopoSelClear', 'rtnTopoHit', 'rtnTopoBind'):
    check(f"JS topo fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("topo verisi API'den geliyor", "_apiCall('rtn_topology')" in js, True)
check("sekme geçişi topo panosunu tetikler", 'rtnTopoActivate(key);' in js, True)
check("canlı alarm okuyucusuyla işaretleme", "rtnAlarmsFetch('alarm', true)" in js, True)
check("canvas var", 'id="rtn-topo-canvas"' in html, True)
check("şehir seçici var", 'id="rtn-topo-city"' in html, True)
check("saha seçici var", 'id="rtn-topo-saha"' in html, True)
check("kasa arama kutusu var", 'id="rtn-topo-search"' in html, True)
check("canlı alarm düğmesi var", 'id="rtn-topo-alarm-btn"' in html, True)
check("yenileme düğmesi var", 'id="rtn-topo-reload-btn"' in html, True)
check("özet şeridi var", 'id="rtn-topo-summary"' in html, True)
check("kasa detay paneli var", 'id="rtn-topo-detail"' in html, True)
check("lejant var", 'id="rtn-topo-legend"' in html, True)
check("eski yer tutucu metin kalktı", 'Veri çekimi ayrı bir iş' in html, False)
_tb = js[js.index('RTN MAIN TOPOLOGY'):js.index('HARİTA SEKMESİ')]
check("topo bloğunda ağ isteği yok (fetch/XHR yok)",
      ('fetch(' in _tb) or ('XMLHttpRequest' in _tb), False)
check("topo bloğu tanımlı ve yeterince büyük", len(_tb) > 15000, True)
check("etiket: RTN numarası düşülür (saha kodu + saha ismi)", 'function rtnTopoEtiket(' in _tb and r'-RTN\d+_' in _tb, True)
check("etiket: eski 18 karakter kırpma kalktı", 'ad.length > 18' not in _tb, True)
check("etiket: zoom eşiği kalktı (etiketler ölçekten bağımsız denenir)", 'v.scale > 0.55' not in _tb, True)
check("etiket: üst üste binenler çizilmez (measureText kutusu)", ('measureText' in _tb) and ('cakisik' in _tb), True)
_ornek_ham = None
for _v in nodes_t.values():
    if str(_v[0]).startswith('3766-RTN2483159_'):
        _ornek_ham = str(_v[0]); break
check("kullanıcı örneği fixture'da (3766-RTN2483159_CAMLITEPE)", _ornek_ham, '3766-RTN2483159_CAMLITEPE')
check("örnek etiket dönüşümü kod-isim'e iner", re.sub(r'-RTN\d+_', '-', _ornek_ham or ''), '3766-CAMLITEPE')
check("kutu: kısa model etiketi (OptiX RTN 950A → 950A)", 'function rtnTopoModelKisa(' in _tb, True)
check("kutu: yeşil model kutusu + yuvarlatma (#10b981/roundRect)", ("'#10b981'" in _tb) and ('roundRect' in _tb), True)
check("alarm: severity renkleri (L1-L4) kutuda (_sahaSevColor)", '_sahaSevColor' in _tb, True)
check("alarm: düzelmişler sayılır (kayit.temiz++)", 'kayit.temiz++' in _tb, True)
check("alarm: düzelmiş → yeşil kutu + kırmızı çerçeve", "cizgi = '#ef4444'" in _tb, True)
check("kutu isabeti: kutu ölçüsü + pay (tık)", 'Math.abs(y - my) > halfH' in _tb, True)
check("zoom: katsayı fonksiyonu (rtnTopoK 0.5..4)", ('function rtnTopoK(' in _tb) and ('Math.min(4, v.scale / b)' in _tb), True)
check("zoom: sığdırma temel ölçeği kaydedilir (baseScale)", 'v.baseScale = v.scale' in _tb, True)
check("zoom: yazı/kutu ölçekle büyür (24*k kutu, 7.5*k model, 10*k etiket)", all(x in _tb for x in ['24 * k', '7.5 * k', '10 * k']), True)
check("zoom: kutu isabeti ölçekle (halfW/halfH)", ('halfW = 12 * k + 3' in _tb) and ('halfH = 8 * k + 3' in _tb), True)
check("lejant: düzelmiş alarm + severity açıklaması", 'düzelmiş alarm' in _tb, True)
CSS_T = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src', 'style.css')
with open(CSS_T, encoding='utf-8') as f:
    css_t = f.read()
check("select açılır listesi koyu tema (color-scheme)", 'select { color-scheme: dark; }' in css_t, True)
check("select option koyu zemin + açık yazı", ('select option' in css_t) and ('#e5e7eb' in css_t), True)
check("topo select'lerinde satır içi color-scheme (2 adet)", html.count('color-scheme:dark'), 2)

print("--- sonuc ---")
print(f"SONUC: {passed}/{passed + failed} PASS" if failed == 0 else f"SONUC: {failed} FAIL ({passed} pass)")
sys.exit(1 if failed else 0)
