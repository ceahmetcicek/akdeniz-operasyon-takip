# -*- coding: utf-8 -*-
"""Doğrulama: Telegram bot katmanı (tamamen çevrimdışı).

Kapsam:
  • komut çözümleme: mains / tarih+il / ilçe / göreli tarih / yardım / durum
  • analyze() çıktısı filtreleme (il, ilçe, tarih) + sıralama + kırpma
  • mesaj biçimlendirme (mains, planlı, jeneratör, omc) + 4096 karakter bölme
  • bot döngüsü: yoklama, offset, izinli sohbet listesi, handler hatası
  • app.py entegrasyonu: ayar okuma/kaydetme, komut yönlendirme (ağsız stub)
Testler ağa veya Telegram token'ına ihtiyaç duymaz.
"""
import datetime as dt
import json
import os
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import telegram_bot as tb
import app as appmod

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)


TODAY = dt.date(2026, 10, 8)          # perşembe
# --- 1) Komut çözümleme ------------------------------------------------------
cases = [
    ('mains', 'mains', None, None),
    ('MAINS ALARMI', 'mains', None, None),
    ('şebeke alarmı', 'mains', None, None),
    ('antalya 12.10.2026', 'planned', 'ANTALYA', '2026-10-12'),
    ('12.10.2026 konya', 'planned', 'KONYA', '2026-10-12'),
    ('12/10/2026 ankara', 'planned', 'ANKARA', '2026-10-12'),
    ('2026-10-12 bursa', 'planned', 'BURSA', '2026-10-12'),
    ('yarın antalya', 'planned', 'ANTALYA', '2026-10-09'),
    ('bugün konya', 'planned', 'KONYA', '2026-10-08'),
    ('cuma antalya', 'planned', 'ANTALYA', '2026-10-09'),
    ('pazartesi antalya', 'planned', 'ANTALYA', '2026-10-12'),
    ('afyon', 'planned', 'AFYONKARAHISAR', None),
    # Türkçe hâl ekleri: 'afyonda' da Afyon sayılmalı (aksi hâlde tüm iller listelenirdi)
    ('afyonda', 'planned', 'AFYONKARAHISAR', None),
    ("afyon'da 12.10.2026", 'planned', 'AFYONKARAHISAR', '2026-10-12'),
    ('afyondaki kesintiler', 'planned', 'AFYONKARAHISAR', None),
    ('konyada yarın', 'planned', 'KONYA', '2026-10-09'),
    ('afyonkarahisarda', 'planned', 'AFYONKARAHISAR', None),
    ('12.10.2026', 'planned', None, '2026-10-12'),
    ('/yardim', 'help', None, None),
    ('/durum', 'status', None, None),
    ('jeneratör', 'generators', None, None),
    ('omc', 'omc', None, None),
    ('asdfgh', 'unknown', None, None),
]
ok = True
for text, intent, il, tarih in cases:
    got = tb.parse_command(text, today=TODAY)
    good = (got['intent'] == intent and got.get('il') == il and got.get('tarih') == tarih)
    if not good:
        ok = False
        print(f"   beklenen={intent}/{il}/{tarih} gelen={got}")
check(f"T1 komut çözümleme ({len(cases)} vaka)", ok)

# il adı kanonik çözümleme + bilinen ilçe il sanılmaz
check("T1b kanonik il (AFYON → AFYONKARAHISAR, KARAMAN tam)",
      tb.canonical_province('AFYON') == 'AFYONKARAHISAR'
      and tb.canonical_province('karaman') == 'KARAMAN'
      and tb.canonical_province('bilinmeyenil') == '',
      f"{tb.canonical_province('AFYON')}/{tb.canonical_province('karaman')}")
got_avoid = tb.parse_command('manavgat yarın', known_districts=['Manavgat'], today=TODAY)
check("T1c ilçe adı il sanılmaz (manavgat → ilce, il boş)",
      got_avoid['intent'] == 'planned' and got_avoid.get('il') is None
      and got_avoid.get('ilce') == 'Manavgat', f"{got_avoid}")

# ilçe tanıma
districts = ['Manavgat', 'Alanya', 'Merkez', 'Karatay']
got = tb.parse_command('yarın manavgat', known_districts=districts, today=TODAY)
check("T2 ilçe tanıma (manavgat → MANAVGAT)",
      got['intent'] == 'planned' and got.get('ilce') == 'Manavgat' and got.get('tarih') == '2026-10-09',
      f"{got}")
got2 = tb.parse_command('12.10.2026 manavgat antalya', known_districts=districts, today=TODAY)
check("T3 il + ilçe birlikte",
      got2.get('il') == 'ANTALYA' and got2.get('ilce') == 'Manavgat' and got2.get('tarih') == '2026-10-12',
      f"{got2}")
got3 = tb.parse_command('manavgat', known_districts=districts, today=TODAY)
check("T4 sadece ilçe (tarih yok)", got3['intent'] == 'planned' and got3.get('ilce') == 'Manavgat'
      and got3.get('tarih') is None, f"{got3}")
got4 = tb.parse_command('planlı kesinti olan sahalar', known_districts=districts, today=TODAY)
check("T5 genel kelimeler ilçe sayılmaz", got4['intent'] == 'unknown', f"{got4}")

# geçersiz tarih
check("T6 geçersiz tarih (32.13.2026) → None", tb.parse_date_token('32.13.2026', today=TODAY) is None)
check("T7 tarih biçimleri", tb.parse_date_token('12.10', today=TODAY) == '2026-10-12'
      and tb.parse_date_token('2026-10-12', today=TODAY) == '2026-10-12'
      and tb.to_iso_date('12.10.2026 09:00') == '2026-10-12')

# --- 2) analyze çıktısı filtreleme ------------------------------------------
ANALYZE = {
    'success': True,
    'data': {
        'matched': [
            {'saha': 'B07_E3085_ManavgatGiris_SVAT_GES', 'il': 'ANTALYA', 'ilce': 'MANAVGAT',
             'mahalle': 'SARILAR', 'tarih': '2026-10-12', 'baslangic': '09:00-12:00', 'neden': 'Bakım'},
            {'saha': 'B07_V1642_MANAVGAT_OYMAPINAR_OD', 'il': 'ANTALYA', 'ilce': 'MANAVGAT',
             'mahalle': 'OYMAPINAR', 'tarih': '2026-10-12', 'baslangic': '08:00-10:00', 'neden': 'Bakım'},
            {'saha': 'B07_K4803_ManavgatCity_SVA', 'il': 'ANTALYA', 'ilce': 'MANAVGAT',
             'mahalle': 'MERKEZ', 'tarih': '2026-10-13', 'baslangic': '10:00-11:00', 'neden': 'Bakım'},
            {'saha': 'B42_A4895_IlginGirisi_SVAAC', 'il': 'KONYA', 'ilce': 'ILGIN',
             'mahalle': 'ILGIN', 'tarih': '2026-10-12', 'baslangic': '13:00-15:00', 'neden': 'Bakım'},
        ]
    }
}
f1 = tb.filter_planned_records(ANALYZE, il='ANTALYA', tarih='2026-10-12')
check("T8 il+tarih filtresi (2 kayıt)",
      f1['total'] == 2 and [r['saha'] for r in f1['records']] ==
      ['B07_V1642_MANAVGAT_OYMAPINAR_OD', 'B07_E3085_ManavgatGiris_SVAT_GES'],
      f"{[r['saha'] for r in f1['records']]}")
f2 = tb.filter_planned_records(ANALYZE, il='KONYA', tarih='2026-10-12')
check("T9 il eşleşmesi (KONYA)", f2['total'] == 1 and f2['records'][0]['saha'].startswith('B42_'), f"{f2['total']}")
f3 = tb.filter_planned_records(ANALYZE, ilce='MANAVGAT', tarih='2026-10-12')
check("T10 ilçe filtresi (MANAVGAT, 2 kayıt)",
      f3['total'] == 2 and all(r['ilce'] == 'MANAVGAT' for r in f3['records']), f"{f3['total']}")
f4 = tb.filter_planned_records(ANALYZE, il='ANTALYA')
check("T11 yalnız il filtresi (3 kayıt)", f4['total'] == 3, f"{f4['total']}")
f5 = tb.filter_planned_records(ANALYZE, il='ANTALYA', tarih='2026-10-12', limit=1)
check("T12 kırpma (limit=1, truncated)", f5['total'] == 2 and len(f5['records']) == 1 and f5['truncated'])
f6 = tb.filter_planned_records(ANALYZE, il='ANTALYA', tarih='2026-11-01')
check("T13 boş sonuç", f6['total'] == 0 and f6['records'] == [])

# --- 3) Biçimlendirme --------------------------------------------------------
mains_res = {
    'success': True, 'source': 'Chrome (OWS)', 'count': 2,
    'items': [
        {'name': 'B07_E3085_ManavgatGiris_SVAT_GES', 'alarmType': 'Mains Failure', 'time': '14:02'},
        {'name': 'B07_V1642_MANAVGAT_OYMAPINAR_OD', 'alarmType': 'AC Mains Input', 'time': '14:20'},
    ],
}
msg = tb.format_mains_message(mains_res, note_by_site={'B07_E3085_MANAVGATGIRIS_SVAT_GES': '📅 Planlı kesinti · 09:00-12:00'},
                              now=dt.datetime(2026, 10, 8, 14, 30))
check("T14 mains mesajı (başlık + 2 satır + not)",
      'MAINS (ŞEBEKE) ALARMI — 2 saha' in msg and '1) B07_E3085' in msg and '2) B07_V1642' in msg
      and '📅 Planlı kesinti' in msg and '14:02' in msg, msg.split('\n')[0])
check("T14b mains mesajında kaynak satırı yok",
      'Kaynak' not in msg and 'Chrome' not in msg and '08.10.2026 14:30' in msg,
      msg.split('\n')[0])
# tek çeşit alarm varsa satırlarda tekrarlanmaz
mains_one = tb.format_mains_message(
    {'success': True, 'items': [
        {'name': 'A', 'alarmType': 'AC Mains Failure', 'time': '10:00'},
        {'name': 'B', 'alarmType': 'AC Mains Failure', 'time': '11:00'}]},
    now=dt.datetime(2026, 10, 8, 14, 30))
check("T14c ortak alarm tipi başlıkta bir kez",
      mains_one.count('AC Mains Failure') == 1 and 'Alarm: AC Mains Failure' in mains_one,
      mains_one.split('\n')[1])
msg_err = tb.format_mains_message({'success': False, 'error': 'Mains sekmesi bulunamadı'})
check("T15 mains hata mesajı ipucu içeriyor",
      '❌' in msg_err and 'Chrome' in msg_err and 'Mains sekmesi bulunamadı' in msg_err)
msg_empty = tb.format_mains_message({'success': True, 'items': [], 'source': 'Chrome'})
check("T16 mains boş sonuç mesajı", 'alarmı görünmüyor' in msg_empty)

pmsg = tb.format_planned_message('ANTALYA', '2026-10-12', f1)
check("T17 planlı mesaj (ilçe başlığı + ortak sebep + sahalar)",
      'PLANLI KESİNTİ — ANTALYA · 12.10.2026' in pmsg and '▸ MANAVGAT (2 saha)' in pmsg
      and 'B07_E3085_ManavgatGiris_SVAT_GES' in pmsg and '  09:00-12:00 · SARILAR' in pmsg
      and '2 saha · 1 ilçe' in pmsg and pmsg.count('Sebep: Bakım') == 1
      and pmsg.count('Bakım') == 1, pmsg)
check("T17b planlı mesajda kaynak satırı yok",
      'Kaynak' not in pmsg and 'AEDAŞ' not in pmsg and 'eşleştirmesi' not in pmsg)
pmsg_ilce = tb.format_planned_message('ANTALYA', '2026-10-12', f3, ilce='MANAVGAT')
check("T18 başlıkta ilçe/il", 'MANAVGAT / ANTALYA' in pmsg_ilce, pmsg_ilce.split('\n')[0])
pmsg_empty2 = tb.format_planned_message('KONYA', '2026-10-12', f6)
check("T19 boş planlı sonuç mesajı", 'bulunamadı' in pmsg_empty2)

# gruplama/sıralama: il → ilçe → mahalle → saat; tek kova sadeleşir
ANALYZE3 = {'data': {'matched': [
    {'saha': 'S3', 'il': 'KONYA', 'ilce': 'ILGIN', 'mahalle': 'A',
     'tarih': '2026-10-12', 'baslangic': '09:00-10:00', 'neden': 'Bakım'},
    {'saha': 'S1', 'il': 'KONYA', 'ilce': 'AKSEHIR', 'mahalle': 'B',
     'tarih': '2026-10-12', 'baslangic': '13:00-14:00', 'neden': 'Bakım'},
    {'saha': 'S2', 'il': 'KONYA', 'ilce': 'AKSEHIR', 'mahalle': 'A',
     'tarih': '2026-10-12', 'baslangic': '09:00-10:00', 'neden': 'Bakım'},
]}}
f7 = tb.filter_planned_records(ANALYZE3, tarih='2026-10-12')
pmsg2 = tb.format_planned_message(None, '2026-10-12', f7).split('\n')
lines2 = [ln for ln in pmsg2 if ln.strip()]
check("T17c ilçe+mahalle sıralı gruplama (AKSEHIR → ILGIN, A → B)",
      lines2[3] == '▸ KONYA / AKSEHIR (2 saha)' and lines2[4] == '  09:00-10:00 · A'
      and lines2[5].strip() == '• S2' and lines2[8] == '▸ KONYA / ILGIN (1 saha) · 09:00-10:00 · A'
      and lines2[-1].strip() == '• S3', ' | '.join(lines2))
check("T17d tüm iller modunda il adı ilçe başlığında",
      '▸ KONYA / AKSEHIR' in '\n'.join(pmsg2)
      and pmsg2[0] == '📅 PLANLI KESİNTİ — 12.10.2026', pmsg2[0])
gmsg = tb.format_generators_message([
    {'site_name': 'B07_X', 'j_start_tarih': '8.10.2026', 'j_start_saat': '14:20', 'duration': '35 dk', 'personel': 'AHMET'},
])
check("T20 jeneratör mesajı", 'ÇALIŞAN JENERATÖRLER — 1 saha' in gmsg and '35 dk' in gmsg, gmsg.split('\n')[0])
ocheck = tb.format_omc_recent_message([{'site_name': 'B07_X', 'alarm_tarih': '8.10.2026', 'alarm_saat': '14:44',
                                        'aciklama': 'BAKIM', 'omc_nobetci': 'NÖBETÇİ'}])
check("T21 omc mesajı", 'son 1 kayıt' in ocheck and 'BAKIM' in ocheck, ocheck.split('\n')[0])

# --- 4) Mesaj bölme ----------------------------------------------------------
long_text = '\n'.join(f"{i}) {'X' * 90}" for i in range(1, 120))     # > 4096
parts = tb.split_message(long_text)
check("T22 uzun mesaj parçalara bölündü",
      len(parts) > 1 and all(len(p) <= tb.SAFE_CHUNK_LEN for p in parts)
      and sum(len(p.split('\n')) for p in parts) == 119, f"parça={len(parts)} max={max(len(p) for p in parts)}")
single = tb.split_message('kısa mesaj')
check("T23 kısa mesaj tek parça", single == ['kısa mesaj'])
hard = tb.split_message('A' * (tb.SAFE_CHUNK_LEN + 50))
check("T24 satır sınırı olmayan uzun metin sert bölündü",
      len(hard) == 2 and all(len(p) <= tb.SAFE_CHUNK_LEN for p in hard))


# --- 5) Bot döngüsü (sahte istemci) -----------------------------------------
class FakeClient:
    """getUpdates/sendMessage sahtesi: ağ yok."""

    def __init__(self, batches):
        self.batches = list(batches)
        self.sent = []
        self.offsets = []

    def get_updates(self, offset=None, timeout=25):
        self.offsets.append(offset)
        return self.batches.pop(0) if self.batches else []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return {'message_id': len(self.sent)}


updates = [
    {'update_id': 10, 'message': {'chat': {'id': 555}, 'text': 'mains'}},
    {'update_id': 11, 'message': {'chat': {'id': 555}, 'text': 'antalya 12.10.2026'}},
    {'update_id': 12, 'message': {'chat': {'id': 777}, 'text': 'mains'}},          # izinsiz
    {'update_id': 13, 'message': {'chat': {'id': 555}, 'photo': [{'file_id': 'x'}]}},  # metinsiz
]
seen = []


def handler(intent, text, chat_id):
    seen.append((intent['intent'], text, chat_id))
    if intent['intent'] == 'mains':
        return 'MAINS-CEVAP'
    if intent['intent'] == 'planned':
        return 'PLANLI-CEVAP'
    return 'DIGER'


fake = FakeClient([updates])
bot = tb.TelegramBot('TEST-TOKEN', handler, allowed_chat_ids=[555], client=fake,
                     context_provider=lambda: {'known_ils': ['ANTALYA'], 'known_districts': ['MANAVGAT']})
handled = bot.poll_once(timeout=0)
check("T25 bot yoklama: 2 işlendi, izinsiz yok sayıldı, metinsiz atlandı",
      handled == 2 and bot.stats['ignored'] == 1 and len(fake.sent) == 2
      and fake.sent[0] == (555, 'MAINS-CEVAP') and fake.sent[1] == (555, 'PLANLI-CEVAP'),
      f"handled={handled} ignored={bot.stats['ignored']} gönderim={len(fake.sent)}")
# her güncelleme tüketilir (metinsiz olsa da) → offset son update_id+1 = 14
check("T26 offset güncellendi (14) ve durum sayacı",
      bot._offset == 14 and bot.stats['handled'] == 2, f"offset={bot._offset}")
check("T27 görülen sohbet kimlikleri kaydedildi",
      sorted(bot.status()['seen_chat_ids']) == [555, 777], f"{bot.status()['seen_chat_ids']}")
check("T28 handler'a doğru niyetler gitti",
      seen == [('mains', 'mains', 555), ('planned', 'antalya 12.10.2026', 555)], f"{seen}")

# handler hatası → kullanıcıya hata mesajı, bot ölmez
fake2 = FakeClient([[{'update_id': 20, 'message': {'chat': {'id': 1}, 'text': 'mains'}}]])
bot2 = tb.TelegramBot('T', lambda i, t, c: (_ for _ in ()).throw(RuntimeError('patladı')), client=fake2)
bot2.poll_once(timeout=0)
check("T29 handler hatası yakalandı ve kullanıcıya bildirildi",
      bot2.stats['errors'] == 1 and 'patladı' in fake2.sent[0][1], f"{fake2.sent}")

# uzun cevap parçalanarak gönderilir
fake3 = FakeClient([[{'update_id': 30, 'message': {'chat': {'id': 9}, 'text': 'mains'}}]])
bot3 = tb.TelegramBot('T', lambda i, t, c: long_text, client=fake3)
bot3.poll_once(timeout=0)
check("T30 uzun cevap parçalanarak gönderildi", len(fake3.sent) > 1, f"gönderim={len(fake3.sent)}")


# --- 5b) Gerçek HTTP katmanı: yerel sahte Telegram sunucusu -----------------
# (Telegram'a çıkmadan istemci + bot döngüsünü gerçek HTTP üzerinden doğrular)
import json as _json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HTTP_SENT = []
HTTP_CALLS = []          # (method, params) — her istek
HTTP_FORCE_ERROR = {'on': False}


class _FakeTelegram(BaseHTTPRequestHandler):
    def do_POST(self):
        method = self.path.rsplit('/', 1)[-1]
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        params = _json.loads(raw or b'{}')
        HTTP_CALLS.append((method, params))
        if HTTP_FORCE_ERROR['on']:
            return self._respond({'ok': False, 'description': 'Unauthorized'})
        if method == 'getMe':
            return self._respond({'ok': True, 'result': {'id': 1, 'username': 'test_bot', 'first_name': 'Test'}})
        if method == 'getUpdates':
            return self._respond({'ok': True, 'result': [
                {'update_id': 100, 'message': {'chat': {'id': 42}, 'text': 'mains'}}]})
        if method == 'sendMessage':
            HTTP_SENT.append(params)
            return self._respond({'ok': True, 'result': {'message_id': len(HTTP_SENT)}})
        return self._respond({'ok': True, 'result': True})

    def _respond(self, payload):
        body = _json.dumps(payload).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


_srv = ThreadingHTTPServer(('127.0.0.1', 0), _FakeTelegram)
_srv.daemon_threads = True
threading.Thread(target=_srv.serve_forever, daemon=True).start()
_base = f"http://127.0.0.1:{_srv.server_address[1]}"

try:
    client = tb.TelegramClient('TEST-TOKEN', api_base=_base)
    me = client.get_me()
    check("T44 gerçek HTTP: getMe", me.get('username') == 'test_bot', f"{me}")

    http_bot = tb.TelegramBot('TEST-TOKEN', lambda i, t, c: 'HTTP-CEVAP',
                              allowed_chat_ids=[42], client=client)
    handled_http = http_bot.poll_once(timeout=1)
    check("T45 gerçek HTTP: yoklama → cevap gönderildi",
          handled_http == 1 and HTTP_SENT and HTTP_SENT[0]['chat_id'] == 42
          and HTTP_SENT[0]['text'] == 'HTTP-CEVAP',
          f"handled={handled_http} gönderim={len(HTTP_SENT)}")
    # ilk yoklamada offset yok; ikinci yoklamada offset = son update_id + 1
    http_bot.poll_once(timeout=1)
    get_updates_calls = [p for m, p in HTTP_CALLS if m == 'getUpdates']
    check("T46 gerçek HTTP: uzun yoklama parametreleri (timeout/allowed_updates/offset)",
          len(get_updates_calls) == 2
          and get_updates_calls[0].get('timeout') == 1
          and 'allowed_updates' in get_updates_calls[0]
          and 'offset' not in get_updates_calls[0]
          and get_updates_calls[-1].get('offset') == 101,
          f"{get_updates_calls}")

    HTTP_FORCE_ERROR['on'] = True
    try:
        client.get_me()
        check("T47 gerçek HTTP: API hatası TelegramError'a çevrilir", False, "hata bekleniyordu")
    except tb.TelegramError as e:
        check("T47 gerçek HTTP: API hatası TelegramError'a çevrilir", 'Unauthorized' in str(e), f"{e}")
    finally:
        HTTP_FORCE_ERROR['on'] = False
finally:
    _srv.shutdown()
    _srv.server_close()

# --- 6) app.py entegrasyonu (ağsız stub'larla) ------------------------------
api = appmod.Api()
TMP = tempfile.mkdtemp(prefix='tg_cfg_')
api._get_telegram_config_file = lambda: os.path.join(TMP, 'telegram_config.json')
# Test yalıtımı: Api() kurulurken gerçek telegram_config.json okunmuş olabilir
# (canlı kurulumda token vardır). Önbelleği temizleyip ortam değişkenini de
# devre dışı bırakıyoruz ki testler makine durumundan bağımsız olsun.
api._telegram_cfg = {}
os.environ.pop('TELEGRAM_BOT_TOKEN', None)

status0 = api.telegram_bot_status()
check("T31 Api() botu OTOMATİK başlatmaz (testler ağa çıkmaz)",
      status0['running'] is False and api._telegram_bot is None, f"{status0}")

cfg0 = api.get_telegram_config()
check("T32 ayar okuma (token yok)", cfg0['success'] and not cfg0['enabled'] and not cfg0['token_set'], f"{cfg0}")

res_save = api.save_telegram_config({'enabled': False, 'bot_token': '123456:TEST-TOKEN',
                                     'allowed_chat_ids': '555, 777'})
saved = json.load(open(os.path.join(TMP, 'telegram_config.json'), encoding='utf-8'))
check("T33 ayar kaydı (token + izinli listeler)",
      res_save['success'] and saved['bot_token'] == '123456:TEST-TOKEN'
      and saved['allowed_chat_ids'] == [555, 777] and saved['enabled'] is False,
      f"{saved}")

cfg1 = api.get_telegram_config()
check("T34 token maskelenir (UI'ya açık gitmez)",
      cfg1['token_set'] and '…' in cfg1['token_hint'] and 'TEST-TOKEN' not in cfg1['token_hint'],
      f"{cfg1['token_hint']}")

# boş token gönderimi mevcut token'ı korur
api.save_telegram_config({'bot_token': '', 'enabled': False})
check("T35 boş token mevcut token'ı korur",
      json.load(open(os.path.join(TMP, 'telegram_config.json'), encoding='utf-8'))['bot_token'] == '123456:TEST-TOKEN')

# komut yönlendirme (ağsız): mains
api._bot_mains_data = lambda ttl=45: {'success': True, 'source': 'TEST', 'items': [
    {'name': 'B07_E3085_ManavgatGiris_SVAT_GES', 'alarmType': 'Mains Failure', 'time': '14:02'}]}
api._telegram_cfg = {'enabled': False, 'bot_token': 'x', 'allowed_chat_ids': []}
mains_txt = api._telegram_handle_command({'intent': 'mains'}, 'mains', 555)
check("T36 app mains cevabı + sohbet kimliği notu",
      'MAINS (ŞEBEKE) ALARMI — 1 saha' in mains_txt and 'Sohbet kimliğin: 555' in mains_txt,
      mains_txt.split('\n')[0])
api._telegram_cfg['allowed_chat_ids'] = [555]
mains_txt2 = api._telegram_handle_command({'intent': 'mains'}, 'mains', 555)
check("T37 izinli liste varsa kimlik notu eklenmez", 'Sohbet kimliğin' not in mains_txt2)

# komut yönlendirme (ağsız): planlı
api._bot_analyze_snapshot = lambda force=False, ttl=300: ANALYZE
planned_txt = api._telegram_handle_command({'intent': 'planned', 'il': 'ANTALYA',
                                            'tarih': '2026-10-12', 'ilce': 'MANAVGAT'}, '...', 555)
check("T38 app planlı cevabı (il+ilçe+tarih)",
      'MANAVGAT / ANTALYA' in planned_txt and 'B07_E3085_ManavgatGiris_SVAT_GES' in planned_txt,
      planned_txt.split('\n')[0])

# analiz alınamazsa kullanıcıya yol gösterilir
api._bot_analyze_snapshot = lambda force=False, ttl=300: {'success': False, 'error': 'Saha listesi seçilmemiş'}
planned_err = api._telegram_planned_text('ANTALYA', '2026-10-12')
check("T39 analiz hatası kullanıcıya anlaşılır biçimde döner",
      'Saha listesi' in planned_err and 'İpucu' in planned_err, planned_err.split('\n')[0])

# saha Excel önbelleğinden il/ilçe bağlamı (ağsız)
ctx = api._telegram_context()
check("T40 bot bağlamı sözlüğü (known_ils/known_districts)",
      set(ctx.keys()) == {'known_ils', 'known_districts'}, f"{ {k: len(v) for k, v in ctx.items()} }")

# bilinmeyen komut
unk = api._telegram_handle_command({'intent': 'unknown'}, 'asdf', 555)
check("T41 bilinmeyen komut yardım önerir", 'Komutu anlayamadım' in unk and 'mains' in unk)

# durum metni
api._telegram_bot = None
st_txt = api._telegram_status_text()
check("T42 durum metni", 'BOT DURUMU' in st_txt and 'kapalı' in st_txt, st_txt.split('\n')[0])

# canlı token olmadan start: bot kapalı kalır, hata metni döner
api._telegram_cfg = {'enabled': False, 'bot_token': '', 'allowed_chat_ids': []}
st_off = api.start_telegram_bot()
check("T43 kapalı ayarda start ağ isteği yapmaz", st_off['running'] is False
      and 'kapalı' in (st_off.get('info') or '').lower(), f"{st_off.get('info')}")

# --- 7) Sahanın kendi ili (aynı mahalle adı başka ilde) ----------------------
# Kayıttaki 'il' kesintiyi yayınlayan kurumun şehri; saha listesi başka il diyorsa
# (aynı mahalle adı yüzünden yanlış eşleşme) saha o ilin listesine girmez.
ANALYZE4 = {'data': {'matched': [
    {'saha': 'EN03_1_AFYON_MERKEZ', 'il': 'AFYONKARAHISAR', 'ilce': 'MERKEZ',
     'mahalle': 'FATIH', 'tarih': '2026-10-12', 'baslangic': '09:00-10:00', 'neden': 'Bakım'},
    {'saha': 'EN32_2_ISPARTA_ADLIYE', 'il': 'AFYONKARAHISAR', 'ilce': 'MERKEZ',
     'mahalle': 'FATIH', 'tarih': '2026-10-12', 'baslangic': '09:00-10:00', 'neden': 'Bakım'},
    {'saha': 'EN32_3_ISPARTA_ESKI', 'il': 'ISPARTA', 'ilce': 'MERKEZ',
     'mahalle': 'FATIH', 'tarih': '2026-10-12', 'baslangic': '09:00-10:00', 'neden': 'Bakım'},
]}}
SITE_IL = {'EN03_1_AFYON_MERKEZ': 'AFYONKARAHISAR',
           'EN32_2_ISPARTA_ADLIYE': 'ISPARTA',
           'EN32_3_ISPARTA_ESKI': 'ISPARTA'}
f8 = tb.filter_planned_records(ANALYZE4, il='AFYONKARAHISAR', tarih='2026-10-12',
                               province_by_site=SITE_IL)
check("T48 yanlış şehir eşleşmesi elenir (saha listesi ölçüt)",
      f8['total'] == 1 and f8['records'][0]['saha'] == 'EN03_1_AFYON_MERKEZ'
      and f8['province_mismatch'] == 1, f"total={f8['total']} mismatch={f8['province_mismatch']}")
f9 = tb.filter_planned_records(ANALYZE4, il='ISPARTA', tarih='2026-10-12',
                               province_by_site=SITE_IL)
check("T48b çelişkili kayıt başka ilin listesine de girmez (ISPARTA: 1 saha)",
      f9['total'] == 1 and f9['records'][0]['saha'] == 'EN32_3_ISPARTA_ESKI', f"{f9['total']}")
f9b = tb.filter_planned_records(ANALYZE4, tarih='2026-10-12', province_by_site=SITE_IL)
check("T48e il sorulmazsa da çelişkili kayıt elenir (2 saha)",
      f9b['total'] == 2 and f9b['province_mismatch'] == 1, f"{f9b['total']}")
f10 = tb.filter_planned_records(ANALYZE4, il='AFYONKARAHISAR', tarih='2026-10-12')
check("T48c harita yokken eski davranış (kayıt ili ile filtre)",
      f10['total'] == 2 and f10['province_mismatch'] == 0, f"{f10['total']}")
pmsg3 = tb.format_planned_message('AFYONKARAHISAR', '2026-10-12', f8)
check("T48d elenen saha sayısı mesajda açıklanır",
      '1 saha, saha listesindeki ili farklı' in pmsg3, pmsg3.split('\n')[-1])

# iller karışmaz: kanonik çözülen adlar birebir karşılaştırılır
ANALYZE5 = {'data': {'matched': [
    {'saha': 'X1', 'il': 'ISPARTA', 'ilce': 'MERKEZ', 'mahalle': 'A',
     'tarih': '2026-10-12', 'baslangic': '09:00-10:00', 'neden': 'Bakım'},
]}}
check("T49 AFYONKARAHISAR sorgusu ISPARTA kaydını almaz",
      tb.filter_planned_records(ANALYZE5, il='AFYON', tarih='2026-10-12')['total'] == 0)
check("T49b il kısaltması eşleşir (isparta → ISPARTA 1 kayıt)",
      tb.filter_planned_records(ANALYZE5, il='isparta', tarih='2026-10-12')['total'] == 1)

failed = [x for x in results if not x[1]]
print(f"\nSONUC: {len(results) - len(failed)}/{len(results)} PASS")
sys.exit(1 if failed else 0)
