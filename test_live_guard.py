# -*- coding: utf-8 -*-
"""Canlı Mains/Kapı/Tüm Alarmlar: sekme seçimi + boş okuma koruması (ağsız, sahte Chrome)."""
import json
import os
import sys

# Windows konsolu cp1254 (charmap) olduğu için "→" gibi karakterler UnicodeEncodeError
# veriyordu ve paket, testlere hiç ulaşmadan düşüyordu. Çıktıyı UTF-8'e çevir — projedeki
# diğer paketlerle (test_topo.py, test_rtn.py …) aynı yaklaşım.
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import app  # noqa: E402
import api_ows  # noqa: E402
import live_sources  # noqa: E402

PASS = FAIL = 0
def check(name, got, exp):
    global PASS, FAIL
    if got == exp:
        PASS += 1; print('  OK  ', name)
    else:
        FAIL += 1; print('  FAIL', name, ':', repr(got), '!=', repr(exp))

BASE = 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/'
MAINS = {'type': 'page', 'title': 'Browse Current Alarms by Status - [AKDENIZ_1_SKUTUK] - Access', 'url': BASE + 'fmBrowseByStatus', 'webSocketDebuggerUrl': 'ws://x/mains'}
KAPI = {'type': 'page', 'title': 'Current Alarms - [AKDENIZ_6/15_SKUTUK] - Access', 'url': BASE + 'fmAlarmView', 'webSocketDebuggerUrl': 'ws://x/kapi'}
TUM = {'type': 'page', 'title': 'Current Alarms - [AKDENIZ_LTE_TUM ALARMLAR_SKUTUK] - Access', 'url': BASE + 'fmAlarmView@@x', 'webSocketDebuggerUrl': 'ws://x/tum'}
MML = {'type': 'page', 'title': 'MML Command - Access', 'url': BASE + 'Access_MML_Command', 'webSocketDebuggerUrl': 'ws://x/mml'}
TOPO = {'type': 'page', 'title': 'Main Topology - Access', 'url': BASE + 'Access_MainTopoTitle', 'webSocketDebuggerUrl': 'ws://x/topo'}

api = app.Api()
scraped = []
CALLS = []
SCRAPE = {}
def fake_scrape(tab, kw=None, fallback_to_all=True, mode='live', want_cached=False):
    scraped.append(tab['webSocketDebuggerUrl'])
    CALLS.append({'ws': tab['webSocketDebuggerUrl'], 'mode': mode, 'want_cached': want_cached})
    return dict(SCRAPE.get(tab['webSocketDebuggerUrl'], {'success': True, 'items': [], 'names': [], 'source': 'Chrome'}))
api._scrape_cdp_tab = fake_scrape
TABS = [MAINS, KAPI, TUM, MML, TOPO]
api._live_chrome_tabs = lambda: (True, list(TABS))
VIS = {'hidden': False, 'frames': 1, 'shown': 1}
_real_eval = live_sources.cdp_evaluate_js
live_sources.cdp_evaluate_js = lambda ws, js, timeout=4, await_promise=False: json.dumps(VIS)

def items(n):
    return [{'name': 'SAHA_%d' % i} for i in range(n)]

print('--- doğru sekme seçimi ---')
api.extract_chrome_ows_data(); check('Mains → fmBrowseByStatus', scraped[-1], 'ws://x/mains')
api.extract_chrome_door_data(); check('Kapı → 6/15 görünümü', scraped[-1], 'ws://x/kapi')
api.extract_chrome_all_alarms_data(); check('Tüm → TUM ALARMLAR başlıklı', scraped[-1], 'ws://x/tum')

print('--- Tüm Alarmlar: ilk okuma sayfa önbelleğinden ---')
api._tumalarm_cache_items = []
SCRAPE['ws://x/tum'] = {'success': True, 'items': items(3), 'source': 'Chrome (test)'}
r = api.extract_chrome_all_alarms_data()
check('Tüm ilk okuma önbellek ister', CALLS[-1]['want_cached'], True)
check('Tüm ilk okuma kayıtları doldurur', len(r.get('items') or []), 3)
check('Tüm kayıtlar süreç belleğine alınır', len(getattr(api, '_tumalarm_cache_items', []) or []), 3)
api.extract_chrome_all_alarms_data()
check('Tüm sonraki okuma önbellek istemez', CALLS[-1]['want_cached'], False)
SCRAPE['ws://x/tum'] = {'success': True, 'items': [], 'names': [], 'source': 'Chrome'}

print('--- sayfa önbelleği (unchanged) kayıtları taşır ---')
FAKE_JS = {}
def _cached_eval(ws, js, timeout=6, await_promise=False):
    FAKE_JS['js'] = js
    return json.dumps({'api': True, 'unchanged': True, 'total': 318, 'cached': 2,
                       'items': items(2), 'debug': {}})
live_sources.cdp_evaluate_js = _cached_eval
rc = api_ows.OwsMixin._scrape_cdp_tab(api, TUM, mode='all', want_cached=True)
check('önbellek yanıtı kayıtları taşır', (rc.get('unchanged'), len(rc.get('items') or [])), (True, 2))
check('önbellek bayrağı JS\'e geçer', 'var wantCached = true' in FAKE_JS.get('js', ''), True)
live_sources.cdp_evaluate_js = lambda ws, js, timeout=4, await_promise=False: json.dumps(VIS)

print('--- sekme başka sayfaya geçince YANLIŞ sekme okunmaz, liste korunur ---')
TABS[:] = [KAPI, TUM, MML, TOPO]            # Mains sekmesi Main Topology'ye geçti
n0 = len(scraped)
r = api.extract_chrome_ows_data()
check('Mains yok → başarısız', r['success'], False)
check('Mains yok → keep işareti', r.get('keep'), True)
check('başka sekme TARANMADI', len(scraped), n0)
TABS[:] = [MAINS, TUM, MML]
r = api.extract_chrome_door_data()
check('Kapı yok → Tüm Alarmlar okunmaz', (r['success'], r.get('keep'), len(scraped)), (False, True, n0))
TABS[:] = [MAINS, KAPI, MML]
r = api.extract_chrome_all_alarms_data()
check('Tüm yok → Mains/Kapı okunmaz', (r['success'], r.get('keep'), len(scraped)), (False, True, n0))
api._all_alarms_url = BASE + 'fmAlarmView'      # adres ipucu Kapı sekmesine de uyar
TABS[:] = [MAINS, KAPI, TUM]
api.extract_chrome_all_alarms_data(); check('aynı URL ipucunda başlığı uyan seçilir', scraped[-1], 'ws://x/tum')
api._all_alarms_url = ''
api._live_chrome_tabs = lambda: (False, [])
r = api.extract_chrome_ows_data()
check('Chrome kapalı → keep yok, bekleme', (r['success'], r.get('keep'), r.get('chrome_unavailable')), (False, None, True))
api._live_chrome_tabs = lambda: (True, list(TABS))

print('--- boş okuma koruması ---')
TABS[:] = [MAINS, KAPI, TUM]
SCRAPE['ws://x/mains'] = {'success': True, 'items': items(5), 'source': 'Chrome (Mains)'}
r = api.extract_chrome_ows_data(); check('dolu okuma geçer', len(r['items']), 5)
SCRAPE['ws://x/mains'] = {'success': True, 'items': [], 'source': 'Chrome (Mains)'}
VIS = {'hidden': True, 'frames': 1, 'shown': 0}
for i in range(6):
    r = api.extract_chrome_ows_data()
check('gizli sayfada boş okuma hep kısmi', r.get('partial'), True)
check('neden yazılır', 'görünür değil' in r.get('partial_reason', ''), True)
VIS = {'hidden': False, 'frames': 1, 'shown': 0}
r = api.extract_chrome_ows_data(); check('iframe gizliyse de kısmi', r.get('partial'), True)
VIS = {'hidden': False, 'frames': 1, 'shown': 1}
api._live_guard_state = {'ows': {'last': 5, 'zeros': 0}}
r1 = api.extract_chrome_ows_data(); r2 = api.extract_chrome_ows_data(); r3 = api.extract_chrome_ows_data()
check('görünür: 1. boş okuma doğrulanıyor', (r1.get('partial'), 'doğrulanıyor' in r1.get('partial_reason', '')), (True, True))
check('görünür: 2. boş okuma doğrulanıyor', r2.get('partial'), True)
check('görünür: 3. boş okuma KABUL', (r3.get('partial'), len(r3['items'])), (None, 0))
r4 = api.extract_chrome_ows_data(); check('kabulden sonra boş okuma normal', r4.get('partial'), None)
api._live_guard_state = {'ows': {'last': 5, 'zeros': 0}}
VIS = {'hidden': True}
SCRAPE['ws://x/mains'] = {'success': True, 'items': [], 'source': 'Chrome (Mains) · REST tam'}
r = api.extract_chrome_ows_data(); check('REST teyitli boşluk gizlide bile kabul', r.get('partial'), None)
api._live_guard_state = {'tumalarm': {'last': 9, 'zeros': 0}}
SCRAPE['ws://x/tum'] = {'success': True, 'items': [], 'debug': {'api': True}}
r = api.extract_chrome_all_alarms_data(); check('Tüm: REST API boşluğu kabul', r.get('partial'), None)
SCRAPE['ws://x/kapi'] = {'success': True, 'unchanged': True, 'items': []}
api._live_guard_state = {'kapi': {'last': 3, 'zeros': 0}}
r = api.extract_chrome_door_data(); check('değişiklik yok yanıtı dokunulmaz', (r.get('unchanged'), r.get('partial')), (True, None))
SCRAPE['ws://x/kapi'] = {'success': False, 'error': 'x'}
r = api.extract_chrome_door_data(); check('hata yanıtı dokunulmaz', r.get('partial'), None)

print('--- sekme listesi önbelleği ---')
calls = []
class _R:
    status_code = 200
    def json(self): return [MAINS, KAPI, TUM]
_real_get = api_ows.requests.get
api_ows.requests.get = lambda url, timeout=None: (calls.append(url), _R())[1]
del api._live_chrome_tabs
api._live_tabs_cache = None
api.extract_chrome_ows_data(); api.extract_chrome_door_data(); api.extract_chrome_all_alarms_data()
check('3 kaynak → 1 HTTP isteği', len(calls), 1)
api._live_tabs_cache = (0, True, [])
api.extract_chrome_ows_data(); check('süre dolunca yeniden sorulur', len(calls), 2)
api_ows.requests.get = _real_get
live_sources.cdp_evaluate_js = _real_eval

print('--- arayüz ---')
js = open(os.path.join(HERE, 'src', 'app.js'), encoding='utf-8').read()
check('Kapı kısmi okumada listeyi korur', 'res.partial && _kapiStationNames.length' in js, True)
check('Tüm Alarmlar kısmi okumada listeyi korur', 'res.partial && _tumalarmStationItems.length' in js, True)
check('Mains keep mesajı', 'res.keep && _owsStationNames.length' in js, True)

print('\nSONUC: %d/%d PASS' % (PASS, PASS + FAIL) if not FAIL else '\nSONUC: %d FAIL (%d pass)' % (FAIL, PASS))
sys.exit(1 if FAIL else 0)
