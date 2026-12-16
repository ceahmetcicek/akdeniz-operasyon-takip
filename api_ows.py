# -*- coding: utf-8 -*-
"""OSSFace/Chrome: Mains, Kapı, Tüm Alarmlar okuma ve Chrome başlatma."""

import json
import os
import requests
import subprocess
import time
import live_sources
from live_sources import get_chrome_exe, live_grid_merge
import logging_config
logger = logging_config.get_logger(__name__)


class OwsMixin:
    # ===== OWS (Mains) / Tüm Alarmlar / Kapı sekme adresleri =====

    def get_ows_url(self):
        """Return the stored OWS URL."""
        return self._ows_url

    def get_all_alarms_url(self):
        """Return the stored 'Tüm Alarmlar' source URL."""
        return self._all_alarms_url

    def set_all_alarms_url(self, url):
        """Update the 'Tüm Alarmlar' source URL (the Chrome tab to scrape)."""
        self._all_alarms_url = (url or '').strip()
        return {'success': True}

    def get_kapi_url(self):
        """Kapı Açık görünümünün sekme adresi (varsa)."""
        return getattr(self, '_kapi_url', '') or ''

    # ---- üç alarm sekmesini tek düğmeyle hazırla ----
    _MAINS_DEFAULT_URL = ('https://192.0.2.10:31943/ossfacewebsite/index.html'
                          '#Access/fmBrowseByStatus?switch')

    def oss_open_alarm_tabs(self, urls=None):
        """Mains · Kapı · Tüm Alarmlar sekmelerinden AÇIK OLMAYANLARI Chrome'da açar.

        Her görünüm ayrı bir OSSFace kayıtlı filtresidir (tek sekme üçünü gösteremez), ama
        kullanıcı her birini elle açmak zorunda kalmasın: eksik sekmeler `/json/new` ile açılır.
        Zaten açık olanlara dokunulmaz. Adresler verilmezse ayarlardakiler/varsayılanlar kullanılır.
        """
        urls = urls or {}
        chrome_ok, tabs = self._live_chrome_tabs()
        port = self._live_debug_port()
        if not port:
            return {'success': False, 'chrome_unavailable': True,
                    'error': 'Chrome debug portu kapalı. Önce "🚀 Chrome\'u Aç & Bağlan" deyin.'}
        want = {
            'mains': (urls.get('mains') or self._ows_url or self._MAINS_DEFAULT_URL),
            'kapi': (urls.get('kapi') or self.get_kapi_url()),
            'tumalarm': (urls.get('tumalarm') or self._all_alarms_url),
        }
        present = {
            'mains': any(self._is_mains_tab(t) for t in tabs),
            'kapi': any(self._is_kapi_tab(t) for t in tabs),
            'tumalarm': any(self._title_looks_like_all_alarms(t) for t in tabs),
        }
        result = {}
        for key, url in want.items():
            if present[key]:
                result[key] = 'zaten açık'
            elif not url:
                result[key] = 'adres yok (Ayarlar\'dan bir kez girin)'
            else:
                tab = live_sources._cdp_new_tab(port, url)
                result[key] = 'açıldı' if tab is not None else 'açılamadı'
        self._live_tabs_cache = None   # sekme listesi değişti → önbelleği tazele
        opened = sum(1 for v in result.values() if v == 'açıldı')
        return {'success': True, 'opened': opened, 'detail': result, 'port': port}

    # ---- tüm çalışma sekmeleri (gösterge tıklayınca) ----
    _TOPO_URL = 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/Access_MainTopoTitle'
    _MML_URL = 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/Access_MML_Command'
    # RTN/ATN: NMS web topolojisi (ayrı sunucular). Uygulama SEKMESİ değil — yalnız tarayıcı sekmesi.
    _RTN_URL = ('https://192.0.2.20:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html'
                '#page=QWN0aW9uJTNEY29tLmh1YXdlaS51MjAwMC51bml0ZWRtZ3IudG9wby5hY3Rpb24uRG9XZWJUb3BvQWN0aW9u')
    _ATN_URL = ('https://192.0.2.30:31943/nmsnetworkmgrwebsite/v1/webswing/indexforwebswing.html'
                '#page=QWN0aW9uJTNEY29tLmh1YXdlaS51MjAwMC51bml0ZWRtZ3IudG9wby5hY3Rpb24uRG9XZWJUb3BvQWN0aW9u')

    def _live_debug_port(self):
        """Açık Chrome debug portunu bulur (9222/9223), yoksa None."""
        for pi, p in enumerate((9222, 9223)):
            try:
                r = requests.get('http://127.0.0.1:%d/json/version' % p,
                                 timeout=(1.0 if pi == 0 else 0.25))
                if r.status_code == 200:
                    return p
            except Exception:
                pass
        return None

    def oss_open_all_tabs(self, urls=None):
        """Çalışma için gereken TÜM sekmelerden açık olmayanları açar (gösterge tıklamasıyla).

        Set: Mains · Kapı · MML · Main Topology · RTN · ATN. Tüm Alarmlar dahil DEĞİL (kullanıcı
        onu Kapı sayfasından kendi açıyor). RTN/ATN yalnız tarayıcı sekmesi olarak açılır.
        Zaten açık olanlara dokunulmaz.
        """
        urls = urls or {}
        chrome_ok, tabs = self._live_chrome_tabs()
        port = self._live_debug_port()
        if not port:
            return {'success': False, 'chrome_unavailable': True,
                    'error': 'Chrome debug portu kapalı. Önce Chrome debug portuyla açılmalı.'}

        def _has(sub):
            sub = sub.lower()
            return any(sub in (t.get('url') or '').lower() for t in tabs)

        specs = [
            ('mains', urls.get('mains') or self._ows_url or self._MAINS_DEFAULT_URL,
             any(self._is_mains_tab(t) for t in tabs)),
            ('kapi', urls.get('kapi') or self.get_kapi_url() or
             'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/fmAlarmView',
             any(self._is_kapi_tab(t) for t in tabs)),
            ('mml', urls.get('mml') or self._MML_URL, _has('access_mml_command') or _has('/omc/mml/')),
            ('topo', urls.get('topo') or self._TOPO_URL, _has('access_maintopotitle')),
            ('rtn', urls.get('rtn') or self._RTN_URL, _has('192.0.2.20') and _has('indexforwebswing')),
            ('atn', urls.get('atn') or self._ATN_URL, _has('192.0.2.30') and _has('indexforwebswing')),
        ]
        result = {}
        for key, url, present in specs:
            if present:
                result[key] = 'zaten açık'
            elif not url:
                result[key] = 'adres yok'
            else:
                tab = live_sources._cdp_new_tab(port, url)
                result[key] = 'açıldı' if tab is not None else 'açılamadı'
        self._live_tabs_cache = None
        opened = sum(1 for v in result.values() if v == 'açıldı')
        return {'success': True, 'opened': opened, 'detail': result, 'port': port}

    def _chrome_keepalive_worker(self):
        """Keep Chrome OSSFace alarm tabs active in the background without reloading the page or wiping user filters."""
        import time
        KEEPALIVE_JS = """
(function() {
  try {
    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));
    if (typeof window.doQuery === 'function') {
      window.doQuery();
    }
  } catch(e) {}
  return true;
})()
"""
        while True:
            time.sleep(30)
            try:
                for port in [9222, 9223]:
                    try:
                        r = requests.get(f"http://127.0.0.1:{port}/json", timeout=1.0)
                        if r.status_code == 200:
                            for tab in r.json():
                                t_url = (tab.get('url') or '').lower()
                                t_title = (tab.get('title') or '').lower()
                                if any(k in t_url or k in t_title for k in ['fmbrowsebystatus', 'fmalarmview', 'ossface', 'switch']):
                                    ws_url = tab.get('webSocketDebuggerUrl')
                                    if ws_url:
                                        live_sources.cdp_evaluate_js(ws_url, KEEPALIVE_JS)
                    except Exception:
                        pass
            except Exception:
                pass

    def launch_chrome_debug(self, url=None):
        """Launch user's Chrome browser with remote debugging port 9222 enabled and background throttling disabled."""
        target_url = url or self.get_ows_url() or "https://192.0.2.10:31943/ossfacewebsite/index.html#Access/fmBrowseByStatus?switch"
        chrome_path = get_chrome_exe()
        if not chrome_path:
            return {"success": False, "error": "Google Chrome bilgisayarınızda bulunamadı."}

        try:
            debug_dir = os.path.join(os.environ.get('LOCALAPPDATA', 'C:\\Tmp'), 'Google', 'Chrome', 'User Data Debug')
            cmd = [
                chrome_path,
                "--remote-debugging-port=9222",
                "--remote-allow-origins=*",
                "--ignore-certificate-errors",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                f"--user-data-dir={debug_dir}",
                target_url
            ]
            proc = subprocess.Popen(cmd)
            self._debug_chrome_pid = proc.pid
            return {"success": True, "message": "Chrome uzaktan bağlantı moduyla açıldı."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def send_live_mains_notification(self, matched_live_outages):
        """Aktif Mains alarmı olan sahalardaki kesintileri Windows bildirimiyle duyurur.

        Arayüz yalnız aktif (cleared olmayan) Mains alarmı + aktif arıza ya da BUGÜNKÜ planlı
        kesinti olan sahaları gönderir. Her saha+kesinti bir kez bildirilir; biçim ilçeye göre
        gruplanır (`_send_outage_notification`).
        """
        if not matched_live_outages:
            return {"success": True, "notified": 0}
        count = self._send_outage_notification(matched_live_outages, mains=True)
        return {"success": True, "notified": count}

    def _scrape_cdp_tab(self, target_tab, keywords=None, fallback_to_all=True, mode='live', want_cached=False):
        """Internal helper to execute DOM scraping on a specific Chrome tab via CDP WebSocket.

        mode='live' → Mains/Kapı: kayıtlar saha adına göre tekilleştirilir.
        mode='all'  → Tüm Alarmlar: KAYDIRMALI (virtualized) ızgarayı sonuna kadar kaydırıp
                      TÜM alarm satırlarını toplar; saha + alarm adı + zaman ile tekilleştirir.
                      İç içe hücre düğümleri (<td><div class="cell">) tek sayılır ve alarm adı
                      "Name" sütunundan okunur.
        """
        ws_url = target_tab.get("webSocketDebuggerUrl")
        if not ws_url:
            return {"success": False, "error": "Chrome tab WebSocket adresi alınamadı.", "chrome_unavailable": True}

        kw_list = keywords or []
        kw_json = json.dumps(kw_list)
        mode_json = json.dumps(mode)
        is_all = (mode == 'all')

        scroll_block = r"""
  // ---- Tüm Alarmlar: OSSFace REST API'si (_cmd=1103) üzerinden TÜM kayıtları al ----
  // Izgara sanal kaydırmalı (virtualized) olduğu için DOM'dan toplamak hem yavaş hem de
  // sayfayı sürekli kaydırır. Sayfa bu API'yi zaten kendi XHR'ıyla yokluyor; onu kancalayıp
  // istek şablonunu (modelID/jobId/bspSessionId) alır, aynı isteği büyük "to" ile kendimiz
  // göndeririz. Böylece sayfa HİÇ kaydırılmaz. Değişiklik yoksa (aynı imza) veri bile
  // göndermeyiz — sadece ucuz bir imza karşılaştırması yapılır.
  function allWindows() {
    var out = [];
    function walk(w, depth) {
      if (!w || depth > 3) return;
      if (out.indexOf(w) === -1) out.push(w);
      try {
        w.document.querySelectorAll('iframe,frame').forEach(function(f) {
          try { if (f.contentWindow) walk(f.contentWindow, depth + 1); } catch (e) {}
        });
      } catch (e) {}
    }
    walk(window, 0);
    return out;
  }
  function alarmSig(pr) {
    var data = (pr && pr.data) || [];
    var levels = '';
    try { ((pr.result || {}).levelResults || []).forEach(function(l) { levels += (l.value || 0) + ','; }); } catch (e) {}
    var maxCsn = 0, maxOcc = '';
    data.forEach(function(x) {
      if (x.csn > maxCsn) maxCsn = x.csn;
      var t = x.latestOccurUtc || x.occurUtc || '';
      if (t > maxOcc) maxOcc = t;
    });
    return (pr && pr.total) + '|' + levels + '|' + maxCsn + '|' + maxOcc;
  }
  var ALARM_HOOK_VER = 2;
  function installAlarmHook(w) {
    try {
      if (!w || w.__omcAlarmHook === ALARM_HOOK_VER) return;
      var XO = w.XMLHttpRequest;
      if (!XO || !XO.prototype) return;
      w.__omcAlarmHook = ALARM_HOOK_VER;
      var op = XO.prototype.open, sd = XO.prototype.send, sh = XO.prototype.setRequestHeader;
      XO.prototype.open = function(m, u) { try { this.__omcUrl = u; } catch (e) {} return op.apply(this, arguments); };
      XO.prototype.setRequestHeader = function(k, v) {
        try { (this.__omcHdr = this.__omcHdr || {})[k] = v; } catch (e) {}
        return sh.apply(this, arguments);
      };
      XO.prototype.send = function(b) {
        var x = this;
        try {
          if (x.__omcUrl && ('' + x.__omcUrl).indexOf('_cmd=1103') !== -1) {
            x.addEventListener('load', function() {
              try {
                var pr = (JSON.parse(x.responseText) || {}).parameters || {};
                // Ayrı bir alan adı kullanılır: eski sürüm bir kanca kuruluysa üzerine yazmasın.
                w.__omcAlarmData = { total: pr.total || 0, n: (pr.data || []).length, post: b,
                                     url: '' + x.__omcUrl, hdr: x.__omcHdr || {}, sig: alarmSig(pr), at: Date.now() };
              } catch (e) {}
            });
          }
        } catch (e) {}
        return sd.apply(this, arguments);
      };
    } catch (e) {}
  }
  function findAlarmCapture() {
    var ws = allWindows();
    for (var i = 0; i < ws.length; i++) {
      try { if (ws[i].__omcAlarmData && ws[i].__omcAlarmData.sig) return ws[i].__omcAlarmData; } catch (e) {}
    }
    return null;
  }
  allWindows().forEach(installAlarmHook);
  var alarmCap = findAlarmCapture();
  var alarmWaited = 0;
  while (!alarmCap && alarmWaited < 9000) { await sleep(400); alarmWaited += 400; alarmCap = findAlarmCapture(); }
  debug.api = false;
  if (alarmCap && alarmCap.post) {
    var wantCached = __WANT_CACHED__;
    var cachedItems = window.__omcAllItems || [];
    if (window.__omcAllData && window.__omcAllSig === alarmCap.sig && (!wantCached || cachedItems.length)) {
      debug.api = true;
      debug.total = alarmCap.total;
      debug.steps = 0;
      debug.domRows = 0;
      debug.containers = 0;
      // ÖNEMLİ: uygulama yeni açıldığında sayfa önbelleği hâlâ doludur; "değişiklik yok"
      // tek başına boş liste demek DEĞİLDİR. Uygulama isterse önbelleği TEK SEFERLİK gönder.
      return JSON.stringify({ api: true, unchanged: true, total: alarmCap.total,
                              cached: cachedItems.length,
                              items: wantCached ? cachedItems : [], debug: debug });
    }
    var alarmTmpl = null;
    try { alarmTmpl = JSON.parse(alarmCap.post); } catch (e) {}
    if (alarmTmpl && alarmTmpl.parameters) {
      var alarmBody = JSON.parse(JSON.stringify(alarmTmpl));
      alarmBody.parameters = Object.assign({}, alarmTmpl.parameters,
                             { from: 1, to: Math.max(alarmCap.total || 0, 1000) });
      var alarmUrl = (alarmCap.url || '/rest/fmwebsite/v1/commands').split('?')[0] +
                     '?_t=' + Date.now() + '&_cmd=1103';
      var alarmPr = null;
      try {
        var alarmRes = await fetch(alarmUrl, {
          method: 'POST',
          headers: Object.assign({ 'Content-Type': 'application/json' }, alarmCap.hdr || {}),
          body: JSON.stringify(alarmBody), credentials: 'include'
        });
        alarmPr = (JSON.parse(await alarmRes.text()) || {}).parameters || null;
      } catch (e) { debug.apiError = '' + e; }
      if (alarmPr && alarmPr.data && alarmPr.data.length) {
        var apiItems = [];
        var apiSeen = {};
        alarmPr.data.forEach(function(x) {
          var nm = (x.meName || '').trim();
          if (!nm) return;
          var adt = parseDateTimeString(x.latestOccurUtc || x.occurUtc || x.arriveUtc || '');
          var akey = nm + '|' + (x.alarmName || '') + '|' + (x.csn || '') + '|' + adt.fullStr;
          if (apiSeen[akey]) return;
          apiSeen[akey] = 1;
          apiItems.push({ name: nm, alarmType: (x.alarmName || 'Alarm'),
                          tarih: adt.dateStr, time: adt.timeStr, fullTime: adt.fullStr, sortKey: adt.sortKey,
                          severity: x.severity || 0, cleared: x.cleared || 0 });
        });
        window.__omcAllData = true;
        // Karşılaştırma, sonraki çalıştırmada kullanılacak olan SAYFA yoklaması imzasıyla
        // yapılır (kendi yanıtımızın imzası 210/318 farkı yüzünden uyuşmaz).
        window.__omcAllSig = alarmCap.sig;
        window.__omcAllItems = apiItems;
        debug.api = true;
        debug.total = alarmPr.total || apiItems.length;
        debug.steps = 0;
        debug.domRows = 0;
        debug.containers = 0;
        debug.collected = apiItems.length;
        return JSON.stringify({ api: true, items: apiItems, total: alarmPr.total || apiItems.length, debug: debug });
      }
    }
  }

  // ---- Yedek yol: API kullanılamazsa SANAL KAYDIRMA ÇUBUĞUNU sürükleyerek tara ----
  // Huawei EUI "fmScrollTable" gibi ızgaralar DOM'da yalnızca görünen ~35 satırı tutar ve
  // scrollTop ATAMAK hiçbir şeyi kaydırmaz; kaydırma, sağdaki sanal kaydırma çubuğunun
  // tutamacı (.fm_virtual_bar) SÜRÜKLENEREK yapılır. Tutamaç fare konumunu bire bir izler,
  // bu yüzden hedef konuma doğrudan atlanabilir.
  function rowSignature(doc) {
    var tb = doc.querySelector('.eui_table_content table') || doc.querySelector('.eui_table_tb') || doc.querySelector('table');
    if (!tb) return '';
    var rs = tb.querySelectorAll('tr');
    if (!rs.length) return '';
    var a = rs[0], b = rs[rs.length - 1];
    return rs.length + '|' + ((a.innerText || '').replace(/\s+/g, ' ').slice(0, 90)) +
           '|' + ((b.innerText || '').replace(/\s+/g, ' ').slice(0, 90));
  }
  function waitForRender(doc, prevSig, maxMs) {
    var waited = 0;
    return new Promise(function(resolve) {
      (function poll() {
        if (rowSignature(doc) !== prevSig || waited >= maxMs) return resolve();
        waited += 60;
        setTimeout(poll, 60);
      })();
    });
  }
  function dragVirtualBar(doc, bar, trackRect, barH, targetTop) {
    var win = doc.defaultView || window;
    var targetY = trackRect.top + barH / 2 + targetTop;
    var r = bar.getBoundingClientRect();
    var y0 = r.top + r.height / 2;
    function ev(el, type, y, btn) {
      try {
        el.dispatchEvent(new win.MouseEvent(type, {bubbles: true, cancelable: true, clientX: 6, clientY: y, buttons: btn || 0, button: 0}));
      } catch (e) {}
    }
    ev(bar, 'mousedown', y0, 1);
    for (var s = 1; s <= 4; s++) ev(doc, 'mousemove', y0 + (targetY - y0) * s / 4, 1);
    ev(doc, 'mouseup', targetY, 0);
  }
  function readVirtualTotal(doc) {
    try {
      var t = doc.querySelector('.sliderTip .eui_tipBox_contentStyle') || doc.querySelector('[class*="sliderTip"]');
      if (t) {
        var m = (t.innerText || '').match(/(\d+)\s*\/\s*(\d+)/);
        if (m) return parseInt(m[2], 10);
      }
    } catch (e) {}
    return 0;
  }
  var vsDocs = [];
  getAllDocs().forEach(function(doc) {
    if (doc.querySelector('.fm_virtual_bar') && doc.querySelector('.fm_virtual_scroll')) vsDocs.push(doc);
  });
  debug.containers = vsDocs.length;
  for (var vi = 0; vi < vsDocs.length; vi++) {
    var vdoc = vsDocs[vi];
    var vbar = vdoc.querySelector('.fm_virtual_bar');
    var vtrack = vdoc.querySelector('.fm_virtual_scroll');
    var vRect = vtrack.getBoundingClientRect();
    var vBarH = vbar.getBoundingClientRect().height || 90;
    var vMaxTop = Math.max(0, vtrack.clientHeight - vBarH);
    var vOrigTop = parseFloat(vbar.style.top) || 0;
    var vTotal = readVirtualTotal(vdoc);
    if (vTotal > (debug.total || 0)) debug.total = vTotal;
    if (vMaxTop <= 0) { collectAll(); continue; }
    var vStep = Math.max(10, Math.round(vBarH * 0.35));
    var vsig = rowSignature(vdoc);
    dragVirtualBar(vdoc, vbar, vRect, vBarH, 0);
    await waitForRender(vdoc, vsig, 700);
    collectAll();
    for (var vtop = vStep; vtop <= vMaxTop + vStep; vtop += vStep) {
      var vtarget = Math.min(vtop, vMaxTop);
      var prevSig = rowSignature(vdoc);
      dragVirtualBar(vdoc, vbar, vRect, vBarH, vtarget);
      await waitForRender(vdoc, prevSig, 700);
      debug.steps++;
      collectAll();
    }
    // Kullanıcının görünümünü eski yerine getir
    dragVirtualBar(vdoc, vbar, vRect, vBarH, vOrigTop);
    await sleep(250);
    collectAll();
  }
  // Sanal çubuk yoksa: normal (native) kaydırılabilir kapları tara
  if (vsDocs.length === 0) {
    var scrollTargets = [];
    getAllDocs().forEach(function(doc) {
      findScrollables(doc).forEach(function(el) { if (scrollTargets.indexOf(el) === -1) scrollTargets.push(el); });
    });
    if (scrollTargets.length === 0) {
      var docEl = document.scrollingElement || document.documentElement;
      if (docEl && (docEl.scrollHeight - docEl.clientHeight) > 40) scrollTargets.push(docEl);
    }
    debug.containers = scrollTargets.length;
    for (var si = 0; si < scrollTargets.length; si++) {
      var el = scrollTargets[si];
      try { el.scrollTop = 0; } catch (e) {}
      await sleep(250);
      var lastCount = Object.keys(collected).length;
      var stable = 0;
      var guard = 0;
      var stepPx = Math.max(150, Math.floor(el.clientHeight * 0.7));
      while (guard++ < 800) {
        collectAll();
        var maxPos = el.scrollHeight - el.clientHeight;
        if (el.scrollTop >= maxPos - 2) { stable++; if (stable >= 3) break; }
        var nextPos = Math.min(el.scrollTop + stepPx, maxPos);
        try { el.scrollTop = nextPos; } catch (e2) { break; }
        debug.steps++;
        await sleep(230);
        var nowCount = Object.keys(collected).length;
        if (nowCount > lastCount) { lastCount = nowCount; stable = 0; }
        else { stable++; if (stable >= 12) break; }
      }
      collectAll();
    }
  }
""" if is_all else ""

        # ---- Canlı ızgara (Mains/Kapı) REST verisi: EKSİK LİSTE düzeltmesi ----
        # Sanal (virtualized) ızgarada DOM yalnız GÖRÜNEN satırları tutar; ölçüm:
        # sayfa "1/40" derken DOM'da 36 satır vardı → liste 35 saha kalıyordu,
        # 5 mains hiç okunmuyordu. Sayfanın KENDİ alarm yanıtı
        # (`/rest/fmwebsite/v1/commands`; `parameters.data` dizi ya da durum-kovalı
        # nesne) kancalanır ve TAM veri oradan okunur. Sayfaya dokunulmaz (kaydırma
        # yok); ek istek yalnız kova kesilmişse (kayıt < total) ve şablon
        # (`viewFilter`) biliniyorsa, yakalamanın zaman damgasıyla önbelleklenerek.
        # Kova seçimi DOM'da görünen adlarla örtüşmeye göre PYTHON tarafında yapılır
        # (`live_grid_merge`) → tarayıcısız, deterministik test edilebilir.
        grid_block = r"""
  // ===== IZGARA REST VERİSİ (canlı mod) =====
  var gridDebug = { hooked: false, waited: 0, missing: false, keys: [], totals: null,
                    widened: false, full: false, domTotal: 0, widenErr: '' };
  var GRID_WAIT_MS = 4000, GRID_MISS_TTL = 30000;

  function gridWindows() {
    var out = [];
    (function walk(w, depth) {
      if (!w || depth > 3 || out.indexOf(w) !== -1) return;
      out.push(w);
      try {
        w.document.querySelectorAll('iframe,frame').forEach(function(f) {
          try { if (f.contentWindow) walk(f.contentWindow, depth + 1); } catch (e) {}
        });
      } catch (e) {}
    })(window, 0);
    return out;
  }
  // Yalnız gereken alanlar taşınır (ham kayıtlar `customsizeOpsMenu` gibi büyük
  // bloklar içeriyor; her yoklamada yüzlerce KB taşınmamalı).
  function gridTrim(x) {
    return { csn: x.csn, meName: x.meName || x.moName || '', alarmName: x.alarmName || '',
             severity: x.severity, cleared: x.cleared ? 1 : 0,
             latestOccurUtc: x.latestOccurUtc || x.occurUtc || x.arriveUtc || '',
             firstOccurUtc: x.firstOccurUtc || '', moi: (x.moi || '').slice(0, 160),
             meType: x.meType || '', probableCause: x.probableCause || '',
             eventType: x.eventType || '', count: x.count };
  }
  function gridBuckets(d) {
    var out = {};
    if (!d) return out;
    if (Object.prototype.toString.call(d) === '[object Array]') {
      if (d.length && d[0] && d[0].meName) out['*'] = d.slice(0, 800).map(gridTrim);
      return out;
    }
    if (typeof d === 'object') {
      Object.keys(d).forEach(function(k) {
        var arr = d[k];
        if (Object.prototype.toString.call(arr) === '[object Array]' && arr.length && arr[0] && arr[0].meName) {
          out[k] = arr.slice(0, 800).map(gridTrim);
        }
      });
    }
    return out;
  }
  function gridCapture(w, x, body) {
    var txt = x.responseText || '';
    if (txt.indexOf('"meName"') === -1) return;   // alarm kaydı yok → ayrıştırmaya girme
    var pr = {};
    try { pr = (JSON.parse(txt) || {}).parameters || {}; } catch (e) { return; }
    var buckets = gridBuckets(pr.data);
    if (!Object.keys(buckets).length) return;
    try {
      w.__omcGridData = { url: '' + x.__gUrl, post: (body || ''), hdr: x.__gHdr || {},
                          totals: pr.total || null, buckets: buckets, at: Date.now() };
    } catch (e) {}
  }
  var gWins = gridWindows();
  gWins.forEach(function(w) {
    try {
      if (w.__omcGridHook === 1) return;
      var XO = w.XMLHttpRequest;
      if (!XO || !XO.prototype) return;
      w.__omcGridHook = 1;
      var op = XO.prototype.open, sd = XO.prototype.send, sh = XO.prototype.setRequestHeader;
      XO.prototype.open = function(m, u) { try { this.__gUrl = u; } catch (e) {} return op.apply(this, arguments); };
      XO.prototype.setRequestHeader = function(k, v) { try { (this.__gHdr = this.__gHdr || {})[k] = v; } catch (e) {} return sh.apply(this, arguments); };
      XO.prototype.send = function(b) {
        var x = this;
        try {
          if (x.__gUrl && ('' + x.__gUrl).indexOf('/fmwebsite/v1/commands') !== -1) {
            x.addEventListener('load', function() { try { gridCapture(w, x, b); } catch (e) {} });
          }
        } catch (e) {}
        return sd.apply(this, arguments);
      };
      gridDebug.hooked = true;
    } catch (e) {}
  });
  function gridFind() {
    var best = null;
    gWins.forEach(function(w) {
      try { if (w.__omcGridData && (!best || w.__omcGridData.at > best.at)) best = w.__omcGridData; } catch (e) {}
    });
    return best;
  }
  var gridCap = gridFind();
  if (!gridCap && (Date.now() - (window.__omcGridMissAt || 0)) > GRID_MISS_TTL) {
    // Sayfa henüz kendi alarm yanıtını üretmediyse kısa süre bekle (yalnız ilk
    // çağrı; sonraki çağrılarda bekleme yapılmaz ki saniyelik yoklama yavaşlamasın).
    while (!gridCap && gridDebug.waited < GRID_WAIT_MS) { await sleep(400); gridDebug.waited += 400; gridCap = gridFind(); }
    if (!gridCap) { try { window.__omcGridMissAt = Date.now(); } catch (e) {} }
  }
  gridDebug.missing = !gridCap;

  // Genişletme YALNIZ ızgarada görünen (DOM adlarıyla örtüşen) ve KESİLMİŞ kovalar
  // için yapılır: aksi hâlde "temizlenmiş" gibi 5000 kayıtlı ilgisiz bir kova da
  // her yoklamada indirilirdi (hem gereksiz istek hem yüzlerce KB).
  var domNameSet = {};
  order.forEach(function(k) { domNameSet[String(k).trim().toUpperCase()] = 1; });
  function gridBucketHit(k, buckets) {
    var n = 0;
    (buckets[k] || []).forEach(function(r) {
      if (domNameSet[String((r && r.meName) || '').trim().toUpperCase()]) n++;
    });
    return n;
  }
  function gridTruncKeys(cap, buckets, totals) {
    return Object.keys(buckets).filter(function(k) {
      var tot = (totals && totals[k]) || 0;
      return tot > buckets[k].length && gridBucketHit(k, buckets) >= 2;
    });
  }
  async function gridWiden(cap) {
    var keys = gridTruncKeys(cap, cap.buckets, cap.totals);
    if (!keys.length) return null;
    var cmd = '', m = ('' + cap.url).match(/[?&]_cmd=(\d+)/);
    if (m) cmd = m[1];
    var body = null, vf = null;
    try { body = JSON.parse(cap.post || '{}'); } catch (e) { return null; }
    try { vf = JSON.parse(((body.parameters || {}).viewFilter) || ''); } catch (e) { return null; }
    if (!vf || typeof vf !== 'object') return null;      // şablon bilinmiyor → dokunma
    keys.forEach(function(k) { vf[k] = { from: 1, to: 5000 }; });
    body.parameters = body.parameters || {};
    body.parameters.viewFilter = JSON.stringify(vf);
    body.parameters.autoRefresh = false;
    var url = ('' + cap.url).split('?')[0] + '?_t=' + Date.now() + (cmd ? '&_cmd=' + cmd : '');
    try {
      var res = await fetch(url, { method: 'POST', credentials: 'include',
        headers: Object.assign({ 'Content-Type': 'application/json' }, cap.hdr || {}),
        body: JSON.stringify(body) });
      var pr = (JSON.parse(await res.text()) || {}).parameters || {};
      var wide = gridBuckets(pr.data);
      var out = {}, full = true, moved = 0;
      keys.forEach(function(k) {
        if (wide[k] && wide[k].length >= (cap.buckets[k] || []).length) {
          out[k] = wide[k];
          if (((pr.total || {})[k] || 0) > out[k].length) full = false;
          moved++;
        } else if (wide[k] && wide[k].length) {
          out[k] = wide[k];
          if (((pr.total || {})[k] || 0) > out[k].length) full = false;
          moved++;
        }
      });
      if (!moved) return null;
      return { at: cap.at, totals: pr.total || cap.totals, buckets: out, keys: keys, full: full };
    } catch (e) { gridDebug.widenErr = '' + e; return null; }
  }

  var gridPayload = null;
  if (gridCap) {
    gridDebug.keys = Object.keys(gridCap.buckets);
    gridDebug.totals = gridCap.totals;
    var wide = null;
    try { if (window.__omcGridWide && window.__omcGridWide.at === gridCap.at) wide = window.__omcGridWide; } catch (e) {}
    if (!wide) {
      wide = await gridWiden(gridCap);
      if (wide) { try { window.__omcGridWide = wide; } catch (e) {} }
    }
    if (wide && wide.keys && wide.keys.length) {
      gridDebug.widened = true;
      gridDebug.full = !!wide.full;
      gridDebug.widenedKeys = wide.keys;
      var mixed = {};
      Object.keys(gridCap.buckets).forEach(function(k) { mixed[k] = gridCap.buckets[k]; });
      wide.keys.forEach(function(k) { if (wide.buckets[k]) mixed[k] = wide.buckets[k]; });
      gridPayload = { totals: wide.totals || gridCap.totals, buckets: mixed };
    } else {
      gridPayload = { totals: gridCap.totals, buckets: gridCap.buckets };
    }
  }
  // Sayfanın kendi gösterdiği kayıt sayısı (sanal çubuk ipucu: "1/40") — eksikliği
  // ölçmenin en dürüst yolu; DOM'da kaç satır olduğundan bağımsız.
  try {
    getAllDocs().forEach(function(doc) {
      var el = doc.querySelector('.sliderTip .eui_tipBox_contentStyle') || doc.querySelector('[class*="sliderTip"]');
      if (!el) return;
      // textContent: ipucu kutusu görünmezken de metni okur (innerText '' dönerdi).
      var m2 = (el.textContent || el.innerText || '').match(/(\d+)\s*\/\s*(\d+)/);
      if (m2) { var v = parseInt(m2[2], 10); if (v > gridDebug.domTotal) gridDebug.domTotal = v; }
    });
  } catch (e) {}
  debug.grid = gridDebug;
""" if not is_all else ""

        scrape_js = r"""
__WOPEN__
  var keywords = __KW__;
  var mode = __MODE__;

  function sleep(ms) { return new Promise(function(r) { setTimeout(r, ms); }); }

  // Generator in Service: Kapı/Mains anahtar sözcüğü taşımaz → süzgeçten muaf, ayrı listede toplanır.
  var GEN_RE = /generator\s*in\s*service|jenerat[öo]r\s*(devrede|çalış|calis)/i;
  var genCollected = {};
  var genOrder = [];

  function hasKeyword(text) {
    if (!keywords || keywords.length === 0) return true;
    var t = (text || '').toLowerCase();
    return keywords.some(function(k) { return t.indexOf(k.toLowerCase()) !== -1; });
  }

  function getAllDocs() {
    var docs = [document];
    try {
      document.querySelectorAll('iframe, frame').forEach(function(f) {
        try { if (f.contentDocument) docs.push(f.contentDocument); } catch (e) {}
      });
    } catch (e) {}
    return docs;
  }

  // İç içe hücre düğümleri (<td><div class="cell">text</div></td>) mükerrer sayılmasın:
  // yalnızca en dıştaki (başka bir düğümce kapsanmayan) düğümleri tut.
  function topNodes(root, selector) {
    var list = Array.prototype.slice.call(root.querySelectorAll(selector));
    return list.filter(function(n) {
      return !list.some(function(m) { return m !== n && m.contains(n); });
    });
  }

  function isValidStationName(name) {
    if (!name || name.length < 3 || name.length > 80) return false;
    var lower = name.toLowerCase().trim();
    if (name.startsWith('•') || lower.startsWith('access') || lower.startsWith('home') ||
        lower.startsWith('current alarms') || lower.startsWith('filter') || lower.startsWith('quick filter') ||
        lower.startsWith('auto refresh') || lower.startsWith('sev') || lower.startsWith('alarm source') ||
        lower.includes('task management') || lower.includes('main topology') || lower.includes('alarm log') ||
        lower.includes('mml command')) {
      return false;
    }
    if (!/[A-Za-z0-9]/.test(name)) return false;
    return true;
  }

  function parseDateTimeString(rawStr) {
    if (!rawStr) return { dateStr: '', timeStr: '', fullStr: '', sortKey: '0000-00-00 00:00:00' };
    var match = rawStr.match(/(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})\s+([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?/);
    if (match) {
      var d = match[1].replace(/[-/]/g, '.');
      var t = match[2] + ':' + match[3] + (match[4] ? ':' + match[4] : ':00');
      return { dateStr: d, timeStr: t, fullStr: d + ' ' + t, sortKey: match[1] + ' ' + t };
    }
    var timeMatch = rawStr.match(/\b([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?\b/);
    if (timeMatch) {
      var t2 = timeMatch[1] + ':' + timeMatch[2] + (timeMatch[3] ? ':' + timeMatch[3] : ':00');
      return { dateStr: '', timeStr: t2, fullStr: t2, sortKey: t2 };
    }
    return { dateStr: '', timeStr: rawStr.trim(), fullStr: rawStr.trim(), sortKey: rawStr.trim() };
  }

  // Alarm DURUM metni 'temizlendi' mi? (ör. "Cleared", "Temizlendi", "Kapandı", "Normal", "Solved")
  // Böylece satır listeden düşmese BİLE temizlenen alarm 'clear' sayılır ve satır kalkar.
  function isClearedStatus(txt) {
    var t = (txt || '').toLowerCase();
    if (!t) return false;
    return /(clear|temizlendi|kapand|solved|solv|restor|normal|inactive|pasif|inaktif)/.test(t);
  }

  function findScrollables(doc) {
    var out = [];
    function ok(el) {
      try { return (el.scrollHeight - el.clientHeight) > 20 && el.clientHeight > 40; } catch (e) { return false; }
    }
    // 1) Bilinen ızgara/gövde kapsayıcıları
    var sel = '.el-table__body-wrapper, .el-scrollbar__wrap, .tiny-grid-body, .tiny-grid__body-wrapper, .vxe-table--body-wrapper, .ant-table-body, [class*="body-wrapper"], [class*="grid-body"], [class*="scroll-body"], [class*="scroll"], [class*="viewport"], [class*="list-body"]';
    Array.prototype.slice.call(doc.querySelectorAll(sel)).forEach(function(el) {
      if (out.indexOf(el) === -1 && ok(el)) out.push(el);
    });
    // 2) Bulunamazsa: computed overflowY ile tüm adayları tara (farklı isimli sanal ızgaralar)
    if (out.length === 0) {
      Array.prototype.slice.call(doc.querySelectorAll('div, section, main, article, ul, tbody')).forEach(function(el) {
        if (out.indexOf(el) !== -1 || !ok(el)) return;
        var st = null;
        try { st = getComputedStyle(el); } catch (e) { return; }
        var oy = st.overflowY;
        if (oy === 'auto' || oy === 'scroll' || oy === 'overlay') out.push(el);
      });
    }
    // 3) En çok kaydırılabilen kapsayıcı önce gelsin
    out.sort(function(a, b) { return (b.scrollHeight - b.clientHeight) - (a.scrollHeight - a.clientHeight); });
    return out.slice(0, 6);
  }

  var collected = {};
  var order = [];
  var debug = { containers: 0, steps: 0, domRows: 0, headers: [], collected: 0, total: 0, api: false, apiError: '' };

  function collectAll() { getAllDocs().forEach(collectFromDoc); }

  function collectFromDoc(doc) {
    var tables = Array.prototype.slice.call(doc.querySelectorAll('table, .el-table, .tiny-grid, [role="grid"], [role="table"], .datagrid, .grid, .vxe-table'));

    tables.forEach(function(tbl) {
      var headerCells = topNodes(tbl, 'th, [role="columnheader"], thead td');
      if (headerCells.length === 0) {
        // Başlık ayrı bir konteynerde olabilir (ör. gövde tablosu .tiny-grid-body içinde):
        // sütun başlığı bulunana kadar üst konteynerlere çık.
        var anc = tbl.parentElement;
        while (anc && headerCells.length === 0) {
          headerCells = topNodes(anc, 'th, [role="columnheader"], thead td');
          anc = anc.parentElement;
        }
      }

      var sourceColIdx = -1;
      var nameColIdx = -1;
      var lastOccurredColIdx = -1;
      var firstOccurredColIdx = -1;
      var occColIdx = -1;
      var locColIdx = -1;
      var statusColIdx = -1;   // alarm DURUMU (Active/Cleared…) — 'clearlı versiyon' için

      headerCells.forEach(function(th, idx) {
        var txt = (th.innerText || th.textContent || '').trim().toLowerCase();
        if (txt.indexOf('alarm source') !== -1 || txt === 'source' || txt.indexOf('source') !== -1 ||
            txt === 'saha' || txt === 'kaynak' || txt === 'mo' || txt === 'ne' || txt.indexOf('device') !== -1) {
          if (sourceColIdx === -1) sourceColIdx = idx;
        } else if (txt === 'name' || txt.indexOf('name') !== -1 || txt === 'alarm' || txt === 'olay') {
          if (nameColIdx === -1) nameColIdx = idx;
        } else if (txt.indexOf('last occurred') !== -1 || txt.indexOf('son gerçekleşme') !== -1 || txt.indexOf('last time') !== -1 || txt.indexOf('son olusma') !== -1 || txt.indexOf('occurred') !== -1) {
          if (lastOccurredColIdx === -1) lastOccurredColIdx = idx;
        } else if (txt.indexOf('first occurred') !== -1 || txt.indexOf('ilk gerçekleşme') !== -1 || txt.indexOf('first time') !== -1) {
          if (firstOccurredColIdx === -1) firstOccurredColIdx = idx;
        } else if (txt.indexOf('occurrence') !== -1) {
          if (occColIdx === -1) occColIdx = idx;
        } else if (txt.indexOf('location') !== -1 || txt.indexOf('konum') !== -1) {
          if (locColIdx === -1) locColIdx = idx;
        } else if (txt.indexOf('status') !== -1 || txt.indexOf('durum') !== -1 ||
                   txt.indexOf('clear') !== -1 || txt.indexOf('temizlendi') !== -1 ||
                   txt.indexOf('acknowled') !== -1 || txt === 'state') {
          if (statusColIdx === -1) statusColIdx = idx;
        }
      });

      if (!debug.headers.length && headerCells.length) {
        debug.headers = headerCells.map(function(h) { return (h.innerText || h.textContent || '').trim(); }).slice(0, 14);
      }
      var rows = Array.prototype.slice.call(tbl.querySelectorAll('tbody tr, .el-table__row, .tiny-grid-body__row, tr:not(:first-child), [role="row"]'));
      if (rows.length > debug.domRows) debug.domRows = rows.length;

      rows.forEach(function(row) {
        var cells = topNodes(row, 'td, [role="gridcell"], [role="cell"], .cell');
        if (cells.length < 2) return;

        var fullRowText = (row.innerText || row.textContent || '').trim().replace(/\s+/g, ' ');
        if (!fullRowText || fullRowText.length < 5) return;

        var stationName = '';
        var alarmName = '';
        var lastOccurredRaw = '';
        var occRaw = '';
        var locRaw = '';
        var statusRaw = '';

        if (sourceColIdx !== -1 && sourceColIdx < cells.length) {
          stationName = (cells[sourceColIdx].innerText || cells[sourceColIdx].textContent || '').trim();
        }
        if (nameColIdx !== -1 && nameColIdx < cells.length) {
          alarmName = (cells[nameColIdx].innerText || cells[nameColIdx].textContent || '').trim();
        }
        if (lastOccurredColIdx !== -1 && lastOccurredColIdx < cells.length) {
          lastOccurredRaw = (cells[lastOccurredColIdx].innerText || cells[lastOccurredColIdx].textContent || '').trim();
        } else if (firstOccurredColIdx !== -1 && firstOccurredColIdx < cells.length) {
          lastOccurredRaw = (cells[firstOccurredColIdx].innerText || cells[firstOccurredColIdx].textContent || '').trim();
        }
        if (occColIdx !== -1 && occColIdx < cells.length) {
          occRaw = (cells[occColIdx].innerText || cells[occColIdx].textContent || '').trim();
        }
        if (locColIdx !== -1 && locColIdx < cells.length) {
          locRaw = (cells[locColIdx].innerText || cells[locColIdx].textContent || '').trim();
        }
        if (statusColIdx !== -1 && statusColIdx < cells.length) {
          statusRaw = (cells[statusColIdx].innerText || cells[statusColIdx].textContent || '').trim();
        }

        if (!stationName) {
          for (var i = 0; i < cells.length; i++) {
            var cText = (cells[i].innerText || cells[i].textContent || '').trim();
            if (!stationName && isValidStationName(cText) && /[A-Z0-9]{2,}[_-][A-Z0-9_-]+/i.test(cText)) {
              stationName = cText;
            } else if (!lastOccurredRaw && /\d{4}[-/.]\d{1,2}[-/.]\d{1,2}/.test(cText)) {
              lastOccurredRaw = cText;
            } else if (!alarmName && /(Alarm|Mains|Service|Emerg|Door|Kapı|Kayıp|Telsiz)/i.test(cText)) {
              alarmName = cText;
            }
          }
        }

        if (!isValidStationName(stationName)) return;

        var dt = parseDateTimeString(lastOccurredRaw);

        var isGen = (mode !== 'all') && GEN_RE.test(alarmName || '');
        if (!isGen && keywords && keywords.length > 0) {
          if (!(hasKeyword(fullRowText) || hasKeyword(alarmName))) return;
        }

        // Aynı saha + alarm + zaman görünse bile farklı satırlar olabilir (farklı donanım/konum ya da
        // farklı tekrar sayısı) — bu yüzden anahtara oluş sayısı ve konum bilgisi de eklenir.
        var key = (mode === 'all')
          ? (stationName + '|' + alarmName + '|' + dt.fullStr + '|' + occRaw + '|' + locRaw + '|' + fullRowText.slice(0, 200))
          : stationName;
        var statusTxt = statusRaw;
        if (!statusTxt && statusColIdx === -1) {
          // Durum sütunu bulunamadıysa satır metninden ipucu ara ("Cleared" rozetleri vb.)
          var cm = fullRowText.match(/\b(cleared|temizlendi|kapandı|kapandi|solved|restored)\b/i);
          if (cm) statusTxt = cm[1];
        }
        var itemObj = {
          name: stationName,
          alarmType: alarmName || (mode === 'all' ? 'Alarm' : 'Kapı Açık'),
          tarih: dt.dateStr,
          time: dt.timeStr,
          fullTime: dt.fullStr || lastOccurredRaw,
          sortKey: dt.sortKey,
          status: statusTxt || '',
          cleared: isClearedStatus(statusTxt)
        };
        if (isGen) {
          if (!(stationName in genCollected)) { genCollected[stationName] = itemObj; genOrder.push(stationName); }
          else if (genCollected[stationName].cleared && !itemObj.cleared) genCollected[stationName] = itemObj;
          return;
        }
        if (!(key in collected)) {
          collected[key] = itemObj;
          order.push(key);
        } else if (collected[key].cleared && !itemObj.cleared) {
          // Aynı saha için hem temizlenmiş hem AKTİF satır varsa AKTİF olan kazanır
          collected[key] = itemObj;
        }
      });
    });
  }

  collectAll();
__GRID__
__SCROLL__
  var items = order.map(function(k) { return collected[k]; });
  debug.collected = items.length;
  var genItems = genOrder.map(function(k) { return genCollected[k]; });
  return JSON.stringify({ items: items, gen: genItems, debug: debug, grid: gridPayload, gridDebug: gridDebug });
})()
"""
        has_grid = bool(grid_block)
        js = scrape_js.replace("__WOPEN__", "(async function() {" if (is_all or has_grid) else "(function() {")
        js = js.replace("__KW__", kw_json).replace("__MODE__", mode_json)
        js = js.replace("__GRID__", grid_block).replace("__SCROLL__", scroll_block)
        # NOT: `__WANT_CACHED__` yalnız scroll_block içinde geçer — bu yüzden bloklar
        # eklendikten SONRA doldurulmalı (önce yapılırsa yer tutucu JS'e kalıyordu).
        js = js.replace("__WANT_CACHED__", "true" if want_cached else "false")

        raw_val = live_sources.cdp_evaluate_js(ws_url, js,
                                  timeout=(90 if is_all else (20 if has_grid else 6)),
                                  await_promise=(is_all or has_grid))
        if not raw_val:
            return {"success": False, "error": "Chrome sekmesinden veri çekilemedi."}

        try:
            data = json.loads(raw_val)
            if isinstance(data, dict):
                tab_title = target_tab.get('title', 'Chrome')
                if data.get('unchanged'):
                    # Değişiklik yok: sayfa önbelleği istenmişse (uygulama yeni açıldı) kayıtlar
                    # TEK SEFERLİK gönderilir; sonraki turlarda yine yalnız imza döner.
                    cached_items = data.get('items') or []
                    if cached_items:
                        cached_names = [it.get('name', '') for it in cached_items
                                        if isinstance(it, dict)]
                        return {"success": True, "unchanged": True, "items": cached_items,
                                "names": cached_names, "count": len(cached_items),
                                "total": data.get('total', 0), "debug": data.get('debug', {}),
                                "source": f"Chrome ({tab_title}) · önbellek"}
                    return {"success": True, "unchanged": True, "items": [], "names": [],
                            "count": data.get('cached', 0), "total": data.get('total', 0),
                            "debug": data.get('debug', {}), "source": f"Chrome ({tab_title})"}
                items = data.get('items', [])
                dbg = data.get('debug', {})
            else:
                items = data
                dbg = {}
            grid_info = None
            if not is_all and isinstance(data, dict) and data.get('grid'):
                grid = data.get('grid') or {}
                gdbg = data.get('gridDebug') or {}
                grid = dict(grid)
                grid['widened'] = bool(gdbg.get('widened'))
                grid['full'] = bool(gdbg.get('full'))
                grid['missing'] = bool(gdbg.get('missing'))
                grid['dom_total'] = int(gdbg.get('domTotal') or 0)
                items, grid_info = live_grid_merge(items, grid, kw_list)
            # Generator in Service satırları: DOM + (seçilen) REST kümesi, saha başına tek.
            gen_items = {}
            if isinstance(data, dict):
                for it in data.get('gen') or []:
                    if isinstance(it, dict) and str(it.get('name') or '').strip():
                        gen_items[str(it['name']).strip().upper()] = it
                if grid_info and grid_info.get('picked') is not None:
                    bucket = ((data.get('grid') or {}).get('buckets') or {}).get(grid_info['picked'])
                    for it in live_sources.live_grid_gen_items(bucket):
                        k = it['name'].upper()
                        if k not in gen_items or (gen_items[k].get('cleared') and not it['cleared']):
                            gen_items[k] = it
            names = [it['name'] for it in items]
            tab_title = target_tab.get('title', 'Chrome')
            source = f"Chrome ({tab_title})"
            if grid_info and grid_info.get('picked') is not None:
                source += " · REST tam"
            out = {"success": True, "items": items, "names": names, "count": len(items),
                   "debug": dbg, "source": source}
            if not is_all:
                out["gen_items"] = list(gen_items.values())
            if grid_info:
                out["grid"] = grid_info
                out["incomplete"] = bool(grid_info.get('incomplete'))
                out["grid_total"] = grid_info.get('total')
            return out
        except Exception as e:
            return {"success": False, "error": str(e)}


    def extract_chrome_ows_data(self, keywords=None):
        """Mains alarmları — YALNIZ Mains görünümü (fmBrowseByStatus) okunur.

        Eskiden Mains sekmesi bulunamayınca "herhangi bir OSSFace sekmesi" okunuyordu: Mains
        sekmesi başka sayfaya geçince MML/Kapı sekmesi taranıp BOŞ liste dönüyor ve
        uygulamadaki Mains listesi bir anda siliniyordu. Artık sekme yoksa liste korunur.
        """
        chrome_ok, tabs = self._live_chrome_tabs()
        target_tab = next((t for t in tabs if self._is_mains_tab(t)), None)
        if not target_tab:
            return self._live_tab_missing('Mains (Browse Current Alarms by Status)', chrome_ok)
        kw_list = keywords or ['mains', 'ac mains', 'mains input', 'mains failure', 'şebeke']
        res = self._scrape_cdp_tab(target_tab, kw_list, fallback_to_all=True)
        return self._live_zero_guard('ows', target_tab, res)

    def extract_chrome_door_data(self, keywords=None):
        """Kapı Açık alarmları — 'Tüm Alarmlar' BAŞLIKLI OLMAYAN alarm görünümü (fmAlarmView).

        Kapı sekmesi bulunamazsa artık Tüm Alarmlar sekmesine DÜŞÜLMEZ (yanlış veri) — liste korunur.
        """
        chrome_ok, tabs = self._live_chrome_tabs()
        target_tab = next((t for t in tabs if self._is_kapi_tab(t)), None)
        if not target_tab:
            return self._live_tab_missing('Kapı Açık (Current Alarms)', chrome_ok)
        kw_list = keywords or ['kapı', 'kapi', 'door', 'access', 'açık', 'acik', 'alarm']
        res = self._scrape_cdp_tab(target_tab, kw_list, fallback_to_all=True)
        return self._live_zero_guard('kapi', target_tab, res)

    # OSSFace kayitli alarm gorunumleri AYNI adresi (fmAlarmView) paylasir; 'Tum Alarmlar'
    # sekmesi bu yuzden yalnizca BASLIGINDAN ayirt edilebilir.
    _ALL_ALARMS_TITLE_MARKERS = ('tum alarm', 'tüm alarm', 'tumalarm', 'all alarm')

    @classmethod
    def _title_looks_like_all_alarms(cls, tab):
        """Sekme basligi 'Tum Alarmlar' gorunumunu isaret ediyor mu?"""
        title = (tab.get('title') or '').lower()
        return any(m in title for m in cls._ALL_ALARMS_TITLE_MARKERS)

    @staticmethod
    def _tab_hint_match(hint, tab):
        """Yapistirilan adres/baslik ipucu bu sekmeye uyuyor mu? (URL ya da BASLIK parcasi)

        Adresler ayni olabildigi icin ipucu sekme BASLIGI ile de karsilastirilir; URL
        yuzde-kodlu oldugundan cozulmus hali de denenir.
        """
        h = (hint or '').strip().lower()
        if not h:
            return False
        fields = [(tab.get('url') or '').lower(), (tab.get('title') or '').lower()]
        try:
            from urllib.parse import unquote
            fields.append(unquote(fields[0]).lower())
            fields.append(unquote(fields[1]).lower())
        except Exception:
            pass
        return any(h in f for f in fields)

    def extract_chrome_all_alarms_data(self, url=None):
        """Tüm alarmlar — başlığı 'Tüm Alarmlar' olan (ya da Ayarlar'daki ipucuna uyan) görünüm.

        Eskiden her çekimde (saniyede bir) tüm adaylara ayrı CDP bağlantısıyla ızgara yoklaması
        yapılıyor ve uygun sekme yoksa Mains/Kapı sekmesine düşülüyordu. Artık:
        başlık/ipucu eşleşmesi → yoksa liste korunur; yoklama yalnız birden çok aday varsa.
        """
        chrome_ok, tabs = self._live_chrome_tabs()
        url_hint = (url or self._all_alarms_url or '').strip().lower()
        usable = [t for t in tabs
                  if not self._is_mains_tab(t)
                  and not any(bad in (t.get('url') or '').lower() for bad in ('maintopo', 'topology', 'mml_command', '/omc/mml/'))
                  and not (t.get('url') or '').lower().startswith('chrome://')]
        titled = [t for t in usable if self._title_looks_like_all_alarms(t)]
        if url_hint:
            hinted = [t for t in usable if self._tab_hint_match(url_hint, t)]
            # Adres ipucu Kapı sekmesine de uyabilir (aynı URL) → önce başlığı da uyanlar
            candidates = [t for t in hinted if t in titled] or titled or hinted
        else:
            candidates = titled
        target_tab = None
        if len(candidates) == 1:
            target_tab = candidates[0]
        elif candidates:
            grid_probe = (
                "(function(){function w(p,dp){if(!p||dp>3)return false;"
                "try{if(p.document.querySelectorAll('tr').length>5)return true}catch(e){}"
                "try{var f=p.document.querySelectorAll('iframe,frame');for(var i=0;i<f.length;i++)"
                "{try{if(w(f[i].contentWindow,dp+1))return true}catch(e){}}}catch(e){}return false}"
                "return w(window,0)?'1':'0'})()"
            )
            for cand in candidates:
                ws_url = cand.get('webSocketDebuggerUrl')
                try:
                    if ws_url and live_sources.cdp_evaluate_js(ws_url, grid_probe, timeout=6) == '1':
                        target_tab = cand
                        break
                except Exception:
                    pass
            target_tab = target_tab or candidates[0]
        if not target_tab:
            return self._live_tab_missing('Tüm Alarmlar (Current Alarms - … TUM ALARMLAR)', chrome_ok)
        # Uygulama süreci yeni açıldıysa bellekte liste yoktur: sayfa önbelleğindeki kayıtları
        # bir kez iste (yoksa "değişiklik yok" yanıtı boş tabloya yol açıyordu).
        cached = getattr(self, '_tumalarm_cache_items', None) or []
        res = self._scrape_cdp_tab(target_tab, None, fallback_to_all=True, mode='all',
                                   want_cached=not cached)
        if isinstance(res, dict) and res.get('items'):
            self._tumalarm_cache_items = res['items']
        return self._live_zero_guard('tumalarm', target_tab, res)

    # ===== CANLI SEKME BULMA + BOŞ OKUMA KORUMASI =====
    # Üç kaynak (Mains/Kapı/Tüm Alarmlar) aynı saniyede Chrome'un sekme listesini soruyor:
    # kısa süreli ortak önbellek → saniyede 3 yerine 1 HTTP isteği.
    _LIVE_TABS_TTL = 0.8
    # Görünür sayfada, REST teyidi olmadan gelen BOŞ okuma ancak art arda bu kadar kez
    # tekrarlanırsa kabul edilir (anlık ızgara yenilemesinde liste "yanıp sönmesin").
    _LIVE_ZERO_CONFIRM = 3
    _LIVE_VIS_JS = (
        "(function(){var o={hidden:!!document.hidden,frames:0,shown:0};"
        "try{var f=document.querySelectorAll('iframe');o.frames=f.length;"
        "for(var i=0;i<f.length;i++){var r=f[i].getBoundingClientRect();"
        "if(r.width>50&&r.height>50&&f[i].offsetParent!==null)o.shown++;}}catch(e){}"
        "return JSON.stringify(o);})()"
    )

    def _live_chrome_tabs(self):
        """(chrome_açık_mı, sayfa_sekmeleri) — 0,8 sn önbellekli."""
        now = time.time()
        cache = getattr(self, '_live_tabs_cache', None)
        if cache and now - cache[0] < self._LIVE_TABS_TTL:
            return cache[1], cache[2]
        chrome_ok, tabs = False, []
        for pi, port in enumerate((9222, 9223)):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json", timeout=(1.5 if pi == 0 else 0.25))
                if r.status_code == 200:
                    chrome_ok = True
                    tabs = [t for t in r.json() if t.get('type') == 'page']
                    if tabs:
                        break
            except Exception:
                pass
        self._live_tabs_cache = (now, chrome_ok, tabs)
        return chrome_ok, tabs

    @staticmethod
    def _is_mains_tab(tab):
        u = (tab.get('url') or '').lower()
        title = (tab.get('title') or '').lower()
        return 'fmbrowsebystatus' in u or 'browse current alarms by status' in title

    def _is_kapi_tab(self, tab):
        u = (tab.get('url') or '').lower()
        title = (tab.get('title') or '').lower()
        is_view = 'fmalarmview' in u or 'alarmview' in u or title.startswith('current alarms')
        return is_view and not self._is_mains_tab(tab) and not self._title_looks_like_all_alarms(tab)

    @staticmethod
    def _live_tab_missing(label, chrome_ok):
        if not chrome_ok:
            return {"success": False, "chrome_unavailable": True,
                    "error": "Chrome debug portu kapalı (9222). Sağ üstteki göstergeye tıklayın."}
        return {"success": False, "chrome_unavailable": True, "keep": True,
                "error": f"{label} görünümü Chrome'da şu an açık değil (sekme başka sayfaya geçmiş "
                         f"olabilir) — son liste korunuyor."}

    def _live_zero_guard(self, kind, tab, res):
        """Önceki okuma doluyken gelen, REST ile TEYİT EDİLMEMİŞ boş okumayı süzer.

        Arka plandaki / gizlenmiş bir sayfanın sanal ızgarası satır çizmeyebilir: DOM boş
        okunur ama alarmlar yerindedir. Böyle bir okuma `partial` işaretlenir; arayüz son
        listeyi korur. Sayfanın kendi REST yanıtı (toplam 0) geldiyse boşluk GERÇEKTİR, kabul edilir.
        """
        if not isinstance(res, dict) or not res.get('success') or res.get('unchanged') or res.get('partial'):
            return res
        state = getattr(self, '_live_guard_state', None)
        if state is None:
            state = self._live_guard_state = {}
        g = state.setdefault(kind, {'last': 0, 'zeros': 0})
        n = len(res.get('items') or [])
        confirmed = (' · REST tam' in str(res.get('source') or '')
                     or bool((res.get('debug') or {}).get('api')))
        if n > 0 or confirmed or g['last'] == 0:
            g['last'], g['zeros'] = n, 0
            return res
        g['zeros'] += 1
        vis = {}
        try:
            raw = live_sources.cdp_evaluate_js(tab.get('webSocketDebuggerUrl'), self._LIVE_VIS_JS, timeout=3)
            vis = json.loads(raw) if raw else {}
        except Exception:
            vis = {}
        hidden = bool(vis.get('hidden')) or (vis.get('frames', 0) > 0 and vis.get('shown', 0) == 0)
        if hidden or g['zeros'] < self._LIVE_ZERO_CONFIRM:
            out = dict(res)
            out['partial'] = True
            out['partial_reason'] = (
                'sayfa şu an görünür değil (sekme arka planda ya da başka görünümde) — boş okuma yok sayıldı'
                if hidden else 'boş okuma doğrulanıyor (%d/%d)' % (g['zeros'], self._LIVE_ZERO_CONFIRM))
            return out
        g['last'], g['zeros'] = 0, 0
        return res

    def open_in_arvento(self, lat=None, lon=None, site_code=None):
        """
        Locate Arvento tab in Chrome (port 9222), bring Chrome & tab to front,
        and automatically enter the coordinates / site_code into the search box and trigger search.
        """
        ports = [9222, 9223]
        target_tab = None
        found_port = None

        for pi, port in enumerate(ports):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json", timeout=(1.5 if pi == 0 else 0.25))
                if r.status_code == 200:
                    tabs = r.json()
                    for t in tabs:
                        t_url = (t.get('url') or '').lower()
                        t_title = (t.get('title') or '').lower()
                        if 'arvento' in t_url or 'arvento' in t_title:
                            target_tab = t
                            found_port = port
                            break
                    if target_tab:
                        break
            except Exception:
                pass

        search_text = ""
        if lat and lon:
            search_text = f"{lat}, {lon}"
        elif site_code:
            search_text = str(site_code)

        target_tab_title = (target_tab.get('title') or '').lower() if target_tab else ''

        # 1. Activate tab in Chrome via official CDP endpoint
        if target_tab and found_port:
            tab_id = target_tab.get('id')
            if tab_id:
                try:
                    requests.get(f"http://127.0.0.1:{found_port}/json/activate/{tab_id}", timeout=1.5)
                except Exception:
                    pass

        # 2. Bring ONLY the specific Arvento / debugged Chrome Window to Foreground
        try:
            import ctypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            def enum_proc(hwnd, lParam):
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buff = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buff, length + 1)
                        title = buff.value
                        t_lower = title.lower()

                        # Check if this window title explicitly contains Arvento or the exact active tab title
                        is_target = ('arvento' in t_lower) or (target_tab_title and len(target_tab_title) > 3 and target_tab_title in t_lower)

                        # Check if window belongs to our debugged Chrome PID
                        if not is_target and self._debug_chrome_pid:
                            lpdwPid = ctypes.c_ulong()
                            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(lpdwPid))
                            if lpdwPid.value == self._debug_chrome_pid:
                                is_target = True

                        if is_target:
                            cur_thread = kernel32.GetCurrentThreadId()
                            fg_hwnd = user32.GetForegroundWindow()
                            fg_thread = user32.GetWindowThreadProcessId(fg_hwnd, None)
                            target_thread = user32.GetWindowThreadProcessId(hwnd, None)

                            if fg_thread and fg_thread != target_thread:
                                user32.AttachThreadInput(cur_thread, fg_thread, True)
                            if target_thread and target_thread != cur_thread:
                                user32.AttachThreadInput(cur_thread, target_thread, True)

                            user32.ShowWindow(hwnd, 5)  # SW_SHOW (maintains maximized/fullscreen)
                            user32.SetForegroundWindow(hwnd)
                            user32.BringWindowToTop(hwnd)

                            if fg_thread and fg_thread != target_thread:
                                user32.AttachThreadInput(cur_thread, fg_thread, False)
                            if target_thread and target_thread != cur_thread:
                                user32.AttachThreadInput(cur_thread, target_thread, False)

                            return False
                return True

            EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            user32.EnumWindows(EnumWindowsProc(enum_proc), 0)
        except Exception:
            pass

        if not target_tab:
            target_url = "https://web.arvento.com/"
            chrome_path = get_chrome_exe()
            if chrome_path:
                try:
                    debug_dir = os.path.join(os.environ.get('LOCALAPPDATA', 'C:\\Tmp'), 'Google', 'Chrome', 'User Data Debug')
                    subprocess.Popen([chrome_path, f"--user-data-dir={debug_dir}", target_url])
                except Exception:
                    self.open_in_browser(target_url)
            else:
                self.open_in_browser(target_url)
            return {
                "success": True,
                "tabFound": False,
                "searchText": search_text,
                "message": "Arvento sekmesi açılıyor. Koordinat panoya kopyalandı."
            }

        ws_url = target_tab.get("webSocketDebuggerUrl")
        if not ws_url:
            return {"success": False, "error": "Arvento sekmesi WebSocket bağlantısı alınamadı."}

        escaped_search = json.dumps(search_text)
        try:
            lat_val = float(str(lat).replace(',', '.')) if lat else 0
            lon_val = float(str(lon).replace(',', '.')) if lon else 0
        except Exception:
            lat_val = 0
            lon_val = 0

        JS = f"""
(function() {{
  var query = {escaped_search};
  var targetLat = {lat_val};
  var targetLon = {lon_val};

  var inputs = Array.from(document.querySelectorAll('input[type="text"], input[type="search"], input:not([type]), .search-input, [placeholder*="Ara"], [placeholder*="ara"], [placeholder*="adres"], [placeholder*="Bina"], [placeholder*="bina"]'));
  
  var targetInput = null;
  for (var i = 0; i < inputs.length; i++) {{
    var inp = inputs[i];
    if (inp.offsetParent !== null) {{
      var ph = (inp.placeholder || '').toLowerCase();
      var id = (inp.id || '').toLowerCase();
      var cls = (inp.className || '').toLowerCase();
      if (ph.includes('ara') || ph.includes('search') || ph.includes('koordinat') || ph.includes('bina') ||
          id.includes('search') || id.includes('ara') || cls.includes('search') || cls.includes('quick')) {{
        targetInput = inp;
        break;
      }}
    }}
  }}

  if (!targetInput && inputs.length > 0) {{
    targetInput = inputs.find(function(inp) {{ return inp.offsetParent !== null; }});
  }}

  var inputSuccess = false;
  if (targetInput) {{
    targetInput.focus();
    targetInput.value = query;
    targetInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
    targetInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
    
    targetInput.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }}));
    targetInput.dispatchEvent(new KeyboardEvent('keyup', {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }}));
    
    var parent = targetInput.parentElement;
    if (parent) {{
      var btn = parent.querySelector('button, .search-btn, .icon-search, [class*="search"], [class*="btn"]');
      if (btn && btn !== targetInput) {{
        btn.click();
      }}
    }}
    inputSuccess = true;
  }}

  try {{
    if (targetLat && targetLon) {{
      if (window.map && typeof window.map.setView === 'function') {{
        window.map.setView([targetLat, targetLon], 16);
      }} else if (window.map && typeof window.map.setCenter === 'function') {{
        window.map.setCenter({{ lat: targetLat, lng: targetLon }});
        if (typeof window.map.setZoom === 'function') window.map.setZoom(16);
      }}
    }}
  }} catch(e) {{}}

  return JSON.stringify({{ success: true, inputFound: inputSuccess, query: query }});
}})()
"""
        live_sources.cdp_evaluate_js(ws_url, JS)

        return {
            "success": True,
            "tabFound": True,
            "searchText": search_text,
            "message": f"Arvento'da arandı: {search_text}"
        }

