# -*- coding: utf-8 -*-
"""Board API entegrasyon testi: parse_board_text -> get_board_view zinciri."""
import io
import os
import sys

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app as appmod
from app import Api

FAILURES = []
CHECKS = [0]


def check(label, cond, detail=''):
    CHECKS[0] += 1
    if cond:
        print('  PASS  %s' % label)
    else:
        print('  FAIL  %s %s' % (label, detail))
        FAILURES.append(label)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sample = io.open(os.path.join(here, 'board_sample.txt'), 'r',
                     encoding='utf-8').read()

    api = Api.__new__(Api)  # webview bagimliliklarini atlat
    api._board_report_path = None
    api._board_cache = None
    api._board_site = None

    print('[1] parse_board_text (yapistirilan metin)')
    r = api.parse_board_text(sample)
    check('parse_board_text basarili', r.get('success') is True, r.get('error'))
    check('saha listesi 1', r.get('sites') == ['GL32_K6332_IspartaDeriOSB_SVAAC'],
          repr(r.get('sites')))
    check('aktif saha secildi',
          r.get('active_site') == 'GL32_K6332_IspartaDeriOSB_SVAAC')
    summ = r.get('summary') or {}
    check('summary RRU=6', summ.get('rru_total') == 6, repr(summ.get('rru_total')))
    check('summary BBU=5', summ.get('bbu_cards') == 5, repr(summ.get('bbu_cards')))
    check('summary SFP=13', summ.get('sfp_total') == 13, repr(summ.get('sfp_total')))

    print('[2] get_board_view')
    v = api.get_board_view()
    check('get_board_view basarili', v.get('success') is True, v.get('error'))
    m = v.get('model') or {}
    slots = m.get('bbu_slots') or []
    check('20 slot (0-19)', len(slots) == 20, str(len(slots)))
    check('slot numaralari 0..19',
          [s['slot'] for s in slots] == list(range(20)))
    occupied = sorted(s['slot'] for s in slots if s['occupied'])
    check('dolu slotlar {0,4,7,16,19}', occupied == [0, 4, 7, 16, 19],
          repr(occupied))

    slot0 = slots[0]['card']
    check('slot0 UBBP model WD22UBBPh1n',
          slot0 and slot0['type'] == 'UBBP' and slot0['model'] == 'WD22UBBPh1n',
          repr(slot0 and (slot0['type'], slot0['model'])))
    slot7 = slots[7]['card']
    check('slot7 UMPT WD22UMPTg2',
          slot7 and slot7['type'] == 'UMPT' and slot7['model'] == 'WD22UMPTg2',
          repr(slot7 and (slot7['type'], slot7['model'])))
    check('slot16 FAN', slots[16]['card']['type'] == 'FAN')
    check('slot19 UPEU', slots[19]['card']['type'] == 'UPEU')
    check('bos slot 1 kart yok', slots[1]['card'] is None)

    slot0_sfps = slots[0]['sfps']
    check('slot0 3 SFP var', len(slot0_sfps) == 3, str(len(slot0_sfps)))
    check('slot0 SFP hizi 10G (10300Mb/s sinifi)',
          all(s['speed_class'] == '10G' for s in slot0_sfps),
          repr([s['speed_class'] for s in slot0_sfps]))
    check('slot0 portlar 3/4/5',
          sorted(s['port'] for s in slot0_sfps) == [3, 4, 5],
          repr([s['port'] for s in slot0_sfps]))
    check('slot4 3 SFP (4.2G + 2x4.3G)',
          sorted(s['speed_class'] for s in slots[4]['sfps']) == ['4.2G', '4.3G', '4.3G'],
          repr([s['speed_class'] for s in slots[4]['sfps']]))
    check('slot7 uplink SFP 1.3G (1310nm)',
          len(slots[7]['sfps']) == 1 and slots[7]['sfps'][0]['speed_class'] == '1.3G'
          and slots[7]['sfps'][0]['wavelength'] == '1310.00nm',
          repr([(s['speed_class'], s['wavelength']) for s in slots[7]['sfps']]))
    check('slot7 uplink CPRI link yok', len(slots[7]['links']) == 0,
          str(len(slots[7]['links'])))

    print('[3] RRU gruplari ve linkler')
    groups = {g['key']: g for g in (m.get('rru_groups') or [])}
    check('low-band grubu var', 'low' in groups, repr(list(groups)))
    check('high-band grubu var', 'high' in groups, repr(list(groups)))
    low_frames = sorted(r['frame'] for r in groups['low']['rrus'])
    check('low-band frame {60,62,64}', low_frames == [60, 62, 64], repr(low_frames))
    high_frames = sorted(r['frame'] for r in groups['high']['rrus'])
    check('high-band frame {80,81,82}', high_frames == [80, 81, 82],
          repr(high_frames))
    check('low RRU adi RRU5519et',
          all(r['rru_name'] == 'RRU5519et' for r in groups['low']['rrus']))
    check('high RRU adi RRU3838',
          all(r['rru_name'] == 'RRU3838' for r in groups['high']['rrus']))
    check('low-band guc 2x160W',
          all(r['power'] == '2x160W' for r in groups['low']['rrus']),
          repr([r['power'] for r in groups['low']['rrus']]))
    check('high-band 2T2R',
          all(r['antenna'] == '2T2R' for r in groups['high']['rrus']),
          repr([r['antenna'] for r in groups['high']['rrus']]))
    check('high-band 2.5G',
          all(r['bandwidth'] == '2.5G' for r in groups['high']['rrus']),
          repr([r['bandwidth'] for r in groups['high']['rrus']]))
    check('low-band 9.8G',
          all(r['bandwidth'] == '9.8G' for r in groups['low']['rrus']),
          repr([r['bandwidth'] for r in groups['low']['rrus']]))

    links = [l for l in (m.get('links') or []) if l['matched']]
    by_slot = {}
    for l in links:
        by_slot.setdefault(l['slot'], []).append(l['frame'])
    check('slot0 -> 3 frame link', sorted(by_slot.get(0, [])) == [60, 62, 64],
          repr(by_slot.get(0)))
    check('slot4 -> 3 frame link', sorted(by_slot.get(4, [])) == [80, 81, 82],
          repr(by_slot.get(4)))
    check('sinyal eden RRU sayisi 6', len(links) == 6, str(len(links)))

    print('[4] fetch_board_for_site (esleşme toleransi)')
    r2 = api.fetch_board_for_site('GL32_K6332_ISPARTA_DERI_OSB_SVAAC')
    check('buyuk/kucuk harf + ayirici farki eslesir', r2.get('success') is True,
          r2.get('error'))
    r2b = api.fetch_board_for_site('GL32 K6332 IspartaDeriOSB SVAAC')
    check('bosluk/alt cizgi karisik eslesir', r2b.get('success') is True,
          r2b.get('error'))
    r3 = api.fetch_board_for_site('Baska Saha')
    check('olmayan saha hata doner', r3.get('success') is False)
    check('olmayan sahada sites listesi gelir',
          r3.get('sites') == ['GL32_K6332_IspartaDeriOSB_SVAAC'],
          repr(r3.get('sites')))

    print('[5] load_board_report (dosyadan)')
    api2 = Api.__new__(Api)
    api2._board_report_path = None
    api2._board_cache = None
    api2._board_site = None
    sample_path = os.path.join(here, 'board_sample.txt')
    import board_parser as _bp
    _bp.clear_report_index_cache(sample_path)  # test artefakti birakma
    f = api2.load_board_report(sample_path)
    check('dosyadan yukleme basarili', f.get('success') is True, f.get('error'))
    check('dosya adi dogru', f.get('filename') == 'board_sample.txt',
          repr(f.get('filename')))
    check('dosya yuklemesinde saha kendiliginden secilmez',
          f.get('active_site') is None, repr(f.get('active_site')))
    v0 = api2.get_board_view()
    check('saha secilmeden gorunum istemez',
          v0.get('success') is False and v0.get('needs_site') is True, v0)
    f_cached = api2.load_board_report(sample_path)
    check('ikinci dosya yuklemesi onbellekten', f_cached.get('cached') is True,
          f_cached.get('cached'))
    check('onbellekli yukleme ayni sahalar', f_cached.get('sites') == f.get('sites'))
    _bp.clear_report_index_cache(sample_path)

    print('[6] get_board_info')
    info = api2.get_board_info()
    check('board_info yol dolu', bool(info.get('path')))
    check('board_info loaded True', info.get('loaded') is True)
    check('board_info 1 saha', info.get('sites') == ['GL32_K6332_IspartaDeriOSB_SVAAC'],
          repr(info.get('sites')))

    print('[7] board_site_coverage (saha listesi ile karsilastirma)')
    stations = ['GL32_K6332_IspartaDeriOSB_SVAAC', 'B99_ALAKASIZ_SAHA_KODU']
    cov = api.board_site_coverage(stations)
    check('coverage basarili', cov.get('success') is True, cov.get('error'))
    check('coverage board_total 1', cov.get('board_total') == 1, cov.get('board_total'))
    check('coverage list_total 2', cov.get('list_total') == 2, cov.get('list_total'))
    check('coverage matched 1', cov.get('matched_count') == 1, cov.get('matched_count'))
    check('coverage board_only 0', cov.get('board_only_count') == 0, cov.get('board_only_count'))
    check('coverage list_only 1', cov.get('list_only_count') == 1, cov.get('list_only_count'))
    check('coverage eslesen ornek cift',
          cov.get('matched_examples', [[None, None]])[0][1] == 'GL32_K6332_IspartaDeriOSB_SVAAC',
          cov.get('matched_examples'))
    cov_empty = api.board_site_coverage([])
    check('coverage bos liste hata', cov_empty.get('success') is False)

    print('[8] board_search_sites (saha secici aramasi)')
    s1 = api.board_search_sites('IspartaDeriOSB')
    check('arama metin eslesmesi',
          s1.get('success') and 'GL32_K6332_IspartaDeriOSB_SVAAC' in (s1.get('sites') or []),
          s1.get('sites'))
    s2 = api.board_search_sites('B32_K6332_IspartaDeriOSB_SVAAC')
    check('arama farkli onek (B32 -> GL32)',
          s2.get('success') and s2.get('sites') == ['GL32_K6332_IspartaDeriOSB_SVAAC'],
          s2)
    s3 = api.board_search_sites('ZZ99_YOK_SAHA')
    check('arama eslesmeyen bos doner',
          s3.get('success') and s3.get('sites') == [], s3)
    s4 = api.board_search_sites('')
    check('bos arama tum sahalar', s4.get('success') and s4.get('total') == 1, s4)

    print('[9] board indeks disk onbellegi (load_board_report)')
    import tempfile
    import board_parser as boardp
    tmpdir = tempfile.mkdtemp(prefix='brdapi_')
    src = os.path.join(tmpdir, 'rapor.txt')
    with io.open(src, 'w', encoding='utf-8') as f:
        f.write(sample)
    boardp.clear_report_index_cache(src)

    r1 = api.load_board_report(src)
    check('ilk yukleme basarili', r1.get('success') is True, r1.get('error'))
    check('ilk yukleme cached=False (soguk)', r1.get('cached') is False, r1.get('cached'))
    check('ilk yukleme 1 saha', r1.get('sites') == ['GL32_K6332_IspartaDeriOSB_SVAAC'],
          r1.get('sites'))
    check('onbellek dosyasi yazildi',
          os.path.isfile(boardp._cache_path_for(src)))

    r2 = api.load_board_report(src)
    check('ikinci yukleme cached=True (sicak)', r2.get('cached') is True, r2.get('cached'))
    check('ikinci yukleme ayni sahalar', r2.get('sites') == r1.get('sites'))
    check('ikinci yukleme ozeti ayni', r2.get('summary') == r1.get('summary'),
          '%s vs %s' % (r1.get('summary'), r2.get('summary')))

    r3 = api.load_board_report(src, refresh=True)
    check('refresh=True cached=False', r3.get('cached') is False, r3.get('cached'))

    v2 = api.get_board_view('GL32_K6332_IspartaDeriOSB_SVAAC')
    check('onbellek sonrasi gorunum calisiyor',
          v2.get('success') and v2['model']['stats']['rru_total'] == 6,
          v2.get('error'))

    c1 = api.clear_board_index_cache(src)
    check('clear_board_index_cache basarili',
          c1.get('success') and c1.get('removed') is True, c1)
    check('temizlendikten sonra onbellek yok',
          not os.path.isfile(boardp._cache_path_for(src)))
    c2 = api.clear_board_index_cache(src)
    check('ikinci temizleme removed=False',
          c2.get('success') and c2.get('removed') is False, c2)

    r4 = api.load_board_report(src)
    check('temizleme sonrasi yeniden yazildi (cached=False)',
          r4.get('success') and r4.get('cached') is False, r4.get('cached'))

    check('olmayan dosya icin load hata doner',
          api.load_board_report(os.path.join(tmpdir, 'yok.txt')).get('success') is False)

    try:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)
        boardp.clear_report_index_cache(src)
    except Exception:
        pass

    print('[10] JSON serilestirilebilirlik')


    import json
    try:
        json.dumps(v)
        check('model JSON-safe', True)
    except Exception as e:
        check('model JSON-safe', False, str(e))

    print('')
    print('TOPLAM %d kontrol, %d basarisiz' % (CHECKS[0], len(FAILURES)))
    if FAILURES:
        print('BASARISIZ: ' + ', '.join(FAILURES))
        return 1
    print('TUM TESTLER GECTI')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())