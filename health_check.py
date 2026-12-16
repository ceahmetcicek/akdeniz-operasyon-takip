# -*- coding: utf-8 -*-
"""Tek komutla proje sağlık kontrolü — hepsi tek çıktıda.

Kontroller:
  1. Sözdizimi   : `node --check src/app.js` + tüm yerel `*.py` için `py_compile`
  2. Testler     : kök dizindeki `test_*.py` paketleri (çıkış kodu + özet satırı)
  3. Köprü       : arayüzün çağırdığı tüm `pywebview.api` yöntemleri `app.Api`'de var mı
  4. Çalışan kod : açık olan `pythonw app.py` süreci, diskteki en yeni runtime dosyasından
                   sonra mı başlamış (eski JS/kod bellekte kalmasın)
  5. Canlı kaynak: Chrome CDP portu (9222) · OSSFace sekmeleri · MML sayfası erişilebilir mi
                   — canlı kaynakların bağlı olup olmadığını TEK SATIRDA özetler

Kullanım:
    python health_check.py                  # tüm kontroller
    python health_check.py --quick          # test paketlerini ATLA (hızlı)
    python health_check.py --skip-network   # canlı ağ testini (test_sources) atla
    python health_check.py --only-bridge    # yalnız köprü taraması
    python health_check.py --only-live      # yalnız canlı kaynak (Chrome/OSSFace/MML) yoklaması
    python health_check.py --skip-live      # canlı kaynak yoklamasını atla
    python health_check.py --timeout 120    # paket başına zaman aşımı (sn, varsayılan 300)

Çıkış kodu: 0 = tüm kontroller geçti · 1 = en az bir kontrol başarısız.
"""
import json
import os
import re
import sys
import glob
import shutil
import subprocess
import datetime

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))

VERSION = '1.1'
DEFAULT_TIMEOUT = 300

# Ağa çıkan paketler (--skip-network ile atlanır)
NETWORK_TESTS = {'test_sources.py'}

PASS, FAIL, WARN, SKIP = 'PASS', 'FAIL', 'WARN', 'SKIP'


class Report:
    """Bölüm bölüm sonuç toplar; sonda tek özet tablo basar."""

    def __init__(self):
        self.rows = []
        self.fails = 0
        self.warns = 0

    def add(self, section, label, status, detail=''):
        self.rows.append((section, label, status, detail))
        if status == FAIL:
            self.fails += 1
        elif status == WARN:
            self.warns += 1
        icon = {PASS: '✅', FAIL: '❌', WARN: '⚠️', SKIP: '➖'}.get(status, '?')
        line = f"  {icon} {label}"
        if detail:
            line += f"  →  {detail}"
        print(line)


def _run(cmd, timeout=60):
    """Komutu çalıştır; (exit_kodu, çıktı) döndür. Bulunamayan komut → (127, mesaj)."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return 127, f"komut bulunamadı: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, f"zaman aşımı ({timeout} sn)"
    out = (p.stdout or b'') + (p.stderr or b'')
    return p.returncode, out.decode('utf-8', 'replace').strip()


def runtime_files():
    """Uygulamanın açılışta okuduğu dosyalar: app.py + app.py'nin import ettiği yerel
    modüller + index.html + src/*.js|*.css. Yeni bir modül eklenirse kendiliğinden kapsanır."""
    files = {'app.py', 'index.html'}
    try:
        src = open('app.py', encoding='utf-8').read()
    except OSError:
        src = ''
    for m in re.finditer(r'^\s*(?:import\s+([A-Za-z_]\w*)|from\s+([A-Za-z_]\w*)\s+import)',
                         src, re.M):
        name = m.group(1) or m.group(2)
        if name and os.path.isfile(name + '.py'):
            files.add(name + '.py')
    for f in sorted(glob.glob(os.path.join('src', '*.js')) + glob.glob(os.path.join('src', '*.css'))):
        files.add(f.replace(os.sep, '/'))
    return sorted(files)


# --------------------------------------------------------------------------- #
# 1) Sözdizimi
# --------------------------------------------------------------------------- #
def check_syntax(rep):
    print("\n[1] SÖZDİZİMİ")

    node = shutil.which('node')
    if not node:
        rep.add('syntax', 'node --check src/app.js', SKIP, 'node bulunamadı (PATH)')
    else:
        rc, out = _run([node, '--check', os.path.join('src', 'app.js')])
        rep.add('syntax', 'node --check src/app.js', PASS if rc == 0 else FAIL,
                '' if rc == 0 else out.splitlines()[-1][:160] if out else f'exit={rc}')

    py_files = sorted(f for f in glob.glob('*.py') if not f.startswith('_'))
    rc, out = _run([sys.executable, '-m', 'py_compile'] + py_files, timeout=180)
    rep.add('syntax', f'py_compile ({len(py_files)} yerel .py)',
            PASS if rc == 0 else FAIL,
            '' if rc == 0 else (out.splitlines()[-1][:160] if out else f'exit={rc}'))

    # Köprü taraması için app modülü gerekiyor → import edilebiliyor mu (yan etkisiz)
    rc, out = _run([sys.executable, '-c', 'import app'], timeout=180)
    rep.add('syntax', 'import app (modül yüklenebiliyor)', PASS if rc == 0 else FAIL,
            '' if rc == 0 else (out.splitlines()[-1][:160] if out else f'exit={rc}'))


# --------------------------------------------------------------------------- #
# 2) Test paketleri
# --------------------------------------------------------------------------- #
def summarize(out):
    """Test çıktısından son özet satırını seç (SONUC: 326/326 PASS gibi)."""
    pat = re.compile(r'(\d+\s*/\s*\d+|SONUC|PASS|FAIL|BAŞARISIZ|gecti|geçti)')
    hits = [ln.strip() for ln in out.splitlines() if ln.strip() and pat.search(ln)]
    return hits[-1][:90] if hits else ''


def check_tests(rep, skip_network, timeout):
    print("\n[2] TEST PAKETLERİ")
    files = sorted(glob.glob('test_*.py'))
    if not files:
        rep.add('tests', 'test_*.py', FAIL, 'paket bulunamadı')
        return
    for f in files:
        if skip_network and f in NETWORK_TESTS:
            rep.add('tests', f, SKIP, 'ağ testi (--skip-network)')
            continue
        try:
            p = subprocess.run([sys.executable, f], capture_output=True, timeout=timeout)
            rc = p.returncode
            out = ((p.stdout or b'') + (p.stderr or b'')).decode('utf-8', 'replace')
            detail = summarize(out)
        except subprocess.TimeoutExpired:
            rc, detail = 124, f'zaman aşımı ({timeout} sn)'
        if rc == 0:
            rep.add('tests', f, PASS, detail or 'exit=0')
        else:
            tail = ''
            if not detail or rc == 124:
                tail = (out.strip().splitlines() or [''])[-1][:120]
            rep.add('tests', f, FAIL,
                    f'exit={rc}' + (f' · {detail}' if detail and rc != 124 else f' · {tail}'))
    ok = sum(1 for r in rep.rows if r[0] == 'tests' and r[2] == PASS)
    tot = sum(1 for r in rep.rows if r[0] == 'tests' and r[2] != SKIP)
    print(f"  — paketler: {ok}/{tot} exit=0")


# --------------------------------------------------------------------------- #
# 3) Arayüz ↔ backend köprü taraması
# --------------------------------------------------------------------------- #
BRIDGE_CALL = re.compile(r'pywebview\.api\.([A-Za-z_]\w*)')
BRIDGE_HELPER = re.compile(
    r"(?:_apiCall|_apiHas|_apiWhenReady|_bridgeCall|apiCall|callApi)\(\s*['\"]([A-Za-z_]\w*)['\"]")


def bridge_names():
    names = set()
    for path in ('src/app.js', 'index.html'):
        try:
            src = open(path, encoding='utf-8').read()
        except OSError:
            continue
        names |= set(BRIDGE_CALL.findall(src))
        names |= set(BRIDGE_HELPER.findall(src))
    return names


def check_bridge(rep):
    print("\n[3] KÖPRÜ TARAMASI (arayüz → app.Api)")
    try:
        import app
    except Exception as e:                                    # import app zaten yukarıda sınandı
        rep.add('bridge', 'app import', FAIL, str(e)[:120])
        return
    names = bridge_names()
    if not names:
        rep.add('bridge', 'köprü çağrıları', FAIL, 'src/app.js/index.html içinde çağrı bulunamadı')
        return
    try:
        api = app.Api()
    except Exception as e:
        rep.add('bridge', 'Api() örneklenebiliyor', FAIL, str(e)[:120])
        return

    missing = sorted(n for n in names if not hasattr(api, n))
    rep.add('bridge', f'arayüzün çağırdığı {len(names)} yöntem',
            PASS if not missing else FAIL,
            'hepsi app.Api üzerinde' if not missing else 'EKSİK: ' + ', '.join(missing))

    # Bilgilendirme: dışarıya açık yöntem sayısı ve arayüzden hiç çağrılmayanlar
    pub = [n for n in dir(api) if not n.startswith('_') and callable(getattr(api, n))]
    unused = sorted(n for n in pub if n not in names)
    print(f"  ℹ️  app.Api genel yöntem: {len(pub)} · arayüzde doğrudan görünmeyen: {len(unused)}")
    if unused:
        print(f"      (çoğu başka yöntemlerin içinden çağrılır; liste: {', '.join(unused[:12])}"
              f"{' …' if len(unused) > 12 else ''})")


# --------------------------------------------------------------------------- #
# 4) Çalışan sürecin kodu güncel mi?
# --------------------------------------------------------------------------- #
PS_QUERY = (
    "Get-CimInstance Win32_Process -Filter \"name='pythonw.exe' or name='python.exe'\" "
    "| Where-Object { $_.CommandLine -like '*app.py*' } "
    "| ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, "
    "$_.CreationDate.ToString('yyyy-MM-dd HH:mm:ss'), $_.CommandLine }"
)


def newest_code(files):
    newest, who = 0.0, ''
    for f in files:
        try:
            m = os.path.getmtime(f)
        except OSError:
            continue
        if m > newest:
            newest, who = m, f
    return newest, who


def check_process(rep):
    print("\n[4] ÇALIŞAN SÜREÇ ↔ DİSKTEKİ KOD")
    files = runtime_files()
    newest_ts, newest_who = newest_code(files)
    newest_dt = datetime.datetime.fromtimestamp(newest_ts) if newest_ts else None
    print(f"  ℹ️  izlenen runtime dosya: {len(files)} · en yeni: {newest_who} "
          f"({newest_dt:%Y-%m-%d %H:%M:%S})" if newest_dt else "  ℹ️  runtime dosya bulunamadı")

    if not shutil.which('powershell'):
        rep.add('process', 'süreç sorgusu', SKIP, 'powershell yok')
        return
    rc, out = _run(['powershell', '-NoProfile', '-Command', PS_QUERY], timeout=90)
    if rc != 0:
        rep.add('process', 'süreç sorgusu', SKIP, f'powershell exit={rc}')
        return

    procs = [ln for ln in out.splitlines() if '|' in ln and ln.strip()]
    if not procs:
        rep.add('process', 'uygulama çalışıyor mu', WARN,
                'çalışan app.py yok — KesintiTakip.vbs ile başlatın')
        return

    for ln in procs:
        pid, started, cmd = (ln.split('|', 2) + ['', ''])[:3]
        try:
            st = datetime.datetime.strptime(started.strip(), '%Y-%m-%d %H:%M:%S')
        except ValueError:
            rep.add('process', f'PID {pid.strip()}', SKIP, f'açılış okunamadı: {started}')
            continue
        if newest_dt and st < newest_dt:
            rep.add('process', f'PID {pid.strip()} · açılış {st:%Y-%m-%d %H:%M:%S}', FAIL,
                    f'ESKİ KOD bellekte! {newest_who} {newest_dt:%H:%M:%S} sonra değişmiş → '
                    f'KesintiTakip.vbs ile yeniden başlatın')
        else:
            rep.add('process', f'PID {pid.strip()} · açılış {st:%Y-%m-%d %H:%M:%S}', PASS,
                    'güncel kodu çalıştırıyor')


# --------------------------------------------------------------------------- #
# 5) Canlı kaynaklar (Chrome CDP · OSSFace · MML)
# --------------------------------------------------------------------------- #
def check_live_sources(rep):
    """Chrome CDP portu, OSSFace sekmeleri ve MML Command sayfasını TEK SATIRDA özetler.

    Yoklama `app.live_sources_probe()` ile yapılır — arayüzün sağ üstündeki yeşil
    gösterge (`Api.live_sources_status`) da AYNI yoklamayı kullanır, yani bu bölüm
    uygulamanın gördüğü gerçeği ölçer. Bağlı değilse bu bir ARIZA değil, ortam
    durumudur → WARN (çıkış kodu 1 yapmaz); nasıl bağlanacağı ipucu olarak yazılır.
    """
    print("\n[5] CANLI KAYNAKLAR (Chrome CDP · OSSFace · MML)")
    try:
        import app
    except Exception as e:
        rep.add('live', 'canlı kaynaklar', FAIL, 'app import edilemedi: %s' % str(e)[:100])
        return
    try:
        info = app.live_sources_probe()
        summary = app.live_sources_summary(info)
        connected = app.live_sources_connected(info)
    except Exception as e:
        rep.add('live', 'canlı kaynaklar', FAIL, 'yoklama hatası: %s' % str(e)[:120])
        return

    hafta = live_history_weekly_from_file()
    if connected:
        rep.add('live', 'canlı kaynaklar', PASS, summary + hafta)
    else:
        rep.add('live', 'canlı kaynaklar', WARN,
                '%s → %s%s' % (summary, app.live_sources_hint(info), hafta))


def live_history_weekly_from_file():
    """Diskteki geçmişten haftalık güvenilirlik özeti (YALNIZ OKUR; yoksa '').

    Geçmişi çalışan pencere `live_sources_history.json` dosyasına yazar; bu araç
    AYRI bir süreç olduğu için geçmişi **dosyadan** okur ve hiçbir şey yazmaz.
    Dönen metin §5 satırının sonuna eklenir: *“📊 bu hafta %99,2 · 3 düşme”*.
    """
    try:
        import app
        path = getattr(app, 'LIVE_HISTORY_FILE', '') or ''
        if not path or not os.path.exists(path):
            return ''
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        days = data.get('days') if isinstance(data, dict) else None
        if not isinstance(days, dict) or not days:
            return ''
        line = app.live_history_weekly({'days': days}).get('line') or ''
        return ('\n      ' + line) if line else ''
    except Exception:
        return ''


# --------------------------------------------------------------------------- #
def main(argv):
    args = set(argv[1:])
    timeout = DEFAULT_TIMEOUT
    for i, a in enumerate(argv):
        if a == '--timeout' and i + 1 < len(argv):
            try:
                timeout = int(argv[i + 1])
            except ValueError:
                pass
    quick = '--quick' in args
    skip_network = '--skip-network' in args
    only_bridge = '--only-bridge' in args
    only_live = '--only-live' in args
    skip_live = '--skip-live' in args

    print("=" * 68)
    print(f" SAĞLIK KONTROLÜ · {datetime.datetime.now():%Y-%m-%d %H:%M:%S} · v{VERSION}")
    print("=" * 68)

    rep = Report()
    if only_bridge:
        check_bridge(rep)
    elif only_live:
        check_live_sources(rep)
    else:
        check_syntax(rep)
        if quick:
            print("\n[2] TEST PAKETLERİ\n  ➖ --quick: atlandı")
        else:
            check_tests(rep, skip_network, timeout)
        check_bridge(rep)
        check_process(rep)
        if skip_live:
            print("\n[5] CANLI KAYNAKLAR\n  ➖ --skip-live: atlandı")
        else:
            check_live_sources(rep)

    print("\n" + "=" * 68)
    counts = {}
    for _, _, st, _ in rep.rows:
        counts[st] = counts.get(st, 0) + 1
    ozet = ' · '.join(f'{k}={counts[k]}' for k in (PASS, FAIL, WARN, SKIP) if k in counts)
    print(f" SONUÇ: {'TÜM KONTROLLER GEÇTİ ✅' if rep.fails == 0 else f'{rep.fails} KONTROL BAŞARISIZ ❌'}"
          f"   ({ozet})")
    if rep.fails:
        print(" Başarısızlar:")
        for sec, label, st, det in rep.rows:
            if st == FAIL:
                print(f"   ❌ [{sec}] {label} → {det}")
    print("=" * 68)
    return 1 if rep.fails else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
