# -*- coding: utf-8 -*-
"""OSSFace giriş bilgisi saklama testleri (ağsız; DPAPI sahte modülle taklit edilir)."""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

# Sahte win32crypt: "şifreleme" = baytları ters çevir + başlık (gerçek DPAPI Windows'ta)
fake = types.ModuleType('win32crypt')
fake.CryptProtectData = lambda data, desc, ent, *a: b'DP1' + ent + data[::-1]
def _unprotect(blob, ent, *a):
    assert blob.startswith(b'DP1' + ent), 'entropi uyuşmuyor'
    return ('desc', blob[len(b'DP1' + ent):][::-1])
fake.CryptUnprotectData = _unprotect
sys.modules['win32crypt'] = fake

import oss_credentials as oc  # noqa: E402

PASS = FAIL = 0
def check(name, got, exp):
    global PASS, FAIL
    if got == exp:
        PASS += 1; print('  OK  ', name)
    else:
        FAIL += 1; print('  FAIL', name, ':', repr(got), '!=', repr(exp))

tmp = tempfile.mkdtemp()
oc.CRED_FILE = os.path.join(tmp, 'oss_credentials.json')

print('--- boş durum ---')
st = oc.status()
check('kullanıcı yok', st['username'], '')
check('şifre yok', st['has_password'], False)
check('DPAPI var (sahte)', st['secure_storage'], True)
check('şifre okunamaz', oc.get_password(), None)

print('--- kaydet ---')
r = oc.save('  kullanici1 ', 'Gizli+Sifre**')
check('kayıt başarılı', r['success'], True)
check('kullanıcı adı kırpılır', oc.get_username(), 'kullanici1')
check('şifre geri çözülür', oc.get_password(), 'Gizli+Sifre**')
raw = open(oc.CRED_FILE, encoding='utf-8').read()
check('dosyada düz şifre YOK', 'Gizli+Sifre**' in raw, False)
check('status şifre içermez', 'Gizli' in repr(oc.status()), False)
check('kayıt zamanı yazıldı', bool(oc.status()['saved_at']), True)

print('--- şifre boş bırakılınca korunur ---')
oc.save('kullanici2', '')
check('kullanıcı değişti', oc.get_username(), 'kullanici2')
check('şifre korundu', oc.get_password(), 'Gizli+Sifre**')

print('--- şifre değişir ---')
oc.save('kullanici2', 'Yeni2027!')
check('yeni şifre', oc.get_password(), 'Yeni2027!')

print('--- hatalı girdi ---')
check('boş kullanıcı reddedilir', oc.save('   ', 'x')['success'], False)
check('önceki kayıt bozulmadı', oc.get_password(), 'Yeni2027!')

print('--- DPAPI yoksa şifre kaydedilmez ---')
saved = sys.modules.pop('win32crypt')
orig = oc._dpapi
oc._dpapi = lambda: None
r = oc.save('kullanici3', 'duz-metin-olmamali')
check('kayıt reddedildi', r['success'], False)
check('dosyada düz şifre yok', 'duz-metin-olmamali' in open(oc.CRED_FILE, encoding='utf-8').read(), False)
check('secure_storage False', oc.status()['secure_storage'], False)
oc._dpapi = orig
sys.modules['win32crypt'] = saved

print('--- bozuk dosya ---')
with open(oc.CRED_FILE, 'w', encoding='utf-8') as f:
    f.write('{bozuk')
check('bozuk dosyada çökmez', oc.status()['username'], '')

print('--- sil ---')
oc.save('kullanici4', 'abc')
oc.clear()
check('dosya silindi', os.path.exists(oc.CRED_FILE), False)
check('ikinci silme hata vermez', oc.clear()['success'], True)

print('--- Api uçları ---')
import api_oss  # noqa: E402
api = api_oss.OssMixin()
check('Api: kaydet', api.oss_save_credentials({'username': 'u', 'password': 'p1'})['success'], True)
g = api.oss_get_credentials()
check('Api: okuma şifre döndürmez', 'p1' in repr(g), False)
check('Api: has_password', g['has_password'], True)
check('Api: sil', api.oss_clear_credentials()['success'], True)

print('--- arayüz kancaları ---')
html = open(os.path.join(HERE, 'index.html'), encoding='utf-8').read()
js = open(os.path.join(HERE, 'src', 'app.js'), encoding='utf-8').read()
for i in ('oss-username', 'oss-password', 'oss-cred-status', 'oss-save-btn'):
    check('index.html #' + i, 'id="%s"' % i in html, True)
for fn in ('loadOssCredentials', 'saveOssCredentials', 'clearOssCredentials'):
    check('app.js ' + fn, ('function %s' % fn) in js, True)
check('ayarlar açılınca yüklenir', 'loadOssCredentials();' in js, True)
check('şifre alanı type=password', 'type="password" id="oss-password"' in html, True)
import app  # noqa: E402
for m in ('oss_get_credentials', 'oss_save_credentials', 'oss_clear_credentials'):
    check('app.Api.' + m, callable(getattr(app.Api, m, None)), True)

print('\nSONUC: %d/%d PASS' % (PASS, PASS + FAIL) if not FAIL else '\nSONUC: %d FAIL (%d pass)' % (FAIL, PASS))
sys.exit(1 if FAIL else 0)
