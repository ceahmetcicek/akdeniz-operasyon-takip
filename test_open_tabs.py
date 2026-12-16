# -*- coding: utf-8 -*-
"""oss_open_alarm_tabs: eksik alarm sekmelerini açar, açık olanlara dokunmaz (ağsız)."""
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
MAINS = {'type': 'page', 'title': 'Browse Current Alarms by Status - [X] - Access', 'url': BASE + 'fmBrowseByStatus'}
KAPI = {'type': 'page', 'title': 'Current Alarms - [6/15] - Access', 'url': BASE + 'fmAlarmView'}
TUM = {'type': 'page', 'title': 'Current Alarms - [TUM ALARMLAR] - Access', 'url': BASE + 'fmAlarmView@@t'}

# /json/version yanıtı: port 9222 açık
class _R:
    status_code = 200
    def json(self): return {'Browser': 'Chrome/155'}
_orig_get = api_ows.requests.get
def fake_get(url, timeout=None):
    if '/json/version' in url and '9222' in url:
        return _R()
    raise OSError('kapalı')
api_ows.requests.get = fake_get

opened = []
live_sources._cdp_new_tab = lambda port, url, timeout=3.0: (opened.append((port, url)), {'id': 'new'})[1]

api = app.Api()
api._ows_url = BASE + 'fmBrowseByStatus?switch'
api._all_alarms_url = BASE + 'fmAlarmView@@t'
api._kapi_url = BASE + 'fmAlarmView'

print('--- hepsi kapalı → üçü de açılır ---')
TABS = []
api._live_chrome_tabs = lambda: (True, list(TABS))
api._live_tabs_cache = (0, True, [])
r = api.oss_open_alarm_tabs()
check('başarılı', r['success'], True)
check('3 sekme açıldı', r['opened'], 3)
check('mains açıldı', r['detail']['mains'], 'açıldı')
check('kapı açıldı', r['detail']['kapi'], 'açıldı')
check('tüm açıldı', r['detail']['tumalarm'], 'açıldı')
check('yeni sekme çağrıları port 9222', all(p == 9222 for p, u in opened), True)

print('--- bazıları açık → yalnız eksikler açılır ---')
opened.clear()
TABS = [MAINS, KAPI]
r = api.oss_open_alarm_tabs()
check('yalnız 1 açıldı', r['opened'], 1)
check('mains zaten açık', r['detail']['mains'], 'zaten açık')
check('kapı zaten açık', r['detail']['kapi'], 'zaten açık')
check('tüm açıldı', r['detail']['tumalarm'], 'açıldı')
check('yalnız tüm için yeni sekme', len(opened), 1)

print('--- adres yoksa o görünüm atlanır, çökmez ---')
opened.clear()
api._all_alarms_url = ''
TABS = [MAINS, KAPI]
r = api.oss_open_alarm_tabs()
check('adres yok mesajı', r['detail']['tumalarm'], "adres yok (Ayarlar'dan bir kez girin)")
check('hiç sekme açılmadı', len(opened), 0)

print('--- çağrıdaki adresler ayarı geçersiz kılar ---')
opened.clear()
TABS = []
api.oss_open_alarm_tabs({'mains': 'URL-M', 'kapi': 'URL-K', 'tumalarm': 'URL-T'})
check('çağrı adresleri kullanıldı', sorted(u for p, u in opened), ['URL-K', 'URL-M', 'URL-T'])

print('--- Chrome kapalı → açılamaz, güvenli ---')
api_ows.requests.get = lambda url, timeout=None: (_ for _ in ()).throw(OSError('kapalı'))
r = api.oss_open_alarm_tabs()
check('chrome kapalı → başarısız', r['success'], False)
check('chrome_unavailable işareti', r.get('chrome_unavailable'), True)
api_ows.requests.get = _orig_get

print('--- tüm sekmeler (gösterge tıklaması): Mains·Kapı·MML·Topo·RTN·ATN ---')
api_ows.requests.get = fake_get
MMLT = {'type': 'page', 'title': 'MML Command', 'url': BASE + 'Access_MML_Command'}
TOPOT = {'type': 'page', 'title': 'Main Topology', 'url': BASE + 'Access_MainTopoTitle'}
RTNT = {'type': 'page', 'title': 'RTN', 'url': 'https://192.0.2.20:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html#page=x'}
ATNT = {'type': 'page', 'title': 'ATN', 'url': 'https://192.0.2.30:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html#page=x'}
opened.clear()
TABS = []
r = api.oss_open_all_tabs()
check('6 sekme açıldı', r['opened'], 6)
check('RTN 0.2.20 adresi açıldı', any('0.2.20' in u for p, u in opened), True)
check('ATN 0.2.30 adresi açıldı', any('0.2.30' in u for p, u in opened), True)
check('MML açıldı', r['detail']['mml'], 'açıldı')
check('Topo açıldı', r['detail']['topo'], 'açıldı')
check('Tüm Alarmlar listede YOK (kullanıcı kendi açar)', 'tumalarm' in r['detail'], False)
opened.clear()
TABS = [MAINS, MMLT, TOPOT, RTNT, ATNT]
r = api.oss_open_all_tabs()
check('açık olanlar atlanır, yalnız Kapı açılır', r['opened'], 1)
check('Kapı açıldı', r['detail']['kapi'], 'açıldı')
check('RTN zaten açık', r['detail']['rtn'], 'zaten açık')
check('ATN zaten açık', r['detail']['atn'], 'zaten açık')

print('--- arayüz kancası ---')
html = open(os.path.join(HERE, 'index.html'), encoding='utf-8').read()
js = open(os.path.join(HERE, 'src', 'app.js'), encoding='utf-8').read()
check('düğme var', 'id="open-tabs-btn"' in html, True)
check('handler var', 'async function openAlarmTabs' in js, True)
check('backend ucu Api\'de', callable(getattr(app.Api, 'oss_open_alarm_tabs', None)), True)
check('tüm-sekme ucu Api\'de', callable(getattr(app.Api, 'oss_open_all_tabs', None)), True)
check('gösterge tıklaması tüm sekmeleri açar', 'oss_open_all_tabs' in js, True)

print('\nSONUC: %d/%d PASS' % (PASS, PASS + FAIL) if not FAIL else '\nSONUC: %d FAIL (%d pass)' % (FAIL, PASS))
sys.exit(1 if FAIL else 0)
