# -*- coding: utf-8 -*-
"""Citrix VDI arka plan köprüsü — pywebview API yüzeyi.

Arayüzdeki ``vdi_*`` çağrıları buradan geçer. Ağır işler ``vdi_bridge``
modülünde; bu dosya yalnızca JSON'a uygun sonuç ve hata çevirisi yapar.
"""

import base64
import time

import logging_config
import vdi_agent
import vdi_bridge

logger = logging_config.get_logger(__name__)


class VdiMixin:
    # ----- durum / pencere seçimi -----
    def vdi_status(self):
        try:
            return vdi_bridge.status()
        except Exception as e:
            logger.error("VDI durumu okunamadı", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_list_windows(self):
        try:
            st = vdi_bridge.status()
            return st
        except Exception as e:
            logger.error("VDI pencereleri listelenemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_select_window(self, hwnd):
        try:
            return {'success': True, **vdi_bridge.set_target(hwnd)}
        except Exception as e:
            logger.error("VDI hedefi seçilemedi", extra={"hwnd": hwnd,
                                                          "error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    # ----- canlı önizleme -----
    def vdi_frame(self, max_width=1280, quality=65):
        """Seçili VDI penceresinden JPEG karesi (base64) döndürür."""
        hwnd = vdi_bridge.get_target_hwnd()
        if not hwnd:
            return {'success': False, 'error': 'Henüz bir VDI penceresi seçilmedi.',
                    'target_missing': True}
        try:
            data, meta = vdi_bridge.capture_jpeg(hwnd, max_width=max_width,
                                                 quality=quality, cache_ms=250)
            return {'success': True, 'image': base64.b64encode(data).decode('ascii'),
                    'mime': 'image/jpeg', 'ts': time.time(), **meta}
        except Exception as e:
            logger.warning("VDI karesi alınamadı", extra={"hwnd": hwnd,
                                                          "error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    # ----- gizle / göster -----
    def vdi_hide(self):
        try:
            return vdi_bridge.hide_window()
        except Exception as e:
            logger.warning("VDI gizlenemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_show(self):
        try:
            return vdi_bridge.show_window()
        except Exception as e:
            logger.warning("VDI gösterilemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_restore_all(self):
        try:
            n = vdi_bridge.restore_all_hidden()
            return {'success': True, 'restored': n}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    # ----- teşhis / test -----
    def vdi_selftest(self):
        try:
            return vdi_bridge.selftest()
        except Exception as e:
            logger.warning("VDI öz testi başarısız", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_send_text(self, text, enter=False, allow_foreground=False, delay=0.003):
        """Test/teşhis için arka plan metin gönderimi."""
        try:
            return vdi_bridge.send_text(text, enter=bool(enter),
                                        allow_foreground=bool(allow_foreground),
                                        delay=float(delay))
        except Exception as e:
            logger.warning("VDI metin gönderilemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_send_key(self, key, ctrl=False, shift=False, alt=False,
                     allow_foreground=False):
        try:
            return vdi_bridge.send_key(key, ctrl=bool(ctrl), shift=bool(shift),
                                       alt=bool(alt),
                                       allow_foreground=bool(allow_foreground))
        except Exception as e:
            logger.warning("VDI tuş gönderilemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_click(self, x, y, button='left', double=False, allow_foreground=False):
        try:
            return vdi_bridge.click_image(x, y, button=button, double=bool(double),
                                          allow_foreground=bool(allow_foreground))
        except Exception as e:
            logger.warning("VDI tıklaması gönderilemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    # ----- veri kanalı (ajan + ekran ızgarası) -----
    def vdi_agent_status(self):
        try:
            return vdi_agent.status()
        except Exception as e:
            logger.warning("VDI ajan durumu okunamadı", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_agent_install(self, attempts=2, allow_foreground=False):
        """Ajanı VDI konsoluna yazar (uzun sürebilir: ~20-40 sn)."""
        try:
            return vdi_agent.install(attempts=int(attempts or 1),
                                     allow_foreground=bool(allow_foreground))
        except Exception as e:
            logger.warning("VDI ajanı kurulamadı", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def vdi_agent_ping(self, timeout=15):
        try:
            return vdi_agent.ping(timeout=float(timeout or 15))
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def vdi_set_console_point(self, rx, ry):
        try:
            return vdi_agent.set_console_point(rx, ry)
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def vdi_echo(self, text='VDI veri testi — Türkçe ğüşiöç 0123456789', timeout=60):
        """Ajanla gidiş-dönüş veri testi (kayıpsızlık doğrulaması)."""
        try:
            return vdi_agent.echo(text, timeout=float(timeout or 60))
        except Exception as e:
            logger.warning("VDI veri testi başarısız", extra={"error": f"{type(e).__name__}: {e}"})
            return {'ok': False, 'error': str(e)}

    def vdi_echo_bulk(self, n=12000, seed=7, timeout=120):
        """Çok kareli aktarım testi (ajan büyük metni kendisi üretir)."""
        try:
            return vdi_agent.echo_bulk(int(n or 12000), int(seed or 7),
                                       timeout=float(timeout or 120))
        except Exception as e:
            logger.warning("VDI toplu veri testi başarısız", extra={"error": f"{type(e).__name__}: {e}"})
            return {'ok': False, 'error': str(e)}

    def vdi_mml_call(self, op, opts=None, timeout=120):
        """Test/teşhis: MML ajan çağrısını doğrudan çalıştırır."""
        try:
            return vdi_agent.mml(op, **(opts or {}))
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def vdi_topo_call(self, op, opts=None, timeout=120):
        try:
            return vdi_agent.topo(op, **(opts or {}))
        except Exception as e:
            return {'ok': False, 'error': str(e)}
