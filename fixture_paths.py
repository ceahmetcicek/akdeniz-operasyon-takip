# -*- coding: utf-8 -*-
"""Test/demo fixture dosyalarını arar (sabit yol yerine).

Kullanıcı dosyaları taşındığında (ör. Masaüstü -> OneDrive\\OMC YEDEK) testler
kırılmasın diye: önce bilinen adlarla doğrudan, sonra sınırlı derinlikte tarama,
en son joker kalıplarıyla aranır. Bulunamazsa `None` döner ve çağıran test bunu
"ATLANDI" olarak raporlar (yanlış FAIL üretmez).

Tarama hız için sınırlıdır: en fazla `_MAX_DIRS` dizin ve 4 seviye; AppData /
Windows gibi dizinler atlanır.
"""
import os
import glob
import fnmatch

HOME = os.path.expanduser('~')
_MAX_DIRS = 4000
_SKIP_DIRS = {'appdata', 'windows', 'program files', 'program files (x86)', '$recycle.bin'}
_FOLD_MAP = str.maketrans({
    'İ': 'i', 'I': 'i', 'ı': 'i', 'ş': 's', 'Ş': 's', 'ğ': 'g', 'Ğ': 'g',
    'ü': 'u', 'Ü': 'u', 'ö': 'o', 'Ö': 'o', 'ç': 'c', 'Ç': 'c', 'â': 'a', 'î': 'i', 'û': 'u',
})


def _fold(text):
    """Türkçe karakterleri sadeleştirip küçük harfe indirir (kalıp karşılaştırma)."""
    return str(text).translate(_FOLD_MAP).lower()


def _roots():
    roots = []
    for name in ('Desktop', 'Masaüstü', 'Documents', 'Belgeler', 'Downloads', 'İndirilenler'):
        p = os.path.join(HOME, name)
        if os.path.isdir(p):
            roots.append(p)
    for p in sorted(glob.glob(os.path.join(HOME, 'OneDrive*'))):
        if os.path.isdir(p):
            roots.append(p)
    return roots


def _iter_files(root, max_depth=4):
    root = os.path.abspath(root)
    visited = 0
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        depth = 0 if rel == '.' else rel.count(os.sep) + 1
        if depth >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames
                           if not d.startswith('.') and _fold(d) not in _SKIP_DIRS]
        visited += 1
        if visited > _MAX_DIRS:
            return
        for fn in filenames:
            if not fn.startswith('~$'):
                yield os.path.join(dirpath, fn)


def find(exact=(), patterns=(), max_depth=4):
    """Dosyayı arar: önce `exact` adları (kök dizinlerde doğrudan), sonra derinde
    `exact`, en son `patterns` joker kalıpları (sadeleştirilmiş karşılaştırma)."""
    roots = _roots()
    for root in roots:
        for name in exact:
            cand = os.path.join(root, name)
            if os.path.isfile(cand):
                return cand
    folded_exact = {_fold(n) for n in exact}
    folded_patterns = [_fold(p) for p in patterns]
    pattern_hit = None
    for root in roots:
        for path in _iter_files(root, max_depth):
            base = os.path.basename(path)
            fb = _fold(base)
            if fb in folded_exact:
                return path
            if pattern_hit is None and any(fnmatch.fnmatch(fb, p) for p in folded_patterns):
                pattern_hit = path
    return pattern_hit


def station_excel():
    """Kullanıcının saha listesi Excel'i (DCNMS SiteID linkli)."""
    return find(('Saha_Listesi_2026-06-01_DCNMS_Guncel_SiteID_Linkli.xlsx',),
                ('*saha*listesi*dcnms*.xlsx', '*saha*listesi*.xlsx'))


def omc_report():
    """Kullanıcının canlı OMC raporu (yazma testlerinde demo kopya tercih edilir)."""
    return find(('2026 OMC ARIZA TAKİP.xlsx', '2026 OMC ARIZA TAKİPE.xlsx'),
                ('*omc*ariza*takip*.xlsx', '*omc*ariza*tak*.xlsx'))


def omc_demo():
    """Yazma testleri için OMC raporunun demo kopyası."""
    return find(('2026 OMC ARIZA TAKİPdemo.xlsx', '2026 OMC ARIZA TAKİPDEMO.xlsx'),
                ('*omc*ariza*takipdemo*.xlsx', '*ariza*takip*demo*.xlsx'))


def omc_test_file():
    """Yazma/COM testleri için dosya: OMC_TEST_FILE ortam değişkeni > demo > rapor."""
    override = os.environ.get('OMC_TEST_FILE')
    if override and os.path.isfile(override):
        return override
    return omc_demo() or omc_report()


if __name__ == '__main__':
    for label, fn in (('station_excel', station_excel), ('omc_report', omc_report),
                      ('omc_demo', omc_demo), ('omc_test_file', omc_test_file)):
        print('%-14s -> %s' % (label, fn()))
