# -*- coding: utf-8 -*-
"""_capc_*.json + _cap_*.json yakalamalarini tek katalogda birlestirir.

Cikti: bench/rtn_topo_catalog.json
  nodes:   objId -> {label, nativeId, ipAddr, posX, posY, productName, srcType, linkIds, alarms, parentId}
  subnets: objId -> {label, nativeId, parents:[goruldugu parti parentId'leri]}
  links:   linkId -> {ends:[uc objId'leri], det:{query-links detayi varsa}}

Not: VRD / T-CUS / T-SOL dugumleri de katalogda kalir; filtreleme rapor/pano asamasinda yapilir.
"""
import glob
import json
import re
import sys
from collections import Counter


def idx(name):
    m = re.search(r'_capc?_(\d+)\.json$', name)
    return int(m.group(1)) if m else 9999


def main():
    nodes = {}
    subnets = {}
    links = {}
    files = sorted(set(glob.glob('_capc_*.json') + glob.glob('_cap_*.json')), key=idx)
    okunan = 0
    for f in files:
        try:
            d = json.load(open(f, encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        okunan += 1
        parent = d.get('parentId')
        for n in d.get('nodes') or []:
            if not isinstance(n, dict):
                continue
            oid = n.get('objId')
            if not oid:
                continue
            nid = str(n.get('nativeId') or '')
            if nid.startswith('NE='):
                rec = nodes.get(oid)
                if rec is None:
                    rec = nodes[oid] = {'parentId': parent}
                lk = n.get('linkIds') or []
                if lk:
                    rec['linkIds'] = lk
                else:
                    rec.setdefault('linkIds', [])
                for k in ('label', 'nativeId', 'ipAddr', 'posX', 'posY', 'productName',
                          'srcType', 'iconTypeInfo', 'exInfo', 'resId', 'roleLevel'):
                    if n.get(k) not in (None, ''):
                        rec[k] = n.get(k)
                rec['alarms'] = n.get('alarms')
            else:
                s = subnets.get(oid)
                if s is None:
                    s = subnets[oid] = {'label': n.get('label'), 'nativeId': n.get('nativeId'),
                                        'parents': []}
                if parent and parent not in s['parents']:
                    s['parents'].append(parent)
        for l in d.get('links') or []:
            if not isinstance(l, dict):
                continue
            lid = l.get('objId')
            if not lid:
                continue
            det = links.setdefault(lid, {'ends': []})
            det['det'] = {k: l.get(k) for k in (
                'leftId', 'rightId', 'leftFdn', 'rightFdn', 'typeId', 'label',
                'leftProductName', 'rightProductName', 'resId') if l.get(k) is not None}
        # map-open yanitlari: nodeIds + linkIds (daha once _cap_to_links'e benzer sekilde)
        if 'nodeIds' in d and 'linkIds' in d and parent is not None:
            for lid in d.get('linkIds') or []:
                det = links.setdefault(lid, {'ends': []})
                det.setdefault('mapOpenParents', [])
                if parent not in det['mapOpenParents']:
                    det['mapOpenParents'].append(parent)
    # link uclarini dugum linkIds'lerinden kur
    for oid, n in nodes.items():
        for lid in n.get('linkIds') or []:
            det = links.setdefault(lid, {'ends': []})
            if oid not in det['ends']:
                det['ends'].append(oid)

    # --- istatistik ---
    def vrd(n):
        return '_VRD' in str(n.get('nativeId') or '') or '_VRD' in str(n.get('label') or '')
    ne_all = len(nodes)
    ne_vrd = sum(1 for n in nodes.values() if vrd(n))
    ne_cus = sum(1 for n in nodes.values() if 'CUS' in str(n.get('label') or '') or str(n.get('label') or '').startswith('T-'))
    cift = sum(1 for l in links.values() if len(l['ends']) == 2)
    tek = sum(1 for l in links.values() if len(l['ends']) == 1)
    sifir = sum(1 for l in links.values() if len(l['ends']) == 0)
    detayli = sum(1 for l in links.values() if l.get('det'))
    print('okunan dosya:', okunan)
    print('dugum: %d (VRD: %d, T-/CUS: %d)' % (ne_all, ne_vrd, ne_cus))
    print('alt ag (subnet dugumu):', len(subnets))
    print('link: %d | iki uclu: %d | tek uclu: %d | ucsuuz: %d | detayli: %d' % (
        len(links), cift, tek, sifir, detayli))

    out = {
        'kaynak': 'pasif yakalama (agac + tuval)',
        'nodes': nodes,
        'subnets': subnets,
        'links': links,
    }
    json.dump(out, open('bench/rtn_topo_catalog.json', 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('yazildi: bench/rtn_topo_catalog.json')

    # parental sayaclari: hangi parent altinda kac dugum goruldu
    print('\nparent bazinda dugum sayilari (ilk 40):')
    for pid, c in Counter(n.get('parentId') for n in nodes.values()).most_common(40):
        lbl = (subnets.get(pid) or {}).get('label') or ''
        print('  %-10s %4d  %s' % (pid, c, lbl))
    return 0


if __name__ == '__main__':
    sys.exit(main())
