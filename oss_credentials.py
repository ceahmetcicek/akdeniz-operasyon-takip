# -*- coding: utf-8 -*-
"""OSSFace giriş bilgileri: kullanıcı adı + şifre, Windows DPAPI ile şifreli saklanır.

- Şifre diske ASLA düz metin yazılmaz: Windows'un kullanıcıya bağlı şifrelemesi (DPAPI,
  `win32crypt.CryptProtectData`) ile korunur. Dosya başka bir Windows kullanıcısında veya
  başka bir bilgisayarda çözülemez.
- DPAPI yoksa (Windows dışı / pywin32 eksik) şifre KAYDEDİLMEZ; kullanıcı adı yine saklanır.
- Arayüze şifre hiçbir zaman geri gönderilmez; yalnız "kayıtlı mı" bilgisi gider.
- Dosya: <uygulama klasörü>/oss_credentials.json (.gitignore'da).
"""
import base64
import json
import os
from datetime import datetime

from app_paths import APP_DIR

CRED_FILE = os.path.join(APP_DIR, 'oss_credentials.json')
_ENTROPY = b'KesintiTakip/OSSFace/v1'


def _dpapi():
    try:
        import win32crypt  # pywin32
        return win32crypt
    except Exception:
        return None


def dpapi_available():
    return _dpapi() is not None


def _read():
    try:
        with open(CRED_FILE, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data):
    tmp = CRED_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CRED_FILE)


def status():
    """Arayüz için özet (şifre İÇERMEZ)."""
    d = _read()
    return {
        'username': d.get('username') or '',
        'has_password': bool(d.get('password_dpapi')),
        'saved_at': d.get('saved_at') or '',
        'secure_storage': dpapi_available(),
    }


def get_password():
    """Kayıtlı şifreyi çözer; yoksa / çözülemezse None."""
    blob = _read().get('password_dpapi')
    c = _dpapi()
    if not blob or c is None:
        return None
    try:
        _desc, raw = c.CryptUnprotectData(base64.b64decode(blob), _ENTROPY, None, None, 0)
        return raw.decode('utf-8')
    except Exception:
        return None


def get_username():
    return _read().get('username') or ''


def save(username, password=None):
    """Kullanıcı adını kaydeder; `password` verilirse (boş değilse) şifreli olarak değiştirir.

    Şifre boş bırakılırsa mevcut kayıtlı şifre KORUNUR (arayüzde şifreyi yeniden yazmadan
    yalnız kullanıcı adını düzeltmek için).
    """
    username = (username or '').strip()
    if not username:
        return {'success': False, 'error': 'Kullanıcı adı boş olamaz.'}
    d = _read()
    d['username'] = username
    if password:
        c = _dpapi()
        if c is None:
            return {'success': False,
                    'error': 'Şifre güvenli saklanamıyor (Windows DPAPI / pywin32 bulunamadı). '
                             'Şifre düz metin olarak kaydedilmez.'}
        blob = c.CryptProtectData(password.encode('utf-8'), 'KesintiTakip OSSFace', _ENTROPY, None, None, 0)
        d['password_dpapi'] = base64.b64encode(blob).decode('ascii')
    d['saved_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    _write(d)
    return {'success': True, **status()}


def clear():
    """Kayıtlı bilgileri tamamen siler."""
    try:
        os.remove(CRED_FILE)
    except FileNotFoundError:
        pass
    return {'success': True, **status()}
