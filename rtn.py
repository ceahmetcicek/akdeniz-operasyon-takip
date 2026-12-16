# -*- coding: utf-8 -*-
"""RTN kasaları: anlık görüntü okuma, ad ayrıştırma, sahaya eşleştirme."""

import json
import os
import re
from site_ident import _REGION_PREFIX_RE, _STRONG_SITE_CODE_RE, normalize_tr


# ---------------------------------------------------------------------------
# RTN kasaları (🛰️ RTN sekmesi) — NMS'e İSTEK ATMAZ, yalnız yerel anlık görüntüyü
# okur. Anlık görüntü: bench/rtn_nes_demo.json (RTN_SNAPSHOT_FILE ile değiştirilebilir).
# Kasa adı deseni: `<SAHA KODU>-RTN<sayı>_<yer>` (ör. A4153-RTN2582115_TAVAS_KARAHISAR).
# Eşleştirme kodu çıkarımı `_topo_search_terms` ile AYNI kurala oturur: bölüm önekleri
# (EN07/GL42/SR42 …) kod sayılmaz; güçlü saha kodları ve 5 haneli sayısal kodlar sayılır.
# ---------------------------------------------------------------------------
RTN_SNAPSHOT_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    'bench', 'rtn_nes_demo.json')
RTN_SNAPSHOT_BACKUP = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   'bench', 'rtn_nes_prev.json')
# Canlıdan çekilen gerçek linkler (RTN_LINKS_FILE ile değiştirilebilir — testler için)
RTN_LINKS_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 'bench', 'rtn_links_demo.json')
# 🗺️ Main Topology panosu — PASİF yakalanan bölge grafiği (kasa + link + saha ağacı).
# `_capc_to_catalog.py` (ham yakalamalar → katalog) ve `_capc_to_region.py`
# (katalog → bölge seti) ile üretilir; pano yalnız bu dosyayı OKUR (NMS'e istek yok).
RTN_TOPO_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'bench', 'rtn_topo_region.json')


def _rtn_links_path():
    return os.environ.get('RTN_LINKS_FILE') or RTN_LINKS_DEFAULT


def _rtn_topo_path():
    return os.environ.get('RTN_TOPO_FILE') or RTN_TOPO_DEFAULT


# 📍 RTN KAPSAMI — kullanıcı RTN sekmesinde yalnız AKDENIZ(ANTALYA) bölgesini ister.
# 0.2.20 topolojisinde: Physical Root > RTN_SUBNET > AKDENIZ(ANTALYA) > (AFYON ·
# ANTALYA · BURDUR · ISPARTA · KARAMAN · KONYA · RTN_TAKIP).
# objId CANLI ölçümle bulundu (12.10.2026) — kanıtlanmış `search.topo.ne.subnet.link`
# komutuyla `type=subnet, condition=AKDENIZ` → {id: 2849681, name: 'AKDENIZ(ANTALYA)'}.
# Bu alt ağın NE çocukları (query.children.ne.info) = 3.792 kasa; tüm Türkiye kökü
# (objId 102) 10.001 çocuk veriyordu. Yanlış alt ağ seçilmesin diye adı da saklanır
# (aynı aramada `VDF_NET_AKDENIZ(ANTALYA)` = objId 821585 çıkıyor — o VDF ağıdır).
RTN_REGION_SUBNET_DEFAULT = '2849681'          # AKDENIZ(ANTALYA) — RTN_SUBNET altında
RTN_REGION_NAME_DEFAULT = 'AKDENIZ(ANTALYA)'
RTN_ROOT_SUBNET = '102'                        # tüm Türkiye (yalnız kapsam='tum')


def _rtn_region_subnet():
    """RTN kapsam alt ağının objId'si (RTN_REGION_SUBNET ortam değişkeniyle değişir)."""
    return os.environ.get('RTN_REGION_SUBNET') or RTN_REGION_SUBNET_DEFAULT


def _rtn_region_name():
    """Kapsam adı — arayüzde ve anlık görüntü dosyasında gösterilir."""
    return os.environ.get('RTN_REGION_NAME') or RTN_REGION_NAME_DEFAULT
# ⛔ KARA LİSTE — 401 döndüğü KANITLANMIŞ çağrılar. 401 kullanıcıyı GİRİŞ SAYFASINA
# atıyor (12.10.2026'da bizzat yaşandı). Bu komutlar/yollar ASLA çağrılmayacak.
RTN_BLACKLIST_CMDS = (
    'query.children.link.info',   # → 401, oturum düştü (test edildi)
    'query.link.info',            # → GEÇERSİZ: "iemp.topo.ui.operate.name.illegal"
)
# ⚠️ LINK komutu — 17.10.2026 DERSİ: `search.topo.ne.subnet.link` komutunun KENDİSİ
# kanıtlı (type=subnet ile kapsam objId'si bulundu — 12.10.2026), AMA doğrudan
# `type=link` çağrısı 0.2.20'te 401 döndürüp OTURUMU DÜŞÜRDÜ (kullanıcı anında login
# sayfasına atıldı; iki kez yaşandı: boş koşul + örnek koşul). Artık doğrudan çağrı
# YAPILMAZ: link verisi PASİF yolla alınacak — topoloji sayfasının KENDİ link isteği
# kancayla yakalanacak ve AYNISI (aynı uç/başlık/jeton) tekrarlanacak (Tüm Alarmlar
# okuyucusundaki kanıtlı desen). UI düğmesi kapatıldı.
RTN_LINK_CMD = 'search.topo.ne.subnet.link'
RTN_LINK_JS = r"""
(async function () {
  var tok = window.homePageCsrfToken || '';
  if (!tok) return JSON.stringify({ err: 'jeton yok (giris yapilmamis) - 0.2.20 sekmesinde oturum acin' });
  var H = { 'roarand': tok, 'X-Requested-With': 'XMLHttpRequest',
            'Content-Type': 'application/json; charset=UTF-8',
            'Accept': 'application/json, text/javascript, */*; q=0.01' };
  var URL = '/rest/topowebsite/v1/commands?cmd=' + __CMD__;
  var out = { http: 0, durum: null, kosullar: [], aborted: null };
  async function sorgu(cond) {
    var r, t;
    try {
      r = await fetch(URL, { method: 'POST', credentials: 'include', headers: H,
        body: JSON.stringify({ cmd: __CMD__,
          parameters: { condition: cond, limit: 0, offset: 0, topoId: '101',
                        type: 'link', exactMatch: false } }) });
      t = await r.text();
    } catch (e) { return { kosul: cond, hata: String(e).slice(0, 80) };
    }
    out.http = r.status;
    if (r.status === 401 || r.status === 403) {
      out.aborted = __CMD__ + ' -> ' + r.status;
      return null;
    }
    var j = null;
    try { j = JSON.parse(t); } catch (e) {}
    var rd = (j && j.contents && j.contents.resultData) || null;
    if (typeof rd === 'string') { try { rd = JSON.parse(rd); } catch (e) {} }
    var data = (rd && rd.data) || {};
    var kayit = { kosul: cond, http: r.status, status: j && j.status,
                  hataKodu: (j && j.contents && j.contents.errorMsgKey) || null,
                  amountLink: ((data.amount || {}).link) || 0,
                  amountNe: ((data.amount || {}).ne) || 0,
                  ne: (data.ne || []).length, subnet: (data.subnet || []).length,
                  link: (data.link || []).length, ham: t.length };
    if ((data.link || []).length) { out.links = data.link.slice(0, 4000); }
    // Link nesnesinin alan adlarini tani (tek ornek yeter)
    if (!out.ornekLink && (data.link || []).length) { out.ornekLink = data.link[0]; }
    out.kosullar.push(kayit);
    return kayit;
  }
  await sorgu(__COND0__);
  if (out.aborted) { return JSON.stringify(out); }
  if (!out.links && __COND1__) { await sorgu(__COND1__); }
  return JSON.stringify(out).slice(0, 4000000);
})()
"""
RTN_BLACKLIST_PATHS = (
    '/rest/transmsgadapter/v1/fiber/topo',   # dokunma (önceki turdan)
)
# ---------------------------------------------------------------------------
# 🚨 RTN CANLI ALARM GÖRÜNÜMLERİ (Tüm Alarmlar · Temp · EAS) — Common_Alarm
# 0.2.20 portalındaki 3 kayıtlı şablon; her biri ayrı bir "Current Alarms"
# görünümünde açık tutulur. Okuma TAMAMEN PASİFTİR (401 riski yok):
#   1) Görünümün çerçevesi `.fm_template_title` şablon adıyla bulunur.
#   2) Sayfanın KENDİ XHR'ları pasif kancayla dinlenir: `_cmd=1103` (alarm
#      listesi) ve `_cmd=1099` (sürüm yoklaması — ~3 sn'de bir döner, kimlikler
#      alarm değişmese bile buradan alınır).
#   3) Yakalanan istek AYNI uç/başlıklarla, yalnız `from/to` büyütülerek
#      tekrarlanır → tüm kayıtlar tek yanıtta. NMS'e YENİ komut gönderilmez.
# Şablon adları 17.10.2026'da DOM'dan birebir doğrulandı:
#   Tüm  = 'AKDENIZ RTN TUM ALARMLAR SKUTUKK'
#   Temp = 'AKDENIZ RTN TEMP ALARM SKUTUK'
#   EAS  = 'AKDENIZ RTN EAS ALARM SKUTUK'
# Eşleşme büyük/küçük harf duyarsız alt dize aramasıdır; üç ad birbirini
# kesmediği gibi topoloji panelinin 'Template Management' başlığı da eşleşmez.
# ---------------------------------------------------------------------------
RTN_ALARM_VIEWS = {
    'alarm': {'match': 'TUM ALARMLAR', 'label': 'Tüm Alarmlar'},
    'temp':  {'match': 'TEMP ALARM',  'label': 'Temp'},
    'eas':   {'match': 'EAS ALARM',   'label': 'EAS'},
}
# Sekme tarama: tüm çerçevelerdeki aktif şablon adlarını toplar (SALT OKUR).
RTN_ALARM_SCAN_JS = r"""
(function () {
  var out = [];
  function walk(w, depth) {
    if (!w || depth > 3) return;
    try {
      w.document.querySelectorAll('.fm_template_title').forEach(function (el) {
        var t = (el.textContent || '').trim();
        if (t) out.push(t);
      });
    } catch (e) {}
    try {
      w.document.querySelectorAll('iframe,frame').forEach(function (f) {
        try { if (f.contentWindow) walk(f.contentWindow, depth + 1); } catch (e) {}
      });
    } catch (e) {}
  }
  walk(window, 0);
  return JSON.stringify(out);
})()
"""
# Okuyucu: şablon eşleşen çerçeveye kanca + yakalama bekle + isteği tekrarla.
# __MATCH__ → şablon alt dizesi (büyük harf), __WAIT__ → yakalama bekleme (ms).
RTN_ALARM_READ_JS = r"""
(async function () {
  var MATCH = '__MATCH__';
  var WAIT = __WAIT__;
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function allWindows() {
    var out = [];
    function walk(w, depth) {
      if (!w || depth > 3) return;
      if (out.indexOf(w) === -1) out.push(w);
      try {
        w.document.querySelectorAll('iframe,frame').forEach(function (f) {
          try { if (f.contentWindow) walk(f.contentWindow, depth + 1); } catch (e) {}
        });
      } catch (e) {}
    }
    walk(window, 0);
    return out;
  }
  // 1) Şablonu eşleşen çerçeveyi bul (aktif Common_Alarm görünümü)
  var target = null, tpl = '';
  var wins = allWindows();
  for (var i = 0; i < wins.length && !target; i++) {
    try {
      wins[i].document.querySelectorAll('.fm_template_title').forEach(function (el) {
        if (target) return;
        var t = (el.textContent || '').trim();
        if (t && t.toUpperCase().indexOf(MATCH) !== -1) { target = wins[i]; tpl = t; }
      });
    } catch (e) {}
  }
  if (!target) return JSON.stringify({ err: 'gorunum-bulunamadi', match: MATCH });
  // 2) Pasif kanca: sayfanın KENDİ 1103/1099 isteklerini yakala (istek ATMAZ)
  function installHook(w) {
    try {
      if (!w || w.__rtnAlarmHook === 1) return;
      var XO = w.XMLHttpRequest;
      if (!XO || !XO.prototype) return;
      w.__rtnAlarmHook = 1;
      var op = XO.prototype.open, sd = XO.prototype.send, sh = XO.prototype.setRequestHeader;
      XO.prototype.open = function (m, u) { try { this.__rtnU = u; } catch (e) {} return op.apply(this, arguments); };
      XO.prototype.setRequestHeader = function (k, v) {
        try { (this.__rtnH = this.__rtnH || {})[k] = v; } catch (e) {}
        return sh.apply(this, arguments);
      };
      XO.prototype.send = function (b) {
        var x = this;
        try {
          var u = '' + (x.__rtnU || '');
          if (u.indexOf('_cmd=1103') !== -1) {
            x.addEventListener('load', function () {
              try {
                var pr = (JSON.parse(x.responseText) || {}).parameters || {};
                w.__rtnAlarmData = { total: pr.total || 0, n: (pr.data || []).length,
                                     post: b ? String(b) : '', url: u, hdr: x.__rtnH || {}, at: Date.now() };
              } catch (e) {}
            });
          } else if (u.indexOf('_cmd=1099') !== -1) {
            x.addEventListener('load', function () {
              try { w.__rtnPollData = { post: b ? String(b) : '', url: u, hdr: x.__rtnH || {}, at: Date.now() }; } catch (e) {}
            });
          }
        } catch (e) {}
        return sd.apply(this, arguments);
      };
    } catch (e) {}
  }
  installHook(target);
  // 3) Yakalama bekle: önce sayfanın kendi 1103'ü, o gelmezse 1099 yoklaması
  var cap = null, poll = null, waited = 0;
  while (waited < WAIT) {
    try { cap = target.__rtnAlarmData; } catch (e) {}
    try { poll = target.__rtnPollData; } catch (e) {}
    if (cap && cap.post) break;
    if (poll && poll.post) break;
    await sleep(400); waited += 400;
  }
  if (!cap && !poll) return JSON.stringify({ err: 'veri-bekleniyor', tpl: tpl, waited: waited });
  // 4) İstek gövdesi: sayfanın 1103'ü varsa birebir onu; yoksa 1099 kimliklerinden kur
  var body = null, url = '';
  if (cap && cap.post) {
    try { body = JSON.parse(cap.post); } catch (e) {}
    url = cap.url || '';
  }
  if (!body && poll && poll.post) {
    var ids = null;
    try { ids = (JSON.parse(poll.post) || {}).parameters || null; } catch (e) {}
    if (ids && ids.modelID) {
      body = { cmd: 1103, parameters: { modelID: ids.modelID, jobId: ids.jobId, bspSessionId: ids.bspSessionId,
               timeMode: 1, versionFlag: false, csns: [], autoRefresh: true, scrollLock: false, from: 1, to: 1 } };
      url = poll.url || '';
    }
  }
  if (!body || !body.parameters) return JSON.stringify({ err: 'sablon-cozulemedi', tpl: tpl });
  var lastTotal = (cap && cap.total) || 0;
  body.parameters = Object.assign({}, body.parameters, { from: 1, to: Math.max(lastTotal + 100, 1000) });
  var fetchUrl = (url || '/rest/fmwebsite/v1/commands').split('?')[0] + '?_t=' + Date.now() + '&_cmd=1103';
  var hdr = (cap && cap.hdr) || (poll && poll.hdr) || {};
  var http = 0, pr = null, errTxt = '';
  try {
    var res = await fetch(fetchUrl, { method: 'POST',
      headers: Object.assign({ 'Content-Type': 'application/json' }, hdr),
      body: JSON.stringify(body), credentials: 'include' });
    http = res.status;
    pr = (JSON.parse(await res.text()) || {}).parameters || null;
  } catch (e) { errTxt = '' + e; }
  if (errTxt) return JSON.stringify({ err: 'istek-hatasi: ' + errTxt, tpl: tpl, http: http });
  if (http === 401 || http === 403) return JSON.stringify({ err: 'oturum-dustu', http: http, tpl: tpl });
  if (!pr || !pr.data) return JSON.stringify({ err: 'veri-yok', http: http, tpl: tpl });
  var items = [];
  pr.data.forEach(function (x) {
    items.push({
      me: (x.meName || '').trim(), al: x.alarmName || '', sev: parseInt(x.severity, 10) || 0,
      cleared: parseInt(x.cleared, 10) || 0, acked: parseInt(x.acked, 10) || 0,
      first: x.firstOccurUtc || '', last: x.latestOccurUtc || x.occurUtc || '',
      clearUtc: x.clearUtc || '', clearUser: x.clearUser || '',
      ackUtc: x.ackUtc || '', ackUser: x.ackUser || '',
      count: parseInt(x.count, 10) || 0, csn: x.csn || 0, id: String(x.alarmId || ''),
      moi: String(x.moi || '').slice(0, 200), moc: x.moc || '',
      nativeMeDn: x.nativeMeDn || '', eventType: x.eventType || ''
    });
  });
  return JSON.stringify({ ok: true, tpl: tpl, total: pr.total || items.length, n: items.length,
                          http: http, waited: waited, via: (cap && cap.post) ? '1103' : '1099',
                          items: items });
})()
"""
# Link verisi için umut verici ama HENÜZ parametreleri bilinmeyen komut:
# `query.link.info` 200 döndürüyor (status=3, boş sonuç) — oturumu DÜŞÜRMÜYOR,
# doğru parametre bulunursa link listesi buradan gelecek. Yalnız oturum açıkken,
# kullanıcı onayıyla denenmeli.
# Tazeleme JS'i: 0.2.20 sekmesinin KENDİİ baglamında çalışır (çerez kendiliğinden gelir),
# yalnız kanıtlanmış güvenli uçları kullanır. 401/403 görürse HEMEN durur — çünkü
# yetkisiz bir çağrı kullanıcıyı giriş sayfasına atıyor.
# __DRY__ → true iken yalnız çocuk listesi + tek parça okunur (2 istek, dosya yazılmaz).
RTN_SNAPSHOT_JS = r"""
(async function () {
  var DRY = __DRY__;
  var DEADLINE = Date.now() + 240000;
  var tok = window.homePageCsrfToken || '';
  if (!tok) return JSON.stringify({ err: 'jeton yok (homePageCsrfToken) - sayfa yenilenmis olabilir' });
  var H = { 'roarand': tok, 'X-Requested-With': 'XMLHttpRequest',
            'Content-Type': 'application/json; charset=UTF-8',
            'Accept': 'application/json, text/javascript, */*; q=0.01' };
  var stop = false, aborted = null, requests = 0, lastStatus = 0;
  async function req(method, url, body) {
    if (stop) return null;
    var ctl = new AbortController();
    var t = setTimeout(function () { ctl.abort(); }, 20000);
    try {
      var opt = { method: method, credentials: 'include', signal: ctl.signal, headers: H };
      if (body !== undefined) opt.body = JSON.stringify(body);
      var r = await fetch(url, opt);
      requests++;
      lastStatus = r.status;
      var txt = await r.text();
      if (r.status === 401 || r.status === 403) {
        stop = true;
        aborted = url.slice(0, 60) + ' -> ' + r.status;
        return null;
      }
      try { return JSON.parse(txt); } catch (e) { return null; }
    } catch (e) { return null; } finally { clearTimeout(t); }
  }
  function rd(o) {
    if (!o) return null;
    var v = (o.contents || {}).resultData;
    if (typeof v === 'string') { try { v = JSON.parse(v); } catch (e) {} }
    return v === undefined ? null : v;
  }
  var ROOT = '__ROOT__';
  var kids = rd(await req('POST', '/rest/topowebsite/v1/commands?cmd=query.children.ne.info',
                          { cmd: 'query.children.ne.info', parameters: { objIds: [ROOT] } }));
  if (stop) return JSON.stringify({ total: 0, chunks: 0, names: [], aborted: aborted,
                                    requests: requests, lastStatus: lastStatus });
  var ids = [];
  if (Array.isArray(kids)) kids.forEach(function (k) { if (k && k.nativeId) ids.push(k.nativeId); });
  var out = { total: ids.length, chunks: 0, names: [], aborted: null, dry: !!DRY,
              requests: requests, lastStatus: lastStatus };
  var CH = 100;   // 100 id ~ 2 KB URL (daha büyük parçada sunucu listenin başını kesiyor)
  var take = DRY ? Math.min(CH, ids.length) : ids.length;
  for (var i = 0; i < take && !stop && Date.now() < DEADLINE; i += CH) {
    var res = await req('GET', '/rest/phyinvmgrservice/v1/nes?nativeIds=' +
                        encodeURIComponent(ids.slice(i, i + CH).join(';')));
    if (Array.isArray(res)) {
      res.forEach(function (x) {
        if (x && x.nativeId) {
          out.names.push([x.nativeId, x.name || '', x.productName || '', x.ipAddress || ''].join('|'));
        }
      });
    }
    out.chunks++;
  }
  out.aborted = aborted;
  out.requests = requests;
  out.lastStatus = lastStatus;
  return JSON.stringify(out).slice(0, 8000000);
})()
"""
_RTN_NAME_RE = re.compile(r'^\s*(?P<kod>.+?)\s*[-_ ]\s*RTN\s*(?P<no>\d+)\s*(?P<rest>.*)$')
# RTN'de 5 haneli kod sıfır başlangıçlı yazılır (saha `02416`, kasa `2416`);
# bu yüzden 4-6 haneli saf sayısal kodlar da aday kabul edilip sıfırları kırılır.
_RTN_NUM_CODE_RE = re.compile(r'^\d{4,6}$')
_RTN_TOKEN_RE = re.compile(r'^([A-Z]*)(\d+)$')


def _rtn_strip_zeros(token):
    """`03249` → `3249`, `A04153` → `A4153` — iki sistemdeki basamak farkını kapatır."""
    m = _RTN_TOKEN_RE.match(token or '')
    if not m:
        return token
    num = m.group(2).lstrip('0')
    return m.group(1) + (num or '0')


def rtn_terms(text):
    """RTN eşleştirme kodları — `_topo_search_terms` kuralı + sıfır kırma.

    Bölüm önekleri (EN07, GL42, SR42 …) kod sayılmaz; güçlü saha kodları
    (A4153, V4235 …) ve 4-6 haneli sayısal kodlar döner. Her kod sıfır
    başlangıcı kırtılarak yazılır: saha `GL35_02416_TEPEKOY` ↔ kasa
    `2416-RTN2321325_TEPEKOY` aynı kodla eşleşir.

    NOT: `_topo_search_terms`'ün "metnin tamamı tek kodsa arama terimi
    üretme" kuralı burada BİLEREK yok — saha adı tek başına `03249` olsa
    bile eşleşmesi gerekiyor.
    """
    terms = []
    norm = normalize_tr(text or '')
    if not norm:
        return terms
    for t in re.findall(r'[A-Z0-9]+', norm):
        if not (4 <= len(t) <= 10):
            continue
        if _REGION_PREFIX_RE.match(t):
            continue
        if not (_STRONG_SITE_CODE_RE.match(t) or re.match(r'^\d{5}$', t)
                or _RTN_NUM_CODE_RE.match(t)):
            continue
        z = _rtn_strip_zeros(t)
        if z not in terms:
            terms.append(z)
    return terms


def _rtn_extra_value(extra, *needles):
    """saha Excel'inin `extra` alanından değer bulur (anahtar adı Türkçe/ASCII esnek)."""
    if not isinstance(extra, dict):
        return ''
    for k, v in extra.items():
        kn = normalize_tr(str(k))
        for n in needles:
            if n in kn and str(v or '').strip():
                return str(v).strip()
    return ''


def rtn_parse_name(name):
    """Kasa adını parçalar: `A4153-RTN2582115_TAVAS_KARAHISAR` → kod/no/yer.

    Ayırıcı esnektir (tire / alt çizgi / boşluk). RTN içermeyen adlar
    (`CUS9428_CUSTOMER_…`, `NE(191-39068)` …) `is_rtn=False` ile aynen döner;
    eşleştirmede yine `rtn_terms` kullanılır.
    """
    raw = str(name or '').strip()
    m = _RTN_NAME_RE.match(raw)
    if not m:
        return {'kod': raw, 'no': '', 'yer': '', 'is_rtn': False}
    return {'kod': m.group('kod').strip(), 'no': m.group('no'),
            'yer': (m.group('rest') or '').strip().lstrip('_-').strip(),
            'is_rtn': True}


def rtn_parse_snapshot(path):
    """Anlık görüntü dosyasını okur: her satır `nativeId|ad|ürün|IP` biçiminde."""
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    kasalar = []
    for row in (data.get('names') or []):
        parts = str(row).split('|')
        if len(parts) < 2:
            continue
        p = rtn_parse_name(parts[1])
        kasalar.append({
            'id': parts[0].strip(),
            'ad': parts[1].strip(),
            'kod': p['kod'], 'no': p['no'], 'yer': p['yer'], 'rtn': p['is_rtn'],
            'cihaz': (parts[2] if len(parts) > 2 else '').strip(),
            'ip': (parts[3] if len(parts) > 3 else '').strip(),
        })
    return {'total': len(kasalar), 'children': data.get('total'),
            'kasalar': kasalar, 'aborted': data.get('aborted'),
            'bolge': data.get('bolge') or '', 'root': data.get('root') or '',
            'cekim': data.get('cekim') or ''}


def rtn_read_links(path=None):
    """Yerel link dosyasını okur (`bench/rtn_links_demo.json`) — yoksa boş liste.

    `rtn_fetch_links` bu dosyayı yazar; grafik çevrimdışıyken de gerçek linkleri
    çizebilsin diye ayrı tutulur.
    """
    p = path or _rtn_links_path()
    try:
        with open(p, encoding='utf-8') as f:
            d = json.load(f)
        return d.get('links') or []
    except Exception:
        return []


def rtn_station_index(stations):
    """{kod: [saha indeksi, …]} — saha adı + `SAHA KODU` benzeri alanlardan."""
    idx = {}
    for i, s in enumerate(stations or []):
        extra = s.get('extra') if isinstance(s.get('extra'), dict) else {}
        srcs = [str(s.get('saha') or '')]
        for k, v in extra.items():
            if 'KOD' in normalize_tr(str(k)):
                srcs.append(str(v or ''))
        for src in srcs:
            for t in rtn_terms(src):
                idx.setdefault(t, [])
                if i not in idx[t]:
                    idx[t].append(i)
    return idx


def rtn_match_kasalar(kasalar, stations):
    """Kasaları saha listesiyle eşleştirir (kasa adı kodları ↔ saha kodları).

    Dönen: {'kasalar': [...], 'ozet': {...}} — her kasaya:
      saha, il, ilçe, işletme, bölge, saha_kasa (o sahadaki kasa sayısı)
    Aynı koda birden çok saha düşerse İLK saha kullanılır.

    BÖLGE: anlık görüntü artık yalnız **AKDENIZ(ANTALYA)** alt ağından üretilir
    (`rtn_refresh_snapshot`), yani listedeki her kasa zaten Akdeniz bölgesindedir.
    Başlı `bolge` = saha Excel'inin İşletme/Bölge alanı (yoksa kapsam adı);
    saha listesinde karşılığı olmayan kasa `bolge='AYRIK'` ile işaretlenir.
    """
    idx = rtn_station_index(stations)
    out = []
    counts = {}
    bolgeler = {}
    eslesen = eslesmeyen = kodsuz = 0
    for k in kasalar:
        cands = rtn_terms(k.get('ad') or '')
        hit = None
        aday = 0
        for c in cands:
            if c in idx:
                aday = len(idx[c])
                hit = idx[c][0]
                break
        row = dict(k)
        row['kod_eslestirme'] = cands
        if hit is None:
            row.update({'saha': '', 'il': '', 'ilce': '', 'isletme': '',
                        'bolge': 'AYRIK', 'saha_kasa': 0, 'saha_aday': 0})
            if cands:
                eslesmeyen += 1
            else:
                kodsuz += 1
        else:
            s = stations[hit]
            extra = s.get('extra') if isinstance(s.get('extra'), dict) else {}
            saha_name = str(s.get('saha') or '')
            # İşletme alanı Excel'de yoksa bölge bilgisi artık TOPOLOJİDEN gelir
            # (anlık görüntünün kapsamı = AKDENIZ(ANTALYA)); uydurma sabit yazılmaz.
            isletme = (_rtn_extra_value(extra, 'ISLETME')
                       or _rtn_extra_value(extra, 'BOLGE') or _rtn_region_name())
            row.update({'saha': saha_name, 'il': str(s.get('il') or ''),
                        'ilce': str(s.get('ilce') or ''), 'isletme': isletme,
                        'bolge': isletme.upper(), 'saha_aday': aday})
            counts[saha_name] = counts.get(saha_name, 0) + 1
            bolgeler[isletme] = bolgeler.get(isletme, 0) + 1
            eslesen += 1
        out.append(row)
    for row in out:
        row['saha_kasa'] = counts.get(row.get('saha') or '', 0) if row.get('saha') else 0
    ozet = {
        'eslesen': eslesen,
        'eslesmeyen': eslesmeyen,
        'kodsuz': kodsuz,
        'ayrik': eslesmeyen + kodsuz,
        'saha_sayisi': len(counts),
        'coklu_saha': sum(1 for v in counts.values() if v > 1),
        'coklu_kasa': sum(v for v in counts.values() if v > 1),
        'bolgeler': bolgeler,
    }
    return {'kasalar': out, 'ozet': ozet}
