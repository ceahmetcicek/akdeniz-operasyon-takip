"""Doğrulama: OMC raporuna tarih/saat yazımı — Excel'in Ctrl+; / Ctrl+Shift+;
kısayollarıyla yazılmış gibi (GERÇEK değer + gg.aa.yyyy / ss:dd biçimi).

Neden: kullanıcı "saat ve tarih formatlarını tam doğru yapmıyor, jen start stop
için de aynı; Ctrl+. / Ctrl+Shift+, gibi çalışsın ama formül/format gibi bişi
oluyor" dedi. Kök nedenler:
  1) Üst satırdan kopyalanan BİRLEŞİK biçim (gg.aa.yyyy ss:dd) saat hücresinde
     tutulduğu için 14:30 değeri "30.12.1899 14:30" olarak görünüyordu.
  2) Ay-önce biçim (m/d/yyyy) tarihi 11/7/2026 gibi yazıyordu.
  3) Metin biçimli (@) hücrede değer sayı (0,604 / 46333) olarak kalıyordu.
  4) 1904 tarih sistemli çalışma kitaplarında tarih 1462 gün kayıyordu.
Çözüm: biçim tarih/saat için uygun değilse dd.mm.yyyy / hh:mm'e sabitlenir ve
değer Value2 seri sayı olarak yazılır (metin değil).

Kapsam:
  A) Metin/seri ayrıştırma    B) Biçim kararı    C) Sahte COM hücresi (1904 dahil)
  D) Gerçek dosya: add_entry / close_site_entry / stop_generator
  E) Arayüz: Ctrl+. / Ctrl+Shift+, kısayolu form alanlarında tanımlı
"""
import os
import sys
import tempfile
import datetime as dt

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))

import openpyxl
import omc_excel as ox
import app as appmod

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)


def _is_day(v, y, m, d):
    return (getattr(v, 'year', None) == y and getattr(v, 'month', None) == m
            and getattr(v, 'day', None) == d)


def _is_time(v, hh, mm):
    return (getattr(v, 'hour', None) == hh and getattr(v, 'minute', None) == mm
            and not isinstance(v, str))


# ============================ A) AYRIŞTIRMA ============================
check("A1 '7.11.2026' → 07.11.2026", ox.parse_date_cell('7.11.2026') == dt.date(2026, 11, 7),
      repr(ox.parse_date_cell('7.11.2026')))
check("A2 '07.11.26' (iki haneli yıl) → 2026", ox.parse_date_cell('07.11.26') == dt.date(2026, 11, 7),
      repr(ox.parse_date_cell('07.11.26')))
check("A3 '2026-11-07' (ISO) → 07.11.2026", ox.parse_date_cell('2026-11-07') == dt.date(2026, 11, 7))
check("A4 '07.11.2026 14:30' → yalnız tarih", ox.parse_date_cell('07.11.2026 14:30') == dt.date(2026, 11, 7),
      repr(ox.parse_date_cell('07.11.2026 14:30')))
_serial = ox._excel_date_serial(dt.date(2026, 11, 7))
check("A5 Excel seri sayısı → tarih", ox.parse_date_cell(_serial) == dt.date(2026, 11, 7),
      f"seri={_serial}")
check("A6 '30.02.2026' geçersiz → None", ox.parse_date_cell('30.02.2026') is None)
check("A7 '14:30' → 14:30", ox.parse_time_cell('14:30') == dt.time(14, 30))
check("A8 '14.30' (Türk yazımı) → 14:30", ox.parse_time_cell('14.30') == dt.time(14, 30))
check("A9 '9.5' → 09:05", ox.parse_time_cell('9.5') == dt.time(9, 5), repr(ox.parse_time_cell('9.5')))
check("A10 '1430' → 14:30", ox.parse_time_cell('1430') == dt.time(14, 30))
check("A11 '930' → 09:30", ox.parse_time_cell('930') == dt.time(9, 30))
check("A12 '07.11.2026 14:30' → yalnız saat", ox.parse_time_cell('07.11.2026 14:30') == dt.time(14, 30),
      repr(ox.parse_time_cell('07.11.2026 14:30')))
check("A13 Excel kesri 0,604166 → 14:30", ox.parse_time_cell(0.6041666667) == dt.time(14, 30),
      repr(ox.parse_time_cell(0.6041666667)))
check("A14 '25:00' geçersiz → None", ox.parse_time_cell('25:00') is None)

# ============================ B) BİÇİM KARARI ============================
check("B1 'gg.aa.yyyy ss:dd' tarih için UYGUN DEĞİL (saat kodu var)",
      not ox._date_format_ok('gg.aa.yyyy ss:dd'))
check("B2 'gg.aa.yyyy ss:dd' saat için UYGUN DEĞİL (tarih kodu var)",
      not ox._time_format_ok('gg.aa.yyyy ss:dd'))
check("B3 ay-önce 'm/d/yyyy' tarih için UYGUN DEĞİL", not ox._date_format_ok('m/d/yyyy'))
check("B4 'gg.aa.yyyy' ve 'dd.mm.yyyy' tarih için uygun",
      ox._date_format_ok('gg.aa.yyyy') and ox._date_format_ok('dd.mm.yyyy'))
check("B5 'ss:dd' ve 'h:mm' saat için uygun",
      ox._time_format_ok('ss:dd') and ox._time_format_ok('h:mm'))
check("B6 metin biçimi '@' ve 'General' ikisine de uygun değil",
      not ox._date_format_ok('@') and not ox._time_format_ok('@')
      and not ox._date_format_ok('General') and not ox._time_format_ok('General'))


# ==================== C) SAHTE COM HÜCRESİ (Excel kapalı) ====================
class _Parent:
    Date1904 = False


class _Ws:
    Parent = _Parent()


class FakeCell:
    """Excel COM hücresinin tarih/saat için kullandığımız yüzeyi."""
    Worksheet = _Ws()

    def __init__(self, fmt):
        self.NumberFormat = fmt
        self.Value2 = None
        self.Value = None
        self.cleared = False

    def ClearContents(self):
        self.cleared = True


c = FakeCell('gg.aa.yyyy ss:dd')
ox._com_set_cell_value(c, '7.11.2026', 'date')
check("C1 birleşik biçimli hücreye tarih → biçim dd.mm.yyyy'e sabitlendi",
      c.NumberFormat == ox.DEFAULT_DATE_FORMAT, c.NumberFormat)
check("C2 değer Excel seri sayısı olarak yazıldı (metin değil)",
      isinstance(c.Value2, float) and c.Value2 == ox._excel_date_serial(dt.date(2026, 11, 7)),
      repr(c.Value2))

c2 = FakeCell('gg.aa.yyyy ss:dd')
ox._com_set_cell_value(c2, '14.30', 'time')
check("C3 birleşik biçimli hücreye saat → biçim ss:dd'e sabitlendi (1899 kayması yok)",
      c2.NumberFormat == ox.DEFAULT_TIME_FORMAT, c2.NumberFormat)
check("C4 saat değeri günün kesri (0,604166) olarak yazıldı",
      isinstance(c2.Value2, float) and abs(c2.Value2 - 0.6041666667) < 1e-6, repr(c2.Value2))

c3 = FakeCell('@')
ox._com_set_cell_value(c3, '08:05', 'time')
check("C5 metin (@) biçimli hücrede saat biçimi düzeltildi", c3.NumberFormat == 'hh:mm', c3.NumberFormat)

c4 = FakeCell('m/d/yyyy')
ox._com_set_cell_value(c4, '07.11.2026', 'date')
check("C6 ay-önce biçim düzeltildi (11/7/2026 görünmesin)", c4.NumberFormat == 'dd.mm.yyyy', c4.NumberFormat)

c5 = FakeCell('d mmmm yyyy')
ox._com_set_cell_value(c5, '07.11.2026', 'date')
check("C7 kullanıcının gün-önce özel biçimi KORUNDU", c5.NumberFormat == 'd mmmm yyyy', c5.NumberFormat)


class _Parent1904:
    Date1904 = True


class _Ws1904:
    Parent = _Parent1904()


class FakeCell1904(FakeCell):
    Worksheet = _Ws1904()


c6 = FakeCell1904('@')
ox._com_set_cell_value(c6, '07.11.2026', 'date')
check("C8 1904 tarih sistemli kitapta seri 1462 gün kaydırıldı",
      c6.Value2 == ox._excel_date_serial(dt.date(2026, 11, 7), date1904=True),
      f"{c6.Value2} (normal={ox._excel_date_serial(dt.date(2026, 11, 7))})")

# --- Türkçe Excel: COM biçimi YEREL kod okur ('dd.mm.yyyy' → "00.mm.2026") ---
class _TrLangSettings:
    @staticmethod
    def LanguageID(_which):
        return 1055          # tr-TR


class _TrApp:
    LanguageSettings = _TrLangSettings


class _TrParent:
    Date1904 = False
    Parent = _TrApp()


class _FakeRange:
    def __init__(self, fmts):
        self.NumberFormat = tuple((f,) for f in fmts)


class _TrWs:
    Parent = _TrParent()

    def __init__(self, col_formats=None):
        self._fmts = col_formats or {}

    def Cells(self, row, col):
        return (int(row), int(col))

    def Range(self, c1, c2):
        (r1, col), (_r2, _c) = c1, c2
        fmts = self._fmts.get(col, [])
        return _FakeRange(fmts[r1 - 2:r1 - 2 + (c2[0] - r1 + 1)])


class TrCell(FakeCell):
    def __init__(self, fmt, ws=None, row=1, col=1):
        super().__init__(fmt)
        self.Worksheet = ws or _TrWs()
        self.Row = row
        self.Column = col


tr1 = TrCell('@')
ox._com_set_cell_value(tr1, '07.11.2026', 'date')
check("C9 Türkçe Excel'de COM tarih biçimi YEREL koda sabitlendi (00.mm.2026 olmasın)",
      tr1.NumberFormat == 'gg.aa.yyyy', tr1.NumberFormat)

tr2 = TrCell('@')
ox._com_set_cell_value(tr2, '14:33', 'time')
check("C10 Türkçe Excel'de COM saat biçimi 'ss:dd' (hh:mm harfleri görünmesin)",
      tr2.NumberFormat == 'ss:dd', tr2.NumberFormat)

tr3 = TrCell('@', ws=_TrWs({6: ['@', 'gg.aa.yyyy', 'ss:dd;@']}), row=5, col=6)
ox._com_set_cell_value(tr3, '09:05', 'time')
check("C11 bozuk hücrede son geçerli biçim üst satırlardan bulundu (zincir kırıldı)",
      tr3.NumberFormat == 'ss:dd;@', tr3.NumberFormat)

# ================== D) GERÇEK DOSYA (openpyxl yolu) ==================
HEADERS = ['İL', 'SITE NAME', 'OMC NÖBETÇİSİ', 'KAPI AÇIK', 'ALARM TARİHİ', 'ALARM SAATİ',
           'BİLDİRİM TARİHİ', 'ALARM SAATİ', 'MÜDAHALE TARİHİ', 'MÜDAHALE SAATİ', 'PERSONEL',
           'YAPILAN İŞLEM AÇIKLAMA', 'ENVANTER', 'J SERI NO', 'J START TARİHİ', 'J START SAATİ',
           'J STOP TARİHİ', 'J STOP  SAATİ']

TMP = tempfile.mkdtemp(prefix="omc_dt_")
P = os.path.join(TMP, 'omc_datetime_test.xlsx')

wb = openpyxl.Workbook()
ws = wb.active
ws.title = 'OMC'
ws.append(HEADERS)
# Satır 2: açık kayıt — jeneratör çalışıyor; müdahale ve J STOP boş.
# Biçimler bilerek "kötü": müdahale ve J STOP hücreleri BİRLEŞİK (gg.aa.yyyy ss:dd).
ws.append(['ANTALYA', 'SITE_A', 'A', 'KAPI AÇIK', '01.11.2026', '08:00',
           '01.11.2026', '08:05', None, None, 'P1', 'jen bağlandı', '', '',
           '01.11.2026', '09:30', None, None])
ws.cell(2, 5).number_format = 'gg.aa.yyyy'
ws.cell(2, 6).number_format = 'ss:dd'
ws.cell(2, 7).number_format = 'gg.aa.yyyy'
ws.cell(2, 8).number_format = 'ss:dd'
for _c in (9, 10, 17, 18):
    ws.cell(2, _c).number_format = 'gg.aa.yyyy ss:dd'     # birleşik → düzeltilmeli
ws.cell(2, 15).number_format = 'gg.aa.yyyy'
ws.cell(2, 16).number_format = 'ss:dd'
ws.cell(2, 16).value = dt.time(9, 30)
wb.save(P)

api = appmod.Api()
api._omc_report_path = P


def reload_ws():
    wb2 = openpyxl.load_workbook(P)
    return wb2, wb2['OMC']


# --- D1: add_entry (rapora yeni satır) ---
api._execute_omc_disk_write('add_entry', {'entry_data': {
    'il': 'ANTALYA', 'site_name': 'SITE_B', 'omc_nobetci': 'A', 'alarm_tipi': 'KAPI AÇIK',
    'alarm_tarih': '7.11.2026', 'alarm_saat': '9.5',
    'bildirim_tarih': '07.11.2026 09:10', 'bildirim_saat': '09:10',
    'mudahale_tarih': '07.11.26', 'mudahale_saat': '930',
    'personel': 'P2', 'aciklama': 'kontrol',
    'j_start_tarih': '07.11.2026', 'j_start_saat': '10:00',
    'j_stop_tarih': '07.11.2026', 'j_stop_saat': '11:45',
}})

wb2, ws2 = reload_ws()
row2 = 3
vals = {c: ws2.cell(row2, c).value for c in range(1, 19)}
fmts = {c: ws2.cell(row2, c).number_format for c in range(1, 19)}
check("D1 yeni satır ilk boş satıra yazıldı (satır 3)", vals[2] == 'SITE_B', repr(vals[2]))
check("D2 alarm tarihi GERÇEK tarih + gün-önce biçim korundu",
      _is_day(vals[5], 2026, 11, 7) and ox._date_format_ok(fmts[5]),
      f"{vals[5]!r} / {fmts[5]}")
check("D3 alarm saati GERÇEK saat + yalnız-saat biçimi ('9.5' → 09:05)",
      _is_time(vals[6], 9, 5) and ox._time_format_ok(fmts[6]), f"{vals[6]!r} / {fmts[6]}")
check("D4 bildirim tarihi (metinde saat vardı) doğru ayrıştı",
      _is_day(vals[7], 2026, 11, 7) and ox._date_format_ok(fmts[7]), f"{vals[7]!r} / {fmts[7]}")
check("D5 müdahale tarihi iki haneli yıl + birleşik biçimden kurtarıldı",
      _is_day(vals[9], 2026, 11, 7) and fmts[9] == 'dd.mm.yyyy', f"{vals[9]!r} / {fmts[9]}")
check("D6 müdahale saati '930' → 09:30 ve birleşik biçim düzeltildi",
      _is_time(vals[10], 9, 30) and fmts[10] == 'hh:mm', f"{vals[10]!r} / {fmts[10]}")
check("D7 J START tarih/saat doğru",
      _is_day(vals[15], 2026, 11, 7) and _is_time(vals[16], 10, 0)
      and ox._date_format_ok(fmts[15]) and ox._time_format_ok(fmts[16]),
      f"{vals[15]!r},{vals[16]!r} / {fmts[15]},{fmts[16]}")
check("D8 J STOP tarih/saat doğru",
      _is_day(vals[17], 2026, 11, 7) and _is_time(vals[18], 11, 45)
      and fmts[17] == 'dd.mm.yyyy' and fmts[18] == 'hh:mm',
      f"{vals[17]!r},{vals[18]!r} / {fmts[17]},{fmts[18]}")
check("D9 tarih/saat hücreleri METİN değil (AutoFilter/sıralama çalışır)",
      not any(isinstance(vals[c], str) for c in (5, 6, 7, 8, 9, 10, 15, 16, 17, 18)),
      f"tipler={ {c: type(vals[c]).__name__ for c in (5, 6, 9, 10, 17, 18)} }")
wb2.close()

# --- D1b: ikinci ALARM SAATİ (bildirim saati) sütunu biçimsizse ilk sütunun biçimini alır ---
# Kullanıcı: "alarm tarihinden sonraki ilk alarm saatinde sıkıntı yok, ikinci alarm
# saatinde yani bildirim tarihinden sonrakinde bozulma" (harf/##### görünümü).
P2 = os.path.join(TMP, 'omc_bildirim_fmt.xlsx')
wb = openpyxl.Workbook()
ws = wb.active
ws.title = 'OMC'
ws.append(HEADERS)
ws.append(['ANTALYA', 'SITE_A', 'A', 'KAPI AÇIK', '01.11.2026', '08:00',
           '01.11.2026', '08:05', None, None, 'P1', 'kontrol', '', '', '', '', '', ''])
ws.cell(2, 6).number_format = 'ss:dd'   # ilk ALARM SAATİ: kullanıcıda doğru görünen biçim
ws.cell(2, 8).number_format = '@'       # ikinci ALARM SAATİ: metin biçimi (bozuk)
wb.save(P2)

api2 = appmod.Api()
api2._omc_report_path = P2
api2._execute_omc_disk_write('add_entry', {'entry_data': {
    'site_name': 'SITE_B', 'alarm_tarih': '07.11.2026', 'alarm_saat': '09:05',
    'bildirim_tarih': '07.11.2026', 'bildirim_saat': '09:10', 'personel': 'P2',
}})
wb3 = openpyxl.load_workbook(P2)
ws3 = wb3['OMC']
check("D1b ikinci ALARM SAATİ biçimi ilk sütundan (ss:dd) alındı, hh:mm/@ kalmadı",
      ws3.cell(3, 8).number_format == ws3.cell(3, 6).number_format == 'ss:dd',
      f"{ws3.cell(3, 6).number_format!r} / {ws3.cell(3, 8).number_format!r}")
check("D1c ikinci ALARM SAATİ değeri gerçek saat 09:10 (metin değil)",
      _is_time(ws3.cell(3, 8).value, 9, 10), repr(ws3.cell(3, 8).value))
check("D1d ilk ALARM SAATİ 09:05 bozulmadı", _is_time(ws3.cell(3, 6).value, 9, 5),
      repr(ws3.cell(3, 6).value))
wb3.close()

# --- D2: close_site_entry (MÜDAHALE) ---
api._execute_omc_disk_write('close_site_entry', {
    'row_index': 2, 'site_name': 'SITE_A',
    'cikis_tarih': '7.11.2026', 'cikis_saat': '14.30'})
wb2, ws2 = reload_ws()
check("D10 MÜDAHALE tarihi satır 2'ye gerçek tarih olarak yazıldı",
      _is_day(ws2.cell(2, 9).value, 2026, 11, 7)
      and ws2.cell(2, 9).number_format == 'dd.mm.yyyy',
      f"{ws2.cell(2, 9).value!r} / {ws2.cell(2, 9).number_format}")
check("D11 MÜDAHALE saati 14:30 (birleşik biçim '1899' tarihi üretmez)",
      _is_time(ws2.cell(2, 10).value, 14, 30)
      and ws2.cell(2, 10).number_format == 'hh:mm',
      f"{ws2.cell(2, 10).value!r} / {ws2.cell(2, 10).number_format}")
check("D12 mevcut ALARM hücreleri bozulmadı",
      ws2.cell(2, 5).value == '01.11.2026' and ws2.cell(2, 6).value == '08:00',
      f"{ws2.cell(2, 5).value!r},{ws2.cell(2, 6).value!r}")
wb2.close()

# --- D3: stop_generator (J STOP) ---
api._execute_omc_disk_write('stop_generator', {
    'row_index': 2, 'site_name': 'SITE_A',
    'stop_tarih': '7.11.2026', 'stop_saat': '16:05'})
wb2, ws2 = reload_ws()
check("D13 J STOP tarihi/saati çalışan jeneratör satırına yazıldı",
      _is_day(ws2.cell(2, 17).value, 2026, 11, 7) and _is_time(ws2.cell(2, 18).value, 16, 5),
      f"{ws2.cell(2, 17).value!r},{ws2.cell(2, 18).value!r}")
check("D14 J STOP biçimleri gg.aa.yyyy / ss:dd",
      ws2.cell(2, 17).number_format == 'dd.mm.yyyy'
      and ws2.cell(2, 18).number_format == 'hh:mm',
      f"{ws2.cell(2, 17).number_format},{ws2.cell(2, 18).number_format}")
check("D15 J START (dokunulmaması gereken) bozulmadı",
      ws2.cell(2, 15).value == '01.11.2026' and _is_time(ws2.cell(2, 16).value, 9, 30),
      f"{ws2.cell(2, 15).value!r},{ws2.cell(2, 16).value!r}")
wb2.close()

# ===================== E) ARAYÜZ KISAYOLLARI =====================
_js = open('src/app.js', encoding='utf-8').read()
_html = open('index.html', encoding='utf-8').read()
check("E1 OMC form tarih/saat alanları için kısayol tanımlı",
      'omc-form-(alarm|bildirim|mudahale|j-start|j-stop)-(tar|saat)' in _js)
check("E2 Ctrl+. / Ctrl+Shift+, tuşları yakalanıyor (keydown + Period/Comma)",
      "e.code === 'Period' || e.code === 'Comma'" in _js
      and "addEventListener('keydown'" in _js)
check("E3 tarih alanına gg.aa.yyyy, saat alanına ss:dd damgası",
      "padStart(2, '0')" in _js and "omcNowStamp(m[2])" in _js)
check("E4 formda kısayol ipucu var", 'Ctrl+Shift+,' in _html and 'Ctrl+.' in _html)

# ============================ SONUÇ ============================
_p = sum(1 for _n, ok in results if ok)
print(f"SONUC: {_p}/{len(results)} PASS")
sys.exit(0 if _p == len(results) else 1)
