# -*- coding: utf-8 -*-
"""RTN sekmesi uçları."""

from datetime import datetime
import json
import os
import requests
import shutil
import live_sources
import rtn
from rtn import RTN_ALARM_READ_JS, RTN_ALARM_SCAN_JS, RTN_ALARM_VIEWS, RTN_LINK_CMD, RTN_LINK_JS, RTN_ROOT_SUBNET, RTN_SNAPSHOT_DEFAULT, RTN_SNAPSHOT_JS, _rtn_links_path, _rtn_region_name, _rtn_region_subnet, _rtn_topo_path, rtn_match_kasalar, rtn_parse_snapshot, rtn_read_links


class RtnMixin:
    def rtn_overview(self):
        """🛰️ RTN sekmesi verisi: yerel anlık görüntü + mevcut saha listesiyle eşleştirme.

        NMS'e HİÇ istek atmaz (RTN portalı oturumunu düşürmemek için); yalnız disk
        okur. Anlık görüntü önceliği: RTN_SNAPSHOT_FILE ortam değişkeni →
        bench/rtn_nes_demo.json.
        """
        path = os.environ.get('RTN_SNAPSHOT_FILE') or RTN_SNAPSHOT_DEFAULT
        if not path or not os.path.exists(path):
            return {"success": False, "path": path,
                    "error": "RTN anlık görüntüsü bulunamadı: %s" % path}
        try:
            snap = rtn_parse_snapshot(path)
        except Exception as e:
            return {"success": False, "path": path,
                    "error": "RTN anlık görüntüsü okunamadı: %s" % e}

        stations = []
        station_source = ""
        filepath = (getattr(self, '_active_filepath', None)
                    or getattr(self, '_last_station_excel', None) or '')
        if filepath and os.path.exists(filepath):
            parsed, err = self._parse_station_excel(filepath)
            if parsed:
                stations = parsed.get("station_list") or []
                station_source = parsed.get("filename") or os.path.basename(filepath)

        res = rtn_match_kasalar(snap['kasalar'], stations)
        return {
            "success": True,
            "snapshot_file": os.path.basename(path),
            "snapshot_at": datetime.fromtimestamp(
                os.path.getmtime(path)).strftime('%Y-%m-%d %H:%M'),
            "total": snap['total'],
            "children": snap.get('children'),
            "aborted": snap.get('aborted'),
            # KAPSAM: anlık görüntü hangi bölgenin alt ağından üretilmiş?
            # Varsayılan dosyada AKDENIZ(ANTALYA); kapsamsız (eski) dosyalarda boş kalır.
            "bolge": snap.get('bolge') or _rtn_region_name(),
            "root": snap.get('root') or '',
            "kapsam": snap.get('kapsam') or 'akdeniz',
            "station_source": station_source,
            "station_count": len(stations),
            "ozet": res["ozet"],
            "kasalar": res["kasalar"],
            "links": rtn_read_links(),
        }

    # --- 🛰️ RTN anlık görüntüsünü tazeleme (yalnız kanıtlanmış uçlar, 401'de DUR) -------
    RTN_TAB_MARK = 'indexforwebswing'
    # Aynı Chrome'da ATN portalı (192.0.2.30) da `indexforwebswing` işaretli URL
    # taşıyor; RTN işleri YALNIZ 0.2.20 sekmesinde çalışsın, yanlış NMS'e istek gitmesin.
    RTN_HOST_MARK = '192.0.2.20'

    def _rtn_find_tab(self):
        """Chrome'da (9222, sonra 9223) 0.2.20 webswing sekmesini bulur.

        Eşleşme URL üzerinden: `indexforwebswing` + ana makine `192.0.2.20`.
        (0.2.30 = ATN portalı aynı yol işaretini taşır — ASLA seçilmez.) Giriş
        sayfası da seçilmez.
        """
        for pi, port in enumerate((9222, 9223)):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json",
                                 timeout=(1.5 if pi == 0 else 0.25))
                if r.status_code != 200:
                    continue
                for t in r.json():
                    if t.get('type') != 'page':
                        continue
                    url = (t.get('url') or '').lower()
                    if (self.RTN_TAB_MARK in url and self.RTN_HOST_MARK in url
                            and 'login' not in url):
                        return t
            except Exception:
                pass
        return None

    def rtn_refresh_snapshot(self, dry_run=False, kapsam='akdeniz'):
        """0.2.20'teki RTN kasalarını YENİDEN okur ve anlık görüntüyü tazeler.

        KAPSAM: varsayılan `akdeniz` → yalnız **AKDENIZ(ANTALYA)** alt ağının (objId
        2849681) NE çocukları okunur (3.792 kasa). `kapsam='tum'` → eski davranış,
        tüm Türkiye kökü (objId 102, 10.001 çocuk). Kapsam adı ve kök objId dosyaya
        yazılır ki arayüz hangi bölgenin gösterildiğini yazsın.

        Tek seferlik okuma: sekmenin kendi bağlamında (çerez hazır) çalışır; yalnız
        kanıtlanmış güvenli uçlar kullanılır (query.children.ne.info + phyinvmgrservice).
        **401/403 görülürse hemen durulur ve mevcut dosya DEĞİŞTİRİLMEZ** — yetkisiz
        çağrı kullanıcıyı giriş sayfasına attığı için dosyayı bozmak daha kötü olurdu.

        dry_run=True: yalnız ilk 2 istek yapılır (deneme), dosya yazılmaz.
        """
        kapsam = (kapsam or 'akdeniz').strip().lower()
        if kapsam == 'tum':
            root, bolge = RTN_ROOT_SUBNET, 'TÜM TÜRKİYE'
        else:
            kapsam, root, bolge = 'akdeniz', _rtn_region_subnet(), _rtn_region_name()
        tab = self._rtn_find_tab()
        if not tab:
            return {"success": False, "chrome_unavailable": True,
                    "error": "0.2.20 RTN sekmesi Chrome'da bulunamadı "
                             "(webswing/indexforwebswing sekmesini açın)."}
        ws = tab.get('webSocketDebuggerUrl')
        if not ws:
            return {"success": False, "error": "RTN sekmesinin WebSocket adresi alınamadı."}
        js = (RTN_SNAPSHOT_JS
              .replace('__DRY__', 'true' if dry_run else 'false')
              .replace('__ROOT__', root))
        try:
            raw = live_sources.cdp_evaluate_js(ws, js, timeout=280, await_promise=True)
        except Exception as e:
            return {"success": False, "error": "RTN sekmesinde komut çalıştırılamadı: %s" % e}
        if not raw:
            return {"success": False,
                    "error": "RTN sekmesinden yanıt alınamadı (CDP zaman aşımı ya da "
                             "sayfa yanıt vermiyor)."}
        try:
            data = json.loads(raw)
        except Exception as e:
            return {"success": False, "error": "RTN yanıtı çözülemedi: %s" % e,
                    "raw": str(raw)[:300]}
        if not isinstance(data, dict):
            return {"success": False, "error": "Beklenmeyen RTN yanıtı.", "raw": str(raw)[:300]}
        if data.get('err'):
            return {"success": False, "error": str(data['err']),
                    "requests": data.get('requests')}
        if data.get('aborted'):
            return {"success": False, "aborted": True,
                    "error": "OTURUM RİSKİ: %s — istek durduruldu, mevcut dosya DEĞİŞTİRİLMEDİ."
                             % data['aborted'],
                    "requests": data.get('requests'),
                    "lastStatus": data.get('lastStatus')}
        names = [str(n) for n in (data.get('names') or [])]
        if dry_run:
            return {"success": True, "dry_run": True, "total": data.get('total'),
                    "okunan": len(names), "chunks": data.get('chunks'),
                    "requests": data.get('requests'), "lastStatus": data.get('lastStatus'),
                    "kapsam": kapsam, "bolge": bolge, "root": root,
                    "ornek": names[:2]}
        if not names:
            return {"success": False,
                    "error": "RTN okuması boş döndü — dosya değiştirilmedi."}
        path = os.environ.get('RTN_SNAPSHOT_FILE') or RTN_SNAPSHOT_DEFAULT
        payload = {"total": data.get('total') or len(names),
                   "chunks": data.get('chunks'),
                   "names": names,
                   "aborted": None,
                   "kaynak": "0.2.20 canlı okuma",
                   "bolge": bolge, "root": root, "kapsam": kapsam,
                   "cekim": datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
        yedek = ''
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            # Önce yedek (tek dosya, döner), sonra atomik yazma
            if os.path.exists(path):
                try:
                    shutil.copyfile(path, rtn.RTN_SNAPSHOT_BACKUP)
                    yedek = os.path.basename(rtn.RTN_SNAPSHOT_BACKUP)
                except Exception:
                    yedek = ''
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception as e:
            return {"success": False, "error": "Anlık görüntü yazılamadı: %s" % e,
                    "okunan": len(names)}
        return {"success": True, "snapshot_file": os.path.basename(path),
                "snapshot_path": path, "total": payload["total"],
                "okunan": len(names), "chunks": data.get('chunks'),
                "requests": data.get('requests'), "yedek": yedek,
                "kapsam": kapsam, "bolge": bolge, "root": root,
                "cekim": payload["cekim"]}

    def rtn_fetch_links(self, sample_condition=''):
        """⛔ 17.10.2026 — ÇALIŞTIRMAYIN: doğrudan `type=link` çağrısı 0.2.20'te 401
        döndürüp kullanıcının oturumunu düşürdü (login sayfasına atıldı; iki kez yaşandı).
        Bu metot, PASİF yöntem (topoloji sayfasının kendi isteğini yakala + aynısını
        tekrarla) hazırlanana kadar yalnız referans olarak duruyor; UI düğmesi kapatıldı.

        Aşağıdaki davranış korunuyor:
        Önce boş koşulla (tüm linkler), sonuç boşsa `sample_condition` ile bir örnek denenir.

        401/403 görürse hemen durur, dosya yazmaz. Başarılıysa ham yanıtı
        bench/rtn_links_demo.json dosyasına yazar (grafik çevrimdışı da kullanabilsin).
        """
        tab = self._rtn_find_tab()
        if not tab:
            return {"success": False, "chrome_unavailable": True,
                    "error": "0.2.20 RTN sekmesi Chrome'da bulunamadı "
                             "(webswing sekmesini açıp giriş yapın)."}
        ws = tab.get('webSocketDebuggerUrl')
        if not ws:
            return {"success": False, "error": "RTN sekmesinin WebSocket adresi alınamadı."}
        js = (RTN_LINK_JS
              .replace('__CMD__', "'%s'" % RTN_LINK_CMD)
              .replace('__COND0__', "''")
              .replace('__COND1__', ("'%s'" % sample_condition) if sample_condition else "''"))
        try:
            raw = live_sources.cdp_evaluate_js(ws, js, timeout=120, await_promise=True)
        except Exception as e:
            return {"success": False, "error": "RTN sekmesinde komut çalıştırılamadı: %s" % e}
        if not raw:
            return {"success": False, "error": "RTN sekmesinden yanıt alınamadı."}
        try:
            data = json.loads(raw)
        except Exception as e:
            return {"success": False, "error": "RTN link yanıtı çözülemedi: %s" % e,
                    "raw": str(raw)[:300]}
        if not isinstance(data, dict):
            return {"success": False, "error": "Beklenmeyen RTN link yanıtı."}
        if data.get('err'):
            return {"success": False, "error": str(data['err'])}
        if data.get('aborted'):
            return {"success": False, "aborted": True,
                    "error": "OTURUM RİSKİ: %s — istek durduruldu." % data['aborted']}
        links = data.get('links') or []
        kosullar = data.get('kosullar') or []
        ilk = kosullar[0] if kosullar else {}
        res = {"success": True, "komut": RTN_LINK_CMD, "kosullar": kosullar,
               "link_sayisi": len(links), "amountLink": ilk.get('amountLink'),
               "hataKodu": ilk.get('hataKodu'), "ornekLink": data.get('ornekLink')}
        if not links:
            res["success"] = False
            res["error"] = ("Komut yanıt verdi ama link dönmedi (%s). "
                            "Bölge/koşul gerekiyor olabilir." % (ilk.get('hataKodu') or 'bos sonuc'))
            return res
        path = _rtn_links_path()
        try:
            payload = {"komut": RTN_LINK_CMD,
                       "cekim": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                       "kosullar": kosullar, "links": links}
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
            res["kayit"] = os.path.basename(path)
        except Exception as e:
            res["kayit_hatasi"] = str(e)
        return res

    # --- 🚨 RTN canlı alarm görünümleri (Tüm Alarmlar · Temp · EAS) ---------------
    # Okuma TAMAMEN PASİFTİR: sayfanın kendi 1103/1099 isteği yakalanır ve aynısı
    # yalnız `from/to` büyütülerek tekrarlanır (bkz. rtn.RTN_ALARM_READ_JS).
    # NMS'e YENİ komut gönderilmez; bilinmeyen komut 401'e (oturum düşmesi) yol açıyor.
    def _rtn_alarm_tabs(self):
        """Chrome'daki TÜM 0.2.20 webswing sekmelerini döndürür (önce 9222, sonra 9223).

        Üç görünüm 3 AYRI sekmede açık olabildiği için `_rtn_find_tab`'dan farklı
        olarak liste döner; hangi sekmenin hangi görünüm olduğu şablon adıyla
        (`_rtn_alarm_find`) bulunur. Ana makine şartı var: yalnız `192.0.2.20`
        (ATN portalı 0.2.30 aynı yol işaretini taşır — ASLA dahil edilmez).
        Giriş sayfası da seçilmez.
        """
        out = []
        for pi, port in enumerate((9222, 9223)):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json",
                                 timeout=(1.5 if pi == 0 else 0.25))
                if r.status_code != 200:
                    continue
                for t in r.json():
                    if t.get('type') != 'page':
                        continue
                    url = (t.get('url') or '').lower()
                    if (self.RTN_TAB_MARK in url and self.RTN_HOST_MARK in url
                            and 'login' not in url):
                        out.append(t)
            except Exception:
                pass
        return out

    def _rtn_alarm_find(self, kind):
        """Şablonu eşleşen görünümün sekmesini bulur → (tab, tpl) ya da (None, '')."""
        spec = RTN_ALARM_VIEWS.get(kind)
        if not spec:
            return None, ''
        match = spec['match'].upper()
        for t in self._rtn_alarm_tabs():
            ws = t.get('webSocketDebuggerUrl')
            if not ws:
                continue
            try:
                raw = live_sources.cdp_evaluate_js(ws, RTN_ALARM_SCAN_JS, timeout=8)
            except Exception:
                continue
            if not raw:
                continue
            try:
                tpls = json.loads(raw)
            except Exception:
                continue
            for tp in (tpls or []):
                if tp and match in str(tp).upper():
                    return t, str(tp)
        return None, ''

    def rtn_alarms_read(self, kind):
        """Bir RTN alarm görünümünü (alarm/temp/eas) CANLI okur — pasif yöntem.

        Sayfanın kendi 1103 (alarm listesi) ya da 1099 (yoklama) isteği yakalanır;
        aynısı aynı uç ve başlıklarla, yalnız `from/to` büyütülerek tekrarlanır.
        401/403 görülürse hemen durulur (oturum güvenliği).
        """
        kind = (kind or 'alarm').strip().lower()
        spec = RTN_ALARM_VIEWS.get(kind)
        if not spec:
            return {"success": False, "error": "Bilinmeyen görünüm: %s" % kind}
        t0 = datetime.now()
        tabs = self._rtn_alarm_tabs()
        if not tabs:
            return {"success": False, "chrome_unavailable": True, "kind": kind,
                    "error": "0.2.20 sekmesi Chrome'da bulunamadı — Chrome'da NMS "
                             "sekmesini açın (indexforwebswing)."}
        tab, tpl = self._rtn_alarm_find(kind)
        if not tab:
            return {"success": False, "view_not_found": True, "kind": kind,
                    "label": spec['label'],
                    "error": "“%s” şablonlu Common_Alarm görünümü Chrome'da bulunamadı — "
                             "NMS'te bu görünümü açın." % spec['label']}
        ws = tab.get('webSocketDebuggerUrl')
        js = (RTN_ALARM_READ_JS
              .replace('__MATCH__', spec['match'].upper())
              .replace('__WAIT__', '15000'))
        try:
            raw = live_sources.cdp_evaluate_js(ws, js, timeout=60, await_promise=True)
        except Exception as e:
            return {"success": False, "kind": kind,
                    "error": "RTN alarm okuması çalıştırılamadı: %s" % e}
        if not raw:
            return {"success": False, "kind": kind,
                    "error": "RTN sekmesinden yanıt alınamadı (CDP zaman aşımı)."}
        try:
            data = json.loads(raw)
        except Exception as e:
            return {"success": False, "kind": kind,
                    "error": "RTN alarm yanıtı çözülemedi: %s" % e,
                    "raw": str(raw)[:300]}
        if not isinstance(data, dict):
            return {"success": False, "kind": kind, "error": "Beklenmeyen RTN alarm yanıtı."}
        if data.get('err'):
            err = str(data['err'])
            msgs = {
                'gorunum-bulunamadi': "“%s” görünümü bu sekmede yok." % spec['label'],
                'veri-bekleniyor': "Sayfanın kendi alarm isteği bekleniyor (görünüm yeni "
                                   "yüklenmiş olabilir) — birkaç saniye sonra yeniden deneyin.",
                'oturum-dustu': "NMS oturumu düşmüş görünüyor (HTTP %s) — sayfada yeniden "
                                "giriş yapın." % data.get('http'),
            }
            return {"success": False, "kind": kind, "label": spec['label'],
                    "error": msgs.get(err, "RTN alarm okuma hatası: %s" % err),
                    "detail": data}
        items = data.get('items') or []
        return {"success": True, "kind": kind, "label": spec['label'],
                "tpl": data.get('tpl') or tpl,
                "total": data.get('total') or len(items),
                "count": len(items), "via": data.get('via'),
                "http": data.get('http'), "waited_ms": data.get('waited'),
                "sure_sn": round((datetime.now() - t0).total_seconds(), 1),
                "items": items}

    # --- 🗺️ RTN Main Topology (pasif yakalanan bölge grafiği — yalnız disk) -------
    def rtn_topology(self):
        """RTN Main Topology: kasa–kasa link grafiği + saha ağacı + dış uçlar.

        Veri, Chrome'daki 0.2.20 topoloji sekmesinde kullanıcı ağaç/canvas
        gezerken PASİF kancayla yakalanan sayfanın KENDİ yanıtlarından
        derlenmiştir (araçlar: `_probe_rtn_full.py` yakalama,
        `_capc_to_catalog.py` katalog, `_capc_to_region.py` bölge seti).
        Bu uç NMS'e HİÇ istek atmaz; yalnız `bench/rtn_topo_region.json` okur.
        """
        path = _rtn_topo_path()
        if not path or not os.path.exists(path):
            return {"success": False, "path": path,
                    "error": "Topoloji verisi bulunamadı: %s (pasif yakalama ile "
                             "üretilir)" % path}
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except Exception as e:
            return {"success": False, "path": path,
                    "error": "Topoloji verisi okunamadı: %s" % e}
        return {"success": True,
                "kaynak": data.get('kaynak'),
                "olusturma": data.get('olusturma'),
                "bolge": data.get('bolge'),
                "ozet": data.get('ozet'),
                "tip_ad": data.get('tip_ad'),
                "sahalar": data.get('sahalar'),
                "nodes": data.get('nodes'),
                "links": data.get('links'),
                "ext": data.get('ext'),
                "file": os.path.basename(path)}
