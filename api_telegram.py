# -*- coding: utf-8 -*-
"""Telegram bot ve sesli not akışı."""

from datetime import datetime
import json
import os
import re
import speech_to_text
import telegram_bot
import threading
import time
import urllib.parse
import voice_notes
from site_ident import extract_site_identities, looks_like_station_list_name, normalize_tr, site_name_desc_key
from station_tools import station_coordinates, station_dcnms_links
from app_paths import APP_DIR
import logging_config
logger = logging_config.get_logger(__name__)


class TelegramMixin:
    # ===== TELEGRAM BOT =====
    # Kullanım: Telegram'da bota "mains" yaz → şebeke alarmı olan sahalar;
    # "antalya 12.10.2026" yaz → o il/tarihteki planlı kesintili sahalar.

    def _get_telegram_config_file(self):
        return os.path.join(APP_DIR, 'telegram_config.json')

    @staticmethod
    def _telegram_cfg_defaults():
        """Telegram + sesli not ayarlarının varsayılanları."""
        return {
            'enabled': False, 'bot_token': '', 'allowed_chat_ids': [],
            # Sesli not: yerel (çevrimdışı) Whisper
            'stt_enabled': True,
            'stt_model': speech_to_text.DEFAULT_MODEL,
            'stt_language': 'tr',
            'stt_models_dir': '',
            'voice_confirm': True,
            'voice_notes_dir': '',
        }

    @staticmethod
    def _telegram_voice_cfg(data):
        """Ayar dosyasından sesli not alanlarını okur (eksik alan varsayılan kalır)."""
        out = {}
        if 'stt_enabled' in data:
            out['stt_enabled'] = bool(data.get('stt_enabled'))
        if 'voice_confirm' in data:
            out['voice_confirm'] = bool(data.get('voice_confirm'))
        for key in ('stt_model', 'stt_language', 'stt_models_dir', 'voice_notes_dir'):
            if key in data:
                out[key] = str(data.get(key) or '').strip()
        if not out.get('stt_model'):
            out.pop('stt_model', None)
        if not out.get('stt_language'):
            out.pop('stt_language', None)
        return out

    def _load_telegram_config(self):
        """Telegram ayarı (token / izinli sohbetler / açık-kapalı) diskten okunur.

        TELEGRAM_BOT_TOKEN ortam değişkeni verilirse token oradan alınır ve bot
        etkin sayılır (geliştirme/test kolaylığı)."""
        cfg = self._telegram_cfg_defaults()
        try:
            path = self._get_telegram_config_file()
            if os.path.isfile(path):
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f) or {}
                if isinstance(data, dict):
                    cfg['enabled'] = bool(data.get('enabled'))
                    cfg['bot_token'] = str(data.get('bot_token') or '').strip()
                    ids = []
                    for item in (data.get('allowed_chat_ids') or []):
                        s = str(item).strip()
                        if s.lstrip('-').isdigit():
                            ids.append(int(s))
                    cfg['allowed_chat_ids'] = ids
                    cfg.update(self._telegram_voice_cfg(data))
        except Exception as e:
            logger.error("Error loading Telegram config", extra={"error": str(e)})
        env_token = (os.environ.get('TELEGRAM_BOT_TOKEN') or '').strip()
        if env_token:
            cfg['bot_token'] = env_token
            cfg['enabled'] = True
        self._telegram_cfg = cfg
        return cfg

    def _save_telegram_config(self, cfg=None):
        cfg = cfg if cfg is not None else (getattr(self, '_telegram_cfg', None) or {})
        try:
            with open(self._get_telegram_config_file(), 'w', encoding='utf-8') as f:
                json.dump({
                    'enabled': bool(cfg.get('enabled')),
                    'bot_token': str(cfg.get('bot_token') or '').strip(),
                    'allowed_chat_ids': [int(x) for x in (cfg.get('allowed_chat_ids') or [])],
                    'stt_enabled': bool(cfg.get('stt_enabled', True)),
                    'stt_model': str(cfg.get('stt_model') or speech_to_text.DEFAULT_MODEL),
                    'stt_language': str(cfg.get('stt_language') or 'tr'),
                    'stt_models_dir': str(cfg.get('stt_models_dir') or ''),
                    'voice_confirm': bool(cfg.get('voice_confirm', True)),
                    'voice_notes_dir': str(cfg.get('voice_notes_dir') or ''),
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error("Error saving Telegram config", extra={"error": str(e)})

    @staticmethod
    def _mask_telegram_token(token):
        token = str(token or '')
        if not token:
            return ''
        if len(token) <= 12:
            return token[:4] + '…'
        return f"{token[:6]}…{token[-4:]}"

    def telegram_bot_status(self):
        """Bot + veri kaynakları durumunu UI/test için özetler."""
        cfg = getattr(self, '_telegram_cfg', None) or {}
        bot = getattr(self, '_telegram_bot', None)
        st = bot.status() if bot is not None else {'running': False}
        st.update({
            'enabled': bool(cfg.get('enabled')),
            'username': getattr(self, '_telegram_username', '') or '',
            'token_set': bool(cfg.get('bot_token')),
            'token_hint': self._mask_telegram_token(cfg.get('bot_token')),
            'info': getattr(self, '_telegram_config_error', '') or '',
            'station_file': os.path.basename(self._active_filepath) if getattr(self, '_active_filepath', None) else '',
            'config_file': self._get_telegram_config_file(),
            'voice': self.voice_note_status(),
        })
        return st

    def voice_note_status(self):
        """Sesli not durumu: kurulum, model, klasör ve sayaçlar (ağsız)."""
        cfg = getattr(self, '_telegram_cfg', None) or {}
        store = self._voice_notes_dir()
        counts = {'received': 0, 'written': 0, 'cancelled': 0}
        try:
            for item in voice_notes.read_index(store, limit=2000):
                event = str(item.get('event') or '')
                if event in counts:
                    counts[event] += 1
        except Exception as e:
            logger.error("Sesli not indeksi okunamadı", extra={"error": str(e)})
        return {
            'enabled': bool(cfg.get('stt_enabled', True)),
            'confirm': bool(cfg.get('voice_confirm', True)),
            'model': str(cfg.get('stt_model') or speech_to_text.DEFAULT_MODEL),
            'language': str(cfg.get('stt_language') or 'tr'),
            'notes_dir': store,
            'pending': len(getattr(self, '_tg_pending_notes', None) or {}),
            'stt': speech_to_text.status(APP_DIR, cfg.get('stt_models_dir') or ''),
            'received': counts['received'],
            'written': counts['written'],
            'cancelled': counts['cancelled'],
        }

    def get_telegram_config(self):
        cfg = getattr(self, '_telegram_cfg', None) or self._load_telegram_config()
        voice = self.voice_note_status()
        return {
            'success': True,
            'enabled': bool(cfg.get('enabled')),
            'allowed_chat_ids': list(cfg.get('allowed_chat_ids') or []),
            'token_set': bool(cfg.get('bot_token')),
            'token_hint': self._mask_telegram_token(cfg.get('bot_token')),
            'stt_enabled': voice['enabled'],
            'stt_model': voice['model'],
            'stt_language': voice['language'],
            'stt_models_dir': str(cfg.get('stt_models_dir') or ''),
            'voice_confirm': voice['confirm'],
            'voice_notes_dir': str(cfg.get('voice_notes_dir') or ''),
            'voice': voice,
            'status': self.telegram_bot_status(),
        }

    def save_telegram_config(self, payload=None):
        """UI'den gelen ayarı kaydeder ve botu (yeniden) başlatır/durdurur."""
        payload = payload or {}
        cfg = dict(getattr(self, '_telegram_cfg', None) or {})
        cfg.setdefault('bot_token', '')
        cfg.setdefault('allowed_chat_ids', [])
        if 'bot_token' in payload:
            token = str(payload.get('bot_token') or '').strip()
            if token:
                cfg['bot_token'] = token          # boş gönderim mevcut token'ı korur
        if 'allowed_chat_ids' in payload:
            raw = payload.get('allowed_chat_ids')
            if isinstance(raw, str):
                raw = re.split(r'[,\s;]+', raw)
            ids = []
            for item in (raw or []):
                s = str(item).strip()
                if s.lstrip('-').isdigit():
                    ids.append(int(s))
            cfg['allowed_chat_ids'] = ids
        if 'enabled' in payload:
            cfg['enabled'] = bool(payload.get('enabled'))
        # Sesli not ayarları
        for key in ('stt_enabled', 'voice_confirm'):
            if key in payload:
                cfg[key] = bool(payload.get(key))
        for key in ('stt_model', 'stt_language', 'stt_models_dir', 'voice_notes_dir'):
            if key in payload:
                cfg[key] = str(payload.get(key) or '').strip()
        if not str(cfg.get('stt_model') or '').strip():
            cfg['stt_model'] = speech_to_text.DEFAULT_MODEL
        if not str(cfg.get('stt_language') or '').strip():
            cfg['stt_language'] = 'tr'
        self._telegram_cfg = cfg
        self._save_telegram_config(cfg)
        status = self.start_telegram_bot() if cfg.get('enabled') else self.stop_telegram_bot()
        return {'success': True, 'message': 'Telegram ayarları kaydedildi.',
                'status': status, 'voice': self.voice_note_status()}

    def start_telegram_bot(self):
        """Ayar etkinse bot thread'ini başlatır (idempotent; hataları duruma yazar)."""
        self.stop_telegram_bot()
        cfg = getattr(self, '_telegram_cfg', None) or self._load_telegram_config()
        token = str(cfg.get('bot_token') or '').strip()
        if not cfg.get('enabled'):
            self._telegram_config_error = 'Bot kapalı.'
            return self.telegram_bot_status()
        if not token:
            self._telegram_config_error = 'Bot token girilmemiş.'
            return self.telegram_bot_status()
        try:
            client = telegram_bot.TelegramClient(token)
            me = client.get_me()
        except Exception as e:
            self._telegram_config_error = f"Token doğrulanamadı: {e}"
            logger.error("Telegram bot başlatılamadı", extra={"error": str(e)})
            return self.telegram_bot_status()
        bot = telegram_bot.TelegramBot(
            token, handler=self._telegram_handle_command,
            allowed_chat_ids=cfg.get('allowed_chat_ids') or [],
            client=client,
            context_provider=self._telegram_context,   # il/ilçe listesi (ağsız, önbellekten)
            voice_handler=self._telegram_voice_handler,  # sesli not → OMC raporu
        )
        # İşleyici bot istemcisini `self._telegram_bot` üzerinden bulur; bu yüzden
        # atama, yoklama thread'i başlamadan ÖNCE yapılır.
        self._telegram_bot = bot
        self._telegram_username = str(me.get('username') or '')
        bot.start()
        self._telegram_config_error = ''
        logger.info("Telegram bot başladı", extra={"username": self._telegram_username})
        if cfg.get('stt_enabled', True) and speech_to_text.available():
            threading.Thread(target=self._warmup_stt, name='whisper-warmup',
                             daemon=True).start()
        return self.telegram_bot_status()

    def _warmup_stt(self):
        """Sesli not modelini arka planda ısıtır; ilk sesli notta bekleme olmaz."""
        try:
            cfg = getattr(self, '_telegram_cfg', None) or {}
            speech_to_text.get_model(
                cfg.get('stt_model') or speech_to_text.DEFAULT_MODEL,
                download_root=self._stt_models_dir(),
                logger=lambda msg: logger.debug(msg, extra={"component": "whisper"}),
            )
            logger.info("Whisper modeli hazır (sesli not çevirisi için)")
        except Exception as e:
            logger.warning("Whisper modeli ısıtılamadı", extra={"error": str(e)})

    def stop_telegram_bot(self):
        bot = getattr(self, '_telegram_bot', None)
        self._telegram_bot = None
        if bot is not None:
            try:
                bot.stop()
            except Exception as e:
                logger.error("Telegram bot durdurma hatası", extra={"error": str(e)})
        self._telegram_config_error = 'Bot durduruldu.'
        return self.telegram_bot_status()

    def send_telegram_test_message(self):
        """İzinli sohbetlere (yoksa en son yazana) test mesajı gönderir."""
        bot = getattr(self, '_telegram_bot', None)
        if bot is None or not bot.running:
            return {'success': False, 'error': 'Bot çalışmıyor. Token girip "Kaydet & Başlat" yapın.'}
        cfg = getattr(self, '_telegram_cfg', None) or {}
        targets = list(cfg.get('allowed_chat_ids') or [])
        if not targets:
            seen = bot.status().get('seen_chat_ids') or []
            targets = seen[-1:]
        if not targets:
            return {'success': False, 'error': 'Hedef sohbet yok. Telegram\'dan bota /start yazın (kimliğiniz otomatik algılanır).'}
        sent = 0
        for chat_id in targets:
            try:
                bot.send(chat_id, "✅ Test mesajı — Kesinti Takip botu çalışıyor.\n" + telegram_bot.HELP_TEXT)
                sent += 1
            except Exception as e:
                return {'success': False, 'error': f"Sohbet {chat_id}: {e}"}
        return {'success': True, 'sent': sent, 'message': f"{sent} sohbete test mesajı gönderildi."}

    # --- sesli not (Telegram → yerel Whisper → OMC raporu) ---

    @staticmethod
    def _chat_key(chat_id):
        try:
            return int(chat_id)
        except (TypeError, ValueError):
            return str(chat_id)

    @staticmethod
    def _voice_relpath(path):
        """Kullanıcıya gösterilecek göreli yol (uygulama klasörüne göre)."""
        try:
            rel = os.path.relpath(str(path), APP_DIR)
        except Exception:
            rel = str(path)
        return rel.replace('\\', '/')

    def _voice_notes_dir(self):
        cfg = getattr(self, '_telegram_cfg', None) or {}
        return voice_notes.notes_dir(APP_DIR, cfg.get('voice_notes_dir') or '')

    def _stt_models_dir(self):
        cfg = getattr(self, '_telegram_cfg', None) or {}
        return speech_to_text.models_root(APP_DIR, cfg.get('stt_models_dir') or '')

    def _voice_log(self, record):
        """Sesli not olaylarını `voice_notes/index.jsonl` dosyasına yazar."""
        try:
            voice_notes.append_index(self._voice_notes_dir(), record)
        except Exception as e:
            logger.error("Sesli not kaydı yazılamadı", extra={"error": str(e)})

    def _telegram_station_names(self):
        """Yüklü saha listesindeki saha adları (ağsız, 10 dk önbellekli)."""
        now = time.time()
        cache = getattr(self, '_tg_station_names_cache', None)
        if cache and (now - cache[0]) < 600:
            return cache[1]
        names = []
        try:
            parsed = None
            st_cache = getattr(self, '_station_parse', None)
            if isinstance(st_cache, (tuple, list)) and len(st_cache) > 1:
                parsed = st_cache[1]
            if not parsed and getattr(self, '_active_filepath', None):
                parsed, _err = self._parse_station_excel(self._active_filepath)
            for st in ((parsed or {}).get('station_list') or []):
                name = str(st.get('saha') or '').strip()
                if name:
                    names.append(name)
        except Exception as e:
            logger.error("Telegram saha adı listesi hatası", extra={"error": str(e)})
        self._tg_station_names_cache = (now, names)
        return names

    def _resolve_report_site_name(self, name):
        """Saha adını RAPORUN kullandığı yazıma çevirir (yazım standartlaştırma).

        Saha listesi Excel'i sahaları farklı formatta yazar:
            EN07_85584_K9606_BELEK_KARACAM_OTEL
        rapora ise raporun kendi yazımı yazılır:
            B07_K9606_BELEK_KARACAM_OTEL_SVAAC

        Sıra (hepsi belirsizlik korumalı):
          1) Ad zaten raporda/katalogda bu yazımla varsa → o yazım
          2) GÜÇLÜ saha kodu (K9606, V1642, …) raporda TEK saheye çıkıyorsa
          3) Açıklama parçası birebir aynı olan TEK rapor adı varsa
          4) OMC kataloğu (Pln. Site No / Saha kodu) alias'ı
          5) Açıklama parçası birebir aynı olan TEK katalog adı varsa
          6) Plan no (85584 gibi sayısal id) raporda TEK saheye çıkıyorsa
        Aksi hâlde giriş AYNEN korunur: belirsiz eşleşme yanlış saheye yazmaz.
        """
        raw = str(name or '').strip()
        if not raw:
            return raw
        raw_norm = normalize_tr(raw)
        # 1a) rapor kayıtlarında bu adla geçiyorsa → raporun yazımı aynen
        for rec in (self._omc_cache.get('history_by_site') or {}).get(raw_norm) or []:
            canon = str((rec or {}).get('site_name') or '').strip()
            if canon:
                return canon
        norm_set = self._omc_cache.get('site_name_norm_set') or set()
        # 1b) katalog adı ise aynen (güvenli kısa yol)
        if raw_norm in norm_set:
            return raw
        by_code = self._omc_cache.get('history_by_code') or {}

        def _hits(keys):
            """Verilen kimlik anahtarlarının işaret ettiği TEKİL rapor adları."""
            out = []
            for key in keys:
                for rec in (by_code.get(key) or []):
                    cand = str((rec or {}).get('site_name') or '').strip()
                    if cand and cand not in out:
                        out.append(cand)
            return out

        def _desc_pick(cands):
            """Açıklama parçası birebir aynı olan TEK aday (yoksa None)."""
            key = site_name_desc_key(raw)
            if not key:
                return None
            exact = [c for c in cands if site_name_desc_key(c) == key]
            return exact[0] if len(exact) == 1 else None

        try:
            strong, numeric = extract_site_identities(raw)
        except Exception as e:
            logger.warning("Saha kimliği çözümlenemedi", extra={"raw": raw, "error": str(e)})
            strong, numeric = set(), set()
        # 2) güçlü kod tek saheye çıkıyorsa raporun yazımı
        hits = _hits(sorted(strong))
        if len(hits) == 1 and hits[0] != raw:
            return hits[0]
        # 3) açıklama parçası birebir aynı olan TEK rapor adı
        #    (ör. EN03_68075_A2981_EmirdagMerkez → B03_A2981_EmirdagMerkez;
        #     ..._ATN varyantı açıklaması farklı olduğu için seçilmez)
        pick = _desc_pick(hits)
        if pick:
            return pick
        # 4) katalog alias'ı (mevcut, çakışma korumalı yol)
        resolved = self._resolve_omc_site_name(raw)
        if normalize_tr(resolved) in norm_set:
            return resolved
        # 5) katalog adayları içinde açıklama parçası birebir aynı olan TEK ad
        alias = self._omc_cache.get('alias_by_id') or {}
        cat_cands = []
        for key in sorted(strong) + sorted(numeric):
            cand = alias.get(key)
            if cand and cand not in cat_cands:
                cat_cands.append(cand)
        pick = _desc_pick(cat_cands)
        if pick:
            return pick
        # 6) plan no / sayısal id tek saheye çıkıyorsa
        hits = _hits(sorted(numeric))
        if len(hits) == 1 and hits[0] != raw:
            return hits[0]
        return resolved

    def _telegram_station_entries(self):
        """Saha listesi kayıtları (ad/il/ilçe/mahalle/extra; 10 dk önbellekli).

        Konum linki için gereklidir: koordinat ve DCNMS sütunları `extra`
        içinde taşınır (`_telegram_station_names` yalnız ad döndürür).
        """
        now = time.time()
        cache = getattr(self, '_tg_station_entries_cache', None)
        if cache and (now - cache[0]) < 600:
            return cache[1]
        entries = []
        try:
            parsed = None
            st_cache = getattr(self, '_station_parse', None)
            if isinstance(st_cache, (tuple, list)) and len(st_cache) > 1:
                parsed = st_cache[1]
            if not parsed and getattr(self, '_active_filepath', None):
                parsed, _err = self._parse_station_excel(self._active_filepath)
            for st in ((parsed or {}).get('station_list') or []):
                if str(st.get('saha') or '').strip():
                    entries.append(st)
        except Exception as e:
            logger.error("Telegram saha kaydı listesi hatası", extra={"error": str(e)})
        self._tg_station_entries_cache = (now, entries)
        return entries

    def _telegram_with_chat_note(self, reply, chat_id):
        """İzinli sohbet listesi boşsa cevaba sohbet kimliği notu ekler."""
        if not ((getattr(self, '_telegram_cfg', None) or {}).get('allowed_chat_ids')):
            reply = (f"{reply}\n\nℹ️ Sohbet kimliğin: {chat_id}\n"
                     "Yalnız senin kullanmanı istersen Ayarlar → Telegram Bot bölümündeki "
                     "izinli sohbet listesine bu numarayı ekle.")
        return reply

    def _telegram_voice_handler(self, meta, chat_id):
        """Sesli not: Telegram'dan indir → metne çevir → alanları çıkar → onayla/yaz."""
        meta = meta or {}
        cfg = getattr(self, '_telegram_cfg', None) or {}
        file_id = str(meta.get('file_id') or '')
        if not file_id:
            return '⚠️ Ses kaydının dosya bilgisi gelmedi.'
        bot = getattr(self, '_telegram_bot', None)
        client = getattr(bot, 'client', None)
        if client is None:
            return '⚠️ Bot istemcisi bulunamadı; ses kaydı indirilemedi.'
        self._telegram_voice_progress(chat_id, cfg)
        try:
            info = client.get_file(file_id)
            remote_path = str((info or {}).get('file_path') or '')
            if not remote_path:
                return '⚠️ Ses dosyasının yolu alınamadı (Telegram getFile).'
            ext = voice_notes.guess_ext(remote_path, meta.get('mime_type'))
            saved_path = voice_notes.note_path(self._voice_notes_dir(), chat_id=chat_id, ext=ext)
            client.download_file(remote_path, saved_path,
                                 max_bytes=getattr(bot, 'max_voice_bytes', 0) or None)
        except Exception as e:
            return self._telegram_with_chat_note(
                f"⚠️ Ses kaydı indirilemedi: {e}", chat_id)
        duration = voice_notes.format_duration(meta.get('duration'))
        transcript, stt_error = '', ''
        if cfg.get('stt_enabled', True):
            try:
                res = speech_to_text.transcribe(
                    saved_path,
                    model_size=cfg.get('stt_model') or speech_to_text.DEFAULT_MODEL,
                    download_root=self._stt_models_dir(),
                    language=cfg.get('stt_language') or 'tr',
                    logger=lambda msg: logger.debug(msg, extra={"component": "whisper"}),
                )
                transcript = str(res.get('text') or '').strip()
            except Exception as e:
                stt_error = str(e)
                logger.error("Sesli not metne çevrilemedi", extra={"error": str(e)})
        else:
            stt_error = 'Sesli not çevirisi kapalı (Ayarlar → Telegram Bot).'
        reply = self._telegram_note_reply(chat_id, transcript, saved_path=saved_path,
                                         duration=duration, source='ses',
                                         stt_error=stt_error)
        return self._telegram_with_chat_note(reply, chat_id)

    def _telegram_voice_progress(self, chat_id, cfg=None):
        """Model henüz yüklü değilse kullanıcıya "çeviriyorum" bilgisi verir."""
        cfg = cfg if cfg is not None else (getattr(self, '_telegram_cfg', None) or {})
        if not cfg.get('stt_enabled', True):
            return
        try:
            if speech_to_text.status(APP_DIR, cfg.get('stt_models_dir') or '')['loaded_models']:
                return
        except Exception:
            return
        bot = getattr(self, '_telegram_bot', None)
        send = getattr(bot, 'send', None)
        if not callable(send):
            return
        try:
            send(chat_id, "🎧 Ses kaydı alındı, metne çeviriyorum… "
                          "(ilk kullanımda model yükleniyor olabilir; hazır olunca "
                          "çözümlemeyi göndereceğim)")
        except Exception as e:
            logger.error("Sesli not bilgilendirmesi gönderilemedi", extra={"error": str(e)})

    # Rapor geçmişiyle eşleştirme eşikleri:
    #   ≥ APPLY  → geçmişteki doğru yazım OTOMATİK uygulanır (onay mesajında gösterilir)
    #   ≥ SUGGEST→ uygulanmaz, "geçmişte şu var" ÖNERİSİ olarak sunulur
    _HISTORY_APPLY_SCORE = 0.7
    _HISTORY_SUGGEST_SCORE = 0.55

    def _match_history_field(self, raw, *value_lists):
        """Ekip/işlem metnini rapor geçmişiyle benzerlik oranına göre eşler.

        Değerler sırayla denenir (ilk liste = o sahanın geçmişi, sonra rapor
        geneli). Güçlü eşleşmede (≥0.7) rapordaki doğru yazım 'value' olur ve
        otomatik uygulanır; zayıf eşleşmede (≥0.55) yazım DEĞİŞTİRİLMEZ, en
        yakın geçmiş değeri 'suggest' olarak önerilir. Eşleşme yoksa None.

        Dönüş: {'raw', 'value', 'score', 'suggest': {'value','score'}|None}
        """
        raw = str(raw or '').strip()
        if not raw:
            return None
        applied, score = '', 0.0
        try:
            hit = voice_notes.normalize_field(raw, *value_lists,
                                              min_score=self._HISTORY_APPLY_SCORE)
        except Exception as e:
            logger.error("Geçmiş eşleştirme hatası", extra={"error": str(e)})
            hit = None
        value = str((hit or {}).get('value') or '').strip()
        if value and value != raw:
            applied, score = value, float(hit.get('score') or 0)
        suggest = None
        if not applied:
            best = None
            for values in value_lists:
                try:
                    for c in voice_notes.match_text_candidates(
                            raw, values or [], limit=3,
                            min_score=self._HISTORY_SUGGEST_SCORE):
                        cand = str(c.get('value') or '').strip()
                        if not cand or cand == raw:
                            continue
                        if best is None or float(c.get('score') or 0) > float(best.get('score') or 0):
                            best = {'value': cand, 'score': float(c.get('score') or 0)}
                except Exception as e:
                    logger.warning("Geçmiş öneri hatası", extra={"error": str(e)})
            suggest = best
        if not applied and not suggest:
            return None
        return {'raw': raw, 'value': applied, 'score': score, 'suggest': suggest}

    def _telegram_history_fields(self, note, candidates, site_name=''):
        """Notun ekip/işlem alanlarını rapor geçmişiyle eşler (benzerlik oranıyla).

        `site_name` verilirse (raporun kendi saha adı) O SAHANIN geçmişi önce
        denenir; saha listesi Excel'i farklı yazdığı için eşleşme yoksa rapor
        geneli listelerine düşer.
        """
        note = note or {}
        hist_personnel: list = []
        hist_actions: list = []
        try:
            site_key = telegram_bot.normalize_tr(
                site_name or (candidates or [{}])[0].get('name') or '')
            for rec in ((self._omc_cache or {}).get('history_by_site', {}).get(site_key) or []):
                if rec.get('personel') and rec['personel'] not in hist_personnel:
                    hist_personnel.append(rec['personel'])
                if rec.get('aciklama') and rec['aciklama'] not in hist_actions:
                    hist_actions.append(rec['aciklama'])
        except Exception as e:
            logger.error("Saha geçmişi okunamadı", extra={"error": str(e)})
        omc = self._omc_cache or {}
        return {
            'ekip': self._match_history_field(note.get('ekip'), hist_personnel,
                                              omc.get('personnel_list') or []),
            'calisma': self._match_history_field(note.get('calisma'), hist_actions,
                                                 omc.get('action_list') or []),
        }

    def _voice_entry(self, pending):
        """Bekleyen notu OMC kayıt (entry_data) biçimine çevirir.
        Ekip/işlem alanları benzerlikle eşlenmişse rapordaki doğru yazımıyla
        (pending['fields']) yazılır; saha adı da RAPORDAKİ yazıma çevrilir
        (saha listesi Excel'i farklı formatta yazabilir).
        """
        note = (pending or {}).get('note') or {}
        fields = (pending or {}).get('fields') or {}
        site = str((pending or {}).get('site_name') or '').strip()
        if not site:
            cands = (pending or {}).get('candidates') or []
            raw_site = str((cands[0] or {}).get('name') or '') if cands else ''
            site = self._resolve_report_site_name(raw_site or note.get('saha') or '')
        site = site or str(note.get('saha') or '').strip()

        def _canon(role):
            f = fields.get(role) or {}
            return str(f.get('value') or '').strip() or str(note.get(role) or '').strip()

        now = datetime.now()
        tarih = telegram_bot.format_display_date(str(note.get('tarih') or ''))
        return {
            'site_name': site,
            'personel': _canon('ekip'),
            'aciklama': _canon('calisma'),
            'alarm_tarih': tarih or f"{now.day}.{now.month}.{now.year}",
            'alarm_saat': str(note.get('saat') or '').strip() or now.strftime('%H:%M'),
        }

    @staticmethod
    def _field_match_lines(fields):
        """Geçmiş eşleşmelerini/önerilerini onay-sonuç mesajına satır olarak ekler.

        Güçlü eşleşme uygulanır (✔), zayıf eşleşme yalnızca ÖNERİLİR (💡) ve
        ham metin olduğu gibi bırakılır.
        """
        lines = []
        for role, label in (('ekip', 'Ekip'), ('calisma', 'İşlem')):
            f = (fields or {}).get(role) or {}
            if f.get('value'):
                pct = int(round(float(f.get('score') or 0) * 100))
                lines.append(f"✔ {label} rapor geçmişine göre eşleşti: "
                             f"“{f.get('raw')}” → “{f.get('value')}” (benzerlik %{pct})")
            elif (f.get('suggest') or {}).get('value'):
                s = f['suggest']
                pct = int(round(float(s.get('score') or 0) * 100))
                lines.append(f"💡 {label} için rapor geçmişinde şu yazım var: "
                             f"“{s.get('value')}” (benzerlik %{pct}) — "
                             f"“{role} {s.get('value')}” diye söylersen o yazım kullanılır.")
        return lines

    def _telegram_note_reply(self, chat_id, transcript, saved_path='', duration='',
                            source='ses', stt_error=''):
        """Not metnini alanlara çözer, sahayı eşleştirir ve onay ister (ya da yazar)."""
        transcript = str(transcript or '').strip()
        note = telegram_bot.parse_voice_note(transcript) if transcript else {}
        candidates = []
        if note.get('saha'):
            try:
                candidates = voice_notes.match_site_candidates(
                    note['saha'], self._telegram_station_names(), limit=5)
            except Exception as e:
                logger.error("Saha eşleştirme hatası", extra={"error": str(e)})
        site_hint = str(candidates[0]['name'] if candidates else (note.get('saha') or '')).strip()
        # Saha listesi Excel'i farklı yazsa da kayıt RAPORDAKİ adla yazılır
        report_site = self._resolve_report_site_name(site_hint) if site_hint else ''
        # Ekip/işlem: OMC rapor geçmişiyle benzerlik oranına göre eşleştir
        # (o sahanın geçmişi önce; rapor adıyla arandığı için saha listesi
        #  yazımı farklı olsa da doğru geçmiş bulunur)
        fields = self._telegram_history_fields(note, candidates, site_name=report_site)
        usable = bool(site_hint and (note.get('ekip') or note.get('calisma')))
        self._voice_log({
            'event': 'received', 'source': source, 'chat_id': chat_id,
            'file': self._voice_relpath(saved_path) if saved_path else '',
            'duration': duration,
            'transcript': transcript,
            'saha': str(note.get('saha') or ''), 'ekip': str(note.get('ekip') or ''),
            'calisma': str(note.get('calisma') or ''),
            'tarih': str(note.get('tarih') or ''), 'saat': str(note.get('saat') or ''),
            'candidates': [c.get('name') for c in candidates[:3]],
            'report_site': report_site,
            'fields': {k: v for k, v in fields.items() if v},
            'stt_error': stt_error, 'status': 'bekliyor' if usable else 'cozulemedi',
        })
        if not usable:
            msg = telegram_bot.VOICE_USAGE_TEXT
            if stt_error:
                msg += f"\n\n⚠️ Çeviri sorunu: {stt_error}"
            if saved_path:
                msg += f"\n\n🎧 Ses dosyası saklandı: {self._voice_relpath(saved_path)}"
            return msg
        pending = {'note': note, 'candidates': candidates, 'file': saved_path,
                   'site_name': report_site, 'duration': duration,
                   'transcript': transcript, 'fields': fields}
        cfg = getattr(self, '_telegram_cfg', None) or {}
        if not cfg.get('voice_confirm', True):
            return self._telegram_note_write(chat_id, pending)
        self._tg_pending_notes[self._chat_key(chat_id)] = pending
        entry = self._voice_entry(pending)
        extra = [f"OMC'ye yazılacak: {entry['alarm_tarih']} {entry['alarm_saat']} · "
                 f"ekip: {entry['personel'] or '—'} · işlem: {entry['aciklama'] or '—'}"]
        extra.extend(self._field_match_lines(fields))
        extra.extend(self._site_name_warning_lines(report_site))
        return telegram_bot.format_voice_note_message(
            note, transcript=transcript, candidates=candidates, duration=duration,
            saved_path=saved_path, confirm=True, extra_lines=extra,
            site_name=report_site)

    @staticmethod
    def _site_name_warning_lines(name):
        """Ad rapor/katalog yazımına çevrilemediyse kullanıcıyı uyarır."""
        if name and looks_like_station_list_name(name):
            return ['⚠️ Bu saha rapor/katalog listesinde bulunamadı; ad saha listesi '
                    'formatında yazılacak. Saha kodunu (ör. "B07_K9606") söylersen '
                    'raporun yazımıyla eşleştiririm.']
        return []

    def _telegram_note_confirm(self, chat_id, approve):
        """"evet"/"hayır" cevabını bekleyen nota uygular."""
        key = self._chat_key(chat_id)
        pending = (getattr(self, '_tg_pending_notes', None) or {}).pop(key, None)
        if not pending:
            return ('ℹ️ Onay bekleyen bir sesli not yok.\n'
                    'Nasıl bırakılır: bota sesli mesaj gönder ya da yaz:\n'
                    'kayıt manavgat oymapınar, ekip kemal, çalışma jeneratör bağlandı')
        if not approve:
            self._voice_log({'event': 'cancelled', 'chat_id': chat_id,
                             'file': self._voice_relpath(pending.get('file') or '')})
            extra = ''
            if pending.get('file'):
                extra = f"\n🎧 Ses dosyası saklı: {self._voice_relpath(pending.get('file'))}"
            return '❌ Not iptal edildi, OMC raporuna yazılmadı.' + extra
        return self._telegram_note_write(chat_id, pending)

    def _telegram_note_write(self, chat_id, pending):
        """Onaylanan notu OMC raporuna YENİ SATIR olarak yazar."""
        entry = self._voice_entry(pending)
        if not entry['site_name']:
            return ('⚠️ Saha adı belirlenemedi; not yazılmadı.\n'
                    'Şöyle söyleyebilirsin: "kayıt <saha kodu/ismi>, ekip <ekip>, '
                    'çalışma <işlem>"')
        if not (entry['personel'] or entry['aciklama']):
            return '⚠️ Ekip/işlem bilgisi yok; OMC raporuna yazmadım.'
        try:
            res = self.add_omc_report_entry(entry)
        except Exception as e:
            res = {'success': False, 'error': str(e)}
        if not (isinstance(res, dict) and res.get('success')):
            err = (res or {}).get('error') if isinstance(res, dict) else res
            # Yazılamadı: notu beklemede tut → rapor açılınca "evet" denince yazılır
            self._tg_pending_notes[self._chat_key(chat_id)] = pending
            return (f"⚠️ OMC raporuna yazılamadı: {err}\n"
                    "Uygulamada OMC raporunu açıp tekrar \"evet\" yazabilirsin.")
        self._voice_log({'event': 'written', 'chat_id': chat_id,
                         'site': entry['site_name'], 'personel': entry['personel'],
                         'aciklama': entry['aciklama'], 'alarm_tarih': entry['alarm_tarih'],
                         'alarm_saat': entry['alarm_saat'],
                         'fields': {k: v for k, v in ((pending.get('fields') or {}).items()) if v},
                         'file': self._voice_relpath(pending.get('file') or '')})
        lines = ['✅ OMC raporuna yazıldı.',
                 f"• Saha: {entry['site_name']}",
                 f"• Ekip: {entry['personel'] or '—'} · İşlem: {entry['aciklama'] or '—'}",
                 f"• Tarih/Saat: {entry['alarm_tarih']} {entry['alarm_saat']}"]
        lines.extend(self._field_match_lines(pending.get('fields') or {}))
        lines.extend(self._site_name_warning_lines(entry['site_name']))
        lines.append('Uygulamadaki saha geçmişinde ve raporda görünür.')
        return '\n'.join(lines)

    def _telegram_location_text(self, query):
        """"<saha adı/kodu> konum" isteğine sahanın konum linkini hazırlar.

        Google Maps bağlantısı: koordinat varsa `?q=enlem,boylam`, yoksa
        saha adı + yerle isimle arama. DCNMS saha numarası (ör. 9354)
        verilmişse ilgili sahanın DCNMS bağlantısı da eklenir.
        """
        query = str(query or '').strip()
        if not query:
            return ('📍 Konum linki için saha adı ya da kod yaz:\n'
                    '• manavgat oymapınar konum\n'
                    '• B07_V1642 konum\n'
                    '• 9354 konum (DCNMS saha no)')
        entries = self._telegram_station_entries()
        if not entries:
            return ('⚠️ Saha listesi yüklenemedi; konum linki üretilemedi.\n'
                    'Uygulamadan saha listesini (Excel) seçip tekrar dene.')
        by_name = {telegram_bot.normalize_tr(st.get('saha')): st for st in entries}
        chosen = None
        cands: list = []
        # 1) Sayısal saha no DCNMS bağlantılarında birebir aranır
        for tok in re.findall(r'\d+', query):
            for st in entries:
                if any(f'site={tok}' in (lk or '') for lk in station_dcnms_links(st.get('extra'))):
                    chosen = st
                    break
            if chosen:
                break
        # 2) Saha adı/kodu yumuşak eşleştirme
        if not chosen:
            try:
                cands = voice_notes.match_site_candidates(
                    query, [st.get('saha') for st in entries], limit=4)
            except Exception as e:
                logger.error("Konum eşleştirme hatası", extra={"error": str(e)})
            if cands:
                chosen = by_name.get(telegram_bot.normalize_tr(cands[0].get('name')))
        if not chosen:
            alts = ' · '.join(str(c.get('name')) for c in cands[:3])
            msg = f"📍 “{query}” için saha listesinde eşleşme bulamadım."
            if alts:
                msg += f"\nEn yakın adaylar: {alts}"
            msg += ('\nSaha adını ya da kodu tam yazmayı dene:\n'
                    '"manavgat oymapınar konum" · "B07_V1642 konum"')
            return msg
        lines = [f"📍 KONUM — {str(chosen.get('saha') or '').strip()}"]
        place = ' / '.join(x for x in (str(chosen.get('il') or '').strip(),
                                       str(chosen.get('ilce') or '').strip(),
                                       str(chosen.get('mahalle') or '').strip()) if x)
        if place:
            lines.append(f'• {place}')
        lat, lon = station_coordinates(chosen.get('extra'))
        if lat and lon:
            lines.append(f'🗺 Google Maps: https://maps.google.com/?q={lat},{lon}')
        else:
            qtext = ' '.join(x for x in (str(chosen.get('saha') or ''), place) if x)
            lines.append('🗺 Google Maps (isimle arama): '
                         f'https://maps.google.com/?q={urllib.parse.quote(qtext, safe="")}')
        for lk in station_dcnms_links(chosen.get('extra'))[:3]:
            lines.append(f'🔗 DCNMS: {lk}')
        others = [c.get('name') for c in cands[1:3]
                  if telegram_bot.normalize_tr(c.get('name'))
                  != telegram_bot.normalize_tr(chosen.get('saha'))]
        if others:
            lines.append('Diğer eşleşen sahalar: ' + ' · '.join(str(o) for o in others))
        return '\n'.join(lines)

    # --- bot komut işleyicileri (bot thread'inde çalışır) ---

    def _telegram_handle_command(self, intent, text, chat_id):
        """Gelen komutu cevaba çevirir; her cevaba sohbet kimliği notu ekler."""
        kind = (intent or {}).get('intent')
        try:
            if kind == 'help':
                reply = telegram_bot.HELP_TEXT
            elif kind == 'status':
                reply = self._telegram_status_text()
            elif kind == 'mains':
                reply = self._telegram_mains_text(intent.get('il'))
            elif kind == 'planned':
                reply = self._telegram_planned_text(intent.get('il'), intent.get('tarih'),
                                                    intent.get('ilce'))
            elif kind == 'generators':
                reply = self._telegram_generators_text()
            elif kind == 'omc':
                reply = self._telegram_omc_text()
            elif kind == 'note':
                reply = self._telegram_note_reply(chat_id, intent.get('note_text') or text,
                                                  source='yazılı')
            elif kind == 'confirm':
                reply = self._telegram_note_confirm(chat_id, True)
            elif kind == 'cancel':
                reply = self._telegram_note_confirm(chat_id, False)
            elif kind == 'location':
                reply = self._telegram_location_text(intent.get('site_query') or text)
            else:
                reply = telegram_bot.UNKNOWN_TEXT
        except Exception as e:
            reply = f"⚠️ İşlem sırasında hata oluştu: {e}"
        return self._telegram_with_chat_note(reply, chat_id)

    def _telegram_status_text(self):
        st = self.telegram_bot_status()
        cache = getattr(self, '_tg_analyze_cache', None)
        age = ''
        if cache:
            age = f"{int(max(0.0, time.time() - cache[0]) // 60)} dk önce"
        lines = [
            "📊 BOT DURUMU",
            f"• Bot: {'çalışıyor' if st.get('running') else 'kapalı'}"
            + (f" (@{st.get('username')})" if st.get('username') else ""),
            f"• Komut: {st.get('handled', 0)} işlendi · {st.get('ignored', 0)} yok sayıldı · {st.get('errors', 0)} hata",
            f"• Saha listesi: {st.get('station_file') or 'seçilmemiş'}",
            f"• Son analiz: {age or 'yok (planlı kesinti sorgusu henüz yapılmadı)'}",
        ]
        voice = self.voice_note_status()
        stt = voice.get('stt') or {}
        lines.append(f"• Sesli not: {voice.get('received', 0)} alındı · "
                     f"{voice.get('written', 0)} yazıldı · {voice.get('pending', 0)} onay bekliyor")
        lines.append(f"• Whisper: {voice.get('model')} ({voice.get('language')})"
                     + ('' if stt.get('available') else ' — ⚠️ faster-whisper kurulu değil'))
        if st.get('last_error'):
            lines.append(f"• Son hata: {st.get('last_error')}")
        return '\n'.join(lines)

    def _bot_mains_data(self, ttl=45):
        """Mains alarmlarını (Chrome/OWS) kısa önbellekle getirir."""
        now = time.time()
        cache = getattr(self, '_tg_mains_cache', None)
        if cache and (now - cache[0]) < ttl:
            return cache[1]
        try:
            res = self.extract_chrome_ows_data(None)
        except Exception as e:
            res = {'success': False, 'error': str(e)}
        if not isinstance(res, dict):
            res = {'success': False, 'error': 'Beklenmeyen yanıt'}
        self._tg_mains_cache = (now, res)
        return res

    def _bot_analyze_snapshot(self, force=False, ttl=300):
        """Bot için analyze() sonucu (kısa önbellekli; ağ maliyeti düşük kalsın)."""
        now = time.time()
        cache = getattr(self, '_tg_analyze_cache', None)
        if cache and not force and (now - cache[0]) < ttl:
            return cache[1]
        if not (getattr(self, '_active_filepath', None) and os.path.exists(self._active_filepath)):
            return {'success': False,
                    'error': 'Saha listesi seçilmemiş (uygulamada 📂 Dosya Seç ile açılmalı).'}
        lock = getattr(self, '_tg_analyze_lock', None) or threading.Lock()
        self._tg_analyze_lock = lock
        with lock:
            cache = getattr(self, '_tg_analyze_cache', None)
            if cache and not force and (time.time() - cache[0]) < ttl:
                return cache[1]
            res = self.analyze()
        self._tg_analyze_cache = (time.time(), res)
        return res

    def _telegram_context(self):
        """Bot komutları için bilinen il/ilçe listeleri (saha Excel önbelleğinden, ağsız)."""
        for_bot = {'known_ils': [], 'known_districts': []}
        try:
            parsed = None
            cache = getattr(self, '_station_parse', None)
            if isinstance(cache, (tuple, list)) and len(cache) > 1:
                parsed = cache[1]
            if not parsed and getattr(self, '_active_filepath', None):
                parsed, _err = self._parse_station_excel(self._active_filepath)
            ils, districts = set(), set()
            for st in ((parsed or {}).get('station_list') or []):
                il = str(st.get('il') or '').strip()
                ilce = str(st.get('ilce') or '').strip()
                if il:
                    ils.add(il)
                if ilce:
                    districts.add(ilce)
            for_bot['known_ils'] = sorted(ils)
            for_bot['known_districts'] = sorted(districts)
        except Exception as e:
            logger.error("Telegram bağlam hatası", extra={"error": str(e)})
        return for_bot

    def _telegram_site_il_map(self):
        """Saha adı → il eşlemesi (son analiz önbelleğinden; ağ isteği yok)."""
        cache = getattr(self, '_tg_analyze_cache', None)
        data = (cache[1] if cache else None) or {}
        payload = (data.get('data') or {}) if isinstance(data, dict) else {}
        mapping = {}
        for st in (payload.get('stations') or []):
            if not isinstance(st, dict):
                continue
            key = telegram_bot.normalize_tr(st.get('saha'))
            if key:
                mapping.setdefault(key, telegram_bot.normalize_tr(st.get('il')))
        return mapping

    def _telegram_outage_notes(self):
        """Mains listesine not düşmek için: planlı kesinti/arıza (yalnız önbellek)."""
        cache = getattr(self, '_tg_analyze_cache', None)
        data = (cache[1] if cache else None) or {}
        payload = (data.get('data') or {}) if isinstance(data, dict) else {}
        notes = {}
        for rec in list(payload.get('matched') or []) + list(payload.get('activeMatched') or []):
            if not isinstance(rec, dict):
                continue
            key = telegram_bot.normalize_tr(rec.get('saha'))
            if not key:
                continue
            saat = str(rec.get('baslangic') or '').strip()
            neden = str(rec.get('neden') or '').strip()
            tip = '⚠️ Arıza' if rec.get('outage_no') or 'Arıza' in neden else '📅 Planlı kesinti'
            parts = [p for p in (saat, neden) if p]
            notes.setdefault(key, (tip + ' · ' + ' · '.join(parts)) if parts else tip)
        return notes

    def _telegram_mains_text(self, il=None):
        res = self._bot_mains_data()
        notes = self._telegram_outage_notes()
        if isinstance(res, dict) and res.get('success') and res.get('items'):
            il_map = self._telegram_site_il_map()
            if il and il_map:
                want = telegram_bot.normalize_tr(il)
                filtered = [it for it in res['items']
                            if il_map.get(telegram_bot.normalize_tr(it.get('name')), '') and
                            (il_map.get(telegram_bot.normalize_tr(it.get('name')), '').startswith(want)
                             or want.startswith(il_map.get(telegram_bot.normalize_tr(it.get('name')), '')))]
                res = dict(res)
                res['items'] = filtered
        return telegram_bot.format_mains_message(res, note_by_site=notes)

    def _telegram_site_province_map(self):
        """Saha adı → saha listesindeki gerçek il (ağsız, 10 dk önbellekli).

        Kayıtlardaki 'il' kesintiyi yayınlayan kurumun şehridir; aynı mahalle adı
        başka bir ilde de geçtiği için yanlış eşleşen sahalar olabiliyor. Bot il
        filtresinde bu harita esas alınır.
        """
        now = time.time()
        cache = getattr(self, '_tg_site_il_cache', None)
        if cache and (now - cache[0]) < 600:
            return cache[1]
        mapping = {}
        try:
            parsed = None
            st_cache = getattr(self, '_station_parse', None)
            if isinstance(st_cache, (tuple, list)) and len(st_cache) > 1:
                parsed = st_cache[1]
            if not parsed and getattr(self, '_active_filepath', None):
                parsed, _err = self._parse_station_excel(self._active_filepath)
            for st in ((parsed or {}).get('station_list') or []):
                name = telegram_bot.normalize_tr(st.get('saha'))
                il = (telegram_bot.canonical_province(st.get('il'))
                      or telegram_bot.normalize_tr(st.get('il')))
                if name and il:
                    mapping.setdefault(name, il)
        except Exception as e:
            logger.error("Telegram saha il haritası hatası", extra={"error": str(e)})
        self._tg_site_il_cache = (now, mapping)
        return mapping

    def _telegram_planned_text(self, il, tarih, ilce=None):
        if not il and not ilce and not tarih:
            return telegram_bot.UNKNOWN_TEXT
        if not tarih:
            tarih = datetime.now().strftime('%Y-%m-%d')      # il/ilçe verilip tarih verilmezse bugün
        data = self._bot_analyze_snapshot()
        if not data.get('success'):
            err = data.get('error') or 'analiz yapılamadı'
            return (f"⚠️ Planlı kesinti verisi alınamadı: {err}\n"
                    "İpucu: uygulamada saha listesi açık olmalı; kesintiler "
                    "AEDAŞ/MEDAŞ/OEDAŞ'tan çekilir (ilk sorgu ~5 sn).")
        filtered = telegram_bot.filter_planned_records(
            data.get('data') or {}, il=il, tarih=tarih, ilce=ilce,
            province_by_site=self._telegram_site_province_map())
        note = '' if il else 'İl belirtilmedi — tüm iller listeleniyor.'
        return telegram_bot.format_planned_message(il, tarih, filtered,
                                                   station_note=note, ilce=ilce)

    def _telegram_generators_text(self):
        gens = self._omc_cache.get('running_generators') or []
        if not gens and not self._omc_cache.get('all_records'):
            return ("⚠️ OMC raporu yüklenmemiş. Uygulamada OMC raporunu 📂 Seç ile "
                    "açınca çalışan jeneratörler bottan da görünür.")
        return telegram_bot.format_generators_message(gens)

    def _telegram_omc_text(self):
        records = self._omc_cache.get('all_records') or []
        if not records:
            return '⚠️ OMC raporu yüklenmemiş. Uygulamada OMC raporunu 📂 Seç ile açın.'
        return telegram_bot.format_omc_recent_message(records)
