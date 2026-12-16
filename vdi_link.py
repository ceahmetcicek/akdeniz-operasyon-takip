# -*- coding: utf-8 -*-
"""VDI ekranı üzerinden veri aktarımı (grid codec).

Pano/ağ/indirme kapalı olduğu için VDI'daki sayfa, veriyi **siyah-beyaz karelerden
oluşan bir ızgaraya** çizer; bu modül yerel tarafta ``PrintWindow`` görüntüsünden
ızgarayı çözüp baytları geri okur.

Tasarım (ajan tarafındaki JS ile birebir aynı sabitler):

* 900×900 CSS px kare; 5 px macenta çerçeve, 5 px siyah boşluk.
* 220×220 modül, her modül 4×4 px. Toplam 6.050 bayt/görüntü.
* 18 bayt başlık (sihir, sürüm, bayrak, transfer no, kare no, toplam kare,
  yük uzunluğu) + 4 bayt CRC32.
* Bayrak bitleri: 1=START, 2=END, 4=ERROR, 8=GZIP.
* Bit sırası: satır satır, her bayt MSB'den LSB'ye; 1=beyaz, 0=siyah.

Çözücü, macenta çerçevenin sınır kutusunu bulur; ölçek ne olursa olsun (DPR,
pencere boyutu) modül merkezlerinden örnekler. Böylece ekran görüntüsü birebir
olsa da olmasa da çalışır.
"""

from __future__ import annotations

import gzip
import struct
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

import numpy as np
from PIL import Image

# --- Ajan ile ortak geometri ---
BOX = 900          # karenin CSS px boyutu (macenta çerçeve dahil)
BORDER = 5         # macenta çerçeve kalınlığı
GAP = 5            # çerçeve ile ızgara arası siyah boşluk
COLS = 220
ROWS = 220
MODULE = 4         # (900 - 2*(5+5)) / 220 = 4

GRID_LEFT = BORDER + GAP
GRID_TOP = BORDER + GAP
GRID_W = COLS * MODULE
GRID_H = ROWS * MODULE

MAGIC = b'VDB1'
VERSION = 1
HEADER_FMT = '<4sBBHHHH'
HEADER_SIZE = struct.calcsize(HEADER_FMT)   # 14
CRC_SIZE = 4
OVERHEAD = HEADER_SIZE + CRC_SIZE
CAPACITY = (COLS * ROWS) // 8               # 6050 bayt
MAX_PAYLOAD = CAPACITY - OVERHEAD           # 6032 bayt

FLAG_START = 1
FLAG_END = 2
FLAG_ERROR = 4
FLAG_GZIP = 8

# Macenta tespiti (browser #FF00FF çizer; ekran görüntüsünde hafif sapma olabilir)
MAGENTA_R_MIN = 180
MAGENTA_G_MAX = 90
MAGENTA_B_MIN = 180


class LinkError(RuntimeError):
    """Aktarım/çözme hatası."""


class FrameError(LinkError):
    """Tek kare çözülemedi (çerçeve yok, CRC bozuk, vb.)."""


@dataclass
class Frame:
    version: int
    flags: int
    tid: int
    idx: int
    total: int
    payload: bytes
    plen: int

    @property
    def is_start(self):
        return bool(self.flags & FLAG_START)

    @property
    def is_end(self):
        return bool(self.flags & FLAG_END)

    @property
    def is_error(self):
        return bool(self.flags & FLAG_ERROR)

    @property
    def is_gzip(self):
        return bool(self.flags & FLAG_GZIP)


# ---------------------------------------------------------------------------
# Bit paketleme
# ---------------------------------------------------------------------------

def bytes_to_bits(data: bytes, capacity: int) -> np.ndarray:
    """Baytları MSB-önce bite çevirir; kalan bitler 0."""
    bits = np.unpackbits(np.frombuffer(data, dtype=np.uint8))
    if len(bits) > capacity:
        raise LinkError('Veri ızgara kapasitesini aşıyor: %d > %d' % (len(bits), capacity))
    out = np.zeros(capacity, dtype=np.uint8)
    out[:len(bits)] = bits
    return out.reshape(ROWS, COLS)


def bits_to_bytes(bits: np.ndarray, nbytes: int) -> bytes:
    flat = np.asarray(bits, dtype=np.uint8).reshape(-1)
    if len(flat) < nbytes * 8:
        raise LinkError('Bit sayısı yetersiz.')
    return np.packbits(flat[:nbytes * 8]).tobytes()


def build_frame(payload: bytes, tid: int, idx: int, total: int,
                flags: int = 0) -> bytes:
    """Tek karenin tam baytlarını (başlık + yük + CRC) üretir."""
    if len(payload) > MAX_PAYLOAD:
        raise LinkError('Kare yükü çok büyük: %d > %d' % (len(payload), MAX_PAYLOAD))
    head = struct.pack(HEADER_FMT, MAGIC, VERSION, flags & 0xFF, tid & 0xFFFF,
                       idx & 0xFFFF, total & 0xFFFF, len(payload))
    body = head + payload
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack('<I', crc)


def parse_frame(data: bytes) -> Frame:
    """Ham kare baytlarını doğrular ve alanlara ayırır."""
    if len(data) < OVERHEAD:
        raise FrameError('Kare çok kısa (%d bayt).' % len(data))
    magic, ver, flags, tid, idx, total, plen = struct.unpack(
        HEADER_FMT, data[:HEADER_SIZE])
    if magic != MAGIC:
        raise FrameError('Sihirli imza uyuşmuyor.')
    if ver != VERSION:
        raise FrameError('Sürüm desteklenmiyor: %d' % ver)
    if plen > MAX_PAYLOAD:
        raise FrameError('Yük uzunluğu geçersiz: %d' % plen)
    if len(data) < HEADER_SIZE + plen + CRC_SIZE:
        raise FrameError('Kare eksik: %d bayt.' % len(data))
    body = data[:HEADER_SIZE + plen]
    (crc,) = struct.unpack('<I', data[HEADER_SIZE + plen:HEADER_SIZE + plen + 4])
    if (zlib.crc32(body) & 0xFFFFFFFF) != crc:
        raise FrameError('CRC uyuşmuyor.')
    if total <= 0 or idx >= total:
        raise FrameError('Kare numarası geçersiz: %d/%d' % (idx, total))
    return Frame(version=ver, flags=flags, tid=tid, idx=idx, total=total,
                 payload=data[HEADER_SIZE:HEADER_SIZE + plen], plen=plen)


def split_payload(data: bytes, tid: int, flags: int = 0,
                  passes: int = 1) -> List[bytes]:
    """Yükü karelere böler; her kare için ham baytları döndürür."""
    chunks = [data[i:i + MAX_PAYLOAD] for i in range(0, len(data), MAX_PAYLOAD)]
    if not chunks:
        chunks = [b'']
    total = len(chunks)
    frames = []
    for idx, chunk in enumerate(chunks):
        fl = flags
        if idx == 0:
            fl |= FLAG_START
        if idx == total - 1:
            fl |= FLAG_END
        frames.append(build_frame(chunk, tid, idx, total, fl))
    return frames


# ---------------------------------------------------------------------------
# Görüntüden çözme
# ---------------------------------------------------------------------------

def _magenta_mask(rgb: np.ndarray) -> np.ndarray:
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    return (r >= MAGENTA_R_MIN) & (g <= MAGENTA_G_MAX) & (b >= MAGENTA_B_MIN)


def find_box(rgb: np.ndarray) -> Optional[tuple]:
    """Macenta çerçevenin (sol, üst, sağ, alt) sınırlarını bulur.

    Sayfada başka macenta ögeler olsa bile çerçevenin kenarları tam satır/sütun
    dolduğu için satır/sütun yoğunluğuna bakmak daha güvenlidir.
    """
    mask = _magenta_mask(rgb)
    if not mask.any():
        return None
    row_counts = mask.sum(axis=1)
    col_counts = mask.sum(axis=0)
    max_row = int(row_counts.max())
    max_col = int(col_counts.max())
    if max_row < BOX // 4 or max_col < BOX // 4:
        return None
    rows = np.where(row_counts >= max_row * 0.55)[0]
    cols = np.where(col_counts >= max_col * 0.55)[0]
    if len(rows) < 2 or len(cols) < 2:
        return None
    top, bottom = int(rows.min()), int(rows.max())
    left, right = int(cols.min()), int(cols.max())
    w = right - left + 1
    h = bottom - top + 1
    if w < 200 or h < 200:
        return None
    if not (0.85 <= w / float(h) <= 1.18):
        return None
    return left, top, right, bottom


def _sample_bits(rgb: np.ndarray, box: tuple,
                 grid_left: float, grid_top: float,
                 module: float) -> np.ndarray:
    """Modül merkezlerinden parlaklık örnekler; eşikleyip bitlere çevirir."""
    left, top, right, bottom = box
    # Modül merkezleri (görüntü pikseli)
    xs = np.round(left + grid_left + (np.arange(COLS) + 0.5) * module).astype(int)
    ys = np.round(top + grid_top + (np.arange(ROWS) + 0.5) * module).astype(int)
    xs = np.clip(xs, left + 1, right - 1)
    ys = np.clip(ys, top + 1, bottom - 1)
    # Küçük modüllerde (<=4 px) 3×3 komşuluk komşu modüle taşabilir; yalnızca
    # merkez pikseli örnekle. Büyük modüllerde 3×3 ortalama gürültüyü azaltır.
    offsets = (-1, 0, 1) if module >= 4.5 else (0,)
    acc = np.zeros((ROWS, COLS), dtype=np.int32)
    for dy in offsets:
        for dx in offsets:
            yy = np.clip(ys + dy, 0, rgb.shape[0] - 1)[:, None]
            xx = np.clip(xs + dx, 0, rgb.shape[1] - 1)[None, :]
            patch = rgb[yy, xx]
            lum = (patch[:, :, 0].astype(np.int32) * 299
                   + patch[:, :, 1].astype(np.int32) * 587
                   + patch[:, :, 2].astype(np.int32) * 114) // 1000
            acc += lum
    acc //= len(offsets) * len(offsets)
    return (acc >= 120).astype(np.uint8)


def has_overlay(img: Image.Image) -> bool:
    """Görüntüde veri ızgarası (macenta çerçeve) var mı?"""
    try:
        return find_box(np.asarray(img.convert('RGB'))) is not None
    except Exception:
        return False


def decode_frame_image(img: Image.Image, scale_hint: Optional[float] = None) -> Frame:
    """Bir ekran görüntüsünden tek kareyi çözer.

    ``scale_hint`` verilirse çerçeve aranmaz; kutu (0,0,BOX*scale,BOX*scale)
    varsayılır (test/hız için).
    """
    rgb = np.asarray(img.convert('RGB'))
    box = find_box(rgb)
    if box is None:
        raise FrameError('Macenta çerçeve bulunamadı.')
    left, top, right, bottom = box
    scale = (right - left + 1) / float(BOX)
    if scale_hint is not None:
        scale = float(scale_hint)
    module = MODULE * scale
    bits = _sample_bits(rgb, box, GRID_LEFT * scale, GRID_TOP * scale, module)
    # Önce başlığı oku (14 bayt), sonra yükü
    head = bits_to_bytes(bits, HEADER_SIZE)
    magic, ver, flags, tid, idx, total, plen = struct.unpack(HEADER_FMT, head)
    if magic != MAGIC or plen > MAX_PAYLOAD:
        raise FrameError('Başlık okunamadı (çerçeve hizası bozuk olabilir).')
    total_bytes = HEADER_SIZE + plen + CRC_SIZE
    data = bits_to_bytes(bits, total_bytes)
    return parse_frame(data)


# ---------------------------------------------------------------------------
# Çok kareli aktarım toplama
# ---------------------------------------------------------------------------

@dataclass
class TransferResult:
    ok: bool
    tid: int = 0
    frames: int = 0
    bytes: int = 0
    gzip: bool = False
    json: Optional[object] = None
    text: str = ''
    error: str = ''
    elapsed_ms: int = 0
    attempts: int = 0
    duplicates: int = 0
    log: List[str] = field(default_factory=list)


def collect_transfer(capture_fn: Callable[[], Optional[Image.Image]],
                     timeout=120.0, min_repeats=2, poll=0.12,
                     should_stop: Optional[Callable[[], bool]] = None,
                     expected_tid: Optional[int] = None,
                     on_progress: Optional[Callable[[dict], None]] = None) -> TransferResult:
    """Ekranı sürekli yakalayıp kareleri toplar.

    ``capture_fn`` her çağrıda tam VDI penceresi görüntüsünü döndürmeli.
    ``min_repeats`` her karenin en az kaç kez görülmesini bekleyeceğimizi belirler;
    tek seferlik çözüm hatalarına karşı güvenlik payıdır.
    """
    started = time.monotonic()
    buckets: Dict[int, Dict[int, bytes]] = {}
    totals: Dict[int, int] = {}
    seen: Dict[int, Dict[int, int]] = {}
    flags_by_tid: Dict[int, int] = {}
    duplicates = 0
    attempts = 0
    last_err = ''
    log = []

    def finish(tid):
        frames = buckets.get(tid) or {}
        total = totals.get(tid) or 0
        if total <= 0 or len(frames) < total:
            return None
        if any(len(frames.get(i, b'')) == 0 and i not in frames for i in range(total)):
            return None
        data = b''.join(frames[i] for i in range(total))
        flags = flags_by_tid.get(tid, 0)
        result = TransferResult(ok=True, tid=tid, frames=total, bytes=len(data),
                                gzip=bool(flags & FLAG_GZIP),
                                elapsed_ms=int((time.monotonic() - started) * 1000),
                                attempts=attempts, duplicates=duplicates, log=log)
        try:
            if result.gzip:
                data = gzip.decompress(data)
                result.bytes = len(data)
            result.text = data.decode('utf-8', errors='replace')
            try:
                result.json = __import__('json').loads(result.text)
            except Exception:
                result.json = None
        except Exception as exc:
            result.ok = False
            result.error = 'Veri açılamadı: %s' % exc
        return result

    while True:
        if time.monotonic() - started > timeout:
            break
        if should_stop and should_stop():
            last_err = 'Kullanıcı iptal etti.'
            break
        attempts += 1
        try:
            img = capture_fn()
        except Exception as exc:
            last_err = 'Ekran alınamadı: %s' % exc
            time.sleep(max(0.05, poll))
            continue
        if img is None:
            time.sleep(max(0.05, poll))
            continue
        try:
            frame = decode_frame_image(img)
        except FrameError as exc:
            last_err = str(exc)
            time.sleep(max(0.05, poll))
            continue
        if expected_tid is not None and frame.tid != expected_tid:
            last_err = 'Farklı aktarım (%d) görüldü.' % frame.tid
            time.sleep(max(0.05, poll))
            continue
        tid = frame.tid
        flags_by_tid[tid] = flags_by_tid.get(tid, 0) | frame.flags
        totals[tid] = frame.total
        buckets.setdefault(tid, {})[frame.idx] = frame.payload
        s = seen.setdefault(tid, {})
        s[frame.idx] = s.get(frame.idx, 0) + 1
        if s[frame.idx] > 1:
            duplicates += 1
        if len(log) < 24:
            log.append('tid=%d kare=%d/%d yük=%d' % (tid, frame.idx + 1,
                                                   frame.total, frame.plen))
        if on_progress:
            try:
                on_progress({'tid': tid, 'idx': frame.idx, 'total': frame.total,
                             'have': len(buckets[tid]), 'plen': frame.plen,
                             'attempts': attempts})
            except Exception:
                pass
        complete = all(len(buckets[tid].get(i, b'')) > 0 or i in buckets[tid]
                       for i in range(frame.total))
        repeated = all(s.get(i, 0) >= min_repeats for i in range(frame.total))
        if complete and repeated:
            res = finish(tid)
            if res is not None:
                return res
        if complete and min_repeats <= 1:
            res = finish(tid)
            if res is not None:
                return res
        # Tamamlanmış ama tekrar beklenen aktarımda son kareyi kaçırmamak için
        # kısa bir süre daha devam et.
        time.sleep(max(0.02, poll))

    # Zaman aşımı: elimizde eksiksiz bir aktarım varsa onu döndür.
    for tid in list(buckets.keys()):
        res = finish(tid)
        if res is not None:
            res.ok = True
            res.log = log
            return res
    return TransferResult(ok=False, error=last_err or 'Aktarım zaman aşımı.',
                          attempts=attempts, duplicates=duplicates,
                          elapsed_ms=int((time.monotonic() - started) * 1000),
                          log=log)


# ---------------------------------------------------------------------------
# Test yardımcıları
# ---------------------------------------------------------------------------

def render_overlay(img: Image.Image, frame_bytes: bytes,
                   left: int, top: int, scale: float = 1.0,
                   bg=(0, 0, 0)) -> Image.Image:
    """Test için: mevcut görüntünün üzerine bir kare çizer (ajanın taklidi)."""
    out = img.convert('RGB').copy()
    box_w = int(round(BOX * scale))
    box_h = int(round(BOX * scale))
    canvas = Image.new('RGB', (box_w, box_h), bg)
    px = canvas.load()
    b = max(1, int(round(BORDER * scale)))
    # macenta çerçeve
    for y in range(box_h):
        for x in range(box_w):
            if x < b or y < b or x >= box_w - b or y >= box_h - b:
                px[x, y] = (255, 0, 255)
    # ızgara
    bits = bytes_to_bits(frame_bytes, COLS * ROWS)
    m = MODULE * scale
    gx = GRID_LEFT * scale
    gy = GRID_TOP * scale
    for r in range(ROWS):
        y0 = int(round(gy + r * m))
        y1 = int(round(gy + (r + 1) * m))
        for c in range(COLS):
            if bits[r, c]:
                x0 = int(round(gx + c * m))
                x1 = int(round(gx + (c + 1) * m))
                canvas.paste((255, 255, 255), (x0, y0, x1, y1))
    out.paste(canvas, (int(left), int(top)))
    return out
