# -*- coding: utf-8 -*-
"""OSSFace oturumu — Chrome'suz giriş ve REST erişimi.

Giriş sayfasının (UniSSO) kendi akışını `requests.Session` ile birebir yürütür; tarayıcı
AÇILMAZ. Şifre sunucunun açık anahtarıyla RSA-OAEP(SHA-384) ile şifrelenir (giriş sayfasının
yaptığı gibi), SMS iki faktör adımı kullanıcıdan kod ister. Chrome yolu bu modülden tamamen
bağımsızdır; kullanıcı yalnız "tarayıcısız giriş" seçtiğinde devreye girer.

Akış:
  1) begin(user, pwd):  GET /unisso/pubkey → şifreyi şifrele → POST /unisso/v3/validateUser.action
                        → sunucu "iki faktör gerekli" derse (need_2fa) SMS adımına geçilir
  2) send_code():       GET /unisso/verification-code  (telefona SMS gönderir)
  3) verify(code):      POST .../validateUser.action?...&step=twoFactor → ticket → oturum çerezleri
  4) roarand:           GET /unisess/v1/auth/session → csrfToken  (alarm REST çağrılarında kullanılır)

Oturum düşerse `is_logged_in()` False döner; arayüz yeniden giriş ister.
"""
import os
import re
import secrets
import threading
import time

import requests
import urllib3

urllib3.disable_warnings()

# UniSSO base64 alfabesi (giriş sayfasının toBase64Str'ı ile aynı; standart base64 değil —
# hex akışını 12 bit gruplayarak kodlar, sunucu bunu bu biçimde bekler).
_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _to_b64str(hex_str):
    """Giriş sayfasının toBase64Str(J) fonksiyonunun birebir eşi (hex → özel base64)."""
    out = []
    r = 0
    n = len(hex_str)
    while r + 3 <= n:
        v = int(hex_str[r:r + 3], 16)
        out.append(_B64[v >> 6]); out.append(_B64[v & 63])
        r += 3
    rem = n - r
    if rem == 1:
        out.append(_B64[int(hex_str[r:r + 1], 16) << 2])
    elif rem == 2:
        v = int(hex_str[r:r + 2], 16)
        out.append(_B64[v >> 2]); out.append(_B64[(v & 3) << 4])
    s = ''.join(out)
    while len(s) % 4:
        s += '='
    return s


def _nonce():
    """Giriş sayfasının h()'si: 16 rastgele bayt, her biri sıfır-dolgusuz hex, bitişik."""
    return ''.join(format(b, 'x') for b in secrets.token_bytes(16))


def encrypt_password(password, pub_key_pem, version):
    """Şifreyi giriş sayfasıyla AYNI biçimde şifreler.

    encodeURIComponent → 270 karakterlik parçalar → her parça RSA-OAEP(SHA-384) → hex →
    özel base64; parçalar '00000001' ile birleşir, sona anahtar sürümü eklenir.
    Ek paket gerektirmez (saf Python: hashlib + pow).
    """
    from urllib.parse import quote
    n, e = _parse_pubkey(pub_key_pem)
    enc = quote(password, safe="!~*'()-_.")
    parts = []
    for c in range(0, len(enc), 270):
        ct = _rsa_oaep_sha384(enc[c:c + 270].encode('latin-1'), n, e)
        h = format(int.from_bytes(ct, 'big'), 'x')
        if len(h) % 2:
            h = '0' + h
        parts.append(_to_b64str(h))
    return '00000001'.join(parts) + (version or '')


# ---- saf Python RSA (yalnız açık anahtarla şifreleme) ----
def _der_read(buf, pos):
    """DER: (etiket, içerik_başı, içerik_sonu)"""
    tag = buf[pos]
    ln = buf[pos + 1]
    pos += 2
    if ln & 0x80:
        nb = ln & 0x7F
        ln = int.from_bytes(buf[pos:pos + nb], 'big')
        pos += nb
    return tag, pos, pos + ln


def _parse_pubkey(pub):
    """PEM / çıplak base64 SubjectPublicKeyInfo (ya da PKCS#1) → (n, e)."""
    import base64 as _b64
    p = re.sub(r'-----[^-]+-----', '', pub or '')
    der = _b64.b64decode(re.sub(r'\s+', '', p))
    tag, s, _ = _der_read(der, 0)                 # SEQUENCE
    t2, s2, e2 = _der_read(der, s)
    if t2 == 0x30:                                # SPKI: AlgorithmIdentifier, sonra BIT STRING
        t3, s3, e3 = _der_read(der, e2)
        if t3 != 0x03:
            raise ValueError('beklenmeyen açık anahtar biçimi')
        inner = der[s3 + 1:e3]                    # kullanılmayan-bit baytını atla
        _, si, _ = _der_read(inner, 0)
        tn, sn, en = _der_read(inner, si)
        te, se, ee = _der_read(inner, en)
        return int.from_bytes(inner[sn:en], 'big'), int.from_bytes(inner[se:ee], 'big')
    if t2 == 0x02:                                # PKCS#1 RSAPublicKey
        te, se, ee = _der_read(der, e2)
        return int.from_bytes(der[s2:e2], 'big'), int.from_bytes(der[se:ee], 'big')
    raise ValueError('beklenmeyen açık anahtar biçimi')


def _mgf1(seed, length):
    import hashlib
    out = b''
    c = 0
    while len(out) < length:
        out += hashlib.sha384(seed + c.to_bytes(4, 'big')).digest()
        c += 1
    return out[:length]


def _rsa_oaep_sha384(msg, n, e):
    """RFC 8017 RSAES-OAEP (SHA-384, MGF1-SHA-384, boş etiket)."""
    import hashlib
    k = (n.bit_length() + 7) // 8
    h_len = 48
    if len(msg) > k - 2 * h_len - 2:
        raise ValueError('mesaj RSA anahtarı için çok uzun')
    l_hash = hashlib.sha384(b'').digest()
    db = l_hash + b'\x00' * (k - len(msg) - 2 * h_len - 2) + b'\x01' + msg
    seed = secrets.token_bytes(h_len)
    masked_db = bytes(a ^ b for a, b in zip(db, _mgf1(seed, k - h_len - 1)))
    masked_seed = bytes(a ^ b for a, b in zip(seed, _mgf1(masked_db, h_len)))
    em = b'\x00' + masked_seed + masked_db
    return pow(int.from_bytes(em, 'big'), e, n).to_bytes(k, 'big')


class OssSession:
    BASE = os.environ.get('KT_OSS_BASE') or 'https://192.0.2.10:31943'
    SERVICE = '/ossfacewebsite/index.html'

    def __init__(self, base=None):
        if base:
            self.BASE = base
        self.s = requests.Session()
        self.s.verify = False
        self.s.headers.update({
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) KesintiTakip',
        })
        self._lock = threading.Lock()
        self._roarand = None
        self._service = None
        self._username = None
        self.two_factor = None      # {'mode':..., 'entity':...} — SMS beklerken dolu

    # ---- yardımcılar ----
    def _url(self, path):
        return self.BASE + path

    def _service_query(self):
        # Giriş sayfası service parametresini unisess/v1/auth'a yönlendirir.
        from urllib.parse import quote
        inner = quote(self.SERVICE, safe='')
        return '/unisess/v1/auth?service=' + inner

    # ---- 1) kullanıcı adı + şifre ----
    def begin(self, username, password):
        """Şifreyi şifreleyip gönderir. Dönüş:
           {'status':'need_2fa', 'mode':..., 'entity':...}  → send_code() çağır
           {'status':'ok'}                                   → zaten giriş tamam (2FA yok)
           {'status':'error', 'error':...}
        """
        with self._lock:
            self._username = username
            try:
                pk = self.s.get(self._url('/unisso/pubkey'), timeout=15).json()
            except Exception as e:
                return {'status': 'error', 'error': 'pubkey alınamadı: %s' % e}
            enc = password
            if pk.get('enableEncrypt'):
                try:
                    enc = encrypt_password(password, pk.get('pubKey'), pk.get('version') or '')
                except Exception as e:
                    return {'status': 'error', 'error': 'şifre şifrelenemedi: %s' % e}
            svc = self._service_query()
            self._service = svc
            ts = str(pk.get('timeStamp') or int(time.time() * 1000))
            q = ('/unisso/v3/validateUser.action?service=%s&decision=1&timeStamp=%s&nonce=%s'
                 % (requests.utils.quote(svc, safe=''), ts, _nonce()))
            body = {'organizationName': '', 'username': username, 'password': enc,
                    'verifycode': '', 'multiRegionName': ''}
            try:
                r = self.s.post(self._url(q), json=body, timeout=20)
                data = r.json() if r.content else {}
            except Exception as e:
                return {'status': 'error', 'error': 'giriş isteği başarısız: %s' % e}
            if data.get('errorCode') or data.get('errorMsg'):
                return {'status': 'error', 'error': data.get('errorMsg') or ('hata %s' % data.get('errorCode'))}
            tfs = data.get('twoFactorStatus') or {}
            if tfs.get('status'):
                self.two_factor = {'mode': tfs.get('mode'), 'entity': tfs.get('entity')}
                return {'status': 'need_2fa', **self.two_factor}
            # 2FA yoksa doğrudan oturum (redirectURL izlendi)
            if data.get('redirectURL'):
                self._follow_redirect(data['redirectURL'])
            return self._finish()

    # ---- 2) SMS gönder ----
    def send_code(self):
        try:
            r = self.s.get(self._url('/unisso/verification-code'), timeout=15)
            d = r.json() if r.content else {}
            return {'status': 'ok', 'retCode': d.get('retCode'),
                    'interval': d.get('retrieveInterval')}
        except Exception as e:
            return {'status': 'error', 'error': 'SMS gönderilemedi: %s' % e}

    # ---- 3) SMS kodunu doğrula ----
    def verify(self, code):
        with self._lock:
            svc = self._service or self._service_query()
            q = ('/unisso/v3/validateUser.action?service=%s&decision=1&step=twoFactor'
                 '&timeStamp=%s&nonce=%s'
                 % (requests.utils.quote(svc, safe=''), str(int(time.time() * 1000)), _nonce()))
            body = {'username': self._username, 'password': '',
                    'verifycode': str(code).strip(), 'scene': ''}
            try:
                r = self.s.post(self._url(q), json=body, timeout=20)
                data = r.json() if r.content else {}
            except Exception as e:
                return {'status': 'error', 'error': 'kod doğrulanamadı: %s' % e}
            if data.get('errorCode') or data.get('errorMsg'):
                return {'status': 'error', 'error': data.get('errorMsg') or ('hata %s' % data.get('errorCode'))}
            if data.get('redirectURL'):
                self._follow_redirect(data['redirectURL'])
            self.two_factor = None
            return self._finish()

    # ---- oturum kurma ----
    def _follow_redirect(self, url):
        if url.startswith('/'):
            url = self.BASE + url
        try:
            self.s.get(url, timeout=20, allow_redirects=True)
        except Exception:
            pass

    def _finish(self):
        # Oturum sayfasını açıp roarand (csrfToken) al
        if not self._refresh_roarand():
            return {'status': 'error', 'error': 'oturum kurulamadı (roarand alınamadı)'}
        return {'status': 'ok'}

    def _refresh_roarand(self):
        try:
            r = self.s.get(self._url('/unisess/v1/auth/session'), timeout=15)
            d = r.json() if r.content else {}
            tok = d.get('csrfToken')
            if tok:
                self._roarand = tok
                return True
        except Exception:
            pass
        return False

    # ---- durum + yetkili istek ----
    def is_logged_in(self):
        return bool(self._roarand) and self._refresh_roarand()

    @property
    def roarand(self):
        return self._roarand

    def request(self, method, path, **kw):
        """roarand başlığıyla yetkili REST isteği. 401/403 → oturum düşmüş sayılır."""
        headers = dict(kw.pop('headers', {}))
        if self._roarand:
            headers['roarand'] = self._roarand
        headers.setdefault('X-Requested-With', 'XMLHttpRequest')
        url = path if path.startswith('http') else self._url(path)
        return self.s.request(method, url, headers=headers, timeout=kw.pop('timeout', 20), **kw)

    def logout(self):
        self._roarand = None
        self.two_factor = None
        try:
            self.s.cookies.clear()
        except Exception:
            pass
