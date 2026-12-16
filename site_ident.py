# -*- coding: utf-8 -*-
"""Saha kimliği: ad/kod çıkarımı, normalizasyon, saha eşleştirme yardımcıları."""

from datetime import datetime
import re


def normalize_tr(s):
    """Normalize Turkish string for comparison."""
    if not isinstance(s, str):
        return ""
    s = s.upper()
    tr_map = str.maketrans("İĞÜŞÖÇıiğüşöç", "IGUSOCiiGUSOC")
    s = s.translate(tr_map)
    s = s.replace("İ", "I")
    return s.strip()


def clean_location_word(s):
    """Remove common administrative suffixes like MAH, MAHALLESI, KOYU, etc. for robust matching."""
    if not s:
        return ""
    norm = normalize_tr(str(s))
    # Strip common suffixes (both with spaces and standalone)
    for suffix in [
        ' MAHALLESI', ' MAHALLE', ' MAH.', ' MAH', ' MH.', ' MH',
        ' KOYU', ' KOY', ' KOY.', ' KÖYÜ', ' KÖY', ' MEVKI', ' MEVKII',
        ' BELDESI', ' BELDE', ' BUCAK', ' OSB', ' SANAYI'
    ]:
        norm = norm.replace(suffix, '')
    # Remove punctuation
    norm = re.sub(r'[^\w\s]', '', norm)
    return norm.strip()


# Region prefixes like EN03 / B07 / B42 are not unique site IDs.
_REGION_PREFIX_RE = re.compile(r'^(?:EN|B|GL|SR|TN)\d{2}$')
_STRONG_SITE_CODE_RE = re.compile(r'^[A-Z]\d{3,5}$')
_NUMERIC_SITE_ID_RE = re.compile(r'^\d{4,6}$')
# Bölüm öneki (EN07, B07, GL15, N0796 …) ve kısa kod parçaları: açıklama
# karşılaştırmasında atılır. `extract_site_identities` N0796'yı güçlü kod
# saydığı için o da zaten atılan kümeye girer.
_SITE_DESC_TOKEN_RE = re.compile(r'^[A-Z]{1,2}\d{2,5}$')
# Saha listesi Excel'inin yazımı: EN07_85584_… / SR07_… (rapor/katalog kullanmaz)
_STATION_LIST_NAME_RE = re.compile(r'^(?:EN|SR)\d{2}_')


def extract_site_identities(name):
    """
    Split a site label into identity tokens used for matching.

    Station list:  EN03_68009_02978_Basmakci
    OMC report:    B03_02978_Basmakci
    Catalog kod:   1T-A2978 / V6117

    Strong codes keep their letter (V6117, M9007, B3013) so A3013 != B3013.
    Numeric ids keep leading zeros (02978). 4-digit plan numbers also get a
    5-digit padded form (2978 -> 02978) to meet the OMC naming style.
    """
    strong = set()
    numeric = set()
    if not name:
        return strong, numeric
    raw = normalize_tr(str(name))
    for p in re.findall(r'[A-Z0-9]+', raw):
        if len(p) > 10 or _REGION_PREFIX_RE.match(p):
            continue
        if _STRONG_SITE_CODE_RE.match(p):
            strong.add(p)
        elif _NUMERIC_SITE_ID_RE.match(p):
            numeric.add(p)
            if len(p) == 4:
                numeric.add(p.zfill(5))
    return strong, numeric


def omc_entry_datetime(record):
    """Kaydın "giriş" zamanı: ALARM (yoksa BİLDİRİM) tarih+saatinden datetime.

    Bulunamazsa None. Tarih/saat metinleri raporun yazımına göre `dd.mm.yyyy`
    ve `HH:MM` biçimindedir; ISO/`dd/mm/yyyy` varyantları da denenir.
    """
    record = record or {}
    for date_key, time_key in (('alarm_tarih', 'alarm_saat'),
                               ('bildirim_tarih', 'bildirim_saat')):
        date_s = str(record.get(date_key) or '').strip()
        time_s = str(record.get(time_key) or '').strip()
        if not date_s or not time_s:
            continue
        for fmt in ('%d.%m.%Y %H:%M', '%d/%m/%Y %H:%M', '%Y-%m-%d %H:%M'):
            try:
                return datetime.strptime(f"{date_s} {time_s}", fmt)
            except ValueError:
                continue
    return None


def format_elapsed_tr(delta):
    """Geçen süreyi okunur metne çevirir: '2 gün 3 sa' · '4 sa 12 dk' · '35 dk'."""
    try:
        total = int(delta.total_seconds())
    except Exception:
        return ''
    if total < 0:
        return ''
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days:
        return f"{days} gün {hours} sa"
    if hours:
        return f"{hours} sa {mins} dk"
    return f"{mins} dk"


def looks_like_station_list_name(name):
    """Ad SAHA LİSTESİ Excel'inin formatındaysa True (EN07_85584_… / SR07_…).

    Rapor/katalog adları bölüm öneki olarak B/GL/N kullanır; bu yüzden böyle bir
    ad rapora yazılacaksa raporun kendi yazımına çevrilememiş demektir (kullanıcı
    uyarılır).
    """
    return bool(_STATION_LIST_NAME_RE.match(normalize_tr(str(name or '')).lstrip()))


def site_name_desc_key(name):
    """Saha adının AÇIKLAMA parçası (bölüm öneki, kod ve plan no çıkarılır).

    Saha listesi ile rapor aynı saheyi farklı yazar:

        saha listesi: EN07_68521_B3016_LARA_TURIZM_SVA
        rapor       : B07_B3016_LARA_TURIZM_SVA

    İkisinin de açıklama parçası (LARA, TURIZM, SVA) aynıdır; kimlik kodları
    (B3016) ve bölüm önekleri (EN07/B07) atılır. Sıralı demet döner (karşılaştırma
    için birebir eşitlik aranır; boş demet = karşılaştırma yapılamaz).
    """
    if not name:
        return ()
    try:
        strong, numeric = extract_site_identities(name)
    except Exception:
        strong, numeric = set(), set()
    drop = set(strong) | {str(n) for n in numeric}
    out = set()
    for tok in re.split(r'[^A-Z0-9]+', normalize_tr(str(name))):
        if not tok or tok in drop or tok.isdigit():
            continue
        if _SITE_DESC_TOKEN_RE.match(tok):
            continue
        out.add(tok)
    return tuple(sorted(out))


def site_identity_keys(name):
    """Flat identity set for indexing (strong codes + numeric ids)."""
    strong, numeric = extract_site_identities(name)
    return strong | numeric


def extract_site_codes(name):
    """Back-compat wrapper: identity tokens used to cross-match site names."""
    return list(site_identity_keys(name))


def sites_are_same(name_a, name_b):
    """True when two labels refer to the same telecom site."""
    if not name_a or not name_b:
        return False
    a = normalize_tr(str(name_a))
    b = normalize_tr(str(name_b))
    if a == b:
        return True
    sa, na = extract_site_identities(a)
    sb, nb = extract_site_identities(b)
    if sa and sb:
        return bool(sa & sb)
    return bool(na & nb)
