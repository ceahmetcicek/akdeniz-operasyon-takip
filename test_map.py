# -*- coding: utf-8 -*-
"""Harita sekmesi testleri: Arvento ekip okuma + sekme/UI bağlantısı.

Kendi kendine yeter: Chrome/Arvento'ya bağlanmaz, ağ kullanmaz. CDP çağrısı
sahte yanıtla değiştirilir; gerçek okuma `map_vehicles()` içinde tek yerde.
"""
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import api_map as mapmod

results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


PAYLOAD = {
    'ok': True, 'total': 3, 'count': 2,
    'vehicles': [
        {'id': '467050', 'plaka': '34PDC157', 'sofor': 'TARIK KESKİN', 'grup': 'AKDENİZ KAMYONET',
         'arac': 'Kamyonet', 'hiz': 42.7, 'kontak': True, 'adres': 'Manavgat, Antalya',
         'il': 'Antalya', 'ilce': 'Manavgat', 'lat': 36.767479, 'lon': 31.664963},
        {'id': '467051', 'plaka': '07ABC07', 'sofor': '', 'grup': '', 'hiz': 0,
         'kontak': False, 'adres': '', 'il': 'Antalya', 'ilce': 'Kepez',
         'lat': 36.9, 'lon': 30.7},
        {'id': '467052', 'plaka': 'KONUMSUZ', 'lat': None, 'lon': None},
    ]
}

# --- T1: temel ayrıştırma -------------------------------------------------
vehicles, err = mapmod.parse_arvento_devices(json.dumps(PAYLOAD))
check('T1 araçlar ayrıştırıldı', err is None and len(vehicles) == 2, 'adet=%s hata=%s' % (len(vehicles), err))
v0 = vehicles[0] if vehicles else {}
check('T1b plaka/sürücü/hız', (v0.get('plaka'), v0.get('sofor'), v0.get('hiz')) == ('34PDC157', 'TARIK KESKİN', 42.7),
      '%s/%s/%s' % (v0.get('plaka'), v0.get('sofor'), v0.get('hiz')))
check('T1c kontak bilgisi', (v0.get('kontak'), vehicles[1].get('kontak')) == (True, False),
      '%s/%s' % (v0.get('kontak'), vehicles[1].get('kontak')))
check('T1d koordinat sayısal', (v0.get('lat'), v0.get('lon')) == (36.767479, 31.664963),
      '%s,%s' % (v0.get('lat'), v0.get('lon')))
# Haritada plaka değil SAHA EKİBİ adı yazılır: sürücü (ALİ KABA …), yoksa grup.
check('T1e ekip adı (sürücü → grup)', (v0.get('ekip'), vehicles[1].get('ekip')) == ('TARIK KESKİN', ''),
      '%s/%s' % (v0.get('ekip'), vehicles[1].get('ekip')))
grup_only, _ = mapmod.parse_arvento_devices(json.dumps(
    {'ok': True, 'vehicles': [{'plaka': 'X', 'sofor': '', 'grup': 'AKDENİZ KAMYONET', 'lat': 36.8, 'lon': 30.7}]}))
check('T1f sürücü boşsa grup adı yedek', (grup_only[0]['ekip'] if grup_only else None) == 'AKDENİZ KAMYONET',
      str(grup_only[0]['ekip'] if grup_only else None))
check('T1g plaka ekip adı yerine kullanılmaz',
      vehicles[1].get('ekip') != vehicles[1].get('plaka'),
      '%s/%s' % (vehicles[1].get('ekip'), vehicles[1].get('plaka')))

# 6 hizmet ili dışındaki (İstanbul/Ege) ekipler haritaya girmez; ili boş olan atılmaz.
mixed = {'ok': True, 'vehicles': [
    {'plaka': 'ANT', 'il': 'Antalya', 'lat': 36.8, 'lon': 30.7},
    {'plaka': 'IST', 'il': 'İstanbul', 'lat': 41.0, 'lon': 29.0},
    {'plaka': 'IZM', 'il': 'İzmir', 'lat': 38.4, 'lon': 27.1},
    {'plaka': 'AFY', 'il': 'Afyonkarahisar', 'lat': 38.7, 'lon': 30.5},
    {'plaka': 'KON', 'il': 'Konya', 'lat': 37.9, 'lon': 32.5},
    {'plaka': 'BIL', 'il': '', 'lat': 36.9, 'lon': 30.6},
]}
six, err6 = mapmod.parse_arvento_devices(json.dumps(mixed))
check('T1h 6 il dışı ekipler elenir (İstanbul/İzmir)',
      err6 is None and [v['plaka'] for v in six] == ['ANT', 'AFY', 'KON', 'BIL'],
      str([v['plaka'] for v in (six or [])]))

# --- T2: CDP bazen JSON'u string içinde döndürür ---------------------------
vehicles2, err2 = mapmod.parse_arvento_devices(json.dumps(json.dumps(PAYLOAD)))
check('T2 çift kodlanmış JSON', err2 is None and len(vehicles2) == 2, 'adet=%s hata=%s' % (len(vehicles2), err2))

# --- T3: sayfa hazır değil (ok:false) -------------------------------------
_, err3 = mapmod.parse_arvento_devices(json.dumps({'ok': False, 'reason': 'GlobalDeviceManager bulunamadı'}))
check('T3 sayfa hazır değil hatası', 'GlobalDeviceManager' in (err3 or ''), str(err3))

# --- T4: bozuk yanıt ------------------------------------------------------
_, err4 = mapmod.parse_arvento_devices('<html>giriş sayfası</html>')
check('T4 bozuk yanıt hatası', bool(err4), str(err4))
_, err5 = mapmod.parse_arvento_devices(None)
check('T4b boş yanıt hatası', bool(err5), str(err5))

# --- T5: geçersiz koordinat atlanır ---------------------------------------
bad = {'ok': True, 'vehicles': [{'plaka': 'X', 'lat': 200, 'lon': 30}, {'plaka': 'Y', 'lat': 0, 'lon': 0}]}
vehicles5, err5b = mapmod.parse_arvento_devices(json.dumps(bad))
check('T5 geçersiz koordinatlar atlandı', err5b is None and vehicles5 == [], str(vehicles5))


# --- T6/T7: köprü yöntemleri (Chrome yok / Arvento sekmesi yok / başarılı) --
class _Stub(mapmod.MapMixin):
    def __init__(self, chrome_ok, tabs):
        self._c, self._t = chrome_ok, tabs

    def _live_chrome_tabs(self):
        return self._c, self._t


r6 = _Stub(False, []).map_vehicles()
check('T6 Chrome yoksa anlaşılır hata', (not r6.get('success')) and 'Chrome' in (r6.get('error') or ''),
      str(r6.get('error'))[:70])

r7 = _Stub(True, [{'url': 'https://192.0.2.10:31943/ossfacewebsite/', 'title': 'OSSFace'}]).map_vehicles()
check('T7 Arvento sekmesi yoksa hata', (not r7.get('success')) and 'Arvento' in (r7.get('error') or ''),
      str(r7.get('error'))[:70])

real_cdp = mapmod.live_sources.cdp_evaluate_js
try:
    mapmod.live_sources.cdp_evaluate_js = lambda ws, js, timeout=8: json.dumps(PAYLOAD)
    r8 = _Stub(True, [{'url': 'https://web.arvento.com/?sid=x', 'title': 'Arvento',
                       'webSocketDebuggerUrl': 'ws://127.0.0.1:9222/devtools/page/X'}]).map_vehicles()
    check('T8 Arvento sekmesinden araçlar okundu',
          r8.get('success') and r8.get('count') == 2 and r8.get('vehicles')[0]['plaka'] == '34PDC157',
          'adet=%s kaynak=%s' % (r8.get('count'), r8.get('source')))
finally:
    mapmod.live_sources.cdp_evaluate_js = real_cdp

# --- T9: Api sınıfına bağlandı --------------------------------------------
import app as appmod
api = appmod.Api()
check('T9 Api.map_vehicles var', callable(getattr(api, 'map_vehicles', None)), str(type(api)))
check('T9b tüm mixinler korundu', all(hasattr(api, m) for m in ('analyze', 'load_stations_only', 'load_in_arvento'.replace('load_', 'open_'))), '')

# --- T10: arayüz bağlantısı ------------------------------------------------
js = open(os.path.join(BASE, 'src', 'app.js'), encoding='utf-8').read()
html = open(os.path.join(BASE, 'index.html'), encoding='utf-8').read()
css = open(os.path.join(BASE, 'src', 'style.css'), encoding='utf-8').read()
check('T10 TAB_DEFS harita kategori sekmesinden çıkarıldı',
      "{ key: 'harita'," not in js and 'const TAB_DEFS = [' in js, '')
check('T10b index.html master sekme düğmesi', 'id="master-tab-harita"' in html, '')
check('T10c harita bölümü', 'id="harita-section"' in html and 'id="harita-map"' in html, '')
check('T10d selectMaster harita eşlemesi',
      "if (key === 'harita') haritaInitTab();" in js and 'id="master-harita"' in html, '')
check('T10e leaflet yerelden yükleniyor',
      'vendor/leaflet/leaflet.js' in html and 'vendor/leaflet/leaflet.css' in html, '')
check('T10f mains vurgusu + ekip katmanı',
      '_haritaMainsSet' in js and 'haritaRenderVehicles' in js and 'harita-mains-icon' in css, '')
check('T10g harita CSS + aktif sekme rengi',
      '#harita-map' in css and '.category-tab.active-harita' in css, '')
check('T10h renderTable haritada tabloyu gizler',
      "selectedCategory === 'mml' || selectedCategory === 'saha'" in js, '')

# --- T12: 🗺️ Harita ana sekmesi (tek giriş: saha + alarm + ekip) -------------
check('T12 master sekme düğmesi + pane + harita kabı',
      'id="master-tab-harita"' in html and 'id="master-harita"' in html and 'id="harita-map"' in html, '')
check('T12b MASTER_KEYS harita + tembel aktivasyon',
      "const MASTER_KEYS = ['m2000', 'harita', 'rtn', 'atn'];" in js and
      "if (key === 'harita') haritaInitTab();" in js, '')
check('T12c kaynak yerine onay kutusu + alarm filtresi',
      'id="harita-show-alarms"' in html and 'id="harita-alarm-type"' in html and
      'harita-source' not in html and 'haritaCollect' in js, '')
check('T12d spesifik alarm filtresi + saha listesi + haritada odak',
      'haritaFillAlarmTypes' in js and 'haritaRenderAlarmList' in js and 'haritaFocus' in js, '')
check('T12e ekip etiketi plaka değil ekip adı', "v.ekip || v.sofor || v.grup" in js, '')
check('T12f harita CSS (grid · liste · legend)',
      '#harita-map' in css and '.harita-grid' in css and '.harita-row' in css and '.hl-alarm' in css, '')
check('T12g eski ayrı harita/alarm-map sekmesi kalmadı',
      'id="tab-harita"' not in html and 'id="master-alarmmap"' not in html and
      "harita: 'tab-harita'" not in js and 'harita-source' not in js, '')
check('T12h alarm verisi M2000 → Tüm Alarmlar listesinden',
      '_tumalarmStationItems' in js and 'haritaFetchAlarms' in js and
      'tumalarmFetch' in js, '')
check('T13 master harita açıkken ekip/alarm döngüsü, kapalıyken durur',
      '_haritaMasterVisible()' in js and 'haritaStartAuto' in js and 'haritaStopAuto' in js, '')

# --- T11: leaflet dosyaları gerçek --------------------------------------
lt = os.path.join(BASE, 'vendor', 'leaflet', 'leaflet.js')
ltcss = os.path.join(BASE, 'vendor', 'leaflet', 'leaflet.css')
ok11 = os.path.isfile(lt) and os.path.getsize(lt) > 100000 and os.path.isfile(ltcss)
check('T11 leaflet dosyaları yerelde', ok11,
      '%s KB' % (round(os.path.getsize(lt) / 1024) if os.path.isfile(lt) else 0))

# --- T14: ekip etiketi zoom eşiği (uzakta nokta, yakında isim) ---------------
check('T14 ekip etiketi zoom eşiği + nokta stili',
      'getZoom() >= 11' in js and 'harita-vehicle-dot' in js and
      'harita-vehicle-dot' in css and 'zoomend' in js, '')

# --- T15: OSRM gerçek yol rotası ayrıştırma (ağsız) -------------------------
OSRM_OK = {
    'code': 'Ok',
    'routes': [{
        'distance': 7560.5, 'duration': 495.2,
        'geometry': {'coordinates': [[30.7133, 36.8969], [30.7000, 36.8900], [30.6500, 36.8800]]},
    }],
}
route15, err15 = mapmod.parse_osrm_route(OSRM_OK)
check('T15 OSRM rota ayrıştırma (mesafe/süre/geometry)',
      err15 is None and route15 and route15['distance_m'] == 7560.5 and
      route15['duration_s'] == 495.2 and len(route15['geometry']) == 3 and
      route15['geometry'][0] == [36.8969, 30.7133],
      str(route15)[:90])
route15b, err15b = mapmod.parse_osrm_route({'code': 'NoRoute', 'routes': []})
check('T15b OSRM rotasız yanıt açık hata döner', route15b is None and 'NoRoute' in (err15b or ''),
      str(err15b))
route15c, err15c = mapmod.parse_osrm_route({
    'code': 'Ok', 'routes': [{'distance': 10, 'duration': 2,
                              'geometry': {'coordinates': [[30.7, 36.8]]}}]})
check('T15c OSRM eksik geometri reddedilir', route15c is None and bool(err15c), str(err15c))
check('T15d Api.map_route var', callable(getattr(api, 'map_route', None)), str(type(api)))
r15e = api.map_route(0, 0, 36.8, 30.7)
check('T15e map_route boş koordinat reddi', not r15e.get('success') and 'koordinat' in (r15e.get('error') or ''),
      str(r15e.get('error')))
check('T15f rota paneli + saha tıklama + ekip renkleri',
      'id="harita-route-panel"' in html and 'haritaRouteToSite' in js and
      'map_route' in js and 'harita-route-panel' in css and
      '--veh-color' in js and 'var(--veh-color' in css and '.hl-route' in css, '')

# --- T16: Potansiyel Girişler (150 m / 5 dk durma) -------------------------
check('T16 Potansiyel Girişler alt sekmesi + eşikler',
      'girisler-sub-potansiyel' in html and 'potansiyel-girisler-panel' in html and
      'POTENTIAL_RADIUS_M = 150' in js and 'POTENTIAL_MIN_MS = 5 * 60 * 1000' in js and
      'potentialScanNow' in js and 'potentialStartMonitor' in js and
      '.girisler-subtab' in css and '.potential-table' in css, '')
check('T16b potansiyel sağ tık → rapora giriş (ekip adı personel alanına)',
      'potentialCtxRoute' in js and 'omcEntryForSite' in js and
      'omcEntryForSite(e.site, e.team)' in js and
      'function omcEntryForSite(sahaName, personel)' in js and
      'pInp.value = String(prefillPersonel' in js and
      'oncontextmenu="potentialCtxRoute' in js, '')
check('T16g diğer sekmelerde personel yalnız potansiyel kaydından önerilir (canlı Arvento yok)',
      'potentialTeamForSite' in js and 'team = potentialTeamForSite(sahaName)' in js and
      'openOmcEntryModal(team)' in js, '')
check('T16f potansiyel kayıt sonrası listeden düşer',
      '_potentialDropAfterSave' in js and 'pendingSave' in js and
      'droppedPotential' in js and 'omcEntryForSite(e.site, e.team)' in js, '')
check('T16e potansiyel bildirim köprüsü',
      callable(getattr(api, 'notify_potential_entry', None)) and
      'notify_potential_entry' in js, '')
r16 = api.notify_potential_entry('', '')
check('T16c boş potansiyel bildirimi reddedilir',
      not r16.get('success') and 'Ekip' in (r16.get('error') or ''), str(r16.get('error')))

# Bildirim gerçekten masaüstüne gitmesin: plyer sahtelenir.
import types
_saved_plyer = sys.modules.get('plyer')
class _FakePotentialNotify:
    def __init__(self):
        self.calls = []
    def notify(self, **kwargs):
        self.calls.append(kwargs)
_fake_notification = _FakePotentialNotify()
_fake_plyer = types.ModuleType('plyer')
_fake_plyer.notification = _fake_notification
sys.modules['plyer'] = _fake_plyer
try:
    r16d = api.notify_potential_entry('TARIK KESKİN', 'MANAVGAT SAHA', 3, 42)
finally:
    if _saved_plyer is None:
        sys.modules.pop('plyer', None)
    else:
        sys.modules['plyer'] = _saved_plyer
check('T16d potansiyel bildirimi başlık/mesafe taşır',
      r16d.get('success') and len(_fake_notification.calls) == 1 and
      _fake_notification.calls[0].get('title') == '🚪 Potansiyel Giriş' and
      'TARIK KESKİN' in _fake_notification.calls[0].get('message', '') and
      '42 m' in _fake_notification.calls[0].get('message', ''),
      str(_fake_notification.calls)[:120])

# --- T17: Kapı "Araştır" (Arvento + Outlook Classic) --------------------
check('T17 Kapı Araştır düğmesi + köprü kancaları',
      'researchKapiSite' in js and 'Araştır' in js and 'research_site' in js and
      callable(getattr(api, 'research_site', None)), '')
r17 = api.research_site('')
check('T17b boş saha reddedilir', not r17.get('success') and 'Saha' in (r17.get('error') or ''),
      str(r17.get('error')))
_orig_ar = api.open_in_arvento
_orig_ol = api._outlook_search_inbox
_calls = {}
try:
    def _fake_ar(lat, lon, code):
        _calls['ar'] = (lat, lon, code)
        return {'success': True, 'tabFound': True, 'searchText': code}
    def _fake_ol(q):
        _calls['ol'] = q
        return {'success': True, 'folder': 'Gelen Kutusu', 'query': q}
    api.open_in_arvento = _fake_ar
    api._outlook_search_inbox = _fake_ol
    r17c = api.research_site('V6825 LÜTFİ ELVAN', 36.78, 31.44, 'V6825')
finally:
    api.open_in_arvento = _orig_ar
    api._outlook_search_inbox = _orig_ol
check('T17c Arvento + Outlook (yalnız kod) birlikte çağrılır',
      r17c.get('success') and r17c.get('both') and
      _calls.get('ar') == (36.78, 31.44, 'V6825') and
      _calls.get('ol') == 'V6825',   # Outlook'ta yalnız saha kodu aranır
      str(_calls)[:160])

# --- T18: tek ekip rengi (yalnız hareket/durma durumu değişir) -----------
check('T18 ekipler tek renk + hareket/durma ayrımı',
      '_HARITA_TEAM_COLORS' not in js and
      "return hiz > 1 ? '#22c55e' : '#f59e0b'" in js and
      'hl-idle' in html and 'hl-idle' in css, '')

# --- T19: alternatif 3D kule/OD görünümü ----------------------------------
check('T19 3D görünüm: harita üstünde (MapLibre, tembel yükleme) + tip/yükseklik okuyucu',
      'harita-view-3d' in html and 'id="harita-3d-map"' in html and 'harita-3d-canvas' not in html and
      "sc.src = 'vendor/maplibre/maplibre-gl.js'" in js and 'vendor/maplibre/maplibre-gl.js' not in html and
      os.path.isfile(os.path.join(BASE, 'vendor', 'maplibre', 'maplibre-gl.js')) and
      'harita3dDraw' in js and 'haritaSetView' in js and '_h3dInfo' in js and
      "nk === 'CONSTRUCTION TYPE'" in js and "nk === 'SITE SECTOR TYPE'" in js and
      'KULE YUKSEKLIGI' in js and "type: 'fill-extrusion'" in js and
      "maxZoom: 20.5" in js and '.harita-map-stack' in css, '')
check('T19b 3D: saha seçimi (arama + tıklama) ve 2D↔3D kamera eşleme',
      'id="harita-3d-search"' in html and 'function harita3dSelect(' in js and
      'function harita3dSearch(' in js and "map.on('click', id," in js and
      'function harita3dSyncBack(' in js and 'if (was3d) harita3dSyncBack();' in js and
      'h3d-pop' in css, '')

print('SONUC: %d/%d PASS' % (sum(1 for r in results if r), len(results)))
sys.exit(0 if all(results) else 1)
