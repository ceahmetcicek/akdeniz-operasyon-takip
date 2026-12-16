# -*- coding: utf-8 -*-
"""MML komut ve voltaj okuma."""

import json
import re
import requests
import time
import live_sources
import vdi_agent
from js_snippets import MML_CLIENT_JS
from site_ident import site_identity_keys


class MmlMixin:
    # ===== MML COMMAND (sahaya komut koşma) =====
    # Detaylar için MML_CLIENT_JS'e bakın. Kullanıcı Chrome'da MML Command sayfasını açık
    # tutar; uygulama sayfaya kanca enjekte edip MML REST API'si üzerinden saha arar ve
    # komutları çalıştırır.
    MML_HOOK_VER = 6
    MML_ROARAND_FALLBACK = '0171adc2e386b89a8980b0badc5e8395484f1b9a22d7c996'
    MML_PAGE_URL = 'https://192.0.2.10:31943/ossfacewebsite/index.html#Access/Access_MML_Command'

    def _mml_find_tab(self):
        """Chrome'da (9222, sonra 9223) MML Command sekmesini bulur.

        Eşleşme, yanlış sekmeyi kapmamak için önce URL üzerinden (mml_command / omc/mml)
        yapılır; bulunamazsa başlığında 'mml' geçen ilk sayfa yedek olarak kullanılır.
        """
        fallback = None
        for pi, port in enumerate((9222, 9223)):
            try:
                r = requests.get(f"http://127.0.0.1:{port}/json", timeout=(1.5 if pi == 0 else 0.25))
                if r.status_code != 200:
                    continue
                for t in r.json():
                    if t.get('type') != 'page':
                        continue
                    url = (t.get('url') or '').lower()
                    title = (t.get('title') or '').lower()
                    if 'mml_command' in url or '/omc/mml/' in url:
                        return t
                    if fallback is None and 'mml' in title:
                        fallback = t
            except Exception:
                pass
        return fallback

    def _mml_eval(self, js, timeout=120, await_promise=True):
        """MML sekmesinde JS çalıştırır ve JSON yanıtını sözlük olarak döndürür.

        Önce Chrome/CDP denenir. CDP sekmesi yoksa ya da yanıt alınamazsa ve bir
        VDI hedefi seçiliyse aynı işlem VDI ajanı üzerinden yapılır (ikincil
        kaynak). Dönen sözlükte ``source`` alanı kaynağı belirtir.
        """
        vdi_call = getattr(js, 'vdi', None)
        tab = self._mml_find_tab()
        if tab:
            ws = tab.get('webSocketDebuggerUrl')
            if ws:
                raw = None
                for attempt in range(2):
                    raw = live_sources.cdp_evaluate_js(ws, js, timeout=timeout,
                                                       await_promise=await_promise)
                    if raw:
                        break
                    time.sleep(0.4)
                if raw:
                    try:
                        data = json.loads(raw)
                    except Exception as e:
                        cdp_error = f"MML yaniti cozulemedi: {e}"
                    else:
                        if isinstance(data, dict):
                            data.setdefault('source', 'cdp')
                            return data
                        return {"ok": False, "source": "cdp",
                                "error": "Beklenmeyen MML yaniti.", "raw": str(raw)[:300]}
                else:
                    cdp_error = "MML sayfasindan yanit alinamadi (CDP zaman asimi ya da bos yanit)."
            else:
                cdp_error = "MML sekmesi WebSocket adresi alinamadi."
        else:
            cdp_error = ("MML Command sekmesi bulunamadi. Chrome'da şu adresi açın: "
                         + self.MML_PAGE_URL)

        if vdi_call and vdi_agent.available():
            res = vdi_agent.call('mml', vdi_call.get('op'), vdi_call,
                                 timeout=max(30, int(timeout)))
            if not tab:
                res.setdefault('chrome_unavailable', True)
            if res.get('ok') or not tab:
                return res
            # VDI de başarısız olduysa CDP hatasını da ekle.
            res.setdefault('cdp_error', cdp_error)
            return res
        return {"ok": False, "chrome_unavailable": not bool(tab), "error": cdp_error}

    @staticmethod
    def _mml_normalize_command(command):
        """'DSP UPEU' → 'DSP UPEU:;' biçimine getirir (MML sözdizimi)."""
        cmd = (command or '').strip()
        if not cmd:
            return ''
        if ':' not in cmd:
            return cmd + ':;'
        if not cmd.endswith(';'):
            cmd = cmd.rstrip() + ';'
        return cmd

    def _mml_build_js(self, op, keyword='', items=None, command='', cmdname='', ne='', refresh=False, dry=False, names=None):
        """MML_CLIENT_JS şablonunu doldurur; VDI için yapısal çağrıyı da taşır."""
        text = (MML_CLIENT_JS
                .replace('__OP__', json.dumps(op))
                .replace('__DRY__', 'true' if dry else 'false')
                .replace('__NAMES__', json.dumps(names or [], ensure_ascii=False))
                .replace('__KEYWORD__', json.dumps(keyword or ''))
                .replace('__ITEMS__', json.dumps(items or [], ensure_ascii=False))
                .replace('__CMD__', json.dumps(command or ''))
                .replace('__CMDNAME__', json.dumps(cmdname or ''))
                .replace('__NE__', json.dumps(ne or ''))
                .replace('__REFRESH__', 'true' if refresh else 'false')
                .replace('__ROARAND__', json.dumps(self.MML_ROARAND_FALLBACK))
                .replace('__VER__', str(self.MML_HOOK_VER)))
        return vdi_agent.JsCall(text, vdi={
            'op': op, 'keyword': keyword or '', 'items': items or [],
            'command': command or '', 'cmdname': cmdname or '', 'ne': ne or '',
            'refresh': bool(refresh), 'dry': bool(dry), 'names': names or [],
        })

    def mml_status(self):
        """MML sekmesi erişilebilir mi, kanca/treeId hazır mı?"""
        res = self._mml_eval(self._mml_build_js('status'), timeout=30)
        res['connect_url'] = self.MML_PAGE_URL
        res['success'] = bool(res.get('ok'))
        return res

    def mml_search(self, keyword, refresh=False):
        """Anahtar kelime ile NE (saha) arar; adayları döndürür.

        Dönen: {ok, treeId, allCount, candidates:[{id,name,label}], steps, seen}
        treeId bayatsa bir kez ağaç yenilenip yeni istek yapılır.
        """
        keyword = (keyword or '').strip()
        if not keyword:
            return {"ok": False, "error": "Arama kelimesi bos."}
        res = self._mml_eval(self._mml_build_js('search', keyword=keyword, refresh=refresh), timeout=150)
        if res.get('stale') and not refresh:
            res = self._mml_eval(self._mml_build_js('search', keyword=keyword, refresh=True), timeout=150)
        if res.get('ok'):
            res['candidates'] = res.get('candidates') or []
        return res

    def mml_commands(self, ne):
        """Bir NE için MML komut kataloğunu (otomatik tamamlama) döndürür."""
        if not ne:
            return {"ok": False, "error": "NE belirtilmedi."}
        return self._mml_eval(self._mml_build_js('commands', ne=ne), timeout=60)

    @staticmethod
    def _mml_parse_voltage(report):
        """`DSP UPEU` çıktısındaki giriş gerilimini volt cinsinden verir.

        İki MML çıktı biçimi desteklenir:

        1) Anahtar/değer (tek UPEU kartı):
               `Input Voltage(0.1V)  =  541`  ->  54.1

        2) Tablo (sahada birden çok UPEU kartı varsa MML tabloyu döndürür):
               Cabinet No. Subrack No. Slot No. ... Input Voltage(0.1V)
               0           0           18      ... 484
               0           0           19      ... 486
           Bu durumda kartlar arasındaki EN DÜŞÜK giriş gerilimi alınır; böylece
           tek bir güç ünitesindeki düşüş alarm olarak yakalanır -> 48.4
        """
        if not report:
            return None
        m = re.search(r'Input\s*Voltage\s*\(\s*0\.1\s*V\s*\)\s*=\s*(-?\d+(?:[.,]\d+)?)', report, re.I)
        if m:
            raw = m.group(1).replace(',', '.')
            try:
                val = float(raw)
            except Exception:
                return None
            return round(val if '.' in raw else val / 10.0, 1)

        # ---- Tablo biçimi: "Input Voltage(0.1V)" sütunu son kolondur. ----
        values = []
        in_table = False
        for raw_line in str(report).replace('\r', '').split('\n'):
            line = raw_line.strip()
            if not in_table:
                if 'Input Voltage' in line and '(' in line:
                    in_table = True
                continue
            if not line or line.startswith('(') or line.startswith('---') or line.startswith('+++'):
                if values:
                    break
                continue
            toks = re.findall(r'-?\d+(?:[.,]\d+)?', line)
            if len(toks) < 3:
                continue
            last = toks[-1].replace(',', '.')
            try:
                val = float(last)
            except Exception:
                continue
            values.append(val if '.' in last else val / 10.0)
        if values:
            return round(min(values), 1)
        return None

    def mml_voltages(self, names, command='DSP UPEU'):
        """Verilen saha/NE adlarının giriş gerilimini (DSP UPEU) toplu okur.

        Her ad önce MML NE ağacında çözülür (birebir eşleşen NE'ye öncelik verilir);
        ardından tek görevde çalıştırılır ve `Input Voltage` ayrıştırılır. Kullanıcı
        Mains sekmesindeki butona tekrar bastığında değerler yeniden okunur.

        Dönen: {success, command, total, okCount, rows:[{name,ne,neName,voltage,ok,result,report}]}
        """
        command = self._mml_normalize_command(command) or 'DSP UPEU:;'
        uniq, seen = [], set()
        for raw in (names or []):
            nm = (raw or '').strip()
            if not nm or nm in seen:
                continue
            seen.add(nm)
            uniq.append(nm)
        if not uniq:
            return {"success": False, "error": "Mains (saha) listesi boş — önce \"📡 Alarmları Çek\" deyin."}

        # 1) saha adlarını NE kimliğine çöz
        res = self._mml_eval(self._mml_build_js('resolve', names=uniq), timeout=240)
        if res.get('stale') or (not res.get('ok') and not res.get('chrome_unavailable')
                                and 'treeId' in (res.get('error') or '')):
            # NE ağacı kimliği bayatladı ya da henüz yakalanamadı → ağacı yenileyip bir kez daha dene
            res = self._mml_eval(self._mml_build_js('resolve', names=uniq, refresh=True), timeout=240)
        if not res.get('ok'):
            return {"success": False, "error": res.get('error') or 'Saha adları çözülemedi.',
                    "chrome_unavailable": res.get('chrome_unavailable'),
                    "detail": res}
        resolved_list = res.get('resolved') or []

        # 1b) Adıyla bulunamayan sahaları GÜÇLÜ KOD / sayısal kimlik ile yeniden çöz.
        #     Mains alarm adı (ör. GL70_...) OSSFace NE adıyla birebir tutmadığında
        #     eski davranış yalnız eşleşen birkaç sahayı çalıştırıp gerisini atlıyordu.
        missing = [r for r in resolved_list if not r.get('ne') and r.get('name')]
        if missing:
            code_to_name = {}
            for r in missing:
                try:
                    codes = site_identity_keys(r.get('name'))
                except Exception:
                    codes = set()
                for code in codes:
                    code = str(code)
                    if code and code not in code_to_name:
                        code_to_name[code] = r.get('name')
            if code_to_name:
                res2 = self._mml_eval(self._mml_build_js('resolve', names=list(code_to_name.keys())), timeout=240)
                if res2.get('stale'):
                    res2 = self._mml_eval(self._mml_build_js('resolve', names=list(code_to_name.keys()), refresh=True), timeout=240)
                if res2.get('ok'):
                    by_kw = {r2.get('name'): r2 for r2 in (res2.get('resolved') or [])}
                    for code, nm in code_to_name.items():
                        hit = by_kw.get(code)
                        if not (hit and hit.get('ne')):
                            continue
                        for r in resolved_list:
                            if r.get('name') == nm and not r.get('ne'):
                                r['ne'] = hit.get('ne')
                                r['neName'] = hit.get('neName')
                                r['matchedBy'] = code
                                break

        resolved = [r for r in resolved_list if r.get('ne')]
        rows = []
        for r in resolved_list:
            if not r.get('ne'):
                rows.append({"name": r.get('name'), "ne": None, "neName": None, "voltage": None,
                             "ok": False, "result": "MML'de bulunamadı", "report": ""})
        if not resolved:
            return {"success": True, "command": command, "total": len(uniq), "okCount": 0,
                    "rows": rows, "note": "Hiçbir saha MML NE listesinde bulunamadı."}

        # 2) komutu çalıştır (gruplar hâlinde)
        items = [{"site": r['name'], "ne": r['ne'], "name": r.get('neName') or r['name']} for r in resolved]
        run = self.mml_run(items, command)
        if not run.get('success'):
            return {"success": False, "error": run.get('error') or 'Komut çalıştırılamadı.', "detail": run,
                    "rows": rows}
        for x in (run.get('results') or []):
            rep = x.get('report') or ''
            voltage = self._mml_parse_voltage(rep)
            # itemStatus=4 gelse bile rapor "Failed." olabilir; gerilim yoksa başarı sayma.
            rows.append({"name": x.get('site'), "ne": x.get('ne'), "neName": x.get('neName'),
                         "voltage": voltage,
                         "ok": x.get('itemStatus') == 4 and voltage is not None,
                         "result": x.get('result') or '', "report": rep})
        # bulunamayan + çözülen ama yanıtı gelmeyen
        got = set(r.get('name') for r in rows)
        for r in resolved:
            if r['name'] not in got:
                rows.append({"name": r['name'], "ne": r['ne'], "neName": r.get('neName'), "voltage": None,
                             "ok": False, "result": "Yanıt yok", "report": ""})
        ok_count = sum(1 for r in rows if r.get('voltage') is not None)
        return {"success": True, "command": command, "total": len(uniq), "okCount": ok_count,
                "count": len(rows), "rows": rows}

    def mml_preflight(self, items, command):
        """Komutu ÇALIŞTIRMADAN ön kontrol: parametre doğrulama, yetki ve yüksek risk.

        Onay penceresinde gösterilir. Dönen: {ok, verifiers, right, highRisk}
        """
        command = self._mml_normalize_command(command)
        items = [it for it in (items or []) if isinstance(it, dict) and it.get('ne')]
        if not command or not items:
            return {"ok": False, "error": "Komut ya da saha seçilmedi."}
        cmdname = command.split(':')[0].strip()
        return self._mml_eval(self._mml_build_js('run', items=items[:25], command=command,
                                                 cmdname=cmdname, dry=True), timeout=120)

    @staticmethod
    def _mml_task_error(res):
        """Görev yanıtı boş/reddedildiğinde kullanıcıya gösterilecek kısa nedeni üretir."""
        res = res or {}
        parts = []
        status = res.get('tasksStatus')
        if status not in (None, 200, 201):
            parts.append(f"görev HTTP {status}")
        for key in ('errorCode', 'errorMessage'):
            val = res.get(key)
            if val not in (None, '', 0):
                parts.append(f"{key}: {val}")
        return '; '.join(parts) or (res.get('error') or 'MML görev yanıtı boş döndü.')

    def mml_run(self, items, command):
        """Bir ya da çok sahada tek bir MML komutunu çalıştırır.

        items: [{'site': '...', 'ne': 'NE=12868', 'name': 'GL70_...'}]
        Dönen: {success, command, results:[{site,ne,neName,itemStatus,result,report,...}], highRisk}
        Çalıştırma öncesi saha listesi 25'lik gruplara bölünür (CDP mesajını küçük tutmak için).
        """
        command = self._mml_normalize_command(command)
        items = [it for it in (items or []) if isinstance(it, dict) and it.get('ne')]
        # Her öge kendi komutunu taşıyabilir (`cmd`) — hücre bazlı DEA/BLK için; yoksa tek komut.
        if not command and not any(it.get('cmd') for it in items):
            return {"success": False, "error": "Komut bos."}
        if not items:
            return {"success": False, "error": "Çalıştırılacak saha seçilmedi."}
        cmdname = command.split(':')[0].strip() if command else ''
        results, high_risk = [], None
        for i in range(0, len(items), 25):
            chunk = items[i:i + 25]
            res = self._mml_eval(self._mml_build_js('run', items=chunk, command=command,
                                                    cmdname=cmdname), timeout=240)
            if not res.get('ok'):
                return {"success": False, "error": res.get('error') or 'MML komutu calistirilamadi.',
                        "detail": res, "results": results}
            if high_risk is None:
                high_risk = res.get('highRisk')
            chunk_results = res.get('results') or []
            # NMS tasks ucu bazi kurulumlarda coklu cmdItems'i HTTP 400 ile reddediyor;
            # yanit ok=true + bos results olarak geldigi icin bunu basari saymayalim.
            # Tek saha istekleri calisiyor: partiyi tek tek yeniden dene.
            if not chunk_results and len(chunk) > 1:
                for item in chunk:
                    one = self._mml_eval(self._mml_build_js('run', items=[item], command=command,
                                                            cmdname=cmdname), timeout=240)
                    if not one.get('ok'):
                        return {"success": False, "error": one.get('error') or 'MML komutu calistirilamadi.',
                                "detail": one, "results": results}
                    if high_risk is None:
                        high_risk = one.get('highRisk')
                    one_results = one.get('results') or []
                    if not one_results:
                        return {"success": False, "error": self._mml_task_error(one),
                                "detail": one, "results": results}
                    results.extend(one_results)
                continue
            if not chunk_results:
                return {"success": False, "error": self._mml_task_error(res),
                        "detail": res, "results": results}
            results.extend(chunk_results)
        return {"success": True, "command": command, "cmdName": cmdname,
                "results": results, "count": len(results), "highRisk": high_risk}
