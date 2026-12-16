# -*- coding: utf-8 -*-
"""Saha kaydı yardımcıları: koordinat çıkarma, DCNMS bağlantıları."""

import re
from site_ident import normalize_tr


class _ColumnsOnly:
    """DataFrame yerine yalnızca kolon adları.

    analyze() DataFrame'den yalnızca `df.columns` (ek kolon listesi) kullanıyor;
    saha Excel'i önbelleğe alınırken tam DataFrame yerine bu nesne saklanır.
    """

    __slots__ = ('columns',)

    def __init__(self, columns):
        self.columns = list(columns)


def station_coordinates(extra):
    """Saha kaydının ek sütunlarından koordinat çıkarır.

    src/app.js `extractCoordinates` ile aynı kural: ayrı Enlem/Boylam (ya da
    LAT/LON) sütunu varsa o; yoksa tek hücredeki "37.81155, 32.87798" benzeri
    ikili sayı. Bulunamazsa ('', '') döner.
    """
    lat = lon = ''
    for key, val in (extra or {}).items():
        kf = normalize_tr(str(key))
        v = str(val or '').strip()
        if not v:
            continue
        if 'ENLEM' in kf or kf in ('LAT', 'LATITUDE'):
            lat = v.replace(',', '.')
        if 'BOYLAM' in kf or kf in ('LON', 'LNG', 'LONGITUDE'):
            lon = v.replace(',', '.')
    if lat and lon:
        try:
            flat, flon = float(lat), float(lon)
            if 25 < flat < 45 and 25 < flon < 45:      # Türkiye sınırı
                return f'{flat:.6f}', f'{flon:.6f}'
        except ValueError:
            pass
        return lat, lon
    for val in (extra or {}).values():
        v = str(val or '').strip()
        if not v:
            continue
        m = re.search(r'([3-4]\d[.,]\d{3,8})[\s,;/]+([3-4]\d[.,]\d{3,8})', v)
        if m:
            try:
                return (f'{float(m.group(1).replace(chr(44), chr(46))):.6f}',
                        f'{float(m.group(2).replace(chr(44), chr(46))):.6f}')
            except ValueError:
                continue
    return '', ''


def station_dcnms_links(extra):
    """DCNMS sütunlarındaki değerleri bağlantıya çevirir (app.js ile aynı).

    Ham değer ister tam URL, ister saha numarası (`9354` →
    `http://198.51.100.7/dcnms/realtime.php?site=9354`) olabilir.
    """
    def to_url(raw):
        v = str(raw or '').strip()
        low = v.lower()
        if not v:
            return ''
        if low.startswith('http://') or low.startswith('https://'):
            return v
        if '/dcnms/' in low:
            return 'http://' + v
        if re.fullmatch(r'\d+', v):
            return f'http://198.51.100.7/dcnms/realtime.php?site={v}'
        if v.startswith('172.') or v.startswith('10.'):
            return 'http://' + v
        if 'site=' in low:
            return f'http://198.51.100.7/dcnms/realtime.php?{v}'
        return ''

    out = []
    for key, val in (extra or {}).items():
        if 'DCNMS' not in normalize_tr(str(key)):
            continue
        v = str(val or '').strip()
        if not v:
            continue
        toks = re.findall(r'https?://[^\s,;]+', v)
        if not toks:
            toks = [t.strip() for t in re.split(r'[\r\n,;|/]+|\s+-\s+|\s{2,}', v) if t.strip()]
            if len(toks) == 1 and len(v.split()) > 1 and all(w.isdigit() for w in v.split()):
                toks = v.split()               # "9354 9355" → iki saha no
        for tok in toks:
            url = to_url(tok)
            if url and url not in out:
                out.append(url)
    return out
