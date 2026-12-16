# -*- coding: utf-8 -*-
"""KMZ/KML saha listesi okuyucu (Excel'e alternatif kaynak).

Google Earth'te tutulan saha listesi `.kmz` (sıkıştırılmış) veya `.kml`
olarak verildiğinde Excel'e hiç ihtiyaç kalmadan saha listesi üretilir:

* **Saha adı** → Placemark adı (ör. `V6825 LÜTFİ ELVAN KÖYÜ`); ad boşsa
  ExtendedData içindeki saha/ad alanı.
* **İl / İlçe / Mahalle** → önce Placemark alanlarından (ExtendedData ya da
  Google Earth'ün `<description>` içine yazdığı `<td>City</td><td>…</td>`
  tablosu), sonra `Site_Address`/`<address>` metninden (`… / İLÇE / İL`), en
  son klasör (Folder) yolundan türetilir (`ANTALYA › MANAVGAT`).
* Adı boş Placemark'lar `4G_Site_Name` / `Site_Name` alanından adlandırılır;
  birebir aynı (aynı ad + aynı nokta) satırlar tek kez alınır.
* **Enlem / Boylam** → Point koordinatı varsa yazılır.
* Diğer alanlar (ExtendedData ve description tablosundaki `2G_Site_ID`,
  `Site_Address`, `Tower_Height`…) **ek sütun** olarak taşınır.

Sonuç, Excel okuyucusuyla **aynı DataFrame biçimindedir** (kolonlar:
`Saha İsmi`, `İl`, `İlçe`, `Mahalle`, `Enlem`, `Boylam`, ek alanlar). Böylece
sütun tespiti, il süzgeci, ek sütunlar ve saha listesi üretimi tek yerde
(`api_stations._parse_station_excel`) kalır; KMZ ile Excel arasında davranış
farkı oluşmaz.

Kapsam notu: il/ilçe adları burada **tahmin edilmez**; yalnız dosyadaki
bilgiden (alan/klasör/adres) türetilir. İl hiç yoksa `api_stations` ilçe
adından il çıkarımını dener.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
import zipfile
from html import unescape

from site_ident import normalize_tr

KMZ_EXTENSIONS = ('.kmz', '.kml')

COL_SAHA = 'Saha İsmi'
COL_IL = 'İl'
COL_ILCE = 'İlçe'
COL_MAH = 'Mahalle'
COL_LAT = 'Enlem'
COL_LON = 'Boylam'

# Hedef iller (kanonik yazım). Eşleştirme `normalize_tr` çıktısıyla yapılır.
_PROVINCES = {
    'ANTALYA': 'ANTALYA',
    'BURDUR': 'BURDUR',
    'ISPARTA': 'ISPARTA',
    'KONYA': 'KONYA',
    'KARAMAN': 'KARAMAN',
    'AFYON': 'AFYONKARAHİSAR',
}
# İl adından SONRA harf/rakam gelmemeli: "KONYAALTI" (Antalya ilçesi) il sayılmaz.
_PROVINCE_RE = {p: re.compile(re.escape(p) + r'(?![A-Z0-9])') for p in _PROVINCES}
_PROVINCE_ALIAS = {'AFYONKARAHISAR': 'AFYON', 'AFYONKARAHISARI': 'AFYON'}

_KEY_SAHA = {'SAHA', 'SAHA ISMI', 'SAHA ADI', 'SAHA AD', 'ISIM', 'AD',
             'NAME', 'SITE', 'SITE ADI', 'SITE ISMI', 'ISTASYON'}
_KEY_IL = {'IL', 'IL ADI', 'SEHIR', 'SEHIR ADI', 'CITY', 'PROVINCE', 'VILAYET'}
_KEY_ILCE = {'ILCE', 'ILCE ADI', 'DISTRICT', 'COUNTY', 'TOWN', 'KAYMAKAMLIK'}
_KEY_MAH = {'MAHALLE', 'MAHALLE ADI', 'MAH', 'KOY', 'KOYU', 'KÖY', 'NEIGHBORHOOD'}
_KEY_ADRES = {'ADRES', 'ADDRESS', 'SITE ADDRESS', 'ACIK ADRES', 'SOKAK ACIK ADRES'}
# Google Earth dışa aktarımlarında saha adı çoğu zaman yalnız bu alanlarda olur.
_KEY_AD_YEDEK = re.compile(r'^(?:[2345]G )?SITE NAME$')

_MAX_DESCRIPTION = 400


def is_kmz_path(path) -> bool:
    """Dosya yolu KMZ/KML mi?"""
    return os.path.splitext(str(path or ''))[1].lower() in KMZ_EXTENSIONS


def _local(tag) -> str:
    """Namespace'siz etiket adı (`{ns}Placemark` → `Placemark`)."""
    return str(tag).rsplit('}', 1)[-1]


def _child_text(el, name: str) -> str:
    for ch in el:
        if _local(ch.tag) == name:
            return (ch.text or '').strip()
    return ''


def _key_norm(key: str) -> str:
    return normalize_tr(str(key or '')).replace('_', ' ').replace('-', ' ').strip()


def _province_of(text: str) -> str:
    """Metin bir il adıysa kanonik il adını döndürür (yoksa '')."""
    n = normalize_tr(text or '')
    if not n:
        return ''
    n = _PROVINCE_ALIAS.get(n, n)
    for prov in _PROVINCES:
        if _PROVINCE_RE[prov].match(n):
            return _PROVINCES[prov]
    return ''


def _extended(el) -> dict:
    """Placemark'ın ExtendedData alanları (Data/value + SchemaData/SimpleData)."""
    out: dict[str, str] = {}
    for ch in el.iter():
        tag = _local(ch.tag)
        if tag == 'Data':
            key = (ch.get('name') or '').strip()
            val = ''
            for v in ch:
                if _local(v.tag) == 'value':
                    val = (v.text or '').strip()
            if key and key not in out:
                out[key] = val
        elif tag == 'SimpleData':
            key = (ch.get('name') or '').strip()
            if key and key not in out:
                out[key] = (ch.text or '').strip()
    return out


def _pick(ext: dict, wanted: set) -> str:
    for key, val in ext.items():
        if val and _key_norm(key) in wanted:
            return val.strip()
    return ''


def _description_pairs(text: str) -> dict:
    """`<description>` içindeki HTML tabloyu anahtar/değer çiftlerine çevirir.

    Google Earth dışa aktarımı saha alanlarını (`City`, `District`,
    `Neighborhood`, `Site_Address`…) `<tr><td>Anahtar</td><td>Değer</td></tr>`
    olarak yazar; bunlar okunmazsa il/ilçe boş kalır ve saha eşleşmez.
    """
    if not text:
        return {}
    out: dict[str, str] = {}
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', text, re.S | re.I):
        cells = re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.S | re.I)
        if len(cells) < 2:
            continue
        key = re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', cells[0]))).strip()
        val = re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', cells[1]))).strip()
        if key and key not in out:
            out[key] = val
    return out


def _from_address(text: str):
    """Adres metninden (il, ilçe) çıkarır: "… MAHALLE / İLÇE / İL"."""
    parts = [p.strip() for p in re.split(r'[,;/]', text or '') if p.strip()]
    il = ilce = ''
    for i in range(len(parts) - 1, -1, -1):
        if _province_of(parts[i]):
            il = _province_of(parts[i])
            if i > 0 and not _province_of(parts[i - 1]):
                ilce = parts[i - 1]
            break
    return il, ilce


def _point_coords(el):
    """Placemark'taki Point koordinatı → ('lat', 'lon') ya da ('', '')."""
    for pt in el.iter():
        if _local(pt.tag) != 'Point':
            continue
        for ch in pt:
            if _local(ch.tag) != 'coordinates':
                continue
            raw = (ch.text or '').strip()
            if not raw:
                continue
            first = raw.split()[0]
            parts = first.split(',')
            if len(parts) < 2:
                continue
            try:
                lon = float(parts[0])
                lat = float(parts[1])
            except ValueError:
                continue
            return _fmt_num(lat), _fmt_num(lon)
        return '', ''
    return '', ''


def _fmt_num(value: float) -> str:
    return ('%.7f' % value).rstrip('0').rstrip('.')


def _has_point(el) -> bool:
    return any(_local(n.tag) == 'Point' for n in el.iter())


def _placemark(el, folders) -> dict | None:
    """Bir Placemark'ı saha satırına çevirir (ad yoksa None)."""
    # Alanlar: ExtendedData > description tablosu (Google Earth export'u tablo yazar)
    description = _child_text(el, 'description')
    desc_pairs = _description_pairs(description)
    ext = dict(desc_pairs)
    ext.update({k: v for k, v in _extended(el).items() if k not in ext})
    # Saha adı olarak 2G adı gösterilir (B03_V6117_...); yoksa eski sıra.
    pm_name = _child_text(el, 'name')
    name_2g = next((v.strip() for k, v in ext.items()
                    if v and v.strip() and _key_norm(k) == '2G SITE NAME'), '')
    name = name_2g or pm_name or _pick(ext, _KEY_SAHA)
    if not name:
        for key, val in ext.items():
            if val and _KEY_AD_YEDEK.match(_key_norm(key)):
                name = val.strip()
                break
    if not name:
        return None
    name = re.sub(r'\s+', ' ', name).strip()

    il = _province_of(_pick(ext, _KEY_IL))
    ilce = _pick(ext, _KEY_ILCE)
    mah = _pick(ext, _KEY_MAH)

    # İl/ilçe yoksa adres alanından (Site_Address / Adres) tamamla
    if not (il and ilce):
        addr = _pick(ext, _KEY_ADRES)
        if addr:
            a_il, a_ilce = _from_address(addr)
            il = il or a_il
            ilce = ilce or a_ilce

    # Klasör yolu: ANTALYA › MANAVGAT › ... (il klasöründen sonraki klasör ilçe)
    marked_ilce = ''
    for i, folder in enumerate(folders):
        prov = _province_of(folder)
        if not prov:
            continue
        if not il:
            il = prov
        if i + 1 < len(folders) and not _province_of(folders[i + 1]):
            marked_ilce = folders[i + 1]
            break
    if not ilce:
        ilce = marked_ilce

    # Adres alanı: "Mahalle, İlçe, İl" ya da "İl, İlçe"
    address = _child_text(el, 'address')
    if address and not (il and ilce and mah):
        parts = [p.strip() for p in re.split(r'[,;/]', address) if p.strip()]
        for i, part in enumerate(parts):
            prov = _province_of(part)
            if not prov:
                continue
            if not il:
                il = prov
            if not ilce and i + 1 < len(parts) and not _province_of(parts[i + 1]):
                ilce = parts[i + 1]
            if not mah and i > 0 and not _province_of(parts[i - 1]):
                mah = parts[i - 1]
            break

    lat, lon = _point_coords(el)
    row: dict[str, str] = {COL_SAHA: name, COL_IL: il, COL_ILCE: ilce, COL_MAH: mah}
    if lat and lon:
        row[COL_LAT] = lat
        row[COL_LON] = lon

    used = _KEY_SAHA | _KEY_IL | _KEY_ILCE | _KEY_MAH
    for key, val in ext.items():
        if _key_norm(key) in used or _KEY_AD_YEDEK.match(_key_norm(key)):
            continue
        row.setdefault(key, val)
    # Ad 2G'den geldiyse eski (4G/placemark) ad kaybolmasın: eşleştirme ve arama onu da kullanır.
    if name_2g:
        old_name = next((v.strip() for k, v in ext.items()
                         if v and v.strip() and _key_norm(k) == '4G SITE NAME'), '') or (pm_name or '').strip()
        if old_name and normalize_tr(old_name) != normalize_tr(name):
            row.setdefault('4G_Site_Name', old_name)

    # Açıklama yalnız serbest metinse yazılır; alan tablosu zaten ek sütunlara taşındı.
    if description and not desc_pairs and 'Açıklama' not in row:
        text = re.sub(r'<[^>]+>', ' ', description)
        text = re.sub(r'\s+', ' ', text).strip()
        if text:
            row['Açıklama'] = text[:_MAX_DESCRIPTION]
    return row


def _walk(node, folders, rows) -> None:
    for child in node:
        tag = _local(child.tag)
        if tag == 'Folder':
            name = _child_text(child, 'name')
            _walk(child, folders + ((name,) if name else ()), rows)
        elif tag == 'Placemark':
            row = _placemark(child, folders)
            if row is not None:
                row.setdefault('_has_point', '1' if _has_point(child) else '')
                rows.append(row)
        else:
            _walk(child, folders, rows)


def read_kml_text(path: str) -> str:
    """KMZ arşivinden (ya da doğrudan KML dosyasından) KML metnini okur."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith('.kml')]
            if not names:
                raise ValueError('KMZ arşivinde .kml dosyası yok.')
            names.sort(key=lambda n: (0 if n.lower().endswith('doc.kml') else 1, len(n)))
            raw = zf.read(names[0])
    else:
        with open(path, 'rb') as f:
            raw = f.read()
    for enc in ('utf-8-sig', 'utf-8', 'cp1254', 'latin-1'):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        # ElementTree metin olarak ayrıştırılırken XML bildirimi sorun çıkarabilir
        return re.sub(r'^\s*<\?xml[^>]*\?>', '', text, count=1)
    raise ValueError('KMZ/KML dosyası çözümlenemedi (bilinmeyen kodlama).')


def build_dataframe(path: str):
    """KMZ/KML → (DataFrame | None, uyarı, hata).

    Dönen DataFrame Excel okuyucusuyla aynı kolon adlarını kullanır; eksik
    hücreler boştur (pandas NaN → çağıran taraf `fillna('')` yapar).
    """
    from lazy import pd

    if not path or not os.path.isfile(path):
        return None, '', 'KMZ/KML dosyası bulunamadı.'
    try:
        text = read_kml_text(path)
        rows: list[dict] = []
        _walk(ET.fromstring(text), (), rows)
    except ET.ParseError as e:
        return None, '', 'KMZ/KML çözümlenemedi (bozuk XML): %s' % e
    except zipfile.BadZipFile:
        return None, '', 'KMZ arşivi bozuk (sıkıştırma hatası).'
    except ValueError as e:
        return None, '', str(e)
    except OSError as e:
        return None, '', 'KMZ/KML dosyası açılamadı: %s' % e

    if not rows:
        return None, '', 'KMZ/KML içinde adlandırılmış saha (Placemark) bulunamadı.'

    # Saha noktaları (Point) varsa yalnız onlar; hiç yoksa adlı tüm placemark'lar
    points = [r for r in rows if r.get('_has_point')]
    warning = ''
    if points:
        if len(points) < len(rows):
            warning = ('KMZ: %d placemark bulundu, %d tanesi nokta (Point) olduğu için saha sayıldı.'
                       % (len(rows), len(points)))
        rows = points
    else:
        warning = 'KMZ\'de nokta (Point) yok; adı olan tüm placemark\'lar saha sayıldı.'
    for row in rows:
        row.pop('_has_point', None)

    # Birebir aynı satırlar (aynı ad + aynı nokta) KMZ'de çok kez bulunabiliyor.
    seen = set()
    unique_rows = []
    for row in rows:
        key = (row.get(COL_SAHA), row.get(COL_LAT), row.get(COL_LON))
        if key in seen:
            continue
        seen.add(key)
        unique_rows.append(row)
    tekrar = len(rows) - len(unique_rows)
    if tekrar:
        warning = (warning + ' ' if warning else '') + \
            ('KMZ: %d satır birebir tekrar ettiği için bir kez alındı.' % tekrar)
    rows = unique_rows

    df = pd.DataFrame(rows)
    if df.empty:
        return None, '', 'KMZ/KML içinde saha satırı oluşmadı.'
    known = [COL_SAHA, COL_IL, COL_ILCE, COL_MAH, COL_LAT, COL_LON]
    ordered = [c for c in known if c in df.columns] + [c for c in df.columns if c not in known]
    df = df[ordered]
    missing_il = sum(1 for v in df.get(COL_IL, []) if not str(v or '').strip())
    if missing_il:
        warning = (warning + ' ' if warning else '') + \
            ('KMZ: %d sahanın il bilgisi dosyada yok (eşleştirme için il/ilçe gerekir).' % missing_il)
    return df, warning, None
