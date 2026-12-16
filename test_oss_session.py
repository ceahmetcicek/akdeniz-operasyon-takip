# -*- coding: utf-8 -*-
"""Chrome'suz OSSFace oturumu testleri (ağsız; yerel sahte UniSSO sunucusu + yerel RSA anahtarı).

- Şifreleme biçimi: giriş sayfasının yaptığı gibi şifrelenen şifre, SUNUCU TARAFINDA (kendi özel
  anahtarımızla) çözülüp düz şifreye eşit mi? (00000001 ayracı + parçalar + sürüm dahil)
- Giriş akışı: pubkey → şifre → SMS iki faktör → kod → oturum + roarand.
- Yetkili istek roarand başlığını taşıyor mu; oturum düşünce is_logged_in False mı.
"""
import base64
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
except ImportError:
    # Uygulama bu pakete İHTİYAÇ DUYMAZ (saf Python şifreleme); yalnız bu test sunucu rolünde
    # anahtar üretip şifreyi geri çözmek için kullanır.
    print('SONUC: 0/0 PASS · atlandı (test için cryptography paketi yok; uygulama gerektirmez)')
    sys.exit(0)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

PASS = FAIL = 0
def check(name, got, exp):
    global PASS, FAIL
    if got == exp:
        PASS += 1; print('  OK  ', name)
    else:
        FAIL += 1; print('  FAIL', name, ':', repr(got), '!=', repr(exp))

# --- yerel 3072-bit anahtar (sunucu rolü) ---
KEY = rsa.generate_private_key(public_exponent=65537, key_size=3072)
PUB_PEM = KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
VERSION = 'v123abcd'

import oss_session as oss  # noqa: E402

# toBase64Str'ın tersi: özel base64 → hex (sunucunun yapacağı çözme)
_IDX = {c: i for i, c in enumerate(oss._B64)}
def _from_b64str(s):
    s = s.rstrip('=')
    bits = ''
    for ch in s:
        bits += format(_IDX[ch], '06b')
    # 12-bit gruplar → 3 hex; artanlar J()'nin tersine göre
    hex_out = ''
    i = 0
    while i + 12 <= len(bits):
        hex_out += format(int(bits[i:i + 12], 2), '03x')
        i += 12
    rem = len(bits) - i
    if rem == 6:
        hex_out += format(int(bits[i:i + 6], 2) >> 2, 'x')          # tek hex nibble (n<<2)
    elif rem >= 8:
        v6a = int(bits[i:i + 6], 2); v6b = int(bits[i + 6:i + 12].ljust(6, '0'), 2) if rem > 6 else 0
        hex_out += format((v6a << 2) | (v6b >> 4), '02x')           # iki hex nibble
    return hex_out

def server_decrypt(enc):
    """Sunucunun yapacağı çözme: sürümü ayır, parçaları çöz, birleştir, urldecode."""
    from urllib.parse import unquote
    assert enc.endswith(VERSION), 'sürüm eki yok'
    core = enc[:-len(VERSION)]
    oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA384()), algorithm=hashes.SHA384(), label=None)
    out = ''
    for seg in core.split('00000001'):
        h = _from_b64str(seg)
        if len(h) % 2:
            h = '0' + h
        ct = int(h, 16).to_bytes(384, 'big')
        out += KEY.decrypt(ct, oaep).decode('latin-1')
    return unquote(out)

print('--- şifreleme biçimi (sunucu tarafında çözülüyor) ---')
for label, pw in [('kısa', 'Omc!2026++'), ('türkçe', 'Şifreçğıöü123+**'),
                  ('uzun (çok parça)', 'A1b2C3d4+' * 40)]:
    enc = oss.encrypt_password(pw, PUB_PEM, VERSION)
    check('çözülen şifre = düz şifre [%s]' % label, server_decrypt(enc), pw)
    check('sürüm eki var [%s]' % label, enc.endswith(VERSION), True)
check('çok parçada 00000001 ayracı', '00000001' in oss.encrypt_password('x' * 600, PUB_PEM, VERSION), True)
check('nonce 32 hex haneye kadar', bool(re.fullmatch(r'[0-9a-f]{1,32}', oss._nonce())), True)
src = open(os.path.join(HERE, 'oss_session.py'), encoding='utf-8').read()
check('uygulama cryptography paketine bağlı DEĞİL', 'cryptography' in src, False)

# --- sahte UniSSO sunucusu ---
STATE = {'sms_sent': 0, 'step1': 0, 'step2': 0, 'bad_code': False, 'session_ok': True}
class H(BaseHTTPRequestHandler):
    def _send(self, obj, code=200, ck=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        if ck:
            self.send_header('Set-Cookie', ck)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        p = self.path.split('?')[0]
        if p == '/unisso/pubkey':
            self._send({'enableEncrypt': True, 'pubKey': PUB_PEM, 'version': VERSION,
                        'timeStamp': 1700000000000})
        elif p == '/unisso/verification-code':
            STATE['sms_sent'] += 1
            self._send({'retCode': 0, 'retrieveInterval': 60})
        elif p == '/unisess/v1/auth/session':
            self._send({'csrfToken': 'ROA-TOKEN-XYZ'} if STATE['session_ok'] else {}, ck='bspsession=abc; Path=/')
        elif p == '/unisess/v1/auth':
            self._send({'ok': True})
        else:
            self._send({'ok': True})
    def do_POST(self):
        p = self.path.split('?')[0]
        n = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(n) or b'{}')
        if p == '/unisso/v3/validateUser.action':
            if 'step=twoFactor' in self.path:
                STATE['step2'] += 1
                if STATE['bad_code'] or body.get('verifycode') != '482913':
                    return self._send({'errorCode': 1, 'errorMsg': 'Doğrulama kodu hatalı'})
                return self._send({'redirectURL': '/unisess/v1/auth?ticket=T-OK'})
            STATE['step1'] += 1
            # şifre gerçekten çözülebiliyor mu? (düz metin gelmemeli)
            try:
                server_decrypt(body.get('password', ''))
            except Exception:
                return self._send({'errorCode': 9, 'errorMsg': 'şifre çözülemedi'})
            return self._send({'twoFactorStatus': {'status': True, 'mode': 'sms', 'entity': '5***4567'}})
        self._send({'ok': True})
    def log_message(self, *a):
        pass

srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ['NO_PROXY'] = os.environ['no_proxy'] = '127.0.0.1,localhost'

print('--- giriş akışı (SMS iki faktör) ---')
sess = oss.OssSession(base='http://127.0.0.1:%d' % port)
r = sess.begin('microuser', 'Gizli+Sifre2026**')
check('begin → iki faktör', r['status'], 'need_2fa')
check('SMS modu/entity döner', (r.get('mode'), bool(r.get('entity'))), ('sms', True))
check('begin düz şifre GÖNDERMEDİ (sunucu çözebildi)', STATE['step1'], 1)
check('kod istenmeden SMS gitmedi', STATE['sms_sent'], 0)
sc = sess.send_code()
check('send_code başarılı', sc['status'], 'ok')
check('SMS gönderildi', STATE['sms_sent'], 1)
r = sess.verify('000000')
check('yanlış kod reddedilir', r['status'], 'error')
check('yanlış kodda oturum yok', sess.is_logged_in(), False)
r = sess.verify('482913')
check('doğru kod → giriş tamam', r['status'], 'ok')
check('roarand alındı', sess.roarand, 'ROA-TOKEN-XYZ')
check('is_logged_in True', sess.is_logged_in(), True)

print('--- yetkili istek roarand taşır ---')
seen = {}
class H2(H):
    def do_GET(self):
        if self.path.split('?')[0] == '/rest/fmwebsite/v1/commands':
            seen['roarand'] = self.headers.get('roarand')
            return self._send({'ok': True})
        super().do_GET()
srv.RequestHandlerClass = H2
sess.request('GET', '/rest/fmwebsite/v1/commands?cmd=8100')
check('istek roarand başlığı taşır', seen.get('roarand'), 'ROA-TOKEN-XYZ')

print('--- oturum düşerse ---')
STATE['session_ok'] = False
check('oturum düşünce is_logged_in False', sess.is_logged_in(), False)
sess.logout()
check('logout sonrası roarand yok', sess.roarand, None)

print('--- enableEncrypt kapalı ---')
class H3(H):
    def do_GET(self):
        if self.path.split('?')[0] == '/unisso/pubkey':
            return self._send({'enableEncrypt': False})
        super().do_GET()
srv.RequestHandlerClass = H3
STATE['session_ok'] = True
plain_seen = {}
class H4(H3):
    def do_POST(self):
        p = self.path.split('?')[0]
        if p == '/unisso/v3/validateUser.action' and 'step=twoFactor' not in self.path:
            n = int(self.headers.get('Content-Length', 0))
            plain_seen['pw'] = json.loads(self.rfile.read(n) or b'{}').get('password')
            return self._send({'twoFactorStatus': {'status': True, 'mode': 'sms', 'entity': 'x'}})
        super().do_POST()
srv.RequestHandlerClass = H4
s2 = oss.OssSession(base='http://127.0.0.1:%d' % port)
s2.begin('u', 'DUZ-SIFRE')
check('enableEncrypt kapalı → şifre düz gönderilir', plain_seen.get('pw'), 'DUZ-SIFRE')

srv.shutdown()
print('\nSONUC: %d/%d PASS' % (PASS, PASS + FAIL) if not FAIL else '\nSONUC: %d FAIL (%d pass)' % (FAIL, PASS))
sys.exit(1 if FAIL else 0)
