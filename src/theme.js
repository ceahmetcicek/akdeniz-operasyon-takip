// ===== 🎨 GÖRÜNÜM: tema · vurgu rengi · yoğunluk · performans modu =====
// <head> içinde app.js'ten ÖNCE yüklenir: tercihler ilk boyamadan önce <html> özniteliklerine
// yazılır (açılışta renk "yanıp sönmez"). Tercihler `user*` anahtarlarında → user_settings.json.
//
// Neden bir "renk motoru"? Arayüzdeki renklerin çoğu koyu zemin için sabit yazılmış (~1.500 renk:
// style.css + index.html + app.js'in ürettiği HTML). Koyu temalar yalnız zemin/kart yüzeylerini
// yeniden tonlar; Gündüz teması ayrıca açık renkli yazıları koyulaştırır, beyaz saydam çizgileri
// siyaha çevirir. Kurallar (stylesheet) bir kez çevrilir; satır içi stiller eklendikçe çevrilir
// (MutationObserver). Varsayılan temada motor hiç çalışmaz (sıfır maliyet).
(function () {
  'use strict';

  var KEYS = { theme: 'userUiTheme', accent: 'userUiAccent', density: 'userUiDensity', perf: 'userUiPerf' };
  var DEFAULTS = { theme: 'gece', accent: 'mavi', density: 'normal', perf: false };

  // kind 'dark': yalnız koyu YÜZEYLER yeniden tonlanır (yazı/vurgu renkleri koyu zemin için zaten doğru).
  var THEMES = {
    gece:    { id: 'gece', kind: null },
    // Akdeniz: nötr griler de dahil tüm koyu yüzeyler en az belirli bir turkuaz doygunluğu alır.
    akdeniz: { id: 'akdeniz', kind: 'dark', hue: 196, sat: function (s) { return Math.max(0.4, Math.min(0.62, s * 1.2)); }, light: function (l) { return l * 1.04; } },
    grafit:  { id: 'grafit', kind: 'dark', hue: 215, sat: function () { return 0.07; }, light: function (l) { return l * 1.02; } },
    oled:    { id: 'oled', kind: 'dark', hue: null, sat: function (s) { return s * 0.3; }, light: function (l) { return l * 0.3; } },
    gunduz:  { id: 'gunduz', kind: 'light' }
  };
  var ACCENTS = ['mavi', 'turkuaz', 'mor', 'yesil', 'turuncu', 'pembe'];
  var DENSITIES = ['genis', 'normal', 'siki'];

  // ---------- tercihler ----------
  // localStorage önce; boşsa (pywebview gizli modu → her açılışta boş) Python'un açılışta
  // yazdığı ui_prefs.js (window.__UI_PREFS) — tema ilk karede doğru gelir.
  function getPref(k) {
    var v = null;
    try { v = localStorage.getItem(k); } catch (e) {}
    if (v === null && window.__UI_PREFS && typeof window.__UI_PREFS[k] === 'string') v = window.__UI_PREFS[k];
    return v;
  }

  function readPrefs() {
    var p = { theme: DEFAULTS.theme, accent: DEFAULTS.accent, density: DEFAULTS.density, perf: DEFAULTS.perf };
    var t = getPref(KEYS.theme); if (t && THEMES[t]) p.theme = t;
    var a = getPref(KEYS.accent); if (a && ACCENTS.indexOf(a) >= 0) p.accent = a;
    var d = getPref(KEYS.density); if (d && DENSITIES.indexOf(d) >= 0) p.density = d;
    p.perf = getPref(KEYS.perf) === '1';
    return p;
  }

  function save(key, val) {
    try { localStorage.setItem(key, String(val)); } catch (e) {}
  }

  function setAttrs(p) {
    var r = document.documentElement;
    r.setAttribute('data-theme', p.theme);
    r.setAttribute('data-accent', p.accent);
    r.setAttribute('data-density', p.density);
    if (p.perf) r.setAttribute('data-perf', '1'); else r.removeAttribute('data-perf');
    if (THEMES[p.theme] && THEMES[p.theme].kind) r.setAttribute('data-th-on', '1'); else r.removeAttribute('data-th-on');
  }

  // ---------- renk yardımcıları ----------
  var COLOR_RE = /rgba?\(\s*[\d.]+\s*,\s*[\d.]+\s*,\s*[\d.]+\s*(?:,\s*[\d.]+\s*)?\)|#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|\bwhite\b|\bblack\b/g;
  var HINT_RE = /rgb|#[0-9a-fA-F]{3}|\bwhite\b|\bblack\b/;

  function parseColor(m) {
    if (m === 'white') return [255, 255, 255, 1];
    if (m === 'black') return [0, 0, 0, 1];
    if (m.charAt(0) === '#') {
      var h = m.slice(1);
      if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
      var a = h.length === 8 ? parseInt(h.slice(6, 8), 16) / 255 : 1;
      return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), a];
    }
    var n = m.match(/[\d.]+/g).map(Number);
    return [n[0], n[1], n[2], n.length > 3 ? n[3] : 1];
  }

  function rgbToHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    var mx = Math.max(r, g, b), mn = Math.min(r, g, b), h = 0, s = 0, l = (mx + mn) / 2;
    if (mx !== mn) {
      var d = mx - mn;
      s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
      if (mx === r) h = (g - b) / d + (g < b ? 6 : 0);
      else if (mx === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h *= 60;
    }
    return [h, s, l];
  }

  function hslToRgb(h, s, l) {
    h = ((h % 360) + 360) % 360 / 360;
    if (s === 0) { var v = Math.round(l * 255); return [v, v, v]; }
    var q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
    function f(t) {
      if (t < 0) t += 1; if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    }
    return [Math.round(f(h + 1 / 3) * 255), Math.round(f(h) * 255), Math.round(f(h - 1 / 3) * 255)];
  }

  function fmt(rgb, a) {
    a = Math.round(Math.max(0, Math.min(1, a)) * 1000) / 1000;
    return a >= 1 ? 'rgb(' + rgb[0] + ', ' + rgb[1] + ', ' + rgb[2] + ')'
      : 'rgba(' + rgb[0] + ', ' + rgb[1] + ', ' + rgb[2] + ', ' + a + ')';
  }

  function clamp(x, lo, hi) { return Math.max(lo, Math.min(hi, x)); }

  function relLum(rgb) {
    function f(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
    return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]);
  }
  function contrastOnWhite(rgb) { return 1.05 / (relLum(rgb) + 0.05); }

  // Açık zeminde okunur koyu ton: hedef kontrasta ulaşana kadar koyulaştır (sarı/yeşil
  // tonlar aynı açıklıkta daha parlak algılandığı için sabit bir oran yetmiyor).
  function darkenFor(h, s, l0, target) {
    var l = l0, rgb = hslToRgb(h, s, l);
    while (contrastOnWhite(rgb) < target && l > 0.1) { l -= 0.02; rgb = hslToRgb(h, s, l); }
    return rgb;
  }

  var _memo = new Map();
  function mapColor(m, role, cfg, ownBg) {
    var key = cfg.id + '|' + role + '|' + (ownBg ? 1 : 0) + '|' + m;
    var hit = _memo.get(key);
    if (hit !== undefined) return hit;
    var out = mapColorRaw(m, role, cfg, ownBg);
    if (_memo.size > 4000) _memo.clear();
    _memo.set(key, out);
    return out;
  }

  // Tek bir rengi tema + rol (yazı / zemin / çizgi / gölge) için çevirir.
  function mapColorRaw(m, role, cfg, ownBg) {
    var c = parseColor(m), a = c[3];
    if (a === 0) return m;
    var hsl = rgbToHsl(c[0], c[1], c[2]), h = hsl[0], s = hsl[1], l = hsl[2];
    // Grilik için kroma (beyaza yakın renklerde HSL doygunluğu yanıltıcı biçimde yüksek çıkar)
    var chroma = (Math.max(c[0], c[1], c[2]) - Math.min(c[0], c[1], c[2])) / 255;

    if (cfg.kind === 'dark') {
      if (role === 'text' || role === 'shadow') return m;
      if (l < 0.34 && (s > 0.1 || l < 0.2)) {
        return fmt(hslToRgb(cfg.hue === null ? h : cfg.hue, clamp(cfg.sat(s), 0, 1), clamp(cfg.light(l), 0, 1)), a);
      }
      return m;
    }

    // ---- Gündüz (açık) ----
    if (role === 'text') {
      if (ownBg) return m;                       // ör. renkli düğme üstünde beyaz yazı
      if (l < 0.45) return m;                    // zaten koyu
      if (chroma < 0.18) {                       // gri hiyerarşisi korunur: parlak → çok koyu, soluk → orta
        return fmt(darkenFor(h, Math.min(s, 0.25), clamp(1.04 - l, 0.12, 0.56), 3.4), a);
      }
      return fmt(darkenFor(h, Math.min(1, s * 1.05), 0.42, 4.6), a);
    }
    if (role === 'shadow') {
      if (l < 0.25) return fmt([15, 23, 42], a * 0.35);
      return m;
    }
    // zemin / çizgi
    if (l > 0.88 && chroma < 0.2) {               // beyaz saydam katman / çizgi
      if (a >= 0.98) return m;
      return fmt([15, 23, 42], Math.min(0.9, a * (role === 'border' ? 1.6 : 1.1)));
    }
    if (l < 0.34) {                               // koyu yüzey
      if (a < 0.45) return fmt([15, 23, 42], a * 0.5);
      var nl = role === 'border' ? 0.8 : clamp(0.985 - l * 0.35, 0.9, 0.985);
      return fmt(hslToRgb(h, Math.min(s, 0.35) * 0.6, nl), a);
    }
    if (chroma < 0.2 && a >= 0.45) {              // opak orta gri (kaydırma çubuğu vb.)
      return fmt(hslToRgb(h, s, clamp(1.1 - l, 0.7, 0.92)), a);
    }
    return m;                                     // renkli saydam ton / renkli düğme: kalır
  }

  function roleOf(name) {
    if (!name || name.charAt(0) === '-' && name.charAt(1) === '-') return null;   // özel değişken
    if (name === 'color' || name === '-webkit-text-fill-color' || name === 'caret-color' ||
        name === 'text-decoration-color' || name === 'fill' || name === 'stroke') return 'text';
    if (name.indexOf('background') === 0) return 'bg';
    if (name === 'box-shadow' || name === 'text-shadow') return 'shadow';
    if (name.indexOf('border') === 0 || name.indexOf('outline') === 0 || name === 'column-rule-color') return 'border';
    return null;
  }

  // Renkli/koyu kendi zemini olan öğede yazı rengi değiştirilmez (düğme, rozet).
  function hasOwnBg(style) {
    var v = (style.getPropertyValue('background-color') || '') + ' ' + (style.getPropertyValue('background-image') || '') +
      ' ' + (style.getPropertyValue('background') || '');
    if (/var\(--(primary|danger|warning|success)/.test(v)) return true;
    var found = false;
    v.replace(COLOR_RE, function (m) {
      var c = parseColor(m);
      if (c[3] < 0.6) return m;
      var hsl = rgbToHsl(c[0], c[1], c[2]);
      if (hsl[1] >= 0.3 && hsl[2] <= 0.62) found = true;
      return m;
    });
    return found;
  }

  function remapValue(val, role, cfg, ownBg) {
    return val.replace(COLOR_RE, function (m) { return mapColor(m, role, cfg, ownBg); });
  }

  // ---------- 1) stil sayfası kuralları ----------
  var SKIP_SEL = /\[data-(theme|th-on|accent|density|perf)\b|^\s*:root\s*$/;

  function scopeSelector(sel) {
    var parts = [], depth = 0, cur = '';
    for (var i = 0; i < sel.length; i++) {
      var ch = sel.charAt(i);
      if (ch === '(') depth++;
      else if (ch === ')') depth--;
      if (ch === ',' && depth === 0) { parts.push(cur); cur = ''; } else cur += ch;
    }
    parts.push(cur);
    return parts.map(function (p) {
      p = p.trim();
      if (/^html\b/.test(p)) return p.replace(/^html/, 'html[data-th-on="1"]');
      return 'html[data-th-on="1"] ' + p;
    }).join(', ');
  }

  function remapRuleStyle(st, cfg) {
    var out = [], ownBg = hasOwnBg(st);
    for (var i = 0; i < st.length; i++) {
      var name = st[i], role = roleOf(name);
      if (!role) continue;
      var val = st.getPropertyValue(name);
      if (!val || !HINT_RE.test(val)) continue;
      var nv = remapValue(val, role, cfg, ownBg);
      if (nv !== val) out.push(name + ': ' + nv + (st.getPropertyPriority(name) ? ' !important' : ''));
    }
    return out.join('; ');
  }

  function walkRules(rules, cfg, out) {
    for (var i = 0; i < rules.length; i++) {
      var r = rules[i];
      if (r.type === 1) {                                  // CSSStyleRule
        if (!r.selectorText || SKIP_SEL.test(r.selectorText)) continue;
        var decl = remapRuleStyle(r.style, cfg);
        if (decl) out.push(scopeSelector(r.selectorText) + ' { ' + decl + ' }');
      } else if (r.type === 4 && r.cssRules) {             // @media
        var inner = [];
        walkRules(r.cssRules, cfg, inner);
        if (inner.length) out.push('@media ' + r.media.mediaText + ' { ' + inner.join('\n') + ' }');
      }
    }
  }

  function buildRuleOverrides(cfg) {
    var el = document.getElementById('th-overrides');
    if (!el) {
      el = document.createElement('style');
      el.id = 'th-overrides';
      document.head.appendChild(el);
    }
    if (!cfg || !cfg.kind) { el.textContent = ''; return 0; }
    var out = [];
    for (var i = 0; i < document.styleSheets.length; i++) {
      var sh = document.styleSheets[i];
      if (sh.ownerNode === el) continue;
      if (/\/vendor\/|fonts\.googleapis/.test(sh.href || '')) continue;
      var rules;
      try { rules = sh.cssRules; } catch (e) { continue; }   // başka kaynaklı sayfa
      walkRules(rules, cfg, out);
    }
    el.textContent = out.join('\n');
    return out.length;
  }

  // ---------- 2) satır içi stiller ----------
  var _cfg = null, _mo = null;

  function processEl(el) {
    var st = el.style;
    if (!st || !st.length) return;
    var cur = st.cssText;
    if (el.__thLast === cur) return;                       // kendi yazdığımız
    el.__thOrig = cur;                                     // uygulamanın (koyu tasarım) stili
    if (!HINT_RE.test(cur)) { el.__thLast = cur; return; }
    var ownBg = hasOwnBg(st), changed = false;
    for (var i = 0; i < st.length; i++) {
      var name = st[i], role = roleOf(name);
      if (!role) continue;
      var val = st.getPropertyValue(name);
      if (!val || !HINT_RE.test(val)) continue;
      var nv = remapValue(val, role, _cfg, ownBg);
      if (nv !== val) { st.setProperty(name, nv, st.getPropertyPriority(name)); changed = true; }
    }
    el.__thLast = st.cssText;
    if (changed && !el.hasAttribute('data-th')) el.setAttribute('data-th', '1');
  }

  function processTree(root) {
    if (!root || root.nodeType !== 1) return;
    if (root.hasAttribute('style')) processEl(root);
    var list = root.querySelectorAll('[style]');
    for (var i = 0; i < list.length; i++) processEl(list[i]);
  }

  function restoreAll() {
    var list = document.querySelectorAll('[data-th]');
    for (var i = 0; i < list.length; i++) {
      var el = list[i];
      if (el.__thOrig !== undefined) el.style.cssText = el.__thOrig;
      el.__thLast = undefined;
      el.__thOrig = undefined;
      el.removeAttribute('data-th');
    }
  }

  function startEngine(cfg) {
    stopEngine();
    if (!cfg || !cfg.kind || !document.body) return;
    _cfg = cfg;
    var t0 = performance.now();
    var n = buildRuleOverrides(cfg);
    processTree(document.body);
    _mo = new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) {
        var m = muts[i];
        if (m.type === 'attributes') { if (m.target.nodeType === 1) processEl(m.target); }
        else {
          for (var j = 0; j < m.addedNodes.length; j++) processTree(m.addedNodes[j]);
        }
      }
    });
    _mo.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['style'] });
    window.__themeStats = { rules: n, ms: Math.round(performance.now() - t0) };
  }

  function stopEngine() {
    if (_mo) { _mo.disconnect(); _mo = null; }
    if (_cfg) restoreAll();
    _cfg = null;
    buildRuleOverrides(null);
  }

  // ---------- genel ----------
  var _applied = '';

  function apply(p) {
    setAttrs(p);
    var cfg = THEMES[p.theme] || THEMES.gece;
    if (_applied !== p.theme) {
      _applied = p.theme;
      if (document.body) startEngine(cfg);
    }
    renderSettingsUI();
  }

  function renderSettingsUI() {
    var p = readPrefs();
    function mark(sel, attr, val) {
      var els = document.querySelectorAll(sel);
      for (var i = 0; i < els.length; i++) els[i].classList.toggle('active', els[i].getAttribute(attr) === val);
    }
    mark('[data-pick-theme]', 'data-pick-theme', p.theme);
    mark('[data-pick-accent]', 'data-pick-accent', p.accent);
    mark('[data-pick-density]', 'data-pick-density', p.density);
    var cb = document.getElementById('theme-perf');
    if (cb) cb.checked = !!p.perf;
  }

  window.themeSet = function (name) {
    if (!THEMES[name]) return;
    save(KEYS.theme, name);
    apply(readPrefs());
  };
  window.themeSetAccent = function (name) {
    if (ACCENTS.indexOf(name) < 0) return;
    save(KEYS.accent, name);
    apply(readPrefs());
  };
  window.themeSetDensity = function (name) {
    if (DENSITIES.indexOf(name) < 0) return;
    save(KEYS.density, name);
    apply(readPrefs());
  };
  window.themeSetPerf = function (on) {
    save(KEYS.perf, on ? '1' : '0');
    apply(readPrefs());
  };
  window.themeReset = function () {
    save(KEYS.theme, DEFAULTS.theme); save(KEYS.accent, DEFAULTS.accent);
    save(KEYS.density, DEFAULTS.density); save(KEYS.perf, '0');
    apply(readPrefs());
  };
  window.themeRenderSettingsUI = renderSettingsUI;
  // Diskteki ayarlar geri yüklendikten sonra (app.js reapplyUserSettings) çağrılır.
  window.themeApplyFromStorage = function () { apply(readPrefs()); };
  window.__themeInternals = { mapColor: mapColor, scopeSelector: scopeSelector, THEMES: THEMES };

  // İlk boyamadan önce öznitelikler; motor gövde hazır olunca.
  setAttrs(readPrefs());
  document.addEventListener('DOMContentLoaded', function () { apply(readPrefs()); });
})();
