# -*- coding: utf-8 -*-
"""Kapı sahası araştırma köprüsü: Arvento konumu + Outlook Classic araması.

Kapı sekmesindeki bir saha için iki iş tek tıkla yapılır:
  1. Arvento sekmesi açılır ve saha koordinatı/kodu aranır (`open_in_arvento`).
  2. Outlook Classic açılır, varsayılan **Gelen Kutusu** seçilir ve saha adı aranır.

Outlook tarafı yalnız Windows COM ile çalışır; yeni Outlook/web Outlook desteklenmez.
Arvento veya Outlook'tan biri başarısız olsa bile diğeri denenir; sonuç ikisini ayrı
raporlar. Bu modül e-posta okumaz/yazmaz, yalnız arama görünümünü açar.
"""

from __future__ import annotations

import logging_config

logger = logging_config.get_logger(__name__)


class ResearchMixin:
    def research_site(self, saha, lat=None, lon=None, site_code=None):
        """Sahayı Arvento'da açıp Outlook Classic Gelen Kutusu'nda aratır."""
        name = str(saha or '').strip()
        if not name:
            return {"success": False, "error": "Saha adı gerekli."}

        arvento = {"success": False, "error": "Arvento köprüsü yok."}
        opener = getattr(self, 'open_in_arvento', None)
        if callable(opener):
            try:
                arvento = opener(lat, lon, site_code or name) or {
                    "success": False, "error": "Arvento yanıtı boş."
                }
            except Exception as e:
                logger.exception("research_site Arvento hatası")
                arvento = {"success": False, "error": "Arvento açılamadı: %s" % e}
        else:
            arvento = {"success": False, "error": "Arvento köprüsü bulunamadı."}

        # Outlook'ta yalnız saha KODU aranır (ad değil): kod yoksa ada düşülür.
        outlook = self._outlook_search_inbox(str(site_code or '').strip() or name)
        arvento_ok = bool(arvento.get('success'))
        outlook_ok = bool(outlook.get('success'))
        parts = []
        parts.append("Arvento: " + ("açıldı" if arvento_ok else (arvento.get('error') or 'başarısız')))
        parts.append("Outlook: " + (("'%s' Gelen Kutusu'nda arandı" % outlook.get('query', '')) if outlook_ok else (outlook.get('error') or 'başarısız')))
        return {
            "success": arvento_ok or outlook_ok,
            "both": arvento_ok and outlook_ok,
            "arvento": arvento,
            "outlook": outlook,
            "message": " · ".join(parts),
        }

    def _outlook_search_inbox(self, query):
        """Outlook Classic'te Gelen Kutusu'nu açar ve sorguyu arar (COM, salt arama)."""
        q = str(query or '').strip()
        if not q:
            return {"success": False, "error": "Outlook araması için saha adı gerekli."}

        try:
            import excel_com
            excel_com.co_initialize()
            import win32com.client
        except Exception as e:
            return {
                "success": False,
                "error": "Outlook Classic COM erişimi yok (pywin32 kurulu mu?): %s" % e,
            }

        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
            ns = outlook.GetNamespace("MAPI")
            inbox = ns.GetDefaultFolder(6)          # olFolderInbox

            explorer = None
            try:
                explorer = outlook.ActiveExplorer()
            except Exception:
                explorer = None
            if not explorer:
                # Açık pencere yok (Outlook kapalı ya da yalnız tepside): yeni pencereyi göster.
                explorer = outlook.Explorers.Add(inbox, 0)  # olFolderDisplayNormal
                explorer.Display()
            explorer.CurrentFolder = inbox
            explorer.Activate()

            method = 'search'
            term = '"' + q.replace('"', ' ') + '"'
            try:
                explorer.Search(term, 0)            # olSearchScopeCurrentFolder
            except Exception:
                # Eski Outlook sürümlerinde Search yoksa Gelen Kutusu görünümünü filtrele.
                safe = q.replace("'", "''").replace('"', ' ')
                explorer.CurrentView.Filter = (
                    '@SQL="urn:schemas:httpmail:subject" LIKE \'%' + safe + '%\' OR '
                    '"urn:schemas:httpmail:textdescription" LIKE \'%' + safe + '%\''
                )
                method = 'filter'
            try:
                explorer.Activate()
            except Exception:
                pass
            return {
                "success": True,
                "folder": "Gelen Kutusu",
                "query": q,
                "method": method,
            }
        except Exception as e:
            logger.exception("Outlook Classic araması başarısız")
            return {
                "success": False,
                "error": "Outlook Classic açılamadı: %s" % e,
            }
