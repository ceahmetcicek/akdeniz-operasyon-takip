# -*- coding: utf-8 -*-
"""Kod tazeliği, canlı kaynak göstergesi, kullanıcı ayarları."""

import json
import os
import time
import live_sources
from code_fresh import code_freshness
from live_sources import CDP_PORTS, MML_CONNECT_URL, _cdp_wait, live_history_note, live_history_report, live_sources_connected, live_sources_summary
from app_paths import APP_DIR
import logging_config
logger = logging_config.get_logger(__name__)


class AppMixin:
    # ===== ARAYÜZ AYARLARININ KALICI SAKLANMASI =====
    # Sekme sırası/görünürlüğü, sütun seçimleri, sütun sırası/genişlikleri, canlı yenileme
    # aralığı, Tüm Alarmlar adresi gibi tercihler tarayıcı localStorage'ında tutulur; fakat
    # WebView önbelleği temizlenirse kaybolur. Bu yüzden aynı anahtarların diskteki JSON
    # yedeği de tutulur ve açılışta geri yüklenir.

    def _get_user_settings_file(self):
        return os.path.join(APP_DIR, 'user_settings.json')

    @staticmethod
    def _clean_user_settings(data):
        """Yalnız arayüz tercih anahtarlarını (user* / omc_*) ve metin değerleri al."""
        out = {}
        if isinstance(data, dict):
            for k, v in data.items():
                k = str(k)
                if k.startswith(('user', 'omc_')) and isinstance(v, str):
                    out[k] = v
        return out

    # pywebview gizli modda açılır: localStorage her açılışta boştur ve ayarlar köprü hazır
    # olunca diskten geri gelir. Görünüm tercihleri (userUi*) o ana kadar okunamazsa tema
    # açılışta bir an varsayılan renkte görünür. Bu yüzden index.html'in yanına küçük bir
    # `ui_prefs.js` yazılır; <head> içindeki theme.js ilk boyamadan önce onu okur.
    # (Kök klasörde, src/ dışında: kod tazeliği izlemesine girmez.)
    UI_PREFS_FILE = 'ui_prefs.js'

    def _write_ui_prefs_js(self, settings=None):
        html_dir = getattr(self, '_html_dir', None)
        if not html_dir:
            return False
        try:
            if settings is None:
                settings = json.loads(self.get_user_settings() or '{}')
            prefs = {k: v for k, v in (settings or {}).items()
                     if str(k).startswith('userUi') and isinstance(v, str) and len(v) <= 32}
            body = json.dumps(prefs, ensure_ascii=False).replace('</', '<\\/')
            text = ('// Otomatik üretilir (api_app._write_ui_prefs_js) — elle düzenlemeyin.\n'
                    'window.__UI_PREFS = ' + body + ';\n')
            path = os.path.join(html_dir, self.UI_PREFS_FILE)
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    if f.read() == text:
                        return True          # değişmediyse diske dokunma
            except OSError:
                pass
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(text)
            os.replace(tmp, path)
            return True
        except Exception as e:
            logger.warning("ui_prefs.js yazılamadı", extra={"error": str(e)})
            return False

    def get_code_freshness(self):
        """Bu pencere ESKİ kodu mu çalıştırıyor?

        Pencere açılışında alınan kaynak dosya anlık görüntüsü ile diskteki hâli
        karşılaştırılır. `stale: True` ise kod açılıştan sonra değişmiş demektir;
        arayüz durum satırında uyarı gösterip KesintiTakip.vbs ile yeniden
        başlatmayı önerir. Değişen dosya yoksa `stale: False`.
        """
        try:
            info = code_freshness()
            if info['stale'] and not getattr(self, '_code_stale_logged', False):
                self._code_stale_logged = True
                logger.warning(
                    "pencere eski kodu çalıştırıyor (kaynak dosyalar açılıştan sonra değişti)",
                    extra={"dosyalar": ", ".join(c['path'] for c in info['changed'])})
            return info
        except Exception as e:
            logger.error("get_code_freshness error", extra={"error": str(e)})
            return {'stale': False, 'changed': [], 'checked': 0, 'started': '',
                    'error': str(e)}

    def live_sources_status(self):
        """Canlı kaynaklar (Chrome CDP · OSSFace sekmeleri · MML sayfası) bağlı mı?

        Arayüzün SAĞ ÜSTÜNDEKİ gösterge bunu kullanır: `connected` True ise yeşil
        "● Canlı kaynak bağlı" yanar; değilse `summary` + `hint` ile ne yapılacağı
        yazılır. Yoklama `live_sources_probe()` ile yapılır (port 9222, sonra 9223)
        ve health_check.py §5 aynı yoklamayı kullanır.
        """
        try:
            info = live_sources.live_sources_probe()
            info['connected'] = live_sources_connected(info)
            info['summary'] = live_sources_summary(info)
            info['hint'] = '' if info['connected'] else live_sources.live_sources_hint(info)
            # Geçmiş: geçişleri kaydet (kopma → masaüstü bildirimi, arka planda)
            try:
                rec = live_history_note(info)
                if rec.get('notify'):
                    live_sources._live_dispatch_notify(info, rec)
            except Exception as e:
                logger.error('canlı kaynak geçmişi kaydedilemedi', extra={'error': str(e)})
            info['history'] = live_history_report()
            info['historyLine'] = info['history']['line']
            info['success'] = True
            if not info['connected'] and not getattr(self, '_live_off_logged', False):
                self._live_off_logged = True
                logger.info('canlı kaynaklar bağlı değil', extra={'ozet': info['summary']})
            elif info['connected']:
                self._live_off_logged = False
            return info
        except Exception as e:
            logger.error('live_sources_status error', extra={'error': str(e)})
            return {'success': False, 'connected': False, 'summary': '', 'hint': '',
                    'error': str(e)}

    @staticmethod
    def _live_connect_payload(info, steps, already, started=0.0):
        """`live_sources_connect` yanıtını göstergeyi doğrudan boyayacak biçimde üretir.

        `live_sources_status` ile AYNI alanlar (connected/summary/hint) döner; böylece
        arayüz tek bir boyama yolu (`liveStatusPaint`) kullanır. Ek olarak yapılan işler
        `steps` içinde adım adım, süre `elapsed` içinde bulunur. `success` yalnız
        "deneme hatasız yürüdü" demektir — bağlantı için `connected`'a bakılır.
        """
        out = dict(info or {})
        out['connected'] = live_sources_connected(out)
        out['summary'] = live_sources_summary(out)
        out['hint'] = '' if out['connected'] else live_sources.live_sources_hint(out)
        out['steps'] = list(steps or [])
        out['already'] = bool(already)
        out['elapsed'] = round(time.time() - started, 1) if started else 0.0
        out['success'] = not out.get('connect_error')
        out['history'] = live_history_report()
        out['historyLine'] = out['history']['line']
        return out

    def live_sources_connect(self):
        """Göstergeye tıklanınca: Chrome'u debug portuyla açıp MML Command sekmesini hazırlar.

        Adımlar (dönen `steps` içinde görünür):
          1. Chrome debug portu kapalıysa Chrome `--remote-debugging-port=9222` ve
             doğrudan MML Command adresiyle açılır ("🚀 Chrome'u Aç & Bağlan" ile aynı yol).
          2. Debug portu yanıt verene kadar beklenir (Chrome yeni başlarken gecikebilir).
          3. MML Command sekmesi yoksa CDP `/json/new` ile açılır ve sekme görünene
             kadar beklenir.
          4. Son durum yoklanır; dönen sözlük göstergeyi doğrudan boyar.

        Oturum (giriş) gerektiren durum burada ÇÖZÜLEMEZ: hangi sekmede giriş
        yapılacağı `hint` ile söylenir. Bağlantı sonradan gelirse arayüz kısa
        aralıklarla yoklayıp göstergeyi kendiliğinden YEŞİLE çevirir.
        """
        started = time.time()
        steps = []
        try:
            info = live_sources.live_sources_probe()
            if live_sources_connected(info):
                steps.append('Zaten bağlı — yapılacak iş yok.')
                return self._live_connect_payload(info, steps, True, started)

            # 1-2) Chrome (debug portu) kapalıysa aç ve portu bekle
            if not info.get('chrome'):
                res = self.launch_chrome_debug(MML_CONNECT_URL)
                if not res.get('success'):
                    steps.append('Chrome açılamadı: ' + str(res.get('error') or 'bilinmeyen hata'))
                    info['connect_error'] = True
                    info['error'] = str(res.get('error') or 'Chrome başlatılamadı.')
                    logger.error('canlı kaynak bağlama: Chrome açılamadı',
                                 extra={'error': info['error']})
                    return self._live_connect_payload(info, steps, False, started)
                steps.append('Chrome debug portuyla açıldı — MML Command adresiyle.')
                info = _cdp_wait(live_sources.CDP_LAUNCH_WAIT, 'chrome', live_sources.CDP_LAUNCH_STEP)
                if not info.get('chrome'):
                    steps.append('Debug portu %d sn içinde yanıt vermedi.' % int(live_sources.CDP_LAUNCH_WAIT))
                    info['connect_error'] = True
                    info['error'] = ('Chrome açıldı ama debug portu dinlemiyor. Aynı profil '
                                     '("User Data Debug") ile çalışan başka bir Chrome olabilir; '
                                     'tüm Chrome pencerelerini kapatıp tekrar deneyin.')
                    logger.error('canlı kaynak bağlama: port açılmadı',
                                 extra={'error': info['error']})
                    return self._live_connect_payload(info, steps, False, started)
                steps.append('Debug portu hazır (CDP %s).' % info.get('port'))

            # 3) MML Command sekmesi yoksa aç ve görünmesini bekle
            if not info.get('mml'):
                tab = live_sources._cdp_new_tab(info.get('port') or CDP_PORTS[0], MML_CONNECT_URL)
                if tab is None:
                    steps.append('MML Command sekmesi CDP ile açılamadı '
                                 '(tarayıcı yeni sekme ucunu reddetti).')
                else:
                    steps.append('MML Command sekmesi açıldı.')
                    info = _cdp_wait(live_sources.CDP_TAB_WAIT, 'mml', live_sources.CDP_TAB_STEP)

            # 4) Son durum (+ geçmiş: bağlanma sayılır, kopma olursa bildirim)
            final = live_sources.live_sources_probe()
            try:
                rec = live_history_note(final)
                if rec.get('notify'):
                    live_sources._live_dispatch_notify(final, rec)
            except Exception as e:
                logger.error('canlı kaynak geçmişi kaydedilemedi', extra={'error': str(e)})
            if live_sources_connected(final):
                steps.append('Bağlantı kuruldu.')
            elif final.get('mmlLogin'):
                steps.append('MML sekmesi giriş sayfasında — Chrome\'da oturum açılması gerekiyor.')
            elif not final.get('mml'):
                steps.append('MML Command sekmesi henüz görünmedi.')
            payload = self._live_connect_payload(final, steps, False, started)
            logger.info('canlı kaynak bağlama denemesi',
                        extra={'ozet': payload['summary'], 'bagli': payload['connected'],
                               'adim': ' | '.join(steps), 'sure': payload['elapsed']})
            return payload
        except Exception as e:
            logger.error('live_sources_connect error', extra={'error': str(e)})
            return {'success': False, 'connected': False, 'summary': '', 'hint': '',
                    'steps': steps, 'already': False, 'error': str(e)}

    def get_user_settings(self):
        """Diskteki arayüz ayarlarını JSON metni olarak döndürür (yoksa '{}')."""
        try:
            path = self._get_user_settings_file()
            if not os.path.exists(path):
                return '{}'
            with open(path, 'r', encoding='utf-8') as f:
                raw = f.read().strip()
            if not raw:
                return '{}'
            return json.dumps(self._clean_user_settings(json.loads(raw)), ensure_ascii=False)
        except Exception as e:
            logger.error("get_user_settings error", extra={"error": str(e)})
            return '{}'

    def set_user_settings(self, data):
        """Arayüz ayarlarını diske yazar (data: JSON metni ya da sözlük)."""
        try:
            parsed = json.loads(data or '{}') if isinstance(data, str) else (data or {})
            if not isinstance(parsed, dict):
                return {'success': False, 'error': 'Geçersiz ayar verisi.'}
            clean = self._clean_user_settings(parsed)
            path = self._get_user_settings_file()
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(clean, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
            self._write_ui_prefs_js(clean)      # bir sonraki açılışta tema ilk karede doğru gelsin
            return {'success': True, 'count': len(clean)}
        except Exception as e:
            logger.error("set_user_settings error", extra={"error": str(e)})
            return {'success': False, 'error': str(e)}
