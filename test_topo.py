# -*- coding: utf-8 -*-
"""Main Topology (🔍 Saha sekmesi) backend testleri — tarayıcı/CDP gerekmez.

Kapsanan:
  - `_topo_search_terms`: önce metnin kendisi, sonra güçlü saha kodları (bölüm öneki atlanır)
  - `topo_search`: kod ile ikinci tur, boş sonuç, hata yolları, terim sırası
  - `topo_site` / `topo_alarms`: kimlik (children) önbelleği, alt nesneden asıl sahaya
    yönlendirme (retarget) sonrası önbelleğin doğru anahtarla dolması, hata yolları
  - `_topo_build_js`: şablon jetonlarının tümünün doldurulduğu
  - `topo_deactivate` / `_dea_per_cell`: hücre bazlı sonuç (🔒 Kilitli Sahalar kaydı için)
  - arayüz kancaları: 🔒 Kilitli Sahalar sekmesi, saha oto-yenileme denetimleri,
    sekme anahtarı ↔ `index.html` düğmesi tutarlılığı
"""
import datetime
import json
import os
import re
import sys
import tempfile
import time
import webbrowser

sys.stdout.reconfigure(encoding='utf-8')

import app

import live_sources
import outage_sources
# GEÇMİŞ TESTLERİ ASLA KULLANICININ DOSYASINA YAZMASIN: canlı kaynak geçmişi
# gerçekte `live_sources_history.json`'a yazılır; burada geçici bir yola alınır.
_TEST_TMP = tempfile.mkdtemp(prefix='kesinti_live_hist_')
live_sources.LIVE_HISTORY_FILE = os.path.join(_TEST_TMP, 'live_sources_history.json')
# `import app` sırasında diskteki (gerçek) geçmiş belleğe alınmış olabilir: bu
# dosya testlerin yazacağı yer değil ve o durum geçiş olarak sayılırsa TEST
# SIRASINDA gerçek bir masaüstü bildirimi gidebilir → bellek baştan başlatılır.
app.live_history_reset()

passed = 0
failed = 0


def check(label, got, want):
    global passed, failed
    if got == want:
        passed += 1
        print(f"  OK   {label}: {got!r}")
    else:
        failed += 1
        print(f"  FAIL {label}: {got!r} != {want!r}")


class FakeApi(app.Api):
    """_topo_eval sahte: gerçek Chrome/CDP gerekmez.

    Çağrılan op'a göre önceden tanımlı yanıtları döndürür; hangi op'ların hangi
    parametrelerle çağrıldığını kaydeder.
    """

    def __init__(self, search_results=None, children=None, site_result=None,
                 missing=False, chrome_unavailable=False, run_result=None):
        super().__init__()
        self.search_results = search_results if search_results is not None else {}
        self.children = children if children is not None else []
        self.site_result = site_result or {}
        self.missing = missing
        self.chrome_unavailable = chrome_unavailable
        self.run_result = run_result
        self.calls = []
        self.run_calls = []

    def _topo_eval(self, js, timeout=120, await_promise=True):
        op = json.loads(re.search(r'var OP = (".*?");', js).group(1))
        kw = json.loads(re.search(r'var kw = (".*?");', js).group(1)) if op == 'search' else None
        obj = json.loads(re.search(r'var (?:objId|obj0) = (".*?");', js).group(1)) if op in ('site', 'alarms', 'children') else None
        kids_arg = json.loads(re.search(r'var kids = (\[.*?\]);', js).group(1)) if op in ('site', 'alarms') else None
        self.calls.append({"op": op, "kw": kw, "obj": obj, "kids": kids_arg})

        if self.chrome_unavailable:
            return {"ok": False, "chrome_unavailable": True, "error": "Main Topology sekmesi bulunamadi."}
        if op == 'status':
            return {"ok": True, "hasSearchBox": True, "user": "test"}
        if op == 'search':
            res = self.search_results.get(kw, [])
            return {"ok": True, "amount": len(res), "results": res}
        if op == 'children':
            return {"ok": True, "children": self.children if not self.missing else []}
        if op == 'run':
            return self._fake_mml_run(js)
        if op in ('site', 'alarms'):
            if self.missing and not (kids_arg or self.children):
                return {"ok": False, "error": f"Saha topolojide bulunamadi (objId={obj})"}
            base = dict(self.site_result)
            base.setdefault('site', {"objId": obj, "nativeNe": "NE=9058", "resId": "res-1",
                                     "neNumber": "9058", "rruCount": 4, "name": "GL42_A3788_Ketenli"})
            base.setdefault('kids', self.children)
            base['ok'] = True
            return base
        return {"ok": False, "error": "bilinmeyen op"}

    def _fake_mml_run(self, js):
        """MML 'run' op'ini sahteleyerek komutu KAYDEDER — AĞA HİÇ ÇIKMAZ.

        Bu zorunlu: gerçek `_mml_eval` (DEA CELL…) canlı şebekede çalışır; unit testlerde
        komutun gerçekten gidiyor olmasını engellemek esas önceliktir.
        """
        op = json.loads(re.search(r'var OP = ("[^"]*");', js).group(1))
        items = json.loads(re.search(r'var ITEMS = (\[.*?\]);', js).group(1))
        self.run_calls.append({
            'items': items,
            'dry': re.search(r'var DRY = (\w+);', js).group(1) == 'true',
            'cmd': json.loads(re.search(r'var CMD = ("[^"]*");', js).group(1)),
            'op': op,
        })
        if self.run_result is not None:
            return self.run_result
        return {"ok": True, "verifiers": [{"params": ["Local Cell ID"]}], "right": {"rights": []},
                "highRisk": {}, "results": [{"itemStatus": 4, "result": "Operation succeeded."}]}

    def _mml_eval(self, js, timeout=120, await_promise=True):
        """Gerçek MML evaluator'ü KAPATIR: 'run' kaydolur, ağ kullanılmaz."""
        op = json.loads(re.search(r'var OP = ("[^"]*");', js).group(1))
        if op != 'run':
            return {"ok": False, "error": f"sahte MML: bilinmeyen op {op}"}
        return self._fake_mml_run(js)


NE_RESULT = {"id": 177165, "name": "GL42_A3788_Ketenli", "type": "BTS3900", "ipAddr": "198.51.100.58"}
CHILD_RESULT = {"id": 177170, "name": "EN42_69523_A3788_Ketenli@GL42_A3788_Ketenli",
                "type": "eNodeBFunction", "ipAddr": ""}
CHILDREN = [
    {"objId": 178631, "nativeId": "NE=9058,RRU=0_0_80", "resId": "rru-1"},
    {"objId": 177165, "nativeId": "NE=9058", "resId": "res-1"},
]

print("--- _topo_search_terms: kod çıkarımı ---")
check("düz kod", app.Api._topo_search_terms("a3788"), ["a3788"])
check("büyük harf kod", app.Api._topo_search_terms("A3788"), ["A3788"])
terms = app.Api._topo_search_terms("EN07_68521_B3016_LARA_TURIZM_SVA")
check("Excel adında metin önce", terms[0], "EN07_68521_B3016_LARA_TURIZM_SVA")
check("5 haneli kod ikinci", terms[1], "68521")
check("güçlü kod üçüncü", terms[2], "B3016")
check("bölüm öneki (EN07) kod sayılmaz", "EN07" in terms, False)
check("boş metin", app.Api._topo_search_terms(""), [])
check("en fazla 6 terim", len(app.Api._topo_search_terms(
    "EN07_68521_B3016_LARA_TURIZM_SVA_V6825_A2978_N0796_02548")), 6)

print("--- topo_search: ilk terim bulur ---")
api = FakeApi(search_results={"a3788": [NE_RESULT, CHILD_RESULT]})
res = api.topo_search("a3788")
check("success", res["success"], True)
check("term", res["term"], "a3788")
check("sonuç sayısı", len(res["results"]), 2)
check("tried tek terim", len(res["tried"]), 1)
check("tek çağrı yapıldı", len(api.calls), 1)

print("--- topo_search: metin boş çıkarsa kod ile ikinci tur ---")
api2 = FakeApi(search_results={"B3016": [NE_RESULT]})
res2 = api2.topo_search("EN07_68521_B3016_LARA")
check("success", res2["success"], True)
check("kullanılan terim kod", res2["term"], "B3016")
check("denenen terimler", [t["term"] for t in res2["tried"]], ["EN07_68521_B3016_LARA", "68521", "B3016"])
check("ilk tur boş döndü", res2["tried"][0]["count"], 0)

print("--- topo_search: hiç sonuç yok ---")
api3 = FakeApi(search_results={})
res3 = api3.topo_search("ZZZZZZ")
check("success yine True", res3["success"], True)
check("sonuç boş", res3["results"], [])
check("not var", bool(res3.get("note")), True)

print("--- topo_search: sekme yok / boş kelime ---")
api4 = FakeApi(chrome_unavailable=True)
res4 = api4.topo_search("a3788")
check("success False", res4["success"], False)
check("chrome_unavailable taşınır", res4["chrome_unavailable"], True)
check("boş kelime hatası", app.Api().topo_search("")["error"], "Arama kelimesi bos.")

print("--- topo_site: çocuklar önbelleğe alınır ve tekrar sorulmaz ---")
api5 = FakeApi(search_results={"a3788": [NE_RESULT]}, children=CHILDREN)
site = api5.topo_site(177165, "GL42_A3788_Ketenli")
check("success", site["success"], True)
check("site op çağrıldı", api5.calls[-1]["op"], "site")
check("children önce çekildi", api5.calls[0]["op"], "children")
check("site çağrısına çocuklar geçildi", len(api5.calls[-1]["kids"]), 2)
check("önbellek doldu", "177165" in api5._topo_children_cache, True)
al = api5.topo_alarms(177165, "GL42_A3788_Ketenli")
check("alarms op çağrıldı", api5.calls[-1]["op"], "alarms")
check("alarms için children TEKRAR sorulmadı", [c["op"] for c in api5.calls].count("children"), 1)
check("alarms success", al["success"], True)
check("objId olmadan hata", api5.topo_site("")["error"], "Saha objId belirtilmedi.")

print("--- topo_site: alt nesne → asıl saha (retarget) önbelleği ---")
api6 = FakeApi(search_results={"a3788": [NE_RESULT, CHILD_RESULT]},
               children=[{"objId": 177170, "nativeId": "NE=9058,ENODEBFUNCTION=0", "resId": "child-1"}],
               site_result={"site": {"objId": 177165, "nativeNe": "NE=9058", "resId": "res-1",
                                     "neNumber": "9058", "rruCount": 4, "name": "GL42_A3788_Ketenli"},
                            "kids": CHILDREN})
child_site = api6.topo_site(177170, CHILD_RESULT["name"])
check("retarget sonucu NE objId", child_site["site"]["objId"], 177165)
check("önbellek SONUÇ objId ile doldu", "177165" in api6._topo_children_cache, True)
check("önbellekteki çocuk sayısı", len(api6._topo_children_cache["177165"]["children"]), 2)
check("sonraki yenileme önbellekten", len(api6._topo_children_cached(177165)), 2)

print("--- önbellek süresi (10 dk) ---")
api6._topo_children_cache["177165"]["ts"] = time.time() - 601
api6.calls.clear()
api6._topo_children_cached(177165)
check("süre dolunca yeniden çekilir", api6.calls[0]["op"], "children")

print("--- topo_site: bulunamayan saha ---")
api7 = FakeApi(missing=True)
bad = api7.topo_site(999999, "YOK")
check("success False", bad["success"], False)
check("hata mesajı", bad["error"].startswith("Saha topolojide bulunamadi"), True)

print("--- _topo_build_js: jetonlar doldurulur ---")
js = app.Api._topo_build_js(FakeApi(), 'site', keyword='a3788', obj_id='177165',
                            name='GL42_A3788_Ketenli', children=CHILDREN)
for token in ('__OP__', '__KEYWORD__', '__OBJ_ID__', '__NAME__', '__CHILDREN_JSON__'):
    check(f"{token} dolduruldu", token in js, False)
check("op JS'e yazıldı", '"site"' in js, True)
check("objId JS'e yazıldı", '"177165"' in js, True)
check("çocuklar JS'e JSON olarak gömüldü", '"NE=9058,RRU=0_0_80"' in js, True)

print("--- _topo_cell_band: kademe (800/1800/2600/5g/diger) ---")
# Gerçek değerler: `LST CELL` ile doğrulandı (A3776: 11-13→b20/800, 31-33→b3/1800,
# 61-63→b28/700, 71-73→b8/900, 81-83→b1/2100; NR 61-63).
for cid, want in [('11', '800'), ('12', '800'), ('13', '800'), ('14', '800'), ('16', '800'),
                  ('31', '1800'), ('32', '1800'), ('33', '1800'), ('35', '1800'),
                  ('51', '2600'), ('52', '2600'), ('53', '2600'),
                  ('71', '900'), ('72', '900'), ('73', '900'), ('74', '900'),
                  ('81', '2100'), ('82', '2100'), ('83', '2100'), ('84', '2100'),
                  ('61', 'diger'), ('62', 'diger')]:
    check(f"LTE {cid}", app.Api._topo_cell_band('LTE(FDD)', cid), want)
check("NR → 5g", app.Api._topo_cell_band('NR(FDD)', '61'), '5g')
check("NR adı 'nr' geçen LTE → 5g", app.Api._topo_cell_band('LTE(FDD)', '71', 'nrCell'), '5g')
check("id 60 → 5g", app.Api._topo_cell_band('LTE(FDD)', '60'), '5g')
check("GSM 1292 → diger (800'e düşmez)", app.Api._topo_cell_band('GSM', '1292'), 'diger')
check("GSM 151 → diger", app.Api._topo_cell_band('GSM', '151'), 'diger')
check("UMTS 13935 → diger", app.Api._topo_cell_band('UMTS', '13935'), 'diger')
check("tek haneli LTE → diger", app.Api._topo_cell_band('LTE(FDD)', '7'), 'diger')
check("boş id → diger", app.Api._topo_cell_band('LTE(FDD)', ''), 'diger')

print("--- _topo_annotate_cells: band + özet ---")
apiA = FakeApi()
annotated = apiA._topo_annotate_cells({"cells": [
    {"rat": "LTE(FDD)", "cellId": "11", "name": "x"},
    {"rat": "LTE(FDD)", "cellId": "12", "name": "x"},
    {"rat": "LTE(FDD)", "cellId": "31", "name": "x"},
    {"rat": "LTE(FDD)", "cellId": "71", "name": "x"},
    {"rat": "NR(FDD)", "cellId": "61", "name": "x"},
    {"rat": "GSM", "cellId": "1292", "name": "x"},
]})
check("hücreye band yazıldı", [c["band"] for c in annotated["cells"]],
      ["800", "800", "1800", "900", "5g", "diger"])
check("özet 800", annotated["bandCounts"]["800"], 2)
check("özet 900", annotated["bandCounts"]["900"], 1)
check("özet 1800", annotated["bandCounts"]["1800"], 1)
check("özet 2100", annotated["bandCounts"]["2100"], 0)
check("özet 2600", annotated["bandCounts"]["2600"], 0)
check("özet 5g", annotated["bandCounts"]["5g"], 1)
check("özet diger", annotated["bandCounts"]["diger"], 1)
check("kademe sırası", list(app.Api.TOPO_BAND_ORDER),
      ['800', '900', '1800', '2100', '2600', '5g', 'diger'])
check("cells yoksa dokunulmaz", apiA._topo_annotate_cells({"ok": True}).get("bandCounts"), None)

print("--- topo_site: hücreler band ile işaretlenir ---")
api8 = FakeApi(children=CHILDREN, site_result={"cells": [
    {"rat": "LTE(FDD)", "cellId": "11", "name": "a"},
    {"rat": "LTE(FDD)", "cellId": "31", "name": "b"}]})
site8 = api8.topo_site(177165, "GL42_A3788_Ketenli")
check("site success", site8["success"], True)
check("cell band'leri", [c["band"] for c in site8["cells"]], ["800", "1800"])
check("bandCounts taşınır", site8["bandCounts"]["800"], 1)

print("--- _dea_command_for_cell: DEA komut üretimi (LTE/NR) ---")
c = app.Api._dea_command_for_cell({"rat": "LTE(FDD)", "cellId": "11", "cellDn": "NE=12691,CELL=11_0"})
check("LTE hedef NE", c["ne"], "NE=12691")
check("LTE komut (DEA CELL)", c["command"], "DEA CELL: LOCALCELLID=11;")
c3 = app.Api._dea_command_for_cell({"rat": "NR(FDD)", "cellId": "61", "cellDn": "NE=12691,NRCELL=61_0"})
check("NR komut (DEA NRCELL)", c3["command"], "DEA NRCELL: NRCELLID=61;")
c4 = app.Api._dea_command_for_cell({"rat": "GSM", "cellId": "1275", "cellDn": "NE=12226,GCELL=1275"})
check("GSM hedef NE", c4["ne"], "NE=12226")
check("GSM komut (DEA GCELL)", c4["command"], "DEA GCELL: IDTYPE=BYID, CELLID=1275;")
check("UMTS desteklenmez (LOGICRNCID yok)", app.Api._dea_command_for_cell(
    {"rat": "UMTS", "cellId": "13935", "cellDn": "NE=3509,UCELL=13935_1096"}), None)
check("dn yoksa None", app.Api._dea_command_for_cell({"rat": "LTE", "cellId": "11"}), None)
check("id sayı değilse None", app.Api._dea_command_for_cell(
    {"rat": "LTE", "cellId": "11_0", "cellDn": "NE=12691,CELL=11_0"}), None)

print("--- topo_deactivate: dry ön kontrol + gerçek çalıştırma ---")
CELLS = [{"rat": "LTE(FDD)", "cellId": "11", "cellDn": "NE=12691,CELL=11_0", "name": "a"},
         {"rat": "LTE(FDD)", "cellId": "31", "cellDn": "NE=12691,CELL=31_0", "name": "b"},
         {"rat": "GSM", "cellId": "1275", "cellDn": "NE=12226,GCELL=1275", "name": "g"}]
api9 = FakeApi(run_result={"ok": True, "verifiers": [{"params": ["Local Cell ID"]}],
                          "right": {"rights": []}, "highRisk": {}})
d = api9.topo_deactivate(CELLS, dry=True)
check("dry success", d["success"], True)
check("dry flag", d["dry"], True)
check("dry sayı (GSM DAHİL)", d["count"], 3)
check("dry komutlar (LTE + GSM)", [x["command"] for x in d["commands"]],
      ["DEA CELL: LOCALCELLID=11;", "DEA CELL: LOCALCELLID=31;",
       "DEA GCELL: IDTYPE=BYID, CELLID=1275;"])
check("atlanan yok", len(d["skipped"]), 0)
check("JS dry=true", api9.run_calls[-1]["dry"], True)
check("öge başına cmd", api9.run_calls[-1]["items"][0].get("cmd"), "DEA CELL: LOCALCELLID=11;")
api10 = FakeApi(run_result={"ok": True, "highRisk": {},
                           "results": [{"itemStatus": 4}, {"itemStatus": 4}]})
r = api10.topo_deactivate(CELLS)
check("gerçek success", r["success"], True)
check("okCount", r["okCount"], 2)
check("çalıştırma dry=false", api10.run_calls[-1]["dry"], False)
check("hücre bazlı sonuç taşınır", [c["ok"] for c in r["cells"]], [True, True, True])
check("hücre bazlı sonuç cellId", [c["cellId"] for c in r["cells"]], ["11", "31", "1275"])

print("--- _dea_per_cell: MML satırları hücre bazına indirgenir ---")
ITEMS = [{'ne': 'NE=12691', 'site': 'NE=12691,CELL=11_0', 'rat': 'LTE(FDD)', 'cellId': '11'},
         {'ne': 'NE=12691', 'site': 'NE=12691,CELL=31_0', 'rat': 'LTE(FDD)', 'cellId': '31'}]
ROWS = [{'site': 'NE=12691,CELL=11_0', 'itemStatus': 4, 'result': 'Operation succeeded.'},
        {'site': 'NE=12691,CELL=31_0', 'itemStatus': 1, 'result': 'Failure: cell busy'}]
pc = app.Api._dea_per_cell(ITEMS, ROWS, True)
check("iki hücre", len(pc), 2)
check("başarılı hücre ok", pc[0]["ok"], True)
check("başarısız hücre ok", pc[1]["ok"], False)
check("durum kodu taşınır", pc[1]["status"], 1)
check("hata metni taşınır", pc[1]["detail"], "Failure: cell busy")
check("ne/rat/cellId korunur", (pc[0]["ne"], pc[0]["rat"], pc[0]["cellId"]), ('NE=12691', 'LTE(FDD)', '11'))
check("satır yoksa genel sonuç (başarılı)", [x["ok"] for x in app.Api._dea_per_cell(ITEMS, [], True)], [True, True])
check("satır yoksa genel sonuç (başarısız)", [x["ok"] for x in app.Api._dea_per_cell(ITEMS, [], False)], [False, False])
check("boş girdi", app.Api._dea_per_cell([], [], True), [])
api11 = FakeApi(run_result={"ok": True, "highRisk": {}, "results": [
    {"site": "NE=12691,CELL=11_0", "itemStatus": 4},
    {"site": "NE=12691,CELL=31_0", "itemStatus": 1}]})
r11 = api11.topo_deactivate(CELLS)
check("karışık sonuç okCount", r11["okCount"], 1)
check("karışık sonuç hücre bazı", [(c["cellId"], c["ok"]) for c in r11["cells"]],
      [("11", True), ("31", False), ("1275", True)])

print("--- _act_command_for_cell / topo_activate: AKTİVE (ACT CELL / ACT NRCELL) ---")
check("LTE aktive komutu", app.Api._act_command_for_cell(
    {"rat": "LTE(FDD)", "cellId": "11", "cellDn": "NE=12691,CELL=11_0"})["command"],
    "ACT CELL: LOCALCELLID=11;")
check("NR aktive komutu", app.Api._act_command_for_cell(
    {"rat": "NR", "cellId": "26", "cellDn": "NE=35089,NRCELL=26"})["command"],
    "ACT NRCELL: NRCELLID=26;")
check("GSM aktive komutu", app.Api._act_command_for_cell(
    {"rat": "GSM", "cellId": "1275", "cellDn": "NE=12226,GCELL=1275"})["command"],
    "ACT GCELL: IDTYPE=BYID, CELLID=1275;")
check("dn yoksa None (act)", app.Api._act_command_for_cell({"rat": "LTE", "cellId": "11"}), None)
api_act = FakeApi(run_result={"ok": True, "verifiers": [], "right": {"rights": []}, "highRisk": {}})
da = api_act.topo_activate(CELLS, dry=True)
check("aktive dry success", da["success"], True)
check("aktive dry komutlar", [x["command"] for x in da["commands"]],
      ["ACT CELL: LOCALCELLID=11;", "ACT CELL: LOCALCELLID=31;",
       "ACT GCELL: IDTYPE=BYID, CELLID=1275;"])
check("aktive atlanan yok", len(da["skipped"]), 0)
api_act2 = FakeApi(run_result={"ok": True, "highRisk": {},
                               "results": [{"itemStatus": 4}, {"itemStatus": 4}]})
ra = api_act2.topo_activate(CELLS)
check("aktive gerçek success", ra["success"], True)
check("aktive okCount", ra["okCount"], 2)
check("aktive hücre bazlı sonuç", [c["ok"] for c in ra["cells"]], [True, True, True])
check("aktive çalıştırma dry=false", api_act2.run_calls[-1]["dry"], False)
check("aktive öge başına cmd", api_act2.run_calls[-1]["items"][0].get("cmd"), "ACT CELL: LOCALCELLID=11;")

print("--- arayüz kancaları (index.html · src/app.js) ---")
ROOT = os.path.dirname(os.path.abspath(__file__))
RUNTIME_MODULES = ['api_app.py', 'api_mml.py', 'api_omc.py', 'api_ows.py', 'api_rtn.py', 'api_station_edit.py', 'api_stations.py', 'api_telegram.py', 'api_topo.py', 'app_paths.py', 'code_fresh.py', 'js_snippets.py', 'lazy.py', 'live_sources.py', 'omc_excel.py', 'outage_sources.py', 'rtn.py', 'site_ident.py', 'station_tools.py']
with open(os.path.join(ROOT, 'index.html'), encoding='utf-8') as f:
    html = f.read()
with open(os.path.join(ROOT, 'src', 'app.js'), encoding='utf-8') as f:
    js = f.read()
import glob as _glob
_RUNTIME = ['app.py'] + sorted(os.path.basename(_p) for _p in _glob.glob(os.path.join(ROOT, '*.py'))
                               if os.path.basename(_p) in RUNTIME_MODULES)
py = ''
for _n in _RUNTIME:
    with open(os.path.join(ROOT, _n), encoding='utf-8') as f:
        py += f.read() + '\n'

check("🔒 ayrı kategori sekmesi YOK (Saha altında)", 'id="tab-kilitli"' not in html, True)
check("🔒 panel", 'id="kilitli-section"' in html, True)
check("🔒 liste alanı", 'id="kilitli-list"' in html, True)
check("🔒 sayaç", 'id="kilitli-count"' in html, True)
check("🔒 arama kutusu", 'id="kilitli-search"' in html, True)
check("⚡ TEDAŞ ana sekmesi", 'id="tab-tedas"' in html, True)
check("⚡ TEDAŞ alt görünümleri",
      'id="tedas-sub-planli"' in html and 'id="tedas-sub-ariza"' in html, True)
check("saha oto-yenileme aralığı seçimi", 'id="saha-refresh-select"' in html, True)
check("alarm değişim göstergesi", 'id="saha-alarm-changes"' in html, True)
check("son yenileme etiketi", 'id="saha-last-refresh"' in html, True)

# Sekme anahtarı ↔ index.html düğmesi birebir olmalı (sekme çubuğu donmasın)
def_m = re.search(r'const TAB_DEFS = \[(.*?)\n    \];', js, re.S)
TAB_KEYS_UI = re.findall(r"key: '([a-z]+)'", def_m.group(1)) if def_m else []
check("TAB_DEFS okundu", len(TAB_KEYS_UI) >= 10, True)
check("🏗️ ayrı Board sekmesi YOK (Saha altında)", 'id="tab-board"' not in html, True)
check("🏗️ Board paneli Saha'da gösterilir",
      "boardSection.style.display = (cat === 'saha') ? '' : 'none'" in js, True)
check("🏗️ Board açılışta boşaltılır",
      'function boardResetView(' in js and 'BoardParser.clear();' in js, True)
check("🏗️ Board aktif saha etiketi", 'id="board-active-site"' in html, True)
check("🛠️ MML tek tık düğmesi", 'id="mml-run-quick-btn"' in html, True)
check("🛠️ MML hızlı çalıştırma fonksiyonu", 'function mmlRunQuick(' in js, True)
check("TAB_DEFS TEDAŞ içerir", 'tedas' in TAB_KEYS_UI, True)
check("TAB_DEFS planli/ariza/kilitli İÇERMEZ",
      [k for k in ('planli', 'ariza', 'kilitli') if k in TAB_KEYS_UI], [])
check("her sekme için index.html düğmesi var",
      [k for k in TAB_KEYS_UI if ('id="tab-%s"' % k) not in html], [])
map_m = re.search(r'const tabs = \{([^}]*)\};', js)
mapped = re.findall(r"([a-z]+): 'tab-", map_m.group(1)) if map_m else []
check("selectCategory haritası tüm sekmeleri kapsar",
      [k for k in TAB_KEYS_UI if k not in mapped], [])
check("kilitli paneli Saha'da gösterilir",
      "kilitliSection.style.display = (cat === 'saha') ? '' : 'none'" in js, True)
check("TEDAŞ tıklaması Planlı/Arıza'ya yönlenir", "if (cat === 'tedas')" in js, True)
check("TEDAŞ açılışında aktif arıza öncelikli",
      "lastTedasCat === 'ariza' || allActiveMatched.length > 0" in js, True)
check("AEDAŞ aktif saat T ayırıcısı",
      outage_sources.format_hhmm('2026-11-03T23:04:00.000+03:00'), '23:04')
check("AEDAŞ aktif saat boşluk ayırıcısı",
      outage_sources.format_hhmm('2026-11-03 23:04:00'), '23:04')
check("global aramada aktif arıza planlıdan önce",
      js.find("if (activeMap[s.saha]) return") >= 0
      and js.find("if (activeMap[s.saha]) return") < js.find("if (plannedMap[s.saha]) return"), True)
check("analizde tablo tek kez çizilir (çift DOM render yok)",
      "_showResultsPane(false);" in js
      and "if (_renderTableAfterAnalysis(isAutoRefresh)) initResizers();" in js, True)
check("otomatik yenileme tablo imzası",
      "function _tableRenderSignature(" in js
      and "function _renderTableAfterAnalysis(" in js, True)
check("aynı veride tablo yeniden çizilmez",
      "sig === _lastTableRenderSignature" in js
      and js.count("_lastTableRenderSignature = _tableRenderSignature();") >= 2, True)

for fn in ('sahaStartAutoRefresh', 'sahaStopAutoRefresh', 'sahaAutoTick', 'sahaUpdateAutoLabel',
           'loadKilitli', 'saveKilitli', 'kilitliRecord', 'kilitliSyncFromCells', 'renderKilitli',
           'kilitliExportCsv', 'kilitliGoToGroupIdx', 'kilitliRemoveGroupIdx', 'kilitliClearAll'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("kilitli kayit anahtari user* (diske yedeklenir)",
      "const LOCKED_STORAGE = 'userLockedCells';" in js, True)
check("saha oto-yenileme anahtari user*",
      "const SAHA_REFRESH_STORAGE = 'userSahaRefreshSec';" in js, True)
check("kayit diske yazilabilir",
      app.Api._clean_user_settings({'userLockedCells': '[]', 'userSahaRefreshSec': '10'}),
      {'userLockedCells': '[]', 'userSahaRefreshSec': '10'})
bad = api10.topo_deactivate([{"rat": "UMTS", "cellId": "1", "cellDn": "NE=1,UCELL=1_1"}])
check("uygun hücre yoksa success False", bad["success"], False)
check("uygun hücre yoksa skipped", len(bad["skipped"]), 1)

print("--- saha tablolari: siralama + filtre + kaydirma (arayüz) ---")
for fn in ('sahaSortBy', 'sahaFilter', 'sahaFilterClear', '_sahaFilterBar', '_sahaTh',
           '_sahaSortRows', '_sahaMatch', '_sahaCmp', '_renderSahaAlarms'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("sabit (sticky) baslık", 'position:sticky' in js, True)
check("kaydırılabilir gövde (max-height+auto)", "max-height:' + SAHA_TABLE_MAX_H + '; overflow:auto" in js, True)
check("tablo gövde yüksekliği tanımlı", 'const SAHA_TABLE_MAX_H = ' in js, True)
check("filtre kutusu id'si tablo adıyla üretiliyor", "'saha-' + table + '-q'" in js, True)
check("alarm tablosunda 'yalnız aktif' filtresi", 'function sahaAlarmOnlyActive(' in js, True)

# Sütun ↔ sıralama değeri tutarlılığı: değeri olmayan sütun sessizce sıralamaz
m_cols = re.search(r'const _SAHA_CELL_COLS = \[(.*?)\n    \];', js, re.S)
cell_col_keys = set(re.findall(r"key: '(\w+)'", m_cols.group(1))) if m_cols else set()
m_val = re.search(r'const _SAHA_CELL_VAL = \{(.*?)\n    \};', js, re.S)
cell_val_keys = set(re.findall(r'(\w+): c =>', m_val.group(1))) if m_val else set()
check("hücre sütunları okundu", len(cell_col_keys), 11)
check("her hücre sütununun sıralama değeri var", sorted(cell_col_keys - cell_val_keys), [])

m_al = re.search(r'const _SAHA_ALARM_COLS = \[(.*?)\n    \];', js, re.S)
alarm_block = m_al.group(1) if m_al else ''
check("alarm sütunları okundu", len(re.findall(r"key: '(\w+)'", alarm_block)), 9)
check("her alarm sütununda val fonksiyonu var",
      len(re.findall(r"key: '(\w+)'", alarm_block)), len(re.findall(r'val: a =>', alarm_block)))

# Kilitli Sahalar tablosu: başlıkta kullanılan her anahtarın sıralama değeri olmalı
th_keys = set(re.findall(r"_sahaTh\('kilitli', '(\w+)'", js))
m_kv = re.search(r'const _KILITLI_VAL = \{(.*?)\n    \};', js, re.S)
kilitli_val_keys = set(re.findall(r'(\w+): g =>', m_kv.group(1))) if m_kv else set()
check("kilitli tablo başlıkları okundu", len(th_keys), 9)
check("her kilitli sütununun sıralama değeri var", sorted(th_keys - kilitli_val_keys), [])

print("--- kapı açık: temizlenen alarm (varsayılan: HEMEN kaldır) ---")
check("kapı temizlenme süresi seçimi", 'id="kapi-grace-select"' in html, True)
check("kapı grace ayarı kalıcı (user*)", "const KAPI_GRACE_STORAGE = 'userKapiGraceMin';" in js, True)
check("kapı grace varsayılanı: hemen kaldır (0 dk)", 'isNaN(v) ? 0 : v;' in js, True)
check("kapı grace eski 5 dk varsayılanı geçişi (v2)",
      "const KAPI_GRACE_VERSION = 'userKapiGraceDefaultV2';" in js, True)
check("kapı grace 'hemen kaldır' varsayılan seçili", 'value="0" selected' in html, True)
for fn in ('kapiApplyGrace', 'kapiGraceItems', 'kapiPurgeGrace', 'kapiStartGraceTimer',
           'kapiClearedBadge', 'kapiStatusText', 'kapiSetGraceMin', 'applyKapiGraceSec'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
# Temizlenen işareti satıra taşınmazsa rozet/yeşil şerit kaybolur (gerçek regresyon)
check("temizlenen işaretleri satıra taşınıyor", '}, grace));' in js, True)
check("kapı grace açılışta uygulanır", 'applyKapiGraceSec();' in js, True)

print("--- elle ekleme: başka kullanıcının kapattığı hücreler ---")
check("hücre listesinde 🔒 Liste sütunu", "{ key: 'locklist'," in js, True)
check("kayıtlı hücre tespiti (NE+RAT+cell id)", 'function _kilitliEntryForCell(' in js, True)
check("kapalı hücre tespiti (availability + adminStatus)",
      ('function _sahaCellLooksClosed(' in js) and ('function _sahaCellAdminClosed(' in js), True)
check("kapanma zamanı hücre alarmından türetilir", 'function _kilitliCloseTimeForCell(' in js, True)
check("kapalı hücresi olan saha sayısı", 'function _kilitliOpenSiteCount(' in js, True)
check("saha listesinde kapatılacak hücre komutu türetilir", 'function _deaCmdFor(' in js, True)
for fn in ('kilitliAddManual', 'kilitliManualShow', 'kilitliAddSite', '_sahaCellLockCell',
           '_kilitliSiteAgg', '_kilitliSiteChip', 'kilitliSetSiteFilterIdx',
           '_kilitliStateShort'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
# Hücre bazlı tek tek ekleme yerine sahanın kapalı TÜM hücreleri tek onayla eklenir.
check("saha bazlı 'kapalıları listeye ekle' düğmesi", 'onclick="kilitliAddSite()"' in js, True)
check("modal: kim kapattı / not alanı", 'kilitli-add-note' in js, True)
check("modal: onay + vazgeç", ('kilitli-add-ok' in js) and ('kilitli-add-cancel' in js), True)
check("elle eklenen kayıt origin=manual taşır", "origin: 'manual', note: noteStr," in js, True)
check("DEA kaydı origin=dea taşır", "origin: 'dea', note: '', tsSource: 'cmd'" in js, True)
# Bizim kapattığımız hücre sonradan elle eklense bile kaynağı 'dea' kalmalı
check("elle ekleme bizim DEA kaydını 'manual'e düşürmez",
      "origin: prev.origin === 'dea' ? 'dea' : 'manual'," in js, True)
# Elle eklenen hücre ŞU AN kapalı görülüyorsa kanıt hazır (sawDown), açık görünüyorsa kanıt beklenir
check("elle ekleme kanıtı hücrenin gerçek durumuna bağlı", 'sawDown: closedNow,' in js, True)
check("elle ekleme kanıt ölçütü kapanma ölçütüyle aynı", 'const closedNow = _sahaCellLooksClosed(c);' in js, True)
# Kapanma ölçütü: admin tarafından kapatılan hücre 'Normal' availability ile gelse bile kapalı sayılır
# (aksi halde başka kullanıcının admin'den kapattığı hücrenin kaydı hemen 'açıldı'ya düşerdi)
m_sync = re.search(r'function kilitliSyncFromCells\(.*?\n    \}', js, re.S)
check("senkron kapanma ölçütü: admin kapatması da kapalı sayılır",
      bool(m_sync) and '_sahaCellLooksClosed(c)' in m_sync.group(0), True)
# Komut sonradan çalıştırıldığında elle girilen 'kim kapattı' notu silinmemeli
check("komut sonrası not korunur", "{ note: prev.note || entry.note }" in js, True)
check("zaman kaynağı işaretlenir (tahmini ↔ alarm)", 'tsSource: t.from' in js, True)
check("saha özeti rozeti + saha filtresi", 'kilitliSetSiteFilterIdx(' in js, True)
check("CSV'de kaynak + not sütunu", ("'Kaynak'," in js) and ("'Not'," in js), True)
check("index.html'de SAHA bazlı ekleme ipucu", 'Sahayı listeye ekle' in html, True)
check("index.html'de aktive etme yönlendirmesi", 'Aktive Et' in html, True)
# "Sahaları göstermiyor" kök nedeni: tüm sütunlar gizli kaydedilirse tablo boş görünür
check("sütun görünürlük koruması var", 'function _sanitizeColumnSettings(' in js, True)
check("bozuk kayıtta varsayılana dönülüyor", 'if (allHidden) return { ...DEFAULT_COLUMN_SETTINGS };' in js, True)
check("çekirdek saha sütunları gizlenemiyor", "const CORE_STATION_COLUMNS = ['saha', 'il', 'ilce', 'mahalle'];" in js, True)

print("--- yeni: saha bazlı kilitli liste + hücre aktive + ayarlanabilir tablo ---")
check("kilitli liste SAHA bazlı gruplanır", 'function _kilitliSiteGroups(' in js, True)
check("saha bazlı aktive düğmesi", 'kilitliActivateGroupIdx(' in js, True)
check("saha bazlı listeden çıkarma", 'kilitliRemoveGroupIdx(' in js, True)
check("saha bazlı gruplanınca sıralama değeri", 'cells: g => g.closed * 1000 + g.count,' in js, True)
check("hücre seçiminden aktive etme düğmesi", 'sahaActivateSelected()' in js, True)
check("aktive onay penceresi (yeşil · kind='act')", "kind === 'act'" in js, True)
check("aktive ön kontrolü backend çağırır", 'api.topo_activate(' in js, True)
check("aktive sonrası kilit kaydı 'yeniden açıldı'", 'function kilitliMarkReopened(' in js, True)
check("backend: topo_activate tanımlı", 'def topo_activate(self, cells, dry=False):' in py, True)
check("backend: ACT komut tablosu",
      "TOPO_ACT_BY_RAT = (('LTE', 'ACT CELL', 'LOCALCELLID'), ('NR', 'ACT NRCELL', 'NRCELLID'))" in py, True)
check("deaktif düğmesi küçültüldü (kompakt)",
      'padding:0.28rem 0.6rem; font-size:0.74rem; font-weight:700;' in js, True)
check("hücre tablosu: sütun genişliği sürükleme", 'function sahaCellColResizeStart(' in js, True)
check("hücre tablosu: colgroup üretir", 'function sahaCellColgroup(' in js, True)
check("hücre tablosu: satır yüksekliği kontrolü", 'function sahaCellSetRowPad(' in js, True)
check("hücre tablosu: genişlik kalıcı (user*)", "const SAHA_CELL_WIDTHS_KEY = 'userSahaCellWidths';" in js, True)
check("hücre tablosu: düzen açılışta yüklenir", 'sahaCellLoadLayout();' in js, True)
check("başlıkta genişlik tutamacı", 'resizeKey' in js, True)

print("--- yeni: GSM kapatma/açma + canlı taramada 'cleared' + kısmi mains ---")
check("backend: GSM BSC komut tablosu",
      "TOPO_BSC_BY_RAT = (('GSM', 'DEA GCELL', 'ACT GCELL'),)" in py, True)
check("backend: hücre komutu ortak üretici", 'def _cell_cmd_spec(cls, cell, kind):' in py, True)
check("canlı tarama: DURUM sütunu okunur", 'var statusColIdx = -1;' in py, True)
check("canlı tarama: cleared durumu türetilir", 'function isClearedStatus(' in py, True)
check("canlı tarama: satır nesnesi cleared taşır", 'cleared: isClearedStatus(statusTxt)' in py, True)
check("canlı tarama: aktif satır temizlenmişi yener",
      'else if (collected[key].cleared && !itemObj.cleared) {' in py, True)
check("canlı okuma: kısmi okuma bayrağı", "out['partial'] = True" in py, True)
check("kapı: 'cleared' işaretliler temizlendi sayılır",
      'if (it.cleared) clearedNow[k] = it; else active[k] = it;' in js, True)
check("kapı: aktif liste 'cleared' olanları dışlar",
      '_allKapi.filter(it => !it.cleared)' in js, True)
check("kapı: temizlenenler iki yoldan bulunur",
      '_kapiPrevItems = active;' in js, True)
check("mains: kısmi okumada liste korunur",
      'if (res.partial && _owsStationNames.length)' in js, True)

print("--- hücre seçimi (satır kutuları + toplu işler) ---")
check("hücre tablosunda seçim kutusu", 'id="saha-cells-selall"' in js, True)
for fn in ('sahaCellToggleSel', 'sahaCellToggleSelIdx', 'sahaCellRowClickIdx',
           'sahaCellSelectShown', 'sahaCellClearSel', '_sahaSelectedCells',
           'sahaDeactivateSelected', 'kilitliManualShowSelected'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("seçim anahtarı hücre anahtarıyla aynı (sıralama/filtre bozmaz)",
      '_sahaCellSel[_sahaCellKey(c)]' in js, True)
check("satır tıklaması da seçer (düğme/kutu hariç)",
      "t.closest('button, input, a')" in js, True)
check("metin seçiliyken (kopyalama) satır seçimi tetiklenmez",
      'window.getSelection' in js, True)
check("seçim çubuğu: seçilenleri deaktive",
      'sahaDeactivateSelected()' in js, True)
check("seçim çubuğu: seçilenleri listeye ekle",
      'kilitliManualShowSelected()' in js, True)
check("seçim çubuğu: görünenlerin tümünü seç / temizle",
      ('sahaCellSelectShown(true)' in js) and ('sahaCellClearSel()' in js), True)
check("yeni saha seçilince hücre seçimi sıfırlanır",
      bool(re.search(r'function sahaSelectSite\(.*?\n    \}', js, re.S)) and
      '_sahaCellSel = {};' in re.search(r'function sahaSelectSite\(.*?\n    \}', js, re.S).group(0), True)
# Seçim varsa yalnız SEÇİLEN hücreler hedeflenir (kademe filtresi değil)
check("deaktive akışı seçim kabul eder",
      'async function sahaDeactivateClick(pick, scopeText, clearSel)' in js, True)
check("seçim kapsamı onay penceresinde yazar",
      "'seçili ' + sel.length + ' hücre'" in js, True)
check("başlıktaki kutu yarı-seçim (indeterminate) gösterir",
      'selAll.indeterminate =' in js, True)
check("seçimli satır görsel olarak işaretli",
      "rgba(56,189,248,0.14)" in js, True)
check("seçimle yapılan iş sonrası kutular temizlenir",
      "if (pending.clearSel && _sahaSelectedCells().length) _sahaCellSel = {};" in js, True)
check("hücre tablosu boş satırı 12 sütun kapsar", 'colspan="12"' in js, True)
# Gerçek hata: seçim başlığı sticky değildi — tablo kaydırılınca sabit başlıkların
# altında kalıyor ve tıklama başka başlığa gidiyordu (kutu hiç çalışmıyordu).
check("seçim başlığı sabit (sticky)", 'position:sticky; top:0; z-index:3;' in js, True)

print("--- deaktive düğmesi: 3 kademeli (800/1800/2600 · kalan · hepsi) ---")
check("ana katman grubu tanımlı", "const _DEA_MAIN_BANDS = ['800', '1800', '2600'];" in js, True)
for fn in ('_deaIsMain', '_deaGroupCells', '_deaBandsLabel', '_deaSegHtml',
           '_deaSegmentGroup', '_deaScopeText', 'sahaDeactivateGroup'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js, True)
check("üç grup (main/nr/all) tanımlı",
      all(("kind: '%s'" % k) in js for k in ('main', 'nr', 'all')), True)
# Her sahada tüm teknolojiler yok: etiketler sahada VAR OLAN kademelerden kurulur
check("sol segment etiketi sahaya göre (bulunan kademeler)",
      "(_deaBandsLabel(main) || '800/1800/2600')" in js, True)
# Orta segment = 5G (RAT'ında NR geçen hücreler). 900/2100/700/GSM 'tanımsız' sayılır ve
# YALNIZ 'Hepsi' ile kapanır (kullanıcı isteği).
check("5G ölçütü: RAT'ında NR geçen hücreler",
      ('function _deaIsNr(' in js) and ("rat.indexOf('NR') !== -1" in js), True)
check("orta segment etiketi: 🔒 5G (NR)", "label: '🔒 5G (NR)'" in js, True)
check("kalan grubu (rest) kaldırıldı", "'rest'" not in js, True)
check("tanımsız kademeler 'Hepsi' tooltip'inde anılır",
      '900/2100/700/GSM dahil tanımlanmamış kademeler de kapanır' in js, True)
check("5G kapsam yazısı cell id'leriyle", "'5G (NR): ' + (_deaIdsLabel(cells) || '-')" in js, True)
check("hücresi olmayan grup pasif (disabled)", "(en ? '' : 'disabled ')" in js, True)
check("segmentler tek parça görünsün (köşe yuvarlama)", "'12px 0 0 12px'" in js, True)
# Eski tek 'Deaktive Et (n)' düğmesi kaldırıldı (yerine 3 kademeli grup geldi)
check("eski tek düğme kaldırıldı", "'🔒 Deaktive Et ('" not in js, True)
check("onay penceresi kapsamı tek yerden yazılır", "_esc(pending.scope) + '</strong>)" in js, True)
check("eski kapsam değişkeni kalmadı", 'scopeTxt' not in js, True)
check("kullanılmayan _sahaCurrentCells kaldırıldı", 'function _sahaCurrentCells(' not in js, True)

print("--- pywebview köprüsü: 'find_excel_files is not a function' düzeltmesi ---")
for fn in ('_apiHas', '_apiWait', '_apiCall'):
    check(f"JS fonksiyonu: {fn}", ('function %s(' % fn) in js or ('async function %s(' % fn) in js, True)
m_lel = re.search(r'async function loadExcelList\(.*?\n    \}', js, re.S)
lel_body = m_lel.group(0) if m_lel else ''
check("dosya listesi köprüyü bekler (koruma önce)",
      ("if (!_apiHas('find_excel_files')) {" in lel_body) and
      ("await _apiCall('find_excel_files')" in lel_body), True)
# Köprü geç gelirse PES ETME: yöntem görününce başlangıç/liste kendiliğinden tamamlanır
check("köprü gelmezse liste kendiliğinden yüklenir (pes etmez)",
      "_apiWhenReady('find_excel_files', () => loadExcelList()" in js, True)
check("bekleme mesajı (kullanıcıya kapat-aç dedirtmez)", 'Uygulama köprüsü bekleniyor' in js, True)
check("yedek başlangıç yolu yöntem gelince çalışır (yoklama)",
      'const iv = setInterval(() => {' in js, True)
check("çok gecikirse bilgi verir, vazgeçmez",
      'Uygulama köprüsü (pywebview) gecikti' in js, True)
check("eski hatalı yedek koşul kaldırıldı",
      'if (!apiReady && window.pywebview) {' not in js, True)
check("köprü hiç gelmezse anlaşılır hata (sessiz TypeError yok)",
      "'Uygulama köprüsü hazır değil (' + name + ')'" in js, True)
# Başlangıç TEK yerden yürür (olay + yoklama aynı yeri çağırır) → işler iki kez çalışmaz
check("başlangıç tek fonksiyon (runStartup) ve tek kez çalışır",
      ("function runStartup() {" in js) and ("if (_startupDone) return;" in js), True)
check("pywebviewready olayı köprüyü bekleyen sarmalayıcıyı çağırır",
      "window.addEventListener('pywebviewready', _onBridgeReady)" in js, True)
check("olay gelse bile yöntem yoksa bekler (_onBridgeReady)",
      ("function _onBridgeReady() {" in js) and
      ("_apiWhenReady('find_excel_files', runStartup, 400, 150)" in js), True)
_steps_m = re.search(r"\[\[owsInit, 'ows'\].*?\]\]", js, re.S)
_STEPS_TXT = _steps_m.group(0) if _steps_m else ''
check("başlangıçta köprü adımları korumalı (ham TypeError sıçramaz)",
      all(s in _STEPS_TXT for s in ('owsInit', 'tumalarmInit', 'startLiveTimers',
                                    'initOmcReport', 'codeFreshnessInit',
                                    'liveStatusInit')), True)
# DOMContentLoaded: köprü yokken dosya alanı "Dosyalar taranıyor..." yazısında kalmaz
check("sayfa açılışında liste/bekleme durumu hemen gösterilir",
      "loadExcelList();\n\n      // Ensure E=G and F=H" in js, True)
# Kullanıcıya artık "pencereyi kapatıp yeniden açın" dedirtilmiyor
check("'pencereyi kapatıp yeniden açın' metni kalmadı",
      'kapatıp yeniden açın' not in js, True)

print("--- pywebview köprü bekçisi (app.bridge_watchdog) ---")


class _FakeWin:
    def __init__(self, js_result=None, js_error=None):
        self.loads = 0
        self._res = js_result
        self._err = js_error

    def evaluate_js(self, script):
        if self._err:
            raise RuntimeError(self._err)
        return self._res

    def load_url(self, url):
        self.loads += 1


check("köprü bekçisi tanımlı", callable(getattr(app, 'bridge_watchdog', None)), True)
check("köprü yoklama JS'i find_excel_files'ı sorar",
      'find_excel_files' in app.BRIDGE_PROBE_JS, True)
w_ok = _FakeWin(js_result='{"pv":"object","api":true,"n":70,"fef":true}')
r_ok = app.bridge_watchdog(w_ok, 'index.html', delay=0, attempts=3, wait_between=0)
check("köprü hazırsa pencere YENİDEN YÜKLENMEZ", w_ok.loads, 0)
check("köprü hazırsa tanı döner", r_ok.get('fef'), True)
w_bad = _FakeWin(js_result='{"pv":"object","api":true,"n":0,"fef":false}')
r_bad = app.bridge_watchdog(w_bad, 'index.html', delay=0, attempts=3, wait_between=0)
check("köprü boşsa pencere yeniden yüklenir (2 kez)", w_bad.loads, 2)
check("köprü boşsa sonuç fef=False", r_bad.get('fef'), False)
w_err = _FakeWin(js_error='sayfa yanıt vermiyor')
app.bridge_watchdog(w_err, 'index.html', delay=0, attempts=2, wait_between=0)
check("sayfa yanıt vermiyorsa pencere bozulmaz (reload yok)", w_err.loads, 0)

print("--- 🩺 çalışan kodun tazeliği (pencere ↔ disk) ---")

check("code_freshness tanımlı", callable(getattr(app, 'code_freshness', None)), True)
check("açılış anlık görüntüsü alındı (en az 5 dosya)", len(app.CODE_SNAPSHOT) >= 5, True)
_SNAP_PATHS = {app._code_rel(p) for p in app.CODE_SNAPSHOT}
check("anlık görüntüde app.py", 'app.py' in _SNAP_PATHS, True)
check("anlık görüntüde src/app.js", 'src/app.js' in _SNAP_PATHS, True)
check("anlık görüntüde index.html", 'index.html' in _SNAP_PATHS, True)
check("anlık görüntüde src/style.css", 'src/style.css' in _SNAP_PATHS, True)
check("yerel modüller de izleniyor (ör. telegram_bot.py)", 'telegram_bot.py' in _SNAP_PATHS, True)

_info0 = app.code_freshness()
check("değişiklik yoksa stale False", _info0['stale'], False)
check("changed boş", _info0['changed'], [])
check("açılış anı bildirilir", bool(_info0['started']), True)
check("izlenen dosya sayısı bildirilir", _info0['checked'] >= 5, True)

# Gerçek dosyanın mtime'ı değişince stale olmalı; test sonrası GERİ alınır
_fresh_target = os.path.join(ROOT, 'src', 'style.css')
_fst = os.stat(_fresh_target)
try:
    _future = time.time() + 300
    os.utime(_fresh_target, (_future, _future))
    _info1 = app.code_freshness()
    check("mtime değişince stale True", _info1['stale'], True)
    check("değişen dosya doğru bildirildi",
          [c['path'] for c in _info1['changed']], ['src/style.css'])
    check("değişen dosyanın saati bildirilir", bool(_info1['changed'][0]['mtime']), True)
finally:
    os.utime(_fresh_target, (_fst.st_atime, _fst.st_mtime))
check("mtime geri alınınca stale False", app.code_freshness()['stale'], False)

# Boyut değişimi de yakalanır (mtime aynı kalsa bile)
_bst = os.stat(_fresh_target)
app.CODE_SNAPSHOT[_fresh_target] = (_bst.st_mtime, _bst.st_size + 1)
check("boyut farkı da stale sayılır", app.code_freshness()['stale'], True)
app.CODE_SNAPSHOT[_fresh_target] = (_bst.st_mtime, _bst.st_size)
check("geri alınınca yine temiz", app.code_freshness()['stale'], False)

# Arayüzün çağırdığı yol: Api.get_code_freshness
_finfo = app.Api().get_code_freshness()
check("Api.get_code_freshness sözlük döner", isinstance(_finfo, dict), True)
check("yanıt stale/changed/started anahtarlarını taşır",
      all(k in _finfo for k in ('stale', 'changed', 'started', 'checked')), True)
check("backend yöntemi tanımlı", 'def get_code_freshness(self)' in py, True)

# Arayüz kancaları (uyarı DURUM SATIRINDA gösterilir)
check("durum satırı elemanı mevcut", 'id="loader-status"' in html, True)
check("tazelik kontrol fonksiyonu", 'async function codeFreshnessCheck()' in js, True)
check("tazelik başlatıcı (açılışta hemen + aralıklı)", 'function codeFreshnessInit()' in js, True)
check("kontrol aralığı sabiti (60 sn)", 'const CODE_FRESHNESS_MS = 60000;' in js, True)
check("başlangıç akışına bağlı", "[codeFreshnessInit, 'tazelik']" in js, True)
check("köprü yöntemi çağrılıyor", "_apiCall('get_code_freshness')" in js, True)
check("uyarı 'warn' tipiyle gösterilir", "setStatus(_codeStaleText(info), 'warn')" in js, True)
check("uyarıda yeniden başlatma önerisi",
      'KesintiTakip.vbs ile yeniden başlatın' in js, True)
check("uyarı 'ESKİ sürümü çalıştırıyor' der", 'ESKİ sürümü çalıştırıyor' in js, True)
check("çok dosyalıysa sayı gösterilir", '(list.length - 1)' in js, True)
check("kontrol sessizce geçilebilir (hata fırlatmaz)",
      bool(re.search(r'catch \(e\) \{ /\* tazelik', js)), True)
with open(os.path.join(ROOT, 'src', 'style.css'), encoding='utf-8') as f:
    css = f.read()
check("CSS: turuncu uyarı sınıfı (.status-msg.warn)", '.status-msg.warn' in css, True)

print("--- 🔌 canlı kaynaklar (Chrome CDP · OSSFace · MML) ---")

check("yoklama tanımlı", callable(getattr(app, 'live_sources_probe', None)), True)
check("bağlılık kuralı tanımlı", callable(getattr(app, 'live_sources_connected', None)), True)
check("tek satır özet üretici tanımlı", callable(getattr(app, 'live_sources_summary', None)), True)
check("ipucu üretici tanımlı", callable(getattr(app, 'live_sources_hint', None)), True)
check("ana port 9222 (yedek 9223)", app.CDP_PORTS, (9222, 9223))
check("OSSFace sekme işareti", app.OSSFACE_TAB_MARK, 'ossfacewebsite')
check("MML sayfası adresi sabiti", app.MML_CONNECT_URL.startswith('https://'), True)

# Kapasiteli yollar: port KAPALI senaryosu deterministik olarak sınanır (gerçek ağa çıkılmaz)
class _NoNet:
    def get(self, *a, **k):
        raise RuntimeError('connection refused')


_real_requests = live_sources.requests
live_sources.requests = _NoNet()
try:
    check("Chrome kapalıyken port sessizce None", app._cdp_json(9222, '/json/version', 0.2), None)
    _off = live_sources.live_sources_probe()
    check("yoklama çökmez, chrome=False der", _off['chrome'], False)
    check("kapalıyken bağlı değil", app.live_sources_connected(_off), False)
finally:
    live_sources.requests = _real_requests
check("requests geri yüklendi", live_sources.requests is _real_requests, True)

# Gerçek yoklama (yalnız 127.0.0.1 debug portu; Chrome açık olsa da olmasa da sözlük döner)
_live = live_sources.live_sources_probe()
check("yoklama sözlük döner", isinstance(_live, dict), True)
check("yoklama anahtarları tam",
      all(k in _live for k in ('chrome', 'port', 'browser', 'pages', 'ossface', 'mml',
                               'mmlLogin', 'connectUrl')), True)

# Karar kuralları (ağ gerekmez)
check("Chrome kapalıyken bağlı değil", app.live_sources_connected({'chrome': False}), False)
check("MML sekmesi yokken bağlı değil",
      app.live_sources_connected({'chrome': True, 'mml': False}), False)
check("MML oturumsuzsa bağlı değil",
      app.live_sources_connected({'chrome': True, 'mml': True, 'mmlLogin': True}), False)
check("Chrome + MML hazırsa bağlı",
      app.live_sources_connected({'chrome': True, 'mml': True}), True)

check("bağlıyken tek satır özet",
      app.live_sources_summary({'chrome': True, 'port': 9222,
                                'browser': 'Chrome/155.0.8059.40', 'ossface': 3, 'mml': True}),
      'CDP 9222 · Chrome 155 · OSSFace 3 sekme · MML hazır')
check("Chrome yokken özet", app.live_sources_summary({'chrome': False}),
      'Chrome CDP kapalı (9222/9223)')
check("MML sekmesi yokken özet",
      app.live_sources_summary({'chrome': True, 'port': 9222, 'browser': '', 'ossface': 1}),
      'CDP 9222 · OSSFace 1 sekme · MML sekmesi yok')
check("MML oturumsuz özet",
      app.live_sources_summary({'chrome': True, 'port': 9223, 'browser': '', 'ossface': 1,
                                'mml': True, 'mmlLogin': True}),
      'CDP 9223 · OSSFace 1 sekme · MML sekmesi OTURUMSUZ (giriş sayfasında)')
check("Chrome kapalıysa ipucu 'Chrome'u Aç & Bağlan' der",
      "Chrome'u Aç & Bağlan" in live_sources.live_sources_hint({'chrome': False}), True)
check("MML sekmesi yoksa ipucu adresi verir",
      app.MML_CONNECT_URL in live_sources.live_sources_hint({'chrome': True, 'mml': False}), True)
check("MML oturumsuzsa ipucu yeniden giriş der",
      'yeniden giriş' in live_sources.live_sources_hint({'chrome': True, 'mml': True, 'mmlLogin': True}), True)

# Arayüzün çağırdığı yol: Api.live_sources_status (sağ üst yeşil gösterge bunu kullanır)
_st = app.Api().live_sources_status()
check("Api.live_sources_status sözlük döner", isinstance(_st, dict), True)
check("yanıt connected/summary/hint taşır",
      all(k in _st for k in ('connected', 'summary', 'hint')), True)
check("connected alanı bool", isinstance(_st['connected'], bool), True)
check("bağlı değilse ipucu dolu (bağlıysa boş)",
      (not _st['connected']) == bool(_st['hint']), True)
check("backend yöntemi tanımlı", 'def live_sources_status(self)' in py, True)

# health_check §5 AYNI yoklamayı kullanır (tek doğruluk kaynağı)
with open(os.path.join(ROOT, 'health_check.py'), encoding='utf-8') as f:
    hc_py = f.read()
check("health_check 5. bölümü var", '[5] CANLI KAYNAKLAR' in hc_py, True)
check("health_check aynı yoklamayı çağırır", 'app.live_sources_probe()' in hc_py, True)
check("health_check bağlılık kuralını paylaşır", 'app.live_sources_connected(' in hc_py, True)
check("health_check tek satır özet basar", 'app.live_sources_summary(' in hc_py, True)
check("health_check bağlıysa PASS (+haftalık özet)",
      "rep.add('live', 'canlı kaynaklar', PASS, summary + hafta)" in hc_py, True)
check("health_check bağlı değilse WARN (çıkış kodu 1 olmaz)",
      "rep.add('live', 'canlı kaynaklar', WARN," in hc_py, True)
check("health_check yalnız canlı kaynak modu", "'--only-live' in args" in hc_py, True)
check("health_check sürümü 1.1", "VERSION = '1.1'" in hc_py, True)

# Arayüz kancaları: sağ üst yeşil gösterge
check("gösterge elemanı (sağ üst)", 'id="live-src-badge"' in html, True)
check("gösterge başlangıçta 'kontrol edilmedi' der",
      'Canlı kaynak kontrol edilmedi' in html, True)
check("tıklayınca BAĞLANIR (yeniden kontrol + gerekirse Chrome/MML hazırlar)",
      'onclick="liveStatusClick()"' in html, True)
check("gösterge boyama fonksiyonu", 'function liveStatusPaint(info)' in js, True)
check("kontrol fonksiyonu", 'async function liveStatusCheck(manual)' in js, True)
check("başlatıcı (açılışta hemen + aralıklı)", 'function liveStatusInit()' in js, True)
check("kontrol aralığı sabiti (30 sn)", 'const LIVE_STATUS_MS = 30000;' in js, True)
check("başlangıç akışına bağlı", "[liveStatusInit, 'canli-kaynak']" in js, True)
check("köprü yöntemi çağrılıyor", "_apiCall('live_sources_status')" in js, True)
check("bağlıyken YEŞİL sınıf verilir", "'live-badge ' + (ok ? 'ok' : 'off')" in js, True)
check("bağlıyken metin 'Canlı kaynak bağlı'", "'Canlı kaynak bağlı'" in js, True)
check("bağlı değilken ipucu ipucu (title) gösterilir",
      "info.hint ? '\\n' + info.hint : ''" in js, True)
check("elle tıklamada sonuç bildirilir (sessiz yutma yok)",
      'Canlı kaynak kontrolü başarısız:' in js, True)
check("kontrol hatası pencereyi bozmaz (try/catch)",
      bool(re.search(r'async function liveStatusCheck\(manual\) \{[\s\S]*?catch \(e\)', js)), True)
check("CSS: yeşil gösterge (.live-badge.ok)", '.live-badge.ok' in css, True)
check("CSS: turuncu bağlı-değil (.live-badge.off)", '.live-badge.off' in css, True)
check("CSS: yeşil nabız animasyonu (@keyframes livePulse)", '@keyframes livePulse' in css, True)

# ===========================================================================
# TEK TIKLA BAĞLANMA: göstergeye tıkla → Chrome debug portuyla açılır ve MML
# Command sekmesi hazırlanır; bağlantı gelince gösterge kendiliğinden YEŞİLE döner.
# Gerçek Chrome'a/ağa DOKUNULMAZ: yoklama ve başlatıcı sahtelenir (scripted).
# ===========================================================================
print("--- 🔌 tek tıkla bağlanma (Api.live_sources_connect) ---")

check("bağlanma yöntemi tanımlı", 'def live_sources_connect(self)' in py, True)
check("yeni sekme yardımcısı tanımlı", callable(getattr(app, '_cdp_new_tab', None)), True)
check("bekleme yardımcısı tanımlı", callable(getattr(app, '_cdp_wait', None)), True)
check("bağlanma bekleme süreleri sabit",
      (isinstance(live_sources.CDP_LAUNCH_WAIT, float) and isinstance(live_sources.CDP_TAB_WAIT, float)), True)

_OFF = {'chrome': False, 'port': None, 'browser': '', 'pages': 0, 'ossface': 0,
        'mml': False, 'mmlLogin': False, 'connectUrl': app.MML_CONNECT_URL}
_NEEDMML = {'chrome': True, 'port': 9222, 'browser': 'Chrome/155.0.8059.40', 'pages': 1,
            'ossface': 1, 'mml': False, 'mmlLogin': False, 'connectUrl': app.MML_CONNECT_URL}
_READY = dict(_NEEDMML, mml=True, ossface=2, pages=2)
_LOGIN = dict(_NEEDMML, mml=True, mmlLogin=True)


def _connect(seq, launch_ok=True, tab_ok=True, wait_launch=0.05, wait_tab=0.05):
    """Gerçek Chrome'a/ağa dokunmadan bağlanma denemesi koşar (scripted yoklama)."""
    box = {'i': 0, 'launch': [], 'tab': []}
    seq = list(seq)

    def fake_probe():
        i = min(box['i'], len(seq) - 1)
        box['i'] += 1
        return dict(seq[i])

    def fake_launch(self, url=None):
        box['launch'].append(url)
        if not launch_ok:
            return {'success': False, 'error': 'Chrome bulunamadı.'}
        return {'success': True, 'message': 'ok'}

    def fake_tab(port, url, timeout=3.0):
        box['tab'].append((port, url))
        return {'id': 't1'} if tab_ok else None

    saved = (live_sources.live_sources_probe, app.Api.launch_chrome_debug, live_sources._cdp_new_tab,
             live_sources.CDP_LAUNCH_WAIT, live_sources.CDP_LAUNCH_STEP, live_sources.CDP_TAB_WAIT, live_sources.CDP_TAB_STEP)
    live_sources.live_sources_probe = fake_probe
    app.Api.launch_chrome_debug = fake_launch
    live_sources._cdp_new_tab = fake_tab
    live_sources.CDP_LAUNCH_WAIT, live_sources.CDP_LAUNCH_STEP = wait_launch, 0
    live_sources.CDP_TAB_WAIT, live_sources.CDP_TAB_STEP = wait_tab, 0
    try:
        res = app.Api().live_sources_connect()
    finally:
        (live_sources.live_sources_probe, app.Api.launch_chrome_debug, live_sources._cdp_new_tab,
         live_sources.CDP_LAUNCH_WAIT, live_sources.CDP_LAUNCH_STEP, live_sources.CDP_TAB_WAIT, live_sources.CDP_TAB_STEP) = saved
    return res, box


# 1) Zaten bağlıysa hiçbir şey açılmaz
r1, b1 = _connect([_READY])
check("zaten bağlıysa connected", r1['connected'], True)
check("zaten bağlıysa 'already' işareti", r1['already'], True)
check("zaten bağlıysa Chrome yeniden açılmaz", b1['launch'], [])
check("zaten bağlıysa sekme açılmaz", b1['tab'], [])
check("zaten bağlıysa adım yazılır", 'Zaten bağlı' in r1['steps'][0], True)

# 2) Chrome kapalı → debug portuyla aç + MML sekmesini hazırla
r2, b2 = _connect([_OFF, _NEEDMML, _READY])
check("Chrome kapalıysa Chrome açılır", len(b2['launch']), 1)
check("Chrome MML Command adresiyle açılır", b2['launch'][0], app.MML_CONNECT_URL)
check("MML sekmesi CDP ile açılır (port 9222)", b2['tab'][0], (9222, app.MML_CONNECT_URL))
check("sonuçta bağlı", r2['connected'], True)
check("bağlıyken ipucu boş", r2['hint'], '')
check("hatasız yürüdü (success)", r2['success'], True)
check("adımlar sıralı anlatılır",
      all(any(s in t for t in r2['steps']) for s in
          ('debug portuyla açıldı', 'Debug portu hazır', 'MML Command sekmesi açıldı',
           'Bağlantı kuruldu')), True)
check("adımlar sözlükte taşınır",
      all(k in r2 for k in ('connected', 'summary', 'hint', 'steps', 'already',
                            'elapsed', 'success')), True)
check("özet tek satır (durum yanıtıyla aynı biçim)", r2['summary'].startswith('CDP 9222'), True)

# 3) Chrome açık, yalnız MML sekmesi yok → Chrome yeniden açılmaz, yalnız sekme açılır
r3, b3 = _connect([_NEEDMML, _READY])
check("Chrome açıksa yeniden açılmaz", b3['launch'], [])
check("eksik sekme açılır", b3['tab'][0], (9222, app.MML_CONNECT_URL))
check("sonuçta bağlı", r3['connected'], True)

# 4) Sekme açılamazsa sesli hata (bağlı sayılmaz)
r4, b4 = _connect([_NEEDMML, _NEEDMML], tab_ok=False)
check("sekme açılamazsa bağlı değil", r4['connected'], False)
check("sekme açılamadığı söylenir",
      any('açılamadı' in s for s in r4['steps']), True)
check("ipucu yine adresi verir", app.MML_CONNECT_URL in r4['hint'], True)

# 5) Chrome hiç açılamazsa anlaşılır hata döner
r5, b5 = _connect([_OFF], launch_ok=False)
check("Chrome açılamazsa success=False", r5['success'], False)
check("hata metni taşınır", 'Chrome bulunamadı' in (r5.get('error') or ''), True)
check("bağlı sayılmaz", r5['connected'], False)

# 6) Chrome açılır ama debug portu hiç yanıt vermezse (aynı profil çakışması)
r6, b6 = _connect([_OFF], wait_launch=0.02)
check("port açılmazsa success=False", r6['success'], False)
check("port açılmadığı adımda yazılır",
      any('yanıt vermedi' in s for s in r6['steps']), True)
check("çözüm yolu söylenir (User Data Debug)", 'User Data Debug' in (r6.get('error') or ''), True)

# 7) MML sekmesi giriş sayfasında → oturum kullanıcıya bırakılır (dürüst ipucu)
r7, b7 = _connect([_NEEDMML, _LOGIN])
check("oturumsuz sekmede bağlı sayılmaz", r7['connected'], False)
check("giriş yapılması gerektiği yazılır",
      any("giriş sayfasında" in s for s in r7['steps']), True)
check("ipucu 'yeniden giriş' der", 'yeniden giriş' in r7['hint'], True)
check("deneme hatasız yürüdü (arıza değil)", r7['success'], True)

# Helpers doğrudan: /json/new PUT-önce-GET (Chrome sürüm farkı) ve kapalı port
class _Resp:
    def __init__(self, code, data=None):
        self.status_code = code
        self._d = data or {}

    def json(self):
        return self._d


class _FakeCdp:
    def __init__(self, put_code, get_code=200):
        self.put_code, self.get_code, self.methods = put_code, get_code, []

    def put(self, url, timeout=None):
        self.methods.append('put')
        return _Resp(self.put_code, {'id': 'new-tab'})

    def get(self, url, timeout=None):
        self.methods.append('get')
        return _Resp(self.get_code, {'id': 'new-tab'})


_fake_ok = _FakeCdp(200)
live_sources.requests = _fake_ok
try:
    _tab = live_sources._cdp_new_tab(9222, app.MML_CONNECT_URL)
finally:
    live_sources.requests = _real_requests
check("yeni sekme PUT ile açılır (yeni Chrome)", _fake_ok.methods, ['put'])
check("sekme yanıtı döner", _tab, {'id': 'new-tab'})
_fake_old = _FakeCdp(405, 200)
live_sources.requests = _fake_old
try:
    _tab2 = live_sources._cdp_new_tab(9222, app.MML_CONNECT_URL)
finally:
    live_sources.requests = _real_requests
check("PUT reddedilirse GET'e düşülür (eski Chrome)", _fake_old.methods, ['put', 'get'])
check("yedek yolda da sekme döner", _tab2, {'id': 'new-tab'})


class _Refuse:
    def __getattr__(self, name):
        raise RuntimeError('connection refused')


live_sources.requests = _Refuse()
try:
    check("kapalı portta sekme ucu sessizce None",
          live_sources._cdp_new_tab(9222, app.MML_CONNECT_URL), None)
finally:
    live_sources.requests = _real_requests
check("requests geri yüklendi (sekme testi)", live_sources.requests is _real_requests, True)

# _cdp_wait: hazır olduğunda BEKLEMEZ (erken çıkar)
_saved_probe = live_sources.live_sources_probe
live_sources.live_sources_probe = lambda: dict(_READY)
try:
    _t0 = time.time()
    _w = app._cdp_wait(5.0, 'mml')
    _dt = time.time() - _t0
finally:
    live_sources.live_sources_probe = _saved_probe
check("hazır sekmeyle bekleme yapmaz", _dt < 0.5, True)
check("bekleme son durumu döner", _w.get('mml'), True)

# Arayüz kancaları: tıkla → bağlan → kendiliğinden yeşile dön
check("tıklama işleyicisi tanımlı", 'async function liveStatusClick()' in js, True)
check("tıklama işleyicisi köprü yöntemini çağırır",
      "_apiCall('live_sources_connect')" in js, True)
check("bağlanma sürerken 'Bağlanıyor' durumu gösterilir",
      ("'Bağlanıyor…'" in js) and ("'live-badge wait'" in js), True)
check("bağlanma sırasında başka boyama durumu ezmez (\_liveBusy)",
      bool(re.search(r'async function liveStatusCheck\(manual\) \{\s*\n\s*if \(_liveBusy\) return null;', js)), True)
check("bağlantı gelene kadar HIZLI yoklama başlar",
      ('function liveStatusWatch()' in js) and ('const LIVE_WATCH_MS = 3000;' in js), True)
check("hızlı yoklama bağlanınca DURUR",
      bool(re.search(r'function liveStatusWatch\(\) \{[\s\S]*?liveStatusClearWatch\(\);\s*\n\s*showToast', js)), True)
check("bağlanınca gösterge yeşile boyanır (aynı boyama yolu)",
      bool(re.search(r'async function liveStatusClick\(\) \{[\s\S]*?liveStatusPaint\(res\)', js)), True)
check("bağlanınca kullanıcıya haber verilir",
      'Canlı kaynak bağlandı —' in js, True)
check("bağlanamazsa ipucu bildirimle gösterilir",
      bool(re.search(r'async function liveStatusClick\(\) \{[\s\S]*?res\.hint', js)), True)
check("yapılacak iş varsa 'info' bildirimi (arıza değil)",
      bool(re.search(r"res\.hint\) \|\| ''\), 'info',", js)), True)
check("Chrome açılamazsa 'error' bildirimi",
      bool(re.search(r"res\.success === false\) \{[\s\S]*?showToast\('❌", js)), True)
check("'Bağlanıyor' sırasında tıklama yok sayılır (çift deneme yok)",
      bool(re.search(r'async function liveStatusClick\(\) \{\s*\n\s*if \(_liveBusy\) return;', js)), True)
check("aralıklı kontrol bağlanma sürerken atlanır",
      'if (!_liveBusy) liveStatusCheck(false)' in js, True)
check("CSS: 'Bağlanıyor' durumu (.live-badge.wait)", '.live-badge.wait' in css, True)
check("CSS: mavi nabız animasyonu (@keyframes livePulseWait)",
      '@keyframes livePulseWait' in css, True)

# ===========================================================================
# BAĞLANTI GEÇMİŞİ (bu oturum) + KOPMA BİLDİRİMİ
# "Son bağlanma zamanı · kaç kez düştü" ve bağlantı koptuğunda masaüstü bildirimi.
# plyer/thread'e DOKUNULMAZ: bildirim kararı, gövdesi ve tetiklenmesi ayrı ayrı sınanır.
# ===========================================================================
print("--- 🕒 bağlantı geçmişi + kopma bildirimi ---")

check("geçmiş sıfırlanabilir", callable(getattr(app, 'live_history_reset', None)), True)
check("geçiş kaydı fonksiyonu", callable(getattr(app, 'live_history_note', None)), True)
check("rapor üretici", callable(getattr(app, 'live_history_report', None)), True)
check("tek satır üretici", callable(getattr(app, 'live_history_line', None)), True)
check("ayrıntı üretici", callable(getattr(app, 'live_history_detail', None)), True)
check("kopma bildirimi fonksiyonu",
      callable(getattr(app, 'live_sources_notify_drop', None)), True)
check("bildirim arka planda (daemon thread)",
      callable(getattr(app, '_live_dispatch_notify', None)), True)
check("bildirim bekleme süresi sabiti",
      isinstance(live_sources.LIVE_DROP_NOTIFY_COOLDOWN, float), True)

# Geçiş mantığı (ağ gerekmez; sözlükler yukarıdaki _OFF/_READY)
app.live_history_reset()
check("ilk satır 'henüz bağlanmadı'", app.live_history_report()['line'], '🕒 henüz bağlanmadı')
r = app.live_history_note(_OFF)
check("ilk yoklama geçiş saymaz", r['event'], None)
check("ilk yoklama bildirim göndermez", r['notify'], False)
check("kopukken düşme 0", app.live_history_report()['drops'], 0)
r = app.live_history_note(_READY)
check("bağlanma olayı", r['event'], 'connected')
check("düşmede değil bağlanmada bildirim YOK", r['notify'], False)
_rep = app.live_history_report()
check("bağlanma sayısı 1", _rep['connects'], 1)
check("son bağlanma saati kaydedildi", len(_rep['last_connected']), 8)
check("satır son bağlanmayı gösterir",
      ('bağlandı' in _rep['line']) and ('0 düşme' in _rep['line']), True)
r = app.live_history_note(_NEEDMML)
check("kopma olayı", r['event'], 'lost')
check("kopmada bildirim kararı verilir", r['notify'], True)
check("düşme sayısı 1", app.live_history_report()['drops'], 1)
check("satır '1 düşme' der", '1 düşme' in app.live_history_report()['line'], True)
check("son kopma saati kaydedildi", len(app.live_history_report()['last_lost']), 8)
check("ayrıntı son bağlanma/kopma/toplam taşır",
      all(k in app.live_history_report()['detail'] for k in
          ('Son bağlanma:', 'Son kopma:', 'Toplam:')), True)
check("aynı durum tekrar sayılmaz (geçiş yok)", app.live_history_note(_NEEDMML)['event'], None)
check("tekrar kopma sayılmadı", app.live_history_report()['drops'], 1)

# Kısa aralıkla ikinci kopma: sayılır ama bildirimi BASTIRILIR (spam olmaz)
app.live_history_note(_READY)
r = app.live_history_note(_NEEDMML)
check("ikinci kopma sayıldı", app.live_history_report()['drops'], 2)
check("kısa aralıkta bildirim bastırılır", r['notify'], False)
check("bastırıldığı gizlenmez (suppressed)", app.live_history_report()['suppressed'], 1)
check("ayrıntıda bastırma yazar",
      'bastırıldı' in app.live_history_report()['detail'], True)
check("bastırılan kopmanın gerekçesi yazılır",
      'bastırıldı' in r['reason'], True)

# Bekleme süresi geçmişse yeniden bildirilir
_saved_cd = live_sources.LIVE_DROP_NOTIFY_COOLDOWN
live_sources.LIVE_DROP_NOTIFY_COOLDOWN = 0.0
try:
    app.live_history_note(_READY)
    _r2 = app.live_history_note(_NEEDMML)
finally:
    live_sources.LIVE_DROP_NOTIFY_COOLDOWN = _saved_cd
check("bekleme süresi geçince yeniden bildirilir", _r2['notify'], True)
check("süre sabiti geri yüklendi", live_sources.LIVE_DROP_NOTIFY_COOLDOWN, _saved_cd)

# Bildirim gövdesi/başlığı (plyer sahtelenir — gerçek bildirim gönderilmez)
class _FakeNotify:
    def __init__(self):
        self.calls = []

    def notify(self, **kw):
        self.calls.append(kw)


_saved_plyer = live_sources.plyer_notification
_fake_plyer = _FakeNotify()
live_sources.plyer_notification = _fake_plyer
try:
    _res = app.live_sources_notify_drop(_NEEDMML, {'event': 'lost'})
    _saved_hint = live_sources.live_sources_hint
    live_sources.live_sources_hint = lambda info: 'ÇOK UZUN ' * 60          # kırpma dalını zorla
    try:
        _long = app.live_sources_notify_drop(_NEEDMML, {'event': 'lost'})
    finally:
        live_sources.live_sources_hint = _saved_hint
finally:
    live_sources.plyer_notification = _saved_plyer
_kw = _fake_plyer.calls[0]
check("bildirim başlığı", _kw['title'], '🔌 Canlı kaynak koptu')
check("bildirim uygulama adı", _kw['app_name'], 'Kesinti Takip')
check("bildirim zaman aşımı", _kw['timeout'], 15)
check("bildirim gövdesi özeti taşır", 'MML' in _kw['message'], True)
check("bildirim gövdesi ipucunu taşır (ne yapılacağı)",
      ('göstergeye tıklayın' in _kw['message']) or ('yeniden giriş' in _kw['message']), True)
check("uzun gövde 250 karaktere kırpılır", len(_res['message']) <= 250, True)
check("aşırı uzun gövde tam 250'ye kırpılır", len(_long['message']), 250)
check("kırpma olduğu görünür (...)",
      _long['message'].endswith('...') and len(_fake_plyer.calls[1]['message']) <= 250, True)
check("bildirim başarılı sayılır", _res['success'], True)
check("plyer geri yüklendi", live_sources.plyer_notification is _saved_plyer, True)

# Bildirim plyer'ı patlatsa bile sessizce yutulmaz (hata döner, log düşer)
class _BoomNotify:
    def notify(self, **kw):
        raise RuntimeError('plyer yok')


live_sources.plyer_notification = _BoomNotify()
try:
    _bad = app.live_sources_notify_drop(_NEEDMML)
finally:
    live_sources.plyer_notification = _saved_plyer
check("bildirim hatası raporlanır (success=False)", _bad['success'], False)
check("bildirim hatası mesaj taşır", 'plyer yok' in (_bad.get('error') or ''), True)

# Api entegrasyonu: durum yoklaması geçmişi besler, kopmada bildirim tetikler
_saved_probe = live_sources.live_sources_probe
_saved_disp = live_sources._live_dispatch_notify
_notes = []
live_sources._live_dispatch_notify = lambda info, rec=None: _notes.append(rec)
app.live_history_reset()
_seq = [dict(_READY), dict(_NEEDMML)]
_box = {'i': 0}


def _seq_probe():
    i = min(_box['i'], len(_seq) - 1)
    _box['i'] += 1
    return dict(_seq[i])


live_sources.live_sources_probe = _seq_probe
try:
    _st1 = app.Api().live_sources_status()
    _st2 = app.Api().live_sources_status()
finally:
    live_sources.live_sources_probe = _saved_probe
    live_sources._live_dispatch_notify = _saved_disp
check("durum yanıtı geçmişi taşır",
      ('history' in _st1) and ('historyLine' in _st1), True)
check("geçmiş alanları tam",
      all(k in _st1['history'] for k in ('since', 'checks', 'connects', 'drops',
                                         'suppressed', 'last_connected', 'last_lost',
                                         'line', 'detail')), True)
check("bağlanma sayıldı", _st1['history']['connects'], 1)
check("kopmada ARKA PLAN bildirimi tetiklendi", len(_notes), 1)
check("bildirim kaydı 'lost' olayı taşır", (_notes[0] or {}).get('event'), 'lost')
check("geçmiş satırı yanıtta", '1 düşme' in _st2['historyLine'], True)
check("probe geri yüklendi", live_sources.live_sources_probe is _saved_probe, True)
check("dağıtıcı geri yüklendi", live_sources._live_dispatch_notify is _saved_disp, True)

# İlk yoklamada BAĞLI görülmek bağlanma sayılır ("henüz bağlanmadı" ile karışmaz)
app.live_history_reset()
_r3 = app.live_history_note(_READY)
check("ilk yoklamada bağlı → bağlanma olayı", _r3['event'], 'connected')
check("ilk yoklamada bağlı → bağlanma sayısı 1",
      app.live_history_report()['connects'], 1)
check("gerekçe 'ilk yoklamada bağlı' der", 'ilk yoklamada' in _r3['reason'], True)
check("ilk yoklamada bağlıysa bildirim yok", _r3['notify'], False)

# Tek tıkla bağlanma da geçmişi besler (kopuk → bağlı)
app.live_history_reset()
app.live_history_note(_NEEDMML)
check("kopuk başlangıç satırı", 'henüz bağlanmadı' in app.live_history_report()['line'], True)
_cr, _cb = _connect([_NEEDMML, _READY])
check("tek tıkla bağlanma geçmişe işlenir",
      'bağlandı' in app.live_history_report()['line'], True)
check("bağlanma denemesi bağlanma sayısını artırır",
      app.live_history_report()['connects'], 1)
check("bağlanma denemesi düşme UYDURMAZ", app.live_history_report()['drops'], 0)
check("bağlanma yanıtı geçmiş satırı taşır", bool(_cr.get('historyLine')), True)
app.live_history_reset()

# Arayüz kancaları
check("geçmiş satırı elemanı (gösterge altında)", 'id="live-src-hist"' in html, True)
check("gösterge + geçmiş tek sarmalayıcıda (dar pencerede birlikte sarar)",
      'class="live-src-wrap"' in html, True)
check("geçmiş satırı boyama fonksiyonu", 'function liveHistoryPaint(info)' in js, True)
check("boyama gösterge yolundan çağrılır",
      bool(re.search(r'function liveStatusPaint\(info\) \{[\s\S]*?liveHistoryPaint\(info\);', js)), True)
check("geçmiş satırı tıklanabilir (ayrıntı)", 'function liveHistoryClick(which)' in js, True)
check("ayrıntı bildirim olarak gösterilir",
      bool(re.search(r'function liveHistoryClick\(which\) \{[\s\S]*?showToast\(', js)), True)
check("iki satır da aynı ayrıntı yolunu kullanır",
      "which === 'week' ? 'live-src-week' : 'live-src-hist'" in js, True)
check("ipucu (title) ayrıntılı dökümü taşır",
      'info.history.detail' in js, True)
check("CSS: sarmalayıcı (.live-src-wrap)", '.live-src-wrap' in css, True)
check("CSS: geçmiş satırı (.live-src-hist)", '.live-src-hist' in css, True)
check("CSS: boş geçmiş satırı gizlenir", '.live-src-hist:empty' in css, True)

# ===========================================================================
# KALICI GEÇMİŞ (disk) + HAFTALIK GÜVENİLİRLİK
# Geçmiş `live_sources_history.json`'a yazılır; testler GEÇİCİ yola yazar
# (dosyanın yolu dosyanın başında `live_sources.LIVE_HISTORY_FILE` ile değiştirildi).
# ===========================================================================
print("--- 💾 kalıcı geçmiş + haftalık güvenilirlik ---")

check("geçmiş dosyası adı sabiti",
      live_sources.LIVE_HISTORY_FILE.endswith('live_sources_history.json'), True)
check("kaydetme fonksiyonu", callable(getattr(app, 'live_history_save', None)), True)
check("yükleme fonksiyonu", callable(getattr(app, 'live_history_load', None)), True)
check("silme fonksiyonu (açık istek)", callable(getattr(app, 'live_history_forget', None)), True)
check("haftalık üretici", callable(getattr(app, 'live_history_weekly', None)), True)
check("kaydetme aralığı sabiti (5 dk)", app.LIVE_SAVE_MIN_INTERVAL, 300.0)
check("uzun boşluk eşiği sabiti", app.LIVE_GAP_MAX, 600.0)
check("yüzde için en az süre sabiti", app.LIVE_MIN_UPTIME_SECONDS, 60.0)
check("dosya sürümü sabiti", app.LIVE_HISTORY_VERSION, 1)

# Geçiş → dosya HEMEN yazılır
app.live_history_reset()
app.live_history_note(_READY)
app.live_history_note(_NEEDMML)
with open(live_sources.LIVE_HISTORY_FILE, encoding='utf-8') as _f:
    _disk = json.load(_f)
check("geçişte dosya hemen yazılır", os.path.exists(live_sources.LIVE_HISTORY_FILE), True)
check("dosyada sürüm", _disk.get('version'), app.LIVE_HISTORY_VERSION)
check("dosyada düşme sayısı", _disk.get('drops'), 1)
check("dosyada bağlanma sayısı", _disk.get('connects'), 1)
check("dosyada son bağlanma zamanı", bool(_disk.get('last_connected')), True)
check("dosyada son kopma zamanı", bool(_disk.get('last_lost')), True)
check("dosyada günlük döküm", bool(_disk.get('days')), True)
check("gün anahtarı YYYY-AA-GG",
      bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', list(_disk['days'])[-1])), True)
check("günlük dökümde süre alanları",
      all(k in _disk['days'][list(_disk['days'])[-1]] for k in ('up', 'down')), True)
check("geçiş kayıtları (events) yazılır", len(_disk.get('events') or []) >= 2, True)
check("son olay türü", (_disk['events'][-1] or {}).get('event'), 'lost')

# Yazma sıklığı: geçişte force, geçişsizde 5 dk sınırı
_saved_save = live_sources.live_history_save
_seen_flags = []
live_sources.live_history_save = lambda force=False: (_seen_flags.append(force), True)[1]
try:
    app.live_history_note(_NEEDMML)      # geçiş yok
    app.live_history_note(_READY)        # geçiş var
finally:
    live_sources.live_history_save = _saved_save
check("geçişsiz yoklama force=False (5 dk sınırına bırakılır)", _seen_flags[0], False)
check("geçişte force=True (dosya hemen güncel)", _seen_flags[1], True)
check("kaydetme fonksiyonu geri yüklendi", live_sources.live_history_save is _saved_save, True)

# Sınır mantığı doğrudan (deterministik) — taze bir yol: diskte zengin kayıt yok
_ana_yol = live_sources.LIVE_HISTORY_FILE
live_sources.LIVE_HISTORY_FILE = os.path.join(_TEST_TMP, 'live_sources_history_bound.json')
app.live_history_reset()
with app.LIVE_HISTORY_LOCK:
    app.LIVE_HISTORY['last_save'] = time.time()
check("sınır içindeki kayıt atlanır", live_sources.live_history_save(), False)
with app.LIVE_HISTORY_LOCK:
    app.LIVE_HISTORY['last_save'] = time.time() - app.LIVE_SAVE_MIN_INTERVAL - 1
check("sınır geçince diske yazılır (diskte kayıt yokken)", live_sources.live_history_save(), True)
check("force ile hemen yazılır", live_sources.live_history_save(force=True), True)
check("yazımda geçici dosya kalmaz", os.path.exists(live_sources.LIVE_HISTORY_FILE + '.tmp'), False)

# --- Ezme koruması: bu süreç hiç yoklama görmediyse diskteki geçmiş SİLİNMEZ ---
_zengin = os.path.join(_TEST_TMP, 'live_sources_history_rich.json')
with open(_zengin, 'w', encoding='utf-8') as _f:
    json.dump({'version': app.LIVE_HISTORY_VERSION,
               'days': {'2026-10-12': {'up': 5400.0, 'down': 60.0}},
               'last_connected': '2026-10-12 09:00:00', 'drops': 2}, _f)
live_sources.LIVE_HISTORY_FILE = _zengin
app.live_history_reset()                       # bellek boş: hiç yoklama görülmedi
with open(_zengin, encoding='utf-8') as _f:
    _oncesi = _f.read()
check("boş bellek diskteki zengin geçmişi EZMEZ", live_sources.live_history_save(force=True), False)
with open(_zengin, encoding='utf-8') as _f:
    check("zengin dosya bayt bayt korundu", _f.read(), _oncesi)
check("ezme denemesi geçici dosya bırakmaz", os.path.exists(_zengin + '.tmp'), False)
# Aynı yol, ama bellek bir yoklama gördü → normal akış yazar
app.live_history_note(_NEEDMML)
check("yoklama görüldüyse yazma engellenmez", live_sources.live_history_save(force=True), True)
with open(_zengin, encoding='utf-8') as _f:
    check("yazılan dosyada yoklama sayısı görünür", json.load(_f).get('checks'), 1)
live_sources.LIVE_HISTORY_FILE = _ana_yol

# Bellek sıfırlansa bile DİSKTEKİ geçmiş durur; yükleme geri getirir
app.live_history_load()
app.live_history_reset()
check("sıfırlama dosyayı SİLMEZ (kullanıcı geçmişi korunur)",
      os.path.exists(live_sources.LIVE_HISTORY_FILE), True)
check("sıfırlanınca bellek boş", app.live_history_report()['drops'], 0)
with open(live_sources.LIVE_HISTORY_FILE, encoding='utf-8') as _f:
    _hist = json.load(_f)
_hist['drops'] = 4
_hist['connects'] = 5
_hist['state'] = True
_hist['last_connected'] = '2026-10-13 22:31:07'
with open(live_sources.LIVE_HISTORY_FILE, 'w', encoding='utf-8') as _f:
    json.dump(_hist, _f)
check("diskten yükleme başarılı", app.live_history_load(), True)
_rep = app.live_history_report()
check("yükleme sonrası düşme korunur", _rep['drops'], 4)
check("yükleme sonrası bağlanma korunur", _rep['connects'], 5)
check("yükleme sonrası son bağlanma korunur", _rep['last_connected'], '22:31:07')
check("yükleme sonrası tarih dökümde görünür", '2026-10-13' in _rep['detail'], True)
check("yüklemede bağlılık durumu None (ilk yoklama geçiş saymaz)",
      app.LIVE_HISTORY['state'], None)
check("son bilinen durum yalnız bilgi olarak saklanır",
      app.LIVE_HISTORY.get('prev_state'), True)
check("yüklemede check_ts sıfırlanır (kapalı süre kopukluk sayılmaz)",
      app.LIVE_HISTORY['check_ts'], None)

# Yeniden başlatma sonrası ilk yoklama: sahte düşme + sahte bildirim OLMAMALI
_r = app.live_history_note(_NEEDMML)
check("yeniden başlatma sonrası ilk yoklama düşme ÜRETMEZ", _r['event'], None)
check("... bildirim de göndermez", _r['notify'], False)
check("gözlenmeyen kopma sayıya yazılmaz", app.live_history_report()['drops'], 4)
check("ilk yoklama sonrası durum kaydedilir", app.LIVE_HISTORY['state'], False)

# Bozuk/uyumsuz dosya: çökmez, belleği kirletmez, dosyayı silmez
with open(live_sources.LIVE_HISTORY_FILE, 'w', encoding='utf-8') as _f:
    _f.write('{bozuk json')
app.live_history_reset()
check("bozuk dosya sessizce reddedilir", app.live_history_load(), False)
check("bozuk dosya belleği kirletmez", app.live_history_report()['drops'], 0)
check("bozuk dosya silinmez (elle incelenebilir)", os.path.exists(live_sources.LIVE_HISTORY_FILE), True)
with open(live_sources.LIVE_HISTORY_FILE, 'w', encoding='utf-8') as _f:
    json.dump({'version': 99, 'drops': 7}, _f)
check("tanınmayan sürüm yüklenmez", app.live_history_load(), False)
check("... belleğe yazılmaz", app.live_history_report()['drops'], 0)
check("yazılamayan yola kayıt çökmez",
      live_sources.live_history_save(force=True) in (True, False), True)

# --- Süre birikimi (haftalık yüzdenin kaynağı) ---
# `check_ts` geriye çekilerek "30 sn önce yoklanmış" senaryosu deterministik kurulur.
app.live_history_reset()
app.live_history_note(_READY)
with app.LIVE_HISTORY_LOCK:
    app.LIVE_HISTORY['check_ts'] = time.time() - 30.0
app.live_history_note(_READY)
_day = list(app.LIVE_HISTORY['days'])[-1]
_up1 = app.LIVE_HISTORY['days'][_day]['up']
check("bağlıyken geçen süre 'up' kovasına yazılır", 25.0 <= _up1 <= 45.0, True)
check("bağlıyken 'down' kovasına yazılmaz", app.LIVE_HISTORY['days'][_day]['down'], 0.0)

app.live_history_note(_NEEDMML)                 # kopma geçişi
_up_kilit = app.LIVE_HISTORY['days'][_day]['up']
with app.LIVE_HISTORY_LOCK:
    app.LIVE_HISTORY['check_ts'] = time.time() - 20.0
app.live_history_note(_NEEDMML)
_down1 = app.LIVE_HISTORY['days'][_day]['down']
check("kopukken geçen süre 'down' kovasına yazılır", 15.0 <= _down1 <= 35.0, True)
check("kopukken 'up' kovası artmaz", app.LIVE_HISTORY['days'][_day]['up'], _up_kilit)

# Uygulama kapalıyken geçen uzun boşluk (≥ LIVE_GAP_MAX) kopukluk SAYILMAZ
with app.LIVE_HISTORY_LOCK:
    app.LIVE_HISTORY['check_ts'] = time.time() - (app.LIVE_GAP_MAX + 60.0)
app.live_history_note(_NEEDMML)
check("uzun boşluk kopukluk yazılmaz (uygulama kapalıydı)",
      app.LIVE_HISTORY['days'][_day]['down'], _down1)
check("kopuk yoklamalar günlük dökümde sayılır",
      app.LIVE_HISTORY['days'][_day]['checks'] >= 1, True)

# --- Haftalık güvenilirlik (sabit tarihlerle deterministik) ---
_today = datetime.date(2026, 10, 13)
_hd = {'days': {
    '2026-10-13': {'up': 3600 * 6 + 3000, 'down': 300, 'checks': 40, 'connects': 1, 'drops': 1},
    '2026-10-12': {'up': 3600 * 8, 'down': 1800, 'checks': 30, 'connects': 1, 'drops': 2},
    '2026-10-01': {'up': 100, 'down': 100, 'checks': 2, 'connects': 0, 'drops': 0}}}
_w = app.live_history_weekly(_hd, today=_today)
check("haftalık erişilebilirlik yüzdesi", round(_w['uptime'], 1), 96.2)
check("haftalık toplam düşme", _w['drops'], 3)
check("haftalık toplam bağlanma", _w['connects'], 2)
check("7 günden eski gün sayılmaz", len(_w['days']), 2)
check("gün etiketi gg.aa", [r['label'] for r in _w['days']], ['12.10', '13.10'])
check("en kötü gün", _w['worst']['label'], '12.10')
check("en kötü gün düşmesi", _w['worst']['drops'], 2)
check("haftalık tek satır", _w['line'], '📊 bu hafta %96,2 · 3 düşme')
check("haftalık detay gün gün döküm verir",
      all(x in _w['detail'] for x in ('%94,1', '%98,8', '12.10', '13.10')), True)
check("haftalık veri yoksa dürüst satır",
      app.live_history_weekly({'days': {}}, today=_today)['line'], '📊 bu hafta veri yok')
check("haftalık veri yoksa detay açıklar",
      'henüz kayıt yok' in app.live_history_weekly({'days': {}}, today=_today)['detail'], True)
_w3 = app.live_history_weekly({'days': {'2026-10-13': {'up': 10, 'drops': 1}}}, today=_today)
check("ölçülen süre azsa yüzde VERİLMEZ", _w3['uptime'], None)
check("... satırda — görünür", _w3['line'], '📊 bu hafta — · 1 düşme')
check("... detayda gerekçe yazılır", 'ölçülen süre az' in _w3['detail'], True)
check("süre biçimi (saniye/dk/saat)",
      (app._live_dur(45), app._live_dur(90), app._live_dur(7260)), ('45 sn', '1 dk', '2 sa 1 dk'))
check("yüzde Türkçe biçim", app._live_pct(99.23), '%99,2')
check("yüzde yoksa tire", app._live_pct(None), '—')
_rep2 = app.live_history_report()
check("rapor kalıcılık bilgisini taşır", ('persisted' in _rep2) and (_rep2['file'] != ''), True)
check("rapor haftalık alan taşır",
      all(k in _rep2 for k in ('weekly', 'weeklyLine', 'weeklyDetail')), True)

# --- Arayüz + health_check kancaları ---
check("haftalık satır elemanı", 'id="live-src-week"' in html, True)
check("haftalık satırı kendi ayrıntısını açar", "liveHistoryClick('week')" in html, True)
check("boyama haftalık satırı da doldurur",
      ('live-src-week' in js) and ('weeklyLine' in js), True)
check("haftalık ipucusu gün gün döküm taşır", 'weeklyDetail' in js, True)
check("CSS: haftalık satır (.live-src-week)", '.live-src-week' in css, True)
check("CSS: boş haftalık satır gizlenir", '.live-src-week:empty' in css, True)
check("health_check haftalık özeti dosyadan okur",
      ("live_history_weekly_from_file" in hc_py)
      and ("app.live_history_weekly({'days': days})" in hc_py), True)
check("health_check geçmişe YAZMAZ (yalnız okur)",
      ('live_history_save' not in hc_py) and ('live_history_load' not in hc_py), True)
check("health_check §5 satırına haftalık eklenir", "summary + hafta" in hc_py, True)
app.live_history_forget()
check("test geçmiş dosyası temizlendi", os.path.exists(live_sources.LIVE_HISTORY_FILE), False)

# ---------------------------------------------------------------------------
# Mains/Kapı: sanal ızgara EKSİK okuma düzeltmesi (REST verisi + kova seçimi)
# ---------------------------------------------------------------------------
# Ölçülen sorun (gerçek Chrome, 14.10.2026): "Browse Current Alarms by Status"
# ızgarası sanal — sayfa "1/40" derken DOM'da 36 satır vardı, tek DOM geçişi
# 35 saha okuyordu; 5 mains hiç görünmüyordu. Çözüm: sayfanın kendi alarm yanıtı
# (`parameters.data`: dizi ya da DURUM-KOVALI nesne) okunur, kova DOM'daki
# adlarla örtüşmeye göre seçilir.
print("--- mains eksik okuma: REST verisi + kova seçimi ---")

_dom = ['GL07_A3291_BELPINAR', 'GL07_K9334_AuYurtlar2_SVAAC',
        'GL07_A3290_Evrenpasa_ATN', 'GL42_A5308_Guvercinlik']


def _rec(name, alarm='AC Mains Failure 1', cleared=0, when='2026-10-14 20:45:07'):
    return {'meName': name, 'alarmName': alarm, 'severity': 2, 'cleared': cleared,
            'latestOccurUtc': when, 'moi': 'Slot No.=19', 'meType': 'RanCnNetworkElement',
            'count': 4, 'csn': 705458466}


# Kova seçimi: DOM'da görünen adlarla örtüşen kova kazanır
_pick_buckets = {'0': [_rec(n) for n in _dom], '3': [_rec('GL07_G2485_KUMLUCA_SAHIL', cleared=1)]}
check("kova seçimi: DOM ile örtüşen kova", app.live_grid_pick(_pick_buckets, _dom), ('0', 4))
check("kova seçimi: örtüşmeyen kovalar reddedilir",
      app.live_grid_pick({'3': [_rec('BASKABIR_SAHA', cleared=1)]}, _dom), (None, 0))
check("kova seçimi: DOM boşsa seçim yapılmaz", app.live_grid_pick(_pick_buckets, []), (None, 0))
check("kova seçimi: dizi (tek kova) yanıtı '*'",
      app.live_grid_pick({'*': [_rec(n) for n in _dom]}, _dom), ('*', 4))
check("kova seçimi: zayıf örtüşme eşiğin altında kalır",
      app.live_grid_pick({'0': [_rec('GL07_A3291_BELPINAR')]}, _dom), (None, 1))

# Kayıt → saha satırı eşlemesi
_items = app.live_grid_items([_rec('GL07_A3291_BELPINAR')], ['mains'], set())
check("kayıt eşlemesi: saha/alarm/zaman",
      (_items[0]['name'], _items[0]['alarmType'], _items[0]['tarih'], _items[0]['time']),
      ('GL07_A3291_BELPINAR', 'AC Mains Failure 1', '2026.10.14', '20:45:07'))
check("kayıt eşlemesi: sıralama anahtarı", _items[0]['sortKey'], '2026-10-14 20:45:07')
check("kayıt eşlemesi: cleared/severity/count taşınır",
      (_items[0]['cleared'], _items[0]['severity'], _items[0]['count']), (False, 2, 4))
check("kayıt eşlemesi: anahtar sözcük uymayan kayıt atılır",
      app.live_grid_items([_rec('GL07_X', 'PSU Rect Fail Minor 3')], ['mains'], set()), [])
check("kayıt eşlemesi: ızgarada GÖRÜNEN saha anahtar sözcüğe bakılmadan korunur",
      len(app.live_grid_items([_rec('GL07_Y', 'PSU Rect Fail Minor 3')], ['mains'],
                              {'GL07_Y'})), 1)
check("kayıt eşlemesi: aynı saha tek satır (canlı mod)",
      len(app.live_grid_items([_rec('GL07_A'), _rec('GL07_A', 'AC Mains Failure 2')],
                              ['mains'], set())), 1)
check("zaman ayrıştırma: dolu damga", app.live_grid_dt('2026-10-14 20:45:07'),
      {'tarih': '2026.10.14', 'time': '20:45:07', 'fullTime': '2026.10.14 20:45:07',
       'sortKey': '2026-10-14 20:45:07'})
check("zaman ayrıştırma: saniyesiz damga", app.live_grid_dt('2026-10-14 20:45')['time'], '20:45:00')
check("zaman ayrıştırma: boş damga satırı düşürmez", app.live_grid_dt('')['sortKey'], '')

# Birleştirme: eksik olan 2 saha REST'ten gelir, DOM satırları korunur
_merge_recs = _dom + ['GL07_Y8364_MOTOR_KARATAS_OD', 'GL07_V7110_KARADAG_LOJISTIK_MINIIBS_OD']
_grid = {'buckets': {'0': [_rec(n) for n in _merge_recs],
                     '3': [_rec('GL07_G2485_KUMLUCA_SAHIL', cleared=1)]},
         'totals': {'0': 6, '3': 1}, 'dom_total': 6, 'missing': False, 'widened': False}
_dom_items = [{'name': n, 'alarmType': 'AC Mains Failure 1', 'cleared': False}
              for n in _dom[:3]]
_merged, _gi = app.live_grid_merge(_dom_items, _grid, ['mains', 'şebeke'])
check("birleştirme: kova seçildi (0)", _gi['picked'], '0')
check("birleştirme: eksikler REST'ten tamamlandı", len(_merged), 6)
check("birleştirme: DOM'da olup kovada olmayan satır korunur",
      len(app.live_grid_merge([{'name': n} for n in _dom[:3] + ['GL99_YENI_SAHA']], _grid, ['mains'])[0]), 7)
check("birleştirme: kova belirlenemezse DOM listesi korunur (uydurma eklenmez)",
      len(app.live_grid_merge([{'name': 'GL99_YENI_SAHA'}], _grid, ['mains'])[0]), 1)
check("birleştirme: eksik kalmadı (incomplete False)", _gi['incomplete'], False)
check("birleştirme: kayıt ve saha sayısı ayrı bildirilir (kayıt 6 · saha 6)",
      (_gi['rows'], _gi['stations']), (6, 6))
check("birleştirme: temizlenmiş kovası karışmaz",
      'GL07_G2485_KUMLUCA_SAHIL' not in [it['name'] for it in _merged], True)

# Aynı sahanın iki alarmı: kayıt 2, saha 1 → eksik sayılmaz
_dup_grid = {'buckets': {'0': [_rec('GL07_A'), _rec('GL07_A', 'AC Mains Failure 2')]},
             'totals': {'0': 2}, 'dom_total': 0}
_dup_items, _di = app.live_grid_merge([{'name': 'GL07_A'}], _dup_grid, ['mains'])
check("birleştirme: yinelenen alarm eksik sayılmaz", (_di['stations'], _di['incomplete'], len(_dup_items)),
      (1, False, 1))

# REST yok: DOM listesi AYNEN döner; eksiklik yalnız ÖLÇÜLMÜŞSE bildirilir
_dom_only, _oi = app.live_grid_merge(_dom_items, {'buckets': {}, 'totals': None,
                                                  'dom_total': 40, 'missing': True}, ['mains'])
check("REST yoksa DOM listesi aynen döner", [it['name'] for it in _dom_only], [it['name'] for it in _dom_items])
check("REST yok + ızgarada 40 satır → eksik bildirilir (ölçüm)",
      (_oi['incomplete'], _oi['total']), (True, 40))
check("REST yok + satır sayısı bilinmiyor → eksik iddia edilmez",
      app.live_grid_merge(_dom_items, {'buckets': {}, 'dom_total': 0})[1]['incomplete'], False)
check("birleştirme: bozuk kayıtlar çökertmez",
      app.live_grid_merge([None, 'x', {'name': None}], {'buckets': {'0': [None, {}, {'meName': ''}]}},
                          ['mains'])[0], [])
check("birleştirme: keywords=None (filtresiz) tüm kayıtları alır",
      len(app.live_grid_items([_rec('A', 'PSU Rect Fail Minor 3')], None, None)), 1)

# --- Kod yolu kilitleri (tarayıcısız) ---
check("JS: canlı modda REST kancası kurulur",
      ('w.__omcGridHook = 1' in py) and ("'/fmwebsite/v1/commands'" in py), True)
check("JS: yalnız ALARM kaydı taşıyan yanıt ayrıştırılır (meName kapısı)",
      "if (txt.indexOf('\"meName\"') === -1) return;" in py, True)
check("JS: durum-kovalı veri (nesne) ve dizi biçimi desteklenir",
      ("Object.prototype.toString.call(d) === '[object Array]'" in py)
      and ('out[k] = arr.slice(0, 800).map(gridTrim);' in py), True)
check("JS: yalnız gereken alanlar taşınır (gridTrim)", 'function gridTrim(x) {' in py, True)
check("JS: sayfa yanıtı yoksa sınırlı bekleme, sonra yoklama yavaşlamaz",
      ('var GRID_WAIT_MS = 4000' in py) and ('window.__omcGridMissAt' in py), True)
check("JS: genişletme yalnız KESİLMİŞ ve ızgarayla örtüşen kova için",
      ('function gridTruncKeys(' in py) and ('gridBucketHit(k, buckets) >= 2' in py), True)
check("JS: genişletme sonucu zaman damgasıyla önbelleklenir",
      'if (window.__omcGridWide && window.__omcGridWide.at === gridCap.at)' in py, True)
check("JS: ızgaranın gösterdiği satır sayısı okunur (sanal çubuk ipucu)",
      'if (m2) { var v = parseInt(m2[2], 10); if (v > gridDebug.domTotal) gridDebug.domTotal = v; }' in py, True)
check("JS: ipucu görünmezken de okunur (textContent)",
      "var m2 = (el.textContent || el.innerText || '').match(" in py, True)
check("JS: iç içe kareler taranır (derinlik 3)", 'function gridWindows() {' in py, True)
check("canlı çekim async + awaitPromise (bekleme için)",
      ('"(async function() {" if (is_all or has_grid) else "(function() {"' in py)
      and ('await_promise=(is_all or has_grid)' in py), True)
check("Tüm Alarmlar yolu bu blokla değişmedi (boş blok)",
      'grid_block = r"""' in py and 'if not is_all else ""' in py, True)
check("yalnız canlı modda REST verisi işlenir",
      "if not is_all and isinstance(data, dict) and data.get('grid'):" in py, True)
check("yanıt kaynağı REST kullanıldığını bildirir", 'source += " · REST tam"' in py, True)
check("yanıt eksiklik alanlarını taşır",
      ('out["incomplete"] = bool(grid_info.get' in py) and ('out["grid_total"] = grid_info.get' in py), True)
check("arayüz: eksik okumada sayaç toplamla birlikte yazılır",
      ("const gridMissing = grid && grid.incomplete ? (gridTotal - _owsStationNames.length) : 0;" in js)
      and ("grid.picked === null || grid.picked === undefined" in js), True)

print("--- DCNMS: ayrı PENCERE (470×250) · tek açılış ---")
check("arayüz: DCNMS ayrı pencere ucunu çağırır", 'open_dcnms_window' in js, True)
check("arayüz: `window.open` ile DCNMS açmaz (çift açılma kökü)",
      ('DCNMS_WINFEAT' not in js) and ('window.open(url, name' not in js), True)
check("arayüz: çoklu DCNMS tek çağrıda verilir",
      ('openDcnmsWindows(' in js) and ('openDcnmsWindows(urls)' in js), True)
check("arayüz: DCNMS satırı çekmecede", 'id="drawer-dcnms-row"' in html, True)
check("Api: DCNMS pencere ucu var", hasattr(app.Api, 'open_dcnms_window'), True)
check("pencere ölçüsü 470×250", (app.Api.DCNMS_WIN_WIDTH, app.Api.DCNMS_WIN_HEIGHT), (470, 250))
check("live_sources: Chrome penceresi yardımcısı", hasattr(live_sources, 'open_chrome_window'), True)
with open(os.path.join(ROOT, 'live_sources.py'), encoding='utf-8') as _f:
    _ls_src = _f.read()
with open(os.path.join(ROOT, 'api_station_edit.py'), encoding='utf-8') as _f:
    _api_src = _f.read()
check("live_sources `subprocess` modülünü içe alır (NameError regresyonu)",
      hasattr(live_sources, 'subprocess'), True)
check("pencere `--app` ile açılır (sekme çubuğu yok · varsayılan profil → oturum hazır)",
      ("'--app=' + url" in _ls_src) and ('subprocess.Popen([exe' in _ls_src), True)
check("yeni pencere öncesi/sonrası karşılaştırmasıyla bulunur",
      hasattr(live_sources, '_wait_new_window')
      and ('fresh = [h for h in now if h not in before' in _ls_src), True)
check("yakalama SÜREÇ filtresiyle korunur (komutu devreden gizli pencere alınmasın)",
      ('and (not pids or now[h][0] in pids)' in _ls_src)
      and ('pids = {pid for pid, _title in known.values()}' in _ls_src), True)
check("pencere GÖRÜNMEDEN yakalanır (gizli pencereler de listelenir)",
      ('def _chrome_windows(include_hidden=False)' in _ls_src)
      and ('_DCNMS_POLL = 0.008' in _ls_src), True)
check("büyük hâli HİÇ çizilmez (ölçü/konum SWP_NOSENDCHANGING ile gizliyken)",
      ('win32con.SWP_NOSENDCHANGING' in _ls_src)
      and ('win32gui.SetWindowPos(hwnd, 0, int(left), int(top), target[0], target[1], flags)' in _ls_src), True)
check("koşulsuz gizle/göster YOK (pencereyi Chrome doğru ölçüde gösterir)",
      ('win32gui.ShowWindow(hwnd, win32con.SW_HIDE)' not in _ls_src)
      and ('ctypes.windll.user32.ShowWindowAsync' not in _ls_src), True)
check("eski CDP-popup yolu YOK (DCNMS sayfası popup'ı kendini kapatıyor)",
      ('open_dcnms_popup' not in _ls_src) and ('open_dcnms_popup' not in _api_src), True)
check("pencere açma atomik (kilit) — çoklu çağrıda yarış olmasın",
      ('_DCNMS_OPEN_LOCK = threading.Lock()' in _ls_src)
      and ('with _DCNMS_OPEN_LOCK:' in _ls_src), True)
check("konum DCNMS'in kendi bağlantısı gibi 100/200 + kademe",
      (hasattr(live_sources, 'DCNMS_WIN_LEFT') and live_sources.DCNMS_WIN_LEFT == 100
       and live_sources.DCNMS_WIN_TOP == 200 and live_sources.DCNMS_WIN_CASCADE > 0
       and hasattr(live_sources, '_dcnms_window_spot')), True)
check("ölçü SAYFA ALANINA uygulanır (istemciye değil: başlık çubuğu istemcinin İÇİNDE)",
      ('target = _app_frame(hwnd, width, height)' in py)
      and ('win32gui.SetWindowPos(' in py), True)
check("dış ölçü DPI-duyarlı hesaplanır (AdjustWindowRectExForDpi · sabit sayı yok)",
      ('def _app_frame(' in py) and ('AdjustWindowRectExForDpi' in py)
      and ('GetDpiForWindow' in py), True)
check("kademe sayacı DIŞ ölçüye bakar (istemci hedefi değişti, sayaç 0'da kalmasın)",
      ('want = _app_frame(h, width, height)' in py)
      and ('abs(outer[0] - want[0]) <= 2' in py), True)
check("mesaj gönderen pencere API'si ÇAĞRILMAZ (GetWindowPlacement ~45 ms bekliyordu)",
      ('win32gui.GetWindowPlacement(' not in py) and ('win32gui.MoveWindow(' not in py)
      and ('win32gui.SetWindowRgn(' not in py), True)
check("eski CDP-popup yolu kaldırıldı (yanlış profilde açmasın)",
      ('cdp_new_window' not in py) and ('_cdp_open_popup' not in py), True)

# --- Gerçek Chrome'a DOKUNMADAN akışı kilitle (stub) ---
_orig_open_win = live_sources.open_chrome_window
_win_calls = []
live_sources.open_chrome_window = (lambda url, w, h: _win_calls.append((url, w, h))
                                   or {'hwnd': 1, 'pid': 2, 'title': 't', 'outer': (486, 289),
                                       'client': (470, 281), 'page': (w, h),
                                       'width': w, 'height': h,
                                       'method': 'chrome-window'})
_win_api = app.Api()
_r1 = _win_api.open_dcnms_window('http://198.51.100.7/dcnms/realtime.php?site=9354')
check("tek URL → tek pencere · yöntem chrome-window",
      (_r1.get('success'), _r1.get('opened'), _r1.get('total'), _r1.get('method')),
      (True, 1, 1, 'chrome-window'))
check("ölçü çağrıya geçirildi (470×250)",
      _win_calls[-1], ('http://198.51.100.7/dcnms/realtime.php?site=9354', 470, 250))
check("çağrı, ölçülen SAYFA alanını (470×250) ve dış ölçüyü geri bildirir",
      (_r1.get('page'), _r1.get('outer')), ((470, 250), (486, 289)))
_r2 = _win_api.open_dcnms_window(['u1', 'u2', 'u3'])
check("liste → URL başına bir pencere", (_r2.get('opened'), _r2.get('total')), (3, 3))
check("boş liste reddedilir", _win_api.open_dcnms_window([]).get('success'), False)
check("boş metin URL yok sayılır",
      _win_api.open_dcnms_window(['', '  ']).get('success'), False)
# Chrome/pywin32 yok → TEK yedek yol (varsayılan tarayıcı); sayfa yine bir kez açılır
live_sources.open_chrome_window = lambda url, w, h: None
_wb_calls = []
_wb_orig = webbrowser.open
webbrowser.open = lambda u: _wb_calls.append(u) or True
_r3 = _win_api.open_dcnms_window('u9')
check("Chrome yoksa varsayılan tarayıcı (tek yol)",
      (_r3.get('opened'), _r3.get('method'), _wb_calls), (1, 'browser', ['u9']))
webbrowser.open = _wb_orig
live_sources.open_chrome_window = _orig_open_win
check("gerçek Chrome'a pencere açtırılmadı (stub)", len(_win_calls), 4)

print("--- sonuc ---")
print(f"SONUC: {passed}/{passed + failed} PASS" if failed == 0 else f"SONUC: {failed} FAIL ({passed} pass)")
sys.exit(1 if failed else 0)
