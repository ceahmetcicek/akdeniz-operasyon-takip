# -*- coding: utf-8 -*-
"""Sayfaya enjekte edilen JavaScript parçaları (MML, Main Topology, köprü sınaması)."""


# ===== MML COMMAND istemcisi =====
# Chrome'da açık olan MML Command sayfasına küçük bir "kanca" (hook) enjekte edilir; sayfanın
# kendi isteklerinden `roarand` jetonu ve NE ağacının sunucu tarafı oturum kimliği `treeId`
# toplanır. Ardından MML REST API'si doğrudan çağrılarak saha (NE) bulunur ve komut çalıştırılır.
# Böylece kullanıcı tarayıcıda arama yapıp Run'a basmak zorunda kalmaz.
MML_CLIENT_JS = r"""
(async function(){
  var OP = __OP__;
  var KEYWORD = __KEYWORD__;
  var ITEMS = __ITEMS__;
  var CMD = __CMD__;
  var CMDNAME = __CMDNAME__;
  var NE = __NE__;
  var ROARAND_FALLBACK = __ROARAND__;
  var VER = __VER__;
  var DRY = __DRY__;
  var NAMES = __NAMES__;
  var API = '/rest/omc/mml/v1';
  function sleep(ms){ return new Promise(function(r){ setTimeout(r, ms); }); }
  function findMml(){
    var found = null;
    function walk(win, d){
      if (!win || d > 4 || found) return;
      try { if (win.document && win.document.querySelector('.mml-main-neTreeContainer, .mmlNeTreeContainer, .rpt-toolbar-refresh')) { found = win; return; } } catch(e){}
      try { Array.prototype.forEach.call(win.document.querySelectorAll('iframe,frame'),
            function(f){ try { if (f.contentWindow) walk(f.contentWindow, d+1); } catch(e){} }); } catch(e){}
    }
    walk(window, 0);
    return found;
  }
  var w = findMml();
  if (!w) return JSON.stringify({ ok: false, error: "MML Command sayfasi bulunamadi. Chrome'da https://192.0.2.10:31943/ossfacewebsite/index.html#Access/Access_MML_Command sekmesi acik ve yuklenmis olmali.", chrome_unavailable: true });
  // ---- kanca: sayfanın kendi isteklerinden roarand + treeId topla ----
  try {
    if (w.__omcMmlHook !== VER) {
      w.__omcMmlHook = VER;
      var of = w.fetch;
      w.fetch = function(input, init){
        var url = (typeof input === 'string') ? input : ((input && input.url) || '');
        try { var m = ('' + url).match(/pagetree\/ne\/operation\/([0-9a-f\-]{36})/i); if (m) w.__omcMmlTreeId = { id: m[1], at: Date.now() }; } catch(e){}
        try {
          var h = init && init.headers, ro = null;
          if (h) {
            if (typeof h.forEach === 'function' && !Array.isArray(h)) { h.forEach(function(v,k){ if ((''+k).toLowerCase() === 'roarand') ro = v; }); }
            else if (Array.isArray(h)) { h.forEach(function(p){ if ((''+p[0]).toLowerCase() === 'roarand') ro = p[1]; }); }
            else { Object.keys(h).forEach(function(k){ if ((''+k).toLowerCase() === 'roarand') ro = h[k]; }); }
          }
          if (ro) w.__omcMmlRoarand = ro;
        } catch(e){}
        return of.apply(this, arguments);
      };
      var XO = w.XMLHttpRequest;
      if (XO && XO.prototype) {
        var opn = XO.prototype.open, sh = XO.prototype.setRequestHeader;
        XO.prototype.open = function(m, u){ try { var m2 = ('' + u).match(/pagetree\/ne\/operation\/([0-9a-f\-]{36})/i); if (m2) w.__omcMmlTreeId = { id: m2[1], at: Date.now() }; } catch(e){} return opn.apply(this, arguments); };
        XO.prototype.setRequestHeader = function(k, v){ try { if ((''+k).toLowerCase() === 'roarand') w.__omcMmlRoarand = v; } catch(e){} return sh.apply(this, arguments); };
      }
    }
  } catch(e){}
  // ---- treeId (gerekiyorsa ağacı yenileyerek al) ----
  // NE ağacı oturum kimliği (treeId) GEREKEN her işlemde (search/resolve/commands/run),
  // kanca onu henüz yakalayamadıysa sayfanın kendi "Yenile" düğmesine basıp ağacın
  // hazırlanmasını bekleriz. Aksi hâlde 'resolve' adımı (toplu DSP UPEU giriş gerilimi)
  // treeId olmadan düşüp "treeId alinamadi (NE agaci yenilenemedi)." veriyordu.
  var _NEEDS_TREE = (OP === 'search' || OP === 'resolve' || OP === 'commands' || OP === 'run');
  var needRefresh = __REFRESH__ || (_NEEDS_TREE && !w.__omcMmlTreeId);
  if (needRefresh) {
    try { w.__omcMmlTreeId = null; } catch(e){}
    try {
      var btn = w.document.querySelector('.rpt-toolbar-refresh') || w.document.querySelector('[class*="refresh"]');
      if (btn) btn.click();
    } catch(e){}
    var waited = 0;
    while (!w.__omcMmlTreeId && waited < 15000) { await sleep(300); waited += 300; }
  }
  var treeId = (w.__omcMmlTreeId || {}).id || null;
  // roarand oturuma özel bir jetondur; sayfa onu sessionStorage'da tutar. Öncelik
  // kancanın yakaladığı gerçek istek başlığındadır, yoksa depodan okunur.
  function findRoarand(){
    try { if (w.__omcMmlRoarand) return w.__omcMmlRoarand; } catch(e){}
    try {
      var ss = w.sessionStorage;
      for (var i = 0; i < ss.length; i++) { var kk = ss.key(i) || '', vv = ss.getItem(kk) || ''; if (/rand/i.test(kk) && /^[0-9a-f]{32,72}$/i.test(vv)) return vv; }
      for (var j = 0; j < ss.length; j++) { var v2 = ss.getItem(ss.key(j)) || ''; if (/^[0-9a-f]{48}$/i.test(v2)) return v2; }
    } catch(e){}
    return ROARAND_FALLBACK;
  }
  var roarand = findRoarand();
  var HDR = { 'Content-Type': 'application/json', 'Accept': 'application/json, text/plain, */*',
              'X-Requested-With': 'XMLHttpRequest', 'roarand': roarand };
  async function call(method, path, body){
    var opt = { method: method, headers: HDR, credentials: 'include' };
    if (body !== undefined && body !== null) opt.body = JSON.stringify(body);
    try {
      var r = await fetch(path, opt);
      var txt = await r.text();
      var j = null; try { j = JSON.parse(txt); } catch(e){}
      return { status: r.status, j: j, raw: (j ? null : txt.slice(0, 240)) };
    } catch(e) { return { status: 0, err: '' + e }; }
  }
  var out = { ok: true, roarand: roarand ? roarand.slice(0, 12) + '\u2026' : null, treeId: treeId };
  // ===== DURUM =====
  if (OP === 'status') {
    out.hooked = (w.__omcMmlHook === VER);
    out.treeAgeMs = w.__omcMmlTreeId ? (Date.now() - w.__omcMmlTreeId.at) : null;
    return JSON.stringify(out);
  }
  // ===== KOMUT KATALOĞU =====
  if (OP === 'commands') {
    var cats = await call('GET', API + '/commands/tree-nodes/' + NE, null);
    var list = [];
    (function walkNodes(ns){
      (ns || []).forEach(function(n){
        if (n && n.name) list.push({ name: n.name, dsp: n.dspName || '' });
        if (n && n.childLst) walkNodes(n.childLst);
      });
    })(cats.j || []);
    out.status = cats.status; out.commands = list;
    return JSON.stringify(out).slice(0, 90000);
  }
  // ===== SAHA ADLARINI NE KİMLİĞİNE ÇÖZ (toplu) =====
  if (OP === 'resolve') {
    if (!treeId) { out.ok = false; out.error = 'treeId alinamadi (NE agaci yenilenemedi).'; return JSON.stringify(out); }
    var base0 = API + '/pagetree/ne/operation/' + treeId;
    var want = (NAMES || []).map(function(n){ return (n || '').trim(); }).filter(function(n){ return n.length > 0; });
    var resolved = [];
    for (var wi = 0; wi < want.length; wi++) {
      var nm = want[wi];
      var kf = await call('POST', base0, { name: 'filter', values: { filterAction: 'set', filterName: 'KeywordFilter', filterValue: nm, displayName: nm, visible: true } });
      if (kf.status === 404 || kf.status === 401) { out.ok = false; out.error = 'treeId bayat (HTTP ' + kf.status + ').'; out.stale = true; return JSON.stringify(out); }
      if (kf.status !== 200) { out.ok = false; out.error = 'Arama basarisiz (HTTP ' + kf.status + ').'; return JSON.stringify(out); }
      var nodes0 = (kf.j && kf.j.nodes) || [];
      var found0 = [], seen0 = {};
      nodes0.forEach(function(n){ seen0[n.id] = 1; if (/^NE=[0-9]+$/.test(n.id)) found0.push(n); });
      var frontier0 = nodes0.filter(function(n){ return !n.leaf && !/^NE=[0-9]+$/.test(n.id); });
      var guard0 = 0;
      while (frontier0.length && found0.length < 40 && guard0++ < 14) {
        var ex0 = await call('POST', base0, { name: 'expand', nodeIds: frontier0.slice(0, 20).map(function(n){ return n.id; }) });
        var next0 = [];
        ((ex0.j && ex0.j.nodes) || []).forEach(function(n){
          if (seen0[n.id]) return; seen0[n.id] = 1;
          if (/^NE=[0-9]+$/.test(n.id)) found0.push(n);
          else if (!n.leaf && !n.expanded) next0.push(n);
        });
        frontier0 = next0;
      }
      var up = nm.replace(/\s+/g, '').toUpperCase();
      var pick = null;
      for (var fi = 0; fi < found0.length; fi++) {
        if ((found0[fi].name || '').replace(/\s+/g, '').toUpperCase() === up) { pick = found0[fi]; break; }
      }
      if (!pick && found0.length === 1) pick = found0[0];
      resolved.push({ name: nm, ne: pick ? pick.id : null, neName: pick ? pick.name : null,
                      candidates: found0.slice(0, 6).map(function(n){ return { id: n.id, name: n.name }; }) });
      await call('POST', base0, { name: 'filter', values: { filterAction: 'delete', filterName: 'KeywordFilter' } });
    }
    out.resolved = resolved;
    return JSON.stringify(out).slice(0, 200000);
  }
  // ===== SAHA (NE) ARAMA =====
  if (OP === 'search') {
    if (!treeId) { out.ok = false; out.error = 'treeId alinamadi (NE agaci yenilenemedi). MML sekmesinde agac yuklendi mi?'; return JSON.stringify(out); }
    var base = API + '/pagetree/ne/operation/' + treeId;
    var f = await call('POST', base, { name: 'filter', values: { filterAction: 'set', filterName: 'KeywordFilter', filterValue: KEYWORD, displayName: KEYWORD, visible: true } });
    out.status = f.status;
    if (f.status === 404 || f.status === 401) { out.ok = false; out.error = 'treeId bayat (HTTP ' + f.status + ').'; out.stale = true; return JSON.stringify(out); }
    if (f.status !== 200) { out.ok = false; out.error = 'Arama basarisiz (HTTP ' + f.status + ').'; out.raw = f.raw; return JSON.stringify(out); }
    var nodes = (f.j && f.j.nodes) || [];
    out.allCount = f.j && f.j.allCount;
    var seen = {}, found = [];
    nodes.forEach(function(n){ seen[n.id] = 1; if (/^NE=[0-9]+$/.test(n.id)) found.push(n); });
    var frontier = nodes.filter(function(n){ return !n.leaf && !/^NE=[0-9]+$/.test(n.id); });
    var guard = 0;
    while (frontier.length && found.length < 60 && guard++ < 16) {
      var r2 = await call('POST', base, { name: 'expand', nodeIds: frontier.slice(0, 20).map(function(n){ return n.id; }) });
      var next = [];
      ((r2.j && r2.j.nodes) || []).forEach(function(n){
        if (seen[n.id]) return; seen[n.id] = 1;
        if (/^NE=[0-9]+$/.test(n.id)) found.push(n);
        else if (!n.leaf && !n.expanded) next.push(n);
      });
      frontier = next;
    }
    out.candidates = found.slice(0, 60).map(function(n){ return { id: n.id, name: n.name, label: (n.displayName || n.name) }; });
    out.steps = guard; out.seen = Object.keys(seen).length;
    await call('POST', base, { name: 'filter', values: { filterAction: 'delete', filterName: 'KeywordFilter' } });
    return JSON.stringify(out).slice(0, 24000);
  }
  // ===== KOMUT ÇALIŞTIR =====
  if (OP === 'run') {
    var items = ITEMS || [];
    if (!items.length) { out.ok = false; out.error = 'Saha listesi bos.'; return JSON.stringify(out); }
    // Her oge kendi komutunu tasiyabilir (it.cmd) — hucre bazli DEA/BLK icin; yoksa tek CMD.
    var cmdOf = function(it){ return (it && it.cmd) ? it.cmd : CMD; };
    var dns = items.map(function(it){ return it.ne; });
    var ts = Date.now();
    items.forEach(function(it, idx){ it.itemId = ts + '_' + (idx + 1); });
    // 1) parametre doğrulama (her NE icin)
    var verifiers = [];
    for (var i = 0; i < items.length; i++) {
      var v = await call('POST', API + '/commands/verifier/results', { dn: items[i].ne, cmds: [{ cmd: cmdOf(items[i]) }] });
      var cr = (v.j && v.j.checkResults && v.j.checkResults[0]) || {};
      verifiers.push({ status: v.status, errorMessage: (v.j && v.j.errorMessage) || null,
                       cmd: cr.cmd || null, params: (cr.dispParams || []).map(function(p){ return p.paraDisplayName || p.paraName; }) });
    }
    out.verifiers = verifiers;
    // 2) yetki
    var cmdNames = [];
    (function(){ var seen = {}; items.forEach(function(it){ var nm = cmdOf(it).split(':')[0].trim(); if (nm && !seen[nm]) { seen[nm] = 1; cmdNames.push(nm); } }); })();
    var right = await call('POST', API + '/common/ne-right', { cmdNames: (cmdNames.length ? cmdNames : [CMDNAME]), dns: dns });
    var rights = [];
    ((right.j && right.j.cmdNeRights) || []).forEach(function(cn){ (cn.neRights || []).forEach(function(r){ rights.push({ fdn: r.fdn, right: r.right }); }); });
    out.right = { status: right.status, rights: rights, errorMessage: right.j && right.j.errorMessage };
    // 3) yüksek risk bilgisi (itemId'ler ile)
    var hr = await call('POST', API + '/commands/high-risk-info', {
      itemIds: items.map(function(it){ return it.itemId; }), dns: dns, commands: items.map(function(it){ return cmdOf(it); }) });
    out.highRisk = { status: hr.status, needSecondaryAuth: hr.j && hr.j.needSecondaryAuth,
                     highRiskNeCount: hr.j && hr.j.highRiskNeCount, promptMessage: hr.j && hr.j.promptMessage };
    // 3.5) yalnız ön kontrol (kuru çalıştırma / onay öncesi gösterim)
    if (DRY) { out.dry = true; out.results = []; return JSON.stringify(out).slice(0, 60000); }
    // 4) görevleri gönder
    var t = await call('POST', API + '/common/tasks', { casSessionId: '', treeId: '',
      cmdItems: items.map(function(it){ return { command: cmdOf(it), fdns: [it.ne], itemId: it.itemId, neNames: [it.name], configGrpFdn: null }; }) });
    out.tasksStatus = t.status; out.errorCode = t.j && t.j.errorCode; out.errorMessage = t.j && t.j.errorMessage;
    out.needSecondaryAuth = t.j && t.j.needSecondaryAuth;
    if (t.j && t.j.serialId) out.serialId = t.j.serialId;
    if (t.j && t.j.execTime !== undefined) out.execTime = t.j.execTime;
    var results = [];
    ((t.j && t.j.CommandItemResults) || []).forEach(function(cr, idx){
      var rr = (cr.results || [])[0] || {};
      var src = items[idx] || {};
      results.push({ site: src.site || src.name || '', ne: src.ne, neName: rr.neName || src.name || '',
                     dn: rr.dn || src.ne, itemStatus: cr.status, result: rr.result || '',
                     report: rr.report || '', exceptionInfo: cr.exceptionInfo || null, command: cmdOf(src) });
      if (src.itemId) results[results.length - 1].itemId = src.itemId;
    });
    out.results = results;
    if (!results.length && t.raw) out.raw = t.raw;
    return JSON.stringify(out).slice(0, 400000);
  }
  out.ok = false; out.error = 'Bilinmeyen islem: ' + OP;
  return JSON.stringify(out);
})()
"""

# ===== MAIN TOPOLOGY (saha arama + canlı alarm + hücre listesi) =====
# Kullanıcının Chrome'unda açık olan 'Main Topology' sekmesi (#Access/Access_MainTopoTitle)
# kullanılır. Sayfanın gerçek uygulaması aynı kökendeki eviewwebsite iframe'inde çalışır;
# içine doğrudan erişilir (CDP ile top frame'den). İstekler sayfanın kendi oturumuyla
# (credentials: include) ve sessionStorage'daki u2020Showedrand jetonuyla gönderilir —
# sayfa HİÇ kaydırılmaz/değiştirilmez, kullanıcının görünümü bozulmaz.
#
# Ölçüm (11.10.2026, A3788): arama 624 ms · children 844 ms · 1102+1103 156 ms ·
# cellInfo 524 ms (toplam ~2,1 s). Ayrıntılar: reports/main-topology-page-notes.md
TOPO_CLIENT_JS = r"""(async function () {
  var OP = __OP__;
  var out = { ok: false };
  function _j(o) { return JSON.stringify(o); }
  var f = document.getElementById('Access_MainTopoTitle');
  if (!f || !f.contentDocument) { out.error = 'Main Topology iframe bulunamadi (Access_MainTopoTitle).'; return _j(out); }
  var d = f.contentDocument, w = d.defaultView;
  var tok = null;
  try { tok = w.sessionStorage.getItem('u2020Showedrand'); } catch (e) {}
  if (!tok) { out.error = 'Oturum jetonu (roarand) okunamadi — OSSFace oturumu dusmus olabilir; Chrome\'da Main Topology sayfasinda oturumu acin.'; return _j(out); }
  var H = { 'roarand': tok, 'X-Requested-With': 'XMLHttpRequest',
            'Content-Type': 'application/json; charset=UTF-8',
            'Accept': 'application/json, text/javascript, */*; q=0.01' };
  var SEV = { 1: 'Critical', 2: 'Major', 3: 'Minor', 4: 'Warning' };

  async function post(path, body) {
    var r = await w.fetch(path, { method: 'POST', headers: H, credentials: 'include', body: JSON.stringify(body) });
    var t = await r.text();
    try { return JSON.parse(t); } catch (e) { return { _raw: String(t).slice(0, 300), _status: r.status }; }
  }
  async function get(path) {
    var r = await w.fetch(path, { headers: H, credentials: 'include' });
    var t = await r.text();
    try { return JSON.parse(t); } catch (e) { return { _raw: String(t).slice(0, 300), _status: r.status }; }
  }
  function parseRD(resp) {
    try { var rd = (resp.contents || {}).resultData; return typeof rd === 'string' ? JSON.parse(rd) : (rd || null); } catch (e) { return null; }
  }
  async function childrenOf(objId) {
    var c = await post('/rest/topowebsite/v1/commands?cmd=query.children.ne.info',
                       { cmd: 'query.children.ne.info', parameters: { objIds: [String(objId)] } });
    return parseRD(c) || [];
  }
  // Seçilen nesne bir ALT nesne ise (nativeId 'NE=…,XXX=…' ya da adında '@') asıl SAHAYI (NE)
  // hedefle: adın '@' sonrası parçası ile aranır, '@' içermeyen ilk sonuç NE'dir.
  async function retargetNe(objId, kids, name) {
    var self0 = null;
    kids.forEach(function (k) { if (String(k.objId) === String(objId)) self0 = k; });
    var isChild = (self0 && String(self0.nativeId || '').indexOf(',') !== -1) ||
                  (String(name || '').indexOf('@') !== -1);
    if (!isChild) return objId;
    var base = String(name || '').split('@').pop().trim();
    if (!base || base === String(name || '')) return objId;
    var s = await post('/rest/topowebsite/v1/commands?cmd=search.topo.ne.subnet.link', { cmd: 'search.topo.ne.subnet.link',
      parameters: { condition: base, limit: 0, offset: 0, topoId: '101', type: 'ne', exactMatch: false } });
    var rd = parseRD(s);
    var nes = (rd && rd.data && rd.data.ne) || [];
    for (var i = 0; i < nes.length; i++) {
      if (String(nes[i].name || '').indexOf('@') === -1) return nes[i].id;
    }
    return objId;
  }
  function alarmCondition(siteResId, rrus) {
    var src = { meDn: { value: [siteResId], operation: 'in' } };
    if (rrus.length) {
      src.nativeMoDn = { value: rrus.map(function (r) { return r.nativeId; }),
                         meDnValue: rrus.map(function (r) { return r.resId; }), operation: 'inc' };
    }
    return _j({ specialAlarmStatus: { value: ['0'], operation: 'in' },
                alarmStatus: [13, 11, 12, 10],
                alarmLevel: ['CRITICAL', 'MAJOR', 'MINOR', 'WARNING'],
                alarmSource: src,
                orders: [{ field: 'ColClearedTime', order: 1 }] });
  }
  async function loadAlarms(siteResId, rrus) {
    var q = await post('/rest/fmwebsite/v1/commands?_cmd=1102', { cmd: 1102, parameters: {
      modelID: null, bspSessionId: '', showStatistic: false,
      additionalCondition: '{"alarmGroupId":{"operation":"in","value":[]},"soundInfoCond":[]}',
      timeMode: 3, urlCondition: null, expression: '', autoRefresh: true, isScrollLock: false,
      condition: alarmCondition(siteResId, rrus) } });
    if (!q.parameters || !q.parameters.jobId) {
      return { alarms: [], total: 0, error: q.errorMsg || q._raw || 'Alarm sorgusu baslatilamadi.' };
    }
    var r3 = await post('/rest/fmwebsite/v1/commands?_cmd=1103', { cmd: 1103, parameters: {
      modelID: q.parameters.modelID, jobId: q.parameters.jobId, bspSessionId: '', from: 1, to: 500 } });
    var data = ((r3.parameters || {}).data) || [];
    var rows = data.slice(0, 300).map(function (a) {
      return { name: a.alarmName || '', severity: a.severity, severityLabel: SEV[a.severity] || ('Sev ' + a.severity),
               cleared: !!a.cleared, clearUtc: a.clearUtc || null, clearUser: a.clearUser || null,
               acked: !!a.acked, ackUtc: a.ackUtc || null, ackUser: a.ackUser || null,
               firstOccurUtc: a.firstOccurUtc || null, latestOccurUtc: a.latestOccurUtc || null,
               moi: a.moi || '', nativeMoDn: a.nativeMoDn || '', meName: a.meName || '',
               count: a.count || 1, csn: a.csn, eventType: a.eventType || '', alarmId: a.alarmId || '' };
    });
    return { alarms: rows, total: ((r3.parameters || {}).total || rows.length) };
  }
  async function loadCells(neNumber) {
    if (!neNumber) return { cells: [] };
    var ci = await get('/rest/omc/ne-mgr/v1/nes/NE=' + neNumber + '/cellInfo');
    var rows = (ci.cellRowInfos || []).map(function (c) {
      var row = c.row || [];
      return { baseStation: row[0] || '', rat: row[1] || '', cellId: row[2] || '', name: row[3] || '',
               adminStatus: row[4] || '', activationStatus: row[5] || '', operatingStatus: row[6] || '',
               availabilityStatus: row[7] || '', information: row[8] || '',
               cellFdn: c.cellFdn || '', cellDn: c.cellDn || '', objectId: c.objectId,
               functions: c.cellFunctions || {} };
    });
    return { cells: rows, cellsTitle: ci.title || [], refreshFreq: ci.refreshFreq || null };
  }

  if (OP === 'status') {
    var si = d.getElementById('topo-main-search-input');
    out.ok = true;
    out.url = String(d.location.href || '').slice(0, 220);
    out.hasSearchBox = !!si;
    out.roarand = String(tok).slice(0, 10) + '…';
    try { var mi = JSON.parse(w.sessionStorage.getItem('MAE_userInfo') || '{}'); out.user = mi.name || null; out.userId = mi.id || null; } catch (e) {}
    var rp = d.getElementById('topo-right-panel-id');
    out.selected = rp ? (rp.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120) : null;
    return _j(out);
  }

  if (OP === 'children') {
    var obj0 = __OBJ_ID__;
    var kids0 = await childrenOf(obj0);
    out.ok = true;
    out.children = kids0;
    return _j(out);
  }

  if (OP === 'search') {
    var kw = __KEYWORD__;
    var s = await post('/rest/topowebsite/v1/commands?cmd=search.topo.ne.subnet.link', { cmd: 'search.topo.ne.subnet.link',
      parameters: { condition: kw, limit: 0, offset: 0, topoId: '101', type: 'ne', exactMatch: false } });
    var rd = parseRD(s);
    if (!rd) { out.error = 'Arama yaniti okunamadi.'; out.raw = _j(s).slice(0, 200); return _j(out); }
    var nes = (rd.data || {}).ne || [];
    out.ok = true;
    out.amount = ((rd.data || {}).amount || {}).ne || nes.length;
    out.results = nes.slice(0, 80).map(function (x) {
      return { id: x.id, name: x.name || '', type: x.type || '', ipAddr: x.ipAddr || '', isFiltered: !!x.isFiltered };
    });
    return _j(out);
  }

  if (OP === 'site' || OP === 'alarms') {
    var objId = __OBJ_ID__;
    var siteName = __NAME__;
    var kids = __CHILDREN_JSON__;
    if (!kids || !kids.length) kids = await childrenOf(objId);
    var neId = await retargetNe(objId, kids, siteName);
    if (String(neId) !== String(objId)) { objId = neId; siteName = ''; kids = await childrenOf(objId); }
    if (!kids || !kids.length) { out.error = 'Saha topolojide bulunamadi (objId=' + objId + ')'; return _j(out); }
    out.kids = kids;
    var self = null, rrus = [];
    kids.forEach(function (k) { if (String(k.objId) === String(objId)) self = k; else rrus.push(k); });
    if (!self) { for (var i = kids.length - 1; i >= 0; i--) { if (!/RRU=/.test(kids[i].nativeId || '')) { self = kids[i]; break; } } }
    if (!self) self = { objId: objId, nativeId: '', resId: '' };
    var m = /NE=(\d+)/.exec(self.nativeId || '');
    out.ok = true;
    out.site = { objId: objId, nativeNe: self.nativeId || '', resId: self.resId || '', neNumber: m ? m[1] : '',
                 rruCount: rrus.length, name: siteName };
    out.children = rrus.map(function (r) { return { objId: r.objId, nativeId: r.nativeId, resId: r.resId }; });
    if (!self.resId) { out.error = 'Saha kimligi (resId) alinamadi.'; return _j(out); }
    var al = await loadAlarms(self.resId, rrus);
    out.alarms = al.alarms || [];
    out.alarmTotal = al.total || 0;
    if (al.error) out.alarmError = al.error;
    if (OP === 'site') {
      var cl = await loadCells(m ? m[1] : '');
      out.cells = cl.cells || [];
      out.cellsTitle = cl.cellsTitle || [];
      out.refreshFreq = cl.refreshFreq || null;
    }
    return _j(out);
  }

  out.error = 'Bilinmeyen islem: ' + OP;
  return _j(out);
})()
"""

BRIDGE_PROBE_JS = (
    "JSON.stringify({pv: typeof window.pywebview,"
    " api: !!(window.pywebview && window.pywebview.api),"
    " n: (window.pywebview && window.pywebview.api) ? Object.keys(window.pywebview.api).length : -1,"
    " fef: !!(window.pywebview && window.pywebview.api && window.pywebview.api.find_excel_files)})"
)
