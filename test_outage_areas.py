# -*- coding: utf-8 -*-
"""⚡ Bölgeler görünümü testleri: kesinti → mahalle listesi + sınır önbelleği.

Ağ kullanmaz: Nominatim yanıtı sahte oturumla verilir.
"""
import datetime
import json
import os
import sys
import tempfile
import time

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import outage_areas as oa

results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


NOW = datetime.datetime(2026, 10, 8, 8, 0)

# --- mahalle ayıklama ---
check('Mah. ayıklanır', oa.extract_mahalleler('ANTALYA,ALANYA,Konaklı Mah. Bölge bilgisi') == ['Konaklı'])
names = oa.extract_mahalleler('Etkilenen bolgeler: ÇAYIRBAĞ KÖYÜ, YENİ MAHALLESİ ve Cumhuriyet Mah.')
check('çoklu ad (köy + mahalle)', [oa.clean_mahalle(n) for n in names] == ['CAYIRBAG', 'YENI', 'CUMHURIYET'], str(names))
check('mahalle soneki temizlenir', oa.clean_mahalle('Akademi Mahallesi') == 'AKADEMI')
check('ad yoksa boş', oa.extract_mahalleler('Bakım çalışması') == [])

# --- liste kurma ---
areas = oa.build_outage_areas(
    aedas_outages=[
        {'plannedOutage': {'city': 'Antalya', 'county': 'Alanya', 'startDateTime': '2026-10-08 09:00:00',
                           'endDateTime': '2026-10-08 16:00:00', 'reason': 'Bakım',
                           'message': 'ANTALYA,ALANYA,Konaklı Mah.'}},
        {'plannedOutage': {'city': 'Antalya', 'county': 'Alanya', 'startDateTime': '2026-10-08 13:00:00',
                           'endDateTime': '2026-10-08 15:00:00', 'reason': 'Bakım', 'message': ''},
         'zone': {'district': 'Konaklı'}},
        {'plannedOutage': {'city': 'Antalya', 'county': 'Alanya', 'startDateTime': '2026-10-30 09:00:00',
                           'endDateTime': '2026-10-30 16:00:00', 'message': 'Kestel Mah.'}},
    ],
    medas_outages=[
        {'IlAdi': 'KONYA', 'IlceAdi': 'Selçuklu', 'MahalleKoyAdi': 'Akademi Mahallesi',
         'PlanlananBaslangic': '2026-10-08T09:00:00', 'PlanlananBitis': '2026-10-08T17:00:00', 'IlanTipi': 'Manevra'},
        {'IlAdi': 'ANKARA', 'IlceAdi': 'Çankaya', 'MahalleKoyAdi': 'Kızılay',
         'PlanlananBaslangic': '2026-10-08T09:00:00', 'PlanlananBitis': '2026-10-08T17:00:00'},
    ],
    oedas_outages=[{'district': 'Dinar', 'message': 'Etkilenen bolgeler: AKTOPRAK KÖYÜ',
                    'datetime_range': '08 Ekim 2026 09:00 - 08 Ekim 2026 16:00'}],
    medas_active=[{'IL_ADI': 'KONYA', 'ILCE_ADI': 'Merkez', 'MAHALLE_ADI': 'Konaklı',
                   'KESINTI_BASLAMA_TAR': '08.10.2026 00:01', 'OUTAGE_NO': '1'}],
    aedas_active=[{'outage_no': '2', 'ilceler': ['Manavgat'], 'mahalleler': ['Sorgun'],
                   'message': 'Şebeke arızası', 'start_time': '2026-10-07T23:26:18.000+03:00'}],
    now=NOW,
)
by = {(a['tur'], a['mahalle']): a for a in areas}
check('AEDAŞ planlı mahalle birleşti', ('planli', 'Konaklı') in by and len(by[('planli', 'Konaklı')]['zamanlar']) == 2,
      json.dumps(by.get(('planli', 'Konaklı')), ensure_ascii=False))
check('hafta dışı planlı alınmaz', ('planli', 'Kestel') not in by)
check('MEDAŞ planlı (Mahallesi soneki atılır)', ('planli', 'Akademi') in by)
check('MEDAŞ dışı il alınmaz', ('planli', 'Kızılay') not in by)
check('OEDAŞ metinden köy', ('planli', 'AKTOPRAK') in by and by[('planli', 'AKTOPRAK')]['ilce'] == 'Dinar')
check('MEDAŞ arıza', ('ariza', 'Konaklı') in by and by[('ariza', 'Konaklı')]['il'] == 'KONYA')
check('AEDAŞ arıza ilçesiyle', by.get(('ariza', 'Sorgun'), {}).get('ilce') == 'Manavgat')
check('arızalar sonda (üstte çizilir)', areas[-1]['tur'] == 'ariza' and areas[0]['tur'] == 'planli')
check('geo anahtarı türden bağımsız',
      by[('planli', 'Konaklı')]['geo'] == oa.geo_key('Antalya', 'Alanya', 'Konaklı Mahallesi'))

# --- yalnız BUGÜN + şu an sürüyor işareti ---
NOW2 = datetime.datetime(2026, 10, 8, 12, 0)
def _po(m, s_, e_):
    return {'plannedOutage': {'city': 'Antalya', 'county': 'Alanya', 'startDateTime': s_, 'endDateTime': e_,
                              'reason': 'Bakım', 'message': ''}, 'zone': {'district': m}}
td = {a['mahalle']: a for a in oa.build_outage_areas(aedas_outages=[
    _po('Dun', '2026-10-07 09:00:00', '2026-10-07 16:00:00'),
    _po('Yarin', '2026-10-09 09:00:00', '2026-10-09 16:00:00'),
    _po('Suruyor', '2026-10-08 09:00:00', '2026-10-08 16:00:00'),
    _po('Bitti', '2026-10-08 08:00:00', '2026-10-08 10:00:00'),
    _po('Baslamadi', '2026-10-08 14:00:00', '2026-10-08 17:00:00'),
    _po('Geceye', '2026-10-08 11:00:00', '2026-10-09 02:00:00'),
], now=NOW2)}
check('dün ve yarın haritaya alınmaz', 'Dun' not in td and 'Yarin' not in td, str(sorted(td)))
check('şu an süren işaretli', td['Suruyor']['simdi'] and td['Geceye']['simdi'])
check('bitmiş / başlamamış bugünkü planlı işaretsiz ama listede',
      td['Bitti']['simdi'] is False and td['Baslamadi']['simdi'] is False)

# --- arızalar: virgüllü mahalle listesi, sınırdan muaf, AEDAŞ il/ilçe/mahalle üçlüsü ---
check('virgüllü mahalle listesi ayrılır',
      [oa.clean_mahalle(x) for x in oa.split_mahalleler('ADALET Mah., FEVZİ PAŞA Mah.; ULUS Mah.')] == ['ADALET', 'FEVZI PASA', 'ULUS'])
many = [{'IlAdi': 'KONYA', 'IlceAdi': 'MERAM', 'MahalleKoyAdi': 'M%d' % i,
         'PlanlananBaslangic': '2026-10-08T09:00:00', 'PlanlananBitis': '2026-10-08T10:00:00'} for i in range(oa.MAX_AREAS + 50)]
cap = oa.build_outage_areas(
    medas_outages=many,
    medas_active=[{'IL_ADI': 'KONYA', 'ILCE_ADI': 'KARAPINAR', 'MAHALLE_ADI': 'ADALET Mah., FEVZİ PAŞA Mah., KESMEZ Mah.'}],
    aedas_active=[{'outage_no': '5', 'ilceler': ['Eğirdir', 'Yalvaç'], 'mahalleler': ['Yazla', 'Kumdanlı'],
                   'konumlar': [['ISPARTA', 'Eğirdir', 'Yazla'], ['ISPARTA', 'Yalvaç', 'Kumdanlı']]}],
    now=NOW)
cap_ar = [a for a in cap if a['tur'] == 'ariza']
check('çok planlı olsa da arızalar düşmez', len(cap_ar) == 5 and len(cap) - len(cap_ar) == oa.MAX_AREAS, str(len(cap_ar)))
check('MEDAŞ çoklu mahalle ayrı bölgeler', {a['mahalle'] for a in cap_ar if a['kaynak'] == 'MEDAŞ'} == {'ADALET', 'FEVZİ PAŞA', 'KESMEZ'})
check('AEDAŞ arıza: il sabit değil, ilçe–mahalle eşli',
      {(a['il'], a['ilce'], a['mahalle']) for a in cap_ar if a['kaynak'] == 'AEDAŞ'} ==
      {('ISPARTA', 'Eğirdir', 'Yazla'), ('ISPARTA', 'Yalvaç', 'Kumdanlı')})
check('çizim sırası: arızalar sonda (üstte)', cap[-1]['tur'] == 'ariza')

# --- sonuç seçimi ---
poly = {'type': 'Polygon', 'coordinates': [[[30, 37], [30.01, 37], [30.01, 37.01], [30, 37]]]}
pick = oa.pick_nominatim_result([
    {'lat': '41.0', 'lon': '29.0', 'geojson': poly},                       # İstanbul: bölge dışı
    {'lat': '37.0', 'lon': '30.0', 'geojson': {'type': 'Point', 'coordinates': [30, 37]}},
    {'lat': '37.005', 'lon': '30.005', 'geojson': poly},
])
check('bölge içi poligon tercih edilir', pick and pick['approx'] is False and pick['lat'] == 37.005)
pick = oa.pick_nominatim_result([{'lat': '37.0', 'lon': '30.0', 'geojson': {'type': 'Point'}}])
check('yalnız nokta → yaklaşık', pick and pick['approx'] is True and pick['geojson'] is None)
check('sonuç yoksa None', oa.pick_nominatim_result([]) is None)


# --- geocoder: önbellek + arka plan ---
class FakeResp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((params or {}).get('q'))
        q = (params or {}).get('q', '')
        if 'Yok' in q:
            return FakeResp([])
        return FakeResp([{'lat': '37.005', 'lon': '30.005', 'geojson': poly}])


oa.MIN_INTERVAL_S = 0
tmp = tempfile.mkdtemp()
path = os.path.join(tmp, 'geo.json')
sess = FakeSession()
g = oa.AreaGeocoder(path=path, session=sess)
items = [{'geo': oa.geo_key('Antalya', 'Alanya', 'Konaklı'), 'il': 'Antalya', 'ilce': 'Alanya', 'mahalle': 'Konaklı'},
         {'geo': oa.geo_key('Antalya', 'Alanya', 'Yok'), 'il': 'Antalya', 'ilce': 'Alanya', 'mahalle': 'Yok'}]
found, pending = g.lookup(items)
check('ilk sorguda hepsi bekliyor', found == {} and pending == 2)
for _ in range(50):
    if g._worker and not g._worker.is_alive():
        break
    time.sleep(0.05)
found, pending = g.lookup(items)
check('poligon geldi', found.get(items[0]['geo'], {}).get('geojson') == poly and pending == 0)
check('bulunamayan negatif önbellekte', found.get(items[1]['geo'], {}).get('miss') is True)
check('User-Agent ile tek tur istek', len(sess.calls) == 3, str(sess.calls))   # 1 + 2 (iki sorgu biçimi)
check('disk önbelleği yazıldı', os.path.exists(path))
g2 = oa.AreaGeocoder(path=path, session=FakeSession())
found2, pending2 = g2.lookup(items)
check('yeniden açılışta ağ yok', pending2 == 0 and len(found2) == 2 and not g2._session.calls)

# --- kuyruk önceliği: arıza, bekleyen planlıların önüne geçer ---
gq = oa.AreaGeocoder(path=os.path.join(tmp, 'q.json'), session=FakeSession())
gq._worker = type('W', (), {'is_alive': lambda self: True})()      # iş parçacığı başlamasın
pl = [{'geo': 'P%d' % i, 'il': 'K', 'ilce': 'M', 'mahalle': 'P%d' % i, 'tur': 'planli'} for i in range(4)]
gq.lookup(pl)
gq.lookup([{'geo': 'A1', 'il': 'K', 'ilce': 'M', 'mahalle': 'A1', 'tur': 'ariza'},
           {'geo': 'P3', 'il': 'K', 'ilce': 'M', 'mahalle': 'P3', 'tur': 'ariza'}])
order = [j[0] for j in gq._queue]
check('arıza kuyrukta öne alınır (çalışan iş yerinde kalır)', order[0] == 'P0' and set(order[1:3]) == {'A1', 'P3'}, str(order))

# --- Api köprüsü ---
import api_map
oa._GEOCODER = g2
res = api_map.MapMixin().map_outage_areas(items)
check('map_outage_areas: şekiller + kayıp sayısı',
      res['success'] and list(res['shapes']) == [items[0]['geo']] and res['missing'] == 1 and res['pending'] == 0,
      json.dumps(res, ensure_ascii=False)[:200])

# --- arayüz bağlantısı ---
html = open(os.path.join(BASE, 'index.html'), encoding='utf-8').read()
js = open(os.path.join(BASE, 'src', 'app.js'), encoding='utf-8').read()
check('⚡ Bölgeler düğmesi', 'id="harita-view-bolge"' in html and "haritaSetView('bolge')" in html)
check('bölge paneli', 'id="harita-bolge-panel"' in html)
check('analiz sonucu saklanır', 'allOutageAreas = result.data.outageAreas' in js)
check('köprü çağrısı', 'api.map_outage_areas(' in js)

print('\n%d/%d geçti' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
