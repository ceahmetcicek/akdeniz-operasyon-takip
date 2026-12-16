# -*- coding: utf-8 -*-
# Board parser testi - ornek 24 satirlik BTS5900 board raporu (board_sample.txt).
import io
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import board_parser as bp

SITE = 'GL32_K6332_IspartaDeriOSB_SVAAC'
SAMPLE = os.path.join(HERE, 'board_sample.txt')

_checks = []


def check(name, cond, extra=''):
    _checks.append((name, bool(cond), extra))
    print(('PASS ' if cond else 'FAIL ') + name + (('  -> ' + str(extra)) if (extra and not cond) else ''))


def find_scope(sf, scope, host, port=None):
    out = [s for s in sf if s['scope'] == scope and
           (s['host_frame'] if scope == 'rru' else s['host_slot']) == host and
           (port is None or s['port'] == port)]
    return out[0] if out else None


def main():
    raw = [ln for ln in io.open(SAMPLE, encoding='utf-8').read().splitlines() if ln.strip()]
    check('ornek satir sayisi 24', len(raw) == 24, len(raw))

    # --- normalize_row: tek hucre / bolunmus satir / duz CSV ---
    one = bp.normalize_row([raw[0]])
    check('tek hucre 40+ alana iniyor', len(one) >= 40, len(one))
    split = bp.normalize_row(one)
    check('bolunmus satir idempotent', split == one, len(split))
    plain = bp.normalize_row('BTS5900,NE=1,GL32_X, , , , ,FModule,S10SRIHW, , ,YES')
    check('duz CSV parse', len(plain) == 12, plain)
    check('bos satir', bp.normalize_row([]) == [] and bp.normalize_row([None]) == [])

    # --- hizli indeks satiri: normalize_row ile ayni saha/tip ---
    fast = bp._index_row_fields('BTS5900,NE=1,"GL32_A,B", , , , ,FModule,S10SRIHW, , ,YES')
    check('hizli indeks: tirnakli virgul korunur',
          fast == ('GL32_A,B', 'FModule'), fast)
    check('hizli indeks: kisa satir yok sayilir',
          bp._index_row_fields('a,b,c') is None)
    check('hizli indeks: sekme temizlenir',
          bp._index_row_fields('BTS5900,NE=1,\tGL32_X\t, , , , ,\tFModule\t,S10SRIHW')
          == ('GL32_X', 'FModule'))

    # --- rapor parse ---
    rep = bp.parse_board_text(io.open(SAMPLE, encoding='utf-8').read())
    check('tek saha bulundu', rep['sites'] == [SITE], rep['sites'])
    p = rep['parsed'][SITE]
    check('ham satir 24', p['raw_count'] == 24, p['raw_count'])
    check('atlanan satir 0', p['skipped'] == 0, p['skipped'])
    check('NE=19515', p['ne'] == 'NE=19515', p['ne'])
    check('6 MRRU', len(p['rrus']) == 6, len(p['rrus']))
    check('5 BBU karti', len(p['boards']) == 5, len(p['boards']))
    check('13 FModule', len(p['sfps']) == 13, len(p['sfps']))

    # --- konum / slot ---
    slots = sorted(b['slot'] for b in p['boards'])
    check('BBU slotlari 0,4,7,16,19', slots == [0, 4, 7, 16, 19], slots)
    frames = sorted(r['frame'] for r in p['rrus'])
    check('RRU frame 60..82', frames == [60, 62, 64, 80, 81, 82], frames)

    # --- kart detaylari ---
    byslot = dict((b['slot'], b) for b in p['boards'])
    check('slot0 UBBP WD22UBBPh1n', byslot[0]['model'] == 'WD22UBBPh1n', byslot[0]['model'])
    check('slot4 UBBP WD22UBBPg2', byslot[4]['model'] == 'WD22UBBPg2', byslot[4]['model'])
    check('slot7 UMPT', byslot[7]['type'] == 'UMPT', byslot[7]['type'])
    check('slot16 FAN', byslot[16]['type'] == 'FAN', byslot[16]['type'])
    check('slot19 UPEU', byslot[19]['type'] == 'UPEU', byslot[19]['type'])
    check('UMPT seri', byslot[7]['serial'] == '210305854210R8105499', byslot[7]['serial'])
    check('UMPT yazilim', byslot[7]['software'] == 'GNCCAAXATA', byslot[7]['software'])
    check('UMPT L2 seri', byslot[7]['l2_serial'] == 'CN2580000398', byslot[7]['l2_serial'])
    check('FAN seri', byslot[16]['serial'] == '2102311VGW6TR4901477', byslot[16]['serial'])
    check('UPEU seri', byslot[19]['serial'] == '2102311TVHJVR1007736', byslot[19]['serial'])
    check('UBBP g2 L2 seri', byslot[4]['l2_serial'] == 'DU2552903500', byslot[4]['l2_serial'])
    check('UMPT kurulum tarihi', byslot[7]['install_date'] == '2025-08-18', byslot[7]['install_date'])
    check('UMPT senkron', byslot[7]['sync_time'].startswith('2025-12-30T15'), byslot[7]['sync_time'])

    # --- RRU bant / guc / frekans ---
    byframe = dict((r['frame'], r) for r in p['rrus'])
    check('frame60 RRU5519et', byframe[60]['rru_name'] == 'RRU5519et', byframe[60]['rru_name'])
    check('frame80 RRU3838', byframe[80]['rru_name'] == 'RRU3838', byframe[80]['rru_name'])
    check('frame60 low-band', byframe[60]['band_key'] == 'low', byframe[60]['band_key'])
    check('frame80 high-band', byframe[80]['band_key'] == 'high', byframe[80]['band_key'])
    check('frame60 3 frekans', len(byframe[60]['txrx']) == 3, len(byframe[60]['txrx']))
    check('frame60 758-788MHz', byframe[60]['freq_labels'][0] == '758-788MHz', byframe[60]['freq_labels'])
    check('frame60 guc 2x160W', byframe[60]['power'] == '2x160W', byframe[60]['power'])
    check('frame60 anten 2T4R*3', byframe[60]['antenna'] == '2T4R*3', byframe[60]['antenna'])
    check('frame60 bant 9.8G', byframe[60]['bandwidth'] == '9.8G', byframe[60]['bandwidth'])
    check('frame60 seri', byframe[60]['serial'] == '2102314KREXJP4F13570', byframe[60]['serial'])
    check('frame80 anten 2T2R', byframe[80]['antenna'] == '2T2R', byframe[80]['antenna'])
    check('frame80 2100MHz', byframe[80]['freq_labels'] == ['2110-2170MHz'], byframe[80]['freq_labels'])
    check('frame80 seri', byframe[80]['serial'] == '2102310MAA10E5001822', byframe[80]['serial'])
    check('frame80 bant 2.5G', byframe[80]['bandwidth'] == '2.5G', byframe[80]['bandwidth'])

    # --- SFP hiz siniflari ---
    sf = p['sfps']
    s60 = find_scope(sf, 'rru', 60)
    check('frame60 SFP 10G', bool(s60) and s60['speed_class'] == '10G', s60 and s60['speed_class'])
    check('frame60 SFP 850nm', bool(s60) and s60['wavelength'] == '850.00nm', s60 and s60['wavelength'])
    s81 = find_scope(sf, 'rru', 81)
    check('frame81 SFP 4.2G', bool(s81) and s81['speed_class'] == '4.2G', s81 and s81['speed_class'])
    s7 = find_scope(sf, 'bbu', 7, 1)
    check('slot7 SFP 1.3G', bool(s7) and s7['speed_class'] == '1.3G', s7 and s7['speed_class'])
    check('slot7 SFP 1310nm', bool(s7) and s7['wavelength'] == '1310.00nm', s7 and s7['wavelength'])
    s40 = find_scope(sf, 'bbu', 4, 0)
    check('slot4 p0 SFP 4.3G', bool(s40) and s40['speed_class'] == '4.3G', s40 and s40['speed_class'])
    nb = sum(1 for s in sf if s['scope'] == 'bbu')
    nr = sum(1 for s in sf if s['scope'] == 'rru')
    check('SFP bolunmesi 7 bbu / 6 rru', nb == 7 and nr == 6, (nb, nr))

    # --- CPRI link simülasyonu ---
    links = bp.link_sfps(p)
    matched = [l for l in links if l['matched']]
    check('toplam link 7 (1 uplink)', len(links) == 7, len(links))
    check('eslesen link 6', len(matched) == 6, len(matched))
    by_slot = {}
    for l in matched:
        by_slot.setdefault(l['slot'], []).append(l['frame'])
    for k in by_slot:
        by_slot[k].sort()
    check('slot0 -> 60,62,64', by_slot.get(0) == [60, 62, 64], by_slot.get(0))
    check('slot4 -> 80,81,82', by_slot.get(4) == [80, 81, 82], by_slot.get(4))
    check('slot7 uplink (link yok)', 7 not in by_slot, by_slot.get(7))
    upl = [l for l in links if not l['matched']]
    check('uplink 1.3G slot7', len(upl) == 1 and upl[0]['slot'] == 7 and upl[0]['speed_class'] == '1.3G', upl)

    # --- model ---
    m = bp.build_board_model(p)
    st = m['stats']
    check('stats rru 6', st['rru_total'] == 6, st)
    check('stats bbu 5', st['bbu_cards'] == 5, st)
    check('stats sfp 13', st['sfp_total'] == 13, st)
    check('stats eslesen link 6', st['matched_links'] == 6, st)
    check('20 slot', len(m['bbu_slots']) == 20, len(m['bbu_slots']))
    occ = [s['slot'] for s in m['bbu_slots'] if s['occupied']]
    check('dolu slotlar', occ == [0, 4, 7, 16, 19], occ)
    empty = [s['slot'] for s in m['bbu_slots'] if not s['occupied']]
    check('bos slot 15 adet', len(empty) == 15, len(empty))
    gkeys = [g['key'] for g in m['rru_groups']]
    check('gruplar low+high', gkeys == ['low', 'high'], gkeys)
    low = [g for g in m['rru_groups'] if g['key'] == 'low'][0]
    high = [g for g in m['rru_groups'] if g['key'] == 'high'][0]
    check('low grup 3 uye', [r['frame'] for r in low['rrus']] == [60, 62, 64],
          [r['frame'] for r in low['rrus']])
    check('high grup 3 uye', [r['frame'] for r in high['rrus']] == [80, 81, 82],
          [r['frame'] for r in high['rrus']])
    check('low rozet', low['badge'] == 'Triple-Band / 2x160W', low['badge'])
    check('high rozet', high['badge'] == '2100 MHz / 2T2R', high['badge'])
    check('model site', m['site'] == SITE, m['site'])
    s0 = [s for s in m['bbu_slots'] if s['slot'] == 0][0]
    check('slot0 3 SFP', len(s0['sfps']) == 3, len(s0['sfps']))
    check('slot0 3 link', len(s0['links']) == 3, len(s0['links']))
    check('her RRU arti 1 SFP', all(len(r['sfps']) == 1 for r in m['rrus']),
          [len(r['sfps']) for r in m['rrus']])

    # --- file parse (txt) ---
    rep2 = bp.parse_board_file(SAMPLE)
    check('dosyadan da ayni saha', rep2['sites'] == [SITE], rep2['sites'])
    check('dosyadan 24 satir', rep2['parsed'][SITE]['raw_count'] == 24,
          rep2['parsed'][SITE]['raw_count'])

    # --- eslestirme yardimcilari ---
    check('sites_are_same kendisi', bp.sites_are_same(SITE, SITE))
    check('sites_are_same farkli', not bp.sites_are_same(SITE, 'BAASKA SAHA'))
    check('normalize_tr', bp.normalize_tr('İstanbul-Ş') == 'istanbul-s',
          bp.normalize_tr('İstanbul-Ş'))

    # --- saha adi eslestirme (farkli formatlar) ---
    check('ids: bolge oneki GL07 atilir',
          bp.extract_site_identities('GL07_V7794_MERCANA')[0] == {'V7794'},
          bp.extract_site_identities('GL07_V7794_MERCANA'))
    check('ids: 4 haneli id 5 haneye tamamlanir',
          '03010' in bp.extract_site_identities('GL03_3010_X_Y')[1],
          bp.extract_site_identities('GL03_3010_X_Y'))
    check('eslesme: GL07 vs B07 ayni saha kodu',
          bp.sites_are_same('GL07_V7794_MERCANA_KEMER_MINIIBS_OD',
                            'B07_V7794_MERCANA_KEMER_MINIIBS_OD'))
    check('eslesme: N oneki vs B oneki',
          bp.sites_are_same('N4296_30124_M6286_KONYATUYAPFUARIND',
                            'B42_M6286_Konya_TuyapFuar_In'))
    check('eslesme: ortak onek ama farkli saha kodu olmaz',
          not bp.sites_are_same('N0796_30172_M6331_SUSESIINDOOR',
                                'N0796_38190_V2660_KARGOM_LOJISTIK_MINIIBS_OD'))
    check('eslesme: ortak sayisal id ama farkli ad olmaz',
          not bp.sites_are_same('N0978_03782_03433_GUMUSDAG_VRD',
                                'B15_03782_TopdusenRL_ATN'))
    check('eslesme: sayisal id + ortak yer adi olur',
          bp.sites_are_same('GL32_02544_Yukarikasikara',
                            'B32_02544_Yukarikasikara'))
    check('eslesme: ayni saha birebir', bp.sites_are_same(SITE, SITE))

    # --- kapsam / ortusme karsilastirmasi ---
    cov = bp.match_site_lists(
        ['GL07_V7794_MERCANA', 'GL42_K1562_KUTUKUSAGI', 'GL07_YOK_SAHA_XYZ'],
        ['B07_V7794_MERCANA', 'B42_K1562_KUTUKUSAGI', 'B99_LISTEDE_VAR'])
    check('kapsam: eslesen 2', cov['matched_count'] == 2, cov['matched_count'])
    check('kapsam: board_only 1', cov['board_only_count'] == 1, cov['board_only'])
    check('kapsam: list_only 1', cov['list_only_count'] == 1, cov['list_only'])
    check('kapsam: eslesen ornek cift',
          cov['matched_examples'][0][1] == 'B07_V7794_MERCANA',
          cov['matched_examples'])

    # --- tembel indeks / arama indeksi ---
    idx = bp.index_from_text(io.open(SAMPLE, encoding='utf-8').read())
    check('index_from_text 1 saha', idx['sites'] == [SITE], idx['sites'])
    check('index_from_text kind memory', idx.get('kind') == 'memory', idx.get('kind'))
    pi = bp.parse_site_from_index(idx, SITE)
    check('parse_site_from_index 24 satir', pi['raw_count'] == 24, pi['raw_count'])
    fidx = bp.build_report_index(SAMPLE, use_cache=False)  # test artefakti yazma
    check('build_report_index kind file', fidx.get('kind') == 'file', fidx.get('kind'))
    check('build_report_index 1 saha', fidx['sites'] == [SITE], fidx['sites'])
    pf = bp.parse_site_from_index(fidx, SITE)
    check('dosya indeksinden 5 BBU', len(pf['boards']) == 5, len(pf['boards']))
    check('bilinmeyen saha None', bp.parse_site_from_index(fidx, 'YOK') is None)

    si = bp.build_site_index([SITE, 'B03_A2979_X'])
    check('site_index all 2', len(si['all']) == 2, si['all'])
    check('resolve tam eslesme', bp.resolve_site(SITE.lower(), si) == SITE)
    check('resolve bolge-onek farkli',
          bp.resolve_site('B32_K6332_IspartaDeriOSB_SVAAC', bp.build_site_index([SITE])) == SITE)
    check('resolve yok -> None', bp.resolve_site('ZZ99_YOK_SAHA', si) is None)
    sr = bp.search_sites('B32_K6332', bp.build_site_index([SITE]), 10)
    check('search kimlik eslesmesi', sr['sites'] == [SITE], sr)
    sr2 = bp.search_sites('', si, 10)
    check('search bos -> hepsi', sr2['total'] == 2 and sr2['mode'] == 'all', sr2)

    # --- indeks disk onbellegi ---
    import tempfile
    import time as _time
    tmpdir = tempfile.mkdtemp(prefix='brdidx_')
    src = os.path.join(tmpdir, 'board_raporu.txt')
    with io.open(src, 'w', encoding='utf-8') as f:
        f.write(io.open(SAMPLE, encoding='utf-8').read())
    cpath = bp._cache_path_for(src)

    bp.clear_report_index_cache(src)
    check('onbellek baslangicta yok', not os.path.isfile(cpath))

    # Zamanlama karşılaştırması ms seviyesinde: tek ölçüm işletim sistemi gürültüsüne
    # açıktı (dalgalı test: 121/122). Her durum için EN İYİ (min) tur karşılaştırılır —
    # iddia aynı kalır (sıcak ≤ soğuk), ölçüm gürültüden arınır.
    def _best(fn, n=3):
        best = None
        res = None
        for _ in range(n):
            t0 = _time.time()
            res = fn()
            dt = _time.time() - t0
            if best is None or dt < best:
                best = dt
        return best, res

    def _cold_run():
        bp.clear_report_index_cache(src)   # her turda gerçekten SOĞUK
        return bp.build_report_index(src)

    t_cold, i_cold = _best(_cold_run)
    check('soguk yukleme onbellek yazmaz (cached yok)',
          not i_cold.get('cached'), i_cold.get('cached'))
    check('onbellek dosyasi olusturuldu', os.path.isfile(cpath), cpath)

    t_warm, i_warm = _best(lambda: bp.build_report_index(src))
    check('sicak yukleme onbellekten (cached=True)',
          bool(i_warm.get('cached')) is True, i_warm.get('cached'))
    check('sicak yukleme soguktan hizli', t_warm <= t_cold,
          'soguk=%.3f sicak=%.3f' % (t_cold, t_warm))
    check('onbellek icerigi ayni (saha listesi)',
          i_cold['sites'] == i_warm['sites'], i_warm['sites'])
    check('onbellek icerigi ayni (araliklar)',
          all(i_cold['ranges'][s] == i_warm['ranges'][s] for s in i_cold['sites']))
    check('onbellekten okunan indeks kind=file', i_warm.get('kind') == 'file')

    pw = bp.parse_site_from_index(i_warm, SITE)
    check('onbellek indeksinden parse 5 BBU', len(pw['boards']) == 5, len(pw['boards']))
    check('onbellek indeksi model uretir',
          bp.build_board_model(pw).get('stats', {}).get('rru_total') == 6)

    # Dosya degisirse onbellek gecersiz olmali
    with io.open(src, 'a', encoding='utf-8') as f:
        f.write('\n')
    os.utime(src, (_time.time() + 5, _time.time() + 5))
    i_stale = bp.build_report_index(src)
    check('dosya degisince onbellek gecersiz',
          not i_stale.get('cached'), i_stale.get('cached'))

    # refresh=True onbellegi atlar
    i_ref = bp.build_report_index(src, refresh=True)
    check('refresh=True onbellegi atlar', not i_ref.get('cached'), i_ref.get('cached'))

    # use_cache=False hic yazmaz/okumaz
    i_off = bp.build_report_index(src, use_cache=False)
    check('use_cache=False cached degil', not i_off.get('cached'), i_off.get('cached'))

    check('clear_report_index_cache siler', bp.clear_report_index_cache(src) is True)
    check('silindikten sonra disk okunmaz', bp.load_report_index(src) is None)
    check('olmayan dosya -> onbellek None',
          bp.load_report_index(os.path.join(tmpdir, 'yok.txt')) is None)
    check('bellek indeksi onbellege yazilmaz',
          bp.save_report_index(bp.index_from_text('x')) is None)

    # Yetim onbellek temizligi: kaynagi silinen kayit kalici olmamali
    orphan_src = os.path.join(tmpdir, 'silinecek.txt')
    with io.open(orphan_src, 'w', encoding='utf-8') as f:
        f.write(io.open(SAMPLE, encoding='utf-8').read())
    bp.build_report_index(orphan_src)
    orphan_cache = bp._cache_path_for(orphan_src)
    check('yetim adayi onbellek olustu', os.path.isfile(orphan_cache))
    os.remove(orphan_src)
    bp.prune_report_index_cache(force=True)
    check('kaynagi silinen onbellek temizlendi', not os.path.isfile(orphan_cache))

    # .tmp artiklari da temizlenir
    tmp_left = os.path.join(bp._CACHE_DIR, 'board_index_deadbeefdeadbeef.idx.tmp')
    with io.open(tmp_left, 'wb') as f:
        f.write(b'x')
    bp.prune_report_index_cache(force=True)
    check('.tmp artiklari temizlendi', not os.path.isfile(tmp_left))

    # Gecerli onbellek prune tarafindan silinmemeli
    valid_src = os.path.join(tmpdir, 'gecerli.txt')
    with io.open(valid_src, 'w', encoding='utf-8') as f:
        f.write(io.open(SAMPLE, encoding='utf-8').read())
    bp.build_report_index(valid_src)
    valid_cache = bp._cache_path_for(valid_src)
    bp.prune_report_index_cache(force=True)
    check('gecerli onbellek korunur', os.path.isfile(valid_cache))

    try:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)
        for _p in (src, orphan_src, valid_src):
            bp.clear_report_index_cache(_p)
    except Exception:
        pass
    check('test kendi onbellek artefaktlarini birakmadi',
          not os.path.isfile(cpath) and not os.path.isfile(valid_cache))

    failed = [c for c in _checks if not c[1]]
    print('')
    print('SONUC: %d/%d gecti' % (len(_checks) - len(failed), len(_checks)))
    for name, _, extra in failed:
        print('  KALAN HATA: %s (%s)' % (name, extra))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
