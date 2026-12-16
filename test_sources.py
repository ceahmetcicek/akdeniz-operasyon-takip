# -*- coding: utf-8 -*-
"""5 kesinti kaynağını bağımsız canlı test eder:
1) kesinti.akdenizedas.com.tr harita (planlı+arıza)
2) akdenizedas.com.tr/elektrik-kesintisi-sorgulama (planlı POST)
3) osmangaziedas.com.tr/planli-kesinti-duyurulari (Afyon planlı)
4) meramedas.com.tr/kesintiler harita (arızalar)
5) meramedas.com.tr/tr/planli-kesintiler.html (planlı)
"""
import sys, os, json, time, re
sys.stdout.reconfigure(encoding='utf-8')
os.chdir(os.path.dirname(os.path.abspath(__file__)))

import requests
import app as appmod

results = {}

def section(n, title):
    print("\n" + "=" * 70, flush=True)
    print(f"[{n}] {title}", flush=True)

# ---------- 1) AEDAŞ harita ----------
section(1, "AEDAŞ HARİTA (kesinti.akdenizedas.com.tr) -> fetch_aedas_map_data")
t = time.time()
try:
    planned, active = appmod.fetch_aedas_map_data({})
    results['1_aedas_harita'] = {'planned': len(planned), 'active': len(active), 's': round(time.time()-t, 1)}
    print(f"  planned={len(planned)} active={len(active)} sure={results['1_aedas_harita']['s']}s")
    if planned:
        print("  örnek planlı:", json.dumps(planned[0], ensure_ascii=False)[:300])
    if active:
        print("  örnek arıza :", json.dumps(active[0], ensure_ascii=False)[:300])
except Exception as e:
    results['1_aedas_harita'] = {'error': str(e)}
    print("  HATA:", e)

# ---------- 2) AEDAŞ sorgulama (POST) ----------
section(2, "AEDAŞ ELEKTRİK-KESTINTI-SORGULAMA -> fetch_aedas_district (POST /elektrik-getir)")
total2 = 0
for city, dists in appmod.AEDAS_DISTRICTS.items():
    for d in dists[:3]:   # her şehirden 3 örnek ilçe
        t = time.time()
        try:
            res = appmod.fetch_aedas_district(city, d)
            n = len(res) if isinstance(res, list) else -1
            total2 += max(n, 0)
            print(f"  {city}/{d}: {n} kayıt ({round(time.time()-t,1)}s)" + ("" if n else "  <-- 0!"))
            if n and isinstance(res, list) and n > 0:
                print("     örnek:", json.dumps(res[0], ensure_ascii=False)[:250])
        except Exception as e:
            print(f"  {city}/{d}: HATA {e}")
results['2_aedas_sorgulama'] = {'ornek_ilce_toplam': total2}

# ---------- 3) OEDAŞ Afyon ----------
section(3, "OEDAŞ AFYON (osmangaziedas.com.tr/planli-kesinti-duyurulari)")
# 3a) ham GET: VIEWSTATE var mı, grid HTML yapısı nasıl?
try:
    r = requests.get("https://www.osmangaziedas.com.tr/planli-kesinti-duyurulari",
                     headers=appmod.HEADERS, verify=False, timeout=25)
    vs = re.search(r'id="__VIEWSTATE"\s+value="([^"]+)"', r.text)
    vsg = re.search(r'id="__VIEWSTATEGENERATOR"\s+value="([^"]+)"', r.text)
    n_li = len(re.findall(r'id=["\']ctl00_ContentPlaceHolder1_GrdInterruption_[^"\']*["\']', r.text))
    print(f"  GET status={r.status_code} len={len(r.text)} VIEWSTATE={'VAR' if vs else 'YOK'} "
          f"VSG={'VAR' if vsg else 'YOK'} grid_li={n_li}")
    results['3_oedas'] = {'get_status': r.status_code, 'viewstate': bool(vs), 'grid_li_initial': n_li}
    # grid容器ının gerçek HTML'ini göster (regex eşleşmiyorsa yapay
    m = re.search(r'GrdInterruption', r.text)
    if m:
        print("  --- GrdInterruption geçen ilk yerin çevresi (800 char) ---")
        print(r.text[max(0, m.start()-200):m.start()+800])
    else:
        print("  !!! Sayfada 'GrdInterruption' hiç geçmiyor — grid yapısı değişmiş olabilir.")
        print("  --- sayfada 'kesinti'/'duyuru' listesi aranıyor ---")
        for pat in ['<li', 'list-group-item', 'card', 'table', 'Viewstate']:
            print(f"    '{pat}' geçiş sayısı: {r.text.count(pat)}")
except Exception as e:
    results['3_oedas'] = {'get_error': str(e)}
    print("  GET HATA:", e)

# 3b) fonksiyonun kendisi
t = time.time()
try:
    oed = appmod.fetch_all_oedas_outages()
    print(f"  fetch_all_oedas_outages() -> {len(oed)} kayıt ({round(time.time()-t,1)}s)")
    results['3_oedas']['fonksiyon_kayit'] = len(oed)
    if oed:
        print("  örnek:", json.dumps(oed[0], ensure_ascii=False)[:300])
except Exception as e:
    print("  HATA:", e)
    results['3_oedas']['fonksiyon_hata'] = str(e)

# 3c) tek ilçe POST'unun ham analizi
try:
    vs = re.search(r'id="__VIEWSTATE"\s+value="([^"]+)"', requests.get(
        "https://www.osmangaziedas.com.tr/planli-kesinti-duyurulari",
        headers=appmod.HEADERS, verify=False, timeout=25).text)
    res = appmod.fetch_oedas_district(vs.group(1) if vs else '', '', '162', 'Merkez')
    print(f"  fetch_oedas_district(Merkez) -> {len(res)} kayıt")
    results['3_oedas']['merkez_kayit'] = len(res)
except Exception as e:
    print("  merkez test HATA:", e)

# ---------- 4) MEDAŞ harita / arızalar ----------
section(4, "MEDAŞ HARİTA (meramedas.com.tr/kesintiler) -> fetch_medas_active_outages")
t = time.time()
try:
    act = appmod.fetch_medas_active_outages()
    plansiz = [x for x in act if x.get('IS_TIPI') == 'PLANSIZ']
    results['4_medas_ariza'] = {'kayit': len(act), 'plansiz': len(plansiz), 's': round(time.time()-t, 1)}
    print(f"  toplam={len(act)} plansiz={len(plansiz)} ({results['4_medas_ariza']['s']}s)")
    if act:
        print("  örnek:", json.dumps(act[0], ensure_ascii=False)[:300])
except Exception as e:
    results['4_medas_ariza'] = {'error': str(e)}
    print("  HATA:", e)

# ---------- 5) MEDAŞ planlı ----------
section(5, "MEDAŞ PLANLI (tr/planli-kesintiler.html -> publicdata.ashx?m=mrm_gb1)")
t = time.time()
try:
    med = appmod.fetch_medas_outages()
    kk = [x for x in med if appmod.normalize_tr(x.get('IlAdi', '')) in ('KONYA', 'KARAMAN')]
    results['5_medas_planli'] = {'toplam': len(med), 'konya_karaman': len(kk), 's': round(time.time()-t, 1)}
    print(f"  toplam={len(med)} konya/karaman={len(kk)} ({results['5_medas_planli']['s']}s)")
    if med:
        print("  örnek:", json.dumps(med[0], ensure_ascii=False)[:300])
except Exception as e:
    results['5_medas_planli'] = {'error': str(e)}
    print("  HATA:", e)

# ---------- Bonus: has_afyon mantığı + istasyon Excel ----------
section(6, "has_afyon KONTROLÜ (OEDAŞ hiç tetikleniyor mu?)")
STATION_FILE = r'demo\Demo_Saha_Listesi.xlsx'
try:
    api = appmod.Api()
    parsed, err = api._parse_station_excel(STATION_FILE)
    if err:
        print("  Excel hatası:", err)
    else:
        target = parsed['target_stations']
        col_il, col_ilce = parsed['col_il'], parsed['col_ilce']
        afyon_il = sum(1 for s in target if 'AFYON' in appmod.normalize_tr(str(s.get(col_il, ''))))
        afyon_names = {appmod.clean_location_word(d[1]) for d in appmod.OEDAS_AFYON_DISTRICTS}
        afyon_ilce = sum(1 for s in target
                         if appmod.clean_location_word(str(s.get(col_ilce, ''))) in afyon_names)
        print(f"  target_stations={len(target)} | il='AFYON' olan={afyon_il} | ilce=Afyon ilçesi olan={afyon_ilce}")
        results['6_has_afyon'] = {'target': len(target), 'afyon_il': afyon_il, 'afyon_ilce': afyon_ilce}
        if afyon_il == 0 and afyon_ilce == 0:
            print("  !!! AFYON istasyonu YOK -> analyze() OEDAŞ'ı HİÇ ÇAĞIRMAZ (fut_oedas=None).")
except Exception as e:
    print("  HATA:", e)

print("\n" + "=" * 70)
print("ÖZET:", json.dumps(results, ensure_ascii=False, indent=1))
sys.exit(0)
