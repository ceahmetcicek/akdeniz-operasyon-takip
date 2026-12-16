# -*- coding: utf-8 -*-
"""Kesinti bölgeleri: planlı/arıza kesintilerinin MAHALLE düzeyinde listesi + sınırları.

Harita sekmesindeki "⚡ Bölgeler" alternatif görünümü içindir (normal 2D haritaya
dokunmaz). İki parça:

* `build_outage_areas(...)` — `analyze` sırasında çekilen ham kesinti kayıtlarından
  (AEDAŞ web/harita, MEDAŞ planlı/aktif, OEDAŞ) tekil (tür, il, ilçe, mahalle) listesi
  üretir. Saf fonksiyon: ağ yok, test edilebilir.
* `AreaGeocoder` — mahalle sınırını OpenStreetMap Nominatim'den çeker. Nominatim
  kullanım kuralı gereği **saniyede en fazla 1 istek**, kimlikli User-Agent ve kalıcı
  disk önbelleği (`outage_area_geocache.json`) kullanılır; aynı mahalle bir kez sorulur.
  Sınır (polygon) bulunamazsa nokta sonucu yaklaşık bir daire olarak gösterilir.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
import time

import requests

import logging_config
import outage_sources
from app_paths import APP_DIR
from site_ident import normalize_tr

logger = logging_config.get_logger(__name__)

NOMINATIM_URL = 'https://nominatim.openstreetmap.org/search'
USER_AGENT = 'KesintiTakip/13 (NOC kesinti haritasi; mahalle siniri)'
GEOCACHE_PATH = os.path.join(APP_DIR, 'outage_area_geocache.json')
NEGATIVE_TTL_S = 7 * 24 * 3600          # bulunamayan mahalle 7 gün sonra yeniden sorulur
MIN_INTERVAL_S = 1.1                    # Nominatim: ≤ 1 istek/sn
MAX_AREAS = 400

# Hizmet bölgesi kabaca (6 il): uzak bir aynı adlı mahalleyi kabul etmemek için.
_BBOX = (35.8, 39.9, 28.6, 34.8)        # lat_min, lat_max, lon_min, lon_max

_MAH_SUFFIX = re.compile(
    r"([^\s,;:()/|]+(?:\s+[^\s,;:()/|]+)?)\s+"
    r"(?:MAHALLES[İI]|MAHALLE|MAH\.?|K[ÖO]Y[ÜU]|K[ÖO]Y)(?=[\s,;:.)/|]|$)",
    re.IGNORECASE,
)
_STOP = {'VE', 'ILE', 'ILCESI', 'ILCE', 'BOLGELER', 'BOLGE', 'ETKILENEN', 'MERKEZ'}
_SUFFIX_WORDS = re.compile(r"\s+(MAHALLESI|MAHALLE|MAH\.?|KOYU|KOY)$")


def clean_mahalle(name):
    """'Konaklı Mahallesi' → 'KONAKLI' (karşılaştırma anahtarı)."""
    s = normalize_tr(str(name or '')).strip().rstrip('.')
    s = _SUFFIX_WORDS.sub('', s).strip()
    return s


def display_mahalle(name):
    s = str(name or '').strip().rstrip('.')
    s = re.sub(r"\s+(Mahallesi|MAHALLESİ|Mah\.?|MAH\.?|Mahalle|MAHALLE)$", '', s).strip()
    return s


def extract_mahalleler(message):
    """Serbest metinden 'X Mah.' / 'X MAHALLESİ' / 'X KÖYÜ' adlarını çıkarır."""
    out = []
    seen = set()
    for m in _MAH_SUFFIX.finditer(str(message or '')):
        raw = m.group(1).strip()
        words = raw.split()
        # İki kelimelik yakalamada baştaki kelime sık sık bağlaçtır ("ve Çay").
        if len(words) == 2 and normalize_tr(words[0]) in _STOP:
            raw = words[1]
        key = clean_mahalle(raw)
        if not key or key in _STOP or key in seen or len(key) < 2:
            continue
        seen.add(key)
        out.append(raw)
    return out


def split_mahalleler(raw):
    """'ADALET Mah., FEVZİ PAŞA Mah., KESMEZ Mah.' → ['ADALET Mah.', 'FEVZİ PAŞA Mah.', 'KESMEZ Mah.'].

    MEDAŞ aktif arıza kaydı birden çok mahalleyi tek alanda virgülle verir; tek ad gibi
    aranınca haritada bulunamıyordu.
    """
    parts = [p.strip() for p in re.split(r'[,;]', str(raw or ''))]
    return [p for p in parts if clean_mahalle(p)]


def _area_key(tur, il, ilce, mahalle):
    return '|'.join((tur, normalize_tr(il), normalize_tr(ilce), clean_mahalle(mahalle)))


def geo_key(il, ilce, mahalle):
    return '|'.join((normalize_tr(il), normalize_tr(ilce), clean_mahalle(mahalle)))


def build_outage_areas(aedas_outages=(), medas_outages=(), oedas_outages=(),
                       medas_active=(), aedas_active=(), now=None):
    """Ham kesinti kayıtlarından tekil mahalle bölgeleri listesi.

    Dönen her öğe: {key, geo, tur ('ariza'|'planli'), il, ilce, mahalle, kaynak,
    zamanlar [..], neden, simdi}. Haritada bir hafta gereksiz: arızalar (şu an) + YALNIZ
    BUGÜNKÜ planlılar alınır; `simdi` = planlı kesinti şu saatte sürüyor.
    """
    areas = {}
    planned = [0]
    ref = now or datetime.datetime.now()
    today = ref.strftime('%Y-%m-%d')
    hhmm = ref.strftime('%H:%M')

    def ongoing(start, end):
        """Planlı kesinti şu an sürüyor mu (bugün başlamış, bitmemiş; ertesi güne taşan dahil)."""
        if outage_sources.datetime_date(start) != today:
            return False
        s = outage_sources.format_hhmm(start) or '00:00'
        e_date = outage_sources.datetime_date(end)
        e = outage_sources.format_hhmm(end) if e_date == today else ('23:59' if e_date > today else '')
        return bool(e) and s <= hhmm <= e

    def add(tur, il, ilce, mahalle, kaynak, zaman='', neden='', simdi=False):
        for one in split_mahalleler(mahalle):
            _add_one(tur, il, ilce, one, kaynak, zaman, neden, simdi)

    def _add_one(tur, il, ilce, mahalle, kaynak, zaman, neden, simdi):
        mah = display_mahalle(mahalle)
        if not clean_mahalle(mah) or not str(ilce or '').strip():
            return
        key = _area_key(tur, il, ilce, mah)
        a = areas.get(key)
        if a is None:
            # Sınır YALNIZ planlılara uygulanır: arızalar asla düşmez (önce onlar eklenir).
            if tur != 'ariza':
                if planned[0] >= MAX_AREAS:
                    return
                planned[0] += 1
            a = areas[key] = {
                'key': key, 'geo': geo_key(il, ilce, mah), 'tur': tur,
                'il': str(il or '').strip(), 'ilce': str(ilce or '').strip(), 'mahalle': mah,
                'kaynak': kaynak, 'zamanlar': [], 'neden': '', 'simdi': False,
            }
        if simdi:
            a['simdi'] = True
        if zaman and zaman not in a['zamanlar'] and len(a['zamanlar']) < 6:
            a['zamanlar'].append(zaman)
        if neden and not a['neden']:
            a['neden'] = str(neden)[:160]

    def slot(start, end):
        d = outage_sources.datetime_date(start)
        s = outage_sources.format_hhmm(start)
        e = outage_sources.format_hhmm(end)
        t = (s + ('-' + e if e and e != s else '')) if s else ''
        return (d + ' ' + t).strip()

    def today_ok(date_part):
        return str(date_part or '')[:10] == today

    def in_today(start):
        return today_ok(outage_sources.datetime_date(start))

    # MEDAŞ aktif arıza (birden çok mahalle virgülle tek alanda gelebilir)
    for item in medas_active or ():
        il = item.get('IL_ADI', '')
        if normalize_tr(il) not in ('KONYA', 'KARAMAN'):
            continue
        add('ariza', il, item.get('ILCE_ADI', ''), item.get('MAHALLE_ADI', ''), 'MEDAŞ',
            str(item.get('KESINTI_BASLAMA_TAR', '') or ''), 'Plansız Arıza')

    # AEDAŞ aktif arıza (harita): trafo konumlarından (il, ilçe, mahalle) üçlüleri — il sabit değil
    # (Burdur/Isparta da AEDAŞ). Eski kayıtta üçlü yoksa ilçe/mahalle kümelerine düşülür.
    for item in aedas_active or ():
        start = outage_sources.format_hhmm(item.get('start_time', ''))
        reason = item.get('message', '') or 'Plansız Arıza'
        konumlar = [k for k in (item.get('konumlar') or []) if isinstance(k, (list, tuple)) and len(k) == 3]
        if konumlar:
            for il, ilce, mah in konumlar:
                add('ariza', il or 'ANTALYA', ilce, mah, 'AEDAŞ', start, reason)
            continue
        ilceler = [i for i in (item.get('ilceler') or []) if i]
        for mah in item.get('mahalleler') or []:
            add('ariza', 'ANTALYA', ilceler[0] if ilceler else '', mah, 'AEDAŞ', start, reason)

    # AEDAŞ planlı (web + harita)
    for item in aedas_outages or ():
        po = (item or {}).get('plannedOutage') or {}
        if not po:
            continue
        start, end = po.get('startDateTime', ''), po.get('endDateTime', '')
        if not in_today(start):
            continue
        il = po.get('city', '') or 'ANTALYA'
        ilce = po.get('county', '')
        reason = po.get('reason', '') or 'Planlı Kesinti'
        district = ((item.get('zone') or {}).get('district') or '').strip()
        names = [district] if district else extract_mahalleler(po.get('message', ''))
        for n in names:
            add('planli', il, ilce, n, 'AEDAŞ', slot(start, end), reason, ongoing(start, end))

    # MEDAŞ planlı (Konya/Karaman)
    for item in medas_outages or ():
        il = item.get('IlAdi', '')
        if normalize_tr(il) not in ('KONYA', 'KARAMAN'):
            continue
        start, date_part = outage_sources.parse_medas_datetime(item.get('PlanlananBaslangic', ''))
        end, _ = outage_sources.parse_medas_datetime(item.get('PlanlananBitis', ''))
        if not today_ok(date_part):
            continue
        add('planli', il, item.get('IlceAdi', ''), item.get('MahalleKoyAdi', ''), 'MEDAŞ',
            slot(start, end), item.get('IlanTipi', '') or 'Planlı Kesinti', ongoing(start, end))

    # OEDAŞ planlı (Afyon) — mahalle adları serbest metinde
    for item in oedas_outages or ():
        start, end, date_part = outage_sources.parse_oedas_datetime(item.get('datetime_range', ''))
        if not today_ok(date_part):
            continue
        for n in extract_mahalleler(item.get('message', '')):
            add('planli', 'AFYONKARAHİSAR', item.get('district', ''), n, 'OEDAŞ',
                slot(start, end), 'Planlı Bakım/Onarım Çalışması', ongoing(start, end))


    # Aynı mahallede hem arıza hem planlı varsa ikisi de kalır; arıza önce çizilsin diye sona.
    return sorted(areas.values(), key=lambda a: (a['tur'] == 'ariza', a['il'], a['ilce'], a['mahalle']))


# ---------------------------------------------------------------------------
# Sınır geocoder (Nominatim) — arka plan iş parçacığı + kalıcı önbellek
# ---------------------------------------------------------------------------

def _in_bbox(lat, lon):
    return _BBOX[0] <= lat <= _BBOX[1] and _BBOX[2] <= lon <= _BBOX[3]


def pick_nominatim_result(results):
    """Nominatim sonuçlarından hizmet bölgesindeki en iyi adayı seçer.

    Önce Polygon/MultiPolygon sınırı olan, sonra nokta. Dönen: {geojson|None, lat, lon,
    approx (bool), name} ya da None.
    """
    best_point = None
    for r in results or []:
        try:
            lat, lon = float(r.get('lat')), float(r.get('lon'))
        except (TypeError, ValueError):
            continue
        if not _in_bbox(lat, lon):
            continue
        gj = r.get('geojson') or {}
        entry = {'lat': lat, 'lon': lon, 'name': r.get('display_name', '')}
        if gj.get('type') in ('Polygon', 'MultiPolygon'):
            entry.update(geojson=gj, approx=False)
            return entry
        if best_point is None:
            entry.update(geojson=None, approx=True)
            best_point = entry
    return best_point


class AreaGeocoder:
    def __init__(self, path=GEOCACHE_PATH, session=None):
        self.path = path
        self._session = session
        self._lock = threading.Lock()
        self._cache = None
        self._queue = []
        self._queued = set()
        self._worker = None
        self._last_req = 0.0
        self._dirty = False

    # --- önbellek ---
    def _load(self):
        if self._cache is not None:
            return
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self._cache = data if isinstance(data, dict) else {}
        except Exception:
            self._cache = {}

    def _save(self):
        try:
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self._cache, f, ensure_ascii=False)
            os.replace(tmp, self.path)
            self._dirty = False
        except Exception as e:
            logger.warning('outage area cache yazılamadı', extra={'error': str(e)})

    def _cached(self, gkey):
        e = self._cache.get(gkey)
        if not e:
            return None
        if e.get('miss') and time.time() - float(e.get('at', 0)) > NEGATIVE_TTL_S:
            return None
        return e

    # --- genel ---
    def lookup(self, areas):
        """Önbellekteki sınırları döndürür; eksikleri arka planda sıraya alır."""
        with self._lock:
            self._load()
            out = {}
            for a in areas or []:
                g = a.get('geo') or geo_key(a.get('il'), a.get('ilce'), a.get('mahalle'))
                if g in out:
                    continue
                e = self._cached(g)
                if e is not None:
                    out[g] = e
                elif g not in self._queued:
                    self._queued.add(g)
                    job = (g, a.get('il', ''), a.get('ilce', ''), a.get('mahalle', ''))
                    if a.get('tur') == 'ariza':
                        # Arızalar önce: bekleyen planlıların önüne (çalışan işin hemen arkasına).
                        self._queue.insert(min(1, len(self._queue)), job)
                    else:
                        self._queue.append(job)
                elif a.get('tur') == 'ariza':
                    # Daha önce planlı olarak sıraya girmiş aynı mahalle → öne al.
                    for i, job in enumerate(self._queue):
                        if job[0] == g and i > 1:
                            self._queue.insert(1, self._queue.pop(i))
                            break
            pending = len(self._queue)
            if pending and (self._worker is None or not self._worker.is_alive()):
                self._worker = threading.Thread(target=self._run, name='outage-area-geo', daemon=True)
                self._worker.start()
        return out, pending

    def _run(self):
        while True:
            with self._lock:
                if not self._queue:
                    if self._dirty:
                        self._save()
                    return
                gkey, il, ilce, mah = self._queue[0]
            try:
                entry = self._fetch(il, ilce, mah)
            except Exception as e:
                logger.warning('Nominatim hatası', extra={'area': gkey, 'error': str(e)})
                entry = None
                transient = True
            else:
                transient = False
            with self._lock:
                self._queue.pop(0)
                self._queued.discard(gkey)
                if entry is not None:
                    entry['at'] = time.time()
                    self._cache[gkey] = entry
                    self._dirty = True
                elif not transient:
                    self._cache[gkey] = {'miss': True, 'at': time.time()}
                    self._dirty = True
                if self._dirty and len(self._queue) % 10 == 0:
                    self._save()

    def _get(self, params):
        wait = MIN_INTERVAL_S - (time.time() - self._last_req)
        if wait > 0:
            time.sleep(wait)
        self._last_req = time.time()
        http = self._session or requests
        r = http.get(NOMINATIM_URL, params=params, timeout=15,
                     headers={'User-Agent': USER_AGENT, 'Accept-Language': 'tr'})
        r.raise_for_status()
        return r.json()

    def _fetch(self, il, ilce, mah):
        """Sınır bulunursa giriş, hiç sonuç yoksa None (negatif önbellek)."""
        name = display_mahalle(mah)
        base = {'format': 'jsonv2', 'countrycodes': 'tr', 'polygon_geojson': 1,
                'polygon_threshold': 0.0002, 'limit': 5}
        queries = [
            '%s Mahallesi, %s, %s' % (name, ilce, il),
            '%s, %s, %s' % (name, ilce, il),
        ]
        point = None
        for q in queries:
            hit = pick_nominatim_result(self._get(dict(base, q=q)))
            if hit and not hit['approx']:
                return hit
            if hit and point is None:
                point = hit
        return point


_GEOCODER = None
_GEOCODER_LOCK = threading.Lock()


def geocoder():
    global _GEOCODER
    with _GEOCODER_LOCK:
        if _GEOCODER is None:
            _GEOCODER = AreaGeocoder()
        return _GEOCODER
