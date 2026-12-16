# -*- coding: utf-8 -*-
"""Sesli notlar: disk deposu + indeks + saha eşleştirme (ağsız, saf fonksiyonlar).

Telegram'dan gelen sesli not bir dosya olarak saklanır:

    voice_notes/
      2026-10-09/
        143512_123456789.oga
        ...
      index.jsonl            ← her not için tek satır JSON (transkript + alanlar)

Bu modül Telegram/app bağımlılığı içermez; `test_voice_notes.py` ile
çevrimdışı doğrulanır. Saha eşleştirme, konuşma metninde geçen saha adını
(ör. "manavgat oymapınar") yüklü saha listesindeki gerçek adlarla
(`B07_V1642_MANAVGAT_OYMAPINAR_OD`) karşılaştırır; tam eşleşme şart değildir.
Ekip/işlem alanları da OMC rapor geçmişindeki değerlerle benzerlik oranına
göre eşleştirilir (`match_text_candidates` / `normalize_field`).
"""
from __future__ import annotations

import datetime as _dt
import difflib
import json
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

DEFAULT_DIRNAME = 'voice_notes'
INDEX_NAME = 'index.jsonl'

# Türkçe harf katlama (app.normalize_tr / telegram_bot.normalize_tr ile aynı kural)
_FOLD = str.maketrans('İĞÜŞÖÇığüşöç', 'IGUSOCigusoc')

# Saha adı sorgusundan atılan, saha adının parçası olmayan kelimeler
NOTE_STOPWORDS: frozenset[str] = frozenset({
    'SAHA', 'SAHASI', 'SAHASINDA', 'SAHASINA', 'SAHADA', 'SAHAYA', 'SAHALAR', 'SAHALARI',
    'SITE', 'SITESI', 'SITESINDE', 'BOLGE', 'BOLGESI', 'LOKASYON', 'YER',
    'KAYIT', 'KAYDI', 'KAYITTA', 'NOT', 'NOTU', 'SESLI', 'MESAJ', 'MESAJI',
    'EKIP', 'EKIBI', 'EKIBIM', 'PERSONEL', 'PERSONELI', 'NOBETCI', 'NOBETCISI', 'TIM', 'TIMI',
    'ISLEM', 'ISLEMI', 'CALISMA', 'CALISMASI', 'YAPILAN', 'IS', 'ISI', 'GOREV', 'GOREVI',
    'VE', 'ILE', 'ICIN', 'BIR', 'BU', 'SU', 'OLARAK', 'TAMAM', 'TAMAMDI', 'BILGI', 'BILGISI',
    'OLDU', 'YAPILDI', 'YAPILMIS', 'EDILDI', 'GIBI', 'SONRA', 'ONCE', 'SAAT', 'BUGUN',
})


def fold(text: Any) -> str:
    """Büyük harf + Türkçe harf katlama (telegram_bot.normalize_tr ile aynı)."""
    if text is None:
        return ''
    return str(text).upper().translate(_FOLD).strip()


def tokens(text: Any) -> List[str]:
    """Metni (katlanmış) sözcüklere ayırır: rakam+harf dışı karakterler ayırıcıdır."""
    return [t for t in re.split(r'[^0-9A-Z]+', fold(text)) if t]


# --- Depo yolları ------------------------------------------------------------

def notes_dir(app_dir: str = '', override: str = '') -> str:
    """Sesli not klasörü: ayarda klasör verilmişse o, yoksa `<app_dir>/voice_notes`."""
    if override:
        return os.path.abspath(override)
    return os.path.join(app_dir or os.getcwd(), DEFAULT_DIRNAME)


def index_path(store_dir: str) -> str:
    return os.path.join(store_dir, INDEX_NAME)


def _safe_chat_part(chat_id: Any) -> str:
    s = str(chat_id if chat_id is not None else '').strip()
    return s if s.lstrip('-').isdigit() else 'chat'


def day_dir(store_dir: str, when: Optional[_dt.datetime] = None) -> str:
    when = when or _dt.datetime.now()
    path = os.path.join(store_dir, when.strftime('%Y-%m-%d'))
    os.makedirs(path, exist_ok=True)
    return path


def note_path(store_dir: str, when: Optional[_dt.datetime] = None,
              chat_id: Any = '', ext: str = 'oga') -> str:
    """Çakışmayan dosya yolu üretir (aynı saniyede ikinci not → `_2` eki alır)."""
    when = when or _dt.datetime.now()
    suffix = (str(ext or 'oga').lstrip('.') or 'oga').lower()
    stem = f"{when.strftime('%H%M%S')}_{_safe_chat_part(chat_id)}"
    folder = day_dir(store_dir, when)
    path = os.path.join(folder, f"{stem}.{suffix}")
    counter = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem}_{counter}.{suffix}")
        counter += 1
    return path


def guess_ext(file_path: Any = '', mime_type: Any = '', default: str = 'oga') -> str:
    """Telegram `file_path` / mime türünden uzantı çıkarır (Telegram sesi: .oga)."""
    name = str(file_path or '').strip()
    if '.' in os.path.basename(name):
        ext = os.path.basename(name).rsplit('.', 1)[-1]
        if re.fullmatch(r'[A-Za-z0-9]{1,5}', ext):
            return ext.lower()
    mime = str(mime_type or '').lower()
    known: Dict[str, str] = {
        'audio/ogg': 'oga', 'audio/opus': 'oga', 'audio/mpeg': 'mp3', 'audio/mp4': 'm4a',
        'audio/x-m4a': 'm4a', 'audio/wav': 'wav', 'audio/x-wav': 'wav',
        'audio/webm': 'webm', 'video/mp4': 'mp4', 'audio/flac': 'flac',
    }
    return known.get(mime, default)


def save_audio(store_dir: str, data: bytes, when: Optional[_dt.datetime] = None,
               chat_id: Any = '', ext: str = 'oga') -> str:
    """Bayt dizisini saklar (testler ve küçük dosyalar için)."""
    path = note_path(store_dir, when=when, chat_id=chat_id, ext=ext)
    with open(path, 'wb') as f:
        f.write(data or b'')
    return path


def append_index(store_dir: str, record: Dict[str, Any]) -> str:
    """Not kaydını `index.jsonl` sonuna ekler (bozuk satırlar okumada atlanır)."""
    os.makedirs(store_dir, exist_ok=True)
    path = index_path(store_dir)
    payload = dict(record or {})
    payload.setdefault('ts', _dt.datetime.now().isoformat(timespec='seconds'))
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(payload, ensure_ascii=False) + '\n')
    return path


def read_index(store_dir: str, limit: Optional[int] = None,
               newest_first: bool = True) -> List[Dict[str, Any]]:
    """İndeksteki not kayıtlarını döndürür (bozuk satır atlanır)."""
    path = index_path(store_dir)
    if not os.path.isfile(path):
        return []
    out: List[Dict[str, Any]] = []
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if isinstance(item, dict):
                    out.append(item)
    except Exception:
        return []
    if newest_first:
        out = list(reversed(out))
    if limit is not None:
        out = out[:max(0, int(limit))]
    return out


# --- Saha eşleştirme ---------------------------------------------------------

def _char_ratio(a: str, b: str) -> float:
    """İki katlanmış metnin karakter benzerliği (0..1; difflib)."""
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _match_score(query_tokens: List[str], name_tokens: List[str], min_partial: int = 4) -> float:
    if not query_tokens or not name_tokens:
        return 0.0
    name_set = set(name_tokens)
    name_join = ''.join(name_tokens)
    matched = 0.0
    for q in query_tokens:
        if q in name_set:
            matched += 1.0
        elif len(q) >= min_partial and any(q in t for t in name_set):
            matched += 0.8
        elif len(q) >= min_partial and q in name_join:
            matched += 0.6
        elif len(q) == 3 and any(t.startswith(q) for t in name_set):
            matched += 0.4
        else:
            # Harf yazım hataları: "kamal" ↔ "kemal" (en az 4 harf, %65 benzerlik)
            best = max((_char_ratio(q, t) for t in name_set if len(t) >= min_partial),
                       default=0.0)
            if best >= 0.65:
                matched += best
    score = matched / len(query_tokens)
    query_join = ''.join(query_tokens)
    if len(query_join) >= 8 and query_join in name_join:
        score += 0.3
    return score


def site_query_tokens(text: Any) -> List[str]:
    """Saha sorgusundan 'saha/ekip/işlem' gibi kelimeleri çıkarır."""
    return [t for t in tokens(text) if t not in NOTE_STOPWORDS]


def match_site_candidates(query: Any, names: Iterable[str], limit: int = 5,
                          min_score: float = 0.45,
                          exclude: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Konuşmadan çıkan saha ifadesini saha listesiyle eşleştirir.

    Dönen liste: `[{'name': <saha>, 'score': <0..1.5>}, …]` (en iyi önce).
    `exclude`: bu addaki sahalar hiç değerlendirilmez (ör. aynı saha tekrarı).
    """
    query_tokens = site_query_tokens(query)
    if not query_tokens:
        return []
    skip = {fold(x) for x in (exclude or [])}
    query_join = ''.join(query_tokens)
    scored: List[Tuple[float, int, int, str, float]] = []
    for name in names or []:
        name = str(name or '').strip()
        if not name or fold(name) in skip:
            continue
        name_tokens = tokens(name)
        if not name_tokens:
            continue
        score = _match_score(query_tokens, name_tokens)
        if score < min_score:
            continue
        # Tam ad eşleşmesi her zaman en üstte
        if fold(name) == fold(query):
            score += 1.0
        scored.append((-score, len(name_tokens), len(name), name, round(score, 3)))
    scored.sort()
    return [{'name': item[3], 'score': item[4]} for item in scored[:max(1, int(limit))]]


# --- Rapor geçmişiyle benzerlik eşleştirme (ekip/işlem) ---------------------
def match_text_candidates(query: Any, values: Iterable[str], limit: int = 3,
                          min_score: float = 0.7,
                          exclude: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Saha dışı alan metnini (ekip/işlem) rapor geçmişindeki değerlerle eşleştirir.

    Whisper/klavye yazım hataları (`kamal` → `kemal`, `jeneratr baglandi` →
    `jeneratör bağlandı`) rapordaki doğru yazım bulunur benzerlik oranıyla
    döner. `match_site_candidates` farklı olarak sözcük katlaması + karakter
    benzerliği (difflib) kullanır ve çok daha yüksek eşikte çalışır:

    • sözcüklerin tümü değerde varsa → 1.0
    • karakter benzerliği (>= %65, en az 4 harf) → oranı kadar
    • değerin uzunluğu sorgudan çok farklıysa (yaklaşık 0,6–1,4 katı dışında)
      ve karakter benzerliği < %85 ise skor 0,6'ya düşürülür — yani
      "jeneratör bağlandı" ifadesi "jeneratör bağlandı, kapı kilitlendi"
      gibi belirgin şekilde daha uzun bir cümleye WRAP edilmez.

    Dönen: `[{'value': <rapardaki yazım>, 'score': <0..1>}, …]`
    """
    raw = str(query or '').strip()
    if not raw:
        return []
    q_tokens = site_query_tokens(raw) or tokens(raw)
    q_join = ''.join(q_tokens)
    if not q_join:
        return []
    skip = {fold(x) for x in (exclude or [])}
    scored: List[Tuple[float, float, int, str, float]] = []
    for value in values or []:
        value = str(value or '').strip()
        if not value or fold(value) in skip:
            continue
        v_tokens = tokens(value)
        if not v_tokens:
            continue
        v_join = ''.join(v_tokens)
        v_set = set(v_tokens)
        token_score = 0.0
        for q in q_tokens:
            if q in v_set:
                token_score += 1.0
            elif len(q) >= 4 and any(q in t or t in q for t in v_set if len(t) >= 4):
                token_score += 0.8
        token_score /= len(q_tokens)
        char_sim = _char_ratio(q_join, v_join)
        score = max(token_score, char_sim)
        len_ratio = len(v_join) / max(1, len(q_join))
        if char_sim < 0.85 and not (0.6 <= len_ratio <= 1.4):
            score = min(score, 0.6)
        if score < min_score:
            continue
        exact = 1.0 if fold(value) == fold(raw) else 0.0
        scored.append((-(score + exact), -char_sim, len(value), value, round(score, 3)))
    scored.sort()
    return [{'value': item[3], 'score': item[4]} for item in scored[:max(1, int(limit))]]


def normalize_field(query: Any, *value_lists: Iterable[str],
                    min_score: float = 0.7) -> Optional[Dict[str, Any]]:
    """Sorguyu değer listeleriyle sırayla dener; ilk eşleşmeyi döndürür.

    Öncelikli liste (ör. o sahanın rapor geçmişi) önce taranır; tutmazsa
    sonraki (ör. rapor genelindeki tüm personel/açıklama listesi) denenir.
    Hiçbiri eşleşmezse `None` → alan ham metniyle kalır.
    """
    for values in value_lists:
        cands = match_text_candidates(query, values, limit=1, min_score=min_score)
        if cands:
            return cands[0]
    return None


def format_duration(seconds: Any) -> str:
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    if total <= 0:
        return ''
    m, s = divmod(total, 60)
    return f"{m} dk {s:02d} sn" if m else f"{s} sn"
