import webview


from lazy import pd
import requests
import json
import sys
import os
import glob
import urllib3
import re
import threading
import queue
import asyncio
import tempfile
import shutil
import time
from datetime import datetime, timedelta
import datetime as _dtlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from plyer import notification as plyer_notification
import logging

urllib3.disable_warnings()

# Allow WebView2 to accept self-signed / internal SSL certificates
os.environ.setdefault('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', '--ignore-certificate-errors')

from collections import OrderedDict
import socket
import struct
import base64
import hashlib
import subprocess
import urllib.parse
import board_parser as boardp
import excel_com
import board_api
import site_matcher
import telegram_bot
import speech_to_text
import voice_notes
import logging_config

# Initialize structured logging
# Yalnız uygulama gerçekten çalışırken (python app.py / KesintiTakip.vbs) logs/app.log'a yazılır.
# Testler ve health_check `import app` yaptığında kayıtlar logs/test.log'a gider: sahte bot/veri
# satırları üretim günlüğüne karışmasın.
logging_config.setup_logging(
    level=logging.INFO,
    log_file=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs',
                          'app.log' if __name__ == '__main__' else 'test.log'),
    json_format=False,
)
logger = logging_config.get_logger(__name__)

# ---------------------------------------------------------------------------
# Yerel modüller. app.py eskiden tek dosyaydı; parçalar konu bazında ayrıldı.
# Aşağıdaki içe aktarmalar eski `app.<ad>` erişimini (testler, health_check) korur.
# Yamalama (patch) için ADIN TANIMLANDIĞI modülü hedefleyin (ör. live_sources.cdp_evaluate_js).
# ---------------------------------------------------------------------------
from app_paths import (
    APP_DIR,
)
from live_sources import (
    cdp_evaluate_js,
    get_chrome_exe,
    CDP_PORTS,
    OSSFACE_TAB_MARK,
    MML_TAB_MARKS,
    MML_CONNECT_URL,
    _cdp_json,
    live_sources_probe,
    live_sources_connected,
    live_sources_summary,
    live_sources_hint,
    CDP_LAUNCH_WAIT,
    CDP_LAUNCH_STEP,
    CDP_TAB_WAIT,
    CDP_TAB_STEP,
    _cdp_new_tab,
    LIVE_DROP_NOTIFY_COOLDOWN,
    LIVE_SAVE_MIN_INTERVAL,
    LIVE_GAP_MAX,
    LIVE_MIN_UPTIME_SECONDS,
    LIVE_DAYS_KEEP,
    LIVE_EVENTS_KEEP,
    LIVE_HISTORY_VERSION,
    LIVE_HISTORY_FILE,
    LIVE_HISTORY_LOCK,
    LIVE_GRID_MIN_HIT,
    LIVE_GRID_HIT_RATIO,
    LIVE_GRID_MAX_RECORDS,
    _LIVE_GRID_DT_RE,
    _LIVE_GRID_TIME_RE,
    live_grid_dt,
    live_grid_pick,
    live_grid_items,
    _live_grid_total,
    live_grid_merge,
    _live_stamp,
    _live_clock,
    _live_day,
    _live_dur,
    _live_pct,
    _live_history_blank,
    LIVE_HISTORY,
    _DAY_KEYS,
    live_history_reset,
    live_history_forget,
    _live_day_rec,
    _live_snapshot,
    _live_disk_has_data,
    live_history_save,
    live_history_load,
    live_history_note,
    live_history_line,
    live_history_detail,
    live_history_weekly,
    live_history_report,
    live_sources_notify_drop,
    _live_dispatch_notify,
    _cdp_wait,
)
from code_fresh import (
    _code_root,
    _code_files,
    _code_snapshot,
    CODE_SNAPSHOT_AT,
    CODE_SNAPSHOT,
    _code_rel,
    code_freshness,
    take_snapshot,
)
from outage_sources import (
    AEDAS_DISTRICTS,
    OEDAS_AFYON_DISTRICTS,
    MONTH_MAP,
    HEADERS,
    parse_tr_month,
    parse_medas_datetime,
    parse_oedas_datetime,
    fetch_aedas_district,
    fetch_medas_outages,
    is_within_week,
    OEDAS_URL,
    OedasSeed,
    fetch_oedas_district,
    fetch_all_oedas_outages,
    fetch_medas_active_outages,
    resolve_aedas_locations,
    fetch_aedas_map_data,
    fetch_aedas_active_outages,
)
from site_ident import (
    normalize_tr,
    clean_location_word,
    _REGION_PREFIX_RE,
    _STRONG_SITE_CODE_RE,
    _NUMERIC_SITE_ID_RE,
    _SITE_DESC_TOKEN_RE,
    _STATION_LIST_NAME_RE,
    extract_site_identities,
    omc_entry_datetime,
    format_elapsed_tr,
    looks_like_station_list_name,
    site_name_desc_key,
    site_identity_keys,
    extract_site_codes,
    sites_are_same,
)
from rtn import (
    RTN_SNAPSHOT_DEFAULT,
    RTN_SNAPSHOT_BACKUP,
    RTN_LINKS_DEFAULT,
    RTN_TOPO_DEFAULT,
    _rtn_links_path,
    _rtn_topo_path,
    RTN_REGION_SUBNET_DEFAULT,
    RTN_REGION_NAME_DEFAULT,
    RTN_ROOT_SUBNET,
    _rtn_region_subnet,
    _rtn_region_name,
    RTN_BLACKLIST_CMDS,
    RTN_LINK_CMD,
    RTN_LINK_JS,
    RTN_BLACKLIST_PATHS,
    RTN_SNAPSHOT_JS,
    _RTN_NAME_RE,
    _RTN_NUM_CODE_RE,
    _RTN_TOKEN_RE,
    _rtn_strip_zeros,
    rtn_terms,
    _rtn_extra_value,
    rtn_parse_name,
    rtn_parse_snapshot,
    rtn_read_links,
    rtn_station_index,
    rtn_match_kasalar,
)
from omc_excel import (
    _is_open_generator_row,
    _com_set_cell_text,
    DATE_FIELD_KEYS,
    TIME_FIELD_KEYS,
    DEFAULT_DATE_FORMAT,
    DEFAULT_TIME_FORMAT,
    _RE_DATE_DMY,
    _RE_DATE_YMD,
    _RE_TIME_HMS,
    field_value_kind,
    parse_date_cell,
    parse_time_cell,
    _is_date_format,
    _is_time_format,
    _excel_date_serial,
    _excel_time_serial,
    _com_set_cell_value,
    _openpyxl_set_cell_value,
    _com_col_values,
    _com_row_values,
    _com_header_row,
    _com_copy_cell_format,
    _COM_FMT_NUM,
    _COM_FMT_ALIGN,
    _COM_FMT_BORDER,
    _COM_FMT_FONT,
    _COM_FMT_FILL,
    _COM_FMT_ALL,
    _com_copy_cell_props,
    _com_copy_range_prop,
    _com_copy_range_format,
    _com_align_row_like_above,
    _com_ensure_row_format_like_above,
    _com_ensure_format_like_above,
    _openpyxl_ensure_format_like_above,
)
from station_tools import (
    _ColumnsOnly,
    station_coordinates,
    station_dcnms_links,
)
from js_snippets import (
    MML_CLIENT_JS,
    TOPO_CLIENT_JS,
    BRIDGE_PROBE_JS,
)
from api_stations import StationsMixin
from api_rtn import RtnMixin
from api_ows import OwsMixin
from api_mml import MmlMixin
from api_topo import TopoMixin
from api_station_edit import StationEditMixin
from api_omc import OmcMixin
from api_app import AppMixin
from api_telegram import TelegramMixin
from api_oss import OssMixin
from api_vdi import VdiMixin
from api_map import MapMixin
from api_research import ResearchMixin
import code_fresh

# Anlık görüntü, tüm yerel modüller yüklendikten SONRA alınır (kapsama hepsi girsin).
code_fresh.take_snapshot()


class Api(StationsMixin,
          RtnMixin,
          OwsMixin,
          MmlMixin,
          TopoMixin,
          StationEditMixin,
          OmcMixin,
          AppMixin,
          TelegramMixin,
          OssMixin,
          VdiMixin,
          MapMixin,
          ResearchMixin,
          board_api.BoardApiMixin):
    def __init__(self):
        self._window = None
        self._notified_outage_keys = set()
        self._location_cache = self._load_location_cache()
        self._active_filepath = None
        self._col_saha_name = None
        self._station_parse = None  # (anahtar, ayrıştırılmış) — bkz. _parse_station_excel
        # Mains (OWS) alarm sekmesinin adresi
        self._ows_url = 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/fmBrowseByStatus?switch'
        # Tüm Alarmlar (kullanıcının tarayıcıda ayarladığı canlı alarm sekmesi)
        self._all_alarms_url = ''
        self._kapi_url = ''
        self._debug_chrome_pid = None
        # Main Topology (Saha sekmesi) — saha kimliği önbelleği: {objId: {ts, children}}
        self._topo_children_cache = {}
        # OMC Report properties
        self._omc_report_path = None
        self._omc_nobetci = ""
        self._omc_loading = False
        self._last_station_excel = None
        self._board_report_path = None
        self._board_index = None
        self._board_site_index = None
        self._board_sites = []
        self._board_models = OrderedDict()
        self._board_site = None
        self._omc_cache = {
            "history_by_site": {},
            "history_by_code": {},
            "alias_by_id": {},
            "site_name_norm_set": set(),
            "running_generators": [],
            "all_records": [],
            "personnel_list": [],
            "action_list": [],
            "guard_list": [],
            "total_records": 0,
            "next_row": 2,
            "report_sheet": None
        }
        self._omc_write_queue = queue.Queue()
        self._write_worker_thread = threading.Thread(target=self._omc_write_worker, daemon=True)
        self._write_worker_thread.start()
        self._chrome_keepalive_thread = threading.Thread(target=self._chrome_keepalive_worker, daemon=True)
        self._chrome_keepalive_thread.start()
        self._load_omc_config()
        # Telegram bot durumu (bot thread'i __main__ içinde başlatılır; testler
        # Api() oluşturunca ağ isteği yapmasın)
        self._telegram_cfg = self._telegram_cfg_defaults()
        self._telegram_bot = None
        self._telegram_username = ''
        self._telegram_config_error = ''
        self._tg_mains_cache = None
        self._tg_analyze_cache = None
        self._tg_analyze_lock = threading.Lock()
        self._tg_site_il_cache = None
        self._tg_pending_notes = {}          # chat_id → onay bekleyen sesli not
        self._tg_station_names_cache = None
        self._load_telegram_config()

def bridge_watchdog(window, html_path, delay=10.0, attempts=3, wait_between=15.0):
    """Köprü tanısı + kendini iyileştirme.

    pywebview'in JS köprüsü (`window.pywebview.api`) bazı açılışlarda boş/eksik kalabiliyor;
    o durumda arayüzdeki api çağrıları "... is not a function" verir ve kullanıcı pencereyi
    kapatıp açmak durumunda kalır. Bu bekçi açılıştan `delay` sn sonra JS tarafını yoklar;
    sayfa yanıt veriyor ama köprü yoksa pencereyi en fazla `attempts` kez yeniden yükler
    (bu, pywebview nesnesini yeniden enjekte eder). Tanı bilgisi log'a yazılır.

    Dönen: son tanı sözlüğü ({'pv':…, 'api':…, 'n':…, 'fef':…} veya {'error': …}).
    """
    last = {}
    total = max(1, int(attempts))
    for attempt in range(1, total + 1):
        try:
            time.sleep(delay if attempt == 1 else wait_between)
        except Exception:
            pass
        try:
            raw = window.evaluate_js(BRIDGE_PROBE_JS)
            info = json.loads(raw) if isinstance(raw, str) else (raw or {})
            if not isinstance(info, dict):
                info = {}
            last = info
        except Exception as e:
            # Sayfa henüz yanıt vermiyor: yeniden YÜKLEME yapmayız (çalışan pencereyi bozmayalım)
            last = {'error': str(e)}
            logger.warning("köprü tanısı yapılamadı", extra={"error": str(e), "deneme": attempt})
            continue
        if info.get('fef'):
            logger.info("köprü hazır", extra={"api_sayisi": info.get('n')})
            return last
        logger.warning("köprü eksik/boş görünüyor",
                       extra={"tani": json.dumps(info, ensure_ascii=False), "deneme": attempt})
        if attempt < total:
            try:
                window.load_url(html_path)   # yeniden yükle → pywebview nesnesi yeniden enjekte edilir
                logger.warning("pencere yeniden yüklendi (köprü yeniden enjekte edilsin)",
                               extra={"deneme": attempt})
            except Exception as e:
                logger.warning("pencere yeniden yüklenemedi", extra={"error": str(e)})
    return last


if __name__ == '__main__':
    api = Api()

    application_path = getattr(sys, '_MEIPASS', APP_DIR)
    html_path = os.path.join(application_path, 'index.html')
    # Görünüm tercihleri sayfa açılmadan yazılır (bkz. api_app._write_ui_prefs_js).
    api._html_dir = application_path
    api._write_ui_prefs_js()
    # Tarayıcı köprüsü: normal Chrome'daki eklenti (extension/) 127.0.0.1:9223 üzerinden
    # veri verir; özel modda (--remote-debugging-port) açılmış Chrome'a gerek kalmaz.
    try:
        import ext_bridge
        ext_bridge.start()
    except Exception as _br_err:
        logger.warning("tarayıcı köprüsü başlatılamadı", extra={"error": str(_br_err)})

    window = webview.create_window(
        'Akdeniz Operasyon Takip',
        html_path,
        js_api=api,
        width=1280,
        height=850,
        min_size=(900, 600),
        resizable=True,
        maximized=True
    )
    api._window = window
    # Köprü bekçisi: pywebview nesnesi boş kalırsa pencereyi kendiliğinden yeniden yükler
    # (kullanıcı "... is not a function" hatasında pencereyi kapatıp açmak zorunda kalmasın)
    try:
        threading.Thread(target=bridge_watchdog, args=(window, html_path),
                         kwargs={'delay': 10.0, 'attempts': 3}, daemon=True).start()
    except Exception as _bw_err:
        logger.warning("köprü bekçisi başlatılamadı", extra={"error": str(_bw_err)})
    # Telegram botu: ayar dosyasında etkinse ve token geçerliyse arka planda başlar
    # (kapalıyken hiçbir ağ isteği yapılmaz).
    try:
        api.start_telegram_bot()
    except Exception as _tg_err:
        logger.warning("Telegram bot başlatma atlandı", extra={"error": str(_tg_err)})
    webview.start(debug=False)
