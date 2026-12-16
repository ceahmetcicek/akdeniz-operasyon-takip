# -*- coding: utf-8 -*-
"""Saha alanı düzenleme ve Excel dışa aktarma."""

import os
import live_sources
import station_kmz
from omc_excel import _com_col_values, _com_set_cell_text
from app_paths import APP_DIR
import logging_config
logger = logging_config.get_logger(__name__)


class StationEditMixin:
    # ===== STATION EDITING =====


    # ===== STATION EDITING =====

    def save_station_field(self, saha_name, column, value):
        """Update a single Excel cell for the given station row."""
        if not self._active_filepath:
            return {"success": False, "error": "Excel dosyası yüklü değil."}
        if station_kmz.is_kmz_path(self._active_filepath):
            return {"success": False, "error": "Saha listesi KMZ/KML — düzenlemeler dosyaya yazılamaz "
                                                 "(salt okunur). Excel listesi seçerseniz kaydedilir."}

        # 1. COM-first: if Excel has this workbook open, write through Excel itself
        #    (openpyxl cannot save while Excel holds the file lock).
        excel_app, open_wb = self._find_open_excel_workbook(self._active_filepath)
        if open_wb is not None:
            try:
                if getattr(open_wb, 'ReadOnly', False):
                    ro_path = str(open_wb.FullName or self._active_filepath)
                    open_wb.Close(SaveChanges=False)
                    open_wb = excel_app.Workbooks.Open(ro_path)
                ws = open_wb.ActiveSheet
                col_saha_idx = None
                target_col_idx = None
                max_cols = min(max(ws.UsedRange.Columns.Count, 1), 200)
                for c in range(1, max_cols + 1):
                    hv = str(ws.Cells(1, c).Value or '')
                    if hv == str(self._col_saha_name):
                        col_saha_idx = c
                    if hv == str(column):
                        target_col_idx = c
                if col_saha_idx is None:
                    return {"success": False, "error": "Saha sütunu başlıkta bulunamadı."}
                if target_col_idx is None:
                    return {"success": False, "error": f"Sütun bulunamadı: {column}"}
                last_row = ws.Cells(ws.Rows.Count, col_saha_idx).End(-4162).Row
                col_vals = _com_col_values(ws.Range(ws.Cells(2, col_saha_idx), ws.Cells(last_row, col_saha_idx)).Value)
                found = False
                for i in range(len(col_vals)):
                    if str(col_vals[i] or '').strip() == str(saha_name).strip():
                        r = 2 + i
                        if value == '':
                            ws.Cells(r, target_col_idx).ClearContents()
                        else:
                            _com_set_cell_text(ws.Cells(r, target_col_idx), value)
                        found = True
                        break
                if not found:
                    return {"success": False, "error": f"Saha satırı bulunamadı: {saha_name}"}
                open_wb.Save()
                return {"success": True}
            except Exception as com_err:
                logger.warning("COM station field write failed, falling back to openpyxl", extra={"error": str(com_err)})

        # 2. Fallback: openpyxl (only works when no other program holds the file)
        wb = None
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self._active_filepath)
            ws = wb.active

            # Locate header row
            col_saha_idx = None
            target_col_idx = None
            for cell in ws[1]:
                if cell.value is None:
                    continue
                if str(cell.value) == str(self._col_saha_name):
                    col_saha_idx = cell.column
                if str(cell.value) == str(column):
                    target_col_idx = cell.column

            if col_saha_idx is None:
                return {"success": False, "error": "Saha sütunu başlıkta bulunamadı."}
            if target_col_idx is None:
                return {"success": False, "error": f"Sütun bulunamadı: {column}"}

            # Find the station row by saha name
            found = False
            for row in ws.iter_rows(min_row=2):
                cell_val = row[col_saha_idx - 1].value
                if str(cell_val).strip() == str(saha_name).strip():
                    row[target_col_idx - 1].value = value if value != '' else None
                    found = True
                    break

            if not found:
                return {"success": False, "error": f"Saha satırı bulunamadı: {saha_name}"}

            wb.save(self._active_filepath)
            return {"success": True}
        except PermissionError:
            return {"success": False, "error": "Excel dosyası başka bir program tarafından açık. Lütfen kapatıp tekrar deneyin."}
        except Exception as e:
            return {"success": False, "error": str(e)}
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

    # ===== LOCATION / BROWSER METHODS =====

    def open_in_browser(self, url):
        """Open a URL in the user's default web browser."""
        try:
            import webbrowser
            webbrowser.open(url)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # ===== DCNMS PENCERESİ (yeni SEKME değil) =====
    # Tek açılış: açma işi JS'te `window.open` ile değil, burada yapılır.
    DCNMS_WIN_WIDTH = live_sources.DCNMS_WIN_WIDTH    # 470
    DCNMS_WIN_HEIGHT = live_sources.DCNMS_WIN_HEIGHT  # 250

    def open_dcnms_window(self, urls):
        """DCNMS sayfalarını AYRI bir pencerede açar (sayfa alanı 470×250 · yeni sekme DEĞİL).

        Yol: `open_chrome_window` — kullanıcının **varsayılan Chrome profilinde** `--app`
        penceresi (sekme/araç çubuğu yok) açılır; ölçü/konum pencere **gizliyken** uygulanır
        (`SWP_NOSENDCHANGING`) → kullanıcı pencerenin 945×1012'lik ilk hâlini görmesin diye
        (kullanıcı bildirimi: *“tam ekran açıyor önce hemen sonra küçültüyor”*). DCNMS
        oturumu/çerezi bu profildedir; hedef **sayfa alanıdır** (470×250) — sitenin kendi
        `window.open(width=470,height=250)` popup'ıyla aynı içerik alanı.

        ⚠️ `window.open` popup'ı BİLİNÇLİ OLARAK KULLANILMAZ: DCNMS sayfası oturumsuz
        açıldığında `realtime_inc.php` gönderdiği içerikle pencereyi **kendini kapatıyor**
        (ölçüldü) ve script'in açmadığı bir pencere (komut satırıyla açılan `--app`) sayfa
        tarafından kapatılamaz → pencere kalıcı olur.

        Chrome/pywin32 de yoksa **son** yedek: varsayılan tarayıcı (sekme).
        `urls`: tek URL ya da liste (çoklu DCNMS'te tek çağrı yeter).
        Döner: `{success, opened, total, method}` (`method`: 'chrome-window' | 'browser').
        """
        if isinstance(urls, str):
            items = [urls]
        elif isinstance(urls, (list, tuple)):
            items = [str(u) for u in urls]
        else:
            items = []
        items = [u.strip() for u in items if u and u.strip()]
        if not items:
            return {"success": False, "error": "URL yok", "opened": 0, "total": 0}

        opened = 0
        last = {}
        for u in items:
            win = live_sources.open_chrome_window(u, self.DCNMS_WIN_WIDTH, self.DCNMS_WIN_HEIGHT)
            if win:
                opened += 1
                last = win
        if opened:
            logger.info("DCNMS penceresi açıldı",
                        extra={"adet": opened, "toplam": len(items), "yol": "chrome-window",
                               "olcu": f"{self.DCNMS_WIN_WIDTH}x{self.DCNMS_WIN_HEIGHT}",
                               "sayfa": last.get("page"), "dis_olcu": last.get("outer")})
            return {"success": True, "opened": opened, "total": len(items),
                    "method": "chrome-window", "page": last.get("page"),
                    "outer": last.get("outer"), "client": last.get("client")}

        import webbrowser
        for u in items:
            try:
                webbrowser.open(u)
                opened += 1
            except Exception as e:
                logger.warning("DCNMS yedek tarayıcıda açılamadı", extra={"error": str(e)})
        logger.info("DCNMS varsayılan tarayıcıya bırakıldı (Chrome/pywin32 yok)",
                    extra={"adet": opened, "toplam": len(items)})
        return {"success": bool(opened), "opened": opened, "total": len(items), "method": "browser"}

    def export_to_excel(self, current_data):
        """Saves current table data to an Excel file matching the user's styling (orange headers, borders)."""
        try:
            if not current_data:
                return {"success": False, "error": "Aktarılacak veri bulunamadı!"}

            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Planlı Kesintiler"

            # Enable grid lines
            ws.views.sheetView[0].showGridLines = True

            # Headers
            headers = ["BÖLGE", "SAHA ADI", "KESİNTİ SÜRESİ"]
            ws.append(headers)

            # Style definitions
            orange_fill = PatternFill(start_color="FFC000", end_color="FFC000", fill_type="solid")
            header_font = Font(name="Calibri", size=11, bold=True)
            body_font = Font(name="Calibri", size=11, bold=False)
            
            thin_border = Border(
                left=Side(style='thin', color='000000'),
                right=Side(style='thin', color='000000'),
                top=Side(style='thin', color='000000'),
                bottom=Side(style='thin', color='000000')
            )

            # Style header row
            for col_idx in range(1, 4):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = orange_fill
                cell.font = header_font
                cell.border = thin_border
                cell.alignment = Alignment(horizontal="center", vertical="center")

            # Helper for formatting excel date
            def format_excel_date(date_str):
                if not date_str:
                    return ''
                try:
                    parts = date_str.split('-')
                    if len(parts) == 3:
                        return f"{parts[2]}.{parts[1]}.{parts[0]}"
                except Exception:
                    pass
                return date_str

            # Determine date context
            unique_dates = set(r.get('tarih') for r in current_data if r.get('tarih'))
            is_single_date = len(unique_dates) <= 1

            # Write data rows
            for r_idx, row in enumerate(current_data, start=2):
                bolge = str(row.get('il', '')).upper()
                saha = str(row.get('saha', ''))
                
                # Format time
                hours = str(row.get('baslangic', ''))
                if is_single_date:
                    kesinti_suresi = hours
                else:
                    date_formatted = format_excel_date(row.get('tarih'))
                    kesinti_suresi = f"{date_formatted} {hours}"
                
                ws.cell(row=r_idx, column=1, value=bolge)
                ws.cell(row=r_idx, column=2, value=saha)
                ws.cell(row=r_idx, column=3, value=kesinti_suresi)

                # Style data cells
                for col_idx in range(1, 4):
                    cell = ws.cell(row=r_idx, column=col_idx)
                    cell.font = body_font
                    cell.border = thin_border
                    if col_idx in (1, 3):
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center")

            # Auto-fit columns
            for col in ws.columns:
                max_len = 0
                col_letter = get_column_letter(col[0].column)
                for cell in col:
                    if cell.value:
                        max_len = max(max_len, len(str(cell.value)))
                ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

            # Set row heights
            ws.row_dimensions[1].height = 25
            for r in range(2, len(current_data) + 2):
                ws.row_dimensions[r].height = 20

            filename = "Planli_Kesintiler_Raporu.xlsx"
            filepath = os.path.join(APP_DIR, filename)
            wb.save(filepath)

            # Reveal in explorer
            import subprocess
            subprocess.Popen(f'explorer /select,"{filepath}"')

            return {"success": True, "filepath": filepath, "filename": filename}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save_station_fields(self, saha_name, updated_fields):
        """Batch update fields for a specific station in the active Excel file."""
        if not self._active_filepath or not os.path.exists(self._active_filepath):
            return {"success": False, "error": "Aktif Excel dosyası bulunamadı."}
        if station_kmz.is_kmz_path(self._active_filepath):
            return {"success": False, "error": "Saha listesi KMZ/KML — düzenlemeler dosyaya yazılamaz "
                                                 "(salt okunur). Excel listesi seçerseniz kaydedilir."}

        # 1. COM-first (works while Excel has the file open)
        excel_app, open_wb = self._find_open_excel_workbook(self._active_filepath)
        if open_wb is not None:
            try:
                if getattr(open_wb, 'ReadOnly', False):
                    ro_path = str(open_wb.FullName or self._active_filepath)
                    open_wb.Close(SaveChanges=False)
                    open_wb = excel_app.Workbooks.Open(ro_path)
                ws = open_wb.ActiveSheet
                max_cols = min(max(ws.UsedRange.Columns.Count, 1), 200)
                headers_com = [str(ws.Cells(1, c).Value or '') for c in range(1, max_cols + 1)]
                col_saha = getattr(self, '_col_saha_name', None) or next((h for h in headers_com if h and 'saha' in h.lower()), None)
                if not col_saha or col_saha not in headers_com:
                    return {"success": False, "error": "Saha sütunu bulunamadı."}
                saha_col_idx = headers_com.index(col_saha) + 1
                last_row = ws.Cells(ws.Rows.Count, saha_col_idx).End(-4162).Row
                col_vals = _com_col_values(ws.Range(ws.Cells(2, saha_col_idx), ws.Cells(last_row, saha_col_idx)).Value)
                target_row_idx = None
                for i in range(len(col_vals)):
                    if str(col_vals[i] or '').strip() == str(saha_name or '').strip():
                        target_row_idx = 2 + i
                        break
                if not target_row_idx:
                    return {"success": False, "error": f"Saha Excel'de bulunamadı: {saha_name}"}
                for field_name, new_val in updated_fields.items():
                    if field_name in headers_com:
                        fc = headers_com.index(field_name) + 1
                        _com_set_cell_text(ws.Cells(target_row_idx, fc), new_val)
                open_wb.Save()
                return {"success": True, "message": "Excel başarıyla güncellendi."}
            except Exception as com_err:
                logger.warning("COM batch write failed, falling back to openpyxl", extra={"error": str(com_err)})

        # 2. Fallback: openpyxl
        wb = None
        try:
            import openpyxl
            wb = openpyxl.load_workbook(self._active_filepath)
            ws = wb.active

            headers = [cell.value for cell in ws[1]]
            col_saha = getattr(self, '_col_saha_name', None) or next((h for h in headers if h and 'saha' in str(h).lower()), None)
            if not col_saha or col_saha not in headers:
                return {"success": False, "error": "Saha sütunu bulunamadı."}

            saha_col_idx = headers.index(col_saha) + 1

            # Find matching row
            target_row_idx = None
            for r_idx in range(2, ws.max_row + 1):
                val = ws.cell(row=r_idx, column=saha_col_idx).value
                if str(val or '').strip() == str(saha_name or '').strip():
                    target_row_idx = r_idx
                    break

            if not target_row_idx:
                return {"success": False, "error": f"Saha Excel'de bulunamadı: {saha_name}"}

            # Update fields
            for field_name, new_val in updated_fields.items():
                if field_name in headers:
                    field_col_idx = headers.index(field_name) + 1
                    ws.cell(row=target_row_idx, column=field_col_idx, value=new_val)

            wb.save(self._active_filepath)
            return {"success": True, "message": "Excel başarıyla güncellendi."}
        except Exception as e:
            return {"success": False, "error": str(e)}
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass
