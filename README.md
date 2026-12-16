# ⚡ Akdeniz Operasyon Takip

**A Windows desktop NOC (network operations center) tool for a mobile network field operations team.**
It brings power-outage announcements, live network alarms, site inventory and team reporting into one
screen for six provinces in southern Turkey (Antalya, Burdur, Isparta, Konya, Karaman, Afyonkarahisar).

> 🇹🇷 Türkçe açıklama aşağıda: [Türkçe](#-türkçe)

> **Note on data.** This is the public showcase version of a tool used in a real operations team.
> All network data in this repository is **synthetic**. Site names, site codes, coordinates, RTN
> equipment lists and topology are produced by [`tools/make_demo_data.py`](tools/make_demo_data.py).
> Internal hosts are replaced with RFC 5737 documentation addresses (`192.0.2.x`). Outage
> announcements in `testdata/` come from the public websites of the electricity distribution companies.

---

## Screenshots

*All screenshots use the synthetic demo site list. The outage data is the real public announcements of that day.*

**Active outages matched to sites** — planned and unplanned outages per site, with summary counters
![Outage list](docs/screenshots/01-kesintiler.png)

**Outage map** — affected neighbourhoods as polygons (red: active fault, orange: ongoing planned work, yellow: planned today)
![Outage map](docs/screenshots/02-kesinti-haritasi.png)

**3D site map (MapLibre GL)** — sites coloured by construction type, columns scaled by tower height
![3D site map](docs/screenshots/03-3d-saha-haritasi.png)

**RTN microwave topology** — regional equipment graph drawn on canvas, with link types and alarm colours
![RTN topology](docs/screenshots/04-rtn-topoloji.png)

<table><tr>
<td><b>Light theme</b><br><img src="docs/screenshots/05-tema-gunduz.png" alt="Light theme"></td>
<td><b>Appearance settings</b><br><img src="docs/screenshots/06-ayarlar-gorunum.png" alt="Appearance settings"></td>
</tr></table>

## What it does

| Area | What the operator gets |
|---|---|
| **Power outages** | Planned and unplanned outages from three distribution companies (AEDAŞ, MEDAŞ, OEDAŞ) are fetched in parallel and matched to the cell site list by province, district and neighbourhood. |
| **Live alarms** | *Mains failure*, *door open* and *generator in service* alarms are read from the vendor's web OSS. Sites with both an active mains alarm and a known outage raise a desktop/Telegram notification. |
| **Outage map** | A Leaflet map shows affected neighbourhoods: active faults in red, ongoing planned work in orange, today's planned work in yellow. Neighbourhood polygons come from OpenStreetMap Nominatim (rate-limited, disk-cached). |
| **3D site view** | A MapLibre GL map with extruded site columns (height = tower height). Sites are searchable and clickable, with pitch/exaggeration controls. |
| **RTN microwave network** | An equipment snapshot is matched to sites, and the regional topology graph (≈1,000 nodes) is drawn on a canvas with zoom, search, alarm overlay and collision-free labels. |
| **OMC fault report** | Writes rows directly into the team's Excel fault report (COM automation), with date/time formatting rules and duplicate protection. |
| **Telegram bot** | Field engineers send a **voice note** ("site X, team Y, generator connected"). It is transcribed locally with faster-whisper, matched to a site and written to the report after confirmation. |
| **Browser bridge** | A Chrome MV3 extension lets the app read the operator's already-open web OSS tabs. No separate debug-mode browser is needed (details below). |
| **Themes** | Five UI themes (dark, Mediterranean, graphite, OLED, light) with a runtime colour-remap engine that keeps WCAG contrast. Accent colours, density and a performance mode are also available. |

## Architecture

```
┌──────────────── pywebview (WebView2) ─────────────────┐
│  index.html + src/app.js + src/style.css + theme.js   │  single-page UI (vanilla JS)
└──────────────▲────────────────────────────────────────┘
               │ js_api (JSON over pywebview bridge)
┌──────────────┴────────────────────────────────────────┐
│  app.py → Api (mixins: api_stations, api_ows, api_rtn,│  Python 3.11 backend
│  api_omc, api_map, api_telegram, board_api, …)        │
└───┬───────────────┬──────────────────┬────────────────┘
    │ requests      │ CDP over WebSocket│ COM (pywin32)
    ▼               ▼                  ▼
 outage sites   Chrome tabs        Excel reports
 (public APIs)  (web OSS / NMS)
                    ▲
                    │ fake DevTools endpoint on 127.0.0.1:9223
             ext_bridge.py  ◀── long-poll ──  extension/ (Chrome MV3)
```

### Interesting parts of the code

- **`ext_bridge.py` + `extension/`.** The backend talks to browser tabs through the Chrome DevTools
  Protocol. Normally that needs Chrome started with `--remote-debugging-port`. The bridge instead
  pretends to be a DevTools endpoint (`/json`, `/json/new`, a WebSocket `Runtime.evaluate`), and a
  Manifest V3 extension carries out the requests in the user's normal browser. It uses
  `chrome.scripting` in the MAIN world, with a `chrome.debugger` fallback for pages whose CSP blocks
  eval. None of the existing CDP client code had to change.
  Security: localhost only, the host header is checked, the extension endpoints accept only a
  `chrome-extension://` origin, any request with an Origin header is refused on the CDP endpoints,
  and the extension sees only a fixed allow-list of tabs.
- **`api_stations.py` / `outage_sources.py`.** The outage↔site matching is indexed by province and
  district instead of scanning every site for every outage. A frozen-clock golden test
  (`test_match_equiv.py`) proves the optimisation gives exactly the same results as before.
- **`outage_areas.py`.** Splits multi-neighbourhood announcements, geocodes them with a ≤1 req/s
  queue (active faults jump the queue) and caches polygons on disk.
- **`src/theme.js`.** Recolours the existing dark UI at runtime: it overrides stylesheet rules and
  uses a `MutationObserver` for inline styles, with memoised colour mapping and contrast correction.
  A theme switch takes about 15–20 ms.
- **`live_sources.py`.** CDP client written on raw sockets (no extra dependency), plus a
  connection-health history.
- **`telegram_bot.py` / `voice_notes.py` / `speech_to_text.py`.** Voice note → text → structured
  fields (site / team / action) with Turkish morphology rules ("kemal ekibi" → team = kemal).

### Numbers

- ~20k lines of Python, ~14k lines of JavaScript, ~9k lines of tests in 29 standalone test scripts.
- Cold start of the backend is about 0.35 s. Matching 2,500 sites against about 6,000 outage records takes about 0.3 s.

## Running it

Requirements: Windows 10/11, Python 3.11+, Microsoft Edge WebView2 (preinstalled on Windows 11).

```powershell
pip install pandas openpyxl requests urllib3 plyer pywebview pywin32 faster-whisper
python tools/make_demo_data.py     # regenerates the synthetic data (optional; already committed)
python app.py
```

Then load `demo/Demo_Saha_Listesi.xlsx` with **📂 Dosya Seç** and press **⚡ Kesintileri Çek**.
This pulls the current public outage announcements and matches them to the demo sites.
Features that need the internal OSS/NMS (live alarms, RTN refresh, MML commands) show a clear
"not connected" state in the demo.

### Tests

Each `test_*.py` is a standalone script that prints `PASS`/`FAIL` lines and exits non-zero on failure:

```powershell
Get-ChildItem test_*.py | ForEach-Object { python $_.Name }
```

A few tests drive real Excel through COM. They need Excel installed and skip when it is missing.

## Tech

Python 3.11 · pywebview / WebView2 · pandas · openpyxl · pywin32 (Excel COM) · requests ·
faster-whisper · vanilla JS · Leaflet · MapLibre GL · Chrome Extension MV3 · Chrome DevTools Protocol

---

## 🇹🇷 Türkçe

**Akdeniz Operasyon Takip**, bir mobil şebeke saha operasyon ekibi için yazdığım Windows masaüstü
uygulamasıdır. Elektrik dağıtım şirketlerinin (AEDAŞ, MEDAŞ, OEDAŞ) planlı kesinti ve arıza
duyurularını saha listesiyle eşleştirir. Mains, kapı ve jeneratör alarmlarını canlı izler. Kesinti
bölgelerini haritada ve sahaları 3B haritada gösterir. RTN mikrodalga topolojisini çizer. OMC arıza
raporuna doğrudan yazar. Telegram üzerinden gelen sesli notları yerelde metne çevirip rapora işler.

**Veri notu:** Bu repo, gerçek bir ekipte kullanılan aracın herkese açık vitrin sürümüdür.
Saha adları, kodlar, koordinatlar, RTN kasa listesi ve topoloji tamamen **uydurmadır**
(`tools/make_demo_data.py`). İç sistem adresleri dokümantasyon IP'leriyle (`192.0.2.x`)
değiştirilmiştir. `testdata/` altındaki kesinti duyuruları dağıtım şirketlerinin herkese açık
sitelerinden alınmıştır.

**Çalıştırma:** `python app.py` → **📂 Dosya Seç** ile `demo/Demo_Saha_Listesi.xlsx` → **⚡ Kesintileri Çek**.
