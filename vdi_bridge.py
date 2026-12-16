# -*- coding: utf-8 -*-
"""Citrix VDI penceresi ile arka plan köprüsü.

Bu modül, Citrix Desktop Viewer penceresini **öne getirmeden** kullanır:

* Ekran: ``PrintWindow(PW_RENDERFULLCONTENT)`` ile pencere kapalı/arkada/ekran
  dışında olsa bile görüntü alınır. Simge durumuna küçültülmüş pencere okunamaz;
  bunun yerine pencere ekran dışına taşınır (``hide_window``).
* Girdi: ``PostMessage`` ile ``WM_CHAR`` / ``WM_KEYDOWN`` / fare mesajları
  gönderilir. Böylece VDI ön planda olmadan yazı yazılabilir, tıklanabilir.
* Çoklu pencere: Aynı anda birden çok Citrix penceresi olabilir (kullanıcının
  kendi VDI'si + uygulamanın kullanacağı VDI). Modül yalnızca **seçilen**
  pencereye dokunur; diğerlerine hiçbir şekilde müdahale etmez.

Güvenlik notları:
* Hedef pencere ön plandaysa girdi gönderilmez (kullanıcı kullanıyor olabilir).
  Çağıran taraf ``allow_foreground=True`` ile bunu bilerek aşabilir.
* Pencere kimliği (hwnd) oturumlar arasında değişir; bu yüzden hedef her açılışta
  doğrulanır ve bulunamazsa otomatik başka pencere seçilmez.
* Uygulama kapanırken ekran dışına taşınan pencereler geri getirilir.
"""

from __future__ import annotations

import atexit
import ctypes
import io
import json
import os
import threading
import time
from dataclasses import dataclass, asdict
from typing import Optional

import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image, ImageStat

import app_paths

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

CONFIG_FILE = os.path.join(app_paths.APP_DIR, 'vdi_config.json')

CAPTURE_FLAGS = 2                 # PW_RENDERFULLCONTENT
WM_CHAR = 0x0102
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002

VK_RETURN = 0x0D
VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12

OFFSCREEN_X = -10000
MIN_WINDOW_W = 200
MIN_WINDOW_H = 200
MIN_VISIBLE_W = 80
MIN_VISIBLE_H = 80

# Citrix Desktop Viewer üst pencere sınıfı (WindowsForms) ve başlık ipuçları.
TITLE_HINTS = ('desktop viewer', 'virtual desktop')
CLASS_HINT = 'windowsforms10.window'
CHILD_INPUT_CLASSES = ('CtxICADisp', 'ICOWndClass', 'GfxRender1')

VK_NAMES = {
    'ENTER': VK_RETURN, 'RETURN': VK_RETURN, 'TAB': VK_TAB,
    'ESC': VK_ESCAPE, 'ESCAPE': VK_ESCAPE,
    'CTRL': VK_CONTROL, 'CONTROL': VK_CONTROL,
    'SHIFT': VK_SHIFT, 'ALT': VK_MENU,
    'UP': 0x26, 'DOWN': 0x28, 'LEFT': 0x25, 'RIGHT': 0x27,
    'HOME': 0x24, 'END': 0x23, 'PAGEUP': 0x21, 'PAGEDOWN': 0x22,
    'DELETE': 0x2E, 'DEL': 0x2E, 'BACKSPACE': 0x08,
}

_lock = threading.RLock()
_last_capture = {'hwnd': 0, 'ts': 0.0, 'image': None}


class VdiError(RuntimeError):
    """VDI köprüsünde kullanıcıya gösterilebilir hata."""


# ---------------------------------------------------------------------------
# Küçük yardımcılar
# ---------------------------------------------------------------------------

def _as_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def _rect_size(rect):
    try:
        return max(0, int(rect[2]) - int(rect[0])), max(0, int(rect[3]) - int(rect[1]))
    except Exception:
        return 0, 0


def _virtual_screen():
    try:
        return (
            win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN),
            win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN),
            win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN),
            win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN),
        )
    except Exception:
        return (0, 0, win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))


def _visible_rect_area(rect):
    """Pencerenin sanal ekranda görünen kısmının alanı (piksel²)."""
    vx, vy, vw, vh = _virtual_screen()
    left = max(int(rect[0]), vx)
    top = max(int(rect[1]), vy)
    right = min(int(rect[2]), vx + vw)
    bottom = min(int(rect[3]), vy + vh)
    return max(0, right - left) * max(0, bottom - top)


def is_offscreen(rect):
    """Pencere pratikte ekranda görünmüyor mu? (birkaç piksel görünürse de evet)"""
    w, h = _rect_size(rect)
    if w <= 0 or h <= 0:
        return True
    vx, vy, vw, vh = _virtual_screen()
    left = max(int(rect[0]), vx)
    top = max(int(rect[1]), vy)
    right = min(int(rect[2]), vx + vw)
    bottom = min(int(rect[3]), vy + vh)
    visible_w = max(0, right - left)
    visible_h = max(0, bottom - top)
    return visible_w < MIN_VISIBLE_W or visible_h < MIN_VISIBLE_H


def _work_area():
    try:
        mon = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        return tuple(win32api.GetMonitorInfo(mon).get('Work') or (0, 0, 1920, 1080))
    except Exception:
        return (0, 0, win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))


def _safe_rect(rect):
    """Pencereyi görünür bir konuma yerleştirmek için güvenli dikdörtgen."""
    w, h = _rect_size(rect)
    if w < MIN_WINDOW_W or h < MIN_WINDOW_H:
        w, h = 1280, 800
    left, top, right, bottom = _work_area()
    aw, ah = max(0, right - left), max(0, bottom - top)
    x = left + max(0, (aw - w) // 2)
    y = top + max(0, (ah - h) // 2)
    return (x, y, x + w, y + h)


def _process_name(pid):
    if not pid:
        return ''
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x1000, 0, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_uint32(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value or '')
    except Exception:
        pass
    finally:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass
    return ''


def _find_input_child(hwnd):
    """Citrix ICA görüntü/klavye alt penceresini bul (girdi buraya postalanır)."""
    found = {}

    def cb(child, _):
        try:
            cls = win32gui.GetClassName(child)
        except Exception:
            return True
        if cls in CHILD_INPUT_CLASSES and cls not in found:
            found[cls] = child
        return True

    try:
        win32gui.EnumChildWindows(hwnd, cb, None)
    except Exception:
        pass
    for cls in CHILD_INPUT_CLASSES:
        if cls in found:
            return found[cls], cls
    return 0, ''


def _is_candidate_window(hwnd):
    try:
        if not win32gui.IsWindow(hwnd):
            return False
        title = (win32gui.GetWindowText(hwnd) or '').strip()
        cls = (win32gui.GetClassName(hwnd) or '').strip()
        if not title:
            return False
        low = title.lower()
        if 'desktop viewer' in low:
            return True
        return ('virtual desktop' in low and cls.lower().startswith(CLASS_HINT))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Yapılandırma
# ---------------------------------------------------------------------------

def load_config():
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def save_config(data):
    try:
        tmp = CONFIG_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)
        return True
    except Exception:
        return False


def get_target_hwnd():
    hwnd = _as_int(load_config().get('target_hwnd'), 0)
    if hwnd and _is_candidate_window(hwnd):
        return hwnd
    return 0


# ---------------------------------------------------------------------------
# Pencere listesi / durum
# ---------------------------------------------------------------------------

@dataclass
class VdiWindow:
    hwnd: int
    title: str
    cls: str
    rect: tuple
    pid: int
    process: str = ''
    child_hwnd: int = 0
    child_cls: str = ''
    foreground: bool = False
    offscreen: bool = False
    minimized: bool = False
    hidden_by_app: bool = False

    def as_dict(self):
        d = asdict(self)
        d['width'] = _rect_size(self.rect)[0]
        d['height'] = _rect_size(self.rect)[1]
        d['label'] = ('#%s · %dx%d · %s · %s' % (
            self.hwnd, d['width'], d['height'],
            (self.process or '?'),
            'gizli' if self.hidden_by_app else ('ekran dışı' if self.offscreen else 'görünür'),
        ))
        return d


def _window_info(hwnd, cfg=None):
    if not _is_candidate_window(hwnd):
        return None
    cfg = cfg if cfg is not None else load_config()
    try:
        title = win32gui.GetWindowText(hwnd)
        cls = win32gui.GetClassName(hwnd)
        rect = win32gui.GetWindowRect(hwnd)
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        child, child_cls = _find_input_child(hwnd)
        fg = win32gui.GetForegroundWindow() == hwnd
        iconic = bool(win32gui.IsIconic(hwnd))
        saved = cfg.get('saved_rects', {}) or {}
        return VdiWindow(
            hwnd=int(hwnd), title=title, cls=cls, rect=tuple(rect), pid=int(pid or 0),
            process=_process_name(pid), child_hwnd=int(child or 0), child_cls=child_cls,
            foreground=fg, offscreen=is_offscreen(rect), minimized=iconic,
            hidden_by_app=str(hwnd) in saved,
        )
    except Exception:
        return None


def list_windows():
    """Tüm Citrix Desktop Viewer pencerelerini (en fazla 20) döndür."""
    found = []

    def cb(hwnd, _):
        if _is_candidate_window(hwnd):
            found.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        pass
    cfg = load_config()
    out = []
    for hwnd in found[:20]:
        info = _window_info(hwnd, cfg)
        if info is not None:
            out.append(info)
    out.sort(key=lambda w: (w.rect[0], w.rect[1], w.hwnd))
    return out


def status():
    """Arayüz için özet durum (ekran görüntüsü ALMAZ)."""
    cfg = load_config()
    wins = list_windows()
    target_hwnd = _as_int(cfg.get('target_hwnd'), 0)
    target = next((w for w in wins if w.hwnd == target_hwnd), None)
    return {
        'success': True,
        'target_hwnd': target_hwnd,
        'target': target.as_dict() if target else None,
        'target_missing': bool(target_hwnd and target is None),
        'windows': [w.as_dict() for w in wins],
        'foreground_hwnd': int(win32gui.GetForegroundWindow() or 0),
        'config_file': CONFIG_FILE,
        'note': ('VDI penceresi simge durumuna küçültülmemeli; "Gizle" onu ekran dışına taşır.'
                 if target_hwnd else 'Önce programın kullanacağı VDI penceresini seçin.'),
    }


def set_target(hwnd):
    hwnd = _as_int(hwnd, 0)
    info = _window_info(hwnd) if hwnd else None
    if info is None:
        raise VdiError('Seçilen pencere geçerli bir Citrix VDI penceresi değil.')
    cfg = load_config()
    old = _as_int(cfg.get('target_hwnd'), 0)
    # Eski hedefi biz gizlediysek, yeni hedefe geçerken eskiyi geri getir.
    if old and old != hwnd and str(old) in (cfg.get('saved_rects') or {}):
        try:
            show_window(old, activate=False)
        except Exception:
            pass
    cfg['target_hwnd'] = hwnd
    save_config(cfg)
    return status()


# ---------------------------------------------------------------------------
# Ekran görüntüsü
# ---------------------------------------------------------------------------

def _capture_raw(hwnd):
    rect = win32gui.GetWindowRect(hwnd)
    w, h = _rect_size(rect)
    if w < MIN_WINDOW_W or h < MIN_WINDOW_H:
        raise VdiError(
            'VDI penceresi çok küçük/simge durumunda (%dx%d). Simge durumuna küçültmeyin; '
            '"Gizle" ile ekran dışına taşıyın.' % (w, h))
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    if not hwnd_dc:
        raise VdiError('VDI penceresi için DC alınamadı.')
    mfc_dc = save_dc = bitmap = None
    try:
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(bitmap)
        ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), CAPTURE_FLAGS)
        info = bitmap.GetInfo()
        bits = bitmap.GetBitmapBits(True)
        im = Image.frombuffer('RGB', (info['bmWidth'], info['bmHeight']), bits,
                              'raw', 'BGRX', 0, 1).copy()
        return im
    finally:
        try:
            if bitmap is not None:
                win32gui.DeleteObject(bitmap.GetHandle())
        except Exception:
            pass
        try:
            if save_dc is not None:
                save_dc.DeleteDC()
        except Exception:
            pass
        try:
            if mfc_dc is not None:
                mfc_dc.DeleteDC()
        except Exception:
            pass
        try:
            win32gui.ReleaseDC(hwnd, hwnd_dc)
        except Exception:
            pass


def _is_black(im):
    try:
        g = im.convert('L')
        st = ImageStat.Stat(g)
        return st.mean[0] < 1.0 and st.stddev[0] < 1.0
    except Exception:
        return False


def capture_image(hwnd=None, cache_ms=0):
    """Seçili (veya verilen) VDI penceresinin görüntüsünü döndür.

    ``cache_ms`` > 0 ise aynı pencere için son görüntü bu süre içinde tekrar
    kullanılır (önizleme döngüsünde gereksiz yakalamayı önler).
    """
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    info = _window_info(hwnd)
    if info is None:
        raise VdiError('Seçili VDI penceresi bulunamadı (kapanmış olabilir).')
    if info.minimized:
        raise VdiError('VDI penceresi simge durumunda; ekran okunamaz. "Göster" ile geri yükleyin.')
    with _lock:
        now = time.monotonic()
        if (cache_ms and _last_capture['hwnd'] == hwnd
                and _last_capture['image'] is not None
                and (now - _last_capture['ts']) * 1000.0 < cache_ms):
            return _last_capture['image'].copy()
        im = _capture_raw(hwnd)
        # Tamamen siyah kare: Citrix bazen ilk kareyi siyah döndürebilir; kısa bir
        # gecikmeyle bir kez daha dene.
        if _is_black(im):
            time.sleep(0.15)
            im2 = _capture_raw(hwnd)
            if not _is_black(im2):
                im = im2
        _last_capture.update({'hwnd': hwnd, 'ts': now, 'image': im.copy()})
        return im


def capture_jpeg(hwnd=None, max_width=1280, quality=65, cache_ms=250):
    """JPEG baytları + meta döndürür. ``max_width`` ile küçültülür."""
    try:
        max_width = int(max_width)
    except Exception:
        max_width = 1280
    max_width = max(320, min(1920, max_width))
    try:
        quality = int(quality)
    except Exception:
        quality = 65
    quality = max(30, min(90, quality))
    started = time.monotonic()
    im = capture_image(hwnd, cache_ms=cache_ms)
    full_w, full_h = im.size
    if max_width and full_w > max_width:
        new_h = max(1, int(round(full_h * max_width / float(full_w))))
        im = im.resize((max_width, new_h), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format='JPEG', quality=quality, optimize=True)
    return buf.getvalue(), {
        'width': im.size[0], 'height': im.size[1],
        'full_width': full_w, 'full_height': full_h,
        'capture_ms': int((time.monotonic() - started) * 1000),
    }


# ---------------------------------------------------------------------------
# Girdi (arka plan)
# ---------------------------------------------------------------------------

def _foreground_guard(hwnd, allow_foreground):
    if not allow_foreground and win32gui.GetForegroundWindow() == hwnd:
        raise VdiError('VDI penceresi ön planda. Kullanıcı kullanıyor olabilir; '
                       'önce pencereyi arkaya alın veya "ön planda da gönder" seçin.')


def _post_char(child, ch):
    units = ch.encode('utf-16-le')
    for i in range(0, len(units), 2):
        unit = int.from_bytes(units[i:i + 2], 'little')
        win32gui.PostMessage(child, WM_CHAR, unit, 1)


def _key_lparam(vk, down):
    try:
        scan = win32api.MapVirtualKey(vk, 0) or 0
    except Exception:
        scan = 0
    if down:
        return 1 | (scan << 16)
    return 0xC0000001 | (scan << 16)


def _post_key(child, vk, down):
    win32gui.PostMessage(child, WM_KEYDOWN if down else WM_KEYUP, vk,
                         _key_lparam(vk, down))


def send_text(text, hwnd=None, delay=0.003, enter=False, allow_foreground=False):
    """VDI'ye arka planda metin gönderir (WM_CHAR)."""
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    _foreground_guard(hwnd, allow_foreground)
    child, child_cls = _find_input_child(hwnd)
    if not child:
        raise VdiError('VDI girdi penceresi bulunamadı (Citrix oturumu hazır değil).')
    text = '' if text is None else str(text)
    with _lock:
        sent = 0
        for ch in text:
            if ch == '\n':
                _post_key(child, VK_RETURN, True)
                _post_key(child, VK_RETURN, False)
            elif ch == '\t':
                _post_key(child, VK_TAB, True)
                _post_key(child, VK_TAB, False)
            else:
                _post_char(child, ch)
            sent += 1
            if delay:
                time.sleep(float(delay))
        if enter:
            time.sleep(0.05)
            _post_key(child, VK_RETURN, True)
            _post_key(child, VK_RETURN, False)
    return {'success': True, 'sent': sent, 'hwnd': hwnd, 'child_hwnd': child,
            'child_cls': child_cls, 'enter': bool(enter)}


def clear_input(count=4000, hwnd=None, allow_foreground=False):
    """Odaktaki metin alanının sonunu temizler (DevTools konsol girdisi vb.).

    Önce ``END`` ile imleci satır sonuna alır, sonra ``count`` kez Backspace
    gönderir. Girdi zaten boşsa zararsızdır. Kısayol tuşları (Ctrl+A) Citrix
    üzerinden geçmediği için bu yöntem kullanılır.
    """
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    _foreground_guard(hwnd, allow_foreground)
    child, child_cls = _find_input_child(hwnd)
    if not child:
        raise VdiError('VDI girdi penceresi bulunamadı.')
    count = max(1, min(20000, int(count)))
    with _lock:
        _post_key(child, VK_END, True)
        _post_key(child, VK_END, False)
        time.sleep(0.02)
        for _ in range(count):
            _post_key(child, VK_BACK, True)
            _post_key(child, VK_BACK, False)
        time.sleep(0.15)
    return {'success': True, 'hwnd': hwnd, 'child_hwnd': child,
            'child_cls': child_cls, 'backspaces': count}


def send_key(key, hwnd=None, ctrl=False, shift=False, alt=False,
             allow_foreground=False):
    """Tek tuş / kısayol gönderir. ``key`` ad (``ENTER``) veya VK kodu olabilir."""
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    _foreground_guard(hwnd, allow_foreground)
    child, child_cls = _find_input_child(hwnd)
    if not child:
        raise VdiError('VDI girdi penceresi bulunamadı.')
    raw = str(key)
    vk = VK_NAMES.get(raw.upper(), _as_int(key, 0))
    if not vk and len(raw) == 1:
        ch = raw.upper()
        if 'A' <= ch <= 'Z' or '0' <= ch <= '9':
            vk = ord(ch)
    if not vk:
        raise VdiError('Bilinmeyen tuş: %r' % (key,))
    mods = []
    if ctrl:
        mods.append(VK_CONTROL)
    if shift:
        mods.append(VK_SHIFT)
    if alt:
        mods.append(VK_MENU)
    with _lock:
        for m in mods:
            _post_key(child, m, True)
            time.sleep(0.02)
        _post_key(child, vk, True)
        time.sleep(0.03)
        _post_key(child, vk, False)
        time.sleep(0.02)
        for m in reversed(mods):
            _post_key(child, m, False)
            time.sleep(0.02)
    return {'success': True, 'vk': vk, 'child_hwnd': child, 'child_cls': child_cls}


def click_image(x, y, hwnd=None, button='left', double=False,
                allow_foreground=False):
    """Ekran görüntüsü koordinatıyla (sol üst = 0,0) arka planda tıkla."""
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    _foreground_guard(hwnd, allow_foreground)
    child, child_cls = _find_input_child(hwnd)
    if not child:
        raise VdiError('VDI girdi penceresi bulunamadı.')
    try:
        wr = win32gui.GetWindowRect(hwnd)
        cr = win32gui.GetWindowRect(child)
    except Exception as exc:
        raise VdiError('Pencere koordinatları alınamadı: %s' % exc)
    sx = int(wr[0]) + int(x)
    sy = int(wr[1]) + int(y)
    cx = sx - int(cr[0])
    cy = sy - int(cr[1])
    lp = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
    down_msg, up_msg, mk = ((WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON)
                            if str(button).lower() != 'right'
                            else (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON))
    with _lock:
        for _ in range(2 if double else 1):
            win32gui.PostMessage(child, WM_MOUSEMOVE, 0, lp)
            time.sleep(0.03)
            win32gui.PostMessage(child, down_msg, mk, lp)
            time.sleep(0.04)
            win32gui.PostMessage(child, up_msg, 0, lp)
            time.sleep(0.12 if double else 0.05)
    return {'success': True, 'hwnd': hwnd, 'child_hwnd': child, 'child_cls': child_cls,
            'image_xy': [int(x), int(y)], 'client_xy': [cx, cy], 'button': button,
            'double': bool(double)}


# ---------------------------------------------------------------------------
# Gizle / göster
# ---------------------------------------------------------------------------

def _force_foreground(hwnd):
    try:
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        win32gui.SetForegroundWindow(hwnd)
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        pass
    try:
        fg = win32gui.GetForegroundWindow()
        fg_thread = win32process.GetWindowThreadProcessId(fg)[0]
        target_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
        win32process.AttachThreadInput(fg_thread, target_thread, True)
        try:
            win32gui.SetForegroundWindow(hwnd)
            win32gui.BringWindowToTop(hwnd)
        finally:
            win32process.AttachThreadInput(fg_thread, target_thread, False)
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False


def hide_window(hwnd=None):
    """Pencereyi simge durumuna küçültmeden ekran dışına taşır."""
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    info = _window_info(hwnd)
    if info is None:
        raise VdiError('Seçili VDI penceresi bulunamadı.')
    if info.minimized:
        raise VdiError('VDI penceresi simge durumunda. Önce "Göster" ile geri yükleyin.')
    with _lock:
        cfg = load_config()
        saved = cfg.setdefault('saved_rects', {})
        key = str(hwnd)
        if key not in saved:
            # Pencerenin görünür bir konumu varsa onu sakla; ekran dışındaysa
            # güvenli bir konuma geri getirmek için varsayılan dikdörtgeni sakla.
            saved[key] = list(info.rect if not is_offscreen(info.rect) else _safe_rect(info.rect))
            save_config(cfg)
        if not is_offscreen(info.rect):
            win32gui.SetWindowPos(hwnd, 0, OFFSCREEN_X, int(info.rect[1]), 0, 0,
                                  win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                                  | win32con.SWP_NOACTIVATE)
        time.sleep(0.15)
        now = _window_info(hwnd)
        return {'success': True, 'hwnd': hwnd,
                'offscreen': bool(now and now.offscreen),
                'saved_rect': saved.get(key),
                'note': 'Pencere ekran dışına taşındı (simge durumuna küçültülmedi).'}


def show_window(hwnd=None, activate=True):
    """Ekran dışına taşınan pencereyi görünür konumuna geri getirir."""
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    info = _window_info(hwnd)
    if info is None:
        raise VdiError('Seçili VDI penceresi bulunamadı.')
    with _lock:
        cfg = load_config()
        saved = cfg.get('saved_rects', {}) or {}
        rect = saved.pop(str(hwnd), None)
        save_config(cfg)
        target_rect = tuple(rect) if rect and len(rect) == 4 else _safe_rect(info.rect)
        if info.minimized:
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                time.sleep(0.2)
            except Exception:
                pass
        win32gui.SetWindowPos(hwnd, 0, int(target_rect[0]), int(target_rect[1]), 0, 0,
                              win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                              | win32con.SWP_NOACTIVATE)
        if activate:
            _force_foreground(hwnd)
        time.sleep(0.1)
        now = _window_info(hwnd)
        return {'success': True, 'hwnd': hwnd, 'rect': list(target_rect),
                'offscreen': bool(now and now.offscreen),
                'foreground': bool(now and now.foreground)}


def restore_all_hidden():
    """Uygulama kapanırken bizim ekran dışına taşıdığımız pencereleri geri getir."""
    try:
        cfg = load_config()
        saved = cfg.get('saved_rects', {}) or {}
    except Exception:
        return 0
    count = 0
    for key in list(saved.keys()):
        hwnd = _as_int(key, 0)
        if not hwnd:
            continue
        try:
            if win32gui.IsWindow(hwnd):
                show_window(hwnd, activate=False)
                count += 1
        except Exception:
            pass
    return count


# ---------------------------------------------------------------------------
# Teşhis
# ---------------------------------------------------------------------------

def selftest(hwnd=None):
    """Pencereyi öne getirmeden capture + girdi kanalı testi (girdi GÖNDERMEZ)."""
    hwnd = _as_int(hwnd, 0) or get_target_hwnd()
    if not hwnd:
        raise VdiError('Henüz bir VDI penceresi seçilmedi.')
    info = _window_info(hwnd)
    if info is None:
        raise VdiError('Seçili VDI penceresi bulunamadı.')
    started = time.monotonic()
    im = capture_image(hwnd)
    g = im.convert('L')
    st = ImageStat.Stat(g)
    extrema = g.getextrema()
    child, child_cls = _find_input_child(hwnd)
    return {
        'success': True,
        'hwnd': hwnd,
        'size': [im.size[0], im.size[1]],
        'mean': round(st.mean[0], 2),
        'stddev': round(st.stddev[0], 2),
        'extrema': list(extrema),
        'non_black': not _is_black(im),
        'child_hwnd': child,
        'child_cls': child_cls,
        'foreground': win32gui.GetForegroundWindow() == hwnd,
        'offscreen': is_offscreen(info.rect),
        'minimized': info.minimized,
        'capture_ms': int((time.monotonic() - started) * 1000),
        'note': ('Ekran okunuyor; girdi kanalı hazır.' if child and not _is_black(im)
                 else 'Ekran veya girdi kanalı hazır değil.'),
    }


# Uygulama normal kapanırken gizlediğimiz pencereleri geri getir.
atexit.register(restore_all_hidden)


if __name__ == '__main__':
    import argparse

    ap = argparse.ArgumentParser(description='Citrix VDI arka plan köprüsü')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list')
    sub.add_parser('status')
    p_sel = sub.add_parser('select')
    p_sel.add_argument('hwnd', type=int)
    p_cap = sub.add_parser('capture')
    p_cap.add_argument('path')
    p_cap.add_argument('--width', type=int, default=1280)
    p_hide = sub.add_parser('hide')
    p_hide.add_argument('--hwnd', type=int, default=0)
    p_show = sub.add_parser('show')
    p_show.add_argument('--hwnd', type=int, default=0)
    p_test = sub.add_parser('selftest')
    p_test.add_argument('--hwnd', type=int, default=0)
    p_send = sub.add_parser('send')
    p_send.add_argument('text')
    p_send.add_argument('--hwnd', type=int, default=0)
    p_send.add_argument('--enter', action='store_true')
    p_send.add_argument('--delay', type=float, default=0.003)
    p_send.add_argument('--allow-foreground', action='store_true')

    args = ap.parse_args()
    try:
        if args.cmd == 'list':
            for w in list_windows():
                print(json.dumps(w.as_dict(), ensure_ascii=False))
        elif args.cmd == 'status':
            print(json.dumps(status(), ensure_ascii=False, indent=2))
        elif args.cmd == 'select':
            print(json.dumps(set_target(args.hwnd), ensure_ascii=False, indent=2))
        elif args.cmd == 'capture':
            data, meta = capture_jpeg(max_width=args.width)
            with open(args.path, 'wb') as f:
                f.write(data)
            print(json.dumps(meta, ensure_ascii=False))
        elif args.cmd == 'hide':
            print(json.dumps(hide_window(args.hwnd), ensure_ascii=False, indent=2))
        elif args.cmd == 'show':
            print(json.dumps(show_window(args.hwnd), ensure_ascii=False, indent=2))
        elif args.cmd == 'selftest':
            print(json.dumps(selftest(args.hwnd), ensure_ascii=False, indent=2))
        elif args.cmd == 'send':
            print(json.dumps(send_text(args.text, hwnd=args.hwnd, enter=args.enter,
                                       delay=args.delay,
                                       allow_foreground=args.allow_foreground),
                             ensure_ascii=False, indent=2))
    except VdiError as exc:
        print('HATA:', exc)
        raise SystemExit(1)
