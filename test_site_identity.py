"""Doğrulama: saha kimliği koruması + jeneratör start/stop satır mantığı

Gerçek kök nedenler (2026-10-08 canlı OMC raporu):
1) Katalogda CANKAYA_2'nin saha kodu '1T-E3085', Manavgat'ın Pln. Site No'su
   'E3085' → eski alias kuralı 'E3085' → B07_D3085_CANKAYA_2 yapıyordu ve
   Manavgat'a girilen kayıt CANKAYA_2'ye yazılıyordu.
2) Jeneratör hedef satırı yalnız J STOP SAATİ'ne bakılıp seçiliyordu; aynı
   sahada 2./3. jeneratör satırlarında (stop TARİHİ dolu / stop SAATİ boş
   gibi yarım kayıtlarda) yanlış satıra yazılıyor, bellekte de aynı sitenin
   TÜM jeneratörleri birden "kapanıyordu" (çalışan jeneratör listesi eksik
   görünüyordu).
"""
import os
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app as appmod
import openpyxl

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)


def _is_day(v, y, m, d):
    """Yazılan değer GERÇEK Excel tarihi mi (metin değil → filtre çalışır)."""
    return (getattr(v, 'year', None) == y and getattr(v, 'month', None) == m
            and getattr(v, 'day', None) == d)


def _is_time(v, hh, mm):
    return (getattr(v, 'hour', None) == hh and getattr(v, 'minute', None) == mm
            and not isinstance(v, str))


TMP = tempfile.mkdtemp(prefix="omc_identity_")
P = os.path.join(TMP, 'omc_identity_test.xlsx')

HEADERS = ['İL', 'SITE NAME', 'OMC NÖBETÇİSİ', 'KAPI AÇIK', 'ALARM TARİHİ', 'ALARM SAATİ',
           'BİLDİRİM TARİHİ', 'ALARM SAATİ', 'MÜDAHALE TARİHİ', 'MÜDAHALE SAATİ', 'PERSONEL',
           'YAPILAN İŞLEM AÇIKLAMA', 'ENVANTER', 'J SERI NO', 'J START TARİHİ', 'J START SAATİ',
           'J STOP TARİHİ', 'J STOP  SAATİ']


def row(site, start_t, start_s, stop_t, stop_s, il='ANTALYA'):
    return [il, site, 'NÖBETÇİ', 'KAPI AÇIK', '01.10.2026', '08:00', '01.10.2026', '08:05',
            '01.10.2026', '09:00', 'P1', 'işlem', '', '',
            start_t, start_s, stop_t, stop_s]


def build():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'OMC'
    ws.append(HEADERS)
    # 2: SITE_G kapalı 1. jeneratör
    ws.append(row('SITE_G', '01.10.2026', '08:00', '01.10.2026', '20:00'))
    # 3: SITE_G yarım-kapalı (stop TARİHİ dolu, stop SAATİ boş = junk)
    ws.append(row('SITE_G', '02.10.2026', '09:00', '03.10.2026', ''))
    # 4: SITE_G AÇIK (2. jeneratör)
    ws.append(row('SITE_G', '05.10.2026', '10:00', '', ''))
    # 5: SITE_H AÇIK (başka saha — dokunulmamalı)
    ws.append(row('SITE_H', '05.10.2026', '11:00', '', '', il='ANKARA'))
    # 6: SITE_G AÇIK, en yeni (3. jeneratör)
    ws.append(row('SITE_G', '06.10.2026', '12:00', '', ''))
    wb.save(P)
    wb.close()


def read_rows():
    wb = openpyxl.load_workbook(P, read_only=True, data_only=True)
    ws = wb['OMC']
    rows = {}
    for i, r in enumerate(ws.iter_rows(min_row=2, max_row=7, max_col=18, values_only=True), start=2):
        rows[i] = r
    wb.close()
    return rows


build()
api = appmod.Api()
api._omc_report_path = P
r_load = api.load_omc_report_data()
check("T0 rapor yüklendi", r_load.get('success'), f"kayıt={r_load.get('total_records')}")
col_map = api._map_omc_headers(HEADERS)

running = api._omc_cache.get('running_generators', [])
running_sites = sorted(str(g.get('site_name')) for g in running)
# açık satırlar: 4 ve 6 (SITE_G, 2. ve 3. jeneratör) + 5 (SITE_H);
# yarı-kapalı satır 3 (stop tarih dolu, stop saat boş) ÇALIŞAN sayılmaz.
check("T1 çalışan jeneratörler: 2 açık SITE_G + 1 SITE_H, junk satır yok",
      running_sites == ['SITE_G', 'SITE_G', 'SITE_H'], f"{running_sites}")

# --- T2: open_generator satır seçimi → en yeni AÇIK satır (6), junk satır (3) değil ---
wb = openpyxl.load_workbook(P)
ws = wb['OMC']
found = api._find_row_in_sheet_openpyxl(ws, 'SITE_G', col_map, open_generator=True)
wb.close()
check("T2 açık jeneratör bulucu → satır 6 (3 değil)", found == 6, f"bulunan={found}")

# --- T3: yarım-stop'lu satır (3) verilse bile GERÇEKTEN açık satıra (6) yaz ---
api._execute_omc_disk_write('stop_generator', {
    'row_index': 3, 'site_name': 'SITE_G',
    'stop_tarih': '7.10.2026', 'stop_saat': '14:00'})
rows = read_rows()
check("T3a satır 6'ya yazdı (yeni açık jeneratör, GERÇEK tarih/saat)",
      _is_day(rows[6][16], 2026, 10, 7) and _is_time(rows[6][17], 14, 0),
      f"r6={rows[6][16]!r},{rows[6][17]!r}")
check("T3b junk satır 3'e YAZMADI (stop saat hâlâ boş)",
      str(rows[3][17] or '').strip() == '' and rows[3][16] == '03.10.2026',
      f"r3={rows[3][16]!r},{rows[3][17]!r}")
check("T3c kapalı satır 2 bozulmadı", rows[2][16] == '01.10.2026' and rows[2][17] == '20:00')

# --- T4: sıradaki durdurma 2. jeneratörü (satır 4) bulmalı ---
wb = openpyxl.load_workbook(P)
ws = wb['OMC']
found = api._find_row_in_sheet_openpyxl(ws, 'SITE_G', col_map, open_generator=True)
wb.close()
check("T4 kalan açık satır → 4 (junk 3 değil)", found == 4, f"bulunan={found}")

# --- T5: public stop_generator (bellek + kuyruk) → satır 4, SITE_H'ye dokunulmaz ---
api.load_omc_report_data()  # disk ile senkronize et
res = api.stop_generator(site_name='SITE_G', row_index=None,
                          stop_tarih='7.10.2026', stop_saat='15:00')
api._omc_write_queue.join()
rows = read_rows()
still_running = sorted(str(g.get('site_name')) for g in api._omc_cache.get('running_generators', []))
check("T5a satır 4 durduruldu (GERÇEK saat)",
      res.get('success') and _is_time(rows[4][17], 15, 0),
      f"r4 stop={rows[4][17]!r}")
check("T5b diğer açık satır SITE_H (5) hâlâ çalışıyor",
      still_running == ['SITE_H'] and str(rows[5][17] or '').strip() == '',
      f"çalışan={still_running} r5stop={rows[5][17]!r}")
check("T5c junk satır 3 hâlâ dokunulmamış", str(rows[3][17] or '').strip() == '')

# --- T6: bellekte çoklu jeneratör — durdurma TEK satırı kapatır ---
g40 = {'row_index': 40, 'site_name': 'SITE_X',
       'j_start_tarih': '01.10.2026', 'j_start_saat': '08:00',
       'j_stop_tarih': '', 'j_stop_saat': '', 'is_running': True}
g41 = {'row_index': 41, 'site_name': 'SITE_X',
       'j_start_tarih': '02.10.2026', 'j_start_saat': '09:00',
       'j_stop_tarih': '', 'j_stop_saat': '', 'is_running': True}
api._omc_cache = {
    "history_by_site": {}, "history_by_code": {}, "alias_by_id": {},
    "site_name_norm_set": set(),
    "running_generators": [g41, g40],   # en yeni önce
    "all_records": [g41, g40],
    "personnel_list": [], "action_list": [], "guard_list": [],
    "total_records": 2, "next_row": 42, "report_sheet": 'OMC',
}
check("T6a satır seçimi: verilen 999 yok → en yeni açık (41)",
      api._resolve_running_generator_row(999, 'SITE_X') == 41)
check("T6b satır yok → en yeni açık (41)",
      api._resolve_running_generator_row(None, 'SITE_X') == 41)
api._update_in_memory_generator_stop(40, 'SITE_X', '7.10.2026', '10:00')
check("T6c yalnız hedef satır (40) kapandı", g40['j_stop_saat'] == '10:00' and not g40['is_running'])
check("T6d diğer jeneratör (41) ÇALIŞMAYA DEVAM",
      g41['j_stop_saat'] == '' and g41['is_running'] and
      [g.get('row_index') for g in api._omc_cache['running_generators']] == [41],
      f"çalışan={[g.get('row_index') for g in api._omc_cache['running_generators']]}")

# --- T7: katalog alias çakışması (E3085) → saha adı ASLA değişmez ---
cat_wb = openpyxl.Workbook()
cat_ws = cat_wb.active
cat_ws.title = 'SITE NAME DATA (Yeni)'
cat_ws.append(['Pln. Site No', 'Saha kodu', 'City', 'SITE NAME', 'Saha Tipi_detay', 'District'])
# GERÇEK katalog verisi: CANKAYA_2'nin saha kodu E3085 içerir!
cat_ws.append(['D3085', '1T-E3085', 'ANTALYA', 'B07_D3085_CANKAYA_2', 'TOWER (LATTICE)', 'KEPEZ'])
cat_ws.append(['E3085', '1T-F3085', 'ANTALYA', 'B07_E3085_ManavgatGiris_SVAT_GES', 'TOWER (LATTICE)', 'MANAVGAT'])
cat_ws.append(['02978', '1T-A2978', 'AFYON', 'B03_02978_Basmakci', 'TOWER (LATTICE)', 'BASMAKCI'])
alias = api._load_omc_catalog_aliases(cat_wb)
cat_wb.close()

check("T7a belirsiz token E3085 alias'a alınmadı",
      alias.get('E3085') is None, f"alias[E3085]={alias.get('E3085')!r}")
check("T7b E3085 → CANKAYA_2 EVRİLMESİ imkânsız",
      alias.get('E3085') != 'B07_D3085_CANKAYA_2')
check("T7c Manavgat adı girilirse AYNEN kalır",
      api._resolve_omc_site_name('B07_E3085_ManavgatGiris_SVAT_GES') == 'B07_E3085_ManavgatGiris_SVAT_GES',
      f"sonuç={api._resolve_omc_site_name('B07_E3085_ManavgatGiris_SVAT_GES')!r}")
check("T7d CANKAYA_2 adı girilirse AYNEN kalır",
      api._resolve_omc_site_name('B07_D3085_CANKAYA_2') == 'B07_D3085_CANKAYA_2')
check("T7e benzersiz alias hâlâ çalışır (istasyon adı → katalog adı)",
      api._resolve_omc_site_name('EN03_68009_02978_Basmakci') == 'B03_02978_Basmakci',
      f"sonuç={api._resolve_omc_site_name('EN03_68009_02978_Basmakci')!r}")
expanded = api._expand_identity_keys('B07_E3085_ManavgatGiris_SVAT_GES')
check("T7f Manavgat anahtarları CANKAYA'nın D3085'ini çekmiyor",
      'D3085' not in expanded, f"anahtarlar={sorted(expanded)}")

# --- T8: sites_are_same — kod benzerliği eşleşme değil ---
check("T8a E3085 vs D3085 → False",
      not appmod.sites_are_same('B07_E3085_ManavgatGiris_SVAT_GES', 'B07_D3085_CANKAYA_2'))
check("T8b aynı saha → True",
      appmod.sites_are_same('B07_E3085_ManavgatGiris_SVAT_GES', 'B07_E3085_ManavgatGiris_SVAT_GES'))
check("T8c yalnız sayı benzerliği (3085) yetmez",
      not appmod.sites_are_same('B07_E3085_ManavgatGiris_SVAT_GES', 'B07_3085_CANKAYA_2'))

failed = [x for x in results if not x[1]]
print(f"\nSONUC: {len(results) - len(failed)}/{len(results)} PASS")
sys.exit(1 if failed else 0)
