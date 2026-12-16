# -*- coding: utf-8 -*-
"""Board raporu (gorsel envanter) API metodlari — Api sinifina mixin.

Dusuk bagimlilik: yalnizca os/webview/board_parser. Veri erisimi self uzerinden
(_board_index, _board_sites, _board_site_index, _board_models, _board_site).
"""
from __future__ import annotations

import os
from collections import OrderedDict
from typing import Any, Dict, List, Optional
import webview
import board_parser as boardp


class BoardApiMixin:
    # Type stubs for attributes used from the parent Api class
    _board_index: Optional[Dict[str, Any]]
    _board_sites: List[str]
    _board_site_index: Dict[str, Any]
    _board_models: OrderedDict[str, Any]
    _board_site: Optional[str]
    _board_report_path: Optional[str]
    _window: Any

    # ===== BOARD RAPORU (Gorsel Envanter) =====

    def _board_has_report(self) -> bool:
        return bool(getattr(self, '_board_index', None))

    def _board_parsed(self, site: str) -> Optional[Dict[str, Any]]:
        """Bir sahayi tembel olarak ayristirir (LRU: son 20 saha bellekte)."""
        cache = getattr(self, '_board_models', None)
        if cache is None:
            cache = self._board_models = OrderedDict()
        if site in cache:
            cache.move_to_end(site)
            return cache[site]  # type: ignore[no-any-return]
        p = boardp.parse_site_from_index(self._board_index, site)
        if p is not None:
            cache[site] = p
            if len(cache) > 20:
                cache.popitem(last=False)
        return p

    def _board_summary(self) -> Dict[str, int]:
        """Aktif saha icin ozet istatistikler (stats) dondurur."""
        zero: Dict[str, int] = {'rru_total': 0, 'bbu_cards': 0, 'sfp_total': 0,
                'sfp_bbu': 0, 'sfp_rru': 0, 'matched_links': 0}
        site = getattr(self, '_board_site', None)
        if not site or not self._board_has_report():
            return zero
        parsed = self._board_parsed(site)
        if not parsed:
            return zero
        return boardp.build_board_model(parsed).get('stats', {})  # type: ignore[no-any-return]

    def _store_board_report(self, index: Dict[str, Any], source_path: Optional[str] = None,
                            auto_select_single: bool = False) -> List[str]:
        """Tembel rapor indeksini saklar, dosya yolunu hatirlar, saha listesini dondurur.

        Rapor dosyasi yuklenince hicbir saha kendiliginden secilmez: ilk saha
        (ornegin SUSESIINDOOR) acilista gelmesin. Yalnizca tek sahalik yapistirilan
        metinde (auto_select_single=True) o saha secilir. Onceki secim yeni raporda
        hala varsa korunur.
        """
        if source_path:
            self._board_report_path = source_path
        sites = list(index.get('sites') or [])
        self._board_index = index
        self._board_sites = sites
        self._board_site_index = boardp.build_site_index(sites)
        self._board_models = OrderedDict()
        if self._board_site not in sites:
            self._board_site = sites[0] if (auto_select_single and len(sites) == 1) else None
        return sites

    def browse_board_report(self) -> Dict[str, Any]:
        """Open native file dialog to select a board report (xlsx/xls/csv/txt)."""
        try:
            file_types = ('Board Raporu (*.xlsx;*.xls;*.csv;*.txt)',)
            dialog_type = getattr(getattr(webview, 'FileDialog', None), 'OPEN', getattr(webview, 'OPEN_DIALOG', 10))
            result = self._window.create_file_dialog(
                dialog_type,
                allow_multiple=False,
                file_types=file_types
            )
            if result and len(result) > 0:
                return self.load_board_report(result[0])
            return {"success": False, "error": "Board raporu secilmedi."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def load_board_report(self, filepath: str, refresh: bool = False) -> Dict[str, Any]:
        """Parse a board report file and cache it (no automatic reads at startup).

        Ayni dosya (yol + boyut + mtime) icin disk onbellegi varsa indeks dogrudan
        okunur -> ikinci acilis ~2 s yerine ~0.1 s. `refresh=True` onbellegi atlar.
        """
        try:
            if not filepath or not os.path.isfile(filepath):
                return {"success": False, "error": "Dosya bulunamadi: %s" % (filepath,)}
            report = boardp.build_report_index(filepath, refresh=bool(refresh))
            # Dosya yüklemesi her zaman saha seçilmeden açılır; önceki seçim taşınmaz.
            self._board_site = None
            sites = self._store_board_report(report, filepath)
            if not sites:
                self._board_index = None
                self._board_sites = []
                self._board_site = None
                return {"success": False,
                        "error": "Raporda gecerli board satiri bulunamadi."}
            return {
                "success": True,
                "filename": os.path.basename(filepath),
                "filepath": filepath,
                "sites": sites,
                "active_site": self._board_site,
                "summary": self._board_summary(),
                "cached": bool(report.get('cached'))
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def clear_board_index_cache(self, filepath: Optional[str] = None) -> Dict[str, Any]:
        """Board indeks disk onbellegini siler (yol verilmezse aktif rapor).

        Sonraki yukleme dosyayi bastan tarar. Bellekteki indeks ETKILENMEZ.
        """
        path = filepath or getattr(self, '_board_report_path', None)
        if not path:
            return {"success": False, "error": "Temizlenecek board raporu yok."}
        removed = boardp.clear_report_index_cache(path)
        return {"success": True, "removed": bool(removed), "filepath": path}

    def parse_board_text(self, text: str) -> Dict[str, Any]:
        """Parse pasted CSV/text board rows (same output shape as load_board_report)."""
        try:
            report = boardp.index_from_text(text)
            sites = self._store_board_report(report, None, auto_select_single=True)
            if not sites:
                self._board_index = None
                self._board_sites = []
                self._board_site = None
                return {"success": False, "error": "Yapistirilan metin icinde gecerli board satiri yok."}
            return {
                "success": True,
                "filename": "(yapistirilan metin)",
                "filepath": self._board_report_path,
                "sites": sites,
                "active_site": self._board_site,
                "summary": self._board_summary()
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def fetch_board_for_site(self, site_name: str) -> Dict[str, Any]:
        """'Board Raporunu Getir': remembered report icinde sahayi bul ve modellenmis halini dondur."""
        if not self._board_has_report():
            path = getattr(self, '_board_report_path', None)
            if path and os.path.isfile(path):
                loaded = self.load_board_report(path)
                if not loaded.get('success'):
                    return loaded
            else:
                return {"success": False, "needs_file": True,
                        "error": "Once board raporu secmelisiniz."}
        target = str(site_name or '')
        site = boardp.resolve_site(target, self._board_site_index)
        if site:
            self._board_site = site
            return self.get_board_view(site)
        return {"success": False, "needs_file": False,
                "error": "Bu saha board raporunda yok.",
                "sites": self._board_sites}

    def get_board_view(self, site_name: Optional[str] = None) -> Dict[str, Any]:
        """UI-ready model for one site: BBU slots 0-19, RRU groups, SFPs, links, stats."""
        try:
            if not self._board_has_report():
                return {"success": False, "error": "Board raporu yuklenmedi."}
            sites = self._board_sites
            site = site_name or self._board_site
            if not site:
                return {"success": False, "needs_site": True,
                        "error": "Saha seçilmedi.", "sites": sites}
            if site not in sites:
                return {"success": False, "error": "Bilinmeyen saha: %s" % (site,)}
            parsed = self._board_parsed(site)
            if not parsed:
                return {"success": False, "error": "Saha okunamadi: %s" % (site,)}
            self._board_site = site
            model = boardp.build_board_model(parsed)
            model['sites'] = sites
            return {"success": True, "site": site, "sites": sites, "model": model}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_board_info(self) -> Dict[str, Any]:
        """Remembered board report path + site list. Does NOT read the file."""
        path = getattr(self, '_board_report_path', None)
        return {
            "path": path,
            "filename": os.path.basename(path) if path else "",
            "exists": bool(path and os.path.isfile(path)),
            "loaded": self._board_has_report(),
            "sites": list(self._board_sites or []),
            "active_site": self._board_site
        }

    def board_site_coverage(self, station_names: Optional[List[str]] = None) -> Dict[str, Any]:
        """Board raporu sahalari ile kullanicinin saha listesini karşılaştırır.

        Board raporundaki her saha kullanici listesinde olmayabilir; adlar da
        farkli onekle yazilmis olabilir (GL07_ vs B07_). Bu metod iki listeyi
        eslestirip ortusme/kaçak sahalari dondurur. Saha listesi adlari
        arayüzden gonderilir (uygulama Excel'i otomatik okumaz).
        """
        try:
            if not self._board_has_report():
                path = getattr(self, '_board_report_path', None)
                if path and os.path.isfile(path):
                    loaded = self.load_board_report(path)
                    if not loaded.get("success"):
                        return loaded
            if not self._board_has_report():
                return {"success": False, "error": "Once board raporu yukleyin."}
            stations = [str(x).strip() for x in (station_names or [])
                        if str(x).strip()]
            if not stations:
                return {"success": False,
                        "error": "Karsilastirmak icin saha listesi yukleyin."}
            cov = boardp.match_site_lists(self._board_sites, stations)
            cov.update({"success": True, "active_site": self._board_site})
            return cov
        except Exception as e:
            return {"success": False, "error": str(e)}

    def board_search_sites(self, query: str, limit: int = 200) -> Dict[str, Any]:
        """Saha seçici araması: önce hizli metin eşleşmesi, sonuç yoksa
        bölge-önek duyarli kimlik eşleşmesi (GL07 <-> B07).

        Saha listesindeki adı (ör. B07_V7794_...) board sekmesindeki arama
        kutusuna yazan kullanıcı, board raporundaki ayni sahayi (GL07_V7794_...)
        bulabilsin diye substring aramasi yetmez.
        """
        try:
            if not self._board_has_report():
                return {"success": False, "error": "Board raporu yuklenmedi."}
            res = boardp.search_sites(query, self._board_site_index, limit)
            return {"success": True, "sites": res['sites'],
                    "total": res['total'], "mode": res['mode']}
        except Exception as e:
            return {"success": False, "error": str(e)}


