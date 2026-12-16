# -*- coding: utf-8 -*-
"""Çalışan kodun tazeliği: açılışta alınan kaynak dosya anlık görüntüsü ↔ disk."""

from datetime import datetime
import os
import sys
from app_paths import APP_DIR


# ---------------------------------------------------------------------------
# Çalışan kodun tazeliği (pencere ↔ disk)
# Bu pencere AÇILIRKEN yüklenen kaynak dosyaların (mtime, boyut) anlık görüntüsü
# alınır; arayüz bunu belirli aralıklarla diskteki hâliyle karşılaştırır. Kod
# açılıştan sonra değişmişse pencere ESKİ sürümü çalıştırıyordur → durum satırında
# uyarı gösterilir ve yeniden başlatma önerilir (HANDOFF §6.1.7'deki "çalışan
# pencere eskiydi" sorunu böylece kendiliğinden görünür olur).
# ---------------------------------------------------------------------------
def _code_root():
    """Kaynak dosyaların okunacağı kök (EXE'de _MEIPASS, kaynakta proje klasörü)."""
    if getattr(sys, 'frozen', False):
        return getattr(sys, '_MEIPASS', APP_DIR)
    return APP_DIR


def _code_files():
    """Açılışta okunan kaynak dosyaları: app.py + yerel .py modülleri + index.html + src/*.js|*.css."""
    files = set()
    for mod in list(sys.modules.values()):
        f = getattr(mod, '__file__', None)
        if not f or not str(f).lower().endswith('.py'):
            continue
        try:
            ap = os.path.abspath(f)
        except Exception:
            continue
        # Yalnız UYGULAMANIN kendi modülleri (site-packages / stdlib hariç)
        if os.path.normcase(os.path.dirname(ap)) == os.path.normcase(APP_DIR):
            files.add(ap)
    root = _code_root()
    html = os.path.join(root, 'index.html')
    if os.path.isfile(html):
        files.add(html)
    src_dir = os.path.join(root, 'src')
    if os.path.isdir(src_dir):
        for name in os.listdir(src_dir):
            if name.lower().endswith(('.js', '.css')):
                files.add(os.path.join(src_dir, name))
    return sorted(files)


def _code_snapshot():
    snap = {}
    for p in _code_files():
        try:
            st = os.stat(p)
        except OSError:
            continue
        snap[p] = (st.st_mtime, st.st_size)
    return snap


CODE_SNAPSHOT_AT = datetime.now()
CODE_SNAPSHOT = {}


def take_snapshot():
    """Açılış anlık görüntüsünü alır. app.py TÜM yerel modülleri import ettikten SONRA çağırır:
    anlık görüntü yalnız o ana dek yüklenmiş modülleri kapsar."""
    global CODE_SNAPSHOT_AT
    CODE_SNAPSHOT_AT = datetime.now()
    CODE_SNAPSHOT.clear()
    CODE_SNAPSHOT.update(_code_snapshot())


def _code_rel(p):
    try:
        rel = os.path.relpath(p, APP_DIR)
    except ValueError:
        rel = os.path.basename(p)
    if rel.startswith('..'):
        rel = os.path.basename(p)
    return rel.replace(os.sep, '/')


def code_freshness():
    """Pencere açılış anından beri DEĞİŞEN kaynak dosyaları döndürür.

    Boş liste = pencere güncel kodu çalıştırıyor. Dolu liste = diskte yeni kod var
    ama bu pencere eski sürümü çalıştırıyor (yeniden başlatma gerekir).
    """
    changed = []
    for p, (mt, sz) in CODE_SNAPSHOT.items():
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_mtime != mt or st.st_size != sz:
            changed.append({
                'path': _code_rel(p),
                'mtime': datetime.fromtimestamp(st.st_mtime).strftime('%H:%M:%S'),
                'date': datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
            })
    changed.sort(key=lambda c: c['path'])
    return {
        'stale': bool(changed),
        'changed': changed,
        'checked': len(CODE_SNAPSHOT),
        'started': CODE_SNAPSHOT_AT.strftime('%Y-%m-%d %H:%M:%S'),
    }
