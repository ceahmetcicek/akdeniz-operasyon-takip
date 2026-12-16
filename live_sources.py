# -*- coding: utf-8 -*-
"""Canlı kaynaklar: Chrome CDP istemcisi, OSSFace/MML yoklaması, sanal ızgara okuma, kalıcı bağlantı geçmişi."""

from datetime import datetime
from datetime import timedelta
from plyer import notification as plyer_notification
import json
import os
import re
import requests
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
from app_paths import APP_DIR
import logging_config
logger = logging_config.get_logger(__name__)


def cdp_evaluate_js(ws_url, js_code, timeout=4, await_promise=False):
    """
    Connect to Chrome DevTools Protocol WebSocket URL and evaluate JS expression.
    Uses pure standard library sockets (no external websocket package required).

    timeout: socket timeout (saniye) — kaydırmalı "tüm alarmlar" taraması uzun sürebilir.
    await_promise: async JS ifadesinin sonucunu bekle (Runtime.evaluate awaitPromise=True).
    """
    params = {"expression": js_code, "returnByValue": True}
    if await_promise:
        params["awaitPromise"] = True
    return _cdp_ws_request(ws_url, params, timeout)


def _cdp_ws_request(ws_url, params, timeout=4):
    """CDP WebSocket'ine **tek istek** yollar ve `Runtime.evaluate` değerini döner.

    `params`'ı çağıran kurar; böylece `userGesture` gibi alanlar da geçirilebilir
    (DCNMS popup yolu: kullanıcı hareketi olmadan `window.open` tarayıcı tarafından
    engellenir). Bağlantı/yanıt yoksa ya da hata olursa None döner.
    """
    s = None
    try:
        url_part = ws_url.replace("ws://", "")
        host_port, path = url_part.split("/", 1)
        host, port_str = host_port.split(":")
        port = int(port_str)

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((host, port))

        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        s.sendall(req.encode("utf-8"))
        resp = s.recv(2048)
        if b" 101 " not in resp:
            s.close()
            return None

        payload = json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": params
        }).encode("utf-8")

        frame = bytearray()
        frame.append(0x81)  # FIN + Text
        length = len(payload)
        mask_key = b"\x12\x34\x56\x78"

        if length <= 125:
            frame.append(length | 0x80)
        elif length <= 65535:
            frame.append(126 | 0x80)
            frame.extend(struct.pack("!H", length))
        else:
            frame.append(127 | 0x80)
            frame.extend(struct.pack("!Q", length))

        frame.extend(mask_key)
        _n = len(payload)
        _key = (mask_key * (_n // 4 + 1))[:_n]
        frame.extend((int.from_bytes(payload, "big") ^ int.from_bytes(_key, "big")).to_bytes(_n, "big"))

        s.sendall(frame)

        def _read_frame():
            raw = bytearray()
            while len(raw) < 2:
                chunk = s.recv(65536)
                if not chunk:
                    return None
                raw += chunk
            payload_len = raw[1] & 0x7F
            header_len = 2
            if payload_len == 126:
                while len(raw) < 4:
                    raw += s.recv(65536)
                payload_len = struct.unpack("!H", raw[2:4])[0]
                header_len = 4
            elif payload_len == 127:
                while len(raw) < 10:
                    raw += s.recv(65536)
                payload_len = struct.unpack("!Q", raw[2:10])[0]
                header_len = 10
            while len(raw) < header_len + payload_len:
                chunk = s.recv(65536)
                if not chunk:
                    break
                raw += chunk
            return bytes(raw[header_len:header_len + payload_len])

        result_val = None
        for _ in range(50):
            body = _read_frame()
            if body is None:
                break
            try:
                msg = json.loads(body.decode("utf-8", errors="ignore"))
            except Exception:
                continue
            if msg.get("id") == 1:
                result_val = msg.get("result", {}).get("result", {}).get("value")
                break
        s.close()
        return result_val
    except Exception as e:
        logger.error("CDP eval error", extra={"error": f"{type(e).__name__}: {e}", "ws": ws_url, "timeout": timeout})
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        return None


def get_chrome_exe():
    """Find Google Chrome executable path on Windows."""
    paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expanduser("~") + r"\AppData\Local\Google\Chrome\Application\chrome.exe",
    ]
    for p in paths:
        if os.path.exists(p):
            return p
    return None


# ---------------------------------------------------------------------------
# CANLI KAYNAKLAR (Chrome CDP · OSSFace · MML)
# Uygulamanın canlı işleri Chrome debug portu + OSSFace sekmeleri üzerinden
# yürür: Mains/Kapı/Tüm Alarmlar (`fmBrowseByStatus`, `fmAlarmView`), Main
# Topology ve MML Command. Sekmelerden biri açık değilse ya da oturum düşmüşse
# bu işler sessizce boş döner. Bu blok o durumu TEK yoklamada görünür kılar:
# arayüzün sağ üstündeki yeşil gösterge (`live_sources_status`) ve
# health_check.py §5 AYNI yoklamayı kullanır (tek doğruluk kaynağı).
# ---------------------------------------------------------------------------
CDP_PORTS = (9222, 9223)
OSSFACE_TAB_MARK = 'ossfacewebsite'
MML_TAB_MARKS = ('mml_command', '/omc/mml/')
MML_CONNECT_URL = ('https://192.0.2.10:31943/ossfacewebsite/index.html'
                   '#Access/Access_MML_Command')


def _cdp_json(port, path, timeout):
    """Chrome debug portunun JSON ucunu okur (port kapalı/hata → None)."""
    try:
        r = requests.get('http://127.0.0.1:%d%s' % (port, path), timeout=timeout)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception:
        return None


def live_sources_probe():
    """Canlı kaynakları yoklar: Chrome CDP portu, OSSFace sekmeleri, MML sayfası.

    Ana port 9222 (1,5 sn), diğerleri kısa yoklama (0,25 sn) — kapalı port her
    çağrıda beklemeye yol açmaz. Dönen sözlük:
      chrome    : debug portu yanıt verdi mi
      port      : yanıt veren port (9222/9223) ya da None
      browser   : 'Chrome/141.0.7390.55' gibi sürüm metni
      pages     : açık sayfa (sekme) sayısı
      ossface   : OSSFace sayfası sayısı
      mml       : MML Command sekmesi açık mı
      mmlLogin  : MML sekmesi giriş sayfasına düşmüş mü (oturum yok)
      connectUrl: MML sekmesi yokken açılacak adres
    """
    for i, port in enumerate(CDP_PORTS):
        timeout = 1.5 if i == 0 else 0.25
        ver = _cdp_json(port, '/json/version', timeout)
        if not ver:
            continue
        tabs = _cdp_json(port, '/json', timeout) or []
        pages = [t for t in tabs
                 if isinstance(t, dict) and t.get('type') == 'page']
        oss = [t for t in pages
               if OSSFACE_TAB_MARK in str(t.get('url') or '').lower()]
        mml_tab = None
        for t in oss:
            url = str(t.get('url') or '').lower()
            if any(mark in url for mark in MML_TAB_MARKS):
                mml_tab = t
                break
        return {
            'chrome': True,
            'port': port,
            'browser': str(ver.get('Browser') or 'Chrome'),
            'pages': len(pages),
            'ossface': len(oss),
            'mml': bool(mml_tab),
            'mmlLogin': bool(mml_tab and 'login' in str(mml_tab.get('url') or '').lower()),
            'connectUrl': MML_CONNECT_URL,
        }
    return {'chrome': False, 'port': None, 'browser': '', 'pages': 0, 'ossface': 0,
            'mml': False, 'mmlLogin': False, 'connectUrl': MML_CONNECT_URL}


def live_sources_connected(info):
    """Canlı işler yürüyebilir mi? (Chrome açık + MML Command sekmesi oturumlu)"""
    return bool(info.get('chrome') and info.get('mml') and not info.get('mmlLogin'))


def live_sources_summary(info):
    """Tek satırlık insan-okur özet — arayüz ipucu ve health_check §5 aynı metni basar."""
    if not info.get('chrome'):
        return 'Chrome CDP kapalı (9222/9223)'
    parts = ['CDP %s' % info.get('port')]
    ver = (info.get('browser') or '').split('/')
    if len(ver) == 2:
        parts.append('%s %s' % (ver[0], ver[1].split('.')[0]))
    parts.append('OSSFace %d sekme' % info.get('ossface', 0))
    if info.get('mmlLogin'):
        parts.append('MML sekmesi OTURUMSUZ (giriş sayfasında)')
    elif info.get('mml'):
        parts.append('MML hazır')
    else:
        parts.append('MML sekmesi yok')
    return ' · '.join(parts)


def live_sources_hint(info):
    """Bağlı değilken ne yapılacağını söyleyen kısa yönlendirme."""
    url = info.get('connectUrl') or MML_CONNECT_URL
    if not info.get('chrome'):
        # Köprü dinliyorsa önerilen yol eklenti: normal Chrome yeter (bkz. ext_bridge.py)
        bridge = ''
        try:
            import ext_bridge
            if ext_bridge.status().get('listening'):
                bridge = ('Normal Chrome\'u açın — "Akdeniz Operasyon Köprüsü" eklentisi '
                          'simgesi yeşil olmalı. Eklenti yoksa: ')
        except Exception:
            bridge = ''
        return (bridge + 'Chrome debug portu kapalı — sağ üstteki göstergeye tıklayın '
                '(Chrome\'u Aç & Bağlan); aynı işi "🚀 Chrome\'u Aç & Bağlan" '
                'düğmesi de yapar.')
    if info.get('mmlLogin'):
        return 'MML sekmesinde oturum düşmüş — Chrome\'da yeniden giriş yapın: ' + url
    return ('MML Command sekmesi açık değil — sağ üstteki göstergeye tıklayın '
            '(sekme kendiliğinden açılır) ya da Chrome\'da şu adresi açın: ' + url)


# Bağlanma denemesinde beklenecek süreler (saniye): Chrome yeni başlarken debug
# portu birkaç saniye gecikebilir; sekmeyi açtıktan sonra da yüklenmesi gerekir.
CDP_LAUNCH_WAIT = 12.0
CDP_LAUNCH_STEP = 0.4
CDP_TAB_WAIT = 8.0
CDP_TAB_STEP = 0.3


def _cdp_new_tab(port, url, timeout=3.0):
    """Chrome'da yeni sekme açar (DevTools HTTP ucu `/json/new`).

    Yeni Chrome sürümleri bu uçta **PUT**, eskileri GET bekler → ikisi de denenir.
    Başarılıysa sekme sözlüğü, aksi hâlde None döner (istisna sızdırmaz).
    """
    target = 'http://127.0.0.1:%d/json/new?%s' % (port, urllib.parse.quote(url, safe=''))
    for method in ('put', 'get'):
        try:
            r = getattr(requests, method)(target, timeout=timeout)
        except Exception:
            continue
        if r.status_code in (200, 201):
            try:
                return r.json()
            except Exception:
                return {}
    return None


# ---------------------------------------------------------------------------
# AYRI PENCERE (yeni sekme DEĞİL) — DCNMS gibi küçük yan sayfalar için
# `window.open(url, ad, 'width=…')` güvenilir DEĞİLDİ: WebView2 popup davranışı ile
# JS'teki yedek yol üst üste binip sayfa İKİ kez açılıyordu ve ölçü uygulanmıyordu.
# Chrome'a devredilen komut satırında da ölçü YOK SAYILIYOR (ölçüldü: `--window-size`
# ile 470×250 istendi → pencere 1936×1048 açıldı; `--app` modunda 945×1012). Üstelik
# uygulamanın debug profili (`User Data Debug`) ayrı olduğu için iç portalların
# oturumu orada YOKTUR. Bu yüzden pencere kullanıcının KENDİ Chrome'unda (varsayılan
# profil → oturum/çerez hazır) açılır; hedef her zaman **sayfa alanıdır** (470×250,
# sitenin kendi `window.open(width=470,height=250)` popup'ındaki içerik alanı),
# çerçeve + başlık çubuğu farkı `_app_frame` ile eklenir. Ölçü/konum pencere GÖRÜNMEDEN uygulanır (Chrome
# pencereyi önce 945×1012 ve gizli oluşturur) → kullanıcının bildirdiği “tam ekran
# açıp sonra küçülme” görüntüsü oluşmaz; konum DCNMS'in kendi bağlantısı gibi
# `left=100, top=200`den başlar.
# ---------------------------------------------------------------------------
DCNMS_WIN_WIDTH = 470
DCNMS_WIN_HEIGHT = 250
# Konum, DCNMS sayfasının KENDİ bağlantısındaki gibi (`left=100px,top=200px`) başlar.
# Aynı anda açık başka DCNMS penceresi varsa yeni pencere bu kadar kaydırılır
# (kullanıcı bildirimi: "aynı yere ikincisini açıyor").
DCNMS_WIN_LEFT = 100
DCNMS_WIN_TOP = 200
DCNMS_WIN_CASCADE = 30
DCNMS_WIN_CASCADE_MAX = 8
# `AdjustWindowRectExForDpi` yoksa (eski Windows) çerçeve hesabına eklenen başlık
# çubuğu payı. Ölçüldü: Chrome `--app` penceresinde başlık çubuğu **istemci alanının
# içine** çizilir ve 31 px yer kaplar (dış 486×258 → istemci 470×250 → sayfa 470×219).
DCNMS_CAPTION_FALLBACK = 31
# Pencere açma ATOMIKTİR: iki çağrı üst üste gelirse (ör. arayüzde hızlı iki tıklama)
# ikisi de “yeni pencere” arar ve yanlış pencereyi yakalayabilir (ölçüldü: biri
# ölçülendirilmeden 945×1012 kalıyordu, diğeri kapanmış pencereye `MoveWindow`
# çağırıp hata alıyordu).
_DCNMS_OPEN_LOCK = threading.Lock()
_DCNMS_POLL = 0.008        # sn: pencere GÖRÜNMEDEN yakalanması için yoklama aralığı


# Süreç kimliği → `chrome.exe` mi? Pencereler her yoklamada yeniden sorgulanmasın:
# yoklama döngüsünde pencere başına `OpenProcess` + modül yolu okumak yoklamayı
# ~20 ms'ye çıkarıyordu ve pencere GÖSTERİLMEDEN yakalanamıyordu (ölçüldü: 2 örnek
# boyunca 945×1012 görünür kalıyordu).
_CHROME_PID_CACHE = {}


def _is_chrome_pid(pid):
    """`pid` bir chrome.exe süreci mi (sonuç önbelleklenir)."""
    hit = _CHROME_PID_CACHE.get(pid)
    if hit is not None:
        return hit
    try:
        import win32api
        import win32process
        handle = win32api.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
        try:
            exe = win32process.GetModuleFileNameEx(handle, 0)
        finally:
            win32api.CloseHandle(handle)
        ok = bool(exe) and exe.lower().endswith('chrome.exe')
    except Exception:
        ok = False
    if len(_CHROME_PID_CACHE) > 200:      # süreçler yeniden kullanılırsa önbellek şişmesin
        _CHROME_PID_CACHE.clear()
    _CHROME_PID_CACHE[pid] = ok
    return ok


def _chrome_windows(include_hidden=False):
    """Chrome üst pencereleri: {hwnd: (pid, başlık)} — pywin32 yoksa {}.

    Yeni açılan pencerenin hangisi olduğunu bulmak için açmadan önce/sonra
    karşılaştırılır; yalnız `chrome.exe` süreçlerine ait ve başlığı olan pencereler.
    `include_hidden=True` iken HENÜZ GÖSTERİLMEYEN pencereler de listelenir: Chrome
    `--app` penceresini önce varsayılan ölçüde (ölçüldü: 945×1012) ve **gizli**
    oluşturur (ölçüldü: oluşma ~0.13 sn) → pencereyi ekranda büyük hâliyle
    göstermeden yakalamanın tek yolu budur.
    """
    try:
        import win32gui
        import win32process
    except Exception:
        return {}
    found = {}

    def _cb(hwnd, _):
        try:
            # Yalnız gerçek tarayıcı pencereleri: Chrome'un gizli yardımcı pencereleri
            # (ölçüldü: `Default IME` sınıfı) önce görünüp yanlış pencereyi
            # ölçülendirmeye çalıştırıyordu.
            if win32gui.GetClassName(hwnd) != 'Chrome_WidgetWin_1':
                return
            visible = bool(win32gui.IsWindowVisible(hwnd))
            if not include_hidden and not visible:
                return
            title = win32gui.GetWindowText(hwnd)
            # Yeni açılan pencere önce GİZLİ ve BAŞLIKSIZ doğar (ölçüldü: 133 ms,
            # başlık ~170 ms'de geliyor) → gizli pencerelerde başlık şartı aranmaz,
            # aksi hâlde Chrome pencereyi göstermiş olur ("önce büyük açılma").
            if not title and not include_hidden:
                return
            _t, pid = win32process.GetWindowThreadProcessId(hwnd)
            if _is_chrome_pid(pid):
                found[hwnd] = (pid, title)
        except Exception:
            return

    win32gui.EnumWindows(_cb, None)
    return found


def _window_sizes(hwnd):
    """(dış ölçü, istemci ölçüsü) — okunamazsa (None, None)."""
    try:
        import win32gui
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        cl, ct, cr, cb = win32gui.GetClientRect(hwnd)
        return (right - left, bottom - top), (cr - cl, cb - ct)
    except Exception:
        return None, None


def _dcnms_window_spot(width, height):
    """DCNMS penceresinin açılacağı (sol, üst) konum.

    DCNMS sayfasının KENDİ bağlantıları `window.open(..., 'left=100px,top=200px,
    width=470,height=250')` ile açıyor (kullanıcı isteği: *“direk öyle açsın”*) →
    varsayılan konum **100, 200**. Aynı anda açık başka DCNMS penceresi varsa her yeni
    pencere `DCNMS_WIN_CASCADE` kadar kaydırılır (aynı yere üst üste binmesin).
    """
    idx = 0
    try:
        for h in _chrome_windows():
            outer, _client = _window_sizes(h)
            if not outer:
                continue
            # DCNMS penceresi, DIŞ ölçüsü bu sayfa alanının dış ölçüsüne eşit olan
            # penceredir (istemci alanı değil — başlık çubuğu istemcinin içinde).
            want = _app_frame(h, width, height)
            if abs(outer[0] - want[0]) <= 2 and abs(outer[1] - want[1]) <= 2:
                idx += 1
    except Exception:
        idx = 0
    step = (idx % DCNMS_WIN_CASCADE_MAX) * DCNMS_WIN_CASCADE
    return DCNMS_WIN_LEFT + step, DCNMS_WIN_TOP + step


def _wait_new_window(before, host, timeout, interval=_DCNMS_POLL, pids=None):
    """`before` listesinde OLMAYAN yeni Chrome penceresini **hızlı** yakalar.

    Yoklama aralığı 8 ms'dir: pencere ekranda görünmeden önce ölçülendirileceği için
    ilk yakalama anı doğrudan kullanıcının gördüğü gecikmedir (kullanıcı bildirimi:
    *“tam ekran açıyor önce hemen sonra küçültüyor”*).

    `pids`: yalnız bu süreçlere ait pencereler kabul edilir — çalışan Chrome'a
    devredilen komut sırasında Chrome **kısa ömürlü gizli** bir pencere daha açar
    (ölçüldü: 16 ms'de görünüp kaybolan pencere yanlışlıkla yakalanıyor, gerçek
    pencereyi (~125 ms) ise Chrome 159 ms'de büyük hâliyle gösteriyordu). Boş/None
    ise filtre uygulanmaz (ör. Chrome hiç açık değilken yeni süreç başlar).

    Başlığı `host` ile eşleşen pencere tercih edilir. Döner: `(hwnd | None, başlık)`.
    """
    deadline = time.time() + max(0.5, float(timeout))
    while time.time() < deadline:
        time.sleep(max(0.01, float(interval)))
        now = _chrome_windows(include_hidden=True)
        fresh = [h for h in now if h not in before and (not pids or now[h][0] in pids)]
        if not fresh:
            continue
        if host:                      # başlığı eşleşen varsa onu seç
            for h in fresh:
                if host in (now[h][1] or ''):
                    return h, now[h][1]
        return fresh[0], now[fresh[0]][1]
    return None, ''


def _app_frame(hwnd, width, height):
    """Verilen **sayfa** alanı (470×250) için gereken **dış** ölçüyü hesaplar.

    DCNMS'in kendi bağlantısı `window.open(..., width=470, height=250)` — orada
    width/height **sayfa (içerik) alanıdır**. Chrome `--app` penceresinde ise başlık
    çubuğu **istemci alanının içine** çizilir (ölçüldü: dış 486×258 → istemci 470×250
    → sayfa 470×219). Bu yüzden hedef istemci alanına değil SAYFAYA konur:
    `AdjustWindowRectExForDpi` pencere stilini + gerçek DPI'yı kullanır (ölçüldü:
    470×250 sayfa → 486×289 dış, başlık 31 px istemcinin içinde).

    Döner: `(genişlik, yükseklik)` — istenen sayfa alanı için dış ölçü.
    """
    import ctypes
    from ctypes import wintypes
    import win32con
    import win32gui

    class _RECT(ctypes.Structure):
        _fields_ = [('left', wintypes.LONG), ('top', wintypes.LONG),
                    ('right', wintypes.LONG), ('bottom', wintypes.LONG)]

    rect = _RECT(0, 0, int(width), int(height))
    try:
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        user32 = ctypes.windll.user32
        user32.GetDpiForWindow.restype = wintypes.UINT
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        dpi = int(user32.GetDpiForWindow(hwnd) or 96)
        if not user32.AdjustWindowRectExForDpi(ctypes.byref(rect), style, False, ex_style, dpi):
            raise OSError('AdjustWindowRectExForDpi başarısız')
        return rect.right - rect.left, rect.bottom - rect.top
    except Exception:
        # Eski Windows (AdjustWindowRectExForDpi yok): istemci/dış farkına başlık
        # çubuğunu da ekle — ölçüldü: istemci alanının içinde 31 px başlık.
        outer, client = _window_sizes(hwnd)
        if not (outer and client):
            return int(width), int(height)
        return (int(width) + outer[0] - client[0],
                int(height) + outer[1] - client[1] + DCNMS_CAPTION_FALLBACK)


def _place_hidden(hwnd, width, height, left, top):
    """Pencereyi **GÖRÜNMEDEN** hedef ölçüye + konuma getirir (kullanıcı hiç büyük görmesin).

    Chrome `--app` penceresini **945×1012** doğurur ve ~30 ms sonra kendi gösterir; o andan
    sonra yapılan her düzeltme kullanıcıya *“önce tam ekran açıp sonra küçülen pencere”*
    olarak görünür (kullanıcı bildirimi). Çözüm iki katmanlı:
      1) `SetWindowPos` + `SWP_NOSENDCHANGING` — ölçü/konum pencere iş parçacığına
         bildirilmeden geçerli olur;
      2) pencere zaten gizliyken yapılır — bu yüzden uygulanma anı Chrome'un
         oluşturma işi bitene kadardır (ölçüldü: pencere ~110 ms'de gizli doğuyor,
         Chrome ~147 ms'de gösteriyor, ölçü ~168 ms'de oturuyor → aradaki tek kare
         Chrome'un kendi oluşturma karesidir; `DwmSetWindowAttribute(DWMWA_CLOAK)`
         ve `SetWindowRgn` Chrome pencerelerinde `E_ACCESSDENIED` döndüğü için
         ölçülerek elendi, `ShowWindowAsync(SW_HIDE)` ise Chrome'un kendi
         `ShowWindow` çağrısıyla eziliyor).
    Hedef **sayfa alanıdır** (470×250, sitenin kendi `window.open` popup'ı gibi);
    çerçeve + başlık çubuğu farkı eklenir, >2 px sapma olursa bir kez ince ayar yapılır.

    Döner: (dış ölçü, istemci ölçüsü) — pencere görünür bırakılır.
    """
    import win32con
    import win32gui
    outer, client = _window_sizes(hwnd)
    # `SWP_NOSENDCHANGING`: ölçü/konum pencere iş parçacığına bildirilmeden uygulanır
    # (bu bayrak olmadan Chrome pencereyi 945×1012 gösteriyordu). Çağrı yine de senkron
    # bekler; pencere o an zaten GİZLİ olduğu için bekleyen kare görünmez — kalan tek
    # kare Chrome'un kendi gösterim anıdır (ölçüldü; §K, HANDOFF).
    flags = (win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
             | win32con.SWP_NOREDRAW | win32con.SWP_NOSENDCHANGING)
    # Hedef dış ölçü: SAYFA alanı 470×250 (çerçeve + başlık çubuğu hesaba katılır).
    target = _app_frame(hwnd, width, height)
    try:
        # 1) Ölçü + konum (pencere henüz gizli). Çağrı Chrome'un oluşturma işi bitene kadar
        #    bekler; bu arada pencere hiç görünmez.
        win32gui.SetWindowPos(hwnd, 0, int(left), int(top), target[0], target[1], flags)
        time.sleep(0.05)
        outer, client = _window_sizes(hwnd)
        # Ölçek/çerçeve farkı oynadıysa bir kez daha ince ayar → dış ölçü hedefte kalır
        if outer and (abs(outer[0] - target[0]) > 2 or abs(outer[1] - target[1]) > 2):
            win32gui.SetWindowPos(hwnd, 0, int(left), int(top),
                                  target[0] + (target[0] - outer[0]),
                                  target[1] + (target[1] - outer[1]), flags)
            time.sleep(0.05)
            outer, client = _window_sizes(hwnd)
        # 2) Emniyet: pencereyi Chrome kendisi gösteriyor (doğru ölçüde). Göstermezse
        #    (ör. sayfa yükü beklenmedik şekilde asılı kalırsa) biz gösteririz.
        deadline = time.time() + 1.0
        while time.time() < deadline:
            if win32gui.IsWindowVisible(hwnd):
                break
            time.sleep(0.05)
        if not win32gui.IsWindowVisible(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNORMAL)
    except Exception as e:
        logger.warning('DCNMS penceresi ölçülendirilemedi',
                       extra={'error': f'{type(e).__name__}: {e}'})
        outer, client = _window_sizes(hwnd)
    return outer, client


def open_chrome_window(url, width=DCNMS_WIN_WIDTH, height=DCNMS_WIN_HEIGHT,
                       timeout=8.0, place=True):
    """Kullanıcının NORMAL Chrome'unda (varsayılan profil) ölçülü AYRI pencere açar.

    Ölçü **sayfa alanına** (470×250, sitenin kendi `window.open` popup'ındaki içerik
    alanı) uygulanır: çerçeve + başlık çubuğu farkı `_app_frame` ile hesaplanır, pencere
    **görünmeden** (`SWP_NOSENDCHANGING`) yerleştirilir ve ölçümle doğrulanır → kullanıcı
    pencereyi ilk anda doğru ölçüde görür. Çalışan Chrome'a devredilen komutta
    `--window-size`/`--window-position` yok sayıldığı için (ölçüldü: 470×250 istendi →
    1936×1048 / 945×1012) tek yol budur.

    Konum DCNMS'in kendi bağlantısındaki gibidir (`left=100, top=200`); aynı anda açık
    DCNMS penceresi varsa kaydırılır (`_dcnms_window_spot`). Varsayılan profil kullanılır
    → iç portalların oturumu/çerezi hazırdır; uygulamanın kendi debug Chrome'u
    (`User Data Debug`) ayrı bir profildir.

    Döner: `{'hwnd','pid','title','outer','client','width','height','method': 'chrome-window'}`
    — Chrome/pywin32 yoksa ya da pencere açılamazsa None (çağıran yedeğe düşer).
    """
    exe = get_chrome_exe()
    if not exe:
        return None
    try:
        import win32gui
    except Exception:
        return None
    # Açma + yerleştirme atomik: başka bir çağrı araya girip yanlış pencereyi
    # yakalayamaz (yukarıdaki `_DCNMS_OPEN_LOCK` açıklaması).
    with _DCNMS_OPEN_LOCK:
        known = _chrome_windows(include_hidden=True)
        before = set(known)
        pids = {pid for pid, _title in known.values()}   # komut devredilir → aynı süreç
        # Konum, yakalamadan ÖNCE hesaplanır: `_dcnms_window_spot` pencere listesini
        # tarar (~25 ms) ve yakalama ile yerleştirme arasına girerse pencere birkaç
        # kare boyunca büyük hâliyle görünür (ölçüldü). Açma + yerleştirme atomik
        # olduğu için (kilit) sayaç bu arada değişemez.
        left, top = _dcnms_window_spot(width, height) if place else (None, None)
        # `--app` modu: sekme çubuğu + adres/araç çubuğu YOK → 470 px genişlikte sayfaya
        # gerçekten yer kalır ve kullanıcının "sekmede açıyor" şikayeti tekrarlanmaz.
        # Pencere kullanıcının varsayılan profilinde açılır → DCNMS oturumu/çerezi hazırdır.
        try:
            subprocess.Popen([exe, '--app=' + url])
        except Exception as e:
            logger.error('Chrome penceresi açılamadı', extra={'error': f'{type(e).__name__}: {e}'})
            return None
        host = url.split('//', 1)[-1].split('/', 1)[0]
        hwnd, title = _wait_new_window(before, host, timeout, pids=pids)
        if not hwnd:
            logger.warning('Chrome penceresi bulunamadı', extra={'url': url})
            return None
        if not place:
            rect = win32gui.GetWindowRect(hwnd)
            left, top = rect[0], rect[1]
        outer, client = _place_hidden(hwnd, width, height, left, top)
    pid = None
    final = _chrome_windows(include_hidden=True).get(hwnd)
    if final:
        pid = final[0]
        if final[1]:                 # başlık sonradan gelir (gizli doğduğunda boştur)
            title = final[1]
    return {'hwnd': hwnd, 'pid': pid, 'title': title, 'outer': outer, 'client': client,
            'page': (int(width), int(height)),
            'left': int(left), 'top': int(top),
            'width': int(width), 'height': int(height), 'method': 'chrome-window'}


# ---------------------------------------------------------------------------
# CANLI KAYNAK BAĞLANTI GEÇMİŞİ + KOPMA BİLDİRİMİ
# Gösterge her yoklandığında (açılış, 30 sn'lik döngü, tıklama sonrası hızlı
# yoklama) geçişler kaydedilir: kopuk → bağlı ("bağlandı") ve bağlı → kopuk
# ("düştü"). Böylece "en son ne zaman bağlandı, kaç kez düştü" sorusu tek
# bakışta yanıtlanır ve bağlantı KOPTUĞU anda masaüstü bildirimi gider.
# Geçmiş BELLEK + DİSKTE tutulur (`live_sources_history.json`): pencere yeniden
# başlarsa sayaçlar, son bağlanma zamanı ve günlük/haftalık erişilebilirlik
# dökümü korunur. Süre sayacı, art arda iki yoklama arasındaki farkın (en fazla
# LIVE_GAP_MAX saniyesi) ÖNCEKİ duruma yazılmasıyla birikir → uygulama kapalıyken
# geçen süre "kopukluk" sayılmaz.
# ---------------------------------------------------------------------------
LIVE_DROP_NOTIFY_COOLDOWN = 300.0   # sn: kopup-gelme sık olursa bildirim spamı olmasın
LIVE_SAVE_MIN_INTERVAL = 300.0      # sn: geçmiş en fazla bu sıklıkta diske yazılır
LIVE_GAP_MAX = 600.0                # sn: iki yoklama arası bundan uzunsa süre yazılmaz
LIVE_MIN_UPTIME_SECONDS = 60.0      # sn: bu kadar süre ölçülmeden yüzde verilmez
LIVE_DAYS_KEEP = 60                 # gün: günlük dökümde saklanan gün sayısı
LIVE_EVENTS_KEEP = 20               # adet: saklanan son geçiş kaydı
LIVE_HISTORY_VERSION = 1
LIVE_HISTORY_FILE = os.path.join(APP_DIR, 'live_sources_history.json')
LIVE_HISTORY_LOCK = threading.Lock()

# ---- Canlı ızgara (Mains/Kapı) REST verisi --------------------------------- #
# Sanal ızgaralarda DOM yalnız görünen satırları tutar (ölçüm: sayfa "1/40"
# derken DOM'da 36 satır) → tek DOM geçişi listeyi eksik bırakıyordu. Sayfanın
# kendi alarm yanıtından alınan kayıtlar bu eksiği kapatır. Kova seçimi DOM'da
# görünen adlarla örtüşmeye göre yapılır: yanlış kova (ör. "temizlenmiş" kovası)
# seçilip listeye fazladan saha eklenmesin.
LIVE_GRID_MIN_HIT = 2          # adet: kova kabulü için en az örtüşme
LIVE_GRID_HIT_RATIO = 0.3      # oran: DOM adlarının en az bu kadarı örtüşmeli
LIVE_GRID_MAX_RECORDS = 800    # adet: kova başına taşınan azami kayıt (JS ile aynı)

_LIVE_GRID_DT_RE = re.compile(
    r'(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})\s+([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?')
_LIVE_GRID_TIME_RE = re.compile(r'\b([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?\b')


def live_grid_dt(raw):
    """REST kaydının zamanını arayüzün beklediği biçime çevirir (JS ile aynı).

    '2026-10-14 20:45:07' → {'tarih': '2026.10.14', 'time': '20:45:07',
    'fullTime': '2026.10.14 20:45:07', 'sortKey': '2026-10-14 20:45:07'}
    """
    s = str(raw or '').strip()
    m = _LIVE_GRID_DT_RE.search(s)
    if m:
        tarih = '%04d.%02d.%02d' % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        saat = '%02d:%02d:%02d' % (int(m.group(4)), int(m.group(5)), int(m.group(6) or 0))
        return {'tarih': tarih, 'time': saat, 'fullTime': tarih + ' ' + saat,
                'sortKey': '%04d-%02d-%02d %s' % (int(m.group(1)), int(m.group(2)),
                                                  int(m.group(3)), saat)}
    m = _LIVE_GRID_TIME_RE.search(s)
    if m:
        saat = '%02d:%02d:%02d' % (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
        return {'tarih': '', 'time': saat, 'fullTime': saat, 'sortKey': saat}
    return {'tarih': '', 'time': s, 'fullTime': s, 'sortKey': s}


def live_grid_pick(buckets, dom_names):
    """DOM'da görünen saha adlarıyla EN ÇOK örtüşen kovayı seçer.

    Dönüş: (kova_anahtarı | None, örtüşme). Örtüşme eşiğin altındaysa `None`
    döner → çağıran taraf DOM listesinde kalır (bugünkü davranış korunur).
    """
    dom = {str(n).strip() for n in (dom_names or []) if str(n).strip()}
    if not dom:
        return None, 0
    best, best_hit, best_n = None, 0, 0
    for key, recs in (buckets or {}).items():
        names = {str((r or {}).get('meName') or '').strip()
                 for r in (recs or []) if isinstance(r, dict)}
        hit = len(dom & names)
        n = len(names - {''})
        if hit > best_hit or (hit == best_hit and hit > 0 and n > best_n):
            best, best_hit, best_n = key, hit, n
    # Eşik: DOM adlarının en az %30'u (küçük listelerde 2'nin altına düşmez, DOM'un
    # kendisinden fazlası istenmez). Kova yanlış seçilirse liste yanlış olurdu.
    need = max(min(LIVE_GRID_MIN_HIT, len(dom)), int(round(LIVE_GRID_HIT_RATIO * len(dom))))
    if best is None or best_hit < need:
        return None, best_hit
    return best, best_hit


# "Generator in Service" (jeneratör devrede) alarmı: Kapı/Mains anahtar sözcüğü taşımaz;
# ayrı listede (`gen_items`) toplanıp Mains sekmesinde gösterilir.
GEN_IN_SERVICE_RE = re.compile(r'generator\s*in\s*service|jenerat[öo]r\s*(devrede|çalış|calis)', re.I)


def live_grid_gen_items(records):
    """REST kayıtlarından Generator in Service satırları (saha başına tek; aktif olan kazanır)."""
    out = {}
    for r in (records or [])[:LIVE_GRID_MAX_RECORDS]:
        if not isinstance(r, dict):
            continue
        name = str(r.get('meName') or '').strip()
        alarm = str(r.get('alarmName') or '').strip()
        if not name or not GEN_IN_SERVICE_RE.search(alarm):
            continue
        dt = live_grid_dt(r.get('latestOccurUtc') or '')
        item = {'name': name, 'alarmType': alarm, 'tarih': dt['tarih'], 'time': dt['time'],
                'fullTime': dt['fullTime'], 'sortKey': dt['sortKey'], 'status': '',
                'cleared': bool(r.get('cleared')), 'severity': r.get('severity'), 'count': r.get('count')}
        key = name.upper()
        if key not in out or (out[key]['cleared'] and not item['cleared']):
            out[key] = item
    return list(out.values())


def live_grid_items(records, keywords=None, keep_names=None):
    """REST kayıtlarını arayüzün beklediği saha listesine çevirir (canlı mod).

    Anahtar sözcük filtresi DOM yoluyla AYNI mantıktadır: satır metni ya da alarm
    adı anahtar sözcüğü içermelidir. Ek kural: ızgarada GÖRÜNEN (DOM'da okunan)
    sahalar anahtar sözcüğe bakılmadan korunur — böylece API yolu asla DOM'da
    gösterilen bir satırı düşürmez (geriye dönük davranış garantisi).
    """
    kw = [str(k).strip().lower() for k in (keywords or []) if str(k).strip()]
    keep = {str(n).strip().upper() for n in (keep_names or []) if str(n).strip()}
    out, seen = [], set()
    for r in (records or [])[:LIVE_GRID_MAX_RECORDS]:
        if not isinstance(r, dict):
            continue
        name = str(r.get('meName') or '').strip()
        if not name:
            continue
        alarm = str(r.get('alarmName') or '').strip()
        if kw and GEN_IN_SERVICE_RE.search(alarm):
            continue                       # generator satırı ayrı listeye gider (live_grid_gen_items)
        text = ' '.join([name, alarm, str(r.get('moi') or ''), str(r.get('meType') or ''),
                         str(r.get('probableCause') or ''),
                         str(r.get('eventType') or '')]).lower()
        if kw and not any(k in text for k in kw) and name.upper() not in keep:
            continue
        key = name.upper()
        if key in seen:
            continue
        seen.add(key)
        dt = live_grid_dt(r.get('latestOccurUtc') or '')
        out.append({'name': name, 'alarmType': alarm or 'Alarm', 'tarih': dt['tarih'],
                    'time': dt['time'], 'fullTime': dt['fullTime'], 'sortKey': dt['sortKey'],
                    'status': '', 'cleared': bool(r.get('cleared')),
                    'severity': r.get('severity'), 'count': r.get('count')})
    return out


def _live_grid_total(totals, key):
    """Sayfanın bildirdiği kayıt sayısı: {'0': 41, ...} ya da düz sayı."""
    if isinstance(totals, dict):
        try:
            return int(totals.get(key))
        except (TypeError, ValueError):
            return None
    try:
        return int(totals)
    except (TypeError, ValueError):
        return None


def live_grid_merge(dom_items, grid, keywords=None):
    """DOM'da okunan listeyi sayfanın REST verisiyle TAMAM LAR.

    Dönüş: (items, bilgi). API yolu kullanılamazsa DOM listesi AYNEN döner ve
    `incomplete` yalnızca sayfanın kendi gösterdiği kayıt sayısı elimizdeki
    listeyi aşıyorsa `True` olur (ölçülmüş eksiklik, tahmin değil).
    """
    # Adı olmayan DOM satırı gösterilemez (boş satır olurdu) → dışarıda bırakılır.
    dom_items = [it for it in (dom_items or [])
                 if isinstance(it, dict) and str(it.get('name') or '').strip()]
    buckets = (grid or {}).get('buckets') or {}
    totals = (grid or {}).get('totals') or None
    dom_names = {str(it.get('name') or '').strip() for it in dom_items}
    dom_names.discard('')
    info = {'buckets': {str(k): len(v or []) for k, v in (buckets or {}).items()},
            'picked': None, 'hit': 0, 'dom': len(dom_names), 'api': 0, 'extra': 0,
            'rows': None, 'stations': None, 'total': None,
            'dom_rows': int((grid or {}).get('dom_total') or 0),
            'widened': bool((grid or {}).get('widened')),
            'full': bool((grid or {}).get('full')),
            'missing': bool((grid or {}).get('missing')),
            'incomplete': False}
    picked, hit = live_grid_pick(buckets, dom_names)
    if picked is None:
        # REST verisi yok/emin değiliz → DOM listesi aynen döner. Eksiklik yalnız ızgaranın
        # kendi gösterdiği satır sayısı elimizdekinden fazlaysa bildirilir (ölçüm, tahmin değil).
        info['hit'] = hit
        info['total'] = info['dom_rows'] or None
        info['incomplete'] = info['dom_rows'] > len(dom_items) > 0
        return dom_items, info
    api_items = live_grid_items(buckets.get(picked), keywords, dom_names)
    api_names = {it['name'] for it in api_items}
    extras = [it for it in dom_items if str(it.get('name') or '').strip() not in api_names]
    merged = api_items + extras            # API düzeni korunur; ızgarada görünenler her zaman kalır
    # Canlı liste SAHA başına tek satırdır; bu yüzden karşılaştırma kayıt sayısıyla değil
    # BENZERSİZ SAHA sayısıyla yapılır (aynı sahada iki mains alarmı tek satır olur).
    stations = len({str(r.get('meName') or '').strip()
                    for r in (buckets.get(picked) or []) if isinstance(r, dict)} - {''})
    info.update({'picked': picked, 'hit': hit, 'api': len(api_items), 'extra': len(extras),
                 'rows': _live_grid_total(totals, picked), 'stations': stations})
    info['total'] = stations or None
    info['incomplete'] = bool(stations) and len(merged) < stations
    return merged, info


def _live_stamp(now=None):
    """İnsan-okur zaman damgası (yerel saat, saniye duyarlığında)."""
    return (now or datetime.now()).strftime('%Y-%m-%d %H:%M:%S')


def _live_clock(stamp):
    """'2026-10-13 22:14:03' → '22:14:03' (yoksa '')."""
    parts = str(stamp or '').split(' ')
    return parts[1] if len(parts) > 1 else ''


def _live_day(stamp):
    """'2026-10-13 22:14:03' → '2026-10-13' (günlük dökümün anahtarı)."""
    return str(stamp or '').split(' ')[0]


def _live_dur(seconds):
    """Saniyeyi okunur süreye çevirir: 7260 → '2 sa 1 dk'."""
    try:
        total = int(round(float(seconds or 0)))
    except Exception:
        total = 0
    if total < 60:
        return '%d sn' % total
    if total < 3600:
        return '%d dk' % (total // 60)
    return '%d sa %d dk' % (total // 3600, (total % 3600) // 60)


def _live_pct(value):
    """Yüzdeyi Türkçe biçimde yazar: 99.23 → '%99,2' (veri yoksa '—')."""
    if value is None:
        return '—'
    return ('%%%0.1f' % float(value)).replace('.', ',')


def _live_history_blank():
    return {'since': _live_stamp(), 'checks': 0, 'connects': 0, 'drops': 0,
            'suppressed': 0, 'last_connected': None, 'last_lost': None,
            'state': None, 'last_summary': '', 'last_notify': 0.0,
            'last_notify_at': None, 'last_save': 0.0,
            'check_ts': None, 'days': {}, 'events': []}


LIVE_HISTORY = _live_history_blank()
_DAY_KEYS = ('up', 'down', 'checks', 'connects', 'drops')


def live_history_reset():
    """Geçmişi BELLEKTE sıfırlar (diske yazılmış kayıt SİLİNMEZ).

    Testlerin ve "izlemeyi baştan başlat" durumunun kullandığı yol; kullanıcının
    diskteki geçmişini kazara silmemek için dosyaya dokunmaz (dosyayı silmek
    için `live_history_forget()`).
    """
    with LIVE_HISTORY_LOCK:
        LIVE_HISTORY.clear()
        LIVE_HISTORY.update(_live_history_blank())


def live_history_forget(path=None):
    """Diskteki geçmiş dosyasını siler (açık istek olmadan çağrılmaz)."""
    path = path or LIVE_HISTORY_FILE
    live_history_reset()
    if not path:
        return False
    try:
        if os.path.exists(path):
            os.remove(path)
        return True
    except Exception as e:
        logger.error('canlı kaynak geçmişi silinemedi', extra={'error': str(e)})
        return False


def _live_day_rec(value):
    """Günlük döküm satırını (bozuk veriye dayanıklı) sayılara çevirir."""
    out = {}
    for k in _DAY_KEYS:
        try:
            v = float((value or {}).get(k) or 0.0)
        except Exception:
            v = 0.0
        out[k] = max(0.0, v)
    return out


def _live_snapshot():
    """JSON'a yazılabilir kopya (kilit ALINMADAN çağrılır: çağıran kilit tutar)."""
    h = LIVE_HISTORY
    days = {}
    for k in sorted((h.get('days') or {}).keys())[-LIVE_DAYS_KEEP:]:
        days[k] = _live_day_rec(h['days'].get(k))
    return {'version': LIVE_HISTORY_VERSION, 'saved': _live_stamp(),
            'since': h.get('since') or '', 'state': h.get('state'),
            'checks': int(h.get('checks') or 0), 'connects': int(h.get('connects') or 0),
            'drops': int(h.get('drops') or 0), 'suppressed': int(h.get('suppressed') or 0),
            'last_connected': h.get('last_connected'), 'last_lost': h.get('last_lost'),
            'last_notify': float(h.get('last_notify') or 0.0),
            'last_notify_at': h.get('last_notify_at'),
            'last_summary': h.get('last_summary') or '',
            'days': days,
            'events': list(h.get('events') or [])[-LIVE_EVENTS_KEEP:]}


def _live_disk_has_data(path):
    """Diskteki geçmişte anlamlı kayıt var mı? (boş bellek bu dosyayı EZMESİN)"""
    try:
        if not path or not os.path.exists(path):
            return False
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get('version') != LIVE_HISTORY_VERSION:
            return False
        return bool(data.get('days')) or bool(data.get('last_connected'))
    except Exception:
        return False


def live_history_save(force=False):
    """Geçmişi diske yazar (atomik: tmp + `os.replace`).

    Her yoklamada diske yazmamak için `LIVE_SAVE_MIN_INTERVAL` sınırı vardır;
    geçiş (bağlandı/koptu) anında dosyanın güncel olması için çağıran taraf
    `force=True` kullanır. Hata durumunda istisna sızdırmaz, `False` döner.

    **Ezme koruması:** bu süreçte hiç yoklama görülmediyse (bellek boş: 0 yoklama,
    0 gün, "henüz bağlanmadı") ve diskte anlamlı bir geçmiş varsa yazma **iptal
    edilir**. Böylece başka bir süreç (ör. ikinci bir pencere ya da geçmişi
    yükleyememiş bir araç) kullanıcının birikmiş geçmişini boş veriyle silemez.
    """
    path = LIVE_HISTORY_FILE
    if not path:
        return False
    now = time.time()
    with LIVE_HISTORY_LOCK:
        if not force and (now - float(LIVE_HISTORY.get('last_save') or 0.0)
                          ) < LIVE_SAVE_MIN_INTERVAL:
            return False
        empty_memory = (not LIVE_HISTORY.get('days')
                        and not LIVE_HISTORY.get('last_connected')
                        and not int(LIVE_HISTORY.get('checks') or 0))
        LIVE_HISTORY['last_save'] = now
        payload = _live_snapshot()
    if empty_memory and _live_disk_has_data(path):
        logger.warning('canlı kaynak geçmişi yazılmadı: diskteki kayıt bellekteki '
                       'boş durumdan daha zengin (silinmesin)',
                       extra={'file': os.path.basename(path)})
        return False
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except Exception as e:
        logger.error('canlı kaynak geçmişi yazılamadı', extra={'error': str(e)})
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


def live_history_load(path=None):
    """Diskteki geçmişi belleğe yükler (yok/bozuk → sessizce `False`).

    İki kural sayesinde yeniden başlatma **sahte olay üretmez**:
      - `check_ts` sıfırlanır → uygulama kapalıyken geçen süre kopukluk yazılmaz.
      - `state` **None'a** çekilir (son durum yalnız `prev_state` olarak saklanır) →
        yeniden başlatmadan sonraki ilk yoklama geçiş saymaz. Böylece *“Chrome'u
        ben kapattım / makine kapalıydı”* durumu başlangıçta **sahte düşme + masaüstü
        bildirimi** üretmez; yalnız **pencere açıkken gözlenen** kopmalar sayılır.
    """
    path = path or LIVE_HISTORY_FILE
    if not path or not os.path.exists(path):
        return False
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError('geçmiş dosyası sözlük değil')
        if int(data.get('version') or 0) != LIVE_HISTORY_VERSION:
            logger.warning('canlı kaynak geçmişi sürümü tanınmadı',
                           extra={'yol': os.path.basename(path)})
            return False
        with LIVE_HISTORY_LOCK:
            h = LIVE_HISTORY
            h.clear()
            h.update(_live_history_blank())
            for k in ('since', 'last_connected', 'last_lost', 'last_summary',
                      'last_notify_at'):
                if isinstance(data.get(k), str) and data[k]:
                    h[k] = data[k]
            for k in ('checks', 'connects', 'drops', 'suppressed'):
                try:
                    h[k] = max(0, int(data.get(k) or 0))
                except Exception:
                    h[k] = 0
            if isinstance(data.get('state'), bool):
                h['prev_state'] = data['state']      # yalnız bilgi: geçiş sayılmaz
            try:
                h['last_notify'] = max(0.0, float(data.get('last_notify') or 0.0))
            except Exception:
                h['last_notify'] = 0.0
            days = data.get('days')
            if isinstance(days, dict):
                h['days'] = {str(k): _live_day_rec(v)
                             for k, v in list(days.items())[-LIVE_DAYS_KEEP:]}
            events = data.get('events')
            if isinstance(events, list):
                h['events'] = [e for e in events if isinstance(e, dict)][-LIVE_EVENTS_KEEP:]
            h['state'] = None          # ilk yoklama GEÇİŞ SAHMASIN (sahte bildirim olmaz)
            h['check_ts'] = None       # kapalıyken geçen süre kopukluk yazılmasın
        logger.info('canlı kaynak geçmişi diskten yüklendi',
                    extra={'dusme': int(data.get('drops') or 0),
                           'son_baglanma': str(data.get('last_connected') or '—')})
        return True
    except Exception as e:
        logger.warning('canlı kaynak geçmişi okunamadı (yok sayıldı)',
                       extra={'error': str(e)})
        return False


def live_history_note(info):
    """Yoklama sonucunu geçmişe işler ve bildirim kararını döndürür.

    Dönen: `{'event': 'connected'|'lost'|None, 'notify': bool, 'reason': str,
    'connected': bool}`

    Kurallar:
      - **Kopuk başlamak "düşme" değildir:** bağlıyken kopukluğa geçmek düşmedir.
      - **İlk yoklamada bağlı görülmek bağlanma SAYILIR** (`connects` +1,
        `last_connected` yazılır) — "henüz bağlanmadı" ile karışmasın.
      - `notify` yalnız **bağlı → kopuk** geçişinde ve `LIVE_DROP_NOTIFY_COOLDOWN`
        süresi geçtiyse True olur; bastırılan kopmalar `suppressed` sayacında
        görünür (kaç kopma bildirilmediği gizlenmez).
    """
    now_dt = datetime.now()
    info = info or {}
    summary = live_sources_summary(info)
    connected = bool(live_sources_connected(info))
    with LIVE_HISTORY_LOCK:
        h = LIVE_HISTORY
        h['checks'] += 1
        h['last_summary'] = summary
        # Süre birikimi: iki yoklama arasındaki fark ÖNCEKİ duruma yazılır
        prev_ts = h.get('check_ts')
        prev_stamp = h.get('check_stamp')
        if prev_ts and h['state'] is not None:
            gap = now_dt.timestamp() - float(prev_ts)
            if 0 < gap <= LIVE_GAP_MAX:
                day = _live_day(prev_stamp) or _live_day(_live_stamp(now_dt))
                rec = h['days'].setdefault(day, _live_day_rec(None))
                rec['up' if h['state'] else 'down'] += gap
        prev = h['state']
        if connected and prev is not True:
            # İlk yoklama ya da kopuk → bağlı geçişi
            h['connects'] += 1
            h['last_connected'] = _live_stamp(now_dt)
            event, notify = 'connected', False
            reason = 'bağlantı kuruldu' if prev is False else 'ilk yoklamada bağlı görüldü'
        elif (not connected) and prev is True:
            h['drops'] += 1
            h['last_lost'] = _live_stamp(now_dt)
            event = 'lost'
            gap = now_dt.timestamp() - float(h['last_notify'] or 0.0)
            if gap >= LIVE_DROP_NOTIFY_COOLDOWN:
                notify, reason = True, 'kopma bildirimi gönderildi'
            else:
                h['suppressed'] += 1
                notify = False
                reason = ('kopma bildirimi bastırıldı (son bildirimden %d sn sonra)'
                          % int(gap))
        else:
            event, notify, reason = None, False, ''
        h['state'] = connected
        h['check_ts'] = now_dt.timestamp()
        h['check_stamp'] = _live_stamp(now_dt)
        if event:
            day = _live_day(h['check_stamp'])
            rec = h['days'].setdefault(day, _live_day_rec(None))
            rec['checks'] += 1
            rec['connects' if event == 'connected' else 'drops'] += 1
            h['events'].append({'at': h['check_stamp'], 'event': event,
                                'summary': summary, 'reason': reason})
            h['events'] = h['events'][-LIVE_EVENTS_KEEP:]
        if notify:
            h['last_notify'] = now_dt.timestamp()
            h['last_notify_at'] = _live_stamp(now_dt)
        # Geçiş anında dosyayı hemen güncelle; yoksa 5 dk sınırına bırak
        save_now = bool(event)
    live_history_save(force=save_now)
    return {'event': event, 'notify': notify, 'reason': reason,
            'connected': connected}


def live_history_line(hist=None):
    """Gösterge altındaki TEK SATIR: *“🕒 22:14:03 bağlandı · 2 düşme”*."""
    h = hist if hist is not None else LIVE_HISTORY
    last = _live_clock(h.get('last_connected'))
    drops = int(h.get('drops') or 0)
    if not last and not drops:
        return '🕒 henüz bağlanmadı'
    return '🕒 %s bağlandı · %d düşme' % (last or '—', drops)


def live_history_detail(hist=None):
    """İpucu/bildirim için çok satırlı döküm (kalıcı geçmiş)."""
    h = hist if hist is not None else LIVE_HISTORY
    lines = ['Canlı kaynak geçmişi (kalıcı · son 60 gün)']
    lines.append('İzleme başlangıcı: %s · %d yoklama'
                 % (_live_clock(h.get('since')) or '—', int(h.get('checks') or 0)))
    first = _live_day(h.get('since'))
    if first:
        lines.append('İlk kayıt: %s.%s.%s' % (first[8:10], first[5:7], first[0:4]))
    lc_day = _live_day(h.get('last_connected'))
    lines.append('Son bağlanma: %s%s' % (_live_clock(h.get('last_connected')) or '—',
                                        (' · ' + lc_day) if lc_day else ''))
    lost = _live_clock(h.get('last_lost'))
    extra = ''
    if int(h.get('suppressed') or 0):
        extra = ' (%d bildirim bastırıldı)' % int(h['suppressed'])
    lines.append('Son kopma: %s%s' % (lost or '—', extra))
    lines.append('Toplam: %d bağlanma · %d düşme'
                 % (int(h.get('connects') or 0), int(h.get('drops') or 0)))
    recent = [e for e in (h.get('events') or []) if e.get('event')][-3:]
    if recent:
        parts = ['%s %s' % (_live_clock(e.get('at')) or '—',
                            'bağlandı' if e.get('event') == 'connected' else 'düştü')
                 for e in reversed(recent)]
        lines.append('Son olaylar: ' + ' · '.join(parts))
    return '\n'.join(lines)


def live_history_weekly(hist=None, today=None):
    """Son 7 günün güvenilirlik özeti (erişilebilirlik % + düşmeler).

    `days` dökümünden toplar: `up`/`down` saniyeleri, `drops`, `connects`.
    Erişilebilirlik = up / (up + down). **Çözünürlük yoklama aralığı kadardır**
    (30 sn; hızlı yoklamada 3 sn) — yoklama aralığından kısa kesintiler yüzdeye
    yansımaz, ama `düşme` sayısında görünür. Yüzde yalnız en az
    `LIVE_MIN_UPTIME_SECONDS` süre ölçüldüyse verilir; aksi hâlde `None` ("—").
    """
    h = hist if hist is not None else LIVE_HISTORY
    days = h.get('days') or {}
    end = today or datetime.now().date()
    rows, up_s, down_s, drops, connects = [], 0.0, 0.0, 0, 0
    for i in range(6, -1, -1):
        d = end - timedelta(days=i)
        key = d.strftime('%Y-%m-%d')
        rec = _live_day_rec(days.get(key))
        if not (rec['up'] or rec['down'] or rec['drops'] or rec['connects']):
            continue
        tot = rec['up'] + rec['down']
        up_s += rec['up']
        down_s += rec['down']
        drops += int(rec['drops'])
        connects += int(rec['connects'])
        rows.append({'day': key, 'label': '%s.%s' % (key[8:10], key[5:7]),
                     'up': rec['up'], 'down': rec['down'],
                     'uptime': ((100.0 * rec['up'] / tot)
                                if tot >= LIVE_MIN_UPTIME_SECONDS else None),
                     'drops': int(rec['drops']), 'connects': int(rec['connects'])})
    tot = up_s + down_s
    uptime = (100.0 * up_s / tot) if tot >= LIVE_MIN_UPTIME_SECONDS else None
    worst = None
    for row in rows:
        if row['drops'] and (worst is None or row['drops'] > worst['drops']):
            worst = row
    out = {'up': up_s, 'down': down_s, 'uptime': uptime, 'drops': drops,
           'connects': connects, 'days': rows,
           'worst': worst, 'available': bool(rows)}
    if not rows:
        out['line'] = '📊 bu hafta veri yok'
    else:
        out['line'] = '📊 bu hafta %s · %d düşme' % (_live_pct(uptime), drops)
    det = ['Haftalık güvenilirlik (son 7 gün)']
    if not rows:
        det.append('Bu hafta için henüz kayıt yok.')
    else:
        det.append('Erişilebilirlik: %s (bağlı %s · kopuk %s)'
                   % (_live_pct(uptime), _live_dur(up_s), _live_dur(down_s)))
        if uptime is None:
            det.append('Yüzde için ölçülen süre az (en az %d sn gerekir) — düşme '
                       'sayısı yine geçerli.' % int(LIVE_MIN_UPTIME_SECONDS))
        det.append('Düşme: %d · Bağlanma: %d%s'
                   % (drops, connects,
                      (' · En kötü gün: %s (%d düşme)'
                       % (worst['label'], worst['drops'])) if worst else ''))
        for row in rows:
            det.append('  %s: %s · %d düşme'
                       % (row['label'], _live_pct(row['uptime']), row['drops']))
    out['detail'] = '\n'.join(det)
    return out


def live_history_report():
    """Arayüz için okunur geçmiş dökümü (kopya — çağıran taraf değiştiremez)."""
    with LIVE_HISTORY_LOCK:
        h = dict(LIVE_HISTORY)
        h['days'] = dict(h.get('days') or {})
        h['events'] = list(h.get('events') or [])
    out = {'since': _live_clock(h['since']), 'checks': h['checks'],
           'connects': h['connects'], 'drops': h['drops'],
           'suppressed': h['suppressed'],
           'last_connected': _live_clock(h['last_connected']),
           'last_lost': _live_clock(h['last_lost']),
           'last_notify_at': _live_clock(h['last_notify_at']),
           'state': h['state'], 'summary': h['last_summary']}
    out['line'] = live_history_line(h)
    out['detail'] = live_history_detail(h)
    weekly = live_history_weekly(h)
    out['weekly'] = weekly
    out['weeklyLine'] = weekly['line']
    out['weeklyDetail'] = weekly['detail']
    out['persisted'] = bool(LIVE_HISTORY_FILE and os.path.exists(LIVE_HISTORY_FILE))
    out['file'] = os.path.basename(LIVE_HISTORY_FILE) if LIVE_HISTORY_FILE else ''
    return out


def live_sources_notify_drop(info, rec=None):
    """Bağlantı KOPTUĞUNDA masaüstü bildirimi (bağlıyken sessiz kalır)."""
    summary = live_sources_summary(info or {})
    hint = live_sources_hint(info or {})
    title = '🔌 Canlı kaynak koptu'
    body = summary + (('\n' + hint) if hint else '')
    if len(body) > 250:
        body = body[:247] + '...'
    try:
        plyer_notification.notify(title=title, message=body,
                                  app_name='Kesinti Takip', timeout=15)
        logger.warning('canlı kaynak koptu (masaüstü bildirimi gönderildi)',
                       extra={'ozet': summary, 'ipucu': hint})
        return {'success': True, 'title': title, 'message': body}
    except Exception as e:
        logger.error('kopma bildirimi gönderilemedi', extra={'error': str(e)})
        return {'success': False, 'title': title, 'message': body, 'error': str(e)}


def _live_dispatch_notify(info, rec=None):
    """Bildirimi ARKA PLANDA gönderir (gösterge yoklaması bekletilmez)."""
    try:
        t = threading.Thread(target=live_sources_notify_drop,
                             args=(dict(info or {}), rec),
                             name='live-drop-notify', daemon=True)
        t.start()
        return t
    except Exception as e:
        logger.error('kopma bildirimi başlatılamadı', extra={'error': str(e)})
        return None


# Modül yüklenirken diskteki geçmiş geri alınır (varsa). Bir kez, sessizce.
live_history_load()


def _cdp_wait(seconds, want='mml', step=0.4):
    """`want` hazır olana kadar kısa aralıklarla yoklar.

    want='chrome' → debug portu yanıt verene kadar
    want='mml'    → MML Command sekmesi görünene kadar
    Süre dolarsa SON durum döner (çağıran taraf `live_sources_connected` ile bakar).
    """
    t0 = time.time()
    info = live_sources_probe()
    while time.time() - t0 < seconds:
        if info.get('chrome') and (want != 'mml' or info.get('mml')):
            return info
        time.sleep(step)
        info = live_sources_probe()
    return info
