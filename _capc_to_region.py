# -*- coding: utf-8 -*-
"""Katalogdan pano veri setini uretir: bench/rtn_topo_region.json

- AKDENIZ(ANTALYA) (2849681) alt agaci BFS ile bulunur (sehir -> saha -> kasa).
- Yalniz hedef kasa listesiyle (bench/rtn_nes_demo.json) eslesen 3792+ kasa alinir.
- Linkler: en az bir ucu hedef kasa olanlar. Dis uclar 'ext' sozlugune konur.
- tip kodu: katalogdaki query-links detayindan (varsa) -> ad eslemesiyle.
"""
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime

BOLGE_KOK = '2849681'
TIP_AD = {'310': 'Fiber', '312': 'Cable', '313': 'MicrowaveLink',
          '303': 'Extended ECC', '105': 'L2 Link', '306': 'Network Link'}


def main():
    kat = json.load(open('bench/rtn_topo_catalog.json', encoding='utf-8'))
    nodes = kat['nodes']
    subnets = kat['subnets']
    links = kat['links']

    raw = json.load(open('bench/rtn_nes_demo.json', encoding='utf-8'))
    hedef_ne = set()
    for line in raw.get('names') or []:
        p = line.split('|')
        if p and p[0].startswith('NE='):
            hedef_ne.add(p[0])

    # s -> cocuklar
    child = defaultdict(set)
    for oid, s in subnets.items():
        for par in s.get('parents') or []:
            child[str(par)].add(str(oid))

    # BFS: bolge agaci + sehir etaplari
    ulasan = {}
    kuyruk = [(BOLGE_KOK, '')]
    gorulen = set()
    while kuyruk:
        sid, sehir = kuyruk.pop(0)
        if sid in gorulen:
            continue
        gorulen.add(sid)
        ulasan[sid] = sehir
        for c in sorted(child.get(sid) or []):
            if c in gorulen:
                continue
            csehir = sehir or (subnets.get(c) or {}).get('label') or ''
            kuyruk.append((c, csehir))

    hedef_obj = {}
    for oid, n in nodes.items():
        if str(n.get('nativeId') or '') in hedef_ne:
            hedef_obj[str(oid)] = n

    # hedef kasalarin saha dagilimi (saha = ulasan agacta olan parent)
    saha_kasa = Counter()
    saha_disinda = []
    for oid, n in hedef_obj.items():
        pid = str(n.get('parentId'))
        if pid in ulasan:
            saha_kasa[pid] += 1
        else:
            saha_disinda.append((oid, n.get('label'), pid))
    print('hedef kasa:', len(hedef_obj), '| sahali:', sum(saha_kasa.values()),
          '| agac disi:', len(saha_disinda))
    for x in saha_disinda[:12]:
        print('   agac disi:', x)

    # link yonu: hedef kasa uclari
    ic = 0
    karisik = 0
    yalniz_ext = 0
    link_kayit = []
    ext = {}
    tip_say = Counter()
    for lid, l in links.items():
        ends = [str(e) for e in l.get('ends') or [] if e]
        hedef_uclar = [e for e in ends if e in hedef_obj]
        if not hedef_uclar:
            yalniz_ext += 1
            continue
        det = l.get('det') or {}
        tip = str(det.get('typeId') or '')
        if len(hedef_uclar) == 2:
            ic += 1
        else:
            karisik += 1
            for e in ends:
                if e not in hedef_obj:
                    n2 = nodes.get(e) or {}
                    ext[e] = [str(n2.get('label') or ('obj:' + e)), str(n2.get('nativeId') or '')]
        link_kayit.append([str(lid), hedef_uclar[0],
                           hedef_uclar[1] if len(hedef_uclar) > 1 else '',
                           tip])
        tip_say[tip or '(yok)'] += 1

    print('link: ic %d | karisik %d | sadece-dis %d' % (ic, karisik, yalniz_ext))
    print('tip dagilimi:', dict(tip_say.most_common(10)))

    # saha listesi
    sahalar = []
    saha_link_ic = Counter()
    saha_link_ext = Counter()
    for lid, a, b, tip in link_kayit:
        pa = str(hedef_obj[a].get('parentId'))
        if b:
            pb = str(hedef_obj[b].get('parentId'))
            if pa == pb:
                saha_link_ic[pa] += 1
            else:
                saha_link_ic[pa] += 1
                saha_link_ic[pb] += 1
        else:
            saha_link_ext[pa] += 1
    for sid, c in saha_kasa.most_common():
        ad = (subnets.get(sid) or {}).get('label') or ('saha:' + sid)
        sahalar.append({
            'id': sid, 'ad': ad, 'sehir': ulasan.get(sid) or '',
            'kasa': c, 'link': saha_link_ic.get(sid, 0),
            'dis': saha_link_ext.get(sid, 0),
        })
    sahalar.sort(key=lambda s: (s['sehir'], s['ad']))

    # dugumler (kompakt): [ad, NE-no, ip, x, y, model, saha_id]
    dy = {}
    for oid, n in hedef_obj.items():
        ne = str(n.get('nativeId') or '')
        num = ne[3:] if ne.startswith('NE=') else ne
        dy[oid] = [str(n.get('label') or ''), num, str(n.get('ipAddr') or ''),
                   n.get('posX'), n.get('posY'), str(n.get('productName') or ''),
                   str(n.get('parentId'))]

    out = {
        'kaynak': 'pasif yakalama (0.2.20 topoloji sekmesi)',
        'olusturma': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'bolge': {'id': BOLGE_KOK, 'ad': 'AKDENIZ(ANTALYA)'},
        'ozet': {'kasa': len(dy), 'link': len(link_kayit), 'saha': len(sahalar),
                 'link_ic': ic, 'link_karisik': karisik, 'harici_uc': len(ext)},
        'tip_ad': TIP_AD,
        'sahalar': sahalar,
        'nodes': dy,
        'links': link_kayit,
        'ext': ext,
    }
    json.dump(out, open('bench/rtn_topo_region.json', 'w', encoding='utf-8'),
              ensure_ascii=False, separators=(',', ':'))
    import os
    print('yazildi: bench/rtn_topo_region.json (%.1f KB)' %
          (os.path.getsize('bench/rtn_topo_region.json') / 1024.0))
    print('saha sayisi:', len(sahalar), '| ilk 5:', [(s['sehir'], s['ad'], s['kasa']) for s in sahalar[:5]])
    return 0


if __name__ == '__main__':
    sys.exit(main())
