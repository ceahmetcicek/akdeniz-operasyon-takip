# -*- coding: utf-8 -*-
"""RTN topoloji sayfası — PASİF TAM-YANIT kancası v3 (SALT OKUNUR; NMS'e istek ATMAZ).

v3 farkı: İLGİLİ komutların (query-links, query-nodes, query.all.*, map-*,
query.direct.*, search.topo.*, get.serialized.*, batch-query) yanıt GÖVDESİNİN
TAMAMINI saklar → `window.__rtnFullRes` dizisi ({t,u,m,s,n,x}).
Hafif günlük (URL+gövde özeti) ayrıca `__rtnTopoLogV3`'e yazılır.

ÖNEMLİ: Kanca yalnızca GİRİŞ YAPILMIŞ 192.0.2.20 webswing sekmelerine kurulur.
Sayfa yenilenirse (F5) kanca silinir → `install` ile yeniden kurulur.

Kullanım:
  python _probe_rtn_full.py install            # v3 kancayı tüm çerçevelere kur
  python _probe_rtn_full.py status             # özet: kayıtlı tam yanıtlar (küresel sıra no)
  python _probe_rtn_full.py pull <index> <out> # kaydı PARÇALI çekip dosyaya yaz
  python _probe_rtn_full.py clear              # tam yanıt deposunu boşalt (günlük kalır)
"""
import json
import sys
import time

import requests

import live_sources

INSTALL_JS = r"""
(function () {
  var KURULAN = 0, VAR = 0;
  var ILGI = /(cmd=(query-links|query-nodes|query\.all\.|map-open|map-expand|map-recursive|query\.direct|search\.topo|get\.serialized)|batch-query|links\/action)/;
  function fh(w) { try { return String(w.location.href).slice(0, 140); } catch (e) { return ''; } }
  function ekle(w, u, m, st, txt) {
    try {
      var F = w.__rtnFullResC || (w.__rtnFullResC = []);
      F.push({ t: Date.now(), u: String(u).slice(0, 300), m: m || 'GET', s: st,
               n: (txt || '').length, x: txt || '' });
      while (F.length > 2000) F.shift();
    } catch (e) {}
  }
  function gunluk(w, u, m, b, st, n) {
    try {
      var L = w.__rtnTopoLogV3c || (w.__rtnTopoLogV3c = []);
      L.push({ t: Date.now(), u: String(u).slice(0, 200), m: m || 'GET',
               b: (typeof b === 'string' ? b : JSON.stringify(b || '')).slice(0, 300),
               s: st, n: n });
      if (L.length > 1500) L.shift();
    } catch (e) {}
  }
  function hook3(w) {
    try {
      if (w.__rtnTopoHookV3c) { VAR++; return; }
      w.__rtnTopoHookV3c = 1;
      var XO = w.XMLHttpRequest;
      if (XO && XO.prototype) {
        var op = XO.prototype.open, se = XO.prototype.send;
        XO.prototype.open = function (m, u) { this.__rtnU3 = u; this.__rtnM3 = m; return op.apply(this, arguments); };
        XO.prototype.send = function (b) {
          var self = this;
          try {
            self.addEventListener('load', function () {
              var rb = ''; try { rb = String(self.responseText || ''); } catch (e) {}
              var u = String(self.__rtnU3 || '');
              gunluk(w, u, self.__rtnM3, b, self.status, rb.length);
              if (ILGI.test(u)) ekle(w, u, self.__rtnM3, self.status, rb);
            });
          } catch (e) {}
          return se.apply(this, arguments);
        };
      }
      var of = w.fetch;
      if (of) {
        w.fetch = function (input, init) {
          var u = (typeof input === 'string') ? input : (input && input.url);
          var m = (init && init.method) || 'GET';
          return of.apply(this, arguments).then(function (r) {
            try {
              if (ILGI.test(String(u || ''))) {
                r.clone().text().then(function (t) { ekle(w, u, m, r.status, t); }).catch(function () {});
              }
            } catch (e) {}
            return r;
          });
        };
      }
      KURULAN++;
    } catch (e) {}
  }
  function walk(w, d) {
    if (d > 7) return;
    hook3(w);
    for (var i = 0; i < w.frames.length; i++) { try { walk(w.frames[i], d + 1); } catch (e) {} }
  }
  walk(window, 0);
  return JSON.stringify({ kurulanV3: KURULAN, zatenV3: VAR });
})()
"""

LIST_JS = r"""
(function () {
  function fh(w) { try { return String(w.location.href).slice(0, 150); } catch (e) { return ''; } }
  var out = [], say = 0;
  function walk(w, d) {
    if (d > 7) return;
    var idx = say; say++;
    try {
      var F = w.__rtnFullResC || w.__rtnFullResB || w.__rtnFullRes || [];
      var L = w.__rtnTopoLogV3c || w.__rtnTopoLogV3b || w.__rtnTopoLogV3 || [];
      if (F.length || L.length) {
        var ent = [];
        for (var j = 0; j < F.length; j++) ent.push({ u: String(F[j].u || ''), s: F[j].s, n: F[j].n });
        out.push({ idx: idx, d: d, f: fh(w), logN: L.length, tam: ent });
      }
    } catch (e) {}
    for (var i = 0; i < w.frames.length; i++) { try { walk(w.frames[i], d + 1); } catch (e) {} }
  }
  walk(window, 0);
  return JSON.stringify(out);
})()
"""

CLEAR_JS = r"""
(function () {
  var n = 0;
  function walk(w, d) {
    if (d > 7) return;
    try { if (w.__rtnFullResC && w.__rtnFullResC.length) { n += w.__rtnFullResC.length; w.__rtnFullResC = []; } } catch (e) {}
    try { if (w.__rtnFullResB && w.__rtnFullResB.length) { n += w.__rtnFullResB.length; w.__rtnFullResB = []; } } catch (e) {}
    try { if (w.__rtnFullRes && w.__rtnFullRes.length) { n += w.__rtnFullRes.length; w.__rtnFullRes = []; } } catch (e) {}
    for (var i = 0; i < w.frames.length; i++) { try { walk(w.frames[i], d + 1); } catch (e) {} }
  }
  walk(window, 0);
  return JSON.stringify({ silinen: n });
})()
"""

PULL_JS = r"""
(function () {
  var hedef = null;
  var say = 0;
  function walk(w, d) {
    if (hedef || d > 7) return;
    if (say === %(FIDX)d) { hedef = w; return; }
    say++;
    for (var i = 0; i < w.frames.length; i++) { try { walk(w.frames[i], d + 1); } catch (e) {} if (hedef) return; }
  }
  walk(window, 0);
  if (!hedef) return JSON.stringify({ hata: 'cerceve yok' });
  var F = hedef.__rtnFullResC || hedef.__rtnFullResB || hedef.__rtnFullRes || [];
  var e = F[%(EIDX)d];
  if (!e) return JSON.stringify({ hata: 'kayit yok' });
  var t = String(e.x || '');
  return JSON.stringify({ n: t.length, dilim: t.slice(%(BAS)d, %(BAS)d + %(LEN)d) });
})()
"""

DILIM = 700000

MERGE_JS = r"""
(function () {
  var cerceve = 0, tasinan = 0;
  function walk(w, d) {
    if (d > 7) return;
    try {
      var C = w.__rtnFullResC || (w.__rtnFullResC = []);
      var B = w.__rtnFullResB;
      var A = w.__rtnFullRes;
      if (B && B.length) { for (var i = 0; i < B.length; i++) C.push(B[i]); tasinan += B.length; }
      if (A && A.length) { for (var j = 0; j < A.length; j++) C.push(A[j]); tasinan += A.length; }
      w.__rtnFullResB = { length: 0, push: function () {}, shift: function () {} };
      w.__rtnFullRes = { length: 0, push: function () {}, shift: function () {} };
      cerceve++;
    } catch (e) {}
    for (var i = 0; i < w.frames.length; i++) { try { walk(w.frames[i], d + 1); } catch (e) {} }
  }
  walk(window, 0);
  return JSON.stringify({ cerceve: cerceve, tasinan: tasinan });
})()
"""


def _tabs():
    out = []
    for port in (9222, 9223):
        try:
            r = requests.get(f'http://127.0.0.1:{port}/json', timeout=2)
            if r.status_code != 200:
                continue
        except Exception:
            continue
        for t in r.json():
            u = t.get('url') or ''
            if (t.get('type') == 'page' and '192.0.2.20' in u
                    and 'indexforwebswing' in u and 'login' not in u.lower()):
                out.append(t)
    return out


def _liste(tabs):
    """Tüm sekmelerdeki tam-yanıt kayıtlarını küresel sırayla listeler."""
    kuresel = []
    for t in tabs:
        raw = live_sources.cdp_evaluate_js(t.get('webSocketDebuggerUrl'), LIST_JS, timeout=20)
        if not raw:
            continue
        try:
            frames = json.loads(raw)
        except Exception:
            print('  (liste cozulemedi:', (t.get('url') or '')[-40:], ')')
            continue
        for f in frames:
            for j, e in enumerate(f.get('tam') or []):
                kuresel.append({
                    'sekme': t, 'fidx': f.get('idx'), 'eidx': j, 'f': f.get('f'),
                    'u': e.get('u'), 's': e.get('s'), 'n': e.get('n'),
                })
    return kuresel


def _cek(kayit, bas, uzunluk):
    ws = kayit['sekme'].get('webSocketDebuggerUrl')
    js = PULL_JS % {'FIDX': kayit['fidx'], 'EIDX': kayit['eidx'], 'BAS': bas, 'LEN': uzunluk}
    raw = live_sources.cdp_evaluate_js(ws, js, timeout=60)
    if not raw:
        return None
    d = json.loads(raw)
    if d.get('hata'):
        return d
    return d


def main():
    mod = (sys.argv[1] if len(sys.argv) > 1 else 'status').lower()
    tabs = _tabs()
    if not tabs:
        print('0.2.20 webswing sekmesi yok (giris yapilmamis olabilir).')
        return 2
    if mod == 'install':
        for t in tabs:
            res = live_sources.cdp_evaluate_js(t.get('webSocketDebuggerUrl'), INSTALL_JS, timeout=20)
            print('SEKME:', (t.get('title') or '')[:60], '->', res)
        return 0
    if mod in ('birlestir', 'merge'):
        for t in tabs:
            res = live_sources.cdp_evaluate_js(t.get('webSocketDebuggerUrl'), MERGE_JS, timeout=20)
            print('SEKME:', (t.get('title') or '')[:60], '->', res)
        return 0
    if mod == 'clear':
        for t in tabs:
            res = live_sources.cdp_evaluate_js(t.get('webSocketDebuggerUrl'), CLEAR_JS, timeout=20)
            print('SEKME:', (t.get('title') or '')[:60], '->', res)
        return 0
    kuresel = _liste(tabs)
    if mod == 'status':
        print('tam-yanit kaydi: %d' % len(kuresel))
        for i, k in enumerate(kuresel):
            u = (k.get('u') or '')
            kisa = u.split('?')[-1][:70] if '?' in u else u[-70:]
            print('[%2d] s=%-4s n=%-9d %s' % (i, k.get('s'), k.get('n') or 0, kisa))
            print('      cerceve: %s' % (k.get('f') or '')[-90:])
        return 0
    if mod == 'pull':
        if len(sys.argv) < 4:
            print('kullanim: python _probe_rtn_full.py pull <index> <cikti>')
            return 2
        i = int(sys.argv[2])
        cikti = sys.argv[3]
        if i < 0 or i >= len(kuresel):
            print('gecersiz index: %d (0..%d)' % (i, len(kuresel) - 1))
            return 2
        kayit = kuresel[i]
        print('cekiliyor: [%d] %s' % (i, (kayit.get('u') or '')[:100]))
        parcalar = []
        bas = 0
        toplam = kayit.get('n') or 0
        while bas < toplam:
            d = _cek(kayit, bas, DILIM)
            if d is None:
                print('  dilim %d -> yanit yok' % bas)
                return 3
            if d.get('hata'):
                print('  HATA:', d['hata'])
                return 3
            dilim = d.get('dilim') or ''
            adim = len(dilim)
            if dilim and 0xD800 <= ord(dilim[-1]) <= 0xDBFF:
                dilim = dilim[:-1]
                adim -= 1
            parcalar.append(dilim)
            print('  %d..%d' % (bas, bas + len(dilim)))
            if adim <= 0:
                print('  ilerleme yok, durduruldu')
                return 3
            bas += adim
            time.sleep(0.05)
        icerik = ''.join(parcalar)
        with open(cikti, 'w', encoding='utf-8') as f:
            f.write(icerik)
        print('kaydedildi: %s (%d bayt)' % (cikti, len(icerik)))
        return 0
    print('bilinmeyen mod:', mod)
    return 2


if __name__ == '__main__':
    sys.exit(main())
