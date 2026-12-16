# -*- coding: utf-8 -*-
"""VDI veri kanalı — ajan enjeksiyonu, komut tetikleme, ekrandan veri toplama.

Akış:

1. Kullanıcı VDI içinde OSSFace'i açar (MML Command ve/veya Main Topology).
2. DevTools konsolu açıktır. ``install()`` ajanı (gzip+base64, tek satırlık
   parçalar) konsola yazar; ajan ``localStorage.__vdi_agent`` içine kaydedilir.
3. Her çağrıda konsola kısa bir komut yazılır: ``__VDI.mml('status',{...})``.
4. Ajan sonucu ekranın ortasına macenta çerçeveli bir ızgara olarak çizer;
   ``vdi_link`` yerel ekran görüntüsünden kareleri çözer.

Konsol odağı, VDI görüntüsü üzerindeki **göreli** bir noktaya tıklanarak
alınır (``console_point``). Varsayılan, sağa docked DevTools konsolunun girdi
satırıdır. DevTools yerleşimi değişirse ``set_console_point`` ile güncellenir.
"""

from __future__ import annotations

import base64
import gzip
import json
import os
import random
import threading
import time
from typing import Callable, Dict, List, Optional

import vdi_bridge
import vdi_link

AGENT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vdi_agent.js')
AGENT_VER = 3

# DevTools konsolu sağa docked varsayımı (pencereye göre oran).
DEFAULTS = {
    'console_point': [0.8333, 0.9213],
    'chunk_size': 1000,       # konsola tek seferde yazılan base64 parçası
    'type_delay': 0.002,      # karakterler arası bekleme (sn)
    'chunk_gap': 0.18,        # komutlar arası bekleme (sn)
    'clear_backspaces': 600,  # kurulum öncesi konsol girdisini temizleme
    'transfer_dur': 800,      # ajan: her karenin ekranda kalma süresi (ms)
    'transfer_passes': 1,     # ajan: aktarımın kaç kez tekrarlanacağı
    'transfer_hold': 250,     # ajan: son kareden sonra bekleme (ms)
}

_lock = threading.RLock()
_state = {
    'hwnd': 0,
    'installed': False,
    'agent_ver': 0,
    'installed_at': 0.0,
    'last_error': '',
    'last_install_ms': 0,
}


class AgentError(RuntimeError):
    """Kullanıcıya gösterilebilir VDI ajanı hatası."""


class JsCall(str):
    """CDP'ye gönderilen JS metni + VDI için yapısal çağrı bilgisi.

    ``str`` alt sınıfı olduğu için mevcut CDP yolu değişmeden çalışır; VDI
    adaptörü ``.vdi`` sözlüğünü kullanır.
    """

    def __new__(cls, text, vdi=None):
        obj = super().__new__(cls, text)
        obj.vdi = vdi
        return obj


# ---------------------------------------------------------------------------
# Ayar
# ---------------------------------------------------------------------------

def config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        disk = vdi_bridge.load_config()
        if isinstance(disk, dict):
            cfg.update({k: v for k, v in disk.items() if v is not None})
    except Exception:
        pass
    return cfg


def save_settings(**values):
    cfg = vdi_bridge.load_config()
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.update(values)
    return vdi_bridge.save_config(cfg)


def set_console_point(rx, ry):
    """DevTools konsol girdi noktasını pencereye göre oranla kaydeder."""
    rx = min(0.999, max(0.001, float(rx)))
    ry = min(0.999, max(0.001, float(ry)))
    save_settings(console_point=[rx, ry])
    return {'success': True, 'console_point': [rx, ry]}


# ---------------------------------------------------------------------------
# Ajan kaynağı / yükleyici
# ---------------------------------------------------------------------------

def agent_source() -> str:
    with open(AGENT_FILE, 'r', encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def bootstrap_b64() -> str:
    """Ajan kaynağının gzip+base64 hâli (konsola yazılacak veri)."""
    raw = gzip.compress(agent_source().encode('utf-8'), compresslevel=9)
    return base64.b64encode(raw).decode('ascii')


def bootstrap_commands(chunk_size=None) -> List[str]:
    """Konsola sırayla yazılacak komutlar.

    İlk parça ``globalThis.__vdib`` değişkenini kurar, sonrakiler ekler; son
    komut gzip'i açar, ``localStorage`` içine kaydeder ve ajanı çalıştırır.
    Tüm komutlar tek satırdır (Enter ile hemen çalışır) ve ASCII'dir.
    """
    cfg = config()
    size = int(chunk_size or cfg.get('chunk_size') or 1000)
    size = max(200, min(4000, size))
    b64 = bootstrap_b64()
    chunks = [b64[i:i + size] for i in range(0, len(b64), size)]
    cmds = []
    for i, part in enumerate(chunks):
        if i == 0:
            cmds.append("globalThis.__vdib='" + part + "'")
        else:
            cmds.append("__vdib+='" + part + "'")
    cmds.append(
        "(()=>{try{const b=atob(__vdib),u=Uint8Array.from(b,c=>c.charCodeAt(0));"
        "return new Response(new Blob([u]).stream().pipeThrough(new DecompressionStream('gzip')))"
        ".text().then(t=>{localStorage.__vdi_agent=t;return Function(t)()})}"
        "catch(e){return 'ERR '+e}})()")
    return cmds


def raw_agent_commands(chunk_size=3000) -> List[str]:
    """Yedek kurulum: ajanı sıkıştırmadan tek satırlık parçalarla yazar.

    ``DecompressionStream`` yoksa ya da CSP dinamik kodu engelliyorsa kullanılır.
    """
    size = max(400, min(4000, int(chunk_size or 3000)))
    src = agent_source()
    # Yorum satırı yok; satır sonlarını boşluğa çevirmek güvenli.
    one = ' '.join(line.strip() for line in src.split('\n') if line.strip())
    parts = [one[i:i + size] for i in range(0, len(one), size)]
    cmds = []
    for i, part in enumerate(parts):
        if i == 0:
            cmds.append("globalThis.__vdijs='" + part + "'")
        else:
            cmds.append("__vdijs+='" + part + "'")
    cmds.append("Function(__vdijs)()")
    return cmds


# ---------------------------------------------------------------------------
# Konsol odağı ve yazma
# ---------------------------------------------------------------------------

def _require_target():
    hwnd = vdi_bridge.get_target_hwnd()
    if not hwnd:
        raise AgentError('Henüz bir VDI penceresi seçilmedi. Önce "VDI" sekmesinden '
                         'hedef pencereyi seçin.')
    return hwnd


def _focus_console(hwnd=None, allow_foreground=False):
    hwnd = hwnd or _require_target()
    cfg = config()
    rx, ry = (cfg.get('console_point') or DEFAULTS['console_point'])[:2]
    try:
        im = vdi_bridge.capture_image(hwnd)
        w, h = im.size
    except Exception:
        info = vdi_bridge._window_info(hwnd)
        if info is None:
            raise
        w, h = info.rect[2] - info.rect[0], info.rect[3] - info.rect[1]
    x = int(round(w * float(rx)))
    y = int(round(h * float(ry)))
    res = vdi_bridge.click_image(x, y, hwnd=hwnd, allow_foreground=allow_foreground)
    time.sleep(0.12)
    return res


def _type_command(cmd, hwnd=None, delay=None, enter=True, allow_foreground=False):
    cfg = config()
    delay = cfg.get('type_delay', 0.002) if delay is None else delay
    return vdi_bridge.send_text(cmd, hwnd=hwnd, delay=float(delay),
                                enter=bool(enter), allow_foreground=allow_foreground)


def _clear_line(hwnd=None, allow_foreground=False):
    """Konsol girdi satırını temizler (End + Backspace).

    Not: Esc, DevTools konsolunda girdi boşken paneli kapatabilir; bu yüzden
    kullanılmaz. Girdi normalde Enter'dan sonra zaten boştur; buradaki temizlik
    yalnızca yarım kalmış bir yazımı toparlamak içindir.
    """
    try:
        n = int(config().get('clear_backspaces') or 0)
        if n > 0:
            vdi_bridge.clear_input(count=n, hwnd=hwnd, allow_foreground=allow_foreground)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Ekran toplama
# ---------------------------------------------------------------------------

def _wait_overlay_gone(timeout=6.0, hwnd=None) -> bool:
    """Önceki aktarımın ızgarası ekrandan kalkana kadar bekle."""
    deadline = time.monotonic() + max(0.2, float(timeout))
    while time.monotonic() < deadline:
        try:
            im = vdi_bridge.capture_image(hwnd)
        except Exception:
            return False
        if not vdi_link.has_overlay(im):
            return True
        time.sleep(0.1)
    return False


def _collect(timeout=60.0, min_repeats=2, expected_tid=None,
             on_progress=None, hwnd=None) -> vdi_link.TransferResult:
    def capture():
        return vdi_bridge.capture_image(hwnd)

    return vdi_link.collect_transfer(
        capture, timeout=timeout, min_repeats=min_repeats, poll=0.1,
        expected_tid=expected_tid, on_progress=on_progress)


def _run(js, timeout=60.0, min_repeats=2, expected_tid=None,
         on_progress=None, hwnd=None, allow_foreground=False,
         wait_clear=True):
    """Konsola JS yazar, ekrandan JSON sonucu toplar."""
    cfg = config()
    if wait_clear:
        _wait_overlay_gone(timeout=min(6.0, max(2.0, timeout)), hwnd=hwnd)
    _focus_console(hwnd=hwnd, allow_foreground=allow_foreground)
    _clear_line(hwnd=hwnd, allow_foreground=allow_foreground)
    _type_command(js, hwnd=hwnd, delay=cfg.get('type_delay', 0.002),
                  enter=True, allow_foreground=allow_foreground)
    return _collect(timeout=timeout, min_repeats=min_repeats,
                    expected_tid=expected_tid, on_progress=on_progress, hwnd=hwnd)


# ---------------------------------------------------------------------------
# Kurulum / hazırlık
# ---------------------------------------------------------------------------

def install(attempts=2, progress: Optional[Callable[[dict], None]] = None,
            hwnd=None, allow_foreground=False, verify_first=True) -> dict:
    """Ajanı VDI konsoluna yazar ve ping ile doğrular.

    ``verify_first``: yazmaya başlamadan önce ajan zaten yüklü mü diye hızlıca
    ping atar (uygulama yeniden başladığında aynı VDI oturumunda 20-40 sn'lik
    yazımı atlar). ``ensure_agent`` ping'i zaten denediği için bunu kapatır.
    """
    hwnd = hwnd or _require_target()
    cfg = config()
    started = time.monotonic()
    if verify_first:
        pre = ping(timeout=8.0, hwnd=hwnd, allow_foreground=allow_foreground,
                   force=True)
        ver = int((pre or {}).get('agent') or 0)
        if pre.get('ok') and ver >= AGENT_VER:
            _state.update({'hwnd': hwnd, 'installed': True, 'agent_ver': ver,
                           'installed_at': time.time(), 'last_error': '',
                           'last_install_ms': int((time.monotonic() - started) * 1000)})
            return {'success': True, 'cached': True, 'agent': ver,
                    'chunks': 0, 'install_ms': _state['last_install_ms']}
    last_err = ''
    for attempt in range(1, max(1, int(attempts)) + 1):
        mode = 'bootstrap' if attempt == 1 else 'raw'
        cmds = bootstrap_commands() if mode == 'bootstrap' else raw_agent_commands()
        try:
            _wait_overlay_gone(timeout=3.0, hwnd=hwnd)
            _focus_console(hwnd=hwnd, allow_foreground=allow_foreground)
            _clear_line(hwnd=hwnd, allow_foreground=allow_foreground)
            for i, cmd in enumerate(cmds):
                if progress:
                    try:
                        progress({'phase': 'install', 'mode': mode, 'chunk': i + 1,
                                  'chunks': len(cmds), 'attempt': attempt})
                    except Exception:
                        pass
                _type_command(cmd, hwnd=hwnd, delay=cfg.get('type_delay', 0.002),
                              enter=True, allow_foreground=allow_foreground)
                time.sleep(float(cfg.get('chunk_gap', 0.18)))
            time.sleep(0.6)
            res = ping(timeout=10.0, hwnd=hwnd, allow_foreground=allow_foreground,
                       force=True)
            if res.get('ok'):
                _state.update({'hwnd': hwnd, 'installed': True,
                               'agent_ver': int(res.get('agent') or 0),
                               'installed_at': time.time(),
                               'last_error': '',
                               'last_install_ms': int((time.monotonic() - started) * 1000)})
                return {'success': True, 'mode': mode, 'attempt': attempt,
                        'agent': res.get('agent'), 'chunks': len(cmds),
                        'install_ms': _state['last_install_ms']}
            last_err = res.get('error') or 'Ajan ping yanıtı alınamadı.'
        except Exception as exc:
            last_err = '%s: %s' % (type(exc).__name__, exc)
        # Sonraki deneme için kısa bekleme
        time.sleep(0.4)
    _state.update({'hwnd': hwnd, 'installed': False, 'last_error': last_err})
    return {'success': False, 'error': last_err or 'Ajan kurulamadı.',
            'install_ms': int((time.monotonic() - started) * 1000)}


def _agent_state_matches(hwnd):
    return bool(_state.get('installed') and _state.get('hwnd') == hwnd
                and _state.get('agent_ver') >= AGENT_VER)


def ensure_agent(force=False, timeout=15.0, allow_foreground=False) -> dict:
    """Ajan kurulu değilse kurar; kuruluysa hızlı ping ile doğrular."""
    hwnd = _require_target()
    with _lock:
        if not force and _agent_state_matches(hwnd):
            return {'success': True, 'agent': _state['agent_ver'], 'cached': True}
        res = ping(timeout=timeout, hwnd=hwnd, allow_foreground=allow_foreground,
                   force=True)
        if res.get('ok') and int(res.get('agent') or 0) >= AGENT_VER:
            _state.update({'hwnd': hwnd, 'installed': True,
                           'agent_ver': int(res.get('agent') or 0),
                           'installed_at': time.time(), 'last_error': ''})
            return {'success': True, 'agent': res.get('agent'), 'cached': False}
        ins = install(hwnd=hwnd, allow_foreground=allow_foreground,
                      verify_first=False)
        if not ins.get('success'):
            raise AgentError(ins.get('error') or 'VDI ajanı kurulamadı.')
        return ins


def ping(timeout=15.0, hwnd=None, allow_foreground=False, force=False) -> dict:
    """Ajanın yüklü olup olmadığını ekran kanalıyla sınar."""
    if not force and _agent_state_matches(hwnd or vdi_bridge.get_target_hwnd()):
        return {'ok': True, 'agent': _state.get('agent_ver'), 'cached': True}
    tid = random.randint(1, 65535)
    js = '__VDI.ping(%d)' % tid
    try:
        res = _run(js, timeout=timeout, expected_tid=tid, hwnd=hwnd,
                   allow_foreground=allow_foreground)
    except Exception as exc:
        return {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
    if not res.ok:
        return {'ok': False, 'error': res.error or 'Ajan yanıtı alınamadı.'}
    data = res.json if isinstance(res.json, dict) else {}
    if not data.get('ok'):
        return {'ok': False, 'error': 'Beklenmeyen ping yanıtı.'}
    return {'ok': True, 'agent': data.get('agent'), 'ms': res.elapsed_ms,
            'frames': res.frames, 'bytes': res.bytes}


# ---------------------------------------------------------------------------
# MML / Topology çağrıları
# ---------------------------------------------------------------------------

def call(kind, op, opts=None, timeout=120.0, on_progress=None) -> dict:
    """``kind``: ``mml`` veya ``topo``. Sonucu sözlük olarak döndürür."""
    if kind not in ('mml', 'topo'):
        return {'ok': False, 'error': 'Bilinmeyen VDI çağrısı: %r' % (kind,)}
    try:
        ensure_agent()
    except Exception as exc:
        return {'ok': False, 'source': 'vdi',
                'error': '%s: %s' % (type(exc).__name__, exc)}
    cfg = config()
    tid = random.randint(1, 65535)
    payload = dict(opts or {})
    payload.update({
        'tid': tid,
        'dur': int(cfg.get('transfer_dur', 650)),
        'passes': int(cfg.get('transfer_passes', 2)),
        'hold': int(cfg.get('transfer_hold', 350)),
    })
    js = '__VDI.%s(%s,%s)' % (kind, json.dumps(op), json.dumps(payload, ensure_ascii=True))
    started = time.monotonic()
    try:
        res = _run(js, timeout=timeout, expected_tid=tid, on_progress=on_progress)
    except Exception as exc:
        return {'ok': False, 'source': 'vdi',
                'error': '%s: %s' % (type(exc).__name__, exc)}
    if not res.ok:
        return {'ok': False, 'source': 'vdi', 'error': res.error or 'VDI yanıtı alınamadı.',
                'attempts': res.attempts, 'log': res.log[-8:]}
    data = res.json if isinstance(res.json, dict) else None
    if data is None:
        return {'ok': False, 'source': 'vdi', 'error': 'VDI yanıtı JSON değil.',
                'raw': (res.text or '')[:300]}
    data.setdefault('source', 'vdi')
    data['vdi'] = {
        'ms': int((time.monotonic() - started) * 1000),
        'frames': res.frames, 'bytes': res.bytes,
        'attempts': res.attempts, 'tid': tid,
    }
    return data


def mml(op, **opts):
    return call('mml', op, opts)


def topo(op, **opts):
    return call('topo', op, opts)


def _echo_bulk_expected(n, seed):
    """Ajanın ``echo(n,seed)`` ürettiği metnin birebir Python karşılığı."""
    x = (int(seed) & 0xFFFFFFFF) or 1
    parts = []
    total = 0
    for _ in range(max(0, min(24000, int(n)))):
        x = (x * 1103515245 + 12345) & 0xFFFFFFFF
        ch = chr(33 + (x % 90))
        parts.append(ch)
        total = (total * 31 + ord(ch)) & 0xFFFFFFFF
    return ''.join(parts), total


def echo_bulk(n=12000, seed=7, timeout=120.0) -> dict:
    """Çok kareli aktarım testi: ajanın ürettiği büyük metni doğrular."""
    n = max(0, min(24000, int(n)))
    seed = int(seed) & 0xFFFFFFFF or 1
    expected, expected_sum = _echo_bulk_expected(n, seed)
    try:
        ensure_agent()
    except Exception as exc:
        return {'ok': False, 'success': False,
                'error': '%s: %s' % (type(exc).__name__, exc)}
    cfg = config()
    tid = random.randint(1, 65535)
    js = '__VDI.echo(%d,%d,%d)' % (n, seed, tid)
    started = time.monotonic()
    res = _run(js, timeout=timeout, expected_tid=tid)
    if not res.ok:
        return {'ok': False, 'success': False, 'error': res.error,
                'attempts': res.attempts, 'log': res.log[-8:]}
    data = res.json if isinstance(res.json, dict) else {}
    got = data.get('echo')
    got_sum = data.get('sum')
    match = (isinstance(got, str) and got == expected and got_sum == expected_sum
             and data.get('len') == n)
    return {
        'ok': bool(data.get('ok')) and match,
        'success': bool(data.get('ok')) and match,
        'match': match,
        'n': n, 'seed': seed,
        'got_len': data.get('len'),
        'sum': got_sum, 'expected_sum': expected_sum,
        'ms': int((time.monotonic() - started) * 1000),
        'frames': res.frames, 'bytes': res.bytes, 'tid': tid,
        'error': None if match else 'Toplu veri birebir dönmedi.',
    }


def echo(text='VDI veri testi — Türkçe ğüşiöç 0123456789', timeout=60.0) -> dict:
    """Ajanla gidiş-dönüş veri testi: gönderilen metin birebir dönmeli."""
    if not isinstance(text, str):
        text = str(text)
    try:
        ensure_agent()
    except Exception as exc:
        return {'ok': False, 'success': False,
                'error': '%s: %s' % (type(exc).__name__, exc)}
    cfg = config()
    tid = random.randint(1, 65535)
    payload = {'ok': True, 'echo': text, 'len': len(text)}
    js = '__VDI.send(%s,{tid:%d,dur:%d,passes:%d,hold:%d})' % (
        json.dumps(payload, ensure_ascii=True), tid,
        int(cfg.get('transfer_dur', 650)), int(cfg.get('transfer_passes', 2)),
        int(cfg.get('transfer_hold', 350)))
    started = time.monotonic()
    res = _run(js, timeout=timeout, expected_tid=tid)
    if not res.ok:
        return {'ok': False, 'success': False, 'error': res.error,
                'attempts': res.attempts, 'log': res.log[-8:]}
    data = res.json if isinstance(res.json, dict) else {}
    got = data.get('echo')
    match = isinstance(got, str) and got == text
    out = {
        'ok': bool(data.get('ok')) and match,
        'success': bool(data.get('ok')) and match,
        'match': match,
        'sent_len': len(text),
        'got_len': len(got) if isinstance(got, str) else None,
        'ms': int((time.monotonic() - started) * 1000),
        'frames': res.frames, 'bytes': res.bytes, 'tid': tid,
    }
    if not match:
        out['error'] = 'Dönen metin gönderilenle aynı değil.'
        out['sent'] = text[:120]
        out['got'] = (got if isinstance(got, str) else str(got))[:120]
    return out


# ---------------------------------------------------------------------------
# Durum
# ---------------------------------------------------------------------------

def available() -> bool:
    """VDI hedefi seçili mi (ajan kurulu olup olmadığına bakmaz)?"""
    try:
        return bool(vdi_bridge.get_target_hwnd())
    except Exception:
        return False


def status() -> dict:
    cfg = config()
    hwnd = vdi_bridge.get_target_hwnd()
    return {
        'success': True,
        'target_hwnd': hwnd,
        'available': bool(hwnd),
        'installed': bool(_state.get('installed') and _state.get('hwnd') == hwnd),
        'agent_ver': _state.get('agent_ver') if _state.get('hwnd') == hwnd else 0,
        'expected_ver': AGENT_VER,
        'last_error': _state.get('last_error') or '',
        'install_ms': _state.get('last_install_ms') or 0,
        'console_point': cfg.get('console_point'),
        'type_delay': cfg.get('type_delay'),
        'chunk_size': cfg.get('chunk_size'),
        'transfer': {
            'dur': cfg.get('transfer_dur'), 'passes': cfg.get('transfer_passes'),
            'hold': cfg.get('transfer_hold'),
        },
        'bootstrap': {
            'chars': len(bootstrap_b64()),
            'commands': len(bootstrap_commands()),
        },
    }


# ---------------------------------------------------------------------------
# CLI (canlı test için)
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    import argparse

    ap = argparse.ArgumentParser(description='VDI veri kanalı ajanı')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    p_boot = sub.add_parser('bootstrap')
    p_boot.add_argument('--show', action='store_true')
    p_install = sub.add_parser('install')
    p_install.add_argument('--attempts', type=int, default=2)
    p_ping = sub.add_parser('ping')
    p_ping.add_argument('--timeout', type=float, default=15.0)
    p_mml = sub.add_parser('mml')
    p_mml.add_argument('op')
    p_mml.add_argument('json', nargs='?', default='{}')
    p_mml.add_argument('--timeout', type=float, default=120.0)
    p_topo = sub.add_parser('topo')
    p_topo.add_argument('op')
    p_topo.add_argument('json', nargs='?', default='{}')
    p_topo.add_argument('--timeout', type=float, default=120.0)
    p_echo = sub.add_parser('echo')
    p_echo.add_argument('text', nargs='?', default='VDI veri testi — Türkçe ğüşiöç 0123456789')
    p_echo.add_argument('--timeout', type=float, default=60.0)

    args = ap.parse_args()
    try:
        if args.cmd == 'status':
            print(json.dumps(status(), ensure_ascii=False, indent=2))
        elif args.cmd == 'bootstrap':
            cmds = bootstrap_commands()
            info = {'chars': len(bootstrap_b64()), 'commands': len(cmds),
                    'sizes': [len(c) for c in cmds]}
            print(json.dumps(info, ensure_ascii=False))
            if args.show:
                for c in cmds:
                    print(c)
        elif args.cmd == 'install':
            print(json.dumps(install(attempts=args.attempts), ensure_ascii=False, indent=2))
        elif args.cmd == 'ping':
            print(json.dumps(ping(timeout=args.timeout), ensure_ascii=False, indent=2))
        elif args.cmd == 'mml':
            opts = json.loads(args.json)
            print(json.dumps(mml(args.op, **opts), ensure_ascii=False, indent=2))
        elif args.cmd == 'topo':
            opts = json.loads(args.json)
            print(json.dumps(topo(args.op, **opts), ensure_ascii=False, indent=2))
        elif args.cmd == 'echo':
            print(json.dumps(echo(args.text, timeout=args.timeout), ensure_ascii=False, indent=2))
    except AgentError as exc:
        print('HATA:', exc)
        raise SystemExit(1)
