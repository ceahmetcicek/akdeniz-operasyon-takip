# -*- coding: utf-8 -*-
"""Saha sekmesi (Main Topology): arama, hücre, aktive/deaktive."""

import json
import re
import requests
import time
import live_sources
import vdi_agent
from js_snippets import TOPO_CLIENT_JS
from site_ident import _REGION_PREFIX_RE, _STRONG_SITE_CODE_RE, normalize_tr


class TopoMixin:
    # ===== MAIN TOPOLOGY (Saha sekmesi: arama + canlı alarm + hücre listesi) =====
    TOPO_PAGE_URL = 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/Access_MainTopoTitle'
    TOPO_PARENT_CACHE_SEC = 600   # saha kimliği (resId/nativeId) 10 dk önbellekte kalır

    # ===== HÜCRE KADEMESİ (band) =====
    # Kullanıcı beyanı ve canlı `LST CELL` ile DOĞRULANDI (11.10.2026; A3776/A2993/A3010).
    # Hücre id'sinin ONLAR BASAMAĞI frekans katmanıdır:
    #   1 → 800 MHz (b20) · 3 → 1800 MHz (b3) · 5 → 2600 MHz (b7)
    #   7 → 900 MHz (b8)  · 8 → 2100 MHz (b1)   [kullanıcı tarafından da doğrulandı]
    #   5G → RAT 'NR*' (ya da adında 'nr' / id 30-60-90)
    #   geri kalan (tens 6=b28/700, GSM, UMTS) → 'diger'
    # Sahaya göre id'ler 14,15,16… / 34,35… / 74,75… / 84,85… diye sürebilir — onlar yeter.
    TOPO_BAND_TENS = {'1': '800', '3': '1800', '5': '2600', '7': '900', '8': '2100'}
    TOPO_BAND_ORDER = ('800', '900', '1800', '2100', '2600', '5g', 'diger')

    def _topo_find_tab(self):
        """Chrome'da (9222, sonra 9223) Main Topology sekmesini bulur.

        Eşleşme yalnızca URL üzerinden yapılır (maintopo / maintopology) — başka bir
        sekmenin (ör. Tüm Alarmlar) yanlışlıkla seçilmesini önler.
        """
        for pi, port in enumerate((9222, 9223)):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json", timeout=(1.5 if pi == 0 else 0.25))
                if r.status_code != 200:
                    continue
                for t in r.json():
                    if t.get('type') != 'page':
                        continue
                    url = (t.get('url') or '').lower()
                    if 'maintopo' in url or 'maintopology' in url:
                        return t
            except Exception:
                pass
        return None

    def _topo_eval(self, js, timeout=120, await_promise=True):
        """Main Topology sekmesinde JS çalıştırır ve JSON yanıtını sözlük döndürür.

        Önce Chrome/CDP denenir; sekme yoksa/yanıt alınamazsa ve VDI hedefi
        seçiliyse aynı işlem VDI ajanı üzerinden yapılır.
        """
        vdi_call = getattr(js, 'vdi', None)
        tab = self._topo_find_tab()
        cdp_error = ''
        if tab:
            ws = tab.get('webSocketDebuggerUrl')
            if ws:
                raw = None
                for _ in range(2):
                    raw = live_sources.cdp_evaluate_js(ws, js, timeout=timeout,
                                                       await_promise=await_promise)
                    if raw:
                        break
                    time.sleep(0.4)
                if raw:
                    try:
                        data = json.loads(raw)
                        if isinstance(data, dict):
                            data.setdefault('source', 'cdp')
                            return data
                        return {"ok": False, "source": "cdp",
                                "error": "Beklenmeyen topoloji yaniti.", "raw": str(raw)[:300]}
                    except Exception as e:
                        cdp_error = f"Topoloji yaniti cozulemedi: {e}"
                else:
                    cdp_error = ("Main Topology sayfasindan yanit alinamadi "
                                 "(CDP zaman asimi ya da bos yanit).")
            else:
                cdp_error = "Main Topology sekmesi WebSocket adresi alinamadi."
        else:
            cdp_error = ("Main Topology sekmesi bulunamadi. Chrome'da şu adresi açın: "
                         + self.TOPO_PAGE_URL)

        if vdi_call and vdi_agent.available():
            res = vdi_agent.call('topo', vdi_call.get('op'), vdi_call,
                                 timeout=max(30, int(timeout)))
            if not tab:
                res.setdefault('chrome_unavailable', True)
            if res.get('ok') or not tab:
                return res
            res.setdefault('cdp_error', cdp_error)
            return res
        return {"ok": False, "chrome_unavailable": not bool(tab), "error": cdp_error}

    @staticmethod
    def _topo_search_terms(raw):
        """Arama terimleri: önce metnin kendisi, sonra içindeki GÜÇLÜ SAHA KODLARI.

        Saha listesi Excel'i adı OSSFace'ten farklı yazar (ör. EN07_68521_B3016_…);
        kullanıcı ne yazarsa yazsın önce metin, sonuç yoksa kodlar denenir (V6825,
        A3788, 02548 …). Bölüm önekleri (EN07, GL42 …) kod sayılmaz.
        """
        terms = []
        raw = (raw or '').strip()
        if not raw:
            return terms
        terms.append(raw)
        norm = normalize_tr(raw)
        for t in re.findall(r'[A-Z0-9]+', norm):
            if t == norm or not (4 <= len(t) <= 10):
                continue
            if _REGION_PREFIX_RE.match(t):
                continue
            if _STRONG_SITE_CODE_RE.match(t) or re.match(r'^\d{5}$', t):
                if t not in terms:
                    terms.append(t)
        return terms[:6]

    @staticmethod
    def _topo_cell_band(rat, cell_id, name=''):
        """Hücreyi kademeye eşler: '800'|'900'|'1800'|'2100'|'2600'|'5g'|'diger'.

        Kademe yalnızca İKİ HANELİ LTE hücre id'lerinde (11,31,51…) onlar basamağından
        türetilir; GSM/UMTS id'leri (151, 1292, 13935…) ve NR dışı 3+ haneli id'ler 'diger'
        sayılır. Böylece GSM 1292 gibi id'ler yanlışlıkla 800'e düşmez.
        """
        rat_u = str(rat or '').strip().upper()
        cid = str(cell_id or '').strip()
        nm = str(name or '').lower()
        if rat_u.startswith('NR') or 'nr' in nm or cid in ('30', '60', '90'):
            return '5g'
        if rat_u.startswith('LTE') and re.fullmatch(r'\d{2}', cid):
            return TopoMixin.TOPO_BAND_TENS.get(cid[0], 'diger')
        return 'diger'

    def _topo_annotate_cells(self, res):
        """Sonuçtaki her hücreye `band` (kademe) etiketi ve `bandCounts` özeti ekler."""
        cells = res.get('cells')
        if not isinstance(cells, list):
            return res
        counts = {k: 0 for k in self.TOPO_BAND_ORDER}
        for c in cells:
            if not isinstance(c, dict):
                continue
            band = self._topo_cell_band(c.get('rat'), c.get('cellId'), c.get('name'))
            c['band'] = band
            counts[band] = counts.get(band, 0) + 1
        res['bandCounts'] = counts
        return res

    def _topo_build_js(self, op, keyword='', obj_id='', name='', children=None):
        """TOPO_CLIENT_JS şablonunu doldurur; VDI için yapısal çağrıyı taşır."""
        text = (TOPO_CLIENT_JS
                .replace('__OP__', json.dumps(op))
                .replace('__KEYWORD__', json.dumps(keyword or ''))
                .replace('__OBJ_ID__', json.dumps(str(obj_id or '')))
                .replace('__NAME__', json.dumps(name or '', ensure_ascii=False))
                .replace('__CHILDREN_JSON__', json.dumps(children or [], ensure_ascii=False)))
        return vdi_agent.JsCall(text, vdi={
            'op': op, 'keyword': keyword or '', 'objId': str(obj_id or ''),
            'name': name or '', 'children': children or [],
        })

    def _topo_children_cached(self, obj_id):
        """Saha kimliği (NE kendisi + RRU native/res id'leri) — 10 dk önbellekli.

        Alarm kapsamı bu kimliklerle kurulur; saha seçildikçe yeniden sorulmaz.
        """
        key = str(obj_id)
        ent = self._topo_children_cache.get(key)
        if ent and (time.time() - ent.get('ts', 0)) < self.TOPO_PARENT_CACHE_SEC:
            return ent.get('children') or []
        res = self._topo_eval(self._topo_build_js('children', obj_id=key), timeout=90)
        kids = res.get('children') if res.get('ok') else None
        if kids:
            self._topo_children_cache[key] = {"ts": time.time(), "children": kids}
            return kids
        return []

    def topo_status(self):
        """Main Topology sekmesi erişilebilir mi, oturum jetonu okunabiliyor mu?"""
        res = self._topo_eval(self._topo_build_js('status'), timeout=30)
        res['connect_url'] = self.TOPO_PAGE_URL
        res['success'] = bool(res.get('ok'))
        return res

    def topo_search(self, keyword):
        """Main Topology'de saha arar (type=ne) ve adayları döndürür.

        Dönen: {ok, success, term, tried:[{term,count}], amount, results:[{id,name,type,ipAddr}]}
        """
        terms = self._topo_search_terms(keyword)
        if not terms:
            return {"ok": False, "success": False, "error": "Arama kelimesi bos."}
        tried = []
        for t in terms:
            res = self._topo_eval(self._topo_build_js('search', keyword=t), timeout=90)
            if not res.get('ok'):
                res['success'] = False
                return res
            tried.append({"term": t, "count": len(res.get('results') or [])})
            if res.get('results'):
                res['success'] = True
                res['term'] = t
                res['tried'] = tried
                return res
        return {"ok": True, "success": True, "results": [], "amount": 0, "term": None, "tried": tried,
                "note": "Bu metinle saha bulunamadi."}

    def topo_site(self, obj_id, name=''):
        """Sahaya bağlanır: kimlik + canlı alarmlar + hücre listesi.

        Dönen: {ok, success, site:{objId,name,nativeNe,resId,neNumber,rruCount},
                children:[{objId,nativeId,resId}], alarms:[…], alarmTotal, cells:[…]}
        Alarm satırlarında `cleared` alanı clear durumunu verir (frontend yeşil/kırmızı boyar).
        """
        if not obj_id:
            return {"ok": False, "success": False, "error": "Saha objId belirtilmedi."}
        children = self._topo_children_cached(obj_id)
        res = self._topo_eval(self._topo_build_js('site', obj_id=str(obj_id), name=name or '',
                                                  children=children), timeout=150)
        self._topo_cache_from_result(obj_id, res)
        self._topo_annotate_cells(res)
        res['success'] = bool(res.get('ok'))
        return res

    def topo_alarms(self, obj_id, name=''):
        """Yalnız canlı alarmları yeniler (hücre listesi sorulmaz; kimlik önbellekten)."""
        if not obj_id:
            return {"ok": False, "success": False, "error": "Saha objId belirtilmedi."}
        children = self._topo_children_cached(obj_id)
        res = self._topo_eval(self._topo_build_js('alarms', obj_id=str(obj_id), name=name or '',
                                                  children=children), timeout=150)
        self._topo_cache_from_result(obj_id, res)
        res['success'] = bool(res.get('ok'))
        return res

    # Deaktive komutu: RAT önekleri → (MML komutu, parametre anahtarı). Anahtarlar canlı MML
    # komut ağacından (`paraNames`) alındı: `DEA CELL`→`LOCALCELLID`, `DEA NRCELL`→`NRCELLID`.
    # GSM (`DEA GCELL`) / UMTS (`DEA UCELL`) BSC/RNC bağlamı istediği için kapsam dışı.
    TOPO_DEA_BY_RAT = (('LTE', 'DEA CELL', 'LOCALCELLID'), ('NR', 'DEA NRCELL', 'NRCELLID'))
    # Yeniden AKTİVE etme komutu: parametre anahtarları DEA ile aynıdır (`ACT CELL`→`LOCALCELLID`,
    # `ACT NRCELL`→`NRCELLID`); canlı MML komut ağacında (`paraNames`) doğrulandı.
    TOPO_ACT_BY_RAT = (('LTE', 'ACT CELL', 'LOCALCELLID'), ('NR', 'ACT NRCELL', 'NRCELLID'))

    # GSM hücresi BSC komutudur; parametre anahtarları canlı MML komut ağacından (`paraNames`)
    # DOĞRULANDI: `DEA GCELL` / `ACT GCELL` → `IDTYPE` + `CELLID` (bkz. HANDOFF §6.1.1).
    # Kullanıcı isteği: "gsmlere galiba hiç dokunmuyor … bir tanesi hariç tüm celler
    # deaktif edilebiliyor" → GSM artık kapatılıp açılabiliyor. (UMTS `UCELL` LOGICRNCID
    # ister; hücre DN'inde RNC bilgisi olmadığı için kapsam dışı kalır.)
    TOPO_BSC_BY_RAT = (('GSM', 'DEA GCELL', 'ACT GCELL'),)

    @classmethod
    def _cell_cmd_spec(cls, cell, kind):
        """Hücre için MML komutu + hedef NE üretir; desteklenmiyorsa None.

        kind: 'dea' (kapat) | 'act' (aç).
        Dönen: {'ne','cmdName','command','rat','cellId','cellDn'} (LTE/NR/GSM).
        """
        cell = cell or {}
        dn = str(cell.get('cellDn') or '')
        m = re.match(r'(NE=\d+)', dn)
        cid = str(cell.get('cellId') or '').strip()
        if not m or not re.fullmatch(r'\d+', cid):
            return None
        rat_u = str(cell.get('rat') or '').strip().upper()
        for prefix, cmd_name, key in (cls.TOPO_DEA_BY_RAT if kind == 'dea' else cls.TOPO_ACT_BY_RAT):
            if rat_u.startswith(prefix):
                return {'ne': m.group(1), 'cmdName': cmd_name,
                        'command': '%s: %s=%s;' % (cmd_name, key, cid),
                        'rat': cell.get('rat') or '', 'cellId': cid, 'cellDn': dn}
        for prefix, dea_name, act_name in cls.TOPO_BSC_BY_RAT:
            if rat_u.startswith(prefix):
                cmd_name = dea_name if kind == 'dea' else act_name
                return {'ne': m.group(1), 'cmdName': cmd_name,
                        'command': '%s: IDTYPE=BYID, CELLID=%s;' % (cmd_name, cid),
                        'rat': cell.get('rat') or '', 'cellId': cid, 'cellDn': dn}
        return None

    @classmethod
    def _act_command_for_cell(cls, cell):
        """Hücre için MML AKTİVE komutu + hedef NE üretir; desteklenmiyorsa None."""
        return cls._cell_cmd_spec(cell, 'act')

    @classmethod
    def _dea_command_for_cell(cls, cell):
        """Hücre için MML deaktive komutu + hedef NE üretir; desteklenmiyorsa None."""
        return cls._cell_cmd_spec(cell, 'dea')

    def topo_deactivate(self, cells, dry=False):
        """Verilen hücreleri MML ile deaktive eder (LTE → `DEA CELL`, NR → `DEA NRCELL`).

        cells: [{rat, cellId, cellDn, name}, …]
        dry=True → komut ÇALIŞTIRILMAZ; planlanan komutlar + ön kontrol (yetki / yüksek risk).
        Dönen: {success, dry, count, commands:[{ne,cellDn,rat,cellId,command}], skipped:[…]}
        """
        items, commands, skipped = [], [], []
        for c in (cells or []):
            spec = self._dea_command_for_cell(c)
            if not spec:
                skipped.append({'rat': (c or {}).get('rat'), 'cellId': (c or {}).get('cellId'),
                                'reason': 'Desteklenmeyen RAT (LTE/NR/GSM)'})
                continue
            items.append({'site': spec['cellDn'] or spec['ne'], 'ne': spec['ne'],
                          'name': spec['cellDn'] or spec['ne'], 'cmd': spec['command'],
                          'rat': spec['rat'], 'cellId': spec['cellId']})
            commands.append({'ne': spec['ne'], 'cellDn': spec['cellDn'], 'rat': spec['rat'],
                             'cellId': spec['cellId'], 'command': spec['command']})
        if not items:
            return {"success": False, "error": "Deaktive edilecek uygun hücre yok (LTE/NR/GSM desteklenir).",
                    "commands": [], "skipped": skipped}

        if dry:
            res = self._mml_eval(self._mml_build_js('run', items=items[:25], command='', dry=True), timeout=180)
            return {"success": bool(res.get('ok')), "dry": True, "count": len(items),
                    "commands": commands, "skipped": skipped, "verifiers": res.get('verifiers'),
                    "right": res.get('right'), "highRisk": res.get('highRisk'),
                    "error": res.get('error')}

        res = self.mml_run(items, '')
        rows = res.get('results') or []
        return {"success": bool(res.get('success')), "dry": False, "count": len(items),
                "commands": commands, "skipped": skipped, "results": rows,
                "cells": self._dea_per_cell(items, rows, bool(res.get('success'))),
                "okCount": sum(1 for r in rows if r.get('itemStatus') == 4),
                "highRisk": res.get('highRisk'), "error": res.get('error')}

    def topo_activate(self, cells, dry=False):
        """Verilen hücreleri MML ile yeniden AKTİVE eder (LTE → `ACT CELL`, NR → `ACT NRCELL`).

        `topo_deactivate`'in tersi. cells: [{rat, cellId, cellDn, name}, …]
        dry=True → komut ÇALIŞTIRILMAZ; planlanan komutlar + ön kontrol (yetki / yüksek risk).
        """
        items, commands, skipped = [], [], []
        for c in (cells or []):
            spec = self._act_command_for_cell(c)
            if not spec:
                skipped.append({'rat': (c or {}).get('rat'), 'cellId': (c or {}).get('cellId'),
                                'reason': 'Desteklenmeyen RAT (LTE/NR/GSM)'})
                continue
            items.append({'site': spec['cellDn'] or spec['ne'], 'ne': spec['ne'],
                          'name': spec['cellDn'] or spec['ne'], 'cmd': spec['command'],
                          'rat': spec['rat'], 'cellId': spec['cellId']})
            commands.append({'ne': spec['ne'], 'cellDn': spec['cellDn'], 'rat': spec['rat'],
                             'cellId': spec['cellId'], 'command': spec['command']})
        if not items:
            return {"success": False, "error": "Aktive edilecek uygun hücre yok (LTE/NR/GSM desteklenir).",
                    "commands": [], "skipped": skipped}

        if dry:
            res = self._mml_eval(self._mml_build_js('run', items=items[:25], command='', dry=True), timeout=180)
            return {"success": bool(res.get('ok')), "dry": True, "count": len(items),
                    "commands": commands, "skipped": skipped, "verifiers": res.get('verifiers'),
                    "right": res.get('right'), "highRisk": res.get('highRisk'),
                    "error": res.get('error')}

        res = self.mml_run(items, '')
        rows = res.get('results') or []
        return {"success": bool(res.get('success')), "dry": False, "count": len(items),
                "commands": commands, "skipped": skipped, "results": rows,
                "cells": self._dea_per_cell(items, rows, bool(res.get('success'))),
                "okCount": sum(1 for r in rows if r.get('itemStatus') == 4),
                "highRisk": res.get('highRisk'), "error": res.get('error')}

    @staticmethod
    def _dea_per_cell(items, rows, overall_ok):
        """MML satırlarını hücre bazına indirger (arayüz 'Kilitli Sahalar' kaydı için).

        MML satırlarında `site` alanı hücrenin DN'idir; bu yüzden DN ile eşleştirilir.
        Eşleşme bulunamazsa (sayfa satırı eksik dönmüşse) komutun bütün sonucu kullanılır.
        Dönen: [{ne, cellDn, rat, cellId, ok, status, detail}, …] — `items` sırası korunur.
        """
        by_dn = {}
        for r in (rows or []):
            if isinstance(r, dict) and r.get('site'):
                by_dn[str(r['site'])] = r
        out = []
        for it in (items or []):
            row = by_dn.get(str(it.get('site') or ''))
            status = row.get('itemStatus') if isinstance(row, dict) else None
            ok = (status == 4) if status is not None else bool(overall_ok)
            out.append({"ne": it.get('ne'), "cellDn": it.get('site'), "rat": it.get('rat'),
                        "cellId": it.get('cellId'), "ok": ok, "status": status,
                        "detail": (row or {}).get('result') if isinstance(row, dict) else None})
        return out

    def _topo_cache_from_result(self, obj_id, res):
        """Yanıttaki çocuk listesini (varsa) sonuç objId'siyle önbelleğe alır.

        Alt nesne seçilip asıl sahaya yönlendirildiğinde (retargetNe) önbelleğin doğru
        anahtarla dolmasını sağlar; böylece sonraki yenilemeler hızlı olur.
        """
        kids = res.get('kids')
        if not kids:
            return
        site = res.get('site') or {}
        key = str(site.get('objId') or obj_id)
        self._topo_children_cache[key] = {"ts": time.time(), "children": kids}
