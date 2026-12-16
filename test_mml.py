# -*- coding: utf-8 -*-
"""MML yardımcılarının birim testleri (tarayıcı/CDP gerekmez).

Kapsanan:
  - Api._mml_normalize_command  → 'DSP UPEU' → 'DSP UPEU:;'
  - Api._mml_parse_voltage      → 'Input Voltage(0.1V) = 541' → 54.1
"""
import sys
import io
import json
import re

sys.stdout.reconfigure(encoding='utf-8')

import app

api = app.Api()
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


print("--- komut normalizasyonu ---")
check("boş komut", api._mml_normalize_command(''), '')
check("parametresiz: DSP UPEU", api._mml_normalize_command('DSP UPEU'), 'DSP UPEU:;')
check("boşluklu:  dsp upeu  ", api._mml_normalize_command('  dsp upeu  '), 'dsp upeu:;')
check("zaten iyi: DSP UPEU:;", api._mml_normalize_command('DSP UPEU:;'), 'DSP UPEU:;')
check("parametreli bitişik ;", api._mml_normalize_command('LST ALMAF:SSSN=1'), 'LST ALMAF:SSSN=1;')
check("parametreli noktalı virgül yok", api._mml_normalize_command('LST ALMAF:SSSN=1;'), 'LST ALMAF:SSSN=1;')

print("--- voltaj ayrıştırma ---")
R = ('+++    GL70_TEST        2026-10-11 01:45:40\r\n'
     'O&M    #61130\r\n'
     '%%/*1898470200*/DSP UPEU:;%%\r\n'
     'RETCODE = 0  Operation succeeded.\r\n\r\n'
     'Display UPEU Status\r\n'
     '-------------------\r\n'
     '        Cabinet No.  =  0\r\n'
     '        Subrack No.  =  0\r\n'
     '           Slot No.  =  19\r\n'
     'UPEU Spare Power(W)  =  960\r\n'
     ' BBU Spare Power(W)  =  960\r\n'
     'Input Voltage(0.1V)  =  541\r\n'
     '(Number of results = 1)\r\n\r\n---    END\r\n')
check("normal çıktı 541 → 54.1", api._mml_parse_voltage(R), 54.1)
check("RETCODE hata → None", api._mml_parse_voltage('RETCODE = 1  Failed.'), None)
check("boş çıktı → None", api._mml_parse_voltage(''), None)
check("None → None", api._mml_parse_voltage(None), None)
check("gerilim satırı yok → None",
      api._mml_parse_voltage('RETCODE = 0\nUPEU Spare Power(W)  =  960\n'), None)
check("sürtünmeli boşluk 529 → 52.9",
      api._mml_parse_voltage('RETCODE = 0\n Input Voltage(0.1V)   =   529\n'), 52.9)
check("negatif değer -05 → -0.5",
      api._mml_parse_voltage('Input Voltage(0.1V) = -5'), -0.5)

print("--- voltaj: TABLO bicimi (cok kartli UPEU) ---")
TAB = ('+++    GL03_03008_BADEMLI        2026-10-11 10:46:19\r\n'
       'O&M    #46114\r\n'
       '%%/*1898484582*/DSP UPEU:;%%\r\n'
       'RETCODE = 0  Operation succeeded.\r\n\r\n'
       'Display UPEU Status\r\n'
       '-------------------\r\n'
       'Cabinet No.  Subrack No.  Slot No.  UPEU Spare Power(W)  BBU Spare Power(W)  Input Voltage(0.1V)\r\n\r\n'
       '0            0            18        850                  1700                484                \r\n'
       '0            0            19        850                  1700                486                \r\n'
       '(Number of results = 2)\r\n\r\n\r\n---    END\r\n')
check("tablo: kartlardan en dusuk 484 -> 48.4", api._mml_parse_voltage(TAB), 48.4)
check("tablo: tek satir 484 -> 48.4",
      api._mml_parse_voltage(TAB.replace(
          '0            0            19        850                  1700                486                \r\n', '')), 48.4)
check("tablo: kartlar 488/486 -> en dusuk 48.6",
      api._mml_parse_voltage(TAB.replace('1700                484', '1700                488')), 48.6)
check("ondalikli tek deger 54.1 -> 54.1",
      api._mml_parse_voltage('Input Voltage(0.1V) = 54.1'), 54.1)

print("--- toplu voltaj: çoklu görev 400 → tek tek fallback ---")


class _BatchVoltageApi(app.Api):
    """Gerçek MML'ye gitmeden çoklu görev reddini ve tek saha fallback'ini taklit eder."""

    def __init__(self):
        super().__init__()
        self.run_sizes = []

    def _mml_eval(self, js, timeout=120, await_promise=True):
        op = json.loads(re.search(r'var OP = (".*?");', js).group(1))
        if op == 'resolve':
            return {"ok": True, "resolved": [
                {"name": "A", "ne": "NE=1", "neName": "A"},
                {"name": "B", "ne": "NE=2", "neName": "B"},
            ]}
        if op == 'run':
            payload = re.search(r'var ITEMS = (\[.*?\]);', js, re.S).group(1)
            items = json.loads(payload)
            self.run_sizes.append(len(items))
            if len(items) > 1:
                return {"ok": True, "tasksStatus": 400, "results": []}
            it = items[0]
            return {"ok": True, "tasksStatus": 200, "highRisk": {},
                    "results": [{"site": it["site"], "ne": it["ne"], "neName": it["name"],
                                 "itemStatus": 4, "result": "Operation succeeded.",
                                 "report": "Input Voltage(0.1V) = 541"}]}
        return {"ok": False, "error": "beklenmeyen op: " + str(op)}


_bulk = _BatchVoltageApi()
_bulk_res = _bulk.mml_voltages(['A', 'B'])
check("toplu UPEU: 400 sonrası fallback başarılı", _bulk_res.get('success'), True)
check("toplu UPEU: okCount", _bulk_res.get('okCount'), 2)
check("toplu UPEU: iki gerilim", [r.get('voltage') for r in (_bulk_res.get('rows') or [])], [54.1, 54.1])
check("toplu UPEU: parti 2 → tek tek 1+1", _bulk.run_sizes, [2, 1, 1])

print("--- sonuc ---")
print(f"SONUC: {passed}/{passed + failed} PASS" if failed == 0 else f"SONUC: {failed} FAIL ({passed} pass)")
sys.exit(1 if failed else 0)
