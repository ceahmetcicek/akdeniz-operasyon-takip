# -*- coding: utf-8 -*-
"""Tarayıcı köprüsü: Chrome eklentisi ↔ uygulama (sahte "Chrome debug portu").

Uygulamanın canlı işleri (Mains/Kapı/Tüm Alarmlar, MML, Topoloji, RTN, Arvento) Chrome'un
hata ayıklama portuna konuşur: `GET /json` (sekme listesi), `PUT /json/new?<url>` (yeni sekme),
`/json/activate/<id>` ve WebSocket üstünden `Runtime.evaluate`. Bu modül aynı uçları
**127.0.0.1:9223**'te taklit eder ve her isteği normal Chrome'a kurulu eklentiye iletir
(`extension/`). Böylece Chrome'u özel modda (`--remote-debugging-port`) açmak gerekmez ve
mevcut okuma kodunun hiçbir satırı değişmez (uygulama zaten 9222 ve 9223'e bakıyor).

Eklenti → uygulama: `GET /bridge/poll` (uzun yoklama; iş gelince hemen döner),
`POST /bridge/result`, `POST /bridge/tabs` (izinli sitelerin sekme listesi).

Güvenlik (tarayıcıdaki başka bir site OSSFace sekmende kod çalıştıramasın):
  * Yalnız 127.0.0.1 dinlenir; `Host` başlığı 127.0.0.1/localhost olmalı (DNS rebinding).
  * CDP uçları (`/json*`, `/devtools/*`) `Origin` başlığı taşıyan isteği reddeder —
    tarayıcılar her sayfa isteğine Origin ekler; Python istemcisi eklemez.
  * `/bridge/*` uçları yalnız `chrome-extension://` kaynağından kabul edilir.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import itertools
import json
import socket
import struct
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import logging_config

logger = logging_config.get_logger(__name__)

DEFAULT_PORT = 9223
POLL_WAIT_S = 20.0          # eklentinin uzun yoklaması en çok bu kadar bekler
CONNECTED_GRACE_S = 8.0     # son temastan sonra bu süre "bağlı" sayılır
EVAL_MAX_WAIT_S = 95.0      # Tüm Alarmlar taraması 90 sn'ye kadar sürebilir
_WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class BridgeState:
    """Bekleyen işler + eklentiden gelen sekme listesi (iş parçacığı güvenli)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._jobs = collections.deque()
        self._waiting = {}            # iş id → [Event, sonuç]
        self._ids = itertools.count(1)
        self.tabs = []
        self.last_contact = 0.0
        self.active_polls = 0
        self.ext_info = {}

    # --- bağlantı ---
    def touch(self):
        self.last_contact = time.time()

    def connected(self):
        return self.active_polls > 0 or (time.time() - self.last_contact) < CONNECTED_GRACE_S

    # --- işler ---
    def submit(self, job, timeout):
        jid = next(self._ids)
        job = dict(job, id=jid)
        ev = threading.Event()
        slot = [ev, None]
        with self._cond:
            self._waiting[jid] = slot
            self._jobs.append(job)
            self._cond.notify_all()
        ok = ev.wait(timeout)
        with self._cond:
            self._waiting.pop(jid, None)
            # Zaman aşımında henüz alınmamış işi kuyruktan da çıkar (geç çalışmasın)
            try:
                self._jobs.remove(job)
            except ValueError:
                pass
        return slot[1] if ok else None

    def take_jobs(self, wait_s):
        deadline = time.time() + wait_s
        with self._cond:
            self.active_polls += 1
            try:
                while not self._jobs:
                    left = deadline - time.time()
                    if left <= 0:
                        return []
                    self._cond.wait(left)
                out = list(self._jobs)
                self._jobs.clear()
                return out
            finally:
                self.active_polls -= 1
                self.touch()

    def deliver(self, jid, result):
        with self._cond:
            slot = self._waiting.get(jid)
        if slot is None:
            return False
        slot[1] = result
        slot[0].set()
        return True


def _tab_json(t, port):
    tid = str(t.get('id'))
    return {
        'id': tid, 'type': 'page', 'title': str(t.get('title') or ''), 'url': str(t.get('url') or ''),
        'active': bool(t.get('active')),
        'webSocketDebuggerUrl': 'ws://127.0.0.1:%d/devtools/page/%s' % (port, tid),
        'devtoolsFrontendUrl': '', 'description': 'Akdeniz köprü eklentisi',
    }


def _ws_accept(key):
    return base64.b64encode(hashlib.sha1((key + _WS_GUID).encode('ascii')).digest()).decode('ascii')


def _ws_read_frame(rfile):
    """İstemci (maskeli) çerçevesini okur → (opcode, payload) ya da None."""
    head = rfile.read(2)
    if not head or len(head) < 2:
        return None
    opcode = head[0] & 0x0F
    masked = head[1] & 0x80
    n = head[1] & 0x7F
    if n == 126:
        n = struct.unpack('!H', rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack('!Q', rfile.read(8))[0]
    mask = rfile.read(4) if masked else b''
    data = rfile.read(n) if n else b''
    if masked and data:
        key = (mask * (n // 4 + 1))[:n]
        data = (int.from_bytes(data, 'big') ^ int.from_bytes(key, 'big')).to_bytes(n, 'big')
    return opcode, data


def _ws_frame(payload, opcode=0x1):
    out = bytearray([0x80 | opcode])
    n = len(payload)
    if n <= 125:
        out.append(n)
    elif n <= 65535:
        out.append(126)
        out += struct.pack('!H', n)
    else:
        out.append(127)
        out += struct.pack('!Q', n)
    return bytes(out) + payload


def _make_handler(state, port):
    allowed_hosts = {'127.0.0.1:%d' % port, 'localhost:%d' % port}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        server_version = 'AkdenizBridge/1'

        def log_message(self, fmt, *args):       # erişim günlüğünü sustur (saniyede birkaç istek)
            return

        # ---- yardımcılar ----
        def _send(self, code, obj=None, text=None, extra=None):
            body = (json.dumps(obj, ensure_ascii=False) if obj is not None else (text or '')).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8' if obj is not None else 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self):
            return (self.headers.get('Host') or '') in allowed_hosts

        def _is_ext(self):
            return (self.headers.get('Origin') or '').startswith('chrome-extension://')

        def _cdp_caller_ok(self):
            # Tarayıcı sayfaları her isteğe Origin ekler; yerel Python istemcisi eklemez.
            return self._host_ok() and not self.headers.get('Origin')

        def _body_json(self):
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0 or n > 50 * 1024 * 1024:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode('utf-8'))
            except Exception:
                return {}

        # ---- HTTP ----
        def do_OPTIONS(self):
            if not (self._host_ok() and self._is_ext()):
                return self._send(403, text='forbidden')
            self._send(204, text='', extra={
                'Access-Control-Allow-Origin': self.headers.get('Origin'),
                'Access-Control-Allow-Methods': 'GET, POST', 'Access-Control-Allow-Headers': 'Content-Type'})

        def do_PUT(self):
            return self.do_GET()

        def do_GET(self):
            path, _, query = self.path.partition('?')
            if path.startswith('/bridge/'):
                return self._bridge_get(path)
            if not self._cdp_caller_ok():
                return self._send(403, text='forbidden')
            if (self.headers.get('Upgrade') or '').lower() == 'websocket' and path.startswith('/devtools/page/'):
                return self._websocket(path.rsplit('/', 1)[-1])
            if not state.connected():
                return self._send(503, text='Eklenti bağlı değil')
            if path in ('/json', '/json/list'):
                return self._send(200, [_tab_json(t, port) for t in state.tabs])
            if path == '/json/version':
                return self._send(200, {'Browser': 'Chrome (Akdeniz köprü eklentisi %s)' % state.ext_info.get('version', ''),
                                        'Protocol-Version': '1.3', 'User-Agent': state.ext_info.get('ua', ''),
                                        'webSocketDebuggerUrl': ''})
            if path == '/json/new':
                url = urllib.parse.unquote(query or '')
                res = state.submit({'type': 'newTab', 'url': url}, 6.0)
                if not res or not res.get('ok') or not res.get('tab'):
                    return self._send(500, text='Sekme açılamadı')
                tab = res['tab']
                state.tabs = [t for t in state.tabs if str(t.get('id')) != str(tab.get('id'))] + [tab]
                return self._send(200, _tab_json(tab, port))
            if path.startswith('/json/activate/'):
                res = state.submit({'type': 'activate', 'tabId': path.rsplit('/', 1)[-1]}, 4.0)
                return self._send(200 if res and res.get('ok') else 404, text='Target activated' if res and res.get('ok') else 'No such target id')
            return self._send(404, text='not found')

        def do_POST(self):
            path = self.path.partition('?')[0]
            if not (self._host_ok() and self._is_ext()):
                return self._send(403, text='forbidden')
            body = self._body_json()
            cors = {'Access-Control-Allow-Origin': self.headers.get('Origin')}
            if path == '/bridge/tabs':
                tabs = body.get('tabs')
                if isinstance(tabs, list):
                    state.tabs = [t for t in tabs if isinstance(t, dict) and t.get('id') is not None]
                if isinstance(body.get('info'), dict):
                    state.ext_info = body['info']
                state.touch()
                return self._send(200, {'ok': True, 'tabs': len(state.tabs)}, extra=cors)
            if path == '/bridge/result':
                state.touch()
                delivered = state.deliver(int(body.get('id') or 0), body)
                return self._send(200, {'ok': delivered}, extra=cors)
            return self._send(404, text='not found', extra=cors)

        def _bridge_get(self, path):
            if not (self._host_ok() and self._is_ext()):
                return self._send(403, text='forbidden')
            cors = {'Access-Control-Allow-Origin': self.headers.get('Origin')}
            if path == '/bridge/poll':
                state.touch()
                jobs = state.take_jobs(POLL_WAIT_S)
                return self._send(200, {'jobs': jobs}, extra=cors)
            if path == '/bridge/ping':
                state.touch()
                return self._send(200, {'ok': True, 'app': 'Akdeniz Operasyon Takip'}, extra=cors)
            return self._send(404, text='not found', extra=cors)

        # ---- WebSocket (Runtime.evaluate) ----
        def _websocket(self, tab_id):
            key = self.headers.get('Sec-WebSocket-Key')
            if not key:
                return self._send(400, text='bad websocket')
            self.send_response(101, 'Switching Protocols')
            self.send_header('Upgrade', 'websocket')
            self.send_header('Connection', 'Upgrade')
            self.send_header('Sec-WebSocket-Accept', _ws_accept(key))
            self.end_headers()
            self.wfile.flush()
            self.close_connection = True
            try:
                while True:
                    fr = _ws_read_frame(self.rfile)
                    if fr is None:
                        break
                    opcode, data = fr
                    if opcode == 0x8:                       # kapat
                        break
                    if opcode == 0x9:                       # ping → pong
                        self.wfile.write(_ws_frame(data, 0xA)); self.wfile.flush()
                        continue
                    if opcode != 0x1:
                        continue
                    try:
                        msg = json.loads(data.decode('utf-8'))
                    except Exception:
                        continue
                    self.wfile.write(_ws_frame(json.dumps(self._cdp_reply(tab_id, msg), ensure_ascii=False).encode('utf-8')))
                    self.wfile.flush()
            except (OSError, ValueError, struct.error):
                pass

        def _cdp_reply(self, tab_id, msg):
            mid = msg.get('id')
            if msg.get('method') != 'Runtime.evaluate':
                return {'id': mid, 'error': {'code': -32601, 'message': "'%s' köprüde desteklenmiyor" % msg.get('method')}}
            p = msg.get('params') or {}
            res = state.submit({'type': 'eval', 'tabId': tab_id, 'expression': p.get('expression') or '',
                                'awaitPromise': bool(p.get('awaitPromise'))}, EVAL_MAX_WAIT_S)
            if not res:
                return {'id': mid, 'result': {'result': {'type': 'undefined'},
                                              'exceptionDetails': {'text': 'Eklenti yanıt vermedi'}}}
            if not res.get('ok'):
                return {'id': mid, 'result': {'result': {'type': 'undefined'},
                                              'exceptionDetails': {'text': str(res.get('error') or 'hata')}}}
            val = res.get('value')
            typ = 'string' if isinstance(val, str) else ('number' if isinstance(val, (int, float)) and not isinstance(val, bool)
                   else ('boolean' if isinstance(val, bool) else ('undefined' if val is None else 'object')))
            out = {'type': typ}
            if val is not None:
                out['value'] = val
            return {'id': mid, 'result': {'result': out}}

    return Handler


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Chrome/eklenti kapanınca açık uzun yoklama koparılır: beklenen durum, yığın dökme.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            return
        logger.warning('köprü isteği hatası', extra={'error': '%s: %s' % (type(exc).__name__, exc)})


_SERVER = None
STATE = BridgeState()


def start(port=DEFAULT_PORT):
    """Köprü sunucusunu arka planda başlatır. Port doluysa (ör. başka bir Chrome) sessizce atlar."""
    global _SERVER
    if _SERVER is not None:
        return _SERVER
    try:
        srv = BridgeServer(('127.0.0.1', port), _make_handler(STATE, port))
    except OSError as e:
        logger.warning('tarayıcı köprüsü başlatılamadı (port dolu?)', extra={'port': port, 'error': str(e)})
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name='ext-bridge', daemon=True).start()
    _SERVER = srv
    logger.info('tarayıcı köprüsü dinliyor', extra={'port': port})
    return srv


def status():
    return {'listening': _SERVER is not None, 'connected': STATE.connected(), 'tabs': len(STATE.tabs),
            'extension': STATE.ext_info.get('version', '')}
