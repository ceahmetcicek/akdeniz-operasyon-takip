# -*- coding: utf-8 -*-
"""Mains + kesinti bildirimi: yalnız aktif Mains alarmı olan sahalar, her kesinti bir kez.

Ağsız: Windows bildirimi sahte fonksiyonla yakalanır. JS tarafı (hangi sahaların
gönderileceği) kaynak metninden kilitlenir; davranış Node benzetimiyle doğrulandı.
"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import app
import api_stations

results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


calls = []
api_stations.plyer_notification.notify = lambda **k: calls.append(k)
api = app.Api.__new__(app.Api)
api._notified_outage_keys = set()

hits = [
    {'saha': 'B03_V6117_X', 'tur': 'ariza', 'ilce': 'Dinar', 'outage_no': '9'},
    {'saha': 'B03_D5669', 'tur': 'planli', 'ilce': 'Dinar', 'tarih': '2026-11-04', 'baslangic': '09:00-16:00'},
]
r1 = api.send_live_mains_notification(hits)
check('ilk çağrı 2 sahayı bildirir', r1.get('notified') == 2 and len(calls) == 1, str(r1))
msg = calls[0]['message'] if calls else ''
check('başlık mains + kesinti', calls and calls[0]['title'].startswith('⚡ Mains + Kesinti: 2 saha'))
check('arıza / planlı ayrımı', '🚨 arıza' in msg and '📅 planlı 09:00-16:00' in msg, msg)
check('ilçeye göre gruplu', '📍 Dinar:' in msg)
r2 = api.send_live_mains_notification(hits)
check('aynı kesinti ikinci kez bildirilmez', r2.get('notified') == 0 and len(calls) == 1)
r3 = api.send_live_mains_notification([{'saha': 'B03_V6117_X', 'tur': 'ariza', 'ilce': 'Dinar', 'outage_no': '10'}])
check('aynı sahada YENİ kesinti bildirilir', r3.get('notified') == 1 and len(calls) == 2)
check('boş liste sessiz', api.send_live_mains_notification([]).get('notified') == 0 and len(calls) == 2)

js = open(os.path.join(BASE, 'src', 'app.js'), encoding='utf-8').read()
fn = js[js.index('function _owsMainsOutageHits('):]
fn = fn[:fn.index('\n    }\n')]
check('JS: eşleştirme tabloyla aynı (findExcelStationCached)', 'findExcelStationCached(it)' in fn)
check('JS: temizlenmiş mains alarmı sayılmaz', 'it.cleared' in fn)
check('JS: planlı yalnız bugünkü', 'o.tarih === today' in fn)
check('JS: generator satırları sayılmaz (yalnız _owsStationItems)', '_owsStationItems' in fn and 'GEN_IN_SERVICE' not in fn)
check('JS: bildirim yardımcı üzerinden gider', 'const hitItems = _owsMainsOutageHits();' in js)

print('\n%d/%d geçti' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
