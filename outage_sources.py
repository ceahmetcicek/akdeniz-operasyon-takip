# -*- coding: utf-8 -*-
"""Dağıtım şirketi kesinti kaynakları: AEDAŞ / MEDAŞ / OEDAŞ çekme ve tarih ayrıştırma."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from datetime import datetime
from datetime import timedelta
import re
import requests
import threading
import time
from site_ident import clean_location_word
import logging_config
logger = logging_config.get_logger(__name__)


# All districts for the 3 target cities (AEDAŞ)
AEDAS_DISTRICTS = {
    "ANTALYA": [
        "AKSEKİ", "AKSU", "ALANYA", "DEMRE", "DÖŞEMEALTI", "ELMALI",
        "FİNİKE", "GAZİPAŞA", "GÜNDOĞMUŞ", "İBRADI", "KAŞ", "KEMER",
        "KEPEZ", "KONYAALTI", "KORKUTELİ", "KUMLUCA", "MANAVGAT",
        "MURATPAŞA", "SERİK"
    ],
    "BURDUR": [
        "AĞLASUN", "ALTINYAYLA", "BUCAK", "ÇAVDIR", "ÇELTİKÇİ",
        "GÖLHİSAR", "KARAMANLI", "KEMER", "MERKEZ", "TEFENNİ", "YEŞİLOVA"
    ],
    "ISPARTA": [
        "AKSU", "ATABEY", "EĞİRDİR", "GELENDOST", "GÖNEN",
        "KEÇİBORLU", "MERKEZ", "ŞARKİKARAAĞAÇ", "SENİRKENT",
        "SÜTÇÜLER", "ULUBORLU", "YALVAÇ", "YENİŞARBADEMLİ"
    ]
}

# Afyonkarahisar districts (OEDAŞ)
OEDAS_AFYON_DISTRICTS = [
    ("162", "Merkez"), ("163", "Bolvadin"), ("164", "Çay"), ("165", "Dazkırı"),
    ("166", "Dinar"), ("167", "Emirdağ"), ("168", "İhsaniye"), ("169", "Sandıklı"),
    ("170", "Sinanpaşa"), ("171", "Sultandağı"), ("172", "Şuhut"), ("173", "Başmakçı"),
    ("174", "Bayat"), ("175", "İscehisar"), ("176", "Çobanlar"), ("177", "Evciler"),
    ("178", "Hocalar"), ("179", "Kızılören")
]

MONTH_MAP = {
    "ocak": "01", "subat": "02", "şubat": "02", "mart": "03", "nisan": "04",
    "mayis": "05", "mayıs": "05", "haziran": "06", "temmuz": "07",
    "agustos": "08", "ağustos": "08", "eylul": "09", "eylül": "09",
    "ekim": "10", "kasim": "11", "kasım": "11", "aralik": "12", "aralık": "12"
}

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}


def parse_tr_month(month_name):
    month_name = month_name.lower().translate(str.maketrans("ıışğüşöç", "iisgusoc"))
    return MONTH_MAP.get(month_name, "01")


def parse_medas_datetime(dt_str):
    if not dt_str:
        return '', ''
    try:
        if 'T' in dt_str:
            parts = dt_str.split('T')
            date_part = parts[0]
            time_part = parts[1]
            return f"{date_part} {time_part}", date_part
        parts = dt_str.split(' ')
        date_parts = parts[0].split('.')
        if len(date_parts) == 3:
            y, m, d = date_parts[2], date_parts[1], date_parts[0]
            yyyy_mm_dd = f"{y}-{m}-{d}"
            time_part = parts[1] if len(parts) > 1 else '00:00'
            return f"{yyyy_mm_dd} {time_part}:00", yyyy_mm_dd
    except Exception:
        pass
    return dt_str, ''


def parse_oedas_datetime(dt_range_text):
    """Parses '02 Haziran 2026 10:00 - 02 Haziran 2026 13:00' to (start, end, date)."""
    try:
        parts = dt_range_text.split(' - ')
        start_part = parts[0].strip()
        end_part = parts[1].strip() if len(parts) > 1 else start_part

        def convert_single(dt_str):
            tokens = dt_str.split(' ')
            if len(tokens) >= 4:
                day = tokens[0].zfill(2)
                month = parse_tr_month(tokens[1])
                year = tokens[2]
                time = tokens[3]
                return f"{year}-{month}-{day} {time}:00", f"{year}-{month}-{day}"
            return dt_str, ''

        start_dt, date_part = convert_single(start_part)
        end_dt, _ = convert_single(end_part)
        return start_dt, end_dt, date_part
    except Exception:
        pass
    return dt_range_text, dt_range_text, ''


# Service Fetches
def fetch_aedas_district(city, district):
    try:
        r = requests.post(
            'https://www.akdenizedas.com.tr/elektrik-getir',
            data={'countryName': city, 'cityName': district},
            headers=HEADERS,
            verify=False,
            timeout=15
        )
        if r.status_code == 200:
            r.encoding = 'utf-8'
            return r.json()
    except Exception as e:
        logger.error("Error fetching AEDAŞ", extra={"city": city, "district": district, "error": str(e)})
    return []


def fetch_medas_outages():
    try:
        r = requests.get(
            'https://cc.meramedas.com.tr/services/publicdata.ashx?m=mrm_gb1',
            headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.meramedas.com.tr/'},
            verify=False,
            timeout=30
        )
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        logger.error("Error fetching MEDAŞ", extra={"error": str(e)})
    return []


def is_within_week(date_str, now=None):
    """Check if a YYYY-MM-DD date string is within +7 days from today.

    `now` yalnızca testlerin saati dondurması için (davranış aynı; varsayılan
    gerçek zaman).
    """
    if not date_str:
        return False
    try:
        dt = datetime.strptime(date_str, '%Y-%m-%d')
        today = (now or datetime.now()).replace(hour=0, minute=0, second=0, microsecond=0)
        return today - timedelta(days=1) <= dt <= today + timedelta(days=7)
    except Exception:
        return False


def _datetime_parts(value):
    """ISO (`2026-11-03T23:04`) ve boşluklu (`2026-11-03 23:04`) tarih-saati ayırır.

    AEDAŞ harita API'si aktif arızada boşluklu, bazı test/gerçek kayıtlar ise T'li
    biçim döndürüyor; tek bir yardımcı ikisini de aynı saate indirir.
    """
    raw = str(value or '').strip()
    if not raw:
        return '', ''
    if 'T' in raw:
        date_part, rest = raw.split('T', 1)
    elif ' ' in raw:
        date_part, rest = raw.split(' ', 1)
    else:
        return '', raw
    return date_part, rest.strip()[:5]


def format_hhmm(value):
    """Tarih-saat metninden yalnız HH:MM döndürür (T ve boşluk desteği)."""
    return _datetime_parts(value)[1]


def datetime_date(value):
    """Tarih-saat metninden YYYY-MM-DD (veya kaynak tarih) parçasını döndürür."""
    return _datetime_parts(value)[0]


OEDAS_URL = "https://www.osmangaziedas.com.tr/planli-kesinti-duyurulari"


class OedasSeed:
    """İlçeler arası paylaşılan VIEWSTATE tohumu.

    OEDAŞ sayfası istek başına görünüm durumu (VIEWSTATE) istiyor ve her ilçe
    kendi oturumunu kendisi ısıtıyor (paylaşılan oturum eşzamanlı POST'ları
    sıraya sokuyor). Isıtma başarısız olursa ilçe artık burada yayınlanmış
    başka bir oturumun VIEWSTATE'ine düşebiliyor. İlk başarılı yayın kazanır;
    `get()` kısa süre bekler, kilidi tutmaz.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._value = (None, None)

    def publish(self, vs, vsg):
        if not vs or not vsg:
            return
        with self._lock:
            if not self._value[0]:
                self._value = (vs, vsg)
                self._ready.set()

    def get(self, timeout=2.0):
        if not self._ready.wait(timeout):
            return None
        with self._lock:
            return self._value


# --- OEDAŞ ısıtma oturumu havuzu ---------------------------------------------
# Isıtma (GET) sayfa başına ~0,7–1,5 sn; 18 ilçe paralelken sunucu yüküyle
# toplam ~4,2 sn'ye çıkıyor. Oturum + VIEWSTATE çifti dakikalarca geçerli
# olduğundan (canlı doğrulandı: aynı çift ile üst üste 3 POST birebir aynı
# sonucu döndü) bunlar çekimler ARASINDA saklanır: ikinci ve sonraki
# çekimlerde ısıtma GET'i hiç yapılmaz, yalnız ilçe başına arama POST'u gider.
# Bayatlama güvenliği: `_post` 404 dönerse kendi içinde tazeler; ayrıca
# havuzdan gelen oturum 200 dışı yanıt verirse burada bir kez tazelenip
# yeniden denenir. Havuz yalnız başarılı çekim sonrası doldurulur.
_OEDAS_POOL = []                 # (session, vs, vsg, ts)
_OEDAS_POOL_LOCK = threading.Lock()
_OEDAS_POOL_MAX = 24
_OEDAS_POOL_TTL = 600.0          # sn


def _oedas_pool_take():
    with _OEDAS_POOL_LOCK:
        while _OEDAS_POOL:
            session, vs, vsg, ts = _OEDAS_POOL.pop()
            if vs and (time.time() - ts) <= _OEDAS_POOL_TTL:
                return session, vs, vsg
    return None


def _oedas_pool_put(session, vs, vsg):
    if not session or not vs:
        return
    with _OEDAS_POOL_LOCK:
        if len(_OEDAS_POOL) < _OEDAS_POOL_MAX:
            _OEDAS_POOL.append((session, vs, vsg, time.time()))


def _oedas_pool_size():
    with _OEDAS_POOL_LOCK:
        return len(_OEDAS_POOL)


def fetch_oedas_district(vs, vsg, district_id, district_name, seed=None):
    outages = []
    url = OEDAS_URL
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Content-Type': 'application/x-www-form-urlencoded',
        'Referer': url
    }

    # The site rejects stateless POSTs (no ASP.NET session cookie) with a 404
    # page, and it SERIALIZES concurrent requests that share one session id
    # (benchmark: 8 parallel POSTs with a shared id = 11.5s, each thread
    # warming its own session = 2.9s). So every district thread opens its own
    # session and does its own GET first to obtain cookie + fresh VIEWSTATE.
    # Isınmış (oturum + VIEWSTATE) çift varsa havuzdan alınır; ısıtma GET'i
    # yalnız havuz boşken/bayatken yapılır.
    pooled = _oedas_pool_take() if not vs else None
    if pooled is not None:
        session, vs, vsg = pooled
        from_pool = True
    else:
        session = requests.Session()
        from_pool = False

    def _warm_viewstate():
        """GET with this thread's own session, then refresh vs/vsg in place."""
        nonlocal vs, vsg
        try:
            r0 = session.get(url, headers={'User-Agent': headers['User-Agent']},
                             verify=False, timeout=25)
            if r0.status_code == 200:
                vm = re.search(r'id="__VIEWSTATE"\s+value="([^"]+)"', r0.text)
                gm = re.search(r'id="__VIEWSTATEGENERATOR"\s+value="([^"]+)"', r0.text)
                if vm and gm:
                    vs, vsg = vm.group(1), gm.group(1)
                    if seed is not None:
                        seed.publish(vs, vsg)  # diğer ilçelere yedek tohum
                    return True
        except Exception:
            pass
        # Kendi oturumum ısınamadı: başka bir ilçenin yayınladığı tohumu dene.
        if seed is not None and not vs:
            shared = seed.get(2.0)
            if shared and shared[0]:
                vs, vsg = shared
                return True
        return False

    def _build_data():
        return {
            '__VIEWSTATE': vs,
            '__VIEWSTATEGENERATOR': vsg,
            'ctl00$checkwidget': 'true',
            'ctl00$ContentPlaceHolder1$DDLCity': '28',               # Afyonkarahisar
            'ctl00$ContentPlaceHolder1$DDLDistrict': district_id,
            'ctl00$ContentPlaceHolder1$BtnInterruption': 'Arama Yap'
        }

    def _post(data):
        r = session.post(url, data=data, headers=headers, verify=False, timeout=25)
        if r.status_code == 200 and '_404.aspx' in r.text:
            # Session dropped/expired: re-warm (new cookie + VIEWSTATE) and retry once.
            if _warm_viewstate():
                data = dict(data)
                data['__VIEWSTATE'] = vs
                data['__VIEWSTATEGENERATOR'] = vsg
                r = session.post(url, data=data, headers=headers, verify=False, timeout=25)
        return r

    if not from_pool:
        _warm_viewstate()  # this thread's own session cookie + fresh VIEWSTATE

    for attempt in range(2):
        try:
            r = _post(_build_data())
            if r.status_code != 200 and from_pool:
                # Havuzdan gelen oturum bayatlamış olabilir (404/500): bir kez
                # tazele ve tekrar dene; başarısızsa boş dön (eski davranış).
                if _warm_viewstate():
                    from_pool = False
                    r = _post(_build_data())
            if r.status_code != 200:
                return outages

            current_html = r.text
            page = 1
            found_old = False  # Stop paginating once we find items older than 7 days

            while True:
                items = re.findall(
                    r'<li[^>]*id=["\']ctl00_ContentPlaceHolder1_GrdInterruption_[^"\']*["\'][^>]*>([\s\S]*?)</li>',
                    current_html
                )

                for li_html in items:
                    # <b>02 Haziran 2026 10:00 - 02 Haziran 2026 13:00</b>
                    dt_match = re.search(r'<b>\s*(\d{2}\s+[^\s]+\s+\d{4}\s+\d{2}:\d{2}\s*-\s*\d{2}\s+[^\s]+\s+\d{4}\s+\d{2}:\d{2})\s*</b>', li_html)
                    msg_match = re.search(r'<p>([\s\S]*?)</p>', li_html)

                    if dt_match and msg_match:
                        dt_text = dt_match.group(1).strip()
                        msg_text = re.sub(r'\s+', ' ', msg_match.group(1)).strip()

                        # Parse date to check if within 7 days
                        _, _, date_part = parse_oedas_datetime(dt_text)
                        if not is_within_week(date_part):
                            found_old = True
                            continue

                        outages.append({
                            "district": district_name,
                            "datetime_range": dt_text,
                            "message": msg_text
                        })

                # Stop paginating if we found old items (pages are sorted newest-first)
                if found_old:
                    break

                # Check next page
                next_page_str = f"Page${page + 1}"
                if next_page_str in current_html:
                    vs_match = re.search(r'id="__VIEWSTATE"\s+value="([^"]+)"', current_html)
                    vsg_match = re.search(r'id="__VIEWSTATEGENERATOR"\s+value="([^"]+)"', current_html)

                    if vs_match and vsg_match:
                        page_data = {
                            '__VIEWSTATE': vs_match.group(1),
                            '__VIEWSTATEGENERATOR': vsg_match.group(1),
                            'ctl00$checkwidget': 'true',
                            'ctl00$ContentPlaceHolder1$DDLCity': '28',
                            'ctl00$ContentPlaceHolder1$DDLDistrict': district_id,
                            '__EVENTTARGET': 'ctl00$ContentPlaceHolder1$GrdInterruption',
                            '__EVENTARGUMENT': next_page_str
                        }
                        r_next = _post(page_data)
                        if r_next.status_code == 200:
                            current_html = r_next.text
                            page += 1
                            continue
                break
            # Başarılı çekim: oturum + VIEWSTATE sonraki çekime hazır olsun.
            _oedas_pool_put(session, vs, vsg)
            return outages
        except requests.exceptions.Timeout:
            if attempt == 0:
                time.sleep(1.0)
                _warm_viewstate()  # taze durumla yeniden dene
                continue
            logger.warning("OEDAŞ timeout", extra={"district": district_name, "timeout": 25})
        except Exception as e:
            if attempt == 0:
                time.sleep(1.0)
                _warm_viewstate()  # taze durumla yeniden dene
                continue
            logger.error("Error fetching OEDAŞ", extra={"district": district_name, "error": str(e)})

    return outages


def fetch_all_oedas_outages(target_districts=None):
    """Tüm Afyon ilçelerinin planlı kesintilerini eş zamanlı çeker.

    İlk çekimde 18 ilçe tek dalgada kendi oturumlarını ısıtır (~3,7–4,2 s ölçüldü).
    Sonraki çekimler ısınmış (oturum + VIEWSTATE) çiftleri **havuzdan** alır;
    ısıtma GET'i hiç yapılmaz, yalnız ilçe başına arama POST'u gider. Ölçüm:
    ilk çekim 3,65 s → sonraki çekim ~2,3 s (65 kayıt + ilçe dağılımı birebir aynı).
    Tohum GET'i yalnız havuz ilçeleri karşılamıyorsa çalışır (yedek yol).
    """
    all_outages = []
    url = OEDAS_URL
    try:
        districts_to_fetch = OEDAS_AFYON_DISTRICTS
        if target_districts:
            norm_targets = {clean_location_word(d) for d in target_districts if d}
            filtered = [
                (d_id, d_name) for d_id, d_name in OEDAS_AFYON_DISTRICTS
                if any(clean_location_word(d_name) in nt or nt in clean_location_word(d_name) for nt in norm_targets)
            ]
            if filtered:
                districts_to_fetch = filtered

        if not districts_to_fetch:
            return all_outages

        seed = OedasSeed()

        def _seed_fetch():
            """Yedek VIEWSTATE tohumu (kritik yolda değil, ilçelerle paralel)."""
            try:
                r = requests.get(url, headers=HEADERS, verify=False, timeout=25)
                if r.status_code != 200:
                    return
                vm = re.search(r'id="__VIEWSTATE"\s+value="([^"]+)"', r.text)
                gm = re.search(r'id="__VIEWSTATEGENERATOR"\s+value="([^"]+)"', r.text)
                if vm and gm:
                    seed.publish(vm.group(1), gm.group(1))
            except Exception:
                pass

        tasks = []
        # Tüm ilçeler tek dalgada: ilçe başına 1 ısıtma + 1 arama isteği düşüyor
        # (havuz doluysa ısıtma yok).
        workers = min(32, max(2, len(districts_to_fetch) + 1))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            # Havuz bu çekimi karşılamıyorsa tohum GET'ini de paralel başlat.
            if _oedas_pool_size() < len(districts_to_fetch):
                executor.submit(_seed_fetch)
            for dist_id, dist_name in districts_to_fetch:
                tasks.append(
                    executor.submit(fetch_oedas_district, None, None, dist_id, dist_name, seed)
                )

            for future in as_completed(tasks):
                try:
                    res = future.result()
                    if res:
                        all_outages.extend(res)
                except Exception:
                    pass
    except Exception as e:
        logger.error("Error in overall OEDAŞ fetch", extra={"error": str(e)})

    return all_outages


def fetch_medas_active_outages():
    """Fetch active (unplanned) outages from MEDAŞ map API."""
    try:
        r = requests.get(
            'https://www.meramedas.com.tr/kesintiler/ajax',
            headers=HEADERS,
            verify=False,
            timeout=15
        )
        if r.status_code == 200:
            r.encoding = 'utf-8'
            data = r.json()
            return [item for item in data if item.get('IS_TIPI') == 'PLANSIZ']
    except Exception as e:
        logger.error("Error fetching MEDAŞ active outages", extra={"error": str(e)})
    return []


def resolve_aedas_locations(tm_nos, cache):
    """Resolve transformer numbers to ilce/mahalle via AEDAŞ GetLocation API."""
    to_fetch = [tm for tm in tm_nos if tm not in cache]

    def _fetch_one(tm):
        try:
            r = requests.get(
                f'https://kesintiapi.ckenerji.com.tr/AEDAS/GetLocation?tmno={tm}',
                verify=False, timeout=8
            )
            if r.status_code == 200:
                res = r.json().get('results', [])
                if res:
                    return tm, res[0]
        except Exception:
            pass
        return tm, None

    if to_fetch:
        with ThreadPoolExecutor(max_workers=25) as executor:
            futures = [executor.submit(_fetch_one, tm) for tm in to_fetch[:350]]
            for future in as_completed(futures):
                tm, loc = future.result()
                if loc:
                    cache[tm] = loc


def fetch_aedas_map_data(location_cache):
    """
    Fetch ALL outages (both Planned/Bildirimli and Active/Bildirimsiz) from AEDAŞ Map API
    (kesinti.akdenizedas.com.tr / RetrieveOutages).
    Returns (planned_map_outages, active_map_outages).
    """
    planned_map_outages = []
    active_outages = []
    try:
        r1 = requests.get(
            'https://kesintiapi.ckenerji.com.tr/AEDAS/RetrieveOutages',
            verify=False, timeout=15
        )
        if r1.status_code != 200:
            return [], []

        all_outages = r1.json().get('Outage', [])
        if not all_outages:
            return [], []

        r2 = requests.get(
            'https://kesintiapi.ckenerji.com.tr/AEDAS/RetrieveOutageTransformersList',
            verify=False, timeout=15
        )
        if r2.status_code != 200:
            return [], []

        transformers = r2.json().get('OutageTransformersList', {}).get('OutageTransformers', [])

        outage_tms = {}
        for t in transformers:
            ono = t.get('OUTAGE_NO')
            tm = t.get('TM_NO')
            if ono and tm:
                outage_tms.setdefault(ono, set()).add(tm)

        planned = [o for o in all_outages if o.get('BILDIRIM_TURU') == 'Bildirimli']
        unplanned = [o for o in all_outages if o.get('BILDIRIM_TURU') != 'Bildirimli']

        # Collect all transformers to resolve
        all_tms = set()
        for o in all_outages:
            ono = o.get('OUTAGE_NO')
            if ono in outage_tms:
                all_tms.update(outage_tms[ono])

        resolve_aedas_locations(list(all_tms), location_cache)

        # 1. Process Planned outages from map
        for o in planned:
            ono = o.get('OUTAGE_NO')
            msg = o.get('MESSAGE', '')
            start_t = o.get('RPTD_DATE', '')
            est_t = o.get('EST_REPAIR_TIME', '') or start_t
            tms = outage_tms.get(ono, set())
            seen_locs = set()
            for tm in tms:
                if tm in location_cache:
                    loc = location_cache[tm]
                    il = loc.get('il', 'ANTALYA') or 'ANTALYA'
                    ilce = loc.get('ilce', '') or ''
                    mah = loc.get('mahalle', '') or ''
                    loc_key = (il, ilce, mah)
                    if ilce and mah and loc_key not in seen_locs:
                        seen_locs.add(loc_key)
                        planned_map_outages.append({
                            'plannedOutage': {
                                'city': il,
                                'county': ilce,
                                'startDateTime': start_t,
                                'endDateTime': est_t,
                                'reason': msg or 'Planlı Kesinti (AEDAŞ Harita)'
                            },
                            'zone': {
                                'district': mah
                            }
                        })

        # 2. Process Unplanned / Active breakdowns from map
        for o in unplanned:
            ono = o.get('OUTAGE_NO')
            tms = outage_tms.get(ono, set())
            ilceler = set()
            mahalleler = set()
            konumlar = set()       # (il, ilçe, mahalle): harita bölgeleri için eşli konum
            for tm in tms:
                if tm in location_cache:
                    loc = location_cache[tm]
                    if loc.get('ilce'):
                        ilceler.add(loc['ilce'])
                    if loc.get('mahalle'):
                        mahalleler.add(loc['mahalle'])
                    if loc.get('ilce') and loc.get('mahalle'):
                        konumlar.add((loc.get('il') or 'ANTALYA', loc['ilce'], loc['mahalle']))

            active_outages.append({
                'outage_no': ono,
                'message': o.get('MESSAGE', ''),
                'start_time': o.get('RPTD_DATE', ''),
                'est_repair_time': o.get('EST_REPAIR_TIME', ''),
                'ilceler': list(ilceler),
                'mahalleler': list(mahalleler),
                'konumlar': sorted(konumlar),
            })
    except Exception as e:
        logger.error("Error fetching AEDAŞ map outages", extra={"error": f"{type(e).__name__}: {e}"})

    return planned_map_outages, active_outages


def fetch_aedas_active_outages(location_cache):
    """Back-compat wrapper for active outages only."""
    _, active = fetch_aedas_map_data(location_cache)
    return active
