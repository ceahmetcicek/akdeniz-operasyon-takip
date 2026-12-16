"""Doğrulama: Çıkış/Jeneratör Durdur
- yanlış satır_index verilirse DOĞRU satıra düşer (site doğrulaması)
- alan (mudahale/j-stop) boş olan açık kayıt tercih edilir
- format (kenarlık/hizalama) üst satırdan aynen alınır, değer formatı bozmaz
- tarih '5.10.2026' olarak (sıfır dolgusuz) yazılır
Hem openpyxl (Excel kapalı) hem COM (Excel açık) yolu.
"""
import os, sys, tempfile

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app as appmod

import openpyxl
from openpyxl.styles import Alignment, Border, Side

results = []
def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)

def _is_day(v, y, m, d):
    """Yazılan değer GERÇEK Excel tarihi mi (metin değil → AutoFilter çalışır)."""
    return (getattr(v, 'year', None) == y and getattr(v, 'month', None) == m
            and getattr(v, 'day', None) == d)


def _is_time(v, hh, mm):
    return (getattr(v, 'hour', None) == hh and getattr(v, 'minute', None) == mm
            and not isinstance(v, str))

TMP = tempfile.mkdtemp(prefix="omc_exit_")
P = os.path.join(TMP, 'omc_exit_test.xlsx')

HEADERS = ['İL', 'SITE NAME', 'OMC NÖBETÇİSİ', 'KAPI AÇIK', 'ALARM TARİHİ', 'ALARM SAATİ',
           'BİLDİRİM TARİHİ', 'ALARM SAATİ', 'MÜDAHALE TARİHİ', 'MÜDAHALE SAATİ', 'PERSONEL',
           'YAPILAN İŞLEM AÇIKLAMA', 'ENVANTER', 'J SERI NO', 'J START TARİHİ', 'J START SAATİ',
           'J STOP TARİHİ', 'J STOP  SAATİ']

thin = Side(style='thin')
CENTERED_BORDERED = Alignment(horizontal='center', vertical='center')
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)

def build():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'OMC'
    ws.append(HEADERS)
    # row1: başlıklar, row2-4: veri
    # row2: SITE_A — çıkış ALINMIŞ (eski kayıt), formatlı
    ws.append(['ANTALYA', 'SITE_A', 'A', 'KAPI AÇIK', '01.10.2026', '08:00', '01.10.2026', '08:05',
               '01.10.2026', '12:00', 'P1', 'tamam', '', '', '', '', '', ''])
    # row3: SITE_B — AÇIK, formatlı (center+border) → "üst satır" referansı
    ws.append(['BURDUR', 'SITE_B', 'B', 'KAPI AÇIK', '02.10.2026', '09:00', '02.10.2026', '09:05',
               '', '', 'P2', 'devam', '', '', '', '', '', ''])
    # row4: SITE_A — AÇIK kayıt, FORMATSIZ (General, kenarlıksız, sola dayalı)
    ws.append(['', 'SITE_A', 'A', 'KAPI AÇIK', '05.10.2026', '11:00', '05.10.2026', '11:05',
               '', '', 'P3', 'sahada', '', '', '05.10.2026', '09:00', '', ''])
    for r in (2, 3):
        for c in (9, 10, 15, 16):  # mudahale tar/saat, j start tar/saat → center+border
            ws.cell(r, c).alignment = CENTERED_BORDERED
            ws.cell(r, c).border = BOX
    wb.save(P)

build()
api = appmod.Api()
api._omc_report_path = P
r_load = api.load_omc_report_data()
check("T0 rapor yüklendi (cache)", r_load.get('success'), f"kayıt={r_load.get('total_records')}")

def read_rows(max_row=6):
    wb = openpyxl.load_workbook(P, read_only=True, data_only=True)
    ws = wb['OMC']
    rows = {}
    for i, row in enumerate(ws.iter_rows(min_row=2, max_row=max_row, max_col=18, values_only=True), start=2):
        rows[i] = row
    wb.close()
    return rows

def read_formats():
    wb = openpyxl.load_workbook(P)
    ws = wb['OMC']
    out = {}
    for r in (3, 4):
        for c in (9, 10):
            cell = ws.cell(r, c)
            out[(r, c)] = {
                'border_bottom': cell.border.bottom.style,
                'halign': cell.alignment.horizontal,
                'numfmt': cell.number_format,
            }
    wb.close()
    return out

# --- T1: doğru satır_index ile çıkış (openpyxl yolu) ---
api._execute_omc_disk_write('close_site_entry', {
    'row_index': 4, 'site_name': 'SITE_A',
    'cikis_tarih': '5.10.2026', 'cikis_saat': '15:30'})
rows = read_rows()
check("T1a doğrudan satır 4'e GERÇEK tarih/saat yazıldı",
      _is_day(rows[4][8], 2026, 10, 5) and _is_time(rows[4][9], 15, 30),
      f"{rows[4][8]!r},{rows[4][9]!r}")
check("T1b değer METİN değil (Excel AutoFilter tarih olarak görür)",
      not isinstance(rows[4][8], str) and not isinstance(rows[4][9], str),
      f"{type(rows[4][8]).__name__},{type(rows[4][9]).__name__}")
check("T1c eski kayıt (satır 2) bozulmadı", rows[2][8] == '01.10.2026' and rows[2][9] == '12:00')

# --- T2: YANLIŞ satır_index (SITE_B'nin satırı) → doğru satıra düşmeli ---
wb = openpyxl.load_workbook(P)
ws = wb['OMC']
ws.cell(4, 9).value = None; ws.cell(4, 10).value = None   # açık kayıt durumuna getir
wb.save(P)
api._execute_omc_disk_write('close_site_entry', {
    'row_index': 3, 'site_name': 'SITE_A',      # 3 = SITE_B'nin satırı (eski hata senaryosu)
    'cikis_tarih': '5.10.2026', 'cikis_saat': '16:45'})
rows = read_rows()
check("T2a yanlış satıra (3) YAZMADI", rows[3][8] is None and rows[3][9] is None,
      f"satır3={rows[3][8]!r},{rows[3][9]!r}")
check("T2b açık kayda (satır 4) GERÇEK tarih/saat yazdı",
      _is_day(rows[4][8], 2026, 10, 5) and _is_time(rows[4][9], 16, 45),
      f"satır4={rows[4][8]!r},{rows[4][9]!r}")

# --- T3: format üst satırdan alındı mı (openpyxl) ---
fmt = read_formats()
src = fmt[(3, 9)]
dst = fmt[(4, 9)]
check("T3a kenarlık üst satırdan kopyalandı",
      dst['border_bottom'] is not None and dst['border_bottom'] == src['border_bottom'],
      f"satır4={dst['border_bottom']} referans={src['border_bottom']}")
check("T3b ortalama (hizalama) üst satırdan kopyalandı",
      dst['halign'] == src['halign'] == 'center', f"satır4={dst['halign']}")

# --- T4: satır_index=None (drawer akışı) → açık kayıt (satır 4) seçilmeli ---
wb = openpyxl.load_workbook(P)
ws = wb['OMC']
ws.cell(4, 9).value = None; ws.cell(4, 10).value = None
wb.save(P)
res = api.close_site_entry(site_name='SITE_A', row_index=None,
                           cikis_tarih='6.10.2026', cikis_saat='17:00')
api._omc_write_queue.join()   # arka plan yazmasının bitmesini bekle
rows = read_rows()
check("T4a API satır_index=None → doğrudan satır 4 (GERÇEK tarih/saat)",
      _is_day(rows[4][8], 2026, 10, 6) and _is_time(rows[4][9], 17, 0),
      f"{rows[4][8]!r},{rows[4][9]!r}")
check("T4b satır 3 (SITE_B) hâlâ boş", rows[3][8] is None)

# --- T5: stop_generator yanlış satır_index → doğrular (openpyxl) ---
api._execute_omc_disk_write('stop_generator', {
    'row_index': 3, 'site_name': 'SITE_A',
    'stop_tarih': '5.10.2026', 'stop_saat': '18:30'})
rows = read_rows()
check("T5a J STOP yanlış satıra gitmedi", rows[3][16] is None and rows[3][17] is None)
check("T5b J STOP doğru satır 4'e gitti (GERÇEK tarih/saat)",
      _is_day(rows[4][16], 2026, 10, 5) and _is_time(rows[4][17], 18, 30),
      f"{rows[4][16]!r},{rows[4][17]!r}")

# --- T9: aynı sitenin İKİ satırı var; row_index KAPALI (dolu) satırı gösteriyor
#        → AÇIK satıra yazmalı ("çıkış gir 3 satır aşağı yazıyor" kök nedeni) ---
wb = openpyxl.load_workbook(P)
ws = wb['OMC']
ws.cell(4, 9).value = '05.10.2026'; ws.cell(4, 10).value = '20:00'   # satır4 = kapalı
ws.cell(5, 1).value = 'ANTALYA'; ws.cell(5, 2).value = 'SITE_A'; ws.cell(5, 3).value = 'A'
ws.cell(5, 9).value = None; ws.cell(5, 10).value = None              # satır5 = açık
# satır5 kenarlıklı AMA hizalama solda (eski hatalı yazımın bıraktığı durum)
ws.cell(5, 9).border = BOX
ws.cell(5, 10).border = BOX
ws.cell(5, 9).alignment = Alignment(horizontal='left', vertical='center')
ws.cell(5, 10).alignment = Alignment(horizontal='left', vertical='center')
wb.save(P)
api._execute_omc_disk_write('close_site_entry', {
    'row_index': 4, 'site_name': 'SITE_A',      # 4 = kapalı (dolu) satır
    'cikis_tarih': '5.10.2026', 'cikis_saat': '21:00'})
rows = read_rows()
check("T9a kapalı satıra (4) YAZMADI — 20:00 kaldı",
      rows[4][9] == '20:00', f"satır4={rows[4][9]!r}")
check("T9b açık satır 5'e yazdı (GERÇEK tarih/saat)",
      _is_day(rows[5][8], 2026, 10, 5) and _is_time(rows[5][9], 21, 0),
      f"{rows[5][8]!r},{rows[5][9]!r}")

# --- T10: kenarlık VAR ama hizalama solda → üst satırın ortalaması uygulanmalı ---
fmt_wb = openpyxl.load_workbook(P)
fmt_ws = fmt_wb['OMC']
hal = fmt_ws.cell(5, 9).alignment.horizontal
brd = fmt_ws.cell(5, 9).border.bottom.style
fmt_wb.close()
check("T10 hizalama üst satırla eşitlendi (center), kenarlık korundu",
      hal == 'center' and brd == 'thin', f"halign={hal!r} border={brd!r}")

# --- T11: İL boş gönderildi → geçmiş kayıtlardan tamamlanıp yazılmalı ---
res = api.add_omc_report_entry({
    'site_name': 'SITE_A', 'il': '',
    'alarm_tipi': 'KAPI AÇIK',
    'alarm_tarih': '5.10.2026', 'alarm_saat': '10:00',
    'bildirim_tarih': '5.10.2026', 'bildirim_saat': '10:00',
    'mudahale_tarih': '', 'mudahale_saat': '',
    'personel': 'P9', 'aciklama': 'IL fallback test'})
api._omc_write_queue.join()
rows = read_rows()
new_ils = [rows[r][0] for r in range(2, 7) if rows.get(r) and str(rows[r][1] or '') == 'SITE_A']
check("T11 İL boş geldi ama yazıldı (geçmiş kayıtlardan)",
      res.get('success') and any(str(x or '').strip() == 'ANTALYA' for x in new_ils),
      f"IL değerleri={new_ils!r} hata={res.get('error')}")

# --- T12: COM — hedef satır 4 SOLDA hizalalı + kenarlıksız; üst satır 3 (SITE_B, açık)
#        ortalama + kenarlık alınmalı, satır 3 değil 4'e yazılmalı
#        (bu blok BAĞIMSIZ: dosya temel başlangıca getir, cache senkronize edilir)
import openpyxl
import pythoncom as _pc, win32com.client as _wc
_pc.CoInitialize()
_excel2 = None; _wb2 = None
try:
    # --- temel durumu kur (BAĞIMSIZ: 3 satır, hedef=4, üstümüz=3 ortak) ---
    wb = openpyxl.Workbook()
    wsv = wb.active
    wsv.title = 'OMC'
    wsv.append(HEADERS)
    # row2: veri
    wsv.append(['ANTALYA', 'SITE_A', 'A', 'KAPI AÇIK', '01.10.2026', '08:00',
                '01.10.2026', '08:05', '01.10.2026', '12:00', 'P1', 'tamam', '', '', '', '', '05.10.2026', '09:00', '', ''])
    # row3: veri
    wsv.append(['BURDUR', 'SITE_B', 'B', 'KAPI AÇIK', '02.10.2026', '09:00',
                '02.10.2026', '09:05', '02.10.2026', '09:00', 'P2', 'devam', '', '', '', '', '05.10.2026', '09:00', '', ''])
    # row4: veri
    wsv.append(['ANTALYA', 'SITE_A', 'A', 'KAPI AÇIK', '05.10.2026', '11:00',
                '05.10.2026', '11:05', '', '', 'P3', 'sahada', '', '', '05.10.2026', '09:00', '', ''])
    for _r in (2, 3):  # üst satırlar: ortalı + kenarlıklı (referans)
        for _c in (9, 10, 15, 16):
            wsv.cell(_r, _c).alignment = CENTERED_BORDERED
            wsv.cell(_r, _c).border = BOX
    wb.save(P)
    wb.close()

    try:
        _excel2 = _wc.GetActiveObject('Excel.Application')
        _owned2 = False
    except Exception:
        _excel2 = _wc.DispatchEx('Excel.Application')
        _owned2 = True
    _excel2.Visible = False
    _wb2 = _excel2.Workbooks.Open(P)
    _ws = _wb2.Worksheets(1)
    api.load_omc_report_data()  # cache'yi dosyanın güncel haline senkronize et

    # hedef satır 4: Solda hizalalı + kenarlıksız (üst satır 3'dan alınmalı)
    _ws.Cells(4, 9).HorizontalAlignment = -4131
    _ws.Cells(4, 9).Borders(9).LineStyle = -4142
    api._execute_omc_disk_write('close_site_entry', {
        'row_index': 4, 'site_name': 'SITE_A',
        'cikis_tarih': '8.10.2026', 'cikis_saat': '22:45'})
    a4 = _ws.Cells(4, 9).HorizontalAlignment
    a4s = _ws.Cells(4, 10).HorizontalAlignment
    b4 = _ws.Cells(4, 9).Borders(9).LineStyle
    v4 = _ws.Cells(4, 9).Value
    check("T12a COM: doğru satır 4'e GERÇEK tarih yazıldı (satır 3 değil)",
          getattr(v4, 'year', None) == 2026 and getattr(v4, 'day', None) == 8
          and getattr(v4, 'month', None) == 10 and not isinstance(v4, str)
          and _ws.Cells(3, 9).Value == '02.10.2026',
          f"satır4={v4!r} (satır 3 bozulmadı: {_ws.Cells(3, 9).Value!r})")
    _fmt_d4 = str(_ws.Cells(4, 9).NumberFormat)
    _t4 = _ws.Cells(4, 10).Value
    # COM'a Value2 (seri sayı) yazıldığı için saat hücresi kesir (0,9479…) döner;
    # 22:45 = 22*3600+45*60 saniyenin güne oranıdır.
    _frac_2245 = (22 * 3600 + 45 * 60) / 86400.0
    _t4_ok = (getattr(_t4, 'hour', None) == 22 and getattr(_t4, 'minute', None) == 45) or (
        isinstance(_t4, (int, float)) and abs(float(_t4) - _frac_2245) < 1e-6)
    check("T12d COM: tarih/saat biçimi + GERÇEK saat değeri",
          appmod._is_date_format(_fmt_d4) and bool(_t4_ok),
          f"fmt={_fmt_d4!r} saat={_t4!r}")
    check("T12c COM: eski değer kalmadı (satır 3 değişmedi)", _ws.Cells(3, 9).Value == '02.10.2026')
    check("T12b COM: hizalama ortalandı (-4108), kenarlık korundu",
          a4 == -4108 and a4s == -4108 and b4 == 1,
          f"tar={a4} saat={a4s} kenarlik={b4}")
except Exception:
    import traceback; traceback.print_exc()
    check("COM ek blok hatası", False)
finally:
    try:
        if _wb2 is not None:
            _wb2.Close(SaveChanges=False)
    except Exception:
        pass
    try:
        if _excel2 is not None and '_owned2' in dir() and _owned2:
            _excel2.Quit()
    except Exception:
        pass

wb_chk = openpyxl.load_workbook(P, data_only=True)
_disk = wb_chk['OMC'].cell(4, 9).value
wb_chk.close()
check("T13 tarih diskte GERÇEK tarih olarak kaydedildi (AutoFilter çalışır)",
      getattr(_disk, 'year', None) == 2026 and getattr(_disk, 'day', None) == 8
      and not isinstance(_disk, str), repr(_disk))

# --- Girişler sekmesi: çıkışı girilmemiş (çalışması devam eden) kayıtlar ---
from datetime import datetime as _dt, timedelta as _td
TMP2 = tempfile.mkdtemp(prefix="omc_active_")
P2 = os.path.join(TMP2, 'omc_active_test.xlsx')


def build_active():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'OMC'
    ws.append(HEADERS)
    # row2: çıkış ALINMIŞ kayıt
    ws.append(['ANTALYA', 'SITE_DONE', 'A', 'KAPI AÇIK', '01.10.2026', '08:00',
               '01.10.2026', '08:05', '01.10.2026', '12:00', 'P1', 'bitti',
               '', '', '', '', '', ''])
    # row3: AÇIK kayıt (eski)
    ws.append(['ANTALYA', 'SITE_OPEN', 'A', 'MAINS', '02.10.2026', '09:00',
               '02.10.2026', '09:05', '', '', 'P2', 'devam',
               '', '', '', '', '', ''])
    # row4: AÇIK ve EN YENİ kayıt + jeneratör çalışıyor (start var, stop yok)
    ws.append(['ANTALYA', 'SITE_GEN', 'A', 'ENERJİ', '05.10.2026', '10:00',
               '05.10.2026', '10:05', '', '', 'P3', 'jeneratör devrede',
               '', 'J1', '05.10.2026', '10:10', '', ''])
    wb.save(P2)


build_active()
api2 = appmod.Api()
api2._omc_report_path = P2
_load2 = api2.load_omc_report_data()
active = api2.get_omc_report_info()
_active_list = active.get('active_entries') or []
check("T14 Girişler: çıkışı girilmemiş kayıtlar listelenir, çıkışı olan listelenmez",
      [a['site_name'] for a in _active_list] == ['SITE_GEN', 'SITE_OPEN']
      and active.get('active_entries_count') == 2,
      f"{[a['site_name'] for a in _active_list]}")
check("T15 Girişler: en yeni kayıt üstte + giriş zamanı ve açık süre dolu",
      bool(_active_list) and _active_list[0].get('entry_dt') == '05.10.2026 10:00'
      and bool(_active_list[0].get('elapsed'))
      and _active_list[1].get('entry_dt') == '02.10.2026 09:00',
      f"{_active_list[0].get('entry_dt')!r} · {_active_list[0].get('elapsed')!r}")
check("T16 Girişler: çalışan jeneratör kaydı is_running=True (butonda Durdur çıkar)",
      _active_list[0].get('is_running') is True
      and _active_list[1].get('is_running') is False,
      f"{[_a.get('is_running') for _a in _active_list]}")
_close = api2.close_site_entry('SITE_OPEN', 3, '10.10.2026', '14:30')
api2._omc_write_queue.join()
_names_after = [a['site_name'] for a in ((_close.get('info') or {}).get('active_entries') or [])]
check("T17 çıkış girilen kayıt Girişler listesinden düşer",
      _names_after == ['SITE_GEN'], f"{_names_after}")
check("T18 giriş zamanı: ALARM yoksa BİLDİRİM'e düşer, bozuk veri None, süre metni doğru",
      appmod.omc_entry_datetime({'alarm_tarih': '', 'alarm_saat': '',
                                 'bildirim_tarih': '05.10.2026', 'bildirim_saat': '09:05'})
      == _dt(2026, 10, 5, 9, 5)
      and appmod.omc_entry_datetime({'alarm_tarih': '05.10.2026', 'alarm_saat': 'bozuk'}) is None
      and appmod.format_elapsed_tr(_td(days=2, hours=3)) == '2 gün 3 sa'
      and appmod.format_elapsed_tr(_td(hours=4, minutes=12)) == '4 sa 12 dk'
      and appmod.format_elapsed_tr(_td(minutes=35)) == '35 dk'
      and appmod.format_elapsed_tr(_td(minutes=-5)) == '')

failed = [x for x in results if not x[1]]
print(f"\nSONUC: {len(results)-len(failed)}/{len(results)} PASS")
sys.exit(1 if failed else 0)
