# -*- coding: utf-8 -*-
"""Generator in Service → Mains: Kapı okumasında ayrı `gen_items`, Kapı listesi değişmez (ağsız).

CDP çağrısı sahte yanıtla değiştirilir; REST (sanal ızgara) yolu da sınanır.
"""
import json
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
import live_sources

results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


REC = [
    {'meName': 'SITE_A', 'alarmName': 'Door Open Alarm', 'latestOccurUtc': ''},
    {'meName': 'SITE_A', 'alarmName': 'Generator in Service', 'latestOccurUtc': ''},
    {'meName': 'SITE_B', 'alarmName': 'Generator In Service', 'latestOccurUtc': '', 'cleared': True},
    {'meName': 'SITE_C', 'alarmName': 'Generator in Service', 'latestOccurUtc': ''},
]
kapi = live_sources.live_grid_items(REC, ['door', 'kapı'])
check('REST Kapı listesine generator karışmaz', [it['name'] for it in kapi] == ['SITE_A']
      and kapi[0]['alarmType'] == 'Door Open Alarm', str(kapi))
gens = {it['name']: it for it in live_sources.live_grid_gen_items(REC)}
check('REST generator satırları ayrı toplanır', set(gens) == {'SITE_A', 'SITE_B', 'SITE_C'})
check('temizlenmiş işareti korunur', gens['SITE_B']['cleared'] is True and gens['SITE_C']['cleared'] is False)
check('Tüm Alarmlar (anahtar sözcüksüz) satırları korunur',
      len(live_sources.live_grid_items(REC, None)) == 3)   # saha başına tek (eski davranış)

# --- _scrape_cdp_tab: DOM gen + REST gen birleşir ---
payload = {
    'items': [{'name': 'SITE_A', 'alarmType': 'Door Open Alarm', 'cleared': False}],
    'gen': [{'name': 'SITE_D', 'alarmType': 'Generator in Service', 'cleared': False}],
    'debug': {},
    'grid': {'buckets': {'0': REC}, 'totals': {'0': 4}},
    'gridDebug': {},
}
caps = []


def fake(ws, js, timeout=None, await_promise=False):
    caps.append(js)
    return json.dumps(payload)


live_sources.cdp_evaluate_js = fake
api = app.Api.__new__(app.Api)
res = api._scrape_cdp_tab({'webSocketDebuggerUrl': 'ws://x', 'title': 'Kapı'}, ['door', 'kapı'])
names = sorted(it['name'] for it in res.get('gen_items') or [])
check('gen_items: DOM + REST birleşik', names == ['SITE_A', 'SITE_B', 'SITE_C', 'SITE_D'], str(names))
check('Kapı listesi yalnız kapı alarmı', [it['alarmType'] for it in res['items']] == ['Door Open Alarm'],
      str(res['items']))
res_all = api._scrape_cdp_tab({'webSocketDebuggerUrl': 'ws://x', 'title': 'Tüm Alarmlar'}, None, mode='all')
check('Tüm Alarmlar yanıtında gen_items yok (satırlar listede)', 'gen_items' not in res_all)
js = caps[0]
check('DOM: generator satırı anahtar sözcükten muaf', "var isGen = (mode !== 'all') && GEN_RE.test(alarmName || '');" in js
      and 'if (!isGen && keywords && keywords.length > 0)' in js)
check('DOM: generator ayrı listeye gider', 'gen: genItems' in js)

# --- arayüz ---
ajs = open(os.path.join(BASE, 'src', 'app.js'), encoding='utf-8').read()
fn = ajs[ajs.index('function _owsGenItems('):]
fn = fn[:fn.index('\n    }\n')]
check('JS: Kapı gen_items saklanır', 'if (Array.isArray(res.gen_items)) _kapiGenItems = res.gen_items;' in ajs)
check('JS: Mains generator kaynağı Kapı + Tüm Alarmlar', '_kapiGenItems' in fn and '_tumalarmStationItems' in fn)
check('JS: temizlenmişler gösterilmez', 'it.cleared' in fn)
check('JS: Tüm Alarmlar gelince Mains tazelenir',
      ajs.count("if (_liveRenderChanged('owsgen', _owsGenItems()) && selectedCategory === 'ows') renderTable();") >= 2)

print('\n%d/%d geçti' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
