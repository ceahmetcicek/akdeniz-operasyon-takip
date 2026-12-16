# -*- coding: utf-8 -*-
"""OMC raporu Excel yazma yardımcıları: COM / openpyxl hücre, tarih-saat ve biçim işlemleri."""

from datetime import datetime
import datetime as _dtlib
import re
import logging_config
logger = logging_config.get_logger(__name__)


def _is_open_generator_row(start_tarih, start_saat, stop_tarih, stop_saat):
    """Açık jeneratör satırı: J START dolu, J STOP tarih VE saat ikisi de boş.

    Okuma (is_running) ve yazma (hedef satır seçimi) aynı kuralı kullanır.
    Yalnız J STOP SAATİ'ne bakılınca yarım/junk stop girilmiş satırlar
    "açık" sayılıyor ve yanlış jeneratörün satırına yazılıyordu.
    """
    has_start = bool(str(start_tarih or '').strip() or str(start_saat or '').strip())
    has_stop = bool(str(stop_tarih or '').strip() or str(stop_saat or '').strip())
    return has_start and not has_stop


def _com_set_cell_text(cell, value):
    """Assign a cell via COM without Excel auto-converting the string
    (e.g. '15:45' -> 0.65625 time serial, '05.10.2026' -> date serial).
    The original NumberFormat is always restored so borders/alignment/format
    stay exactly as the user had them — only the text value changes."""
    s = str(value)
    if s == '':
        try:
            cell.ClearContents()
        except Exception:
            pass
        return
    original_fmt = None
    try:
        original_fmt = cell.NumberFormat
    except Exception:
        pass
    cell.Value = s
    got = cell.Value
    if not (isinstance(got, str) and got == s):
        # Excel metni otomatik çevirdi → geçici olarak metin formatına yaz,
        # sonra orijinal biçimi geri koy (değer metin kalır, biçim değişmez).
        cell.NumberFormat = '@'
        cell.Value = s
        if original_fmt is not None:
            try:
                cell.NumberFormat = original_fmt
            except Exception:
                pass


# --- Tarih/saat alanları: GERÇEK Excel değeri (seri) olarak yazılır ---------
# Metin yazıldığında Excel AutoFilter/sıralama o metni tarih saymaz ve
# kullanıcının Ctrl+; (tarih) / Ctrl+Shift+; (saat) ile girdiği gerçek
# tarih/saat değerleriyle karışık tip oluşur ("filtreyi bozuyor").
DATE_FIELD_KEYS = frozenset((
    'alarm_tarih', 'bildirim_tarih', 'mudahale_tarih',
    'j_start_tarih', 'j_stop_tarih', 'cikis_tarih', 'stop_tarih',
    'giris_tarih',
))
TIME_FIELD_KEYS = frozenset((
    'alarm_saat', 'bildirim_saat', 'mudahale_saat',
    'j_start_saat', 'j_stop_saat', 'cikis_saat', 'stop_saat',
    'giris_saat',
))
DEFAULT_DATE_FORMAT = 'dd.mm.yyyy'
DEFAULT_TIME_FORMAT = 'hh:mm'

# DİKKAT: Excel iki farklı dilde biçim kodu okur.
#  • Dosyaya (openpyxl numFmt) İNGİLİZCE kod yazılır: 'dd.mm.yyyy', 'hh:mm'.
#  • COM `cell.NumberFormat` ise YEREL kod ister: Türkçe Excel'de 'dd.mm.yyyy'
#    ataması "00.mm.2026" (gün=dakika, ay=harf), 'hh:mm' ise "hh:mm" harfleri
#    olarak görünür. Bu yüzden COM varsayılanı dil koduna göre seçilir.
_COM_LOCALE_FORMATS = {
    1055: ('gg.aa.yyyy', 'ss:dd'),      # tr-TR
}

# Biçimi bozuk (metin "@" / General / tarih+saat birleşik) bir tarih-saat hücresine
# yazarken önce AYNI SATIRDAKİ KARDEŞ sütunun biçimi kullanılır: kullanıcının
# raporunda "ALARM SAATİ" doğru görünüyorsa "BİLDİRİM TARİHİ"nden sonraki
# "ALARM SAATİ" de birebir aynı görünür (Excel'in diline göre 'ss:dd' mi 'hh:mm'
# mi geçerli olduğu tahmin edilmez, çalışan sütundan kopyalanır).
# Yalnız BİLDİRİM alanları: raporun "ikinci ALARM SAATİ" sütunu budur
# (MÜDAHALE / J STOP kendi varsayılanlarına göre düzeltilmeye devam eder).
REFERENCE_FORMAT_KEY = {
    'bildirim_tarih': 'alarm_tarih',
    'bildirim_saat': 'alarm_saat',
}


def _coerce_format(fmt, kind):
    """Biçim bu tür için uygun mu? Uygunsa aynen, değilse '' döner."""
    fmt = str(fmt or '')
    ok = _date_format_ok(fmt) if kind == 'date' else _time_format_ok(fmt)
    return fmt if ok else ''
EXCEL_EPOCH = _dtlib.date(1899, 12, 30)   # 1900 tarih sistemi: seri 1 = 01.01.1900
DATE_1904_OFFSET = 1462                   # 1904 sistemi (Mac kökenli dosyalar)

_RE_DATE_DMY = re.compile(r'^(\d{1,2})[./\-](\d{1,2})[./\-](\d{2}|\d{4})$')
_RE_DATE_YMD = re.compile(r'^(\d{4})[./\-](\d{1,2})[./\-](\d{1,2})$')
_RE_TIME_HMS = re.compile(r'^(\d{1,2})[:.](\d{1,2})(?:[:.](\d{1,2}))?$')

# Biçim kodları: 'yyyy' her iki dilde yıl; 'gg' Türkçe gün, 'ss' Türkçe saat.
# 'ss:dd' (TR) = saat:dakika, 'h:mm' (EN) = saat:dakika → ikisi de SAAT kodu.
_RE_FMT_YEAR = re.compile(r'y{2,4}', re.IGNORECASE)
_RE_FMT_CLOCK = re.compile(r'(?<![a-z])(?:h{1,2}|s{2})\s*[:.]', re.IGNORECASE)
_RE_FMT_AMPM = re.compile(r'[aApP]\.?[mM]\.?')


def _fmt_codes(fmt):
    """Excel biçim kodundan [..] bölümlerini, tırnak içi metni ve kaçışları atar.

    Böylece 'gg.aa.yyyy ss:dd' → 'gg.aa.yyyy ss:dd', '[$-tr-TR]ss:dd' → 'ss:dd',
    'dd.mm.yyyy" "ss:dd' → 'dd.mm.yyyy ss:dd' olur (biçim karşılaştırması sade kalır).
    """
    f = re.sub(r'\[[^\]]*\]|"[^"]*"', '', str(fmt or ''))
    return f.replace('\\', '').strip()


def _split_datetime_text(s):
    """'07.11.2026 14:30' / '2026-11-07T14:30:00' → ('07.11.2026', '14:30')."""
    s = str(s or '').strip().replace('T', ' ')
    if ' ' not in s:
        return s, ''
    first, rest = s.split(' ', 1)
    return first, rest.strip()


def _date_from_serial(value):
    """Excel seri sayısı (1899-12-30 = 0) → datetime.date; aralık dışıysa None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v < 1 or v > 2958465:      # 01.01.1900 – 31.12.9999
        return None
    try:
        return EXCEL_EPOCH + _dtlib.timedelta(days=int(v))
    except Exception:
        return None


def _time_from_serial(value):
    """Günün kesri (0.604166 = 14:30) → datetime.time."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v < 0 or v >= 1:
        return None
    secs = int(round(v * 86400))
    if secs >= 86400:
        secs -= 86400
    return _dtlib.time(secs // 3600, (secs % 3600) // 60, secs % 60)


def field_value_kind(key):
    """Alan adına göre yazım türü: 'date' | 'time' | 'text'."""
    k = str(key or '').strip().lower()
    if k in DATE_FIELD_KEYS:
        return 'date'
    if k in TIME_FIELD_KEYS:
        return 'time'
    return 'text'


def parse_date_cell(value):
    """Tarih metni / Excel serisi → datetime.date (çözülemezse None).

    Kabul edilenler: '5.10.2026', '05.10.2026', '07.11.26', '2026-10-05',
    '07.11.2026 14:30' (saat kısmı atılır), Excel seri sayısı (46333).
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, _dtlib.date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        d = _date_from_serial(value)
        if d is not None:
            return d
    s = str(value or '').strip()
    if not s:
        return None
    s, _rest = _split_datetime_text(s)
    m = _RE_DATE_DMY.match(s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:                      # '07.11.26' → 2026 (70 ve üstü 19xx)
            y += 2000 if y < 70 else 1900
    else:
        m = _RE_DATE_YMD.match(s)
        if not m:
            return None
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return _dtlib.date(y, mo, d)
    except ValueError:
        return None


def parse_time_cell(value):
    """Saat metni / Excel kesri → datetime.time (çözülemezse None).

    Kabul edilenler: '15:30', '15.30', '15:30:00', '1430', '930',
    '07.11.2026 14:30' (tarih kısmı atılır), Excel kesri (0.604166).
    """
    if isinstance(value, datetime):
        return value.time().replace(microsecond=0)
    if isinstance(value, _dtlib.time):
        return value.replace(microsecond=0)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _time_from_serial(value)
    s = str(value or '').strip()
    if not s:
        return None
    _dpart, tpart = _split_datetime_text(s)
    if tpart:
        s = tpart
    m = _RE_TIME_HMS.match(s)
    if m:
        hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    elif re.match(r'^\d{3,4}$', s):       # '930' → 09:30, '1430' → 14:30
        hh, mm, ss = int(s[:-2]), int(s[-2:]), 0
    else:
        return None
    if hh > 23 or mm > 59 or ss > 59:
        return None
    return _dtlib.time(hh, mm, ss)


def _is_date_format(fmt):
    """Excel biçimi tarih biçimi mi ('@'/General/hücre metin biçimi değil).

    Yıl ('yyyy', her iki dilde) ya da gün ('gg'/) kodu varsa tarih sayılır.
    """
    f = _fmt_codes(fmt)
    if not f or f.lower() in ('general', '@'):
        return False
    return bool(_RE_FMT_YEAR.search(f) or re.search(r'g{1,4}', f, re.IGNORECASE))


def _is_time_format(fmt):
    """Excel biçimi saat biçimi mi.

    'ss:dd' (TR: ss = saat) ve 'h:mm' (EN) ikisi de saat kodudur; AM/PM de sayılır.
    """
    f = _fmt_codes(fmt)
    if not f or f.lower() in ('general', '@'):
        return False
    return bool(_RE_FMT_CLOCK.search(f) or _RE_FMT_AMPM.search(f))


def _date_format_ok(fmt):
    """Hücreye tarih yazmak için biçim UYGUN mu: gün-önce tarih, saat kodu YOK.

    'gg.aa.yyyy' / 'dd.mm.yyyy' / 'd mmmm yyyy' ✓
    'm/d/yyyy' (ay önce → 11/7/2026) ve 'gg.aa.yyyy ss:dd' (tarih+saat → 00:00) ✗
    → uygun değilse dd.mm.yyyy uygulanır (Excel'de Ctrl+; davranışı).
    """
    f = _fmt_codes(fmt)
    if not f or f.lower() in ('general', '@'):
        return False
    if _RE_FMT_CLOCK.search(f) or _RE_FMT_AMPM.search(f):
        return False              # birleşik tarih+saat → 00:00 görünmesin
    if not _RE_FMT_YEAR.search(f):
        return False              # yıl kodu yok → tarih biçimi değil
    return f[:1].lower() in ('d', 'g')   # gün-önce (gg.aa.yyyy / dd.mm.yyyy)


def _time_format_ok(fmt):
    """Hücreye saat yazmak için biçim UYGUN mu: YALNIZ saat, tarih kodu YOK.

    'ss:dd' / 'h:mm' / 'h:mm:ss' ✓
    'gg.aa.yyyy ss:dd' ✗ → yoksa 14:30 değeri '30.12.1899 14:30' görünüyordu
    → uygun değilse hh:mm uygulanır (Excel'de Ctrl+Shift+; davranışı).
    """
    f = _fmt_codes(fmt)
    if not f or f.lower() in ('general', '@'):
        return False
    if _RE_FMT_YEAR.search(f) or re.search(r'g{1,4}', f, re.IGNORECASE):
        return False              # tarih kodu var → 1899 tarihi sızmasın
    if not (_RE_FMT_CLOCK.search(f) or _RE_FMT_AMPM.search(f)):
        return False
    return f[:1].lower() in ('h', 's')


def _excel_date_serial(d, date1904=False):
    """datetime.date → Excel seri numarası (gün sayısı; 1899-12-30 = 0).

    1904 tarih sistemli çalışma kitaplarında (Mac kökenli) seri 1462 gün kayar;
    bu düzeltilmezse 07.11.2026 dosyada 04.11.2022 olarak görünür.
    """
    days = float((d - EXCEL_EPOCH).days)
    return days + DATE_1904_OFFSET if date1904 else days


def _excel_time_serial(t):
    """datetime.time → Excel seri numarası (günün kesri)."""
    return (t.hour * 3600 + t.minute * 60 + t.second) / 86400.0


def _com_nearest_format_above(cell, kind, limit=200):
    """Aynı sütunda YUKARI doğru ilk UYGUN tarih/saat biçimini bulur.

    Bir satır bir kez bozuk biçimle yazıldıysa sonraki satırlar onu kopyalayıp
    hatayı sürdürüyordu; bu tarama zinciri kırar (tek COM okuması, 200 satır).
    """
    try:
        ws = cell.Worksheet
        row = int(cell.Row)
        col = int(cell.Column)
    except Exception:
        return ''
    top = max(2, row - int(limit))
    if row - 1 < top:
        return ''
    try:
        raw = ws.Range(ws.Cells(top, col), ws.Cells(row - 1, col)).NumberFormat
        fmts = _com_col_values(raw)
    except Exception:
        return ''
    for fmt in reversed(fmts):
        ok = _coerce_format(fmt, kind)
        if ok:
            return ok
    return ''


def _com_default_format(cell, kind):
    """COM için varsayılan biçim: Excel'in UI dili Türkçe ise YEREL kodlar."""
    try:
        lang = int(cell.Worksheet.Parent.Parent.LanguageSettings.LanguageID(2))
    except Exception:
        lang = 0
    date_fmt, time_fmt = _COM_LOCALE_FORMATS.get(lang, (DEFAULT_DATE_FORMAT,
                                                       DEFAULT_TIME_FORMAT))
    return date_fmt if kind == 'date' else time_fmt


def _com_set_cell_value(cell, value, kind='text', ref_cell=None):
    """Hücreye değer yazar; tarih/saat alanları GERÇEK Excel tarih/saat (seri)
    değeri olarak yazılır — böylece AutoFilter/sıralama doğru çalışır.

    Burada `Value` yerine `Value2` (çift duyarlıklı seri sayı) kullanılır:
    pywin32 `Value = datetime(...)` atamasında saat dilimi farkını uyguluyor
    (8.10.2026 → dosyada 7.10.2026 21:00 oluyordu); seri sayı bu dönüşümden
    etkilenmez. Biçim üst satırdan gelmiyorsa DD.MM.YYYY / HH:MM uygulanır.
    """
    if kind in ('date', 'time'):
        parsed = parse_date_cell(value) if kind == 'date' else parse_time_cell(value)
        if parsed is not None:
            try:
                try:
                    fmt = str(cell.NumberFormat or '')
                except Exception:
                    fmt = ''
                # Biçim tarih/saat için uygun değilse (metin, ay-önce, tarih+saat
                # birleşik) gg.aa.yyyy / ss:dd'e sabitlenir: Excel'in Ctrl+; ve
                # Ctrl+Shift+; ile yazdığı hücreyle birebir aynı görünüm.
                ok = _date_format_ok(fmt) if kind == 'date' else _time_format_ok(fmt)
                if not ok:
                    ref_fmt = ''
                    if ref_cell is not None:
                        try:
                            ref_fmt = _coerce_format(ref_cell.NumberFormat, kind)
                        except Exception:
                            ref_fmt = ''
                    if not ref_fmt:
                        # Üst satırlar da bozuksa son geçerli biçime kadar taranır
                        ref_fmt = _com_nearest_format_above(cell, kind)
                    cell.NumberFormat = ref_fmt or _com_default_format(cell, kind)
                date1904 = False
                try:
                    date1904 = bool(cell.Worksheet.Parent.Date1904)
                except Exception:
                    date1904 = False
                cell.Value2 = (_excel_date_serial(parsed, date1904) if kind == 'date'
                               else _excel_time_serial(parsed))
                return
            except Exception as e:
                logger.warning("Tarih/saat hücresi yazılamadı, metin olarak yazılıyor", extra={"value": str(value), "error": str(e)})
    _com_set_cell_text(cell, str(value if value is not None else '').strip())


def _openpyxl_set_cell_value(ws, row, col, value, kind='text', ref_col=None):
    """openpyxl karşılığı: tarih/saat gerçek Excel (seri) değeri olarak yazılır."""
    cell = ws.cell(row, col)
    if kind in ('date', 'time'):
        parsed = parse_date_cell(value) if kind == 'date' else parse_time_cell(value)
        if parsed is not None:
            fmt = str(cell.number_format or '')
            ok = _date_format_ok(fmt) if kind == 'date' else _time_format_ok(fmt)
            if not ok:
                ref_fmt = ''
                if ref_col:
                    try:
                        ref_fmt = _coerce_format(ws.cell(row, ref_col).number_format, kind)
                    except Exception:
                        ref_fmt = ''
                fmt = ref_fmt or (DEFAULT_DATE_FORMAT if kind == 'date'
                                  else DEFAULT_TIME_FORMAT)
            cell.value = parsed
            cell.number_format = fmt
            return
    cell.value = str(value if value is not None else '').strip()


def _com_col_values(raw):
    """Single-column Range.Value → flat value tuple.
    pywin32 returns a 2D tuple-of-rows ((v,), (v,), ...) for multi-cell ranges;
    without flattening every element looks non-empty and scans never match."""
    if raw is None:
        return ()
    if not isinstance(raw, tuple):
        return (raw,)
    flat = []
    for item in raw:
        if isinstance(item, tuple):
            flat.append(item[0] if item else None)
        else:
            flat.append(item)
    return tuple(flat)


def _com_row_values(raw):
    """Tek SATIR Range.Value → düz değer demeti (başlık satırını tek çağrıda okumak için).

    pywin32 çok hücreli aralıkları satır-satır tuple olarak verir; tek satırlık
    aralıkta ((v1, v2, ...),) gelir. Sürüme göre düz tuple da gelebilir; ikisi de
    aynı sonuca indirgenir. Beklenen uzunluk tutmazsa çağıran hücre bazlı yola düşer.
    """
    if raw is None:
        return ()
    if not isinstance(raw, tuple):
        return (raw,)
    flat = []
    for item in raw:
        if isinstance(item, tuple):
            flat.extend(item)
        else:
            flat.append(item)
    return tuple(flat)


def _com_header_row(ws, max_cols):
    """Başlık satırını TEK COM okumasıyla al.

    Eski yol sütun başına `ws.Cells(1, c).Value` çağırıyordu: 200 sütun ~0,54 s.
    Aralık okuması ~5 ms. Aralık okuması beklenen uzunlukta değilse eski yola düşer.
    """
    try:
        vals = _com_row_values(ws.Range(ws.Cells(1, 1), ws.Cells(1, max_cols)).Value)
        if len(vals) >= max_cols:
            return [str(v or '').strip() for v in vals[:max_cols]]
    except Exception:
        pass
    return [str(ws.Cells(1, c).Value or '').strip() for c in range(1, max_cols + 1)]


def _com_copy_cell_format(src, dst):
    """Copy a cell's full format via COM: number format, alignment (center/left/right),
    borders, font and fill — value writes stay format-neutral."""
    try:
        dst.NumberFormat = src.NumberFormat
    except Exception:
        pass
    try:
        dst.HorizontalAlignment = src.HorizontalAlignment
        dst.VerticalAlignment = src.VerticalAlignment
        dst.WrapText = src.WrapText
    except Exception:
        pass
    try:
        for edge in (7, 8, 9, 10, 13):  # left, top, bottom, right, diagonal
            sb = src.Borders(edge)
            db = dst.Borders(edge)
            ls = sb.LineStyle
            db.LineStyle = ls
            if ls is not None and ls != -4142:  # xlNone
                try:
                    db.Weight = sb.Weight
                except Exception:
                    pass
                try:
                    db.ColorIndex = sb.ColorIndex
                except Exception:
                    pass
    except Exception:
        pass
    try:
        sf = src.Font
        df = dst.Font
        df.Name = sf.Name
        df.Size = sf.Size
        df.Bold = sf.Bold
        df.Italic = sf.Italic
        df.Color = sf.Color
    except Exception:
        pass
    try:
        dst.Interior.Pattern = src.Interior.Pattern
        dst.Interior.Color = src.Interior.Color
    except Exception:
        pass


# Biçim özellik grupları (aralık kopyası başarısız olursa yalnız bu gruplar
# hücre bazında tekrar edilir — tüm biçimi yeniden kopyalamak ~114 ms/hücre).
_COM_FMT_NUM = 'number_format'
_COM_FMT_ALIGN = 'alignment'
_COM_FMT_BORDER = 'borders'
_COM_FMT_FONT = 'font'
_COM_FMT_FILL = 'fill'
_COM_FMT_ALL = (_COM_FMT_NUM, _COM_FMT_ALIGN, _COM_FMT_BORDER, _COM_FMT_FONT, _COM_FMT_FILL)


def _com_copy_cell_props(src, dst, props=_COM_FMT_ALL):
    """Bir hücrenin YALNIZ verilen özellik gruplarını kopyalar (COM, hücre bazlı)."""
    if _COM_FMT_NUM in props:
        try:
            dst.NumberFormat = src.NumberFormat
        except Exception:
            pass
    if _COM_FMT_ALIGN in props:
        try:
            dst.HorizontalAlignment = src.HorizontalAlignment
            dst.VerticalAlignment = src.VerticalAlignment
            dst.WrapText = src.WrapText
        except Exception:
            pass
    if _COM_FMT_BORDER in props:
        try:
            for edge in (7, 8, 9, 10, 13):  # left, top, bottom, right, diagonal
                sb = src.Borders(edge)
                db = dst.Borders(edge)
                ls = sb.LineStyle
                db.LineStyle = ls
                if ls is not None and ls != -4142:  # xlNone
                    try:
                        db.Weight = sb.Weight
                    except Exception:
                        pass
                    try:
                        db.ColorIndex = sb.ColorIndex
                    except Exception:
                        pass
        except Exception:
            pass
    if _COM_FMT_FONT in props:
        try:
            sf = src.Font
            df = dst.Font
            df.Name = sf.Name
            df.Size = sf.Size
            df.Bold = sf.Bold
            df.Italic = sf.Italic
            df.Color = sf.Color
        except Exception:
            pass
    if _COM_FMT_FILL in props:
        try:
            dst.Interior.Pattern = src.Interior.Pattern
            dst.Interior.Color = src.Interior.Color
        except Exception:
            pass


def _com_copy_range_prop(prop, src_rng, dst_rng):
    """Aralık özelliğini kopyalar; aralıkta değer KARIŞIKSA (Excel None döner) False."""
    try:
        val = getattr(src_rng, prop)
    except Exception:
        return False
    if val is None:
        return False
    try:
        setattr(dst_rng, prop, val)
        return True
    except Exception:
        return False


def _com_copy_range_format(src_rng, dst_rng):
    """`_com_copy_cell_format`in ARALIK karşılığı (tek COM turu, sütun sayısından bağımsız).

    Sütun başına tek hücre kopyası ~40 COM çağrısı (~42 ms) tutuyordu; aralık
    kopyası sabit ~25 çağrıdır, yani 18 sütun için ~0,75 s yerine ~25 ms.
    Dönen değer, KOPYALANAMAYAN özellik gruplarının listesidir (boş liste = tam
    başarılı). Çağıran yalnız o gruplar için hücre bazlı yedeğe düşer; tüm biçimi
    hücre başına yeniden kopyalamak zorunda kalmaz (~114 ms/hücre).
    """
    failed = []
    if not _com_copy_range_prop('NumberFormat', src_rng, dst_rng):
        failed.append(_COM_FMT_NUM)
    for prop in ('HorizontalAlignment', 'VerticalAlignment', 'WrapText'):
        if not _com_copy_range_prop(prop, src_rng, dst_rng):
            if _COM_FMT_ALIGN not in failed:
                failed.append(_COM_FMT_ALIGN)
    try:
        for edge in (7, 8, 9, 10, 13):  # left, top, bottom, right, diagonal
            sb = src_rng.Borders(edge)
            db = dst_rng.Borders(edge)
            ls = sb.LineStyle
            try:
                db.LineStyle = ls
            except Exception:
                if _COM_FMT_BORDER not in failed:
                    failed.append(_COM_FMT_BORDER)
                continue
            if ls is not None and ls != -4142:  # xlNone
                try:
                    db.Weight = sb.Weight
                except Exception:
                    pass
                try:
                    db.ColorIndex = sb.ColorIndex
                except Exception:
                    pass
    except Exception:
        if _COM_FMT_BORDER not in failed:
            failed.append(_COM_FMT_BORDER)
    try:
        sf = src_rng.Font
        df = dst_rng.Font
        for prop in ('Name', 'Size', 'Bold', 'Italic', 'Color'):
            val = getattr(sf, prop)
            if val is None:
                if _COM_FMT_FONT not in failed:
                    failed.append(_COM_FMT_FONT)
                continue
            setattr(df, prop, val)
    except Exception:
        if _COM_FMT_FONT not in failed:
            failed.append(_COM_FMT_FONT)
    try:
        dst_rng.Interior.Pattern = src_rng.Interior.Pattern
        dst_rng.Interior.Color = src_rng.Interior.Color
    except Exception:
        if _COM_FMT_FILL not in failed:
            failed.append(_COM_FMT_FILL)
    return failed


def _com_align_row_like_above(ws, row, cols):
    """Hizalamayı üst satır gibi yapar (sütun gruplu, tek turluk).

    Her özellik için önce ARALIK okuması denenir: aralık tek tipse 1 okuma +
    1 yazma. Aralık karışıksa (gerçek OMC dosyasında yaygın: bir sütun ortalı,
    diğeri sola dayalı) sütun başına 1 okuma yapılır ve **aynı değeri taşıyan
    bitişik sütunlar** tek aralık yazımıyla eşitlenir. Üst hücrede değer ayarsızsa
    (None) yazma yapılmaz — eski hücre bazlı kodda da bu durumda setattr hata
    verip yutuluyordu.
    """
    first, last = cols[0], cols[-1]
    ok = True
    try:
        src_all = ws.Range(ws.Cells(row - 1, first), ws.Cells(row - 1, last))
        dst_all = ws.Range(ws.Cells(row, first), ws.Cells(row, last))
    except Exception:
        return False
    for prop in ('HorizontalAlignment', 'VerticalAlignment', 'WrapText'):
        try:
            val = getattr(src_all, prop)
        except Exception:
            val = None
        if val is not None:
            try:
                setattr(dst_all, prop, val)
            except Exception:
                ok = False
            continue
        groups = []
        for c in cols:
            try:
                v = getattr(ws.Cells(row - 1, c), prop)
            except Exception:
                v = None
            if groups and groups[-1][1] == c - 1 and groups[-1][2] == v:
                groups[-1][1] = c
            else:
                groups.append([c, c, v])
        for c1, c2, v in groups:
            if v is None:
                continue
            try:
                setattr(ws.Range(ws.Cells(row, c1), ws.Cells(row, c2)), prop, v)
            except Exception:
                ok = False
    return ok


def _com_ensure_row_format_like_above(ws, row, cols):
    """`_com_ensure_format_like_above`in TOPLU (satır) karşılığı.

    Kural birebir aynı: hizalama her zaman bir üst satır gibi; hedef hücre
    KENARLIKSIZSA tam biçim üst satırdan kopyalanır. Tek fark çağrı sayısı:
    kenarlık kararı hücre başına 1 okuma, kopyalama ise **bitişik sütun grupları**
    için aralık bazında yapılır. Bir satırın 18 sütununu hazırlamak ~0,75 s
    yerine ~0,1 s sürer.
    """
    if row < 2:
        return
    try:
        cols = sorted({int(c) for c in (cols or []) if int(c) >= 1})
    except Exception:
        return
    if not cols:
        return
    # 1) Hizalama (sütun gruplu; yazılamayan özellik olursa hücre bazlı yola düşülür)
    if not _com_align_row_like_above(ws, row, cols):
        for c in cols:
            _com_ensure_format_like_above(ws, row, c)
        return
    if row <= 2:
        return  # ilk veri satırında tam kopya yapılmaz (başlık satırı gibi görünür)
    # 2) Kenarlık kararı hücre başına (1 okuma) → kopyalanacak sütunlar
    need = []
    for c in cols:
        try:
            ls = ws.Cells(row, c).Borders(9).LineStyle
        except Exception:
            ls = None
        if ls is None or ls == -4142:  # kenarlık yok → üst satırın biçimini al
            need.append(c)
    if not need:
        return  # zaten formatlı satır (ör. kapanan kayıt) — yalnız hizalama değişti
    # 3) Bitişik grupları bul ve her grup için tek aralık kopyası yap
    runs = []
    start = prev = need[0]
    for c in need[1:]:
        if c == prev + 1:
            prev = c
            continue
        runs.append((start, prev))
        start = prev = c
    runs.append((start, prev))
    for c1, c2 in runs:
        if c1 == c2:
            _com_ensure_format_like_above(ws, row, c1)
            continue
        failed = list(_COM_FMT_ALL)
        try:
            s = ws.Range(ws.Cells(row - 1, c1), ws.Cells(row - 1, c2))
            d = ws.Range(ws.Cells(row, c1), ws.Cells(row, c2))
            failed = _com_copy_range_format(s, d)
        except Exception:
            failed = list(_COM_FMT_ALL)
        if failed:
            # Yalnız aralıkta KARIŞIK çıkan özellik grupları hücre bazında kopyalanır
            for c in range(c1, c2 + 1):
                _com_copy_cell_props(ws.Cells(row - 1, c), ws.Cells(row, c), failed)


def _com_ensure_format_like_above(ws, row, col):
    """Kullanıcı kuralı: HİZALAMA her zaman bir üst satır ile aynı olmalı
    ("bi üst satırında nasılsa öyle alsın"), kenarlık/biçim ise hedef hücrede
    yoksa üst satırdan aynen kopyalanır. Değer yazımı biçime dokunmaz."""
    if row < 2:
        return
    try:
        dst = ws.Cells(row, col)
        src = ws.Cells(row - 1, col)
        # 1) Hizalama (ortala/sola/sağa) her koşulda üst satırla eşitlensin
        try:
            dst.HorizontalAlignment = src.HorizontalAlignment
            dst.VerticalAlignment = src.VerticalAlignment
            dst.WrapText = src.WrapText
        except Exception:
            pass
        if row <= 2:
            return  # ilk veri satırında tam kopya yapılmaz (başlık satırı gibi görünür)
        # 2) Biçim(sız) hücre: kenarlık yoksa üst satırın tüm formatını al
        b = dst.Borders(9)  # xlEdgeBottom
        if b.LineStyle is not None and b.LineStyle != -4142:
            return  # zaten formatlı, olduğu gibi bırak
        _com_copy_cell_format(src, dst)
    except Exception:
        pass


def _openpyxl_ensure_format_like_above(ws, row, col):
    """openpyxl karşılığı: hizalama her zaman üst satırla aynı, biçim(siz)
    hücrede de üst satırın tüm formatı kopyalanır."""
    if row < 2:
        return
    try:
        from copy import copy as _copy
        cell = ws.cell(row, col)
        src = ws.cell(row - 1, col)
        # 1) Hizalama üst satırla eşitlensin (ortala/sola/sağa)
        try:
            sa = src.alignment
            if (cell.alignment.horizontal != sa.horizontal
                    or cell.alignment.vertical != sa.vertical
                    or cell.alignment.wrap_text != sa.wrap_text):
                cell.alignment = _copy(sa)
        except Exception:
            pass
        if row <= 2:
            return
        # 2) Kenarlıksız hücre → üst satırın tüm formatını al
        brd = cell.border
        if any(getattr(brd, s).style for s in ('left', 'right', 'top', 'bottom')):
            return  # zaten formatlı
        cell.font = _copy(src.font)
        cell.border = _copy(src.border)
        cell.fill = _copy(src.fill)
        cell.number_format = src.number_format
        cell.alignment = _copy(src.alignment)
        cell.protection = _copy(src.protection)
    except Exception:
        pass
