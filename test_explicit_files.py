"""Doğrulama: program OMC raporu ve saha listesi Excel'ini KULLANICI VERMEDEN okumaz.

Dosya bağımlı kontroller, kullanıcı dosyası taşındığında yanlış FAIL üretmemesi
 için fixture_paths ile aranır; bulunamazsa ATLANDI olarak raporlanır.
"""
import os, sys, time, json

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app as appmod
import fixture_paths

results = []
skipped = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)


def skip(name, why):
    skipped.append(name)
    print(f"ATLANDI :: {name} ({why})", flush=True)

# --- T1: başlatma — config'te eski yollar olsa bile otomatik yol/otomatik okuma YOK ---
api = appmod.Api()
cfg_exists = os.path.isfile(api._get_omc_config_file())
if cfg_exists:
    with open(api._get_omc_config_file(), 'r', encoding='utf-8') as f:
        cfg_keys = set(json.load(f).keys())
else:
    cfg_keys = set()
print("config anahtarları (eski):", cfg_keys)
check("T1a açılışta rapor yolu yok", api._omc_report_path is None)
check("T1b açılışta saha listesi yolu yok", api._last_station_excel is None)
time.sleep(1.0)
check("T1c arka planda otomatik rapor okuması YOK",
      api._omc_cache.get("total_records", 0) == 0,
      f"total_records={api._omc_cache.get('total_records')}")
info = api.get_omc_report_info()
check("T1d get_omc_report_info dosya göstermiyor", not info.get("filename") and not info.get("exists"))

# --- T2: kullanıcı dosya vermeden istek → seçim hatası (klasör taraması yok) ---
r = api.load_stations_only()
check("T2a load_stations_only seçilmedi hatası",
      not r.get("success") and "seçilmedi" in (r.get("error") or ""), r.get("error"))
r2 = api.analyze()
check("T2b analyze seçilmedi hatası",
      not r2.get("success") and "seçilmedi" in (r2.get("error") or ""), r2.get("error"))

# --- T3: kullanıcı VERİNCE okur (açık yol ile) ---
station_file = fixture_paths.station_excel()
r3 = {}
if station_file:
    r3 = api.load_stations_only(station_file)
    check("T3a açık yol ile saha listesi yüklendi",
          r3.get("success") and r3.get("totalStations", 0) > 0,
          f"istasyon={r3.get('totalStations')} dosya={os.path.basename(station_file)}")
    t0 = time.time()
    r3b = api.load_stations_only(station_file)
    warm_s = time.time() - t0
    check("T3b aynı dosya ikinci çağrıda önbellekten (hızlı)",
          warm_s < 0.15 and r3b.get("totalStations") == r3.get("totalStations"),
          f"süre={warm_s*1000:.0f}ms istasyon={r3b.get('totalStations')}")

    def _sig(stations, extra_cols):
        import hashlib
        h = hashlib.sha1()
        for s in stations:
            extra = s.get("extra", {})
            h.update((s.get("saha", "") + '|' + '|'.join(str(extra.get(c, '')) for c in extra_cols)
                      + '\n').encode('utf-8'))
        return h.hexdigest()

    check("T3c önbellek ek kolonları bozmadı (tam içerik aynı)",
          r3.get("extraCols") == r3b.get("extraCols")
          and _sig(r3["stations"], r3["extraCols"]) == _sig(r3b["stations"], r3b["extraCols"]),
          f"ekKolon={len(r3.get('extraCols') or [])}")
else:
    skip("T3a/T3b saha listesi", "Saha_Listesi*.xlsx bulunamadı")

# --- T4: oturum içi seçim sonrası argümansız çağrı O (3 dk yenileme) çalışır ---
if station_file:
    r4 = api.analyze()
    check("T4 oturum seçimiyle analyze çalıştı",
          r4.get("success") and r4["data"]["totalStations"] == r3.get("totalStations"),
          f"istasyon={r4['data']['totalStations'] if r4.get('success') else r4.get('error')}")
else:
    skip("T4 analyze", "saha listesi yok")

# --- T5: OMC raporu kullanıcı VERİNCE yüklenir (browse akışı) ---
omc_file = fixture_paths.omc_demo() or fixture_paths.omc_report()
if omc_file:
    r5 = api.set_omc_report_path(omc_file)
    check("T5 kullanıcı verince OMC raporu yüklendi",
          r5.get("success") and r5.get("total_records", 0) > 0,
          f"kayıt={r5.get('total_records')} dosya={os.path.basename(omc_file)}")
else:
    skip("T5 OMC raporu", "OMC örnek dosyası bulunamadı")

# --- T6: config artık yalnızca nöbetçi içerir, yol YAZILMAZ ---
api._save_omc_config()
with open(api._get_omc_config_file(), 'r', encoding='utf-8') as f:
    cfg = json.load(f)
check("T6 config'te dosya yolu yok", set(cfg.keys()) == {"omc_nobetci"}, str(cfg))

# --- T7: Excel'de acik dosya icin COM yedek okuma yolu guvenli ---
com_rows, com_sheet = api._com_read_omc_rows(r'C:\__yok__\yok.xlsx', 18)
check("T7a _com_read_omc_rows yok dosyada guvenli", com_rows is None and com_sheet is None,
      f"{com_rows!r},{com_sheet!r}")
r7 = api.load_omc_report_data(r'C:\__yok__\yok.xlsx')
check("T7b yok dosyada load_omc_report_data hata doner", not r7.get("success"), r7.get("error"))

failed = [x for x in results if not x[1]]
print(f"\nSONUC: {len(results)-len(failed)}/{len(results)} PASS"
      + (f" | {len(skipped)} ATLANDI: {', '.join(skipped)}" if skipped else ""))
sys.exit(1 if failed else 0)
