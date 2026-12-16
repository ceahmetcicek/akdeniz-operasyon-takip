# -*- coding: utf-8 -*-
"""Doğrulama: Sesli not → OMC raporu (çevrimdışı; yerel Whisper testi isteğe bağlı).

Kapsam:
  • metin çözümleme: "kayıt <saha> sahası, <ekip> ekibi, <işlem>" (parse_voice_note)
  • komut niyetleri: note / confirm / cancel (parse_command)
  • depo: dosya yolu, gün klasörü, index.jsonl (bozuk satır atlanır)
  • saha eşleştirme: yumuşak (tam yazılmayan saha adı da bulunur)
  • TelegramClient.get_file/download_file (yerel sahte Telegram sunucusu)
  • TelegramBot: sesli mesaj güncellemesi → voice_handler, sayaçlar
  • app.py: indir → metne çevir → eşleştir → onay → OMC Excel'e YENİ SATIR
  • isteğe bağlı: gerçek yerel Whisper ile testdata/voice_sample.oga çözümlemesi

Testler ağa veya Telegram token'ına ihtiyaç duymaz.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import telegram_bot as tb
import voice_notes as vn
import speech_to_text as stt
import app as appmod

results = []
skipped = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)


def skip(name, detail=""):
    skipped.append(name)
    print(f"SKIP :: {name} {detail}", flush=True)


TODAY = dt.date(2026, 10, 9)

# --- 1) Metin çözümleme ------------------------------------------------------
CASES = [
    ("kayıt manavgat oymapınar sahası, kemal ekibi, jeneratör bağlandı",
     'manavgat oymapınar', 'kemal', 'jeneratör bağlandı', '', ''),
    ("kayıt B07_V1642_MANAVGAT_OYMAPINAR_OD sahası, 3. ekip, saha kontrol yapıldı",
     'B07_V1642_MANAVGAT_OYMAPINAR_OD', '3', 'saha kontrol yapıldı', '', ''),
    ("manavgat oymapınar sahasında kemal ekibi jeneratör bağladı",
     'manavgat oymapınar', 'kemal', 'jeneratör bağladı', '', ''),
    ("saha: manavgat oymapınar, ekip: kemal, işlem: jeneratör bağlandı",
     'manavgat oymapınar', 'kemal', 'jeneratör bağlandı', '', ''),
    ("saha: manavgat oymapınar - ekip: kemal",
     'manavgat oymapınar', 'kemal', '', '', ''),
    ("kayıt manavgat oymapınar sahasındaki arıza, kemal ekibi, giderildi",
     'manavgat oymapınar', 'kemal', 'arıza giderildi', '', ''),
    ("kayıt afyonkarahisar merkez sahası, okan ekibi, trafo bakımı yapıldı. jeneratör bağlandı.",
     'afyonkarahisar merkez', 'okan', 'trafo bakımı yapıldı jeneratör bağlandı', '', ''),
    ("kayıt konya ilgın girişi sahası, 2. ekip, saat 14:30 da bakım yapıldı",
     'konya ilgın girişi', '2', 'saat 14:30 da bakım yapıldı', '', '14:30'),
    ("kayıt 12.10.2026 manavgat oymapınar sahası, kemal ekibi, bakım",
     'manavgat oymapınar', 'kemal', 'bakım', '2026-10-12', ''),
    ("manavgat oymapınar", 'manavgat oymapınar', '', '', '', ''),
    ("kemal ekibi jeneratör bağlandı", '', 'kemal', 'jeneratör bağlandı', '', ''),
    ("kayıt manavgat sahası", 'manavgat', '', '', '', ''),
]
bad = []
for text, saha, ekip, calisma, tarih, saat in CASES:
    got = tb.parse_voice_note(text, today=TODAY)
    if (got['saha'], got['ekip'], got['calisma'], got['tarih'], got['saat']) != \
            (saha, ekip, calisma, tarih, saat):
        bad.append((text, got))
check(f"T1 sesli not çözümleme ({len(CASES)} vaka)", not bad,
      f"{bad[:2]}" if bad else "hepsi doğru")
check("T2 boş metin → tüm alanlar boş",
      tb.parse_voice_note('') == {'saha': '', 'ekip': '', 'calisma': '',
                                  'tarih': '', 'saat': '', 'text': ''})
check("T3 dolgu kelimeleri atılır (kayıt/not/sesli not)",
      tb.parse_voice_note('sesli not, sarılar mahallesi sahası, mehmet ekibi, enerji verildi')['saha']
      == 'sarılar mahallesi')

# saat ayrıştırma sınırları
check("T4 saat: 'saat 09:05' ve geçersiz 'saat 25:99'",
      tb.extract_time('saat 09:05 te geldi') == '09:05'
      and tb.extract_time('saat 25:99') is None)

# --- 2) Komut niyetleri ------------------------------------------------------
check("T5 niyet: note (kayıt/not/sesli not)",
      tb.parse_command('kayıt manavgat sahası, kemal ekibi, bakım')['intent'] == 'note'
      and tb.parse_command('not: manavgat sahası')['intent'] == 'note'
      and tb.parse_command('sesli not bırakıyorum')['intent'] == 'note'
      and tb.parse_command('kayıt')['intent'] == 'note')
check("T6 niyet: note metni taşınır",
      tb.parse_command('kayıt manavgat sahası')['note_text'] == 'kayıt manavgat sahası')
check("T7 niyet: confirm (evet/onayla/tamam/yaz)",
      all(tb.parse_command(w)['intent'] == 'confirm'
          for w in ('evet', 'EVET.', 'onayla', 'tamam', 'yaz', 'evet yaz')))
check("T8 niyet: cancel (hayır/iptal/vazgeç)",
      all(tb.parse_command(w)['intent'] == 'cancel'
          for w in ('hayır', 'HAYIR!', 'iptal', 'vazgeç', 'boşver')))
check("T9 eski niyetler bozulmadı (mains/planned/yardım)",
      tb.parse_command('mains')['intent'] == 'mains'
      and tb.parse_command('antalya 12.10.2026', today=TODAY)['intent'] == 'planned'
      and tb.parse_command('/yardim')['intent'] == 'help'
      and tb.parse_command('asdfgh')['intent'] == 'unknown')

# --- 3) Depo -----------------------------------------------------------------
TMP = tempfile.mkdtemp(prefix='voice_notes_')
STORE = os.path.join(TMP, 'voice_notes')
WHEN = dt.datetime(2026, 10, 9, 14, 35, 12)
p1 = vn.note_path(STORE, when=WHEN, chat_id=123456789, ext='oga')
check("T10 dosya yolu: gün klasörü + saat + sohbet kimliği",
      p1.replace('\\', '/').endswith('voice_notes/2026-10-09/143512_123456789.oga'), p1)
check("T11 uzantı: Telegram file_path / mime türünden",
      vn.guess_ext('voice/file_12.oga') == 'oga'
      and vn.guess_ext('', 'audio/ogg') == 'oga'
      and vn.guess_ext('', 'audio/mpeg') == 'mp3'
      and vn.guess_ext('', '') == 'oga')
saved = vn.save_audio(STORE, b'OGG-DATA', when=WHEN, chat_id=123456789, ext='oga')
check("T12 ses dosyası yazıldı", os.path.isfile(saved) and open(saved, 'rb').read() == b'OGG-DATA')
# aynı saniyede ikinci kayıt çakışmaz
saved2 = vn.save_audio(STORE, b'X', when=WHEN, chat_id=123456789, ext='oga')
check("T13 aynı saniyede ikinci dosya çakışmaz", saved2 != saved and saved2.endswith('_2.oga'), saved2)
vn.append_index(STORE, {'event': 'received', 'chat_id': 1, 'transcript': 'a'})
with open(vn.index_path(STORE), 'a', encoding='utf-8') as f:
    f.write('{bozuk json\n')
vn.append_index(STORE, {'event': 'written', 'site': 'S1'})
idx = vn.read_index(STORE)
check("T14 indeks: yaz/oku, bozuk satır atlanır, en yeni önce",
      len(idx) == 2 and idx[0]['event'] == 'written' and idx[1]['event'] == 'received',
      f"{len(idx)} kayıt")
check("T15 süre biçimi", vn.format_duration(75) == '1 dk 15 sn' and vn.format_duration(8) == '8 sn'
      and vn.format_duration(None) == '')

# --- 4) Saha eşleştirme ------------------------------------------------------
STATIONS = ['B07_V1642_MANAVGAT_OYMAPINAR_OD', 'B07_K4803_ManavgatCity_SVA',
            'B07_E3085_ManavgatGiris_SVAT_GES', 'B42_A4895_IlginGirisi_SVAAC',
            'EN32_2_ISPARTA_ADLIYE']
c1 = vn.match_site_candidates('manavgat oymapınar', STATIONS)
check("T16 yumuşak eşleştirme en iyi adayı bulur",
      c1 and c1[0]['name'] == 'B07_V1642_MANAVGAT_OYMAPINAR_OD', f"{c1[:2]}")
c2 = vn.match_site_candidates('B07_V1642_MANAVGAT_OYMAPINAR_OD', STATIONS)
check("T17 tam ad yazılınca ilk sırada ve yüksek skor",
      c2 and c2[0]['name'] == 'B07_V1642_MANAVGAT_OYMAPINAR_OD' and c2[0]['score'] >= 1.0,
      f"{c2[:1]}")
c3 = vn.match_site_candidates('manavgat', STATIONS)
check("T18 tek kelime birkaç aday döndürür (kullanıcı seçer/doğrular)",
      len(c3) >= 2 and all('MANAVGAT' in x['name'].upper() for x in c3), f"{len(c3)} aday")
c19 = vn.match_site_candidates('zart zurt', STATIONS)
check("T19 alakasız metin aday üretmez", not c19, f"{c19}")
check("T20 'saha/ekip' gibi kelimeler sorgudan atılır",
      vn.site_query_tokens('manavgat sahası ekibi') == ['MANAVGAT'])

# --- 5) TelegramClient dosya indirme (yerel sahte sunucu) ---------------------
DATA = os.urandom(4096)
STATE = {'calls': [], 'not_found': False}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        params = json.loads(self.rfile.read(length) or b'{}')
        STATE['calls'].append((self.path.rsplit('/', 1)[-1], params))
        if self.path.endswith('/getFile'):
            self._json({'ok': True, 'result': {'file_id': params.get('file_id'),
                                               'file_path': 'voice/file_9.oga',
                                               'file_size': len(DATA)}})
        else:
            self._json({'ok': True, 'result': True})

    def do_GET(self):
        if STATE['not_found']:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'Not Found')
            return
        self.send_response(200)
        self.send_header('Content-Type', 'audio/ogg')
        self.send_header('Content-Length', str(len(DATA)))
        self.end_headers()
        self.wfile.write(DATA)


srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"

cli = tb.TelegramClient('TEST-TOKEN', api_base=base)
seen = {}


def on_voice(meta, chat_id):
    seen['meta'] = dict(meta)
    seen['chat_id'] = chat_id
    return 'SESLİ-CEVAP'


try:
    info = cli.get_file('FILE-1')
    check("T21 getFile: dosya yolu gelir",
          info.get('file_path') == 'voice/file_9.oga' and info.get('file_size') == len(DATA),
          f"{info}")
    dest = os.path.join(STORE, 'downloaded.oga')
    written = cli.download_file(info['file_path'], dest)
    check("T22 download_file: baytlar diske indi",
          written == len(DATA) and open(dest, 'rb').read() == DATA, f"{written} bayt")
    check("T23 indirme yarım dosya bırakmaz (.part temiz)",
          not os.path.exists(dest + '.part'))

    upd = {'update_id': 500,
           'message': {'message_id': 9, 'date': 1, 'chat': {'id': 123456789},
                       'voice': {'file_id': 'FILE-1', 'duration': 7,
                                 'mime_type': 'audio/ogg', 'file_size': len(DATA)}}}
    vb = tb.TelegramBot('TEST-TOKEN', lambda i, t, c: 'TEXT-CEVAP',
                        client=cli, voice_handler=on_voice)
    handled = vb.handle_update(upd)
    sends = [p for name, p in STATE['calls'] if name == 'sendMessage']
    check("T24 bot: sesli mesaj → voice_handler çağrılır, cevap gönderilir",
          handled and seen.get('chat_id') == 123456789
          and seen.get('meta', {}).get('file_id') == 'FILE-1'
          and sends and sends[-1].get('text') == 'SESLİ-CEVAP'
          and vb.status()['voices'] == 1,
          f"handled={handled} sends={len(sends)}")
    vb2 = tb.TelegramBot('TEST-TOKEN', lambda i, t, c: 'TEXT-CEVAP', client=cli)
    vb2.handle_update(upd)
    sends = [p for name, p in STATE['calls'] if name == 'sendMessage']
    check("T25 bot: işleyici yoksa kullanıcıya bilgi verilir",
          sends and 'sesli not' in sends[-1].get('text', '').lower(),
          sends[-1].get('text', '')[:40] if sends else '')
    handled_notext = vb.handle_update({'update_id': 501,
                                      'message': {'chat': {'id': 5}, 'text': 'mains'}})
    check("T26 metin mesajı hâlâ text handler'a gider",
          handled_notext and vb.status()['voices'] == 1)

    STATE['not_found'] = True
    try:
        cli.download_file('voice/file_9.oga', os.path.join(STORE, 'yok.oga'))
        check("T27 indirme hatası TelegramError'a çevrilir", False, "hata bekleniyordu")
    except tb.TelegramError as e:
        check("T27 indirme hatası TelegramError'a çevrilir", '404' in str(e), f"{e}")
    check("T28 başarısız indirme yarım dosya bırakmaz",
          not os.path.exists(os.path.join(STORE, 'yok.oga'))
          and not os.path.exists(os.path.join(STORE, 'yok.oga.part')))
    STATE['not_found'] = False
finally:
    try:
        srv.shutdown()
        srv.server_close()
    except Exception:
        pass

# --- 6) app.py entegrasyonu: sesli not → OMC Excel'e yeni satır --------------
import openpyxl  # noqa: E402

HEADERS = ['İL', 'SITE NAME', 'OMC NÖBETÇİSİ', 'KAPI AÇIK', 'ALARM TARİHİ', 'ALARM SAATİ',
           'BİLDİRİM TARİHİ', 'ALARM SAATİ', 'MÜDAHALE TARİHİ', 'MÜDAHALE SAATİ', 'PERSONEL',
           'YAPILAN İŞLEM AÇIKLAMA', 'ENVANTER', 'J SERI NO', 'J START TARİHİ', 'J START SAATİ',
           'J STOP TARİHİ', 'J STOP  SAATİ']
OMC = os.path.join(TMP, 'omc_voice_test.xlsx')
wb = openpyxl.Workbook()
ws = wb.active
ws.title = 'OMC'
ws.append(HEADERS)
ws.append(['ANTALYA', 'B07_K4803_ManavgatCity_SVA', 'A', 'KAPI AÇIK', '01.10.2026', '08:00',
           '01.10.2026', '08:05', '01.10.2026', '12:00', 'P1', 'tamam', '', '', '', '', '', ''])
wb.save(OMC)

api = appmod.Api()
api._get_telegram_config_file = lambda: os.path.join(TMP, 'telegram_config.json')
os.environ.pop('TELEGRAM_BOT_TOKEN', None)
api._telegram_cfg = dict(appmod.Api._telegram_cfg_defaults())
api._telegram_cfg.update({'stt_enabled': True, 'stt_model': 'small', 'stt_language': 'tr',
                          'voice_confirm': True, 'voice_notes_dir': STORE})
os.makedirs(STORE, exist_ok=True)
api._tg_pending_notes = {}
api._telegram_station_names = lambda: list(STATIONS)
api._omc_report_path = OMC
load = api.load_omc_report_data()
check("T29 test OMC kitabı yüklendi", load.get('success'), f"kayıt={load.get('total_records')}")

AUDIO = b'OGG-OPUS-FAKE'
NOTE_TEXT = 'kayıt manavgat oymapınar sahası, kemal ekibi, jeneratör bağlandı'


class FakeClient:
    def __init__(self):
        self.calls = []
        self.error = ''

    def get_file(self, file_id):
        self.calls.append(('getFile', file_id))
        if self.error:
            raise RuntimeError(self.error)
        return {'file_id': file_id, 'file_path': f'voice/{file_id}.oga', 'file_size': len(AUDIO)}

    def download_file(self, file_path, dest_path, max_bytes=None):
        self.calls.append(('download', file_path, dest_path))
        if self.error:
            raise RuntimeError(self.error)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, 'wb') as f:
            f.write(AUDIO)
        return len(AUDIO)


class FakeBot:
    def __init__(self):
        self.client = FakeClient()
        self.max_voice_bytes = 20 * 1024 * 1024
        self.sent = []

    def send(self, chat_id, text):
        self.sent.append((chat_id, text))
        return 1

    def status(self):
        return {'running': False, 'handled': 0, 'ignored': 0, 'errors': 0,
                'voices': 0, 'seen_chat_ids': [], 'last_error': ''}


FAKE = FakeBot()
api._telegram_bot = FAKE
TRANSCRIPT = {'text': NOTE_TEXT}
REAL_TRANSCRIBE = appmod.speech_to_text.transcribe
appmod.speech_to_text.transcribe = lambda path, **kw: dict(
    TRANSCRIPT, language=kw.get('language', 'tr'), model=kw.get('model_size', 'small'),
    duration=3.0, elapsed=0.1)

CHAT = 123456789
voice_meta = {'kind': 'voice', 'file_id': 'F1', 'duration': 7, 'mime_type': 'audio/ogg',
              'file_size': len(AUDIO), 'file_name': '', 'caption': '', 'date': 1}
reply = api._telegram_voice_handler(voice_meta, CHAT)
check("T30 sesli not indirildi + onay istendi",
      'SESLİ NOT ALINDI' in reply and 'B07_V1642_MANAVGAT_OYMAPINAR_OD' in reply
      and '"evet"' in reply and 'kemal' in reply and 'jeneratör bağlandı' in reply,
      reply.split('\n')[0])
check("T31 sohbet kimliği notu eklendi", f'Sohbet kimliğin: {CHAT}' in reply)
check("T31b model yüklü değilken 'çeviriyorum' bilgisi gönderildi",
      FAKE.sent and 'metne çeviriyorum' in FAKE.sent[0][1],
      FAKE.sent[0][1].split('\n')[0] if FAKE.sent else 'gönderilmedi')
downloaded = FAKE.client.calls[-1][2]
check("T32 ses dosyası voice_notes/ altına kaydedildi",
      os.path.isfile(downloaded) and open(downloaded, 'rb').read() == AUDIO,
      api._voice_relpath(downloaded))
idx0 = vn.read_index(STORE)
check("T33 indekste 'received' kaydı (transkript + alanlar)",
      idx0 and idx0[0].get('event') == 'received'
      and idx0[0].get('transcript') == NOTE_TEXT and idx0[0].get('saha') == 'manavgat oymapınar'
      and idx0[0].get('source') == 'ses', f"{idx0[:1]}")
check("T34 onay bekleyen not tutuldu",
      CHAT in api._tg_pending_notes and api.voice_note_status()['pending'] == 1)

reply_confirm = api._telegram_handle_command({'intent': 'confirm'}, 'evet', CHAT)
api._omc_write_queue.join()
check("T35 'evet' → OMC raporuna yazıldı cevabı",
      reply_confirm.startswith('✅ OMC raporuna yazıldı'), reply_confirm.split('\n')[0])
wb2 = openpyxl.load_workbook(OMC, data_only=True)
ws2 = wb2['OMC']
row3 = [ws2.cell(3, c).value for c in range(1, 19)]
wb2.close()
check("T36 yeni satır doğru hücrelere yazıldı (saha/personel/açıklama)",
      str(row3[1]) == 'B07_V1642_MANAVGAT_OYMAPINAR_OD'
      and str(row3[10]) == 'kemal' and str(row3[11]) == 'jeneratör bağlandı',
      f"{row3[0:2]} | personel={row3[10]} | işlem={row3[11]}")
_now = dt.datetime.now()
check("T37 alarm tarih/saat GERÇEK Excel değeri olarak yazıldı (metin değil → filtre çalışır)",
      getattr(row3[4], 'year', None) == _now.year
      and getattr(row3[4], 'month', None) == _now.month
      and getattr(row3[4], 'day', None) == _now.day
      and hasattr(row3[5], 'hour') and not isinstance(row3[5], str),
      f"{row3[4]!r} {row3[5]!r}")
_wb_fmt = openpyxl.load_workbook(OMC)
_ws_fmt = _wb_fmt['OMC']
check("T37b tarih/saat hücrelerinde tarih/saat BİÇİMİ var (metin biçimi değil)",
      appmod._is_date_format(_ws_fmt.cell(3, 5).number_format)
      and appmod._is_time_format(_ws_fmt.cell(3, 6).number_format),
      f"{_ws_fmt.cell(3, 5).number_format!r} {_ws_fmt.cell(3, 6).number_format!r}")
_wb_fmt.close()
wb_ro = openpyxl.load_workbook(OMC, read_only=True, data_only=True)
row2_aciklama = str(wb_ro['OMC'].cell(2, 12).value)
wb_ro.close()
check("T38 eski kayıt bozulmadı (satır 2)", row2_aciklama == 'tamam', row2_aciklama)
idx1 = vn.read_index(STORE)
check("T39 indekste 'written' kaydı",
      idx1 and idx1[0].get('event') == 'written'
      and idx1[0].get('site') == 'B07_V1642_MANAVGAT_OYMAPINAR_OD', f"{idx1[:1]}")
check("T40 onaydan sonra bekleyen not kalmadı", not api._tg_pending_notes)

# 'hayır' → yazılmaz
reply_no = api._telegram_voice_handler(voice_meta, CHAT)
reply_cancel = api._telegram_handle_command({'intent': 'cancel'}, 'hayır', CHAT)
wb_cancel = openpyxl.load_workbook(OMC, read_only=True)
rows_after_cancel = wb_cancel['OMC'].max_row
wb_cancel.close()
check("T41 'hayır' → not iptal edilir, rapor değişmez",
      'iptal edildi' in reply_cancel and rows_after_cancel == 3
      and 'SESLİ NOT ALINDI' in reply_no, f"satır={rows_after_cancel}")

# bekleyen not yokken onay
check("T42 bekleyen not yokken 'evet' bilgi verir",
      'Onay bekleyen bir sesli not yok' in api._telegram_handle_command(
          {'intent': 'confirm'}, 'evet', CHAT))

# onay istemeden doğrudan yazma
api._telegram_cfg['voice_confirm'] = False
direct = api._telegram_voice_handler(voice_meta, CHAT)
api._omc_write_queue.join()
wb_direct = openpyxl.load_workbook(OMC, read_only=True)
rows_direct = wb_direct['OMC'].max_row
wb_direct.close()
check("T43 onay kapalıyken doğrudan yazılır",
      'OMC raporuna yazıldı' in direct and rows_direct == 4 and not api._tg_pending_notes,
      f"satır={rows_direct}")
api._telegram_cfg['voice_confirm'] = True

# yazılı not (ses olmadan) aynı yola gider
text_note = 'kayıt manavgat oymapınar sahası, ahmet ekibi, saha kontrol yapıldı'
text_reply = api._telegram_handle_command({'intent': 'note', 'note_text': text_note}, text_note, CHAT)
check("T44 yazılı not da aynı akışı kullanır",
      'SESLİ NOT ALINDI' in text_reply and '"evet"' in text_reply
      and CHAT in api._tg_pending_notes, text_reply.split('\n')[0])
api._telegram_note_confirm(CHAT, True)
api._omc_write_queue.join()
wb3_full = openpyxl.load_workbook(OMC, data_only=True)
wb3 = wb3_full['OMC']
text_row = wb3.max_row
check("T45 yazılı not satırı (ekip/işlem)",
      str(wb3.cell(text_row, 11).value) == 'ahmet'
      and str(wb3.cell(text_row, 12).value) == 'saha kontrol yapıldı',
      f"satır {text_row}: {wb3.cell(text_row, 11).value} | {wb3.cell(text_row, 12).value}")
wb3_full.close()

# metin çözülemezse kullanım örneği + ses dosyası saklanır
api._tg_pending_notes = {}
TRANSCRIPT['text'] = 'merhaba nasılsın bugün hava güzel'
und = api._telegram_voice_handler(voice_meta, CHAT)
check("T46 çözülemeyen ses → kullanım örneği + dosya saklandı",
      'Şöyle söylemeyi dene' in und and 'Ses dosyası saklandı' in und
      and CHAT not in api._tg_pending_notes, und.split('\n')[0])
check("T46b sadece saha söylemek yetmez (ekip/işlem gerekir)",
      'Şöyle söylemeyi dene' in api._telegram_note_reply(CHAT, 'manavgat oymapınar'))
TRANSCRIPT['text'] = NOTE_TEXT

# indirme hatası
FAKE.client.error = 'HTTP 404'
err_reply = api._telegram_voice_handler(voice_meta, CHAT)
check("T47 indirme hatası kullanıcıya bildirilir (not oluşmaz)",
      'indirilemedi' in err_reply and CHAT not in api._tg_pending_notes, err_reply.split('\n')[0])
FAKE.client.error = ''

# OMC raporu seçilmemişken onay → not beklemede kalır
saved_path_ok = api._omc_report_path
api._omc_report_path = ''
api._telegram_voice_handler(voice_meta, CHAT)
api._telegram_cfg['voice_confirm'] = False
fail_reply = api._telegram_voice_handler(voice_meta, CHAT)
api._telegram_cfg['voice_confirm'] = True
check("T48 rapor yokken yazılamaz, not kaybolmaz",
      'yazılamadı' in fail_reply and CHAT in api._tg_pending_notes, fail_reply.split('\n')[0])
api._omc_report_path = saved_path_ok
api._tg_pending_notes = {}

# durum özeti
stt_status = api.voice_note_status()
check("T49 durum: sayaçlar + Whisper bilgisi",
      stt_status['received'] >= 6 and stt_status['written'] >= 3
      and 'available' in stt_status['stt'] and stt_status['model'] == 'small',
      f"{ {k: stt_status[k] for k in ('received', 'written', 'cancelled')} }")
tt = api._telegram_status_text()
check("T50 /durum metni sesli not satırlarını içerir",
      'Sesli not:' in tt and 'Whisper:' in tt)

# ayar kaydı: ses alanları diske yazılır ve geri okunur
res_save = api.save_telegram_config({'enabled': False, 'stt_enabled': True, 'stt_model': 'medium',
                                     'stt_language': 'tr', 'voice_confirm': False,
                                     'voice_notes_dir': STORE})
saved_cfg = json.load(open(os.path.join(TMP, 'telegram_config.json'), encoding='utf-8'))
check("T51 ayarlar kaydedildi (model/klasör/onay)",
      res_save['success'] and saved_cfg['stt_model'] == 'medium'
      and saved_cfg['voice_confirm'] is False and saved_cfg['voice_notes_dir'] == STORE,
      f"{ {k: saved_cfg[k] for k in ('stt_model', 'voice_confirm', 'stt_enabled')} }")
cfg_ui = api.get_telegram_config()
check("T52 UI ayar okuma ses alanlarını getirir",
      cfg_ui['stt_model'] == 'medium' and cfg_ui['voice_confirm'] is False
      and cfg_ui['voice']['stt']['available'] is True, f"{cfg_ui['stt_model']}")

# --- 6b) Rapor geçmişiyle benzerlik eşleştirme (ekip/işlem) -------------------
c70 = vn.match_text_candidates('kamal', ['kemal', 'ahmet'])
check("T70 karakter benzerliği: 'kamal' → rapordaki 'kemal'",
      c70 and c70[0]['value'] == 'kemal' and c70[0]['score'] >= 0.7, f"{c70}")
c71 = vn.match_text_candidates('jeneratr baglandi', ['jeneratör bağlandı', 'trafo bakımı'])
check("T71 yazım hatası olan işlem rapordaki doğru yazımına eşleşir",
      c71 and c71[0]['value'] == 'jeneratör bağlandı' and c71[0]['score'] >= 0.7, f"{c71}")
check("T72 belirgin şekilde daha uzun cümlelere WRAP edilmez (uzunluk koruması)",
      vn.match_text_candidates('jenerator baglandi', ['jeneratör bağlandı, kapı kilitlendi']) == []
      and vn.match_text_candidates('kontrol', ['kapi acik alarmi kontrol edildi']) == []
      and vn.match_text_candidates('ahmet', ['kemal']) == [], "eşik altı reddedildi")
check("T73 normalize_field: önce saha geçmişi, sonra rapor geneli; eşleşmezse None",
      (vn.normalize_field('kamal', ['ali'], ['kemal']) or {}).get('value') == 'kemal'
      and vn.normalize_field('zzz', ['kemal']) is None
      and vn.normalize_field('', ['kemal']) is None)

# --- 6c) Sesli not akışında geçmiş eşleştirmesi ------------------------------
api._telegram_bot = FAKE      # T51 save_telegram_config botu durdurmuştu
api._telegram_cfg['voice_confirm'] = True   # T51 kapalı bırakmıştı
api._omc_cache['personnel_list'] = ['kemal', 'ahmet']
api._omc_cache['action_list'] = ['jeneratör bağlandı']
_real_rec = dict((api._omc_cache.get('all_records') or [{}])[0])
api._omc_cache.setdefault('history_by_site', {})['B07_V1642_MANAVGAT_OYMAPINAR_OD'] = [
    {**_real_rec, 'site_name': 'B07_V1642_MANAVGAT_OYMAPINAR_OD',
     'personel': 'kemal', 'aciklama': 'jeneratör bağlandı'}]
api._tg_pending_notes = {}
TRANSCRIPT['text'] = 'kayıt manavgat oymapınar sahası, kamal ekibi, jeneratr baglandi'
hist_reply = api._telegram_voice_handler(voice_meta, CHAT)
check("T74 onay mesajı benzerlik eşleşmesini gösterir",
      'benzerlik' in hist_reply and 'kemal' in hist_reply and '"evet"' in hist_reply,
      hist_reply.split('\n')[0])
pend74 = api._tg_pending_notes.get(CHAT) or {}
check("T75 bekleyen notta eşlenmiş alanlar tutulur",
      (pend74.get('fields') or {}).get('ekip', {}).get('value') == 'kemal'
      and (pend74.get('fields') or {}).get('calisma', {}).get('value') == 'jeneratör bağlandı',
      f"{pend74.get('fields')}")
reply74 = api._telegram_handle_command({'intent': 'confirm'}, 'evet', CHAT)
api._omc_write_queue.join()
wb74 = openpyxl.load_workbook(OMC, data_only=True)
ws74 = wb74['OMC']
row74 = ws74.max_row
vals74 = (ws74.cell(row74, 11).value, ws74.cell(row74, 12).value)
wb74.close()
check("T76 OMC satırına rapordaki doğru yazım gider (kamal→kemal)",
      str(vals74[0]) == 'kemal' and str(vals74[1]) == 'jeneratör bağlandı'
      and 'benzerlik' in reply74, f"{vals74}")
check("T77 indekste 'written' kaydında eşleşme bilgisi var",
      ((vn.read_index(STORE)[0].get('fields') or {}).get('ekip') or {}).get('value') == 'kemal')
# eşleşmeyen alanlar ham metniyle korunur
api._tg_pending_notes = {}
TRANSCRIPT['text'] = 'kayıt manavgat oymapınar sahası, zeki ekibi, tamir edildi'
api._telegram_voice_handler(voice_meta, CHAT)
api._telegram_handle_command({'intent': 'confirm'}, 'evet', CHAT)
api._omc_write_queue.join()
wb75 = openpyxl.load_workbook(OMC, data_only=True)
ws75 = wb75['OMC']
row75 = ws75.max_row
vals75 = (ws75.cell(row75, 11).value, ws75.cell(row75, 12).value)
wb75.close()
check("T78 eşleşmeyen alanlar ham metniyle yazılır (zorlama yok)",
      str(vals75[0]) == 'zeki' and str(vals75[1]) == 'tamir edildi', f"{vals75}")
TRANSCRIPT['text'] = NOTE_TEXT
api._tg_pending_notes = {}

# --- 6e) Rol kelimeleriyle (etiketli) söyleyiş -------------------------------
# "kayıt <saha>, ekip <ekip>, çalışma <iş>" → kayıt sözcüğü sahayı, ekip/çalışma
# sözcükleri de KENDİNDEN SONRA gelen değeri belirler.
ROLE_CASES = [
    ("kayıt B07_V1642, ekip kemal, çalışma jeneratör bağlandı",
     'B07_V1642', 'kemal', 'jeneratör bağlandı'),
    ("kayıt 9354, ekip 3, çalışma saha kontrol yapıldı",
     '9354', '3', 'saha kontrol yapıldı'),
    ("kayıt manavgat oymapınar ekip kemal çalışma jeneratör bağlandı",
     'manavgat oymapınar', 'kemal', 'jeneratör bağlandı'),
    ("manavgat oymapınar, ekip kemal, çalışma jeneratör bağlandı",
     'manavgat oymapınar', 'kemal', 'jeneratör bağlandı'),
    ("kayıt manavgat oymapınar ekip kemal jeneratör bağlandı",
     'manavgat oymapınar', 'kemal', 'jeneratör bağlandı'),
    ("ekip kemal, çalışma jeneratör bağlandı", '', 'kemal', 'jeneratör bağlandı'),
    ("saha manavgat oymapınar, ekip kemal, çalışma bakım yapıldı",
     'manavgat oymapınar', 'kemal', 'bakım yapıldı'),
]
bad_role = []
for text, saha, ekip, calisma in ROLE_CASES:
    got = tb.parse_voice_note(text, today=TODAY)
    if (got['saha'], got['ekip'], got['calisma']) != (saha, ekip, calisma):
        bad_role.append((text, got))
check(f"T93 rol sözcükleri: kayıt→saha, ekip→ekip, çalışma→işlem ({len(ROLE_CASES)} vaka)",
      not bad_role, f"{bad_role[:2]}" if bad_role else "hepsi doğru")
check("T94 'saha kontrol yapıldı' işlem sayılır (saha etiketi değil)",
      tb.parse_voice_note('kayıt manavgat oymapınar sahası, kemal ekibi, saha kontrol yapıldı')['calisma']
      == 'saha kontrol yapıldı'
      and tb.parse_voice_note('kayıt manavgat oymapınar, ekip kemal')['saha'] == 'manavgat oymapınar')
check("T95 yazılı not: rol sözcüğüyle başlayan mesaj note niyetine gider",
      tb.parse_command('ekip kemal, çalışma bakım yapıldı')['intent'] == 'note'
      and tb.parse_command('çalışma bakım yapıldı')['intent'] == 'note'
      and tb.parse_command('kayıt B07_V1642')['intent'] == 'note')
check("T96 kullanım örneği ekip/çalışma etiketlerini anlatır",
      'ekip' in tb.VOICE_USAGE_TEXT.lower() and 'çalışma' in tb.VOICE_USAGE_TEXT.lower()
      and 'ekip' in tb.HELP_TEXT.lower() and 'çalışma' in tb.HELP_TEXT.lower())

# --- 6f) Rapor geçmişi: güçlü eşleşme UYGULANIR, zayıf eşleşme ÖNERİLİR ------
check("T97 güçlü eşleşme (≥0.7) rapordaki doğru yazımı uygular",
      (api._match_history_field('kamal', ['kemal']) or {}).get('value') == 'kemal')
f_weak = api._match_history_field('mehm', ['mehmet']) or {}
check("T98 zayıf eşleşme (0.55-0.7) UYGULANMAZ, geçmiş değeri öneri olur",
      not f_weak.get('value') and (f_weak.get('suggest') or {}).get('value') == 'mehmet',
      f"{f_weak}")
line_weak = appmod.Api._field_match_lines({'ekip': f_weak})
line_strong = appmod.Api._field_match_lines(
    {'ekip': {'raw': 'kamal', 'value': 'kemal', 'score': 0.8}})
check("T99 onay mesajı: öneri (💡) ve uygulanan (✔) satırları ayrı gösterilir",
      line_weak and '💡' in line_weak[0] and 'mehmet' in line_weak[0] and 'benzerlik' in line_weak[0]
      and line_strong and '✔' in line_strong[0] and 'kemal' in line_strong[0],
      f"{line_weak} | {line_strong}")

# uçtan uca: zayıf eşleşmede ham metin yazılır, yalnız öneri gösterilir
api._omc_cache['personnel_list'] = ['mehmet']
api._tg_pending_notes = {}
TRANSCRIPT['text'] = 'kayıt manavgat oymapınar, ekip mehm, çalışma bakım yapıldı'
weak_reply = api._telegram_voice_handler(voice_meta, CHAT)
pend_weak = (api._tg_pending_notes.get(CHAT) or {}).get('fields') or {}
check("T100 sesli notta zayıf eşleşme önerilir, otomatik değiştirilmez",
      '💡' in weak_reply and 'mehmet' in weak_reply
      and (pend_weak.get('ekip') or {}).get('value') in ('', None), weak_reply.split('\n')[0])
api._telegram_note_confirm(CHAT, True)
api._omc_write_queue.join()
wb_w = openpyxl.load_workbook(OMC, data_only=True)
row_w = wb_w['OMC'].max_row
vals_w = (str(wb_w['OMC'].cell(row_w, 11).value), str(wb_w['OMC'].cell(row_w, 12).value))
wb_w.close()
check("T100b ham metin yazıldı (zorlama yok)",
      vals_w == ('mehm', 'bakım yapıldı'), f"{vals_w}")
TRANSCRIPT['text'] = NOTE_TEXT
api._tg_pending_notes = {}

# --- 6g) Saha adı RAPORDAKİ yazımla yazılır -------------------------------
# Saha listesi Excel'i sahaları farklı yazıyor (EN07_85584_K9606_BELEK_…),
# rapora ise raporun kendi adı yazılmalı (B07_K9606_…_SVAAC).
RAPOR_SAHA = 'B07_K9606_BELEK_KARACAM_OTEL_SVAAC'
LISTE_SAHA = 'EN07_85584_K9606_BELEK_KARACAM_OTEL'
api._omc_cache.setdefault('history_by_code', {})['K9606'] = [
    {'site_name': RAPOR_SAHA, 'row_index': 2}]
api._omc_cache.setdefault('site_name_norm_set', set()).add(appmod.normalize_tr(RAPOR_SAHA))
check("T102 saha listesi adı raporun adına çevrilir",
      api._resolve_report_site_name(LISTE_SAHA) == RAPOR_SAHA,
      api._resolve_report_site_name(LISTE_SAHA))
check("T103 rapor adı aynen korunur, belirsiz ad DEĞİŞMEZ",
      api._resolve_report_site_name(RAPOR_SAHA) == RAPOR_SAHA
      and api._resolve_report_site_name('EN99_11111_Z9999_YOK') == 'EN99_11111_Z9999_YOK')
api._telegram_station_names = lambda: list(STATIONS) + [LISTE_SAHA]
note_site_reply = api._telegram_note_reply(
    CHAT, 'kayıt karacam otel, ekip ahmet, çalışma deneme', source='yazılı')
pend_site = api._tg_pending_notes.get(CHAT) or {}
check("T104 onayda rapor adı öne çıkar, saha listesi adı altında gösterilir",
      f'Raporda yazılacak ad: {RAPOR_SAHA}' in note_site_reply
      and f'saha listesi adı: {LISTE_SAHA}' in note_site_reply
      and pend_site.get('site_name') == RAPOR_SAHA
      and (pend_site.get('candidates') or [{}])[0].get('name') == LISTE_SAHA,
      note_site_reply.split('\n')[0])
api._telegram_note_confirm(CHAT, True)
api._omc_write_queue.join()
wb_s = openpyxl.load_workbook(OMC, data_only=True)
sites_on_disk = [str(wb_s['OMC'].cell(r, 2).value) for r in range(2, wb_s['OMC'].max_row + 1)]
wb_s.close()
check("T104b diske RAPOR adı yazıldı (saha listesi adı değil)",
      RAPOR_SAHA in sites_on_disk and LISTE_SAHA not in sites_on_disk,
      f"{sites_on_disk[-2:]}")
api._tg_pending_notes = {}
api._telegram_station_names = lambda: list(STATIONS)

# --- 6h) Açıklama parçası kuralı: kod birden çok saheye çıkarsa --------------
# Saha listesi adındaki bölüm öneki (EN07) ve plan no atılıp AÇIKLAMA parçası
# rapor adlarıyla karşılaştırılır; birebir aynı olan TEK aday seçilir.
AKCAY_LISTE = 'EN07_68621_B3282_AKCAY'
api._omc_cache.setdefault('history_by_code', {})['B3282'] = [
    {'site_name': 'B07_B3282_AKCAY', 'row_index': 3},
    {'site_name': 'B07_B3282_AKCAY_GES', 'row_index': 4}]
check("T105 kod iki saheye çıkıyor → açıklaması birebir aynı olan rapor adı seçildi",
      api._resolve_report_site_name(AKCAY_LISTE) == 'B07_B3282_AKCAY',
      api._resolve_report_site_name(AKCAY_LISTE))
api._omc_cache['history_by_code']['M8494'] = [
    {'site_name': 'B07_M8494_ANT_SOGUKSU_MOB', 'row_index': 5},
    {'site_name': 'GL07_M8494_SAHIL_PARK_MOBIL', 'row_index': 6}]
BELIRSIZ_LISTE = 'EN07_73017_M8494_ANT_TARIM_FUARI_MOB'
check("T106 açıklaması farklı adaylar varken yanlış saheye çevrilmez",
      api._resolve_report_site_name(BELIRSIZ_LISTE)
      not in ('B07_M8494_ANT_SOGUKSU_MOB', 'GL07_M8494_SAHIL_PARK_MOBIL'),
      api._resolve_report_site_name(BELIRSIZ_LISTE))
check("T107 açıklama parçası + saha listesi formatı tanınır",
      appmod.site_name_desc_key(LISTE_SAHA)
      == appmod.site_name_desc_key('B07_K9606_BELEK_KARACAM_OTEL')
      == ('BELEK', 'KARACAM', 'OTEL')
      and appmod.looks_like_station_list_name(LISTE_SAHA)
      and not appmod.looks_like_station_list_name(RAPOR_SAHA),
      f"{appmod.site_name_desc_key(LISTE_SAHA)}")
check("T108 saha listesi formatındaki ad için kullanıcı uyarılır",
      '⚠️' in appmod.Api._site_name_warning_lines(LISTE_SAHA)[0]
      and appmod.Api._site_name_warning_lines(RAPOR_SAHA) == [],
      f"{appmod.Api._site_name_warning_lines(LISTE_SAHA)}")
form_res = api.add_omc_report_entry({
    'site_name': LISTE_SAHA, 'personel': 'ahmet', 'aciklama': 'form ad çevirisi',
    'alarm_tarih': '10.10.2026', 'alarm_saat': '09:15'})
api._omc_write_queue.join()
check("T109 form kaydı yazılan RAPOR adını döndürür (ad değişti bilgisiyle)",
      form_res.get('success') and form_res.get('site_name') == RAPOR_SAHA
      and form_res.get('site_name_changed') is True
      and form_res.get('site_name_unmatched') is False,
      f"{form_res.get('site_name')} changed={form_res.get('site_name_changed')}")
unmatched_res = api.add_omc_report_entry({
    'site_name': 'EN99_11111_Z9999_YOK', 'personel': 'ahmet',
    'aciklama': 'eşleşmeyen ad'})
api._omc_write_queue.join()
check("T110 rapor/katalogda olmayan ad olduğu gibi yazılır + işaretlenir",
      unmatched_res.get('success')
      and unmatched_res.get('site_name') == 'EN99_11111_Z9999_YOK'
      and unmatched_res.get('site_name_unmatched') is True,
      f"{unmatched_res.get('site_name')} unmatched={unmatched_res.get('site_name_unmatched')}")
api._tg_pending_notes = {}

# --- 6d) Konum linki: "<saha adı/kodu> konum" --------------------------------
check("T80 niyet: konum (saha adı/kodu + konum harita kelimesi)",
      all(tb.parse_command(t)['intent'] == 'location'
          for t in ('manavgat oymapınar konum', 'B07_V1642 konum', '9354 konum',
                    'konum', 'harita manavgat', 'koordinat manavgat'))
      and tb.parse_command('manavgat oymapınar konum')['site_query'] == 'MANAVGAT OYMAPINAR'
      and tb.parse_command('KONUM MANAVGAT')['site_query'] == 'MANAVGAT')
check("T81 konum eski niyetleri bozmaz (mains/planned/note/jeneratör)",
      tb.parse_command('mains')['intent'] == 'mains'
      and tb.parse_command('antalya 12.10.2026', today=TODAY)['intent'] == 'planned'
      and tb.parse_command('kayıt manavgat sahası')['intent'] == 'note'
      and tb.parse_command('jeneratör')['intent'] == 'generators'
      and tb.parse_command('/yardim')['intent'] == 'help')
check("T82 yardım metni konum komutunu anlatır", 'konum' in tb.HELP_TEXT.lower()
      and 'konum' in tb.UNKNOWN_TEXT.lower())
check("T83 koordinat çıkarım: ayrı Enlem/Boylam + virgüllü sayı",
      appmod.station_coordinates({'Enlem': '37,81155', 'Boylam': '32,8779806'})
      == ('37.811550', '32.877981'))
check("T84 koordinat çıkarım: tek hücrede ikili; sınır dışı/boş reddedilir",
      appmod.station_coordinates({'Koordinatlar': '37,95000 32,46000'})
      == ('37.950000', '32.460000')
      and appmod.station_coordinates({'Koordinatlar': '12,50000 99,90000'}) == ('', '')
      and appmod.station_coordinates({}) == ('', ''))
check("T85 DCNMS bağlantısı: saha no → URL, tam URL korunur, DCNMS sütunu dışındakiler atılır",
      appmod.station_dcnms_links({'DCNMS 1': '9354'})
      == ['http://198.51.100.7/dcnms/realtime.php?site=9354']
      and appmod.station_dcnms_links({'DCNMS LINK': 'https://ex/dcnms/x?site=1'})
      == ['https://ex/dcnms/x?site=1']
      and appmod.station_dcnms_links({'Not': '9354'}) == [])

LOC_ENTRIES = [
    {'saha': 'B07_V1642_MANAVGAT_OYMAPINAR_OD', 'il': 'Antalya', 'ilce': 'Manavgat',
     'mahalle': 'Aşağıpınar Mah.',
     'extra': {'Enlem': '37,81155', 'Boylam': '32,8779806', 'DCNMS 1': '9354'}},
    {'saha': 'B42_A4895_IlginGirisi_SVAAC', 'il': 'Konya', 'ilce': 'Ilgın', 'mahalle': '',
     'extra': {'Koordinatlar': '37,95000 32,46000'}},
    {'saha': 'EN32_2_ISPARTA_ADLIYE', 'il': 'Isparta', 'ilce': 'Merkez', 'mahalle': '',
     'extra': {}},
]
api._telegram_station_entries = lambda: LOC_ENTRIES
loc1 = api._telegram_location_text('MANAVGAT OYMAPINAR')
check("T86 konum: koordinat + DCNMS linki gönderilir",
      'maps.google.com/?q=37.811550,32.877981' in loc1
      and 'DCNMS: http://198.51.100.7/dcnms/realtime.php?site=9354' in loc1
      and 'Aşağıpınar Mah.' in loc1, loc1.split('\n')[0])
check("T87 konum: saha koduyla da bulunur", 'MANAVGAT_OYMAPINAR' in api._telegram_location_text('B07_V1642'))
check("T88 konum: DCNMS saha numarasıyla da bulunur",
      'MANAVGAT_OYMAPINAR' in api._telegram_location_text('9354'))
loc4 = api._telegram_location_text('EN32_2_ISPARTA_ADLIYE')
check("T89 konum: koordinat yoksa isimle arama linki gönderilir",
      'isimle arama' in loc4 and 'https://maps.google.com/?q=EN32_2_ISPARTA_ADLIYE' in loc4, loc4)
check("T90 konum: eşleşme yoksa yol gösterir", 'bulamadım' in api._telegram_location_text('zart zurt'))
check("T91 konum: boş sorgu örnek verir", 'manavgat oymapınar konum' in api._telegram_location_text(''))
loc_handler = api._telegram_handle_command(
    {'intent': 'location', 'site_query': 'MANAVGAT OYMAPINAR'},
    'manavgat oymapınar konum', CHAT)
check("T92 konum komutu handler'dan geçer, sohbet notu eklenir",
      'maps.google.com' in loc_handler and f'Sohbet kimliğin: {CHAT}' in loc_handler,
      loc_handler.split('\n')[0])

# --- 7) İsteğe bağlı: gerçek yerel Whisper -----------------------------------
appmod.speech_to_text.transcribe = REAL_TRANSCRIBE   # stub'ı geri al
sample = os.path.join('testdata', 'voice_sample.oga')
model_root = os.path.join(os.getcwd(), 'models')
model_ready = os.path.isdir(os.path.join(model_root, 'models--Systran--faster-whisper-small'))
if stt.available() and os.path.isfile(sample) and model_ready:
    t0 = time.time()
    res = stt.transcribe(sample, model_size='small', download_root=model_root, language='en')
    first = time.time() - t0
    check("T60 gerçek Whisper: OGG/Opus ses → metin (ffmpeg gerekmez)",
          bool(res['text'].strip()) and res['language'] == 'en' and res['duration'] > 4,
          f"{first:.1f} sn · {res['text']!r}")
    hits = sum(1 for w in ('site', 'team', 'connected') if w in res['text'].lower())
    check("T61 çözümleme beklenen kelimeleri içerir", hits >= 2, f"{hits}/3 · {res['text']!r}")
    check("T62 model süreç içinde önbelleğe alınır",
          stt.status(os.getcwd(), model_root)['loaded_models'],
          f"{stt.status(os.getcwd(), model_root)['loaded_models']}")
    t1 = time.time()
    stt.transcribe(sample, model_size='small', download_root=model_root, language='tr')
    print(f"      (bilgi) ikinci çağrı {time.time() - t1:.1f} sn (model önbellekte)", flush=True)
else:
    skip("T60-T62 gerçek Whisper testi", "(model/kurulum yok)")

failed = [x for x in results if not x[1]]
print(f"\nSONUC: {len(results) - len(failed)}/{len(results)} PASS"
      + (f" · {len(skipped)} atlandı" if skipped else ""))
sys.exit(1 if failed else 0)
