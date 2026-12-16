# -*- coding: utf-8 -*-
"""Telegram bot katmanı — app.py'den bağımsız, tek başına test edilebilir.

Uzun yoklama (long polling) ile çalışır: dışa açık sunucu/port, webhook veya
ek kütüphane gerekmez (yalnız `requests`). Bot thread'i masaüstü uygulamasının
içinde yaşar.

Komutlar (serbest metin de kabul edilir):
  mains / şebeke            → Mains (şebeke) alarmı olan sahalar  (Chrome/OWS)
  antalya 12.10.2026        → o il + tarihteki planlı kesintili sahalar
  12.10.2026                → o tarihteki tüm planlı kesintiler
  yarın konya               → yarının planlı kesintileri (konya)
  cuma manavgat             → gelecek cuma (Manavgat ilçesi TOROS/ANTALYA)
  /durum, /yardim
  🎙️ sesli mesaj            → "kayıt <saha kodu/ismi>, ekip <ekip>, çalışma <işlem>"
                             notu (metne çevrilir, "evet" deyince OMC raporuna yazılır)

Sesli not: bota bıraktığın ses kaydı (`voice`) Telegram'dan indirilip
`speech_to_text` ile metne çevrilir; metinden saha/ekip/işlem alanları
çıkarılır (`parse_voice_note`) ve onayından sonra OMC raporuna yeni satır
olarak yazılır (app.py köprüsü).

Güvenlik: `allowed_chat_ids` boşsa bot herkese cevap verir (kurulum kolaylığı);
liste doluysa yalnız o sohbetlere cevap verir. Her cevaba sohbet kimliği notu
eklenerek kullanıcı kendi kimliğini görüp listeye ekleyebilir (app.py yapar).
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

import requests
import logging_config

logger = logging_config.get_logger(__name__)

TELEGRAM_API_BASE = 'https://api.telegram.org'
MAX_MESSAGE_LEN = 4096        # Telegram sert sınırı
SAFE_CHUNK_LEN = 3800         # başlık/emoji payı bırakılmış güvenli parça
MAX_PLANNED_RECORDS = 75      # tek yanıtta listelenecek azami planlı kesinti
MAX_MAINS_ITEMS = 120         # tek yanıtta listelenecek azami mains alarmı

# --- Komut sözlükleri -------------------------------------------------------
MAINS_KEYWORDS = (
    'mains', 'ac mains', 'mains input', 'mains failure',
    'sebeke', 'şebeke', 'sebeke alarmi', 'sebeke alarmı',
)
HELP_WORDS = ('/start', '/yardim', '/yardım', '/help', '/komutlar',
              'yardim', 'yardım', 'help', 'komutlar', 'komut', 'menu', 'menü', '?')
STATUS_WORDS = ('/durum', 'durum', 'status', '/status')

# Jeneratör/OMC tarafı da bottan sorulabilsin (uygulama desteklerse cevaplar)
GENERATOR_KEYWORDS = ('jenerator', 'jeneratör', 'jeneratorler', 'jeneratörler')
OMC_KEYWORDS = ('omc', 'rapor', 'son kayitlar', 'son kayıtlar')

# --- Sesli not sözlükleri ----------------------------------------------------
# Not metninin başındaki dolgu kelimeler ("kayıt ...", "sesli not ...")
NOTE_PREFIX_WORDS = {
    'KAYIT', 'KAYITLAR', 'KAYDI', 'NOT', 'NOTU', 'NOTLAR', 'SESLI', 'SES', 'MESAJ',
    'MESAJI', 'VOICE', 'BIR', 'BU', 'SU', 'TAMAM', 'BAK',
}

# Rol → kalıplar (uzun kalıplar önce denenir; BÜYÜK harfli katlanmış metinde aranır)
NOTE_MARKERS = (
    ('saha', ('SAHASINDAKI', 'SAHASINDA', 'SAHASINA', 'SAHASIYLA', 'SAHASINI', 'SAHASI',
              'SAHADA', 'SAHAYA', 'SAHALAR', 'SAHAMIZDA', 'SAHAMIZ', 'SAHA',
              'BOLGESINDE', 'BOLGESI', 'BOLGE', 'SITESINDE', 'SITESI', 'SITE')),
    ('ekip', ('EKIBIYE','EKIPE','EKIBIYLE', 'EKIBIMIZLE', 'EKIBIMIZ', 'EKIBINDE', 'EKIBI', 'EKIPLER', 'EKIP',
              'PERSONELI', 'PERSONEL', 'NOBETCISI', 'NOBETCI', 'TIMI', 'TIM')),
    ('calisma', ('YAPILAN ISLEM', 'YAPILAN', 'ISLEMLERI', 'ISLEMLER', 'ISLEMI', 'ISLEM',
                 'CALISMASI', 'CALISMA', 'ACIKLAMASI', 'ACIKLAMA')),
)

# Önek (etiket) olarak kullanılabilen YALIN rol kelimeleri: "ekip kemal" →
# ekip='kemal', "çalışma jeneratör bağlandı" → çalışma='jeneratör bağlandı'.
# Çekimli biçimler (EKIBI, SAHASI, ISLEMI…) değeri kalıptan ÖNCE alır:
# "kemal ekibi" → ekip='kemal'.
BARE_ROLE_MARKERS = frozenset((
    # saha
    'SAHA', 'SAHALAR', 'SITE', 'BOLGE',
    # ekip
    'EKIP', 'EKIPLER', 'PERSONEL', 'NOBETCI', 'TIM', 'EKIPE','EKIBIYE',
    # çalışma
    'ISLEM', 'ISLEMLER', 'CALISMA', 'ACIKLAMA', 'YAPILAN', 'YAPILAN ISLEM',
))

# "saha kontrol yapıldı" / "saha bakımı yapıldı" gibi ifadelerde "saha" bir
# etiket değil, İŞLEMİN parçasıdır: kalıptan sonraki metin bu fiillerle
# başlıyorsa saha etiketi sayılmaz (işlem olarak kalır).
_WORK_VERB_HINTS = frozenset((
    # iş fiilleri
    'KONTROL', 'BAKIM', 'BAKIMI', 'ARIZA', 'ARIZASI', 'TAMIR', 'TAMIRI',
    'ONARIM', 'ONARIMI', 'TEMIZLIK', 'TEMIZLIGI', 'MUDAHALE', 'GIDERILDI',
    'YAPILDI', 'YAPILACAK', 'KAPATILDI', 'ACILDI', 'ACILACAK', 'ENERJI',
    'ENERJISI', 'KESINTI', 'KESINTISI', 'BAGLANDI', 'BAGLANTI', 'DEGISIM',
    'DEGISTIRILDI', 'BAKILDI', 'TADILAT', 'MONTAJ', 'DEMONTAJ',
    # cihaz/ekipman adları ("ekip kemal jeneratör bağlandı" → ekip='kemal')
    'JENERATOR', 'JENERATÖR', 'TRAFO', 'AYIRICI', 'KESICI', 'SIGORTA',
    'PANEL', 'KABLO', 'ALARM', 'KAPI',
))


def _first_word(text: str) -> str:
    """Metnin ilk kelimesi (büyük harfe katlanmış, kenar noktalaması atılmış)."""
    m = re.match(r'^([^\s]+)', _fold_len(text or ''))
    return m.group(1).strip('.,;:-') if m else ''


def _split_at_work_verb(text: str) -> tuple[str, str]:
    """Kısa alan (saha/ekip) değerini ilk iş fiilinde/cihaz adında keser.

    "kemal jeneratör bağlandı" → ('kemal', 'jeneratör bağlandı'). İlk kelime
    zaten iş fiili/cihaz ise değer yoktur: ('', metin).
    """
    words = str(text or '').split(' ')
    for i, w in enumerate(words):
        if _fold_len(w).strip('.,;:') in _WORK_VERB_HINTS:
            if i == 0:
                return '', str(text or '')
            return ' '.join(words[:i]).strip(), ' '.join(words[i:]).strip()
    return str(text or '').strip(), ''


def _next_value_stop(text: str, end: int) -> int:
    """Etiketten SONRAKI değerin bittiği yer (arada metin bulunan ilk kalıp).

    Hemen yanındaki (arada metin olmayan) kalıplar sınır sayılmaz: çünkü
    "çalışma saha kontrol yapıldı" ifadesinde "saha" işlemin PARÇASIDIR.
    """
    folded = _fold_len(text)
    scan = end
    while True:
        hit = _find_marker(folded, scan)
        if not hit:
            return len(text)
        idx, _nlen, _role, marker = hit
        if text[end:idx].strip(' ,;:-'):
            return idx
        scan = idx + len(marker)

# Yazmadan önce onay: "evet"/"hayır" gibi tek kelimelik cevaplar
CONFIRM_WORDS = (
    'evet', 'evet yaz', 'evet kaydet', 'onayla', 'onayliyorum', 'onay', 'tamam',
    'tamamdir', 'olur', 'yaz', 'kaydet', 'ekle', 'gonder', 'yes', 'ok', 'okay',
)
CANCEL_WORDS = (
    'hayir', 'iptal', 'iptal et', 'vazgec', 'vazgeciyorum', 'bosver', 'sil', 'yok',
    'gec', 'no', 'dur',
)

# Konum linki isteği: "<saha adı/kodu> konum" → bot sahanın harita linkini gönderir
LOCATION_WORDS = (
    'konum linki', 'konumu', 'konumunu', 'konum',
    'haritada', 'haritadaki', 'harita', 'maps', 'google maps', 'location',
    'koordinatlari', 'koordinatları', 'koordinati', 'koordinatı', 'koordinat',
    'adresi', 'adres', 'nerede',
)
_LOCATION_RE = None      # normalize_tr tanımlandıktan sonra üretilir (bkz. _location_re)


def _location_re() -> re.Pattern[str]:
    """Konum anahtar kelimeleri kalıbı (büyük harf + Türkçe katlama ile)."""
    global _LOCATION_RE
    if _LOCATION_RE is None:
        words = sorted({normalize_tr(w) for w in LOCATION_WORDS}, key=len, reverse=True)
        _LOCATION_RE = re.compile(r'\b(' + '|'.join(re.escape(w) for w in words) + r')\b')
    return _LOCATION_RE

VOICE_UNSUPPORTED_TEXT = (
    "🎙️ Ses kaydını aldım ama bu botta sesli not işleme kapalı.\n"
    "Notu yazılı olarak da bırakabilirsin:\n"
    "kayıt B07_V1642, ekip kemal, çalışma jeneratör bağlandı"
)

VOICE_USAGE_TEXT = (
    "🎙️ Sesli nottan saha/ekip/işlem bilgisini çıkaramadım.\n"
    "Şöyle söylemeyi dene (saha için \"kayıt\", ekip için \"ekip\", iş için \"çalışma\"):\n"
    "\"kayıt <saha kodu/ismi>, ekip <ekip>, çalışma <yapılan işlem>\"\n"
    "Örnek: \"kayıt B07_V1642, ekip kemal, çalışma jeneratör bağlandı\"\n"
    "Çekimli söyleyiş de olur: \"kayıt manavgat oymapınar sahası, 3. ekip, bakım yapıldı\"\n"
    "Aynı cümleyi yazıyla da yazabilirsin."
)

TR_PROVINCES = (
    'ADANA', 'ADIYAMAN', 'AFYONKARAHISAR', 'AGRI', 'AKSARAY', 'AMASYA', 'ANKARA',
    'ANTALYA', 'ARDAHAN', 'ARTVIN', 'AYDIN', 'BALIKESIR', 'BARTIN', 'BATMAN',
    'BAYBURT', 'BILECIK', 'BINGOL', 'BITLIS', 'BOLU', 'BURDUR', 'BURSA',
    'CANAKKALE', 'CANKIRI', 'CORUM', 'DENIZLI', 'DIYARBAKIR', 'DUZCE', 'EDIRNE',
    'ELAZIG', 'ERZINCAN', 'ERZURUM', 'ESKISEHIR', 'GAZIANTEP', 'GIRESUN',
    'GUMUSHANE', 'HAKKARI', 'HATAY', 'IGDIR', 'ISPARTA', 'ISTANBUL', 'IZMIR',
    'KAHRAMANMARAS', 'KARABUK', 'KARAMAN', 'KARS', 'KASTAMONU', 'KAYSERI',
    'KIRIKKALE', 'KIRKLARELI', 'KIRSEHIR', 'KILIS', 'KOCAELI', 'KONYA', 'KUTAHYA',
    'MALATYA', 'MANISA', 'MARDIN', 'MERSIN', 'MUGLA', 'MUS', 'NEVSEHIR', 'NIGDE',
    'ORDU', 'OSMANIYE', 'RIZE', 'SAKARYA', 'SAMSUN', 'SIIRT', 'SINOP', 'SIVAS',
    'SANLIURFA', 'SIRNAK', 'TEKIRDAG', 'TOKAT', 'TRABZON', 'TUNCELI', 'USAK',
    'VAN', 'YALOVA', 'YOZGAT', 'ZONGULDAK',
)

# Komut cümlelerinde geçen, il/ilçe sanılmaması gereken kelimeler
GENERIC_WORDS = {
    'planli', 'planlı', 'kesinti', 'kesintiler', 'kesintisi', 'liste', 'listele',
    'saha', 'sahalar', 'sahaları', 'goster', 'göster', 've', 'ile', 'icin', 'için',
    'bugun', 'bugün', 'yarin', 'yarın', 'mains', 'sebeke', 'şebeke', 'jenerator',
    'jeneratör', 'omc', 'rapor', 'durum', 'alarm', 'alarmi', 'alarmı', 'olan', 'var',
    'acik', 'açık', 'kapi', 'kapı', 'bugunun', 'bugünün', 'yarinin', 'yarının',
}

_WEEKDAYS_TR = {
    'pazartesi': 0, 'sali': 1, 'çarşamba': 2, 'carsamba': 2, 'persembe': 3,
    'perşembe': 3, 'cuma': 4, 'cumartesi': 5, 'pazar': 6,
}

_RE_ISO_DATE = re.compile(r'^(\d{4})-(\d{1,2})-(\d{1,2})$')
_RE_DOT_DATE = re.compile(r'^(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?$')

HELP_TEXT = (
    "🤖 KESİNTİ TAKİP BOTU — komutlar\n\n"
    "⚡ mains\n"
    "   Mains (şebeke) alarmı olan sahaları listeler.\n\n"
    "📅 <il> <tarih>\n"
    "   Örnek: antalya 12.10.2026 · 12.10.2026 konya · yarın manavgat · cuma antalya\n"
    "   Belirtilen il/tarihteki planlı kesintili sahaları listeler.\n"
    "   (İl yazmazsanız tüm iller, tarih yazmazsanız bugün kullanılır.)\n\n"
    "⚡ jeneratör  → çalışan jeneratörler (OMC raporu)\n"
    "📋 omc        → OMC raporundan son kayıtlar\n"
    "\n"
    "📍 <saha> konum → o sahanın konum linkini gönderir\n"
    "   Örnek: manavgat oymapınar konum · B07_V1642 konum · 9354 konum\n"
    "   (Google Maps bağlantısı; DCNMS saha no ile de aranır)\n"
    "\n"
    "🎙️ sesli not  → ses kaydı bırak: \"kayıt <saha kodu/ismi>, ekip <ekip>, çalışma <işlem>\"\n"
    "   Ses metne çevrilir, sahası listeden bulunur; onayınla (\"evet\") OMC\n"
    "   raporuna YENİ SATIR olarak yazılır. Yazıyla da olur:\n"
    "   kayıt B07_V1642, ekip kemal, çalışma jeneratör bağlandı\n"
    "   (çekimli söyleyiş de olur: kayıt manavgat oymapınar sahası, kemal ekibi, bakım)\n"
    "\n"
    "📊 durum      → bot durumu"
)

UNKNOWN_TEXT = (
    "Komutu anlayamadım. 🙂\n"
    "Örnekler:\n"
    "• mains\n"
    "• antalya 12.10.2026\n"
    "• yarın konya\n"
    "• kayıt B07_V1642, ekip kemal, çalışma jeneratör bağlandı (sesli de olur)\n"
    "• kayıt manavgat oymapınar sahası, kemal ekibi, bakım (çekimli de olur)\n"
    "• manavgat oymapınar konum (sahanın konum linki)\n"
    "Yardım için: /yardim"
)


# --- Normalizasyon -----------------------------------------------------------

def normalize_tr(text: Any) -> str:
    """app.normalize_tr ile aynı kural: büyük harf + Türkçe harf katlama."""
    if text is None:
        return ''
    s = str(text).upper()
    return s.translate(str.maketrans('İĞÜŞÖÇ', 'IGUSOC')).strip()


# --- İl adı çözümleme --------------------------------------------------------

_PROVINCE_SET = {normalize_tr(p) for p in TR_PROVINCES}

# Türkçe hâl ekleri: 'afyonda' → 'afyon', "konya'ya" → 'konya'.
# Uzun ekler önce denenir; kök yalnız TEK bir il adına oturuyorsa kabul edilir.
# (normalize_tr büyük harfe çevirdiği için ekler de büyük tutulur)
_TR_SUFFIXES = tuple(s.upper() for s in (
    'dakiler', 'dekiler', 'daki', 'deki', 'taki', 'teki',
    'nin', 'nın', 'dan', 'den', 'tan', 'ten', 'na', 'ne', 'ya', 'ye',
    'in', 'ın', 'un', 'ün', 'da', 'de', 'ta', 'te', 'li', 'lı', 'lu', 'lü',
    'yi', 'yı', 'yu', 'yü', 'a', 'e', 'i', 'ı', 'u', 'ü',
))


def _split_tokens(text: str) -> List[str]:
    """Metni kelimelere ayırır: kesme işareti boşluğa çevrilir, noktalama atılır."""
    cleaned = str(text or '').replace('’', ' ').replace("'", ' ')
    out: List[str] = []
    for raw in re.split(r"[\s,;]+", cleaned):     # '/' bölünmez: 12/10/2026 tek kelime kalsın
        tok = raw.strip('.,;:!?()[]-*<>"')
        if tok:
            out.append(tok)
    return out


def _token_stems(token: str) -> List[str]:
    """Bir kelimenin olası kökleri: kendisi + ek atılmış hâlleri (uzundan kısaya)."""
    n = normalize_tr(token)
    stems = [n]
    for suf in _TR_SUFFIXES:
        if len(n) > len(suf) + 2 and n.endswith(suf):
            stem = n[:-len(suf)]
            if stem not in stems:
                stems.append(stem)
    return stems


def canonical_province(name: Any) -> str:
    """İl adını TR_PROVINCES'teki kanonik yazıma çevirir; çözülemezse '' döner.

    'AFYONKARAHİSAR' / 'afyonkarahisar' / 'AFYON' → 'AFYONKARAHISAR'.
    """
    n = normalize_tr(name)
    if not n:
        return ''
    if n in _PROVINCE_SET:
        return n
    if len(n) >= 4:
        cands = [p for p in _PROVINCE_SET if p.startswith(n)]
        if len(cands) == 1:
            return cands[0]
    return ''


# --- Tarih yardımcıları ------------------------------------------------------

def parse_date_token(token: str, today: Optional[_dt.date] = None) -> Optional[str]:
    """Tek bir tarih ifadesini 'YYYY-MM-DD' biçimine çevirir (olmazsa None).

    Kabul edilenler: 2026-10-12 · 12.10.2026 · 12/10/2026 · 12.10 (bu yıl) ·
    bugün · yarın · pazartesi…pazar (en yakın gün).
    """
    if not token:
        return None
    today = today or _dt.date.today()
    t = token.strip()
    low = t.lower()

    if low in ('bugün', 'bugun', 'şimdi', 'simdi', 'today'):
        return today.isoformat()
    if low in ('yarın', 'yarin', 'tomorrow'):
        return (today + _dt.timedelta(days=1)).isoformat()

    wd = _WEEKDAYS_TR.get(low)
    if wd is not None:
        ahead = (wd - today.weekday()) % 7
        return (today + _dt.timedelta(days=ahead)).isoformat()

    m = _RE_ISO_DATE.match(t)
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None

    m = _RE_DOT_DATE.match(t)
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else today.year
        try:
            return _dt.date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


def to_iso_date(value: Any) -> str:
    """Analiz kayıtlarındaki tarih ('2026-10-12', '12.10.2026', datetime…) → ISO."""
    if value is None or value == '':
        return ''
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.date().isoformat() if isinstance(value, _dt.datetime) else value.isoformat()
    s = str(value).strip()
    if not s:
        return ''
    head = s.split(' ')[0].split('T')[0]
    iso = parse_date_token(head)
    return iso or ''


def format_display_date(iso: str) -> str:
    """'2026-10-12' → '12.10.2026' (kullanıcı dili)."""
    if not iso:
        return ''
    try:
        y, m, d = iso.split('-')
        return f"{int(d)}.{int(m)}.{y}"
    except Exception:
        return iso


def extract_date(text: str, today: Optional[_dt.date] = None) -> Optional[str]:
    """Metnin içinden tarih ifadesini bulur (yoksa None)."""
    if not text:
        return None
    today = today or _dt.date.today()
    for raw in _split_tokens(text):
        for tok in (raw, raw.rstrip('.')):
            if not tok:
                continue
            iso = parse_date_token(tok, today=today)
            if iso:
                return iso
    return None


def extract_city(text: str, known_ils: Optional[Iterable[str]] = None,
                 today: Optional[_dt.date] = None,
                 avoid: Optional[Iterable[str]] = None) -> Optional[str]:
    """Metinden il adını bulur.

    Sıra: tam eşleşme → kanonik il adı → tekil ön-ek ('afyon' → AFYONKARAHISAR)
    → ek atılmış kök ('afyonda', "konya'ya" → o il). `avoid` (ör. ilçe adları)
    verilirse o kelimeler il sanılmaz; ancak il adı çözülebiliyorsa öncelik ilde.
    """
    if not text:
        return None
    ils: Dict[str, str] = {normalize_tr(p): p for p in TR_PROVINCES}
    for il in (known_ils or []):
        n = normalize_tr(il)
        if n:
            ils.setdefault(n, str(il))
    skip = {normalize_tr(x) for x in (avoid or []) if x}

    for raw in _split_tokens(text):
        if re.search(r'\d', raw):
            continue
        n = normalize_tr(raw)
        if len(n) < 3:
            continue
        if n in ils:
            return ils[n]
        canon = canonical_province(n)
        if canon:
            return canon
        if n in skip:                      # bilinen ilçe: il sanılmasın
            continue
        if len(n) >= 4:
            cands = [v for k, v in ils.items() if k.startswith(n)]
            if len(cands) == 1:
                return cands[0]
        # ek atılmış kök: 'afyonda' → 'afyon'
        for stem in _token_stems(n)[1:]:
            if len(stem) < 3 or stem in skip:
                continue
            if stem in ils:
                return ils[stem]
            canon = canonical_province(stem)
            if canon:
                return canon
    return None


# --- Komut çözümleme ---------------------------------------------------------

def extract_district(text: str, known_districts: Optional[Iterable[str]] = None,
                     exclude: Optional[Iterable[str]] = None) -> Optional[str]:
    """Metinden ilçe adını bulur (il/ayrıştırılmış kelimeler hariç tutulur)."""
    if not text or not known_districts:
        return None
    dist_map: Dict[str, str] = {}
    for d in known_districts:
        n = normalize_tr(d)
        if len(n) >= 3 and n not in GENERIC_WORDS:
            dist_map.setdefault(n, str(d).strip())
    if not dist_map:
        return None
    skip = {normalize_tr(x) for x in (exclude or []) if x}
    skip |= GENERIC_WORDS
    fallback = None
    for raw in _split_tokens(text):
        if re.search(r'\d', raw):
            continue
        n = normalize_tr(raw)
        if len(n) < 3 or n in skip:
            continue
        if n in dist_map:
            return dist_map[n]
        # ek atılmış kök: 'sandıklıda' → 'sandıklı'
        for stem in _token_stems(n)[1:]:
            if len(stem) < 3 or stem in skip:
                continue
            if stem in dist_map:
                return dist_map[stem]
        if len(n) >= 4 and fallback is None:
            cands = [v for k, v in dist_map.items() if k.startswith(n)]
            if len(cands) == 1:
                fallback = cands[0]
    return fallback


def parse_command(text: str, known_ils: Optional[Iterable[str]] = None,
                  known_districts: Optional[Iterable[str]] = None,
                  today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """Serbest metni niyete çevirir.

    Dönen: {'intent': 'mains'|'planned'|'generators'|'omc'|'help'|'status'|'note'|'
            'confirm'|'cancel'|'location'|'unknown',
            'il': str|None, 'ilce': str|None, 'tarih': 'YYYY-MM-DD'|None, 'raw': str,
            'site_query': str|None (yalnız location)}
    """
    raw = (text or '').strip()
    low = raw.lower()
    norm = normalize_tr(raw)

    out: Dict[str, Any] = {'intent': 'unknown', 'il': None, 'ilce': None,
                           'tarih': None, 'raw': raw, 'site_query': None}
    if not raw:
        return out

    # 0) Sesli not / onay / iptal (bekleyen not olup olmadığını app.py bilir)
    plain = re.sub(r'\s+', ' ', re.sub(r'[^\w\s]', ' ', norm.lower())).strip()
    if plain in CONFIRM_WORDS:
        out['intent'] = 'confirm'
        return out
    if plain in CANCEL_WORDS:
        out['intent'] = 'cancel'
        return out
    norm_plain = re.sub(r'\s+', ' ', re.sub(r'[^\w\s]', ' ', norm)).strip()
    first = norm_plain.split(' ', 1)[0] if norm_plain else ''
    if first in ('KAYIT', 'KAYITLAR', 'NOT', 'NOTU', 'SESLI', 'SES', 'MESAJ', 'VOICE',
                 'SAHA', 'SAHALAR', 'SITE', 'EKIP', 'PERSONEL', 'CALISMA', 'ISLEM',
                 'ACIKLAMA'):
        # Rol kelimesiyle başlayan yazılı not: "ekip kemal, çalışma jeneratör bağlandı"
        out['intent'] = 'note'
        out['note_text'] = raw
        return out

    # 0.5) Konum linki: "<saha adı/kodu> konum" (saha adı il içerebilir → planlı
    # kesintiden ÖNCE ele alınır)
    loc_m = _location_re().search(norm)
    if loc_m:
        l_start, l_end = loc_m.span()
        rest = norm[:l_start] + ' ' + norm[l_end:]
        rest = re.sub(r'[\s,;:.\-/]+', ' ', rest).strip()
        out['intent'] = 'location'
        out['site_query'] = rest
        return out

    # 1) Yardım / durum
    if low.split('@')[0] in HELP_WORDS or low in HELP_WORDS:
        out['intent'] = 'help'
        return out
    if low.split('@')[0] in STATUS_WORDS or low in STATUS_WORDS:
        out['intent'] = 'status'
        return out

    # 2) Mains
    if any(k in low for k in MAINS_KEYWORDS) or 'mains' in norm:
        out['intent'] = 'mains'
        out['il'] = extract_city(raw, known_ils, today)
        return out

    # 3) Jeneratör / OMC (opsiyonel destek)
    if any(normalize_tr(k) in norm for k in GENERATOR_KEYWORDS):
        out['intent'] = 'generators'
        return out
    if any(normalize_tr(k) in norm for k in OMC_KEYWORDS):
        out['intent'] = 'omc'
        return out

    # 4) Tarih ve/veya il / ilçe
    tarih = extract_date(raw, today=today)
    il = extract_city(raw, known_ils, today=today, avoid=known_districts)
    ilce = extract_district(raw, known_districts, exclude=[il] if il else None)
    if tarih or il or ilce:
        out['intent'] = 'planned'
        out['tarih'] = tarih
        out['il'] = il
        out['ilce'] = ilce
    return out


# --- Analiz sonucu filtreleme ------------------------------------------------

def filter_planned_records(analyze_data: Any, il: Optional[str] = None,
                           tarih: Optional[str] = None,
                           ilce: Optional[str] = None,
                           limit: int = MAX_PLANNED_RECORDS,
                           province_by_site: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """analyze() çıktısındaki 'matched' kayıtlarını il/ilçe/tarihe göre süzer.

    Kayıttaki 'il' kesintiyi yayınlayan kurumun şehridir; sahanın gerçek ili
    `province_by_site` (saha listesi) ile verilirse asıl ölçüt odur: aynı
    mahalle adı başka ilde geçtiği için yanlış eşleşen sahalar listeye girmez.

    Dönen: {'records': [...], 'total': n, 'truncated': bool, 'province_mismatch': k}
    """
    data = analyze_data or {}
    if isinstance(data, dict) and 'data' in data and isinstance(data.get('data'), dict):
        data = data['data']
    matched = list(data.get('matched') or []) if isinstance(data, dict) else []

    want_il = (canonical_province(il) or normalize_tr(il)) if il else ''
    want_ilce = normalize_tr(ilce) if ilce else ''
    want_date = tarih or ''

    site_il: Dict[str, str] = {}
    for _k, _v in (province_by_site or {}).items():      # her yazım kabul edilir
        _key = normalize_tr(_k)
        _val = canonical_province(_v) or normalize_tr(_v)
        if _key and _val:
            site_il[_key] = _val
    mismatch = 0
    picked: List[Dict[str, Any]] = []
    for rec in matched:
        if not isinstance(rec, dict):
            continue
        if want_ilce:
            rec_ilce = normalize_tr(rec.get('ilce'))
            if not rec_ilce:
                continue
            if not (rec_ilce == want_ilce or want_ilce in rec_ilce or rec_ilce in want_ilce):
                continue
        if want_date:
            rec_date = to_iso_date(rec.get('tarih'))
            if not rec_date or rec_date != want_date:
                continue
        # Kayıttaki 'il' kesintiyi yayınlayan kurumun şehridir; sahanın gerçek ili
        # (saha listesi) ayrıca bilinir. İkisi çelişiyorsa kayıt yanlış eşleşmiştir:
        # aynı mahalle adı başka ilde de geçtiği için hiçbir ilin listesine girmez.
        rec_raw = normalize_tr(rec.get('il'))
        rec_il = canonical_province(rec_raw) or rec_raw
        saha_il = site_il.get(normalize_tr(rec.get('saha'))) if site_il else ''
        if saha_il and rec_il and saha_il != rec_il:
            # Not yalnız "bu il sorulunca kaybolan kayıt" için: yayıncı ili istenen il.
            if not want_il or rec_il == want_il or rec_il.startswith(want_il) \
                    or want_il.startswith(rec_il):
                mismatch += 1
            continue
        if want_il:
            gecerli_il = saha_il or rec_il
            if not gecerli_il:
                continue
            if want_il != gecerli_il:
                # İki taraf da TR il listesine oturuyorsa kesin eşleşme aranır
                # (AFYONKARAHISAR ↔ ISPARTA karışmaz); çözülemeyen adlarda eski
                # gevşek kural (AFYON ↔ AFYONKARAHISAR).
                if canonical_province(want_il) and canonical_province(gecerli_il):
                    continue
                if not (gecerli_il.startswith(want_il) or want_il.startswith(gecerli_il)):
                    continue
        picked.append(rec)

    picked.sort(key=lambda r: (to_iso_date(r.get('tarih')), str(r.get('baslangic') or ''),
                               normalize_tr(r.get('saha'))))
    total = len(picked)
    picked = picked[:limit]
    return {'records': picked, 'total': total, 'truncated': total > limit,
            'province_mismatch': mismatch}


# --- Mesaj biçimlendirme -----------------------------------------------------

def split_message(text: str, limit: int = SAFE_CHUNK_LEN) -> List[str]:
    """Uzun metni Telegram sınırına sığacak parçalara böler (satır sınırlarını korur)."""
    text = text or ''
    if len(text) <= limit:
        return [text] if text else []
    chunks: List[str] = []
    buf = ''
    for line in text.split('\n'):
        while len(line) > limit:                      # tek satır sınırı aşıyorsa sert böl
            if buf:
                chunks.append(buf)
                buf = ''
            chunks.append(line[:limit])
            line = line[limit:]
        if not buf:
            buf = line
        elif len(buf) + 1 + len(line) <= limit:
            buf += '\n' + line
        else:
            chunks.append(buf)
            buf = line
    if buf:
        chunks.append(buf)
    return chunks


def format_mains_message(result: Any, note_by_site: Optional[Dict[str, str]] = None,
                         now: Optional[_dt.datetime] = None) -> str:
    """Mains alarm listesini mesaja çevirir (result = extract_chrome_ows_data çıktısı)."""
    now = now or _dt.datetime.now()
    stamp = now.strftime('%d.%m.%Y %H:%M')
    res = result if isinstance(result, dict) else {}

    if not res.get('success'):
        err = res.get('error') or 'bilinmeyen hata'
        return (
            "❌ Mains alarmları alınamadı.\n"
            f"Sebep: {err}\n\n"
            "İpucu: Chrome açık olmalı ve OWS sayfası (fmBrowseByStatus) yüklü olmalı; "
            "uygulamada 🚀 Chrome'u Aç & Bağlan ile bağlanın."
        )

    items = list(res.get('items') or [])
    if not items:
        return f"✅ Mains (şebeke) alarmı görünmüyor. · {stamp}"

    notes = note_by_site or {}
    shown = items[:MAX_MAINS_ITEMS]
    alarm_kinds = sorted({str(it.get('alarmType') or '').strip()
                          for it in shown if isinstance(it, dict)})
    alarm_kinds = [a for a in alarm_kinds if a]
    lines = [f"⚡ MAINS (ŞEBEKE) ALARMI — {len(items)} saha · {stamp}"]
    # Ortak parça: tek çeşit alarm varsa satırlarda tekrarlanmaz.
    if len(alarm_kinds) == 1:
        lines.append(f"Alarm: {alarm_kinds[0]}")
    lines.append('')
    for idx, it in enumerate(shown, start=1):
        it = it if isinstance(it, dict) else {}
        name = str(it.get('name') or '').strip()
        alarm = str(it.get('alarmType') or 'Mains').strip()
        when = str(it.get('fullTime') or it.get('time') or it.get('tarih') or '').strip()
        line = f"{idx}) {name}"
        if when:
            line += f" · {when}"
        if len(alarm_kinds) != 1:
            line += f" — {alarm}"
        note = notes.get(normalize_tr(name))
        if note:
            line += f"\n    {note}"
        lines.append(line)
    if len(items) > len(shown):
        lines.append(f"... ve {len(items) - len(shown)} saha daha")
    return '\n'.join(lines)


def group_planned_records(records: Any, show_il: bool = False) -> List[Dict[str, Any]]:
    """Kayıtları ilçe → (saat, mahalle) → saha olarak gruplar.

    Amaç: ortak bilgiyi (ilçe, saat, mahalle) bir kez yazmak. Sıralama:
    il (gerekirse) → ilçe → mahalle → saat → saha.
    Dönen: [{'il', 'ilce', 'buckets': [{'saat', 'mahalle', 'sahalar': [...]}]}]
    """
    rows: List[Dict[str, str]] = []
    seen = set()
    for rec in (records or []):
        if not isinstance(rec, dict):
            continue
        row = {
            'saha': str(rec.get('saha') or '').strip(),
            'il': str(rec.get('il') or '').strip(),
            'ilce': str(rec.get('ilce') or '').strip(),
            'mahalle': str(rec.get('mahalle') or '').strip(),
            'saat': str(rec.get('baslangic') or '').strip(),
        }
        if not row['saha']:
            continue
        key = (row['saha'], row['ilce'], row['mahalle'], row['saat'])
        if key in seen:                      # aynı saha/saat birden çok kayıtta olabilir
            continue
        seen.add(key)
        rows.append(row)

    rows.sort(key=lambda r: (normalize_tr(r['il']) if show_il else '',
                             normalize_tr(r['ilce']), normalize_tr(r['mahalle']),
                             r['saat'], normalize_tr(r['saha'])))

    groups: List[Dict[str, Any]] = []
    for row in rows:
        gkey = (normalize_tr(row['il']), normalize_tr(row['ilce']))
        if not groups or groups[-1]['gkey'] != gkey:
            groups.append({'gkey': gkey, 'il': row['il'], 'ilce': row['ilce'], 'buckets': []})
        g = groups[-1]
        bkey = (row['saat'], normalize_tr(row['mahalle']))
        if not g['buckets'] or g['buckets'][-1]['bkey'] != bkey:
            g['buckets'].append({'bkey': bkey, 'saat': row['saat'], 'mahalle': row['mahalle'],
                                 'sahalar': []})
        g['buckets'][-1]['sahalar'].append(row['saha'])
    return groups


def format_planned_message(il: Optional[str], tarih: Optional[str], result: Any,
                           station_note: str = '', ilce: Optional[str] = None) -> str:
    """Planlı kesinti listesini mesaja çevirir (result = filter_planned_records çıktısı).

    Biçim: ilçe başlığı → (saat · mahalle) → saha listesi. Ortak bilgi bir kez yazılır.
    """
    res = result if isinstance(result, dict) else {}
    records = list(res.get('records') or [])
    total = int(res.get('total') or len(records))

    head_bits = []
    if ilce and il:
        head_bits.append(f"{str(ilce).upper()} / {str(il).upper()}")
    elif ilce:
        head_bits.append(str(ilce).upper())
    elif il:
        head_bits.append(str(il).upper())
    if tarih:
        head_bits.append(format_display_date(tarih))
    head = ' · '.join(head_bits) if head_bits else 'Tüm iller'

    if not records:
        msg = [
            f"📅 PLANLI KESİNTİ — {head}",
            '',
            "Bu kriterlere uyan planlı kesinti bulunamadı.",
        ]
        if station_note:
            msg.append(f"ℹ️ {station_note}")
        msg.append("(Bugünden itibaren 1 haftalık pencere taranır.)")
        return '\n'.join(msg)

    show_il = not il
    groups = group_planned_records(records, show_il=show_il)
    nedenler = sorted({str(r.get('neden') or '').strip() for r in records
                       if isinstance(r, dict) and str(r.get('neden') or '').strip()})

    if total > len(records):
        summary = f"{total} saha · ilk {len(records)} gösteriliyor"
    else:
        summary = f"{total} saha"
    lines = [
        f"📅 PLANLI KESİNTİ — {head}",
        f"{summary} · {len(groups)} ilçe",
    ]
    # Ortak parça: tek çeşit sebep varsa satırlarda tekrarlanmaz.
    if len(nedenler) == 1:
        lines.append(f"Sebep: {nedenler[0]}")
    lines.append('')

    for g in groups:
        count = sum(len(b['sahalar']) for b in g['buckets'])
        ilce_up = str(g['ilce'] or '').upper() or 'İLÇE YOK'
        title = f"▸ {str(g['il']).upper()} / {ilce_up}" if (show_il and g['il']) else f"▸ {ilce_up}"
        tek = len(g['buckets']) == 1
        if tek:
            b = g['buckets'][0]
            ek = ' · '.join(p for p in (b['saat'], str(b['mahalle'] or '').upper()) if p)
            lines.append(f"{title} ({count} saha)" + (f" · {ek}" if ek else ''))
        else:
            lines.append(f"{title} ({count} saha)")
        for b in g['buckets']:
            if not tek:
                etiket = ' · '.join(p for p in (b['saat'], str(b['mahalle'] or '').upper()) if p)
                if etiket:
                    lines.append(f"  {etiket}")
            for saha in b['sahalar']:
                lines.append(f"    • {saha}")
        lines.append('')
    if res.get('truncated'):
        lines.append(f"... ve {total - len(records)} saha daha")
    if res.get('province_mismatch'):
        lines.append(f"ℹ️ {int(res['province_mismatch'])} saha, saha listesindeki ili "
                     "farklı olduğu için listelenmedi.")
    if station_note:
        lines.append(f"ℹ️ {station_note}")
    return '\n'.join(lines).rstrip()


def format_generators_message(generators: Any, limit: int = 40) -> str:
    """Çalışan jeneratörleri mesaja çevirir (OMC raporu cache kayıtları)."""
    gens = [g for g in (generators or []) if isinstance(g, dict)]
    if not gens:
        return "✅ Şu an çalışan jeneratör görünmüyor."
    shown = gens[:limit]
    lines = [f"⚡ ÇALIŞAN JENERATÖRLER — {len(gens)} saha", '']
    for idx, g in enumerate(shown, start=1):
        saha = str(g.get('site_name') or '').strip()
        st_t = str(g.get('j_start_tarih') or '').strip()
        st_s = str(g.get('j_start_saat') or '').strip()
        dur = str(g.get('duration') or '').strip()
        pers = str(g.get('personel') or '').strip()
        line = f"{idx}) {saha}"
        if st_t or st_s:
            line += f" — start {st_t} {st_s}".rstrip()
        if dur:
            line += f" ({dur})"
        if pers:
            line += f" · {pers}"
        lines.append(line)
    if len(gens) > len(shown):
        lines.append(f"... ve {len(gens) - len(shown)} kayıt daha")
    return '\n'.join(lines)


def format_omc_recent_message(records: Any, limit: int = 15) -> str:
    """OMC raporunun en yeni kayıtlarını mesaja çevirir."""
    recs = [r for r in (records or []) if isinstance(r, dict)]
    if not recs:
        return "⚠️ OMC raporu yüklenmemiş görünüyor."
    shown = recs[:limit]
    lines = [f"📋 OMC RAPORU — son {len(shown)} kayıt (toplam {len(recs)})", '']
    for idx, r in enumerate(shown, start=1):
        saha = str(r.get('site_name') or '').strip()
        tarih = str(r.get('alarm_tarih') or r.get('bildirim_tarih') or r.get('mudahale_tarih') or '').strip()
        saat = str(r.get('alarm_saat') or r.get('bildirim_saat') or r.get('mudahale_saat') or '').strip()
        islem = str(r.get('aciklama') or '').strip()
        nob = str(r.get('omc_nobetci') or '').strip()
        when = ' '.join(p for p in (tarih, saat) if p)
        line = f"{idx}) {when} · {saha}".rstrip(' ·')
        if islem:
            line += f" — {islem}"
        if nob:
            line += f" · {nob}"
        lines.append(line)
    return '\n'.join(lines)


# --- Sesli not metnini çözümleme --------------------------------------------

_TR_FOLD_TABLE = str.maketrans('İĞÜŞÖÇığüşöçâÂîÎûÛ', 'IGUSOCigusocAAIIUU')


def _fold_len(text: Any) -> str:
    """Uzunluğu KORUYARAK büyük harfe çevirir.

    Kalıp aramasında bulunan dizin, orijinal metinde dilim almak için kullanılır;
    bu yüzden katlama 1:1 karakter eşlemeli olmak zorundadır.
    """
    return str(text or '').translate(_TR_FOLD_TABLE).upper()


def _clean_value(value: Any, role: Optional[str] = None) -> str:
    """Alan değerini temizler (baş/son noktalama, fazla boşluk, dolgu kelime).

    `role='saha'` iken baştaki tarih/saat ifadeleri de atılır: sesli notta
    "12.10.2026 manavgat oymapınar sahası" → saha 'manavgat oymapınar' olur.
    """
    v = re.sub(r'^[\s,;:.\-–—]+', '', str(value or ''))
    v = re.sub(r'[\s,;:.\-–—]+$', '', v)
    v = re.sub(r'\s+', ' ', v).strip()
    while v:
        head, _sep, tail = v.partition(' ')
        folded = _fold_len(head).strip('.,;:')
        if folded in ('DA', 'DE', 'KI', 'BU', 'SU', 'BIR', 'KAYIT', 'NOT', 'OLARAK'):
            v = tail.strip()
            continue
        if role == 'saha' and (parse_date_token(head) or folded in ('SAAT', 'TARIH', 'TARIHINDE')):
            v = tail.strip()
            continue
        break
    return v


def _trim_suffix_run(leftover: str) -> str:
    """Kalıptan sonra aynı kelimenin eki kalmışsa atar ('sahasındaki' → 'ki')."""
    if leftover and leftover[0].isalpha():
        m = re.match(r'^\D{1,8}', leftover)
        if m:
            return leftover[m.end():]
    return leftover


def _find_marker(folded: str, start: int = 0) -> Optional[tuple[int, int, str, str]]:
    """En soldaki kalıbı bulur; aynı konumda en UZUN kalıp kazanır."""
    best = None
    for role, markers in NOTE_MARKERS:
        for marker in markers:
            idx = folded.find(marker, start)
            if idx < 0:
                continue
            cand = (idx, -len(marker), role, marker)
            if best is None or cand < best:
                best = cand
    return best


# "saha: X" / "ekip: Y" / "işlem: Z" biçiminde etiketli yazım (hem sesli not
# metninde hem de yazılı notta geçebilir)
_LABEL_ANY_RE = re.compile(
    r'(?:^|[\s.,;!?])('
    r'SAHA ADI|SITE ADI|ISLEM ACIKLAMASI|EKIBIYE|EKIPE|EKIBI|PERSONELI|PERSONEL|'
    r'SAHA|SITE|ISLEM|CALISMA|ACIKLAMA|EKIP'
    r')\s*[:\-]\s*'
)


_LABEL_ROLES = {
    'SAHA': 'saha', 'SAHA ADI': 'saha', 'SITE': 'saha', 'SITE ADI': 'saha',
    'EKIP': 'ekip', 'EKIBI': 'ekip', 'EKIPE': 'ekip', 'EKIBIYE': 'ekip',
    'PERSONEL': 'ekip', 'PERSONELI': 'ekip',
    'ISLEM': 'calisma', 'ISLEM ACIKLAMASI': 'calisma', 'ACIKLAMA': 'calisma',
    'CALISMA': 'calisma',
}


def _first_word_skip_sep(text: str) -> str:
    t = re.sub(r'^[\s,;:.!?\-–—]+', '', str(text or ''))
    m = re.match(r'^([^\s]+)', _fold_len(t))
    if not m: return ''
    return m.group(1).strip('.,;:')


def _split_by_labels(text: str) -> tuple[Optional[list[tuple[str, str]]], str]:
    """'saha: X, ekip: Y' biçimini (ön ek, [(rol, değer)…]) olarak ayırır.

    Etiket yoksa (None, '') döner; o zaman normal kalıp taraması kullanılır.
    """
    folded = _fold_len(text)
    hits = list(_LABEL_ANY_RE.finditer(folded))
    if not hits:
        return None, ''
    # 'saha:' den sonra iş fiili/cihaz geliyorsa saha etiketi sayılmasın
    filtered = []
    for m in hits:
        role = _LABEL_ROLES.get(m.group(1))
        if role == 'saha':
            val = text[m.end():]
            fw = _first_word_skip_sep(val)
            if fw in _WORK_VERB_HINTS:
                continue
        filtered.append(m)
    hits = filtered
    if not hits:
        return None, ''
    parts = []
    for i, m in enumerate(hits):
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        role = _LABEL_ROLES.get(m.group(1))
        if role:
            parts.append((role, text[m.end():end]))
    return parts, text[:hits[0].start()]


def _scan_segment(segment: str, assigned: Optional[Iterable[str]] = None) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Bir parçayı (rol, değer) çiftlerine ayırır; artan metni de döndürür.

    İki kullanım biçimi desteklenir:
      • önek/etiket:  "ekip kemal", "çalışma jeneratör bağlandı" → değer SONRA
      • çekimli:      "kemal ekibi", "sahası" → değer ÖNCE
    Rol zaten doluysa (assigned) kalıp tüketilmez; metin artan olarak korunur
    (ör. "saha kontrol yapıldı" işlem parçasıdır, etiket değil).

    Dönen: (found, head_leftovers, tail_leftovers)
      found          : [(rol, değer)…]
      head_leftovers : etiketten ÖNCE kalan metin (genelde saha adı)
      tail_leftovers : tüketilen kalıplardan SONRA kalan metin (genelde işlem)
    """
    found: list[tuple[str, str]] = []
    head_left: list[str] = []
    tail_left: list[str] = []
    text = str(segment or '')
    # `assigned` bir dict (out) olabilir: o zaman DOLU (boş olmayan) alanlar
    # etiket sayılır; boş string'ler doldurulmuş sayılmaz.
    if assigned is None:
        filled = set()
    elif hasattr(assigned, 'get'):
        filled = {r for r in ('saha', 'ekip', 'calisma') if assigned.get(r)}
    else:
        filled = {str(r) for r in assigned}
    pos = 0
    search_start = 0
    while True:
        hit = _find_marker(_fold_len(text), search_start)
        if not hit:
            break
        idx, _nlen, role, marker = hit
        end = idx + len(marker)
        if marker in BARE_ROLE_MARKERS and role not in filled:
            stop = _next_value_stop(text, end)
            after = _clean_value(text[end:stop], role)
            rest_after = ''
            if after and role in ('saha', 'ekip'):
                # Saha/ekip KISA bir değerdir; iş fiilinde/cihaz adında kesilir
                after, rest_after = _split_at_work_verb(after)
            if after and not (role == 'saha' and _first_word(after) in _WORK_VERB_HINTS):
                found.append((role, after))
                filled.add(role)
                before = _clean_value(text[pos:idx], role)
                if before:
                    head_left.append(before)
                if rest_after:
                    tail_left.append(rest_after)
                pos = stop
                search_start = stop
                continue
        value = _clean_value(text[pos:idx], role)
        if not value:
            search_start = end          # kalıbı tüketmeden sonraki kalıba bak
            continue
        found.append((role, value))
        filled.add(role)
        pos = end
        search_start = end
    tail = text[pos:]
    # Kalıp bir kelimenin ORTASINDA bitmişse ('sahasındaki' → 'ki') ek fazlalığı at
    if pos > 0 and tail and tail[0].isalpha() and text[pos - 1].isalpha():
        tail = _trim_suffix_run(tail)
    tail_clean = _clean_value(tail)
    if tail_clean:
        tail_left.append(tail_clean)
    return found, head_left, tail_left


def _strip_note_prefix(text: str) -> str:
    """Baştaki 'kayıt / not / sesli not / bu' kelimelerini atar."""
    rest = (text or '').strip()
    for _ in range(4):
        m = re.match(r'^([^\s,;:]+)[\s,;:]+(.*)$', rest, flags=re.DOTALL)
        if not m:
            break
        if _fold_len(m.group(1)).strip('.,;:') not in NOTE_PREFIX_WORDS:
            break
        rest = m.group(2).strip()
    return rest


def extract_time(text: str) -> Optional[str]:
    """Metinden saat ifadesini çıkarır ('saat 14:30' ya da '14:30') → 'HH:MM'."""
    if not text:
        return None
    folded = _fold_len(text)
    for pattern in (r'\bSAAT\s*[:\-]?\s*(\d{1,2})\s*[:.]\s*(\d{2})\b',
                    r'\b(\d{1,2}):(\d{2})\b'):
        for m in re.finditer(pattern, folded):
            hh, mm = int(m.group(1)), int(m.group(2))
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return f"{hh:02d}:{mm:02d}"
    return None


def _apply_segments(text: str, out: dict[str, Any]) -> tuple[bool, list[str], list[str]]:
    """Metni virgül/nokta parçalarına bölüp her parçayı role atar."""
    matched = False
    head_parts: list[str] = []
    tail_parts: list[str] = []
    seen_marker = False
    raw_segs = [s for s in re.split(r'[,;\n]+|(?<!\d)\.\s+', text) if s.strip()]
    segments = []
    i = 0
    while i < len(raw_segs):
        seg = raw_segs[i]
        f = _fold_len(seg).strip()
        is_marker_only = False
        for role, markers in NOTE_MARKERS:
            for m in markers:
                if f == m:
                    is_marker_only = True
                    break
            if is_marker_only:
                break
        if not is_marker_only and f in BARE_ROLE_MARKERS:
            is_marker_only = True
        if is_marker_only and i + 1 < len(raw_segs):
            merged = seg + ', ' + raw_segs[i + 1]
            segments.append(merged)
            i += 2
            continue
        segments.append(seg)
        i += 1
    for segment in segments:
        had_marker = seen_marker
        found, seg_head, seg_tail = _scan_segment(segment, out)
        if found:
            seen_marker = True
            matched = True
        for role, value in found:
            value = _clean_value(value, role)
            if value and not out.get(role):
                out[role] = value
        if seg_head:
            (tail_parts if had_marker else head_parts).extend(seg_head)
        if seg_tail:
            (tail_parts if (found or had_marker) else head_parts).extend(seg_tail)
    return matched, head_parts, tail_parts



def parse_voice_note(text: str, today: Optional[_dt.date] = None) -> Dict[str, Any]:
    """Sesli not metnini alanlara ayırır.

    Desteklenen iki söyleyiş biçimi:
      • etiketli (önek): "kayıt <saha kodu/ismi>, ekip <ekip>, çalışma <işlem>"
      • çekimli:         "kayıt <saha> sahası, <ekip> ekibi, <yapılan işlem>"
    Kalıp kelimesi hiç bulunamazsa metnin tamamı SAHA kabul edilir (kullanıcı
    yalnız saha adını söylemiş olabilir); "kayıt" kelimesinden sonra gelen
    etiketsiz metin de saha sayılır.

    Dönen: {'saha', 'ekip', 'calisma', 'tarih', 'saat', 'text'}
    """
    raw = re.sub(r'\s+', ' ', str(text or '')).strip()
    out: Dict[str, Any] = {'saha': '', 'ekip': '', 'calisma': '',
                           'tarih': '', 'saat': '', 'text': raw}
    if not raw:
        return out
    body = _strip_note_prefix(raw) or raw
    out['saat'] = extract_time(body) or ''
    out['tarih'] = extract_date(body, today=today) or ''
    label_parts, label_prefix = _split_by_labels(body)
    head_parts: List[str] = []
    tail_parts: List[str] = []
    matched_any = False
    if label_parts is not None:
        for role, value in label_parts:
            value = _clean_value(value, role)
            if role and value:
                matched_any = True
                if not out[role]:
                    out[role] = value
        if label_prefix.strip():
            prefix_found, head_parts, tail_parts = _apply_segments(label_prefix, out)
            matched_any = matched_any or prefix_found
    else:
        matched_any, head_parts, tail_parts = _apply_segments(body, out)
    if not matched_any:
        out['saha'] = _clean_value(body, 'saha')
        return out
    # Etiketten önce kalan metin saha adıdır ("kayıt <saha>, ekip …")
    if head_parts and not out['saha']:
        out['saha'] = head_parts[0]
        head_parts = head_parts[1:]
    # Etiketten sonra kalan metin işlemin açıklamasıdır ("…, jeneratör bağlandı")
    if not out['calisma']:
        rest = [x for x in (head_parts + tail_parts) if x]
        if rest:
            out['calisma'] = ' '.join(rest)
    return out


def format_voice_note_message(note: Any, transcript: str = '', candidates: Any = None,
                              duration: str = '', saved_path: str = '',
                              confirm: bool = True,
                              extra_lines: Optional[Sequence[str]] = None,
                              site_name: str = '') -> str:
    """Sesli notun çözümlemesini kullanıcıya özetler (onay sorusuyla).

    `site_name` = rapora yazılacak ad (raporun kendi yazımı). Saha listesindeki
    ad farklıysa ikisi de gösterilir (kullanıcı hangisinin yazılacağını görsün).
    """
    note = note or {}
    lines = ['🎙️ SESLİ NOT ALINDI']
    meta = [x for x in (f"süre {duration}" if duration else '',
                        os.path.basename(str(saved_path)) if saved_path else '') if x]
    if meta:
        lines.append('• ' + ' · '.join(meta))
    if transcript:
        lines.append(f"📝 Metin: “{str(transcript).strip()}”")
    lines.append('')
    lines.append('🧭 Anladığım:')
    spoken = str(note.get('saha') or '').strip()
    lines.append(f"• Saha: {spoken or '—'}")
    cands = [c for c in (candidates or []) if isinstance(c, dict)]
    best_name = str((cands[0] or {}).get('name') or '') if cands else ''
    written = str(site_name or best_name).strip()
    if written and best_name and best_name != written:
        # Saha listesi adı ile raporun adı farklı → rapora YAZILACAK ad öne çıkar
        lines.append(f"   ✔ Raporda yazılacak ad: {written}")
        lines.append(f"   · saha listesi adı: {best_name} (skor {cands[0].get('score')})")
    elif written and not best_name and written != spoken:
        lines.append(f"   ✔ Raporda yazılacak ad: {written}")
    elif cands:
        lines.append(f"   ✔ Eşleşen saha: {best_name} (skor {cands[0].get('score')})")
    elif spoken:
        lines.append('   ⚠️ Saha listesinde eşleşme bulunamadı.')
    for alt in cands[1:3]:
        lines.append(f"   · alternatif: {alt.get('name')} (skor {alt.get('score')})")
    lines.append(f"• Ekip: {note.get('ekip') or '—'}")
    lines.append(f"• İşlem: {note.get('calisma') or '—'}")
    when = ' '.join(x for x in (str(note.get('tarih') or ''),
                                str(note.get('saat') or '')) if x)
    if when:
        lines.append(f"• Konuşmadan tarih/saat: {when}")
    for extra in (extra_lines or []):
        if extra:
            lines.append(str(extra))
    lines.append('')
    if confirm:
        lines.append('OMC raporuna yeni satır olarak yazmamı istiyorsan "evet", '
                     'vazgeçmek için "hayır" yaz.')
    return '\n'.join(lines)


# --- Telegram HTTP istemcisi -------------------------------------------------

def _remove_quietly(path: str) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


class TelegramError(Exception):
    """Telegram API hatası (ağ, yetki, geçersiz token…)."""


class TelegramClient:
    """Bot API için ince sarmalayıcı (yalnız `requests` kullanır)."""

    def __init__(self, token: str, http_timeout: float = 45.0, session: Any = None,
                 api_base: str = TELEGRAM_API_BASE):
        self.token = (token or '').strip()
        self.http_timeout = http_timeout
        self.session = session or requests.Session()
        self.api_base = (api_base or TELEGRAM_API_BASE).rstrip('/')   # testlerde yerel sahte sunucu

    def _url(self, method: str) -> str:
        return f"{self.api_base}/bot{self.token}/{method}"

    def call(self, method: str, **params: Any) -> Any:
        if not self.token:
            raise TelegramError('Bot token boş.')
        try:
            resp = self.session.post(self._url(method), json=params, timeout=self.http_timeout)
        except Exception as e:                       # ağ hatası
            raise TelegramError(f"Bağlantı hatası: {e}")
        try:
            payload = resp.json()
        except Exception:
            raise TelegramError(f"Geçersiz yanıt (HTTP {resp.status_code}).")
        if not payload.get('ok'):
            desc = payload.get('description') or f"HTTP {resp.status_code}"
            raise TelegramError(str(desc))
        return payload.get('result')

    def get_me(self) -> Dict[str, Any]:
        return self.call('getMe') or {}

    def get_updates(self, offset: Optional[int] = None, timeout: int = 25) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {
            'timeout': timeout,
            'allowed_updates': ['message', 'edited_message'],
        }
        if offset is not None:
            params['offset'] = offset
        old_timeout = self.http_timeout
        self.http_timeout = max(old_timeout, timeout + 15)
        try:
            return self.call('getUpdates', **params) or []
        finally:
            self.http_timeout = old_timeout

    def send_message(self, chat_id: Any, text: str) -> Dict[str, Any]:
        return self.call('sendMessage', chat_id=chat_id, text=text,
                         disable_web_page_preview=True) or {}

    def file_url(self, file_path: str) -> str:
        return f"{self.api_base}/file/bot{self.token}/{str(file_path).lstrip('/')}"

    def get_file(self, file_id: str) -> Dict[str, Any]:
        """Telegram'daki dosyanın indirilebilir yolunu verir (`getFile`)."""
        if not file_id:
            raise TelegramError('Dosya kimliği boş.')
        return self.call('getFile', file_id=file_id) or {}

    def download_file(self, file_path: str, dest_path: str,
                      max_bytes: Optional[int] = None) -> int:
        """`file_path`'i diske indirir; yazılan bayt sayısını döndürür.

        Yarım kalan indirme `.part` dosyasında kalır ve temizlenir; dosya ancak
        tamamlandığında hedef ada taşınır (yarım dosya hiç görünmez).
        """
        if not file_path:
            raise TelegramError('Dosya yolu boş.')
        dest_path = str(dest_path)
        parent = os.path.dirname(dest_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = dest_path + '.part'
        total = 0
        try:
            with self.session.get(self.file_url(file_path), stream=True,
                                  timeout=self.http_timeout) as resp:
                if resp.status_code != 200:
                    raise TelegramError(f"Dosya indirilemedi (HTTP {resp.status_code}).")
                with open(tmp_path, 'wb') as f:
                    for chunk in resp.iter_content(64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if max_bytes and total > int(max_bytes):
                            raise TelegramError('Dosya izin verilen boyuttan büyük.')
                        f.write(chunk)
        except TelegramError:
            _remove_quietly(tmp_path)
            raise
        except Exception as e:
            _remove_quietly(tmp_path)
            raise TelegramError(f"Dosya indirme hatası: {e}")
        os.replace(tmp_path, dest_path)
        return total


# --- Bot ---------------------------------------------------------------------

StatusHandler = Callable[[Dict[str, Any], str, Any], Optional[str]]
VoiceHandler = Callable[[Dict[str, Any], Any], Optional[str]]


class TelegramBot:
    """Uzun yoklamalı bot: gelen mesajı `handler(intent, text, chat_id)`'e verir.

    handler döndürdüğü metin sohbete gönderilir; None dönerse cevap yazılmaz.
    """

    def __init__(self, token: str, handler: StatusHandler,
                 allowed_chat_ids: Optional[Sequence[Any]] = None,
                 client: Optional[TelegramClient] = None,
                 poll_timeout: int = 25,
                 known_ils: Optional[Iterable[str]] = None,
                 known_districts: Optional[Iterable[str]] = None,
                 context_provider: Optional[Callable[[], Dict[str, Any]]] = None,
                 voice_handler: Optional[VoiceHandler] = None,
                 max_voice_bytes: int = 20 * 1024 * 1024,
                 logger: Optional[Callable[[str], None]] = None):
        self.client = client or TelegramClient(token)
        self.handler = handler
        self.voice_handler = voice_handler
        self.max_voice_bytes = int(max_voice_bytes or 0)
        self.allowed_chat_ids = [int(c) for c in (allowed_chat_ids or []) if str(c).strip()]
        self.poll_timeout = poll_timeout
        self.known_ils = list(known_ils or [])
        self.known_districts = list(known_districts or [])
        self.context_provider = context_provider
        self._log = logger if logger is not None else (lambda msg: print(f"[telegram] {msg}"))
        self._offset: Optional[int] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.stats: Dict[str, Any] = {
            'handled': 0, 'ignored': 0, 'errors': 0, 'voices': 0,
            'last_error': '', 'last_update': 0.0, 'started': 0.0,
            'seen_chat_ids': set(),
        }

    # -- durum ----------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def status(self) -> Dict[str, Any]:
        seen = self.stats.get('seen_chat_ids') or set()
        return {
            'running': self.running,
            'handled': int(self.stats.get('handled') or 0),
            'ignored': int(self.stats.get('ignored') or 0),
            'errors': int(self.stats.get('errors') or 0),
            'voices': int(self.stats.get('voices') or 0),
            'last_error': str(self.stats.get('last_error') or ''),
            'last_update': float(self.stats.get('last_update') or 0.0),
            'started': float(self.stats.get('started') or 0.0),
            'seen_chat_ids': sorted(seen),
            'allowed_chat_ids': list(self.allowed_chat_ids),
        }

    # -- işleme ---------------------------------------------------------------
    def handle_update(self, update: Dict[str, Any]) -> bool:
        """Tek güncellemeyi işler; cevap gönderildiyse True döner."""
        try:
            self._offset = int(update.get('update_id', 0)) + 1
        except (TypeError, ValueError):
            pass
        msg = (update.get('message') or update.get('edited_message') or {})
        text = str(msg.get('text') or '').strip()
        voice = None
        voice_kind = ''
        for kind in ('voice', 'audio', 'video_note'):      # sesli mesaj / ses dosyası
            data = msg.get(kind)
            if isinstance(data, dict) and data.get('file_id'):
                voice, voice_kind = data, kind
                break
        chat = msg.get('chat') or {}
        chat_id = chat.get('id')
        if chat_id is None or (not text and not voice):
            return False
        try:
            self.stats.setdefault('seen_chat_ids', set()).add(int(chat_id))
        except (TypeError, ValueError):
            pass
        if self.allowed_chat_ids and int(chat_id) not in self.allowed_chat_ids:
            self.stats['ignored'] = int(self.stats.get('ignored') or 0) + 1
            self._log(f"yetkisiz sohbet yok sayıldı: {chat_id}")
            return False
        try:
            if voice is not None:
                reply = self._handle_voice(voice, voice_kind, msg, chat_id)
            else:
                intent = parse_command(text, **self._parse_context())
                reply = self.handler(intent, text, chat_id)
        except Exception as e:                        # handler hatası botu öldürmesin
            self.stats['errors'] = int(self.stats.get('errors') or 0) + 1
            self.stats['last_error'] = str(e)
            self._log(f"komut hatası: {e}")
            reply = f"⚠️ Komut işlenemedi: {e}"
        if reply:
            self.send(chat_id, reply)
        self.stats['handled'] = int(self.stats.get('handled') or 0) + 1
        self.stats['last_update'] = time.time()
        return bool(reply)

    def _handle_voice(self, voice: Dict[str, Any], kind: str, msg: Dict[str, Any],
                      chat_id: Any) -> Optional[str]:
        """Sesli mesajı `voice_handler`'a devreder (yoksa kullanıcıya bilgi verir)."""
        self.stats['voices'] = int(self.stats.get('voices') or 0) + 1
        meta = {
            'kind': kind,
            'file_id': str(voice.get('file_id') or ''),
            'file_unique_id': str(voice.get('file_unique_id') or ''),
            'duration': voice.get('duration'),
            'mime_type': str(voice.get('mime_type') or ''),
            'file_size': voice.get('file_size'),
            'file_name': str(voice.get('file_name') or ''),
            'caption': str(msg.get('caption') or ''),
            'date': msg.get('date'),
        }
        if self.voice_handler is None:
            self._log('sesli mesaj geldi ama sesli not işleyicisi tanımlı değil')
            return VOICE_UNSUPPORTED_TEXT
        return self.voice_handler(meta, chat_id)

    def _parse_context(self) -> Dict[str, Any]:
        """İl/ilçe listesi: dış sağlayıcıdan (uygulama önbelleği) tazelenir."""
        ils, districts = self.known_ils, self.known_districts
        if self.context_provider is not None:
            try:
                ctx = self.context_provider() or {}
                ils = ctx.get('known_ils') or ils
                districts = ctx.get('known_districts') or districts
            except Exception as e:
                self._log(f"bağlam sağlayıcı hatası: {e}")
        return {'known_ils': ils, 'known_districts': districts}

    def send(self, chat_id: Any, text: str) -> int:
        sent = 0
        for chunk in split_message(text):
            self.client.send_message(chat_id, chunk)
            sent += 1
        return sent

    def poll_once(self, timeout: Optional[int] = None) -> int:
        """Bir yoklama turu; işlenen güncelleme sayısını döndürür (testler için)."""
        timeout = self.poll_timeout if timeout is None else timeout
        updates = self.client.get_updates(offset=self._offset, timeout=timeout)
        count = 0
        for upd in updates:
            if not isinstance(upd, dict):
                continue
            if self._stop.is_set():
                break
            try:
                if self.handle_update(upd):
                    count += 1
            except Exception as e:
                self.stats['errors'] = int(self.stats.get('errors') or 0) + 1
                self.stats['last_error'] = str(e)
                self._log(f"güncelleme hatası: {e}")
        return count

    def run_forever(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self.poll_once()
                backoff = 1.0
            except TelegramError as e:
                self.stats['last_error'] = str(e)
                self._log(f"Telegram hatası: {e} (yeniden deneme {backoff:.0f} sn)")
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 30.0)
            except Exception as e:                    # beklenmeyen hata
                self.stats['last_error'] = str(e)
                self._log(f"bot döngü hatası: {e}")
                self._stop.wait(2.0)

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.stats['started'] = time.time()
        self._thread = threading.Thread(target=self.run_forever, name='telegram-bot', daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 6.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout)
        self._thread = None
