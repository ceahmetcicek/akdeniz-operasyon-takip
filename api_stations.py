# -*- coding: utf-8 -*-
"""Saha listesi, kesinti çekme ve eşleştirme (analyze)."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import as_completed
from plyer import notification as plyer_notification
import glob
import json
import os
import re
import time
import site_matcher
import station_kmz
import webview
import outage_areas
import outage_sources
from outage_sources import AEDAS_DISTRICTS, OEDAS_AFYON_DISTRICTS, fetch_aedas_district, parse_medas_datetime, parse_oedas_datetime
from site_ident import clean_location_word, normalize_tr
from station_tools import _ColumnsOnly
from app_paths import APP_DIR
import logging_config
logger = logging_config.get_logger(__name__)
from lazy import pd


# ===== Excel okuma yardımcıları (başlık satırı + sayfa tespiti) ==============
# Gerçek dosyalarda başlık satırı çoğu zaman 1. satır değildir (üstte rapor
# başlığı/imza, veri 2. sayfada). Eskiden böyle dosyalar HATA VERMEDEN 0 saha
# döndürüyordu; arayüz de sessiz kaldığı için "Excel'i okumuyor" görünüyordu.
_HEADER_WORDS = {
    'SAHA', 'IL', 'ILCE', 'MAHALLE', 'MAH', 'KOY', 'SEHIR', 'ADRES', 'KOD',
    'ENLEM', 'BOYLAM', 'LAT', 'LON', 'LATITUDE', 'LONGITUDE', 'X', 'Y',
    'CITY', 'DISTRICT', 'NAME', 'AD', 'ISIM', 'ID', 'SITE',
}
_HEADER_SCAN_LIMIT = 25
_DISTRICT_IL_MAP = None
# Ayrıştırma mantığı değişince önbellekteki eski (hatalı) sonuç kullanılmasın.
STATION_PARSE_VERSION = 2


def _header_score(values):
    """Bir satırın "başlık satırı" olma puanı (kaç hücre bilinen bir kolon adı)."""
    score = 0
    for v in values:
        n = normalize_tr('' if v is None else str(v))
        if not n:
            continue
        words = {w for w in re.split(r'[^A-Z0-9]+', n) if w}
        if (words & _HEADER_WORDS) or 'SAHA' in n:
            score += 1
    return score


def _find_header_row(raw, limit=_HEADER_SCAN_LIMIT):
    """İlk satırlarda en çok kolon adına benzeyen satırı bulur (yoksa 0)."""
    best_row, best_score = 0, -1
    for i in range(min(limit, len(raw))):
        score = _header_score(raw.iloc[i].tolist())
        if score > best_score:
            best_row, best_score = i, score
    return best_row if best_score >= 3 else 0


def _frame_from_raw(raw):
    """`header=None` okunmuş sayfayı gerçek başlığından itibaren DataFrame'e çevirir."""
    if raw is None or raw.empty:
        return None
    header_row = _find_header_row(raw)
    body = raw.iloc[header_row + 1:].reset_index(drop=True)
    names, generated, seen = [], [], {}
    for idx, value in enumerate(raw.iloc[header_row].tolist()):
        try:
            empty = value is None or bool(pd.isna(value)) or not str(value).strip()
        except (TypeError, ValueError):
            empty = not str(value).strip()
        base = 'Kolon %d' % (idx + 1) if empty else str(value).strip()
        generated.append(empty)
        count = seen.get(base.lower(), 0) + 1
        seen[base.lower()] = count
        names.append(base if count == 1 else '%s (%d)' % (base, count))
    body.columns = names
    body = body.dropna(how='all')
    empties = [n for n, gen in zip(names, generated) if gen and body[n].isna().all()]
    if empties:
        body = body.drop(columns=empties)
    return body


def _excel_read_error(filepath, err):
    """Teknik okuma hatasını kullanıcının anlayacağı Türkçe mesaja çevirir."""
    name = os.path.basename(str(filepath))
    msg = str(err)
    low = msg.lower()
    if 'xlrd' in low:
        return ('"%s" eski .xls biçiminde. Excel\'de "Farklı Kaydet → Excel Çalışma Kitabı (.xlsx)" '
                'ile kaydedip tekrar deneyin.' % name)
    if isinstance(err, PermissionError) or 'permission' in low or 'kullanımda' in low:
        return ('"%s" açılamadı: dosya başka bir programda (Excel / OneDrive) açık ya da kilitli. '
                'Kapatıp tekrar deneyin.' % name)
    if 'format cannot be determined' in low or 'badzipfile' in low or 'zip' in low or 'not a zip' in low:
        return ('"%s" Excel dosyası olarak okunamadı: dosya bozuk olabilir, şifreli olabilir ya da '
                'uzantısı yanlış olabilir. Excel\'de açıp .xlsx olarak kaydedin.' % name)
    return '"%s" okunamadı: %s' % (name, msg)


def _district_il_map():
    """İlçe adı → il eşlemesi (AEDAŞ 3 il + Afyon). 'MERKEZ' gibi belirsizler atlanır.

    Yalnız **il sütunu olmayan/boş** dosyalarda kullanılır: saha listesinde il
    yazmıyorsa ilçe adından il tamamlanır; aksi hâlde hiçbir saha kesintiyle
    eşleşemiyordu (satırlar sessizce eleniyordu).
    """
    global _DISTRICT_IL_MAP
    if _DISTRICT_IL_MAP is not None:
        return _DISTRICT_IL_MAP
    mapping = {}
    for il, districts in AEDAS_DISTRICTS.items():
        for district in districts:
            key = clean_location_word(district)
            if key and key != 'MERKEZ':
                mapping.setdefault(key, il)
    for _district_id, district_name in OEDAS_AFYON_DISTRICTS:
        key = clean_location_word(district_name)
        if key and key != 'MERKEZ':
            mapping.setdefault(key, 'AFYONKARAHİSAR')
    _DISTRICT_IL_MAP = mapping
    return mapping


class StationsMixin:
    def _load_location_cache(self):
        """Load persistent AEDAŞ transformer→location cache from disk (avoids hundreds of refetches per run)."""
        try:
            p = os.path.join(APP_DIR, 'aedas_location_cache.json')
            if os.path.isfile(p):
                with open(p, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def _save_location_cache(self):
        """Atomically persist the AEDAŞ location cache."""
        if not self._location_cache:
            return
        try:
            p = os.path.join(APP_DIR, 'aedas_location_cache.json')
            tmp = p + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self._location_cache, f, ensure_ascii=False)
            os.replace(tmp, p)
        except Exception:
            pass

    def find_excel_files(self):
        files = []
        for ext in ('*.xlsx', '*.xls', '*.kmz', '*.kml'):
            for f in glob.glob(os.path.join(APP_DIR, ext)):
                basename = os.path.basename(f)
                if basename.startswith('~$'):
                    continue
                files.append({
                    "name": basename,
                    "path": f,
                    "size": round(os.path.getsize(f) / 1024, 1),
                    "kind": "kmz" if station_kmz.is_kmz_path(f) else "excel"
                })
        return files

    def browse_excel(self):
        """Open native file dialog to select an Excel file."""
        try:
            file_types = ('Saha Listesi (*.xlsx;*.xls;*.kmz;*.kml)',
                          'Excel (*.xlsx;*.xls)',
                          'Google Earth (*.kmz;*.kml)',
                          'Tüm dosyalar (*.*)')
            dialog_type = getattr(getattr(webview, 'FileDialog', None), 'OPEN', getattr(webview, 'OPEN_DIALOG', 10))
            result = self._window.create_file_dialog(
                dialog_type,
                allow_multiple=False,
                file_types=file_types
            )
            if result and len(result) > 0:
                filepath = result[0]
                return {"success": True, "filepath": filepath, "filename": os.path.basename(filepath)}
            return {"success": False, "error": "Dosya seçilmedi."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save_dropped_file(self, filename, base64_data):
        """Save a file dropped via drag-and-drop to APP_DIR."""
        import base64
        try:
            filepath = os.path.join(APP_DIR, filename)
            data = base64.b64decode(base64_data)
            with open(filepath, 'wb') as f:
                f.write(data)
            return {"success": True, "filepath": filepath, "filename": filename}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _send_outage_notification(self, items, mains=False):
        """Yeni kesintiler için Windows bildirimi (ilçeye göre gruplu). Kaç saha bildirildi döner.

        `mains=True`: yalnız aktif Mains alarmı olan sahalar (bkz. `send_live_mains_notification`).
        Her saha + kesinti (outage_no; planlıda tarih+saat) yalnız BİR kez bildirilir.
        """
        if not items:
            return 0

        new_items = []
        for item in items:
            saha = str(item.get('saha') or item.get('name') or '')
            if not saha:
                continue
            ref = item.get('outage_no') or '%s %s' % (item.get('tarih', ''), item.get('baslangic', ''))
            key = '%s|%s|%s' % ('mains' if mains else 'all', saha, str(ref).strip() or 'x')
            if key not in self._notified_outage_keys:
                self._notified_outage_keys.add(key)
                new_items.append(item)

        if not new_items:
            return 0

        by_ilce = {}
        for item in new_items:
            by_ilce.setdefault(item.get('ilce') or 'Bilinmeyen', []).append(item)

        lines = []
        for ilce, group in by_ilce.items():
            seen = {}
            for it in group:
                seen.setdefault(it.get('saha') or it.get('name'), it)
            lines.append(f"📍 {ilce}:")
            for saha, it in list(seen.items())[:5]:
                if it.get('tur') == 'planli':
                    lines.append(f"  • {saha} — 📅 planlı {it.get('baslangic', '')}".rstrip())
                else:
                    lines.append(f"  • {saha} — 🚨 arıza")
            if len(seen) > 5:
                lines.append(f"  ... +{len(seen) - 5} saha")

        total_sahas = len(set(it.get('saha') or it.get('name') for it in new_items))
        body = "\n".join(lines)
        if len(body) > 250:            # Windows bildirim sınırı
            body = body[:247] + "..."

        if mains:
            title = f"⚡ Mains + Kesinti: {total_sahas} saha ({len(by_ilce)} ilçe)"
        else:
            title = f"\U0001f6a8 {total_sahas} Sahada Aktif Arıza! ({len(by_ilce)} ilçe)"
        try:
            plyer_notification.notify(title=title, message=body,
                                      app_name="Kesinti Takip", timeout=15)
        except Exception as e:
            logger.error("Notification error", extra={"error": str(e)})
        return total_sahas

    def fetch_all_aedas_outages(self):
        all_outages = []
        tasks = []

        # Her ilçe bağımsız, oturumsuz (stateless) bir POST'tur → eş zamanlılık doğrudan
        # duvar süresini düşürür. 43 ilçe 8 işçiyle ~6 dalga sürüyordu; 20 işçiyle ~2-3 dalga.
        total_districts = sum(len(d) for d in AEDAS_DISTRICTS.values())
        workers = min(20, max(4, total_districts))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for city, districts in AEDAS_DISTRICTS.items():
                for district in districts:
                    tasks.append(
                        executor.submit(fetch_aedas_district, city, district)
                    )

            for future in as_completed(tasks):
                result = future.result()
                if result:
                    all_outages.extend(result)

        return all_outages

    @staticmethod
    def _station_parse_key(filepath):
        """Önbellek anahtarı: mutlak yol + boyut + mtime (dosya değişirse tazelenir)."""
        try:
            st = os.stat(filepath)
        except OSError:
            return None
        # Sürüm numarası: ayrıştırma mantığı düzelince eski (hatalı) önbellek geçersizleşir.
        return (os.path.abspath(filepath), st.st_size, st.st_mtime_ns, STATION_PARSE_VERSION)

    def _parse_station_excel(self, filepath):
        """Saha listesini (Excel veya KMZ/KML) ayrıştırıp yapılı veri döndürür.

        Kaynak dosya biçimi uzantıdan seçilir: `.xlsx/.xls` → `_read_station_dataframe`
        (başlık satırı ve sayfa otomatik bulunur), `.kmz/.kml` → `station_kmz`.
        İkisi de aynı kolonlara indirgendiği için sütun tespiti, il süzgeci ve saha
        listesi üretimi burada tek yerde kalır.

        Sonuç, dosya kimliğine (yol + boyut + mtime) göre önbelleğe alınır: uygulama
        3 dakikada bir yenilediği için Excel'i tekrar okumak yerine yalnızca ağ
        verisi tazelenir (ölçüm: ayrıştırma ~0,45 s -> ~0). Önbellekte DataFrame
        yerine yalnızca kolon adları tutulur (`_ColumnsOnly`), `excel_data`
        çağıranlar tarafından kullanılmadığı için saklanmaz.
        """
        if not filepath or not os.path.exists(filepath):
            return None, "Dosya bulunamadı."

        cache_key = self._station_parse_key(filepath)
        cached = self._station_parse
        if cache_key is not None and cached is not None and cached[0] == cache_key:
            return cached[1], None

        try:
            df, read_warning, read_err = self._read_station_dataframe(filepath)
            if read_err:
                return None, read_err
            warnings = [read_warning] if read_warning else []
            excel_data = df.to_dict('records')

            self._active_filepath = filepath
            self._last_station_excel = filepath
            self._save_omc_config()

            cols_list = list(df.columns)

            # 1. Detect Saha Name column
            col_saha = None
            for c in cols_list:
                cl = str(c).lower().replace('i̇','i').replace('ı','i').strip()
                if cl in ['saha ismi', 'saha adi', 'saha adı', 'saha name', 'saha_ismi', 'saha_adi', 'saha ad']:
                    col_saha = c
                    break
            if not col_saha:
                for c in cols_list:
                    cl = str(c).lower().replace('i̇','i').replace('ı','i').strip()
                    if 'saha' in cl and not any(k in cl for k in ['koordinat', 'kod', 'no', 'id', 'enlem', 'boylam', 'tip', 'tur', 'tür', 'lokasyon']):
                        col_saha = c
                        break
            if not col_saha:
                col_saha = next((c for c in cols_list if 'saha' in str(c).lower()), 'Saha İsmi')
            if col_saha not in df.columns:
                # Saha sütunu hiç yok: boş isimli satırlar üretmek yerine ne bulunduğunu yaz.
                preview = ', '.join(str(c) for c in cols_list[:8]) or '—'
                return None, ('"%s" okundu ama saha adı sütunu bulunamadı (bulunan kolonlar: %s). '
                              'Sütunlardan biri "saha" içermeli (ör. "Saha İsmi") ya da KMZ kullanın.'
                              % (os.path.basename(filepath), preview))

            # 2. Detect İl column
            col_il = None
            for c in cols_list:
                cl = str(c).lower().replace('i̇','i').replace('ı','i').strip()
                if cl in ['il', 'sehir', 'şehir', 'il adı', 'il adi']:
                    col_il = c
                    break
            if not col_il:
                for c in cols_list:
                    cl = str(c).lower().replace('i̇','i').replace('ı','i').strip()
                    if 'il' in cl and not any(k in cl for k in ['ilçe', 'ilce', 'bilgi']):
                        col_il = c
                        break
            col_il = col_il or 'İl'

            # 3. Detect İlçe column
            col_ilce = next((c for c in cols_list if 'ilç' in str(c).lower() or 'ilc' in str(c).lower()), 'İlçe')

            # 4. Detect Mahalle column
            col_mah = next((c for c in cols_list if 'mah' in str(c).lower()), 'Mahalle')

            self._col_saha_name = col_saha

            base_cols = {col_saha, col_il, col_ilce, col_mah}
            extra_col_names = [str(c) for c in df.columns if c not in base_cols]

            # İl sütunu yoksa/boşsa ilçe adından il tamamla (il olmadan hiçbir saha
            # kesintiyle eşleşemiyordu — satırlar sessizce eleniyordu).
            il_filled = 0
            district_map = None
            for s in excel_data:
                if normalize_tr(str(s.get(col_il, ''))):
                    continue
                ilce_key = clean_location_word(str(s.get(col_ilce, '')))
                if not ilce_key:
                    continue
                if district_map is None:
                    district_map = _district_il_map()
                guess = district_map.get(ilce_key, '')
                if guess:
                    s[col_il] = guess
                    il_filled += 1
            if il_filled:
                warnings.append('%d sahanın ili ilçe adından tamamlandı.' % il_filled)

            target_stations = []
            unknown_il = 0
            target_tokens = ('ANTALYA', 'BURDUR', 'ISPARTA', 'KONYA', 'KARAMAN', 'AFYON')
            for s in excel_data:
                il_norm = normalize_tr(str(s.get(col_il, '')))
                if not il_norm:
                    # İli bilinmeyen satır ATILMAZ: sessiz kayıp en sık şikâyet nedeni.
                    unknown_il += 1
                    target_stations.append(s)
                elif any(c in il_norm for c in target_tokens):
                    target_stations.append(s)
            if unknown_il:
                warnings.append('%d sahanın ili belirlenemedi (il/ilçe bilgisi yok); listede tutuldu.'
                                % unknown_il)
            if not target_stations and excel_data:
                # Sessiz "0 saha" yerine tüm satırları listele (kullanıcı ne olduğunu görsün)
                target_stations = excel_data
                warnings.append('Hiçbir satırda hedef il (ANTALYA/BURDUR/ISPARTA/KONYA/KARAMAN/AFYON) '
                                'bulunamadı; %d satırın tamamı listelendi.' % len(excel_data))
            if not excel_data:
                return None, ('Dosya okundu ama saha satırı bulunamadı (%s). Başlık satırının hemen '
                              'altında veri satırları var mı?' % os.path.basename(filepath))

            station_list = []
            for s in target_stations:
                extra = {}
                for col in df.columns:
                    if col not in base_cols:
                        v = s.get(col, '')
                        extra[str(col)] = '' if v == '' else str(v)
                station_list.append({
                    "saha": str(s.get(col_saha, '')),
                    "il": str(s.get(col_il, '')),
                    "ilce": str(s.get(col_ilce, '')),
                    "mahalle": str(s.get(col_mah, '')),
                    "extra": extra
                })

            parsed = {
                "filepath": filepath,
                "filename": os.path.basename(filepath),
                "df": df,
                "excel_data": excel_data,
                "target_stations": target_stations,
                "station_list": station_list,
                "col_saha": col_saha,
                "col_il": col_il,
                "col_ilce": col_ilce,
                "col_mah": col_mah,
                "base_cols": base_cols,
                "extra_cols": extra_col_names,
                "source": "kmz" if station_kmz.is_kmz_path(filepath) else "excel",
                "warning": ' · '.join(warnings)
            }
            if cache_key is not None:
                light = dict(parsed)
                light["df"] = _ColumnsOnly(df.columns)
                light["excel_data"] = []
                self._station_parse = (cache_key, light)
            return parsed, None
        except Exception as e:
            return None, str(e)

    def _read_station_dataframe(self, filepath):
        """Saha listesi dosyasını okur → (DataFrame | None, uyarı, hata).

        Excel'de başlık satırı **1. satır olmak zorunda değil**: ilk satırlarda
        kolon adlarına en çok benzeyen satır başlık kabul edilir; veri hangi
        sayfadaysa o sayfa seçilir ("Kapak" sayfası olan dosyalar). Tamamen boş
        satır/sütunlar atılır. Hata mesajları Türkçe ve çözüm önerili döner.
        """
        if station_kmz.is_kmz_path(filepath):
            return station_kmz.build_dataframe(filepath)

        try:
            sheets = pd.read_excel(filepath, sheet_name=None, header=None)
        except ImportError as e:
            return None, '', _excel_read_error(filepath, e)
        except Exception as e:
            return None, '', _excel_read_error(filepath, e)
        if not isinstance(sheets, dict):
            sheets = {'Sayfa1': sheets}

        best = None
        for sheet_name, raw in sheets.items():
            frame = _frame_from_raw(raw)
            if frame is None or frame.empty:
                continue
            has_saha = any('SAHA' in normalize_tr(str(c)) for c in frame.columns)
            rank = (1 if has_saha else 0, len(frame))
            if best is None or rank > best[0]:
                best = (rank, sheet_name, frame)
        if best is None:
            return None, '', ('"%s" içinde okunabilir saha satırı bulunamadı: sayfalar boş ya da '
                              'veri satırı yok.' % os.path.basename(filepath))

        _rank, sheet_name, frame = best
        warning = ''
        first_sheet = next(iter(sheets.keys()), None)
        if len(sheets) > 1 and sheet_name != first_sheet:
            warning = 'Veri "%s" sayfasından okundu.' % sheet_name
        return frame.fillna(''), warning, None

    def load_stations_only(self, filename=None):
        """Saha listesini (Excel/KMZ) <0.3s içinde yükler, ağdan hiçbir şey çekmez."""
        filepath = None
        if filename:
            filepath = filename if os.path.isabs(filename) else os.path.join(APP_DIR, filename)
        elif self._active_filepath and os.path.exists(self._active_filepath):
            # Bu oturumda kullanıcı zaten bir dosya seçti (yenilemeler için)
            filepath = self._active_filepath

        if not filepath or not os.path.exists(filepath):
            return {"success": False, "error": "Saha listesi (Excel/KMZ) seçilmedi. Lütfen 📂 Dosya Seç ile dosyayı seçin."}

        parsed, err = self._parse_station_excel(filepath)
        if err:
            return {"success": False, "error": err}

        return {
            "success": True,
            "filename": parsed["filename"],
            "filepath": parsed["filepath"],
            "stations": parsed["station_list"],
            "totalStations": len(parsed["station_list"]),
            "extraCols": parsed["extra_cols"],
            "source": parsed.get("source", "excel"),
            "warning": parsed.get("warning", "")
        }

    def analyze(self, filename=None):
        """Fetches all outages from AEDAŞ, MEDAŞ, OEDAŞ and matches against Excel."""
        try:
            # 1. Excel Check
            if filename:
                if os.path.isabs(filename):
                    filepath = filename
                else:
                    filepath = os.path.join(APP_DIR, filename)
            elif self._active_filepath and os.path.exists(self._active_filepath):
                # Bu oturumda kullanıcı zaten bir dosya seçti (3 dk'lık yenileme için)
                filepath = self._active_filepath
            else:
                return {"success": False, "error": "Saha listesi (Excel/KMZ) seçilmedi. Lütfen 📂 Dosya Seç ile dosyayı seçin."}

            parsed, err = self._parse_station_excel(filepath)
            if err:
                return {"success": False, "error": err}

            df = parsed["df"]
            base_cols = parsed["base_cols"]
            col_saha = parsed["col_saha"]
            col_il = parsed["col_il"]
            col_ilce = parsed["col_ilce"]
            col_mah = parsed["col_mah"]
            target_stations = parsed["target_stations"]
            station_list = parsed["station_list"]
            extra_col_names = parsed.get("extra_cols", [])

            # Precompute normalized station fields ONCE.
            # (These were previously recomputed for EVERY outage × station pair,
            # which dominated runtime with thousands of outages/stations.)
            stations_pre = []
            for station in target_stations:
                s_ilce = str(station.get(col_ilce, ''))
                s_mah = str(station.get(col_mah, ''))
                c_ilce = clean_location_word(s_ilce)
                c_mah = clean_location_word(s_mah)
                if not c_ilce or not c_mah:
                    continue
                stations_pre.append({
                    'saha': str(station.get(col_saha, '')),
                    'station_il': normalize_tr(str(station.get(col_il, ''))),
                    'ilce': s_ilce,
                    'mahalle': s_mah,
                    'clean_ilce': c_ilce,
                    'clean_mah': c_mah,
                    'norm_ilce': normalize_tr(s_ilce),
                    'norm_mah': normalize_tr(s_mah),
                })

            # 3. Fetch Outages — yalnız LİSTEDE İLİ BULUNAN sağlayıcılar, paralel.
            # Sağlayıcı kapısı: eşleştirme döngüleri zaten ili filtreliyor (MEDAŞ yalnız
            # KONYA/KARAMAN, OEDAŞ yalnız AFYON ilçeleri), bu yüzden listede o ilden hiç
            # saha yoksa o sağlayıcıya istek atmak boşuna. Üç il de varsa davranış birebir
            # aynı; dar listede (ör. yalnız Konya) gereksiz ağ turu atlanır.
            afyon_district_names = {clean_location_word(d[1]) for d in OEDAS_AFYON_DISTRICTS}
            _ils = [normalize_tr(str(s.get(col_il, ''))) for s in target_stations]
            # İli belirlenemeyen saha varsa hiçbir sağlayıcı önceden elenemez.
            unknown_il = any(not il for il in _ils)
            has_aedas = unknown_il or any(c in il for il in _ils for c in ('ANTALYA', 'BURDUR', 'ISPARTA'))
            has_medas = unknown_il or any(c in il for il in _ils for c in ('KONYA', 'KARAMAN'))
            has_afyon = unknown_il or any('AFYON' in il for il in _ils)
            if not has_afyon:
                has_afyon = any(clean_location_word(s.get(col_ilce, '')) in afyon_district_names for s in target_stations)

            def _timed(label, fn, *a):
                _t0 = time.time()
                try:
                    return fn(*a)
                finally:
                    logger.info("kesinti çekildi", extra={"kaynak": label,
                                "duration_ms": int((time.time() - _t0) * 1000)})

            with ThreadPoolExecutor(max_workers=5) as fetch_pool:
                fut_map = fetch_pool.submit(_timed, 'AEDAŞ-harita', outage_sources.fetch_aedas_map_data, self._location_cache) if has_aedas else None
                fut_web = fetch_pool.submit(_timed, 'AEDAŞ-web', self.fetch_all_aedas_outages) if has_aedas else None
                fut_medas = fetch_pool.submit(_timed, 'MEDAŞ-planlı', outage_sources.fetch_medas_outages) if has_medas else None
                fut_medas_active = fetch_pool.submit(_timed, 'MEDAŞ-arıza', outage_sources.fetch_medas_active_outages) if has_medas else None
                fut_oedas = fetch_pool.submit(_timed, 'OEDAŞ', outage_sources.fetch_all_oedas_outages) if has_afyon else None

                aedas_planned_map, aedas_active = fut_map.result() if fut_map is not None else ([], [])
                aedas_web_outages = fut_web.result() if fut_web is not None else []
                medas_outages = fut_medas.result() if fut_medas is not None else []
                medas_active = fut_medas_active.result() if fut_medas_active is not None else []
                oedas_outages = fut_oedas.result() if fut_oedas is not None else []

            aedas_outages = aedas_web_outages + aedas_planned_map
            self._save_location_cache()

            # 4. Matching and Grouping
            grouped_matches = {}

            # Saha indeksi: her kesinti kaydı için 2.534 sahayı baştan taramak
            # yerine il/ilçe ön gruplarından aday listesi alınır. Koşullar
            # birebir aynı (bkz. site_matcher.py, test_match_equiv.py).
            station_index = site_matcher.StationMatchIndex(
                stations_pre, afyon_districts=afyon_district_names)

            # Match AEDAŞ
            for outage_item in aedas_outages:
                po = outage_item.get('plannedOutage', {})
                if not po:
                    continue

                message = po.get('message', '') or po.get('reason', '')
                city = po.get('city', '')
                county = po.get('county', '')
                start_dt = po.get('startDateTime', '')
                end_dt = po.get('endDateTime', '')
                reason = po.get('reason', '') or message or 'Planlı Kesinti'

                msg_norm = normalize_tr(message)
                city_norm = normalize_tr(city)
                clean_county = clean_location_word(county)
                district_raw = outage_item.get('zone', {}).get('district', '')
                clean_dist = clean_location_word(district_raw)

                # Şehir + ilçe ön gruplu adaylar (koşullar orijinaliyle aynı)
                for st in station_index.aedas_planned(city_norm, clean_county):
                    saha = st['saha']
                    mahalle = st['mahalle']
                    clean_mah = st['clean_mah']

                    # Mahalle: mesajda geçmeli ya da zone.district ile örtüşmeli
                    mahalle_matched = clean_mah and (
                        clean_mah in msg_norm or
                        (clean_dist and (clean_mah in clean_dist or clean_dist in clean_mah))
                    )

                    if mahalle_matched:
                        date_part = outage_sources.datetime_date(start_dt)
                        if not outage_sources.is_within_week(date_part):
                            continue
                        key = (saha, date_part, city, county)
                        mahalle_original = mahalle

                        if key not in grouped_matches:
                            grouped_matches[key] = {
                                "saha": saha,
                                "il": city,
                                "ilce": county,
                                "mahalleler": {mahalle_original},
                                "tarih": date_part,
                                "times": [(start_dt, end_dt)],
                                "nedenler": {reason},
                                "mesajlar": {message}
                            }
                        else:
                            grouped_matches[key]["mahalleler"].add(mahalle_original)
                            grouped_matches[key]["times"].append((start_dt, end_dt))
                            grouped_matches[key]["nedenler"].add(reason)
                            grouped_matches[key]["mesajlar"].add(message)

            # Match MEDAŞ
            for item in medas_outages:
                il_adi = normalize_tr(item.get('IlAdi', ''))
                if il_adi not in ['KONYA', 'KARAMAN']:
                    continue

                ilce_adi_raw = item.get('IlceAdi', '')
                ilce_adi_norm = normalize_tr(ilce_adi_raw)
                mahalle_adi_raw = item.get('MahalleKoyAdi', '')
                mahalle_adi_norm = normalize_tr(mahalle_adi_raw)

                start_dt_raw = item.get('PlanlananBaslangic', '')
                end_dt_raw = item.get('PlanlananBitis', '')

                start_dt, date_part = parse_medas_datetime(start_dt_raw)
                end_dt, _ = parse_medas_datetime(end_dt_raw)

                reason = item.get('IlanTipi', 'Planlı Kesinti')
                cadde = item.get('CaddeSokakAdi', '')
                acik_adres = item.get('AcikAdres', '')

                # Build message
                msg_parts = [f"{item.get('IlAdi', '')}, {ilce_adi_raw}, {mahalle_adi_raw}"]
                if cadde:
                    msg_parts.append(cadde)
                if acik_adres:
                    msg_parts.append(acik_adres)
                msg_parts.append(f"Neden: {reason}")
                message = " | ".join(msg_parts)

                clean_outage_ilce = clean_location_word(ilce_adi_raw)
                clean_outage_mah = clean_location_word(mahalle_adi_raw)
                msg_norm_pair = normalize_tr(message)

                # Şehir + ilçe ön gruplu adaylar (koşullar orijinaliyle aynı)
                for st in station_index.medas_planned(il_adi, clean_outage_ilce):
                    saha = st['saha']
                    mahalle = st['mahalle']
                    clean_mah = st['clean_mah']

                    mah_matched = clean_mah and (clean_mah == clean_outage_mah or clean_mah in clean_outage_mah or clean_outage_mah in clean_mah or clean_mah in msg_norm_pair)

                    if mah_matched:
                        if not outage_sources.is_within_week(date_part):
                            continue
                        key = (saha, date_part, item.get('IlAdi', ''), ilce_adi_raw)
                        mahalle_original = mahalle

                        if key not in grouped_matches:
                            grouped_matches[key] = {
                                "saha": saha,
                                "il": item.get('IlAdi', ''),
                                "ilce": ilce_adi_raw,
                                "mahalleler": {mahalle_original},
                                "tarih": date_part,
                                "times": [(start_dt, end_dt)],
                                "nedenler": {reason},
                                "mesajlar": {message}
                            }
                        else:
                            grouped_matches[key]["mahalleler"].add(mahalle_original)
                            grouped_matches[key]["times"].append((start_dt, end_dt))
                            grouped_matches[key]["nedenler"].add(reason)
                            grouped_matches[key]["mesajlar"].add(message)

            # Match OEDAŞ (Afyonkarahisar)
            for item in oedas_outages:
                district_name = item.get('district', '')
                dt_range = item.get('datetime_range', '')
                message = item.get('message', '')

                start_dt, end_dt, date_part = parse_oedas_datetime(dt_range)
                msg_norm = normalize_tr(message)
                clean_dist = clean_location_word(district_name)

                reason = "Planlı Bakım/Onarım Çalışması"
                city = "AFYONKARAHİSAR"

                # Afyon üyeliği + ilçe ön gruplu adaylar (koşullar orijinaliyle aynı)
                for st in station_index.oedas(clean_dist):
                    saha = st['saha']
                    mahalle = st['mahalle']
                    clean_mah = st['clean_mah']

                    mahalle_matched = clean_mah and (clean_mah in msg_norm)

                    if mahalle_matched:
                        if not outage_sources.is_within_week(date_part):
                            continue
                        key = (saha, date_part, city, district_name)
                        mahalle_original = mahalle

                        if key not in grouped_matches:
                            grouped_matches[key] = {
                                "saha": saha,
                                "il": city,
                                "ilce": district_name,
                                "mahalleler": {mahalle_original},
                                "tarih": date_part,
                                "times": [(start_dt, end_dt)],
                                "nedenler": {reason},
                                "mesajlar": {message}
                            }
                        else:
                            grouped_matches[key]["mahalleler"].add(mahalle_original)
                            grouped_matches[key]["times"].append((start_dt, end_dt))
                            grouped_matches[key]["nedenler"].add(reason)
                            grouped_matches[key]["mesajlar"].add(message)

            # 5. Format results list
            matched = []
            for key, val in grouped_matches.items():
                val["mahalle"] = ", ".join(sorted(list(val["mahalleler"])))
                del val["mahalleler"]

                # Group and format time slots
                unique_times = sorted(list(set(val["times"])))
                formatted_times = []
                for s_dt, e_dt in unique_times:
                    # HH:MM (hem `T` hem boşluklu kaynak biçimini destekler)
                    s_t = outage_sources.format_hhmm(s_dt)
                    e_t = outage_sources.format_hhmm(e_dt)
                    if s_t and e_t:
                        formatted_times.append(f"{s_t}-{e_t}")
                    elif s_t:
                        formatted_times.append(s_t)

                val["baslangic"] = ", ".join(formatted_times)
                val["bitis"] = ""
                val["neden"] = ", ".join(sorted(list(val["nedenler"])))
                val["mesaj"] = " | ".join(sorted(list(val["mesajlar"])))

                del val["times"]
                del val["nedenler"]
                del val["mesajlar"]

                matched.append(val)

            # 6. Extract unique dates
            dates = sorted(list(set(m['tarih'] for m in matched if m['tarih'])))

            # 7. Group dates stats
            date_stats = {}
            for d in dates:
                items = [m for m in matched if m['tarih'] == d]
                date_stats[d] = len(items)

            # Calculate unique planned outages to avoid inflated counts from street-level items
            unique_aedas = set()
            for item in aedas_outages:
                po = item.get('plannedOutage', {})
                if po:
                    key = (
                        normalize_tr(po.get('city', '')),
                        normalize_tr(po.get('county', '')),
                        po.get('startDateTime', ''),
                        po.get('endDateTime', ''),
                        normalize_tr(po.get('reason', ''))
                    )
                    unique_aedas.add(key)
            total_aedas_unique = len(unique_aedas)

            unique_medas = set()
            for item in medas_outages:
                il_adi = normalize_tr(item.get('IlAdi', ''))
                if il_adi not in ['KONYA', 'KARAMAN']:
                    continue
                key = (
                    il_adi,
                    normalize_tr(item.get('IlceAdi', '')),
                    item.get('PlanlananBaslangic', ''),
                    item.get('PlanlananBitis', ''),
                    normalize_tr(item.get('IlanTipi', ''))
                )
                unique_medas.add(key)
            total_medas_unique = len(unique_medas)

            unique_oedas = set()
            for item in oedas_outages:
                key = (
                    normalize_tr(item.get('district', '')),
                    item.get('datetime_range', '')
                )
                unique_oedas.add(key)
            total_oedas_unique = len(unique_oedas)

            total_outages = total_aedas_unique + total_medas_unique + total_oedas_unique

            # ===== ACTIVE OUTAGE MATCHING =====
            active_matched = []

            # Match MEDAŞ active
            for item in medas_active:
                il_adi = normalize_tr(item.get('IL_ADI', ''))
                if il_adi not in ['KONYA', 'KARAMAN']:
                    continue
                ilce_raw = item.get('ILCE_ADI', '')
                mahalle_raw = item.get('MAHALLE_ADI', '')
                ilce_norm = normalize_tr(ilce_raw)
                mahalle_norm = normalize_tr(mahalle_raw)
                start_raw = item.get('KESINTI_BASLAMA_TAR', '')
                outage_no = str(item.get('OUTAGE_NO', ''))

                # Şehir + normalize ilçe ön gruplu adaylar (koşullar orijinaliyle aynı)
                for st in station_index.medas_active(il_adi, ilce_norm, mahalle_norm):
                    active_matched.append({
                        "saha": st['saha'], "il": item.get('IL_ADI', ''),
                        "ilce": ilce_raw, "mahalle": st['mahalle'],
                        "baslangic": start_raw, "neden": "Plansız Arıza",
                        "kaynak": "MEDAŞ", "outage_no": outage_no
                    })

            # Match AEDAŞ active (from kesinti.akdenizedas.com.tr map)
            for item in aedas_active:
                outage_no = item.get('outage_no', '')
                ilceler_clean = [clean_location_word(i) for i in item.get('ilceler', [])]
                mahalleler_clean = [clean_location_word(m) for m in item.get('mahalleler', [])]
                start_raw = item.get('start_time', '')
                start_display = outage_sources.format_hhmm(start_raw)
                end_display = outage_sources.format_hhmm(item.get('est_repair_time', ''))
                if start_display and end_display and end_display != start_display:
                    start_display = f"{start_display}-{end_display}"

                # Şehir + ilçe listesi ön gruplu adaylar (koşullar orijinaliyle aynı)
                for st in station_index.aedas_active(ilceler_clean):
                    station_il = st['station_il']
                    clean_mah = st['clean_mah']

                    mahalle_matched = any(clean_mah == mc or clean_mah in mc or mc in clean_mah for mc in mahalleler_clean)

                    if mahalle_matched:
                        active_matched.append({
                            "saha": st['saha'],
                            "il": next((c for c in ['ANTALYA', 'BURDUR', 'ISPARTA'] if c in station_il), 'ANTALYA'),
                            "ilce": st['ilce'],
                            "mahalle": st['mahalle'],
                            "baslangic": start_display,
                            "neden": "Plansız Arıza",
                            "kaynak": "AEDAŞ (Harita)", "outage_no": outage_no
                        })

            # Deduplicate
            seen_active = set()
            unique_active = []
            for item in active_matched:
                key = (item['saha'], item['outage_no'])
                if key not in seen_active:
                    seen_active.add(key)
                    unique_active.append(item)
            active_matched = unique_active

            total_active = len(set(item.get('OUTAGE_NO') or '' for item in medas_active)) + len(aedas_active)

            # Harita "⚡ Bölgeler" görünümü için mahalle düzeyinde kesinti listesi.
            try:
                outage_area_list = outage_areas.build_outage_areas(
                    aedas_outages, medas_outages, oedas_outages, medas_active, aedas_active)
            except Exception as e:
                logger.warning("outage areas build failed", extra={"error": str(e)})
                outage_area_list = []

            # Build full station list for UI (all columns)
            station_list = []
            for s in target_stations:
                extra = {}
                for col in df.columns:
                    if col not in base_cols:
                        v = s.get(col, '')
                        extra[str(col)] = '' if v == '' else str(v)
                station_list.append({
                    "saha": str(s.get(col_saha, '')),
                    "il": str(s.get(col_il, '')),
                    "ilce": str(s.get(col_ilce, '')),
                    "mahalle": str(s.get(col_mah, '')),
                    "extra": extra
                })

            return {
                "success": True,
                "data": {
                    "dates": dates,
                    "dateStats": date_stats,
                    "totalOutages": total_outages,
                    "totalStations": len(target_stations),
                    "matched": matched,
                    "activeMatched": active_matched,
                    "outageAreas": outage_area_list,
                    "totalActiveOutages": total_active,
                    "stations": station_list,
                    "extraColNames": extra_col_names,
                    "source": parsed.get("source", "excel"),
                    "warning": parsed.get("warning", "")
                }
            }

        except Exception as e:
            import traceback
            traceback.print_exc()
            return {"success": False, "error": str(e)}
