# -*- coding: utf-8 -*-
"""OMC arıza raporu okuma/yazma."""

from collections import OrderedDict
from datetime import datetime
import datetime as _dtlib
import excel_com
import json
import os
import re
import webview
from omc_excel import REFERENCE_FORMAT_KEY, _com_col_values, _com_ensure_row_format_like_above, _com_header_row, _com_set_cell_value, _is_open_generator_row, _openpyxl_ensure_format_like_above, _openpyxl_set_cell_value, field_value_kind
from site_ident import format_elapsed_tr, looks_like_station_list_name, normalize_tr, omc_entry_datetime, site_identity_keys, sites_are_same
from app_paths import APP_DIR
import logging_config
logger = logging_config.get_logger(__name__)


class OmcMixin:
    # ===== OMC REPORT METHODS =====

    def _get_omc_config_file(self):
        return os.path.join(APP_DIR, 'omc_config.json')

    def _load_omc_config(self):
        """Yalnızca kullanıcı tercihleri (nöbetçi) okunur.
        Excel dosya YOLLARI otomatik uygulanmaz — rapor ve saha listesi
        Excel'leri kullanıcı programa vermedikçe açılmaz (yer ve adlar değişebilir)."""
        self._omc_report_path = None
        self._last_station_excel = None
        self._board_report_path = None
        self._board_index = None
        self._board_site_index = None
        self._board_sites = []
        self._board_models = OrderedDict()
        self._board_site = None
        try:
            cfg_file = self._get_omc_config_file()
            if os.path.exists(cfg_file):
                with open(cfg_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self._omc_nobetci = data.get('omc_nobetci', '')
        except Exception as e:
            logger.error("Error loading OMC config", extra={"error": str(e)})

    def _save_omc_config(self):
        # Kural: config dosyası SADECE nöbetçi adını tutar; Excel/board yolları
        # diske yazılmaz (dosyalar sadece kullanıcı seçtiğinde okunur).
        try:
            cfg_file = self._get_omc_config_file()
            with open(cfg_file, 'w', encoding='utf-8') as f:
                json.dump({
                    'omc_nobetci': getattr(self, '_omc_nobetci', '')
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error("Error saving OMC config", extra={"error": str(e)})

    def _active_entries(self):
        """Çıkışı (MÜDAHALE SAATİ) girilmemiş → çalışması DEVAM EDEN kayıtlar.

        "Girişler" sekmesi bunları listeler. Sıra: en yeni kayıt üstte. Her
        kayda `elapsed` (giriş zamanından bu yana, ör. "2 sa 15 dk") eklenir.
        Rapor büyük olduğu için yalnız çıkışı olmayan kayıtlar kopyalanır.
        """
        now = datetime.now()
        out = []
        for rec in self._omc_cache.get("all_records", []) or []:
            if not rec or str(rec.get("mudahale_saat") or '').strip():
                continue
            item = dict(rec)
            entry_dt = omc_entry_datetime(item)
            item["entry_dt"] = entry_dt.strftime('%d.%m.%Y %H:%M') if entry_dt else ''
            item["elapsed"] = format_elapsed_tr(now - entry_dt) if entry_dt else ''
            out.append(item)
        out.sort(key=lambda r: (omc_entry_datetime(r) or datetime.min,
                                r.get("row_index") or 0), reverse=True)
        return out

    def get_omc_report_info(self):
        """Return current status, path and cached lists for the OMC report."""
        exists = bool(self._omc_report_path and os.path.isfile(self._omc_report_path))
        running_gens = self._omc_cache.get("running_generators", [])
        active_entries = self._active_entries()
        return {
            "success": True,
            "filepath": self._omc_report_path,
            "filename": os.path.basename(self._omc_report_path) if self._omc_report_path else None,
            "exists": exists,
            "nobetci": self._omc_nobetci or "",
            "total_records": self._omc_cache.get("total_records", 0),
            "personnel_list": self._omc_cache.get("personnel_list", []),
            "action_list": self._omc_cache.get("action_list", []),
            "guard_list": self._omc_cache.get("guard_list", []),
            "running_generators_count": len(running_gens),
            "running_generators": running_gens,
            "active_entries": active_entries,
            "active_entries_count": len(active_entries),
            "all_records": self._omc_cache.get("all_records", []),
            "loading": getattr(self, '_omc_loading', False),
            "last_station_excel": getattr(self, '_last_station_excel', None)
        }

    def browse_omc_report(self):
        """Open native file dialog to select OMC report Excel file."""
        try:
            file_types = ('Excel Dosyaları (*.xlsx;*.xls)', 'Tüm Dosyalar (*.*)')
            dialog_type = getattr(getattr(webview, 'FileDialog', None), 'OPEN', getattr(webview, 'OPEN_DIALOG', 10))
            result = self._window.create_file_dialog(
                dialog_type,
                allow_multiple=False,
                file_types=file_types
            )
            if result and len(result) > 0:
                filepath = result[0]
                self._omc_report_path = filepath
                self._save_omc_config()
                load_res = self.load_omc_report_data(filepath)
                info = self.get_omc_report_info()
                info["load_result"] = load_res
                return info
            return {"success": False, "error": "Dosya seçilmedi."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def set_omc_report_path(self, filepath):
        """Manually set or change OMC report path."""
        try:
            if filepath and os.path.isfile(filepath):
                self._omc_report_path = filepath
                self._save_omc_config()
                self.load_omc_report_data(filepath)
                return self.get_omc_report_info()
            return {"success": False, "error": "Geçersiz dosya yolu."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def set_omc_nobetci(self, nobetci):
        """Set active OMC guard name and persist to config."""
        self._omc_nobetci = str(nobetci or '').strip()
        self._save_omc_config()
        return {"success": True, "nobetci": self._omc_nobetci}

    def _is_omc_catalog_sheet_name(self, name):
        n = normalize_tr(str(name or ''))
        return 'SITE NAME DATA' in n or ('YEDEK' in n and 'DOKUNMA' in n) or n.startswith('YEDEK')

    def _is_omc_report_sheet_name(self, name):
        n = normalize_tr(str(name or ''))
        if self._is_omc_catalog_sheet_name(name):
            return False
        return ('OMC' in n and ('TAKIP' in n or 'RAPOR' in n)) or 'TAKIP RAPOR' in n

    def _pick_omc_report_sheet(self, wb):
        """Prefer the OMC takip sheet; never the site-catalog tabs."""
        names = list(getattr(wb, 'sheetnames', []) or [])
        for name in names:
            if self._is_omc_report_sheet_name(name):
                return wb[name], name
        for name in names:
            if not self._is_omc_catalog_sheet_name(name):
                return wb[name], name
        ws = getattr(wb, 'active', None)
        return ws, getattr(ws, 'title', None)

    def _pick_omc_catalog_sheet(self, wb):
        for name in list(getattr(wb, 'sheetnames', []) or []):
            n = normalize_tr(name)
            if 'SITE NAME DATA' in n:
                return wb[name], name
        return None, None

    def _pick_omc_report_sheet_com(self, wb):
        fallback = None
        try:
            for ws in wb.Worksheets:
                name = str(ws.Name)
                if self._is_omc_report_sheet_name(name):
                    return ws
                if fallback is None and not self._is_omc_catalog_sheet_name(name):
                    fallback = ws
        except Exception:
            pass
        return fallback

    def _expand_identity_keys(self, name):
        """Identity tokens plus catalog aliases (plan no, 1T-Axxxx, both name styles)."""
        keys = set(site_identity_keys(name))
        alias = self._omc_cache.get('alias_by_id') or {}
        extra = set()
        for k in list(keys):
            canon = alias.get(k)
            if canon:
                extra.update(site_identity_keys(canon))
        keys.update(extra)
        return keys

    def _resolve_omc_site_name(self, name):
        """Map a station-list name onto the OMC catalog SITE NAME when possible.

        GÜVENLİK KURALI: giriş zaten katalogda geçerli bir SITE NAME ise ASLA
        değiştirilmez — alias'taki belirsiz bir token (bkz. aşağıdaki çakışma
        kuralı) yüzünden Manavgat kaydı CANKAYA_2'ye çevrilemezdi.
        """
        if not name:
            return name
        if normalize_tr(str(name)) in (self._omc_cache.get('site_name_norm_set') or set()):
            return name
        alias = self._omc_cache.get('alias_by_id') or {}
        for k in site_identity_keys(name):
            if k in alias:
                return alias[k]
        return name

    def _load_omc_catalog_aliases(self, wb):
        """Build identity -> canonical SITE NAME from 'SITE NAME DATA' sheet.

        ÇÖKÜŞ KORUMASI: bir identity token'ı birden fazla saheye aitse alias'a
        HİÇ alınmaz. Gerçek örnek: CANKAYA_2'nin saha kodu '1T-E3085', Manavgat'ın
        Pln. Site No'su 'E3085' → eski kuralda ilk satır kazanıyor ve 'E3085' →
        B07_D3085_CANKAYA_2 oluyordu; Manavgat'a girilen kayıt yanlış sahaya
        yazılıyordu. Adından türeyen token'lar kod/pln'den önce gelir; farklı
        sahelerde geçiyorsa token tamamen elenir (belirsiz = kullanılmaz).
        """
        name_keys = {}    # token -> SITE NAME (SITE NAME'in kendisinden)
        other_keys = {}   # token -> SITE NAME (saha kodu / Pln. Site No'dan)
        conflicted = set()
        ws, _name = self._pick_omc_catalog_sheet(wb)
        if ws is None:
            self._omc_cache['alias_by_id'] = {}
            self._omc_cache['site_name_norm_set'] = set()
            return {}
        try:
            rows = ws.iter_rows(min_row=1, max_col=6, values_only=True)
            header = True
            col_name = 3
            col_kod = 1
            col_pln = 0
            for row in rows:
                if header:
                    header = False
                    headers = [normalize_tr(str(c or '')) for c in row]
                    for i, h in enumerate(headers):
                        if 'SITE NAME' in h or h == 'SITE NAME':
                            col_name = i
                        elif 'SAHA KOD' in h or h == 'SAHA KODU':
                            col_kod = i
                        elif 'PLN' in h or 'SITE NO' in h or 'SITE ID' in h:
                            col_pln = i
                    continue
                site_name = str(row[col_name] or '').strip() if col_name < len(row) else ''
                if not site_name:
                    continue
                kod = str(row[col_kod] or '').strip() if col_kod < len(row) else ''
                pln = row[col_pln] if col_pln < len(row) else None
                pln_keys = set()
                if pln is not None and str(pln).strip() and str(pln).strip().lower() != 'none':
                    pln_s = str(int(pln)) if isinstance(pln, float) and pln == int(pln) else str(pln).strip()
                    if pln_s.isdigit():
                        pln_keys.add(pln_s)
                        if len(pln_s) <= 5:
                            pln_keys.add(pln_s.zfill(5))
                for k in site_identity_keys(site_name):
                    if k in name_keys and name_keys[k] != site_name:
                        conflicted.add(k)
                    else:
                        name_keys[k] = site_name
                for k in site_identity_keys(kod) | pln_keys:
                    if k in other_keys and other_keys[k] != site_name:
                        conflicted.add(k)
                    else:
                        other_keys[k] = site_name
            # ad ↔ kod/pln çakışması da belirsizdir
            for k, v in name_keys.items():
                if k in other_keys and other_keys[k] != v:
                    conflicted.add(k)
        except Exception as e:
            logger.error("OMC catalog alias load error", extra={"error": str(e)})
        alias_by_id = {k: v for k, v in name_keys.items() if k not in conflicted}
        for k, v in other_keys.items():
            if k not in conflicted and k not in alias_by_id:
                alias_by_id[k] = v
        self._omc_cache['alias_by_id'] = alias_by_id
        self._omc_cache['site_name_norm_set'] = {normalize_tr(n) for n in name_keys.values()}
        return alias_by_id

    def _find_open_excel_workbook(self, filepath):
        """filepath acik bir Excel ornegindeyse (excel, wb) dondurur (merkezi katman)."""
        return excel_com.find_open_workbook(filepath)

    def _map_omc_headers(self, headers):
        """Map OMC report column names to field keys. Handles duplicate names like ALARM SAATİ."""
        import re
        col_map = {}
        seen_alarm_saat = False

        for idx, h in enumerate(headers):
            hn = normalize_tr(str(h or '')).upper()
            if 'SITE' in hn or 'SAHA' in hn:
                col_map['site_name'] = idx
            elif hn in ['IL', 'SEHIR']:
                col_map['il'] = idx
            elif 'NOBET' in hn or 'OMC' in hn:
                col_map['omc_nobetci'] = idx
            elif 'KAPI' in hn or 'ALARM TIPI' in hn or 'DURUM' in hn:
                col_map['alarm_tipi'] = idx
            elif 'ALARM' in hn and 'SAAT' in hn:
                if not seen_alarm_saat:
                    col_map['alarm_saat'] = idx
                    seen_alarm_saat = True
                else:
                    col_map['bildirim_saat'] = idx
            elif 'BILDIRIM' in hn and 'SAAT' in hn:
                col_map['bildirim_saat'] = idx
            elif 'BILDIRIM' in hn and ('TAR' in hn or 'GUN' in hn):
                col_map['bildirim_tarih'] = idx
            elif 'ALARM' in hn and ('TAR' in hn or 'GUN' in hn):
                col_map['alarm_tarih'] = idx
            elif 'MUDAHALE' in hn and 'SAAT' in hn:
                col_map['mudahale_saat'] = idx
            elif 'MUDAHALE' in hn and ('TAR' in hn or 'GUN' in hn):
                col_map['mudahale_tarih'] = idx
            elif 'START' in hn and 'SAAT' in hn:
                col_map['j_start_saat'] = idx
            elif 'START' in hn and ('TAR' in hn or 'GUN' in hn):
                col_map['j_start_tarih'] = idx
            elif 'STOP' in hn and 'SAAT' in hn:
                col_map['j_stop_saat'] = idx
            elif 'STOP' in hn and ('TAR' in hn or 'GUN' in hn):
                col_map['j_stop_tarih'] = idx
            elif 'PERSONEL' in hn or 'EKIP' in hn:
                col_map['personel'] = idx
            elif 'ISLEM' in hn or 'ACIKLAMA' in hn or 'YAPILAN' in hn:
                col_map['aciklama'] = idx
            elif 'ENV' in hn:
                col_map['env'] = idx
            elif 'SERI' in hn:
                col_map['j_seri'] = idx

        return col_map

    def _omc_write_worker(self):
        """Dedicated background thread worker to write OMC updates to disk without blocking UI."""
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass

        while True:
            try:
                task = self._omc_write_queue.get()
                if not task:
                    break
                action, data = task
                self._execute_omc_disk_write(action, data)
            except Exception as e:
                logger.error("OMC write worker exception", extra={"error": str(e)})
            finally:
                try:
                    self._omc_write_queue.task_done()
                except Exception:
                    pass

    @staticmethod
    def _row_is_open_generator(ws, r, col_map, com):
        """Satır GERÇEKTEN açık jeneratör mü? (start dolu, J STOP tarih+saat boş)"""
        vals = []
        for key in ('j_start_tarih', 'j_start_saat', 'j_stop_tarih', 'j_stop_saat'):
            if key not in col_map:
                return False
            c = col_map[key] + 1
            vals.append(ws.Cells(r, c).Value if com else ws.cell(r, c).value)
        return _is_open_generator_row(*vals)

    def _pick_open_generator_row_com(self, ws, matches, col_map, last_row):
        """Eşleşen satırlar arasından EN ALTTAKİ açık jeneratör satırı (yoksa None)."""
        cols = {}
        for key in ('j_start_tarih', 'j_start_saat', 'j_stop_tarih', 'j_stop_saat'):
            if key not in col_map:
                return None
            c = col_map[key] + 1
            cols[key] = _com_col_values(ws.Range(ws.Cells(2, c), ws.Cells(last_row, c)).Value)
        for r in reversed(matches):
            i = r - 2
            if any(i >= len(cols[k]) for k in cols):
                continue
            if _is_open_generator_row(cols['j_start_tarih'][i], cols['j_start_saat'][i],
                                      cols['j_stop_tarih'][i], cols['j_stop_saat'][i]):
                return r
        return None

    def _pick_open_generator_row_openpyxl(self, ws, matches, col_map):
        for r in reversed(matches):
            vals = []
            for key in ('j_start_tarih', 'j_start_saat', 'j_stop_tarih', 'j_stop_saat'):
                if key not in col_map:
                    return None
                vals.append(ws.cell(r, col_map[key] + 1).value)
            if _is_open_generator_row(*vals):
                return r
        return None

    def _find_row_in_sheet_com(self, ws, site_name, col_map, empty_col_key=None, open_generator=False):
        if not site_name:
            return None
        site_col = col_map.get('site_name', 1) + 1
        try:
            last_row = ws.Cells(ws.Rows.Count, site_col).End(-4162).Row
            col_vals = _com_col_values(ws.Range(ws.Cells(2, site_col), ws.Cells(last_row, site_col)).Value)
            if not col_vals:
                return None
            matches = [2 + i for i, v in enumerate(col_vals)
                       if sites_are_same(site_name, str(v or ''))]
            if not matches:
                return None
            if open_generator:
                picked = self._pick_open_generator_row_com(ws, matches, col_map, last_row)
                if picked:
                    return picked
            # Tercih: hedef alanı BOŞ olan satır (açık kayıt), alttan yukarı
            if empty_col_key is not None and empty_col_key in col_map:
                ecol = col_map[empty_col_key] + 1
                evals = _com_col_values(ws.Range(ws.Cells(2, ecol), ws.Cells(last_row, ecol)).Value)
                for r in reversed(matches):
                    idx = r - 2
                    if 0 <= idx < len(evals) and not str(evals[idx] or '').strip():
                        return r
            return matches[-1]
        except Exception:
            pass
        return None

    def _find_row_in_sheet_openpyxl(self, ws, site_name, col_map, empty_col_key=None, open_generator=False):
        if not site_name:
            return None
        site_col = col_map.get('site_name', 1) + 1
        try:
            matches = [r for r in range(2, ws.max_row + 1)
                       if sites_are_same(site_name, str(ws.cell(r, site_col).value or ''))]
            if not matches:
                return None
            if open_generator:
                picked = self._pick_open_generator_row_openpyxl(ws, matches, col_map)
                if picked:
                    return picked
            if empty_col_key is not None and empty_col_key in col_map:
                ecol = col_map[empty_col_key] + 1
                for r in reversed(matches):
                    if not str(ws.cell(r, ecol).value or '').strip():
                        return r
            return matches[-1]
        except Exception:
            pass
        return None

    def _resolve_omc_target_row(self, ws, site_name, row_index, col_map, empty_col_key, com,
                                open_generator=False):
        """Verilen satır GERÇEKTEN bu siteye ait mi? Değilse (veya verilmemişse)
        en doğru satırı bul: site eşleşmesi + hedef alan boş (açık kayıt),
        yoksa alttan eşleşme. Eski davranış: doğrulamasız satır → "3 satır aşağı" hatası.

        open_generator=True (J STOP yazımı): hedef, start dolu + J STOP tarih/saat
        BOŞ olan GERÇEKTEN açık jeneratör satırıdır; 2./3. jeneratör kayıtlarında
        kapalı ya da yarım-stop'lü satıra yazımın önüne geçer."""
        if row_index and site_name:
            try:
                r = int(row_index)
                if r >= 2:
                    site_col = col_map.get('site_name', 1) + 1
                    if com:
                        val = str(ws.Cells(r, site_col).Value or '')
                    else:
                        val = str(ws.cell(r, site_col).value or '')
                    if sites_are_same(site_name, val):
                        if open_generator:
                            if self._row_is_open_generator(ws, r, col_map, com):
                                return r
                            finder = (self._find_row_in_sheet_com if com
                                      else self._find_row_in_sheet_openpyxl)
                            found = finder(ws, site_name, col_map, open_generator=True)
                            return found or r
                        # Aynı site, ama bu satırda hedef alan DOLU mu?
                        # Aynı sitenin birden çok satırı olabilir; eski/kapalı satır yerine
                        # AÇIK kayda yazılmalı — "3 satır aşağı" hatasının kaynağı buydu.
                        if empty_col_key in col_map:
                            ecol = col_map[empty_col_key] + 1
                            if com:
                                ev = ws.Cells(r, ecol).Value
                            else:
                                ev = ws.cell(r, ecol).value
                            if str(ev or '').strip():
                                finder = (self._find_row_in_sheet_com if com
                                          else self._find_row_in_sheet_openpyxl)
                                found = finder(ws, site_name, col_map, empty_col_key=empty_col_key)
                                if found and found != r:
                                    if com:
                                        fv = ws.Cells(found, ecol).Value
                                    else:
                                        fv = ws.cell(found, ecol).value
                                    if not str(fv or '').strip():
                                        return found  # açık kayıt bulundu
                        return r
            except Exception:
                pass
        if com:
            return self._find_row_in_sheet_com(ws, site_name, col_map, empty_col_key=empty_col_key,
                                               open_generator=open_generator)
        return self._find_row_in_sheet_openpyxl(ws, site_name, col_map, empty_col_key=empty_col_key,
                                                open_generator=open_generator)

    def _execute_omc_disk_write(self, action, data):
        """Execute physical disk write for OMC report Excel file with automatic retry and format preservation."""
        if not self._omc_report_path or not os.path.isfile(self._omc_report_path):
            return

        # 1. Try COM Automation first (if Excel is running with workbook open)
        excel_app, open_wb = self._find_open_excel_workbook(self._omc_report_path)
        com_error_msg = None
        if open_wb is not None:
            try:
                self._silence_excel_alerts(excel_app)
                # A read-only workbook cannot be saved via Save(); reopen it writable
                # (read-only workbooks cannot hold unsaved edits, so nothing is lost).
                if getattr(open_wb, 'ReadOnly', False):
                    ro_path = str(open_wb.FullName or self._omc_report_path)
                    open_wb.Close(SaveChanges=False)
                    open_wb = excel_app.Workbooks.Open(ro_path, UpdateLinks=0)
                ws = self._pick_omc_report_sheet_com(open_wb) or open_wb.ActiveSheet
                # Üst sınır: UsedRange 16384 sütuna kadar şişebilir; 16384 tek tek
                # COM çağrısı ~79 sn sürüyordu. Başlıklar ilk 200 sütunda tanımlıdır.
                max_cols = min(max(ws.UsedRange.Columns.Count, 18), 200)
                headers = _com_header_row(ws, max_cols)  # TEK aralık okuması (eski: 200 hücre ~0,54 s)
                col_map = self._map_omc_headers(headers)

                if action == 'stop_generator':
                    target_row = self._resolve_omc_target_row(ws, data.get('site_name'), data.get('row_index'),
                                                              col_map, 'j_stop_saat', com=True,
                                                              open_generator=True)
                    if not target_row:
                        return  # yazılacak satır yok: openpyxl'e düşmek aynı sonucu verir (9 s gecikme)
                    stop_tarih_col = col_map.get('j_stop_tarih', 16)
                    stop_saat_col = col_map.get('j_stop_saat', 17)
                    _com_ensure_row_format_like_above(ws, target_row, [stop_tarih_col + 1, stop_saat_col + 1])
                    _com_set_cell_value(ws.Cells(target_row, stop_tarih_col + 1),
                                        data['stop_tarih'], 'date')
                    _com_set_cell_value(ws.Cells(target_row, stop_saat_col + 1),
                                        data['stop_saat'], 'time')
                    open_wb.Save()
                    return

                elif action == 'close_site_entry':
                    target_row = self._resolve_omc_target_row(ws, data.get('site_name'), data.get('row_index'),
                                                              col_map, 'mudahale_saat', com=True)
                    if not target_row:
                        return  # yazılacak satır yok (bkz. yukarısı)
                    mud_tar_col = col_map.get('mudahale_tarih', 8)
                    mud_saat_col = col_map.get('mudahale_saat', 9)
                    _com_ensure_row_format_like_above(ws, target_row, [mud_tar_col + 1, mud_saat_col + 1])
                    _com_set_cell_value(ws.Cells(target_row, mud_tar_col + 1),
                                        data['cikis_tarih'], 'date')
                    _com_set_cell_value(ws.Cells(target_row, mud_saat_col + 1),
                                        data['cikis_saat'], 'time')
                    open_wb.Save()
                    return

                elif action == 'add_entry':
                    entry_data = data.get('entry_data') or {}
                    site_col = col_map.get('site_name', 1) + 1
                    target_r = None
                    last_used_r = ws.Cells(ws.Rows.Count, site_col).End(-4162).Row
                    if last_used_r < 1:
                        last_used_r = 1
                    
                    # Tek COM okumasıyla tüm site sütununu çek
                    # (15.000+ tek tek hücre çağrısı ~79 sn'ye mal oluyordu)
                    max_scan = max(last_used_r + 10, ws.UsedRange.Rows.Count)
                    col_vals = _com_col_values(ws.Range(ws.Cells(2, site_col), ws.Cells(max_scan, site_col)).Value)
                    target_r = None
                    for i in range(len(col_vals)):
                        if col_vals[i] is None or not str(col_vals[i]).strip():
                            target_r = 2 + i
                            break

                    new_row_idx = target_r if target_r is not None else (last_used_r + 1)

                    # Yazılacak (sütun, değer, tür, kardeş sütun) dörtlüleri bir kez
                    # belirlenir; biçim hazırlığı TÜM sütunlar için tek turda yapılır
                    # (aralık kopyası), sonra değerler yazılır (değerler biçime dokunmaz).
                    # Kardeş sütun: BİLDİRİM/MÜDAHALE/J STOP tarih-saatinin biçimi
                    # bozuksa biçim ALARM (veya J START) sütunundan alınır; böylece
                    # ikinci "ALARM SAATİ" sütunu da ilkiyle aynı görünür.
                    writes = []
                    for key, val in entry_data.items():
                        if key not in col_map:
                            continue
                        ref_key = REFERENCE_FORMAT_KEY.get(key)
                        ref_col = (col_map[ref_key] + 1) if ref_key in col_map else 0
                        writes.append((col_map[key] + 1, val, field_value_kind(key), ref_col))
                    _com_ensure_row_format_like_above(ws, new_row_idx,
                                                     [c for c, _v, _k, _r in writes])
                    for col_idx, val, kind, ref_col in writes:
                        _com_set_cell_value(ws.Cells(new_row_idx, col_idx), val, kind,
                                            ref_cell=(ws.Cells(new_row_idx, ref_col)
                                                      if ref_col else None))

                    open_wb.Save()
                    return
            except Exception as com_err:
                com_error_msg = str(com_err)
                logger.warning("COM write failed, falling back to openpyxl", extra={"action": action, "error": str(com_err)})

        # 2. Fallback: openpyxl with retry
        import openpyxl
        from copy import copy
        import time

        for attempt in range(3):
            wb = None
            try:
                wb = openpyxl.load_workbook(
                    self._omc_report_path,
                    keep_vba=True if self._omc_report_path.lower().endswith(('.xlsm', '.xltm')) else False
                )
                ws, _sheet_name = self._pick_omc_report_sheet(wb)
                headers = [str(c.value or '').strip() for c in ws[1][:18]]
                col_map = self._map_omc_headers(headers)

                if action == 'stop_generator':
                    target_row = self._resolve_omc_target_row(ws, data.get('site_name'), data.get('row_index'),
                                                              col_map, 'j_stop_saat', com=False,
                                                              open_generator=True)
                    if target_row and target_row <= ws.max_row:
                        stop_tarih_col = col_map.get('j_stop_tarih', 16)
                        stop_saat_col = col_map.get('j_stop_saat', 17)
                        _openpyxl_ensure_format_like_above(ws, target_row, stop_tarih_col + 1)
                        _openpyxl_ensure_format_like_above(ws, target_row, stop_saat_col + 1)
                        _openpyxl_set_cell_value(ws, target_row, stop_tarih_col + 1,
                                                 data['stop_tarih'], 'date')
                        _openpyxl_set_cell_value(ws, target_row, stop_saat_col + 1,
                                                 data['stop_saat'], 'time')

                elif action == 'close_site_entry':
                    target_row = self._resolve_omc_target_row(ws, data.get('site_name'), data.get('row_index'),
                                                              col_map, 'mudahale_saat', com=False)
                    if target_row and target_row <= ws.max_row:
                        mud_tar_col = col_map.get('mudahale_tarih', 8)
                        mud_saat_col = col_map.get('mudahale_saat', 9)
                        _openpyxl_ensure_format_like_above(ws, target_row, mud_tar_col + 1)
                        _openpyxl_ensure_format_like_above(ws, target_row, mud_saat_col + 1)
                        _openpyxl_set_cell_value(ws, target_row, mud_tar_col + 1,
                                                 data['cikis_tarih'], 'date')
                        _openpyxl_set_cell_value(ws, target_row, mud_saat_col + 1,
                                                 data['cikis_saat'], 'time')

                elif action == 'add_entry':
                    entry_data = data['entry_data']
                    row_len = len(headers)
                    new_row = [''] * row_len
                    kinds = ['text'] * row_len
                    refs = [0] * row_len      # kardeş sütun (biçim kaynağı, 1 tabanlı)
                    for key, val in entry_data.items():
                        if key in col_map:
                            idx = col_map[key]
                            if idx < row_len:
                                new_row[idx] = str(val if val is not None else '').strip()
                                kinds[idx] = field_value_kind(key)
                                ref_key = REFERENCE_FORMAT_KEY.get(key)
                                if ref_key in col_map and col_map[ref_key] != idx:
                                    refs[idx] = col_map[ref_key] + 1

                    site_col = col_map.get('site_name', 1) + 1
                    # Find first empty row (where site name is empty), or append if none
                    target_r = None
                    for r in range(2, ws.max_row + 1):
                        s_val = ws.cell(r, site_col).value
                        if not s_val or not str(s_val).strip():
                            target_r = r
                            break

                    if target_r is not None:
                        new_row_idx = target_r
                        for c_idx in range(1, row_len + 1):
                            val_to_set = new_row[c_idx - 1]
                            if val_to_set:
                                _openpyxl_ensure_format_like_above(ws, new_row_idx, c_idx)
                                _openpyxl_set_cell_value(ws, new_row_idx, c_idx,
                                                         val_to_set, kinds[c_idx - 1],
                                                         ref_col=refs[c_idx - 1])
                    else:
                        prev_row_idx = ws.max_row
                        ws.append(new_row)
                        new_row_idx = ws.max_row
                        if prev_row_idx >= 2:
                            for c_idx in range(1, row_len + 1):
                                prev_cell = ws.cell(row=prev_row_idx, column=c_idx)
                                curr_cell = ws.cell(row=new_row_idx, column=c_idx)
                                if prev_cell.has_style:
                                    if prev_cell.font: curr_cell.font = copy(prev_cell.font)
                                    if prev_cell.border: curr_cell.border = copy(prev_cell.border)
                                    if prev_cell.fill: curr_cell.fill = copy(prev_cell.fill)
                                    if prev_cell.number_format: curr_cell.number_format = copy(prev_cell.number_format)
                                    if prev_cell.protection: curr_cell.protection = copy(prev_cell.protection)
                                    if prev_cell.alignment: curr_cell.alignment = copy(prev_cell.alignment)

                        if ws.row_dimensions[prev_row_idx].height is not None:
                            ws.row_dimensions[new_row_idx].height = ws.row_dimensions[prev_row_idx].height
                        # Tarih/saat sütunları gerçek Excel değeri olarak yazılır
                        for c_idx in range(1, row_len + 1):
                            if kinds[c_idx - 1] != 'text' and new_row[c_idx - 1]:
                                _openpyxl_set_cell_value(ws, new_row_idx, c_idx,
                                                         new_row[c_idx - 1], kinds[c_idx - 1],
                                                         ref_col=refs[c_idx - 1])

                    # Update table reference if present
                    if hasattr(ws, 'tables') and ws.tables:
                        tbl_list = ws.tables.values() if isinstance(ws.tables, dict) else ws.tables
                        for tbl in tbl_list:
                            try:
                                m = re.match(r'^([A-Za-z]+)(\d+):([A-Za-z]+)(\d+)$', str(tbl.ref or ''))
                                if m:
                                    start_col, start_r, end_col, end_r = m.groups()
                                    if int(end_r) < new_row_idx:
                                        tbl.ref = f"{start_col}{start_r}:{end_col}{new_row_idx}"
                            except Exception:
                                pass

                    # Update auto_filter reference if present
                    if ws.auto_filter and ws.auto_filter.ref:
                        try:
                            m = re.match(r'^([A-Za-z]+)(\d+):([A-Za-z]+)(\d+)$', str(ws.auto_filter.ref or ''))
                            if m:
                                start_col, start_r, end_col, end_r = m.groups()
                                if int(end_r) < new_row_idx:
                                    ws.auto_filter.ref = f"{start_col}{start_r}:{end_col}{new_row_idx}"
                        except Exception:
                            pass

                wb.save(self._omc_report_path)
                wb.close()
                return
            except PermissionError as p_err:
                if wb is not None:
                    try:
                        wb.close()
                    except Exception:
                        pass
                logger.warning("openpyxl save PermissionError", extra={"attempt": attempt + 1, "error": str(p_err)})
                time.sleep(1.0)
            except Exception as e_save:
                if wb is not None:
                    try:
                        wb.close()
                    except Exception:
                        pass
                logger.warning("openpyxl save error", extra={"attempt": attempt + 1, "error": str(e_save)})
                time.sleep(0.5)

        # If all retries failed, notify user
        if self._window:
            detail = f" (COM: {com_error_msg[:120]})" if com_error_msg else ""
            detail = detail.replace("\\", "").replace("'", "")
            try:
                self._window.evaluate_js(f"showToast('⚠️ Excel dosyası başka bir program tarafından kilitli tutulduğu için son değişiklik arka planda henüz kaydedilemedi. Excel açıksa hücre düzenleme modundan çıkın.{detail}', 'error', 7000);")
            except Exception:
                pass

    @staticmethod
    def _silence_excel_alerts(excel=None):
        """Excel modal uyarilarini bastirir (merkezi excel_com katmani)."""
        return excel_com.silence_alerts(excel)

    def _com_read_omc_rows(self, filepath, max_col=18):
        """Excel'de açık olan OMC kitabını COM ile okuyup (satırlar, sayfa_adı) döndürür.

        Dosya Excel'de (ör. SharePoint senkron kopyası) açıkken openpyxl
        `PermissionError` (Errno 13 / belge kullanımda) verir. Bu durumda açık
        kitabı COM üzerinden TEK bir toplu okumayla alıp ayni parse akışına veririz.
        Başarısızsa (None, None) döner.
        """
        try:
            _excel, wb = self._find_open_excel_workbook(filepath)
            if wb is None:
                return None, None
            self._silence_excel_alerts(_excel)
            ws = self._pick_omc_report_sheet_com(wb) or wb.ActiveSheet
            name = str(getattr(ws, 'Name', '') or '')
            used = ws.UsedRange
            last_row = int(used.Row) + int(used.Rows.Count) - 1
            last_col = min(int(used.Column) + int(used.Columns.Count) - 1, max_col)
            if last_row < 1 or last_col < 1:
                return [], name
            values = ws.Range(ws.Cells(1, 1), ws.Cells(last_row, last_col)).Value
            if values is None:
                return [], name
            # Tek satırlık aralıkta COM tek tuple dondurur → normalize et
            if not isinstance(values[0], (tuple, list)):
                values = (values,)
            return [tuple(r) for r in values], name
        except Exception as e:
            logger.error("COM read fallback failed", extra={"error": str(e)})
            return None, None

    def load_omc_report_data(self, filepath=None):
        """Read and parse the OMC Excel file, caching site histories, suggestions, and running generators."""
        target_path = filepath or self._omc_report_path
        if not target_path or not os.path.isfile(target_path):
            return {"success": False, "error": "OMC rapor dosyası bulunamadı."}

        # Stale Excel kilit dosyası (~$...) temizliği: dosya hiçbir Excel'de açık değilse
        # kilit dosyası Excel'in dosyayı salt-okunur açmasına yol açar.
        try:
            lock = os.path.join(os.path.dirname(target_path), '~$' + os.path.basename(target_path))
            if os.path.isfile(lock):
                _excel, _wb = self._find_open_excel_workbook(target_path)
                if _wb is None:
                    os.remove(lock)
                    logger.info("Stale Excel lock removed", extra={"lock_file": os.path.basename(lock)})
        except Exception:
            pass

        import openpyxl, datetime
        from collections import defaultdict, deque

        self._omc_loading = True

        def _fmt_val(v, is_time=False, is_date=False):
            if v is None:
                return ""
            if isinstance(v, (datetime.datetime, datetime.date)):
                if is_time and isinstance(v, datetime.datetime):
                    return v.strftime("%H:%M")
                return v.strftime("%d.%m.%Y")
            if isinstance(v, datetime.time):
                return v.strftime("%H:%M")
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                # Seri sayı: Excel saat biçimini 'HH\:MM' gibi kaçışlı yazınca
                # openpyxl ham sayı döndürür (saat = günün kesri, tarih = gün).
                if is_time:
                    total = int(round((float(v) % 1.0) * 86400)) % 86400
                    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}"
                if is_date:
                    try:
                        d = (_dtlib.date(1899, 12, 30)
                             + _dtlib.timedelta(days=int(round(float(v)))))
                        return d.strftime("%d.%m.%Y")
                    except Exception:
                        return str(v).strip()
            return str(v).strip()

        wb = None
        try:
            try:
                wb = openpyxl.load_workbook(target_path, read_only=True, data_only=True)
                self._load_omc_catalog_aliases(wb)
                ws, report_sheet_name = self._pick_omc_report_sheet(wb)
                row_source = ws.iter_rows(max_col=18, values_only=True)
            except Exception:
                # Dosya Excel'de (ör. SharePoint senkron kopyası) açıkken openpyxl
                # erişemez (Errno 13 = belge kullanımda). Açık kitabı COM ile oku;
                # COM de bulamazsa asıl hatayı yükselt.
                com_rows, com_sheet = self._com_read_omc_rows(target_path, 18)
                if com_rows is None:
                    raise
                report_sheet_name = com_sheet or '(açık Excel)'
                row_source = iter(com_rows)

            history_by_site = defaultdict(lambda: deque(maxlen=50))
            history_by_code = defaultdict(lambda: deque(maxlen=50))
            personnel_set = set()
            action_set = set()
            guard_set = set()
            running_generators = []
            total_records = 0
            max_data_row = 1
            all_records = []

            headers = None
            col_map = {}
            r_idx = 0

            for row_vals in row_source:
                r_idx += 1
                if r_idx == 1:
                    headers = [str(c or '').strip() for c in row_vals]
                    col_map = self._map_omc_headers(headers)
                    continue

                if not any(row_vals):
                    continue

                row_len = len(row_vals)
                def _get(col_key, is_time=False, is_date=False):
                    if col_key in col_map:
                        idx = col_map[col_key]
                        if idx < row_len:
                            return _fmt_val(row_vals[idx], is_time=is_time, is_date=is_date)
                    return ""

                rec = {
                    "row_index": r_idx,
                    "il": _get('il'),
                    "site_name": _get('site_name'),
                    "omc_nobetci": _get('omc_nobetci'),
                    "alarm_tipi": _get('alarm_tipi') or "KAPI AÇIK",
                    "alarm_tarih": _get('alarm_tarih', is_date=True),
                    "alarm_saat": _get('alarm_saat', is_time=True),
                    "bildirim_tarih": _get('bildirim_tarih', is_date=True),
                    "bildirim_saat": _get('bildirim_saat', is_time=True),
                    "mudahale_tarih": _get('mudahale_tarih', is_date=True),
                    "mudahale_saat": _get('mudahale_saat', is_time=True),
                    "personel": _get('personel'),
                    "aciklama": _get('aciklama'),
                    "env": _get('env'),
                    "j_seri": _get('j_seri'),
                    "j_start_tarih": _get('j_start_tarih', is_date=True),
                    "j_start_saat": _get('j_start_saat', is_time=True),
                    "j_stop_tarih": _get('j_stop_tarih', is_date=True),
                    "j_stop_saat": _get('j_stop_saat', is_time=True),
                }

                if not rec["site_name"]:
                    continue

                max_data_row = r_idx

                # Running generator detection:
                has_start = bool(rec["j_start_tarih"] or rec["j_start_saat"])
                has_stop = bool(rec["j_stop_tarih"] or rec["j_stop_saat"])
                is_running = has_start and not has_stop
                rec["is_running"] = is_running

                if is_running:
                    duration_str = ""
                    try:
                        st_date = rec["j_start_tarih"] or datetime.date.today().strftime("%d.%m.%Y")
                        st_time = rec["j_start_saat"] or "00:00"
                        parsed_dt = datetime.datetime.strptime(f"{st_date} {st_time}", "%d.%m.%Y %H:%M")
                        delta = datetime.datetime.now() - parsed_dt
                        if delta.total_seconds() > 0:
                            hrs = int(delta.total_seconds() // 3600)
                            mins = int((delta.total_seconds() % 3600) // 60)
                            if hrs > 0:
                                duration_str = f"{hrs} sa {mins} dk"
                            else:
                                duration_str = f"{mins} dk"
                    except Exception:
                        duration_str = ""
                    rec["duration"] = duration_str
                    running_generators.append(rec)

                saha_norm = normalize_tr(rec["site_name"])
                if saha_norm:
                    history_by_site[saha_norm].append(rec)
                    for c in self._expand_identity_keys(rec["site_name"]):
                        history_by_code[c].append(rec)

                if rec["personel"]: personnel_set.add(rec["personel"])
                if rec["aciklama"]: action_set.add(rec["aciklama"])
                if rec["omc_nobetci"]: guard_set.add(rec["omc_nobetci"])
                all_records.append(rec)
                total_records += 1

            if wb is not None:
                wb.close()

            # Reverse to place newest records on top
            final_history_by_site = {}
            for k, dq in history_by_site.items():
                final_history_by_site[k] = list(reversed(dq))

            final_history_by_code = {}
            for k, dq in history_by_code.items():
                final_history_by_code[k] = list(reversed(dq))

            running_generators.reverse()
            all_records.reverse()

            personnel_list = sorted(list(personnel_set))
            action_list = sorted(list(action_set))
            guard_list = sorted(list(guard_set))

            self._omc_cache = {
                "history_by_site": final_history_by_site,
                "history_by_code": final_history_by_code,
                "alias_by_id": self._omc_cache.get("alias_by_id", {}),
                "site_name_norm_set": self._omc_cache.get("site_name_norm_set", set()),
                "personnel_list": personnel_list,
                "action_list": action_list,
                "guard_list": guard_list,
                "running_generators": running_generators,
                "all_records": all_records,
                "total_records": total_records,
                "next_row": max_data_row + 1,
                "report_sheet": report_sheet_name
            }

            return {
                "success": True,
                "total_records": total_records,
                "running_generators_count": len(running_generators),
                "personnel_count": len(personnel_list),
                "action_count": len(action_list),
                "guard_count": len(guard_list),
                "all_records": all_records
            }
        except Exception as e:
            logger.error("Error reading OMC report", extra={"error": str(e)})
            return {"success": False, "error": str(e)}
        finally:
            if wb is not None:
                try:
                    wb.close()  # always release the file handle (prevents Excel "read-only" opens)
                except Exception:
                    pass
            self._omc_loading = False

    def _resolve_running_generator_row(self, target_row, site_name):
        """Durdurulacak TEK satırı start/stop mantığıyla seç:
        1) verilen satır gerçekten açık jeneratörse (start dolu, stop boş) o,
        2) değilse bu sitenin en yeni AÇIK satırı,
        3) hiç açık yoksa verilen satır (eski davranış).
        Aynı sahada 2./3. jeneratör varsa durdurma yalnızca TEK satırı kapatır."""
        def _is_open(rec):
            return _is_open_generator_row(rec.get("j_start_tarih"), rec.get("j_start_saat"),
                                          rec.get("j_stop_tarih"), rec.get("j_stop_saat"))
        all_records = self._omc_cache.get("all_records", [])
        rec_by_row = {}
        for rec in all_records:
            try:
                rec_by_row[int(rec.get("row_index"))] = rec
            except (TypeError, ValueError):
                pass
        rec = None
        if target_row:
            try:
                rec = rec_by_row.get(int(target_row))
            except (TypeError, ValueError):
                rec = None
            if rec is not None:
                if _is_open(rec):
                    return int(target_row)
                if not site_name:
                    site_name = rec.get("site_name")
        if site_name:
            for g in self._omc_cache.get("running_generators", []):
                if sites_are_same(site_name, g.get("site_name")) and _is_open(g):
                    return g.get("row_index")
            for r in all_records:
                if sites_are_same(site_name, r.get("site_name")) and _is_open(r):
                    return r.get("row_index")
        return target_row

    def _update_in_memory_generator_stop(self, target_row, site_name, stop_tarih, stop_saat):
        """Immediately update in-memory running generators and history cache with zero latency."""
        # Yalnızca TEK satır kapatılır: aynı sahada açık olan diğer jeneratörler
        # (2./3. jeneratör kayıtları) çalışmaya devam eder.
        target_row = self._resolve_running_generator_row(target_row, site_name)
        if not target_row:
            return
        updated_running = []
        for g in self._omc_cache.get("running_generators", []):
            if g.get("row_index") == target_row:
                g["j_stop_tarih"] = stop_tarih
                g["j_stop_saat"] = stop_saat
                g["is_running"] = False
            else:
                updated_running.append(g)
        self._omc_cache["running_generators"] = updated_running

        for _saha_key, recs in self._omc_cache.get("history_by_site", {}).items():
            for r in recs:
                if r.get("row_index") == target_row:
                    r["j_stop_tarih"] = stop_tarih
                    r["j_stop_saat"] = stop_saat
                    r["is_running"] = False

        for _code_key, recs in self._omc_cache.get("history_by_code", {}).items():
            for r in recs:
                if r.get("row_index") == target_row:
                    r["j_stop_tarih"] = stop_tarih
                    r["j_stop_saat"] = stop_saat
                    r["is_running"] = False

        for r in self._omc_cache.get("all_records", []):
            if r.get("row_index") == target_row:
                r["j_stop_tarih"] = stop_tarih
                r["j_stop_saat"] = stop_saat
                r["is_running"] = False

    def _update_in_memory_site_exit(self, target_row, site_name, cikis_tarih, cikis_saat):
        """Immediately update in-memory site history departure time with zero latency."""
        for saha_key, recs in self._omc_cache.get("history_by_site", {}).items():
            if not (target_row or (site_name and sites_are_same(site_name, saha_key))):
                continue
            for r in recs:
                if (target_row and r.get("row_index") == target_row) or (not target_row and not r.get("mudahale_saat")):
                    r["mudahale_tarih"] = cikis_tarih
                    r["mudahale_saat"] = cikis_saat
                    break

        for _code_key, recs in self._omc_cache.get("history_by_code", {}).items():
            for r in recs:
                if (target_row and r.get("row_index") == target_row) or (not target_row and site_name and sites_are_same(site_name, r.get("site_name")) and not r.get("mudahale_saat")):
                    r["mudahale_tarih"] = cikis_tarih
                    r["mudahale_saat"] = cikis_saat
                    break

        for r in self._omc_cache.get("all_records", []):
            if (target_row and r.get("row_index") == target_row) or (not target_row and site_name and sites_are_same(site_name, r.get("site_name")) and not r.get("mudahale_saat")):
                r["mudahale_tarih"] = cikis_tarih
                r["mudahale_saat"] = cikis_saat
                break

    def _add_in_memory_entry(self, entry_data, new_row_idx):
        """Immediately prepend new entry to in-memory site history and running generators with zero latency."""
        site_name = entry_data.get('site_name', '')
        s_norm = normalize_tr(str(site_name))
        rec = dict(entry_data)
        rec["row_index"] = new_row_idx

        has_start = bool(rec.get("j_start_tarih") or rec.get("j_start_saat"))
        has_stop = bool(rec.get("j_stop_tarih") or rec.get("j_stop_saat"))
        is_running = has_start and not has_stop
        rec["is_running"] = is_running

        if is_running:
            rec["duration"] = "0 dk"
            running_gens = self._omc_cache.setdefault("running_generators", [])
            running_gens.insert(0, rec)

        if s_norm:
            site_list = self._omc_cache.setdefault("history_by_site", {}).setdefault(s_norm, [])
            site_list.insert(0, rec)
            for c in self._expand_identity_keys(site_name):
                code_list = self._omc_cache.setdefault("history_by_code", {}).setdefault(c, [])
                code_list.insert(0, rec)

        self._omc_cache.setdefault("all_records", []).insert(0, rec)

        if rec.get("personel") and rec["personel"] not in self._omc_cache.get("personnel_list", []):
            self._omc_cache.setdefault("personnel_list", []).append(rec["personel"])
        if rec.get("aciklama") and rec["aciklama"] not in self._omc_cache.get("action_list", []):
            self._omc_cache.setdefault("action_list", []).append(rec["aciklama"])
        if rec.get("omc_nobetci") and rec["omc_nobetci"] not in self._omc_cache.get("guard_list", []):
            self._omc_cache.setdefault("guard_list", []).append(rec["omc_nobetci"])

        self._omc_cache["total_records"] = self._omc_cache.get("total_records", 0) + 1

    def stop_generator(self, site_name=None, row_index=None, stop_tarih=None, stop_saat=None):
        """
        Stops a running generator by filling its J STOP TARİHİ and J STOP SAATİ cells in the OMC report Excel.
        Executes sub-millisecond via in-memory instant update and non-blocking background write worker.
        """
        if not self._omc_report_path or not os.path.isfile(self._omc_report_path):
            return {"success": False, "error": "OMC Rapor Excel dosyası seçilmedi veya bulunamadı."}

        import datetime
        now = datetime.datetime.now()
        if not stop_tarih:
            stop_tarih = f"{now.day}.{now.month}.{now.year}"
        if not stop_saat:
            stop_saat = now.strftime("%H:%M")

        target_row = None
        if row_index:
            try:
                target_row = int(row_index)
            except Exception:
                target_row = None

        # Start/stop mantığıyla TEK doğru satır (kapalı/junk satır değil, açık jeneratör)
        target_row = self._resolve_running_generator_row(target_row, site_name)

        # 1. Immediate in-memory cache update (instant UI response)
        self._update_in_memory_generator_stop(target_row, site_name, stop_tarih, stop_saat)

        # 2. Queue background disk write
        self._omc_write_queue.put(('stop_generator', {
            'site_name': site_name,
            'row_index': target_row,
            'stop_tarih': stop_tarih,
            'stop_saat': stop_saat
        }))

        return {
            "success": True,
            "message": f"Jeneratör durduruldu! Stop zamanı ({stop_tarih} {stop_saat}) Excel'e işleniyor.",
            "running_generators": self._omc_cache.get("running_generators", []),
            "info": self.get_omc_report_info()
        }

    def close_site_entry(self, site_name=None, row_index=None, cikis_tarih=None, cikis_saat=None):
        """
        Record technician departure / close entry (çıkış gir / kayıt kapat)
        into MÜDAHALE TARİHİ and MÜDAHALE SAATİ cells in the OMC report Excel.
        Executes sub-millisecond via in-memory instant update and non-blocking background write worker.
        """
        if not self._omc_report_path or not os.path.isfile(self._omc_report_path):
            return {"success": False, "error": "OMC Rapor Excel dosyası seçilmedi veya bulunamadı."}

        import datetime
        now = datetime.datetime.now()
        if not cikis_tarih:
            cikis_tarih = f"{now.day}.{now.month}.{now.year}"
        if not cikis_saat:
            cikis_saat = now.strftime("%H:%M")

        target_row = None
        if row_index:
            try:
                target_row = int(row_index)
            except Exception:
                target_row = None

        if not target_row and site_name:
            site_hist = self.get_site_omc_history(site_name).get("records") or []
            for r in site_hist:
                if not r.get("mudahale_saat"):
                    target_row = r.get("row_index")
                    break
            if not target_row and site_hist:
                target_row = site_hist[0].get("row_index")

        # 1. Immediate in-memory cache update
        self._update_in_memory_site_exit(target_row, site_name, cikis_tarih, cikis_saat)

        # 2. Queue background disk write
        self._omc_write_queue.put(('close_site_entry', {
            'site_name': site_name,
            'row_index': target_row,
            'cikis_tarih': cikis_tarih,
            'cikis_saat': cikis_saat
        }))

        updated_history = self.get_site_omc_history(site_name or '')
        return {
            "success": True,
            "message": f"Sahadan çıkış zamanı ({cikis_tarih} {cikis_saat}) Excel'e işleniyor!",
            "site_history": updated_history.get("records", []),
            "info": self.get_omc_report_info()
        }

    def reload_omc_report(self):
        """Force an instant re-read of the OMC Excel file to refresh running generators and stats."""
        if not self._omc_report_path or not os.path.isfile(self._omc_report_path):
            return {"success": False, "error": "OMC Rapor Excel dosyası seçilmedi veya bulunamadı."}
        res = self.load_omc_report_data(self._omc_report_path)
        if res.get("success"):
            return {
                "success": True,
                "running_generators": self._omc_cache.get("running_generators", []),
                "info": self.get_omc_report_info()
            }
        return res

    def get_site_omc_history(self, site_name):
        """Retrieve OMC history by exact name, then by site-code identity (EN03_… vs B03_…)."""
        if not site_name:
            return {"success": True, "records": []}

        if getattr(self, '_omc_loading', False) and not self._omc_cache.get("history_by_site"):
            return {"success": True, "loading": True, "records": []}

        s_norm = normalize_tr(str(site_name))
        hist_map = self._omc_cache.get("history_by_site", {})
        code_map = self._omc_cache.get("history_by_code", {})

        matches = []
        seen_rows = set()

        if s_norm in hist_map:
            for r in hist_map[s_norm]:
                if r["row_index"] not in seen_rows:
                    seen_rows.add(r["row_index"])
                    matches.append(r)

        for c in self._expand_identity_keys(site_name):
            if c in code_map:
                for r in code_map[c]:
                    if r["row_index"] not in seen_rows:
                        seen_rows.add(r["row_index"])
                        matches.append(r)

        if not matches:
            for k, recs in hist_map.items():
                if sites_are_same(site_name, k):
                    for r in recs:
                        if r["row_index"] not in seen_rows:
                            seen_rows.add(r["row_index"])
                            matches.append(r)

        matches.sort(key=lambda r: r.get("row_index", 0), reverse=True)
        return {"success": True, "records": matches}

    def add_omc_report_entry(self, entry_data):
        """
        Append a new row to the OMC report Excel file.
        Executes sub-millisecond via in-memory instant update and non-blocking background write worker.
        """
        if not self._omc_report_path or not os.path.isfile(self._omc_report_path):
            return {"success": False, "error": "OMC Rapor Excel dosyası seçilmedi veya bulunamadı."}

        entry_data = dict(entry_data or {})
        if not entry_data.get('omc_nobetci') and getattr(self, '_omc_nobetci', None):
            entry_data['omc_nobetci'] = self._omc_nobetci
        elif entry_data.get('omc_nobetci'):
            self._omc_nobetci = entry_data['omc_nobetci']
            self._save_omc_config()

        original_name = entry_data.get('site_name', '')
        if original_name:
            # Saha RAPORDAKİ yazıma çevrilir (saha listesi Excel'i farklı yazar:
            # EN07_85584_K9606_… → B07_K9606_…_SVAAC)
            entry_data['site_name'] = self._resolve_report_site_name(original_name)

        # İL bazen boş geliyordu ("şehirleri bazen yazmıyor") → geçmiş kayıtlardan tamamla
        il_val = str(entry_data.get('il') or '').strip()
        if not il_val or il_val == '-':
            lookup_name = original_name or entry_data.get('site_name', '')
            for rec in self.get_site_omc_history(lookup_name).get('records', []):
                cand = str(rec.get('il') or '').strip()
                if cand and cand != '-':
                    il_val = cand
                    break
            if not il_val or il_val == '-':
                s_norm = normalize_tr(str(lookup_name))
                for rec in self._omc_cache.get('all_records', []):
                    if sites_are_same(lookup_name, rec.get('site_name')) or (
                            s_norm and normalize_tr(str(rec.get('site_name') or '')) == s_norm):
                        cand = str(rec.get('il') or '').strip()
                        if cand and cand != '-':
                            il_val = cand
                            break
            if il_val and il_val != '-':
                entry_data['il'] = il_val

        new_row_idx = self._omc_cache.get("next_row") or (self._omc_cache.get("total_records", 0) + 2)

        # 1. Immediate in-memory cache update
        self._add_in_memory_entry(entry_data, new_row_idx)
        self._omc_cache["next_row"] = int(new_row_idx) + 1

        # 2. Queue background disk write
        self._omc_write_queue.put(('add_entry', {
            'entry_data': entry_data,
            'new_row_idx': new_row_idx
        }))

        updated_history = self.get_site_omc_history(original_name or entry_data.get('site_name', ''))

        written_name = entry_data.get('site_name', '')
        name_changed = bool(original_name) and normalize_tr(original_name) != normalize_tr(written_name)
        return {
            "success": True,
            "message": "Kayıt başarıyla eklendi!",
            # Rapora gerçekten yazılan ad (saha listesi yazımından farklı olabilir)
            "site_name": written_name,
            "site_name_original": original_name,
            "site_name_changed": name_changed,
            "site_name_unmatched": bool(written_name) and looks_like_station_list_name(written_name),
            "site_history": updated_history.get("records", []),
            "info": self.get_omc_report_info()
        }
