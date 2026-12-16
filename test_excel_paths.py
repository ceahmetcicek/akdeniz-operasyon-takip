"""Entegrasyon testi: Excel yazma yolları (openpyxl fallback + COM + salt-okunur yeniden açma)."""
import os, sys, tempfile
import openpyxl, pythoncom, win32com.client

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as appmod

TMP = tempfile.mkdtemp(prefix="kesinti_test_")
results = []

def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(f"{'PASS' if cond else 'FAIL'} :: {name} {detail}", flush=True)

def make_station_file(path):
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(['Saha İsmi', 'İl', 'İlçe', 'Mahalle', 'Not'])
    ws.append(['TESTSAHA', 'ANTALYA', 'KEPEZ', 'ÖRNEKMAH', ''])
    wb.save(path)

api = appmod.Api()

# Excel'e eriş: çalışan Excel varsa onu kullan, yoksa gizli yeni instance
pythoncom.CoInitialize()
created_excel = False
try:
    excel = win32com.client.GetActiveObject("Excel.Application")
except Exception:
    excel = win32com.client.DispatchEx("Excel.Application")
    excel.Visible = False
    created_excel = True

opened_names = set()

try:
    # --- T1: openpyxl fallback (dosya hiçbir Excel'de açık değil) ---
    p = os.path.join(TMP, 'saha_test.xlsx'); make_station_file(p)
    api._active_filepath = p; api._col_saha_name = 'Saha İsmi'
    r1 = api.save_station_field('TESTSAHA', 'Not', 'deneme1')
    wbv = openpyxl.load_workbook(p, read_only=True); v1 = wbv.active['E2'].value; wbv.close()
    check("T1 openpyxl fallback yazdı", r1.get('success') and v1 == 'deneme1', f"{r1} v={v1}")

    # --- T2: COM yolu (dosya Excel'de açık) ---
    wbcom = excel.Workbooks.Open(p)
    opened_names.add('saha_test.xlsx')
    r2 = api.save_station_field('TESTSAHA', 'Not', 'deneme2')
    v2 = wbcom.Worksheets(1).Cells(2, 5).Value
    check("T2 COM yazma (Excel açıkken)", r2.get('success') and str(v2) == 'deneme2', f"{r2} v={v2}")

    # --- T3: salt-okunur yeniden açma yolu ---
    wbcom.Close(False)
    opened_names.discard('saha_test.xlsx')
    wbro = excel.Workbooks.Open(p, ReadOnly=True)
    r3 = api.save_station_field('TESTSAHA', 'Not', 'deneme3')
    # kodumuz kitabı kapatıp yeniden açtığı için eski handle geçersiz; çalışan instance üzerinden doğrula
    v3 = None
    for w in list(excel.Workbooks):
        if str(w.Name).lower() == 'saha_test.xlsx':
            v3 = w.Worksheets(1).Cells(2, 5).Value
            w.Close(False)
    check("T3 salt-okunur kitap yeniden açılıp yazıldı", r3.get('success') and str(v3) == 'deneme3', f"{r3} v={v3}")

    # --- T4a: OMC disk write, openpyxl yolu (Excel'de değil) ---
    p2 = os.path.join(TMP, 'omc_test.xlsx')
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'OMC'
    headers = ['SITE NAME', 'IL', 'OMC', 'KAPI', 'ALARM SAATI', 'BILDIRIM SAATI',
               'MUDAHALE TAR', 'MUDAHALE SAAT', 'PERSONEL', 'ISLEM', 'ENV', 'SERI',
               'J START TAR', 'J START SAAT', 'J STOP TAR', 'J STOP SAAT']
    ws.append(headers)
    ws.append(['TESTSAHA', 'ANTALYA', '', '', '', '', '', '', '', '', '', '', '01.10.2026', '10:00', '', ''])
    wb.save(p2)
    api._omc_report_path = p2
    api._execute_omc_disk_write('stop_generator', {'row_index': 2, 'site_name': 'TESTSAHA',
                                                   'stop_tarih': '05.10.2026', 'stop_saat': '14:30'})
    wbv = openpyxl.load_workbook(p2, read_only=True)
    t4a = (wbv.active['O2'].value, wbv.active['P2'].value); wbv.close()
    check("T4a OMC stop_generator (openpyxl) -> GERÇEK tarih/saat değeri",
          getattr(t4a[0], 'year', None) == 2026 and getattr(t4a[0], 'day', None) == 5
          and getattr(t4a[0], 'month', None) == 10 and not isinstance(t4a[0], str)
          and getattr(t4a[1], 'hour', None) == 14 and getattr(t4a[1], 'minute', None) == 30,
          str(t4a))

    # --- T4b: OMC disk write, COM yolu (dosya Excel'de açıkken) ---
    wbomc = excel.Workbooks.Open(p2)
    opened_names.add('omc_test.xlsx')
    api._execute_omc_disk_write('stop_generator', {'row_index': 2, 'site_name': 'TESTSAHA',
                                                   'stop_tarih': '06.10.2026', 'stop_saat': '15:45'})
    _d4b = wbomc.Worksheets(1).Cells(2, 15).Value
    _s4b = wbomc.Worksheets(1).Cells(2, 16).Value
    t4b = (str(_d4b), str(_s4b))
    # COM'a Value2 (seri sayı) yazıldığı için saat hücresi 15:45 = 0,65625 kesri döner
    _s4b_ok = (getattr(_s4b, 'hour', None) == 15 and getattr(_s4b, 'minute', None) == 45) or (
        isinstance(_s4b, (int, float))
        and abs(float(_s4b) - (15 * 3600 + 45 * 60) / 86400.0) < 1e-6)
    check("T4b OMC stop_generator (COM, Excel açık) -> GERÇEK tarih/saat değeri",
          getattr(_d4b, 'year', None) == 2026 and getattr(_d4b, 'day', None) == 6
          and getattr(_d4b, 'month', None) == 10 and not isinstance(_d4b, str)
          and _s4b_ok,
          str(t4b))
    wbomc.Close(False)
    opened_names.discard('omc_test.xlsx')

    # --- T5: load_omc_report_data dosya tutamacını bırakıyor mu? (bırakmazsa Windows rename başarısız olur) ---
    r5 = api.load_omc_report_data(p2)
    renamed = True
    p3 = p2 + '.renamed'
    try:
        os.rename(p2, p3); os.rename(p3, p2)
    except OSError as e:
        renamed = False
        print("rename error:", e)
    check("T5 rapor okundu + dosya kilidi bırakıldı", r5.get('success') and renamed, f"success={r5.get('success')} renamed={renamed}")

except Exception:
    import traceback; traceback.print_exc()
    check("beklenmeyen hata", False)
finally:
    # sadece bizim açtığımız kitapları kapat; kullanıcıya aitleri asla
    for w in list(excel.Workbooks):
        if str(w.Name).lower() in ('saha_test.xlsx', 'omc_test.xlsx'):
            try: w.Close(False)
            except Exception: pass
    if created_excel:
        try: excel.Quit()
        except Exception: pass

failed = [r for r in results if not r[1]]
print(f"\nSONUC: {len(results) - len(failed)}/{len(results)} PASS")
sys.exit(1 if failed else 0)
