"""Performans ölçüm aracı.

Kullanım:
  python perf_measure.py           -> analyze() faz süreleri (canlı ağ gerekir)
  python perf_measure.py --board   -> board raporu indeks/parse/fetch/arama + bellek
  python perf_measure.py --match   -> donmuş veriyle analyze() CPU yolu (ağ yok,
                                      karar denkliği de kontrol edilir)
"""
import time, sys, os, json

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BOARD_FILE = 'Inventory_Board_20260929_100705.csv'


def bench_board():
    import tracemalloc
    import board_parser as boardp
    from app import Api

    if not os.path.isfile(BOARD_FILE):
        print('board dosyasi yok:', BOARD_FILE)
        return 1

    api = Api.__new__(Api)
    for k, v in (('_board_report_path', None), ('_board_index', None),
                 ('_board_site_index', None), ('_board_sites', []),
                 ('_board_models', None), ('_board_site', None)):
        setattr(api, k, v)

    out = {}
    # 0) Diski onbellegi: soguk (bastan tara) vs sicak (onbellekten)
    boardp.clear_report_index_cache(BOARD_FILE)
    t = time.time()
    r_cold = api.load_board_report(BOARD_FILE)
    out['cold_load_s'] = round(time.time() - t, 2)
    t = time.time()
    r_warm = api.load_board_report(BOARD_FILE)
    out['warm_load_s'] = round(time.time() - t, 3)
    out['warm_cached'] = bool(r_warm.get('cached'))
    out['speedup'] = round(out['cold_load_s'] / max(out['warm_load_s'], 1e-6))

    # 1) Gercek sure (tracemalloc KAPALI)
    t = time.time()
    r = api.load_board_report(BOARD_FILE)
    out['index_load_s'] = round(time.time() - t, 2)
    out['sites'] = len(r.get('sites', []))
    # 2) Bellek (tracemalloc acik; sure bu yuzden yavaslar, raporlanmaz)
    tracemalloc.start()
    api.load_board_report(BOARD_FILE)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    out['mem_cur_mb'] = round(cur / 1e6)
    out['mem_peak_mb'] = round(peak / 1e6)

    t = time.time(); api.get_board_view()
    out['first_view_ms'] = round((time.time() - t) * 1000, 2)

    t = time.time()
    for s in api._board_sites[:100]:
        api.get_board_view(s)
    out['100_site_view_ms'] = round((time.time() - t) * 1000, 1)

    t = time.time(); api.fetch_board_for_site('B07_V7794_MERCANA_KEMER_MINIIBS_OD')
    out['fetch_ms'] = round((time.time() - t) * 1000, 3)

    t = time.time(); api.board_search_sites('B32_K6332_IspartaDeriOSB_SVAAC', 50)
    out['search_identity_ms'] = round((time.time() - t) * 1000, 3)

    t = time.time(); api.board_search_sites('merkez', 50)
    out['search_text_ms'] = round((time.time() - t) * 1000, 3)

    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def bench_match():
    """Donmus gercek veriyle analyze() CPU yolu (ag yok) + altin cikti denkligi."""
    import test_match_equiv as tme

    if not (os.path.isfile(tme.REAL_INPUTS) and os.path.isfile(tme.REAL_EXPECTED)):
        print('fixture yok: testdata/match_inputs.json')
        return 1
    inputs = tme._load(tme.REAL_INPUTS)
    expected = tme._load(tme.REAL_EXPECTED)
    case = {
        'name': 'frozen', 'station_cols': inputs['station_cols'], 'stations': inputs['stations'],
        'aedas_web': inputs['aedas_web'], 'aedas_planned_map': inputs['aedas_planned_map'],
        'aedas_active_map': inputs['aedas_active_map'], 'medas': inputs['medas'],
        'medas_active': inputs['medas_active'], 'oedas': inputs['oedas'],
    }
    t = time.time()
    actual = tme.run_case(case, as_of=expected['as_of'])
    dt = time.time() - t
    diffs = []
    tme._diff('', expected['result'], actual, diffs, 3)
    print(json.dumps({
        'frozen_analyze_s': round(dt, 3),
        'stations': actual['stationsCount'],
        'matched': len(actual['matched']),
        'equal_to_golden': not diffs,
        'diffs': diffs,
    }, ensure_ascii=False, indent=1))
    return 0 if not diffs else 1


def bench_analyze():
    import app as appmod

    import outage_sources
    timings = {}

    def wrap(name, fn):
        def inner(*a, **k):
            t = time.time()
            try:
                return fn(*a, **k)
            finally:
                timings[name] = round(time.time() - t, 1)
                print(f"  [{name}: {timings[name]}s]", flush=True)
        return inner

    outage_sources.fetch_aedas_map_data = wrap("aedas_map", outage_sources.fetch_aedas_map_data)
    outage_sources.fetch_medas_outages = wrap("medas_planli", outage_sources.fetch_medas_outages)
    outage_sources.fetch_medas_active_outages = wrap("medas_ariza", outage_sources.fetch_medas_active_outages)
    outage_sources.fetch_all_oedas_outages = wrap("oedas", outage_sources.fetch_all_oedas_outages)

    _real_parse = appmod.Api._parse_station_excel
    _parse_calls = {'n': 0}

    def parse_wrap(self, filepath):
        _parse_calls['n'] += 1
        t = time.time()
        try:
            return _real_parse(self, filepath)
        finally:
            key = 'excel_parse_cold' if _parse_calls['n'] == 1 else 'excel_parse_warm'
            timings[key] = round(time.time() - t, 3)
            print(f"  [{key}: {timings[key]}s]", flush=True)

    appmod.Api._parse_station_excel = parse_wrap

    import fixture_paths
    STATION_FILE = fixture_paths.station_excel() or \
        r'demo\Demo_Saha_Listesi.xlsx'

    api = appmod.Api()
    appmod.Api.fetch_all_aedas_outages = wrap("aedas_web", appmod.Api.fetch_all_aedas_outages)

    print("station excel:", STATION_FILE, "exists:", os.path.exists(STATION_FILE), flush=True)

    t0 = time.time()
    res = api.analyze(STATION_FILE)
    total = round(time.time() - t0, 1)

    out = {"total_s": total, "timings": timings, "success": res.get("success"), "error": res.get("error")}
    if res.get("success"):
        d = res["data"]
        out.update({
            "matched": len(d["matched"]),
            "active": len(d["activeMatched"]),
            "stations": d["totalStations"],
            "unique_outages": d["totalOutages"],
        })
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    if '--board' in sys.argv[1:]:
        sys.exit(bench_board())
    if '--match' in sys.argv[1:]:
        sys.exit(bench_match())
    sys.exit(bench_analyze())
