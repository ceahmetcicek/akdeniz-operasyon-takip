# -*- coding: utf-8 -*-
"""Harita sekmesi: saha koordinatları + Chrome'daki Arvento ekipleri.

Saha katmanı arayüzde **mevcut saha listesinden** üretilir (koordinatlar saha
kaydının `extra` alanından `extractCoordinates` ile okunur) — burada ağdan bir
şey çekilmez. Bu modül yalnız **ekipleri (araçları)** okur:

* Arvento Web (`web.arvento.com`) Chrome'da açık ve giriş yapılmış olmalıdır.
* Sayfanın kendi oturumu kullanılır: ayrı kullanıcı/şifre saklanmaz.
* Veri, sayfadaki `GlobalDeviceManager.devices` listesinden CDP ile JSON'a
  çevrilir (`Runtime.evaluate`), yani Arvento'ya ek istek atılmaz.

Arvento sekmesi yoksa ya da sayfa henüz hazır değilse açık hata mesajı döner;
haritadaki saha katmanı bu durumdan etkilenmez (ekipler boş kalır).
"""

from __future__ import annotations

import json
import math
import time

import requests

import live_sources
import outage_areas
import logging_config

logger = logging_config.get_logger(__name__)

# Haritada yalnız hizmet verilen 6 ildeki ekipler gösterilir; Ege/İstanbul gibi
# uzak bölgelerdeki araçlar kullanıcı için anlamsız gürültüdür.
ALLOWED_IL = ('ANTALYA', 'BURDUR', 'ISPARTA', 'KONYA', 'KARAMAN', 'AFYONKARAHISAR')


def _il_key(value):
    """İl adını karşılaştırılabilir anahtara çevirir (Türkçe harf duyarsız)."""
    s = str(value or '')
    for a, b in (('İ', 'I'), ('ı', 'i'), ('Ş', 'S'), ('ş', 's'), ('Ğ', 'G'), ('ğ', 'g'),
                 ('Ü', 'U'), ('ü', 'u'), ('Ö', 'O'), ('ö', 'o'), ('Ç', 'C'), ('ç', 'c')):
        s = s.replace(a, b)
    s = ''.join(ch for ch in s.upper() if 'A' <= ch <= 'Z')
    return 'AFYONKARAHISAR' if s.startswith('AFYON') else s


def is_allowed_il(value):
    """Araç 6 hizmet ilinde mi? İl boşsa **atılmaz** (konum bilinmiyor)."""
    key = _il_key(value)
    return (not key) or key in ALLOWED_IL


# Gerçek yol rotası: OSRM genel servisi (API anahtarı gerekmez). Manuel tıklama
# başına tek istek gider; sonuç 10 dk bellek içi önbellekte tutulur. Kurum içi
# OSRM/Valhalla kullanılacaksa yalnız bu adres değiştirilir.
OSRM_ROUTE_URL = ('https://router.project-osrm.org/route/v1/driving/'
                  '{lon1:.6f},{lat1:.6f};{lon2:.6f},{lat2:.6f}')
_ROUTE_CACHE_TTL = 600
_ROUTE_CACHE_MAX = 200
_ROUTE_CACHE = {}

# Arvento sekmesinde çalıştırılan JS: cihaz listesini sade bir JSON'a indirger.
# Alan adları Arvento'nun kendi modelinden (LICENSEPLATE, LATITUDE, SPEED...).
_ARVENTO_DEVICES_JS = r"""
(() => {
  const G = window.GlobalDeviceManager;
  const D = G && G.devices;
  if (!D) return JSON.stringify({ ok: false, reason: 'GlobalDeviceManager bulunamadı (sayfa hazır değil).' });
  const obj = D._object || D;
  const keys = Object.keys(obj || {});
  const vehicles = [];
  keys.forEach(k => {
    const d = obj[k] || {};
    const lat = parseFloat(d.LATITUDE);
    const lon = parseFloat(d.LONGITUDE);
    if (!isFinite(lat) || !isFinite(lon) || (lat === 0 && lon === 0)) return;
    vehicles.push({
      id: String(d.NODE || k),
      plaka: String(d.LICENSEPLATE || '').trim(),
      sofor: String(d.DRIVER || '').trim(),
      grup: String(d.NODEGROUPS || '').trim(),
      arac: String(d.VEHICLECLASS || '').trim(),
      hiz: Number(d.SPEED || 0),
      kontak: Number(d.IGNITION || 0) > 0,
      adres: String(d.ADDRESS || '').trim(),
      il: String(d.CITY || '').trim(),
      ilce: String(d.TOWN || '').trim(),
      lat: lat,
      lon: lon,
      paketYasi: Number(d.PACKAGEAGE || 0)
    });
  });
  return JSON.stringify({ ok: true, total: keys.length, count: vehicles.length, vehicles: vehicles });
})()
"""


def parse_arvento_devices(raw):
    """Arvento CDP çıktısını araç listesine çevirir.

    Dönüş: `(vehicles | None, hata | None)`. Konumu olmayan cihazlar atlanır;
    bu yüzden `total` (Arvento'daki cihaz sayısı) ile `count` farklı olabilir.
    """
    if not raw:
        return None, 'Arvento sekmesinden veri okunamadı (sayfa hazır değil olabilir).'
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None, 'Arvento yanıtı çözümlenemedi.'
    if isinstance(data, str):          # CDP bazen JSON'u string içinde döndürür
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None, 'Arvento yanıtı çözümlenemedi.'
    if not isinstance(data, dict):
        return None, 'Arvento yanıtı beklenen biçimde değil.'
    if not data.get('ok'):
        return None, data.get('reason') or 'Arvento cihaz listesi okunamadı.'

    vehicles = []
    for v in (data.get('vehicles') or []):
        if not isinstance(v, dict):
            continue
        try:
            lat = float(v.get('lat'))
            lon = float(v.get('lon'))
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        if lat == 0 and lon == 0:
            continue
        try:
            hiz = float(v.get('hiz') or 0)
        except (TypeError, ValueError):
            hiz = 0.0
        sofor = str(v.get('sofor') or '').strip()
        grup = str(v.get('grup') or '').strip()
        il = str(v.get('il') or '').strip()
        if not is_allowed_il(il):
            continue                      # Ege/İstanbul vb. uzak ekipler haritaya girmez
        vehicles.append({
            'id': str(v.get('id') or ''),
            'plaka': str(v.get('plaka') or '').strip(),
            'sofor': sofor,
            'grup': grup,
            # Haritada plaka değil SAHA EKİBİ adı gösterilir: sürücü (ALİ KABA,
            # TAYFUN DURAN …), sürücü boşsa grup adı.
            'ekip': sofor or grup,
            'arac': str(v.get('arac') or '').strip(),
            'hiz': round(hiz, 1),
            'kontak': bool(v.get('kontak')),
            'adres': str(v.get('adres') or '').strip(),
            'il': il,
            'ilce': str(v.get('ilce') or '').strip(),
            'lat': round(lat, 7),
            'lon': round(lon, 7),
        })
    return vehicles, None


def parse_osrm_route(data):
    """OSRM `route/v1/driving` yanıtını sade rotaya çevirir.

    Dönen: `(rota | None, hata | None)`. Geometri `[[lat, lon], ...]` olarak
    döner; OSRM GeoJSON'u `[lon, lat]` verir. Ağ kullanmaz (test edilebilir).
    """
    if not isinstance(data, dict):
        return None, 'OSRM yanıtı çözümlenemedi.'
    if data.get('code') != 'Ok':
        return None, 'Yol rotası bulunamadı (%s).' % (data.get('code') or 'bilinmeyen')
    routes = data.get('routes') or []
    if not routes:
        return None, 'Yol rotası bulunamadı.'
    route = routes[0] or {}
    try:
        distance = float(route.get('distance'))
        duration = float(route.get('duration'))
    except (TypeError, ValueError):
        return None, 'OSRM mesafe/süre bilgisi eksik.'
    coords = ((route.get('geometry') or {}).get('coordinates') or [])
    geometry = []
    for pair in coords:
        try:
            lon = float(pair[0])
            lat = float(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if (math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            geometry.append([round(lat, 6), round(lon, 6)])
    if len(geometry) < 2:
        return None, 'Yol geometrisi alınamadı.'
    return {'distance_m': round(distance, 1),
            'duration_s': round(duration, 1),
            'geometry': geometry}, None


class MapMixin:
    """Harita sekmesinin köprü yöntemleri (Arvento ekip konumları)."""

    def map_vehicles(self):
        """Chrome'daki Arvento sekmesinden ekip (araç) konumlarını okur."""
        try:
            chrome_ok, tabs = self._live_chrome_tabs()
            if not chrome_ok:
                return {'success': False,
                        'error': "Chrome açık değil. '🚀 Chrome'u Aç & Bağlan' ile açıp Arvento'ya giriş yapın."}
            tab = next((t for t in (tabs or [])
                        if 'arvento' in (str(t.get('url') or '')).lower()), None)
            if not tab:
                return {'success': False,
                        'error': "Chrome'da Arvento sekmesi yok — web.arvento.com'u açıp giriş yapın."}
            ws = tab.get('webSocketDebuggerUrl')
            if not ws:
                return {'success': False, 'error': 'Arvento sekmesinin CDP adresi alınamadı.'}

            raw = live_sources.cdp_evaluate_js(ws, _ARVENTO_DEVICES_JS, timeout=8)
            vehicles, err = parse_arvento_devices(raw)
            if err:
                return {'success': False, 'error': err}
            return {
                'success': True,
                'vehicles': vehicles,
                'count': len(vehicles),
                'source': 'Arvento (%s)' % (tab.get('title') or 'web.arvento.com'),
            }
        except Exception as e:
            logger.error('map_vehicles error', extra={'error': str(e)})
            return {'success': False, 'error': 'Arvento okunamadı: %s' % e}

    def map_outage_areas(self, areas):
        """Kesinti bölgelerinin (mahalle) sınırları — "⚡ Bölgeler" görünümü.

        Önbellekte olanlar hemen döner; eksikler arka planda Nominatim'den (≤1 istek/sn)
        çekilir, `pending` > 0 iken arayüz birkaç saniyede bir yeniden sorar.
        """
        try:
            items = [a for a in (areas or []) if isinstance(a, dict)]
            items = ([a for a in items if a.get('tur') == 'ariza'] +
                     [a for a in items if a.get('tur') != 'ariza'][:outage_areas.MAX_AREAS])
            found, pending = outage_areas.geocoder().lookup(items)
            shapes = {}
            missing = 0
            for gkey, e in found.items():
                if e.get('miss'):
                    missing += 1
                    continue
                shapes[gkey] = {'geojson': e.get('geojson'), 'lat': e.get('lat'),
                                'lon': e.get('lon'), 'approx': bool(e.get('approx'))}
            return {'success': True, 'shapes': shapes, 'pending': pending, 'missing': missing}
        except Exception as e:
            logger.error('map_outage_areas error', extra={'error': str(e)})
            return {'success': False, 'error': 'Bölge sınırları alınamadı: %s' % e}

    def map_route(self, team_lat, team_lon, site_lat, site_lon):
        """İki nokta arasında **gerçek sürüş rotası** (OSRM).

        Dönen: `success`, `distance_m`, `duration_s`, `geometry` (`[[lat,lon],…]`),
        `profile='driving'`, `source='OSRM'`. Aynı koordinat çifti 10 dk
        önbellekten döner. OSRM erişilemezse `success=False` ve açıklama döner;
        kuşbakışı mesafe ile sessizce ikame edilmez.
        """
        try:
            vals = [float(team_lat), float(team_lon), float(site_lat), float(site_lon)]
            lat1, lon1, lat2, lon2 = vals
            if not all(math.isfinite(v) for v in vals):
                raise ValueError('koordinat geçersiz')
            if abs(lat1) > 90 or abs(lat2) > 90 or abs(lon1) > 180 or abs(lon2) > 180:
                raise ValueError('koordinat aralığı geçersiz')
            if (lat1 == 0 and lon1 == 0) or (lat2 == 0 and lon2 == 0):
                raise ValueError('koordinat boş')

            key = tuple(round(v, 5) for v in vals)
            now = time.time()
            cached = _ROUTE_CACHE.get(key)
            if cached and (now - cached[0]) < _ROUTE_CACHE_TTL:
                out = dict(cached[1])
                out['cached'] = True
                return out

            url = OSRM_ROUTE_URL.format(lon1=lon1, lat1=lat1, lon2=lon2, lat2=lat2)
            resp = requests.get(
                url,
                params={'overview': 'full', 'geometries': 'geojson',
                        'steps': 'false', 'alternatives': 'false'},
                timeout=(4, 12),
                headers={'User-Agent': 'KesintiTakip/13 (+OSRM)'},
            )
            if resp.status_code != 200:
                return {'success': False,
                        'error': 'Yol rotası servisi HTTP %s döndü.' % resp.status_code}
            parsed, err = parse_osrm_route(resp.json())
            if err:
                return {'success': False, 'error': err}
            out = {'success': True, 'profile': 'driving', 'source': 'OSRM'}
            out.update(parsed)
            _ROUTE_CACHE[key] = (now, out)
            if len(_ROUTE_CACHE) > _ROUTE_CACHE_MAX:
                oldest = min(_ROUTE_CACHE, key=lambda k: _ROUTE_CACHE[k][0])
                _ROUTE_CACHE.pop(oldest, None)
            return out
        except Exception as e:
            logger.error('map_route error', extra={'error': str(e)})
            return {'success': False, 'error': 'Yol rotası alınamadı: %s' % e}

    def notify_potential_entry(self, team, site, minutes=5, distance_m=0):
        """Potansiyel giriş tespitinde Windows masaüstü bildirimi gönderir.

        Eşik/tekrar kontrolü arayüzdeki dwell state'inde yapılır; bu yöntem
        yalnız yeni bir olay için bir kez çağrılır. Bildirim başarısız olsa da
        uygulama akışı durmaz (sonuç `success=False` döner).
        """
        team = str(team or '').strip()
        site = str(site or '').strip()
        if not team or not site:
            return {'success': False, 'error': 'Ekip ve saha adı gerekli.'}
        try:
            mins = max(1, int(round(float(minutes))))
        except (TypeError, ValueError):
            mins = 5
        try:
            dist = max(0, int(round(float(distance_m))))
        except (TypeError, ValueError):
            dist = 0
        try:
            from plyer import notification as plyer_notification
            plyer_notification.notify(
                title='🚪 Potansiyel Giriş',
                message='%s · %s\nSahanın %d m yakınında %d dk duruyor.' % (team, site, dist, mins),
                app_name='Kesinti Takip',
                timeout=12,
            )
            return {'success': True, 'team': team, 'site': site}
        except Exception as e:
            logger.error('potansiyel giriş bildirimi gönderilemedi', extra={'error': str(e)})
            return {'success': False, 'error': str(e)}
