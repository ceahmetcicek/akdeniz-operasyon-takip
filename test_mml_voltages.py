# -*- coding: utf-8 -*-
"""mml_voltages() cozumleme (resolve) yedek yolunun birim testleri (tarayici/CDP gerekmez).

Kapsanan:
  - Adiyla cozulemeyen sahalarin GÜÇLÜ KOD / sayisal kimlik ile ikinci turda cozulmesi
  - Bayat (stale) NE agaci kimliginde otomatik yenileme (refresh)
  - Bulunamayan sahalarin "MML'de bulunamadi" olarak isaretlenmesi
"""
import json
import re
import sys

sys.stdout.reconfigure(encoding='utf-8')

import app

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
    """_mml_eval / mml_run sahte: gercek Chrome/CDP gerekmez."""

    def __init__(self, resolve_map, stale_first=False):
        super().__init__()
        self.resolve_map = resolve_map
        self.stale_first = stale_first
        self.resolve_calls = []
        self.run_calls = []

    def _mml_eval(self, js, timeout=120, await_promise=True):
        m = re.search(r"var NAMES = (\[.*?\]);", js)
        names = json.loads(m.group(1)) if m else []
        self.resolve_calls.append({"names": names,
                                   "refresh": ("var needRefresh = true" in js)})
        if self.stale_first and len(self.resolve_calls) == 1:
            return {"ok": False, "stale": True, "error": "treeId bayat (HTTP 404)."}
        resolved = []
        for nm in names:
            ne = self.resolve_map.get(nm)
            resolved.append({"name": nm, "ne": ne,
                             "neName": ("NE_" + nm) if ne else None, "candidates": []})
        return {"ok": True, "resolved": resolved, "treeId": "x"}

    def mml_run(self, items, command):
        self.run_calls.append(items)
        return {"success": True, "results": [
            {"site": it["site"], "ne": it["ne"], "neName": it["name"], "itemStatus": 4,
             "result": "", "report": "Input Voltage(0.1V) = 541"} for it in items]}


print("--- resolve: ad bulunamazsa kod ile ikinci tur ---")
api = FakeApi({"GL70_A": "NE=1", "68521": "NE=2"})
res = api.mml_voltages(["GL70_A", "EN07_68521_B3016_LARA"])
check("success", res["success"], True)
check("okCount (iki saha cozuldu)", res["okCount"], 2)
check("total", res["total"], 2)
check("ikinci tur kod kelimesiyle calisti", any("68521" in c["names"] for c in api.resolve_calls), True)
check("komut iki saha icin kostu", len(api.run_calls[0]), 2)
by_name = {r["name"]: r for r in res["rows"]}
check("kod ile cozulen saha NE aldi", by_name["EN07_68521_B3016_LARA"]["ne"], "NE=2")
check("kod ile cozulen saha voltaji", by_name["EN07_68521_B3016_LARA"]["voltage"], 54.1)

print("--- resolve: bulunamayan saha isaretlenir ---")
api2 = FakeApi({"GL70_A": "NE=1"})
res2 = api2.mml_voltages(["GL70_A", "ZZZ_99999_NOTFOUND"])
check("success", res2["success"], True)
check("okCount", res2["okCount"], 1)
by2 = {r["name"]: r for r in res2["rows"]}
check("bulunamayan isaretli", by2["ZZZ_99999_NOTFOUND"]["result"].startswith("MML'de bulunamad"), True)

print("--- stale treeId -> refresh ---")
api3 = FakeApi({"GL70_A": "NE=1"}, stale_first=True)
res3 = api3.mml_voltages(["GL70_A"])
check("success", res3["success"], True)
check("refresh ile tekrar denendi", len(api3.resolve_calls), 2)
check("ikinci cagri refresh=True", api3.resolve_calls[1]["refresh"], True)

print("--- sonuc ---")
print(f"SONUC: {passed}/{passed + failed} PASS" if failed == 0 else f"SONUC: {failed} FAIL ({passed} pass)")
sys.exit(1 if failed else 0)
