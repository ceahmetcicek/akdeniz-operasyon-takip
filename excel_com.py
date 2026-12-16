# -*- coding: utf-8 -*-
"""Excel/COM erisim katmani (tek yerden yonetilir).

Amac: Excel dosyalari acikken olusan kilit/modal sorunlarini tek yerde
yogunlastirmak — DisplayAlerts/UpdateLinks ayarlari, calisan Excel orneklerini
bulma ve acik kitabi tespit etme. Bu modul pywebview bagimsizdir ve bagimsiz
olarak test edilebilir.
"""
from __future__ import annotations

import os
from typing import Any, Generator, Optional, Tuple


def co_initialize() -> bool:
    """COM'i bu is parcaciginda baslatir (best-effort)."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
        return True
    except Exception:
        return False


def iter_excel_instances() -> Generator[Any, None, None]:
    """Calisan her Excel Application COM nesnesini uretir.

    GetActiveObject yalnizca TEK instance dondurur; iki Excel.exe sureci varsa
    kitap digerinde olabilir, bu yuzden ROT da taranir.
    """
    co_initialize()
    try:
        import win32com.client
    except Exception:
        return
    try:
        excel = win32com.client.GetActiveObject("Excel.Application")
        if excel is not None:
            yield excel
    except Exception:
        pass
    try:
        import pythoncom
        rot = pythoncom.GetRunningObjectTable()
        enum = rot.EnumRunning()
        monikers: list[Any] = []
        while True:
            batch = enum.Next(32)
            if not batch:
                break
            for item in batch:  # type: ignore[attr-defined]
                monikers.append(item)
        for mk in monikers:
            try:
                unk = rot.GetObject(mk)
                disp = win32com.client.Dispatch(unk)
                disp.Workbooks  # degilse patlar, Excel degildir
            except Exception:
                continue
            yield disp
    except Exception:
        return


def silence_alerts(excel: Optional[Any] = None) -> None:
    """Excel'in 'Belge kullanimda' gibi modal uyarilarini bastirir (best-effort)."""
    targets: list[Any] = []
    if excel is not None:
        targets.append(excel)
    try:
        import win32com.client
        co_initialize()
        try:
            act = win32com.client.GetActiveObject("Excel.Application")
            if act is not None:
                targets.append(act)
        except Exception:
            pass
    except Exception:
        pass
    for app in targets:
        try:
            app.DisplayAlerts = False
            app.AskToUpdateLinks = False
        except Exception:
            pass


def find_open_workbook(filepath: str) -> Tuple[Optional[Any], Optional[Any]]:
    """filepath calisan bir Excel orneginde acikmi → (excel_app, wb), yoksa (None, None).

    Yoksa calisan kitap tercih edilir. GetObject(filepath) BILINCLI olarak
    kullanilmaz: dosya hicbir Excel orneginde acik degilse Excel dosyayi
    ACMAYA calisir ve kilitliyse (OneDrive/SharePoint) 'Belge kullanimda'
    modal penceresi cikarip cagriyi bloke eder.
    """
    if not filepath or not os.path.isfile(filepath):
        return None, None
    co_initialize()
    try:
        abs_path = os.path.abspath(filepath)
        target_norm = os.path.normcase(abs_path)
        target_base = os.path.basename(filepath).lower().strip()
        target_pure_name = os.path.splitext(target_base)[0].lower()

        def _matches(wb: Any) -> bool:
            try:
                wb_name = str(wb.Name).lower().strip()
                wb_full = ''
                try:
                    wb_full = str(wb.FullName)
                except Exception:
                    pass
                if wb_full and not wb_full.lower().startswith('http'):
                    if os.path.normcase(os.path.abspath(wb_full)) == target_norm:
                        return True
                if wb_name == target_base:
                    return True
                # Yalnizca birebir (case-insensitive) isim eslesmesi: onek
                # eslestirmesi yanlis kitaba yazmaya yol acar.
                wb_pure_name = os.path.splitext(wb_name)[0]
                if target_pure_name and wb_pure_name == target_pure_name:
                    return True
            except Exception:
                pass
            return False

        readonly_match: Optional[Tuple[Any, Any]] = None
        for excel in iter_excel_instances():
            try:
                for wb in excel.Workbooks:
                    if not _matches(wb):
                        continue
                    try:
                        if not bool(wb.ReadOnly):
                            return excel, wb
                    except Exception:
                        pass
                    if readonly_match is None:
                        readonly_match = (excel, wb)
            except Exception:
                continue
        if readonly_match is not None:
            return readonly_match

        # Kilit keanaryasi: dosya YAZMA kilitliyse acik bir Excel ornegi vardir,
        # ama yukaridaki tarama onu bulamadi — dosyayi acmaya CALISMADAN doneriz.
        try:
            with open(filepath, 'r+b'):
                pass
            return None, None  # kilit yok → dosya acik degil; openpyxl yazabilir
        except PermissionError:
            return None, None
        except OSError:
            return None, None
    except Exception:
        pass
    return None, None
