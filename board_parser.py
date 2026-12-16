# -*- coding: utf-8 -*-
# Board raporu parser ve gorunum modeli (saf modul; pywebview bagimsiz).
# Huawei BTS5900 envanter raporu satirlarini normalize edip model uretir:
#   - BBU slot kartlari (UMPT / UBBP / UPEU / FAN)
#   - RRU / MRRU uniteleri (bant, guc, anten bilgisi aciklamadan)
#   - SFP / FModule optik modulleri (hiz, dalga boyu, takildigi yer)
# BBU <-> RRU optik (CPRI) hat eslestirmesi hiz kovasiyla simule edilir.

import csv
import functools
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
from array import array
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple, Union

BOARD_TYPES: Tuple[str, ...] = ('UMPT', 'UBBP', 'UPEU', 'FAN')
RRU_TYPES: Tuple[str, ...] = ('MRRU', 'RRU')
ALL_TYPES: Tuple[str, ...] = BOARD_TYPES + RRU_TYPES + ('FModule',)

# Gercek envanter dosyalarinda (orn. Inventory_Board_*.csv) daha fazla kart tipi gelir.
# Bunlar da gorsel sunuma dahil edilir; bilinmeyen tipler "diger" olarak islenir.
EXTRA_BOARD_TYPES: Tuple[str, ...] = (
    'WBBP',   # WCDMA Baseband Processing & Interface Unit
    'WMPT',   # WCDMA Main Processing & Transmission Unit
    'GTMU',   # GBTS Main Processing & Transmission Unit
    'UEIU',   # Universal Environment Interface control Unit
    'PMU',    # Power Monitor Unit
    'PMI',    # Power Monitor Interface
    'PSU',    # Power Supply Unit
    'TCU',    # Temperature Control Unit (FAN BOX)
    'FMU',    # Fan Module Unit (FAN BOX)
    'PFCU',   # Fan Box / Power Fan Control Unit
)
EXTRA_RRU_TYPES: Tuple[str, ...] = (
    'MRFU',   # Multi-Mode Transceiver Unit (Multi-band RFU)
    'LRFU',   # LTE Multi-Mode Transceiver Unit
    'WRFU',   # WCDMA Multi-Carrier Transceiver Unit
    'LRRU',   # LTE Radio Remote Unit
    'AIRU',   # Active Antenna Integrated Radio Unit
    'AARU',   # Active Antenna Radio Unit
    'AAMU',   # Active Antenna Management Unit
    'MPMU',   # LampSite / Multi-band Power Monitoring Unit
    'BRU',    # BTS Radio Unit
    'RHUB',   # pRRU hub (PoE)
    'UMDU',   # Outdoor Distributed Base Station Unit
)
BOARD_TYPES = BOARD_TYPES + EXTRA_BOARD_TYPES
RRU_TYPES = RRU_TYPES + EXTRA_RRU_TYPES
ALL_TYPES = BOARD_TYPES + RRU_TYPES + ('FModule',)

# Konum ornegi: RackNo=0,FrameNo=60,SlotNo=0,SlotPos=2,SubSlotNo=-1,PortNo=0
_RE_POS = re.compile(
    r'RackNo=(-?\d+),FrameNo=(-?\d+),SlotNo=(-?\d+),SlotPos=(-?\d+),'
    r'SubSlotNo=(-?\d+),PortNo=(-?\d+)')
_RE_ISO = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}')
_RE_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_RE_MBPS = re.compile(r'(\d+(?:\.\d+)?)\s*Mb/s')
_RE_NM = re.compile(r'(\d+(?:\.\d+)?)\s*nm')
# TX/RX araliklari:
#   "TX2110-2170MHz/RX1920-1980MHz"      (tam aralik)
#   "TX3420~3800/RX3420~3800MHz"        (mmWave AAU)
#   "TX758-788MHz/RX703-733MHz, TX..."  (coklu bant)
#   "2100M"                              (eski RRU, tek deger, MHz yazmiyor)
_RE_TXRX = re.compile(r'TX\s*(\d+)\s*[-~]\s*(\d+)\s*(?:MHz)?\s*(?:/\s*RX\s*(\d+)\s*[-~]\s*(\d+)\s*(?:MHz)?)?',
                      re.IGNORECASE)
_RE_SINGLE_BAND = re.compile(r'(?<![\d\-~])(\d{3,4})\s*M(?![a-zA-Z])')

# Manufacturer Data acilmasinda model adindan once gelen genel sinif etiketleri
_GENERIC_LABELS = frozenset((
    'function module', 'manufactured board', 'finished board unit',
    'function module,', 'module', 'board', 'unit',
))
# Anten: "2T2R", "2T4R*3", "4T4R", "64T64R"
_RE_ANT = re.compile(r'\b(\d+T\d+R)(?:\s*\*\s*(\d+))?', re.IGNORECASE)
# Guc: "2*160W", "4*40W", "2x160W", "320W", "60W"
_RE_POW2 = re.compile(r'(\d+)\s*[*xX]\s*(\d+(?:\.\d+)?)\s*W')
_RE_POW1 = re.compile(r'(\d+(?:\.\d+)?)\s*W\b', re.IGNORECASE)
_RE_BW = re.compile(r'(\d+(?:\.\d+)?)\s*G\b', re.IGNORECASE)
_RE_L2SN = re.compile(r'L(?:2)?levelSN:([0-9A-Za-z]+)')


def normalize_tr(s: Optional[str]) -> str:
    # Turkce karakter normalizasyonu (saha eslestirme icin).
    # NFD + baglanti isaretleri temizligi, aksi halde I harfi 'i' + U+0307 olur.
    s = str(s or '').strip()
    s = unicodedata.normalize('NFD', s)
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    table = str.maketrans('çğıöşüâîû', 'cgiosuaiu')
    return s.translate(table).lower()


def _loose_key(s: Optional[str]) -> str:
    # Ayirici (_ - . vs bosluk) ve fazla bosluk farkini yok sayan saha anahtari.
    key = normalize_tr(s)
    key = re.sub(r'[^a-z0-9]+', ' ', key)
    return re.sub(r'\s+', ' ', key).strip()


# --- Saha adi kimlik cozumleme (farkli formatlari eslestirme) -------------
# Ayni saha farkli kaynaklarda farkli bolge onekiyle yazilir:
#   Board raporu : GL07_V7794_MERCANA_KEMER_MINIIBS_OD   (GL=Saha bolgesi)
#   Saha listesi : B07_V7794_MERCANA_KEMER_MINIIBS_OD    (B =OMC bolgesi)
#   Board raporu : N0796_30172_M6331_SUSESIINDOOR        (N = bolge oneki)
# Bolge oneki degisir; saha kodu (V7794 / M6331) ve sayisal id (03010) ayni kalir.
# Bu yuzden eslestirme, ilk token bir "harf+rakam" bolge oneki ise onu atlar.
_REGION_PREFIX = re.compile(r'^[A-Z]{1,4}\d{1,5}$')
_STRONG_CODE = re.compile(r'^[A-Z]\d{3,5}$')
_NUMERIC_ID = re.compile(r'^\d{4,6}$')
_UPPER_TR = str.maketrans('İĞÜŞÖÇığüşöçâîû', 'IGUSOCIGUSOCAIU')
# Saha aciklamasindaki yapisal/tekrar eden etiketler (kelime eslesmesinde sayilmaz)
_WORD_STOPWORDS = frozenset((
    'VRD', 'ATN', 'ODB', 'OD', 'TT', 'IBS', 'MINIIBS', 'SVAAC', 'SAAAC',
    'SAA', 'SATAC', 'MOB', 'GES', 'MAH', 'KAMPUS', 'MERKEZ', 'POC', 'ORT',
    'YENI', 'TEPE', 'IST', 'VFD', 'VFI', 'VE', 'BIRLESIK', 'TRAFO', 'SITE',
    'CELL', 'BASE', 'BTS', 'RBS', 'LTE', 'GSM', 'UMTS',
))


def _upper_tr(s: Optional[str]) -> str:
    return str(s or '').strip().upper().translate(_UPPER_TR)


def _site_tokens(name: Optional[str]) -> List[str]:
    return re.findall(r'[A-Z0-9]+', _upper_tr(name))


def _drop_region_prefix(tokens: List[str]) -> List[str]:
    # Ilk token bolge oneki (harf+rakam) ise ve ardinda baska token varsa atilir.
    if len(tokens) >= 2 and _REGION_PREFIX.match(tokens[0]):
        return tokens[1:]
    return tokens


@functools.lru_cache(maxsize=200000)
def extract_site_identities(name: str) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """Saha adini (guclu_kodlar, sayisal_idler) kumesine indirger.

    Guclu kod: ilk harf + 3-5 rakam (V7794, A2976, M6286). A3013 != B3013.
    Sayisal id: 4-6 rakam; 4 rakamli olan 5 rakamli haliyle de eklenir
    (2978 -> 02978) ki OMC yazimiyla ortussun.
    Donen kumeler frozenset'tir (onbellek guvenli, degistirilemez).
    """
    strong: Set[str] = set()
    numeric: Set[str] = set()
    for tok in _drop_region_prefix(_site_tokens(name)):
        if len(tok) > 10:
            continue
        if _STRONG_CODE.match(tok):
            strong.add(tok)
        elif _NUMERIC_ID.match(tok):
            numeric.add(tok)
            if len(tok) == 4:
                numeric.add(tok.zfill(5))
    return frozenset(strong), frozenset(numeric)


@functools.lru_cache(maxsize=200000)
def _word_tokens(name: str) -> FrozenSet[str]:
    # Saha kodlarini degil, betimleyici yer adlarini dondurur (>=4 harf).
    out: Set[str] = set()
    for tok in _drop_region_prefix(_site_tokens(name)):
        if tok.isalpha() and len(tok) >= 4 and tok not in _WORD_STOPWORDS:
            out.add(tok)
    return frozenset(out)


def _identity_match(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    sa, na = extract_site_identities(a)
    sb, nb = extract_site_identities(b)
    if sa and sb:
        # Iki tarafta da guclu saha kodu varsa yalnizca kod kesisimi baglar.
        return bool(sa & sb)
    if na and nb:
        # Yalnizca sayisal id varsa, yanlis pozitifi onlemek icin bir yer adi da
        # ortak olmali (ayni 5 haneli numara farkli sahalarda cikabiliyor).
        if not (_word_tokens(a) & _word_tokens(b)):
            return False
        return bool(na & nb)
    return False


def sites_are_same(a: Optional[str], b: Optional[str]) -> bool:
    na, nb = normalize_tr(a), normalize_tr(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if na in nb or nb in na:
        return True
    la, lb = _loose_key(a), _loose_key(b)
    if la and lb and (la == lb or la in lb or lb in la):
        return True
    ca, cb = la.replace(' ', ''), lb.replace(' ', '')
    if ca and ca == cb:
        return True
    return _identity_match(a, b)


def match_site_lists(
    board_sites: Optional[List[str]],
    station_sites: Optional[List[str]],
    examples: int = 60,
) -> Dict[str, Any]:
    """Board raporu sahalari ile kullanicinin saha listesini karşılaştırır.

    Board raporundaki her saha kullanici listesinde olmayabilir ve adlar
    farkli onekle yazilmis olabilir (GL07_ vs B07_). Bu fonksiyon iki listeyi
    indeksleyip örtüşmeyi hesaplar:

    Donen sozluk:
      board_total, list_total  -> iki listenin boyutu
      matched_count            -> kullanici listesinde karşılığı bulunan board sahası
      board_only_count         -> board'da olup listede olmayan saha sayısı
      list_only_count          -> listede olup board'da olmayan saha sayısı
      board_only / list_only   -> ornek listeler (examples ile sınırlı)
      matched_examples         -> (board_site, station_site) örnek çiftleri

    Not: karşılaştırma birebir/normalize metin, ayraç-duyarsız anahtar ve
    saha kodu (guclu kod/sayisal id) uzerinden yapilir; çok uzun alt-metin
    taraması performans için yapilmaz.
    """
    stations = [str(s).strip() for s in (station_sites or []) if str(s).strip()]
    boards = [str(s).strip() for s in (board_sites or []) if str(s).strip()]

    norm: Dict[str, int] = {}
    loose: Dict[str, int] = {}
    strong_idx: Dict[str, List[int]] = {}
    numeric_idx: Dict[str, List[int]] = {}
    for i, s in enumerate(stations):
        norm.setdefault(normalize_tr(s), i)
        loose.setdefault(_loose_key(s), i)
        st, nu = extract_site_identities(s)
        for t in st:
            strong_idx.setdefault(t, []).append(i)
        for t in nu:
            numeric_idx.setdefault(t, []).append(i)

    matched_station: Set[int] = set()
    board_only: List[str] = []
    matched_examples: List[Tuple[str, str]] = []
    for b in boards:
        idx: Optional[int] = norm.get(normalize_tr(b))
        if idx is None:
            idx = loose.get(_loose_key(b))
        if idx is None:
            st, nu = extract_site_identities(b)
            for t in st:
                cand = strong_idx.get(t)
                if cand:
                    idx = cand[0]
                    break
            if idx is None and nu:
                bw = _word_tokens(b)
                for t in nu:
                    found = None
                    for ci in numeric_idx.get(t, []):
                        if bw & _word_tokens(stations[ci]):
                            found = ci
                            break
                    if found is not None:
                        idx = found
                        break
        if idx is None:
            board_only.append(b)
        else:
            matched_station.add(idx)
            if len(matched_examples) < examples:
                matched_examples.append((b, stations[idx]))

    list_only = [s for i, s in enumerate(stations) if i not in matched_station]
    return {
        'board_total': len(boards),
        'list_total': len(stations),
        'matched_count': len(boards) - len(board_only),
        'board_only_count': len(board_only),
        'list_only_count': len(list_only),
        'board_only': board_only[:examples],
        'list_only': list_only[:examples],
        'matched_examples': matched_examples,
    }


def normalize_row(cells: Optional[Union[str, List[Any]]]) -> List[str]:
    # Tek Excel/CSV satirini alan listesine indirger.
    # Destek: tek hucreye gobulmus CSV metni, bolunmus satir, duz CSV.
    if cells is None:
        return []
    if isinstance(cells, str):
        cells = [cells]
    cells = ['' if c is None else str(c) for c in cells]
    if len(cells) == 1:
        raw = cells[0].strip()
        if not raw:
            return []
        try:
            once = next(csv.reader([raw]))
        except Exception:
            once = [raw]
        if len(once) == 1 and once[0] != raw:
            raw = once[0]
        try:
            fields = next(csv.reader(io.StringIO(raw)))
        except Exception:
            fields = raw.split(',')
        return [f.replace('\t', '').strip() for f in fields]
    return [str(c).replace('\t', '').strip() for c in cells]


def _get(fields: List[str], idx: int) -> str:
    if 0 <= idx < len(fields):
        return fields[idx]
    return ''


def parse_position(fields: List[str]) -> Optional[Dict[str, int]]:
    # RackNo/FrameNo/SlotNo/SlotPos/SubSlotNo/PortNo dict (yoksa None)
    for f in fields:
        if not f:
            continue
        m = _RE_POS.search(f.replace(' ', ''))
        if m:
            return {
                'rack': int(m.group(1)), 'frame': int(m.group(2)),
                'slot': int(m.group(3)), 'slot_pos': int(m.group(4)),
                'sub_slot': int(m.group(5)), 'port': int(m.group(6)),
            }
    return None


def parse_board_rows(rows: List[Any]) -> Dict[str, Any]:
    # Satirlari tiplere gore ayirir (tek saha icin).
    result: Dict[str, Any] = {
        'site': '', 'ne': '', 'boards': [], 'rrus': [], 'sfps': [],
        'raw_count': 0, 'skipped': 0,
    }
    for row in rows:
        fields = normalize_row(row)
        if len(fields) < 8:
            result['skipped'] += 1
            continue
        dev_type = _get(fields, 7).strip()
        if dev_type not in ALL_TYPES:
            result['skipped'] += 1
            continue
        if not result['site']:
            result['site'] = _get(fields, 2).strip()
        if not result['ne']:
            result['ne'] = _get(fields, 1).strip()

        pos = parse_position(fields)
        sync_raw = _get(fields, 12).strip()
        if not _RE_ISO.search(sync_raw):
            sync_raw = ''
        install_m = _RE_DATE.search(_get(fields, 14))
        l2 = _RE_L2SN.search(_get(fields, 15)) or _RE_L2SN.search(
            ' '.join(fields[13:17]))
        desc = _get(fields, 24)
        base: Dict[str, Any] = {
            'type': dev_type,
            'model': _get(fields, 8),
            'vendor': _get(fields, 4) or _get(fields, 39),
            'software': _get(fields, 10),
            'sync_time': sync_raw,
            'install_date': install_m.group(0) if install_m else '',
            'serial': _get(fields, 30),
            'l2_serial': l2.group(1) if l2 else '',
            'description': desc,
            'position': pos,
        }
        if dev_type == 'FModule':
            base.update(_parse_sfp(pos, desc))
            result['sfps'].append(base)
        elif dev_type in RRU_TYPES:
            base.update(_parse_rru(pos, desc))
            result['rrus'].append(base)
        elif dev_type in BOARD_TYPES:
            base.update(_parse_board(pos))
            result['boards'].append(base)
        else:
            result['skipped'] += 1
            continue
        result['raw_count'] += 1
    return result


def _parse_board(pos: Optional[Dict[str, int]]) -> Dict[str, Any]:
    # BBU karti: konumdan slot bilgisi
    return {
        'slot': pos['slot'] if pos else None,
        'rack': pos['rack'] if pos else 0,
        'frame': pos['frame'] if pos else 0,
        'is_bbu': True,
    }


def _rru_model_name(desc: str) -> str:
    # Gercek aciklamalarda ilk alan genelde bir sinif etiketi degil:
    #   "RRU3804,WD5MARU261,Distributed..."          -> RRU3804
    #   "Function Module,AAU3902,RU44,WD7MIRUB810A"  -> AAU3902
    #   "Manufactured Board,BBU3900,WD22UBBPd3,..."  -> BBU3900
    # Ilk alan genel sinif etiketiyse ("Function Module", "Manufactured Board",
    # "Finished Board Unit") atlanir ve sonraki alan kullanilir.
    if not desc:
        return ''
    parts = [p.strip() for p in desc.split(',') if p.strip()]
    for part in parts[:3]:
        if part.lower() in _GENERIC_LABELS:
            continue
        if len(part) <= 40:
            return part
    return parts[0] if parts else ''


def _parse_rru(pos: Optional[Dict[str, int]], desc: str) -> Dict[str, Any]:
    # MRRU/RRU: frekans, anten, guc ve bant anahtari aciklamadan cikarilir
    txrx: List[Dict[str, int]] = []
    for a, b, c, d in _RE_TXRX.findall(desc):
        try:
            lo, hi = int(a), int(b)
        except (TypeError, ValueError):
            continue
        # RX verilmisse kullan, yoksa TX ile ayni kabul et (dokunagan uplink/RX-only kartlar)
        rx_lo = int(c) if c else lo
        rx_hi = int(d) if d else hi
        txrx.append({'tx_low': lo, 'tx_high': hi,
                     'rx_low': rx_lo, 'rx_high': rx_hi})
    if not txrx:
        # Eski kartlar "2100M", "1800M" gibi tek degerli bant yazar (MHz isareti yok)
        for m in _RE_SINGLE_BAND.finditer(desc):
            try:
                v = int(m.group(1))
            except (TypeError, ValueError):
                continue
            if 100 <= v <= 100000:
                txrx.append({'tx_low': v, 'tx_high': v, 'rx_low': v, 'rx_high': v})
                break
    ant = _RE_ANT.search(desc)
    pow2 = _RE_POW2.search(desc)
    pow1 = _RE_POW1.search(desc)
    bw = _RE_BW.search(desc)
    model_name = _rru_model_name(desc)
    freqs = ['%d-%dMHz' % (r['tx_low'], r['tx_high']) for r in txrx]
    band_label = ''
    if txrx:
        highs = [r['tx_high'] for r in txrx]
        lows = [r['tx_low'] for r in txrx]
        if all(h <= 1000 for h in highs):
            band = 'Low-Band'
        elif all(l >= 1800 for l in lows):
            band = 'High-Band'
        elif all(l >= 3400 for l in lows):
            band = 'mmWave'
        else:
            band = 'Multi-Band'
        band_label = '%s (%s)' % (band, ', '.join(freqs))
    if pow2:
        power = '%sx%sW' % (pow2.group(1), pow2.group(2))
    elif pow1:
        power = '%sW' % pow1.group(1)
    else:
        power = ''
    return {
        'frame': pos['frame'] if pos else None,
        'rru_name': model_name,
        'txrx': txrx,
        'freq_labels': freqs,
        'band_label': band_label,
        'band_key': _band_key(txrx),
        'antenna': (ant.group(1) + ('*' + ant.group(2) if ant.group(2) else ''))
                   if ant else '',
        'power': power,
        'bandwidth': ('%sG' % bw.group(1)) if bw else '',
    }


def _band_key(txrx: List[Dict[str, int]]) -> str:
    # low: 700/800/900 MHz, high: 1800/2100 MHz civari, mmwave: 3.5 GHz (AAU)
    if not txrx:
        return 'other'
    highs = [r['tx_high'] for r in txrx]
    lows = [r['tx_low'] for r in txrx]
    if all(h <= 1000 for h in highs):
        return 'low'
    if any(1900 <= r['tx_low'] <= 2200 for r in txrx) or all(l >= 1800 for l in lows):
        return 'high'
    if all(l >= 3400 for l in lows):
        return 'mmwave'
    return 'other'


def _parse_sfp(pos: Optional[Dict[str, int]], desc: str) -> Dict[str, Any]:
    # FModule: hiz sinifi, dalga boyu ve takildigi host (BBU slot / RRU frame)
    speed_m = _RE_MBPS.search(desc)
    nm_m = _RE_NM.search(desc)
    speed_mbps = float(speed_m.group(1)) if speed_m else 0.0
    if speed_mbps >= 10000:
        speed_class = '10G'
    elif speed_mbps >= 1000:
        speed_class = '%.1fG' % (speed_mbps / 1000.0)
    else:
        speed_class = ('%gMb/s' % speed_mbps) if speed_mbps else ''
    scope = 'rru' if (pos and pos.get('frame')) else 'bbu'
    host: Optional[int] = None
    if pos is not None:
        host = pos.get('frame') if scope == 'rru' else pos.get('slot')
    return {
        'speed_mbps': speed_mbps,
        'speed_class': speed_class,
        'wavelength': (nm_m.group(1) + 'nm') if nm_m else '',
        'spec': desc,
        'scope': scope,
        'host_frame': host if scope == 'rru' else None,
        'host_slot': host if scope == 'bbu' else None,
        'port': pos['port'] if pos else None,
        'rack': pos['rack'] if pos else 0,
        'slot_pos': pos['slot_pos'] if pos else 0,
    }


def link_sfps(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    # BBU tarafi SFP'leri RRU tarafi SFP'lerle hiz kovasina gore eslestir.
    # Kova: >=8000Mb/s -> hi (10G), >=3000 -> mid (4.xG), diger -> low (uplink)
    def bucket(mbps: float) -> str:
        if mbps >= 8000:
            return 'hi'
        if mbps >= 3000:
            return 'mid'
        return 'low'

    bbu_side = [s for s in parsed['sfps'] if s['scope'] == 'bbu']
    rru_side = [s for s in parsed['sfps'] if s['scope'] == 'rru']
    rru_sorted = sorted(rru_side, key=lambda x: x['host_frame'] or 0)
    links: List[Dict[str, Any]] = []
    used: Set[int] = set()
    for b in sorted(bbu_side, key=lambda x: (x['host_slot'] or 0,
                                             x['port'] or 0)):
        want = bucket(b['speed_mbps'])
        cand = None
        for i, r in enumerate(rru_sorted):
            if i in used:
                continue
            if bucket(r['speed_mbps']) == want:
                cand = (i, r)
                break
        if cand:
            used.add(cand[0])
            r = cand[1]
            links.append({
                'slot': b['host_slot'], 'port': b['port'],
                'frame': r['host_frame'], 'speed_class': b['speed_class'],
                'matched': True,
            })
        else:
            links.append({
                'slot': b['host_slot'], 'port': b['port'],
                'frame': None, 'speed_class': b['speed_class'],
                'matched': False,
            })
    return links


def build_board_model(parsed: Dict[str, Any]) -> Dict[str, Any]:
    # UI icin hazir gorunum modeli
    slots: Dict[int, Dict[str, Any]] = {}
    for b in parsed['boards']:
        if b['slot'] is not None:
            slots[b['slot']] = b
    sfp_by_slot: Dict[int, List[Dict[str, Any]]] = {}
    sfp_by_frame: Dict[int, List[Dict[str, Any]]] = {}
    for s in parsed['sfps']:
        if s['scope'] == 'bbu' and s['host_slot'] is not None:
            sfp_by_slot.setdefault(s['host_slot'], []).append(s)
        elif s['scope'] == 'rru' and s['host_frame'] is not None:
            sfp_by_frame.setdefault(s['host_frame'], []).append(s)

    links = link_sfps(parsed)
    link_by_slot: Dict[int, List[Dict[str, Any]]] = {}
    link_by_frame: Dict[int, List[Dict[str, Any]]] = {}
    for l in links:
        if l['matched']:
            link_by_slot.setdefault(l['slot'], []).append(l)
            link_by_frame.setdefault(l['frame'], []).append(l)

    rru_list: List[Dict[str, Any]] = []
    for r in sorted(parsed['rrus'], key=lambda x: x['frame'] or 0):
        rr = dict(r)
        rr['sfps'] = sfp_by_frame.get(r['frame'], [])
        rr['links'] = link_by_frame.get(r['frame'], [])
        rru_list.append(rr)

    groups: List[Dict[str, Any]] = []
    for key, title, badge in (
        ('low', 'Low-Band Grubu (700/800/900 MHz)', 'Triple-Band / 2x160W'),
        ('high', 'High-Band / 1800-2100 MHz Grubu', '2100 MHz / 2T2R'),
        ('mmwave', 'mmWave Grubu (3.5 GHz AAU)', '64T64R / eCPRI'),
        ('other', 'Diğer Bantlar', ''),
    ):
        members = [r for r in rru_list if r['band_key'] == key]
        if members:
            groups.append({'key': key, 'title': title, 'badge': badge,
                           'rrus': members})

    bbu_slots: List[Dict[str, Any]] = []
    for slot_no in range(0, 20):
        card = slots.get(slot_no)
        bbu_slots.append({
            'slot': slot_no,
            'occupied': card is not None,
            'card': card,
            'sfps': sfp_by_slot.get(slot_no, []),
            'links': link_by_slot.get(slot_no, []),
        })

    stats = {
        'rru_total': len(parsed['rrus']),
        'bbu_cards': len(parsed['boards']),
        'sfp_total': len(parsed['sfps']),
        'sfp_bbu': sum(1 for s in parsed['sfps'] if s['scope'] == 'bbu'),
        'sfp_rru': sum(1 for s in parsed['sfps'] if s['scope'] == 'rru'),
        'matched_links': sum(1 for l in links if l['matched']),
    }
    return {
        'site': parsed['site'],
        'ne': parsed['ne'],
        'stats': stats,
        'bbu_slots': bbu_slots,
        'rru_groups': groups,
        'rrus': rru_list,
        'sfps': parsed['sfps'],
        'links': links,
        'raw_count': parsed['raw_count'],
    }


def read_rows(path: str) -> Union[List[List[str]], List[str]]:
    # Dosyadan ham satirlari okur (.xlsx/.xls pandas, .csv/.txt metin)
    if not path or not os.path.isfile(path):
        raise FileNotFoundError('Dosya bulunamadi: %r' % (path,))
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.xlsx', '.xls'):
        import pandas as pd
        df = pd.read_excel(path, dtype=str, header=None)
        return [[('' if v is None else str(v)) for v in rec]
                for rec in df.values.tolist()]
    with io.open(path, 'r', encoding='utf-8-sig', errors='replace') as f:
        lines: List[str] = []
        for ln in f:
            stripped = ln.rstrip('\n\r')
            if stripped.strip():
                lines.append(stripped)
        return lines


def rows_from_text(text: Optional[str]) -> List[str]:
    return [ln for ln in str(text or '').splitlines() if ln.strip()]


def parse_report(rows: List[Any]) -> Dict[str, Any]:
    # Sahaya gore gruplayip her saha icin parse sonucu uretir
    groups: Dict[str, List[Any]] = {}
    order: List[str] = []
    for row in rows:
        fields = normalize_row(row)
        if len(fields) < 8:
            continue
        if _get(fields, 7).strip() not in ALL_TYPES:
            continue
        site = _get(fields, 2).strip() or '(Bilinmeyen Saha)'
        if site not in groups:
            groups[site] = []
            order.append(site)
        groups[site].append(row)
    parsed: Dict[str, Dict[str, Any]] = {}
    for site, srows in groups.items():
        p = parse_board_rows(srows)
        p['site'] = site
        parsed[site] = p
    return {'sites': order, 'parsed': parsed}


# --- Tembel (lazy) rapor indeksi ------------------------------------------
# Tüm dosya için model URETMEK yerine, tek geçişte "saha -> dosya satır aralığı"
# indeksi kurulur; istenen saha ancak istendiğinde ayrıştırılır. Böylece 71 MB /
# 187 bin satırlık rapor için bellek yüzlerce MB'den birkaç on MB'ye iner.


def _index_from_rows(rows: List[Any]) -> Dict[str, Any]:
    # Bellekteki satirlardan (paste / xlsx) saha -> satir listesi indeksi.
    groups: Dict[str, List[Any]] = {}
    order: List[str] = []
    for row in rows:
        fields = normalize_row(row)
        if len(fields) < 8:
            continue
        if _get(fields, 7).strip() not in ALL_TYPES:
            continue
        site = _get(fields, 2).strip() or '(Bilinmeyen Saha)'
        if site not in groups:
            groups[site] = []
            order.append(site)
        groups[site].append(row)
    return {'sites': order, 'rows': groups, 'kind': 'memory'}


# --- Indeks diski onbellegi -------------------------------------------------
# build_report_index pahali (71 MB icin ~2 s). Ayni dosya (yol + boyut + mtime
# ayni) tekrar acildiginda indeks diskten okunur. Bicim ikili ve kucuk:
#   magic | header(json, \n ile biter) | saha adlari | counts | offsets | lens
# Dogrulama: surum, endian, mutlak yol, dosya boyutu ve mtime. Uyusmazsa
# onbellek yok sayilir ve indeks yeniden kurulur.

_CACHE_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE_MAGIC = b'BRDIDXv2\n'
_CACHE_VER = 2


def _cache_path_for(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    key = hashlib.sha1(os.path.abspath(path).encode('utf-8', 'replace')).hexdigest()[:16]
    return os.path.join(_CACHE_DIR, 'board_index_%s.idx' % key)


def save_report_index(index: Optional[Dict[str, Any]]) -> Optional[str]:
    """Dosya tabanli indeksi diske yazar; yol dondurur (yazamazsa None)."""
    if not index or index.get('kind') != 'file':
        return None
    path = index.get('path') or ''
    cpath = _cache_path_for(path)
    if not cpath:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    sites = list(index.get('sites') or [])
    ranges = index.get('ranges') or {}
    counts = array('I')
    offsets = array('Q')
    lens = array('I')
    for s in sites:
        spans = ranges.get(s) or ()
        counts.append(len(spans))
        for off, ln in spans:
            offsets.append(off)
            lens.append(ln)
    sites_blob = '\n'.join(sites).encode('utf-8')
    hdr = {
        'v': _CACHE_VER, 'path': os.path.abspath(path), 'endian': sys.byteorder,
        'size': st.st_size, 'mtime': st.st_mtime,
        'n_sites': len(sites), 'n_spans': len(offsets),
        'sites_bytes': len(sites_blob),
    }
    tmp = cpath + '.tmp'
    try:
        with open(tmp, 'wb') as f:
            f.write(_CACHE_MAGIC)
            f.write((json.dumps(hdr) + '\n').encode('utf-8'))
            f.write(sites_blob)
            counts.tofile(f)
            offsets.tofile(f)
            lens.tofile(f)
        os.replace(tmp, cpath)
        return cpath
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


def load_report_index(path: str) -> Optional[Dict[str, Any]]:
    """Diskteki indeksi okur; yok/eskimis/bicim uymuyorsa None doner."""
    cpath = _cache_path_for(path)
    if not cpath or not os.path.isfile(cpath):
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    try:
        with open(cpath, 'rb') as f:
            if f.readline() != _CACHE_MAGIC:
                return None
            hdr = json.loads(f.readline().decode('utf-8'))
            if (hdr.get('v') != _CACHE_VER or hdr.get('endian') != sys.byteorder
                    or hdr.get('path') != os.path.abspath(path)
                    or hdr.get('size') != st.st_size
                    or abs(float(hdr.get('mtime', -1.0)) - st.st_mtime) > 1e-6):
                return None
            n_sites = int(hdr.get('n_sites', 0))
            n_spans = int(hdr.get('n_spans', 0))
            sites_blob = f.read(int(hdr.get('sites_bytes', 0)))
            sites = sites_blob.decode('utf-8').split('\n') if sites_blob else []
            counts = array('I')
            counts.fromfile(f, n_sites)
            offsets = array('Q')
            offsets.fromfile(f, n_spans)
            lens = array('I')
            lens.fromfile(f, n_spans)
    except Exception:
        return None
    if len(sites) != n_sites or len(counts) != n_sites or len(offsets) != n_spans:
        return None
    ranges = {}
    k = 0
    for i, s in enumerate(sites):
        n = counts[i]
        ranges[s] = [(offsets[k + j], lens[k + j]) for j in range(n)]
        k += n
    return {'sites': sites, 'ranges': ranges, 'path': path, 'kind': 'file',
            'cached': True}


def clear_report_index_cache(path: str) -> bool:
    """Belirli bir dosyanin disk onbellegini siler (yoksa False)."""
    cpath = _cache_path_for(path)
    if not cpath:
        return False
    try:
        os.remove(cpath)
        return True
    except OSError:
        return False


_cache_pruned = False


def prune_report_index_cache(force: bool = False) -> int:
    """Kaynagi artik var olmayan/degismis onbellek dosyalarini temizler.

    Onbellek dosyalari kaynak raporun mutlak yolundan turetilen bir adla
    saklandigi icin, rapor silinip tasindiginda kayit yetim kalirdi. Bu fonksiyon
    bir surecte bir kez (veya `force=True` ile) calisip yetim/.tmp kayitlarini
    siler. Donen deger silinen dosya sayisidir.
    """
    global _cache_pruned
    if _cache_pruned and not force:
        return 0
    _cache_pruned = True
    removed = 0
    try:
        names = os.listdir(_CACHE_DIR)
    except OSError:
        return 0
    for n in names:
        if n.startswith('board_index_') and n.endswith('.idx.tmp'):
            try:
                os.remove(os.path.join(_CACHE_DIR, n))
                removed += 1
            except OSError:
                pass
            continue
        if not (n.startswith('board_index_') and n.endswith('.idx')):
            continue
        fp = os.path.join(_CACHE_DIR, n)
        keep = False
        try:
            with open(fp, 'rb') as f:
                if f.readline() != _CACHE_MAGIC:
                    raise ValueError('magic')
                hdr = json.loads(f.readline().decode('utf-8'))
            src = hdr.get('path')
            if hdr.get('v') == _CACHE_VER and src and os.path.isfile(src):
                st = os.stat(src)
                keep = (hdr.get('size') == st.st_size and
                        abs(float(hdr.get('mtime', -1.0)) - st.st_mtime) <= 1e-6)
        except Exception:
            keep = False
        if not keep:
            try:
                os.remove(fp)
                removed += 1
            except OSError:
                pass
    return removed


def _index_row_fields(line: str) -> Optional[Tuple[str, str]]:
    """Dosya indeksi icin hizli satir ayristirma (yalniz saha adi + board tipi).

    `normalize_row` 44 kolonun tamamini temizler; indeks yalnizca 2. ve 7. alani
    kullanir. CSV tirnak/kacis davranisi ayni `csv.reader` ile korunur; tek
    hucreye tirnaklanmis satirlarda `normalize_row` ile ayni ikinci gecis yapilir.
    """
    text = line.strip()
    if not text:
        return None
    try:
        fields = next(csv.reader((text,)))
    except Exception:
        fields = text.split(',')
    if len(fields) == 1 and fields[0] != text:
        try:
            fields = next(csv.reader(io.StringIO(fields[0])))
        except Exception:
            fields = fields[0].split(',')
    if len(fields) < 8:
        return None
    site = fields[2].replace('\t', '').strip() or '(Bilinmeyen Saha)'
    board_type = fields[7].replace('\t', '').strip()
    return site, board_type


def build_report_index(
    path: str,
    use_cache: bool = True,
    refresh: bool = False,
) -> Dict[str, Any]:
    """Dosyayı bir kez tarayıp saha -> byte aralığı indeksi kurar (model üretmez).

    Satır tabanlı CSV/TXT dosyalar için `{'kind':'file','path':..,'ranges':{site:[(off,len)]}}`,
    xlsx/xls için `read_rows` ile belleğe alıp `{'kind':'memory','rows':{...}}` döner.

    `use_cache=True` ise uygun bir disk önbelleği varsa doğrudan okunur; indeks
    ilk kurulumda otomatik olarak diske yazılır. `refresh=True` önbelleği atlar.
    """
    if not path or not os.path.isfile(path):
        raise FileNotFoundError('Dosya bulunamadi: %r' % (path,))
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.xlsx', '.xls'):
        return _index_from_rows(read_rows(path))
    if use_cache:
        prune_report_index_cache()
    if use_cache and not refresh:
        cached = load_report_index(path)
        if cached is not None:
            return cached

    sites: List[str] = []
    ranges: Dict[str, List[Tuple[int, int]]] = {}
    with open(path, 'rb') as f:
        offset = 0
        for raw in f:
            n = len(raw)
            start = offset
            offset += n
            line = raw.decode('utf-8-sig', 'replace').rstrip('\r\n')
            parsed = _index_row_fields(line)
            if parsed is None:
                continue
            site, board_type = parsed
            if board_type not in ALL_TYPES:
                continue
            if site not in ranges:
                ranges[site] = []
                sites.append(site)
            ranges[site].append((start, n))
    index: Dict[str, Any] = {'sites': sites, 'ranges': ranges, 'path': path, 'kind': 'file'}
    if use_cache:
        save_report_index(index)
    return index


def index_from_text(text: Optional[str]) -> Dict[str, Any]:
    return _index_from_rows(rows_from_text(text))


def parse_site_from_index(index: Optional[Dict[str, Any]], site: str) -> Optional[Dict[str, Any]]:
    """Indeksten tek bir sahayı (gerekirse dosyadan okuyarak) ayrıştırır."""
    if not index:
        return None
    if index.get('kind') == 'file':
        spans = (index.get('ranges') or {}).get(site)
        if not spans:
            return None
        rows: List[str] = []
        with open(index['path'], 'rb') as f:
            for off, ln in spans:
                f.seek(off)
                rows.append(f.read(ln).decode('utf-8-sig', 'replace').rstrip('\r\n'))
        p = parse_board_rows(rows)
    else:
        rows_any = (index.get('rows') or {}).get(site)
        if not rows_any:
            return None
        p = parse_board_rows(rows_any)
    p['site'] = site
    return p


# --- Saha adi arama/eşleştirme indeksi ------------------------------------
# fetch/arama işlemleri her seferinde tüm saha listesini taramak yerine bu
# indeksi kullanır: normalize/loose metin, güçlü kod ve sayısal id -> saha.


def build_site_index(sites: Optional[List[str]]) -> Dict[str, Any]:
    norm: Dict[str, str] = {}
    loose: Dict[str, str] = {}
    strong: Dict[str, List[str]] = {}
    numeric: Dict[str, List[str]] = {}
    all_sites = list(sites or [])
    norm_names: List[str] = []
    for s in all_sites:
        ns = normalize_tr(s)
        norm_names.append(ns)
        norm.setdefault(ns, s)
        loose.setdefault(_loose_key(s), s)
        st, nu = extract_site_identities(s)
        for t in st:
            strong.setdefault(t, []).append(s)
        for t in nu:
            numeric.setdefault(t, []).append(s)
    return {'all': all_sites, 'norm_names': norm_names, 'norm': norm,
            'loose': loose, 'strong': strong, 'numeric': numeric}


def resolve_site(query: Optional[str], index: Optional[Dict[str, Any]]) -> Optional[str]:
    """Arama ifadesini indeksteki bir saha adına çözer (yoksa None)."""
    if not index:
        return None
    q = str(query or '').strip()
    if not q:
        return None
    s = index['norm'].get(normalize_tr(q)) or index['loose'].get(_loose_key(q))
    if s:
        return str(s)
    # Alt-metin toleransı (eski sites_are_same davranışı): bir ad diğerini içeriyorsa.
    nq = normalize_tr(q)
    if len(nq) >= 4:
        all_sites = index.get('all') or []
        norm_names = index.get('norm_names') or []
        for i, nc in enumerate(norm_names):
            if nq in nc or nc in nq:
                return str(all_sites[i])
    st, nu = extract_site_identities(q)
    for t in st:
        cand = index['strong'].get(t)
        if cand:
            return str(cand[0])
    if nu:
        qw = _word_tokens(q)
        for t in nu:
            for s2 in index['numeric'].get(t, []):
                if qw & _word_tokens(s2):
                    return str(s2)
    return None


def search_sites(query: Optional[str], index: Optional[Dict[str, Any]], limit: int = 200) -> Dict[str, Any]:
    """Bir ifade için eşleşen saha adlarını döndürür (metin önce, sonra kimlik)."""
    if not index:
        return {'sites': [], 'total': 0, 'mode': 'none'}
    all_sites = index.get('all') or []
    q = str(query or '').strip()
    if not q:
        return {'sites': all_sites[:limit], 'total': len(all_sites), 'mode': 'all'}
    nq = normalize_tr(q)
    norm_names = index.get('norm_names') or []
    hits = [all_sites[i] for i, nc in enumerate(norm_names) if nq and nq in nc]
    mode = 'text'
    if not hits:
        st, nu = extract_site_identities(q)
        seen: Set[str] = set()
        for t in st:
            for s in index['strong'].get(t, []):
                if s not in seen:
                    seen.add(s)
                    hits.append(s)
        if not hits and nu:
            qw = _word_tokens(q)
            for t in nu:
                for s in index['numeric'].get(t, []):
                    if s not in seen and (qw & _word_tokens(s)):
                        seen.add(s)
                        hits.append(s)
        mode = 'identity'
    return {'sites': hits[:limit], 'total': len(hits), 'mode': mode}


def parse_board_file(path: str) -> Dict[str, Any]:
    return parse_report(read_rows(path))


def parse_board_text(text: Optional[str]) -> Dict[str, Any]:
    return parse_report(rows_from_text(text))
