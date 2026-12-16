# -*- coding: utf-8 -*-
"""🎨 Görünüm: tema / vurgu / yoğunluk / performans — yapı + renk motoru (ağsız).

Renk motoru (src/theme.js) Node varsa doğrudan çalıştırılır: Gündüz temasında koyu tasarımın
pastel yazıları beyaz zeminde ≥ 4,5 kontrasta inmeli; koyu temalar yazıya dokunmamalı.
Node yoksa bu kısım atlanır (yapı kontrolleri yine koşar).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


def read(*p):
    return open(os.path.join(BASE, *p), encoding='utf-8').read()


html, css, js, tjs = read('index.html'), read('src', 'style.css'), read('src', 'app.js'), read('src', 'theme.js')

# --- yapı ---
head = html[:html.index('</head>')]
check('theme.js <head> içinde, app.js\'ten önce (renk yanıp sönmez)',
      '<script src="src/theme.js"></script>' in head and html.index('src/theme.js') < html.index('src/app.js'))
for t in ('gece', 'akdeniz', 'grafit', 'oled', 'gunduz'):
    check('tema kartı: ' + t, ('data-pick-theme="%s"' % t) in html and ("themeSet('%s')" % t) in html)
for a in ('mavi', 'turkuaz', 'mor', 'yesil', 'turuncu', 'pembe'):
    check('vurgu: ' + a, ('data-pick-accent="%s"' % a) in html and (a == 'mavi' or ('html[data-accent="%s"]' % a) in css))
for d in ('genis', 'normal', 'siki'):
    check('yoğunluk: ' + d, ('data-pick-density="%s"' % d) in html)
check('performans modu düğmesi + CSS', 'id="theme-perf"' in html and 'html[data-perf="1"]' in css and 'backdrop-filter: none !important' in css)
check('tercihler user* anahtarlarında (diske yedeklenir)',
      all(k in tjs for k in ("'userUiTheme'", "'userUiAccent'", "'userUiDensity'", "'userUiPerf'")))
check('app.js kancaları (ayarlar açılışı + diskten geri yükleme)',
      "if (typeof themeRenderSettingsUI === 'function') themeRenderSettingsUI();" in js and
      "if (typeof themeApplyFromStorage === 'function') themeApplyFromStorage();" in js)
check('zemin parıltısı + başlık gradyanı değişkenli',
      'radial-gradient(circle at top right, var(--bg-glow-a)' in css and 'background: var(--title-grad);' in css)
check('varsayılan tema: motor kapalı', "gece:    { id: 'gece', kind: null }" in tjs)
check('motor: satır içi stiller gözlenir + eski hâle döner',
      "attributeFilter: ['style']" in tjs and 'function restoreAll(' in tjs and 'el.__thOrig' in tjs)

# --- açılış: yerel yazı tipi + ilk karede tema (pywebview gizli modu) ---
check('Google Fonts yok, Inter yerelden', 'fonts.googleapis' not in html and './vendor/inter/inter.css' in html and
      all(os.path.isfile(os.path.join(BASE, 'vendor', 'inter', f)) for f in
          ('inter.css', 'inter-latin-wght-normal.woff2', 'inter-latin-ext-wght-normal.woff2', 'LICENSE.txt')))
icss = read('vendor', 'inter', 'inter.css')
check('Türkçe harfler kapsanıyor (ı latin, ğ ş İ latin-ext)', 'U+0131' in icss and 'U+0100-02BA' in icss)
check("ui_prefs.js theme.js'ten önce yüklenir", html.index('src="ui_prefs.js"') < html.index('src="src/theme.js"'))
check('theme.js localStorage boşsa __UI_PREFS okur', 'window.__UI_PREFS[k]' in tjs)

sys.path.insert(0, BASE)
os.chdir(BASE)
import app as _app
tmpd = tempfile.mkdtemp()
_api = _app.Api.__new__(_app.Api)
_api._html_dir = tmpd
check('ui_prefs.js yalnız userUi* anahtarlarını yazar + </script> kaçışı',
      _api._write_ui_prefs_js({'userUiTheme': 'gunduz', 'userTableFontScale': '1.1', 'userUiX': '</script>', 'omc_a': 'b'}))
txt = open(os.path.join(tmpd, 'ui_prefs.js'), encoding='utf-8').read()
check('ui_prefs.js içeriği', '"userUiTheme": "gunduz"' in txt and 'userTableFontScale' not in txt and 'omc_a' not in txt
      and '</script>' not in txt and txt.strip().endswith(';'), txt[:160])
m1 = os.path.getmtime(os.path.join(tmpd, 'ui_prefs.js'))
_api._write_ui_prefs_js({'userUiTheme': 'gunduz', 'userUiX': '</script>'})
check('değişmeyen tercih diske yeniden yazılmaz', os.path.getmtime(os.path.join(tmpd, 'ui_prefs.js')) == m1)
_api._get_user_settings_file = lambda: os.path.join(tmpd, 'user_settings.json')
_api.set_user_settings('{"userUiTheme": "oled", "userTableFontScale": "1"}')
check("ayar kaydı ui_prefs.js'i günceller", '"userUiTheme": "oled"' in open(os.path.join(tmpd, 'ui_prefs.js'), encoding='utf-8').read())
_api2 = _app.Api.__new__(_app.Api)
check('html klasörü bilinmiyorsa sessizce atlar', _api2._write_ui_prefs_js({'userUiTheme': 'oled'}) is False)
appsrc = read('app.py')
check('app.py açılışta ui_prefs.js yazar (pencereden önce)',
      'api._write_ui_prefs_js()' in appsrc and appsrc.index('api._write_ui_prefs_js()') < appsrc.index('webview.create_window('))
check('ui_prefs.js src/ dışında (kod tazeliği izlemesine girmez)', not os.path.exists(os.path.join(BASE, 'src', 'ui_prefs.js')))

# --- renk motoru (Node) ---
node = shutil.which('node')
if not node:
    print('ATLA :: Node yok — renk motoru kontrolleri atlandı')
else:
    sim = r"""
const fs = require('fs');
global.localStorage = { getItem: () => null, setItem: () => {} };
global.document = { documentElement: { setAttribute(){}, removeAttribute(){} }, addEventListener(){}, querySelectorAll: () => [], getElementById: () => null, body: null };
global.window = global; global.performance = { now: () => 0 };
eval(fs.readFileSync(process.argv[2], 'utf8'));
const T = window.__themeInternals, L = T.THEMES.gunduz;
const lum = c => { const n = c.match(/[\d.]+/g).map(Number); const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126*f(n[0]) + 0.7152*f(n[1]) + 0.0722*f(n[2]); };
const k = c => 1.05 / (lum(c) + 0.05);
const out = {};
for (const c of ['#fbbf24','#7dd3fc','#6ee7b7','#fca5a5','#c4b5fd','#67e8f9','#5eead4','#fdba74','#f87171','#34d399','#38bdf8','#e2e8f0','#f8fafc'])
  out[c] = k(T.mapColor(c, 'text', L, false));
out.btnWhite = T.mapColor('#ffffff', 'text', L, true);
out.whiteLine = T.mapColor('rgba(255, 255, 255, 0.08)', 'border', L, false);
out.darkPanel = lum(T.mapColor('rgba(15, 23, 42, 0.95)', 'bg', L, false));
out.tint = T.mapColor('rgba(239, 68, 68, 0.15)', 'bg', L, false);
out.oledSurf = lum(T.mapColor('#0f172a', 'bg', T.THEMES.oled, false));
out.oledText = T.mapColor('#fbbf24', 'text', T.THEMES.oled, false);
out.akdenizGray = T.mapColor('rgb(30, 30, 36)', 'bg', T.THEMES.akdeniz, false);
out.scope = T.scopeSelector('.a, .b:is(.c,.d)');
console.log(JSON.stringify(out));
"""
    d = tempfile.mkdtemp()
    sp = os.path.join(d, 'sim.js')
    open(sp, 'w', encoding='utf-8').write(sim)
    r = subprocess.run([node, sp, os.path.join(BASE, 'src', 'theme.js')], capture_output=True, text=True, encoding='utf-8')
    try:
        o = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        o = None
    check('Node motoru çalıştı', o is not None, (r.stderr or '')[:200])
    if o:
        low = {c: round(v, 2) for c, v in o.items() if c.startswith('#') and v < 4.5}
        check('gündüz: pastel yazıların hepsi beyazda ≥ 4,5 kontrast', not low, str(low))
        check('gündüz: renkli düğmede beyaz yazı korunur', o['btnWhite'] == '#ffffff')
        check('gündüz: beyaz saydam çizgi → koyu saydam', o['whiteLine'].startswith('rgba(15, 23, 42,'), o['whiteLine'])
        check('gündüz: koyu panel → açık panel', o['darkPanel'] > 0.75)
        check('gündüz: renkli saydam rozet zemini korunur', o['tint'] == 'rgba(239, 68, 68, 0.15)')
        check('OLED: yüzey siyaha yakın, yazı dokunulmaz', o['oledSurf'] < 0.004 and o['oledText'] == '#fbbf24')
        n = [int(x) for x in o['akdenizGray'].replace('rgb(', '').replace(')', '').split(',')[:3]]
        check('Akdeniz: nötr gri yüzey bile turkuaz tonlanır', n[2] > n[0] + 15 and n[1] > n[0] + 8, o['akdenizGray'])
        check('kapsam seçici virgüllü listeyi doğru böler',
              o['scope'] == 'html[data-th-on="1"] .a, html[data-th-on="1"] .b:is(.c,.d)')

print('\n%d/%d geçti' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
