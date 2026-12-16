# -*- coding: utf-8 -*-
"""Tarayıcı köprüsü (ext_bridge.py + extension/background.js) — uçtan uca, ağsız.

Köprü boş bir yerel portta açılır. Node varsa GERÇEK background.js sahte bir `chrome.*`
API'siyle çalıştırılır; uygulamanın kendi CDP istemcisi (live_sources.cdp_evaluate_js,
_cdp_new_tab) köprü üzerinden "sekmede" kod çalıştırır. Güvenlik kuralları (Origin/Host,
izinsiz sekme) ayrıca sınanır. Node yoksa eklenti kısmı atlanır.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import requests
import ext_bridge
import live_sources

results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


PORT = free_port()
STATE = ext_bridge.BridgeState()
srv = ext_bridge.BridgeServer(('127.0.0.1', PORT), ext_bridge._make_handler(STATE, PORT))
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
B = 'http://127.0.0.1:%d' % PORT
EXT = {'Origin': 'chrome-extension://abcdef'}

# --- güvenlik ---
check('eklenti bağlı değilken /json 503 (Chrome kapalı gibi)', requests.get(B + '/json', timeout=3).status_code == 503)
check('tarayıcı sayfası (Origin) CDP ucuna erişemez',
      requests.get(B + '/json', headers={'Origin': 'https://kotu.site'}, timeout=3).status_code == 403)
check('sahte Host (DNS rebinding) reddedilir',
      requests.get(B + '/json', headers={'Host': 'kotu.site:%d' % PORT}, timeout=3).status_code == 403)
check('köprü uçları yalnız eklenti kaynağından',
      requests.post(B + '/bridge/tabs', json={'tabs': []}, headers={'Origin': 'https://kotu.site'}, timeout=3).status_code == 403
      and requests.get(B + '/bridge/ping', timeout=3).status_code == 403)
check('eklenti ping kabul', requests.get(B + '/bridge/ping', headers=EXT, timeout=3).status_code == 200)

node = shutil.which('node')
if not node:
    print('ATLA :: Node yok — eklenti uçtan uca kısmı atlandı')
else:
    bg = open(os.path.join(BASE, 'extension', 'background.js'), encoding='utf-8').read()
    bg = bg.replace("const BRIDGE = 'http://127.0.0.1:9223';", "const BRIDGE = 'http://127.0.0.1:%d';" % PORT)
    assert ('127.0.0.1:%d' % PORT) in bg
    harness = r"""
// Sahte chrome.* — sekme 11: OSSFace (izinli), 12: başka site (izinsiz), 13: CSP'li OSSFace sekmesi
const tabs = [
  { id: 11, url: 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/fmBrowseByStatus', title: 'Mains', active: true, windowId: 1 },
  { id: 12, url: 'https://www.google.com/', title: 'Google', active: false, windowId: 1 },
  { id: 13, url: 'https://192.0.2.20:31943/x/indexforwebswing.html', title: 'RTN', active: false, windowId: 1 },
];
globalThis.GlobalDeviceManager = { devices: [{ plate: '07ABC07' }] };   // "sayfa" değişkeni
const ev = () => ({ addListener() {} });
const used = { debugger: 0 };
globalThis.chrome = {
  runtime: { getPlatformInfo: async () => ({}), getManifest: () => ({ version: '1.0.0' }), onStartup: ev(), onInstalled: ev(), onMessage: ev() },
  tabs: {
    query: async () => tabs.slice(), get: async id => { const t = tabs.find(x => x.id === id); if (!t) throw new Error('No tab with id: ' + id); return t; },
    create: async ({ url }) => { const t = { id: 20 + tabs.length, url, title: '', active: false, windowId: 1 }; tabs.push(t); return t; },
    update: async (id) => tabs.find(x => x.id === id), onCreated: ev(), onRemoved: ev(), onUpdated: ev(), onActivated: ev(),
  },
  windows: { update: async () => ({}) },
  scripting: { executeScript: async ({ target, func, args }) => {
    if (target.tabId === 13) return [{ result: { ok: false, error: "Refused to evaluate a string as JavaScript because 'unsafe-eval' is not allowed (Content Security Policy)", csp: true } }];
    return [{ result: await func(...args) }];
  } },
  debugger: { attach: async () => {}, onDetach: ev(), sendCommand: async (t, m, p) => { used.debugger++; return { result: { type: 'string', value: 'debugger:' + eval(p.expression) } }; } },
  alarms: { create() {}, onAlarm: ev() },
  action: { setBadgeText: async () => {}, setBadgeBackgroundColor: async () => {} },
  storage: { session: { set: async () => {} } },
};
// Gerçek Chrome eklenti fetch'ine `Origin: chrome-extension://<id>` ekler; Node eklemez.
const _fetch = globalThis.fetch;
globalThis.fetch = (url, opts = {}) => _fetch(url, Object.assign({}, opts, { headers: Object.assign({}, opts.headers || {}, { Origin: 'chrome-extension://testeklenti' }) }));
"""
    d = tempfile.mkdtemp()
    sp = os.path.join(d, 'run_bg.js')
    open(sp, 'w', encoding='utf-8').write(harness + '\n' + bg)
    proc = subprocess.Popen([node, sp], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
    try:
        tabs = None
        for _ in range(60):
            r = requests.get(B + '/json', timeout=3)
            if r.status_code == 200 and r.json():
                tabs = r.json()
                break
            time.sleep(0.1)
        check('eklenti bağlandı, /json sekme listesi geldi', bool(tabs), str(tabs)[:200])
        tabs = tabs or []
        ids = {t['id'] for t in tabs}
        check('yalnız izinli siteler bildirilir (Google görünmez)', ids == {'11', '13'}, str(ids))
        t11 = next((t for t in tabs if t['id'] == '11'), {})
        check('CDP biçimi: type=page + webSocketDebuggerUrl',
              t11.get('type') == 'page' and t11.get('webSocketDebuggerUrl') == 'ws://127.0.0.1:%d/devtools/page/11' % PORT)
        ver = requests.get(B + '/json/version', timeout=3)
        check('/json/version yanıt verir (canlı gösterge "Chrome bağlı" der)', ver.status_code == 200 and 'köprü' in ver.json().get('Browser', ''))
        ws = t11.get('webSocketDebuggerUrl', '')
        t0 = time.time()
        v = live_sources.cdp_evaluate_js(ws, '1 + 2', timeout=5)
        dt = (time.time() - t0) * 1000
        check('uygulamanın CDP istemcisi köprüden değer alır', v == 3, '%r · %.0f ms' % (v, dt))
        v = live_sources.cdp_evaluate_js(ws, 'JSON.stringify(GlobalDeviceManager.devices)', timeout=5)
        check('sayfa değişkenine erişim (Arvento GlobalDeviceManager gibi)', v == '[{"plate":"07ABC07"}]', repr(v))
        v = live_sources.cdp_evaluate_js(ws, "new Promise(r => setTimeout(() => r('tamam'), 50))", timeout=5, await_promise=True)
        check('awaitPromise (async tarama) desteklenir', v == 'tamam', repr(v))
        big = live_sources.cdp_evaluate_js(ws, "'x'.repeat(300000)", timeout=10)
        check('büyük yanıt (300 KB) bozulmadan gelir', isinstance(big, str) and len(big) == 300000)
        code = "JSON.stringify({a: '" + ('ç' * 70000) + "'.length})"
        check('büyük istek (70 bin Türkçe karakter) gönderilir',
              live_sources.cdp_evaluate_js(ws, code, timeout=10) == '{"a":70000}')
        check('sayfa hatası None döner (uygulama "boş okuma" sayar)',
              live_sources.cdp_evaluate_js(ws, 'tanimsizDegisken.x', timeout=5) is None)
        bad = 'ws://127.0.0.1:%d/devtools/page/12' % PORT
        check('izinsiz sekmede kod çalıştırılamaz', live_sources.cdp_evaluate_js(bad, '1+1', timeout=5) is None)
        ws13 = 'ws://127.0.0.1:%d/devtools/page/13' % PORT
        check('güvenlik politikası eval engellerse yedek (debugger) yolu', live_sources.cdp_evaluate_js(ws13, "'a'+'b'", timeout=5) == 'debugger:ab')
        # paralel: uzun bir tarama kısa okumaları bekletmez
        out = {}
        th = threading.Thread(target=lambda: out.setdefault('slow', live_sources.cdp_evaluate_js(
            ws, "new Promise(r => setTimeout(() => r('yavaş'), 1500))", timeout=5, await_promise=True)))
        th.start()
        time.sleep(0.1)
        t0 = time.time()
        fast = live_sources.cdp_evaluate_js(ws, '40 + 2', timeout=5)
        fast_ms = (time.time() - t0) * 1000
        th.join()
        check('uzun tarama sürerken kısa okuma hemen döner', fast == 42 and fast_ms < 1000 and out.get('slow') == 'yavaş', '%.0f ms' % fast_ms)
        nt = live_sources._cdp_new_tab(PORT, 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/Access_MML_Command')
        check('yeni sekme açma (/json/new)', bool(nt) and 'Access_MML_Command' in (nt.get('url') or ''), str(nt)[:160])
        lst = requests.get(B + '/json', timeout=3).json()
        check('yeni sekme listede', any('Access_MML_Command' in t['url'] for t in lst))
        # gecikme ölçümü: canlı döngü saniyede birkaç okuma yapar
        t0 = time.time()
        for _ in range(20):
            live_sources.cdp_evaluate_js(ws, 'document === undefined ? 1 : 1', timeout=5)
        per = (time.time() - t0) * 1000 / 20
        check('okuma başına gecikme düşük', per < 150, '%.1f ms/okuma' % per)
    finally:
        proc.kill()
        try:
            proc.wait(5)
        except Exception:
            pass
    time.sleep(ext_bridge.CONNECTED_GRACE_S * 0 + 0.1)

# --- manifest ---
man = json.load(open(os.path.join(BASE, 'extension', 'manifest.json'), encoding='utf-8'))
check('manifest V3 + yalnız gerekli siteler', man.get('manifest_version') == 3 and
      set(man['host_permissions']) == {'https://192.0.2.10/*', 'https://192.0.2.20/*', 'https://192.0.2.30/*',
                                       'https://*.arvento.com/*', 'http://127.0.0.1/*'})
appsrc = open(os.path.join(BASE, 'app.py'), encoding='utf-8').read()
check('uygulama açılışta köprüyü başlatır', 'ext_bridge.start()' in appsrc)
check('uygulama 9223\'e zaten bakıyor (okuma kodu değişmeden çalışır)', 9223 in live_sources.CDP_PORTS and ext_bridge.DEFAULT_PORT == 9223)

srv.shutdown()
print('\n%d/%d geçti' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
