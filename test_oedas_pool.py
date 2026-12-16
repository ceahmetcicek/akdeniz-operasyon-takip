# -*- coding: utf-8 -*-
"""OEDAŞ ısıtma oturumu havuzu: ağsız davranış kilidi (sahte requests).

Kilitlenen davranışlar:
- Soğuk çekim: kendi oturumunu ısıtır (1 GET) + 1 POST → oturum havuza konur.
- Sıcak çekim: ısıtma GET'i YAPILMADAN havuzdan alınıp kullanılır (POST gider).
- Bayat havuz girdisi (TTL aşımı) kullanılmaz, taze oturum açılır.
- Havuz oturumu 200 dışı dönerse BİR kez tazelenip yeniden denenir.
- Tazeleyip de düzelmezse boş döner (eski davranış) ve havuz kirletilmez.
- Toplu çekimde havuz doluysa hiç ısıtma GET'i yapılmaz.
"""
import os
import sys
import time

# Windows konsolu cp1254 olduğu için çıktıyı UTF-8'e çevir (diğer paketlerle aynı desen).
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

from datetime import datetime  # noqa: E402
import requests as real_requests  # noqa: E402
import outage_sources  # noqa: E402

PASS = FAIL = 0


def check(name, got, exp):
    global PASS, FAIL
    if got == exp:
        PASS += 1
        print('  OK  ', name)
    else:
        FAIL += 1
        print('  FAIL', name, ':', repr(got), '!=', repr(exp))


# ---- sahte ağ katmanı -------------------------------------------------------
NOW = datetime.now()
AYLAR = ['', 'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
         'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık']
ITEM = ('<li id="ctl00_ContentPlaceHolder1_GrdInterruption_ctl02">'
        f'<b>{NOW.day:02d} {AYLAR[NOW.month]} {NOW.year} 10:00 - '
        f'{NOW.day:02d} {AYLAR[NOW.month]} {NOW.year} 13:00</b>'
        '<p>Test kesintisi</p></li>')
WARM_HTML = ('<html><body>'
             '<input type="hidden" id="__VIEWSTATE" value="VS-cold" />'
             '<input type="hidden" id="__VIEWSTATEGENERATOR" value="VSG" /></body></html>')
RESULT_HTML = ('<html><div id="ctl00_ContentPlaceHolder1_GrdInterruption">'
               + ITEM + '</div></html>')


class FakeResp:
    def __init__(self, status, text):
        self.status_code = status
        self.text = text
        self.content = text.encode('utf-8')
        self.cookies = {}
        self.encoding = 'utf-8'


class FakeSession:
    def __init__(self, fail_posts=0):
        self.get_count = 0
        self.post_count = 0
        self.fail_posts = fail_posts

    def get(self, url, headers=None, verify=None, timeout=None):
        self.get_count += 1
        return FakeResp(200, WARM_HTML)

    def post(self, url, data=None, headers=None, verify=None, timeout=None):
        self.post_count += 1
        if self.fail_posts > 0:
            self.fail_posts -= 1
            return FakeResp(500, 'sunucu hatasi')
        return FakeResp(200, RESULT_HTML)


class FakeNS:
    """outage_sources.requests yerine geçen sahte modül yüzü."""
    exceptions = real_requests.exceptions

    def __init__(self):
        self.sessions = []

    def Session(self):
        s = FakeSession()
        self.sessions.append(s)
        return s

    @staticmethod
    def get(url, headers=None, verify=None, timeout=None):
        return FakeResp(200, WARM_HTML)


def reset_pool():
    with outage_sources._OEDAS_POOL_LOCK:
        outage_sources._OEDAS_POOL.clear()


_orig_requests = outage_sources.requests
fake = FakeNS()
outage_sources.requests = fake
try:
    print('--- soğuk çekim: ısıt + POST, oturum havuza ---')
    reset_pool()
    r1 = outage_sources.fetch_oedas_district(None, None, '162', 'Merkez')
    check('soğuk çekim kayıt döndü', len(r1), 1)
    check('soğuk çekim 1 ısıtma GET', fake.sessions[0].get_count, 1)
    check('soğuk çekim 1 POST', fake.sessions[0].post_count, 1)
    check('oturum havuza kondu', outage_sources._oedas_pool_size(), 1)

    print('--- sıcak çekim: ısıtma GET\'i YOK ---')
    r2 = outage_sources.fetch_oedas_district(None, None, '162', 'Merkez')
    check('sıcak çekim aynı sonucu döndü', len(r2), 1)
    check('yeni oturum AÇILMADI', len(fake.sessions), 1)
    check('ısıtma GET\'i TEKRARLANMADI', fake.sessions[0].get_count, 1)
    check('sıcak çekimde POST yapıldı', fake.sessions[0].post_count, 2)
    check('oturum havuza geri kondu', outage_sources._oedas_pool_size(), 1)

    print('--- TTL: bayat havuz girdisi kullanılmaz ---')
    reset_pool()
    s_bayat = FakeSession()
    with outage_sources._OEDAS_POOL_LOCK:
        outage_sources._OEDAS_POOL.append(
            (s_bayat, 'VS-bayat', 'VSG', time.time() - outage_sources._OEDAS_POOL_TTL - 60))
    r3 = outage_sources.fetch_oedas_district(None, None, '162', 'Merkez')
    check('bayat girdiyle POST yapılmadı', s_bayat.post_count, 0)
    check('bayat girdi taze oturumla değiştirildi', fake.sessions[-1].get_count, 1)
    check('çekim yine de başarılı', len(r3), 1)

    print('--- havuz oturumu 500: bir kez tazelenip kurtarılır ---')
    reset_pool()
    s_500 = FakeSession(fail_posts=1)
    outage_sources._oedas_pool_put(s_500, 'VS-eski', 'VSG-eski')
    r4 = outage_sources.fetch_oedas_district(None, None, '162', 'Merkez')
    check('500 sonrası tazeleyip kurtardı', len(r4), 1)
    check('kurtarma 1 ısıtma GET kullandı', s_500.get_count, 1)
    check('kurtarma sonrası toplam 2 POST', s_500.post_count, 2)
    check('kurtarılan oturum havuza döndü', outage_sources._oedas_pool_size(), 1)

    print('--- 500 ısrar ederse: boş döner, havuz kirlenmez ---')
    reset_pool()
    s_bad = FakeSession(fail_posts=9)
    outage_sources._oedas_pool_put(s_bad, 'VS-eski2', 'VSG-eski2')
    r5 = outage_sources.fetch_oedas_district(None, None, '162', 'Merkez')
    check('ısrar eden 500 → boş liste (eski davranış)', r5, [])
    check('havuz kirletilmedi', outage_sources._oedas_pool_size(), 0)

    print('--- toplu çekim: dolu havuzda ısıtma GET\'i yok ---')
    reset_pool()
    fake2 = FakeNS()
    outage_sources.requests = fake2
    # Havuzu elle 2 (taze) oturumla doldur: toplu çekim bunları almalı,
    # hiç yeni oturum açmamalı ve hiç ısıtma GET'i yapmamalı.
    sA, sB = FakeSession(), FakeSession()
    outage_sources._oedas_pool_put(sA, 'VS-A', 'VSG-A')
    outage_sources._oedas_pool_put(sB, 'VS-B', 'VSG-B')
    r6 = outage_sources.fetch_all_oedas_outages(target_districts=['Merkez', 'Dinar'])
    check('toplu çekim 2 ilçe', len(r6), 2)
    check('toplu çekimde yeni oturum AÇILMADI', len(fake2.sessions), 0)
    check('toplu çekimde ısıtma GET\'i YOK', sA.get_count + sB.get_count, 0)
    check('toplu çekim POST attı', sA.post_count + sB.post_count, 2)
    check('toplu çekim sonrası havuz yine 2', outage_sources._oedas_pool_size(), 2)
finally:
    outage_sources.requests = _orig_requests
    reset_pool()

print('\nSONUC: %d/%d PASS' % (PASS, PASS + FAIL) if not FAIL else '\nSONUC: %d FAIL (%d pass)' % (FAIL, PASS))
sys.exit(1 if FAIL else 0)
