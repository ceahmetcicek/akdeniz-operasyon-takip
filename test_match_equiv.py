# -*- coding: utf-8 -*-
"""Eşleştirme denkliği testi: analyze() karar mantığı donmuş veriyle kilitlenir.

Neden: analyze() içindeki saha↔kesinti eşleştirmesi, performans için indeksli
hale getirildi (her kesinti için 2.534 sahayı taramak yerine şehir/ilçe
ön gruplaması). Bu dosya, optimizasyonun KARARLARI değiştirmediğini kanıtlar.

İki bölüm:
  A) Donmuş veri  : testdata/match_inputs.json  -> testdata/match_expected.json
     (vitrin reposunda: kesinti duyuruları herkese açık kaynaktan, saha listesi uydurma)
     Canlı kayıttan üretildi (ağ gerekmez). Saat donmuş (as_of), böylece
     "1 hafta içinde mi" kararları sonsuza kadar aynı kalır.
  B) Sentetik     : testdata/match_cases.json
     Sağlayıcı başına tüm dalları kapsayan küçük vakalar: boş şehir, alt-metin
     ilçe (iki yön), mahalle yalnızca mesajda / yalnızca zone.district'te,
     tarih penceresi sınırları, aynı anahtarın birleşmesi, tekilleştirme.

Kullanım:
  python test_match_equiv.py                  -> testleri çalıştır
  python test_match_equiv.py --capture-cases  -> B altın çıktısını yeniden üret
  python test_match_equiv.py --capture-live   -> A altın çıktısını canlıdan üret
"""
import os, sys, json, hashlib
from datetime import datetime, timedelta

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)
TESTDATA = os.path.join(BASE, 'testdata')
CASE_AS_OF = '2026-10-07'

import app as appmod
import outage_sources
import fixture_paths

# Dosya taşınsa da --capture-live çalışsın (bulunamazsa eski yol denenir).
STATION_EXCEL = fixture_paths.station_excel() or \
    r'demo\Demo_Saha_Listesi.xlsx'

REAL_INPUTS = os.path.join(TESTDATA, 'match_inputs.json')
REAL_EXPECTED = os.path.join(TESTDATA, 'match_expected.json')
CASES_FILE = os.path.join(TESTDATA, 'match_cases.json')

# ---------------------------------------------------------------- yardımcılar


def _load(path):
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def _save(path, obj):
    os.makedirs(TESTDATA, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)


def _msg_sig(text):
    return {'h': hashlib.sha1((text or '').encode('utf-8')).hexdigest()[:12], 'n': len(text or '')}


# analyze() çıktısındaki saha listesi anahtarları (station_list sözlükleri)
_SL_KEYS = ('saha', 'il', 'ilce', 'mahalle')


def _stations_hash(stations):
    h = hashlib.sha1()
    for s in stations:
        h.update(('\x1f'.join(str(s.get(k, '')) for k in _SL_KEYS) + '\x1e').encode('utf-8'))
    return h.hexdigest()[:12]


def _project(data):
    """analyze() çıktısının karar taşıyan izdüşümü (sıralama dahil).

    `extraColNames`/`stations[].extra` dışarıda: bunlar Excel'deki ek kolonların
    aynası, eşleştirme kararı değil (fixture yalnızca 4 temel kolonu saklıyor).
    """
    return {
        'dates': data.get('dates'),
        'dateStats': data.get('dateStats'),
        'totalOutages': data.get('totalOutages'),
        'totalStations': data.get('totalStations'),
        'totalActiveOutages': data.get('totalActiveOutages'),
        'stationsHash': _stations_hash(data.get('stations') or []),
        'stationsCount': len(data.get('stations') or []),
        'matched': [{
            'saha': m['saha'], 'il': m['il'], 'ilce': m['ilce'], 'mahalle': m['mahalle'],
            'tarih': m['tarih'], 'baslangic': m['baslangic'], 'bitis': m['bitis'],
            'neden': m['neden'], 'mesaj': _msg_sig(m['mesaj']),
        } for m in (data.get('matched') or [])],
        'activeMatched': data.get('activeMatched'),
    }


class _StubColumns:
    """pandas DataFrame yerine yalnızca kolon adları (analyze yalnızca bunu kullanır)."""

    def __init__(self, columns):
        self.columns = columns


def _stub_parse(case):
    cols = case['station_cols']
    base = [cols['saha'], cols['il'], cols['ilce'], cols['mahalle']]
    parsed = {
        'filepath': 'FIXTURE', 'filename': 'FIXTURE',
        'df': _StubColumns(base), 'excel_data': [], 'station_list': [],
        'target_stations': case['stations'],
        'col_saha': cols['saha'], 'col_il': cols['il'],
        'col_ilce': cols['ilce'], 'col_mah': cols['mahalle'],
        'base_cols': base, 'extra_cols': [],
    }
    return parsed, None


def run_case(case, as_of=None):
    """Bir vakayı ağ olmadan analyze() üzerinden çalıştırır (izdüşüm döner)."""
    originals = {n: getattr(appmod, n) for n in
                 ('fetch_aedas_map_data', 'fetch_medas_outages',
                  'fetch_medas_active_outages', 'fetch_all_oedas_outages', 'is_within_week')}
    orig_web = appmod.Api.fetch_all_aedas_outages
    api = appmod.Api()
    try:
        api._parse_station_excel = lambda filepath: _stub_parse(case)
        api.fetch_all_aedas_outages = lambda: case.get('aedas_web', [])
        api._save_location_cache = lambda: None
        outage_sources.fetch_aedas_map_data = lambda cache: (case.get('aedas_planned_map', []),
                                                     case.get('aedas_active_map', []))
        outage_sources.fetch_medas_outages = lambda: case.get('medas', [])
        outage_sources.fetch_medas_active_outages = lambda: case.get('medas_active', [])
        outage_sources.fetch_all_oedas_outages = lambda *a, **k: case.get('oedas', [])
        if as_of:
            frozen = datetime.strptime(as_of, '%Y-%m-%d')
            real_within = originals['is_within_week']
            outage_sources.is_within_week = lambda ds: real_within(ds, now=frozen)
        res = api.analyze('FIXTURE.xlsx')
    finally:
        for n, fn in originals.items():
            setattr(appmod, n, fn)
        appmod.Api.fetch_all_aedas_outages = orig_web
    if not res.get('success'):
        raise RuntimeError('%s: analyze başarısız -> %s' % (case.get('name', '?'), res.get('error')))
    return _project(res['data'])


def _diff(path, exp, act, out, limit=8):
    if len(out) >= limit:
        return
    if isinstance(exp, dict):
        if not isinstance(act, dict):
            out.append('%s: beklenen sözlük, gelen %s' % (path, type(act).__name__))
            return
        for k in sorted(set(exp) | set(act)):
            if k not in exp:
                out.append('%s.%s: fazladan alan' % (path, k))
            elif k not in act:
                out.append('%s.%s: eksik alan' % (path, k))
            else:
                _diff('%s.%s' % (path, k), exp[k], act[k], out, limit)
    elif isinstance(exp, list):
        if not isinstance(act, list):
            out.append('%s: beklenen liste, gelen %s' % (path, type(act).__name__))
            return
        if len(exp) != len(act):
            out.append('%s: uzunluk %d != %d' % (path, len(exp), len(act)))
        for i in range(min(len(exp), len(act))):
            _diff('%s[%d]' % (path, i), exp[i], act[i], out, limit)
            if len(out) >= limit:
                return
    elif exp != act:
        out.append('%s: %r != %r' % (path, exp, act))


results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


def compare(name, expected, actual):
    diffs = []
    _diff('', expected, actual, diffs)
    check(name, not diffs, '' if not diffs else '| ' + ' ; '.join(diffs))


# ------------------------------------------------------------ A) gerçek veri
def run_real():
    if not (os.path.isfile(REAL_INPUTS) and os.path.isfile(REAL_EXPECTED)):
        check('A0 gerçek fixture var', False, '(testdata/match_inputs.json, match_expected.json)')
        return
    inputs = _load(REAL_INPUTS)
    expected = _load(REAL_EXPECTED)
    case = {
        'name': 'real', 'station_cols': inputs['station_cols'], 'stations': inputs['stations'],
        'aedas_web': inputs['aedas_web'], 'aedas_planned_map': inputs['aedas_planned_map'],
        'aedas_active_map': inputs['aedas_active_map'], 'medas': inputs['medas'],
        'medas_active': inputs['medas_active'], 'oedas': inputs['oedas'],
    }
    actual = run_case(case, as_of=expected['as_of'])
    compare('A1 gerçek veri: kararlar birebir aynı (as_of=%s)' % expected['as_of'],
            expected['result'], actual)


# ------------------------------------------------------------- B) sentetik
def _d(off):
    return (datetime.strptime(CASE_AS_OF, '%Y-%m-%d') + timedelta(days=off)).strftime('%Y-%m-%d')


_TR_MONTHS = ['', 'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz',
              'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık']


def _tr_d(off):
    dt = datetime.strptime(CASE_AS_OF, '%Y-%m-%d') + timedelta(days=off)
    return '%02d %s %d' % (dt.day, _TR_MONTHS[dt.month], dt.year)


def _st(saha, il='', ilce='', mahalle=''):
    """Sentetik saha satırı — Excel kolon adlarıyla (analyze bu adlarla okur)."""
    return {COLS['saha']: saha, COLS['il']: il, COLS['ilce']: ilce, COLS['mahalle']: mahalle}


def _aedas(city, county, message, day, reason='Bakım Çalışması', start='09:00', end='16:00',
           zone_district=None):
    item = {'plannedOutage': {'reason': reason, 'city': city, 'county': county,
                              'startDateTime': '%s %s:00' % (_d(day), start),
                              'endDateTime': '%s %s:00' % (_d(day), end),
                              'message': message, 'id': '1'}}
    if zone_district is not None:
        item['zone'] = {'district': zone_district}
    return item


def _medas(il, ilce, mahalle, day, tip='Manevra Çalışması', cadde='', acik=''):
    return {'IlAdi': il, 'IlceAdi': ilce, 'MahalleKoyAdi': mahalle,
            'PlanlananBaslangic': '%sT09:00:00' % _d(day), 'PlanlananBitis': '%sT17:00:00' % _d(day),
            'IlanTipi': tip, 'CaddeSokakAdi': cadde, 'AcikAdres': acik}


def _medas_active(il, ilce, mahalle, outage_no, day=1):
    y, m, d = _d(day).split('-')
    return {'IL_ADI': il, 'ILCE_ADI': ilce, 'MAHALLE_ADI': mahalle, 'OUTAGE_NO': outage_no,
            'KESINTI_BASLAMA_TAR': '%s.%s.%s 00:01' % (d, m, y)}


def _aedas_active(outage_no, ilceler, mahalleler):
    return {'outage_no': outage_no, 'ilceler': ilceler, 'mahalleler': mahalleler,
            'message': 'Şebeke arızası',
            'start_time': '%sT23:26:18.000+03:00' % _d(0)}


def _oedas(district, message, day, start='09:00', end='16:00'):
    return {'district': district, 'message': message,
            'datetime_range': '%s %s - %s %s' % (_tr_d(day), start, _tr_d(day), end)}


COLS = {'saha': 'Saha İsmi', 'il': 'İl', 'ilce': 'İlçe', 'mahalle': 'Mahalle'}


def _case_aedas_planned():
    stations = [
        _st('S1', 'ANTALYA', 'Alanya', 'Konaklı'),
        _st('S2', '', 'Alanya', 'Konaklı'),
        _st('S3', 'KONYA', 'Alanya', 'Konaklı'),
        _st('S4', 'ANTALYA', 'Alanya Merkez', 'Konaklı'),
        _st('S5', 'ANTALYA', 'Alany', 'Konaklı'),
        _st('S6', 'ANTALYA', 'Alanya', ''),
        _st('S7', 'ANTALYA', '', 'Konaklı'),
        _st('S8', 'ANTALYA', 'Gazipaşa', 'Konaklı'),
        _st('S9', 'ISPARTA', 'Alanya', 'Konaklı'),
        _st('S10', 'BURDUR', 'Alanya', 'Konaklı'),
    ]
    web = [
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah. Bölge bilgisi', 1),
        _aedas('Konya', 'Alanya', 'KONYA,ALANYA,Konaklı Mah. Bölge bilgisi', 1),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Bölge bilgisi', 1, zone_district='Konaklı'),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah.', 9),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah.', -3),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah. Bölge bilgisi', 1,
               reason='Yatırım Çalışması'),
        _aedas('Antalya', '', 'ANTALYA,Konaklı Mah.', 1),
        _aedas('Antalya', 'Alanya', '', 1, reason=''),
    ]
    return {'name': 'aedas_planned', 'station_cols': COLS, 'stations': stations, 'aedas_web': web}


def _case_medas_planned():
    stations = [
        _st('M1', 'KONYA', 'Selçuklu', 'Akademi'),
        _st('M2', '', 'Selçuklu', 'Akademi'),
        _st('M3', 'KARAMAN', 'Selçuklu', 'Akademi'),
        _st('M4', 'KONYA', 'Selçuklu Merkez', 'Akademi'),
        _st('M5', 'KONYA', 'Selçuk', 'Akademi'),
        _st('M6', 'KONYA', 'Selçuklu', 'Başka'),
        _st('M7', 'KONYA', 'Selçuklu', ''),
    ]
    medas = [
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', 1),
        _medas('ANKARA', 'Selçuklu', 'Akademi Mahallesi', 1),
        _medas('KARAMAN', 'Selçuklu', 'Akademi Mahallesi', 1),
        _medas('KONYA', 'Selçuklu', 'Farklı Mahalle', 1, cadde='Akademi Caddesi'),
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', 8),
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', 1, tip='Bakım'),
    ]
    return {'name': 'medas_planned', 'station_cols': COLS, 'stations': stations, 'medas': medas}


def _case_oedas():
    stations = [
        _st('O1', 'AFYONKARAHİSAR', 'Dinar', 'AKTOPRAK'),
        _st('O2', '', 'Dinar', 'AKTOPRAK'),
        _st('O3', 'KONYA', 'Dinar', 'AKTOPRAK'),
        _st('O4', '', 'Ankara', 'AKTOPRAK'),
        _st('O5', 'KONYA', 'Ankara', 'AKTOPRAK'),
        _st('O6', 'AFYONKARAHİSAR', 'Dinar', ''),
        _st('O7', 'AFYONKARAHİSAR', 'Bolvadin', 'AKTOPRAK'),
    ]
    oedas = [
        _oedas('Dinar', 'Etkilenen bolgeler: AKTOPRAK', 1),
        _oedas('Dinar', 'Etkilenen bolgeler: BASKA', 1),
        _oedas('Bolvadin', 'Etkilenen bolgeler: AKTOPRAK', 1),
        _oedas('Dinar', 'Etkilenen bolgeler: AKTOPRAK', 8),
    ]
    return {'name': 'oedas', 'station_cols': COLS, 'stations': stations, 'oedas': oedas}


def _case_active():
    stations = [
        _st('A1', 'KONYA', 'MERKEZ', 'KONAKLI'),
        _st('A2', '', 'MERKEZ', 'KONAKLI'),
        _st('A3', 'KONYA', 'KARATAY MERKEZ', 'KONAKLI MAH'),
        _st('E1', 'ANTALYA', 'KONAKLI', 'KONAK'),
        _st('E2', '', 'KONAKLI', 'KONAK'),
        _st('E3', 'KONYA', 'KONAKLI', 'KONAK'),
    ]
    medas_active = [
        _medas_active('KONYA', 'Merkez', 'Konaklı', '9001'),
        _medas_active('KARAMAN', 'Merkez', 'Konaklı', '9002'),
        _medas_active('ANKARA', 'Merkez', 'Konaklı', '9003'),
    ]
    aedas_active = [
        _aedas_active('2670001', ['Konaklı'], ['Konak']),
        _aedas_active('2670001', ['Konaklı'], ['Konak']),
        _aedas_active('2670002', ['Başka'], ['Konak']),
    ]
    return {'name': 'active', 'station_cols': COLS, 'stations': stations,
            'medas_active': medas_active, 'aedas_active_map': aedas_active}


def _case_window():
    stations = [_st('W1', 'ANTALYA', 'Alanya', 'Konaklı'),
                _st('W2', 'KONYA', 'Selçuklu', 'Akademi'),
                _st('W3', 'AFYONKARAHİSAR', 'Dinar', 'AKTOPRAK')]
    web = [
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah.', -1),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah.', 7),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah.', 8),
        _aedas('Antalya', 'Alanya', 'ANTALYA,ALANYA,Konaklı Mah.', -2),
    ]
    medas = [
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', -1),
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', 7),
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', 8),
        _medas('KONYA', 'Selçuklu', 'Akademi Mahallesi', -2),
    ]
    oedas = [
        _oedas('Dinar', 'Etkilenen bolgeler: AKTOPRAK', -1),
        _oedas('Dinar', 'Etkilenen bolgeler: AKTOPRAK', 7),
        _oedas('Dinar', 'Etkilenen bolgeler: AKTOPRAK', 8),
        _oedas('Dinar', 'Etkilenen bolgeler: AKTOPRAK', -2),
    ]
    return {'name': 'window', 'station_cols': COLS, 'stations': stations,
            'aedas_web': web, 'medas': medas, 'oedas': oedas}


def build_cases():
    return [_case_aedas_planned(), _case_medas_planned(), _case_oedas(),
            _case_active(), _case_window()]


def run_cases():
    if not os.path.isfile(CASES_FILE):
        check('B0 sentetik vakalar var', False, '(testdata/match_cases.json)')
        return
    cases = _load(CASES_FILE)
    for case in cases:
        expected = case.pop('expected')
        actual = run_case(case, as_of=CASE_AS_OF)
        case['expected'] = expected
        compare('B %-14s (%d eşleşme)' % (case['name'], len(expected['matched'])), expected, actual)


# ------------------------------------------------------------------ çalıştır
def capture_cases():
    out = []
    for case in build_cases():
        actual = run_case(case, as_of=CASE_AS_OF)
        case['expected'] = actual
        out.append(case)
        print('CAPTURE %-14s eşleşme=%d aktif=%d tarih=%d' % (
            case['name'], len(actual['matched']), len(actual['activeMatched']),
            len(actual['dates'])), flush=True)
    _save(CASES_FILE, out)
    print('yazıldı:', CASES_FILE)


def capture_live():
    captured = {}
    orig_parse = appmod.Api._parse_station_excel

    def rec(name, fn):
        def inner(*a, **k):
            res = fn(*a, **k)
            captured[name] = res
            return res
        return inner

    outage_sources.fetch_aedas_map_data = rec('aedas_map', outage_sources.fetch_aedas_map_data)
    outage_sources.fetch_medas_outages = rec('medas', outage_sources.fetch_medas_outages)
    outage_sources.fetch_medas_active_outages = rec('medas_active', outage_sources.fetch_medas_active_outages)
    outage_sources.fetch_all_oedas_outages = rec('oedas', outage_sources.fetch_all_oedas_outages)
    appmod.Api.fetch_all_aedas_outages = rec('aedas_web', appmod.Api.fetch_all_aedas_outages)

    def rec_parse(self, filepath):
        res = orig_parse(self, filepath)
        captured['parse'] = res
        return res

    appmod.Api._parse_station_excel = rec_parse
    api = appmod.Api()
    res = api.analyze(STATION_EXCEL)
    if not res.get('success'):
        raise SystemExit('canlı analyze başarısız: %s' % res.get('error'))
    parsed, perr = captured['parse']
    assert not perr, perr
    cols = {'saha': parsed['col_saha'], 'il': parsed['col_il'],
            'ilce': parsed['col_ilce'], 'mahalle': parsed['col_mah']}
    keep = (parsed['col_saha'], parsed['col_il'], parsed['col_ilce'], parsed['col_mah'])
    stations = [{k: str(s.get(k, '')) for k in keep} for s in parsed['target_stations']]
    plan_map, act_map = captured['aedas_map']
    inputs = {'station_cols': cols, 'stations': stations, 'aedas_planned_map': plan_map,
              'aedas_active_map': act_map, 'aedas_web': captured['aedas_web'],
              'medas': captured['medas'], 'medas_active': captured['medas_active'],
              'oedas': captured['oedas']}
    _save(REAL_INPUTS, inputs)
    expected = {'as_of': datetime.now().strftime('%Y-%m-%d'), 'result': _project(res['data'])}
    _save(REAL_EXPECTED, expected)
    print('yazıldı: %s (%d saha, %d web, %d medaş, %d oedaş) / %s (eşleşme=%d)' % (
        REAL_INPUTS, len(stations), len(inputs['aedas_web']), len(inputs['medas']),
        len(inputs['oedas']), REAL_EXPECTED, len(expected['result']['matched'])))


if __name__ == '__main__':
    args = sys.argv[1:]
    if '--capture-cases' in args:
        capture_cases()
        sys.exit(0)
    if '--capture-live' in args:
        capture_live()
        sys.exit(0)
    print('Eşleştirme denkliği (donmuş veri):')
    run_real()
    run_cases()
    ok = sum(1 for r in results if r)
    print('\nSONUC: %d/%d gecti' % (ok, len(results)))
    sys.exit(0 if ok == len(results) else 1)
