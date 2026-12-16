    let apiReady = false;
    let allMatched = [];       // planned
    let allActiveMatched = []; // active outages
    let allOutageAreas = [];   // mahalle düzeyinde kesinti bölgeleri (⚡ Bölgeler görünümü)
    let allStations = [];      // all stations from Excel
    let stationBySaha = {};      // exact saha -> station (built on data load)
    let stationBySahaNorm = {};  // normalized saha -> station (built on data load)
    let allDates = [];
    let selectedDate = 'all';
    let selectedCategory = 'planli';
    let lastTedasCat = 'planli';   // TEDAŞ ana sekmesi son Planlı/Arıza alt görünümünü hatırlar
    let sortStack = [{column: 'saha', direction: 'asc'}];
    // Kullanıcı bir başlığa tıklayıp kendi sıralamasını seçti mi?
    // (Girişler sekmesi varsayılan olarak en yeni açık kaydı üstte tutar.)
    let _sortTouched = false;
    let activeFilename = null;
    let autoRefreshInterval = null;
    let pinnedSahas = [];  // Array — unshift() adds to front, preserves insertion order
    let pinnedSahaMeta = {}; // { sahaName: { flag: '⚠️', note: 'metin' } }
    let _noteModalSaha = null; // currently editing saha
    let _selectedFlag = '';    // flag picked in note modal
    let isResizing = false;
    let lastRenderedData = [];
    let _lastTableRenderSignature = ''; // auto-refresh: aynı veri tekrar DOM'a yazılmasın
    let extraColNames = [];    // extra Excel column names
    let stationDataMap = {};   // sahaName -> full station data incl. extra cols

    // Lightweight non-blocking Toast notification
    let _toastTimer = null;
    function showToast(msg, type = 'success', duration = 3500) {
      const el = document.getElementById('floating-toast');
      if (!el) return;
      if (_toastTimer) clearTimeout(_toastTimer);
      el.textContent = msg;
      el.className = `show ${type}`;
      _toastTimer = setTimeout(() => {
        el.className = '';
      }, duration);
    }

    // Show results section and render table (used by OWS, Kapı, Tüm Alarmlar)
    function _showResultsPane(withRender = true) {
      const resultsSection = document.getElementById('results-section');
      if (resultsSection) {
        resultsSection.style.display = '';
      }
      if (withRender) renderTable();
    }

    // OCR state

    // Drawer state
    let _drawerSaha = null;
    let _drawerModifiedFields = {};
    
    // OWS State
    let _owsStationNames = [];
    let _owsStationItems = [];
    // "Generator in Service" alarmı Mains tablosunda da gösterilir. İki kaynaktan toplanır:
    // Kapı sekmesinin ayrı `gen_items` listesi (anahtar sözcük süzgecinden muaf, Kapı listesine
    // karışmaz) + Tüm Alarmlar listesi. Saha başına tek satır; veri yeniden çekilmez.
    const GEN_IN_SERVICE_RE = /generator\s*in\s*service|jenerat[öo]r\s*(devrede|çalış|calis)/i;
    let _kapiGenItems = [];
    function _owsGenItems() {
      const kapi = Array.isArray(_kapiGenItems) ? _kapiGenItems : [];
      const tum = (typeof _tumalarmStationItems !== 'undefined' && Array.isArray(_tumalarmStationItems))
        ? _tumalarmStationItems : [];
      const out = [];
      const seen = new Set();
      kapi.concat(tum).forEach(it => {
        if (!it || it.cleared || !GEN_IN_SERVICE_RE.test(String(it.alarmType || ''))) return;
        const k = normalizeTr(it.name || '');
        if (!k || seen.has(k)) return;
        seen.add(k);
        out.push(Object.assign({}, it, { _gen: true }));
      });
      return out;
    }
    function _owsDisplayItems() {
      const base = _owsStationItems.length > 0 ? _owsStationItems
        : _owsStationNames.map(n => ({ name: n, time: '', alarmType: '' }));
      const gens = _owsGenItems();
      if (!gens.length) return base;
      const seen = new Set(base.map(it => normalizeTr(it.name || '') + '|' + normalizeTr(it.alarmType || '')));
      return base.concat(gens.filter(g => !seen.has(normalizeTr(g.name || '') + '|' + normalizeTr(g.alarmType || ''))));
    }
    function owsUpdateBadge() {
      const badge = document.getElementById('badge-ows');
      if (!badge) return;
      const n = _owsStationNames.length + _owsGenItems().length;
      badge.textContent = n > 0 ? n : '●';
      badge.style.color = n > 0 ? '#c4b5fd' : '#f87171';
    }
    // Mains → DSP UPEU giriş gerilimi: OSSFace NE adı → {voltage, ok, ne, result}
    let _mmlVoltage = {};
    let _mmlVoltageDone = false;
    let _owsAutoTimer = null;

    // Kapı Açık State
    let _kapiStationNames = [];
    let _kapiStationItems = [];
    let _kapiAutoTimer = null;
    let _kapiInFlight = false;

    // Tüm Alarmlar State (kullanıcının tarayıcı sekmesinden canlı çekim)
    let _tumalarmStationNames = [];
    let _tumalarmStationItems = [];
    let _tumalarmAutoTimer = null;
    let _tumalarmInFlight = false;

    let _owsInFlight = false;
    let _owsLastNotifiedKey = '';
    // Aktif Mains alarmı olan + kesintisi (aktif arıza ya da BUGÜNKÜ planlı) bulunan sahalar.
    function _owsMainsOutageHits() {
      const items = _owsStationItems || [];
      if (!items.length || (!(allMatched || []).length && !(allActiveMatched || []).length)) return [];
      const mains = new Set();
      items.forEach(it => {
        if (!it || it.cleared) return;
        let st = null;
        try { st = findExcelStationCached(it); } catch (e) { st = null; }
        if (st && st.saha) mains.add(normalizeTr(st.saha));
      });
      if (!mains.size) return [];
      const d = new Date();
      const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
      const hits = [];
      (allActiveMatched || []).forEach(o => {
        if (o && mains.has(normalizeTr(o.saha || ''))) {
          hits.push({ saha: o.saha, tur: 'ariza', ilce: o.ilce || '', outage_no: o.outage_no || '',
                      baslangic: o.baslangic || '', kaynak: o.kaynak || '' });
        }
      });
      (allMatched || []).forEach(o => {
        if (o && o.tarih === today && mains.has(normalizeTr(o.saha || ''))) {
          hits.push({ saha: o.saha, tur: 'planli', ilce: o.ilce || '', tarih: o.tarih,
                      baslangic: o.baslangic || '', neden: o.neden || '' });
        }
      });
      return hits;
    }

    // Custom Station Mappings State
    let customStationMappings = {};
    try {
      customStationMappings = JSON.parse(localStorage.getItem('customStationMappings') || '{}');
    } catch (e) {
      customStationMappings = {};
    }

    let _mapModalRawName = '';

    function openManualMapModal(rawName) {
      _mapModalRawName = rawName;
      document.getElementById('manual-map-raw-name').textContent = rawName;
      document.getElementById('manual-map-search').value = '';

      const clearBtn = document.getElementById('manual-map-clear-btn');
      if (customStationMappings[rawName]) {
        clearBtn.style.display = '';
      } else {
        clearBtn.style.display = 'none';
      }

      filterManualMapList();
      document.getElementById('manual-map-modal').style.display = 'flex';
    }

    function closeManualMapModal() {
      document.getElementById('manual-map-modal').style.display = 'none';
      _mapModalRawName = '';
    }

    function filterManualMapList() {
      const query = (document.getElementById('manual-map-search').value || '').trim().toLowerCase();
      const listEl = document.getElementById('manual-map-list');

      let html = '';
      const currentMapped = customStationMappings[_mapModalRawName];
      const autoMatch = findExcelStation(_mapModalRawName);

      let filteredStations = allStations.filter(s => {
        if (!query) return true;
        const txt = (s.saha + ' ' + s.il + ' ' + s.ilce + ' ' + s.mahalle + ' ' + Object.values(s.extra || {}).join(' ')).toLowerCase();
        return txt.includes(query);
      });

      // If no custom search query, put auto-suggested or currently mapped station at the top
      if (!query) {
        const prioritySaha = currentMapped || (autoMatch ? autoMatch.saha : null);
        if (prioritySaha) {
          filteredStations.sort((a, b) => (a.saha === prioritySaha ? -1 : b.saha === prioritySaha ? 1 : 0));
        }
      }

      if (filteredStations.length === 0) {
        listEl.innerHTML = '<div style="padding:0.75rem; color:var(--text-secondary); font-size:0.8rem; text-align:center;">Uygun saha bulunamadı.</div>';
        return;
      }

      filteredStations.slice(0, 100).forEach(s => {
        const isSelected = currentMapped === s.saha;
        const extraStr = s.extra ? Object.entries(s.extra).map(([k, v]) => `${k}: ${v}`).join(' | ') : '';
        html += `
          <div style="display:flex; align-items:center; justify-content:space-between; padding:0.45rem 0.65rem; background:${isSelected ? 'rgba(59,130,246,0.2)' : 'rgba(255,255,255,0.04)'}; border:1px solid ${isSelected ? '#3b82f6' : 'rgba(255,255,255,0.08)'}; border-radius:6px;">
            <div>
              <div style="font-weight:600; font-size:0.83rem; color:${isSelected ? '#60a5fa' : '#fff'};">${s.saha} ${isSelected ? '✓ (Eşleştirilmiş)' : ''}</div>
              <div style="font-size:0.72rem; color:var(--text-secondary);">${s.il} / ${s.ilce} / ${s.mahalle} ${extraStr ? ' • ' + extraStr : ''}</div>
            </div>
            <button class="btn primary btn-sm" onclick="saveManualMapping('${(s.saha || '').replace(/'/g, "\\'")}')" style="padding:0.25rem 0.6rem; font-size:0.76rem; background:${isSelected ? '#10b981' : '#3b82f6'}; border:none; color:#fff;">
              ${isSelected ? 'Seçili' : 'Seç & Eşleştir'}
            </button>
          </div>`;
      });

      listEl.innerHTML = html;
    }

    function saveManualMapping(sahaName) {
      if (!_mapModalRawName) return;
      customStationMappings[_mapModalRawName] = sahaName;
      _fesCache.clear(); _invalidateStationFeatures();
      localStorage.setItem('customStationMappings', JSON.stringify(customStationMappings));
      closeManualMapModal();
      renderTable();
    }

    function clearManualMapping() {
      if (!_mapModalRawName) return;
      delete customStationMappings[_mapModalRawName];
      _fesCache.clear(); _invalidateStationFeatures();
      localStorage.setItem('customStationMappings', JSON.stringify(customStationMappings));
      closeManualMapModal();
      renderTable();
    }

    // Türkçe karakter eşlemesi ve tarayıcı BİR KEZ hazırlanır; eskiden her çağrıda
    // yeni bir nesne + split/map/join yapılıyordu (milyonlarca çağrıda büyük maliyet).
    const _TR_MAP = {
      'İ': 'I', 'ı': 'I', 'I': 'I', 'i': 'I',
      'Ş': 'S', 'ş': 'S',
      'Ğ': 'G', 'ğ': 'G',
      'Ü': 'U', 'ü': 'U',
      'Ö': 'O', 'ö': 'O',
      'Ç': 'C', 'ç': 'C'
    };
    const _TR_RE = /[İıIŞşĞğÜüÖöÇç]/g;

    function normalizeTr(s) {
      if (!s) return '';
      return String(s).toUpperCase().replace(_TR_RE, c => _TR_MAP[c] || c).trim();
    }

    // Saha kimlik token'ları — app.py extract_site_identities ile AYNI kural.
    // E3085 ≠ D3085: kod benzerliği eşleşme sayılmaz, alt-dize (substring)
    // eşleşmesi de yok — yanlış sahanın jeneratörü "çalışıyor" sayılmaz.
    function siteIdKeys(name) {
      const keys = new Set();
      const raw = normalizeTr(name);
      if (!raw) return keys;
      const tokens = raw.match(/[A-Z0-9]+/g) || [];
      for (const p of tokens) {
        if (p.length > 10) continue;
        if (/^(?:EN|B|GL|SR|TN)\d{2}$/.test(p)) continue;
        if (/^[A-Z]\d{3,5}$/.test(p)) keys.add(p);
        else if (/^\d{4,6}$/.test(p)) {
          keys.add(p);
          if (p.length === 4) keys.add(p.padStart(5, '0'));
        }
      }
      return keys;
    }

    const GENERIC_STOP_WORDS = new Set([
      'SAHA','ECOSITE','OD','SAAC','SAAAC','GSM','LTE','2G','3G','4G','5G','KOYU','KOY','SVA','SVAAC',
      'MAHALLESI','MAHALLE','MAH','MH','TRAFO','TR','MERKEZ','DISTRIBUTION','FEEDER','LINE','CVI','AG','OG',
      'KUTU','KABIN','PANO','SOK','SOKAGI','CAD','CADDESI','ILCE','IL','KASABA','GES','RES','HES','SATAC','SVTAC',
      'ATN','VRD','LIMAN','MOB','TOWER','ROOFTOP','KULE','BINA','BELEDIYE','YOLU','YOL','KAVSAK','PARK','ALAN','PROJE','AKTIF','PASIF',
      'ANTALYA','KONYA','BURDUR','ISPARTA','AKSARAY','KARAMAN','AFYON'
    ]);

    // ---- Saha özellikleri önbelleği ---------------------------------------------
    // findExcelStation her alarm için TÜM saha listesini geziyor. Saha başına
    // normalize/token/extra hesabını HER SEFERİNDE yapmak 374 alarmda ~11 sn
    // sürüyordu; bu özellikler saha listesi değişmedikçe BİR KEZ hesaplanır.
    let _stationFeatArr = null;
    let _stationFeatOwner = null;

    function _invalidateStationFeatures() {
      _stationFeatArr = null;
      _stationFeatOwner = null;
    }

    function _stationFeatures() {
      if (_stationFeatOwner === allStations && _stationFeatArr) return _stationFeatArr;
      const arr = new Array(allStations.length);
      for (let i = 0; i < allStations.length; i++) {
        const s = allStations[i];
        const norm = normalizeTr(s.saha || '');
        const toks = norm.split(/[^A-Z0-9]+/).filter(t => t.length >= 2);
        const all = new Set(toks);
        const codes = new Set();
        const numbers = new Set();
        for (const t of toks) {
          if (/^[A-Z]\d{3,5}$/i.test(t)) codes.add(t);
          else if (/^\d{4,6}$/.test(t)) numbers.add(t);
        }
        if (s.extra) {
          for (const val of Object.values(s.extra)) {
            if (!val) continue;
            const et = normalizeTr(String(val)).split(/[^A-Z0-9]+/).filter(t => t.length >= 2);
            for (const t of et) {
              all.add(t);
              if (/^[A-Z]\d{3,5}$/i.test(t)) codes.add(t);
              else if (/^\d{4,6}$/.test(t)) numbers.add(t);
            }
          }
        }
        arr[i] = { s: s, norm: norm, all: all, codes: codes, numbers: numbers,
                   mahalleNorm: normalizeTr(s.mahalle || ''), ilceNorm: normalizeTr(s.ilce || '') };
      }
      _stationFeatArr = arr;
      _stationFeatOwner = allStations;
      return arr;
    }

    function findExcelStation(itemObj) {
      if (!itemObj || !allStations || allStations.length === 0) return null;

      const rawName = typeof itemObj === 'string' ? itemObj : (itemObj.name || '');
      if (!rawName) return null;

      // 0. CHECK CUSTOM MANUAL MAPPING FIRST
      if (customStationMappings[rawName]) {
        const mappedSaha = customStationMappings[rawName];
        const s = stationBySaha[mappedSaha];
        if (s) return s;
      }

      const rawNorm = normalizeTr(rawName);
      const rawTokens = rawNorm.split(/[^A-Z0-9]+/).filter(t => t.length >= 2);
      if (rawTokens.length === 0) return null;

      // Extract search features from raw input
      const rawCodes = rawTokens.filter(t => /^[A-Z]\d{3,5}$/i.test(t));
      const rawNumbers = rawTokens.filter(t => /^\d{4,6}$/.test(t));
      const rawDistinctWords = rawTokens.filter(t =>
        t.length >= 3 &&
        !GENERIC_STOP_WORDS.has(t) &&
        !/^[A-Z]\d{3,5}$/i.test(t) &&
        !/^\d+$/.test(t) &&
        !/^(GL|EN|SR|B|OD)\d{2}$/i.test(t)
      );

      const rawLongEnough = rawNorm.length > 6;
      const feats = _stationFeatures();
      let bestStation = null;
      let bestScore = 0;

      for (let fi = 0; fi < feats.length; fi++) {
        const f = feats[fi];
        const sNorm = f.norm;
        const allSTokens = f.all;
        let score = 0;

        // 1. Exact full match
        if (sNorm === rawNorm) {
          score += 10000;
        }

        // 2. Substring full match (only for long strings to avoid false triggers)
        if (rawLongEnough && sNorm.length > 6) {
          if (sNorm === rawNorm || sNorm.includes(rawNorm) || rawNorm.includes(sNorm)) {
            score += 5000;
          }
        }

        // 3. Site Code match (e.g. V6922, B4783, B5298)
        let codeMatched = false;
        for (const rc of rawCodes) {
          if (allSTokens.has(rc)) {
            score += 4000;
            codeMatched = true;
          }
        }
        if (rawCodes.length > 0 && f.codes.size > 0 && !codeMatched) {
          score -= 3000; // Code mismatch penalty
        }

        // 4. Station ID Number match (e.g. 30233, 69683)
        let numberMatched = false;
        for (const rn of rawNumbers) {
          if (allSTokens.has(rn)) {
            score += 3500;
            numberMatched = true;
          }
        }
        if (rawNumbers.length > 0 && f.numbers.size > 0 && !numberMatched) {
          score -= 3000; // Number mismatch penalty
        }

        // 5. Distinctive Name Word matches (e.g. HASKIZILOREN, CAKIS, SERIK)
        let wordMatchCount = 0;
        for (const w of rawDistinctWords) {
          if (allSTokens.has(w) || (f.mahalleNorm && f.mahalleNorm.includes(w)) || (f.ilceNorm && f.ilceNorm.includes(w))) {
            score += (w.length >= 6 ? 2000 : 1000);
            wordMatchCount++;
          }
        }

        // Bonus if all distinctive words matched
        if (rawDistinctWords.length > 0 && wordMatchCount === rawDistinctWords.length) {
          score += 1500;
        }

        if (score > bestScore) {
          bestScore = score;
          bestStation = f.s;
        }
      }

      if (bestScore >= 1000) {
        return bestStation;
      }
      return null;
    }


    function setStatus(text, type) {
      const el = document.getElementById('loader-status');
      el.textContent = text;
      el.className = 'status-msg' + (type ? ' ' + type : '');
    }

    // ===== ÇALIŞAN KODUN TAZELİĞİ (pencere ↔ disk) =====
    // Bu pencere AÇILIRKEN yüklenen kod ile diskteki sürüm karşılaştırılır. Kod
    // açılıştan sonra değişmişse pencere ESKİ sürümü çalıştırıyordur (bkz. HANDOFF
    // §6.1.7) → durum satırında uyarı + yeniden başlatma önerisi. Karşılaştırmayı
    // backend yapar (`get_code_freshness`): açılışta alınan (mtime, boyut) anlık
    // görüntüsü ile diskteki hâli kıyaslar. Durum satırı küçültmede de görünür kalır.
    let _codeStale = null;
    const CODE_FRESHNESS_MS = 60000;
    function _codeStaleText(info) {
      const list = (info && info.changed) || [];
      const first = list[0] || {};
      const extra = list.length > 1 ? ' +' + (list.length - 1) + ' dosya' : '';
      const when = first.mtime ? ' · ' + first.mtime : '';
      return '⚠️ Kod güncellenmiş (' + (first.path || 'kaynak') + when + extra + ') — ' +
             'bu pencere ESKİ sürümü çalıştırıyor. Değişikliklerin görünmesi için ' +
             'uygulamayı KesintiTakip.vbs ile yeniden başlatın.';
    }
    async function codeFreshnessCheck() {
      if (!_apiHas('get_code_freshness')) return;
      try {
        const info = await _apiCall('get_code_freshness');
        if (!info || !info.stale) { _codeStale = null; return; }
        _codeStale = info;
        setStatus(_codeStaleText(info), 'warn');
      } catch (e) { /* tazelik kontrolü sessizce geçilsin */ }
    }
    function codeFreshnessInit() {
      codeFreshnessCheck();                          // açılışta hemen
      setInterval(codeFreshnessCheck, CODE_FRESHNESS_MS);
    }

    // ===== CANLI KAYNAKLAR (sağ üst yeşil gösterge) =====
    // Canlı işler Chrome debug portu (9222) + OSSFace sekmeleri üzerinden yürür
    // (Mains/Kapı/Tüm Alarmlar, 🔍 Saha/Main Topology, MML Command). Backend
    // `live_sources_status` portu, OSSFace sekmelerini ve MML Command sayfasını
    // yoklar; bağlıysa sağ üstte YEŞİL "Canlı kaynak bağlı" yanar, değilse turuncu
    // gösterge + nasıl bağlanacağı ipucu görünür. Tıklayınca hemen yeniden kontrol eder.
    const LIVE_STATUS_MS = 30000;
    const LIVE_WATCH_MS = 3000;      // bağlanma denemesinden sonra: 3 sn'de bir yokla
    const LIVE_WATCH_TRIES = 40;     // en fazla ~2 dk (kullanıcı giriş yaparken bekler)
    let _liveWatch = null, _liveBusy = false;
    function liveStatusPaint(info) {
      const b = document.getElementById('live-src-badge');
      if (!b) return;
      const ok = !!(info && info.connected);
      const sum = (info && info.summary) || 'durum okunamadı';
      b.textContent = ok ? 'Canlı kaynak bağlı' : 'Canlı kaynak yok';
      b.className = 'live-badge ' + (ok ? 'ok' : 'off');
      b.title = (ok ? 'Canlı kaynaklar bağlı — ' : 'Canlı kaynaklar bağlı değil — ') + sum +
                (ok ? '' : (info && info.hint ? '\n' + info.hint : '')) +
                (ok ? '\n(tıkla: yeniden kontrol)' : "\n(tıkla: Chrome'u aç & bağlan)") +
                (info && info.history && info.history.detail ? '\n\n' + info.history.detail : '');
      liveHistoryPaint(info);
    }
    // Gösterge altındaki iki satır: (1) son bağlanma + kaç kez düştü (kalıcı),
    // (2) haftalık güvenilirlik özeti. Bilgi gelmezse mevcut metin korunur.
    function liveHistoryPaint(info) {
      const hist = document.getElementById('live-src-hist');
      const week = document.getElementById('live-src-week');
      const h = (info && info.history) || {};
      const line = (info && (info.historyLine || h.line)) || '';
      const wline = (info && (info.weeklyLine || h.weeklyLine)) || '';
      if (hist && line) {
        hist.textContent = line;
        hist.title = (h.detail || 'Canlı kaynak geçmişi (kalıcı)') + '\n(tıkla: ayrıntı)';
      }
      if (week && wline) {
        week.textContent = wline;
        week.title = (h.weeklyDetail || 'Haftalık güvenilirlik') + '\n(tıkla: gün gün döküm)';
      }
    }
    // Geçmiş/haftalık satırına tıklayınca ayrıntılı döküm bildirim olarak gösterilir
    function liveHistoryClick(which) {
      const el = document.getElementById(which === 'week' ? 'live-src-week' : 'live-src-hist');
      const t = (el && el.title) || (el && el.textContent) || '';
      if (t) showToast(t.replace(/\n/g, ' · '), 'info', 8000);
    }
    // Bağlanma denemesi sürerken göstergeyi "Bağlanıyor…" durumunda tutar
    function liveStatusBusy(on, text) {
      if (!on) return;
      const b = document.getElementById('live-src-badge');
      if (!b) return;
      b.textContent = text || 'Bağlanıyor…';
      b.className = 'live-badge wait';
      b.title = 'Canlı kaynaklar hazırlanıyor… (Chrome debug portu + MML Command sekmesi)';
    }
    function liveStatusClearWatch() {
      if (_liveWatch) { clearInterval(_liveWatch); _liveWatch = null; }
    }
    // Bağlanma denemesinden sonra HIZLI yoklama: bağlantı (örn. kullanıcı giriş yapınca)
    // gelir gelmez gösterge kendiliğinden YEŞİLE döner.
    function liveStatusWatch() {
      liveStatusClearWatch();
      let n = 0;
      _liveWatch = setInterval(async () => {
        n += 1;
        const info = await liveStatusCheck(false);
        if (info && info.connected) {
          liveStatusClearWatch();
          showToast('✅ Canlı kaynak bağlandı — ' + ((info && info.summary) || ''), 'success', 6000);
        } else if (n >= LIVE_WATCH_TRIES) {
          liveStatusClearWatch();
        }
      }, LIVE_WATCH_MS);
    }
    async function liveStatusCheck(manual) {
      if (_liveBusy) return null;             // bağlanma sürerken durumu ezme
      if (!_apiHas('live_sources_status')) {
        if (manual) showToast('Backend hazır değil.', 'error');
        return null;
      }
      try {
        const info = await _apiCall('live_sources_status');
        liveStatusPaint(info);
        if (manual) {
          const ok = !!(info && info.connected);
          showToast((ok ? '✅ ' : '⚠️ ') + ((info && info.summary) || 'canlı kaynak durumu'),
                    ok ? 'success' : 'error', 5000);
        }
        return info;
      } catch (e) {
        if (manual) showToast('Canlı kaynak kontrolü başarısız: ' + ((e && e.message) || e), 'error');
        return null;
      }
    }
    // Göstergeye tıklama: bağlıysa yeniden kontrol eder; değilse Chrome'u debug portuyla
    // açıp MML Command sekmesini hazırlar, sonra bağlantı gelene kadar bekler (hızlı yoklama).
    async function liveStatusClick() {
      if (_liveBusy) return;
      const info = await liveStatusCheck(false);
      // Göstergeye tıklayınca çalışma sekmelerinden (Mains · Kapı · MML · Main Topology · RTN · ATN)
      // açık olmayanları tek seferde aç — her birini elle açmaya gerek kalmasın.
      if (_apiHas('oss_open_all_tabs')) {
        try {
          let kapiUrl = '';
          try { kapiUrl = localStorage.getItem('userKapiUrl') || ''; } catch (e) {}
          const owsEl = document.getElementById('ows-url-input');
          const r = await _apiCall('oss_open_all_tabs', {
            mains: owsEl ? owsEl.value.trim() : '', kapi: kapiUrl
          });
          if (r && r.success && r.opened > 0) {
            const lbl = {mains:'Mains', kapi:'Kapı', mml:'MML', topo:'Main Topology', rtn:'RTN', atn:'ATN'};
            const açılan = Object.keys(r.detail || {}).filter(k => r.detail[k] === 'açıldı').map(k => lbl[k] || k);
            if (açılan.length) showToast('📑 Açılan sekmeler: ' + açılan.join(' · '), 'info', 4000);
          }
        } catch (e) {}
      }
      if (info && info.connected) {
        showToast('✅ ' + ((info && info.summary) || 'Canlı kaynaklar bağlı'), 'success', 5000);
        return;
      }
      if (!_apiHas('live_sources_connect')) {
        if (info) {
          showToast('⚠️ ' + ((info && info.summary) || '') +
                    ((info && info.hint) ? ' — ' + info.hint : ''), 'error', 6000);
        }
        return;
      }
      _liveBusy = true;
      liveStatusBusy(true, 'Bağlanıyor…');
      try {
        const res = await _apiCall('live_sources_connect');
        _liveBusy = false;
        liveStatusPaint(res);
        const steps = (res && res.steps) || [];
        const last = steps.length ? steps[steps.length - 1] : '';
        if (res && res.connected) {
          showToast('✅ Canlı kaynak bağlandı — ' + ((res && res.summary) || ''), 'success', 6000);
        } else if (res && res.success === false) {
          showToast('❌ ' + ((res && res.error) || 'Bağlanma denemesi başarısız'), 'error', 8000);
        } else {
          // Arıza değil, yapılacak iş var (ör. MML oturumu) → 'info' bildirimi
          showToast('⏳ ' + (last ? last + ' ' : '') + ((res && res.hint) || ''), 'info', 8000);
          liveStatusWatch();                  // bağlantı gelince gösterge yeşile döner
        }
      } catch (e) {
        showToast('Canlı kaynak kontrolü başarısız: ' + ((e && e.message) || e), 'error');
      } finally {
        _liveBusy = false;
      }
    }
    function liveStatusInit() {
      liveStatusCheck(false);                        // açılışta hemen
      setInterval(() => { if (!_liveBusy) liveStatusCheck(false); }, LIVE_STATUS_MS);
    }

    // pywebview köprüsü: sayfa yüklenirken `window.pywebview.api` nesnesi BOŞ olabilir
    // (yöntemler gecikmeli bağlanır). Doğrudan çağrı yapılırsa konsola
    // "window.pywebview.api.find_excel_files is not a function" hatası düşer.
    function _apiHas(name) {
      return !!(window.pywebview && window.pywebview.api &&
                typeof window.pywebview.api[name] === 'function');
    }
    // Yöntem gelene kadar kısa aralıklarla bekler (varsayılan ~3 sn)
    async function _apiWait(name, tries, step) {
      tries = tries || 20; step = step || 150;
      for (let i = 0; i < tries; i++) {
        if (_apiHas(name)) return true;
        await new Promise(r => setTimeout(r, step));
      }
      return _apiHas(name);
    }
    // Köprü hazır olunca çağırır; hiç gelmezse anlaşılır bir hata fırlatır
    async function _apiCall(name, ...args) {
      if (!await _apiWait(name)) throw new Error('Uygulama köprüsü hazır değil (' + name + ')');
      return window.pywebview.api[name](...args);
    }
    // Köprü GEÇ gelirse PES ETME: yöntem göründüğü anda verilen işi bir kez çalıştır.
    // (pywebview nesnesi bazı açılışlarda geç/boş oluşuyor; kullanıcı pencereyi
    // kapatıp açmak zorunda kalmamalı.)
    function _apiWhenReady(name, fn, tries, step) {
      let i = 0;
      const tick = async () => {
        if (_apiHas(name)) { try { await fn(); } catch (e) {} return; }
        if (++i >= (tries || 400)) return;                 // ~60 sn
        setTimeout(tick, step || 150);
      };
      tick();
    }

    async function loadExcelList() {
      const container = document.getElementById('excel-list');
      if (!container) return;
      if (!_apiHas('find_excel_files')) {
        // Köprü henüz gelmedi → beklet + gelince KENDİLİĞİNDEN yükle (pes etme)
        if (!container.dataset.bridgeWait) {
          container.dataset.bridgeWait = '1';
          container.innerHTML = '<div class="no-files"><p>⏳ Uygulama köprüsü bekleniyor…</p></div>';
          _apiWhenReady('find_excel_files', () => loadExcelList(), 400, 150);
        }
        return;
      }
      delete container.dataset.bridgeWait;
      try {
        const files = await _apiCall('find_excel_files');
        if (files.length === 0) {
          container.innerHTML = `
            <div class="no-files">
              <span class="no-files-icon">📂</span>
              <p>Klasörde saha listesi bulunamadı.</p>
              <p class="hint">Excel (.xlsx/.xls) veya Google Earth (.kmz/.kml) dosyasını klasöre kopyalayın ya da buraya sürükleyin.</p>
            </div>`;
        } else {
          let html = '<div class="file-cards">';
          files.forEach(f => {
            const isKmz = f.kind === 'kmz' || /\.(kmz|kml)$/i.test(f.name);
            html += `
              <div class="file-card">
                <div class="file-info">
                  <span class="file-icon">${isKmz ? '🗺️' : '📊'}</span>
                  <div>
                    <div class="file-name">${f.name}</div>
                    <div class="file-size">${f.size} KB</div>
                  </div>
                </div>
                <div style="display:flex; gap:0.4rem; align-items:center;">
                  <button class="btn primary" onclick="loadStationsFast('${f.name.replace(/'/g, "\\'")}')" style="font-size:0.78rem; padding:0.35rem 0.75rem;" title="Sahaları Yükle ve Listele">📋 Sahaları Aç</button>
                </div>
              </div>`;
          });
          html += '</div>';
          container.innerHTML = html;
        }
      } catch (e) {
        container.innerHTML = '<div class="no-files"><p>⚠️ Dosya listesi alınamadı: ' + _esc(e.message) + '</p></div>';
        // Köprü bu arada düşmüşse PES ETME: bekleme durumuna dön, yöntem gelince kendini
        // tekrar yükler (kullanıcıya pencereyi yeniden başlatmasını söyleyen mesaj gösterilmez).
        if (!_apiHas('find_excel_files')) loadExcelList();
      }
    }


    function formatDate(dateStr) {
      if (!dateStr) return '-';
      const parts = dateStr.split('-');
      if (parts.length === 3) return `${parts[2]}.${parts[1]}.${parts[0]}`;
      return dateStr;
    }

    function setThLabel(th, text) {
      if (!th) return;
      let label = th.querySelector('.th-label');
      if (!label) {
        const sortIcon = th.querySelector('.sort-icon');
        const resizer = th.querySelector('.resizer');
        label = document.createElement('span');
        label.className = 'th-label';
        label.textContent = text;
        th.innerHTML = '';
        th.appendChild(label);
        if (sortIcon) th.appendChild(sortIcon);
        if (resizer) th.appendChild(resizer);
      } else {
        label.textContent = text;
      }
    }

    function updateUIForCategory(cat) {
      // Show/hide date filter (only for planli)
      document.getElementById('date-section').style.display = cat === 'planli' ? '' : 'none';

      // Show/hide pin sort checkbox and clear button (only for takip)
      const pinSortContainer = document.getElementById('pin-sort-container');
      if (pinSortContainer) {
        pinSortContainer.style.display = (cat === 'takip' || cat === 'ows' || cat === 'kapi' || cat === 'tumalarm') ? 'inline-flex' : 'none';
      }
      const clearPinsBtn = document.getElementById('clear-pins-btn');
      if (clearPinsBtn) {
        clearPinsBtn.style.display = cat === 'takip' ? '' : 'none';
      }

      // Update table headers
      const thTip = document.getElementById('th-tip');
      const thTarih = document.getElementById('th-tarih');
      const thSaat = document.getElementById('th-saat');
      const thNeden = document.getElementById('th-neden');

      const titles = {
        planli: '⚡ TEDAŞ · Planlı Kesintiler',
        ariza: '⚡ TEDAŞ · Aktif Arızalar',
        all: '🔍 Arama Sonuçları',
        msearch: '🔍 Saha Arama Sonuçları (Kesintili & Kesintisiz)',
        takip: '⭐ Takip Edilen Sahalar',
        sahalar: '📋 Tüm Saha Listesi',
        kapi: '🚪 Kapı Açık — Canlı Alarm Sahaları',
        ows: '⚡ Mains — Canlı Alarm Sahaları',
        tumalarm: '🚨 Tüm Alarmlar — Canlı Alarm Listesi',
        jenerator: '⚡ Çalışan Jeneratörler (OMC Raporu)',
        girisler: '🚪 Girişler — Çıkış Girilmemiş Aktif Çalışmalar',
        board: '🏗️ Görsel Board & Saha Envanter Analizi',
        mml: '🛠️ MML Komut',
        harita: '🗺️ Saha & Ekip Haritası'
      };
      document.getElementById('results-title').textContent = titles[cat] || '';

      if (cat === 'jenerator' || cat === 'girisler') {
        const isGenTab = cat === 'jenerator';
        thTip.style.display = '';
        setThLabel(thTip, 'Durum');
        thTarih.style.display = '';
        setThLabel(thTarih, isGenTab ? 'Start Tarihi' : 'Giriş Tarihi');
        thSaat.style.display = '';
        setThLabel(thSaat, isGenTab ? 'Start Saati' : 'Giriş Saati');
        thNeden.style.display = '';
        setThLabel(thNeden, 'Açıklama & İşlem');
      } else {
        setThLabel(thTip, 'Tip');
        setThLabel(thTarih, 'Tarih');
        setThLabel(thSaat, 'Saat Aralığı');
        setThLabel(thNeden, cat === 'tumalarm' ? 'Alarm Adı' : 'Neden');
        if (cat === 'ariza') {
          thTip.style.display = 'none';
          thTarih.style.display = 'none';
          thSaat.style.display = '';
          thNeden.style.display = '';
        } else if (cat === 'kapi' || cat === 'tumalarm') {
          thTip.style.display = '';
          thTarih.style.display = '';
          thSaat.style.display = '';
          thNeden.style.display = '';
        } else if (cat === 'ows') {
          thTip.style.display = '';
          thTarih.style.display = 'none';
          thSaat.style.display = 'none';
          thNeden.style.display = '';
        } else if (cat === 'all' || cat === 'msearch' || cat === 'takip') {
          thTip.style.display = '';
          thTarih.style.display = '';
          thSaat.style.display = '';
          thNeden.style.display = '';
        } else if (cat === 'sahalar') {
          thTip.style.display = 'none';
          thTarih.style.display = 'none';
          thSaat.style.display = 'none';
          thNeden.style.display = 'none';
        } else { // planli
          thTip.style.display = 'none';
          thTarih.style.display = '';
          thSaat.style.display = '';
          thNeden.style.display = '';
        }
      }

      // Append extra Excel column headers dynamically
      const thead = document.querySelector('#results-table thead tr');
      // Remove previously added extra headers
      thead.querySelectorAll('.th-extra').forEach(el => el.remove());
      if (extraColNames.length > 0 && cat !== 'jenerator' && cat !== 'girisler') {
        extraColNames.forEach((col, i) => {
          const th = document.createElement('th');
          th.className = `th-extra col-extra col-x${i}`;
          th.setAttribute('data-column', 'extra');
          th.title = col;
          th.style.cssText = 'min-width:110px; max-width:180px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;';
          th.innerHTML = `<span class="th-label">${col}</span>`;
          thead.appendChild(th);
        });
      }
      initResizers();
      initColumnDrag();
    }

    function onMasterSearch() {
      const q = document.getElementById('master-search').value.trim();
      if (q.length > 0) {
        selectedCategory = 'msearch';
        // Update tab visuals — no active tab during global search
        if (document.getElementById('tab-tedas')) document.getElementById('tab-tedas').className = 'category-tab';
        if (document.getElementById('tedas-subtabs')) document.getElementById('tedas-subtabs').style.display = 'none';
        document.getElementById('tab-takip').className = 'category-tab';
        document.getElementById('tab-sahalar').className = 'category-tab';
        if (document.getElementById('tab-kapi')) document.getElementById('tab-kapi').className = 'category-tab';
        if (document.getElementById('tab-ows')) document.getElementById('tab-ows').className = 'category-tab';
        if (document.getElementById('tab-tumalarm')) document.getElementById('tab-tumalarm').className = 'category-tab';
        if (document.getElementById('tab-jenerator')) document.getElementById('tab-jenerator').className = 'category-tab';
        if (document.getElementById('tab-girisler')) document.getElementById('tab-girisler').className = 'category-tab';
        if (document.getElementById('tab-mml')) document.getElementById('tab-mml').className = 'category-tab';
        if (document.getElementById('tab-saha')) document.getElementById('tab-saha').className = 'category-tab';
        updateUIForCategory('msearch');
      } else {
        // Revert to planli
        selectCategory('planli');
        return;
      }
      renderTable();
    }

    // ===== RTN ALT SEKMELERİ (Tüm Alarmlar · Temp · EAS · Main Topology · Saha) =====
    const RTN_SUBS = ['alarm', 'temp', 'eas', 'topo', 'saha'];
    function selectRtnSub(key) {
      if (!RTN_SUBS.includes(key)) key = 'alarm';
      RTN_SUBS.forEach(k => {
        const pane = document.getElementById('rtn-pane-' + k);
        if (pane) pane.style.display = (k === key) ? '' : 'none';
        const tab = document.getElementById('rtn-sub-' + k);
        if (tab) tab.classList.toggle('active', k === key);
      });
      try { localStorage.setItem('userRtnSub', key); } catch (e) {}
      rtnAlarmsActivate(key);   // canlı alarm alt sekmeleri: oto. yenileme + ilk yükleme
      rtnTopoActivate(key);     // Main Topology panosu: tembel yükleme + tuval tazeleme
      // 🏷️ Saha alt sekmesi = RTN Kasaları paneli (alt kategori sekmesi kaldırıldı).
      // Ana RTN sekmesi görünürken yükle; açılışta gizliyse selectMaster('rtn') yükler.
      if (key === 'saha') {
        const master = document.getElementById('master-rtn');
        if (master && master.style.display !== 'none') setTimeout(rtnInitTab, 0);
      }
    }
    function initRtnSubs() {
      let k = 'alarm';
      try { k = localStorage.getItem('userRtnSub') || 'alarm'; } catch (e) {}
      selectRtnSub(k);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initRtnSubs);
    else initRtnSubs();

    // ===== RTN CANLI ALARM SEKMELERİ (Tüm Alarmlar · Temp · EAS) =====
    // Veri, api_rtn.rtn_alarms_read ile gelir: Python, NMS sekmesindeki görünümün
    // KENDİ isteğini (1103 alarm listesi / 1099 yoklama) pasif kancayla yakalar ve
    // aynısını yalnız `from/to` büyüterek tekrarlar. Burada yalnız gösterim +
    // oto. yenileme vardır. Aralık kalıcıdır; yalnız RTN ana sekmesi görünürken ve
    // o an açık olan alt sekme için çalışır (üç görünümü birden yoklamaz).
    const RTN_ALARM_KINDS = ['alarm', 'temp', 'eas'];
    const RTN_ALARM_META = {
      alarm: { icon: '🚨', label: 'Tüm Alarmlar' },
      temp:  { icon: '🌡️', label: 'Temp' },
      eas:   { icon: '🔌', label: 'EAS' }
    };
    const RTN_ALARM_REFRESH_STORAGE = 'userRtnAlarmRefreshSec';
    const RTN_ALARM_TABLE_MAX_H = '460px';
    const _rtnAlarmState = {};
    RTN_ALARM_KINDS.forEach(k => {
      _rtnAlarmState[k] = { items: [], total: 0, q: '', onlyActive: false, sort: null,
                            inFlight: false, loaded: false, lastAt: 0, tpl: '' };
    });
    let _rtnAlarmTimer = null;
    let _rtnAlarmActiveKind = 'alarm';

    function _rtnSevLabel(sev) {
      return ({ 1: 'L1 · Kritik', 2: 'L2 · Major', 3: 'L3 · Minor', 4: 'L4 · Uyarı' })[sev] || ('Sev ' + sev);
    }
    const _RTN_ALARM_COLS = [
      { key: 'status', label: 'Durum',      val: a => (a.cleared ? 1 : 0), w: '86px' },
      { key: 'sev',    label: 'Önem',       val: a => Number(a.sev || 9), w: '92px' },
      { key: 'me',     label: 'Kasa',       val: a => String(a.me || '').toLocaleLowerCase('tr-TR') },
      { key: 'al',     label: 'Alarm',      val: a => String(a.al || '').toLocaleLowerCase('tr-TR') },
      { key: 'first',  label: 'İlk Oluş',   val: a => String(a.first || ''), w: '132px' },
      { key: 'last',   label: 'Son Oluş',   val: a => String(a.last || ''), w: '132px' },
      { key: 'count',  label: 'Tekrar',     val: a => Number(a.count || 0), w: '62px' },
      { key: 'moi',    label: 'Nesne',      val: a => String(a.moi || '') },
      { key: 'ack',    label: 'Onaylayan',  val: a => String(a.ackUser || '~') },
      { key: 'clear',  label: 'Temizleyen', val: a => String(a.clearUser || '~') },
      { key: 'id',     label: 'ID',         val: a => String(a.id || ''), w: '64px' }
    ];

    function rtnAlarmsSortBy(kind, key) {
      const st = _rtnAlarmState[kind];
      st.sort = (st.sort && st.sort.key === key) ? { key: key, dir: -st.sort.dir } : { key: key, dir: 1 };
      rtnAlarmsRender(kind);
    }
    function rtnAlarmsFilter(kind, val) {
      _rtnAlarmState[kind].q = val || '';
      rtnAlarmsRender(kind);
    }
    function rtnAlarmsOnlyActive(kind, cb) {
      _rtnAlarmState[kind].onlyActive = !!(cb && cb.checked);
      rtnAlarmsRender(kind);
    }
    function rtnAlarmsFilterClear(kind) {
      const st = _rtnAlarmState[kind];
      st.q = ''; st.sort = null; st.onlyActive = false;
      rtnAlarmsRender(kind);
    }

    function _rtnAlarmTh(kind, col) {
      const s = _rtnAlarmState[kind].sort;
      const on = !!(s && s.key === col.key);
      return '<th onclick="rtnAlarmsSortBy(\'' + kind + '\',\'' + col.key + '\')" title="Sıralamak için tıkla" ' +
        'style="padding:0.3rem 0.45rem; cursor:pointer; user-select:none; white-space:nowrap; position:sticky; ' +
        'top:0; z-index:2; background:#151b2b; color:' + (on ? '#e2e8f0' : 'var(--text-secondary)') + '; ' +
        'box-shadow:inset 0 -1px 0 rgba(255,255,255,0.12);' + (col.w ? ' width:' + col.w + ';' : '') + '">' +
        _esc(col.label) + (on ? (s.dir > 0 ? ' <span style="color:#5eead4;">▲</span>' : ' <span style="color:#5eead4;">▼</span>') : '') +
        '</th>';
    }

    function rtnAlarmsRender(kind) {
      const st = _rtnAlarmState[kind];
      const body = document.getElementById('rtn-' + kind + '-body');
      if (!body) return;
      let rows = st.items.filter(a => !st.onlyActive || !a.cleared);
      if (String(st.q || '').trim()) {
        rows = rows.filter(a => _sahaMatch(st.q, [a.me, a.al, a.moi, a.moc, a.id, a.first, a.last,
          a.ackUser, a.clearUser, a.nativeMeDn, a.eventType, _rtnSevLabel(a.sev)]));
      }
      if (st.sort) {
        const col = _RTN_ALARM_COLS.find(c => c.key === st.sort.key);
        if (col) rows = rows.slice().sort((x, y) => st.sort.dir * _sahaCmp(col.val(x), col.val(y)));
      } else {
        // Varsayılan: aktifler üstte, en son oluşan önce (saha tablosuyla aynı dil)
        rows = rows.slice().sort((a, b) => (a.cleared ? 1 : 0) - (b.cleared ? 1 : 0)
          || String(b.last || '').localeCompare(String(a.last || '')));
      }
      // Özet rozetleri: seviye sayıları + aktif/temizlenen/onaylı
      const sevCount = { 1: 0, 2: 0, 3: 0, 4: 0 };
      let activeCount = 0, ackedCount = 0;
      st.items.forEach(a => {
        if (sevCount[a.sev] !== undefined) sevCount[a.sev]++;
        if (!a.cleared) activeCount++;
        if (a.acked) ackedCount++;
      });
      const chip = (txt, color, bg, bd) =>
        '<span style="font-size:0.72rem; font-weight:700; padding:0.12rem 0.5rem; border-radius:10px; ' +
        'background:' + bg + '; border:1px solid ' + bd + '; color:' + color + '; white-space:nowrap;">' + txt + '</span>';
      const summary = '<div style="display:flex; align-items:center; gap:0.4rem; flex-wrap:wrap; margin-bottom:0.45rem;">' +
        (st.loaded
          ? [1, 2, 3, 4].filter(sv => sevCount[sv] > 0).map(sv =>
              chip(_rtnSevLabel(sv) + ' · ' + sevCount[sv], _sahaSevColor(sv),
                   'rgba(255,255,255,0.05)', _sahaSevColor(sv) + '55')).join('') +
            chip('🔴 Aktif · ' + activeCount, '#fca5a5', 'rgba(239,68,68,0.12)', 'rgba(239,68,68,0.3)') +
            chip('🟢 Temizlenen · ' + (st.items.length - activeCount), '#6ee7b7', 'rgba(16,185,129,0.10)', 'rgba(16,185,129,0.28)') +
            (ackedCount ? chip('✅ Onaylı · ' + ackedCount, '#7dd3fc', 'rgba(56,189,248,0.10)', 'rgba(56,189,248,0.28)') : '')
          : '<span style="font-size:0.76rem; color:var(--text-secondary);">📡 Henüz okunmadı — “Alarmları Çek” ile canlı okuma yapın.</span>') +
        '</div>';
      const fb = st.loaded
        ? '<div style="display:flex; align-items:center; gap:0.4rem; flex-wrap:wrap; margin-bottom:0.4rem;">' +
          '<input type="text" value="' + _esc(st.q) + '" placeholder="Kasa / alarm / nesne / kullanıcı ara" ' +
          'oninput="rtnAlarmsFilter(\'' + kind + '\', this.value)" ' +
          'style="flex:1; min-width:170px; background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); ' +
          'border-radius:6px; padding:0.28rem 0.55rem; color:var(--text-primary); font-size:0.78rem;" />' +
          '<label style="display:flex; align-items:center; gap:0.3rem; font-size:0.74rem; color:var(--text-secondary); white-space:nowrap;">' +
          '<input type="checkbox" ' + (st.onlyActive ? 'checked' : '') +
          ' onchange="rtnAlarmsOnlyActive(\'' + kind + '\', this)" /> yalnız aktif</label>' +
          '<span style="font-size:0.74rem; color:var(--text-secondary); white-space:nowrap;">' +
          rows.length + '/' + st.items.length + ' kayıt</span>' +
          '<button onclick="rtnAlarmsFilterClear(\'' + kind + '\')" title="Aramayı ve sıralamayı temizle" ' +
          'style="padding:0.24rem 0.55rem; border-radius:6px; cursor:pointer; font-size:0.74rem; ' +
          'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); color:var(--text-primary);">✖</button>' +
          '</div>'
        : '';
      let table = '';
      if (st.loaded) {
        const head = _RTN_ALARM_COLS.map(c => _rtnAlarmTh(kind, c)).join('');
        const empty = st.items.length
          ? 'Filtreye uyan kayıt yok.'
          : (kind === 'eas' ? '✅ Bu görünümde alarm kaydı yok (temiz).' : 'Kayıt yok.');
        const trows = rows.length ? rows.map(a => {
          const bg = a.cleared ? 'rgba(16,185,129,0.10)' : 'rgba(239,68,68,0.12)';
          const bc = a.cleared ? 'rgba(16,185,129,0.30)' : 'rgba(239,68,68,0.30)';
          return '<tr style="background:' + bg + '; border-bottom:1px solid ' + bc + ';">' +
            '<td style="padding:0.28rem 0.45rem; font-weight:700; color:' + (a.cleared ? '#6ee7b7' : '#fca5a5') + '; white-space:nowrap;">' +
              (a.cleared ? '🟢 CLEAR' : '🔴 AKTİF') + (a.acked ? ' ✔' : '') + '</td>' +
            '<td style="padding:0.28rem 0.45rem; font-weight:700; color:' + _sahaSevColor(a.sev) + '; white-space:nowrap;">' +
              _esc(_rtnSevLabel(a.sev)) + '</td>' +
            '<td style="padding:0.28rem 0.45rem;">' + _esc(String(a.me || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem;">' + _esc(String(a.al || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem; white-space:nowrap;">' + _esc(String(a.first || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem; white-space:nowrap;">' + _esc(String(a.last || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem;">' + _esc(String(a.count || 0)) + '</td>' +
            '<td style="padding:0.28rem 0.45rem; max-width:300px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' +
              _esc(String(a.moi || '')) + '">' + _esc(String(a.moi || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem; white-space:nowrap;">' + _esc(String(a.ackUser || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem; white-space:nowrap;">' + _esc(String(a.clearUser || '-')) + '</td>' +
            '<td style="padding:0.28rem 0.45rem; color:var(--text-secondary);">' + _esc(String(a.id || '-')) + '</td>' +
            '</tr>';
        }).join('') : '<tr><td colspan="' + _RTN_ALARM_COLS.length + '" style="padding:0.7rem; color:var(--text-secondary); text-align:center;">' +
          _esc(empty) + '</td></tr>';
        table = '<div style="max-height:' + RTN_ALARM_TABLE_MAX_H + '; overflow:auto; border:1px solid rgba(255,255,255,0.08); border-radius:8px;">' +
          '<table style="width:100%; border-collapse:separate; border-spacing:0; font-size:0.78rem; background:rgba(0,0,0,0.15);">' +
          '<thead><tr style="text-align:left;">' + head + '</tr></thead><tbody>' + trows + '</tbody></table></div>';
      }
      body.innerHTML = summary + fb + table;
    }

    function rtnAlarmsSetBadge(kind, state, text) {
      const b = document.getElementById('rtn-' + kind + '-badge');
      if (!b) return;
      b.className = 'live-badge ' + (state || 'off');
      b.textContent = text;
    }

    async function rtnAlarmsFetch(kind, silent = false) {
      const st = _rtnAlarmState[kind];
      if (!st || st.inFlight) return;
      st.inFlight = true;
      const btn = document.getElementById('rtn-' + kind + '-fetch-btn');
      const statusEl = document.getElementById('rtn-' + kind + '-status');
      if (!silent && btn) { btn.disabled = true; btn.textContent = '⏳ Çekiliyor...'; }
      rtnAlarmsSetBadge(kind, 'wait', 'Okunuyor');
      try {
        const res = await _apiCall('rtn_alarms_read', kind);
        if (!res || !res.success) {
          const err = (res && res.error) || 'Bilinmeyen hata';
          const waiting = !!(res && (res.chrome_unavailable || res.view_not_found));
          if (statusEl) statusEl.textContent = (waiting ? '⏳ ' : '❌ ') + err;
          rtnAlarmsSetBadge(kind, waiting ? 'wait' : 'off', waiting ? 'Bekleniyor' : 'Hata');
          return;
        }
        st.items = res.items || [];
        st.total = res.total || st.items.length;
        st.loaded = true;
        st.tpl = res.tpl || '';
        st.lastAt = Date.now();
        rtnAlarmsSetBadge(kind, 'ok', 'Bağlı');
        const stamp = new Date(st.lastAt).toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        const lastEl = document.getElementById('rtn-' + kind + '-last');
        if (lastEl) lastEl.textContent = 'Son: ' + stamp;
        if (statusEl) {
          const via = res.via === '1103' ? 'sayfanın isteğiyle' : 'yoklamayla';
          const miss = (st.total && st.items.length < st.total) ? ' · sayfa toplamı ' + st.total : '';
          statusEl.textContent = '✅ ' + st.items.length + ' kayıt (' + via + ')' + miss;
        }
        const tab = document.getElementById('rtn-sub-' + kind);
        if (tab) tab.textContent = RTN_ALARM_META[kind].icon + ' ' + RTN_ALARM_META[kind].label + ' · ' + st.items.length;
        rtnAlarmsRender(kind);
      } catch (e) {
        if (statusEl) statusEl.textContent = '❌ ' + e.message;
        rtnAlarmsSetBadge(kind, 'off', 'Hata');
      } finally {
        st.inFlight = false;
        if (!silent && btn) { btn.disabled = false; btn.textContent = '📡 Alarmları Çek'; }
      }
    }

    // ---- Oto. yenileme (aralık kalıcı; yalnız görünür RTN ana sekmesi + açık alt sekme) ----
    function getRtnAlarmRefreshSec() {
      const v = parseInt(localStorage.getItem(RTN_ALARM_REFRESH_STORAGE), 10);
      return isNaN(v) ? 30 : v;
    }
    function rtnAlarmsApplySelects() {
      RTN_ALARM_KINDS.forEach(k => {
        const sel = document.getElementById('rtn-' + k + '-refresh-select');
        if (sel) sel.value = String(getRtnAlarmRefreshSec());
      });
    }
    function rtnAlarmsSetRefreshSec() {
      let v = getRtnAlarmRefreshSec();
      RTN_ALARM_KINDS.forEach(k => {
        const sel = document.getElementById('rtn-' + k + '-refresh-select');
        if (sel && document.activeElement === sel) v = parseInt(sel.value, 10) || 0;
      });
      try { localStorage.setItem(RTN_ALARM_REFRESH_STORAGE, String(v)); } catch (e) {}
      rtnAlarmsApplySelects();
      rtnAlarmsRestartTimer();
    }
    function _rtnMasterVisible() {
      const m = document.getElementById('master-rtn');
      return !!m && m.style.display !== 'none';
    }
    function rtnAlarmsRestartTimer() {
      if (_rtnAlarmTimer) { clearInterval(_rtnAlarmTimer); _rtnAlarmTimer = null; }
      const secs = getRtnAlarmRefreshSec();
      if (secs > 0 && _rtnMasterVisible() && RTN_ALARM_KINDS.includes(_rtnAlarmActiveKind)) {
        _rtnAlarmTimer = setInterval(() => {
          if (document.hidden) return;
          rtnAlarmsFetch(_rtnAlarmActiveKind, true);
        }, secs * 1000);
      }
    }
    function rtnAlarmsActivate(kind) {
      if (!RTN_ALARM_KINDS.includes(kind)) { rtnAlarmsPause(); return; }
      _rtnAlarmActiveKind = kind;
      rtnAlarmsRestartTimer();
      const st = _rtnAlarmState[kind];
      const secs = getRtnAlarmRefreshSec();
      const stale = st.loaded && (Date.now() - st.lastAt) > Math.max(secs, 30) * 1000;
      if (_rtnMasterVisible() && (!st.loaded || stale) && !st.inFlight) rtnAlarmsFetch(kind, st.loaded);
    }
    function rtnAlarmsPause() {
      if (_rtnAlarmTimer) { clearInterval(_rtnAlarmTimer); _rtnAlarmTimer = null; }
    }
    function rtnAlarmsResume() { rtnAlarmsActivate(_rtnAlarmActiveKind); }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', rtnAlarmsApplySelects);
    else rtnAlarmsApplySelects();

    // ===== ANA SİSTEM SEKMELERİ (M2000 · Alarm Haritası · RTN · ATN) =====
    // M2000 = mevcut uygulamanın tamamı; RTN/ATN şimdilik yer tutucu. Seçim hatırlanır.
    const MASTER_KEYS = ['m2000', 'harita', 'rtn', 'atn'];
    function selectMaster(key) {
      if (!MASTER_KEYS.includes(key)) key = 'm2000';
      MASTER_KEYS.forEach(k => {
        const pane = document.getElementById('master-' + k);
        if (pane) pane.style.display = (k === key) ? '' : 'none';
        const tab = document.getElementById('master-tab-' + k);
        if (tab) {
          tab.classList.toggle('active', k === key);
          tab.setAttribute('aria-selected', k === key ? 'true' : 'false');
        }
      });
      try { localStorage.setItem('userMasterTab', key); } catch (e) {}
      if (key === 'rtn') {
        rtnAlarmsResume();   // RTN canlı alarm oto. yenileme
        // Kullanıcı RTN > 🏷️ Saha'da kalmışsa RTN Kasaları panelini ilk açılışta yükle.
        let rtnSub = 'alarm';
        try { rtnSub = localStorage.getItem('userRtnSub') || 'alarm'; } catch (e) {}
        if (rtnSub === 'saha') setTimeout(rtnInitTab, 0);   // TDZ: _rtnData bu bloğun altında tanımlı
      } else {
        rtnAlarmsPause();
      }
      if (key === 'harita') haritaInitTab(); else haritaStopAuto();  // 🗺️ harita (tembel kurulum + ekip döngüsü)
      // 🖥️ VDI sekmesi açıkken başka master sekmeye geçilince önizleme durur;
      // M2000'e dönünce kaldığı yerden devam eder.
      if (key === 'm2000' && selectedCategory === 'vdi') setTimeout(vdiInitTab, 0);
    }
    function initMasterTabs() {
      let k = 'm2000';
      try { k = localStorage.getItem('userMasterTab') || 'm2000'; } catch (e) {}
      selectMaster(k);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initMasterTabs);
    else initMasterTabs();

    function selectCategory(cat) {
      if (cat === 'rapor') cat = 'jenerator';
      if (cat === 'kilitli') cat = 'saha';              // eski ayar/kısayol → Saha
      if (cat === 'board') cat = 'saha';                // Board artık Saha altında
      if (cat === 'tedas') {
        // Aktif arıza varsa TEDAŞ açılışında onu göster; planlı liste alt sekmede kalır.
        cat = (lastTedasCat === 'ariza' || allActiveMatched.length > 0) ? 'ariza' : 'planli';
      }
      if (cat === 'planli' || cat === 'ariza') lastTedasCat = cat;
      selectedCategory = cat;
      // Clear master search when switching tabs
      document.getElementById('master-search').value = '';
      // VDI canlı önizlemesi yalnızca VDI sekmesi açıkken çalışsın (boşa CPU/ekran okuma yok)
      if (cat !== 'vdi' && typeof vdiStopPreview === 'function') vdiStopPreview();

      const tabs = {tedas: 'tab-tedas', takip: 'tab-takip', sahalar: 'tab-sahalar', kapi: 'tab-kapi', ows: 'tab-ows', tumalarm: 'tab-tumalarm', jenerator: 'tab-jenerator', girisler: 'tab-girisler', mml: 'tab-mml', saha: 'tab-saha', vdi: 'tab-vdi'};
      const isTedas = (cat === 'planli' || cat === 'ariza');
      Object.entries(tabs).forEach(([key, id]) => {
        const el = document.getElementById(id);
        if (!el) return;
        const isActive = (key === 'tedas') ? isTedas : (cat === key);
        el.className = 'category-tab' + (isActive ? ` active-${(key === 'ows' || key === 'kapi' || key === 'tumalarm') ? 'planli' : key}` : '');
        if (key === 'ows') {
          el.style.background = cat === 'ows' ? 'rgba(124,58,237,0.25)' : '';
          el.style.borderColor = cat === 'ows' ? '#7c3aed' : '';
          el.style.color = cat === 'ows' ? '#c4b5fd' : '';
        }
        if (key === 'kapi') {
          el.style.background = cat === 'kapi' ? 'rgba(2,132,199,0.25)' : '';
          el.style.borderColor = cat === 'kapi' ? '#0284c7' : '';
          el.style.color = cat === 'kapi' ? '#7dd3fc' : '';
        }
        if (key === 'tumalarm') {
          el.style.background = cat === 'tumalarm' ? 'rgba(220,38,38,0.25)' : '';
          el.style.borderColor = cat === 'tumalarm' ? '#dc2626' : '';
          el.style.color = cat === 'tumalarm' ? '#fca5a5' : '';
        }
        if (key === 'jenerator') {
          el.style.background = cat === 'jenerator' ? 'rgba(245,158,11,0.22)' : '';
          el.style.borderColor = cat === 'jenerator' ? '#f59e0b' : '';
          el.style.color = cat === 'jenerator' ? '#fbbf24' : '';
        }
        if (key === 'girisler') {
          el.style.background = cat === 'girisler' ? 'rgba(14,165,233,0.22)' : '';
          el.style.borderColor = cat === 'girisler' ? '#0ea5e9' : '';
          el.style.color = cat === 'girisler' ? '#7dd3fc' : '';
        }
        if (key === 'mml') {
          el.style.background = cat === 'mml' ? 'rgba(139,92,246,0.25)' : '';
          el.style.borderColor = cat === 'mml' ? '#8b5cf6' : '';
          el.style.color = cat === 'mml' ? '#c4b5fd' : '';
        }
        if (key === 'saha') {
          el.style.background = cat === 'saha' ? 'rgba(20,184,166,0.25)' : '';
          el.style.borderColor = cat === 'saha' ? '#14b8a6' : '';
          el.style.color = cat === 'saha' ? '#5eead4' : '';
        }

      });

      // ⚡ TEDAŞ alt görünümleri (Planlı · Arıza) — tek ana sekme, iki alt görünüm
      const tedasSubs = document.getElementById('tedas-subtabs');
      if (tedasSubs) tedasSubs.style.display = isTedas ? '' : 'none';
      const subPlanli = document.getElementById('tedas-sub-planli');
      if (subPlanli) subPlanli.className = 'tedas-subtab' + (cat === 'planli' ? ' active-planli' : '');
      const subAriza = document.getElementById('tedas-sub-ariza');
      if (subAriza) subAriza.className = 'tedas-subtab' + (cat === 'ariza' ? ' active-ariza' : '');

      // Show/hide OWS, Kapı and Jeneratör panels vs normal results
      const owsSection = document.getElementById('ows-section');
      const kapiSection = document.getElementById('kapi-section');
      const tumalarmSection = document.getElementById('tumalarm-section');
      const jeneratorSection = document.getElementById('jenerator-section');
      const girislerSection = document.getElementById('girisler-section');
      const boardSection = document.getElementById('board-section');
      const resultsSection = document.getElementById('results-section');
      const dashboardSection = document.getElementById('dashboard');
      // MML sekmesi yalnız kendisine seçilince görünür (diğer tüm sekmelerde gizlenir)
      const mmlSection = document.getElementById('mml-section');
      if (mmlSection) mmlSection.style.display = (cat === 'mml') ? '' : 'none';
      // Saha (Main Topology) sekmesi de yalnız kendisine seçilince görünür
      const sahaSection = document.getElementById('saha-section');
      if (sahaSection) sahaSection.style.display = (cat === 'saha') ? '' : 'none';
      // VDI köprüsü sekmesi de yalnız kendisine seçilince görünür
      const vdiSection = document.getElementById('vdi-section');
      if (vdiSection) vdiSection.style.display = (cat === 'vdi') ? '' : 'none';
      // 🔒 Kilitli Sahalar artık Saha sekmesinin altında gösterilir (ayrı kategori sekmesi yok)
      const kilitliSection = document.getElementById('kilitli-section');
      if (kilitliSection) kilitliSection.style.display = (cat === 'saha') ? '' : 'none';
      // 🏗️ Board raporu da Saha sekmesinin altında (ayrı kategori sekmesi yok)
      if (boardSection) boardSection.style.display = (cat === 'saha') ? '' : 'none';
      // Saha canlı alarm yenilemesi YALNIZ 🔍 Saha sekmesi açıkken çalışır (CDP'yi boşa yormaz)
      if (cat === 'saha') {
        sahaStartAutoRefresh();
        kilitliInitTab();
        setTimeout(boardInitTab, 0);   // TDZ: BoardParser bu bloğun altında tanımlı
      } else {
        sahaStopAutoRefresh();
      }
      if (cat === 'ows') {
        owsSection.style.display = '';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        if (boardSection) boardSection.style.display = 'none';
        if (_owsStationNames.length > 0 || allStations.length > 0) {
          resultsSection.style.display = '';
        }
        dashboardSection.style.display = 'none';
      } else if (cat === 'kapi') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = '';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        if (boardSection) boardSection.style.display = 'none';
        resultsSection.style.display = '';
        dashboardSection.style.display = 'none';
      } else if (cat === 'tumalarm') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = '';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        if (boardSection) boardSection.style.display = 'none';
        resultsSection.style.display = '';
        dashboardSection.style.display = 'none';
      } else if (cat === 'jenerator') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        // Jeneratör sekmesinde yenileme barı GÖRÜNÜR olmalı (liste buradan güncellenir)
        if (jeneratorSection) jeneratorSection.style.display = '';
        if (girislerSection) girislerSection.style.display = 'none';
        if (boardSection) boardSection.style.display = 'none';
        resultsSection.style.display = '';
        dashboardSection.style.display = 'none';
      } else if (cat === 'girisler') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = '';
        if (boardSection) boardSection.style.display = 'none';
        resultsSection.style.display = '';
        dashboardSection.style.display = 'none';
      } else if (cat === 'mml') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        if (boardSection) boardSection.style.display = 'none';
        resultsSection.style.display = 'none';
        dashboardSection.style.display = 'none';
      } else if (cat === 'saha') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        resultsSection.style.display = 'none';
        dashboardSection.style.display = 'none';
        sahaInitTab();
      } else if (cat === 'vdi') {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        resultsSection.style.display = 'none';
        dashboardSection.style.display = 'none';
        vdiInitTab();
      } else {
        owsSection.style.display = 'none';
        if (kapiSection) kapiSection.style.display = 'none';
        if (tumalarmSection) tumalarmSection.style.display = 'none';
        if (jeneratorSection) jeneratorSection.style.display = 'none';
        if (girislerSection) girislerSection.style.display = 'none';
        if (boardSection) boardSection.style.display = 'none';
        if (allStations.length > 0) {
          resultsSection.style.display = '';
          dashboardSection.style.display = '';
        }
      }

      updateUIForCategory(cat);
      renderTable();
      if (cat === 'girisler') _girislerApplySub();
    }

    function renderDateTabs(dates, dateStats) {
      const container = document.getElementById('date-tabs');
      let html = `<button class="date-tab ${selectedDate === 'all' ? 'active' : ''}" data-date="all" onclick="selectDate('all')">Tümü (${allMatched.length})</button>`;
      dates.forEach(d => {
        const count = dateStats[d] || 0;
        const label = formatDate(d);
        const today = new Date();
        const todayStr = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,'0')}-${String(today.getDate()).padStart(2,'0')}`;
        let dayLabel = label;
        if (d === todayStr) dayLabel = `Bugün (${label})`;
        const tomorrow = new Date(today);
        tomorrow.setDate(tomorrow.getDate() + 1);
        const tomorrowStr = `${tomorrow.getFullYear()}-${String(tomorrow.getMonth()+1).padStart(2,'0')}-${String(tomorrow.getDate()).padStart(2,'0')}`;
        if (d === tomorrowStr) dayLabel = `Yarın (${label})`;
        html += `<button class="date-tab ${selectedDate === d ? 'active' : ''}" data-date="${d}" onclick="selectDate('${d}')">${dayLabel} <span class="tab-count">${count}</span></button>`;
      });
      container.innerHTML = html;
    }

    function selectDate(date) {
      selectedDate = date;
      document.querySelectorAll('.date-tab').forEach(t => {
        t.classList.toggle('active', t.dataset.date === date);
      });
      renderTable();
    }

    function sortTable(column) {
      if (isResizing) return;
      _sortTouched = true;   // kullanıcı kendi sırasını seçti
      const idx = sortStack.findIndex(s => s.column === column);
      if (idx === 0) {
        sortStack[0].direction = sortStack[0].direction === 'asc' ? 'desc' : 'asc';
      } else if (idx > 0) {
        const [item] = sortStack.splice(idx, 1);
        sortStack.unshift(item);
      } else {
        sortStack.unshift({column, direction: 'asc'});
        if (sortStack.length > 3) sortStack.pop();
      }
      document.querySelectorAll('#results-table th').forEach(th => {
        th.classList.remove('asc', 'desc');
        const entry = sortStack.find(s => s.column === th.dataset.column);
        if (entry) th.classList.add(entry.direction);
      });
      renderTable();
    }

    function togglePin(saha) {
      const idx = pinnedSahas.indexOf(saha);
      if (idx !== -1) {
        pinnedSahas.splice(idx, 1);
      } else {
        pinnedSahas.unshift(saha); // new items go to front
        // Clear master search after pinning from search results
        const msearch = document.getElementById('master-search');
        if (msearch && msearch.value.trim().length > 0) {
          msearch.value = '';
          selectCategory('takip');
          return;
        }
      }
      document.getElementById('badge-takip').textContent = pinnedSahas.length;
      renderTable();
    }

    function clearAllPins() {
      if (pinnedSahas.length === 0) return;
      pinnedSahas = [];
      document.getElementById('badge-takip').textContent = '0';
      renderTable();
    }

    function movePinUp(saha) {
      const idx = pinnedSahas.indexOf(saha);
      if (idx <= 0) return;
      [pinnedSahas[idx - 1], pinnedSahas[idx]] = [pinnedSahas[idx], pinnedSahas[idx - 1]];
      renderTable();
    }

    function movePinDown(saha) {
      const idx = pinnedSahas.indexOf(saha);
      if (idx < 0 || idx >= pinnedSahas.length - 1) return;
      [pinnedSahas[idx], pinnedSahas[idx + 1]] = [pinnedSahas[idx + 1], pinnedSahas[idx]];
      renderTable();
    }

    // -------- Note Modal --------
    function openNoteModal(saha) {
      _noteModalSaha = saha;
      const meta = pinnedSahaMeta[saha] || {};
      _selectedFlag = meta.flag || '';
      document.getElementById('note-modal-saha-name').textContent = saha;
      document.getElementById('note-modal-input').value = meta.note || '';
      // Highlight selected flag
      document.querySelectorAll('#flag-picker button').forEach(btn => {
        btn.classList.toggle('selected', btn.dataset.flag === _selectedFlag);
      });
      document.getElementById('note-modal').style.display = 'flex';
    }

    function closeNoteModal() {
      document.getElementById('note-modal').style.display = 'none';
      _noteModalSaha = null;
    }

    function selectFlag(flag) {
      _selectedFlag = flag;
      document.querySelectorAll('#flag-picker button').forEach(btn => {
        btn.classList.toggle('selected', btn.dataset.flag === flag);
      });
    }

    function saveNote() {
      if (!_noteModalSaha) return;
      const note = document.getElementById('note-modal-input').value.trim();
      if (!note && !_selectedFlag) {
        delete pinnedSahaMeta[_noteModalSaha];
      } else {
        pinnedSahaMeta[_noteModalSaha] = { flag: _selectedFlag, note };
      }
      closeNoteModal();
      renderTable();
    }

    function clearNote() {
      if (!_noteModalSaha) return;
      delete pinnedSahaMeta[_noteModalSaha];
      closeNoteModal();
      renderTable();
    }

    function saveColumnWidths() {
      const table = document.getElementById('results-table');
      if (!table) return;
      const widths = {};
      table.querySelectorAll('th').forEach(th => {
        const colKey = th.getAttribute('data-column') || th.id || th.className;
        if (colKey && th.style.width) {
          widths[colKey] = th.style.width;
        }
      });
      try {
        localStorage.setItem('omc_table_col_widths', JSON.stringify(widths));
      } catch (e) {}
    }

    function applySavedColumnWidths() {
      try {
        const saved = JSON.parse(localStorage.getItem('omc_table_col_widths') || '{}');
        const table = document.getElementById('results-table');
        if (!table) return;
        table.querySelectorAll('th').forEach(th => {
          const colKey = th.getAttribute('data-column') || th.id || th.className;
          if (colKey && saved[colKey]) {
            th.style.width = saved[colKey];
          }
        });
      } catch (e) {}
    }

    function initResizers() {
      applySavedColumnWidths();
      const table = document.getElementById('results-table');
      if (!table) return;
      const cols = table.querySelectorAll('th');
      cols.forEach(col => {
        if (col.querySelector('.resizer')) return;
        const resizer = document.createElement('div');
        resizer.classList.add('resizer');
        col.appendChild(resizer);
        resizer.addEventListener('mousedown', function (e) {
          e.stopPropagation(); e.preventDefault();
          isResizing = true;
          const startX = e.pageX;
          const startWidth = col.offsetWidth;
          col.classList.add('resizing');
          table.classList.add('is-resizing');
          let rafPending = false;
          let lastX = e.pageX;
          function onMouseMove(e) {
            lastX = e.pageX;
            if (!rafPending) {
              rafPending = true;
              requestAnimationFrame(() => {
                const width = startWidth + (lastX - startX);
                if (width > 60) col.style.width = width + 'px';
                rafPending = false;
              });
            }
          }
          function onMouseUp() {
            col.classList.remove('resizing');
            table.classList.remove('is-resizing');
            document.removeEventListener('mousemove', onMouseMove);
            document.removeEventListener('mouseup', onMouseUp);
            saveColumnWidths();
            setTimeout(() => { isResizing = false; }, 150);
          }
          document.addEventListener('mousemove', onMouseMove);
          document.addEventListener('mouseup', onMouseUp);
        });
        resizer.addEventListener('dblclick', function (e) {
          e.stopPropagation();
          const colIdx = Array.from(col.parentNode.children).indexOf(col);
          const cells = table.querySelectorAll(`tbody tr td:nth-child(${colIdx + 1})`);
          const labelEl = col.querySelector('.th-label');
          let maxW = ((labelEl ? labelEl.textContent : col.textContent) || '').trim().length * 10 + 40;
          cells.forEach(td => {
            const w = td.scrollWidth || td.offsetWidth;
            if (w > maxW) maxW = w;
          });
          col.style.width = Math.min(Math.max(maxW + 20, 80), 800) + 'px';
          saveColumnWidths();
        });
        resizer.addEventListener('click', function (e) {
          e.stopPropagation();
        });
      });
    }

    // --- Perf: coalesce rapid keystrokes before re-rendering the table ---
    let _renderTimer = null;
    function debounceRender() {
      clearTimeout(_renderTimer);
      _renderTimer = setTimeout(renderTable, 150);
    }
    let _masterTimer = null;
    function debounceMasterSearch() {
      clearTimeout(_masterTimer);
      _masterTimer = setTimeout(onMasterSearch, 150);
    }

    // --- Perf: memoized findExcelStation (token matching is expensive per alarm item) ---
    const _fesCache = new Map();
    function findExcelStationCached(itemObj) {
      const key = typeof itemObj === 'string' ? itemObj : ((itemObj && itemObj.name) || '');
      if (!key) return null;
      if (_fesCache.has(key)) return _fesCache.get(key);
      const res = findExcelStation(itemObj);
      _fesCache.set(key, res);
      return res;
    }

    // Aynı analiz sonucu ve aynı görünüm ayarları için tablo imzası. Otomatik
    // yenilemede bu imza değişmediyse 1500 satırı tekrar DOM'a yazmak gereksizdir.
    function _tableRenderSignature() {
      const cat = selectedCategory;
      // Yalnız TEDAŞ'ın iki ana görünümü: bu tablolar allMatched/allActiveMatched'den beslenir.
      if (cat !== 'planli' && cat !== 'ariza') return '';
      const searchEl = document.getElementById('search-input');
      const payload = [
        cat, selectedDate, searchEl ? searchEl.value : '',
        sortStack, pinnedSahas, pinnedSahaMeta, !!window._renderAllRows,
        extraColNames, allMatched, allActiveMatched
      ];
      // Ek Excel sütunları varsa hücre değerleri de imzaya girer.
      if (extraColNames.length > 0) payload.push(allStations);
      return JSON.stringify(payload);
    }

    function _renderTableAfterAnalysis(isAutoRefresh) {
      if (isAutoRefresh) {
        const sig = _tableRenderSignature();
        if (sig && sig === _lastTableRenderSignature) return false;
      }
      renderTable();
      return true;
    }

    function renderTable() {
      // MML sekmesi tablo kullanmaz — canlı alarm döngüleri arka planda dönmeye devam ettiği
    // için sonuç panosu yalnızca tablo kullanan sekmelerde açılır.

    // MML sekmesi tablo kullanmaz. Canlı alarm döngüleri (Mains/Kapı/Tüm Alarmlar her
      // saniye) seçili sekme ne olursa olsun çalışmaya devam ettiği için sonuç panosu burada
      // AÇIK BIRAKILAMAZ — aksi hâlde MML panelinin altında planlı kesinti tablosu belirir.
      if (selectedCategory === 'mml' || selectedCategory === 'saha') {
        const rsMml = document.getElementById('results-section');
        if (rsMml) rsMml.style.display = 'none';
        const dbMml = document.getElementById('dashboard');
        if (dbMml) dbMml.style.display = 'none';
        // eski satırlar kalmasın (üst pano gizli olsa da temizlensin)
        const tbMml = document.querySelector('#results-table tbody');
        if (tbMml) tbMml.innerHTML = '';
        const cntMml = document.getElementById('results-count');
        if (cntMml) cntMml.textContent = '';
        return;
      }
      const tbody = document.querySelector('#results-table tbody');
      const cat = selectedCategory;
      const pinnedSet = new Set(pinnedSahas);
      // Prebuilt lookup maps for this render (avoids O(items × outages) filter scans per row)
      const actMapN = new Map();
      allActiveMatched.forEach(i => { const k = normalizeTr(i.saha || ''); let a = actMapN.get(k); if (!a) { a = []; actMapN.set(k, a); } a.push(i); });
      const planMapND = new Map();
      allMatched.forEach(i => { const k = normalizeTr(i.saha || '') + '|' + (i.tarih || ''); let a = planMapND.get(k); if (!a) { a = []; planMapND.set(k, a); } a.push(i); });
      const actMapE = new Map();
      allActiveMatched.forEach(i => { const k = i.saha || ''; let a = actMapE.get(k); if (!a) { a = []; actMapE.set(k, a); } a.push(i); });
      const planMapED = new Map();
      allMatched.forEach(i => { const k = (i.saha || '') + '|' + (i.tarih || ''); let a = planMapED.get(k); if (!a) { a = []; planMapED.set(k, a); } a.push(i); });
      const isAriza = cat === 'ariza';
      const isAll = cat === 'all';
      const isTakip = cat === 'takip';
      const isSahalar = cat === 'sahalar';
      const isJenerator = cat === 'jenerator';
      const isGirisler = cat === 'girisler';
      const isRapor = cat === 'rapor';
      const isTumalarm = cat === 'tumalarm';
      let sourceData;
      let colSpan;

      const isMsearch = cat === 'msearch';

      if (isAll || isMsearch) {
        // Global search: allStations base + outage overlay (no date filter)
        const today = new Date();
        const todayStr = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,'0')}-${String(today.getDate()).padStart(2,'0')}`;
        if (isMsearch) {
          // Show every station; tag with outage info if available. Aktif arıza, aynı günkü
          // planlı kayıttan daha güncel olduğu için önce gösterilir.
          const activeMap = {};
          allActiveMatched.forEach(a => { activeMap[a.saha] = a; });
          const plannedMap = {};
          allMatched.filter(i => i.tarih === todayStr).forEach(p => { plannedMap[p.saha] = p; });
          sourceData = allStations.map(s => {
            if (activeMap[s.saha]) return { ...activeMap[s.saha], _tip: 'ariza' };
            if (plannedMap[s.saha]) return { ...plannedMap[s.saha], _tip: 'planli' };
            return { ...s, _tip: 'ok', tarih: '-', baslangic: '-', neden: 'Kesinti Yok' };
          });
        } else {
          sourceData = [
            ...allMatched.filter(i => i.tarih === todayStr).map(i => ({...i, _tip: 'planli'})),
            ...allActiveMatched.map(i => ({...i, _tip: 'ariza'}))
          ];
        }
        colSpan = 8;
      } else if (cat === 'ows') {
        // Canlı Sistem: get all raw items from web, match with Excel by station code/name
        sourceData = [];
        let owsIdx = 0;
        const itemsToUse = _owsDisplayItems();

        const today = new Date();
        const todayStr = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,'0')}-${String(today.getDate()).padStart(2,'0')}`;

        for (const itemObj of itemsToUse) {
          const owsName = itemObj.name || (typeof itemObj === 'string' ? itemObj : '');
          const owsAlarmType = itemObj.alarmType || 'Mains Alarm';

          const matchedStation = findExcelStationCached(itemObj);

          if (matchedStation) {
            const matchSahaNorm = normalizeTr(matchedStation.saha || '');
            const activeOutages = actMapN.get(matchSahaNorm) || [];
            const plannedOutages = planMapND.get(matchSahaNorm + '|' + todayStr) || [];

            // ÖNCELİK: aktif arıza varsa planlı kayıttan daha günceldir; önce arıza gösterilir.
            if (activeOutages.length > 0) {
              // SENARYO 1: Mains alarmı var ve ARIZA (Saati dahil)
              const act = activeOutages[0];
              const timeStr = act.baslangic ? ` (${act.baslangic})` : '';
              sourceData.push({
                saha: matchedStation.saha,
                _rawName: owsName,
                il: matchedStation.il,
                ilce: matchedStation.ilce,
                mahalle: matchedStation.mahalle,
                tarih: act.tarih || '-',
                baslangic: act.baslangic || '-',
                neden: `🚨 Arıza${timeStr}`,
                _tip: 'ariza',
                _pinOrder: owsIdx++,
                _unmatched: false
              });
            } else if (plannedOutages.length > 0) {
              // SENARYO 2: Mains alarmı var ve PLANLI KESİNTİ
              const pl = plannedOutages[0];
              const timeStr = pl.baslangic ? ` (${pl.baslangic})` : '';
              sourceData.push({
                saha: matchedStation.saha,
                _rawName: owsName,
                il: matchedStation.il,
                ilce: matchedStation.ilce,
                mahalle: matchedStation.mahalle,
                tarih: pl.tarih || '-',
                baslangic: pl.baslangic || '-',
                neden: `📅 Planlı${timeStr}`,
                _tip: 'planli',
                _pinOrder: owsIdx++,
                _unmatched: false
              });
            } else {
              // SENARYO 3: Mains alarmı var fakat kesinti kaydı görünmüyor
              sourceData.push({
                saha: matchedStation.saha,
                _rawName: owsName,
                il: matchedStation.il,
                ilce: matchedStation.ilce,
                mahalle: matchedStation.mahalle,
                tarih: '-',
                baslangic: '-',
                neden: '⚡ Mains Alarm',
                _tip: 'canli',
                _pinOrder: owsIdx++,
                _unmatched: false
              });
            }
          } else {
            // Excel listesinde bulunamayan alarm
            sourceData.push({
              saha: owsName,
              _rawName: owsName,
              il: '-',
              ilce: '-',
              mahalle: '-',
              tarih: '-',
              baslangic: '-',
              neden: '⚡ Mains Alarm',
              _tip: 'canli',
              _pinOrder: owsIdx++,
              _unmatched: true
            });
          }
          // 🔋 Kapı sekmesinden gelen "Generator in Service": kesinti bilgisi korunur, etiket ve saat alarmın kendisi.
          if (itemObj._gen && sourceData.length) {
            const row = sourceData[sourceData.length - 1];
            const extra = row._tip === 'ariza' ? ' · 🚨 Arıza' : (row._tip === 'planli' ? ' · 📅 Planlı' : '');
            row.neden = '🔋 ' + (itemObj.alarmType || 'Generator in Service') + extra;
            if (row._tip === 'canli') {
              row.tarih = itemObj.tarih || row.tarih;
              row.baslangic = itemObj.time || row.baslangic;
            }
            row._gen = true;
          }
        }
        colSpan = 6;
      } else if (isTakip) {
        const today = new Date();
        const todayStr = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,'0')}-${String(today.getDate()).padStart(2,'0')}`;
        
        sourceData = [];
        let index = 0;
        for (const sahaName of pinnedSahas) {
          const activeOutages = actMapE.get(sahaName) || [];
          const plannedOutages = planMapED.get(sahaName + '|' + todayStr) || [];

          if (activeOutages.length > 0 || plannedOutages.length > 0) {
            activeOutages.forEach(a => {
              sourceData.push({ ...a, _tip: 'ariza', _pinOrder: index++ });
            });
            plannedOutages.forEach(o => {
              sourceData.push({ ...o, _tip: 'planli', _pinOrder: index++ });
            });
          } else {
            const stationInfo = stationBySaha[sahaName] || { saha: sahaName, il: '-', ilce: '-', mahalle: '-' };
            sourceData.push({
              saha: stationInfo.saha,
              il: stationInfo.il,
              ilce: stationInfo.ilce,
              mahalle: stationInfo.mahalle,
              tarih: '-',
              baslangic: '-',
              neden: 'Kesinti/Arıza Yok',
              _tip: 'ok',
              _pinOrder: index++
            });
          }
        }
      } else if (cat === 'kapi') {
        sourceData = [];
        let kapiIdx = 0;
        // Aktif alarmların ALTINA yeni temizlenenler eklenir (5 dk listede kalır, sonra kalkar)
        const kapiActive = _kapiStationItems.length > 0 ? _kapiStationItems : _kapiStationNames.map(n => ({ name: n, time: '', alarmType: '' }));
        const itemsToUse = kapiActive.concat(kapiGraceItems());

        for (const itemObj of itemsToUse) {
          const rawName = itemObj.name || (typeof itemObj === 'string' ? itemObj : '');
          const alarmType = itemObj.alarmType || 'Kapı Açık';
          const matchedStation = findExcelStationCached(itemObj);

          // Kapanan (clear) kapılar 5 dk listede kalır → işaretleri satıra TAŞINMALI,
          // aksi hâlde rozet/yeşil şerit kaybolur (temizlenenler aktifle aynı görünürdü).
          const grace = itemObj._cleared
            ? { _cleared: true, _clearedAt: itemObj._clearedAt, _graceLeftMs: itemObj._graceLeftMs }
            : {};

          if (matchedStation) {
            sourceData.push(Object.assign({
              saha: matchedStation.saha,
              _rawName: rawName,
              il: matchedStation.il,
              ilce: matchedStation.ilce,
              mahalle: matchedStation.mahalle,
              tarih: itemObj.tarih || '-',
              baslangic: itemObj.time || itemObj.fullTime || '-',
              neden: '-',   // Kapı alarmlarında neden yazılmaz (istenmedi)
              _tip: 'kapi',
              _pinOrder: kapiIdx++,
              _unmatched: false
            }, grace));
          } else {
            sourceData.push(Object.assign({
              saha: rawName,
              _rawName: rawName,
              il: '-',
              ilce: '-',
              mahalle: '-',
              tarih: itemObj.tarih || '-',
              baslangic: itemObj.time || itemObj.fullTime || '-',
              neden: '-',   // Kapı alarmlarında neden yazılmaz (istenmedi)
              _tip: 'kapi',
              _pinOrder: kapiIdx++,
              _unmatched: true
            }, grace));
          }
        }
        colSpan = 8;
      } else if (isTumalarm) {
        // Tüm Alarmlar: kaynaktaki HER alarm satırı (saha listesiyle eşleşmese de gösterilir)
        sourceData = [];
        let taIdx = 0;
        const itemsToUse = _tumalarmStationItems.length > 0 ? _tumalarmStationItems : _tumalarmStationNames.map(n => ({ name: n, time: '', alarmType: '' }));

        for (const itemObj of itemsToUse) {
          const rawName = itemObj.name || (typeof itemObj === 'string' ? itemObj : '');
          const alarmType = itemObj.alarmType || 'Alarm';
          const matchedStation = findExcelStationCached(itemObj);

          if (matchedStation) {
            sourceData.push({
              saha: matchedStation.saha,
              _rawName: rawName,
              il: matchedStation.il,
              ilce: matchedStation.ilce,
              mahalle: matchedStation.mahalle,
              tarih: itemObj.tarih || '-',
              baslangic: itemObj.time || itemObj.fullTime || '-',
              neden: alarmType,   // Tüm Alarmlar: "Name" sütunundaki alarm adı
              _tip: 'tumalarm',
              _pinOrder: taIdx++,
              _unmatched: false
            });
          } else {
            sourceData.push({
              saha: rawName,
              _rawName: rawName,
              il: '-',
              ilce: '-',
              mahalle: '-',
              tarih: itemObj.tarih || '-',
              baslangic: itemObj.time || itemObj.fullTime || '-',
              neden: alarmType,   // Tüm Alarmlar: "Name" sütunundaki alarm adı
              _tip: 'tumalarm',
              _pinOrder: taIdx++,
              _unmatched: true
            });
          }
        }
        colSpan = 8;
      } else if (isJenerator) {
        const gens = (_omcReportInfo && _omcReportInfo.running_generators) ? _omcReportInfo.running_generators : [];
        sourceData = gens.map(g => {
          const matchedStation = stationBySahaNorm[normalizeTr(g.site_name || '')] || null;
          return {
            saha: g.site_name,
            il: g.il || (matchedStation ? matchedStation.il : '-'),
            ilce: matchedStation ? matchedStation.ilce : '-',
            mahalle: matchedStation ? matchedStation.mahalle : '-',
            tarih: g.j_start_tarih || '-',
            baslangic: g.j_start_saat || '-',
            neden: g.aciklama || 'Jeneratör',
            _tip: 'jenerator',
            _genData: g
          };
        });
        colSpan = 8;
      } else if (isGirisler) {
        // Çıkışı (müdahalesi) girilmemiş → çalışması DEVAM EDEN kayıtlar
        const entries = (_omcReportInfo && _omcReportInfo.active_entries) ? _omcReportInfo.active_entries : [];
        sourceData = entries.map(e => {
          const matchedStation = stationBySahaNorm[normalizeTr(e.site_name || '')] || null;
          return {
            saha: e.site_name,
            il: e.il || (matchedStation ? matchedStation.il : '-'),
            ilce: matchedStation ? matchedStation.ilce : '-',
            mahalle: matchedStation ? matchedStation.mahalle : '-',
            tarih: e.alarm_tarih || e.bildirim_tarih || '-',
            baslangic: e.alarm_saat || e.bildirim_saat || '-',
            neden: e.aciklama || e.alarm_tipi || 'Açık kayıt',
            _tip: 'giris',
            _girisData: e
          };
        });
        colSpan = 8;
      } else if (isRapor) {
        const records = (_omcReportInfo && _omcReportInfo.all_records) ? _omcReportInfo.all_records : [];
        sourceData = records.map(r => {
          const matchedStation = stationBySahaNorm[normalizeTr(r.site_name || '')] || null;
          return {
            saha: r.site_name,
            il: r.il || (matchedStation ? matchedStation.il : '-'),
            ilce: matchedStation ? matchedStation.ilce : '-',
            mahalle: matchedStation ? matchedStation.mahalle : '-',
            tarih: r.bildirim_tarih || r.alarm_tarih || '-',
            baslangic: r.bildirim_saat || r.alarm_saat || '-',
            neden: r.aciklama || r.alarm_tipi || 'Rapor Kaydı',
            _tip: 'rapor',
            _recData: r
          };
        });
        colSpan = 8;
      } else if (isSahalar) {
        sourceData = allStations;
        colSpan = 4;
      } else if (isAriza) {
        sourceData = allActiveMatched;
        colSpan = 6;
      } else {
        sourceData = allMatched;
        colSpan = 7;
      }

      // Date filter (only for planli). Kopya: sıralama allMatched/allActiveMatched'i
      // yerinde değiştirmesin; aksi hâlde auto-refresh imzası gereksiz değişir.
      let filtered = sourceData.slice();
      if (cat === 'planli' && selectedDate !== 'all') {
        filtered = filtered.filter(m => m.tarih === selectedDate);
      }

      // Search
      let searchQuery;
      if (isAll || cat === 'msearch') {
        searchQuery = document.getElementById('master-search').value.trim().toLowerCase();
      } else {
        searchQuery = document.getElementById('search-input').value.trim().toLowerCase();
      }
      if (searchQuery) {
        filtered = filtered.filter(item => {
          const rec = item._recData;
          return (
            (item.saha && item.saha.toLowerCase().includes(searchQuery)) ||
            (item.il && item.il.toLowerCase().includes(searchQuery)) ||
            (item.ilce && item.ilce.toLowerCase().includes(searchQuery)) ||
            (item.mahalle && item.mahalle.toLowerCase().includes(searchQuery)) ||
            (item.neden && item.neden.toLowerCase().includes(searchQuery)) ||
            (rec && rec.personel && rec.personel.toLowerCase().includes(searchQuery)) ||
            (rec && rec.omc_nobetci && rec.omc_nobetci.toLowerCase().includes(searchQuery)) ||
            (rec && rec.alarm_tipi && rec.alarm_tipi.toLowerCase().includes(searchQuery))
          );
        });
      }

      // Sorting (pin order or column sorting)
      const pinSortCheck = document.getElementById('pin-sort-check');
      const sortByPinOrder = cat === 'ows' || cat === 'kapi' || cat === 'tumalarm' || (isTakip && pinSortCheck && pinSortCheck.checked);

      if (sortByPinOrder) {
        filtered.sort((a, b) => (a._pinOrder || 0) - (b._pinOrder || 0));
      } else if (isGirisler && !_sortTouched) {
        // Girişler: kullanıcı başlığa tıklamadıysa RAPORUN sırası korunur
        // (en yeni açık kayıt üstte). Başlığa tıklayınca normal sıralama işler.
      } else if (sortStack.length > 0) {
        filtered.sort((a, b) => {
          for (const {column, direction} of sortStack) {
            const valA = String(a[column] || '');
            const valB = String(b[column] || '');
            const cmp = (column === 'tarih' || column === 'baslangic')
              ? valA.localeCompare(valB)
              : valA.localeCompare(valB, 'tr');
            if (cmp !== 0) return direction === 'asc' ? cmp : -cmp;
          }
          return 0;
        });
      }

      // Update counts
      if (cat === 'planli') {
        document.getElementById('stat-affected').textContent = filtered.length;
      }
      document.getElementById('results-count').textContent = `${filtered.length} saha`;

      lastRenderedData = filtered;

      if (filtered.length === 0) {
        const msgs = {
          all: 'Aramanıza uygun planlı kesinti veya arıza bulunamadı.',
          ariza: 'Aktif arızadan etkilenen saha bulunamadı.',
          takip: 'Henüz takip edilen saha yok. Tabloda saha adının solundaki ⭐ simgesine tıklayarak ekleyin.',
          kapi: 'Kapı açık alarm verisi bulunamadı. Chrome\'da fmAlarmView sekmesini açıp "Alarmları Çek" e basın.',
          ows: 'Mains alarm verisi yok. Chrome\'u açıp giriş yapın, ardından "Alarmları Çek" e basın.',
          tumalarm: 'Tüm alarm verisi yok. Adresi girip "Chrome\'u Aç & Bağlan" deyin; Chrome\'daki alarm sekmesinden canlı çekilir.',
          rapor: 'OMC raporunda kayıt bulunamadı veya rapor henüz seçilmedi.',
          jenerator: 'Şu an OMC raporunda çalışan (stoplanmamış) aktif jeneratör bulunmuyor.',
          girisler: 'Çıkışı girilmemiş açık kayıt yok — tüm çalışmalar kapatılmış. 👍',
          sahalar: 'Saha listesi boş.',
          planli: 'Aranan kriterlere uygun saha bulunamadı.'
        };
        tbody.innerHTML = `<tr><td colspan="${colSpan}" class="empty-state">${msgs[cat] || msgs.planli}</td></tr>`;
        applyColumnOrder();
        _lastTableRenderSignature = _tableRenderSignature();
        return;
      }

      // Büyük listelerde tek-pass render (DocumentFragment) + üst sınır:
      // binlerce satırı tek tek DOM'a eklemek yerine tek parçada bağlanır.
      const RENDER_LIMIT = 1500;
      const truncated = !window._renderAllRows && filtered.length > RENDER_LIMIT;
      const shownItems = truncated ? filtered.slice(0, RENDER_LIMIT) : filtered;
      tbody.innerHTML = '';
      const frag = document.createDocumentFragment();
      shownItems.forEach(item => {
        const row = document.createElement('tr');
        const itemTip = item._tip || (isAriza ? 'ariza' : 'planli');
        if (itemTip === 'ariza') row.classList.add('row-ariza');

        const isPinned = pinnedSet.has(item.saha);
        const pinIcon = `<button class="pin-btn ${isPinned ? 'pinned' : ''}" onclick="event.stopPropagation(); togglePin('${(item.saha || '').replace(/'/g, "\\'")}')" title="${isPinned ? 'Takipten çıkar' : 'Takibe al'}">${isPinned ? '⭐' : '☆'}</button>`;
        const meta = pinnedSahaMeta[item.saha];
        const isLiveTab = (cat === 'ows' || cat === 'kapi' || cat === 'tumalarm');
        const noteBtn = (isTakip || isLiveTab) ? `<button class="note-btn ${meta ? 'has-note' : ''}" onclick="event.stopPropagation(); openNoteModal('${(item.saha || '').replace(/'/g, "\\'")}')" title="Not/işaret ekle">${meta && meta.flag ? meta.flag : '📝'}</button>` : '';
        const noteFlag = ((isTakip || isLiveTab) && meta && meta.flag) ? `<span class="note-flag">${meta.flag}${meta.note ? ' ' + meta.note.substring(0,20) + (meta.note.length > 20 ? '…' : '') : ''}</span>` : '';
        const orderBtns = (isTakip || isLiveTab) ? `<span class="order-btns"><button class="order-btn" onclick="event.stopPropagation(); movePinUp('${(item.saha || '').replace(/'/g, "\\'")}')" title="Yukarı taşı">▲</button><button class="order-btn" onclick="event.stopPropagation(); movePinDown('${(item.saha || '').replace(/'/g, "\\'")}')" title="Aşağı taşı">▼</button></span>` : '';
        const voltRaw = item._rawName || item.saha || '';
        let voltBadge = '';
        if (cat === 'ows' && (voltRaw || item.saha)) {
          const voltKey = String(voltRaw || item.saha || '');
          const voltKeyJs = voltKey.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
          // Rozete tıklamak SADECE o saha için DSP UPEU koşar (tekli okuma).
          const voltClick = `event.stopPropagation(); owsVoltageOne('${voltKeyJs}', this)`;
          const vbase = 'cursor:pointer; margin-left:0.4rem; padding:0.1rem 0.45rem; border-radius:6px; font-size:0.7rem; font-family:ui-monospace,Consolas,monospace; white-space:nowrap;';
          const vrec = _mmlVoltage[voltRaw] || _mmlVoltage[item.saha] || null;
          if (vrec) {
            const hasV = (vrec.voltage != null && vrec.voltage !== '');
            const vtxt = hasV ? String(vrec.voltage).replace('.', ',') + ' V' : '—';
            const vcol = hasV ? (vrec.voltage < 46 ? '#f87171' : '#6ee7b7') : '#94a3b8';
            const vbg = hasV ? 'rgba(16,185,129,0.14)' : 'rgba(148,163,184,0.12)';
            const vbd = hasV ? 'rgba(16,185,129,0.35)' : 'rgba(148,163,184,0.25)';
            const vtip = (vrec.ok ? ('DSP UPEU · ' + (vrec.ne || '')) : ('DSP UPEU: ' + (vrec.result || 'sonuç yok'))) + ' · bu sahayı tekrar okumak için tıkla';
            voltBadge = `<button type="button" class="volt-badge" title="${_esc(vtip)}" onclick="${voltClick}" style="${vbase} font-weight:700; color:${vcol}; background:${vbg}; border:1px solid ${vbd};">⚡ ${vtxt}</button>`;
          } else if (_mmlVoltageDone) {
            voltBadge = `<button type="button" class="volt-badge" title="Bu saha için DSP UPEU okunamadı · tekrar denemek için tıkla" onclick="${voltClick}" style="${vbase} color:#94a3b8; background:rgba(148,163,184,0.1); border:1px solid rgba(148,163,184,0.2);">⚡ —</button>`;
          } else {
            voltBadge = `<button type="button" class="volt-badge" title="Bu saha için şimdi DSP UPEU oku (tek saha)" onclick="${voltClick}" style="${vbase} color:#a78bfa; background:rgba(139,92,246,0.12); border:1px solid rgba(139,92,246,0.3);">⚡ Oku</button>`;
          }
        }
        const _kapiResearchSafe = String(item.saha || '').replace(/'/g, "\\'");
        const kapiResearchBtn = cat === 'kapi'
          ? `<button type="button" onclick="event.stopPropagation(); researchKapiSite('${_kapiResearchSafe}', this)" title="Arvento'da sahayı aç + Outlook Classic Gelen Kutusu'nda saha kodunu ara" style="padding:0.12rem 0.42rem; font-size:0.68rem; font-weight:700; background:rgba(14,165,233,0.14); border:1px solid rgba(14,165,233,0.45); color:#7dd3fc; border-radius:5px; cursor:pointer; white-space:nowrap;">🔎 Araştır</button>`
          : '';
        const sahaCell = `<td class="td-saha col-saha"><div class="td-saha-wrap">${orderBtns}${pinIcon}${noteBtn}${kapiClearedBadge(item)}<button class="saha-name-btn" onclick="event.stopPropagation(); siteClickRoute(event, '${(item.saha || '').replace(/'/g, "\\'")}')" oncontextmenu="siteCtxRoute(event, '${(item.saha || '').replace(/'/g, "\\'")}')" title="Sol tık: saha detayı · Alt+sol tık: 🔍 Saha'da otomatik seç (canlı alarmlar) · Ctrl+sol tık: MML'de seç · Sağ tık: rapora giriş · Ctrl+sağ tık: MML'de seç · Shift+sağ tık: Saha'da ara">${item.saha || '-'}</button>${kapiResearchBtn}${voltBadge}${noteFlag}</div></td>`;

        if (isLiveTab) {
          let tipLabel;
          const rawKey = item._rawName || item.saha || '';
          const isCustom = !!customStationMappings[rawKey];
          const mapBtn = `<button onclick="event.stopPropagation(); openManualMapModal('${rawKey.replace(/'/g, "\\'")}')" style="padding:0.15rem 0.4rem; font-size:0.78rem; background:${isCustom ? 'rgba(59,130,246,0.3)' : 'rgba(255,255,255,0.06)'}; border:1px solid ${isCustom ? '#3b82f6' : 'rgba(255,255,255,0.15)'}; color:${isCustom ? '#60a5fa' : '#94a3b8'}; border-radius:5px; margin-left:auto; cursor:pointer; line-height:1;" title="${isCustom ? 'Özel eşleştirildi (Düzenle)' : 'Saha eşleştirmesini düzenle'}">✏️</button>`;

          if (item._unmatched) {
            row.style.background = 'rgba(239, 68, 68, 0.05)';
            row.style.borderLeft = '3px solid #ef4444';
            tipLabel = `<div style="display:flex; align-items:center; gap:0.4rem;">
              <span class="tip-badge" style="background:rgba(220,38,38,0.2); color:#fca5a5; border:1px solid rgba(239,68,68,0.3); padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; font-size:0.75rem;">⚠️ Listede Yok</span>
              ${mapBtn}
            </div>`;
          } else if (itemTip === 'ariza') {
            row.style.background = 'rgba(239, 68, 68, 0.05)';
            row.style.borderLeft = '3px solid #f87171';
            tipLabel = `<div style="display:flex; align-items:center; gap:0.4rem;">
              <span class="tip-badge" style="background:rgba(239,68,68,0.15); color:#f87171; border:1px solid rgba(239,68,68,0.3); padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; font-size:0.75rem;">🚨 Arıza</span>
              ${mapBtn}
            </div>`;
          } else if (itemTip === 'planli') {
            row.style.background = 'rgba(56, 189, 248, 0.04)';
            row.style.borderLeft = '3px solid #38bdf8';
            tipLabel = `<div style="display:flex; align-items:center; gap:0.4rem;">
              <span class="tip-badge" style="background:rgba(56,189,248,0.14); color:#38bdf8; border:1px solid rgba(56,189,248,0.3); padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; font-size:0.75rem;">📅 Planlı</span>
              ${mapBtn}
            </div>`;
          } else if (cat === 'kapi') {
            row.style.background = 'rgba(2, 132, 199, 0.04)';
            row.style.borderLeft = '3px solid #0284c7';
            tipLabel = `<div style="display:flex; align-items:center; gap:0.4rem;">
              <span class="tip-badge" style="background:rgba(2,132,199,0.15); color:#7dd3fc; border:1px solid rgba(2,132,199,0.3); padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; font-size:0.75rem;">🚪 Kapı</span>
              ${mapBtn}
            </div>`;
          } else if (cat === 'tumalarm') {
            row.style.background = 'rgba(220, 38, 38, 0.04)';
            row.style.borderLeft = '3px solid #dc2626';
            tipLabel = `<div style="display:flex; align-items:center; gap:0.4rem;">
              <span class="tip-badge" style="background:rgba(220,38,38,0.15); color:#fca5a5; border:1px solid rgba(220,38,38,0.3); padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; font-size:0.75rem;">🚨 Alarm</span>
              ${mapBtn}
            </div>`;
          } else {
            row.style.background = 'rgba(245, 158, 11, 0.03)';
            row.style.borderLeft = '3px solid #f59e0b';
            tipLabel = `<div style="display:flex; align-items:center; gap:0.4rem;">
              <span class="tip-badge" style="background:rgba(245,158,11,0.14); color:#fbbf24; border:1px solid rgba(245,158,11,0.3); padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; font-size:0.75rem;">⚡ Mains</span>
              ${mapBtn}
            </div>`;
          }

          // Kapı kapandı (clear) ve 5 dk'lık bekleme süresi içinde: yeşil şeritli gösterim
          if (item._cleared) {
            row.style.background = 'rgba(16,185,129,0.06)';
            row.style.borderLeft = '3px solid #10b981';
          }

          if (cat === 'kapi' || cat === 'tumalarm') {
            row.innerHTML = `
              <td class="col-tip">${tipLabel}</td>
              ${sahaCell}
              <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
              <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
              <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
              <td class="col-tarih"><span class="time-badge" style="background:rgba(2,132,199,0.15);color:#7dd3fc;">${item.tarih || '-'}</span></td>
              <td class="col-saat"><span class="time-badge" style="background:rgba(2,132,199,0.15);color:#7dd3fc; font-weight:600;">${item.baslangic || '-'}</span></td>
              <td class="td-reason col-neden" title="${item.neden || ''}">${item.neden || '-'}</td>`;
          } else {
            row.innerHTML = `
              <td class="col-tip">${tipLabel}</td>
              ${sahaCell}
              <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
              <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
              <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
              <td class="td-reason col-neden" title="${item.neden || ''}">${item.neden || '-'}</td>`;
          }
        } else if (isSahalar) {
          row.innerHTML = `
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>`;
        } else if (isJenerator || itemTip === 'jenerator') {
          const gen = item._genData || item;
          row.style.background = 'rgba(245, 158, 11, 0.04)';
          row.style.borderLeft = '3px solid #f59e0b';
          const tipBadge = '<span class="tip-badge" style="background:rgba(245,158,11,0.2); color:#fbbf24; border:1px solid rgba(245,158,11,0.4); font-weight:700;">⚡ Çalışıyor</span>';

          const stopBtn = `<button class="btn btn-sm" onclick="event.stopPropagation(); triggerStopGenerator('${(item.saha || '').replace(/'/g, "\\'")}', ${gen.row_index || 'null'}, this)" 
            style="background:linear-gradient(135deg,#dc2626,#ef4444); color:#fff; border:none; padding:0.35rem 0.8rem; border-radius:6px; font-weight:700; cursor:pointer; font-size:0.75rem; white-space:nowrap; box-shadow:0 2px 4px rgba(220,38,38,0.3);" 
            title="Jeneratörü durdur ve şu anki zamanı Excel'e işle">
            🛑 Durdur
          </button>`;

          row.innerHTML = `
            <td class="col-tip">${tipBadge}</td>
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
            <td class="col-tarih"><span class="time-badge" style="background:rgba(245,158,11,0.15); color:#fbbf24;">${item.tarih || '-'}</span></td>
            <td class="col-saat"><span class="time-badge" style="background:rgba(245,158,11,0.15); color:#fbbf24; font-weight:700;">${item.baslangic || '-'}</span></td>
            <td class="td-reason col-neden">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:0.5rem;">
                <div style="flex:1; min-width:0;">
                  <div style="font-weight:600; color:#f8fafc; font-size:0.8rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
                    ${item.neden || '-'} ${gen.duration ? `<span style="font-size:0.72rem; color:#f59e0b; background:rgba(245,158,11,0.12); border:1px solid rgba(245,158,11,0.25); padding:0.1rem 0.35rem; border-radius:4px; margin-left:0.3rem;">⏱️ ${gen.duration}</span>` : ''}
                  </div>
                  <div style="font-size:0.7rem; color:#94a3b8; margin-top:0.15rem;">
                    👤 ${gen.personel || 'Bilinmiyor'} | 👮 ${gen.omc_nobetci || '-'} ${gen.j_seri ? `| Seri: ${gen.j_seri}` : ''}
                  </div>
                </div>
                ${stopBtn}
              </div>
            </td>`;
        } else if (isGirisler || itemTip === 'giris') {
          const e = item._girisData || item;
          const isRunning = Boolean(e.is_running);
          row.style.background = 'rgba(14, 165, 233, 0.04)';
          row.style.borderLeft = '3px solid #0ea5e9';
          const tipBadge = isRunning
            ? '<span class="tip-badge" style="background:rgba(245,158,11,0.2); color:#fbbf24; border:1px solid rgba(245,158,11,0.4); font-weight:700;">⚡ J. Çalışıyor</span>'
            : '<span class="tip-badge" style="background:rgba(14,165,233,0.18); color:#7dd3fc; border:1px solid rgba(14,165,233,0.4); font-weight:700;">🔓 Çıkış Bekliyor</span>';

          const girisStopBtn = isRunning ? `<button class="btn btn-sm" onclick="event.stopPropagation(); triggerStopGenerator('${(item.saha || '').replace(/'/g, "\\'")}', ${e.row_index || 'null'}, this)"
            style="background:linear-gradient(135deg,#dc2626,#ef4444); color:#fff; border:none; padding:0.35rem 0.8rem; border-radius:6px; font-weight:700; cursor:pointer; font-size:0.75rem; white-space:nowrap; box-shadow:0 2px 4px rgba(220,38,38,0.3);"
            title="Jeneratörü durdur ve şu anki zamanı Excel'e işle">🛑 Durdur</button>` : '';

          const girisExitBtn = `<button class="btn btn-sm" onclick="event.stopPropagation(); triggerCloseSiteEntry('${(item.saha || '').replace(/'/g, "\\'")}', ${e.row_index || 'null'})"
            style="background:linear-gradient(135deg,#059669,#10b981); color:#fff; border:none; padding:0.35rem 0.8rem; border-radius:6px; font-weight:700; cursor:pointer; font-size:0.75rem; white-space:nowrap; box-shadow:0 2px 4px rgba(5,150,105,0.3);"
            title="Çıkış (müdahale) saatini şu an olarak işle">🚪 Çıkış Gir</button>`;

          row.innerHTML = `
            <td class="col-tip">${tipBadge}</td>
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
            <td class="col-tarih"><span class="time-badge" style="background:rgba(14,165,233,0.12); color:#7dd3fc;">${item.tarih || '-'}</span></td>
            <td class="col-saat"><span class="time-badge" style="background:rgba(14,165,233,0.12); color:#7dd3fc; font-weight:600;">${item.baslangic || '-'}</span></td>
            <td class="td-reason col-neden">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:0.5rem;">
                <div style="flex:1; min-width:0;">
                  <div style="font-weight:600; color:#f8fafc; font-size:0.8rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
                    ${e.alarm_tipi ? `[${e.alarm_tipi}] ` : ''}${e.aciklama || '-'} ${e.elapsed ? `<span style="font-size:0.72rem; color:#38bdf8; background:rgba(14,165,233,0.12); border:1px solid rgba(14,165,233,0.25); padding:0.1rem 0.35rem; border-radius:4px; margin-left:0.3rem;">⏱️ ${e.elapsed} açık</span>` : ''}
                  </div>
                  <div style="font-size:0.7rem; color:#94a3b8; margin-top:0.15rem;">
                    👤 ${e.personel || '-'} | 👮 ${e.omc_nobetci || '-'} ${e.entry_dt ? `| Giriş: ${e.entry_dt}` : ''} ${e.j_seri ? `| J.Seri: ${e.j_seri}` : ''}
                  </div>
                </div>
                <div style="display:flex; gap:0.35rem; flex-shrink:0;">${girisStopBtn}${girisExitBtn}</div>
              </div>
            </td>`;
        } else if (isRapor || itemTip === 'rapor') {
          const r = item._recData || item;
          const isRunning = r.is_running;
          const statusBadge = isRunning
            ? '<span class="tip-badge" style="background:rgba(245,158,11,0.2); color:#fbbf24; border:1px solid rgba(245,158,11,0.4); font-weight:700;">⚡ J. Çalışıyor</span>'
            : (r.mudahale_saat ? '<span class="tip-badge" style="background:rgba(16,185,129,0.15); color:#34d399; border:1px solid rgba(16,185,129,0.3);">✔️ Çıkış Yapıldı</span>'
            : '<span class="tip-badge" style="background:rgba(59,130,246,0.15); color:#60a5fa; border:1px solid rgba(59,130,246,0.3);">📑 Kayıt</span>');

          const actionBtn = isRunning ? `<button class="btn btn-sm" onclick="event.stopPropagation(); triggerStopGenerator('${(item.saha || '').replace(/'/g, "\\'")}', ${r.row_index || 'null'}, this)" 
            style="background:linear-gradient(135deg,#dc2626,#ef4444); color:#fff; border:none; padding:0.25rem 0.6rem; border-radius:6px; font-weight:700; cursor:pointer; font-size:0.72rem; white-space:nowrap; box-shadow:0 2px 4px rgba(220,38,38,0.3);" title="Jeneratörü durdur">🛑 J. Durdur</button>`
            : (!r.mudahale_saat ? `<button class="btn btn-sm" onclick="event.stopPropagation(); triggerSiteExit('${(item.saha || '').replace(/'/g, "\\'")}', ${r.row_index || 'null'}, this)" 
            style="background:linear-gradient(135deg,#059669,#10b981); color:#fff; border:none; padding:0.25rem 0.6rem; border-radius:6px; font-weight:600; cursor:pointer; font-size:0.72rem; white-space:nowrap; box-shadow:0 2px 4px rgba(5,150,105,0.3);" title="Çıkış saatini işle">🚪 Çıkış Gir</button>` : '');

          row.innerHTML = `
            <td class="col-tip">${statusBadge}</td>
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
            <td class="col-tarih"><span class="time-badge" style="background:rgba(16,185,129,0.12); color:#6ee7b7;">${item.tarih || '-'}</span></td>
            <td class="col-saat"><span class="time-badge" style="background:rgba(16,185,129,0.12); color:#6ee7b7; font-weight:600;">${item.baslangic || '-'}</span></td>
            <td class="td-reason col-neden">
              <div style="display:flex; align-items:center; justify-content:space-between; gap:0.5rem;">
                <div style="flex:1; min-width:0;">
                  <div style="font-weight:600; color:#f8fafc; font-size:0.8rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
                    ${r.alarm_tipi ? `[${r.alarm_tipi}] ` : ''}${r.aciklama || '-'}
                  </div>
                  <div style="font-size:0.7rem; color:#94a3b8; margin-top:0.15rem;">
                    👤 ${r.personel || '-'} | 👮 ${r.omc_nobetci || '-'} ${r.mudahale_saat ? `| Çıkış: ${r.mudahale_saat}` : ''} ${r.j_seri ? `| J.Seri: ${r.j_seri}` : ''}
                  </div>
                </div>
                ${actionBtn}
              </div>
            </td>`;
        } else if (isAll || isMsearch || isTakip) {
          let tipLabel;
          if (itemTip === 'ariza') {
            tipLabel = '<span class="tip-badge tip-ariza">🚨 Arıza</span>';
          } else if (itemTip === 'planli') {
            tipLabel = '<span class="tip-badge tip-planli">📅 Planlı</span>';
          } else if (itemTip === 'canli') {
            if (item._unmatched) {
              row.classList.add('row-ariza'); // red
              tipLabel = '<span class="tip-badge" style="background:rgba(239,68,68,0.2);color:#f87171;border:1px solid rgba(239,68,68,0.4);">⚠️ Listede Yok</span>';
            } else {
              tipLabel = '<span class="tip-badge" style="background:rgba(245,158,11,0.18);color:#fbbf24;border:1px solid rgba(245,158,11,0.35);">⚡ Alarm</span>';
            }
          } else {
            tipLabel = '<span class="tip-badge tip-ok">✔️ Kesinti Yok</span>';
          }

          const timeCol = itemTip === 'ariza'
            ? `<span class="ariza-badge">${item.baslangic || 'Devam Ediyor'}</span>`
            : (itemTip === 'planli' ? `<span class="time-badge">${item.baslangic || '-'}</span>`
            : (itemTip === 'canli' ? `<span class="time-badge" style="background:rgba(245,158,11,0.15);color:#fbbf24;">${item.baslangic || '-'}</span>`
            : '-'));

          const reasonText = itemTip === 'ok'
            ? `<span style="color: #10b981; font-weight: 500;">${item.neden}</span>`
            : (item.kaynak ? item.kaynak + ' - ' : '') + (item.neden || '-');

          row.innerHTML = `
            <td class="col-tip">${tipLabel}</td>
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
            <td class="col-tarih" title="${itemTip === 'ok' ? '-' : formatDate(item.tarih || '')}">${itemTip === 'ok' ? '-' : formatDate(item.tarih || '')}</td>
            <td class="col-saat">${timeCol}</td>
            <td class="td-reason col-neden" title="${item.neden || ''}">${reasonText}</td>`;
        } else if (isAriza) {
          row.innerHTML = `
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
            <td class="col-saat"><span class="ariza-badge">${item.baslangic || 'Devam Ediyor'}</span></td>
            <td class="td-reason col-neden" title="${item.neden || ''}">${item.kaynak ? item.kaynak + ' - ' : ''}${item.neden || '-'}</td>`;
        } else {
          row.innerHTML = `
            ${sahaCell}
            <td class="col-il" title="${item.il || ''}">${item.il || '-'}</td>
            <td class="col-ilce" title="${item.ilce || ''}">${item.ilce || '-'}</td>
            <td class="col-mahalle" title="${item.mahalle || ''}">${item.mahalle || '-'}</td>
            <td class="col-tarih" title="${formatDate(item.tarih)}">${formatDate(item.tarih)}</td>
            <td class="col-saat"><span class="time-badge">${item.baslangic || '-'}</span></td>
            <td class="td-reason col-neden" title="${item.neden || ''}">${item.neden || '-'}</td>`;
        }
        frag.appendChild(row);

        // Append extra Excel columns for this row
        // (jeneratör/girişler tablolarında ek sütun başlığı yok → hücre de eklenmez)
        if (extraColNames.length > 0 && !isJenerator && !isGirisler) {
          const stData = stationDataMap[item.saha];
          extraColNames.forEach((col, i) => {
            const td = document.createElement('td');
            td.className = `td-extra col-extra col-x${i}`;
            const val = stData?.extra?.[col] || '';
            td.title = val;
            td.textContent = val || '-';
            row.appendChild(td);
          });
        }
      });
      tbody.appendChild(frag);
      if (truncated) {
        const infoRow = document.createElement('tr');
        infoRow.innerHTML = `<td colspan="${colSpan}" class="render-limit-note">Yalnızca ilk ${RENDER_LIMIT} satır gösteriliyor (toplam ${filtered.length} saha). ` +
          `<button class="btn btn-sm" onclick="window._renderAllRows=true; renderTable();">Tümünü göster</button></td>`;
        tbody.appendChild(infoRow);
      }
      applyColumnOrder();
      applySavedColumnWidths();
      initResizers();
      _lastTableRenderSignature = _tableRenderSignature();
    }

    async function exportToExcel() {
      if (lastRenderedData.length === 0) {
        alert('Aktarılacak veri bulunamadı!');
        return;
      }

      try {
        const result = await window.pywebview.api.export_to_excel(lastRenderedData);
        if (result.success) {
          alert(`Rapor Excel dosyası başarıyla kaydedildi:\n${result.filename}\n\nDosya konumu otomatik olarak açıldı.`);
        } else {
          alert('Hata: ' + result.error);
        }
      } catch (e) {
        alert('Sistem Hatası: ' + e.message);
      }
    }

    async function runAnalysis(filename, isAutoRefresh = false) {
      activeFilename = filename;
      lastAnalyzedFile = filename;

      if (!isAutoRefresh) {
        if (autoRefreshInterval) {
          clearInterval(autoRefreshInterval);
          autoRefreshInterval = null;
        }
        document.querySelectorAll('.analyze-btn, #btn-fetch-outages-header').forEach(b => {
          b.disabled = true;
          b.textContent = '⏳ Veriler çekiliyor...';
        });
        setStatus('Tüm ilçelerden planlı kesintiler ve aktif arızalar çekiliyor... Bu 15-30 saniye sürebilir.', '');
      } else {
        setStatus('🔄 Otomatik güncelleniyor... Yeni veriler çekiliyor.', 'info');
      }

      try {
        const result = await window.pywebview.api.analyze(filename);

        if (result.success) {
          const { dates, dateStats, totalOutages, totalStations, matched, activeMatched, totalActiveOutages, stations } = result.data;

          allMatched = matched;
          allActiveMatched = activeMatched || [];
          allOutageAreas = result.data.outageAreas || [];
          if (typeof haritaBolgeDataChanged === 'function') haritaBolgeDataChanged();
          allStations = stations || [];
          allDates = dates;
          extraColNames = result.data.extraColNames || [];

          // Build stationDataMap for drawer lookups
          stationDataMap = {};
          allStations.forEach(s => { stationDataMap[s.saha] = s; });
          stationBySaha = {};
          stationBySahaNorm = {};
          allStations.forEach(s => {
            if (!s.saha) return;
            stationBySaha[s.saha] = s;
            const n = normalizeTr(s.saha || '');
            if (n && !(n in stationBySahaNorm)) stationBySahaNorm[n] = s;
          });
          _fesCache.clear(); _invalidateStationFeatures();
          applyColumnSettings();
          renderExtraColumnSettingsUI();

          if (!isAutoRefresh) {
            selectedDate = 'all';
          }

          document.getElementById('master-search-section').style.display = '';
          document.getElementById('category-section').style.display = '';
          updateUIForCategory(selectedCategory);
          document.getElementById('dashboard').style.display = '';
          _showResultsPane(false);   // tablo, istatistikler güncellendikten sonra tek kez çizilir

          document.getElementById('stat-total').textContent = totalOutages;
          document.getElementById('stat-stations').textContent = totalStations;
          document.getElementById('stat-affected').textContent = matched.length;
          document.getElementById('stat-active').textContent = allActiveMatched.length;

          // Category badges
          document.getElementById('badge-planli').textContent = matched.length;
          const badgeAriza = document.getElementById('badge-ariza');
          badgeAriza.textContent = allActiveMatched.length;
          badgeAriza.className = 'category-badge badge-ariza' + (allActiveMatched.length > 0 ? ' has-items' : '');
          const badgeTedas = document.getElementById('badge-tedas');
          if (badgeTedas) badgeTedas.textContent = matched.length + allActiveMatched.length;
          document.getElementById('badge-takip').textContent = pinnedSahas.length;
          document.getElementById('badge-sahalar').textContent = allStations.length;

          renderDateTabs(dates, dateStats);

          document.querySelectorAll('#results-table th').forEach(th => {
            th.classList.remove('asc', 'desc');
            const entry = sortStack.find(s => s.column === th.dataset.column);
            if (entry) th.classList.add(entry.direction);
          });

          if (_renderTableAfterAnalysis(isAutoRefresh)) initResizers();

          const now = new Date();
          const timeString = now.toTimeString().split(' ')[0];
          document.getElementById('last-update-time').textContent = timeString;
          document.getElementById('auto-refresh-badge').style.display = 'inline-flex';

          let statusMsg = '';
          if (matched.length > 0 || allActiveMatched.length > 0) {
            statusMsg = `✅ ${isAutoRefresh ? 'Güncelleme' : 'Analiz'} tamamlandı! ${matched.length} saha planlı kesintiden, ${allActiveMatched.length} saha aktif arızadan etkileniyor. (${timeString})`;
          } else {
            statusMsg = `✅ ${isAutoRefresh ? 'Güncelleme' : 'Analiz'} tamamlandı. Hiçbir sahanızda kesinti/arıza yok. (${timeString})`;
          }
          const analyzeWarn = (result.data && result.data.warning) ? ' ⚠️ ' + result.data.warning : '';
          setStatus(statusMsg + analyzeWarn, analyzeWarn ? 'warn' : 'success');

          // Aktif arıza varsa Planlı listede kaybolmasın: analiz sonrası Arıza görünümüne geç.
          if (!isAutoRefresh && allActiveMatched.length > 0) {
            selectCategory('ariza');
          }

          if (!autoRefreshInterval) {
            autoRefreshInterval = setInterval(() => {
              if (activeFilename) runAnalysis(activeFilename, true);
            }, 3 * 60 * 1000);
          }

        } else {
          setStatus('❌ Hata: ' + result.error, 'error');
        }
      } catch (err) {
        setStatus('❌ Sistem Hatası: ' + err.message, 'error');
      }

      if (!isAutoRefresh) {
        document.querySelectorAll('.analyze-btn, #btn-fetch-outages-header').forEach(b => {
          b.disabled = false;
          b.textContent = '⚡ Kesintileri Çek';
        });
      }
    }

    let lastAnalyzedFile = null;

    async function loadStationsFast(targetFile) {
      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.load_stations_only) return;
        setStatus('⚡ Sahalar dosyadan okunuyor...', '');
        const res = await window.pywebview.api.load_stations_only(targetFile || null);
        if (res && res.success && res.stations && res.stations.length > 0) {
          allStations = res.stations;
          lastAnalyzedFile = res.filepath || res.filename;
          activeFilename = lastAnalyzedFile;
          stationDataMap = {};
          allStations.forEach(s => {
            if (s.saha) stationDataMap[s.saha] = s;
          });
          stationBySaha = {};
          stationBySahaNorm = {};
          allStations.forEach(s => {
            if (!s.saha) return;
            stationBySaha[s.saha] = s;
            const n = normalizeTr(s.saha || '');
            if (n && !(n in stationBySahaNorm)) stationBySahaNorm[n] = s;
          });
          _fesCache.clear(); _invalidateStationFeatures();
          if (res.extraCols) extraColNames = res.extraCols;
          applyColumnSettings();                     // yeni sütunlar için gizleme kuralları
          renderExtraColumnSettingsUI();             // ayar penceresi açıksa listeyi tazele

          document.getElementById('badge-sahalar').textContent = res.totalStations || allStations.length;
          document.getElementById('stat-stations').textContent = res.totalStations || allStations.length;

          // Reveal UI panels
          document.getElementById('master-search-section').style.display = '';
          document.getElementById('category-section').style.display = '';
          _showResultsPane();

          // Yeni Excel'den ek sütunlar değişmiş olabilir → sıra listesini tazele
          renderColumnOrderUI();
          // Saha listesi seçildikten sonra büyük yükleyici bölümünü küçült
          collapseExcelLoader(res.filename);
          // Ayarlarda seçilen açılış sekmesi (varsayılan: Tüm Sahalar)
          selectCategory(_tabSettings.defaultTab || 'sahalar');
          haritaOnStationsChanged();
          const warn = res.warning ? ' ⚠️ ' + res.warning : '';
          setStatus(`✅ "${res.filename}" yüklendi (${res.totalStations} saha listelendi).${warn}` +
                    ' İnternetten kesintileri sorgulamak için "⚡ Kesintileri Çek" butonuna basabilirsiniz.',
                    warn ? 'warn' : 'success');
        } else if (res && res.success) {
          // Dosya okundu ama tek saha çıkmadı → sessiz kalmak yerine nedenini yaz
          setStatus(`⚠️ "${res.filename}" okundu ama saha satırı bulunamadı.` +
                    (res.warning ? ' ' + res.warning : ' Başlık satırı ve İl/İlçe kolonlarını kontrol edin.'), 'error');
        } else if (res && res.error && !targetFile) {
          setStatus('Saha listesi (Excel/KMZ) seçilmedi. Lütfen bir dosya seçin.', '');
        } else if (res && res.error) {
          setStatus('❌ ' + res.error, 'error');
        }
      } catch (err) {
        console.warn('loadStationsFast error:', err);
      }
    }

    async function triggerFetchOutages() {
      const fileToUse = lastAnalyzedFile || activeFilename;
      if (!fileToUse) {
        setStatus('⚠️ Lütfen önce bir saha listesi Excel dosyası seçin.', 'error');
        browseExcel();
        return;
      }
      runAnalysis(fileToUse);
    }

    // Başlangıç işleri: `pywebviewready` olayı VE yedek yoklama yolu AYNI yeri çağırır.
    // Böylece köprü geç gelse de işler TAM BİR KEZ çalışır; kullanıcı pencereyi kapatıp
    // açmak zorunda kalmaz. Köprüye bağlı bölümler `try/catch` ile korunur çünkü
    // yöntemlerin bir kısmı gelmiş olabilir (ham TypeError konsola düşmesin).
    let _startupDone = false;
    function runStartup() {
      if (_startupDone) return;
      _startupDone = true;
      apiReady = true;
      // DOMContentLoaded anında pywebview hazır değilse ayar geri yükleme burada tamamlanır
      restoreUserSettingsFromDisk().then((restored) => { if (restored) reapplyUserSettings(); });
      loadExcelList();
      initDropZone();
      [[owsInit, 'ows'], [tumalarmInit, 'tumalarm'], [startLiveTimers, 'canli'],
       [initOmcReport, 'omc'], [codeFreshnessInit, 'tazelik'],
       [liveStatusInit, 'canli-kaynak']]
        .forEach(([fn, tag]) => {
          try {
            const r = fn();
            if (r && typeof r.catch === 'function') {
              r.catch(e => console.warn('başlangıç adımı (' + tag + '): ' + ((e && e.message) || e)));
            }
          } catch (e) {
            console.warn('başlangıç adımı (' + tag + '): ' + ((e && e.message) || e));
          }
        });
      setStatus('📁 Başlamak için bir saha listesi seçin (Excel .xlsx/.xls veya Google Earth .kmz) — 📂 Dosya Seç ya da sürükle-bırak.', '');
    }
    // Olay geldiğinde yöntemler bir an eksik olabilir → gelince başlat (tek kez)
    function _onBridgeReady() {
      if (_apiHas('find_excel_files')) { runStartup(); return; }
      setStatus('⏳ Uygulama köprüsü bekleniyor…', '');
      _apiWhenReady('find_excel_files', runStartup, 400, 150);
    }
    window.addEventListener('pywebviewready', _onBridgeReady);
    // Yedek yol: `pywebviewready` olayı gelmezse köprü YÖNTEMLERİ gelene kadar bekle.
    // Eskiden yalnız `window.pywebview` nesnesi kontrol ediliyordu; nesne boş olsa da doğru
    // olduğu için başlangıç çağrıları "find_excel_files is not a function" ile düşüyordu.
    // Artık: 3 sn sonra yoklamaya başla, yöntem gelince başlangıç işlerini BİR KEZ çalıştır
    // (kullanıcı pencereyi kapatıp açmak zorunda kalmaz); çok gecikirse bilgi ver, beklemeden vazgeçme.
    setTimeout(() => {
      if (apiReady || !window.pywebview) return;   // olay geldi ya da tarayıcıda çalışıyoruz
      const t0 = Date.now();
      let notified = false;
      const iv = setInterval(() => {
        if (apiReady) { clearInterval(iv); return; }
        if (!_apiHas('find_excel_files')) {
          if (!notified && Date.now() - t0 > 45000) {
            notified = true;
            setStatus('⚠️ Uygulama köprüsü (pywebview) gecikti — geldiğinde ekran kendiliğinden hazırlanır.', 'error');
          }
          if (Date.now() - t0 > 600000) clearInterval(iv);   // 10 dk sonra vazgeç
          return;
        }
        clearInterval(iv);
        runStartup();
      }, 150);
    }, 3000);

    async function browseExcel() {
      try {
        const result = await window.pywebview.api.browse_excel();
        if (result && result.success) {
          setStatus(`📂 Seçilen dosya: ${result.filename}`, '');
          await loadStationsFast(result.filepath);
        } else if (result && result.error && result.error !== 'Dosya seçilmedi.') {
          setStatus('❌ ' + result.error, 'error');
        }
      } catch (e) {
        setStatus('❌ Dosya seçme hatası: ' + e.message, 'error');
      }
    }

    // ===== SAHA LİSTESİ BÖLÜMÜNÜ KÜÇÜLT / BÜYÜT =====
    function collapseExcelLoader(filename) {
      const sec = document.getElementById('excel-loader-section');
      if (!sec) return;
      const nameEl = document.getElementById('excel-loader-name');
      if (nameEl && filename) nameEl.textContent = '📁 ' + filename;
      sec.classList.add('collapsed');
    }

    function expandExcelLoader() {
      const sec = document.getElementById('excel-loader-section');
      if (sec) sec.classList.remove('collapsed');
    }

    function initDropZone() {
      const dropZone = document.getElementById('drop-zone');
      if (!dropZone) return;
      ['dragenter', 'dragover'].forEach(evt => {
        dropZone.addEventListener(evt, e => { e.preventDefault(); e.stopPropagation(); dropZone.classList.add('drag-over'); });
      });
      ['dragleave', 'drop'].forEach(evt => {
        dropZone.addEventListener(evt, e => { e.preventDefault(); e.stopPropagation(); dropZone.classList.remove('drag-over'); });
      });
      document.addEventListener('dragover', e => e.preventDefault());
      document.addEventListener('drop', e => e.preventDefault());

      dropZone.addEventListener('drop', async (e) => {
        const file = e.dataTransfer.files[0];
        if (!file) return;
        const name = file.name.toLowerCase();
        if (!/\.(xlsx|xls|kmz|kml)$/i.test(name)) {
          setStatus('❌ Sadece .xlsx, .xls, .kmz veya .kml dosyaları kabul edilir.', 'error');
          return;
        }
        setStatus(`⏳ "${file.name}" yükleniyor...`, '');
        const reader = new FileReader();
        reader.onload = async () => {
          try {
            const dataUrl = reader.result;
            const base64 = dataUrl.split(',')[1];
            const saveResult = await window.pywebview.api.save_dropped_file(file.name, base64);
            if (saveResult.success) {
              setStatus(`✅ "${file.name}" yüklendi. Sahalar listeleniyor...`, 'success');
              await loadExcelList();
              await loadStationsFast(file.name);
            } else {
              setStatus('❌ Dosya kaydedilemedi: ' + saveResult.error, 'error');
            }
          } catch (err) {
            setStatus('❌ Dosya işleme hatası: ' + err.message, 'error');
          }
        };
        reader.readAsDataURL(file);
      });

      dropZone.addEventListener('click', () => browseExcel());
    }

    function openBulkPinModal() {
      document.getElementById('bulk-pin-input').value = '';
      document.getElementById('bulk-pin-status').className = 'bulk-status-msg';
      document.getElementById('bulk-pin-status').textContent = '';
      document.getElementById('bulk-pin-modal').style.display = 'flex';
    }

    function closeBulkPinModal() {
      document.getElementById('bulk-pin-modal').style.display = 'none';
    }

    function processBulkPin() {
      const text = document.getElementById('bulk-pin-input').value;
      const statusEl = document.getElementById('bulk-pin-status');
      
      const lines = text.split('\n');
      let addedCount = 0;
      let skippedCount = 0;
      let unmatchedList = [];
      const newSahas = [];

      lines.forEach(line => {
        const lineClean = line.trim();
        if (!lineClean) return;

        let match = findExcelStation(lineClean);

        if (match) {
          if (!pinnedSahas.includes(match.saha) && !newSahas.includes(match.saha)) {
            newSahas.push(match.saha); // Keep pasted order for the batch
            addedCount++;
          }
        } else {
          skippedCount++;
          unmatchedList.push(lineClean);
        }
      });

      if (newSahas.length > 0) {
        pinnedSahas = [...newSahas, ...pinnedSahas]; // Prepend new items to front in original order
      }

      if (addedCount > 0 || skippedCount > 0) {
        document.getElementById('badge-takip').textContent = pinnedSahas.length;
        renderTable();
        
        let msg = `✅ ${addedCount} yeni saha takibe eklendi.`;
        if (skippedCount > 0) {
          msg += ` ⚠️ ${skippedCount} saha Excel listesinde bulunamadığı için atlandı.`;
          console.log("Eşleşmeyen sahalar:", unmatchedList);
        }
        statusEl.className = 'bulk-status-msg success';
        statusEl.textContent = msg;

        setTimeout(() => {
          closeBulkPinModal();
        }, 3000);
      } else {
        statusEl.className = 'bulk-status-msg error';
        statusEl.textContent = '❌ Eklenecek veya eşleşen geçerli bir saha adı bulunamadı.';
      }
    }

    // ===== STATION DRAWER FUNCTIONS =====

    function openStationDrawer(sahaName) {
      if (Object.keys(_drawerModifiedFields).length > 0) {
        if (!confirm('Kaydedilmemiş değişiklik var. Devam edilsin mi?')) return;
        _drawerModifiedFields = {};
      }
      _drawerSaha = sahaName;
      _drawerModifiedFields = {};

      const station = stationDataMap[sahaName] || { saha: sahaName, il: '-', ilce: '-', mahalle: '-', extra: {} };

      // Header
      document.getElementById('drawer-saha-name').textContent = sahaName;

      // Priority fields
      document.getElementById('dp-il').textContent = station.il || '-';
      document.getElementById('dp-ilce').textContent = station.ilce || '-';
      document.getElementById('dp-mahalle').textContent = station.mahalle || '-';

      // Current outage info
      const today = new Date();
      const todayStr = `${today.getFullYear()}-${String(today.getMonth()+1).padStart(2,'0')}-${String(today.getDate()).padStart(2,'0')}`;
      const activeOutage = allActiveMatched.find(i => i.saha === sahaName);
      const plannedOutage = allMatched.find(i => i.saha === sahaName && i.tarih === todayStr);
      const outage = activeOutage || plannedOutage;
      const outageType = activeOutage ? 'ariza' : (plannedOutage ? 'planli' : 'ok');

      const box = document.getElementById('drawer-outage-box');
      box.className = `drawer-outage-box ${outageType}`;
      if (outageType === 'ok') {
        box.innerHTML = '<div style="font-weight:600; color:#34d399;">\u2714\ufe0f Aktif kesinti veya ar\u0131za yok</div>';
      } else {
        const badge = outageType === 'ariza' ? '\ud83d\udea8 Aktif Ar\u0131za' : '\ud83d\udcc5 Planl\u0131 Kesinti';
        const tarihStr = outageType === 'planli' ? formatDate(outage?.tarih || '') : (outage?.tarih || '-');
        box.innerHTML = `
          <div style="font-weight:700; margin-bottom:0.45rem;">${badge}</div>
          <div class="drawer-outage-grid">
            <div><span class="drawer-outage-label">Tarih</span><br>${tarihStr}</div>
            <div><span class="drawer-outage-label">Saat</span><br>${outage?.baslangic || '-'}</div>
            <div style="grid-column:1/-1;"><span class="drawer-outage-label">Neden</span><br>${outage?.neden || '-'}</div>
            ${outage?.kaynak ? `<div><span class="drawer-outage-label">Kaynak</span><br>${outage.kaynak}</div>` : ''}
          </div>`;
      }

      // Base fields inputs
      document.getElementById('dp-il').value = station.il || '';
      document.getElementById('dp-ilce').value = station.ilce || '';
      document.getElementById('dp-mahalle').value = station.mahalle || '';
      document.getElementById('dp-il').classList.remove('modified');
      document.getElementById('dp-ilce').classList.remove('modified');
      document.getElementById('dp-mahalle').classList.remove('modified');

      // Update Location Card & DCNMS
      updateDrawerLocationCard(station);

      // Update OMC Report Section & History
      updateDrawerOmcSection(station);

      // Extra Excel columns & custom data (Koordinat, Adres, etc.)
      const extra = station.extra || {};
      const keys = Object.keys(extra);
      const extraWrap = document.getElementById('drawer-extra-wrap');
      const grid = document.getElementById('drawer-extra-grid');
      grid.innerHTML = '';

      if (keys.length > 0) {
        extraWrap.style.display = '';
        keys.forEach(col => {
          const safeCol = col.replace(/"/g, '&quot;').replace(/'/g, "\\'");
          const safeVal = String(extra[col] || '');
          const colLower = col.toLowerCase();
          const isLongText = colLower.includes('adres') || colLower.includes('aciklama') || colLower.includes('not') || safeVal.length > 35;

          const div = document.createElement('div');
          div.className = 'drawer-field-item' + (isLongText ? ' full-width' : '');
          
          if (isLongText) {
            div.innerHTML = `
              <label class="drawer-field-label">${col}</label>
              <textarea class="drawer-input drawer-textarea" data-col="${safeCol}" oninput="onDrawerInput(this)">${safeVal}</textarea>`;
          } else {
            div.innerHTML = `
              <label class="drawer-field-label">${col}</label>
              <input class="drawer-input" data-col="${safeCol}" value="${safeVal.replace(/"/g, '&quot;')}" oninput="onDrawerInput(this)" />`;
          }
          grid.appendChild(div);
        });
      } else {
        extraWrap.style.display = 'none';
      }

      const saveBtn = document.getElementById('drawer-save-btn');
      saveBtn.disabled = false;
      saveBtn.textContent = '💾 Excel\'i Güncelle';

      // Open drawer
      document.getElementById('drawer-overlay').classList.add('open');
      document.getElementById('station-drawer').classList.add('open');
    }

    function closeDrawer() {
      if (Object.keys(_drawerModifiedFields).length > 0) {
        if (!confirm('Kaydedilmemiş değişiklik var. Kapatmak istiyor musunuz?')) return;
      }
      document.getElementById('drawer-overlay').classList.remove('open');
      document.getElementById('station-drawer').classList.remove('open');
      _drawerSaha = null;
      _drawerModifiedFields = {};
    }

    function onDrawerInput(input) {
      const col = input.dataset.col;
      const baseCol = input.dataset.baseCol;
      let original = '';

      if (col) {
        original = String(stationDataMap[_drawerSaha]?.extra?.[col] || '');
        if (input.value !== original) {
          input.classList.add('modified');
          _drawerModifiedFields[col] = input.value;
        } else {
          input.classList.remove('modified');
          delete _drawerModifiedFields[col];
        }
      } else if (baseCol) {
        const st = stationDataMap[_drawerSaha];
        original = String(st?.[baseCol] || '');
        // Find column name in Excel
        const excelColName = baseCol === 'il' ? (st?.col_il || 'İl') : (baseCol === 'ilce' ? (st?.col_ilce || 'İlçe') : 'Mahalle');
        if (input.value !== original) {
          input.classList.add('modified');
          _drawerModifiedFields[excelColName] = input.value;
        } else {
          input.classList.remove('modified');
          delete _drawerModifiedFields[excelColName];
        }
      }

      // Real-time Location Card update
      const currentStation = stationDataMap[_drawerSaha] || {};
      const currentExtra = { ...(currentStation.extra || {}) };
      document.querySelectorAll('#drawer-extra-grid .drawer-input').forEach(inp => {
        if (inp.dataset.col) currentExtra[inp.dataset.col] = inp.value;
      });
      const tempStation = {
        ...currentStation,
        il: document.getElementById('dp-il')?.value || currentStation.il,
        ilce: document.getElementById('dp-ilce')?.value || currentStation.ilce,
        mahalle: document.getElementById('dp-mahalle')?.value || currentStation.mahalle,
        extra: currentExtra
      };
      updateDrawerLocationCard(tempStation);
    }

    async function saveDrawerChanges() {
      if (!_drawerSaha) return;
      if (Object.keys(_drawerModifiedFields).length === 0) {
        alert('Herhangi bir değişiklik yapılmadı.');
        return;
      }
      const btn = document.getElementById('drawer-save-btn');
      if (btn) {
        btn.disabled = true;
        btn.textContent = '⏳ Güncelleniyor...';
      }

      try {
        const res = await window.pywebview.api.save_station_fields(_drawerSaha, _drawerModifiedFields);
        if (res.success) {
          // Update memory cache
          for (const [col, val] of Object.entries(_drawerModifiedFields)) {
            if (stationDataMap[_drawerSaha]?.extra) stationDataMap[_drawerSaha].extra[col] = val;
            const st = allStations.find(s => s.saha === _drawerSaha);
            if (st?.extra) st.extra[col] = val;
          }
          _invalidateStationFeatures();   // saha alanı değişti → eşleştirme önbelleği tazelenir
          _drawerModifiedFields = {};
          document.querySelectorAll('.drawer-extra-input').forEach(inp => inp.classList.remove('modified'));
          const bar = document.getElementById('drawer-save-bar');
          if (bar) bar.classList.remove('visible');
          renderTable();
          alert('✅ Excel dosyası başarıyla güncellendi!');
        } else {
          alert('❌ Hata: ' + (res.error || 'Bilinmeyen hata'));
        }
      } catch (err) {
        alert('❌ Kaydetme hatası: ' + err.message);
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = '💾 Excel\'i Güncelle';
        }
      }
    }


    // ===== OWS FUNCTIONS =====


    async function owsInit() {
      try {
        const url = await window.pywebview.api.get_ows_url();
        if (url) document.getElementById('ows-url-input').value = url;
      } catch(e) {}
    }



    function owsSetConnected(connected) {
      const badge = document.getElementById('ows-conn-badge');
      const tabBadge = document.getElementById('badge-ows');
      if (connected) {
        badge.style.cssText = 'font-size:0.72rem;padding:0.15rem 0.5rem;border-radius:10px;background:rgba(16,185,129,0.15);border:1px solid rgba(16,185,129,0.3);color:#34d399;white-space:nowrap;';
        badge.textContent = '● Bağlı';
        tabBadge.style.color = '#34d399';
      } else {
        badge.style.cssText = 'font-size:0.72rem;padding:0.15rem 0.5rem;border-radius:10px;background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);color:#f87171;white-space:nowrap;';
        badge.textContent = '● Bağlı Değil';
        tabBadge.style.color = '#f87171';
      }
    }

    // ===== CANLI YENİLEME (Mains · Kapı · Tüm Alarmlar) — varsayılan 1 sn, kalıcı =====
    // Chrome/sekme bulunamadığında 1 sn'lik denemeler DURDURULUR, 3 sn'lik yoklamaya
    // geçilir ve "Chrome bekleniyor" gösterilir; bağlantı gelince otomatik olarak eski
    // (hızlı) aralığa dönülür. Her kaynak (ows/kapi/tumalarm) bağımsız çalışır.
    const LIVE_REFRESH_STORAGE = 'userLiveRefreshSec';
    const LIVE_FETCHERS = {
      ows: () => owsFetch(true),
      kapi: () => kapiFetch(true),
      tumalarm: () => tumalarmFetch(true)
    };
    const _liveProbe = { ows: null, kapi: null, tumalarm: null };
    const _liveWaiting = { ows: false, kapi: false, tumalarm: false };

    function getLiveRefreshSec() {
      const v = parseInt(localStorage.getItem(LIVE_REFRESH_STORAGE), 10);
      return isNaN(v) ? 1 : v;
    }
    function setLiveRefreshSec(v) {
      try { localStorage.setItem(LIVE_REFRESH_STORAGE, String(v)); } catch (e) {}
    }
    function applyLiveRefreshSec() {
      const secs = String(getLiveRefreshSec());
      ['ows-refresh-select', 'kapi-refresh-select', 'tumalarm-refresh-select'].forEach(id => {
        const sel = document.getElementById(id);
        if (sel) sel.value = secs;
      });
    }
    function _getFastTimer(key) {
      return key === 'ows' ? _owsAutoTimer : (key === 'kapi' ? _kapiAutoTimer : _tumalarmAutoTimer);
    }
    function _setFastTimer(key, v) {
      if (key === 'ows') _owsAutoTimer = v;
      else if (key === 'kapi') _kapiAutoTimer = v;
      else _tumalarmAutoTimer = v;
    }
    function _startFastTimer(key, secs) {
      const t = _getFastTimer(key);
      if (t) { clearInterval(t); _setFastTimer(key, null); }
      if (secs > 0) _setFastTimer(key, setInterval(LIVE_FETCHERS[key], secs * 1000));
    }
    // Backend "Chrome/sekme bulunamadı" dedi mi? (metinden de anlarız — yedek)
    function isChromeUnavailable(res) {
      if (!res || res.success) return false;
      if (res.chrome_unavailable) return true;
      const err = String(res.error || '').toLowerCase();
      return err.includes('bulunamad') || err.includes('websocket') || err.includes('baglan');
    }
    // Chrome/sekme bulunamadı → bu kaynağın 1 sn'lik denemelerini durdur, 3 sn yoklamaya geç
    function enterLiveWaiting(key) {
      if (_liveWaiting[key]) return;
      if (getLiveRefreshSec() <= 0) return;   // otomatik yenileme kapalıysa yoklama da yapılmaz
      _liveWaiting[key] = true;
      _startFastTimer(key, 0);                // hızlı timer'ı durdur
      if (_liveProbe[key]) clearInterval(_liveProbe[key]);
      const probeSecs = Math.max(3, getLiveRefreshSec());
      _liveProbe[key] = setInterval(LIVE_FETCHERS[key], probeSecs * 1000);
    }
    // Kaynak yeniden başarılı oldu → normal (hızlı) aralığa dön
    function exitLiveWaiting(key) {
      if (!_liveWaiting[key]) return;
      _liveWaiting[key] = false;
      if (_liveProbe[key]) { clearInterval(_liveProbe[key]); _liveProbe[key] = null; }
      _startFastTimer(key, getLiveRefreshSec());
    }
    // Üç canlı sekmeyi AYNI aralıkta yeniden başlatir (sürekli çalışır; sekme değişince durmaz)
    function syncLiveRefresh(sourceId) {
      const sel = sourceId ? document.getElementById(sourceId) : null;
      const secs = sel ? parseInt(sel.value, 10) : getLiveRefreshSec();
      setLiveRefreshSec(secs);
      applyLiveRefreshSec();
      // aralık değişti/kapandı → tüm bekleme modlarını sıfırla, timer'ları yeniden kur
      Object.keys(LIVE_FETCHERS).forEach(key => {
        _liveWaiting[key] = false;
        if (_liveProbe[key]) { clearInterval(_liveProbe[key]); _liveProbe[key] = null; }
        _startFastTimer(key, secs);
      });
    }
    function startLiveTimers() { syncLiveRefresh(null); }

    function owsSetAutoRefresh() {
      syncLiveRefresh('ows-refresh-select');
    }

    // Üç alarm sekmesinden açık olmayanları tek düğmeyle açar (her birini elle açmaya gerek kalmasın).
    async function openAlarmTabs() {
      const btn = document.getElementById('open-tabs-btn');
      if (!(window.pywebview && window.pywebview.api && window.pywebview.api.oss_open_alarm_tabs)) {
        showToast('Uygulamayı yeniden başlatın (bu özellik yeni).', 'error', 3500); return;
      }
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Açılıyor...'; }
      try {
        let kapiUrl = '';
        try { kapiUrl = localStorage.getItem('userKapiUrl') || ''; } catch (e) {}
        const owsEl = document.getElementById('ows-url-input');
        const tumEl = document.getElementById('tumalarm-url-input');
        const res = await window.pywebview.api.oss_open_alarm_tabs({
          mains: owsEl ? owsEl.value.trim() : '',
          kapi: kapiUrl,
          tumalarm: tumEl ? tumEl.value.trim() : ''
        });
        if (!res.success) { showToast(res.error || 'Sekmeler açılamadı.', 'error', 4000); return; }
        const d = res.detail || {};
        const label = {mains: 'Mains', kapi: 'Kapı', tumalarm: 'Tüm Alarmlar'};
        const parts = Object.keys(label).map(k => label[k] + ': ' + (d[k] || '?'));
        showToast('📑 ' + parts.join(' · '), res.opened > 0 ? 'success' : 'info', 4500);
      } catch (e) { showToast('Hata: ' + e.message, 'error', 4000); }
      finally { if (btn) { btn.disabled = false; btn.textContent = '📑 Alarm sekmelerini aç'; } }
    }

    // Canlı sekmelerde (saniyede bir yenilenen) tabloyu, veri GERÇEKTEN değiştiyse yeniden çiz:
    // aynı liste için 470 satırı her saniye baştan kurmak boşuna; imza aynıysa atlanır.
    // (Sıralama/filtre/sütun değişikliği renderTable'ı doğrudan çağırır; bu kapı yalnız
    //  fetch kaynaklı çizimi etkiler, o yüzden onları engellemez.)
    const _liveRenderSig = { ows: null, kapi: null, tumalarm: null };
    function _liveSig(items) {
      if (!items || !items.length) return '0';
      let s = items.length + ':';
      for (let i = 0; i < items.length; i++) {
        const it = items[i] || {};
        s += (it.name || '') + '|' + (it.alarmType || '') + '|' + (it.status || '') + '|' + (it.fullTime || it.tarih || '') + '|' + (it._unmatched ? 'U' : '') + ';';
      }
      return s;
    }
    function _liveRenderChanged(cat, items) {
      const sig = _liveSig(items);
      if (_liveRenderSig[cat] === sig) return false;
      _liveRenderSig[cat] = sig;
      return true;
    }

    async function owsLaunchChrome() {
      const btn = document.getElementById('ows-launch-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Açılıyor...'; }
      try {
        const url = document.getElementById('ows-url-input').value.trim();
        const res = await window.pywebview.api.launch_chrome_debug(url || null);
        if (res.success) {
          owsSetConnected(true);
          document.getElementById('ows-status-text').textContent = '✅ Chrome açıldı — sekmede OWS/Alarm sayfanıza giriş yapın, alarmlar otomatik çekilecektir.';
          owsSetAutoRefresh();
        } else {
          alert('Chrome açma hatası: ' + res.error);
        }
      } catch(e) { alert('Hata: ' + e.message); }
      finally { if (btn) { btn.disabled = false; btn.textContent = '🚀 Chrome\'u Aç & Bağlan'; } }
    }

    async function owsFetch(silent = false) {
      if (_owsInFlight) return;
      _owsInFlight = true;
      const btn = document.getElementById('ows-fetch-btn');
      const statusEl = document.getElementById('ows-status-text');
      const kwInput = document.getElementById('ows-keyword-input');
      const keywords = kwInput ? kwInput.value.split(',').map(s => s.trim()).filter(Boolean) : null;
      if (!silent) { btn.disabled = true; btn.textContent = '⏳ Çekiliyor...'; }
      try {
        const res = await window.pywebview.api.extract_chrome_ows_data(keywords && keywords.length ? keywords : null);
        if (!res.success) {
          owsSetConnected(false);
          if (isChromeUnavailable(res)) {
            // keep: Mains görünümü şu an açık değil → liste SİLİNMEZ, nedeni yazılır
            statusEl.textContent = res.keep && _owsStationNames.length
              ? '⚠️ ' + _owsStationNames.length + ' saha — ' + res.error
              : '⏳ Chrome bekleniyor…';
            enterLiveWaiting('ows');
          } else {
            statusEl.textContent = '❌ ' + res.error;
          }
          return;
        }
        owsSetConnected(true);
        exitLiveWaiting('ows');
        // Kısmi okuma (tarayıcı sekmesi kapalı) → ÖNCEKİ listeyi KORU, alarmlar kaybolmasın
        if (res.partial && _owsStationNames.length) {
          const n0 = _owsStationNames.length;
          statusEl.textContent = '⚠️ ' + n0 + ' saha — liste korunuyor' +
            (res.partial_reason ? ' (' + res.partial_reason + ')' : '');
          return;
        }
        _owsStationItems = res.items || [];
        _owsStationNames = res.names || [];
        if (typeof haritaAlarmDataChanged === 'function') haritaAlarmDataChanged('ows');
        const now = new Date().toLocaleTimeString('tr-TR', {hour:'2-digit',minute:'2-digit',second:'2-digit'});
        document.getElementById('ows-last-refresh').textContent = 'Son: ' + now;
        // Izgara eksik okunduysa (sanal ızgara: DOM'da görünen satırlar) sayıyı kaynaktaki
        // toplamla birlikte yaz → kullanıcı eksikliği tahmin etmek zorunda kalmasın.
        const grid = res.grid || null;
        const gridTotal = grid ? (grid.stations || grid.dom_rows || 0) : 0;
        const gridMissing = grid && grid.incomplete ? (gridTotal - _owsStationNames.length) : 0;
        if (gridMissing > 0) {
          statusEl.textContent = '⚠️ ' + _owsStationNames.length + '/' + gridTotal + ' saha — ' +
            gridMissing + ' saha daha var' +
            ((grid.picked === null || grid.picked === undefined) ? ' (sanal ızgara; REST verisi bekleniyor)' : '');
        } else {
          statusEl.textContent = `✅ ${_owsStationNames.length} saha alındı (${res.source || 'Chrome'})`;
        }
        // Update tab badge
        owsUpdateBadge();
        // Sadece Mains sekmesi açıkken tabloyu yeniden çiz. Bu döngü saniyede bir
        // çalışıyor; koşulsuz çizim, AÇIK olan sekmeyi (1500 satıra kadar) saniyede
        // iki kez baştan kuruyordu (_showResultsPane içinde de renderTable var).
        // Kapı ve Tüm Alarmlar döngüleri zaten aynı şekilde korunuyor.
        if (selectedCategory === 'ows') {
          const rsOws = document.getElementById('results-section');
          if (rsOws) rsOws.style.display = '';
          if (_liveRenderChanged('ows', _owsStationItems)) renderTable();
        } else { _liveRenderChanged('ows', _owsStationItems); }

        // === Kesinti bildirimi YALNIZ aktif Mains alarmı olan sahalar için ===
        // Mains alarmı saha listesiyle tabloyla AYNI eşleştirmeyle (findExcelStationCached) bağlanır;
        // temizlenmiş (cleared) alarmlar sayılmaz. Aktif arıza her zaman, planlı kesinti yalnız
        // BUGÜNKÜ ise bildirilir. Aynı saha+kesinti için Python tarafı bir kez bildirir.
        const hitItems = _owsMainsOutageHits();
        if (hitItems.length > 0) {
          // Aynı küme için her saniye köprü çağrısı yapılmasın — yalnız küme değişince gönder
          const notifyKey = hitItems.map(h => h.saha + '#' + (h.outage_no || h.tarih || '')).sort().join('|');
          if (notifyKey !== _owsLastNotifiedKey) {
            _owsLastNotifiedKey = notifyKey;
            try { await window.pywebview.api.send_live_mains_notification(hitItems); } catch(e) {}
          }
        }
      } catch(e) { statusEl.textContent = '❌ ' + e.message; }
      finally { _owsInFlight = false; if (!silent) { btn.disabled = false; btn.textContent = '📡 Alarmları Çek'; } }
    }

    // ===== Mains → DSP UPEU (toplu giriş gerilimi) =====
    // Listedeki (mains alarmı alan) her saha için DSP UPEU çalıştırılır ve giriş gerilimi
    // sahanın adının yanına yazılır. Butona tekrar basmak değerleri yeniden okur.
    async function owsVoltages() {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const list = _owsStationItems.length > 0 ? _owsStationItems : _owsStationNames.map(n => ({ name: n }));
      const names = [];
      const seen = new Set();
      list.forEach(it => { const n = ((it && it.name) || '').trim(); if (n && !seen.has(n)) { seen.add(n); names.push(n); } });
      if (!names.length) { showToast('Mains alarmı yok — önce "📡 Alarmları Çek" deyin.', 'error'); return; }
      const btn = document.getElementById('ows-volt-btn');
      const st = document.getElementById('ows-volt-status');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ ' + names.length + ' saha okunuyor...'; }
      if (st) st.textContent = '';
      try {
        const res = await _apiCall('mml_voltages', names);
        if (!res || !res.success) {
          const err = (res && res.error) || 'Voltaj okunamadı.';
          // NE ağacı (treeId) hazır değilse tipik hata: "treeId alinamadi (NE agaci yenilenemedi)."
          // Kullanıcıya ne yapması gerektiğini açıkça söyle.
          const hint = /treeId|agaci|ağac/i.test(err)
            ? ' — MML Command sekmesi açık olmalı ve NE ağacı yüklenmiş olmalı. “🔌 Bağlan / Kontrol” ile durumu düzeltip tekrar deneyin.'
            : '';
          if (st) st.textContent = '❌ ' + err + hint;
          showToast('Voltaj okunamadı: ' + err + hint, 'error');
          return;
        }
        const map = {};
        (res.rows || []).forEach(r => { if (r && r.name) map[r.name] = r; });
        _mmlVoltage = map;
        _mmlVoltageDone = true;
        renderTable();
        const okN = res.okCount || 0;
        const badRows = (res.rows || []).filter(r => r && r.voltage == null);
        const why = badRows.length ? ((badRows[0].result || badRows[0].error) || 'sonuç yok') : 'sonuç yok';
        const now = new Date().toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        if (!okN) {
          if (st) st.textContent = `❌ 0/${names.length} voltaj okunamadı · ${why}`;
          showToast(`Voltaj okunamadı: 0/${names.length} · ${why}`, 'error', 6000);
        } else if (badRows.length) {
          if (st) st.textContent = `⚠️ ${okN}/${names.length} voltaj okundu · ${why} · ${now}`;
          showToast(`Voltaj kısmi: ${okN}/${names.length} saha`, 'info', 5000);
        } else {
          if (st) st.textContent = `⚡ ${okN}/${names.length} voltaj okundu · ${now}`;
          showToast(`Voltaj güncellendi: ${okN}/${names.length} saha`);
        }
      } catch (e) {
        if (st) st.textContent = '❌ ' + e.message;
        showToast('Voltaj hatası: ' + e.message, 'error');
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '⚡ DSP UPEU Voltaj'; }
      }
    }

    // TEK SAHA voltaj: Mains tablosundaki rozete tıklanınca yalnız o saha için
    // DSP UPEU koşar ve rozeti günceller (toplu okumayı beklemeden).
    async function owsVoltageOne(rawName, btnEl) {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const nm = String(rawName || '').trim();
      if (!nm) return;
      if (btnEl) { btnEl.disabled = true; btnEl.textContent = '⏳ okunuyor...'; }
      try {
        const res = await api.mml_voltages([nm]);
        if (!res || !res.success) {
          const err = (res && res.error) || 'bilinmeyen hata';
          showToast('Voltaj okunamadı: ' + err, 'error');
          if (btnEl) { btnEl.disabled = false; btnEl.textContent = '⚡ —'; }
          return;
        }
        const row = (res.rows || []).find(r => r && r.name === nm) || (res.rows || [])[0] || null;
        if (row) {
          _mmlVoltage[nm] = row;
          if (row.neName) _mmlVoltage[row.neName] = row;
        }
        _mmlVoltageDone = true;
        const v = row && row.voltage;
        if (v != null) showToast('⚡ ' + nm + ' · ' + String(v).replace('.', ',') + ' V');
        else showToast('⚡ ' + nm + ' · voltaj okunamadı (' + ((row && row.result) || 'sonuç yok') + ')', 'error');
        renderTable();
      } catch (e) {
        showToast('Voltaj hatası: ' + e.message, 'error');
        if (btnEl) { btnEl.disabled = false; btnEl.textContent = '⚡ —'; }
      }
    }

    // ===== KAPI AÇIK FUNCTIONS =====

    function kapiSetConnected(connected) {
      const badge = document.getElementById('kapi-conn-badge');
      const tabBadge = document.getElementById('badge-kapi');
      if (connected) {
        badge.style.cssText = 'font-size:0.72rem;padding:0.15rem 0.5rem;border-radius:10px;background:rgba(2,132,199,0.15);border:1px solid rgba(2,132,199,0.3);color:#7dd3fc;white-space:nowrap;';
        badge.textContent = '● Bağlı';
        if (tabBadge) tabBadge.style.color = '#7dd3fc';
      } else {
        badge.style.cssText = 'font-size:0.72rem;padding:0.15rem 0.5rem;border-radius:10px;background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);color:#f87171;white-space:nowrap;';
        badge.textContent = '● Bağlı Değil';
        if (tabBadge) tabBadge.style.color = '#f87171';
      }
    }

    function kapiSetAutoRefresh() {
      syncLiveRefresh('kapi-refresh-select');
    }

    // ===== Kapı Açık: temizlenen alarmı listede tut (varsayılan: HEMEN kaldır) =====
    // Kaynak görünüm yalnız AKTİF alarmları döndürdüğü için "temizlendi" bilgisi burada,
    // bir önceki çekimle karşılaştırılarak çıkarılır (site adı = kimlik).
    // Kullanıcı isteği: "kapı alarmının 5 dk sonra kalkma" davranışı İPTAL — kapı kapanınca
    // (alarm clear olunca) satır varsayılan olarak HEMEN listeden kalkar. İstenirse aşağıdaki
    // menüden isteğe bağlı olarak bir süre daha listede tutulabilir.
    const KAPI_GRACE_STORAGE = 'userKapiGraceMin';
    const KAPI_GRACE_VERSION = 'userKapiGraceDefaultV2';   // v2: varsayılan 5 dk → 0 (hemen kaldır)
    let _kapiPrevItems = {};   // önceki çekimde AKTİF olanlar (anahtar → item)
    let _kapiGrace = {};       // temizlenenler: anahtar → {item, clearedAt}
    let _kapiGraceTimer = null;

    function getKapiGraceMin() {
      try {
        // Tek seferlik geçiş: eski sürümlerde varsayılan 5 dk idi. Kullanıcı bunu
        // değiştirmemişse (kayıt yok ya da 5) yeni varsayılan 0'a çekilir; farklı bir
        // seçim (2/10/30) yaptıysa korunur.
        if (!localStorage.getItem(KAPI_GRACE_VERSION)) {
          const cur = localStorage.getItem(KAPI_GRACE_STORAGE);
          if (cur === null || cur === '5') localStorage.setItem(KAPI_GRACE_STORAGE, '0');
          localStorage.setItem(KAPI_GRACE_VERSION, '1');
        }
      } catch (e) {}
      const v = parseInt(localStorage.getItem(KAPI_GRACE_STORAGE), 10);
      return isNaN(v) ? 0 : v;
    }
    function setKapiGraceMin(v) { try { localStorage.setItem(KAPI_GRACE_STORAGE, String(v)); } catch (e) {} }
    function applyKapiGraceSec() {
      const sel = document.getElementById('kapi-grace-select');
      if (sel) sel.value = String(getKapiGraceMin());
    }
    function kapiSetGraceMin() {
      const sel = document.getElementById('kapi-grace-select');
      setKapiGraceMin(sel ? parseInt(sel.value, 10) : 0);
      kapiPurgeGrace();
      kapiUpdateBadge();
      const st = document.getElementById('kapi-status-text');
      if (st && (_kapiStationItems.length || kapiGraceItems().length)) st.textContent = kapiStatusText();
      if (selectedCategory === 'kapi') renderTable();
    }
    function _kapiKey(it) {
      const n = (it && (it.name || (typeof it === 'string' ? it : ''))) || '';
      return String(n).trim().toLocaleLowerCase('tr-TR');
    }
    // Her çekimde temizlenenler İKİ yoldan bulunur:
    //   (a) kaynağın DURUM sütununda 'Cleared/Temizlendi' işaretli gelenler (güvenilir),
    //   (b) bir önceki çekimde aktif olup artık listede OLMAYANLAR (satır düşmesi).
    // Böylece kapı sayfası temizleri listede tutsa bile alarm 'kalkar' (kullanıcı: "kapı
    // sekmesindeki alarmlar kalkmıyor").
    function kapiApplyGrace(items) {
      const now = Date.now();
      const active = {}, clearedNow = {};
      (items || []).forEach(it => {
        const k = _kapiKey(it);
        if (!k) return;
        if (it.cleared) clearedNow[k] = it; else active[k] = it;
      });
      // Alarm geri geldi (yeniden aktif) → temizlenme kaydı silinir
      Object.keys(active).forEach(k => { if (_kapiGrace[k]) delete _kapiGrace[k]; });
      // (a) Kaynağın 'cleared' işaretledikleri → temizlendi
      Object.keys(clearedNow).forEach(k => {
        if (!_kapiGrace[k]) _kapiGrace[k] = { item: clearedNow[k], clearedAt: now };
      });
      // (b) Önceki çekimde aktif olup artık gelmeyenler → temizlendi
      Object.keys(_kapiPrevItems).forEach(k => {
        if (!active[k] && !clearedNow[k] && !_kapiGrace[k]) _kapiGrace[k] = { item: _kapiPrevItems[k], clearedAt: now };
      });
      _kapiPrevItems = active;   // yalnız AKTİF satırlar 'önceki aktif' sayılır
      kapiPurgeGrace();
      kapiStartGraceTimer();
    }
    function kapiPurgeGrace() {
      const ms = getKapiGraceMin() * 60000;
      const now = Date.now();
      Object.keys(_kapiGrace).forEach(k => {
        if (ms <= 0 || (now - _kapiGrace[k].clearedAt) >= ms) delete _kapiGrace[k];
      });
    }
    // Süresi dolmamış 'temizlendi' kayıtları (tabloya eklenir; aktifte olanlar tekrarlanmaz)
    function kapiGraceItems() {
      const ms = getKapiGraceMin() * 60000;
      const now = Date.now();
      const out = [];
      if (ms <= 0) return out;
      Object.keys(_kapiGrace).forEach(k => {
        if (_kapiPrevItems[k]) return;
        const g = _kapiGrace[k];
        out.push(Object.assign({}, g.item, { _cleared: true, _clearedAt: g.clearedAt,
          _graceLeftMs: Math.max(0, ms - (now - g.clearedAt)) }));
      });
      return out;
    }
    // Oto. yenileme kapalı olsa da süresi dolanlar kendiliğinden kalksın
    function kapiStartGraceTimer() {
      if (_kapiGraceTimer) return;
      _kapiGraceTimer = setInterval(() => {
        const before = Object.keys(_kapiGrace).length;
        kapiPurgeGrace();
        if (Object.keys(_kapiGrace).length !== before) {
          kapiUpdateBadge();
          const st = document.getElementById('kapi-status-text');
          if (st && _kapiStationItems.length) st.textContent = kapiStatusText();
          if (selectedCategory === 'kapi') renderTable();
        }
      }, 15000);
    }
    function kapiUpdateBadge() {
      const total = _kapiStationItems.length + kapiGraceItems().length;
      const badge = document.getElementById('badge-kapi');
      if (badge) {
        badge.textContent = total > 0 ? String(total) : '●';
        badge.style.background = kapiGraceItems().length ? '#10b981' : '#0284c7';
      }
    }
    function kapiStatusText(source) {
      const active = _kapiStationItems.length;
      const grace = kapiGraceItems().length;
      return '✅ ' + active + ' aktif' +
        (grace ? ' · 🟢 ' + grace + ' yeni temizlendi (' + getKapiGraceMin() + ' dk listede kalacak)' : '') +
        (source ? ' (' + source + ')' : '');
    }
    // '🟢 temizlendi · 4 dk' rozeti (kaç dk sonra listeden kalkacağı)
    // Kalan süre HER çizimde `clearedAt`'ten hesaplanır (donmuş değer göstermez)
    function kapiClearedBadge(item) {
      if (!item || !item._cleared) return '';
      const ms = getKapiGraceMin() * 60000;
      const left = item._clearedAt ? Math.max(0, ms - (Date.now() - item._clearedAt)) : (item._graceLeftMs || 0);
      const dk = Math.max(1, Math.ceil(left / 60000));
      return '<span class="note-flag" style="background:rgba(16,185,129,0.16); color:#6ee7b7; border:1px solid rgba(16,185,129,0.4);" ' +
        'title="Kapı kapandı — bu süre sonunda satır listeden kalkar">🟢 temizlendi · ' + dk + ' dk</span>';
    }

    async function kapiFetch(silent = false) {
      if (_kapiInFlight) return;
      _kapiInFlight = true;
      const btn = document.getElementById('kapi-fetch-btn');
      const statusEl = document.getElementById('kapi-status-text');
      if (!silent && btn) { btn.disabled = true; btn.textContent = '⏳ Çekiliyor...'; }
      try {
        const res = await window.pywebview.api.extract_chrome_door_data(null);
        if (!res.success) {
          kapiSetConnected(false);
          if (isChromeUnavailable(res)) {
            if (statusEl) statusEl.textContent = res.keep && _kapiStationNames.length
              ? '⚠️ ' + _kapiStationNames.length + ' saha — ' + res.error
              : '⏳ Chrome bekleniyor…';
            enterLiveWaiting('kapi');
          } else if (statusEl) {
            statusEl.textContent = '❌ ' + res.error;
          }
          return;
        }
        kapiSetConnected(true);
        exitLiveWaiting('kapi');
        // Kısmi/şüpheli boş okuma (sayfa görünür değil) → ÖNCEKİ listeyi KORU
        if (res.partial && _kapiStationNames.length) {
          if (statusEl) statusEl.textContent = '⚠️ ' + _kapiStationNames.length + ' saha — liste korunuyor' +
            (res.partial_reason ? ' (' + res.partial_reason + ')' : '');
          return;
        }
        if (Array.isArray(res.gen_items)) _kapiGenItems = res.gen_items;
        const _allKapi = res.items || [];
        // Kaynağın 'cleared' işaretledikleri AKTİF sayılmaz (tabloda 'temizlendi' olarak görünür)
        _kapiStationItems = _allKapi.filter(it => !it.cleared);
        _kapiStationNames = _kapiStationItems.map(it => it.name);
        kapiApplyGrace(_allKapi);   // temizlenenleri (işaretli + düşen) süre boyunca listede tut
        const now = new Date().toLocaleTimeString('tr-TR', {hour:'2-digit',minute:'2-digit',second:'2-digit'});
        const lastEl = document.getElementById('kapi-last-refresh');
        if (lastEl) lastEl.textContent = 'Son: ' + now;
        if (statusEl) statusEl.textContent = kapiStatusText(res.source || 'Chrome');
        kapiUpdateBadge();
        owsUpdateBadge();
        if (_liveRenderChanged('owsgen', _owsGenItems()) && selectedCategory === 'ows') renderTable();
        if (typeof haritaAlarmDataChanged === 'function') haritaAlarmDataChanged('kapi');
        // Re-render if we are on kapi tab
        if (selectedCategory === 'kapi') {
          document.getElementById('results-section').style.display = '';
          if (_liveRenderChanged('kapi', _kapiStationItems)) renderTable();
        } else { _liveRenderChanged('kapi', _kapiStationItems); }
      } catch(e) { if (statusEl) statusEl.textContent = '❌ ' + e.message; }
      finally { _kapiInFlight = false; if (!silent && btn) { btn.disabled = false; btn.textContent = '🚪 Alarmları Çek'; } }
    }

    // ===== TÜM ALARMLAR FUNCTIONS (kullanıcının tarayıcı sekmesinden canlı) =====

    function tumalarmSetConnected(connected) {
      const badge = document.getElementById('tumalarm-conn-badge');
      const tabBadge = document.getElementById('badge-tumalarm');
      if (!badge) return;
      if (connected) {
        badge.style.cssText = 'font-size:0.72rem; padding:0.15rem 0.5rem; border-radius:10px; background:rgba(220,38,38,0.15); border:1px solid rgba(220,38,38,0.3); color:#fca5a5; white-space:nowrap;';
        badge.textContent = '● Bağlı';
        if (tabBadge) tabBadge.style.color = '#fca5a5';
      } else {
        badge.style.cssText = 'font-size:0.72rem; padding:0.15rem 0.5rem; border-radius:10px; background:rgba(239,68,68,0.15); border:1px solid rgba(239,68,68,0.3); color:#f87171; white-space:nowrap;';
        badge.textContent = '● Bağlı Değil';
        if (tabBadge) tabBadge.style.color = '#f87171';
      }
    }

    function tumalarmSetAutoRefresh() { syncLiveRefresh('tumalarm-refresh-select'); }

    async function tumalarmLaunchChrome() {
      const btn = document.getElementById('tumalarm-launch-btn');
      const url = document.getElementById('tumalarm-url-input').value.trim();
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Açılıyor...'; }
      try {
        if (url) {
          try { await window.pywebview.api.set_all_alarms_url(url); } catch(e) {}
          try { localStorage.setItem('userAllAlarmsUrl', url); } catch(e) {}
        }
        const res = await window.pywebview.api.launch_chrome_debug(url || null);
        if (res.success) {
          const statusEl = document.getElementById('tumalarm-status-text');
          if (statusEl) statusEl.textContent = '✅ Chrome açıldı — tüm alarmların göründüğü sekmede giriş yapın; liste canlı çekilir.';
          startLiveTimers();
        } else {
          alert('Chrome açma hatası: ' + res.error);
        }
      } catch(e) { alert('Hata: ' + e.message); }
      finally { if (btn) { btn.disabled = false; btn.textContent = "🚀 Chrome'u Aç & Bağlan"; } }
    }

    async function tumalarmFetch(silent = false) {
      if (_tumalarmInFlight) return;
      _tumalarmInFlight = true;
      const btn = document.getElementById('tumalarm-fetch-btn');
      const statusEl = document.getElementById('tumalarm-status-text');
      const urlInput = document.getElementById('tumalarm-url-input');
      const url = urlInput ? urlInput.value.trim() : '';
      if (!silent && btn) { btn.disabled = true; btn.textContent = '⏳ Çekiliyor...'; }
      try {
        if (url) {
          try { await window.pywebview.api.set_all_alarms_url(url); } catch(e) {}
          try { localStorage.setItem('userAllAlarmsUrl', url); } catch(e) {}
        }
        const res = await window.pywebview.api.extract_chrome_all_alarms_data(url || null);
        if (!res.success) {
          const waiting = isChromeUnavailable(res);
          if (statusEl) {
            const msg = waiting
              ? ((res.keep && _tumalarmStationItems.length) ? '⚠️ ' + _tumalarmStationItems.length + ' alarm — ' + res.error : '⏳ Chrome bekleniyor…')
              : '❌ ' + res.error;
            if (statusEl.textContent !== msg) statusEl.textContent = msg;
          }
          tumalarmSetConnected(false);
          if (waiting) enterLiveWaiting('tumalarm');
          return;
        }
        tumalarmSetConnected(true);
        exitLiveWaiting('tumalarm');
        const d = res.debug || {};
        const stampNow = new Date().toLocaleTimeString('tr-TR', {hour:'2-digit',minute:'2-digit',second:'2-digit'});
        const lastEl = document.getElementById('tumalarm-last-refresh');
        if (lastEl) lastEl.textContent = 'Son: ' + stampNow;
        // Tarama teşhisi: kapsayıcı/adım/görünen satır + bulunan başlıklar
        if (res.debug) {
          const det = document.getElementById('tumalarm-debug-details');
          const detOut = document.getElementById('tumalarm-debug-out');
          if (det && detOut) { detOut.textContent = JSON.stringify(res.debug, null, 2); det.style.display = ''; }
          window._tumalarmDebug = res.debug;
        }
        const pageTotal = res.total || d.total || 0;
        const totalTxt = pageTotal ? ` · sayfa toplamı ${pageTotal}` : '';
        const dbgTxt = d.api ? ' · REST API' : (d.containers !== undefined ? ` · ${d.steps || 0} adım` : '');
        // Değişiklik yok → tablo yeniden çizilmez, sayfa kaydırılmaz, büyük veri aktarılmaz
        if (res.unchanged) {
          // Uygulama yeni açıldıysa sayfa önbelleğinden gelen kayıtlar İLK yüklemedir:
          // "değişiklik yok" diye boş bırakma, listeyi doldur.
          if (res.items && res.items.length) {
            _tumalarmStationItems = res.items;
            _tumalarmStationNames = res.names || res.items.map(it => it.name);
            const badge0 = document.getElementById('badge-tumalarm');
            if (badge0) badge0.textContent = _tumalarmStationItems.length > 0 ? _tumalarmStationItems.length : '●';
            if (typeof haritaAlarmDataChanged === 'function') haritaAlarmDataChanged('tumalarm');
            if (selectedCategory === 'tumalarm') {
              document.getElementById('results-section').style.display = '';
              renderTable();
            } else { _liveRenderChanged('tumalarm', _tumalarmStationItems); }
            if (statusEl) statusEl.textContent = `✅ ${_tumalarmStationItems.length} alarm · sayfa önbelleğinden${totalTxt}${dbgTxt}`;
          } else if (statusEl) {
            const msg = `✅ ${_tumalarmStationItems.length || res.count || 0} alarm · değişiklik yok${totalTxt}${dbgTxt}`;
            if (statusEl.textContent !== msg) statusEl.textContent = msg;
          }
          return;
        }
        // Kısmi/şüpheli boş okuma (sayfa görünür değil) → ÖNCEKİ listeyi KORU
        if (res.partial && _tumalarmStationItems.length) {
          if (statusEl) statusEl.textContent = '⚠️ ' + _tumalarmStationItems.length + ' alarm — liste korunuyor' +
            (res.partial_reason ? ' (' + res.partial_reason + ')' : '');
          return;
        }
        _tumalarmStationItems = res.items || [];
        _tumalarmStationNames = res.names || [];
        owsUpdateBadge();
        if (_liveRenderChanged('owsgen', _owsGenItems()) && selectedCategory === 'ows') renderTable();
        if (typeof haritaAlarmDataChanged === 'function') haritaAlarmDataChanged('tumalarm');
        let missTxt = '';
        if (pageTotal && _tumalarmStationItems.length < pageTotal) {
          missTxt = ` · ${pageTotal - _tumalarmStationItems.length} eksik`;
        }
        if (statusEl) statusEl.textContent = `✅ ${_tumalarmStationItems.length} alarm (${res.source || 'Chrome'})${totalTxt}${dbgTxt}${missTxt}`;
        const badge = document.getElementById('badge-tumalarm');
        if (badge) badge.textContent = _tumalarmStationItems.length > 0 ? _tumalarmStationItems.length : '●';
        if (selectedCategory === 'tumalarm') {
          document.getElementById('results-section').style.display = '';
          if (_liveRenderChanged('tumalarm', _tumalarmStationItems)) renderTable();
        } else { _liveRenderChanged('tumalarm', _tumalarmStationItems); }
      } catch(e) { if (statusEl) statusEl.textContent = '❌ ' + e.message; }
      finally { _tumalarmInFlight = false; if (!silent && btn) { btn.disabled = false; btn.textContent = '📡 Alarmları Çek'; } }
    }

    async function tumalarmInit() {
      const urlInput = document.getElementById('tumalarm-url-input');
      if (urlInput) {
        try {
          const saved = localStorage.getItem('userAllAlarmsUrl');
          if (saved) urlInput.value = saved;
        } catch(e) {}
      }
      try {
        const url = await window.pywebview.api.get_all_alarms_url();
        if (url && urlInput && !urlInput.value) urlInput.value = url;
      } catch(e) {}
    }

    // ===== LOCATION SHARING FUNCTIONS =====

    let _currentDrawerLocation = null;

    function extractCoordinates(station) {
      if (!station) return null;
      const extra = station.extra || {};
      
      let lat = null;
      let lon = null;

      // 1. Check separate lat/lon columns
      for (const [key, val] of Object.entries(extra)) {
        const k = normalizeTr(key);
        const v = String(val || '').trim();
        if (!v) continue;
        if (k.includes('ENLEM') || k === 'LAT' || k === 'LATITUDE') {
          lat = v.replace(',', '.');
        }
        if (k.includes('BOYLAM') || k === 'LON' || k === 'LNG' || k === 'LONGITUDE') {
          lon = v.replace(',', '.');
        }
      }

      if (lat && lon) {
        const nLat = parseFloat(lat);
        const nLon = parseFloat(lon);
        if (!isNaN(nLat) && !isNaN(nLon) && nLat > 25 && nLat < 45 && nLon > 25 && nLon < 45) {
          return { lat: nLat.toFixed(6), lon: nLon.toFixed(6) };
        }
        return { lat, lon };
      }

      // 2. Check combined coordinate columns (e.g. "37.81155, 32.8779806" or "37.81155 32.8779806")
      for (const [key, val] of Object.entries(extra)) {
        const v = String(val || '').trim();
        if (!v) continue;
        const match = v.match(/([3-4]\d[.,]\d{3,8})[\s,;/]+([3-4]\d[.,]\d{3,8})/);
        if (match) {
          const cLat = parseFloat(match[1].replace(',', '.'));
          const cLon = parseFloat(match[2].replace(',', '.'));
          if (!isNaN(cLat) && !isNaN(cLon)) {
            return { lat: cLat.toFixed(6), lon: cLon.toFixed(6) };
          }
        }
      }

      return null;
    }

    function extractDcnmsLinks(station) {
      const links = [];
      const extra = station.extra || {};

      function parseTokensFromVal(valStr) {
        if (!valStr) return [];
        // If val contains full URLs
        if (valStr.includes('http://') || valStr.includes('https://')) {
          const urlMatches = valStr.match(/https?:\/\/[^\s,;]+/g);
          if (urlMatches && urlMatches.length > 0) return urlMatches;
        }
        // Split by newline, comma, semicolon, pipe, slash between numbers, or ' - '
        const splitted = valStr.split(/[\r\n,;|\/]+|\s+-\s+|\s{2,}/).map(s => s.trim()).filter(Boolean);
        if (splitted.length > 1) return splitted;

        // Also check if multiple numbers separated by spaces (e.g. "9354 9355")
        const spaceNums = valStr.trim().split(/\s+/).filter(s => /^\d+$/.test(s));
        if (spaceNums.length > 1) return spaceNums;

        return [valStr.trim()];
      }

      function toDcnmsUrl(raw) {
        let v = String(raw || '').trim();
        if (!v) return null;
        if (v.startsWith('http://') || v.startsWith('https://')) {
          return v;
        } else if (v.includes('/dcnms/')) {
          return 'http://' + v;
        } else if (/^\d+$/.test(v)) {
          return `http://198.51.100.7/dcnms/realtime.php?site=${v}`;
        } else if (v.startsWith('172.') || v.startsWith('10.')) {
          return 'http://' + v;
        } else if (v.includes('site=')) {
          return `http://198.51.100.7/dcnms/realtime.php?${v}`;
        }
        return null;
      }

      // Find all extra columns containing 'DCNMS'
      const dcnmsCols = Object.keys(extra).filter(k => normalizeTr(k).includes('DCNMS'));
      dcnmsCols.sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }));

      for (const colName of dcnmsCols) {
        const rawVal = String(extra[colName] || '').trim();
        if (!rawVal) continue;
        const tokens = parseTokensFromVal(rawVal);
        for (const tok of tokens) {
          const url = toDcnmsUrl(tok);
          if (url && !links.some(l => l.url === url)) {
            const matchSite = url.match(/site=(\d+)/i);
            const siteNum = matchSite ? matchSite[1] : '';
            links.push({
              url: url,
              siteNum: siteNum,
              colName: colName
            });
          }
        }
      }

      return links;
    }

    function updateDrawerLocationCard(station) {
      const coord = extractCoordinates(station);
      const coordDisplay = document.getElementById('drawer-coord-display');
      const toast = document.getElementById('drawer-copy-toast');
      if (toast) toast.style.display = 'none';

      if (coord) {
        _currentDrawerLocation = coord;
        coordDisplay.textContent = `📍 ${coord.lat}, ${coord.lon}`;
        document.getElementById('drawer-copy-map-btn').disabled = false;
        document.getElementById('drawer-open-map-btn').disabled = false;
      } else {
        _currentDrawerLocation = null;
        const ilce = station.ilce || '';
        const mahalle = station.mahalle || '';
        if (ilce || mahalle) {
          coordDisplay.textContent = `⚠️ Koordinat yok (${ilce} / ${mahalle})`;
        } else {
          coordDisplay.textContent = '⚠️ Koordinat bilgisi yok';
        }
      }

      // Multi-DCNMS Link detection & update
      const dcnmsLinks = extractDcnmsLinks(station);
      const dcnmsRow = document.getElementById('drawer-dcnms-row');
      if (dcnmsRow) {
        if (dcnmsLinks.length === 0) {
          dcnmsRow.style.display = 'none';
          dcnmsRow.innerHTML = '';
        } else if (dcnmsLinks.length === 1) {
          dcnmsRow.style.display = 'flex';
          const link = dcnmsLinks[0];
          const badge = link.siteNum ? `<span style="font-size:0.75rem; opacity:0.9; background:rgba(16,185,129,0.22); padding:1px 6px; border-radius:4px;">${link.siteNum}</span>` : '';
          dcnmsRow.innerHTML = `
            <button class="btn-location"
              style="width:100%; background:linear-gradient(135deg,rgba(16,185,129,0.18),rgba(16,185,129,0.08));
              border:1px solid rgba(16,185,129,0.35); color:#34d399; border-radius:8px;
              padding:0.48rem 1rem; font-size:0.82rem; font-weight:600; cursor:pointer;
              display:flex; align-items:center; justify-content:center; gap:0.5rem; transition:all 0.15s ease;"
              onclick="openDcnmsLinkUrl('${link.url.replace(/'/g, "\\'")}')" title="${link.url}">
              🔗 DCNMS'de Aç ${badge}
            </button>`;
        } else if (dcnmsLinks.length === 2) {
          dcnmsRow.style.display = 'flex';
          const l1 = dcnmsLinks[0];
          const l2 = dcnmsLinks[1];
          const b1 = l1.siteNum ? `<span style="font-size:0.72rem; opacity:0.9; background:rgba(16,185,129,0.25); padding:1px 5px; border-radius:4px;">${l1.siteNum}</span>` : '';
          const b2 = l2.siteNum ? `<span style="font-size:0.72rem; opacity:0.9; background:rgba(16,185,129,0.25); padding:1px 5px; border-radius:4px;">${l2.siteNum}</span>` : '';
          const allUrlsJson = JSON.stringify(dcnmsLinks.map(l => l.url)).replace(/"/g, '&quot;');
          dcnmsRow.innerHTML = `
            <div style="display:grid; grid-template-columns: 1fr 1fr; gap:0.45rem; width:100%;">
              <button class="btn-location"
                style="background:linear-gradient(135deg,rgba(16,185,129,0.18),rgba(16,185,129,0.08));
                border:1px solid rgba(16,185,129,0.35); color:#34d399; border-radius:8px;
                padding:0.45rem 0.5rem; font-size:0.8rem; font-weight:600; cursor:pointer;
                display:flex; align-items:center; justify-content:center; gap:0.35rem; transition:all 0.15s ease;"
                onclick="openDcnmsLinkUrl('${l1.url.replace(/'/g, "\\'")}')" title="${l1.url}">
                🔗 DCNMS 1 ${b1}
              </button>
              <button class="btn-location"
                style="background:linear-gradient(135deg,rgba(16,185,129,0.18),rgba(16,185,129,0.08));
                border:1px solid rgba(16,185,129,0.35); color:#34d399; border-radius:8px;
                padding:0.45rem 0.5rem; font-size:0.8rem; font-weight:600; cursor:pointer;
                display:flex; align-items:center; justify-content:center; gap:0.35rem; transition:all 0.15s ease;"
                onclick="openDcnmsLinkUrl('${l2.url.replace(/'/g, "\\'")}')" title="${l2.url}">
                🔗 DCNMS 2 ${b2}
              </button>
            </div>
            <button class="btn-location"
              style="width:100%; background:rgba(16,185,129,0.08); border:1px dashed rgba(16,185,129,0.3);
              color:#6ee7b7; border-radius:6px; padding:0.32rem; font-size:0.75rem; font-weight:500; cursor:pointer;
              display:flex; align-items:center; justify-content:center; gap:0.4rem;"
              onclick="openAllDcnmsLinks(${allUrlsJson})">
              ⚡ 2 DCNMS Sayfasını da Aç
            </button>`;
        } else {
          // 3 or more DCNMS links
          dcnmsRow.style.display = 'flex';
          let btnGrid = `<div style="display:grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap:0.4rem; width:100%;">`;
          dcnmsLinks.forEach((l, idx) => {
            const badge = l.siteNum ? `<span style="font-size:0.7rem; opacity:0.9; background:rgba(16,185,129,0.25); padding:1px 4px; border-radius:3px;">${l.siteNum}</span>` : '';
            btnGrid += `
              <button class="btn-location"
                style="background:linear-gradient(135deg,rgba(16,185,129,0.18),rgba(16,185,129,0.08));
                border:1px solid rgba(16,185,129,0.35); color:#34d399; border-radius:8px;
                padding:0.4rem 0.4rem; font-size:0.78rem; font-weight:600; cursor:pointer;
                display:flex; align-items:center; justify-content:center; gap:0.3rem;"
                onclick="openDcnmsLinkUrl('${l.url.replace(/'/g, "\\'")}')" title="${l.url}">
                🔗 DCNMS ${idx + 1} ${badge}
              </button>`;
          });
          btnGrid += `</div>`;
          const allUrlsJson = JSON.stringify(dcnmsLinks.map(l => l.url)).replace(/"/g, '&quot;');
          dcnmsRow.innerHTML = btnGrid + `
            <button class="btn-location"
              style="width:100%; background:rgba(16,185,129,0.08); border:1px dashed rgba(16,185,129,0.3);
              color:#6ee7b7; border-radius:6px; padding:0.32rem; font-size:0.75rem; font-weight:500; cursor:pointer;
              display:flex; align-items:center; justify-content:center; gap:0.4rem;"
              onclick="openAllDcnmsLinks(${allUrlsJson})">
              ⚡ Tüm (${dcnmsLinks.length}) DCNMS Sayfalarını Aç
            </button>`;
        }
      }
    }

    async function copyStationLocationLink() {
      const toast = document.getElementById('drawer-copy-toast');
      let mapUrl = '';

      if (_currentDrawerLocation) {
        mapUrl = `https://maps.google.com/?q=${_currentDrawerLocation.lat},${_currentDrawerLocation.lon}`;
      } else if (_drawerSaha) {
        const st = stationDataMap[_drawerSaha] || {};
        const query = encodeURIComponent(`${st.saha || _drawerSaha} ${st.ilce || ''} ${st.mahalle || ''} ${st.il || ''}`);
        mapUrl = `https://www.google.com/maps/search/?api=1&query=${query}`;
      }

      if (!mapUrl) return;

      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(mapUrl);
        } else {
          const ta = document.createElement('textarea');
          ta.value = mapUrl;
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          document.body.removeChild(ta);
        }
        if (toast) {
          toast.style.display = 'block';
          toast.textContent = `✅ Google Maps konum linki kopyalandı! (${mapUrl})`;
          setTimeout(() => { toast.style.display = 'none'; }, 4000);
        }
      } catch (err) {
        alert('Kopyalama hatası: ' + err.message);
      }
    }

    async function openStationInMaps() {
      let mapUrl = '';
      if (_currentDrawerLocation) {
        mapUrl = `https://maps.google.com/?q=${_currentDrawerLocation.lat},${_currentDrawerLocation.lon}`;
      } else if (_drawerSaha) {
        const st = stationDataMap[_drawerSaha] || {};
        const query = encodeURIComponent(`${st.saha || _drawerSaha} ${st.ilce || ''} ${st.mahalle || ''} ${st.il || ''}`);
        mapUrl = `https://www.google.com/maps/search/?api=1&query=${query}`;
      }

      if (!mapUrl) return;

      try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.open_in_browser) {
          await window.pywebview.api.open_in_browser(mapUrl);
        } else {
          window.open(mapUrl, '_blank');
        }
      } catch (e) {
        window.open(mapUrl, '_blank');
      }
    }

    async function openArventoIntegration() {
      const toast = document.getElementById('drawer-copy-toast');
      const lat = _currentDrawerLocation ? _currentDrawerLocation.lat : null;
      const lon = _currentDrawerLocation ? _currentDrawerLocation.lon : null;
      const sahaCode = _drawerSaha || '';

      const copyVal = (lat && lon) ? `${lat}, ${lon}` : sahaCode;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText && copyVal) {
          await navigator.clipboard.writeText(copyVal);
        }
      } catch(e) {}

      if (window.pywebview && window.pywebview.api && window.pywebview.api.open_in_arvento) {
        try {
          const res = await window.pywebview.api.open_in_arvento(lat, lon, sahaCode);
          if (toast) {
            toast.style.display = 'block';
            toast.style.background = res.tabFound ? 'rgba(16, 185, 129, 0.2)' : 'rgba(59, 130, 246, 0.2)';
            toast.style.borderColor = res.tabFound ? 'rgba(16, 185, 129, 0.4)' : 'rgba(59, 130, 246, 0.4)';
            toast.style.color = res.tabFound ? '#34d399' : '#60a5fa';
            toast.textContent = res.tabFound 
              ? `🚀 Arvento sekmesine geçildi ve arandı: ${res.searchText}` 
              : `📋 Koordinat kopyalandı (${res.searchText}) & Arvento sekmesi açılıyor...`;
            setTimeout(() => {
              toast.style.display = 'none';
              toast.style.background = '';
              toast.style.borderColor = '';
              toast.style.color = '';
            }, 4000);
          }
        } catch(err) {
          alert('Arvento hatası: ' + err.message);
        }
      }
    }

    // ===== KAPI: SAHA ARAŞTIR (ARVENTO + OUTLOOK CLASSIC) =====
    async function researchKapiSite(saha, btn) {
      const name = String(saha || '').trim();
      if (!name) return;
      const oldText = btn ? btn.textContent : '';
      if (btn) { btn.disabled = true; btn.textContent = '⏳'; }
      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.research_site) {
          showToast('Araştırma köprüsü hazır değil — pencereyi yeniden başlatın.', 'error', 6000);
          return;
        }
        let st = stationDataMap[name] || null;
        if (!st) {
          const norm = normalizeTr(name);
          st = (allStations || []).find(s => normalizeTr(s.saha || '') === norm) || null;
        }
        const c = st ? _haritaCoords(st) : null;
        const ex = (st && st.extra) || {};
        // Outlook'ta yalnız saha kodu aranır: önce kayıttaki 2G kodu, yoksa addaki V6117 gibi kod.
        const nameCode = (normalizeTr(name).match(/(?:^|[^A-Z0-9])([A-Z]\d{4})(?=[^A-Z0-9]|$)/) || [])[1] || '';
        const code = String(ex['2G_Site_ID'] || ex['2G SITE ID'] || ex['Site_ID'] || ex['Saha Kodu'] || nameCode || name).trim();
        const copyVal = c ? `${c.lat}, ${c.lon}` : code;
        try {
          if (navigator.clipboard && navigator.clipboard.writeText && copyVal) {
            await navigator.clipboard.writeText(copyVal);
          }
        } catch (e) {}
        const res = await window.pywebview.api.research_site(
          name, c ? c.lat : null, c ? c.lon : null, code
        ) || {};
        const msg = res.message || 'Araştırma tamamlandı.';
        showToast((res.both ? '✅ ' : (res.success ? '⚠️ ' : '❌ ')) + msg,
          res.success ? 'success' : 'error', 8000);
      } catch (err) {
        showToast('Araştırma hatası: ' + (err && err.message ? err.message : err), 'error', 7000);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = oldText || '🔎 Araştır'; }
      }
    }

    // ===== DCNMS LINK ACTIONS =====

    // DCNMS: yeni SEKME değil, AYRI bir PENCERE (470×250).
    // Açma işi Python tarafında yapılır (kullanıcının VARSAYILAN Chrome profilinde `--app`
    // penceresi → sekme/araç çubuğu yok, sonra sayfa alanı tam 470×250'ye ölçülendirilir):
    // tek çağrı, tek pencere, tam istenen ölçü.
    //
    // `window.open` BİLİNÇLİ OLARAK KULLANILMAZ — eski hâlde WebView2 popup davranışı ile
    // aşağıdaki yedek yol üst üste binerek DCNMS sayfasını İKİ kez açıyordu ve pencere
    // ölçüsü (`width=470,height=250`) uygulanamıyordu (sekme olarak açılıyordu).
    async function openDcnmsWindows(urls) {
      if (!Array.isArray(urls) || !urls.length) return;
      try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.open_dcnms_window) {
          await window.pywebview.api.open_dcnms_window(urls);   // çoklu DCNMS: tek çağrı
          return;
        }
      } catch (e) {
        console.warn('DCNMS penceresi açılamadı:', e);
      }
      // Köprü yoksa (ör. tarayıcıda önizleme) tek tek varsayılan tarayıcıya bırak.
      for (const u of urls) {
        try {
          if (window.pywebview && window.pywebview.api && window.pywebview.api.open_in_browser) {
            await window.pywebview.api.open_in_browser(u);
          }
        } catch (e2) {}
      }
    }

    async function openDcnmsLinkUrl(url) {
      if (!url) return;
      return openDcnmsWindows([url]);
    }

    async function openAllDcnmsLinks(urls) {
      return openDcnmsWindows(urls);
    }

    // ===== OMC REPORT JAVASCRIPT LOGIC =====

    let _omcCurrentGuard = localStorage.getItem('omcNobetci') || '';
    let _omcReportInfo = null;

    async function initOmcReport() {
      try {
        const guardInp = document.getElementById('omc-guard-input');
        if (guardInp) guardInp.value = _omcCurrentGuard;

        if (window.pywebview && window.pywebview.api && window.pywebview.api.get_omc_report_info) {
          const info = await window.pywebview.api.get_omc_report_info();
          _omcReportInfo = info;
          renderOmcTopBar(info);
          populateOmcDatalists(info);

          updateOmcBadges(info);

          // If background parsing is still running on 14k+ rows, poll once after 2.5s
          if (info && info.exists && (!info.total_records || info.total_records === 0)) {
            setTimeout(async () => {
              try {
                const refreshed = await window.pywebview.api.get_omc_report_info();
                _omcReportInfo = refreshed;
                renderOmcTopBar(refreshed);
                populateOmcDatalists(refreshed);
                updateOmcBadges(refreshed);
              } catch (e) {}
            }, 2500);
          }
        }
      } catch (err) {
        console.error('initOmcReport error:', err);
      }
    }

    function renderOmcTopBar(info) {
      const disp = document.getElementById('omc-file-display');
      if (!disp) return;
      if (info && info.exists && info.filename) {
        disp.textContent = info.filename;
        disp.title = `Yol: ${info.filepath} (${info.total_records || 0} kayıt)`;
        disp.style.color = '#34d399';
      } else {
        disp.textContent = 'Dosya Seçilmedi';
        disp.title = 'Rapor Excel dosyasını seçmek için tıklayın';
        disp.style.color = '#f87171';
      }

      if (info && info.nobetci && !_omcCurrentGuard) {
        _omcCurrentGuard = info.nobetci;
        const guardInp = document.getElementById('omc-guard-input');
        if (guardInp) guardInp.value = _omcCurrentGuard;
      }

      updateOmcBadges(info);
      if (selectedCategory === 'rapor' || selectedCategory === 'jenerator' || selectedCategory === 'girisler') {
        renderTable();
      }
    }

    // Sekme rozetleri + sayaç etiketleri: jeneratör (çalışıyor) ve girişler (çıkış bekleyen)
    function updateOmcBadges(info) {
      const genCount = info ? (info.running_generators_count ?? (info.running_generators ? info.running_generators.length : 0)) : 0;
      const genBadge = document.getElementById('badge-jenerator');
      if (genBadge) {
        genBadge.textContent = genCount;
        genBadge.classList.toggle('has-items', genCount > 0);
      }
      const genTag = document.getElementById('jenerator-count-tag');
      if (genTag) genTag.textContent = `${genCount} Adet`;

      const actCount = info ? (info.active_entries_count ?? (info.active_entries ? info.active_entries.length : 0)) : 0;
      const actBadge = document.getElementById('badge-girisler');
      if (actBadge) {
        actBadge.textContent = actCount;
        actBadge.classList.toggle('has-items', actCount > 0);
      }
      const actTag = document.getElementById('girisler-count-tag');
      if (actTag) actTag.textContent = `${actCount} Adet`;

      const raporBadge = document.getElementById('badge-rapor');
      const totalRecs = info ? (info.total_records || (info.all_records ? info.all_records.length : 0)) : 0;
      if (raporBadge) raporBadge.textContent = totalRecs;
    }

    function populateOmcDatalists(info) {
      if (!info) return;

      // Personnel datalist
      const pList = document.getElementById('omc-personnel-datalist');
      if (pList && Array.isArray(info.personnel_list)) {
        pList.innerHTML = info.personnel_list.map(p => `<option value="${p.replace(/"/g, '&quot;')}"></option>`).join('');
      }

      // Action datalist
      const aList = document.getElementById('omc-action-datalist');
      if (aList && Array.isArray(info.action_list)) {
        aList.innerHTML = info.action_list.map(a => `<option value="${a.replace(/"/g, '&quot;')}"></option>`).join('');
      }

      // Guard datalist
      const gList = document.getElementById('omc-guard-datalist');
      if (gList && Array.isArray(info.guard_list)) {
        gList.innerHTML = info.guard_list.map(g => `<option value="${g.replace(/"/g, '&quot;')}"></option>`).join('');
      }
    }

    async function browseOmcReport() {
      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.browse_omc_report) {
          alert('API henüz hazır değil.');
          return;
        }
        const res = await window.pywebview.api.browse_omc_report();
        if (res && res.success) {
          _omcReportInfo = res;
          renderOmcTopBar(res);
          populateOmcDatalists(res);
          const warn = document.getElementById('omc-file-warning');
          if (warn) warn.style.display = 'none';

          if (_drawerSaha) {
            const st = stationDataMap[_drawerSaha] || { saha: _drawerSaha };
            updateDrawerOmcSection(st);
          }
          renderTable();
        } else if (res && res.error && res.error !== 'Dosya seçilmedi.') {
          alert('Hata: ' + res.error);
        }
      } catch (err) {
        alert('Dosya seçim hatası: ' + err.message);
      }
    }

    async function onOmcGuardChange(val) {
      val = (val || '').trim();
      if (!val) return;
      _omcCurrentGuard = val;
      localStorage.setItem('omcNobetci', val);
      const guardInp = document.getElementById('omc-guard-input');
      if (guardInp) guardInp.value = val;
      const formNobetci = document.getElementById('omc-form-nobetci');
      if (formNobetci) formNobetci.value = val;

      if (window.pywebview && window.pywebview.api && window.pywebview.api.set_omc_nobetci) {
        try {
          await window.pywebview.api.set_omc_nobetci(val);
        } catch(e) {}
      }
    }

    let _activeDrawerRunningGen = null;
    let _activeModalRunningGen = null;

    async function updateDrawerOmcSection(station) {
      const sahaName = station?.saha || _drawerSaha;
      const countBadge = document.getElementById('drawer-omc-count');
      const listEl = document.getElementById('drawer-omc-history-list');
      const genAlert = document.getElementById('drawer-running-gen-alert');
      const genInfoEl = document.getElementById('drawer-running-gen-info');

      if (!listEl) return;

      if (!sahaName) {
        listEl.innerHTML = '<div class="omc-empty-msg">Saha seçilmedi.</div>';
        if (countBadge) countBadge.textContent = '0 Kayıt';
        if (genAlert) genAlert.style.display = 'none';
        _activeDrawerRunningGen = null;
        return;
      }

      listEl.innerHTML = '<div class="omc-empty-msg">Geçmiş yükleniyor...</div>';

      try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.get_site_omc_history) {
          const res = await window.pywebview.api.get_site_omc_history(sahaName);
          const records = res?.records || [];
          if (countBadge) countBadge.textContent = `${records.length} Kayıt`;

          // Check if this site has an active running generator
          const runningGen = records.find(r => (r.j_start_tarih || r.j_start_saat) && !r.j_stop_tarih && !r.j_stop_saat);
          if (runningGen && genAlert) {
            genAlert.style.display = 'block';
            _activeDrawerRunningGen = runningGen;
            const dur = runningGen.duration ? ` (${runningGen.duration})` : '';
            if (genInfoEl) {
              genInfoEl.innerHTML = `Start: <strong>${runningGen.j_start_tarih || ''} ${runningGen.j_start_saat || ''}</strong>${dur} &bull; 👤 ${runningGen.personel || '-'}`;
            }
          } else if (genAlert) {
            genAlert.style.display = 'none';
            _activeDrawerRunningGen = null;
          }

          if (records.length === 0) {
            listEl.innerHTML = '<div class="omc-empty-msg">Bu saha için henüz rapor kaydı girilmemiş.</div>';
          } else {
            let html = '';
            records.forEach(rec => {
              const dt = rec.alarm_tarih || rec.bildirim_tarih || rec.mudahale_tarih || '';
              const tm = rec.alarm_saat || rec.bildirim_saat || rec.mudahale_saat || '';
              const timeDisplay = dt ? (tm ? `${dt} ${tm}` : dt) : (tm || '-');
              
              let genInfo = '';
              const isGenRunning = (rec.j_start_tarih || rec.j_start_saat) && !rec.j_stop_tarih && !rec.j_stop_saat;
              if (isGenRunning) {
                genInfo = `⚡ <strong style="color:#fbbf24;">JENERATÖR ÇALIŞIYOR:</strong> Start ${rec.j_start_tarih || ''} ${rec.j_start_saat || ''} ${rec.duration ? '(' + rec.duration + ')' : ''} ${rec.j_seri ? '[' + rec.j_seri + ']' : ''}`;
              } else if (rec.j_start_saat || rec.j_stop_saat || rec.j_seri) {
                genInfo = `⚡ Jeneratör: ${rec.j_start_saat ? 'Start ' + rec.j_start_saat : ''} ${rec.j_stop_saat ? 'Stop ' + rec.j_stop_saat : ''} ${rec.j_seri ? '(' + rec.j_seri + ')' : ''}`;
              }

              // Çıkışın gerçek göstergesi SAATTİR (tarih hücresi tüm satırlarda dolu olabiliyor);
              // saat boşsa kayıt "açık"tır ve Girişler sekmesinde de listelenir.
              const hasCikis = Boolean(String(rec.mudahale_saat || '').trim());
              const cikisDisplay = hasCikis
                ? `<span style="color:#38bdf8; font-size:0.72rem; font-weight:600;">🚪 Çıkış: ${rec.mudahale_tarih || ''} ${rec.mudahale_saat || ''}</span>`
                : `<button class="btn btn-sm" onclick="event.stopPropagation(); triggerCloseSiteEntry('${(rec.site_name || sahaName).replace(/'/g, "\\'")}', ${rec.row_index})" style="background:rgba(2,132,199,0.2); border:1px solid rgba(2,132,199,0.4); color:#38bdf8; padding:0.15rem 0.5rem; border-radius:5px; font-size:0.7rem; cursor:pointer; font-weight:600;">🚪 Çıkış Gir</button>`;

              html += `
                <div class="omc-history-card" style="${isGenRunning ? 'border-left: 3px solid #f59e0b; background: rgba(245,158,11,0.06);' : ''}">
                  <div style="display:flex; align-items:center; justify-content:space-between; gap:0.5rem;">
                    <span class="omc-history-time">📅 Giriş: ${timeDisplay}</span>
                    <span class="omc-history-person">👤 ${rec.personel || 'Bilinmiyor'}</span>
                  </div>
                  <div class="omc-history-action">🛠️ ${rec.aciklama || 'Açıklama belirtilmemiş'}</div>
                  <div style="display:flex; align-items:center; justify-content:space-between; gap:0.5rem; margin-top:0.25rem;">
                    <span class="omc-history-guard">👮 Nöbetçi: ${rec.omc_nobetci || '-'}</span>
                    <span style="font-size:0.68rem; color:#64748b;">${rec.alarm_tipi || ''}</span>
                  </div>
                  <div style="display:flex; align-items:center; justify-content:space-between; gap:0.5rem; margin-top:0.3rem; border-top:1px dashed rgba(255,255,255,0.07); padding-top:0.25rem;">
                    ${cikisDisplay}
                  </div>
                  ${genInfo ? `<div class="omc-history-gen" style="${isGenRunning ? 'color:#fbbf24; font-weight:600;' : ''}">${genInfo}</div>` : ''}
                </div>`;
            });
            listEl.innerHTML = html;
          }
        }
      } catch (err) {
        listEl.innerHTML = `<div class="omc-empty-msg" style="color:#f87171;">Geçmiş yüklenemedi: ${err.message}</div>`;
      }
    }

    function onOmcAciklamaChange(val) {
      val = (val || '').trim().toUpperCase();
      const hintEl = document.getElementById('omc-mudahale-hint');
      const mudSaatInp = document.getElementById('omc-form-mudahale-saat');
      const jStartTarInp = document.getElementById('omc-form-j-start-tar');
      const jStartSaatInp = document.getElementById('omc-form-j-start-saat');
      
      // Jeneratör bağlandı işlemi algılama (sadece jeneratör bağlandığında start ve +10 dk çalışmalı)
      // "mobil jeneratör istasyondan alındı" gibi işlemler tetiklenmemelidir
      const isBaglandi = val.includes('BAĞLAN') || val.includes('BAGLAN') || val.includes('BAĞL') || val.includes('BAGL');
      const isAlindi = val.includes('ALINDI') || val.includes('ALIN') || val.includes('TOPLANDI') || val.includes('SÖKÜLDÜ') || val.includes('SOKULDU');
      const isGenBaglandi = !isAlindi && isBaglandi && (
        val.includes('JENERATÖR') || val.includes('JENERATOR') || val.includes('JEN')
      );

      if (isGenBaglandi) {
        // Auto-open generator details section if closed
        const genDetails = document.querySelector('.omc-generator-details');
        if (genDetails) genDetails.open = true;

        const now = new Date();
        const day = String(now.getDate());
        const month = String(now.getMonth() + 1);
        const year = now.getFullYear();
        const todayStr = `${day}.${month}.${year}`;
        const hours = String(now.getHours()).padStart(2, '0');
        const minutes = String(now.getMinutes()).padStart(2, '0');
        const currentTimeStr = `${hours}:${minutes}`;

        // Sadece jeneratör işlemiyse J Start tarih ve saatini doldur
        if (jStartTarInp && !jStartTarInp.value) jStartTarInp.value = todayStr;
        if (jStartSaatInp && !jStartSaatInp.value) jStartSaatInp.value = currentTimeStr;

        // Calculate Bildirim/Alarm time + 10 mins
        const baseTime = document.getElementById('omc-form-bildirim-saat').value.trim() || document.getElementById('omc-form-alarm-saat').value.trim() || currentTimeStr;
        if (baseTime && baseTime.includes(':')) {
          const parts = baseTime.split(':').map(Number);
          if (!isNaN(parts[0]) && !isNaN(parts[1])) {
            let totalMins = parts[0] * 60 + parts[1] + 10;
            totalMins = (totalMins + 1440) % 1440;
            const newH = String(Math.floor(totalMins / 60)).padStart(2, '0');
            const newM = String(totalMins % 60).padStart(2, '0');
            const newTimeStr = `${newH}:${newM}`;
            
            if (mudSaatInp) mudSaatInp.value = newTimeStr;
            if (hintEl) {
              hintEl.style.display = 'block';
              hintEl.textContent = `💡 Jeneratör bağlandığı için giriş/müdahale saati otomatik 10 dk sonrasına (${newTimeStr}) ayarlandı. J Start: ${currentTimeStr}`;
            }
            return;
          }
        }
      } else {
        // Normal işlem (jeneratör değil): J Start ve Müdahale saatini boş bırak
        if (mudSaatInp) mudSaatInp.value = '';
        if (jStartTarInp) jStartTarInp.value = '';
        if (jStartSaatInp) jStartSaatInp.value = '';
        if (hintEl) hintEl.style.display = 'none';
      }
    }

    async function triggerCloseSiteEntry(siteName, rowIndex) {
      siteName = siteName || _drawerSaha;
      if (!siteName && !rowIndex) return;

      const now = new Date();
      const day = String(now.getDate());
      const month = String(now.getMonth() + 1);
      const year = now.getFullYear();
      const todayStr = `${day}.${month}.${year}`;
      const hours = String(now.getHours()).padStart(2, '0');
      const minutes = String(now.getMinutes()).padStart(2, '0');
      const currentTimeStr = `${hours}:${minutes}`;

      showToast(`🚪 "${siteName}" için çıkış işleniyor (${currentTimeStr})...`, 'info', 2000);

      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.close_site_entry) {
          showToast('❌ API henüz hazır değil.', 'error', 4000);
          return;
        }

        const res = await window.pywebview.api.close_site_entry(siteName, rowIndex, todayStr, currentTimeStr);
        if (res && res.success) {
          if (res.info) {
            _omcReportInfo = res.info;
            renderOmcTopBar(res.info);
          }
          if (_drawerSaha) {
            const st = stationDataMap[_drawerSaha] || { saha: _drawerSaha };
            updateDrawerOmcSection(st);
          }
          renderTable();
          showToast(`✅ "${siteName}" sahadan çıkış saati (${currentTimeStr}) kaydedildi!`, 'success', 4000);
        } else {
          showToast('❌ Hata: ' + (res?.error || 'Çıkış saati işlenemedi.'), 'error', 6000);
        }
      } catch (err) {
        showToast('❌ İşlem hatası: ' + err.message, 'error', 6000);
      }
    }

    // Tablodaki "🚪 Çıkış Gir" butonunun çağırdığı ad (eski imza: saha, satır, buton)
    function triggerSiteExit(siteName, rowIndex, btnEl) {
      return triggerCloseSiteEntry(siteName, rowIndex);
    }

    async function triggerCikisGirFromDrawer() {
      if (_drawerSaha) {
        await triggerCloseSiteEntry(_drawerSaha, null);
      } else {
        alert('Lütfen önce listeden bir saha seçin.');
      }
    }

    // ===== MML KOMUT (sahaya komut koşma) =====
    // Chrome'daki MML Command sayfasına app.py (backend) üzerinden bağlanır: saha (NE)
    // aranır, seçilir, komut çalıştırılır. Her çalıştırma onay ister; yüksek risk bilgisi
    // onay penceresinde gösterilir. Sonuçlar tabloya yazılır ve Excel/CSV'ye aktarılır.
    let _mmlSelected = [];      // [{id, name, site}]
    let _mmlCandidates = [];    // son aramanın sonuçları
    let _mmlResults = [];       // son çalıştırmanın sonuçları
    let _mmlPending = null;     // onay bekleyen {command}
    const MML_LAST_CMD_KEY = 'userMmlLastCommand';

    function _esc(s) {
      return String(s == null ? '' : s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    function _mmlApi() {
      return (window.pywebview && window.pywebview.api) ? window.pywebview.api : null;
    }

    function mmlDefaultCommand() {
      try { return localStorage.getItem(MML_LAST_CMD_KEY) || 'DSP UPEU'; } catch (e) { return 'DSP UPEU'; }
    }
    function mmlRememberCommand(cmd) {
      const c = (cmd || '').trim();
      if (!c) return;
      try { localStorage.setItem(MML_LAST_CMD_KEY, c); } catch (e) {}
    }
    function mmlEnsureCommand() {
      const el = document.getElementById('mml-command');
      if (el && !el.value.trim()) el.value = mmlDefaultCommand();
      return el ? el.value.trim() : '';
    }

    function mmlSetConnected(ok, text) {
      const b = document.getElementById('mml-conn-badge');
      if (b) {
        if (ok) {
          b.textContent = '● Bağlı';
          b.style.background = 'rgba(16,185,129,0.18)';
          b.style.borderColor = 'rgba(16,185,129,0.45)';
          b.style.color = '#6ee7b7';
        } else {
          b.textContent = '● Bağlantı yok';
          b.style.background = 'rgba(239,68,68,0.15)';
          b.style.borderColor = 'rgba(239,68,68,0.3)';
          b.style.color = '#f87171';
        }
      }
      const st = document.getElementById('mml-status-text');
      if (st && text != null) st.textContent = text;
    }

    async function mmlCheckConnection() {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const btn = document.getElementById('mml-conn-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Kontrol...'; }
      try {
        const res = await api.mml_status();
        if (res && res.success) {
          mmlSetConnected(true, '✅ MML sayfası hazır' + (res.treeId ? ' · ağaç bağlı' : ' · ağaç hazırlanacak (NE ağacı yüklenince bağlanır)'));
        } else {
          mmlSetConnected(false, '❌ ' + ((res && res.error) || 'MML sayfasına ulaşılamadı.'));
        }
      } catch (e) {
        mmlSetConnected(false, '❌ ' + e.message);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🔌 Bağlan / Kontrol'; }
      }
    }

    // Saha adı formatı Excel ile OSSFace arasında farklıdır: önce yazılan metnin kendisi
    // aranır; sonuç yoksa metindeki GÜÇLÜ SAHA KODLARI üzerinden aranır (V6825, A2978, 02548 …).
    function mmlSearchTerms(kw) {
      const out = [];
      const raw = (kw || '').trim();
      if (!raw) return out;
      out.push(raw);
      const norm = normalizeTr(raw);
      const toks = norm.match(/[A-Z0-9]+/g) || [];
      for (const t of toks) {
        if (t === norm || t.length < 4 || t.length > 10) continue;
        if (/^(?:EN|B|GL|SR|TN)\d{2}$/.test(t)) continue;   // bölüm öneki
        if (/^[A-Z]\d{3,5}$/.test(t)) out.push(t);           // güçlü kod: V6825, A2978, N0796
        else if (/^\d{5}$/.test(t)) out.push(t);             // sayısal kod: 02548
      }
      return [...new Set(out)].slice(0, 6);
    }

    async function mmlSearch(termsOverride = null) {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const inp = document.getElementById('mml-site-search');
      const kw = inp ? inp.value.trim() : '';
      const override = Array.isArray(termsOverride) ? termsOverride.filter(Boolean) : null;
      if (!kw && !(override && override.length)) { showToast('Aramak için saha adı/kodu girin.', 'error'); return; }
      const btn = document.getElementById('mml-search-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Aranıyor...'; }
      try {
        const terms = (override && override.length) ? [...new Set(override)] : mmlSearchTerms(kw);
        const merged = new Map();
        let firstErr = null, hitTerm = '';
        for (let ti = 0; ti < terms.length; ti++) {
          const t = terms[ti];
          const res = await api.mml_search(t);
          if (!res || !res.ok) { if (!firstErr) firstErr = res && res.error; break; }
          const cands = res.candidates || [];
          cands.forEach(c => { if (c && c.id && !merged.has(c.id)) merged.set(c.id, c); });
          if (cands.length) hitTerm = t;
          if (merged.size) break;      // ilk bulan durdur: yanlış sahalar gelmesin
        }
        _mmlCandidates = [...merged.values()];
        const viaCode = !!(hitTerm && normalizeTr(hitTerm) !== normalizeTr(kw));
        if (_mmlCandidates.length) {
          mmlSetConnected(true, `✅ ${_mmlCandidates.length} eşleşme${viaCode ? ' (saha kodu: ' + hitTerm + ')' : ''}`);
          _mmlRenderCandidates(_mmlCandidates, '');
        } else {
          const msg = firstErr || 'MML\'de eşleşen saha (NE) bulunamadı. Saha KODU ile deneyin (ör. V6825, 02548).';
          mmlSetConnected(!firstErr, firstErr ? '❌ ' + firstErr : '⚠️ 0 eşleşme');
          _mmlRenderCandidates([], msg);
        }
      } catch (e) {
        _mmlRenderCandidates([], e.message);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🔍 Saha Ara'; }
      }
    }

    function _mmlRenderCandidates(cands, msg) {
      const box = document.getElementById('mml-candidates');
      if (!box) return;
      box.style.display = '';
      box.style.background = 'rgba(0,0,0,0.25)';
      box.style.borderRadius = '6px';
      box.style.padding = '0.5rem';
      box.style.maxHeight = '220px';
      box.style.overflowY = 'auto';
      box.style.display = 'flex';
      box.style.flexDirection = 'column';
      box.style.gap = '0.3rem';
      if (msg) {
        box.innerHTML = `<div style="font-size:0.78rem; color:#f87171;">${_esc(msg)}</div>`;
        return;
      }
      box.innerHTML = cands.map((c, i) => `
        <div style="display:flex; align-items:center; gap:0.5rem; padding:0.35rem 0.5rem; border-radius:6px; background:rgba(255,255,255,0.04);">
          <span style="font-size:0.72rem; color:#c4b5fd; font-family:ui-monospace,Consolas,monospace;">${_esc(c.id)}</span>
          <span style="flex:1; font-size:0.8rem; color:var(--text-primary);">${_esc(c.name)}</span>
          <button class="btn secondary" style="padding:0.2rem 0.6rem; font-size:0.72rem;" onclick="mmlAddCandidate(${i})">➕ Ekle</button>
        </div>`).join('');
    }

    function mmlAddCandidate(i) {
      const c = _mmlCandidates[i];
      if (!c) return;
      if (_mmlSelected.some(x => x.id === c.id)) { showToast('Bu saha zaten seçili.', 'error'); return; }
      _mmlSelected.push({ id: c.id, name: c.name, site: c.name });
      mmlRenderSelected();
      mmlEnsureCommand();
      showToast('Eklendi: ' + c.name + ' · komut hazır: ' + (document.getElementById('mml-command') || {}).value);
    }

    function mmlAddAllCandidates() {
      if (!_mmlCandidates.length) { showToast('Önce saha arayın.', 'error'); return; }
      let added = 0;
      _mmlCandidates.forEach(c => {
        if (!_mmlSelected.some(x => x.id === c.id)) { _mmlSelected.push({ id: c.id, name: c.name, site: c.name }); added++; }
      });
      mmlRenderSelected();
      showToast(added + ' saha eklendi.');
    }

    function mmlRemoveSelected(i) {
      _mmlSelected.splice(i, 1);
      mmlRenderSelected();
    }

    function mmlClearSelected() {
      _mmlSelected = [];
      mmlRenderSelected();
    }

    function mmlRenderSelected() {
      const wrap = document.getElementById('mml-selected-wrap');
      const box = document.getElementById('mml-selected');
      const cnt = document.getElementById('mml-selected-count');
      if (!wrap || !box) return;
      if (!_mmlSelected.length) { wrap.style.display = 'none'; box.innerHTML = ''; return; }
      wrap.style.display = '';
      if (cnt) cnt.textContent = _mmlSelected.length;
      box.innerHTML = _mmlSelected.map((s, i) => `
        <span style="display:inline-flex; align-items:center; gap:0.35rem; background:rgba(139,92,246,0.2);
          border:1px solid rgba(139,92,246,0.45); color:#e9d5ff; border-radius:14px; padding:0.2rem 0.4rem 0.2rem 0.65rem; font-size:0.75rem;">
          ${_esc(s.name)} <span style="color:#a78bfa; font-size:0.68rem;">${_esc(s.id)}</span>
          <button style="background:none; border:none; color:#f0abfc; cursor:pointer; font-size:0.85rem; line-height:1; padding:0 0.1rem;" onclick="mmlRemoveSelected(${i})" title="Kaldır">×</button>
        </span>`).join('')
        + `<button class="btn secondary" style="padding:0.2rem 0.6rem; font-size:0.72rem;" onclick="mmlClearSelected()">🧹 Tümünü Kaldır</button>`;
    }

    async function mmlLoadCommands() {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      if (!_mmlSelected.length) { showToast('Önce bir saha seçin.', 'error'); return; }
      const btn = document.getElementById('mml-cmd-catalog-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳...'; }
      try {
        const res = await api.mml_commands(_mmlSelected[0].id);
        const dl = document.getElementById('mml-cmd-list');
        const seen = {};
        (res.commands || []).forEach(c => {
          const n = (c.name || '').replace(/:.*$/, '').trim();
          if (n && !seen[n]) seen[n] = c.dsp || '';
        });
        if (dl) dl.innerHTML = Object.keys(seen).map(n => `<option value="${_esc(n)}">${_esc(seen[n])}</option>`).join('');
        showToast(Object.keys(seen).length + ' komut yüklendi (otomatik tamamlama).');
      } catch (e) {
        showToast('Komut listesi alınamadı: ' + e.message, 'error');
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '📚 Komut Listesi'; }
      }
    }

    function _mmlNormalizeCmd(cmd) {
      let c = (cmd || '').trim();
      if (!c) return '';
      if (c.indexOf(':') === -1) return c + ':;';
      if (!c.endsWith(';')) c = c.replace(/\s+$/, '') + ';';
      return c;
    }

    function _mmlItemsPayload() {
      return _mmlSelected.map(s => ({ site: s.site, ne: s.id, name: s.name }));
    }

    async function mmlRunClick() {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const cmd = mmlEnsureCommand();
      if (!cmd) { showToast('Komut girin (ör. DSP UPEU).', 'error'); return; }
      if (!_mmlSelected.length) { showToast('Önce saha seçin (saha arayıp ekleyin).', 'error'); return; }
      const btn = document.getElementById('mml-run-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Kontrol...'; }
      let pf = null;
      try { pf = await api.mml_preflight(_mmlItemsPayload(), cmd); } catch (e) {}
      finally { if (btn) { btn.disabled = false; btn.textContent = '▶️ Çalıştır'; } }
      _mmlPending = { command: cmd };
      mmlShowConfirm(cmd, pf);
    }

    // ⚡ Tek tık: saha yoksa ilk adayı ekler, komut boşsa son komutu/DSP UPEU'yu doldurur.
    // Düşük riskli komutu onay penceresi olmadan çalıştırır; yüksek risk/doğrulanamayan
    // durumda mevcut güvenlik onayı açılır.
    async function mmlRunQuick() {
      const api = _mmlApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      if (!_mmlSelected.length) {
        if (_mmlCandidates.length) mmlAddCandidate(0);
        if (!_mmlSelected.length) { showToast('Önce saha arayın; sonra ⚡ Tek Tık kullanın.', 'error'); return; }
      }
      const cmd = mmlEnsureCommand();
      if (!cmd) { showToast('Komut girin (ör. DSP UPEU).', 'error'); return; }
      const btn = document.getElementById('mml-run-quick-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳...'; }
      let pf = null;
      try { pf = await api.mml_preflight(_mmlItemsPayload(), cmd); } catch (e) {}
      finally { if (btn) { btn.disabled = false; btn.textContent = '⚡ Tek Tık'; } }
      const high = !!(pf && pf.highRisk &&
        (pf.highRisk.needSecondaryAuth || (pf.highRisk.highRiskNeCount || 0) > 0));
      _mmlPending = { command: cmd };
      if (!pf || pf.success === false || pf.error || high) { mmlShowConfirm(cmd, pf); return; }
      mmlRememberCommand(cmd);
      await mmlConfirmRun();
    }

    function mmlShowConfirm(cmd, pf) {
      const body = document.getElementById('mml-confirm-body');
      const risk = document.getElementById('mml-confirm-risk');
      if (!body) return;
      const sites = _mmlSelected.map(s => `<li style="font-size:0.78rem;">${_esc(s.site)} <span style="color:#94a3b8;">(${_esc(s.id)})</span></li>`).join('');
      body.innerHTML = `
        <div style="margin-bottom:0.5rem;">Şu komut <strong style="color:#c4b5fd;">${_mmlSelected.length}</strong> sahada çalıştırılacak:</div>
        <div style="font-family:ui-monospace,Consolas,monospace; background:rgba(0,0,0,0.35); border-radius:6px; padding:0.5rem 0.7rem; margin-bottom:0.6rem; color:#a5f3fc;">${_esc(_mmlNormalizeCmd(cmd))}</div>
        <ul style="margin:0; padding-left:1.1rem; max-height:180px; overflow-y:auto;">${sites}</ul>`;
      let warn = '';
      if (pf && pf.highRisk && pf.highRisk.needSecondaryAuth) warn += '⚠️ Bu komut <strong>yüksek riskli</strong> ve ek yetkilendirme (ikincil doğrulama) gerektiriyor. ';
      if (pf && pf.highRisk && pf.highRisk.highRiskNeCount) warn += `⚠️ ${pf.highRisk.highRiskNeCount} saha yüksek riskli olarak işaretli. `;
      if (pf && pf.highRisk && pf.highRisk.promptMessage) warn += _esc(pf.highRisk.promptMessage) + ' ';
      if (pf && pf.right && (pf.right.rights || []).some(r => !r.right)) warn += '⚠️ Bazı sahalarda bu komut için <strong>yetkiniz olmayabilir</strong>. ';
      if (pf && pf.verifiers) {
        const bad = pf.verifiers.filter(v => v.errorMessage);
        if (bad.length) warn += '⚠️ Parametre doğrulama uyarısı: ' + _esc(bad[0].errorMessage) + ' ';
      }
      if (risk) { if (warn) { risk.style.display = ''; risk.innerHTML = warn; } else { risk.style.display = 'none'; risk.innerHTML = ''; } }
      document.getElementById('mml-confirm-modal').style.display = 'flex';
    }

    function mmlCloseConfirm() {
      const m = document.getElementById('mml-confirm-modal');
      if (m) m.style.display = 'none';
    }

    async function mmlConfirmRun() {
      const api = _mmlApi();
      const cmd = _mmlPending ? _mmlPending.command : '';
      mmlCloseConfirm();
      if (!api || !cmd) return;
      mmlRememberCommand(cmd);
      const btn = document.getElementById('mml-run-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Çalışıyor...'; }
      mmlSetConnected(true, '⏳ ' + _mmlSelected.length + ' sahada çalışıyor...');
      try {
        const res = await api.mml_run(_mmlItemsPayload(), cmd);
        if (!res || !res.success) {
          mmlSetConnected(false, '❌ ' + ((res && res.error) || 'Çalıştırılamadı.'));
          showToast('MML çalıştırılamadı: ' + ((res && res.error) || ''), 'error');
          return;
        }
        _mmlResults = res.results || [];
        mmlRenderResults(res);
        const okCount = _mmlResults.filter(r => r.itemStatus === 4).length;
        mmlSetConnected(true, `✅ ${_mmlResults.length} sonuç · ${okCount} başarılı`);
      } catch (e) {
        showToast('Hata: ' + e.message, 'error');
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '▶️ Çalıştır'; }
      }
    }

    function mmlRenderResults(res) {
      const wrap = document.getElementById('mml-results-wrap');
      const out = document.getElementById('mml-results');
      const summary = document.getElementById('mml-results-summary');
      const rows = res.results || [];
      const okCount = rows.filter(r => r.itemStatus === 4).length;
      if (summary) summary.textContent = `${rows.length} saha · ${okCount} başarılı · komut: ${res.command || ''}`;
      if (wrap) wrap.style.display = '';
      if (!rows.length) {
        out.innerHTML = '<div style="font-size:0.8rem; color:#f87171;">Sonuç boş. Yanıt: ' + _esc(JSON.stringify(res.detail || res).slice(0, 400)) + '</div>';
        return;
      }
      out.innerHTML = `<table style="width:100%; border-collapse:collapse; font-size:0.78rem;">
        <thead><tr style="background:rgba(139,92,246,0.15); color:#c4b5fd; text-align:left;">
          <th style="padding:0.4rem 0.5rem;">Saha</th><th style="padding:0.4rem 0.5rem;">NE</th>
          <th style="padding:0.4rem 0.5rem;">Durum</th><th style="padding:0.4rem 0.5rem;">Sonuç</th>
          <th style="padding:0.4rem 0.5rem;">Çıktı</th></tr></thead>
        <tbody>${rows.map((r, i) => {
          const ok = r.itemStatus === 4;
          const rep = (r.report || '').trim();
          return `<tr style="border-bottom:1px solid rgba(255,255,255,0.06); vertical-align:top;">
            <td style="padding:0.4rem 0.5rem;">${_esc(r.site || '')}</td>
            <td style="padding:0.4rem 0.5rem; color:#94a3b8; font-family:ui-monospace,Consolas,monospace;">${_esc(r.ne || '')}</td>
            <td style="padding:0.4rem 0.5rem;"><span style="color:${ok ? '#6ee7b7' : '#f87171'};">${ok ? '✔' : '✖'} ${_esc(String(r.itemStatus))}</span></td>
            <td style="padding:0.4rem 0.5rem;">${_esc(r.result || '')}</td>
            <td style="padding:0.4rem 0.5rem;"><button class="btn secondary" style="padding:0.15rem 0.5rem; font-size:0.7rem;" onclick="mmlToggleReport(${i})">📄 Görüntüle</button></td></tr>
            <tr id="mml-rep-${i}" style="display:none;"><td colspan="5" style="padding:0.5rem; background:rgba(0,0,0,0.35);">
              <pre style="margin:0; white-space:pre-wrap; font-size:0.72rem; color:#cbd5e1; max-height:340px; overflow:auto;">${_esc(rep || '(çıktı yok)')}</pre></td></tr>`;
        }).join('')}</tbody></table>`;
    }

    function mmlToggleReport(i) {
      const row = document.getElementById('mml-rep-' + i);
      if (!row) return;
      row.style.display = (row.style.display === 'none' || !row.style.display) ? 'table-row' : 'none';
    }

    function mmlClearResults() {
      _mmlResults = [];
      const wrap = document.getElementById('mml-results-wrap');
      if (wrap) wrap.style.display = 'none';
    }

    function mmlExport(fmt) {
      if (!_mmlResults.length) { showToast('Aktarılacak sonuç yok.', 'error'); return; }
      const cols = ['Saha', 'NE', 'NE Adı', 'Komut', 'Durum Kodu', 'Sonuç', 'Çıktı'];
      const data = _mmlResults.map(r => [r.site || '', r.ne || '', r.neName || '', r.command || '', r.itemStatus, r.result || '', (r.report || '').trim()]);
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
      if (fmt === 'csv') {
        const csv = [cols].concat(data).map(row => row.map(v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"').join(';')).join('\r\n');
        _mmlDownload('MML_Sonuc_' + stamp + '.csv', '\ufeff' + csv, 'text/csv;charset=utf-8');
      } else {
        const esc = v => String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const html = '<html><head><meta charset="utf-8"></head><body><table border="1">'
          + '<tr>' + cols.map(c => '<th>' + esc(c) + '</th>').join('') + '</tr>'
          + data.map(row => '<tr>' + row.map(v => '<td>' + esc(v).replace(/\n/g, '<br>') + '</td>').join('') + '</tr>').join('')
          + '</table></body></html>';
        _mmlDownload('MML_Sonuc_' + stamp + '.xls', '\ufeff' + html, 'application/vnd.ms-excel');
      }
    }

    function _mmlDownload(filename, text, mime) {
      try {
        const blob = new Blob([text], { type: mime });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = filename;
        document.body.appendChild(a); a.click();
        setTimeout(() => { URL.revokeObjectURL(url); try { a.remove(); } catch (e) {} }, 1500);
        showToast('Aktarıldı: ' + filename);
      } catch (e) { showToast('Dışa aktarma hatası: ' + e.message, 'error'); }
    }

    // Excel saha adi ile OSSFace NE adi farklidir: MML'de ararken once sahanin
    // GÜÇLÜ KODU (ör. V6825, A2978, 02548) kullanilir. Boylece Ctrl+sol tik ile
    // tam ad yazilip arama bosa gitmez; kod bulunamazsa tam ad ile aranir.
    function _mmlStrongCodeFromText(text) {
      const norm = normalizeTr(text || '');
      const toks = norm.match(/[A-Z0-9]+/g) || [];
      for (const t of toks) {
        if (/^(?:EN|B|GL|SR|TN)\d{2}$/.test(t)) continue;
        if (/^[A-Z]\d{3,5}$/.test(t) || /^\d{5}$/.test(t)) return t;
      }
      return '';
    }

    function stationCodeFor(sahaName) {
      const st = stationDataMap[sahaName];
      if (st && st.extra) {
        for (const k of Object.keys(st.extra)) {
          if (/kod/i.test(k)) {
            const c = _mmlStrongCodeFromText(String(st.extra[k] || ''));
            if (c) return c;
          }
        }
      }
      return _mmlStrongCodeFromText(sahaName || '');
    }

    // MML arama terimleri: ÖNCE saha KODU, sonra addaki güçlü kodlar, en sonda tam ad.
    function _mmlTermsFor(sahaName) {
      const name = String(sahaName || '').trim();
      const out = [];
      const add = (t) => { t = String(t || '').trim(); if (t && out.indexOf(t) === -1) out.push(t); };
      add(stationCodeFor(name));
      mmlSearchTerms(name).forEach(t => { if (t !== name) add(t); });
      add(name);
      return out;
    }

    function mmlOpenFor(sahaName, autoSelect = true) {
      const drawerEl = document.getElementById('station-drawer');
      if (drawerEl && drawerEl.classList.contains('open')) {
        closeDrawer();
        if (drawerEl.classList.contains('open')) return;   // kullanıcı kaydetmeden vazgeçti
      }
      selectCategory('mml');
      const inp = document.getElementById('mml-site-search');
      // Once saha KODU yazilir (OSSFace NE aramasi kod ile bulur); kod yoksa tam ad.
      if (inp) inp.value = stationCodeFor(sahaName) || sahaName || '';
      if (!sahaName) return;
      // Saha otomatik aranır ve EN UYGUN aday doğrudan “Seçili sahalar”a alınır;
      // böylece Ctrl+tık ile tek hamlede komut gönderilebilir hâle gelir.
      mmlSearch(_mmlTermsFor(sahaName)).then(() => {
        if (!_mmlCandidates.length) {
          showToast('MML\'de bu saha bulunamadı — saha KODU ile arayın (ör. V6825).', 'error');
          return;
        }
        const want = normalizeTr(sahaName || '');
        const pick = _mmlCandidates.find(c => normalizeTr(c.name || '') === want) || _mmlCandidates[0];
        if (_mmlSelected.some(s => s.id === pick.id)) { showToast('Zaten seçili: ' + pick.name); return; }
        _mmlSelected.push({ id: pick.id, name: pick.name, site: pick.name });
        mmlRenderSelected();
        mmlEnsureCommand();
        showToast('Seçildi: ' + pick.name + ' · ⚡ Tek Tık hazır');
      }).catch(() => {});
    }

    // Tabloda SAHA ADI tıklaması: normal tık → detay çekmecesi, Alt + tık → 🔍 Saha'da otomatik
    // aç + seç, Ctrl + tık → MML'de otomatik seçim
    function siteClickRoute(ev, sahaName) {
      if (ev && ev.altKey) {
        ev.preventDefault();
        if (ev.stopPropagation) ev.stopPropagation();
        sahaOpenFor(sahaName, true);   // Alt+sol tık: Saha sekmesinde ara + NE'yi kendiliğinden seç
        return false;
      }
      if (ev && (ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault();
        if (ev.stopPropagation) ev.stopPropagation();
        mmlOpenFor(sahaName);
        return false;
      }
      openStationDrawer(sahaName);
    }

    // Sahaya sağ tık YÖNLENDİRMESİ (menü yok — doğrudan eylem):
    //   düz sağ tık      → 📝 rapora giriş
    //   Ctrl + sağ tık   → 🛠️ MML komutu
    //   Shift + sağ tık  → 🔍 Saha (Main Topology: canlı alarm + hücre listesi)
    function siteCtxRoute(ev, sahaName) {
      if (!ev) return false;
      ev.preventDefault();
      if (ev.stopPropagation) ev.stopPropagation();
      const saha = sahaName || _drawerSaha || null;
      if (!saha) return false;
      if (ev.shiftKey) {
        sahaOpenFor(saha);
        return false;
      }
      if (ev.ctrlKey || ev.metaKey) {
        mmlOpenFor(saha);
        return false;
      }
      omcEntryForSite(saha);
      return false;
    }

    // Sahaya SAĞ TIK → doğrudan "Rapora Giriş Ekle" formu açılır (saha önceden seçili).
    // `personel` verilirse (potansiyel girişten sağ tık) personel alanı önceden dolar.
    // Verilmezse Arvento'ya CANLI bakılmaz (yavaş + taşeron ekipler Arvento'da yok);
    // yalnız Potansiyel Girişler'de bu saha için kayıtlı bir ekip adı varsa önerilir.
    function omcEntryForSite(sahaName, personel) {
      sahaName = sahaName || _drawerSaha;
      if (!sahaName) {
        alert('Saha adı bulunamadı.');
        return;
      }
      _drawerSaha = sahaName;
      let team = String(personel || '').trim();
      if (!team) team = potentialTeamForSite(sahaName);
      openOmcEntryModal(team);
    }

    // Potansiyel Girişler'de bu saha için kayıtlı ekip adı (en yeni kayıt).
    // Yoksa boş döner — tahmin/Arvento sorgusu yapılmaz.
    function potentialTeamForSite(sahaName) {
      const norm = normalizeTr(sahaName || '');
      if (!norm) return '';
      if (!(_potential.entries || []).length) _potentialLoad();   // liste henüz yüklenmediyse
      const rec = (_potential.entries || []).find(e => e && e.site && normalizeTr(e.site) === norm);
      return rec ? String(rec.team || '') : '';
    }

    function openOmcEntryModal(prefillPersonel) {
      const sahaName = _drawerSaha;
      if (!sahaName) {
        alert('Lütfen önce listeden bir saha seçin.');
        return;
      }
      const st = stationDataMap[sahaName] || { saha: sahaName };

      const warn = document.getElementById('omc-file-warning');
      if (warn) {
        warn.style.display = (_omcReportInfo && _omcReportInfo.exists) ? 'none' : 'block';
      }

      // Current Date and Time
      const now = new Date();
      const day = String(now.getDate());
      const month = String(now.getMonth() + 1);
      const year = now.getFullYear();
      const todayStr = `${day}.${month}.${year}`;
      const hours = String(now.getHours()).padStart(2, '0');
      const minutes = String(now.getMinutes()).padStart(2, '0');
      const currentTimeStr = `${hours}:${minutes}`;

      // Pre-fill fields
      const ilFromOutage = ((allMatched.find(m => m.saha === sahaName) || allActiveMatched.find(a => a.saha === sahaName) || {}).il) || '';
      // Saha listesinde olmayan (yalnız raporda geçen) sahalar için İL rapor kaydından alınır
      const _sahaNorm = normalizeTr(sahaName);
      const _repRec = [].concat((_omcReportInfo && _omcReportInfo.active_entries) || [],
                                (_omcReportInfo && _omcReportInfo.running_generators) || [])
        .find(r => normalizeTr(r.site_name || '') === _sahaNorm) || {};
      const ilFromReport = _repRec.il || '';
      document.getElementById('omc-form-il').value = (st.il && st.il !== '-') ? st.il : (ilFromOutage || ilFromReport || '');
      document.getElementById('omc-form-saha').value = sahaName;
      document.getElementById('omc-form-nobetci').value = _omcCurrentGuard || document.getElementById('omc-guard-input')?.value?.trim() || '';
      document.getElementById('omc-form-alarm-tipi').value = 'KAPI AÇIK';

      // Rule: E=G (Alarm Tar = Bildirim Tar = o anki tarih)
      // Rule: F=H (Alarm Saat = Bildirim Saat = o anki saat)
      document.getElementById('omc-form-alarm-tar').value = todayStr;
      document.getElementById('omc-form-alarm-saat').value = currentTimeStr;
      document.getElementById('omc-form-bildirim-tar').value = todayStr;
      document.getElementById('omc-form-bildirim-saat').value = currentTimeStr;

      // Müdahale Tarih & Saat: Tarih bugün, Saat ÇIKIŞ GİRİLENE KADAR BOŞ!
      document.getElementById('omc-form-mudahale-tar').value = todayStr;
      document.getElementById('omc-form-mudahale-saat').value = '';

      // Autocomplete fields
      const pInp = document.getElementById('omc-form-personel');
      // Potansiyel girişlerde bu saha için ekip adı varsa hazır gelir (öneri); yoksa alan boş kalır.
      pInp.value = String(prefillPersonel || '').trim();
      if (pInp.value) {
        pInp.title = 'Potansiyel girişlerdeki ekip adı önerildi — gerekirse değiştirin.';
      } else {
        pInp.removeAttribute('title');
      }
      const aInp = document.getElementById('omc-form-aciklama');
      aInp.value = '';
      const hintEl = document.getElementById('omc-mudahale-hint');
      if (hintEl) hintEl.style.display = 'none';

      // Generator fields: Başlangıçta BOŞ olmalı! Sadece jeneratör işlemi seçilirse doldurulacak
      document.getElementById('omc-form-j-start-tar').value = '';
      document.getElementById('omc-form-j-start-saat').value = '';
      document.getElementById('omc-form-j-stop-tar').value = '';
      document.getElementById('omc-form-j-stop-saat').value = '';
      document.getElementById('omc-form-j-seri').value = '';
      document.getElementById('omc-form-env').value = '';

      // Check if this site already has an active running generator!
      const runningGens = (_omcReportInfo && _omcReportInfo.running_generators) ? _omcReportInfo.running_generators : [];
      const sNorm = normalizeTr(sahaName);
      const sKeys = siteIdKeys(sahaName);
      const foundGen = runningGens.find(g => {
        const gn = normalizeTr(g.site_name || '');
        if (gn === sNorm) return true;
        const gKeys = siteIdKeys(g.site_name || '');
        for (const k of sKeys) if (gKeys.has(k)) return true;
        return false;
      }) || _activeDrawerRunningGen;

      const banner = document.getElementById('modal-running-gen-banner');
      const bannerDesc = document.getElementById('modal-running-gen-desc');
      const bannerBtn = document.getElementById('modal-stop-gen-btn');

      if (foundGen && banner) {
        _activeModalRunningGen = foundGen;
        banner.style.display = 'block';
        const dur = foundGen.duration ? ` (${foundGen.duration} dir çalışıyor)` : '';
        if (bannerDesc) {
          bannerDesc.innerHTML = `Başlangıç: <strong>${foundGen.j_start_tarih || ''} ${foundGen.j_start_saat || ''}</strong>${dur} &bull; Ekip: <strong>${foundGen.personel || 'Bilinmiyor'}</strong>`;
        }
        if (bannerBtn) {
          bannerBtn.textContent = `🛑 Jeneratörü Şimdi Durdur (${currentTimeStr})`;
        }
      } else if (banner) {
        banner.style.display = 'none';
        _activeModalRunningGen = null;
      }

      const statusBox = document.getElementById('omc-form-status');
      if (statusBox) statusBox.style.display = 'none';

      const submitBtn = document.getElementById('omc-save-submit-btn');
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = '💾 Rapora Ekle (Excel\'e Yaz)';
      }

      document.getElementById('omc-entry-modal').style.display = 'flex';

      setTimeout(() => { pInp.focus(); }, 150);
    }

    function closeOmcEntryModal() {
      document.getElementById('omc-entry-modal').style.display = 'none';
      // Form iptal edilirse potansiyel kaydın "kaydedilince düşür" niyeti kalkar.
      _potential.pendingSave = null;
    }

    async function refreshJeneratorTab() {
      return refreshOmcList('jenerator');
    }

    // OMC raporunu diskten yeniden okur ve ilgili sekmenin listesini günceller.
    // kind: 'jenerator' (çalışan jeneratörler) | 'girisler' (çıkış bekleyen kayıtlar)
    async function refreshOmcList(kind) {
      const isGiris = kind === 'girisler';
      const btn = document.getElementById(isGiris ? 'girisler-refresh-btn' : 'jenerator-refresh-btn');
      const topBtn = document.getElementById('btn-refresh-omc-top');
      const statusText = document.getElementById(isGiris ? 'girisler-status-text' : 'jenerator-status-text');
      const lastRefEl = document.getElementById(isGiris ? 'girisler-last-refresh' : 'jenerator-last-refresh');

      if (btn) {
        btn.disabled = true;
        btn.innerHTML = '⏳ Yenileniyor...';
      }
      if (topBtn) {
        topBtn.style.animation = 'spin 1s linear infinite';
      }
      if (statusText) {
        statusText.textContent = 'OMC Raporu Excel\'i taranıyor...';
        statusText.style.color = '#fbbf24';
      }

      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.reload_omc_report) {
          alert('API henüz hazır değil.');
          return;
        }

        const res = await window.pywebview.api.reload_omc_report();
        if (res && res.success) {
          const info = res.info || res;
          _omcReportInfo = info;
          renderOmcTopBar(info);
          populateOmcDatalists(info);
          updateOmcBadges(info);

          const count = info.running_generators ? info.running_generators.length : 0;
          const actCount = info.active_entries_count ?? (info.active_entries ? info.active_entries.length : 0);

          if (statusText) {
            statusText.textContent = isGiris
              ? `✅ Güncellendi (${actCount} açık giriş · çıkışı girilmemiş)`
              : `✅ Güncellendi (${count} jeneratör çalışıyor)`;
            statusText.style.color = '#34d399';
          }

          const now = new Date();
          const timeStr = `${String(now.getHours()).padStart(2,'0')}:${String(now.getMinutes()).padStart(2,'0')}:${String(now.getSeconds()).padStart(2,'0')}`;
          if (lastRefEl) {
            lastRefEl.textContent = `Son güncelleme: ${timeStr}`;
          }

          // Refresh drawer if open
          if (_drawerSaha) {
            const st = stationDataMap[_drawerSaha] || { saha: _drawerSaha };
            updateDrawerOmcSection(st);
          }

          renderTable();
        } else {
          if (statusText) {
            statusText.textContent = '❌ ' + (res?.error || 'Güncellenemedi');
            statusText.style.color = '#f87171';
          }
          alert('❌ Hata: ' + (res?.error || 'OMC Raporu güncellenemedi.'));
        }
      } catch (err) {
        if (statusText) {
          statusText.textContent = '❌ ' + err.message;
          statusText.style.color = '#f87171';
        }
        alert('Yenileme hatası: ' + err.message);
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = '🔄 Listeyi Yenile / Güncelle';
        }
        if (topBtn) {
          topBtn.style.animation = '';
        }
      }
    }

    async function triggerStopGenerator(siteName, rowIndex, btnEl) {
      if (!siteName && !rowIndex) return;

      const now = new Date();
      const day = String(now.getDate());
      const month = String(now.getMonth() + 1);
      const year = now.getFullYear();
      const todayStr = `${day}.${month}.${year}`;
      const hours = String(now.getHours()).padStart(2, '0');
      const minutes = String(now.getMinutes()).padStart(2, '0');
      const currentTimeStr = `${hours}:${minutes}`;

      let prevBtnHtml = '';
      if (btnEl) {
        btnEl.disabled = true;
        prevBtnHtml = btnEl.innerHTML;
        btnEl.innerHTML = '⏳ Stoplandı...';
        btnEl.style.opacity = '0.7';
      }

      showToast(`⚡ "${siteName}" jeneratör durduruluyor (${currentTimeStr})...`, 'info', 2000);

      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.stop_generator) {
          showToast('❌ API henüz hazır değil.', 'error', 4000);
          if (btnEl) { btnEl.disabled = false; btnEl.innerHTML = prevBtnHtml || '🛑 Durdur'; btnEl.style.opacity = '1'; }
          return;
        }

        const res = await window.pywebview.api.stop_generator(siteName, rowIndex, todayStr, currentTimeStr);
        if (res && res.success) {
          if (res.info) {
            _omcReportInfo = res.info;
            renderOmcTopBar(res.info);
          }

          // Rozetler + sayaç etiketleri (jeneratör + açık girişler)
          updateOmcBadges(res.info || { running_generators: res.running_generators });

          // Refresh drawer if open
          if (_drawerSaha) {
            const st = stationDataMap[_drawerSaha] || { saha: _drawerSaha };
            updateDrawerOmcSection(st);
          }

          // Hide modal banner if open
          const banner = document.getElementById('modal-running-gen-banner');
          if (banner) banner.style.display = 'none';

          renderTable();
          showToast(`✅ "${siteName}" jeneratörü durduruldu (${currentTimeStr}) ve kaydedildi!`, 'success', 4000);
        } else {
          showToast('❌ Hata: ' + (res?.error || 'Jeneratör durdurulamadı.'), 'error', 6000);
          if (btnEl) { btnEl.disabled = false; btnEl.innerHTML = prevBtnHtml || '🛑 Durdur'; btnEl.style.opacity = '1'; }
        }
      } catch (err) {
        showToast('❌ İşlem hatası: ' + err.message, 'error', 6000);
        if (btnEl) { btnEl.disabled = false; btnEl.innerHTML = prevBtnHtml || '🛑 Durdur'; btnEl.style.opacity = '1'; }
      }
    }

    async function triggerStopGeneratorFromDrawer() {
      if (_activeDrawerRunningGen) {
        await triggerStopGenerator(_activeDrawerRunningGen.site_name, _activeDrawerRunningGen.row_index);
      } else if (_drawerSaha) {
        await triggerStopGenerator(_drawerSaha, null);
      }
    }

    async function stopGeneratorFromModal() {
      if (_activeModalRunningGen) {
        await triggerStopGenerator(_activeModalRunningGen.site_name, _activeModalRunningGen.row_index);
        closeOmcEntryModal();
      } else if (_drawerSaha) {
        await triggerStopGenerator(_drawerSaha, null);
        closeOmcEntryModal();
      }
    }

    async function submitOmcReportEntry() {
      const statusBox = document.getElementById('omc-form-status');
      const submitBtn = document.getElementById('omc-save-submit-btn');

      const chosenNobetci = document.getElementById('omc-form-nobetci').value.trim()
        || _omcCurrentGuard
        || document.getElementById('omc-guard-input')?.value?.trim()
        || '';

      if (chosenNobetci) {
        _omcCurrentGuard = chosenNobetci;
        localStorage.setItem('omcNobetci', chosenNobetci);
        const gInp = document.getElementById('omc-guard-input');
        if (gInp && !gInp.value) gInp.value = chosenNobetci;
      }

      const entryData = {
        il: document.getElementById('omc-form-il').value.trim(),
        site_name: document.getElementById('omc-form-saha').value.trim(),
        omc_nobetci: chosenNobetci,
        alarm_tipi: document.getElementById('omc-form-alarm-tipi').value.trim() || 'KAPI AÇIK',
        alarm_tarih: document.getElementById('omc-form-alarm-tar').value.trim(),
        alarm_saat: document.getElementById('omc-form-alarm-saat').value.trim(),
        bildirim_tarih: document.getElementById('omc-form-bildirim-tar').value.trim(),
        bildirim_saat: document.getElementById('omc-form-bildirim-saat').value.trim(),
        mudahale_tarih: document.getElementById('omc-form-mudahale-tar').value.trim(),
        mudahale_saat: document.getElementById('omc-form-mudahale-saat').value.trim(),
        personel: document.getElementById('omc-form-personel').value.trim(),
        aciklama: document.getElementById('omc-form-aciklama').value.trim(),
        j_start_tarih: document.getElementById('omc-form-j-start-tar').value.trim(),
        j_start_saat: document.getElementById('omc-form-j-start-saat').value.trim(),
        j_stop_tarih: document.getElementById('omc-form-j-stop-tar').value.trim(),
        j_stop_saat: document.getElementById('omc-form-j-stop-saat').value.trim(),
        j_seri: document.getElementById('omc-form-j-seri').value.trim(),
        env: document.getElementById('omc-form-env').value.trim()
      };

      if (!entryData.site_name) {
        alert('Saha adı bulunamadı.');
        return;
      }

      if (!entryData.personel && !entryData.aciklama) {
        if (statusBox) {
          statusBox.style.display = 'block';
          statusBox.style.background = 'rgba(239,68,68,0.15)';
          statusBox.style.border = '1px solid rgba(239,68,68,0.3)';
          statusBox.style.color = '#fca5a5';
          statusBox.textContent = '⚠️ Lütfen en azından Personel veya Yapılan İşlem Açıklamasını girin.';
        }
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = '⏳ Excel\'e Yazılıyor...';
      }

      try {
        const res = await window.pywebview.api.add_omc_report_entry(entryData);
        if (res && res.success) {
          if (res.info) {
            _omcReportInfo = res.info;
            renderOmcTopBar(res.info);
            populateOmcDatalists(res.info);
          }

          // Refresh drawer OMC history
          const st = stationDataMap[_drawerSaha] || { saha: _drawerSaha };
          updateDrawerOmcSection(st);

          // Form potansiyel girişten açıldıysa o kayıt listeden düşürülür.
          const droppedPotential = _potentialDropAfterSave();
          closeOmcEntryModal();
          // Rapora gerçekten yazılan ad (saha listesi yazımı raporun yazımına çevrilir)
          const writtenName = res.site_name || entryData.site_name;
          const renamed = res.site_name_changed && writtenName !== entryData.site_name;
          let toastMsg = renamed
            ? `✅ Kayıt OMC Raporuna eklendi! Saha adı raporda "${writtenName}" olarak yazıldı.`
            : `✅ "${writtenName}" kaydı OMC Raporuna eklendi!`;
          if (res.site_name_unmatched) {
            toastMsg += ' ⚠️ Bu saha rapor listesinde bulunamadı; ad olduğu gibi yazıldı.';
          }
          if (droppedPotential) {
            toastMsg += ' 🎯 Potansiyel giriş listesinden düşürüldü.';
          }
          showToast(toastMsg, res.site_name_unmatched ? 'info' : 'success', 6000);
        } else {
          if (statusBox) {
            statusBox.style.display = 'block';
            statusBox.style.background = 'rgba(239,68,68,0.15)';
            statusBox.style.border = '1px solid rgba(239,68,68,0.3)';
            statusBox.style.color = '#fca5a5';
            statusBox.textContent = '❌ ' + (res.error || 'Kayıt eklenemedi.');
          }
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = '💾 Tekrar Dene';
          }
        }
      } catch (err) {
        if (statusBox) {
          statusBox.style.display = 'block';
          statusBox.style.background = 'rgba(239,68,68,0.15)';
          statusBox.style.border = '1px solid rgba(239,68,68,0.3)';
          statusBox.style.color = '#fca5a5';
          statusBox.textContent = '❌ Hata: ' + err.message;
        }
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = '💾 Tekrar Dene';
        }
      }
    }

    // ===== RAPOR FORMU: Excel alışkanlığı tarih/saat kısayolları =====
    // Excel'de Ctrl+; bugünün tarihini, Ctrl+Shift+; şu anki saati yazar. Aynı
    // tuşlar (Türk klavyesinde Ctrl+. / Ctrl+Shift+,) rapor formunun tarih/saat
    // alanlarında da çalışsın: alan tarih alanıysa gg.aa.yyyy, saat alanıysa ss:dd.
    // Form alanı olmayan yerlerde hiçbir tuş ezilmez.
    const _OMC_DT_FIELD_RE = /^omc-form-(alarm|bildirim|mudahale|j-start|j-stop)-(tar|saat)$/;
    function omcNowStamp(kind) {
      const now = new Date();
      const p = (n) => String(n).padStart(2, '0');
      return kind === 'saat'
        ? `${p(now.getHours())}:${p(now.getMinutes())}`
        : `${p(now.getDate())}.${p(now.getMonth() + 1)}.${now.getFullYear()}`;
    }
    document.addEventListener('keydown', function (e) {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const el = document.activeElement;
      if (!el || !el.id) return;
      const m = _OMC_DT_FIELD_RE.exec(el.id);
      if (!m) return;
      const key = String(e.key || '');
      const hit = e.code === 'Period' || e.code === 'Comma'
        || key === '.' || key === ',' || key === ';' || key === ':';
      if (!hit) return;
      e.preventDefault();
      el.value = omcNowStamp(m[2]);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });

    // ===== SAHA (Main Topology: canlı alarm + hücre listesi) =====
    // Chrome'daki Main Topology sekmesi üzerinden çalışır (app.py → topo_* API'leri):
    // saha aranır, seçilen sahanın CANLI ALARMLARI (clear = yeşil, aktif = kırmızı) ve
    // hücre listesi gösterilir. Sayfa hiç kaydırılmaz/değiştirilmez; istekler sayfanın
    // kendi oturumuyla gider. Detaylar: reports/main-topology-page-notes.md
    let _sahaResults = [];       // son aramanın adayları
    let _sahaSite = null;        // seçili saha {id, name}
    let _sahaAlarms = [];
    let _sahaCells = [];
    let _sahaBandFilter = null;  // null = tümü; '800'|'1800'|'2600'|'5g'|'diger'
    let _sahaCellsNoteBase = ''; // hücre notunun filtresiz hali (kademe filtresi buna eklenir)
    let _sahaCheckedOnce = false;
    let _sahaAutoSelect = false;  // arama sonrası "IP olan en üstteki" NE'yi kendiliğinden seç (Alt+tık)
    // Canlı alarm oto-yenileme + değişim takibi (hücre kapandı/açıldı)
    let _sahaTimer = null;         // oto-yenileme zamanlayıcısı (yalnız sekme açıkken)
    let _sahaLoading = false;      // üst üste istek binmesin (oto tick bunu kontrol eder)
    let _sahaCellsAt = 0;          // hücre listesinin son çekilme zamanı (ms)
    let _sahaLastRefreshAt = 0;    // son başarılı yenileme (ms)
    let _sahaAlarmSeen = {};       // alarm anahtarı → önceki 'cleared' durumu
    let _sahaAlarmDelta = {};      // alarm anahtarı → 'new' | 'cleared' | 'again'
    let _sahaAlarmSeeded = false;   // ilk çekimde tüm alarmlar "yeni" sayılmasın
    let _sahaCellSeen = {};        // hücre anahtarı → önceki 'up' | 'down'
    let _sahaCellDelta = {};       // hücre anahtarı → 'down' | 'up'
    let _sahaAutoFails = 0;        // üst üste oto. yenileme hatası (bildirim spam'ini keser)

    function _sahaApi() {
      return (window.pywebview && window.pywebview.api) ? window.pywebview.api : null;
    }

    function sahaSetConnected(ok, text) {
      const b = document.getElementById('saha-conn-badge');
      if (b) {
        if (ok) {
          b.textContent = '● Bağlı';
          b.style.background = 'rgba(16,185,129,0.18)';
          b.style.borderColor = 'rgba(16,185,129,0.45)';
          b.style.color = '#6ee7b7';
        } else {
          b.textContent = '● Bağlantı yok';
          b.style.background = 'rgba(239,68,68,0.15)';
          b.style.borderColor = 'rgba(239,68,68,0.3)';
          b.style.color = '#f87171';
        }
      }
      const st = document.getElementById('saha-status-text');
      if (st && text != null) st.textContent = text;
    }

    // Sekmeye ilk girişte bağlantıyı sessizce kontrol et
    function sahaInitTab() {
      if (_sahaCheckedOnce) return;
      _sahaCheckedOnce = true;
      sahaCheckConnection();
    }

    async function sahaCheckConnection() {
      const api = _sahaApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const btn = document.getElementById('saha-conn-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Kontrol...'; }
      try {
        const res = await api.topo_status();
        if (res && res.success) {
          const sel = res.selected ? String(res.selected).split(' NE Address')[0] : '';
          sahaSetConnected(true, '✅ Main Topology hazır' + (res.user ? ' · ' + res.user : '') + (sel ? ' · açık: ' + sel : ''));
        } else {
          sahaSetConnected(false, '❌ ' + ((res && res.error) || 'Main Topology sekmesine ulaşılamadı.'));
        }
      } catch (e) {
        sahaSetConnected(false, '❌ ' + e.message);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🔌 Bağlan / Kontrol'; }
      }
    }

    async function sahaSearch() {
      const api = _sahaApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const inp = document.getElementById('saha-site-search');
      const kw = inp ? inp.value.trim() : '';
      if (!kw) { showToast('Aramak için saha kodu/adı girin.', 'error'); return; }
      const btn = document.getElementById('saha-search-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Aranıyor...'; }
      try {
        const res = await api.topo_search(kw);
        if (!res || !res.success) {
          const msg = (res && res.error) || 'Saha aranamadı.';
          sahaSetConnected(false, '❌ ' + msg);
          showToast(res && res.chrome_unavailable
            ? 'Main Topology sekmesi bulunamadı — Chrome\'da açık olmalı.'
            : ('❌ ' + msg), 'error', 7000);
          return;
        }
        sahaSetConnected(true, '✅ Bağlı' + (res.tried && res.tried.length > 1 && res.term ? ' · terim: ' + res.term : ''));
        _sahaResults = res.results || [];
        _renderSahaCandidates(res);
        if (_sahaAutoSelect) {           // Alt+tık: arama sonuçlarından sahayı kendiliğinden seç
          _sahaAutoSelect = false;
          _sahaAutoSelectFirstNe();
          return;
        }
        if (!_sahaResults.length) showToast('Bu metinle saha bulunamadı.', 'error');
      } catch (e) {
        showToast('❌ Arama hatası: ' + e.message, 'error', 6000);
      } finally {
        _sahaAutoSelect = false;   // bayrak her yolda sıfırlanır: başarısız bir arama,
                                   // sonraki EL ile yapılan aramayı sessizce atlamasın
        if (btn) { btn.disabled = false; btn.textContent = '🔍 Saha Ara'; }
      }
    }

    // Saha (NE) satırları '@' içermez; alt nesneler '@Saha' ile gelir
    function _sahaIsNe(name) { return String(name || '').indexOf('@') === -1; }

    function _renderSahaCandidates(res) {
      const wrap = document.getElementById('saha-candidates');
      if (!wrap) return;
      const results = (res && res.results) || [];
      if (!results.length) { wrap.style.display = 'none'; wrap.innerHTML = ''; return; }
      const neCount = results.filter(r => _sahaIsNe(r.name)).length;
      let html = '<div style="font-size:0.75rem; color:var(--text-secondary); margin-bottom:0.3rem;">🔍 ' +
        results.length + ' sonuç' + (res.term ? ' · arama terimi: <strong>' + _esc(res.term) + '</strong>' : '') +
        (neCount > 1 ? ' · ' + neCount + ' saha (NE)' : '') + ' — sahaya bağlanmak için 🎯 satırını seçin</div>';
      html += '<div style="display:flex; flex-direction:column; gap:0.25rem; max-height:260px; overflow-y:auto;">';
      results.forEach(r => {
        const ne = _sahaIsNe(r.name);
        html += '<button onclick="sahaSelectSite(\'' + r.id + '\')" ' +
          'style="text-align:left; padding:0.35rem 0.6rem; border-radius:6px; cursor:pointer; font-size:0.8rem; ' +
          'background:' + (ne ? 'rgba(20,184,166,0.10)' : 'rgba(255,255,255,0.03)') + '; ' +
          'border:1px solid ' + (ne ? 'rgba(20,184,166,0.35)' : 'rgba(255,255,255,0.10)') + '; color:var(--text-primary);">' +
          (ne ? '🎯 ' : '↳ ') + '<strong>' + _esc(r.name) + '</strong> ' +
          '<span style="color:var(--text-secondary); font-size:0.72rem;">· ' + _esc(r.type || '') +
          (r.ipAddr ? ' · ' + _esc(r.ipAddr) : '') + '</span> ' +
          '<span style="font-size:0.7rem; color:' + (ne ? '#5eead4' : 'var(--text-secondary)') + ';">' +
          (ne ? 'SAHA (NE)' : 'alt nesne') + '</span></button>';
      });
      html += '</div>';
      wrap.innerHTML = html;
      wrap.style.display = '';
    }

    async function sahaSelectSite(objId) {
      const api = _sahaApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const rec = _sahaResults.find(r => String(r.id) === String(objId)) || { id: objId, name: '' };
      _sahaSite = { id: rec.id, name: rec.name };
      _sahaAlarms = [];
      _sahaCells = [];
      _sahaBandFilter = null;
      _sahaCellSel = {};            // yeni saha: hücre seçimi sıfırdan (başka sahanın seçimi taşınmaz)
      _sahaShownCells = [];
      _sahaResetChangeTracking();   // yeni saha: 'kapandı/açıldı' karşılaştırması sıfırdan
      _sahaCellsAt = 0;
      _sahaLastRefreshAt = 0;
      sahaStartAutoRefresh();
      const wrap = document.getElementById('saha-site-wrap');
      if (wrap) wrap.style.display = '';
      const head = document.getElementById('saha-site-head');
      if (head) head.innerHTML = '⏳ <strong>' + _esc(rec.name || ('objId ' + objId)) + '</strong> yükleniyor — canlı alarmlar + hücre listesi...';
      const cand = document.getElementById('saha-candidates');
      if (cand) cand.style.display = 'none';
      await _sahaLoad(false);
    }

    async function sahaRefresh() {
      if (!_sahaSite) { showToast('Önce saha seçin.', 'error'); return; }
      const ok = await _sahaLoad(true);
      // Elle yenileme başarılıysa (ve oto. yenileme hata yüzünden durmuşsa) onu geri aç
      if (ok && !_sahaTimer) sahaStartAutoRefresh();
    }

    // ---- Canlı alarm oto-yenileme ----
    // Kullanıcı hücrenin KAPANDIĞINI/AÇILDIĞINI alarmlarda canlı görmek istiyor; bu yüzden
    // 🔍 Saha sekmesi açıkken alarmlar kendiliğinden yenilenir. Aralık kalıcıdır (0 = kapalı),
    // sekmeden çıkınca ya da pencere gizlenince durur. Hücre listesi daha seyrek tazelenir.
    const SAHA_REFRESH_STORAGE = 'userSahaRefreshSec';

    function getSahaRefreshSec() {
      const v = parseInt(localStorage.getItem(SAHA_REFRESH_STORAGE), 10);
      return isNaN(v) ? 10 : v;
    }
    function setSahaRefreshSec(v) {
      try { localStorage.setItem(SAHA_REFRESH_STORAGE, String(v)); } catch (e) {}
    }
    function applySahaRefreshSec() {
      const sel = document.getElementById('saha-refresh-select');
      if (sel) sel.value = String(getSahaRefreshSec());
    }
    function sahaSetRefreshSec() {
      const sel = document.getElementById('saha-refresh-select');
      setSahaRefreshSec(sel ? parseInt(sel.value, 10) : 10);
      sahaStartAutoRefresh();
    }
    function sahaStartAutoRefresh() {
      sahaStopAutoRefresh();
      _sahaAutoFails = 0;
      const secs = getSahaRefreshSec();
      if (secs > 0 && _sahaSite && selectedCategory === 'saha') {
        _sahaTimer = setInterval(sahaAutoTick, secs * 1000);
      }
      sahaUpdateAutoLabel();
    }
    function sahaStopAutoRefresh() {
      if (_sahaTimer) { clearInterval(_sahaTimer); _sahaTimer = null; }
      sahaUpdateAutoLabel();
    }
    // "🔄 oto. 10 sn · son: 12:34:56" göstergesi (sekme başlığındaki canlı durum)
    function sahaUpdateAutoLabel() {
      const el = document.getElementById('saha-last-refresh');
      const wrap = document.getElementById('saha-auto-wrap');
      if (wrap) wrap.style.display = _sahaSite ? 'flex' : 'none';
      applySahaRefreshSec();
      if (!el) return;
      if (!_sahaSite) { el.textContent = ''; return; }
      const secs = getSahaRefreshSec();
      let t = '';
      if (_sahaLastRefreshAt) {
        const d = new Date(_sahaLastRefreshAt);
        t = ' · son: ' + ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2) + ':' + ('0' + d.getSeconds()).slice(-2);
      }
      el.textContent = (secs > 0
        ? (_sahaTimer ? '🔄 oto. ' + secs + ' sn' : '⏸ oto. duraklatıldı')
        : '⏸ oto. yenileme kapalı') + t;
    }
    function sahaAutoTick() {
      if (!_sahaSite || selectedCategory !== 'saha' || document.hidden || _sahaLoading) return;
      const secs = Math.max(1, getSahaRefreshSec());
      // Hücre listesi (kapandı/açıldı) daha seyrek; alarmlar her turda tazelenir
      const needCells = (Date.now() - (_sahaCellsAt || 0)) > Math.max(30000, secs * 3000);
      _sahaLoad(!needCells, true);
    }
    // Pencere gizlenince zamanlayıcı durur, geri gelince kaldığı yerden devam eder
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) sahaStopAutoRefresh();
      else if (selectedCategory === 'saha') sahaStartAutoRefresh();
    });

    // ===================== 🖥️ VDI ARKA PLAN KÖPRÜSÜ =====================
    // Citrix penceresini öne getirmeden okur/yazar; canlı görüntüyü bu sekmede gösterir.
    // Çoklu VDI: yalnızca kullanıcının seçtiği hwnd'ye dokunulur.
    let _vdiPreviewOn = false;
    let _vdiPreviewTimer = null;
    let _vdiPreviewBusy = false;
    let _vdiPreviewFails = 0;
    let _vdiInitDone = false;
    let _vdiSelectedHwnd = 0;
    let _vdiApiRetries = 0;

    function _vdiApi() {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.vdi_status) {
        return window.pywebview.api;
      }
      return null;
    }

    function vdiWindowLabel(w) {
      let kind = w.foreground ? 'ÖN PLANDA'
        : (w.hidden_by_app ? 'program gizledi'
          : (w.offscreen ? 'ekran dışı' : 'görünür'));
      if (w.minimized) kind += ' · SİMGE DURUMUNDA';
      return '#' + w.hwnd + ' · ' + w.width + '×' + w.height + ' · '
        + (w.process || '?') + ' · ' + kind;
    }

    function vdiSetBadge(text, tone) {
      const el = document.getElementById('vdi-target-badge');
      if (!el) return;
      el.textContent = text;
      if (tone === 'error') {
        el.style.background = 'rgba(239,68,68,0.18)';
        el.style.borderColor = 'rgba(239,68,68,0.45)';
        el.style.color = '#fca5a5';
      } else if (tone === 'warn') {
        el.style.background = 'rgba(245,158,11,0.18)';
        el.style.borderColor = 'rgba(245,158,11,0.45)';
        el.style.color = '#fbbf24';
      } else if (tone === 'ok') {
        el.style.background = 'rgba(16,185,129,0.18)';
        el.style.borderColor = 'rgba(16,185,129,0.45)';
        el.style.color = '#6ee7b7';
      } else {
        el.style.background = 'rgba(56,189,248,0.15)';
        el.style.borderColor = 'rgba(56,189,248,0.35)';
        el.style.color = '#7dd3fc';
      }
    }

    function vdiInitTab() {
      // Sekmeye her girişte pencere listesini tazele (kullanıcı yeni VDI açmış olabilir).
      vdiRefreshWindows().then(() => {
        if (_vdiSelectedHwnd && !_vdiPreviewOn) vdiStartPreview();
      });
    }

    async function vdiRefreshWindows() {
      const api = _vdiApi();
      if (!api) {
        _vdiApiRetries += 1;
        if (_vdiApiRetries <= 10) {
          setTimeout(vdiRefreshWindows, 500);
          vdiSetBadge('● Köprü hazır değil — bekleniyor…', 'warn');
        } else {
          vdiSetBadge('● pywebview köprüsü hazır değil', 'error');
        }
        return;
      }
      _vdiApiRetries = 0;
      let res = null;
      try {
        res = await api.vdi_list_windows();
      } catch (e) {
        vdiSetBadge('● VDI listesi alınamadı: ' + e.message, 'error');
        return;
      }
      if (!res || !res.success) {
        vdiSetBadge('● ' + ((res && res.error) || 'VDI listesi alınamadı'), 'error');
        return;
      }
      const sel = document.getElementById('vdi-window-select');
      const wins = res.windows || [];
      if (sel) {
        const prev = sel.value;
        sel.innerHTML = '';
        wins.forEach(w => {
          const opt = document.createElement('option');
          opt.value = String(w.hwnd);
          opt.textContent = vdiWindowLabel(w);
          sel.appendChild(opt);
        });
        if (res.target_hwnd && wins.some(w => String(w.hwnd) === String(res.target_hwnd))) {
          sel.value = String(res.target_hwnd);
        } else if (prev && wins.some(w => String(w.hwnd) === String(prev))) {
          sel.value = prev;
        } else if (wins.length) {
          sel.value = String(wins[0].hwnd);
        }
      }
      _vdiSelectedHwnd = res.target_hwnd && wins.some(w => String(w.hwnd) === String(res.target_hwnd))
        ? Number(res.target_hwnd) : 0;

      if (res.target) {
        const t = res.target;
        let tone = 'ok';
        let suffix = t.hidden_by_app ? 'gizli' : 'hazır';
        if (t.minimized) { tone = 'error'; suffix = 'SİMGE DURUMUNDA — göster'; }
        else if (t.foreground) { tone = 'warn'; suffix = 'ön planda'; }
        vdiSetBadge('● #' + t.hwnd + ' · ' + t.width + '×' + t.height + ' · ' + suffix, tone);
      } else if (res.target_missing) {
        vdiSetBadge('● Seçili VDI kapandı — yeniden seçin', 'error');
      } else {
        vdiSetBadge('● Hedef seçilmedi', '');
      }

      const note = document.getElementById('vdi-note');
      if (note) {
        if (!wins.length) {
          note.innerHTML = '⚠️ Citrix VDI penceresi bulunamadı. Önce Citrix oturumunu açın; '
            + 'ardından <strong>🔄 Pencereler</strong> düğmesine basın.';
        } else if (!res.target) {
          note.innerHTML = 'VDI penceresi bulundu. Listeden seçip <strong>Bu pencereyi kullan</strong> düğmesine basın. '
            + 'Kullanıcı kendi VDI’sini ayrı pencerede kullanabilir; program yalnızca seçilen pencereye dokunur.';
        } else {
          note.innerHTML = 'VDI penceresi <strong>simge durumuna küçültülmemeli</strong>. '
            + '“Gizle” onu ekran dışına taşır; okuma ve arka plan girdisi devam eder. '
            + 'Kullanıcı kendi VDI’sini ayrı pencerede kullanabilir — diğer pencerelere dokunulmaz.';
        }
      }
      if (res.target) vdiAgentStatus();
      if (wins.length && _vdiSelectedHwnd && selectedCategory === 'vdi' && !_vdiPreviewOn) {
        vdiStartPreview();
      }
    }

    async function vdiSelectWindow() {
      const api = _vdiApi();
      const sel = document.getElementById('vdi-window-select');
      const hwnd = sel ? parseInt(sel.value, 10) : 0;
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      if (!hwnd) { showToast('Önce listeden bir VDI penceresi seçin.', 'warning'); return; }
      let res = null;
      try { res = await api.vdi_select_window(hwnd); }
      catch (e) { showToast('VDI seçilemedi: ' + e.message, 'error'); return; }
      if (!res || !res.success) {
        showToast((res && res.error) || 'VDI seçilemedi.', 'error', 6000);
        return;
      }
      _vdiSelectedHwnd = hwnd;
      showToast('✅ VDI hedefi seçildi: #' + hwnd, 'success');
      await vdiRefreshWindows();
      vdiStartPreview();
    }

    function vdiStartPreview() {
      if (_vdiPreviewOn) return;
      const api = _vdiApi();
      if (!api) { vdiSetBadge('● Köprü hazır değil', 'warn'); return; }
      if (!_vdiSelectedHwnd) {
        vdiSetBadge('● Önce hedef VDI seçin', 'warn');
        return;
      }
      _vdiPreviewOn = true;
      _vdiPreviewFails = 0;
      const box = document.getElementById('vdi-preview-box');
      if (box) box.style.display = 'block';
      const btn = document.getElementById('vdi-preview-btn');
      if (btn) btn.textContent = '⏸️ Önizlemeyi Durdur';
      const live = document.getElementById('vdi-live-badge');
      if (live) live.style.display = 'inline-block';
      vdiPreviewTick();
    }

    function vdiStopPreview() {
      _vdiPreviewOn = false;
      if (_vdiPreviewTimer) { clearTimeout(_vdiPreviewTimer); _vdiPreviewTimer = null; }
      const btn = document.getElementById('vdi-preview-btn');
      if (btn) btn.textContent = '▶️ Önizleme';
      const live = document.getElementById('vdi-live-badge');
      if (live) live.style.display = 'none';
    }

    function vdiTogglePreview() {
      if (_vdiPreviewOn) vdiStopPreview();
      else vdiStartPreview();
    }

    async function vdiPreviewTick() {
      if (!_vdiPreviewOn) return;
      if (selectedCategory !== 'vdi') { vdiStopPreview(); return; }
      const sec = document.getElementById('vdi-section');
      if (!sec || sec.offsetParent === null) { vdiStopPreview(); return; }
      if (_vdiPreviewBusy) {
        _vdiPreviewTimer = setTimeout(vdiPreviewTick, 300);
        return;
      }
      const api = _vdiApi();
      if (!api) { vdiStopPreview(); vdiSetBadge('● Köprü hazır değil', 'error'); return; }
      _vdiPreviewBusy = true;
      let nextDelay = 800;
      try {
        const res = await api.vdi_frame(1280, 65);
        if (res && res.success) {
          _vdiPreviewFails = 0;
          const img = document.getElementById('vdi-preview-img');
          if (img) img.src = 'data:image/jpeg;base64,' + res.image;
          const meta = document.getElementById('vdi-preview-meta');
          if (meta) {
            meta.textContent = res.width + '×' + res.height + ' · ' + res.capture_ms
              + ' ms · ' + new Date().toLocaleTimeString();
          }
        } else {
          _vdiPreviewFails += 1;
          const meta = document.getElementById('vdi-preview-meta');
          if (meta) meta.textContent = '⚠️ ' + ((res && res.error) || 'Kare alınamadı');
          if (res && res.target_missing) {
            vdiStopPreview();
            vdiRefreshWindows();
            return;
          }
          if (_vdiPreviewFails >= 3) {
            vdiStopPreview();
            vdiSetBadge('● Önizleme durdu — ' + ((res && res.error) || 'hata'), 'error');
            return;
          }
          nextDelay = 1500;
        }
      } catch (e) {
        _vdiPreviewFails += 1;
        const meta = document.getElementById('vdi-preview-meta');
        if (meta) meta.textContent = '⚠️ ' + e.message;
        if (_vdiPreviewFails >= 3) { vdiStopPreview(); return; }
        nextDelay = 1500;
      } finally {
        _vdiPreviewBusy = false;
        if (_vdiPreviewOn) _vdiPreviewTimer = setTimeout(vdiPreviewTick, nextDelay);
      }
    }

    async function vdiHide() {
      const api = _vdiApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      let res = null;
      try { res = await api.vdi_hide(); }
      catch (e) { showToast('VDI gizlenemedi: ' + e.message, 'error'); return; }
      if (!res || !res.success) { showToast((res && res.error) || 'VDI gizlenemedi.', 'error'); return; }
      showToast('🙈 VDI ekran dışına taşındı; okuma devam ediyor.', 'success');
      await vdiRefreshWindows();
      if (!_vdiPreviewOn) vdiStartPreview();
    }

    async function vdiShow() {
      const api = _vdiApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      let res = null;
      try { res = await api.vdi_show(); }
      catch (e) { showToast('VDI gösterilemedi: ' + e.message, 'error'); return; }
      if (!res || !res.success) { showToast((res && res.error) || 'VDI gösterilemedi.', 'error'); return; }
      showToast('👁️ VDI penceresi geri getirildi.', 'success');
      await vdiRefreshWindows();
    }

    async function vdiSelfTest() {
      const api = _vdiApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const btn = document.getElementById('vdi-test-btn');
      const out = document.getElementById('vdi-test-result');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Test...'; }
      try {
        const res = await api.vdi_selftest();
        if (out) {
          if (res && res.success) {
            out.textContent = '✅ Test: ' + res.size[0] + '×' + res.size[1]
              + ' · parlaklık ' + res.mean + ' (std ' + res.stddev + ')'
              + ' · girdi: ' + (res.child_cls || 'YOK')
              + ' · ' + res.capture_ms + ' ms'
              + (res.minimized ? ' · ⚠️ SİMGE DURUMUNDA' : '')
              + (res.offscreen ? ' · ekran dışı' : '')
              + (res.foreground ? ' · ön planda' : '');
          } else {
            out.textContent = '❌ Test başarısız: ' + ((res && res.error) || 'bilinmeyen hata');
          }
        }
      } catch (e) {
        if (out) out.textContent = '❌ Test hatası: ' + e.message;
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🧪 Test'; }
      }
    }

    // ----- VDI veri kanalı (ajan + ekran ızgarası) -----
    let _vdiPickingPoint = false;

    function vdiSetAgentBadge(text, tone) {
      const el = document.getElementById('vdi-agent-badge');
      if (!el) return;
      el.textContent = text;
      const map = {
        ok: ['rgba(16,185,129,0.18)', 'rgba(16,185,129,0.4)', '#6ee7b7'],
        warn: ['rgba(245,158,11,0.18)', 'rgba(245,158,11,0.4)', '#fcd34d'],
        error: ['rgba(239,68,68,0.18)', 'rgba(239,68,68,0.4)', '#fca5a5']
      };
      const c = map[tone];
      el.style.background = c ? c[0] : '';
      el.style.borderColor = c ? c[1] : '';
      el.style.color = c ? c[2] : '';
    }

    async function vdiAgentStatus() {
      const api = _vdiApi();
      const out = document.getElementById('vdi-agent-status');
      if (!api || !api.vdi_agent_status) return null;
      let st = null;
      try { st = await api.vdi_agent_status(); } catch (e) { return null; }
      if (!st || !st.success) {
        vdiSetAgentBadge('🧩 Durum okunamadı', 'error');
        if (out) out.textContent = (st && st.error) || 'Ajan durumu okunamadı.';
        return st;
      }
      if (!st.available) {
        vdiSetAgentBadge('🧩 Hedef yok', '');
        if (out) out.textContent = 'Önce bir VDI penceresi seçin.';
        return st;
      }
      if (st.installed && Number(st.agent_ver) >= Number(st.expected_ver)) {
        vdiSetAgentBadge('🧩 Ajan v' + st.agent_ver + ' hazır', 'ok');
        const pt = (st.console_point || []).map(v => Number(v).toFixed(3)).join(', ');
        if (out) out.textContent = 'Konsol noktası: ' + pt
          + ' · kurulum ' + Math.round((st.install_ms || 0) / 1000) + ' sn'
          + ' · ' + (st.bootstrap ? st.bootstrap.chars + ' karakter' : '');
      } else {
        vdiSetAgentBadge('🧩 Ajan kurulmadı', 'warn');
        if (out) out.textContent = 'DevTools konsolu açık olmalı; sonra “Ajanı Kur”.'
          + (st.last_error ? ' · ' + st.last_error : '');
      }
      return st;
    }

    async function vdiAgentInstall() {
      const api = _vdiApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const btn = document.getElementById('vdi-agent-install-btn');
      const out = document.getElementById('vdi-agent-status');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Kuruluyor…'; }
      if (out) out.textContent = 'Ajan konsola yazılıyor (20-40 sn). VDI ön planda olmamalı; DevTools konsolu açık olmalı…';
      const allow = !!(document.getElementById('vdi-allow-foreground') || {}).checked;
      try {
        const res = await api.vdi_agent_install(2, allow);
        if (res && res.success) {
          if (res.cached) {
            if (out) out.textContent = '✅ Ajan zaten yüklü: v' + res.agent
              + ' · yazım atlandı';
            showToast('🧩 VDI ajanı hazır (v' + res.agent + ').', 'success');
          } else {
            if (out) out.textContent = '✅ Ajan kuruldu: v' + res.agent + ' · '
              + res.chunks + ' parça · ' + Math.round((res.install_ms || 0) / 1000) + ' sn';
            showToast('🧩 VDI ajanı kuruldu (v' + res.agent + ').', 'success');
          }
        } else {
          const msg = (res && res.error) || 'Ajan kurulamadı';
          if (out) out.textContent = '❌ ' + msg
            + ' — DevTools konsolu açık mı? Gerekirse 🎯 ile konsol noktasını işaretleyin.';
          showToast(msg, 'error', 8000);
        }
      } catch (e) {
        if (out) out.textContent = '❌ ' + e.message;
        showToast('Ajan kurulamadı: ' + e.message, 'error', 8000);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🧩 Ajanı Kur'; }
        vdiAgentStatus();
      }
    }

    async function vdiEchoTest() {
      const api = _vdiApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const btn = document.getElementById('vdi-echo-btn');
      const out = document.getElementById('vdi-test-result');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Veri testi…'; }
      if (out) out.textContent = 'Veri kanalı sınanıyor (metin + 12.000 karakter)…';
      try {
        const tag = 'VDI-ECHO-' + Date.now();
        const r1 = await api.vdi_echo(tag + ' · Türkçe ğüşiöç — 0123456789', 90);
        const r2 = await api.vdi_echo_bulk(12000, 7, 180);
        const lines = [];
        if (r1 && r1.success) {
          lines.push('✅ Metin testi: ' + r1.sent_len + ' karakter kayıpsız · '
            + r1.frames + ' kare · ' + r1.ms + ' ms');
        } else {
          lines.push('❌ Metin testi: ' + ((r1 && r1.error) || 'başarısız'));
        }
        if (r2 && r2.success) {
          lines.push('✅ Toplu test: ' + r2.n + ' karakter · '
            + r2.frames + ' kare · ' + r2.bytes + ' bayt · ' + r2.ms + ' ms'
            + ' · CRC ' + r2.sum);
        } else {
          lines.push('❌ Toplu test: ' + ((r2 && r2.error) || 'başarısız')
            + (r2 && r2.frames ? ' (' + r2.frames + ' kare)' : ''));
        }
        if (out) out.textContent = lines.join('\n');
        if (r1 && r1.success && r2 && r2.success) {
          showToast('📡 VDI veri kanalı sağlam.', 'success');
        } else {
          showToast('VDI veri testi başarısız — ayrıntı panelde.', 'error', 7000);
        }
      } catch (e) {
        if (out) out.textContent = '❌ Veri testi hatası: ' + e.message;
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '📡 Veri Testi'; }
        vdiAgentStatus();
      }
    }

    function vdiPickConsolePoint() {
      _vdiPickingPoint = true;
      const box = document.getElementById('vdi-preview-box');
      if (box) box.style.outline = '2px solid #ff00ff';
      const out = document.getElementById('vdi-agent-status');
      if (out) out.textContent = '🎯 Önizlemede DevTools konsolunun girdi satırına tıklayın…';
      showToast('Önizlemede DevTools konsolunun girdi satırına tıklayın.', 'info', 6000);
    }

    async function vdiPreviewClick(ev) {
      if (!_vdiPickingPoint) return;
      const img = ev.currentTarget;
      const r = img.getBoundingClientRect();
      const rx = (ev.clientX - r.left) / Math.max(1, r.width);
      const ry = (ev.clientY - r.top) / Math.max(1, r.height);
      if (!(rx >= 0 && rx <= 1 && ry >= 0 && ry <= 1)) return;
      const api = _vdiApi();
      let res = null;
      try { res = await api.vdi_set_console_point(rx, ry); }
      catch (e) { showToast('Konsol noktası kaydedilemedi: ' + e.message, 'error'); return; }
      _vdiPickingPoint = false;
      const box = document.getElementById('vdi-preview-box');
      if (box) box.style.outline = '';
      if (res && res.success) {
        showToast('🎯 Konsol noktası: ' + rx.toFixed(3) + ', ' + ry.toFixed(3), 'success');
      } else {
        showToast((res && res.error) || 'Konsol noktası kaydedilemedi.', 'error');
      }
      vdiAgentStatus();
    }

    async function vdiSendTest() {      const api = _vdiApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const txt = (document.getElementById('vdi-test-text') || {}).value || 'VDI-TEST';
      const allow = !!(document.getElementById('vdi-allow-foreground') || {}).checked;
      const out = document.getElementById('vdi-input-status');
      if (out) out.textContent = '⏳ gönderiliyor…';
      let res = null;
      try { res = await api.vdi_send_text(txt, false, allow); }
      catch (e) {
        if (out) out.textContent = '❌ ' + e.message;
        showToast('Girdi gönderilemedi: ' + e.message, 'error');
        return;
      }
      if (res && res.success) {
        if (out) out.textContent = '✅ ' + res.sent + ' karakter gönderildi (' + (res.child_cls || '?') + ')';
        showToast('⌨️ VDI’ye yazıldı: ' + txt, 'success');
      } else {
        const msg = (res && res.error) || 'Girdi gönderilemedi';
        if (out) out.textContent = '❌ ' + msg;
        showToast(msg + (msg.indexOf('ön planda') >= 0
          ? ' — “Ön plandayken de gönder” kutusunu işaretleyin.' : ''), 'error', 6000);
      }
    }
    // =================== /🖥️ VDI ARKA PLAN KÖPRÜSÜ ===================

    // Shift + sağ tık (veya panelden çağrıldığında): Saha sekmesinde o sahayı arar.
    // Saha kodu tercih edilir (Excel'deki "kod" sütunu), yoksa adın kendisi yazılır.
    // Arama sonuçlarından "IP olan en üstteki" saha (NE) satırını kendiliğinden seç.
    // Böylece kullanıcı sadece saha adına tıklar; saha bağlanır ve CANLI ALARMLARI gelir.
    function _sahaAutoSelectFirstNe() {
      const r = _sahaResults.find(x => (x.ipAddr || '').trim() && _sahaIsNe(x.name))
        || _sahaResults.find(x => _sahaIsNe(x.name))
        || _sahaResults.find(x => (x.ipAddr || '').trim());
      if (!r) { showToast('Bu metinle saha (NE) satırı bulunamadı — aramayı siz seçin.', 'error', 6000); return; }
      sahaSelectSite(r.id);
    }

    function sahaOpenFor(sahaName, autoSelect) {
      selectCategory('saha');
      _sahaAutoSelect = !!autoSelect;
      const code = (typeof stationCodeFor === 'function') ? stationCodeFor(sahaName) : '';
      const term = code || sahaName || '';
      const inp = document.getElementById('saha-site-search');
      if (inp) inp.value = term;
      const cand = document.getElementById('saha-candidates');
      if (cand) { cand.style.display = 'none'; cand.innerHTML = ''; }
      showToast('🔍 Saha: "' + term + '" Main Topology\'de aranıyor...', 'info', 2500);
      sahaSearch();
    }

    // Kademe/alan değişimini işaretlemek için: saha değişince geçmiş sıfırlanır
    function _sahaResetChangeTracking() {
      _sahaAlarmSeen = {};
      _sahaAlarmDelta = {};
      _sahaAlarmSeeded = false;
      _sahaCellSeen = {};
      _sahaCellDelta = {};
    }

    // ---- Değişim takibi: hücre KAPANDI mı, AÇILDI mı? ----
    // Alarm kaydının poll'lar arasında kararlı anahtarı (csn/occur zamanı değişebilir)
    function _sahaAlarmKey(a) {
      return [a.moi || a.name || '', a.name || '', a.firstOccurUtc || '', a.nativeMoDn || ''].join('|');
    }
    function _sahaTrackAlarmChanges(alarms) {
      const seen = {};
      const delta = {};
      (alarms || []).forEach(a => {
        const k = _sahaAlarmKey(a);
        seen[k] = !!a.cleared;
        if (!_sahaAlarmSeeded) return;              // ilk çekim: hepsi mevcut kabul edilir
        const prev = _sahaAlarmSeen[k];
        if (prev === undefined) delta[k] = 'new';
        else if (prev && !a.cleared) delta[k] = 'again';
        else if (!prev && a.cleared) delta[k] = 'cleared';
      });
      _sahaAlarmSeen = seen;
      _sahaAlarmDelta = delta;
      _sahaAlarmSeeded = true;
    }
    function _sahaAlarmDeltaCount(kind) {
      return Object.keys(_sahaAlarmDelta).filter(k => _sahaAlarmDelta[k] === kind).length;
    }

    function _sahaCellKey(c) {
      return [c.rat || '', c.cellId || '', c.cellDn || ''].join('|');
    }
    // Hücre havada mı? (kullanılabilirlik 'Normal' değilse kapanmış sayılır)
    function _sahaCellIsUp(c) {
      return String(c.availabilityStatus || '').toLowerCase().indexOf('normal') !== -1;
    }
    function _sahaTrackCellChanges(cells, site) {
      const seen = {};
      const delta = {};
      (cells || []).forEach(c => {
        const k = _sahaCellKey(c);
        seen[k] = _sahaCellIsUp(c) ? 'up' : 'down';
        const prev = _sahaCellSeen[k];
        if (prev === undefined) return;            // ilk çekimde değişim yazılmaz
        if (prev === 'up' && seen[k] === 'down') delta[k] = 'down';
        else if (prev === 'down' && seen[k] === 'up') delta[k] = 'up';
      });
      _sahaCellSeen = seen;
      _sahaCellDelta = delta;
      kilitliSyncFromCells(cells, site);   // kapattığımız hücre kapandı mı / yeniden açıldı mı?
    }

    // alarmsOnly=true → yalnız canlı alarmlar yenilenir (hücre listesi dokunulmaz)
    // viaAuto=true → çağrı oto-yenileme turundan: hata bildirimi spam'lenmez, üst üste
    //   hata olursa zamanlayıcı kendini durdurur (kullanıcı 🔄 Yenile ile geri açar).
    async function _sahaLoad(alarmsOnly, viaAuto) {
      const api = _sahaApi();
      if (!api || !_sahaSite) return;
      const btn = document.getElementById('saha-refresh-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Yenileniyor...'; }
      _sahaLoading = true;
      try {
        const res = alarmsOnly
          ? await api.topo_alarms(_sahaSite.id, _sahaSite.name || '')
          : await api.topo_site(_sahaSite.id, _sahaSite.name || '');
        if (!res || !res.success) {
          const msg = (res && res.error) || 'Saha bilgisi alınamadı.';
          const head = document.getElementById('saha-site-head');
          if (head) head.innerHTML = '❌ ' + _esc(msg);
          sahaSetConnected(false, '❌ ' + msg);
          const chromeMsg = res && res.chrome_unavailable
            ? 'Main Topology sekmesi bulunamadı — Chrome\'da açık olmalı.'
            : ('❌ ' + msg);
          if (viaAuto) {
            _sahaAutoFails++;
            if (_sahaAutoFails >= 3) {
              sahaStopAutoRefresh();
              showToast('⏸ Oto. yenileme durduruldu (' + _sahaAutoFails + ' hata): ' + chromeMsg +
                ' — 🔄 Yenile ile yeniden başlatabilirsiniz.', 'error', 9000);
            } else if (_sahaAutoFails === 1) {
              showToast('⚠️ Oto. yenileme hatası: ' + chromeMsg, 'error', 7000);
            }
          } else {
            showToast(chromeMsg, 'error', 7000);
          }
          return false;
        }
        _sahaAutoFails = 0;
        sahaSetConnected(true, '✅ Bağlı');
        const site = res.site || {};
        _sahaSite = { id: site.objId || _sahaSite.id, name: site.name || _sahaSite.name || '',
                      neNumber: site.neNumber || _sahaSite.neNumber || '' };
        _sahaTrackAlarmChanges(res.alarms || []);
        _sahaAlarms = res.alarms || [];
        if (!alarmsOnly) {
          _sahaCells = res.cells || [];
          _sahaCellsAt = Date.now();
          // Kilitli Sahalar karşılaştırması için kimlik her iki kaynaktan toplanır:
          // backend `res.site` alanını vermezse eldeki `_sahaSite` kullanılır (senkron
          // sessizce atlanmasın → "kapattığımız hücre açıldı mı?" sorusu cevapsız kalmasın).
          _sahaTrackCellChanges(_sahaCells, {
            objId: site.objId || _sahaSite.id, neNumber: site.neNumber || _sahaSite.neNumber
          });
        }
        _sahaLastRefreshAt = Date.now();
        _renderSahaSite(res, alarmsOnly);
        return true;
      } catch (e) {
        showToast('❌ İşlem hatası: ' + e.message, 'error', 6000);
        return false;
      } finally {
        _sahaLoading = false;
        if (btn) { btn.disabled = false; btn.textContent = '🔄 Yenile'; }
        sahaUpdateAutoLabel();
      }
    }

    function _sahaSevColor(sev) {
      return ({ 1: '#dc2626', 2: '#f97316', 3: '#eab308', 4: '#38bdf8' })[sev] || '#94a3b8';
    }

    // ---- Saha tabloları: sıralama · filtre · kaydırma (sabit başlık) ----
    // Kullanıcı isteği: saha sekmesindeki tablolarda kaydırma/filtreleme yoktu. Üç tablo
    // (canlı alarmlar · hücre listesi · kilitli sahalar) aynı davranışı paylaşır:
    //   • başlığa tıkla → sırala (▲/▼); aynı başlığa tekrar tıkla → ters çevir
    //   • arama kutusu → tüm sütunlarda filtre (Türkçe harf duyarlı)
    //   • sabit satır yüksekliği + dikey/yatay kaydırma, başlık yapışkan (sticky)
    const _SAHA_SORT = { alarms: null, cells: null, kilitli: null };   // {key, dir}
    const _SAHA_Q = { alarms: '', cells: '', kilitli: '' };
    let _sahaAlarmOnlyActive = false;
    const SAHA_TABLE_MAX_H = '430px';

    function sahaSortBy(table, key) {
      const cur = _SAHA_SORT[table];
      _SAHA_SORT[table] = (cur && cur.key === key) ? { key: key, dir: -cur.dir } : { key: key, dir: 1 };
      _sahaRenderTableOf(table);
    }
    function sahaFilter(table, val) {
      _SAHA_Q[table] = val || '';
      _sahaRenderTableOf(table);
    }
    function sahaFilterClear(table) {
      _SAHA_Q[table] = '';
      _SAHA_SORT[table] = null;   // başlığa tıklanmamış hâle (varsayılan sıraya) dön
      if (table === 'alarms') _sahaAlarmOnlyActive = false;
      const el = document.getElementById(table === 'kilitli' ? 'kilitli-search' : ('saha-' + table + '-q'));
      if (el) el.value = '';
      _sahaRenderTableOf(table);
    }
    function sahaAlarmOnlyActive(cb) {
      _sahaAlarmOnlyActive = !!(cb && cb.checked);
      _renderSahaAlarms();
    }
    function _sahaRenderTableOf(table) {
      if (table === 'alarms') _renderSahaAlarms();
      else if (table === 'cells') _renderSahaCells();
      else renderKilitli();
    }
    // Sıralanabilir başlık hücresi (sticky + tıkla-sırala oku).
    // `resizeKey` verilirse başlığa SÜRÜKLENEBİLİR genişlik tutamacı eklenir (hücre tablosu).
    function _sahaTh(table, key, label, style, resizeKey) {
      const s = _SAHA_SORT[table];
      const on = !!(s && s.key === key);
      const grip = resizeKey
        ? '<span onmousedown="sahaCellColResizeStart(event, \'' + resizeKey + '\')" ' +
          'onclick="event.stopPropagation()" ondblclick="event.stopPropagation(); sahaCellResetWidths()" ' +
          'title="Sürükleyerek sütun genişliğini ayarla · çift tıkla: tümünü sıfırla" ' +
          'style="display:inline-block; width:9px; height:0.9em; margin-left:5px; vertical-align:middle; ' +
          'cursor:col-resize; border-left:1px solid rgba(255,255,255,0.28);"></span>'
        : '';
      return '<th' + (resizeKey ? ' data-colkey="' + _esc(resizeKey) + '"' : '') +
        ' onclick="sahaSortBy(\'' + table + '\',\'' + key + '\')" title="Sıralamak için tıkla" ' +
        'style="padding:0.3rem 0.45rem; cursor:pointer; user-select:none; white-space:nowrap; position:sticky; ' +
        'top:0; z-index:2; background:#151b2b; color:' + (on ? '#e2e8f0' : 'var(--text-secondary)') + '; ' +
        'box-shadow:inset 0 -1px 0 rgba(255,255,255,0.12);' + (style || '') + '">' +
        _esc(label) + grip + (on ? (s.dir > 0 ? ' <span style="color:#5eead4;">▲</span>' : ' <span style="color:#5eead4;">▼</span>') : '') +
        '</th>';
    }
    // Tablo üstü filtre çubuğu (arama + isteğe bağlı ek denetim + sayaç + temizle)
    function _sahaFilterBar(table, placeholder, shown, total, extraHtml) {
      const id = table === 'kilitli' ? 'kilitli-search' : ('saha-' + table + '-q');
      const q = _SAHA_Q[table] || '';
      return '<div style="display:flex; align-items:center; gap:0.4rem; flex-wrap:wrap; margin-bottom:0.4rem;">' +
        '<input id="' + id + '" type="text" value="' + _esc(q) + '" placeholder="' + _esc(placeholder) + '" ' +
        'oninput="sahaFilter(\'' + table + '\', this.value)" ' +
        'style="flex:1; min-width:170px; background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); ' +
        'border-radius:6px; padding:0.28rem 0.55rem; color:var(--text-primary); font-size:0.78rem;" />' +
        (extraHtml || '') +
        '<span style="font-size:0.74rem; color:var(--text-secondary); white-space:nowrap;">' +
          shown + '/' + total + ' kayıt</span>' +
        '<button onclick="sahaFilterClear(\'' + table + '\')" title="Aramayı ve sıralamayı temizle" ' +
        'style="padding:0.24rem 0.55rem; border-radius:6px; cursor:pointer; font-size:0.74rem; ' +
        'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); color:var(--text-primary);">✖</button>' +
      '</div>';
    }
    // Metin karşılaştırma: sayılar sayı gibi, metinler Türkçe alfabeye göre
    function _sahaCmp(a, b) {
      if (typeof a === 'number' && typeof b === 'number') return a - b;
      return String(a).localeCompare(String(b), 'tr');
    }
    function _sahaSortRows(table, rows, valOf) {
      const s = _SAHA_SORT[table];
      if (!s || !s.key || !valOf[s.key]) return rows;
      const v = valOf[s.key];
      return rows.slice().sort((x, y) => s.dir * _sahaCmp(v(x), v(y)));
    }
    function _sahaMatch(q, parts) {
      const needle = String(q || '').trim().toLocaleLowerCase('tr-TR');
      if (!needle) return true;
      return String(parts.filter(Boolean).join(' ')).toLocaleLowerCase('tr-TR').indexOf(needle) !== -1;
    }

    // ---- Canlı alarm tablosu (sırala · filtrele · kaydır) ----
    const _SAHA_ALARM_COLS = [
      { key: 'status',   label: 'Durum',    val: a => (a.cleared ? 1 : 0) },
      { key: 'severity', label: 'Önem',     val: a => Number(a.severity || 9) },
      { key: 'name',     label: 'Alarm',    val: a => String(a.name || '').toLocaleLowerCase('tr-TR') },
      { key: 'first',    label: 'İlk Oluş', val: a => String(a.firstOccurUtc || '') },
      { key: 'latest',   label: 'Son Oluş', val: a => String(a.latestOccurUtc || '') },
      { key: 'clear',    label: 'Clear',    val: a => String(a.clearUtc || '~') },
      { key: 'ack',      label: 'Ack',      val: a => String(a.ackUser || '~') },
      { key: 'count',    label: 'Adet',     val: a => Number(a.count || 1) },
      { key: 'moi',      label: 'Konum',    val: a => String(a.moi || '') }
    ];

    function _renderSahaAlarms() {
      const aw = document.getElementById('saha-alarms');
      if (!aw) return;
      if (!_sahaAlarms.length) {
        aw.innerHTML = '<div style="font-size:0.8rem; color:var(--text-secondary); padding:0.4rem 0;">Bu sahada canlı alarm kaydı yok.</div>';
        return;
      }
      const q = _SAHA_Q.alarms;
      let rows = _sahaAlarms.filter(a => !_sahaAlarmOnlyActive || !a.cleared);
      if (String(q || '').trim()) {
        rows = rows.filter(a => _sahaMatch(q, [a.name, a.severityLabel, a.moi, a.nativeMoDn, a.meName,
          a.firstOccurUtc, a.latestOccurUtc, a.clearUtc, a.clearUser, a.ackUser]));
      }
      if (_SAHA_SORT.alarms && _SAHA_SORT.alarms.key) {
        const valOf = {};
        _SAHA_ALARM_COLS.forEach(c => { valOf[c.key] = c.val; });
        rows = _sahaSortRows('alarms', rows, valOf);
      } else {
        // Varsayılan: aktifler üstte, en son oluşan önce
        rows = rows.slice().sort((a, b) => (a.cleared ? 1 : 0) - (b.cleared ? 1 : 0)
          || String(b.latestOccurUtc || '').localeCompare(String(a.latestOccurUtc || '')));
      }
      const activeCount = _sahaAlarms.filter(a => !a.cleared).length;
      const extra = '<label style="display:flex; align-items:center; gap:0.3rem; font-size:0.74rem; color:var(--text-secondary); white-space:nowrap;">' +
        '<input type="checkbox" ' + (_sahaAlarmOnlyActive ? 'checked' : '') +
        ' onchange="sahaAlarmOnlyActive(this)" /> yalnız aktif (' + activeCount + ')</label>';
      const head = _SAHA_ALARM_COLS.map(c => _sahaTh('alarms', c.key, c.label)).join('');
      aw.innerHTML = _sahaFilterBar('alarms', 'Alarm adı / önem / konum / zaman / kullanıcı ara',
          rows.length, _sahaAlarms.length, extra) +
        '<div style="max-height:' + SAHA_TABLE_MAX_H + '; overflow:auto; border:1px solid rgba(255,255,255,0.08); border-radius:8px;">' +
        '<table style="width:100%; border-collapse:separate; border-spacing:0; font-size:0.78rem; background:rgba(0,0,0,0.15);">' +
        '<thead><tr style="text-align:left;">' + head + '</tr></thead><tbody>' +
        (rows.length ? rows.map(a => {
          const bg = a.cleared ? 'rgba(16,185,129,0.12)' : 'rgba(239,68,68,0.14)';
          const bc = a.cleared ? 'rgba(16,185,129,0.35)' : 'rgba(239,68,68,0.35)';
          const d = _sahaAlarmDelta[_sahaAlarmKey(a)] || '';
          const dTxt = d === 'new' ? ' <span style="color:#fbbf24;">🆕 yeni</span>'
            : d === 'cleared' ? ' <span style="color:#6ee7b7;">✅ yeni clear</span>'
            : d === 'again' ? ' <span style="color:#fbbf24;">🔁 tekrar</span>' : '';
          const dEdge = d ? '; box-shadow:inset 3px 0 0 ' + (d === 'cleared' ? '#10b981' : '#fbbf24') : '';
          return '<tr style="background:' + bg + '; border-bottom:1px solid ' + bc + dEdge + ';">' +
            '<td style="padding:0.3rem 0.45rem; font-weight:700; color:' + (a.cleared ? '#6ee7b7' : '#fca5a5') + '; white-space:nowrap;">' +
              (a.cleared ? '🟢 CLEAR' : '🔴 AKTİF') + dTxt + '</td>' +
            '<td style="padding:0.3rem 0.45rem; font-weight:700; color:' + _sahaSevColor(a.severity) + ';">' + _esc(a.severityLabel) + '</td>' +
            '<td style="padding:0.3rem 0.45rem;">' + _esc(a.name) + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(a.firstOccurUtc || '-') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(a.latestOccurUtc || '-') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(a.clearUtc || '-') + (a.clearUser ? ' · ' + _esc(a.clearUser) : '') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(a.ackUser || '-') + '</td>' +
            '<td style="padding:0.3rem 0.45rem;">' + _esc(String(a.count || 1)) + '</td>' +
            '<td style="padding:0.3rem 0.45rem; max-width:320px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' + _esc(a.moi || '') + '">' + _esc(a.moi || '-') + '</td>' +
          '</tr>';
        }).join('') : '<tr><td colspan="9" style="padding:0.6rem; color:var(--text-secondary);">Filtreye uyan alarm yok.</td></tr>') +
        '</tbody></table></div>';
    }

    function _renderSahaSite(res, alarmsOnly) {
      const site = res.site || {};
      const active = _sahaAlarms.filter(a => !a.cleared);
      const cleared = _sahaAlarms.filter(a => a.cleared);
      const wrap = document.getElementById('saha-site-wrap');
      if (wrap) wrap.style.display = '';
      const rb = document.getElementById('saha-refresh-btn');
      if (rb) rb.style.display = '';

      const head = document.getElementById('saha-site-head');
      if (head) {
        head.innerHTML =
          '<div style="display:flex; align-items:center; gap:0.5rem; flex-wrap:wrap;">' +
            '<strong style="color:#5eead4; font-size:0.95rem;">' + _esc(site.name || '') + '</strong>' +
            (site.nativeNe ? '<span style="font-size:0.72rem; padding:0.12rem 0.45rem; border-radius:10px; background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.12);">' + _esc(site.nativeNe) + '</span>' : '') +
            (site.rruCount ? '<span style="font-size:0.72rem; color:var(--text-secondary);">' + site.rruCount + ' RRU</span>' : '') +
            '<span style="font-size:0.75rem; font-weight:700; color:' + (active.length ? '#fca5a5' : '#6ee7b7') + ';">' +
              (active.length ? '🔴 ' + active.length + ' aktif alarm' : '✅ aktif alarm yok') + '</span>' +
            (cleared.length ? '<span style="font-size:0.75rem; font-weight:700; color:#6ee7b7;">🟢 ' + cleared.length + ' clear</span>' : '') +
          '</div>';
      }

      const sum = document.getElementById('saha-alarm-summary');
      if (sum) {
        sum.innerHTML = res.alarmError
          ? '⚠️ ' + _esc(res.alarmError)
          : ('Toplam ' + _sahaAlarms.length + ' kayıt · ' + active.length + ' aktif · ' + cleared.length + ' clear');
      }

      // Son yenilemeden beri NE DEĞİŞTİ? (hücre kapandı → yeni alarm, açıldı → yeni clear)
      const chg = document.getElementById('saha-alarm-changes');
      if (chg) {
        const newN = _sahaAlarmDeltaCount('new');
        const clrN = _sahaAlarmDeltaCount('cleared');
        const agN = _sahaAlarmDeltaCount('again');
        const parts = [];
        if (newN) parts.push('🆕 ' + newN + ' yeni');
        if (clrN) parts.push('✅ ' + clrN + ' yeni clear');
        if (agN) parts.push('🔁 ' + agN + ' tekrar aktif');
        chg.textContent = parts.length ? '· ' + parts.join(' · ') + ' (son yenilemeden beri)' : '';
        chg.style.color = newN ? '#fbbf24' : '#6ee7b7';
      }

      _renderSahaAlarms();   // alarm tablosu: sırala · filtrele · kaydır (sabit başlık)

      _sahaCellsNoteBase = (res.refreshFreq ? 'oto. yenileme: ' + res.refreshFreq + ' sn' : '') +
        (alarmsOnly ? (res.refreshFreq ? ' · ' : '') + '(hücre listesi önceki çekimden)' : '');
      const note = document.getElementById('saha-cells-note');
      if (note) note.textContent = _sahaCellsNoteBase;
      const cc = document.getElementById('saha-cells-count');
      if (cc) cc.textContent = String(_sahaCells.length);
      if (!alarmsOnly) _renderSahaCells();

      // Rozet: toplam alarm sayısı (aktif varsa kırmızı)
      const badge = document.getElementById('badge-saha');
      if (badge) {
        badge.textContent = String(_sahaAlarms.length);
        badge.style.background = active.length ? '#dc2626' : '#10b981';
      }
    }

    // ---- Hücre kademeleri (800/900/1800/2100/2600/5G/Diğer) ----
    // Hücre id'sinin onlar basamağı frekans katmanıdır (backend `_topo_cell_band`).
    // Canlı `LST CELL` ile doğrulandı (A3776/A2993/A3010):
    //   1→800(b20) · 7→900(b8) · 3→1800(b3) · 8→2100(b1) · 5→2600(b7) · NR→5G.
    // 61'li hücreler (b28/700) + GSM/UMTS → "Diğer". "Hepsi" tüm hücreleri gösterir.
    const _SAHA_BANDS = [
      { key: '800',   label: '800',   color: '#f472b6', title: '800 MHz (band 20)' },
      { key: '900',   label: '900',   color: '#a78bfa', title: '900 MHz (band 8) — 71,72,73…' },
      { key: '1800',  label: '1800',  color: '#fbbf24', title: '1800 MHz (band 3) — 31,32,33…' },
      { key: '2100',  label: '2100',  color: '#fb923c', title: '2100 MHz (band 1) — 81,82,83…' },
      { key: '2600',  label: '2600',  color: '#38bdf8', title: '2600 MHz (band 7) — 51,52,53…' },
      { key: '5g',    label: '5G',    color: '#34d399', title: '5G (NR)' },
      { key: 'diger', label: 'Diğer', color: '#94a3b8', title: 'Diğer (700 MHz · GSM · UMTS)' }
    ];

    // Hücre tablosu sütunları (başlık tıklanınca bu değerlere göre sıralanır)
    const _SAHA_CELL_COLS = [
      { key: 'band',         label: 'Kademe' },
      { key: 'rat',          label: 'RAT' },
      { key: 'cellId',       label: 'Cell ID' },
      { key: 'name',         label: 'Cell Name' },
      { key: 'baseStation',  label: 'Base Station' },
      { key: 'admin',        label: 'Admin' },
      { key: 'activation',   label: 'Activation' },
      { key: 'operating',    label: 'Operating' },
      { key: 'availability', label: 'Availability' },
      { key: 'information',  label: 'Bilgi' },
      { key: 'locklist',     label: '🔒 Liste' }
    ];
    const _sahaTr = v => String(v == null ? '' : v).toLocaleLowerCase('tr-TR');
    let _sahaShownCells = [];   // hücre tablosunda O AN görünen satırlar (satır düğmeleri indeksle çalışır)
    const _SAHA_CELL_VAL = {
      band: c => { const i = _SAHA_BANDS.findIndex(b => b.key === (c.band || 'diger')); return i < 0 ? 99 : i; },
      rat: c => _sahaTr(c.rat),
      cellId: c => /^\d+$/.test(String(c.cellId || '')) ? parseInt(c.cellId, 10) : 1e9,
      name: c => _sahaTr(c.name),
      baseStation: c => _sahaTr(c.baseStation),
      admin: c => _sahaTr(c.adminStatus),
      activation: c => _sahaTr(c.activationStatus),
      operating: c => _sahaTr(c.operatingStatus),
      availability: c => _sahaTr(c.availabilityStatus),
      information: c => _sahaTr(c.information),
      // 🔒 Liste: 0 = kaydı var (hâlâ kapalı) · 1 = kayıtlı ama açıldı/başarısız · 2 = kayıt yok
      locklist: c => {
        const e = _kilitliEntryForCell(c);
        if (!e) return 2;
        return _kilitliStateOf(e) === 'closed' ? 0 : 1;
      }
    };

    function _sahaBandMeta(key) {
      return _SAHA_BANDS.find(b => b.key === key) ||
        { key: 'diger', label: 'Diğer', color: '#94a3b8', title: '' };
    }

    // Kademe rozetine tıklama: aynı kademe tekrar tıklanırsa (ya da "Hepsi") filtre kalkar.
    function sahaSetBandFilter(key) {
      _sahaBandFilter = (_sahaBandFilter === key || key === 'hepsi') ? null : key;
      _renderSahaCells();
    }

    function _sahaBandChip(key, label, count, color, title) {
      const active = (_sahaBandFilter === key) || (key === 'hepsi' && !_sahaBandFilter);
      return '<button onclick="sahaSetBandFilter(\'' + key + '\')" title="' + _esc(title || '') + '" ' +
        'style="padding:0.22rem 0.6rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:600; white-space:nowrap; ' +
        'background:' + (active ? 'rgba(255,255,255,0.16)' : 'rgba(255,255,255,0.04)') + '; ' +
        'border:1px solid ' + (active ? color : 'rgba(255,255,255,0.14)') + '; color:' + color + ';">' +
        _esc(label) + ' <strong style="color:' + (active ? '#fff' : color) + ';">' + count + '</strong></button>';
    }

    // Hücre tablosundaki "🔒 Liste" sütunu: SALT OKUNUR durum etiketi (cell bazlı ekleme kaldırıldı).
    // Kullanıcı isteği: "listeye cell bazlı eklemek yerine direk saha ekleyelim" → ekleme artık
    // chips satırındaki tek "🔒 Sahayı listeye ekle" düğmesiyle SAHA bazında yapılır.
    function _sahaCellLockCell(c, rowIdx) {
      const e = _kilitliEntryForCell(c);
      if (!e) {
        return '<span style="font-size:0.72rem; color:var(--text-secondary);" ' +
          'title="Bu hücrenin 🔒 Kilitli Sahalar kaydı yok. Kayıt eklemek için üstteki 🔒 Sahayı listeye ekle düğmesini kullanın.">—</span>';
      }
      const st = _kilitliStateOf(e);
      const col = st === 'closed' ? '#fca5a5' : st === 'reopened' ? '#6ee7b7' : '#fbbf24';
      const tip = 'Kayıtlı: ' + _kilitliStateLabel(e) + (e.origin === 'manual' ? ' · 🖐 elle eklendi' : ' · bizim DEA komutumuz') +
        (e.site ? ' · ' + e.site : '') + ' · ' + _kilitliTime(e.ts) + (e.note ? ' · not: ' + e.note : '');
      return '<span title="' + _esc(tip) + '" style="font-size:0.72rem; font-weight:700; color:' + col + ';">' +
        (e.origin === 'manual' ? '🖐' : '🔒') + ' ' + _esc(_kilitliStateShort(st)) + '</span>';
    }

    // ---- Deaktive düğmesi: 3 KADEMELİ ----
    // Sol: ANA KATMANLAR (800/1800/2600) · Orta: 5G (NR hücreleri) · Sağ: HEPSİ.
    // 900/2100/700/GSM gibi "tanımlanmamış" kademeler YALNIZ "Hepsi" ile kapatılır.
    // Gruplar o sahada VAR OLAN kademelerden kurulur — her sahada tüm teknolojiler yok;
    // hücresi olmayan grup pasif (gri) görünür ve tıklanamaz.
    const _DEA_MAIN_BANDS = ['800', '1800', '2600'];
    function _deaIsMain(c) { return _DEA_MAIN_BANDS.indexOf(c.band || 'diger') !== -1; }
    // 5G = NR hücreleri: RAT'ında "NR" geçenler (kademe rozeti 5G olanlar)
    function _deaIsNr(c) {
      const rat = String(c.rat || '').toUpperCase();
      return rat.indexOf('NR') !== -1 || (c.band || '') === '5g';
    }
    function _deaGroupCells(kind, cells) {
      const src = cells || _sahaShownCells || [];
      if (kind === 'main') return src.filter(_deaIsMain);
      if (kind === 'nr') return src.filter(_deaIsNr);
      return src.slice();
    }
    // Kısa cell id listesi (tooltip/kapsam yazısı için): "61, 71 …"
    function _deaIdsLabel(cells, max) {
      const lim = max || 6;
      const ids = (cells || []).slice(0, lim).map(c => String(c.cellId));
      return ids.join(', ') + ((cells || []).length > lim ? ' …' : '');
    }
    // Grupta gerçekten bulunan kademeler (rozet sırasıyla): "1800/2600", "5G/900"…
    function _deaBandsLabel(cells) {
      const order = {};
      _SAHA_BANDS.forEach((b, i) => { order[b.key] = i; });
      const seen = {};
      (cells || []).forEach(c => { seen[c.band || 'diger'] = 1; });
      return Object.keys(seen).sort((a, b) => order[a] - order[b])
        .map(k => _sahaBandMeta(k).label).join('/');
    }
    // Kullanıcı isteği: "deaktif butonu bi tık küçülsün" → daha kompakt segment düğmesi.
    function _deaSegHtml(kind, label, n, radius, tint, tip) {
      const en = n > 0;
      return '<button ' + (en ? '' : 'disabled ') +
        'onclick="sahaDeactivateGroup(\'' + kind + '\')" title="' + _esc(tip) + '" ' +
        'style="padding:0.28rem 0.6rem; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
        'border-radius:' + radius + '; background:' + (en ? tint : 'rgba(255,255,255,0.05)') + '; ' +
        'border:1px solid ' + (en ? 'rgba(239,68,68,0.55)' : 'rgba(255,255,255,0.14)') + '; ' +
        'color:' + (en ? '#fecaca' : '#64748b') + '; cursor:' + (en ? 'pointer' : 'not-allowed') + ';">' +
        _esc(label) + ' <span style="opacity:0.85;">(' + n + ')</span></button>';
    }
    function _deaSegmentGroup(cells) {
      const src = cells || _sahaShownCells || [];
      if (!src.length) return '';
      const main = _deaGroupCells('main', src);
      const nr = _deaGroupCells('nr', src);
      const narrowed = !!(_sahaBandFilter || String(_SAHA_Q.cells || '').trim());
      const scope = narrowed ? ' (yalnız filtreye uyan hücreler)' : '';
      const segs = [
        { kind: 'main', n: main.length, label: '🔒 ' + (_deaBandsLabel(main) || '800/1800/2600'),
          tip: '1. ADIM — ANA KATMANLAR (800/1800/2600). Bu sahada: ' + (_deaBandsLabel(main) || 'bu katmanlarda hücre yok') +
               '.' + scope + ' Yalnız bu gruptaki hücreler kapatılır (LTE: DEA CELL).' },
        { kind: 'nr', n: nr.length, label: '🔒 5G (NR)',
          tip: '2. ADIM — 5G: RAT\'ında NR geçen hücreler. Bu sahada: ' + (_deaIdsLabel(nr, 8) || 'NR hücresi yok') +
               '.' + scope + ' Komut: DEA NRCELL: NRCELLID=<id>;' },
        { kind: 'all', n: src.length, label: '🔒 Hepsi',
          tip: '3. ADIM — HEPSİ: bu sahadaki görünen tüm hücreler (' + src.length + ')' + scope +
               '. 900/2100/700/GSM dahil tanımlanmamış kademeler de kapanır.' }
      ];
      const tints = ['rgba(239,68,68,0.14)', 'rgba(239,68,68,0.18)', 'rgba(239,68,68,0.24)'];
      let html = '<div style="display:flex; align-items:stretch;">';
      segs.forEach((s, i) => {
        const radius = i === 0 ? '12px 0 0 12px' : (i === segs.length - 1 ? '0 12px 12px 0' : '0');
        html += _deaSegHtml(s.kind, s.label, s.n, radius, tints[i], s.tip);
      });
      return html + '</div>';
    }
    // Onay pencerelerinde/yazılarda görünen kapsam metni
    function _deaScopeText(kind) {
      const narrowed = !!(_sahaBandFilter || String(_SAHA_Q.cells || '').trim());
      if (kind === 'all') return narrowed ? 'filtredeki tüm hücreler' : 'tüm hücreler';
      const cells = _deaGroupCells(kind);
      if (kind === 'nr') return '5G (NR): ' + (_deaIdsLabel(cells) || '-');
      return 'ana katmanlar: ' + (_deaBandsLabel(cells) || '-');
    }
    function sahaDeactivateGroup(kind) {
      const cells = _deaGroupCells(kind);
      if (!cells.length) { showToast('Bu grupta hücre yok.', 'error', 4000); return; }
      sahaDeactivateClick(cells, _deaScopeText(kind), false);
    }

    // ---- Hücre seçimi (satır kutuları) ----
    // Seçim anahtarı `_sahaCellKey` (rat|cellId|cellDn) olduğu için sıralama, filtre ve
    // oto-yenileme seçimi BOZMAZ; saha değişince seçim sıfırlanır.
    let _sahaCellSel = {};                                    // { 'rat|cellId|cellDn': true }
    function _sahaSelectedCells() {
      return _sahaCells.filter(c => _sahaCellSel[_sahaCellKey(c)]);
    }
    function sahaCellToggleSel(key) {
      if (_sahaCellSel[key]) delete _sahaCellSel[key]; else _sahaCellSel[key] = true;
      _renderSahaCells();
    }
    function sahaCellToggleSelIdx(i) {
      const c = (_sahaShownCells || [])[i];
      if (c) sahaCellToggleSel(_sahaCellKey(c));
    }
    // Satıra tıklama da seçer; düğme/kutuya dokunmaz ve metin seçiliyken (kopyalama) karışmaz.
    function sahaCellRowClickIdx(ev, i) {
      const t = ev && ev.target;
      if (t && (t.tagName === 'BUTTON' || t.tagName === 'INPUT' || t.tagName === 'A' ||
                (t.closest && t.closest('button, input, a')))) return;
      try {
        const sel = window.getSelection && window.getSelection();
        if (sel && String(sel.toString() || '').length) return;   // metin seçiyorsa dokunma
      } catch (e) {}
      sahaCellToggleSelIdx(i);
    }
    // Görünen (filtrelenmiş) hücreleri topluca seç / seçimi bırak
    function sahaCellSelectShown(on) {
      (_sahaShownCells || []).forEach(c => {
        const k = _sahaCellKey(c);
        if (on) _sahaCellSel[k] = true; else delete _sahaCellSel[k];
      });
      _renderSahaCells();
    }
    function sahaCellClearSel() { _sahaCellSel = {}; _renderSahaCells(); }
    // Seçilen hücreler için toplu işler
    function sahaDeactivateSelected() {
      const sel = _sahaSelectedCells();
      if (!sel.length) { showToast('Önce hücre seçin.', 'error', 4000); return; }
      sahaDeactivateClick(sel, 'seçili ' + sel.length + ' hücre', true);
    }
    function kilitliManualShowSelected() {
      const sel = _sahaSelectedCells();
      if (!sel.length) { showToast('Önce hücre seçin.', 'error', 4000); return; }
      kilitliManualShow(sel);
    }

    // ===== Hücre tablosu düzeni: sütun genişliği (sürükle) + satır yüksekliği =====
    // Kullanıcı isteği: "cellleri gördüğümüz ekranda satır sütun uzunluklarını ayarlanabilir yap".
    // Genişlikler ve satır yüksekliği `localStorage`'ta saklanır (açılışta geri yüklenir).
    const SAHA_CELL_WIDTHS_KEY = 'userSahaCellWidths';
    const SAHA_CELL_ROWKEY = 'userSahaCellRowPad';
    let _sahaCellWidths = {};     // { 'cellId': 120, … }  → yalnız ayarlananlar
    let _sahaCellRowPad = 1;      // 0 sıkışık · 1 normal · 2 geniş
    const _SAHA_ROW_PADS = ['0.14rem 0.45rem', '0.3rem 0.45rem', '0.5rem 0.45rem'];
    let _sahaColDrag = null;

    function sahaCellLoadLayout() {
      try {
        const w = JSON.parse(localStorage.getItem(SAHA_CELL_WIDTHS_KEY) || '{}');
        _sahaCellWidths = (w && typeof w === 'object') ? w : {};
      } catch (e) { _sahaCellWidths = {}; }
      try {
        const p = parseInt(localStorage.getItem(SAHA_CELL_ROWKEY), 10);
        _sahaCellRowPad = (p === 0 || p === 2) ? p : 1;
      } catch (e) { _sahaCellRowPad = 1; }
    }
    function sahaCellSaveWidths() { try { localStorage.setItem(SAHA_CELL_WIDTHS_KEY, JSON.stringify(_sahaCellWidths)); } catch (e) {} }
    function sahaCellSaveRowPad() { try { localStorage.setItem(SAHA_CELL_ROWKEY, String(_sahaCellRowPad)); } catch (e) {} }
    function sahaCellTdPad() { return _SAHA_ROW_PADS[_sahaCellRowPad] || _SAHA_ROW_PADS[1]; }
    function sahaCellSetRowPad(v) {
      const p = parseInt(v, 10);
      _sahaCellRowPad = (p === 0 || p === 2) ? p : 1;
      sahaCellSaveRowPad();
      _renderSahaCells();
    }
    function sahaCellResetWidths() {
      _sahaCellWidths = {};
      sahaCellSaveWidths();
      _renderSahaCells();
      showToast('↔ Sütun genişlikleri sıfırlandı.', 'info', 2500);
    }
    // <colgroup>: ayarlanan genişlikler uygulanır (ayarlanmayan sütun içeriğe göre otomatik)
    function sahaCellColgroup() {
      return '<colgroup><col style="width:28px;">' +
        _SAHA_CELL_COLS.map(c => '<col data-col="' + c.key + '"' +
          (_sahaCellWidths[c.key] ? ' style="width:' + parseInt(_sahaCellWidths[c.key], 10) + 'px;"' : '') + '>').join('') +
        '</colgroup>';
    }
    function _sahaCellLayoutControls() {
      const labels = ['Sıkışık', 'Normal', 'Geniş'];
      let opts = '';
      labels.forEach((lbl, i) => { opts += '<option value="' + i + '"' + (i === _sahaCellRowPad ? ' selected' : '') + '>' + lbl + '</option>'; });
      return '<span style="display:inline-flex; align-items:center; gap:0.3rem; font-size:0.72rem; color:var(--text-secondary); white-space:nowrap;">' +
          '↕ Satır <select onchange="sahaCellSetRowPad(this.value)" title="Hücre tablosunda satır yüksekliği" ' +
          'style="background:#1e1e2e; border:1px solid rgba(255,255,255,0.15); color:var(--text-primary); border-radius:6px; padding:0.1rem 0.3rem; font-size:0.72rem;">' +
          opts + '</select></span>' +
        '<button onclick="sahaCellResetWidths()" title="Sütun genişliklerini varsayılana döndür (başlıktaki tutamacı sürükleyerek genişlik ayarlanır)" ' +
          'style="padding:0.2rem 0.55rem; border-radius:10px; cursor:pointer; font-size:0.72rem; font-weight:700; white-space:nowrap; ' +
          'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.18); color:var(--text-primary);">↔ Genişlik: sıfırla</button>';
    }
    // Sütun genişliği sürükleme (başlıktaki tutamaçtan başlar)
    function sahaCellColResizeStart(ev, key) {
      ev.preventDefault();
      ev.stopPropagation();
      const table = document.querySelector('#saha-cells table');
      const col = table ? table.querySelector('colgroup col[data-col="' + key + '"]') : null;
      if (!col) return;
      // DİKKAT: `<col>` bir kutu üretmez → getBoundingClientRect() 0 döner. Bu yüzden
      // başlangıç genişliği başlık hücresinden (th) ölçülür (gerçek hata: sürükleme sıçrıyordu).
      const th = table.querySelector('thead th[data-colkey="' + key + '"]');
      const startW = Math.max(40, Math.round(th ? th.offsetWidth : 120));
      _sahaColDrag = { key: key, col: col, startX: ev.clientX, startW: startW };
      document.body.style.cursor = 'col-resize';
      document.addEventListener('mousemove', sahaCellColResizeMove);
      document.addEventListener('mouseup', sahaCellColResizeEnd);
    }
    function sahaCellColResizeMove(ev) {
      if (!_sahaColDrag) return;
      const w = Math.max(40, Math.round(_sahaColDrag.startW + (ev.clientX - _sahaColDrag.startX)));
      _sahaColDrag.col.style.width = w + 'px';
    }
    function sahaCellColResizeEnd() {
      if (!_sahaColDrag) return;
      document.removeEventListener('mousemove', sahaCellColResizeMove);
      document.removeEventListener('mouseup', sahaCellColResizeEnd);
      document.body.style.cursor = '';
      const w = parseInt(_sahaColDrag.col.style.width, 10);
      if (w) { _sahaCellWidths[_sahaColDrag.key] = w; sahaCellSaveWidths(); }
      _sahaColDrag = null;
    }

    function _renderSahaCells() {
      const cw = document.getElementById('saha-cells');
      if (!cw) return;
      if (!_sahaCells.length) {
        cw.innerHTML = '<div style="font-size:0.8rem; color:var(--text-secondary); padding:0.4rem 0;">Hücre bilgisi yok.</div>';
        return;
      }
      const counts = {};
      _sahaCells.forEach(c => { const b = c.band || 'diger'; counts[b] = (counts[b] || 0) + 1; });
      let chips = '<div style="display:flex; gap:0.35rem; flex-wrap:wrap; align-items:center; margin-bottom:0.45rem;">' +
        '<span style="font-size:0.72rem; color:var(--text-secondary);">Kademe:</span>';
      _SAHA_BANDS.forEach(b => { chips += _sahaBandChip(b.key, b.label, counts[b.key] || 0, b.color, b.title); });
      chips += _sahaBandChip('hepsi', 'Hepsi', _sahaCells.length, '#e2e8f0', 'Tüm hücreler');
      chips += '<span style="flex:1;"></span>';
      // Kullanıcı isteği: "listeye cell bazlı eklemek yerine direk saha ekleyelim" → tek düğme
      // sahanın KAPALI hücrelerini (başka kullanıcı kapatmış olabilir) topluca listeye yazar.
      const closedN = (_sahaCells || []).filter(_sahaCellLooksClosed).length;
      if (closedN) {
        chips += '<button onclick="kilitliAddSite()" ' +
          'title="Bu SAHANIN kapalı görünen ' + closedN + ' hücresini tek tıkla 🔒 Kilitli Sahalar listesine yaz. ' +
          'Sahadaki hücreye dokunulmaz (kim kapattı/not alanı istenirse doldurulur)." ' +
          'style="padding:0.24rem 0.7rem; border-radius:12px; cursor:pointer; font-size:0.75rem; font-weight:700; white-space:nowrap; ' +
          'background:rgba(249,115,22,0.16); border:1px solid rgba(249,115,22,0.5); color:#fdba74;">' +
          '🔒 Sahayı listeye ekle (' + closedN + ')</button>';
      }
      // 3 kademeli deaktive düğmesi (kademe/arama filtresinden sonra, GÖRÜNEN hücreler üzerinde)
      let shown = _sahaBandFilter
        ? _sahaCells.filter(c => (c.band || 'diger') === _sahaBandFilter)
        : _sahaCells.slice();
      if (String(_SAHA_Q.cells || '').trim()) {
        shown = shown.filter(c => _sahaMatch(_SAHA_Q.cells, [_sahaBandMeta(c.band || 'diger').label, c.rat,
          c.cellId, c.name, c.baseStation, c.adminStatus, c.activationStatus, c.operatingStatus,
          c.availabilityStatus, c.information]));
      }
      shown = _sahaSortRows('cells', shown, _SAHA_CELL_VAL);
      _sahaShownCells = shown;
      chips += _sahaCellLayoutControls();
      chips += _deaSegmentGroup(shown) + '</div>';
      // Seçim çubuğu: satır kutularıyla seçilen hücreler için toplu işler (sahada seçim yoksa görünmez)
      let selBar = '';
      const selCells = _sahaSelectedCells();
      if (selCells.length) {
        const selIds = selCells.slice(0, 16).map(c => String(c.cellId)).join(', ');
        selBar = '<div style="display:flex; gap:0.45rem; flex-wrap:wrap; align-items:center; margin-bottom:0.4rem; ' +
          'padding:0.3rem 0.55rem; border-radius:8px; background:rgba(56,189,248,0.10); border:1px solid rgba(56,189,248,0.35);">' +
          '<span style="font-size:0.78rem; font-weight:700; color:#7dd3fc; white-space:nowrap;">☑ ' + selCells.length + ' hücre seçili</span>' +
          '<span style="font-size:0.72rem; color:var(--text-secondary); max-width:300px; overflow:hidden; text-overflow:ellipsis; ' +
            'white-space:nowrap;" title="Seçili hücreler: ' + _esc(selIds) + '">' + _esc(selIds) + (selCells.length > 16 ? ' …' : '') + '</span>' +
          '<span style="flex:1;"></span>' +
          '<button onclick="sahaDeactivateSelected()" ' +
            'title="YALNIZ seçili hücreleri MML ile deaktive eder (LTE: DEA CELL · NR: DEA NRCELL). Önce ön kontrol, sonra onay." ' +
            'style="padding:0.22rem 0.65rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
            'background:rgba(239,68,68,0.16); border:1px solid rgba(239,68,68,0.45); color:#fca5a5;">' +
            '🔒 Seçilenleri Deaktive Et (' + selCells.length + ')</button>' +
          '<button onclick="sahaActivateSelected()" ' +
            'title="YALNIZ seçili hücreleri MML ile yeniden AKTİVE eder (LTE: ACT CELL · NR: ACT NRCELL). Önce ön kontrol, sonra onay. Kapalı görünenler açılır; Kilitli Sahalar kaydı “yeniden açıldı” olur." ' +
            'style="padding:0.22rem 0.65rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
            'background:rgba(16,185,129,0.16); border:1px solid rgba(16,185,129,0.45); color:#6ee7b7;">' +
            '🟢 Seçilenleri Aktive Et (' + selCells.length + ')</button>' +
          '<button onclick="kilitliManualShowSelected()" ' +
            'title="Seçili hücreleri 🔒 Kilitli Sahalar listesine elle ekle (başka kullanıcı kapatmış olabilir) — sahada bir şey değişmez." ' +
            'style="padding:0.22rem 0.65rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
            'background:rgba(249,115,22,0.16); border:1px solid rgba(249,115,22,0.5); color:#fdba74;">' +
            '🖐 Seçilenleri listeye ekle</button>' +
          '<button onclick="sahaCellSelectShown(true)" title="Filtrede görünen tüm hücreleri seç" ' +
            'style="padding:0.22rem 0.65rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
            'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.18); color:var(--text-primary);">Görünenleri seç</button>' +
          '<button onclick="sahaCellClearSel()" title="Seçimi temizle" ' +
            'style="padding:0.22rem 0.65rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
            'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.18); color:var(--text-primary);">✖ Seçimi temizle</button>' +
          '</div>';
      }
      // Her başlıkta sürüklenebilir genişlik tutamacı (resizeKey = sütun anahtarı)
      const head = _SAHA_CELL_COLS.map(c => _sahaTh('cells', c.key, c.label, '', c.key)).join('');
      // Sol başlık hücresi: görünenlerin tümünü seç (durum çizimden sonra JS ile kurulur).
      // DİKKAT: sticky olmalı — aksi halde tablo kaydırılınca sabit başlıkların ALTINDA kalır
      // ve tıklama diğer başlık hücrelerine gider (gerçek hata: kutu hiç çalışmıyordu).
      const selAllTh = '<th style="padding:0.3rem 0.4rem; width:1px; position:sticky; top:0; z-index:3; ' +
        'background:#151b2b; box-shadow:inset 0 -1px 0 rgba(255,255,255,0.12);" ' +
        'title="Görünen hücrelerin tümünü seç / seçimi bırak">' +
        '<input type="checkbox" id="saha-cells-selall" onclick="sahaCellSelectShown(this.checked)" ' +
        'style="cursor:pointer; margin:0; vertical-align:middle;"></th>';
      cw.innerHTML = chips + selBar + _sahaFilterBar('cells', 'Cell ID / ad / RAT / durum / kademe ara',
          shown.length, _sahaCells.length) +
        '<div style="max-height:' + SAHA_TABLE_MAX_H + '; overflow:auto; border:1px solid rgba(255,255,255,0.08); border-radius:8px;">' +
        // `width:max-content; min-width:100%`: başlık/satır metinleri kırpılmaz (tablo içeriğe göre
        // büyür, gerekirse yatay kaydırılır); ayarlanan sütun genişlikleri yine uygulanır.
        '<table style="width:max-content; min-width:100%; border-collapse:separate; border-spacing:0; font-size:0.78rem; background:rgba(0,0,0,0.15);">' +
        sahaCellColgroup() +
        '<thead><tr style="text-align:left;">' + selAllTh + head + '</tr></thead><tbody>' +
        (shown.length ? shown.map((c, rowIdx) => {
          const pad = sahaCellTdPad();   // satır yüksekliği ayarı (Sıkışık/Normal/Geniş)
          const okCell = _sahaCellIsUp(c);
          const bm = _sahaBandMeta(c.band || 'diger');
          // Kapanan/açılan hücre satırı işaretlenir (oto-yenileme karşılaştırması)
          const d = _sahaCellDelta[_sahaCellKey(c)] || '';
          const dTxt = d === 'down' ? ' <span style="color:#fca5a5; font-weight:700;">🔻 kapandı</span>'
            : d === 'up' ? ' <span style="color:#6ee7b7; font-weight:700;">🔼 açıldı</span>' : '';
          const dEdge = d ? '; box-shadow:inset 3px 0 0 ' + (d === 'up' ? '#10b981' : '#dc2626') : '';
          const selNow = !!_sahaCellSel[_sahaCellKey(c)];
          const rowBg = selNow ? ' background:rgba(56,189,248,0.14);'
            : (okCell ? '' : ' background:rgba(239,68,68,0.10);');
          const selBox = '<td style="padding:' + pad + '; width:1px;">' +
            '<input type="checkbox" ' + (selNow ? 'checked ' : '') +
            'onclick="event.stopPropagation(); sahaCellToggleSelIdx(' + rowIdx + ')" ' +
            'title="Hücreyi seç (seçilenlere toplu deaktive / listeye ekleme uygulanır)" ' +
            'style="cursor:pointer; margin:0; vertical-align:middle;"></td>';
          return '<tr onclick="sahaCellRowClickIdx(event, ' + rowIdx + ')" ' +
            'title="Satıra tıklayınca hücre seçilir" ' +
            'style="border-bottom:1px solid rgba(255,255,255,0.06); cursor:pointer;' + rowBg + dEdge + '">' +
            selBox +
            '<td style="padding:' + pad + '; white-space:nowrap;"><span style="padding:0.1rem 0.45rem; border-radius:10px; font-size:0.72rem; font-weight:700; color:' + bm.color + '; border:1px solid ' + bm.color + '55;" title="' + _esc(bm.title) + '">' + _esc(bm.label) + '</span>' + dTxt + '</td>' +
            '<td style="padding:' + pad + '; white-space:nowrap;">' + _esc(c.rat) + '</td>' +
            '<td style="padding:' + pad + '; font-weight:700; white-space:nowrap;">' + _esc(String(c.cellId)) + '</td>' +
            '<td style="padding:' + pad + '; white-space:nowrap;">' + _esc(c.name) + '</td>' +
            '<td style="padding:' + pad + '; max-width:260px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' + _esc(c.baseStation) + '">' + _esc(c.baseStation) + '</td>' +
            '<td style="padding:' + pad + '; white-space:nowrap;">' + _esc(c.adminStatus) + '</td>' +
            '<td style="padding:' + pad + '; white-space:nowrap;">' + _esc(c.activationStatus) + '</td>' +
            '<td style="padding:' + pad + '; white-space:nowrap;">' + _esc(c.operatingStatus) + '</td>' +
            '<td style="padding:' + pad + '; color:' + (okCell ? '#6ee7b7' : '#fca5a5') + '; font-weight:700; white-space:nowrap;">' + _esc(c.availabilityStatus) + '</td>' +
            '<td style="padding:' + pad + '; max-width:220px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' + _esc(c.information || '') + '">' + _esc(c.information || '') + '</td>' +
            '<td style="padding:' + pad + '; white-space:nowrap;">' + _sahaCellLockCell(c, rowIdx) + '</td>' +
          '</tr>';
        }).join('') : '<tr><td colspan="12" style="padding:0.6rem; color:var(--text-secondary);">Filtreye uyan hücre yok.</td></tr>') +
        '</tbody></table></div>';
      // Başlıktaki kutunun durumu: tümü seçili / bir kısmı seçili
      const selAll = document.getElementById('saha-cells-selall');
      if (selAll) {
        const selShown = shown.filter(c => _sahaCellSel[_sahaCellKey(c)]).length;
        selAll.checked = shown.length > 0 && selShown === shown.length;
        selAll.indeterminate = selShown > 0 && selShown < shown.length;
      }
      const note = document.getElementById('saha-cells-note');
      if (note) {
        const downN = Object.keys(_sahaCellDelta).filter(k => _sahaCellDelta[k] === 'down').length;
        const upN = Object.keys(_sahaCellDelta).filter(k => _sahaCellDelta[k] === 'up').length;
        const dTxt = (downN ? ' · 🔻 ' + downN + ' hücre kapandı' : '') + (upN ? ' · 🔼 ' + upN + ' hücre açıldı' : '');
        note.textContent = _sahaCellsNoteBase + dTxt + (_sahaBandFilter
          ? (_sahaCellsNoteBase || dTxt ? ' · ' : '') + 'kademe filtresi: ' + _sahaBandMeta(_sahaBandFilter).label +
            ' (' + shown.length + '/' + _sahaCells.length + ')'
          : '');
      }
    }

    // ---- Hücre deaktive (DEA CELL / DEA NRCELL) — MML üzerinden, ön kontrol + onay ----
    // `_sahaPendingDeactivate` = {cells, scope, clearSel, commands} — onay bekleyen iş
    let _sahaPendingDeactivate = null;
    let _sahaPendingActivate = null;   // AKTİVE onayı bekleyen iş (aynı biçim)

    // 1) ön kontrol (dry): komutlar + yetki/yüksek riski — KOMUT ÇALIŞTIRILMAZ
    // pick verilirse YALNIZ o hücreler hedeflenir (3 kademeli düğme / hücre seçimi);
    // verilmezse o an GÖRÜNEN hücreler (kademe + arama filtresi) hedeflenir.
    // scopeText: onay penceresinde yazan kapsam · clearSel: iş bitince kutular temizlensin mi
    async function sahaDeactivateClick(pick, scopeText, clearSel) {
      const api = _sahaApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const targets = (pick && pick.length) ? pick.slice() : (_sahaShownCells || []).slice();
      if (!targets.length) {
        showToast('Deaktive edilecek hücre yok.', 'error', 4000);
        return;
      }
      _sahaPendingDeactivate = { cells: targets, scope: scopeText || 'tüm hücreler',
                                 clearSel: !!clearSel, commands: [] };
      showToast('⏳ Ön kontrol yapılıyor (' + targets.length + ' hücre)...', 'info', 4000);
      try {
        const pf = await api.topo_deactivate(targets, true);
        if (!pf || !pf.success) {
          showToast('❌ Ön kontrol başarısız: ' + ((pf && pf.error) || 'bilinmeyen hata'), 'error', 8000);
          return;
        }
        // Ön kontrolün ürettiği komutlar 🔒 Kilitli Sahalar kaydında kullanılır
        _sahaPendingDeactivate.commands = pf.commands || [];
        _sahaDeactivateShowConfirm(pf);
      } catch (e) {
        showToast('❌ Ön kontrol hatası: ' + e.message, 'error', 8000);
      }
    }

    function _sahaDeactivateShowConfirm(pf) { _sahaCellConfirmShow(pf, 'dea'); }

    // Ortak onay penceresi: kind='dea' (deaktive — kırmızı) | 'act' (aktive — yeşil)
    // Kullanıcı isteği: "cell deaktif etmeyi koyduk ama aktif etme butonunu koymadık".
    function _sahaCellConfirmShow(pf, kind) {
      const act = kind === 'act';
      const pending = act ? _sahaPendingActivate : _sahaPendingDeactivate;
      if (!pending) return;
      const cmds = pf.commands || [];
      const skipped = pf.skipped || [];
      const acc = act
        ? { t: '🟢 Hücreleri AKTİVE et', c: '#6ee7b7', g: 'linear-gradient(135deg,#059669,#10b981)',
            b: '🟢 ' + cmds.length + ' hücreyi aktive et', pid: 'saha-act',
            w: 'MML ile AKTİVE edilecek (LTE: <code>ACT CELL</code> · NR: <code>ACT NRCELL</code>). Komutlar:' }
        : { t: '⚠️ Hücreleri deaktive et', c: '#fca5a5', g: 'linear-gradient(135deg,#dc2626,#b91c1c)',
            b: '🔒 ' + cmds.length + ' hücreyi deaktive et', pid: 'saha-dea',
            w: 'MML ile DEAKTİVE edilecek (LTE: <code>DEA CELL</code> · NR: <code>DEA NRCELL</code>). Komutlar:' };
      let warn = '';
      if (pf.highRisk && pf.highRisk.needSecondaryAuth) warn += '⚠️ Bu komut <strong>yüksek riskli</strong> ve ikincil doğrulama gerektirebilir. ';
      if (pf.highRisk && pf.highRisk.highRiskNeCount) warn += '⚠️ ' + pf.highRisk.highRiskNeCount + ' NE yüksek riskli işaretli. ';
      if (pf.highRisk && pf.highRisk.promptMessage) warn += _esc(pf.highRisk.promptMessage) + ' ';
      if (pf.right && (pf.right.rights || []).some(r => !r.right)) warn += '⚠️ Bazı NE\'lerde bu komut için <strong>yetkiniz olmayabilir</strong>. ';
      const bad = (pf.verifiers || []).filter(v => v.errorMessage);
      if (bad.length) warn += '⚠️ Parametre doğrulama uyarısı: ' + _esc(bad[0].errorMessage) + ' ';

      const ov = document.createElement('div');
      ov.id = acc.pid + '-modal';
      ov.style.cssText = 'position:fixed; inset:0; z-index:9999; background:rgba(0,0,0,0.7); ' +
        'display:flex; align-items:center; justify-content:center; padding:1rem;';
      ov.innerHTML =
        '<div style="max-width:820px; width:100%; max-height:84vh; overflow:auto; background:#111827; ' +
          'border:1px solid rgba(255,255,255,0.15); border-radius:10px; padding:1rem 1.1rem; ' +
          'box-shadow:0 18px 50px rgba(0,0,0,0.55);">' +
          '<div style="font-weight:700; color:' + acc.c + '; font-size:0.95rem; margin-bottom:0.5rem;">' + acc.t + '</div>' +
          '<div style="font-size:0.82rem; margin-bottom:0.5rem;">' +
            '<strong style="color:#c4b5fd;">' + cmds.length + '</strong> hücre (<strong>' +
            _esc(pending.scope) + '</strong>) ' + acc.w + '</div>' +
          (warn ? '<div style="font-size:0.78rem; color:#fbbf24; background:rgba(251,191,36,0.10); ' +
            'border:1px solid rgba(251,191,36,0.35); border-radius:6px; padding:0.45rem 0.6rem; ' +
            'margin-bottom:0.6rem;">' + warn + '</div>' : '') +
          '<div style="font-family:ui-monospace,Consolas,monospace; font-size:0.76rem; background:rgba(0,0,0,0.45); ' +
            'border-radius:6px; padding:0.5rem 0.6rem; margin-bottom:0.6rem; max-height:230px; overflow:auto; ' +
            'color:#a5f3fc;">' +
            cmds.map(c => '<div><strong>' + _esc(c.command) + '</strong> <span style="color:#64748b;">' +
              _esc(c.cellDn || c.ne) + '</span></div>').join('') + '</div>' +
          (skipped.length
            ? '<div style="font-size:0.76rem; color:#94a3b8; margin-bottom:0.6rem;">⚠️ ' + skipped.length +
              ' hücre atlanır (LTE/NR/GSM desteklenir; UMTS hücresi RNC bağlamı ister): ' +
              skipped.map(s => _esc(String(s.rat || '')) + ' ' + _esc(String(s.cellId || ''))).join(', ') + '</div>'
            : '') +
          '<div style="display:flex; gap:0.5rem; justify-content:flex-end;">' +
            '<button id="' + acc.pid + '-cancel" style="padding:0.4rem 0.9rem; border-radius:6px; cursor:pointer; ' +
              'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); color:var(--text-primary);">Vazgeç</button>' +
            '<button id="' + acc.pid + '-ok" style="padding:0.4rem 0.9rem; border-radius:6px; cursor:pointer; ' +
              'background:' + acc.g + '; border:none; color:#fff; font-weight:700;">' +
              acc.b + '</button>' +
          '</div>' +
        '</div>';
      document.body.appendChild(ov);
      const clearPending = () => { if (act) _sahaPendingActivate = null; else _sahaPendingDeactivate = null; };
      ov.querySelector('#' + acc.pid + '-cancel').onclick = () => { clearPending(); ov.remove(); };
      ov.querySelector('#' + acc.pid + '-ok').onclick = () => { ov.remove(); if (act) sahaActivateRun(); else sahaDeactivateRun(); };
      ov.addEventListener('click', e => {
        if (e.target === ov) { clearPending(); ov.remove(); }
      });
    }

    // 2) onay sonrası gerçekten çalıştır
    async function sahaDeactivateRun() {
      const api = _sahaApi();
      const pending = _sahaPendingDeactivate;
      _sahaPendingDeactivate = null;
      if (!api || !pending) return;
      showToast('⏳ ' + pending.cells.length + ' hücre deaktive ediliyor...', 'info', 6000);
      try {
        const res = await api.topo_deactivate(pending.cells, false);
        if (!res || !res.success) {
          showToast('❌ Deaktive başarısız: ' + ((res && res.error) || ''), 'error', 9000);
          return;
        }
        const skip = (res.skipped || []).length;
        showToast('✅ ' + (res.okCount || 0) + '/' + res.count + ' hücre deaktive edildi' +
          (skip ? ' · ' + skip + ' atlandı' : ''), 'success', 9000);
        // Kapattığımız hücreleri UNUTMA: 🔒 Kilitli Sahalar kaydına işle (hücre bazlı sonuçla)
        const cmdBy = {};
        (pending.commands || []).concat(res.commands || []).forEach(x => {
          if (x && x.cellDn) cmdBy[String(x.cellDn)] = x.command;
        });
        // Seçimle yapılan iş bitti: kutuları temizle (kalan hücreler karışmasın)
        if (pending.clearSel && _sahaSelectedCells().length) _sahaCellSel = {};
        const rec = kilitliRecord(pending.cells, res.cells || [], _sahaSite, cmdBy);
        if (rec.total) {
          showToast('🔒 ' + rec.total + ' hücre Kilitli Sahalar\'a kaydedildi' +
            (rec.failed ? ' · ' + rec.failed + ' başarısız' : ''), rec.failed ? 'error' : 'info', 7000);
        }
        await _sahaLoad(false);  // Admin/Activation/Availability durumlarını tazele
      } catch (e) {
        showToast('❌ Hata: ' + e.message, 'error', 9000);
      }
    }

    // ---- Hücre AKTİVE (ACT CELL / ACT NRCELL) — MML üzerinden, ön kontrol + onay ----
    // "cell deaktif etmeyi koyduk ama aktif etme butonunu koymadık" → seçili/görünen hücreler
    // için deaktivenin tersi. Kilitli Sahalar kaydında eşleşen hücreler 'yeniden açıldı' olur.
    async function sahaActivateClick(pick, scopeText) {
      const api = _sahaApi();
      if (!api) { showToast('Backend hazır değil.', 'error'); return; }
      const targets = (pick && pick.length) ? pick.slice() : (_sahaShownCells || []).slice();
      if (!targets.length) { showToast('Aktive edilecek hücre yok.', 'error', 4000); return; }
      _sahaPendingActivate = { cells: targets, scope: scopeText || 'tüm hücreler', commands: [] };
      showToast('⏳ Ön kontrol yapılıyor (' + targets.length + ' hücre)...', 'info', 4000);
      try {
        const pf = await api.topo_activate(targets, true);
        if (!pf || !pf.success) {
          showToast('❌ Ön kontrol başarısız: ' + ((pf && pf.error) || 'bilinmeyen hata'), 'error', 8000);
          _sahaPendingActivate = null;
          return;
        }
        _sahaPendingActivate.commands = pf.commands || [];
        _sahaCellConfirmShow(pf, 'act');
      } catch (e) {
        _sahaPendingActivate = null;
        showToast('❌ Ön kontrol hatası: ' + e.message, 'error', 8000);
      }
    }

    function sahaActivateSelected() {
      const sel = _sahaSelectedCells();
      if (!sel.length) { showToast('Önce hücre seçin.', 'error', 4000); return; }
      sahaActivateClick(sel, 'seçili ' + sel.length + ' hücre');
    }

    // 2) onay sonrası gerçekten çalıştır + Kilitli Sahalar kaydını 'yeniden açıldı' yap
    async function sahaActivateRun() {
      const api = _sahaApi();
      const pending = _sahaPendingActivate;
      _sahaPendingActivate = null;
      if (!api || !pending) return;
      showToast('⏳ ' + pending.cells.length + ' hücre aktive ediliyor...', 'info', 6000);
      try {
        const res = await api.topo_activate(pending.cells, false);
        if (!res || !res.success) {
          showToast('❌ Aktive başarısız: ' + ((res && res.error) || ''), 'error', 9000);
          return;
        }
        const skip = (res.skipped || []).length;
        showToast('✅ ' + (res.okCount || 0) + '/' + res.count + ' hücre aktive edildi' +
          (skip ? ' · ' + skip + ' atlandı' : ''), 'success', 9000);
        kilitliMarkReopened(pending.cells);
        await _sahaLoad(false);   // Admin/Activation/Availability durumlarını tazele
      } catch (e) {
        showToast('❌ Hata: ' + e.message, 'error', 9000);
      }
    }

    // Aktive edilen hücrelerin 🔒 kaydını 'yeniden açıldı' işaretle (hücre gerçekten açıldı)
    function kilitliMarkReopened(cells) {
      const keys = {};
      (cells || []).forEach(c => { const k = _kilitliKeyFor(c); if (k) keys[k] = 1; });
      if (!Object.keys(keys).length) return;
      let n = 0;
      const now = new Date().toISOString();
      _kilitliList.forEach(e => {
        if (keys[_kilitliKeyOf(e)]) {
          e.state = 'reopened'; e.reopenedAt = now; e.sawDown = true; n++;
        }
      });
      if (n) {
        saveKilitli();
        renderKilitli();
        showToast('🔓 ' + n + ' Kilitli Sahalar kaydı "yeniden açıldı" işaretlendi.', 'info', 6000);
      }
    }

    // ===== 🔒 KİLİTLİ SAHALAR (kapattığımız = deaktive ettiğimiz hücrelerin kaydı) =====
    // Saha sekmesinde 🔒 Deaktive Et ile kapatılan her hücre buraya yazılır; uygulama
    // kapansa da kaybolmaz (localStorage + disktaki user_settings.json yedeği).
    // Aynı hücre tekrar kapatılırsa satır güncellenir (çift kayıt oluşmaz).
    const LOCKED_STORAGE = 'userLockedCells';
    let _kilitliList = [];
    let _kilitliCheckedOnce = false;

    function loadKilitli() {
      try {
        const raw = JSON.parse(localStorage.getItem(LOCKED_STORAGE) || '[]');
        _kilitliList = Array.isArray(raw)
          ? raw.filter(e => e && typeof e === 'object' && e.cellId !== undefined) : [];
      } catch (e) { _kilitliList = []; }
      kilitliUpdateBadge();
    }
    function saveKilitli() {
      try { localStorage.setItem(LOCKED_STORAGE, JSON.stringify(_kilitliList)); } catch (e) {}
      kilitliUpdateBadge();
    }
    function _kilitliStateOf(e) { return e.state || 'closed'; }
    function kilitliOpenCount() {
      return _kilitliList.filter(e => _kilitliStateOf(e) === 'closed').length;
    }
    function kilitliUpdateBadge() {
      const open = kilitliOpenCount();
      const c = document.getElementById('kilitli-count');
      if (c) c.textContent = _kilitliList.length + ' hücre' +
        (_kilitliList.length ? ' · ' + open + ' hâlâ kapalı · ' + _kilitliOpenSiteCount() + ' saha' : '');
    }
    // Aynı hücreyi tanıtan anahtar (NE + RAT + cell id)
    function _kilitliKeyOf(e) {
      return [e.ne || '', String(e.rat || '').toUpperCase(), String(e.cellId || '')].join('~');
    }
    function _kilitliNeOf(cellDn, fallback) {
      const m = /NE=(\d+)/.exec(String(cellDn || ''));
      return m ? m[1] : String(fallback || '');
    }
    function _kilitliTime(ts) {
      if (!ts) return '-';
      const d = new Date(ts);
      if (isNaN(d.getTime())) return String(ts);
      return ('0' + d.getDate()).slice(-2) + '.' + ('0' + (d.getMonth() + 1)).slice(-2) + ' ' +
        ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
    }

    // Deaktive sonucunu listeye işler: perCell → [{cellDn, ok, detail}] (backend `cells`)
    // Yalnız GERÇEKTEN komut gönderilen hücreler yazılır: GSM/UMTS gibi desteklenmeyenler
    // (ön kontrolün 'atlananlar' listesi) kayda girmemeli. Hücre bazlı sonuç hiç yoksa
    // (eski yanıt) komutun genel başarısı kullanılır.
    function kilitliRecord(cells, perCell, site, cmdBy) {
      const byDn = {};
      (perCell || []).forEach(p => { if (p && p.cellDn) byDn[String(p.cellDn)] = p; });
      const havePerCell = (perCell || []).length > 0;
      const now = new Date().toISOString();
      let added = 0, updated = 0, failed = 0, skipped = 0;
      (cells || []).forEach(c => {
        const p = byDn[String(c.cellDn || '')] || null;
        if (havePerCell && !p) { skipped++; return; }   // desteklenmeyen RAT: kayda girmesin
        const ok = p ? !!p.ok : true;
        if (!ok) failed++;
        const entry = {
          ts: now, site: (site && site.name) || '', objId: (site && site.id) || '',
          ne: _kilitliNeOf(c.cellDn, (site && site.neNumber) || ''),
          rat: c.rat || '', cellId: c.cellId, cellName: c.name || '',
          band: c.band || 'diger', baseStation: c.baseStation || '', cellDn: c.cellDn || '',
          cmd: (cmdBy && cmdBy[String(c.cellDn || '')]) || '',
          state: ok ? 'closed' : 'fail', detail: (p && p.detail) || '', checkedAt: now,
          origin: 'dea', note: '', tsSource: 'cmd', alarmName: '',
          sawDown: false, downAt: '', reopenedAt: ''   // 'açıldı' kararı için kanıt gerekir
        };
        const key = _kilitliKeyOf(entry);
        const i = _kilitliList.findIndex(x => _kilitliKeyOf(x) === key);
        if (i === -1) { _kilitliList.unshift(entry); added++; }
        else {
          const prev = _kilitliList[i];
          // Elle eklenmiş kaydın notu (kim kapattı) komut sonrası kaybolmasın
          _kilitliList[i] = Object.assign({}, prev, entry, { note: prev.note || entry.note });
          updated++;
        }
      });
      saveKilitli();
      renderKilitli();
      return { total: added + updated, added, updated, failed, skipped };
    }

    // Sahadan tazelenen hücre listesiyle karşılaştır: kapattığımız hücre hâlâ kapalı mı?
    // (Yalnız AYNI sahaya ait kayıtlar denenir; başka sahanın 31'i karışmasın.)
    function kilitliSyncFromCells(cells, site) {
      if (!_kilitliList.length) return;
      const info = site || {};
      const neStr = String(info.neNumber || '');
      const objStr = String(info.objId || '');
      const byKey = {};
      (cells || []).forEach(c => {
        byKey[[String(c.rat || '').toUpperCase(), String(c.cellId || '')].join('~')] = c;
      });
      let changed = 0;
      const now = new Date().toISOString();
      _kilitliList.forEach(e => {
        if (_kilitliStateOf(e) !== 'closed') return;
        const mine = (e.ne && neStr && String(e.ne) === neStr) ||
                     (e.objId && objStr && String(e.objId) === objStr);
        if (!mine) return;
        const c = byKey[[String(e.rat || '').toUpperCase(), String(e.cellId || '')].join('~')];
        if (!c) return;
        e.checkedAt = now;
        // Kapanma ölçütü elle ekleme ile AYNI olmalı: yalnız AvailabilityStatus değil,
        // admin tarafından deaktive edilmiş hücre de kapalı sayılır (aksi halde başka
        // kullanıcının admin'den kapattığı hücre 'Normal' görünüp kaydı hemen düşerdi).
        if (_sahaCellLooksClosed(c)) {
          // Hücre kapalı görünüyor → kayıt doğrulandı (artık 'açıldı' denebilir)
          if (!e.sawDown) { e.sawDown = true; e.downAt = now; changed++; }
          return;
        }
        // Hücre 'Normal': OSS gecikmesi yüzünden hemen 'açıldı' denmez —
        // önce kapandığını GÖRMÜŞ olmalıyız (aksi halde kapatma kaydı yanlışlıkla düşer)
        if (e.sawDown) {
          e.state = 'reopened';
          e.reopenedAt = now;
          changed++;
        }
      });
      if (changed) {
        saveKilitli();
        if (selectedCategory === 'saha') renderKilitli();
      }
    }

    // ===== Elle ekleme: BAŞKA bir kullanıcının kapattığı hücreler =====
    // Bizim çalıştırdığımız DEA dışında (başka kullanıcı / OSS tarafı) kapatılan hücreler de
    // hatırlanır: Saha sekmesindeki hücre listesinde kapalı görünen bir hücre tek tek ya da
    // "🔒 Kapalıları listeye ekle (n)" ile topluca kayda alınır → `origin:'manual'`.
    // SAHADAKİ hücreye dokunulmaz, yalnız kayıt tutulur.
    function _sahaCellAdminClosed(c) {
      const a = String(c.adminStatus || '').toLowerCase();
      return a.indexOf('deactiv') !== -1 || a.indexOf('block') !== -1;
    }
    // Hücre kapalı görünüyor mu? (havada değil ya da admin tarafından deaktive edilmiş)
    function _sahaCellLooksClosed(c) {
      return !_sahaCellIsUp(c) || _sahaCellAdminClosed(c);
    }
    // Bir hücre nesnesi için kilit anahtarı (NE + RAT + cell id) — kayıtla eşleştirmek için
    function _kilitliKeyFor(c) {
      return [_kilitliNeOf(c.cellDn, c.ne || (_sahaSite && _sahaSite.neNumber) || ''),
        String(c.rat || '').toUpperCase(), String(c.cellId || '')].join('~');
    }
    // Bu hücrenin kaydı var mı? (NE + RAT + cell id)
    function _kilitliEntryForCell(c) {
      return _kilitliList.find(x => _kilitliKeyOf(x) === _kilitliKeyFor(c)) || null;
    }
    // Kapalı hücresi olan saha sayısı (rozet/özet için)
    function _kilitliOpenSiteCount() {
      const s = {};
      _kilitliList.forEach(e => { if (_kilitliStateOf(e) === 'closed') s[e.site || e.ne || '-'] = 1; });
      return Object.keys(s).length;
    }
    // Kapattığımız/kapatılan hücrenin MML komutu (GSM/UMTS kapsam dışı → komut yazılmaz)
    function _deaCmdFor(c) {
      const id = String(c.cellId || '');
      if (!/^\d+$/.test(id)) return '';
      const rat = String(c.rat || '').toUpperCase();
      if (rat.indexOf('NR') === 0) return 'DEA NRCELL: NRCELLID=' + id + ';';
      if (rat.indexOf('LTE') === 0) return 'DEA CELL: LOCALCELLID=' + id + ';';
      return '';
    }
    // Kapanma zamanı: hücrenin canlı 'Cell Unavailable' alarmı varsa ondan alınır,
    // yoksa kayıt anı yazılır (tabloda ~ ile işaretlenir — tahmini zaman).
    function _kilitliCloseTimeForCell(c) {
      const dn = String(c.cellDn || '');
      const al = _sahaAlarms || [];
      const hit = al.find(a => String(a.moi || '') === dn && !a.cleared) ||
                  al.find(a => String(a.moi || '') === dn);
      if (hit) return { ts: hit.latestOccurUtc || hit.firstOccurUtc || '', from: 'alarm', alarm: hit.name || '' };
      return { ts: '', from: 'kayit', alarm: '' };
    }

    // Elle eklenen hücreleri listeye işler (varsa satır güncellenir, çift kayıt olmaz)
    function kilitliAddManual(cells, note) {
      const now = new Date().toISOString();
      const site = _sahaSite || {};
      const noteStr = String(note || '').trim();
      let added = 0, updated = 0;
      (cells || []).filter(Boolean).forEach(c => {
        const t = _kilitliCloseTimeForCell(c);
        // Hücre ŞU AN kapalı görünüyorsa kanıt hazır; açık görünen bir hücre elle eklenirse
        // kayıt "kapalı" kalır ama 'açıldı' kararı için önce listede kapalı görülmesi beklenir.
        const closedNow = _sahaCellLooksClosed(c);
        const entry = {
          ts: t.ts || now, tsSource: t.from, site: site.name || '', objId: site.id || '',
          ne: _kilitliNeOf(c.cellDn, site.neNumber || ''),
          rat: c.rat || '', cellId: c.cellId, cellName: c.name || '',
          band: c.band || 'diger', baseStation: c.baseStation || '', cellDn: c.cellDn || '',
          cmd: _deaCmdFor(c), state: 'closed', origin: 'manual', note: noteStr,
          alarmName: t.alarm || '', detail: '', checkedAt: now,
          sawDown: closedNow, downAt: closedNow ? now : '', reopenedAt: ''
        };
        const key = _kilitliKeyOf(entry);
        const i = _kilitliList.findIndex(x => _kilitliKeyOf(x) === key);
        if (i === -1) { _kilitliList.unshift(entry); added++; }
        else {
          const prev = _kilitliList[i];
          // Bizim DEA kaydımızsa 'origin' korunur (komutu biz çalıştırdık); not kaybolmaz
          _kilitliList[i] = Object.assign({}, prev, entry, {
            origin: prev.origin === 'dea' ? 'dea' : 'manual',
            note: noteStr || prev.note || ''
          });
          updated++;
        }
      });
      saveKilitli();
      renderKilitli();
      return { total: added + updated, added, updated };
    }

    // Elle ekleme penceresi: hangi hücreler yazılacak + "kim kapattı / not"
    let _kilitliManualCells = null;
    function kilitliManualShow(cells) {
      cells = (cells || []).filter(Boolean);
      if (!cells.length) { showToast('Listeye eklenecek kapalı hücre yok.', 'error', 5000); return; }
      _kilitliManualCells = cells;
      const site = _sahaSite || {};
      const rows = cells.map(c => {
        const t = _kilitliCloseTimeForCell(c);
        const bm = _sahaBandMeta(c.band || 'diger');
        return '<div style="font-size:0.76rem; padding:0.12rem 0;">' +
          '<span style="color:' + bm.color + '; font-weight:700;">' + _esc(bm.label) + '</span> ' +
          '<strong>' + _esc(c.rat) + ' ' + _esc(String(c.cellId)) + '</strong> ' + _esc(c.name || '') +
          ' <span style="color:#94a3b8;">' + _esc(c.availabilityStatus || c.adminStatus || '') +
          (t.from === 'alarm' ? ' · 🕒 alarmdan: ' + _esc(_kilitliTime(t.ts)) + ' · ' + _esc(t.alarm)
            : ' · zaman bilinmiyor (kayıt anı yazılır)') + '</span></div>';
      }).join('');
      const ov = document.createElement('div');
      ov.id = 'kilitli-add-modal';
      ov.style.cssText = 'position:fixed; inset:0; z-index:9999; background:rgba(0,0,0,0.7); ' +
        'display:flex; align-items:center; justify-content:center; padding:1rem;';
      ov.innerHTML =
        '<div style="max-width:720px; width:100%; max-height:84vh; overflow:auto; background:#111827; ' +
          'border:1px solid rgba(255,255,255,0.15); border-radius:10px; padding:1rem 1.1rem; ' +
          'box-shadow:0 18px 50px rgba(0,0,0,0.55);">' +
          '<div style="font-weight:700; color:#fdba74; font-size:0.95rem; margin-bottom:0.35rem;">🔒 Sahayı listeye ekle</div>' +
          '<div style="font-size:0.8rem; color:var(--text-secondary); margin-bottom:0.5rem;">' +
            _esc(site.name || '') + ' · NE ' + _esc(site.neNumber || '') + ' · sahanın kapalı görünen <strong>' + cells.length +
            '</strong> hücresi kayda yazılacak (başka kullanıcı kapatmış olabilir; tek tek hücre eklemek gerekmez). ' +
            '<strong style="color:#6ee7b7;">Sahadaki hücreye dokunulmaz</strong> — yalnız "kapalı celli sahalar" listesi tutulur.</div>' +
          '<div style="background:rgba(0,0,0,0.35); border-radius:6px; padding:0.45rem 0.6rem; ' +
            'margin-bottom:0.6rem; max-height:220px; overflow:auto;">' + rows + '</div>' +
          '<div style="font-size:0.78rem; margin-bottom:0.3rem;">Kapatan kişi / not ' +
            '<span style="color:#64748b;">(isteğe bağlı — kim kapattı, iş emri no vb.)</span></div>' +
          '<input id="kilitli-add-note" type="text" placeholder="örn. Ahmet Y. · başka kullanıcı" ' +
            'style="width:100%; box-sizing:border-box; padding:0.4rem 0.55rem; border-radius:6px; ' +
            'background:rgba(0,0,0,0.45); border:1px solid rgba(255,255,255,0.18); color:var(--text-primary); ' +
            'font-size:0.8rem; margin-bottom:0.7rem;">' +
          '<div style="display:flex; gap:0.5rem; justify-content:flex-end;">' +
            '<button id="kilitli-add-cancel" style="padding:0.4rem 0.9rem; border-radius:6px; cursor:pointer; ' +
              'background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); color:var(--text-primary);">Vazgeç</button>' +
            '<button id="kilitli-add-ok" style="padding:0.4rem 0.9rem; border-radius:6px; cursor:pointer; ' +
              'background:linear-gradient(135deg,#f59e0b,#d97706); border:none; color:#111827; font-weight:700;">' +
              '🔒 ' + cells.length + ' hücreyi listeye ekle</button>' +
          '</div>' +
        '</div>';
      document.body.appendChild(ov);
      const close = () => { _kilitliManualCells = null; ov.remove(); };
      ov.querySelector('#kilitli-add-cancel').onclick = close;
      ov.addEventListener('click', e => { if (e.target === ov) close(); });
      ov.querySelector('#kilitli-add-ok').onclick = () => {
        const inp = ov.querySelector('#kilitli-add-note');
        const note = inp ? inp.value : '';
        const sel = _kilitliManualCells || [];
        close();
        const r = kilitliAddManual(sel, note);
        showToast('🔒 ' + r.added + ' hücre listeye eklendi' + (r.updated ? ' · ' + r.updated + ' güncellendi' : '') +
          ' · kapalı hücresi olan ' + _kilitliOpenSiteCount() + ' saha', 'success', 8000);
      };
      const inp = ov.querySelector('#kilitli-add-note');
      if (inp) { try { inp.focus(); } catch (e) {} }
    }
    // SAHA bazlı ekleme (yeni): kullanıcı isteği — hücre bazlı tek tek ekleme yerine sahanın
    // kapalı görünen TÜM hücrelerini tek onayla listeye yaz.
    function kilitliAddSite() {
      const closed = (_sahaCells || []).filter(_sahaCellLooksClosed);
      if (!closed.length) {
        showToast('Bu sahada kapalı görünen hücre yok — kaydedilecek hücre bulunamadı.', 'error', 5000);
        return;
      }
      kilitliManualShow(closed);
    }

    function kilitliInitTab() {
      if (!_kilitliCheckedOnce) _kilitliCheckedOnce = true;
      // Elimizde taze hücre listesi varsa durumları şimdi tazele
      if (_sahaCells && _sahaCells.length && _sahaSite) {
        kilitliSyncFromCells(_sahaCells, { objId: _sahaSite.id, neNumber: _sahaSite.neNumber });
      }
      renderKilitli();
    }




    function kilitliClearAll() {
      if (!_kilitliList.length) { showToast('Liste zaten boş.', 'error'); return; }
      const n = _kilitliList.length;
      if (!window.confirm('🔒 ' + n + ' kaydın TAMAMI listeden silinecek (sahadaki hücreler etkilenmez).\n\nDevam edilsin mi?')) return;
      _kilitliList = [];
      saveKilitli();
      renderKilitli();
      showToast('Liste temizlendi (' + n + ' kayıt).', 'success', 4000);
    }

    function kilitliExportCsv() {
      if (!_kilitliList.length) { showToast('Aktarılacak kayıt yok.', 'error'); return; }
      const cols = ['Zaman', 'Saha', 'NE', 'Kademe', 'RAT', 'Cell ID', 'Hücre Adı', 'Kaynak',
                    'Not', 'Komut', 'Durum'];
      const data = _kilitliList.slice()
        .sort((a, b) => String(b.ts || '').localeCompare(String(a.ts || '')))
        .map(e => [(e.tsSource === 'kayit' ? '~' : '') + _kilitliTime(e.ts), e.site || '', e.ne || '',
                   _sahaBandMeta(e.band || 'diger').label, e.rat || '', e.cellId, e.cellName || '',
                   e.origin === 'manual' ? 'elle eklendi' : 'DEA (bizim komut)', e.note || '',
                   e.cmd || '', _kilitliStateLabel(e)]);
      const csv = [cols].concat(data)
        .map(row => row.map(v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"').join(';')).join('\r\n');
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
      _mmlDownload('Kilitli_Sahalar_' + stamp + '.csv', '\ufeff' + csv, 'text/csv;charset=utf-8');
    }

    function _kilitliStateLabel(e) {
      const st = _kilitliStateOf(e);
      if (st === 'closed') return 'KAPALI (deaktive)';
      if (st === 'reopened') return 'YENİDEN AÇILDI';
      return 'DEAKTİVE BAŞARISIZ';
    }
    function _kilitliStateShort(st) {
      return st === 'closed' ? 'KAPALI' : st === 'reopened' ? 'AÇILDI' : 'BAŞARISIZ';
    }

    // Saha özeti rozetleri: hangi sahada kaç kapatılmış hücre var (başka kullanıcının
    // kapattıkları dahil). Rozete tıklayınca tablo o sahaya filtrelenir.
    // İndeks ile çalışır: saha adı HTML/JS tırnaklarına hiç girmez.
    let _kilitliSiteFilter = '';
    let _kilitliSiteKeys = [];
    function kilitliSetSiteFilterIdx(i) {
      const key = _kilitliSiteKeys[i] || '';
      _kilitliSiteFilter = (_kilitliSiteFilter === key) ? '' : key;
      renderKilitli();
    }
    function _kilitliSiteAgg() {
      const agg = {};
      _kilitliList.forEach(e => {
        const s = e.site || ('NE ' + (e.ne || '?'));
        if (!agg[s]) agg[s] = { total: 0, open: 0, manual: 0 };
        agg[s].total++;
        if (_kilitliStateOf(e) === 'closed') agg[s].open++;
        if (e.origin === 'manual') agg[s].manual++;
      });
      return agg;
    }
    function _kilitliSiteChip(idx, label, openN, active) {
      return '<button onclick="kilitliSetSiteFilterIdx(' + idx + ')" ' +
        'title="' + _esc(label) + (openN ? ' · ' + openN + ' hücre hâlâ kapalı' : '') +
        (active ? ' · filtreyi kaldırmak için tekrar tıklayın' : '') + '" ' +
        'style="padding:0.24rem 0.7rem; border-radius:12px; cursor:pointer; font-size:0.74rem; font-weight:700; white-space:nowrap; ' +
        'background:' + (active ? 'rgba(249,115,22,0.25)' : 'rgba(255,255,255,0.05)') + '; ' +
        'border:1px solid ' + (active ? 'rgba(249,115,22,0.75)' : 'rgba(255,255,255,0.15)') + '; ' +
        'color:' + (active ? '#fdba74' : 'var(--text-secondary)') + ';">' + _esc(label) + '</button>';
    }

    // ===== 🔒 Kilitli Sahalar — SAHA bazlı liste =====
    // Kullanıcı isteği: "listeye cell bazlı eklemek yerine direk saha ekleyelim". Kayıt altında
    // hücreler tutulmaya devam eder (kaç hücre kapalı, hangi kademeler), ama LİSTE SAHA bazındadır:
    // her sahaya TEK satır; satırdan sahayı açabilir, kapalı hücrelerini topluca AKTİVE edebilir
    // ya da sahayı listeden çıkarabilirsiniz.
    let _kilitliGroups = [];
    function _kilitliSiteGroups(list) {
      const g = {};
      (list || []).forEach(e => {
        const key = e.site || ('NE ' + (e.ne || '?'));
        if (!g[key]) g[key] = { site: e.site || '', ne: e.ne || '', objId: e.objId || '',
          entries: [], count: 0, closed: 0, reopened: 0, fail: 0, manual: 0, dea: 0,
          lastTs: '', bands: {}, rats: {}, notes: [], cmds: [] };
        const grp = g[key];
        grp.entries.push(e); grp.count++;
        const st = _kilitliStateOf(e);
        if (st === 'closed') grp.closed++; else if (st === 'reopened') grp.reopened++; else grp.fail++;
        if (e.origin === 'manual') grp.manual++; else grp.dea++;
        if (String(e.ts || '') > grp.lastTs) grp.lastTs = String(e.ts || '');
        grp.bands[e.band || 'diger'] = 1;
        if (e.rat) grp.rats[e.rat] = 1;
        if (e.note && grp.notes.indexOf(e.note) === -1) grp.notes.push(e.note);
        if (e.cmd && grp.cmds.indexOf(e.cmd) === -1) grp.cmds.push(e.cmd);
      });
      return Object.keys(g).map(k => g[k]);
    }
    function _kilitliGroupState(grp) {
      if (grp.closed > 0) return 'closed';
      if (grp.fail > 0) return 'fail';
      return 'reopened';
    }
    function _kilitliGroupBands(grp) {
      const order = {};
      _SAHA_BANDS.forEach((b, i) => { order[b.key] = i; });
      return Object.keys(grp.bands).sort((a, b) => (order[a] == null ? 99 : order[a]) - (order[b] == null ? 99 : order[b]))
        .map(k => _sahaBandMeta(k).label).join('/');
    }
    // Gruptaki KAPALI hücreleri aktive et (ACT CELL / ACT NRCELL) — onay penceresi açar
    function kilitliActivateGroupIdx(i) {
      const grp = _kilitliGroups[i];
      if (!grp) return;
      const cells = grp.entries.filter(e => _kilitliStateOf(e) === 'closed')
        .map(e => ({ rat: e.rat, cellId: e.cellId, cellDn: e.cellDn, name: e.cellName, ne: e.ne }));
      if (!cells.length) { showToast('Bu sahada KAPALI hücre yok — aktive edilecek bir şey yok.', 'error', 5000); return; }
      sahaActivateClick(cells, grp.site + ' · ' + cells.length + ' kapalı hücre');
    }
    function kilitliGoToGroupIdx(i) {
      const grp = _kilitliGroups[i];
      if (!grp) return;
      showToast('🔍 "' + (grp.site || grp.ne) + '" Saha sekmesinde açılıyor...', 'info', 3000);
      sahaOpenFor(grp.site || grp.ne, true);
    }
    function kilitliRemoveGroupIdx(i) {
      const grp = _kilitliGroups[i];
      if (!grp) return;
      const keys = {};
      grp.entries.forEach(e => { keys[_kilitliKeyOf(e)] = 1; });
      const n = grp.entries.length;
      if (!window.confirm('"' + (grp.site || grp.ne) + '" sahaya ait ' + n + ' kayıt listeden çıkarılacak (sahadaki hücreler etkilenmez).\n\nDevam edilsin mi?')) return;
      _kilitliList = _kilitliList.filter(x => !keys[_kilitliKeyOf(x)]);
      saveKilitli();
      renderKilitli();
      showToast('"' + (grp.site || grp.ne) + '" listeden çıkarıldı (' + n + ' kayıt).', 'info', 3500);
    }

    function renderKilitli() {
      const wrap = document.getElementById('kilitli-list');
      if (!wrap) return;
      kilitliUpdateBadge();
      const cb = document.getElementById('kilitli-only-open');
      const q = _SAHA_Q.kilitli;
      const onlyOpen = cb ? !!cb.checked : true;

      if (!_kilitliList.length) {
        wrap.innerHTML = '<div style="font-size:0.82rem; color:var(--text-secondary); padding:0.6rem 0;">' +
          'Henüz kayıt yok. 🔍 Saha sekmesinde bir kademe seçip <strong style="color:#fca5a5;">🔒 Deaktive Et</strong> ' +
          'dediğinizde kapattığınız hücreler buraya kaydedilir. <strong style="color:#fdba74;">Başka bir kullanıcı</strong> ' +
          'hücre kapattıysa: sahayı Saha sekmesinde açın → üstteki <strong>🔒 Sahayı listeye ekle</strong> ' +
          'düğmesiyle sahanın kapalı hücrelerinin tümünü kaydı buraya yazın.</div>';
        return;
      }

      let shown = _kilitliList.slice();
      if (onlyOpen) shown = shown.filter(e => _kilitliStateOf(e) === 'closed');
      // Saha özeti + saha filtresi (kapalı hücresi olan sahalar hafızada tutulur)
      const agg = _kilitliSiteAgg();
      _kilitliSiteKeys = Object.keys(agg).sort();
      let chips = '';
      if (_kilitliSiteKeys.length) {
        chips = '<div style="display:flex; gap:0.35rem; flex-wrap:wrap; align-items:center; margin-bottom:0.45rem;">' +
          '<span style="font-size:0.72rem; color:var(--text-secondary);">Saha:</span>' +
          _kilitliSiteChip(-1, 'Tümü (' + _kilitliList.length + ' hücre · ' + _kilitliOpenSiteCount() + ' saha)', 0, !_kilitliSiteFilter);
        _kilitliSiteKeys.forEach((s, i) => {
          const lbl = s + ' (' + agg[s].open + '/' + agg[s].total +
            (agg[s].manual ? ' · 🖐' + agg[s].manual : '') + ')';
          chips += _kilitliSiteChip(i, lbl, agg[s].open, _kilitliSiteFilter === s);
        });
        chips += '</div>';
      }
      if (_kilitliSiteFilter) shown = shown.filter(e => (e.site || ('NE ' + (e.ne || '?'))) === _kilitliSiteFilter);
      if (String(q || '').trim()) {
        shown = shown.filter(e => _sahaMatch(q, [e.site, e.ne, e.cellId, e.band,
          _sahaBandMeta(e.band || 'diger').label, e.rat, e.cellName, e.cmd, _kilitliStateLabel(e)]));
      }
      // SAHA bazlı gruplar + sıralama (başlığa tıklanmadıysa en yeni işlem üstte)
      _kilitliGroups = _kilitliSiteGroups(shown);
      const sortKey = _SAHA_SORT.kilitli && _SAHA_SORT.kilitli.key;
      if (sortKey && _KILITLI_VAL[sortKey]) {
        _kilitliGroups = _sahaSortRows('kilitli', _kilitliGroups, _KILITLI_VAL);
      } else {
        _kilitliGroups.sort((a, b) => String(b.lastTs || '').localeCompare(String(a.lastTs || '')));
      }

      const note = document.getElementById('kilitli-note');
      const manualN = _kilitliList.filter(e => e.origin === 'manual').length;
      if (note) note.textContent = _kilitliGroups.length + ' saha · ' + shown.length + '/' + _kilitliList.length + ' hücre' +
        (_kilitliSiteFilter ? ' · saha: ' + _kilitliSiteFilter : '') +
        (manualN ? ' · 🖐 ' + manualN + ' elle eklenmiş' : '');
      if (!_kilitliGroups.length) {
        wrap.innerHTML = chips + '<div style="font-size:0.82rem; color:var(--text-secondary); padding:0.6rem 0;">' +
          'Bu filtreye uyan kayıt yok ("yalnız hâlâ kapalı olanlar" işaretini ya da saha filtresini kaldırabilirsiniz).</div>';
        return;
      }

      const groups = _kilitliGroups;
      wrap.innerHTML = chips +
        '<div style="max-height:' + SAHA_TABLE_MAX_H + '; overflow:auto;">' +
        '<table style="border-collapse:separate; border-spacing:0; font-size:0.78rem; background:rgba(0,0,0,0.15);">' +
        '<thead><tr style="text-align:left;">' +
          _sahaTh('kilitli', 'state', 'Durum') + _sahaTh('kilitli', 'site', 'Saha') +
          _sahaTh('kilitli', 'ne', 'NE') + _sahaTh('kilitli', 'cells', 'Hücre (kapalı/toplam)') +
          _sahaTh('kilitli', 'band', 'Kademeler') + _sahaTh('kilitli', 'ts', 'Son işlem') +
          _sahaTh('kilitli', 'rat', 'RAT') + _sahaTh('kilitli', 'note', 'Not') +
          _sahaTh('kilitli', 'cmd', 'Komut') + '<th style="padding:0.3rem 0.45rem;">İşlem</th>' +
        '</tr></thead><tbody>' +
        groups.map((grp, gi) => {
          const st = _kilitliGroupState(grp);
          const stTxt = st === 'closed' ? '<span style="color:#fca5a5; font-weight:700;">🔒 ' + grp.closed + ' KAPALI</span>'
            : st === 'fail' ? '<span style="color:#fbbf24; font-weight:700;">⚠️ BAŞARISIZ</span>'
            : '<span style="color:#6ee7b7; font-weight:700;">🔼 AÇILDI</span>';
          const srcTxt = (grp.manual ? ' <span title="' + grp.manual + ' kayıt elle eklendi (başka kullanıcı/OSS tarafı kapatmış olabilir)" ' +
              'style="color:#fdba74; font-weight:700; font-size:0.72rem;">🖐 ' + grp.manual + '</span>' : '') +
            (grp.dea ? ' <span title="' + grp.dea + ' kayıt bizim DEA komutumuzla kapatıldı" ' +
              'style="color:#5eead4; font-weight:700; font-size:0.72rem;">🔒 ' + grp.dea + '</span>' : '');
          const cellTip = grp.entries.map(e => String(e.cellId) + ' ' + (e.rat || '') + ' ' + (e.cellName || '') +
            ' · ' + _kilitliStateShort(_kilitliStateOf(e))).join('\n');
          const notes = grp.notes.length ? grp.notes.join(' · ') : '-';
          const cmds = grp.cmds.length ? grp.cmds.join(' ') : '-';
          return '<tr style="border-bottom:1px solid rgba(255,255,255,0.06);' + (grp.closed ? '' : ' opacity:0.7;') + '">' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + stTxt + srcTxt + '</td>' +
            '<td style="padding:0.3rem 0.45rem; max-width:260px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-weight:700;" title="' + _esc(grp.site || '') + '">' + _esc(grp.site || '-') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap; font-weight:700;">' + _esc(grp.ne || '-') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;" title="' + _esc(cellTip) + '">' +
              '<span style="color:#fca5a5; font-weight:700;">' + grp.closed + '</span>/' + grp.count +
              (grp.reopened ? ' · 🔼' + grp.reopened : '') + (grp.fail ? ' · ⚠️' + grp.fail : '') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(_kilitliGroupBands(grp)) + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(_kilitliTime(grp.lastTs)) + '</td>' +
            '<td style="padding:0.3rem 0.45rem; white-space:nowrap;">' + _esc(Object.keys(grp.rats).join(', ') || '-') + '</td>' +
            '<td style="padding:0.3rem 0.45rem; max-width:220px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:#e9d5ff;" title="' + _esc(notes) + '">' + _esc(notes) + '</td>' +
            '<td style="padding:0.3rem 0.45rem; font-family:ui-monospace,Consolas,monospace; color:#a5f3fc; max-width:240px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' + _esc(cmds) + '">' + _esc(cmds) + '</td>' +
            '<td style="padding:0.3rem 0.3rem; white-space:nowrap;" nowrap>' +
              '<button onclick="kilitliGoToGroupIdx(' + gi + ')" title="Sahayı 🔍 Saha sekmesinde aç (alarmlarda kapandığını gör)" ' +
                'style="padding:0.15rem 0.45rem; border-radius:6px; cursor:pointer; font-size:0.72rem; background:rgba(20,184,166,0.16); border:1px solid rgba(20,184,166,0.45); color:#5eead4;">🎯 Git</button> ' +
              '<button onclick="kilitliActivateGroupIdx(' + gi + ')" title="Bu sahanın KAPALI hücrelerini MML ile yeniden AKTİVE et (LTE: ACT CELL · NR: ACT NRCELL). Önce ön kontrol, sonra onay." ' +
                'style="padding:0.15rem 0.45rem; border-radius:6px; cursor:pointer; font-size:0.72rem; background:rgba(16,185,129,0.16); border:1px solid rgba(16,185,129,0.45); color:#6ee7b7;">🟢 Aktive Et' +
                (grp.closed ? ' (' + grp.closed + ')' : '') + '</button> ' +
              '<button onclick="kilitliRemoveGroupIdx(' + gi + ')" title="Sahayı listeden çıkar (sahadaki hücreler etkilenmez)" ' +
                'style="padding:0.15rem 0.45rem; border-radius:6px; cursor:pointer; font-size:0.72rem; background:rgba(239,68,68,0.14); border:1px solid rgba(239,68,68,0.4); color:#fca5a5;">✖</button>' +
            '</td>' +
          '</tr>';
        }).join('') +
        '</tbody></table></div>';
    }

    // Kilitli Sahalar sütunlarının sıralama değerleri (artık SAHA bazlı gruplar üzerinde)
    const _KILITLI_STATE_ORDER = { closed: 0, fail: 1, reopened: 2 };
    const _KILITLI_VAL = {
      state: g => _KILITLI_STATE_ORDER[_kilitliGroupState(g)] != null ? _KILITLI_STATE_ORDER[_kilitliGroupState(g)] : 9,
      site: g => _sahaTr(g.site),
      ne: g => _sahaTr(g.ne),
      cells: g => g.closed * 1000 + g.count,
      band: g => { const ks = Object.keys(g.bands); const i = _SAHA_BANDS.findIndex(b => ks.indexOf(b.key) !== -1); return i < 0 ? 99 : i; },
      ts: g => String(g.lastTs || ''),
      rat: g => _sahaTr(Object.keys(g.rats).join(' ')),
      note: g => _sahaTr(g.notes.join(' ')),
      cmd: g => _sahaTr(g.cmds.join(' '))
    };

    // ===== COLUMN VISIBILITY SETTINGS =====
    const DEFAULT_COLUMN_SETTINGS = {
      tip: true,
      saha: true,
      il: true,
      ilce: true,
      mahalle: true,
      tarih: true,
      saat: true,
      neden: true,
      extra: true
    };

    let _columnSettings = { ...DEFAULT_COLUMN_SETTINGS };

    // Liste sekmelerinin çekirdek sütunları: dördü birden gizlenirse tablo başlıksız/boş
    // görünür ("bana sahaları göstermiyor"). Kayıtlı ayar bozuksa bu dördü geri aç.
    const CORE_STATION_COLUMNS = ['saha', 'il', 'ilce', 'mahalle'];

    function _sanitizeColumnSettings(settings) {
      const clean = { ...DEFAULT_COLUMN_SETTINGS, ...(settings || {}) };
      const allHidden = !Object.keys(DEFAULT_COLUMN_SETTINGS).some(k => clean[k]);
      const coreHidden = CORE_STATION_COLUMNS.every(k => !clean[k]);
      if (allHidden) return { ...DEFAULT_COLUMN_SETTINGS };
      if (coreHidden) CORE_STATION_COLUMNS.forEach(k => { clean[k] = true; });
      return clean;
    }

    function initColumnSettings() {
      try {
        const saved = localStorage.getItem('userColumnSettings');
        if (saved) {
          _columnSettings = { ...DEFAULT_COLUMN_SETTINGS, ...JSON.parse(saved) };
        }
      } catch (e) {
        _columnSettings = { ...DEFAULT_COLUMN_SETTINGS };
      }
      // Bozuk kayıt (tüm sütunlar gizli) → tablo boş görünür; varsayılana dön ve düzeltilmiş
      // hâli kaydet ki bir sonraki açılışta da düzgün gelsin.
      const fixed = _sanitizeColumnSettings(_columnSettings);
      if (JSON.stringify(fixed) !== JSON.stringify(_columnSettings)) {
        _columnSettings = fixed;
        try { localStorage.setItem('userColumnSettings', JSON.stringify(_columnSettings)); } catch (e) {}
      }
      applyColumnSettings();
      syncSettingsModalCheckboxes();
    }

    function applyColumnSettings() {
      // Bozuk ayar tabloyu tamamen gizlemesin: tüm sütunlar gizliyse varsayılana dön.
      const fixed = _sanitizeColumnSettings(_columnSettings);
      if (JSON.stringify(fixed) !== JSON.stringify(_columnSettings)) {
        _columnSettings = fixed;
        try { localStorage.setItem('userColumnSettings', JSON.stringify(_columnSettings)); } catch (e) {}
      }
      let styleEl = document.getElementById('dynamic-column-styles');
      if (!styleEl) {
        styleEl = document.createElement('style');
        styleEl.id = 'dynamic-column-styles';
        document.head.appendChild(styleEl);
      }

      let cssRules = [];
      for (const [key, isVisible] of Object.entries(_columnSettings)) {
        if (!isVisible) {
          cssRules.push(`#results-table .col-${key} { display: none !important; }`);
        }
      }
      // Saha listesi Excel'inden gelen sütunlar TEK TEK gizlenebilir (col-x0, col-x1, …)
      extraColNames.forEach((name, i) => {
        if (!extraColVisible(name)) {
          cssRules.push(`#results-table .col-x${i} { display: none !important; }`);
        }
      });
      styleEl.textContent = cssRules.join('\n');
    }

    // ===== SAHA LİSTESİ EK SÜTUNLARI (Excel'den) — tek tek göster/gizle =====
    const EXTRA_COLS_STORAGE = 'userExtraColumnSettings';
    let _extraColSettings = {};   // { "DCNMS": false }  → yalnız GİZLİ olanlar saklanır

    function loadExtraColSettings() {
      try {
        const saved = localStorage.getItem(EXTRA_COLS_STORAGE);
        const parsed = saved ? JSON.parse(saved) : null;
        _extraColSettings = (parsed && typeof parsed === 'object') ? parsed : {};
      } catch (e) {
        _extraColSettings = {};
      }
    }

    function saveExtraColSettings() {
      try { localStorage.setItem(EXTRA_COLS_STORAGE, JSON.stringify(_extraColSettings)); } catch (e) {}
    }

    function extraColVisible(name) {
      return _extraColSettings[name] !== false;
    }

    function toggleExtraColumn(name, isVisible) {
      _extraColSettings[name] = !!isVisible;
      saveExtraColSettings();
      applyColumnSettings();
    }

    function setAllExtraColumns(isVisible) {
      extraColNames.forEach(name => { _extraColSettings[name] = !!isVisible; });
      saveExtraColSettings();
      applyColumnSettings();
      renderExtraColumnSettingsUI();
    }

    function resetExtraColumnSettings() {
      _extraColSettings = {};
      saveExtraColSettings();
      applyColumnSettings();
      renderExtraColumnSettingsUI();
    }

    function renderExtraColumnSettingsUI() {
      const box = document.getElementById('settings-extra-cols-container');
      const hint = document.getElementById('settings-extra-cols-hint');
      if (!box) return;
      box.innerHTML = '';
      if (!extraColNames.length) {
        if (hint) hint.style.display = '';
        return;
      }
      if (hint) hint.style.display = 'none';
      extraColNames.forEach(name => {
        const label = document.createElement('label');
        label.className = 'settings-checkbox-item';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = extraColVisible(name);
        cb.addEventListener('change', () => toggleExtraColumn(name, cb.checked));
        const span = document.createElement('span');
        span.textContent = name;
        span.title = name;
        span.style.cssText = 'overflow:hidden; text-overflow:ellipsis; white-space:nowrap;';
        label.appendChild(cb);
        label.appendChild(span);
        box.appendChild(label);
      });
    }

    // ===== SÜTUN SIRASI (tablo · sürükle veya ▲▼) =====
    const COLUMN_ORDER_STORAGE = 'userColumnOrder';
    const COLUMN_LABELS = {
      'col-tip': 'Tip', 'col-saha': 'Saha Adı', 'col-il': 'İl', 'col-ilce': 'İlçe',
      'col-mahalle': 'Mahalle', 'col-tarih': 'Tarih', 'col-saat': 'Saat Aralığı', 'col-neden': 'Neden / Alarm Adı'
    };
    const DEFAULT_COLUMN_ORDER = ['col-tip', 'col-saha', 'col-il', 'col-ilce', 'col-mahalle', 'col-tarih', 'col-saat', 'col-neden'];
    let _columnOrder = null;

    function loadColumnOrder() {
      try {
        const saved = JSON.parse(localStorage.getItem(COLUMN_ORDER_STORAGE) || 'null');
        _columnOrder = Array.isArray(saved) ? saved : null;
      } catch (e) { _columnOrder = null; }
    }
    function saveColumnOrder() {
      try { localStorage.setItem(COLUMN_ORDER_STORAGE, JSON.stringify(_columnOrder || [])); } catch (e) {}
    }
    // Geçerli sütun anahtarları (standart + Excel ek sütunları) kayıtlı sıra ile birleştirilir
    function getColumnOrder() {
      const all = DEFAULT_COLUMN_ORDER.concat(extraColNames.map((_, i) => 'col-x' + i));
      const stored = Array.isArray(_columnOrder) ? _columnOrder : [];
      const order = stored.filter(k => all.indexOf(k) !== -1);
      all.forEach(k => { if (order.indexOf(k) === -1) order.push(k); });
      return order;
    }
    function colKeyOf(el) {
      if (!el || !el.classList) return null;
      const extra = Array.prototype.slice.call(el.classList).find(c => /^col-x\d+$/.test(c));
      if (extra) return extra;
      return DEFAULT_COLUMN_ORDER.find(k => el.classList.contains(k)) || null;
    }
    function columnLabel(key) {
      const m = /^col-x(\d+)$/.exec(key);
      if (m) {
        const i = parseInt(m[1], 10);
        return (extraColNames[i] || ('Ek sütun ' + (i + 1))) + ' (Excel)';
      }
      return COLUMN_LABELS[key] || key;
    }
    // Başlık + tüm satır hücrelerini istenen sıraya göre yeniden dizer
    function applyColumnOrder() {
      const order = getColumnOrder();
      const rank = k => { const i = order.indexOf(k); return i === -1 ? 9999 : i; };
      const reorder = (parent, cells) => {
        cells.slice().sort((a, b) => rank(colKeyOf(a)) - rank(colKeyOf(b))).forEach(c => parent.appendChild(c));
      };
      const headRow = document.querySelector('#results-table thead tr');
      if (headRow) reorder(headRow, Array.prototype.slice.call(headRow.children));
      document.querySelectorAll('#results-table tbody tr').forEach(tr => {
        const cells = Array.prototype.slice.call(tr.children);
        if (cells.length < 2) return;   // boş durum satırı
        reorder(tr, cells);
      });
    }
    function moveColumn(key, dir) {
      const order = getColumnOrder();
      const i = order.indexOf(key);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= order.length) return;
      order.splice(i, 1);
      order.splice(j, 0, key);
      _columnOrder = order;
      saveColumnOrder();
      applyColumnOrder();
      renderColumnOrderUI();
    }
    function moveColumnBefore(fromKey, toKey) {
      const order = getColumnOrder();
      if (!fromKey || !toKey || fromKey === toKey) return;
      if (order.indexOf(fromKey) === -1 || order.indexOf(toKey) === -1) return;
      order.splice(order.indexOf(fromKey), 1);
      order.splice(order.indexOf(toKey), 0, fromKey);
      _columnOrder = order;
      saveColumnOrder();
      applyColumnOrder();
      renderColumnOrderUI();
    }
    function resetColumnOrder() {
      _columnOrder = null;
      try { localStorage.removeItem(COLUMN_ORDER_STORAGE); } catch (e) {}
      applyColumnOrder();
      renderColumnOrderUI();
      showToast('↔ Sütun sırası sıfırlandı.', 'info', 2500);
    }
    function renderColumnOrderUI() {
      const box = document.getElementById('settings-column-order-container');
      if (!box) return;
      const order = getColumnOrder();
      box.innerHTML = '';
      order.forEach((key, idx) => {
        const row = document.createElement('div');
        row.className = 'settings-checkbox-item';
        row.style.cssText = 'justify-content:flex-start; gap:0.45rem; padding:0.3rem 0.55rem;';
        const mk = (txt, title, dir, disabled) => {
          const b = document.createElement('button');
          b.type = 'button'; b.textContent = txt; b.title = title;
          b.className = 'btn secondary btn-sm';
          b.style.cssText = 'padding:0.05rem 0.4rem; font-size:0.7rem;';
          b.disabled = disabled;
          b.addEventListener('click', () => moveColumn(key, dir));
          return b;
        };
        row.appendChild(mk('▲', 'Sola taşı', -1, idx === 0));
        row.appendChild(mk('▼', 'Sağa taşı', 1, idx === order.length - 1));
        const span = document.createElement('span');
        span.textContent = columnLabel(key);
        span.style.flex = '1 1 auto';
        row.appendChild(span);
        box.appendChild(row);
      });
    }
    // Başlıkları fareyle sürükleyerek sıralama
    function initColumnDrag() {
      const headRow = document.querySelector('#results-table thead tr');
      if (!headRow) return;
      Array.prototype.slice.call(headRow.children).forEach(th => {
        const key = colKeyOf(th);
        if (!key) { th.draggable = false; return; }
        th.draggable = true;
        if (th.dataset.colDragInit) return;
        th.dataset.colDragInit = '1';
        th.addEventListener('dragstart', (e) => {
          if (isResizing || (e.target && e.target.classList && e.target.classList.contains('resizer'))) {
            e.preventDefault(); return;
          }
          e.dataTransfer.setData('text/plain', colKeyOf(th) || '');
          e.dataTransfer.effectAllowed = 'move';
          th.classList.add('col-dragging');
        });
        th.addEventListener('dragend', () => th.classList.remove('col-dragging'));
        th.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; });
        th.addEventListener('drop', (e) => {
          e.preventDefault();
          const fromKey = e.dataTransfer.getData('text/plain');
          const toKey = colKeyOf(th);
          if (fromKey && toKey) moveColumnBefore(fromKey, toKey);
        });
      });
    }

    // ===== 🛰️ RTN KASALARI (0.2.20 — yerel anlık görüntü; NMS'e İSTEK ATMAYIZ) =====
    // Veri: Api.rtn_overview() — yalnız diskten okur, ağ trafiği üretmez.
    // Eşleştirme: kasa adındaki kod ↔ saha Excel'i (sıfır başlangıcı kırılır:
    //   saha `GL35_02416_…` ↔ kasa `2416-RTN…`). Eşleşen = Akdeniz kapsamı.
    let _rtnData = null;          // rtn_overview yanıtı (tamamı)
    let _rtnFilter = 'bagli';     // varsayılan: Akdeniz kapsamı (sahaya bağlı kasalar)
    let _rtnQuery = '';
    let _rtnSortKey = 'saha';
    let _rtnSortDir = 1;
    let _rtnLoading = false;
    let _rtnSearchTimer = null;
    let _rtnRefreshing = false;   // ⬇️ anlık görüntü tazeleme sürüyor mu
    let _rtnView = 'tablo';       // 'tablo' | 'grafik'
    let _rtnSection = '';         // grafik bölüm filtresi (GL42, SR07 …)
    let _rtnGraph = null;         // grafik verisi + görüntülenme dönüşümü
    let _rtnLinks = [];           // ham link nesneleri (rtn_overview.links)
    let _rtnLinkPairs = [];       // grafikte çizilecek GERÇEK link çiftleri
    const RTN_ROW_LIMIT = 3000;   // 10.000 satır DOM'u yavaşlatır; fazlası "daha fazla" ile gelir
    let _rtnRowLimit = RTN_ROW_LIMIT;

    const RTN_COLS = [
      { key: 'saha',  label: 'Saha (Excel)' },
      { key: 'kod',   label: 'Kod' },
      { key: 'ad',    label: 'RTN Kasa Adı' },
      { key: 'cihaz', label: 'Cihaz' },
      { key: 'ip',    label: 'IP' },
      { key: 'ilce',  label: 'İlçe / İl' },
      { key: 'bolge', label: 'Bölge' },
      { key: 'id',    label: 'NMS ID' }
    ];

    // KAPSAM: anlık görüntü artık yalnız AKDENIZ(ANTALYA) alt ağından üretilir,
    // yani listedeki HER kasa Akdeniz bölgesindedir. Bu yüzden "diğer bölge" diye
    // bir filtre kalmadı: eşleşmeyen kasa = Akdeniz'de ama saha listenizde karşılığı yok.
    const RTN_FILTERS = [
      { key: 'bagli',  label: '🟢 Sahaya bağlı',        test: r => !!r.saha },
      { key: 'ayrik',  label: '⚪ Sahaya bağlanamayan', test: r => !r.saha },
      { key: 'coklu',  label: '🏬 Çoklu kasa',          test: r => (r.saha_kasa || 0) > 1 },
      { key: 'kodsuz', label: '❓ Kodu olmayan',         test: r => !(r.kod_eslestirme || []).length }
    ];

    // Tabloda 'Bölge' sütunu dardır: `AKDENIZ(ANTALYA)` gibi uzun adı kısaltır
    // (tam ad satır ipucunda ve CSV'de durur). Veriyi DEĞİŞTİRMEZ.
    function rtnRegionShort(b) {
      return String(b || '').replace(/\s*\(.*\)\s*$/, '');
    }

    function rtnInitTab() {
      if (!_rtnData && !_rtnLoading) { rtnLoad(false); return; }
      rtnRender();
    }

    async function rtnReload() {
      if (_rtnLoading) return;
      await rtnLoad(true);
    }

    async function rtnLoad(force) {
      if (_rtnLoading) return;
      if (_rtnData && !force) { rtnRender(); return; }
      _rtnLoading = true;
      const btn = document.getElementById('rtn-reload-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Okunuyor...'; }
      const tbl = document.getElementById('rtn-table');
      if (tbl) tbl.innerHTML = '<div class="no-files"><p>⏳ RTN kasaları okunuyor…</p></div>';
      try {
        const res = await _apiCall('rtn_overview');
        if (!res || !res.success) throw new Error((res && res.error) || 'RTN verisi alınamadı');
        _rtnData = res;
        _rtnRowLimit = RTN_ROW_LIMIT;
        // Saha listesi seçili değilse hiçbir kasa eşleşmez → varsayılan "Akdeniz"
        // filtresi boş tablo gösterip kafa karıştırmasın (kullanıcı yine filtreleyebilir).
        if (!res.station_source && _rtnFilter === 'bagli') _rtnFilter = 'tumu';
        const sayac = document.getElementById('rtn-count');
        if (sayac) sayac.textContent = (res.total || 0) + ' kasa' +
          (res.bolge ? ' · ' + res.bolge : '');
        rtnRender();
      } catch (e) {
        if (tbl) tbl.innerHTML = '<div class="no-files"><p>⚠️ ' + _esc((e && e.message) || e) + '</p></div>';
        showToast('RTN verisi alınamadı: ' + ((e && e.message) || e), 'error', 5000);
      } finally {
        _rtnLoading = false;
        if (btn) { btn.disabled = false; btn.textContent = '🔄 Yenile'; }
      }
    }

    function rtnSearch(v) {
      _rtnQuery = v || '';
      _rtnRowLimit = RTN_ROW_LIMIT;
      if (_rtnSearchTimer) clearTimeout(_rtnSearchTimer);
      _rtnSearchTimer = setTimeout(rtnRender, 180);
    }

    function rtnSetFilter(key) {
      _rtnFilter = key;
      _rtnRowLimit = RTN_ROW_LIMIT;
      rtnRender();
    }

    function rtnSort(key) {
      if (_rtnSortKey === key) _rtnSortDir = -_rtnSortDir;
      else { _rtnSortKey = key; _rtnSortDir = 1; }
      rtnRender();
    }

    function rtnMore() {
      _rtnRowLimit += 3000;
      rtnRender();
    }

    function _rtnFilteredRows() {
      if (!_rtnData) return [];
      const f = RTN_FILTERS.find(x => x.key === _rtnFilter);
      let rows = _rtnData.kasalar || [];
      if (f) rows = rows.filter(f.test);
      const q = normalizeTr(_rtnQuery || '');
      if (q) {
        rows = rows.filter(r => normalizeTr([r.saha, r.kod, r.ad, r.yer, r.cihaz, r.ip,
                                             r.ilce, r.il, r.bolge, r.id].join(' ')).indexOf(q) !== -1);
      }
      const k = _rtnSortKey, d = _rtnSortDir;
      rows = rows.slice().sort((a, b) => {
        if (k === 'saha_kasa') return ((a.saha_kasa || 0) - (b.saha_kasa || 0)) * d;
        const av = normalizeTr(String(a[k] == null ? '' : a[k]));
        const bv = normalizeTr(String(b[k] == null ? '' : b[k]));
        if (av < bv) return -d;
        if (av > bv) return d;
        return 0;
      });
      return rows;
    }

    function rtnRender() {
      const data = _rtnData;
      const oz = (data && data.ozet) || {};

      // Özet kartları
      const ozet = document.getElementById('rtn-ozet');
      if (ozet) {
        const cards = [
          { label: 'Toplam kasa (bölge)', value: (data && data.total) || 0, color: '#67e8f9', key: 'tumu' },
          { label: '🟢 Sahaya bağlı', value: oz.eslesen || 0, color: '#6ee7b7', key: 'bagli' },
          { label: '⚪ Sahaya bağlanamayan', value: oz.ayrik || 0, color: '#cbd5e1', key: 'ayrik' },
          { label: '🏬 Farklı saha', value: oz.saha_sayisi || 0, color: '#7dd3fc', key: '' },
          { label: '🏬 Çoklu kasa', value: (oz.coklu_saha || 0) + ' saha · ' + (oz.coklu_kasa || 0) + ' kasa', color: '#fbbf24', key: 'coklu' },
          { label: '❓ Kodu olmayan', value: oz.kodsuz || 0, color: '#f87171', key: 'kodsuz' }
        ];
        ozet.innerHTML = cards.map(c => `
          <button class="rtn-card" onclick="rtnSetFilter('${c.key || _rtnFilter}')"
            style="cursor:pointer; text-align:left; padding:0.4rem 0.7rem; border-radius:8px;
            background:rgba(255,255,255,0.04); border:1px solid rgba(255,255,255,0.10);
            border-left:3px solid ${c.color}; min-width:120px;">
            <div style="font-size:0.68rem; color:var(--text-secondary); white-space:nowrap;">${c.label}</div>
            <div style="font-size:1.05rem; font-weight:700; color:${c.color};">${c.value}</div>
          </button>`).join('');
      }

      // Filtre butonları
      const fl = document.getElementById('rtn-filters');
      if (fl) {
        const all = [{ key: 'tumu', label: '🗂️ Tümü' }].concat(RTN_FILTERS);
        fl.innerHTML = all.map(x => {
          const on = _rtnFilter === x.key;
          return `<button onclick="rtnSetFilter('${x.key}')"
            style="padding:0.28rem 0.6rem; font-size:0.75rem; border-radius:14px; cursor:pointer;
            background:${on ? 'rgba(34,211,238,0.22)' : 'rgba(255,255,255,0.05)'};
            border:1px solid ${on ? '#22d3ee' : 'rgba(255,255,255,0.12)'};
            color:${on ? '#67e8f9' : 'var(--text-secondary)'};">${x.label}</button>`;
        }).join('');
      }

      // Meta satırı
      const meta = document.getElementById('rtn-meta');
      if (meta && data) {
        const src = data.station_source
          ? 'Saha kaynağı: ' + _esc(data.station_source) + ' (' + (data.station_count || 0) + ' saha)'
          : '⚠️ Saha listesi seçilmedi — 📂 Dosya Seç ile seçin (eşleşme ona göre yapılır)';
        meta.innerHTML = '📍 <strong style="color:#67e8f9;">Bölge: ' +
          _esc(data.bolge || 'AKDENIZ(ANTALYA)') + '</strong>' +
          (data.root ? ' <span style="opacity:0.7;">(alt ağ ' + _esc(data.root) + ')</span>' : '') +
          ' · ' + src + ' · Anlık görüntü: ' + _esc(data.snapshot_file || '') +
          ' (' + _esc(data.snapshot_at || '') + ')';
      }

      // Tablo
      const tbl = document.getElementById('rtn-table');
      if (!tbl) return;
      if (!data) { tbl.innerHTML = ''; return; }
      if (_rtnView === 'grafik') { _rtnGraphBind(); rtnGraphBuild(); return; }
      const rows = _rtnFilteredRows();
      const note = document.getElementById('rtn-result-note');
      if (note) {
        note.innerHTML = '<strong style="color:#67e8f9;">' + rows.length + '</strong> kasa gösteriliyor' +
          (rows.length > _rtnRowLimit ? ' (ilk ' + _rtnRowLimit + ' satır — tabloyu kısaltmak için arama/filtre kullanın)' : '');
      }
      if (!rows.length) {
        tbl.innerHTML = '<div class="no-files"><p>Bu filtreyle eşleşen kasa yok.</p></div>';
        return;
      }
      const head = '<tr>' + RTN_COLS.map(c => {
        const arrow = _rtnSortKey === c.key ? (_rtnSortDir > 0 ? ' ▲' : ' ▼') : '';
        return `<th onclick="rtnSort('${c.key}')" title="Sırala"
          style="cursor:pointer; white-space:nowrap; position:sticky; top:0; z-index:1;
          background:#111827; padding:0.3rem 0.5rem; text-align:left; font-size:0.74rem;
          color:#67e8f9; border-bottom:1px solid rgba(34,211,238,0.35); overflow:hidden;
          text-overflow:ellipsis;">${c.label}${arrow}</th>`;
      }).join('') + '</tr>';
      // table-layout:fixed + colgenişlikleri → sütunlar ASLA üst üste binmez;
      // taşan metin kesilir, tam hâli için satıra fareyi getirin (title).
      const colw = [21, 7, 25, 11, 10, 12, 7, 7];
      const cols = '<colgroup>' + RTN_COLS.map((c, i) =>
        `<col style="width:${colw[i] || 8}%;">`).join('') + '</colgroup>';
      const cell = (txt, extra) => `<td title="${_esc(txt)}"
        style="padding:0.25rem 0.5rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;
        vertical-align:top; ${extra || ''}">${txt}</td>`;
      const shown = rows.slice(0, _rtnRowLimit);
      const body = shown.map(r => {
        const bagli = !!r.saha;
        const sahaHtml = bagli
          ? _esc(r.saha) + ((r.saha_kasa || 0) > 1
              ? ` <span style="font-size:0.64rem; padding:0 0.28rem; border-radius:8px; background:rgba(251,191,36,0.18);
                  border:1px solid rgba(251,191,36,0.4); color:#fbbf24;">${r.saha_kasa}</span>` : '')
          : '<span style="color:#64748b;">—</span>';
        const yeri = [r.ilce, r.il].filter(Boolean).join(' / ');
        return `<tr style="border-bottom:1px solid rgba(255,255,255,0.06);">` +
          cell(sahaHtml, `font-size:0.75rem; color:${bagli ? '#6ee7b7' : '#94a3b8'};`) +
          cell(_esc(r.kod || ''), 'font-size:0.75rem;') +
          cell(_esc(r.ad || ''), 'font-size:0.75rem; white-space:normal; min-width:0;') +
          cell(_esc(r.cihaz || ''), 'font-size:0.73rem; color:var(--text-secondary);') +
          cell(_esc(r.ip || ''), 'font-size:0.72rem; font-family:ui-monospace,Consolas,monospace;') +
          cell(_esc(yeri), 'font-size:0.73rem; color:var(--text-secondary);') +
          cell(_esc(bagli ? rtnRegionShort(r.bolge) : 'ayrık'),
               `font-size:0.72rem; color:${bagli ? '#6ee7b7' : '#94a3b8'};`) +
          cell(_esc(r.id || ''), 'font-size:0.7rem; font-family:ui-monospace,Consolas,monospace; color:var(--text-secondary);') +
          `</tr>`;
      }).join('');
      let more = '';
      if (rows.length > _rtnRowLimit) {
        more = `<div style="text-align:center; margin-top:0.5rem;">
          <button class="btn secondary" onclick="rtnMore()" style="padding:0.35rem 1rem; font-size:0.78rem;">
            ⬇️ Daha fazla göster (${rows.length - _rtnRowLimit} kasa kaldı)</button></div>`;
      }
      tbl.innerHTML = `<table style="width:100%; min-width:1000px; table-layout:fixed; border-collapse:collapse; font-size:0.76rem;">
        ${cols}<thead>${head}</thead><tbody>${body}</tbody></table>${more}`;
    }

    // ⬇️ Anlık görüntüyü tazele: 0.2.20 sekmesinden TEK SEFERLİK okuma (NMS'e
    // düzenli yoklama YOK). 401/403 gelirse sunucu tarafı hemen durur ve mevcut
    // dosya değiştirilmez — oturum düşmesin diye bilinçli olarak dar kapsamlı.
    function rtnSnapshotBusy(on, text) {
      const btn = document.getElementById('rtn-snapshot-btn');
      const st = document.getElementById('rtn-snapshot-status');
      if (btn) {
        btn.disabled = !!on;
        btn.textContent = on ? '⏳ Okunuyor...' : '⬇️ Anlık görüntüyü tazele';
      }
      if (st) {
        st.innerHTML = on
          ? '<span style="color:#67e8f9;">' + _esc(text || '⏳ 0.2.20 okunuyor…') + '</span>'
          : _esc(text || '');
      }
    }

    async function rtnRefreshSnapshot() {
      if (_rtnRefreshing) return;
      const parca = Math.ceil(((_rtnData && _rtnData.total) || 3792) / 100);
      const msg = '⬇️ Anlık görüntü 0.2.20\'ten yeniden okunacak.\n\n' +
        '• KAPSAM: AKDENIZ(ANTALYA) alt ağı (RTN_SUBNET altında) — tüm Türkiye DEĞİL\n' +
        '• Chrome\'da RTN (0.2.20 / webswing) sekmesi açık olmalı\n' +
        '• ~' + (parca + 1) + ' parça istek gider (' + (parca * 100) + ' kasa civarı)\n' +
        '• 401/403 gelirse okuma HEMEN durur ve mevcut dosya değiştirilmez\n' +
        '• Eski dosya bench/rtn_nes_prev.json olarak yedeklenir\n\n' +
        'Devam edilsin mi?';
      if (!window.confirm(msg)) return;
      _rtnRefreshing = true;
      rtnSnapshotBusy(true, '⏳ 0.2.20 okunuyor… (bitince burada görünecek)');
      try {
        const res = await _apiCall('rtn_refresh_snapshot');
        if (!res || !res.success) {
          const err = (res && res.error) || 'bilinmeyen hata';
          rtnSnapshotBusy(false, (res && res.aborted ? '⛔ ' : '⚠️ ') + err);
          showToast('RTN tazeleme başarısız: ' + err, 'error', 9000);
          return;
        }
        rtnSnapshotBusy(false, '✅ ' + res.okunan + ' kasa okundu' +
          (res.bolge ? ' · ' + res.bolge : '') + ' · ' +
          (res.requests || 0) + ' istek · ' + (res.cekim || '') +
          (res.yedek ? ' · yedek: ' + res.yedek : ''));
        showToast('✅ RTN anlık görüntüsü tazelendi (' + res.okunan + ' kasa' +
          (res.bolge ? ' · ' + res.bolge : '') + ').', 'success', 5000);
        await rtnLoad(true);
      } catch (e) {
        const err = (e && e.message) || e;
        rtnSnapshotBusy(false, '⚠️ ' + err);
        showToast('RTN tazeleme hatası: ' + err, 'error', 8000);
      } finally {
        _rtnRefreshing = false;
      }
    }

    // ===== 🕸️ GRAFİK GÖRÜNÜMÜ =====
    // DÜRÜST SINIR: 0.2.20'teki radyo link (wavelink) verisi alınamıyor (komutlar 401
    // dönüyor). Bu yüzden grafikte UYDURMA link ÇİZİLMEZ. Çizilen bağlantılar yalnız
    // GERÇEK olgulardır:  • aynı sahadaki kasalar (aynı yerde)  • aynı bölüm (GL42/SR07…)
    // Kullanıcının uyarısı gereği sarı renk kullanılmaz.
    const RTN_GRAPH_MAX = 4500;      // canvas bu yoğunlukta rahat çalışıyor (etiketler bütçeli)
    let _rtnSectionChosen = false;   // kullanıcı bölüm seçicisine dokundu mu (otomatik seçim yapma)

    function rtnModelTag(cihaz) {
      const t = String(cihaz || '').trim().split(/\s+/).pop();
      return /^\d{3}/.test(t) ? t : 'RTN';
    }

    function rtnModelColor(cihaz) {
      const t = rtnModelTag(cihaz);
      if (t.startsWith('380')) return '#f472b6';
      if (t.startsWith('950')) return '#22d3ee';
      if (t.startsWith('910')) return '#a78bfa';
      if (t.startsWith('905')) return '#fb923c';
      if (t.startsWith('310')) return '#94a3b8';
      return '#67e8f9';
    }

    function rtnSectionOf(ad) {
      const t = normalizeTr(String(ad || '')).split(/[\s\-_]+/);
      for (let i = 0; i < t.length; i++) {
        if (/^(?:EN|B|GL|SR|TN)\d{2}$/.test(t[i])) return t[i];
      }
      return '';
    }

    // Bölüm öneki (GL42/SR07/EN70 …) SAHA adında bulunur (kasa adı `A4153-RTN…
    // biçimindedir ve önek taşımaz). Saha yoksa kasa adına bakılır.
    function rtnRowSection(r) {
      return rtnSectionOf(r.saha) || rtnSectionOf(r.ad);
    }

    function rtnSetView(v) {
      _rtnView = (v === 'grafik') ? 'grafik' : 'tablo';
      const tbl = document.getElementById('rtn-table');
      const wrap = document.getElementById('rtn-graph-wrap');
      const btn = document.getElementById('rtn-view-btn');
      const note = document.getElementById('rtn-result-note');
      const filters = document.getElementById('rtn-filters');
      if (tbl) tbl.style.display = (_rtnView === 'grafik') ? 'none' : '';
      if (wrap) wrap.style.display = (_rtnView === 'grafik') ? '' : 'none';
      if (btn) btn.textContent = (_rtnView === 'grafik') ? '📋 Tablo' : '🕸️ Grafik';
      if (note) note.style.display = (_rtnView === 'grafik') ? 'none' : '';
      if (filters) filters.style.display = '';
      if (_rtnView === 'grafik') {
        if (!_rtnData) { rtnLoad(false); return; }   // yüklenince rtnRender grafiği kurar
        _rtnGraphBind();
        rtnGraphBuild();
      }
    }

    // Bölüm listesi (grafik seçici) — mevcut filtrelenmiş satırlardan
    function rtnGraphSections() {
      const rows = _rtnFilteredRows();
      const c = {};
      rows.forEach(r => {
        const s = rtnRowSection(r) || '(bölümsüz)';
        c[s] = (c[s] || 0) + 1;
      });
      return Object.keys(c).sort((a, b) => c[b] - c[a] || a.localeCompare(b));
    }

    function rtnFillSectionSelect() {
      const sel = document.getElementById('rtn-graph-section');
      if (!sel) return;
      const secs = rtnGraphSections();
      const cur = _rtnSection || '';
      let html = '<option value="">Tüm bölümler</option>';
      secs.forEach(s => { html += '<option value="' + _esc(s) + '">' + _esc(s) + '</option>'; });
      sel.innerHTML = html;
      sel.value = secs.indexOf(cur) >= 0 ? cur : '';
      if (sel.value !== cur) _rtnSection = sel.value;
    }

    function rtnSetSection(s) {
      _rtnSection = s || '';
      _rtnSectionChosen = true;   // "Tüm bölümler" de bilinçli bir seçimdir → otomatik seçime dönme
      rtnGraphBuild();
    }

    // Satırlardan "küme" üretir: eşleşen kasalar SAHAYA göre gruplanır (bir sahada
    // birden fazla kasa olabilir); eşleşmeyen (ayrık) her kasa kendi kümesidir.
    function rtnClustersOf(rows) {
      const map = new Map();
      (rows || []).forEach(r => {
        const key = r.saha || ('*' + (r.ad || ''));
        if (!map.has(key)) map.set(key, { saha: r.saha, ilce: r.ilce, il: r.il, kasalar: [] });
        map.get(key).kasalar.push(r);
      });
      const out = Array.from(map.values());
      // Yerleşim sırası: BÖLÜM bazında grupla (aynı GL42/SR07 sahaları yan yana →
      // bölüm şeritleri anlamlı görünür), bölüm içinde çok kasalı sahalar önce.
      out.sort((a, b) => {
        const sa = rtnRowSection(a.kasalar[0]) || 'zzz';
        const sb = rtnRowSection(b.kasalar[0]) || 'zzz';
        if (sa !== sb) return sa < sb ? -1 : 1;
        if (a.kasalar.length !== b.kasalar.length) return b.kasalar.length - a.kasalar.length;
        return String(a.saha || a.kasalar[0].ad || '').localeCompare(
                 String(b.saha || b.kasalar[0].ad || ''));
      });
      return out;
    }

    function rtnGraphBuild() {
      if (!_rtnData) return;
      const data_links = _rtnData.links || [];
      rtnFillSectionSelect();
      const all = _rtnFilteredRows();
      let rows = _rtnSection
        ? all.filter(r => (rtnRowSection(r) || '(bölümsüz)') === _rtnSection)
        : all;
      // Çok fazla küme varsa hepsi okunmaz olur → EN BÜYÜK bölümü göster ve
      // seçiciye YAZ (sessizce veri kırpılmaz, kullanıcı "Tüm bölümler"e dönebilir).
      let otoBolum = '';
      if (!_rtnSection && !_rtnSectionChosen && rtnClustersOf(rows).length > 900) {
        const secs = rtnGraphSections().filter(s => s !== '(bölümsüz)');
        if (secs.length) {
          otoBolum = secs[0];
          _rtnSection = otoBolum;
          const sel = document.getElementById('rtn-graph-section');
          if (sel) sel.value = otoBolum;
          rows = all.filter(r => (rtnRowSection(r) || '(bölümsüz)') === _rtnSection);
        }
      }
      const toplam = rows.length;
      const clusters = rtnClustersOf(rows);
      let kesik = 0;
      if (clusters.length > RTN_GRAPH_MAX) { kesik = clusters.length - RTN_GRAPH_MAX; clusters.length = RTN_GRAPH_MAX; }

      // YERLEŞİM (kuvvet simülasyonu YOK → anında çizilir):
      //   Her BÖLÜM (GL42, SR07 …) bir "bulut"; bulut merkezleri bir çember üzerine,
      //   kapladıkları alan kadar açı alacak biçimde yerleştirilir. Bulut içindeki
      //   sahalar altın açı spiraliyle dağıtılır, kasalar sahanın etrafına dizilir.
      const secGroups = new Map();
      clusters.forEach(c => {
        const s = rtnRowSection(c.kasalar[0]) || '(bölümsüz)';
        if (!secGroups.has(s)) secGroups.set(s, []);
        secGroups.get(s).push(c);
      });
      const secs = Array.from(secGroups.entries()).map(([name, list]) => ({
        name: name, list: list, R: 30 + 21 * Math.sqrt(list.length)
      }));
      const totalR = secs.reduce((a, s) => a + s.R, 0) || 1;
      const ringR = Math.max(240, (totalR / (2 * Math.PI)) * 1.12);
      let ang0 = -Math.PI / 2;
      secs.forEach(s => {
        const step = (s.R / totalR) * Math.PI * 2;
        s.cx = Math.cos(ang0 + step / 2) * ringR;
        s.cy = Math.sin(ang0 + step / 2) * ringR;
        ang0 += step;
        s.hub = { x: s.cx, y: s.cy, r: s.R, bolum: s.name, section: true,
                  adet: s.list.reduce((a, c) => a + c.kasalar.length, 0) };
      });

      const nodes = [], hubs = [], links = [], secLinks = [];
      secs.forEach(sec => {
        hubs.push(sec.hub);
        secLinks.push({ a: sec.hub, b: null, kind: 'bolum', sec: sec });
        sec.list.forEach((c, i) => {
          const rr = (sec.list.length === 1) ? 0 : 15 * Math.sqrt(i + 0.6);
          const a = i * 2.39996;   // altın açı
          const cx = sec.cx + Math.cos(a) * rr;
          const cy = sec.cy + Math.sin(a) * rr;
          const r = rtnClusterRadius(c);
          const hub = { x: cx, y: cy, r: r, saha: c.saha, ilce: c.ilce, il: c.il,
                        adet: c.kasalar.length, bolge: c.kasalar[0].bolge,
                        bolum: sec.name, ad: c.kasalar[0].ad };
          hubs.push(hub);
          links.push({ a: sec.hub, b: hub, kind: 'bolum' });
          c.kasalar.forEach((k, j) => {
            const ka = (j / Math.max(1, c.kasalar.length)) * Math.PI * 2 - Math.PI / 2;
            const kr = c.kasalar.length === 1 ? 0 : r * 0.62;
            const nd = { x: cx + Math.cos(ka) * kr, y: cy + Math.sin(ka) * kr, kasa: k, hub: hub };
            nodes.push(nd);
            links.push({ a: hub, b: nd, kind: 'saha' });
          });
        });
      });
      _rtnGraph = { hubs: hubs, nodes: nodes, links: links, secLinks: secLinks,
                    secs: secs, kesik: kesik, toplam: toplam, otoBolum: otoBolum,
                    scale: 1, ox: 0, oy: 0, sel: null, hover: null };
      _rtnLinks = (data_links || []);
      rtnBuildLinkPairs();
      rtnGraphFit();
    }

    function rtnClusterRadius(c) {
      if (c.kasalar.length === 1) return 11;
      return Math.min(74, 13 + 7.5 * Math.sqrt(c.kasalar.length));
    }

    function rtnGraphCanvas() {
      const cv = document.getElementById('rtn-graph');
      if (!cv) return null;
      const w = cv.clientWidth || 800, h = cv.clientHeight || 540;
      const dpr = window.devicePixelRatio || 1;
      if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
        cv.width = Math.round(w * dpr);
        cv.height = Math.round(h * dpr);
      }
      return { cv: cv, ctx: cv.getContext('2d'), w: w, h: h, dpr: dpr };
    }

    function rtnGraphFit() {
      if (!_rtnGraph) return;
      const g = rtnGraphCanvas();
      if (!g || !_rtnGraph.hubs.length) return;
      let minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9;
      _rtnGraph.hubs.forEach(h => {
        minX = Math.min(minX, h.x - h.r); maxX = Math.max(maxX, h.x + h.r);
        minY = Math.min(minY, h.y - h.r); maxY = Math.max(maxY, h.y + h.r);
      });
      const pad = 46;
      const sx = (g.w - pad * 2) / Math.max(1, maxX - minX);
      const sy = (g.h - pad * 2) / Math.max(1, maxY - minY);
      _rtnGraph.scale = Math.max(0.06, Math.min(2.2, Math.min(sx, sy)));
      _rtnGraph.ox = pad - minX * _rtnGraph.scale + (g.w - pad * 2 - (maxX - minX) * _rtnGraph.scale) / 2;
      _rtnGraph.oy = pad - minY * _rtnGraph.scale + (g.h - pad * 2 - (maxY - minY) * _rtnGraph.scale) / 2;
      rtnGraphDraw();
    }

    function rtnGraphZoom(f) {
      if (!_rtnGraph) return;
      const g = rtnGraphCanvas();
      if (!g) return;
      const cx = g.w / 2, cy = g.h / 2;
      const s2 = Math.max(0.05, Math.min(8, _rtnGraph.scale * f));
      const k = s2 / _rtnGraph.scale;
      _rtnGraph.ox = cx - (cx - _rtnGraph.ox) * k;
      _rtnGraph.oy = cy - (cy - _rtnGraph.oy) * k;
      _rtnGraph.scale = s2;
      rtnGraphDraw();
    }

    function _rtnGraphXY(x, y) {
      const g = _rtnGraph;
      return [x * g.scale + g.ox, y * g.scale + g.oy];
    }

    function rtnGraphDraw() {
      const g = rtnGraphCanvas();
      if (!g || !_rtnGraph) return;
      const ctx = g.ctx;
      ctx.setTransform(g.dpr, 0, 0, g.dpr, 0, 0);
      ctx.clearRect(0, 0, g.w, g.h);
      const G = _rtnGraph;
      const showLabels = !!(document.getElementById('rtn-graph-labels') || {}).checked;
      const S = G.scale;

      // 1) Bağlantılar (en arkada): bölüm merkezi → saha (kesik), saha → kasa (düz)
      ctx.lineWidth = 1;
      G.links.forEach(l => {
        const a = _rtnGraphXY(l.a.x, l.a.y);
        if (!l.b) return;
        const b = _rtnGraphXY(l.b.x, l.b.y);
        ctx.beginPath();
        if (l.kind === 'bolum') {
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = 'rgba(148,163,184,0.22)';
        } else {
          ctx.setLineDash([]);
          ctx.strokeStyle = l.b.kasa.saha ? 'rgba(34,211,238,0.34)' : 'rgba(148,163,184,0.18)';
        }
        ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
        ctx.setLineDash([]);
      });

      // 1b) GERÇEK linkler (canlı `search.topo.ne.subnet.link` verisinden) — en üstte
      if (_rtnLinkPairs.length) {
        ctx.lineWidth = 1.7;
        _rtnLinkPairs.forEach(p => {
          const a = _rtnGraphXY(p.a.x, p.a.y), b = _rtnGraphXY(p.b.x, p.b.y);
          ctx.beginPath();
          ctx.strokeStyle = 'rgba(52,211,153,0.62)';
          ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
        });
      }

      // 2) Saha halkaları + bölüm merkezleri
      G.hubs.forEach(h => {
        const p = _rtnGraphXY(h.x, h.y);
        // Bölüm merkezi bir "başlık işareti"dir — bulut çapı kadar büyük daire çizilmez
        const rr = h.section ? Math.max(7, Math.min(18, h.r * S)) : Math.max(3.2, h.r * S);
        if (h.section) {
          ctx.beginPath();
          ctx.fillStyle = 'rgba(34,211,238,0.10)';
          ctx.arc(p[0], p[1], rr, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = 'rgba(34,211,238,0.75)';
          ctx.lineWidth = 1.8;
          ctx.stroke();
          h._p = p;
        } else if (h.adet > 1) {
          ctx.beginPath();
          ctx.strokeStyle = (h.bolge === 'AYRIK') ? 'rgba(148,163,184,0.5)' : 'rgba(34,211,238,0.55)';
          ctx.lineWidth = 1.5;
          ctx.arc(p[0], p[1], rr, 0, Math.PI * 2);
          ctx.stroke();
        }
      });

      // 4) Kasa düğümleri (model renkleri — sarı YOK)
      G.nodes.forEach(n => {
        const p = _rtnGraphXY(n.x, n.y);
        if (p[0] < -30 || p[0] > g.w + 30 || p[1] < -30 || p[1] > g.h + 30) return;
        const r = Math.max(2.6, 7 * Math.min(1.5, Math.max(0.55, S)));
        ctx.beginPath();
        ctx.fillStyle = rtnModelColor(n.kasa.cihaz);
        ctx.arc(p[0], p[1], r, 0, Math.PI * 2);
        ctx.fill();
        ctx.lineWidth = 1;
        ctx.strokeStyle = 'rgba(2,6,23,0.85)';
        ctx.stroke();
        n._p = p; n._r = r;
      });

      // 5) Etiketler (yalnız saha adları; düğüm sayısı azsa kasa adı da)
      ctx.font = '11px ui-sans-serif, system-ui, sans-serif';
      ctx.textBaseline = 'middle';
      if (showLabels) {
        // Etiket bütçesi: çok küme varsa ya da çok uzaksan yalnız çok kasalı sahalar
        // etiketlenir; üst üste binen etiketler ÇİZİLMEZ (ör. yoğun ızgarada okunamaz).
        const budget = (G.hubs.length <= 300 || S >= 0.5) ? 240 : 60;
        const kutu = [];
        let yazilan = 0;
        const sirali = G.hubs.slice().sort((a, b) => b.adet - a.adet);
        sirali.forEach(h => {
          if (yazilan >= budget) return;
          if (h.adet === 1 && (G.hubs.length > 300 && S < 0.5)) return;
          const p = _rtnGraphXY(h.x, h.y);
          if (p[0] < -140 || p[0] > g.w + 140 || p[1] < -20 || p[1] > g.h + 20) return;
          const txt = h.section ? ('▣ ' + (h.bolum || '') + '  ' + h.adet + ' kasa')
                                : ((h.saha || h.ad || '') + (h.adet > 1 ? ' (' + h.adet + ')' : ''));
          if (!txt) return;
          const label = txt.length > 30 ? txt.slice(0, 28) + '…' : txt;
          ctx.font = h.section ? 'bold 12px ui-sans-serif, system-ui, sans-serif'
                               : '11px ui-sans-serif, system-ui, sans-serif';
          const tx = h.section ? (p[0] - ctx.measureText(label).width / 2)
                               : (p[0] + Math.max(4, h.r * S) + 3);
          const ty = p[1] - (h.section ? (Math.min(18, h.r * S) + 13)
                                       : (h.adet > 1 ? Math.max(3, h.r * S) : 9));
          const w = ctx.measureText(label).width;
          const b = [tx - 1, ty - 7, tx + w + 1, ty + 7];
          const cakisik = kutu.some(k => !(b[2] < k[0] || b[0] > k[2] || b[3] < k[1] || b[1] > k[3]));
          if (cakisik) return;
          kutu.push(b); yazilan++;
          ctx.fillStyle = (h.bolge === 'AYRIK') ? 'rgba(203,213,225,0.78)' : 'rgba(110,231,183,0.92)';
          ctx.fillText(label, tx, ty);
        });
        if (G.nodes.length <= 320) {
          ctx.font = '10px ui-monospace, Consolas, monospace';
          G.nodes.forEach(n => {
            if (!n._p) return;
            ctx.fillStyle = 'rgba(226,232,240,0.80)';
            ctx.fillText(n.kasa.ad || '', n._p[0] + 9, n._p[1] + 9);
          });
        }
      }

      // 6) Seçim / imleç işaretleri
      if (G.sel && G.sel._p) {
        ctx.beginPath();
        ctx.strokeStyle = '#e2e8f0'; ctx.lineWidth = 2;
        ctx.arc(G.sel._p[0], G.sel._p[1], (G.sel._r || 7) + 4, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (G.hover && G.hover._p) {
        ctx.beginPath();
        ctx.strokeStyle = 'rgba(255,255,255,0.75)'; ctx.lineWidth = 1.4;
        ctx.arc(G.hover._p[0], G.hover._p[1], (G.hover._r || 7) + 3, 0, Math.PI * 2);
        ctx.stroke();
      }

      const info = document.getElementById('rtn-graph-info');
      if (info) {
        const sahaSayisi = G.hubs.filter(h => !h.section).length;
        info.textContent = G.nodes.length + ' kasa · ' + sahaSayisi + ' saha' +
          (_rtnLinkPairs.length ? ' · 🔗 ' + _rtnLinkPairs.length + ' GERÇEK link' : '') +
          (_rtnSection ? ' · bölüm ' + _rtnSection + (G.otoBolum ? ' (otomatik)' : '') : '') +
          (G.kesik ? ' · ⚠️ ' + G.kesik + ' küme çizilmedi (bölüm seçin)' : '') +
          ' · ölçek ' + S.toFixed(2);
      }
      const lg = document.getElementById('rtn-graph-legend');
      if (lg) {
        lg.innerHTML = '● model: ' +
          '<span style="color:#22d3ee;">950</span> · <span style="color:#f472b6;">380AX</span> · ' +
          '<span style="color:#a78bfa;">910</span> · <span style="color:#fb923c;">905</span> · ' +
          '<span style="color:#94a3b8;">310</span>' +
          ' &nbsp;|&nbsp; <span style="color:#6ee7b7;">yeşil etiket = sahaya bağlı</span> · ' +
          '<span style="color:#cbd5e1;">gri = sahaya bağlanamayan</span>' +
          ' &nbsp;|&nbsp; ' + (_rtnLinkPairs.length
            ? '<span style="color:#34d399;"><strong>yeşil kalın çizgi = GERÇEK link</strong></span> (' + _rtnLinkPairs.length + ') · '
            : '') +
          'çizgiler: <em>aynı saha</em> (düz) · <em>aynı bölüm</em> (kesik) — ' +
          '<strong>gerçek radyo linki DEĞİL</strong>' +
          (_rtnLinkPairs.length ? ''
            : ' (link dosyası yok; 🔗 Linkleri canlı çek ile alınır)');
      }
    }

    function rtnGraphPick(mx, my) {
      if (!_rtnGraph) return null;
      let best = null, bd = 14;
      _rtnGraph.nodes.forEach(n => {
        if (!n._p) return;
        const d = Math.hypot(n._p[0] - mx, n._p[1] - my);
        if (d < bd) { bd = d; best = n; }
      });
      return best;
    }

    function rtnGraphDetail(n) {
      const box = document.getElementById('rtn-graph-detail');
      if (!box) return;
      if (!n) { box.style.display = 'none'; return; }
      const k = n.kasa, h = n.hub;
      const satir = (l, v) => '<div><span style="color:var(--text-secondary);">' + l + ':</span> <strong>' + _esc(v) + '</strong></div>';
      box.style.display = '';
      box.innerHTML =
        '<div style="display:flex; align-items:center; gap:0.5rem; flex-wrap:wrap; margin-bottom:0.3rem;">' +
        '<span style="display:inline-block; width:11px; height:11px; border-radius:50%; background:' + rtnModelColor(k.cihaz) + ';"></span>' +
        '<strong style="color:#67e8f9;">' + _esc(k.ad) + '</strong>' +
        '<span style="font-size:0.72rem; padding:0.1rem 0.4rem; border-radius:8px; background:rgba(34,211,238,0.15); border:1px solid rgba(34,211,238,0.4);">' + _esc(rtnModelTag(k.cihaz)) + '</span>' +
        '<span style="flex:1;"></span>' +
        '<button class="btn secondary" onclick="rtnGraphCloseDetail()" style="padding:0.2rem 0.5rem; font-size:0.72rem;">✖ Kapat</button>' +
        '</div>' +
        satir('Saha', k.saha || '— (saha listesinde karşılığı yok)') + satir('İlçe / İl', [k.ilce, k.il].filter(Boolean).join(' / ') || '—') +
        satir('Cihaz', k.cihaz || '—') + satir('IP', k.ip || '—') + satir('NMS ID', k.id || '—') +
        satir('RTN no', k.no || '—') + satir('Bölüm', rtnSectionOf(k.ad) || '—') +
        '<div style="font-size:0.72rem; color:var(--text-secondary); margin-top:0.25rem;">' +
        'Bu kümede ' + h.adet + ' kasa var' + (h.adet > 1 ? ' (aynı sahada)' : '') + '.</div>';
    }

    function rtnGraphCloseDetail() {
      const box = document.getElementById('rtn-graph-detail');
      if (box) box.style.display = 'none';
      if (_rtnGraph) { _rtnGraph.sel = null; rtnGraphDraw(); }
    }

    function _rtnGraphBind() {
      const cv = document.getElementById('rtn-graph');
      if (!cv || cv.dataset.bound) return;
      cv.dataset.bound = '1';
      let drag = null;
      cv.addEventListener('wheel', e => {
        e.preventDefault();
        if (!_rtnGraph) return;
        const r = cv.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        const f = e.deltaY < 0 ? 1.12 : 0.89;
        const s2 = Math.max(0.05, Math.min(8, _rtnGraph.scale * f));
        const k = s2 / _rtnGraph.scale;
        _rtnGraph.ox = mx - (mx - _rtnGraph.ox) * k;
        _rtnGraph.oy = my - (my - _rtnGraph.oy) * k;
        _rtnGraph.scale = s2;
        rtnGraphDraw();
      }, { passive: false });
      cv.addEventListener('pointerdown', e => {
        if (!_rtnGraph) return;
        drag = { x: e.clientX, y: e.clientY, ox: _rtnGraph.ox, oy: _rtnGraph.oy, moved: 0 };
        cv.setPointerCapture(e.pointerId);
        cv.style.cursor = 'grabbing';
      });
      cv.addEventListener('pointermove', e => {
        if (!_rtnGraph) return;
        const r = cv.getBoundingClientRect();
        if (drag) {
          const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
          drag.moved = Math.max(drag.moved, Math.abs(dx) + Math.abs(dy));
          _rtnGraph.ox = drag.ox + dx;
          _rtnGraph.oy = drag.oy + dy;
          rtnGraphDraw();
          return;
        }
        const h = rtnGraphPick(e.clientX - r.left, e.clientY - r.top);
        if (h !== _rtnGraph.hover) { _rtnGraph.hover = h; rtnGraphDraw(); }
        cv.style.cursor = h ? 'pointer' : 'grab';
      });
      cv.addEventListener('pointerup', e => {
        const wasDrag = drag && drag.moved > 4;
        drag = null;
        cv.style.cursor = 'grab';
        if (wasDrag || !_rtnGraph) return;
        const r = cv.getBoundingClientRect();
        const n = rtnGraphPick(e.clientX - r.left, e.clientY - r.top);
        if (!n) { rtnGraphCloseDetail(); return; }
        _rtnGraph.sel = n;
        rtnGraphDraw();
        rtnGraphDetail(n);
      });
      cv.addEventListener('dblclick', () => rtnGraphFit());
    }

    // ===== 🔗 GERÇEK LİNKLER (canlıdan çekilen `search.topo.ne.subnet.link` verisi) =====
    // Alan adları doğrulanana kadar SAVUNMALI okunur: bilinen aday alanlardan uç
    // kimliği çıkarılır, kasalarla YALNIZ TAM eşleşme ile bağlanır (yanlış link çizilmez).
    function rtnLinkEnd(l, on, off) {
      if (l == null) return '';
      for (let i = 0; i < on.length; i++) {
        if (l[on[i]] != null && l[on[i]] !== '') return l[on[i]];
      }
      for (let i = 0; i < off.length; i++) {
        const v = l[off[i]];
        if (v == null || v === '') continue;
        if (typeof v === 'object') {
          const w = v.nativeId || v.id || v.name || v.neId || v.objId;
          if (w != null && w !== '') return w;
        }
        return v;
      }
      return '';
    }

    function rtnKasaIndex() {
      const map = new Map();
      _rtnGraph.nodes.forEach(n => {
        const k = n.kasa;
        const add = v => {
          const s = normalizeTr(String(v == null ? '' : v)).trim();
          if (s && !map.has(s)) map.set(s, n);
        };
        add(k.id); add(k.kod); add(k.ad); add(k.ip);
        const m = String(k.id || '').match(/NE=(\d+)/i);
        if (m) add(m[1]);
      });
      return map;
    }

    function rtnBuildLinkPairs() {
      const raw = (_rtnData && _rtnData.links) || _rtnLinks || [];
      if (!raw.length || !_rtnGraph) { _rtnLinkPairs = []; return; }
      const idx = rtnKasaIndex();
      const pairs = [];
      const gorulen = new Set();   // aynı çift iki kez çizilmesin
      raw.forEach(l => {
        const a = rtnLinkEnd(l, ['aEndNativeId', 'aNeNativeId', 'aEndId', 'aNeId', 'sourceNativeId',
                                 'source', 'a', 'from', 'neIdA'],
                               ['aEnd', 'aEndNe', 'sourceNe', 'ane', 'z']);
        const b = rtnLinkEnd(l, ['zEndNativeId', 'bEndNativeId', 'bNeNativeId', 'zEndId', 'bEndId',
                                 'bNeId', 'targetNativeId', 'target', 'b', 'to', 'neIdZ'],
                               ['zEnd', 'bEnd', 'bEndNe', 'targetNe', 'bne']);
        const na = idx.get(normalizeTr(String(a)).trim());
        const nb = idx.get(normalizeTr(String(b)).trim());
        if (na && nb && na !== nb) {
          const anahtar = [na.kasa.kod || na.kasa.ad, nb.kasa.kod || nb.kasa.ad].sort().join('|');
          if (gorulen.has(anahtar)) return;
          gorulen.add(anahtar);
          pairs.push({ a: na, b: nb, ad: l.name || l.linkName || l.displayName || '' });
        }
      });
      _rtnLinkPairs = pairs;
    }

    async function rtnFetchLinks() {
      // ⛔ 17.10.2026 KAPATILDI: doğrudan `search.topo.ne.subnet.link` (type=link) çağrısı
      // NMS oturumunu düşürdü (401 → kullanıcı anında login sayfasına atıldı). Artık
      // gerçek linkler PASİF yolla geliyor: kullanıcı topoloji sekmesinde gezerken
      // sayfanın KENDİ istekleri yakalanıp derlendi → 🗺️ Main Topology sekmesi.
      showToast('🔗 Link verisi artık 🗺️ Main Topology sekmesinde (pasif yakalama ile derlenir). ' +
                'Doğrudan komut güvenlik nedeniyle kapalıdır.', 'error', 9000);
    }

    function rtnExportCsv() {
      const rows = _rtnFilteredRows();
      if (!rows.length) { showToast('Aktarılacak kasa yok.', 'error'); return; }
      const cols = ['Saha (Excel)', 'Kod', 'RTN Kasa Adı', 'RTN No', 'Yer', 'Cihaz', 'IP',
                    'İlçe', 'İl', 'Bölge', 'O sahadaki kasa', 'NMS ID'];
      const data = rows.map(r => [r.saha || '', r.kod || '', r.ad || '', r.no || '', r.yer || '',
                                  r.cihaz || '', r.ip || '', r.ilce || '', r.il || '', r.bolge || '',
                                  r.saha_kasa || 0, r.id || '']);
      const csv = [cols].concat(data)
        .map(row => row.map(v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"').join(';')).join('\r\n');
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
      const tag = (_rtnFilter === 'bagli' ? 'SahayaBagli' : _rtnFilter === 'ayrik' ? 'Baglanamayan' : 'Tumu');
      const bolge = normalizeTr((_rtnData && _rtnData.bolge) || 'AKDENIZ').replace(/[^A-Za-z0-9]+/g, '');
      _mmlDownload('RTN_Kasalar_' + bolge + '_' + tag + '_' + stamp + '.csv', '\ufeff' + csv,
                   'text/csv;charset=utf-8');
    }

    // ===== 🗺️ RTN MAIN TOPOLOGY (pasif yakalanan kasa–kasa link grafiği) =====
    // Veri: Api.rtn_topology() — yalnız diskten okur (bench/rtn_topo_region.json).
    // Harita: seçilen sahanın NMS tuval koordinatları (posX/posY) + linkler; saha
    // dışına giden uçlar kısa "stub" olarak çizilir. Canlı alarm işaretleme, Tüm
    // Alarmlar okuyucusunun (rtnAlarmsFetch('alarm')) kayıtlarını NE kimliğiyle
    // kasalara bağlar. NMS'e bu sekmeden HİÇ istek atılmaz.
    let _rtnTopo = null;          // rtn_topology yanıtı (tamamı)
    let _rtnTopoLoading = false;
    let _rtnTopoCity = '';
    let _rtnTopoSaha = '';
    let _rtnTopoView = null;      // {ids, set, links, minX, minY, bw, bh, scale, ox, oy, lastW, lastH}
    let _rtnTopoHover = null;
    let _rtnTopoSel = null;
    let _rtnTopoAlarmMap = null;  // NE-no -> {sayi, sev, temiz} (canlı okuma)
    let _rtnTopoDrag = null;
    let _rtnTopoClickSuppress = false;
    let _rtnTopoBound = false;

    const RTN_TOPO_TIP_COLOR = { '310': '#38bdf8', '312': '#f59e0b', '313': '#6ee7b7',
                                 '303': '#a78bfa', '105': '#f472b6', '306': '#facc15' };

    function rtnTopoTipRenk(tip) {
      return RTN_TOPO_TIP_COLOR[String(tip || '')] || 'rgba(148,163,184,0.55)';
    }
    function rtnTopoTipAd(tip) {
      const t = String(tip || '');
      return (_rtnTopo && _rtnTopo.tip_ad && _rtnTopo.tip_ad[t]) || (t ? ('tip ' + t) : 'bilinmiyor');
    }

    function rtnTopoActivate(key) {
      if (key !== 'topo') return;
      if (!_rtnTopo && !_rtnTopoLoading) { rtnTopoLoad(false); return; }
      if (!_rtnTopoView) return;
      const g = rtnTopoCanvas();
      if (g && (g.w !== _rtnTopoView.lastW || g.h !== _rtnTopoView.lastH)) rtnTopoFit();
      else rtnTopoDraw();
    }

    async function rtnTopoLoad(force) {
      if (_rtnTopoLoading) return;
      if (_rtnTopo && !force) { rtnTopoRenderAll(); return; }
      _rtnTopoLoading = true;
      const btn = document.getElementById('rtn-topo-reload-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Okunuyor...'; }
      const st = document.getElementById('rtn-topo-status');
      if (st) st.textContent = '⏳ Topoloji verisi okunuyor…';
      try {
        const res = await _apiCall('rtn_topology');
        if (!res || !res.success) throw new Error((res && res.error) || 'Topoloji verisi alınamadı');
        _rtnTopo = res;
        if (force) _rtnTopoAlarmMap = null;   // taze dosyada eski işaretler kalmasın
        rtnTopoRenderAll();
        if (st) st.textContent = '';
      } catch (e) {
        if (st) st.textContent = '⚠️ ' + ((e && e.message) || e);
        showToast('Topoloji verisi alınamadı: ' + ((e && e.message) || e), 'error', 6000);
      } finally {
        _rtnTopoLoading = false;
        if (btn) { btn.disabled = false; btn.textContent = '🔄 Yenile'; }
      }
    }

    function rtnTopoCities() {
      const s = new Set();
      ((_rtnTopo && _rtnTopo.sahalar) || []).forEach(x => s.add(x.sehir || '(bilinmez)'));
      return Array.from(s).sort();
    }

    function rtnTopoRenderAll() {
      if (!_rtnTopo) return;
      const oz = _rtnTopo.ozet || {};
      const badge = document.getElementById('rtn-topo-badge');
      if (badge) {
        badge.className = 'live-badge on';
        badge.textContent = '● Disk';
        badge.title = (_rtnTopo.kaynak || '') + ' · çekim: ' + (_rtnTopo.olusturma || '-');
      }
      const sm = document.getElementById('rtn-topo-summary');
      if (sm) {
        const chip = (txt, c, bg, bd) => '<span style="font-size:0.72rem; font-weight:700; padding:0.12rem 0.5rem; border-radius:10px; background:' + bg + '; border:1px solid ' + bd + '; color:' + c + '; white-space:nowrap;">' + txt + '</span>';
        sm.innerHTML =
          chip('🏙️ ' + rtnTopoCities().length + ' şehir', '#c4b5fd', 'rgba(167,139,250,0.10)', 'rgba(167,139,250,0.3)') +
          chip('📍 ' + (oz.saha || 0) + ' saha', '#7dd3fc', 'rgba(56,189,248,0.10)', 'rgba(56,189,248,0.28)') +
          chip('📡 ' + (oz.kasa || 0) + ' kasa', '#6ee7b7', 'rgba(16,185,129,0.10)', 'rgba(16,185,129,0.28)') +
          chip('🔗 ' + (oz.link || 0) + ' link', '#fbbf24', 'rgba(245,158,11,0.10)', 'rgba(245,158,11,0.28)') +
          chip('🕒 ' + _esc(_rtnTopo.olusturma || '-'), '#9ca3af', 'rgba(255,255,255,0.05)', 'rgba(255,255,255,0.15)');
      }
      const city = document.getElementById('rtn-topo-city');
      if (city) {
        const cs = rtnTopoCities();
        if (!cs.includes(_rtnTopoCity)) _rtnTopoCity = cs[0] || '';
        city.innerHTML = cs.map(c => '<option value="' + _esc(c) + '">' + _esc(c) + '</option>').join('');
        city.value = _rtnTopoCity;
      }
      rtnTopoFillSahas();
    }

    function rtnTopoFillSahas() {
      const sel = document.getElementById('rtn-topo-saha');
      if (!sel) return;
      const list = ((_rtnTopo && _rtnTopo.sahalar) || [])
        .filter(x => (x.sehir || '(bilinmez)') === _rtnTopoCity);
      sel.innerHTML = list.map(x => '<option value="' + _esc(x.id) + '">' +
        _esc(x.ad) + ' — ' + x.kasa + ' kasa · ' + x.link + ' link</option>').join('');
      if (!list.some(x => x.id === _rtnTopoSaha)) {
        const best = list.slice().sort((a, b) => b.kasa - a.kasa)[0];
        _rtnTopoSaha = best ? best.id : '';
        _rtnTopoSel = null; _rtnTopoHover = null;
      }
      sel.value = _rtnTopoSaha;
      rtnTopoBuildView();
      rtnTopoDetail();
    }

    function rtnTopoCityChange() {
      const sel = document.getElementById('rtn-topo-city');
      _rtnTopoCity = sel ? sel.value : '';
      _rtnTopoSaha = '';
      _rtnTopoSel = null; _rtnTopoHover = null;
      rtnTopoFillSahas();
    }

    function rtnTopoSahaChange(id) {
      _rtnTopoSaha = id || '';
      _rtnTopoSel = null; _rtnTopoHover = null;
      rtnTopoBuildView();
      rtnTopoDetail();
    }

    function rtnTopoBuildView() {
      const cv = document.getElementById('rtn-topo-canvas');
      if (!cv) return;
      if (!_rtnTopo) { _rtnTopoView = null; rtnTopoDraw(); return; }
      const nodes = _rtnTopo.nodes || {};
      const ids = [];
      Object.keys(nodes).forEach(id => {
        if (String(nodes[id][6]) === String(_rtnTopoSaha)) ids.push(id);
      });
      const ic = new Set(ids);
      const links = [];
      ((_rtnTopo.links) || []).forEach(l => {
        const a = String(l[1]), b = String(l[2] || '');
        if (ic.has(a) || (b && ic.has(b))) links.push(l);
      });
      let minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9;
      ids.forEach(id => {
        const n = nodes[id];
        const x = Number(n[3] || 0), y = Number(n[4] || 0);
        if (isFinite(x)) { minX = Math.min(minX, x); maxX = Math.max(maxX, x); }
        if (isFinite(y)) { minY = Math.min(minY, y); maxY = Math.max(maxY, y); }
      });
      if (!ids.length || minX > maxX) { minX = 0; maxX = 100; }
      if (!ids.length || minY > maxY) { minY = 0; maxY = 100; }
      const mar = 26;
      _rtnTopoView = { ids: ids, set: ic, links: links,
                       minX: minX - mar, minY: minY - mar,
                       bw: Math.max(10, maxX - minX + 2 * mar),
                       bh: Math.max(10, maxY - minY + 2 * mar),
                       scale: 1, ox: 0, oy: 0, lastW: 0, lastH: 0 };
      rtnTopoBind();
      rtnTopoFit();
      rtnTopoLegend();
    }

    function rtnTopoCanvas() {
      const cv = document.getElementById('rtn-topo-canvas');
      if (!cv) return null;
      const w = cv.clientWidth || 800, h = cv.clientHeight || 520;
      const dpr = window.devicePixelRatio || 1;
      if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
        cv.width = Math.round(w * dpr);
        cv.height = Math.round(h * dpr);
      }
      return { cv: cv, ctx: cv.getContext('2d'), w: w, h: h, dpr: dpr };
    }


    function rtnTopoFit() {
      const v = _rtnTopoView;
      const g = rtnTopoCanvas();
      if (!v || !g) return;
      const pad = 36;
      v.scale = Math.max(0.05, Math.min(2.6, Math.min((g.w - pad * 2) / v.bw, (g.h - pad * 2) / v.bh)));
      const cx = v.minX + v.bw / 2, cy = v.minY + v.bh / 2;
      v.ox = g.w / 2 - cx * v.scale;
      v.oy = g.h / 2 - cy * v.scale;
      v.baseScale = v.scale;   // zoom katsayısı referansı (yazı/kutular buna göre büyür)
      rtnTopoDraw();
    }

    function rtnTopoEtiket(ad) {
      // "3766-RTN2483159_CAMLITEPE" -> "3766-CAMLITEPE"
      // Etiket: saha kodu + saha ismi; RTN numarası yazılmaz (kullanıcı isteği, 18.10.2026)
      const s = String(ad || '');
      const m = s.match(/^(.+?)-RTN\d+_(.+)$/);
      return m ? (m[1] + '-' + m[2]) : s;
    }

    function rtnTopoNodeKisa(n) {
      const ad = rtnTopoEtiket(String((n && n[0]) || ''));
      return ad.length > 34 ? ad.slice(0, 33) + '…' : ad;
    }

    function rtnTopoModelKisa(urun) {
      // "OptiX RTN 950A" -> "950A" (yeşil kutu içindeki kısa model etiketi)
      const s = String(urun || '').replace(/^OptiX\s+RTN\s*/i, '').trim();
      return s ? (s.length > 6 ? s.slice(0, 6) : s) : 'KASA';
    }

    function rtnTopoK() {
      // Zoom katsayısı: yazı/kutular sığdırma ölçeğine göre büyür/küçülür (0.5..4)
      const v = _rtnTopoView;
      if (!v || !v.scale) return 1;
      const b = v.baseScale || v.scale;
      return Math.max(0.5, Math.min(4, v.scale / b));
    }

    function rtnTopoDraw() {
      const g = rtnTopoCanvas();
      if (!g) return;
      const ctx = g.ctx;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, g.cv.width, g.cv.height);
      ctx.setTransform(g.dpr, 0, 0, g.dpr, 0, 0);
      const v = _rtnTopoView;
      if (!v || !_rtnTopo) {
        if (!_rtnTopo) {
          ctx.font = '12px system-ui'; ctx.fillStyle = 'rgba(148,163,184,0.8)';
          ctx.fillText('Topoloji verisi yükleniyor…', 20, 30);
        }
        return;
      }
      v.lastW = g.w; v.lastH = g.h;
      const nodes = _rtnTopo.nodes || {};
      const ext = _rtnTopo.ext || {};
      const cxm = v.minX + v.bw / 2, cym = v.minY + v.bh / 2;
      const k = rtnTopoK();   // zoom katsayısı: yazı/kutular zoom ile büyür
      // 1) linkler
      v.links.forEach(l => {
        const a = String(l[1]), b = String(l[2] || '');
        const na = nodes[a];
        if (!na) return;
        const ax0 = Number(na[3] || 0), ay0 = Number(na[4] || 0);
        const ax = v.ox + ax0 * v.scale, ay = v.oy + ay0 * v.scale;
        if (ax < -40 || ay < -40 || ax > g.w + 40 || ay > g.h + 40) return;
        const renk = rtnTopoTipRenk(l[3]);
        const nb = b ? nodes[b] : null;
        if (nb && v.set.has(b)) {
          if (b < a) return;   // aynı çizgi iki kez çizilmesin
          const bx = v.ox + Number(nb[3] || 0) * v.scale;
          const by = v.oy + Number(nb[4] || 0) * v.scale;
          ctx.strokeStyle = renk;
          ctx.lineWidth = Math.min(3, (String(l[3] || '') ? 1.7 : 1) * k);
          ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
        } else {
          // saha dışı/kross uç: kısa kesikli "stub" + eşkenar dörtgen
          let dx = ax0 - cxm, dy = ay0 - cym;
          const ln = Math.hypot(dx, dy) || 1;
          dx /= ln; dy /= ln;
          const sx = ax + dx * 26 * k, sy = ay + dy * 26 * k;
          ctx.strokeStyle = renk; ctx.lineWidth = Math.min(3, k);
          ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(sx, sy); ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = 'rgba(148,163,184,0.7)';
          const dr = 3.4 * k;
          ctx.beginPath();
          ctx.moveTo(sx, sy - dr); ctx.lineTo(sx + dr, sy);
          ctx.lineTo(sx, sy + dr); ctx.lineTo(sx - dr, sy);
          ctx.closePath(); ctx.fill();
          if (_rtnTopoSel === a || _rtnTopoHover === a) {
            const ad = nb ? String(nb[0]) : (b ? String((ext[b] || ['obj:' + b])[0]) : 'dış uç (bilinmiyor)');
            ctx.font = (10 * k).toFixed(1) + 'px system-ui'; ctx.fillStyle = '#cbd5e1';
            ctx.fillText(rtnTopoEtiket(ad), sx + 6 * k, sy + 3 * k);
          }
        }
      });
      // 2) dugumler — etiket: saha kodu + saha ismi; üst üste binen etiketler çizilmez
      const kutu = [], mr = 30 + 26 * k;
      v.ids.forEach(id => {
        const n = nodes[id];
        if (!n) return;
        const x = v.ox + Number(n[3] || 0) * v.scale;
        const y = v.oy + Number(n[4] || 0) * v.scale;
        if (x < -mr || y < -mr || x > g.w + mr || y > g.h + mr) return;
        const ne = String(n[1] || '');
        const ab = _rtnTopoAlarmMap ? _rtnTopoAlarmMap.get(ne) : null;
        const aktif = ab ? (ab.sayi || 0) : 0;
        const temiz = ab ? (ab.temiz || 0) : 0;
        const sel = _rtnTopoSel === id, hov = _rtnTopoHover === id;
        // NMS deseni: yeşil model kutusu; aktif alarmda dolgu severity rengi;
        // alarm düzelmişse (aktif yok) yeşil kutu + kırmızı çerçeve
        const bw = 24 * k, bh = 16 * k;
        const bx = x - bw / 2, by = y - bh / 2;
        let dolgu = '#10b981', cizgi = '#065f46', kalin = 1;
        if (aktif) { dolgu = _sahaSevColor(ab.sev); cizgi = 'rgba(0,0,0,0.4)'; }
        else if (temiz) { cizgi = '#ef4444'; kalin = 2; }
        kalin = Math.max(0.75, Math.min(3, kalin * k));
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(bx, by, bw, bh, 3 * k); else ctx.rect(bx, by, bw, bh);
        ctx.fillStyle = dolgu; ctx.fill();
        ctx.lineWidth = kalin; ctx.strokeStyle = cizgi; ctx.stroke();
        if (sel || hov) {   // seçim/hover halkası kutunun dışında
          ctx.lineWidth = Math.min(3, 2 * k);
          ctx.strokeStyle = sel ? '#fde047' : '#ffffff';
          ctx.beginPath();
          const rb = 2.5 * k;
          if (ctx.roundRect) ctx.roundRect(bx - rb, by - rb, bw + rb * 2, bh + rb * 2, 4.5 * k); else ctx.rect(bx - rb, by - rb, bw + rb * 2, bh + rb * 2);
          ctx.stroke();
        }
        ctx.font = 'bold ' + (7.5 * k).toFixed(1) + 'px system-ui'; ctx.fillStyle = '#ffffff';
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(rtnTopoModelKisa(n[5]), x, y + 0.5, bw - 5);
        ctx.textAlign = 'start'; ctx.textBaseline = 'alphabetic';
        if (aktif > 1) {   // alarm adedi rozeti (kutunun sağ üstü)
          const bcx = x + bw / 2 - 2 * k, bcy = y - bh / 2 - 2 * k;
          ctx.beginPath(); ctx.arc(bcx, bcy, 5.5 * k, 0, Math.PI * 2);
          ctx.fillStyle = '#b91c1c'; ctx.fill();
          ctx.font = 'bold ' + (8 * k).toFixed(1) + 'px system-ui'; ctx.fillStyle = '#ffffff';
          ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
          ctx.fillText(String(aktif), bcx, bcy + 0.5 * k);
          ctx.textAlign = 'start'; ctx.textBaseline = 'alphabetic';
        }
        const kisa = rtnTopoNodeKisa(n);
        ctx.font = ((sel || hov) ? 'bold ' : '') + (10 * k).toFixed(1) + 'px system-ui';
        const tw = ctx.measureText(kisa).width;
        const lx = x + bw / 2 + 4, ly = y + 3 * k;
        const kt = [lx - 1, ly - 10 * k, lx + tw + 1, ly + 3 * k];
        const zorla = sel || hov || aktif > 0;
        const cakisik = zorla ? false
          : kutu.some(k => kt[0] < k[2] && kt[2] > k[0] && kt[1] < k[3] && kt[3] > k[1]);
        if (!cakisik) {
          kutu.push(kt);
          ctx.fillStyle = aktif ? '#fecaca' : (temiz ? '#bbf7d0' : (sel ? '#fde047' : '#cbd5e1'));
          ctx.fillText(kisa, lx, ly);
        }
      });
      if (!v.ids.length) {
        ctx.font = '12px system-ui'; ctx.fillStyle = 'rgba(148,163,184,0.8)';
        ctx.fillText('Bu sahada kasa yok.', 20, 30);
      }
    }

    function rtnTopoLegend() {
      const el = document.getElementById('rtn-topo-legend');
      if (!el || !_rtnTopoView) return;
      const say = {};
      _rtnTopoView.links.forEach(l => { const t = String(l[3] || ''); say[t] = (say[t] || 0) + 1; });
      const parts = Object.keys(say).sort().map(t =>
        '<span style="display:inline-flex; align-items:center; gap:0.3rem;">' +
        '<span style="display:inline-block; width:18px; height:3px; border-radius:2px; background:' + rtnTopoTipRenk(t) + ';"></span>' +
        _esc(rtnTopoTipAd(t)) + ' · ' + say[t] + '</span>');
      parts.push('<span style="display:inline-flex; align-items:center; gap:0.3rem;">' +
        '<span style="display:inline-block; width:14px; height:10px; border-radius:2px; background:#10b981; border:1px solid #065f46;"></span>kasa (model yazılı)</span>');
      [1, 2, 3, 4].forEach(sv => parts.push('<span style="display:inline-flex; align-items:center; gap:0.3rem;">' +
        '<span style="display:inline-block; width:14px; height:10px; border-radius:2px; background:' + _sahaSevColor(sv) + ';"></span>' + _esc(_rtnSevLabel(sv)) + ' (aktif alarm)</span>'));
      parts.push('<span style="display:inline-flex; align-items:center; gap:0.3rem;">' +
        '<span style="display:inline-block; width:14px; height:10px; border-radius:2px; background:#10b981; border:2px solid #ef4444;"></span>yeşil + kırmızı çerçeve = düzelmiş alarm</span>');
      parts.push('<span>🔍 tık: kasa seç · tekerlek: yakınlaş · sürükle: kaydır</span>');
      el.innerHTML = parts.join('');
    }

    async function rtnTopoAlarmOverlay() {
      if (!_rtnTopo) { await rtnTopoLoad(false); if (!_rtnTopo) return; }
      const btn = document.getElementById('rtn-topo-alarm-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Alarm okunuyor...'; }
      try {
        await rtnAlarmsFetch('alarm', true);
        const st = _rtnAlarmState.alarm;
        if (!st || !st.loaded) throw new Error('alarm verisi okunamadı (Chrome\'da “Tüm Alarmlar” görünümü açık olmalı)');
        const map = new Map();
        (st.items || []).forEach(a => {
          let ne = null;
          const cand = [a.nativeMeDn, a.me, a.moi, a.id];
          for (let i = 0; i < cand.length && !ne; i++) {
            const m = String(cand[i] || '').match(/NE=(\d+)/i);
            if (m) ne = m[1];
          }
          if (!ne) return;
          const kayit = map.get(ne) || { sayi: 0, sev: 0, temiz: 0 };
          if (a.cleared) {
            kayit.temiz++;   // alarm düzelmiş → yeşil kutu + kırmızı çerçeve
          } else {
            kayit.sayi++;
            const sev = Number(a.sev) || 0;   // 1=L1 Kritik ... 4=L4 Uyarı
            if (sev > 0 && (!kayit.sev || sev < kayit.sev)) kayit.sev = sev;
          }
          map.set(ne, kayit);
        });
        _rtnTopoAlarmMap = map;
        let bizde = 0, duzelmis = 0;
        const nodes = _rtnTopo.nodes || {};
        Object.keys(nodes).forEach(id => {
          const kayit = map.get(String(nodes[id][1]));
          if (!kayit) return;
          if (kayit.sayi) bizde++;
          else if (kayit.temiz) duzelmis++;
        });
        showToast('🚨 Canlı alarm okundu: ' + bizde + ' kasa alarmlı' +
          (duzelmis ? (' · ' + duzelmis + ' kasada düzelmiş alarm') : '') + '.', 'success', 5000);
        rtnTopoDraw();
        rtnTopoDetail();
      } catch (e) {
        showToast('Canlı alarm işaretleme başarısız: ' + ((e && e.message) || e), 'error', 6000);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🚨 Canlı Alarm İşaretle'; }
      }
    }

    function rtnTopoSearch() {
      if (!_rtnTopo) { rtnTopoLoad(false); showToast('Topoloji verisi yükleniyor — birazdan yeniden deneyin.', 'error', 4000); return; }
      const inp = document.getElementById('rtn-topo-search');
      const q = String((inp && inp.value) || '').trim();
      const info = document.getElementById('rtn-topo-search-info');
      if (!q) { if (info) info.textContent = ''; return; }
      const nq = normalizeTr(q);
      const nodes = _rtnTopo.nodes || {};
      let hit = null;
      for (const id in nodes) {
        const n = nodes[id];
        const hay = normalizeTr(String(n[0] || '') + ' ' + rtnTopoEtiket(n[0]) + ' ' + String(n[1] || '') + ' ' + String(n[2] || ''));
        if (hay.includes(nq)) { hit = id; break; }
      }
      if (!hit) {
        if (info) info.textContent = '⚠️ bulunamadı';
        showToast('Kasa bulunamadı: ' + q, 'error', 4000);
        return;
      }
      const n = nodes[hit];
      const sahaId = String(n[6]);
      const saha = (_rtnTopo.sahalar || []).find(s => s.id === sahaId);
      if (saha) _rtnTopoCity = saha.sehir || _rtnTopoCity;
      _rtnTopoSaha = sahaId;
      const citySel = document.getElementById('rtn-topo-city');
      if (citySel) citySel.value = _rtnTopoCity;
      rtnTopoFillSahas();
      _rtnTopoSel = hit; _rtnTopoHover = hit;
      const v = _rtnTopoView, g = rtnTopoCanvas();
      if (v && g) {
        v.scale = Math.max(v.scale, 1.1);
        v.ox = g.w / 2 - Number(n[3] || 0) * v.scale;
        v.oy = g.h / 2 - Number(n[4] || 0) * v.scale;
        rtnTopoDraw();
      }
      rtnTopoDetail();
      if (info) info.textContent = '🎯 ' + rtnTopoEtiket(String(n[0])) + (saha ? (' — ' + saha.ad) : '');
    }

    function rtnTopoDetail() {
      const el = document.getElementById('rtn-topo-detail');
      if (!el) return;
      if (!_rtnTopoSel || !_rtnTopo || !(_rtnTopo.nodes || {})[_rtnTopoSel]) {
        el.style.display = 'none'; el.innerHTML = '';
        return;
      }
      const n = _rtnTopo.nodes[_rtnTopoSel];
      const nodes = _rtnTopo.nodes || {};
      const saha = (_rtnTopo.sahalar || []).find(s => s.id === String(n[6]));
      const bag = [];
      ((_rtnTopo.links) || []).forEach(l => {
        const a = String(l[1]), b = String(l[2] || '');
        if (a !== _rtnTopoSel && b !== _rtnTopoSel) return;
        const ob = a === _rtnTopoSel ? b : a;
        let ad = '—', sahaAd = '';
        if (ob && nodes[ob]) {
          ad = String(nodes[ob][0]);
          const s2 = (_rtnTopo.sahalar || []).find(s => s.id === String(nodes[ob][6]));
          sahaAd = s2 ? s2.ad : '';
        } else if (ob) {
          ad = String(((_rtnTopo.ext || {})[ob] || ['obj:' + ob])[0]);
          sahaAd = 'saha dışı';
        } else {
          ad = 'dış uç (bilinmiyor)';
          sahaAd = 'saha dışı';
        }
        bag.push({ ad: ad, saha: sahaAd, tip: rtnTopoTipAd(l[3]), tipK: String(l[3] || '') });
      });
      const ab = _rtnTopoAlarmMap ? _rtnTopoAlarmMap.get(String(n[1])) : null;
      const satir = bag.slice(0, 60).map(x =>
        '<div style="display:flex; gap:0.4rem; align-items:baseline; padding:0.12rem 0;">' +
        '<span style="display:inline-block; width:16px; height:3px; border-radius:2px; background:' + rtnTopoTipRenk(x.tipK) + '; flex:none;"></span>' +
        '<span style="font-weight:600;" title="' + _esc(x.ad) + '">' + _esc(rtnTopoEtiket(x.ad)) + '</span>' +
        '<span style="color:var(--text-secondary); font-size:0.74rem;">' +
        _esc(x.saha ? ('(' + x.saha + ')') : '') + ' · ' + _esc(x.tip) + '</span></div>').join('');
      el.innerHTML =
        '<div style="display:flex; align-items:center; gap:0.5rem; flex-wrap:wrap;">' +
        '<strong style="color:#6ee7b7;">📡 ' + _esc(rtnTopoEtiket(String(n[0]))) + '</strong>' +
        '<span style="color:var(--text-secondary); font-size:0.74rem;" title="NMS etiketi">' + _esc(String(n[0])) + '</span>' +
        (ab && ab.sayi ? '<span style="color:#fca5a5; font-weight:700;">🚨 ' + ab.sayi + ' aktif alarm' + (ab.sev ? ' — ' + _rtnSevLabel(ab.sev) : '') + '</span>' : '') +
        (ab && ab.temiz ? '<span style="color:#6ee7b7;">✔ ' + ab.temiz + ' düzelmiş alarm</span>' : '') +
        '<span style="color:var(--text-secondary);">IP ' + _esc(String(n[2] || '-')) + '</span>' +
        '<span style="color:var(--text-secondary);">ne ' + _esc(String(n[1] || '-')) + '</span>' +
        '<span style="color:var(--text-secondary);">' + _esc(String(n[5] || '')) + '</span>' +
        (saha ? '<span style="color:var(--text-secondary);">📍 ' + _esc(saha.sehir + ' / ' + saha.ad) + '</span>' : '') +
        '<button onclick="rtnTopoSelClear()" style="margin-left:auto; padding:0.2rem 0.55rem; border-radius:6px; cursor:pointer; font-size:0.74rem; background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.15); color:var(--text-primary);">✖ Kapat</button>' +
        '</div>' +
        '<div style="margin-top:0.35rem; color:var(--text-secondary); font-size:0.76rem;">🔗 ' +
        bag.length + ' link' + (bag.length > 60 ? ' (ilk 60 gösteriliyor)' : '') + ':</div>' +
        '<div style="max-height:190px; overflow:auto; margin-top:0.2rem;">' +
        (satir || '<span style="color:var(--text-secondary);">link yok</span>') + '</div>';
      el.style.display = '';
    }

    function rtnTopoSelClear() {
      _rtnTopoSel = null;
      rtnTopoDetail();
      rtnTopoDraw();
    }

    function rtnTopoHit(mx, my) {
      const v = _rtnTopoView;
      if (!v || !_rtnTopo) return null;
      const nodes = _rtnTopo.nodes || {};
      const k = rtnTopoK();
      const halfW = 12 * k + 3, halfH = 8 * k + 3;   // kutunun yarısı + tıklama payı
      let best = null, bestD = Infinity;
      v.ids.forEach(id => {
        const n = nodes[id];
        if (!n) return;
        const x = v.ox + Number(n[3] || 0) * v.scale;
        const y = v.oy + Number(n[4] || 0) * v.scale;
        if (Math.abs(x - mx) > halfW || Math.abs(y - my) > halfH) return;
        const d = (x - mx) * (x - mx) + (y - my) * (y - my);
        if (d < bestD) { bestD = d; best = id; }
      });
      return best;
    }

    function rtnTopoBind() {
      if (_rtnTopoBound) return;
      const cv = document.getElementById('rtn-topo-canvas');
      if (!cv) return;
      _rtnTopoBound = true;
      cv.addEventListener('wheel', e => {
        const v = _rtnTopoView;
        if (!v) return;
        e.preventDefault();
        const rect = cv.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;
        const f = e.deltaY < 0 ? 1.15 : 0.87;
        v.scale = Math.max(0.05, Math.min(6, v.scale * f));
        v.ox = mx - (mx - v.ox) * f;
        v.oy = my - (my - v.oy) * f;
        rtnTopoDraw();
      }, { passive: false });
      cv.addEventListener('mousedown', e => {
        const v = _rtnTopoView;
        if (!v) return;
        _rtnTopoDrag = { x: e.clientX, y: e.clientY, ox: v.ox, oy: v.oy, moved: false };
        cv.style.cursor = 'grabbing';
      });
      cv.addEventListener('mousemove', e => {
        const v = _rtnTopoView;
        if (!v) return;
        if (_rtnTopoDrag) {
          const dx = e.clientX - _rtnTopoDrag.x, dy = e.clientY - _rtnTopoDrag.y;
          if (Math.abs(dx) + Math.abs(dy) > 3) _rtnTopoDrag.moved = true;
          v.ox = _rtnTopoDrag.ox + dx;
          v.oy = _rtnTopoDrag.oy + dy;
          rtnTopoDraw();
          return;
        }
        const rect = cv.getBoundingClientRect();
        const hit = rtnTopoHit(e.clientX - rect.left, e.clientY - rect.top);
        if (hit !== _rtnTopoHover) { _rtnTopoHover = hit; rtnTopoDraw(); }
      });
      cv.addEventListener('mouseup', () => {
        if (_rtnTopoDrag) {
          _rtnTopoClickSuppress = _rtnTopoDrag.moved;
          _rtnTopoDrag = null;
          cv.style.cursor = 'grab';
        }
      });
      cv.addEventListener('click', e => {
        if (_rtnTopoClickSuppress) { _rtnTopoClickSuppress = false; return; }
        const rect = cv.getBoundingClientRect();
        const hit = rtnTopoHit(e.clientX - rect.left, e.clientY - rect.top);
        _rtnTopoSel = hit;
        rtnTopoDetail();
        rtnTopoDraw();
      });
      cv.addEventListener('mouseleave', () => {
        if (_rtnTopoDrag) { _rtnTopoDrag = null; cv.style.cursor = 'grab'; }
        if (_rtnTopoHover) { _rtnTopoHover = null; rtnTopoDraw(); }
      });
    }

    window.addEventListener('resize', () => {
      const pane = document.getElementById('rtn-pane-topo');
      if (_rtnTopoView && pane && pane.style.display !== 'none') rtnTopoFit();
    });

    // ===== HARİTA SEKMESİ (sahalar · mains · Arvento ekipleri) =====
    // Sahalar mevcut saha listesinden (allStations) koordinatlarıyla çizilir; Mains alarmı
    // olan sahalar kırmızı nabız, Arvento ekipleri plaka balonu olarak görünür. Arvento
    // verisi Chrome'daki açık sekmeden okunur (api_map.map_vehicles) — ayrı giriş yok.
    // Leaflet yerelden yüklenir (vendor/leaflet); zemin karoları OpenStreetMap'ten gelir,
    // internet/vekil engelliyse noktalar koyu zemin üstünde yine görünür.
    const _harita = {
      map: null, layers: null, stations: [], mains: new Set(), vehicles: [],
      alarmRows: [], alarmView: [], alarms: new Set(), alarmByStation: new Map(),
      alarm: '', alarmSig: '',
      lastVehicleAt: '', vehicleError: '', tileError: false, tarm: null, fitted: false,
      routeTeam: null, routeSite: null, routeInfo: null, routeBusy: false, routeLine: null, routeSeq: 0,
      view3d: false, viewBolge: false
    };

    function _haritaMasterVisible() {
      const m = document.getElementById('master-harita');
      return !!m && m.style.display !== 'none';
    }

    function _haritaChk(id) {
      const el = document.getElementById(id);
      return el ? !!el.checked : true;
    }

    function _haritaCoords(station) {
      try {
        const c = extractCoordinates(station);
        if (!c) return null;
        const lat = parseFloat(c.lat);
        const lon = parseFloat(c.lon);
        if (!isFinite(lat) || !isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
        if (lat === 0 && lon === 0) return null;
        return { lat, lon };
      } catch (e) { return null; }
    }

    // Mains alarmı GELEN sahalar: canlı OWS listesi saha listesiyle eşleştirilir.
    function _haritaMainsSet() {
      const set = new Set();
      const items = (typeof _owsStationItems !== 'undefined' && _owsStationItems) ? _owsStationItems : [];
      items.forEach(it => {
        if (!it || it.cleared) return;
        let st = null;
        try { st = findExcelStationCached(it); } catch (e) { st = null; }
        if (st && st.saha) set.add(st.saha);
        else if (it.name) set.add(it.name);
      });
      return set;
    }

    function haritaCreateMap() {
      const el = document.getElementById('harita-map');
      if (!el || _harita.map) return;
      const map = L.map(el, { zoomControl: true, attributionControl: true }).setView([37.8, 31.9], 8);
      const tiles = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '© OpenStreetMap katkıcıları'
      });
      tiles.on('tileerror', () => {
        if (_harita.tileError) return;
        _harita.tileError = true;
        el.classList.add('harita-no-base');
        haritaStatus('Harita zemini yüklenemedi (internet/vekil); saha ve ekipler koyu zemin üstünde gösteriliyor.', 'warn');
      });
      tiles.addTo(map);
      // Zoom değişince ekip etiketleri nokta ↔ isim arasında yeniden çizilir.
      map.on('zoomend', () => haritaRenderVehicles());
      _harita.map = map;
      _harita.layers = {
        stations: L.layerGroup().addTo(map),
        mains: L.layerGroup().addTo(map),
        alarms: L.layerGroup().addTo(map),
        vehicles: L.layerGroup().addTo(map),
        route: L.layerGroup().addTo(map)
      };
    }

    // ===== ALTERNATİF 3D GÖRÜNÜM: harita üstünde kule / bina / OD + yükseklik =====
    // Gerçek harita (OSM zemin) üzerinde WebGL ile çizilir (MapLibre, vendor/maplibre — yalnız
    // 3D'ye ilk geçişte yüklenir). Uzakta sahalar nokta, yaklaşınca yükseklikleriyle sütun olur.
    // Yapı tipi KMZ `Construction_Type`, kabin `Site_Sector_Type`, yükseklik `Tower_Height`
    // alanından okunur (başka adlı Excel sütunları için genel eşleştirme yedekte kalır).
    const _harita3d = {
      map: null, ready: false, loading: null, sig: '', exag: 2.5, selected: '',
      hoverPopup: null, popup: null, byName: new Map(), pitched: true
    };
    const H3D_COLORS = {
      KULE: '#22d3ee', CATI: '#a78bfa', BINA: '#f59e0b', ZEMIN: '#84cc16',
      MOBIL: '#f472b6', DIREK: '#e2e8f0', DIGER: '#94a3b8'
    };
    // Taban yarıçapı (m): kule ince, bina geniş — yakın zoomda gerçeğe yakın görünür.
    const H3D_RADIUS = { KULE: 5, CATI: 5, BINA: 11, ZEMIN: 6, MOBIL: 4, DIREK: 2.5, DIGER: 5 };

    function _h3dNorm(key) {
      return normalizeTr(String(key || '')).replace(/[\s_-]+/g, ' ').trim();
    }

    function _h3dPick(extra, test) {
      const obj = extra || {};
      for (const key of Object.keys(obj)) {
        const val = obj[key];
        if (val == null || String(val).trim() === '') continue;
        const nk = _h3dNorm(key);
        if (test(nk)) return { key, norm: nk, val: String(val).trim() };
      }
      return null;
    }

    function _h3dTruthy(val) {
      const t = _h3dNorm(val);
      if (!t) return false;
      if (/^(YOK|HAYIR|FALSE|NO|N|0|0 M|0M)$/.test(t)) return false;
      return true;
    }

    // Yapı tipi: KMZ Construction_Type değerleri (TOWER (LATTICE), BUILDING, ON GROUND, ...).
    function _h3dType(raw) {
      const t = _h3dNorm(raw);
      if (!t || /^(YOK|HAYIR|FALSE|NO|N|0)$/.test(t)) return '';
      if (/(TOWER|KULE).*(BUILDING|BINA|CATI|ROOF)/.test(t)) return 'CATI';
      if (/TOWER|KULE|MONOPOLE|LATTICE|TOTEM|MAST|DIREK KULE/.test(t)) return 'KULE';
      if (/MOBIL|ROMORK|PANELVAN|COW/.test(t)) return 'MOBIL';
      if (/LAMP|AYDINLATMA|POLE|DIREK/.test(t)) return 'DIREK';
      if (/ON GROUND|ZEMIN|CONTAINER|KONTEYNER/.test(t)) return 'ZEMIN';
      if (/BUILDING|BINA|ROOF|CATI|MOSQUE|CAMI|STADIUM|STAD/.test(t)) return 'BINA';
      if (/(^|\s)(OD|OUTDOOR)(\s|$)/.test(t)) return 'DIGER';
      return 'DIGER';
    }

    function _h3dKabin(raw) {
      const t = _h3dNorm(raw);
      if (!t) return '';
      const od = /OUTDOOR|(^|\s)OD(\s|$)|DIS MEKAN/.test(t);
      const id = /INDOOR|(^|\s)ID(\s|$)|IC MEKAN/.test(t);
      return od && id ? 'OD/ID' : od ? 'OD' : id ? 'ID' : '';
    }

    function _h3dInfo(s) {
      if (s && s._h3dInfo) return s._h3dInfo;
      const extra = (s && s.extra) || {};
      // 1) KMZ'nin kesin alanları
      const ctHit = _h3dPick(extra, nk => nk === 'CONSTRUCTION TYPE' || nk === 'YAPI TIPI' || nk === 'YAPI TURU');
      const secHit = _h3dPick(extra, nk => nk === 'SITE SECTOR TYPE' || nk === 'KABIN TIPI' || nk === 'OD ID');
      // 2) Genel yedek (başka adlı Excel sütunları)
      const typeHit = ctHit || _h3dPick(extra, nk =>
        /(KULE|TOWER|DIREK|YAPI).*(TYPE|TIP|TUR|CINS|CLASS)/.test(nk) ||
        /^(TOWER TYPE|KULE TIPI|KULE TURU)$/.test(nk));
      const kuleHit = _h3dPick(extra, nk => nk === 'KULE' || /^KULE (VAR|YOK|MI)$/.test(nk));
      const odHit = _h3dPick(extra, nk => nk === 'OD' || nk === 'OUTDOOR' || /^OD (VAR|YOK|MI)$/.test(nk));

      let rawType = (typeHit && _h3dTruthy(typeHit.val)) ? typeHit.val : '';
      if (!rawType && kuleHit && _h3dTruthy(kuleHit.val)) rawType = 'KULE';
      let type = _h3dType(rawType) || 'DIGER';

      let kabin = secHit ? _h3dKabin(secHit.val) : '';
      if (!kabin && odHit && _h3dTruthy(odHit.val)) kabin = 'OD';
      if (!kabin && /(^|_)OD$/i.test(String((s && s.saha) || ''))) kabin = 'OD';   // 2G adı ..._OD

      const heightHit = _h3dPick(extra, nk =>
        /^(TOWER HEIGHT|HEIGHT|YUKSEKLIK|YUKSEKLIGI|BOY|TOWER YUKSEKLIGI|KULE YUKSEKLIGI|KULE BOYU|ANTEN YUKSEKLIGI|ANTENNA HEIGHT|BINA YUKSEKLIGI|BUILDING HEIGHT)$/.test(nk) ||
        /(TOWER|KULE|ANTEN|ANTENNA|DIREK|BINA|BUILDING|MAST).*(HEIGHT|YUKSEKLIK|YUKSEKLIGI|BOY|UZUNLUK)/.test(nk));
      let height = 0;
      if (heightHit) {
        const m = heightHit.val.replace(',', '.').match(/-?\d+(?:\.\d+)?/);
        if (m) height = Math.max(0, parseFloat(m[0]) || 0);
      }
      const info = {
        type, kabin, rawType: rawType || '', height,
        heightRaw: heightHit ? heightHit.val : ''
      };
      if (s && typeof s === 'object') {
        try { s._h3dInfo = info; } catch (e) {}
      }
      return info;
    }

    function _h3dTypeLabel(type) {
      return {
        KULE: '🗼 Kule', CATI: '🏢 Çatı kulesi', BINA: '🏢 Bina', ZEMIN: '📦 Zemin',
        MOBIL: '🚛 Mobil', DIREK: '💡 Direk', DIGER: '📍 Diğer'
      }[type] || '📍 Diğer';
    }

    function _h3dHeightLabel(height) {
      if (!height) return 'yükseklik ?';
      return (Math.round(height * 10) / 10).toFixed(height % 1 ? 1 : 0).replace('.', ',') + ' m';
    }

    function _harita3dSource() {
      let list = (_harita.stations || []).slice();
      if (list.length) return list;
      const sel = document.getElementById('harita-il');
      const ilFilter = sel ? sel.value : '';
      return (allStations || []).map(s => {
        if (ilFilter && normalizeTr(s.il || '') !== normalizeTr(ilFilter)) return null;
        const c = _haritaCoords(s);
        return c ? { s, c } : null;
      }).filter(Boolean);
    }

    function _h3dStatus(msg, kind) {
      const el = document.getElementById('harita-3d-stat');
      if (!el) return;
      el.textContent = msg;
      el.style.color = kind === 'error' ? '#f87171' : (kind === 'warn' ? '#fbbf24' : '');
    }

    function _h3dLoadLib() {
      if (window.maplibregl) return Promise.resolve();
      if (_harita3d.loading) return _harita3d.loading;
      _harita3d.loading = new Promise((resolve, reject) => {
        if (!document.getElementById('maplibre-css')) {
          const l = document.createElement('link');
          l.id = 'maplibre-css'; l.rel = 'stylesheet'; l.href = 'vendor/maplibre/maplibre-gl.css';
          document.head.appendChild(l);
        }
        const sc = document.createElement('script');
        sc.src = 'vendor/maplibre/maplibre-gl.js';
        sc.onload = () => resolve();
        sc.onerror = () => { _harita3d.loading = null; reject(new Error('vendor/maplibre/maplibre-gl.js yüklenemedi')); };
        document.head.appendChild(sc);
      });
      return _harita3d.loading;
    }

    // Leaflet (256 px karo) zoom'u ↔ MapLibre (512 px) zoom'u: bir seviye fark.
    function _h3dFromLeaflet() {
      if (!_harita.map) return null;
      const c = _harita.map.getCenter();
      return { center: [c.lng, c.lat], zoom: Math.max(1, _harita.map.getZoom() - 1) };
    }

    async function harita3dInit() {
      if (_harita3d.map) return true;
      const el = document.getElementById('harita-3d-map');
      if (!el) return false;
      _h3dStatus('⏳ 3D harita yükleniyor…', 'warn');
      try {
        await _h3dLoadLib();
      } catch (e) {
        _h3dStatus('❌ ' + e.message, 'error');
        return false;
      }
      if (_harita3d.map) return true;
      const start = _h3dFromLeaflet() || { center: [31.9, 37.8], zoom: 7 };
      let map;
      try {
        map = new maplibregl.Map({
          container: el,
          style: {
            version: 8,
            sources: {
              osm: {
                type: 'raster', tileSize: 256, maxzoom: 19,
                tiles: ['https://a.tile.openstreetmap.org/{z}/{x}/{y}.png',
                        'https://b.tile.openstreetmap.org/{z}/{x}/{y}.png',
                        'https://c.tile.openstreetmap.org/{z}/{x}/{y}.png'],
                attribution: '© OpenStreetMap katkıcıları'
              }
            },
            layers: [
              { id: 'bg', type: 'background', paint: { 'background-color': '#0b1626' } },
              { id: 'osm', type: 'raster', source: 'osm', paint: { 'raster-brightness-max': 0.82, 'raster-saturation': -0.25 } }
            ]
          },
          center: start.center, zoom: start.zoom, pitch: 55, bearing: -15,
          maxZoom: 20.5, maxPitch: 75, attributionControl: { compact: true }
        });
      } catch (e) {
        _h3dStatus('❌ 3D başlatılamadı (WebGL yok?): ' + e.message, 'error');
        return false;
      }
      _harita3d.map = map;
      map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'bottom-right');
      map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');
      // Elle eğme (sağ tık / Ctrl + sürükle) eğim düğmesinin durumunu da günceller.
      map.on('pitchend', () => { _harita3d.pitched = map.getPitch() >= 10; });
      let tileWarned = false;
      map.on('error', ev => {
        if (tileWarned) return;
        const msg = String((ev && ev.error && ev.error.message) || '');
        if (/tile|fetch|Failed|load/i.test(msg)) {
          tileWarned = true;
          haritaStatus('3D zemin karoları yüklenemedi (internet/vekil); sahalar koyu zemin üstünde gösteriliyor.', 'warn');
        }
      });
      await new Promise(res => map.once('load', res));
      _h3dAddLayers(map);
      _harita3d.ready = true;
      return true;
    }

    function _h3dAddLayers(map) {
      const empty = { type: 'FeatureCollection', features: [] };
      map.addSource('h3d-pts', { type: 'geojson', data: empty });
      map.addSource('h3d-foot', { type: 'geojson', data: empty });
      const colorExpr = ['case', ['get', 'mains'], '#ef4444', ['get', 'color']];
      // Uzakta: nokta (14.5'ten sonra söner, sütunlar devralır)
      map.addLayer({
        id: 'h3d-circles', type: 'circle', source: 'h3d-pts',
        paint: {
          'circle-color': colorExpr,
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 2.2, 10, 3.6, 13, 5.5, 15, 7],
          'circle-stroke-color': ['case', ['get', 'mains'], '#fecaca', '#0b1626'],
          'circle-stroke-width': ['case', ['get', 'mains'], 1.6, 0.8],
          'circle-opacity': ['interpolate', ['linear'], ['zoom'], 13.5, 0.95, 15, 0.0],
          'circle-stroke-opacity': ['interpolate', ['linear'], ['zoom'], 13.5, 1, 15, 0.0]
        }
      });
      // Yakında: yükseklikli sütun
      map.addLayer({
        id: 'h3d-ext', type: 'fill-extrusion', source: 'h3d-foot', minzoom: 12.5,
        paint: {
          'fill-extrusion-color': colorExpr,
          'fill-extrusion-height': ['*', ['get', 'h'], _harita3d.exag],
          'fill-extrusion-base': 0,
          'fill-extrusion-opacity': 0.9,
          'fill-extrusion-vertical-gradient': true
        }
      });
      // Seçili saha halkası
      map.addLayer({
        id: 'h3d-sel', type: 'circle', source: 'h3d-pts', filter: ['==', ['get', 'saha'], ''],
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 9, 16, 22],
          'circle-color': 'rgba(250,204,21,0.12)', 'circle-stroke-color': '#facc15', 'circle-stroke-width': 2.4
        }
      });
      const layers = ['h3d-circles', 'h3d-ext'];
      _harita3d.hoverPopup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: 'h3d-pop h3d-pop-hover' });
      layers.forEach(id => {
        map.on('mousemove', id, ev => {
          const f = ev.features && ev.features[0];
          if (!f) return;
          map.getCanvas().style.cursor = 'pointer';
          const p = f.properties || {};
          _harita3d.hoverPopup.setLngLat(ev.lngLat).setHTML(
            '<b>' + _esc(p.saha) + '</b><br><span class="h3d-meta">' + _esc(_h3dTypeLabel(p.type)) +
            (p.kabin ? ' · ' + _esc(p.kabin) : '') + ' · ' + _esc(_h3dHeightLabel(Number(p.hReal) || 0)) + '</span>'
          ).addTo(map);
        });
        map.on('mouseleave', id, () => {
          map.getCanvas().style.cursor = '';
          _harita3d.hoverPopup.remove();
        });
        map.on('click', id, ev => {
          const f = ev.features && ev.features[0];
          if (f && f.properties) harita3dSelect(f.properties.saha, { fly: false });
        });
      });
    }

    function haritaSetView(mode) {
      const three = mode === '3d';
      const bolge = mode === 'bolge';
      const was3d = _harita.view3d;
      _harita.view3d = three;
      _harita.viewBolge = bolge;
      const mapEl = document.getElementById('harita-map');
      const wrap = document.getElementById('harita-3d-wrap');
      const panel = document.getElementById('harita-bolge-panel');
      const b2 = document.getElementById('harita-view-2d');
      const b3 = document.getElementById('harita-view-3d');
      const bb = document.getElementById('harita-view-bolge');
      if (mapEl) mapEl.style.display = three ? 'none' : '';
      if (wrap) wrap.style.display = three ? 'block' : 'none';
      if (panel) panel.style.display = bolge ? '' : 'none';
      if (b2) b2.classList.toggle('active', !three && !bolge);
      if (b3) b3.classList.toggle('active', three);
      if (bb) bb.classList.toggle('active', bolge);
      haritaBolgeApplyLayers();
      if (three) {
        harita3dShow();
      } else if (_harita.map) {
        if (was3d) harita3dSyncBack();
        setTimeout(() => _harita.map.invalidateSize(), 50);
        if (bolge) haritaBolgeRender(true);
      }
    }

    // ===== ALTERNATİF GÖRÜNÜM: ⚡ KESİNTİ BÖLGELERİ (mahalle sınırları) =====
    // Normal 2D haritaya dokunmaz: yalnız bu görünümde mahalle poligonları çizilir,
    // ekip/alarm/rota katmanları gizlenir. Sınırlar Python'da Nominatim'den çekilip
    // diske önbelleklenir (api_map.map_outage_areas); eksikler geldikçe yeniden çizilir.
    const _bolge = { layer: null, shapes: {}, pending: 0, missing: 0, timer: null, busy: false, sig: '', fitPending: false };

    function haritaBolgeApplyLayers() {
      const map = _harita.map, lyr = _harita.layers;
      if (!map || !lyr) return;
      if (!_bolge.layer) _bolge.layer = L.layerGroup();
      const bolge = _harita.viewBolge;
      ['vehicles', 'alarms', 'route'].forEach(k => {
        if (!lyr[k]) return;
        if (bolge) map.removeLayer(lyr[k]);
        else if (!map.hasLayer(lyr[k])) lyr[k].addTo(map);
      });
      if (bolge) { if (!map.hasLayer(_bolge.layer)) _bolge.layer.addTo(map); }
      else map.removeLayer(_bolge.layer);
      if (!bolge && _bolge.timer) { clearTimeout(_bolge.timer); _bolge.timer = null; }
    }

    function haritaBolgeDataChanged() {
      _bolge.sig = '';
      if (_harita.viewBolge && _harita.map) haritaBolgeRender(true);
      else haritaBolgePanel();
    }

    function _bolgeSahalar(a) {
      const ilce = normalizeTr(a.ilce || ''), mah = normalizeTr(a.mahalle || '');
      if (!mah) return [];
      return (allStations || []).filter(s => {
        const sm = normalizeTr(s.mahalle || '');
        const si = normalizeTr(s.ilce || '');
        return sm && (sm === mah || sm.startsWith(mah + ' ') || mah.startsWith(sm + ' ')) &&
          (!ilce || !si || si.includes(ilce) || ilce.includes(si));
      }).map(s => s.saha);
    }

    async function haritaBolgeFetch() {
      if (_bolge.busy) return;
      const api = window.pywebview && window.pywebview.api;
      if (!api || !api.map_outage_areas) { haritaBolgePanel('Bölge köprüsü yok — pencereyi yeniden başlatın.'); return; }
      const areas = allOutageAreas || [];
      if (!areas.length) { _bolge.pending = 0; haritaBolgePanel(); return; }
      _bolge.busy = true;
      let err = '';
      try {
        // Öncelik: arıza > şu an süren planlı > bugünkü planlı (sınırları önce gelsin); çizim sırası değişmez.
        // `tur: 'ariza'` sunucuda yalnız kuyruk önceliği demektir.
        const rank = a => (a.tur === 'ariza' ? 2 : (a.simdi ? 1 : 0));
        const req = areas.slice().sort((x, y) => rank(y) - rank(x))
          .map(a => ({ geo: a.geo, il: a.il, ilce: a.ilce, mahalle: a.mahalle, tur: rank(a) ? 'ariza' : 'planli' }));
        const res = await api.map_outage_areas(req);
        if (res && res.success) {
          _bolge.shapes = res.shapes || {};
          _bolge.pending = res.pending || 0;
          _bolge.missing = res.missing || 0;
        } else {
          err = (res && res.error) || 'Bölge sınırları alınamadı.';
        }
      } catch (e) {
        err = 'Bölge sınırları alınamadı: ' + e.message;
      } finally {
        _bolge.busy = false;
      }
      haritaBolgeDraw();
      if (err) haritaBolgePanel(err);
      if (_bolge.timer) clearTimeout(_bolge.timer);
      if (!err && _bolge.pending > 0 && _harita.viewBolge) {
        _bolge.timer = setTimeout(() => { _bolge.timer = null; if (_harita.viewBolge) haritaBolgeFetch(); }, 4000);
      }
    }

    function haritaBolgeRender(fit) {
      haritaBolgeApplyLayers();
      if (fit) _bolge.fitPending = true;
      haritaBolgeDraw();
      haritaBolgeFetch();
    }

    function haritaBolgeDraw() {
      if (!_bolge.layer) return;
      const areas = allOutageAreas || [];
      const sig = areas.length + '|' + Object.keys(_bolge.shapes).length;
      if (sig === _bolge.sig && !_bolge.fitPending) { haritaBolgePanel(); return; }
      _bolge.sig = sig;
      _bolge.layer.clearLayers();
      let all = null;
      areas.forEach(a => {
        const sh = _bolge.shapes[a.geo];
        if (!sh) return;
        const ariza = a.tur === 'ariza';
        // Kırmızı: arıza · koyu turuncu: planlı ve ŞU AN sürüyor · sarı: bugün planlı (başlamadı/bitti)
        const col = ariza ? '#ef4444' : (a.simdi ? '#f97316' : '#facc15');
        const style = {
          color: col, weight: ariza || a.simdi ? 2.4 : 1.6, opacity: 0.95, fillColor: col,
          fillOpacity: ariza ? 0.34 : (a.simdi ? 0.3 : 0.14), dashArray: sh.approx ? '5 5' : null
        };
        let shape = null;
        try {
          if (sh.geojson) shape = L.geoJSON(sh.geojson, { style: () => style });
          else if (isFinite(sh.lat) && isFinite(sh.lon)) shape = L.circle([sh.lat, sh.lon], Object.assign({ radius: 700 }, style));
        } catch (e) { shape = null; }
        if (!shape) return;
        const sahalar = _bolgeSahalar(a);
        const html = `<div class="bolge-pop"><b>${ariza ? '🚨 Arıza' : (a.simdi ? '⏳ Planlı · şu an sürüyor' : '📅 Bugün planlı')} · ${_esc(a.mahalle)}</b><br>` +
          `<span>${_esc(a.ilce)} / ${_esc(a.il)} · ${_esc(a.kaynak || '')}</span>` +
          ((a.zamanlar || []).length ? `<br>🕒 ${_esc(a.zamanlar.join(', '))}` : '') +
          (a.neden ? `<br><i>${_esc(a.neden)}</i>` : '') +
          (sh.approx ? '<br><small>⚠️ Mahalle sınırı bulunamadı — yaklaşık alan</small>' : '') +
          (sahalar.length ? `<br>📍 ${sahalar.length} saha: ${_esc(sahalar.slice(0, 8).join(', '))}${sahalar.length > 8 ? '…' : ''}` : '') +
          `</div>`;
        shape.bindPopup(html);
        shape.bindTooltip(`${ariza ? '🚨' : '📅'} ${_esc(a.mahalle)}`, { sticky: true });
        shape.addTo(_bolge.layer);
        try {
          const b = shape.getBounds();
          if (b && b.isValid()) all = all ? all.extend(b) : L.latLngBounds(b.getSouthWest(), b.getNorthEast());
        } catch (e) {}
      });
      if (_bolge.fitPending && all && _harita.map) {
        _harita.map.fitBounds(all.pad(0.1));
        _bolge.fitPending = false;
      }
      haritaBolgePanel();
    }

    function haritaBolgeFocus(idx) {
      const a = (allOutageAreas || [])[idx];
      if (!a || !_harita.map) return;
      const sh = _bolge.shapes[a.geo];
      if (!sh) { showToast('Bu mahallenin sınırı henüz yüklenmedi.', 'info', 3000); return; }
      try {
        if (sh.geojson) _harita.map.fitBounds(L.geoJSON(sh.geojson).getBounds().pad(0.3));
        else _harita.map.setView([sh.lat, sh.lon], 14);
      } catch (e) {}
    }

    function haritaBolgePanel(err) {
      const el = document.getElementById('harita-bolge-panel');
      if (!el) return;
      const areas = allOutageAreas || [];
      const ariza = areas.filter(a => a.tur === 'ariza').length;
      const simdi = areas.filter(a => a.tur !== 'ariza' && a.simdi).length;
      const planli = areas.length - ariza - simdi;
      const drawn = areas.filter(a => _bolge.shapes[a.geo]).length;
      let status = '';
      if (err) status = `<div class="bolge-err">⚠️ ${_esc(err)}</div>`;
      else if (!areas.length) status = '<div class="bolge-muted">Şu an arıza ya da bugün planlı kesinti yok (veriler ana ekrandaki son analizden).</div>';
      else if (_bolge.pending > 0) status = `<div class="bolge-muted">⏳ Sınırlar yükleniyor… ${drawn}/${areas.length} (kalan ${_bolge.pending})</div>`;
      else status = `<div class="bolge-muted">${drawn}/${areas.length} bölge çizildi${_bolge.missing ? ` · ${_bolge.missing} mahalle haritada bulunamadı` : ''}</div>`;
      const rows = areas.map((a, i) => {
        const has = !!_bolge.shapes[a.geo];
        return `<div class="bolge-row ${a.tur === 'ariza' ? 'ariza' : (a.simdi ? 'simdi' : 'planli')}${has ? '' : ' off'}" onclick="haritaBolgeFocus(${i})" title="${_esc((a.zamanlar || []).join(', '))}">` +
          `<i></i><span>${_esc(a.mahalle)}</span><small>${_esc(a.ilce)}</small></div>`;
      }).join('');
      el.innerHTML = `<div class="bolge-head"><span class="bolge-chip ariza">🚨 ${ariza} arıza</span>` +
        `<span class="bolge-chip simdi">⏳ ${simdi} şu an planlı</span>` +
        `<span class="bolge-chip planli">📅 ${planli} bugün</span></div>${status}<div class="bolge-list">${rows}</div>`;
    }

    // Saha tabanı: merkez çevresinde sekizgen (metre → derece).
    function _h3dFootprint(lat, lon, r) {
      const dLat = r / 111320;
      const dLon = r / (111320 * Math.max(0.2, Math.cos(lat * Math.PI / 180)));
      const ring = [];
      for (let i = 0; i < 8; i++) {
        const a = (Math.PI / 4) * i + Math.PI / 8;
        ring.push([lon + Math.cos(a) * dLon, lat + Math.sin(a) * dLat]);
      }
      ring.push(ring[0]);
      return [ring];
    }

    // Saha verisini (il süzgeci + mains durumu) yeniden kurar; değişmediyse dokunmaz.
    function harita3dDraw() {
      if (!_harita3d.ready || !_harita3d.map) return;
      const data = _harita3dSource();
      const mains = _harita.mains || new Set();
      const sig = data.length + '|' + [...mains].sort().join(',') + '|' +
        (data[0] ? data[0].s.saha : '') + '|' + (data.length ? data[data.length - 1].s.saha : '');
      const counts = {};
      if (sig !== _harita3d.sig) {
        _harita3d.sig = sig;
        const pts = [], foot = [];
        _harita3d.byName = new Map();
        data.forEach(({ s, c }) => {
          const info = _h3dInfo(s);
          const name = String(s.saha || '');
          const props = {
            saha: name, type: info.type, kabin: info.kabin, color: H3D_COLORS[info.type] || H3D_COLORS.DIGER,
            h: info.height || 8, hReal: info.height || 0, mains: mains.has(name),
            il: s.il || '', ilce: s.ilce || ''
          };
          counts[info.type] = (counts[info.type] || 0) + 1;
          _harita3d.byName.set(normalizeTr(name), { s, c, props });
          pts.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [c.lon, c.lat] }, properties: props });
          foot.push({ type: 'Feature', properties: props,
            geometry: { type: 'Polygon', coordinates: _h3dFootprint(c.lat, c.lon, H3D_RADIUS[info.type] || 5) } });
        });
        _harita3d.map.getSource('h3d-pts').setData({ type: 'FeatureCollection', features: pts });
        _harita3d.map.getSource('h3d-foot').setData({ type: 'FeatureCollection', features: foot });
        _h3dFillSearch();
        const kule = (counts.KULE || 0) + (counts.CATI || 0);
        _h3dStatus(data.length + ' saha · ' + kule + ' kule · ' + (counts.BINA || 0) + ' bina' +
          (mains.size ? ' · ⚡ ' + [...mains].filter(n => _harita3d.byName.has(normalizeTr(n))).length + ' mains' : ''));
        if (!data.length) _h3dStatus('Koordinatlı saha yok — saha listesini yükleyin.', 'warn');
      }
    }

    function _h3dFillSearch() {
      const dl = document.getElementById('harita-3d-list');
      if (!dl) return;
      const names = [..._harita3d.byName.values()].map(x => x.props.saha).sort((a, b) => a.localeCompare(b, 'tr'));
      dl.innerHTML = names.map(n => '<option value="' + _esc(n) + '"></option>').join('');
    }

    function _h3dFind(q) {
      const key = normalizeTr(String(q || '').trim());
      if (!key) return null;
      if (_harita3d.byName.has(key)) return _harita3d.byName.get(key);
      for (const [k, v] of _harita3d.byName) { if (k.includes(key)) return v; }
      return null;
    }

    // Sahayı seç: halka + künye; `fly` ile kamera sahaya yaklaşır (kule görünür açıyla).
    function harita3dSelect(name, opts) {
      const o = opts || {};
      const hit = _h3dFind(name);
      const map = _harita3d.map;
      if (!hit || !map) {
        if (name) showToast('3D: "' + name + '" bulunamadı (koordinatı yok ya da il süzgecinin dışında).', 'error', 4000);
        return;
      }
      const p = hit.props;
      _harita3d.selected = p.saha;
      map.setFilter('h3d-sel', ['==', ['get', 'saha'], p.saha]);
      if (o.fly !== false) {
        map.flyTo({ center: [hit.c.lon, hit.c.lat], zoom: Math.max(map.getZoom(), 17.3),
                    pitch: 62, speed: 1.6, essential: true });
      }
      if (_harita3d.popup) _harita3d.popup.remove();
      const safe = p.saha.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
      _harita3d.popup = new maplibregl.Popup({ offset: 14, className: 'h3d-pop', maxWidth: '280px' })
        .setLngLat([hit.c.lon, hit.c.lat])
        .setHTML('<b>' + _esc(p.saha) + '</b>' + (p.mains ? ' <span class="h3d-mains">⚡ Mains</span>' : '') +
          '<br><span class="h3d-meta">' + _esc(_h3dTypeLabel(p.type)) + (p.kabin ? ' · ' + _esc(p.kabin) : '') +
          ' · ' + _esc(_h3dHeightLabel(p.hReal)) + '</span>' +
          '<br><small>' + _esc([p.ilce, p.il].filter(Boolean).join(' / ')) + ' · ' +
          hit.c.lat.toFixed(5) + ', ' + hit.c.lon.toFixed(5) + '</small>' +
          '<div class="h3d-pop-btns"><button onclick="openStationDrawer(\'' + _esc(safe) + '\')">📋 Detay</button>' +
          '<button onclick="harita3dSelect(\'' + _esc(safe) + '\')">🔎 Yaklaş</button></div>')
        .addTo(map);
      const inp = document.getElementById('harita-3d-search');
      if (inp && o.fromSearch !== true) inp.value = p.saha;
    }

    function harita3dSearch(ev) {
      if (ev && ev.type === 'keydown' && ev.key !== 'Enter') return;
      const inp = document.getElementById('harita-3d-search');
      if (inp && inp.value.trim()) harita3dSelect(inp.value, { fromSearch: true });
    }

    function harita3dFit() {
      const map = _harita3d.map;
      if (!map) return;
      const pts = [..._harita3d.byName.values()].map(x => [x.c.lon, x.c.lat]);
      if (!pts.length) return;
      let w = 180, s = 90, e = -180, n = -90;
      pts.forEach(([x, y]) => { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); });
      map.fitBounds([[w, s], [e, n]], { padding: 50, pitch: _harita3d.pitched ? 50 : 0, duration: 900 });
    }

    function harita3dReset() {
      const map = _harita3d.map;
      if (!map) return;
      map.easeTo({ bearing: 0, pitch: _harita3d.pitched ? 55 : 0, duration: 600 });
    }

    function harita3dTogglePitch() {
      const map = _harita3d.map;
      if (!map) return;
      // Bayrakla geçiş: animasyon bitmeden ikinci tıklama yarım açıyı okumasın.
      _harita3d.pitched = !_harita3d.pitched;
      map.easeTo({ pitch: _harita3d.pitched ? 60 : 0, duration: 600 });
    }

    function harita3dToggleExag() {
      _harita3d.exag = _harita3d.exag > 1 ? 1 : 2.5;
      const btn = document.getElementById('harita-3d-exag');
      if (btn) {
        btn.textContent = _harita3d.exag > 1 ? '↕ 2,5×' : '↕ 1×';
        btn.title = _harita3d.exag > 1 ? 'Yükseklikler 2,5× abartılı — gerçek ölçek için tıklayın'
          : 'Yükseklikler gerçek ölçekte — abartılı görünüm için tıklayın';
      }
      if (_harita3d.map && _harita3d.ready) {
        _harita3d.map.setPaintProperty('h3d-ext', 'fill-extrusion-height', ['*', ['get', 'h'], _harita3d.exag]);
      }
    }

    // 3D'ye geçiş: kütüphane/harita hazırlanır, kamera 2D'nin baktığı yerden başlar.
    async function harita3dShow() {
      const ok = await harita3dInit();
      if (!ok || !_harita.view3d) return;
      const map = _harita3d.map;
      map.resize();
      const from = _h3dFromLeaflet();
      if (from && _harita3d.sig) map.jumpTo({ center: from.center, zoom: from.zoom });
      harita3dDraw();
    }

    // 3D'den çıkış: 2D harita 3D'nin son baktığı yere gelir.
    function harita3dSyncBack() {
      const map = _harita3d.map;
      if (!map || !_harita.map) return;
      const c = map.getCenter();
      _harita.map.setView([c.lat, c.lng], Math.min(19, Math.round(map.getZoom() + 1)), { animate: false });
    }

    function haritaInitTab() {
      if (!document.getElementById('harita-map')) return;
      if (!window.L) {
        haritaStatus('Harita kütüphanesi yüklenemedi (vendor/leaflet/leaflet.js) — 3D görünüm kullanılabilir.', 'warn');
        haritaSetView('3d');
        return;
      }
      haritaCreateMap();
      if (_harita.map) setTimeout(() => _harita.map.invalidateSize(), 60);
      haritaRenderStations();
      haritaRenderAlarms();
      // İlk açılışta tüm noktaları ekrana sığdır (sonra kullanıcı haritayı serbest bırakır)
      if (!_harita.fitted && (_harita.stations || []).length) { _harita.fitted = true; haritaFit(); }
      haritaLoadVehicles(true);
      haritaStartAuto();
    }

    function _haritaStationPopup(s, c, isMains) {
      const esc = window._esc || (v => String(v == null ? '' : v));
      const safe = String(s.saha || '').replace(/'/g, "\\'");
      return `<div class="harita-popup"><b>${esc(s.saha || '-')}</b>${
        isMains ? ' <span style="color:#f87171;font-weight:700;">⚡ Mains</span>' : ''}<br>
        ${esc(s.il || '-')} / ${esc(s.ilce || '-')} / ${esc(s.mahalle || '-')}<br>
        <small style="opacity:.75;">${c.lat.toFixed(6)}, ${c.lon.toFixed(6)}</small><br>
        <button class="hp-btn" onclick="openStationDrawer('${safe}')">Detay</button></div>`;
    }

    function haritaFillIlSelect() {
      const sel = document.getElementById('harita-il');
      if (!sel) return;
      const iller = Array.from(new Set((allStations || []).map(s => String(s.il || '').trim()).filter(Boolean)))
        .sort((a, b) => a.localeCompare(b, 'tr'));
      const cur = sel.value;
      if (sel.dataset.count !== String(iller.length)) {
        sel.innerHTML = '<option value="">Tüm iller</option>' + iller
          .map(il => `<option value="${il.replace(/"/g, '&quot;')}">${il}</option>`).join('');
        sel.dataset.count = String(iller.length);
      }
      sel.value = (cur && iller.includes(cur)) ? cur : '';
    }

    function haritaRenderStations() {
      if (!_harita.map || !_harita.layers) return;
      const showStations = _haritaChk('harita-show-stations');
      const showMains = _haritaChk('harita-show-mains');
      const sel = document.getElementById('harita-il');
      const ilFilter = sel ? sel.value : '';
      const mains = _haritaMainsSet();
      _harita.mains = mains;

      const list = [];
      (allStations || []).forEach(s => {
        if (ilFilter && normalizeTr(s.il || '') !== normalizeTr(ilFilter)) return;
        const c = _haritaCoords(s);
        if (!c) return;
        list.push({ s, c });
      });
      _harita.stations = list;

      _harita.layers.stations.clearLayers();
      _harita.layers.mains.clearLayers();
      if (_harita.layers.alarms) _harita.layers.alarms.clearLayers();
      const alarmRows = _harita.alarmByStation || new Map();

      list.forEach(({ s, c }) => {
        // Seçili alarmı veren saha turuncu halka ile çizilir (Mains'ten önce gelir)
        const alarmRow = alarmRows.get(normalizeTr(s.saha));
        if (alarmRow) {
          const marker = L.circleMarker([c.lat, c.lon], {
            radius: 6.5, color: '#7f1d1d', weight: 1.5, fillColor: '#f97316', fillOpacity: 0.95
          }).bindPopup(_haritaAlarmPopup(alarmRow));
          marker._haritaRow = alarmRow;
          _haritaBindSiteRoute(marker, s, c);
          marker.addTo(_harita.layers.alarms);
          return;
        }
        if (mains.has(s.saha)) {
          if (!showMains) return;
          const icon = L.divIcon({ className: 'harita-mains-icon',
            html: '<span class="ping"></span><span class="dot"></span>',
            iconSize: [18, 18], iconAnchor: [9, 9] });
          const mainsMarker = L.marker([c.lat, c.lon], { icon, zIndexOffset: 500 })
            .bindPopup(_haritaStationPopup(s, c, true));
          _haritaBindSiteRoute(mainsMarker, s, c);
          mainsMarker.addTo(_harita.layers.mains);
          return;
        }
        if (!showStations) return;
        const stationMarker = L.circleMarker([c.lat, c.lon], {
          radius: 3.5, color: '#0e7490', weight: 1, fillColor: '#22d3ee', fillOpacity: 0.75
        }).bindPopup(_haritaStationPopup(s, c, false));
        _haritaBindSiteRoute(stationMarker, s, c);
        stationMarker.addTo(_harita.layers.stations);
      });

      haritaFillIlSelect();
      haritaStatus();
      if (_harita.view3d) harita3dDraw();
    }

    // ===== HARİTA: alarm katmanı + filtre (M2000 → 🚨 Tüm Alarmlar) =====
    // Ayrı "kaynak" seçimi YOK: harita, M2000'deki 🚨 Tüm Alarmlar sekmesinin canlı
    // listesini kullanır. "Filtre" yalnız o listenin içinden alarm tipi seçer.
    // Liste burada YENİDEN ÇEKİLMEZ; "📡 Alarmları Çek" Tüm Alarmlar'ı tazeler.
    function _haritaAlarmsOn() {
      const el = document.getElementById('harita-show-alarms');
      return el ? !!el.checked : true;
    }

    // Canlı listeden (saha, alarm tipi) çiftlerini tekilleştirir; koordinat saha listesinden.
    function haritaCollect() {
      if (!_haritaAlarmsOn()) return [];
      const items = (typeof _tumalarmStationItems !== 'undefined' && _tumalarmStationItems)
        ? _tumalarmStationItems : [];
      const byKey = new Map();
      (items || []).forEach(it => {
        if (!it) return;
        if (it.cleared) return;                       // temizlenmiş alarm haritada görünmez
        const rawName = String((it && it.name) || (typeof it === 'string' ? it : '') || '').trim();
        if (!rawName) return;
        const type = String((it && it.alarmType) || 'Alarm').trim() || 'Alarm';
        let st = null;
        try { st = findExcelStationCached(it); } catch (e) { st = null; }
        const saha = String((st && st.saha) || rawName);
        const k = normalizeTr(saha) + '|' + normalizeTr(type);
        let row = byKey.get(k);
        if (!row) {
          row = {
            saha: saha, raw: rawName, type: type,
            il: String((st && st.il) || ''), ilce: String((st && st.ilce) || ''),
            mahalle: String((st && st.mahalle) || ''),
            c: st ? _haritaCoords(st) : null, count: 0, time: ''
          };
          byKey.set(k, row);
        }
        row.count += 1;
        if (!row.time) row.time = String((it && (it.time || it.fullTime)) || '');
      });
      return Array.from(byKey.values());
    }

    function haritaFillAlarmTypes(rows) {
      const sel = document.getElementById('harita-alarm-type');
      if (!sel) return;
      const counts = new Map();
      rows.forEach(r => counts.set(r.type, (counts.get(r.type) || 0) + 1));
      const names = Array.from(counts.keys()).sort((a, b) => a.localeCompare(b, 'tr'));
      const q = s => _esc(s).replace(/"/g, '&quot;');
      const html = '<option value="">Tüm alarmlar · ' + rows.length + ' saha</option>' +
        names.map(t => '<option value="' + q(t) + '">' + q(t) + ' · ' + counts.get(t) + ' saha</option>').join('');
      if (sel.dataset.sig !== html) {
        const cur = sel.value;
        sel.innerHTML = html;
        sel.dataset.sig = html;
        sel.value = names.includes(cur) ? cur : '';
      }
      _harita.alarm = sel.value || '';
    }

    function _haritaAlarmPopup(row) {
      const eh = s => _esc(String(s == null ? '' : s));
      const safe = String(row.saha || '').replace(/'/g, "\\'");
      return '<div class="harita-popup"><b>' + eh(row.saha) + '</b>' +
        ' <span style="color:#fdba74;font-weight:700;">🚨 ' + eh(row.type) + '</span><br>' +
        ((row.il || row.ilce) ? eh(row.il) + ' / ' + eh(row.ilce) + '<br>' : '') +
        (row.time ? '🕒 ' + eh(row.time) + '<br>' : '') +
        (row.count > 1 ? '🔁 ' + row.count + ' kayıt<br>' : '') +
        '<small style="opacity:.75;">' + row.c.lat.toFixed(6) + ', ' + row.c.lon.toFixed(6) + '</small><br>' +
        '<button class="hp-btn" onclick="openStationDrawer(\'' + safe + '\')">Detay</button></div>';
    }

    function haritaRenderAlarmList(rows, view) {
      const el = document.getElementById('harita-alarm-list');
      if (!el) return;
      const eh = s => _esc(String(s == null ? '' : s));
      if (!_haritaAlarmsOn()) {
        el.innerHTML = '<div class="harita-list-empty">Alarm katmanı kapalı.<br>' +
          'Haritada alarmlı sahaları görmek için <b>🚨 Tüm Alarmlar</b> kutusunu işaretleyin.</div>';
        return;
      }
      const records = view.reduce((n, r) => n + r.count, 0);
      const head = '<div class="harita-list-head">🚨 Tüm Alarmlar · <b>' + view.length + '</b> saha' +
        (view.length !== rows.length ? ' · ' + rows.length + ' içinden' : '') +
        ' · ' + records + ' alarm</div>';
      let body;
      if (!rows.length) {
        body = '<div class="harita-list-empty">🚨 Tüm Alarmlar listesi boş.<br>' +
          '“📡 Alarmları Çek” ile Chrome\'daki OSSFace sekmesinden okuyun.</div>';
      } else if (!view.length) {
        body = '<div class="harita-list-empty">Seçilen alarm tipinde saha yok.</div>';
      } else {
        body = view.map((r, i) => '<div class="harita-row" onclick="haritaFocus(' + i + ')" title="Haritada göster">' +
          '<div class="harita-row-main"><b>' + eh(r.saha) + '</b></div>' +
          '<div class="harita-row-sub"><span class="harita-row-type">' + eh(r.type) + '</span>' +
          (r.c ? ' 📍 ' + eh([r.il, r.ilce].filter(Boolean).join(' / ') || 'konum') : ' ⚠️ konum yok') +
          (r.time ? ' · 🕒 ' + eh(r.time) : '') +
          (r.count > 1 ? ' · ×' + r.count : '') + '</div></div>').join('');
      }
      el.innerHTML = head + body;
    }

    function haritaRenderAlarms() {
      if (!_harita.map) return;
      if (!_haritaAlarmsOn()) {
        _harita.alarmRows = []; _harita.alarmView = [];
        _harita.alarmByStation = new Map(); _harita.alarms = new Set();
        _harita.alarmSig = 'off';
        _harita.alarm = '';
        haritaFillAlarmTypes([]);
        haritaRenderAlarmList([], []);
        haritaRenderStations();
        haritaStatus();
        return;
      }
      const rows = haritaCollect();
      _harita.alarmRows = rows;
      haritaFillAlarmTypes(rows);
      const want = normalizeTr(_harita.alarm || '');
      const view = want ? rows.filter(r => normalizeTr(r.type) === want) : rows;
      _harita.alarmView = view;
      // Canlı döngü saniyede bir okuyabilir: veri imzası değişmediyse DOM'u yeniden kurma.
      const sig = 'tumalarm|' + _harita.alarm + '|' +
        view.map(r => r.saha + '|' + r.type + '|' + r.count + '|' + r.time).join('~');
      if (_harita.alarmSig === sig) return;
      _harita.alarmSig = sig;
      _harita.alarmByStation = new Map();
      view.forEach(r => { if (r.c) _harita.alarmByStation.set(normalizeTr(r.saha), r); });
      _harita.alarms = new Set(_harita.alarmByStation.keys());
      haritaRenderAlarmList(rows, view);
      haritaRenderStations();
      haritaStatus();
    }

    function haritaFocus(i) {
      const row = (_harita.alarmView || [])[i];
      if (!row || !_harita.map) return;
      if (!row.c) {
        haritaStatus('⚠️ ' + row.saha + ' için koordinat yok (saha listesinde bulunamadı).', 'warn');
        return;
      }
      _harita.map.setView([row.c.lat, row.c.lon], Math.max(_harita.map.getZoom() || 8, 13));
      const layers = _harita.layers && _harita.layers.alarms;
      const marker = layers && layers.getLayers().find(m => m._haritaRow === row);
      if (marker && marker.openPopup) marker.openPopup();
      haritaStatus();
    }

    async function haritaFetchAlarms() {
      const btn = document.getElementById('harita-fetch-btn');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Çekiliyor...'; }
      haritaStatus('⏳ 🚨 Tüm Alarmlar okunuyor…', 'warn');
      try { await tumalarmFetch(false); }
      catch (e) { haritaStatus('❌ ' + e.message, 'error'); }
      finally { if (btn) { btn.disabled = false; btn.textContent = '📡 Alarmları Çek'; } }
      haritaRenderAlarms();
      haritaLoadVehicles(true);
    }

    // Canlı okuma bittiğinde (OWS/Kapı/Tüm Alarmlar) harita açıksa listeyi tazele.
    function haritaAlarmDataChanged(kind) {
      const pane = document.getElementById('master-harita');
      if (!pane || pane.style.display === 'none') return;
      if (kind && kind !== 'tumalarm' && kind !== 'ows') return;
      haritaRenderAlarms();
    }

    // Ekip etiketi: PLAKA değil SAHA EKİBİ adı — sürücü (ALİ KABA, TAYFUN DURAN …),
    // sürücü boşsa grup. Plaka yalnız ikisi de yoksa yedek; balonda gösterilmez.
    function _haritaVehicleLabel(v) {
      v = v || {};
      return String(v.ekip || v.sofor || v.grup || v.plaka || v.id || 'ekip');
    }

    // Ekipler tek renk: yalnız hareket/durma durumu rengi değiştirir.
    // (Ekip adına göre farklı renk yok — sahadaki tüm ekipler aynı görünür.)
    function _haritaVehicleKey(v) {
      return String((v && (v.id || v.plaka || _haritaVehicleLabel(v))) || '');
    }
    function _haritaVehicleColor(v) {
      const hiz = parseFloat(v && v.hiz) || 0;
      return hiz > 1 ? '#22c55e' : '#f59e0b';
    }
    function _haritaIsSelectedVehicle(v) {
      return !!(_harita.routeTeam && String(_harita.routeTeam.id) === _haritaVehicleKey(v));
    }

    function haritaRenderRoutePanel(msg) {
      const el = document.getElementById('harita-route-panel');
      if (!el) return;
      if (!_harita.routeTeam) { el.style.display = 'none'; el.innerHTML = ''; return; }
      el.style.display = 'flex';
      const team = _harita.routeTeam.name || 'ekip';
      const site = _harita.routeSite ? (_harita.routeSite.saha || 'saha') : '';
      let info;
      if (msg) {
        info = '<span class="hrp-info">' + _esc(msg) + '</span>';
      } else if (site && _harita.routeInfo) {
        const km = (_harita.routeInfo.distance_m / 1000).toFixed(1).replace('.', ',');
        const dk = Math.max(1, Math.round(_harita.routeInfo.duration_s / 60));
        const kmh = _harita.routeInfo.duration_s > 0
          ? Math.round((_harita.routeInfo.distance_m / 1000) / (_harita.routeInfo.duration_s / 3600))
          : 0;
        info = '<span class="hrp-info">📏 ' + km + ' km · ⏱ ' + dk + ' dk · ort. ' + kmh + ' km/s</span>';
      } else {
        info = '<span class="hrp-info">hedef saha bekleniyor…</span>';
      }
      el.innerHTML = '<span class="hrp-team">🚚 ' + _esc(team) + '</span>' +
        (site ? '<span class="hrp-arrow">→</span><span class="hrp-site">📍 ' + _esc(site) + '</span>' : '') +
        info +
        '<button type="button" class="hrp-clear" onclick="haritaClearRoute()" title="Rotayı temizle">✖</button>';
    }

    function haritaClearRouteLine() {
      const layer = _harita.layers && _harita.layers.route;
      if (layer) layer.clearLayers();
      _harita.routeLine = null;
    }

    function haritaClearRoute() {
      _harita.routeTeam = null;
      _harita.routeSite = null;
      _harita.routeInfo = null;
      _harita.routeBusy = false;
      _harita.routeSeq = (_harita.routeSeq || 0) + 1;
      haritaClearRouteLine();
      document.querySelectorAll('#harita-map .harita-vehicle.selected, #harita-map .harita-vehicle-dot.selected')
        .forEach(el => el.classList.remove('selected'));
      haritaRenderRoutePanel();
      haritaStatus();
    }

    function haritaDrawRoute(geometry) {
      const layer = _harita.layers && _harita.layers.route;
      if (!layer) return;
      const pts = (geometry || []).map(p => [parseFloat(p[0]), parseFloat(p[1])])
        .filter(p => isFinite(p[0]) && isFinite(p[1]));
      if (pts.length < 2) return;
      haritaClearRouteLine();
      L.polyline(pts, { color: '#0f172a', weight: 9, opacity: 0.55, interactive: false }).addTo(layer);
      _harita.routeLine = L.polyline(pts, {
        color: '#22d3ee', weight: 5, opacity: 0.95, interactive: false
      }).addTo(layer);
      const a = pts[pts.length - 2];
      const b = pts[pts.length - 1];
      const latScale = Math.cos(((a[0] + b[0]) * Math.PI) / 360);
      const dx = (b[1] - a[1]) * latScale;
      const dy = b[0] - a[0];
      const angle = -Math.atan2(dy, dx) * 180 / Math.PI;
      L.marker(b, {
        icon: L.divIcon({
          className: 'harita-route-arrow',
          html: '<span style="transform:rotate(' + angle.toFixed(1) + 'deg)">➤</span>',
          iconSize: [20, 20], iconAnchor: [10, 10]
        }),
        interactive: false,
        zIndexOffset: 900
      }).addTo(layer);
      try {
        _harita.map.fitBounds(L.latLngBounds(pts).pad(0.12), { maxZoom: 14 });
      } catch (e) {}
    }

    function haritaSelectVehicle(v, marker) {
      if (!v) return;
      const key = _haritaVehicleKey(v);
      if (marker && marker.closePopup) marker.closePopup();
      if (_harita.routeTeam && String(_harita.routeTeam.id) === key) {
        haritaClearRoute();
        return;
      }
      _harita.routeTeam = {
        id: key,
        name: _haritaVehicleLabel(v),
        lat: parseFloat(v.lat),
        lon: parseFloat(v.lon),
        color: _haritaVehicleColor(v)
      };
      _harita.routeSite = null;
      _harita.routeInfo = null;
      _harita.routeBusy = false;
      _harita.routeSeq = (_harita.routeSeq || 0) + 1;
      haritaClearRouteLine();
      document.querySelectorAll('#harita-map .harita-vehicle.selected, #harita-map .harita-vehicle-dot.selected')
        .forEach(el => el.classList.remove('selected'));
      if (marker && marker.getElement) {
        const box = marker.getElement().querySelector('.harita-vehicle, .harita-vehicle-dot');
        if (box) box.classList.add('selected');
      }
      haritaRenderRoutePanel();
      haritaStatus('🚚 ' + _harita.routeTeam.name + ' seçildi — şimdi bir sahaya tıklayın.', 'warn');
    }

    async function haritaRouteToSite(s, c) {
      const team = _harita.routeTeam;
      if (!team || !c || _harita.routeBusy) return;
      if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.map_route) {
        haritaStatus('Yol rotası köprüsü yok (pencere hazır değil).', 'error');
        return;
      }
      _harita.routeBusy = true;
      const seq = ++_harita.routeSeq;
      _harita.routeSite = { saha: String(s.saha || ''), lat: c.lat, lon: c.lon };
      _harita.routeInfo = null;
      haritaClearRouteLine();
      haritaRenderRoutePanel('⏳ Yol rotası hesaplanıyor…');
      haritaStatus('⏳ ' + team.name + ' → ' + (s.saha || 'saha') + ' rotası hesaplanıyor…', 'warn');
      try {
        const res = await window.pywebview.api.map_route(team.lat, team.lon, c.lat, c.lon);
        if (seq !== _harita.routeSeq) return;
        if (!res || !res.success) {
          const err = (res && res.error) || 'Yol rotası alınamadı.';
          haritaRenderRoutePanel(err);
          haritaStatus('❌ ' + err, 'error');
          return;
        }
        _harita.routeInfo = res;
        haritaDrawRoute(res.geometry || []);
        haritaRenderRoutePanel();
        const km = (res.distance_m / 1000).toFixed(1).replace('.', ',');
        const dk = Math.max(1, Math.round(res.duration_s / 60));
        haritaStatus('✅ ' + team.name + ' → ' + (s.saha || 'saha') + ' · ' + km + ' km · ' + dk + ' dk');
      } catch (e) {
        haritaRenderRoutePanel('Yol rotası alınamadı.');
        haritaStatus('❌ ' + e.message, 'error');
      } finally {
        if (seq === _harita.routeSeq) _harita.routeBusy = false;
      }
    }

    function _haritaBindSiteRoute(marker, s, c) {
      marker.on('click', function () {
        if (!_harita.routeTeam) return;
        try { marker.closePopup(); } catch (e) {}
        haritaRouteToSite(s, c);
      });
      return marker;
    }

    function _haritaVehicleIconHtml(v, showLabel) {
      const hiz = parseFloat(v.hiz) || 0;
      const moving = hiz > 1;
      const color = _haritaVehicleColor(v);
      const selected = _haritaIsSelectedVehicle(v) ? ' selected' : '';
      // Uzak zoom'da yalnız küçük nokta: onlarca ekip etiketi haritayı kaba dolduruyordu.
      if (!showLabel) {
        return `<div class="harita-vehicle-dot ${moving ? 'moving' : 'idle'}${selected}" ` +
          `style="--veh-color:${color}" title="🚚 ${_esc(_haritaVehicleLabel(v))}"></div>`;
      }
      return `<div class="harita-vehicle ${moving ? 'moving' : 'idle'}${selected}" ` +
        `style="--veh-color:${color}"><span>🚚 ${_esc(_haritaVehicleLabel(v))}</span></div>`;
    }
    function _haritaVehiclePopupHtml(v) {
      const hiz = parseFloat(v.hiz) || 0;
      const moving = hiz > 1;
      const label = _haritaVehicleLabel(v);
      return `<div class="harita-popup hp-veh"><b>🚚 ${_esc(label)}</b><br>
        ${v.sofor && v.sofor !== label ? '👤 ' + _esc(v.sofor) + '<br>' : ''}
        ${v.grup && v.grup !== label ? '👥 ' + _esc(v.grup) + '<br>' : ''}
        ${moving ? '🏃 ' + Math.round(hiz) + ' km/s' : '🅿️ Duruyor'}<br>
        ${v.adres ? '<small>' + _esc(v.adres) + '</small>'
                  : (v.il ? '<small>' + _esc(v.il) + ' / ' + _esc(v.ilce) + '</small>' : '')}
      </div>`;
    }
    function _haritaVehicleMarker(v, showLabel) {
      const lat = parseFloat(v && v.lat);
      const lon = parseFloat(v && v.lon);
      if (!isFinite(lat) || !isFinite(lon)) return null;
      const icon = L.divIcon({
        className: showLabel ? 'harita-vehicle-wrap' : 'harita-vehicle-dot-wrap',
        html: _haritaVehicleIconHtml(v, showLabel),
        iconSize: showLabel ? [0, 0] : [10, 10],
        iconAnchor: showLabel ? [0, 0] : [5, 5]
      });
      const marker = L.marker([lat, lon], { icon, zIndexOffset: 800 })
        .bindPopup(_haritaVehiclePopupHtml(v));
      marker._haritaVehicle = v;
      marker.on('click', () => haritaSelectVehicle(v, marker));
      return marker;
    }

    function haritaRenderVehicles() {
      const layer = _harita.layers && _harita.layers.vehicles;
      if (!layer) return;
      layer.clearLayers();
      if (!_haritaChk('harita-show-vehicles')) return;
      // Yakın zoom'da ekip adı, uzakta yalnız nokta (harita kalabalıklaşmasın).
      const showLabel = !!(_harita.map && _harita.map.getZoom() >= 11);
      (_harita.vehicles || []).forEach(v => {
        const m = _haritaVehicleMarker(v, showLabel);
        if (m) m.addTo(layer);
      });
    }

    function haritaStatus(msg, kind) {
      const el = document.getElementById('harita-status');
      if (!el) return;
      // Rota seçimi/ölçümü sürerken 20 sn'lik ekip yenilemesi bu mesajı ezmesin.
      if (!msg && _harita.routeTeam) {
        const team = _harita.routeTeam.name || 'ekip';
        const site = _harita.routeSite ? (_harita.routeSite.saha || 'saha') : '';
        let txt = '🚚 ' + team + (site ? ' → 📍 ' + site : ' seçildi — hedef saha seçin');
        if (_harita.routeInfo) {
          const km = (_harita.routeInfo.distance_m / 1000).toFixed(1).replace('.', ',');
          const dk = Math.max(1, Math.round(_harita.routeInfo.duration_s / 60));
          txt += ' · ' + km + ' km · ' + dk + ' dk';
        }
        el.textContent = txt;
        el.style.color = '#fbbf24';
        return;
      }
      if (msg) {
        el.textContent = msg;
        el.style.color = kind === 'warn' ? '#fbbf24' : (kind === 'error' ? '#f87171' : '');
        return;
      }
      const total = (allStations || []).length;
      const withCoords = (_harita.stations || []).length;
      const mains = _harita.mains ? _harita.mains.size : 0;
      const veh = (_harita.vehicles || []).length;
      const parts = [`📍 ${withCoords}/${total} saha koordinatlı`, `⚡ ${mains} mains`, `🚚 ${veh} ekip`];
      if (_haritaAlarmsOn()) parts.push('🚨 ' + ((_harita.alarmView || []).length) + ' alarmlı saha');
      if (_harita.vehicleError) parts.push('⚠️ ' + _harita.vehicleError);
      else if (_harita.lastVehicleAt) parts.push('ekip: ' + _harita.lastVehicleAt);
      el.textContent = parts.join(' · ');
      el.style.color = _harita.vehicleError ? '#fbbf24' : '';
    }

    // Harita ve potansiyel giriş taraması aynı anda isterse tek CDP okuması yapılsın.
    let _mapVehiclesInFlight = null;
    function _mapVehiclesShared() {
      if (_mapVehiclesInFlight) return _mapVehiclesInFlight;
      _mapVehiclesInFlight = Promise.resolve()
        .then(() => window.pywebview.api.map_vehicles())
        .finally(() => { _mapVehiclesInFlight = null; });
      return _mapVehiclesInFlight;
    }

    async function haritaLoadVehicles(silent) {
      if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.map_vehicles) {
        _harita.vehicleError = 'Arvento köprüsü yok (pencere hazır değil).';
        haritaStatus();
        return;
      }
      try {
        const res = await _mapVehiclesShared();
        if (res && res.success) {
          _harita.vehicles = res.vehicles || [];
          _harita.vehicleError = '';
          _harita.lastVehicleAt = new Date().toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' });
        } else {
          _harita.vehicles = [];
          _harita.vehicleError = (res && res.error) || 'Arvento okunamadı.';
        }
      } catch (e) {
        _harita.vehicles = [];
        _harita.vehicleError = 'Arvento okunamadı: ' + e.message;
      }
      haritaRenderVehicles();
      haritaStatus();
    }

    function haritaFit() {
      if (_harita.view3d) { harita3dFit(); return; }
      if (!_harita.map) return;
      if (_harita.viewBolge) { _bolge.sig = ''; _bolge.fitPending = true; haritaBolgeDraw(); return; }
      const pts = [];
      (_harita.stations || []).forEach(x => pts.push([x.c.lat, x.c.lon]));
      (_harita.vehicles || []).forEach(v => pts.push([parseFloat(v.lat), parseFloat(v.lon)]));
      const valid = pts.filter(p => isFinite(p[0]) && isFinite(p[1]) && !(p[0] === 0 && p[1] === 0));
      if (!valid.length) { _harita.map.setView([37.8, 31.9], 7); return; }
      _harita.map.fitBounds(L.latLngBounds(valid).pad(0.08));
    }

    function haritaRefresh() {
      haritaRenderStations();
      haritaLoadVehicles(true);
    }

    function haritaStartAuto() {
      haritaStopAuto();
      _harita.tarm = setInterval(() => {
        if (!_haritaMasterVisible() || document.hidden) return;
        haritaLoadVehicles(true);
        haritaRenderAlarms();
      }, 20000);
    }

    function haritaStopAuto() {
      if (_harita.tarm) { clearInterval(_harita.tarm); _harita.tarm = null; }
    }

    function haritaOnStationsChanged() {
      if (!_harita.map) {
        if (_harita.view3d) harita3dDraw();
        return;
      }
      _harita.alarmSig = '';            // saha eşleşmeleri/koordinatlar değişti → listeyi kur
      haritaRenderAlarms();
      haritaRenderStations();
      if (_haritaMasterVisible()) haritaFit();
    }

    // ===== 🎯 POTANSİYEL GİRİŞLER (ekip bir sahanın dibinde 5 dk+) =====
    // Ekip sahanın 150 m yakınında ve hızı <= 5 km/s ise sayaç başlar; 5 dk
    // kesintisiz sürerse Potansiyel Girişler'e düşer + masaüstü bildirimi gider.
    const POTENTIAL_RADIUS_M = 150;
    const POTENTIAL_MIN_MS = 5 * 60 * 1000;
    const POTENTIAL_MAX_SPEED = 5;
    const POTENTIAL_SCAN_MS = 30000;
    const POTENTIAL_STALE_MS = 75000;
    const POTENTIAL_STORAGE_KEY = 'userPotentialEntries';
    const POTENTIAL_MAX_ENTRIES = 100;
    // Yoksayılan ekip–saha çiftleri (ör. ekibin evi sahanın dibinde). `user*` anahtarı
    // olduğu için user_settings.json'a da yedeklenir; uygulama kapanınca kaybolmaz.
    const POTENTIAL_IGNORE_KEY = 'userPotentialIgnores';
    const _potential = {
      entries: [], ignores: [], active: {}, timer: null, busy: false,
      lastScanAt: 0, siteOwner: null, sites: [], pendingSave: null
    };
    let _girislerSub = 'acik';

    function _potentialDistanceM(lat1, lon1, lat2, lon2) {
      const R = 6371000;
      const rad = d => d * Math.PI / 180;
      const dLat = rad(lat2 - lat1);
      const dLon = rad(lon2 - lon1);
      const a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
        Math.cos(rad(lat1)) * Math.cos(rad(lat2)) *
        Math.sin(dLon / 2) * Math.sin(dLon / 2);
      return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
    }

    function _potentialSites() {
      const stations = allStations || [];
      if (_potential.siteOwner === stations && _potential.sites.length) return _potential.sites;
      const sites = [];
      stations.forEach(s => {
        const name = String((s && s.saha) || '').trim();
        if (!name) return;
        const c = _haritaCoords(s);
        if (c) sites.push({ saha: name, lat: c.lat, lon: c.lon });
      });
      _potential.siteOwner = stations;
      _potential.sites = sites;
      return sites;
    }

    function _potentialNearestSite(lat, lon, sites) {
      let best = null;
      let bestD = Infinity;
      for (let i = 0; i < sites.length; i++) {
        const s = sites[i];
        const d = _potentialDistanceM(lat, lon, s.lat, s.lon);
        if (d < bestD) { bestD = d; best = s; }
      }
      return (best && bestD <= POTENTIAL_RADIUS_M) ? { site: best, distance: bestD } : null;
    }

    function _potentialSave() {
      try { localStorage.setItem(POTENTIAL_STORAGE_KEY, JSON.stringify(_potential.entries || [])); } catch (e) {}
    }

    function _potentialSiteName(siteKey, site) {
      return normalizeTr(String(site || String(siteKey || '').split('|')[0] || ''));
    }

    // Aynı ekip (Arvento cihaz kimliği) + aynı saha (ad ya da konum anahtarı) → yoksay.
    function _potentialIsIgnored(teamKey, siteKey, site) {
      const name = _potentialSiteName(siteKey, site);
      return (_potential.ignores || []).some(g =>
        g.teamKey === teamKey && (g.siteKey === siteKey || (name && g.siteName === name)));
    }

    function _potentialSaveIgnores() {
      try { localStorage.setItem(POTENTIAL_IGNORE_KEY, JSON.stringify(_potential.ignores || [])); } catch (e) {}
    }

    function potentialIgnoreEntry(i) {
      const e = (_potential.entries || [])[parseInt(i, 10)];
      if (!e || !e.teamKey) return;
      if (!confirm('🔕 ' + (e.team || 'Ekip') + ' — ' + (e.site || 'saha') +
        ' çifti bundan sonra potansiyel giriş sayılmasın mı?\n(Başka ekipler bu sahada, bu ekip başka sahalarda yine yakalanır.)')) return;
      if (!_potentialIsIgnored(e.teamKey, e.siteKey, e.site)) {
        _potential.ignores.unshift({
          teamKey: e.teamKey, siteKey: e.siteKey || '', siteName: _potentialSiteName(e.siteKey, e.site),
          team: e.team || '', site: e.site || '', at: Date.now()
        });
        _potentialSaveIgnores();
      }
      // Bu çiftin mevcut kayıtları ve sayacı da kalksın.
      _potential.entries = (_potential.entries || []).filter(x =>
        !(x.teamKey === e.teamKey && _potentialIsIgnored(x.teamKey, x.siteKey, x.site)));
      Object.keys(_potential.active || {}).forEach(k => {
        const st = _potential.active[k];
        if (_potentialIsIgnored(st.teamKey, st.siteKey, st.site)) delete _potential.active[k];
      });
      _potentialSave();
      _potentialRender();
      showToast('🔕 Yoksayıldı: ' + (e.team || 'ekip') + ' — ' + (e.site || 'saha'), 'info', 4000);
    }

    function potentialUnignore(i) {
      const idx = parseInt(i, 10);
      if (!(idx >= 0 && idx < (_potential.ignores || []).length)) return;
      _potential.ignores.splice(idx, 1);
      _potentialSaveIgnores();
      _potentialRender();
    }

    function _potentialLoad() {
      try {
        const ig = JSON.parse(localStorage.getItem(POTENTIAL_IGNORE_KEY) || '[]');
        _potential.ignores = Array.isArray(ig) ? ig.filter(g => g && g.teamKey) : [];
      } catch (e) {
        _potential.ignores = [];
      }
      try {
        const raw = JSON.parse(localStorage.getItem(POTENTIAL_STORAGE_KEY) || '[]');
        _potential.entries = Array.isArray(raw)
          ? raw.filter(e => e && e.team && e.site).slice(0, POTENTIAL_MAX_ENTRIES)
          : [];
      } catch (e) {
        _potential.entries = [];
      }
      _potentialRender();
    }

    function _potentialStatus(msg, kind) {
      const el = document.getElementById('potansiyel-status-text');
      if (!el) return;
      el.textContent = msg || '';
      el.style.color = kind === 'error' ? '#f87171' : (kind === 'warn' ? '#fbbf24' : (kind === 'ok' ? '#34d399' : ''));
    }

    function _potentialStamp(ts) {
      const d = new Date(Number(ts) || Date.now());
      if (!isFinite(d.getTime())) return '-';
      return d.toLocaleDateString('tr-TR', { day: '2-digit', month: '2-digit' }) + ' ' +
        d.toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit' });
    }

    function _potentialRender() {
      const entries = _potential.entries || [];
      const tag = document.getElementById('potansiyel-count-tag');
      if (tag) tag.textContent = entries.length + ' Adet';
      const subCount = document.getElementById('potansiyel-count');
      if (subCount) subCount.textContent = entries.length;
      _potentialRenderIgnores();
      const tbody = document.getElementById('potansiyel-tbody');
      if (!tbody) return;
      if (!entries.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="potential-empty">Henüz potansiyel giriş yok. Bir ekip sahanın 150 m yakınında 5 dk durunca buraya düşer.</td></tr>';
        return;
      }
      tbody.innerHTML = entries.map((e, i) => {
        const dist = Math.max(0, Math.round(parseFloat(e.distance_m) || 0));
        const mins = Math.max(5, Math.round(parseFloat(e.duration_min) || 5));
        return '<tr class="potential-row" oncontextmenu="potentialCtxRoute(event, ' + i + ')" title="Sağ tık: ' + _esc(e.site || 'saha') + ' için rapora giriş formunu aç">' +
          '<td class="pt-team">🚚 ' + _esc(e.team || 'ekip') + '</td>' +
          '<td class="pt-site">📍 ' + _esc(e.site || 'saha') + '</td>' +
          '<td>' + dist + ' m</td>' +
          '<td><b>' + mins + ' dk</b></td>' +
          '<td>' + _esc(_potentialStamp(e.detectedAt)) + '</td>' +
          '<td style="white-space:nowrap;"><button class="btn secondary" onclick="potentialIgnoreEntry(' + i + ')" title="Bu ekip bu sahada bir daha potansiyel giriş sayılmasın (ör. ekibin evi sahanın yakınında)" style="padding:0.15rem 0.45rem; font-size:0.7rem; margin-right:0.25rem;">🔕 Yoksay</button>' +
          '<button class="btn secondary" onclick="potentialRemoveEntry(' + i + ')" style="padding:0.15rem 0.45rem; font-size:0.7rem;">Sil</button></td>' +
          '</tr>';
      }).join('');
    }

    function _potentialRenderIgnores() {
      const list = _potential.ignores || [];
      const cnt = document.getElementById('potansiyel-ignore-count');
      if (cnt) cnt.textContent = list.length;
      const box = document.getElementById('potansiyel-ignore-list');
      if (!box) return;
      if (!list.length) {
        box.innerHTML = '<div class="potential-empty">Yoksayılan ekip–saha çifti yok. Listede bir kaydın yanındaki 🔕 Yoksay ile eklenir.</div>';
        return;
      }
      box.innerHTML = list.map((g, i) =>
        '<div class="potential-ignore-row">🚚 ' + _esc(g.team || g.teamKey) + ' <span>—</span> 📍 ' + _esc(g.site || g.siteName || '') +
        ' <small>' + _esc(_potentialStamp(g.at)) + '</small>' +
        '<button class="btn secondary" onclick="potentialUnignore(' + i + ')" style="padding:0.1rem 0.4rem; font-size:0.68rem; margin-left:auto;">↩ Geri aç</button></div>'
      ).join('');
    }

    function potentialRemoveEntry(i) {
      const idx = parseInt(i, 10);
      if (!(idx >= 0 && idx < (_potential.entries || []).length)) return;
      _potential.entries.splice(idx, 1);
      _potentialSave();
      _potentialRender();
    }

    // Potansiyel satıra SAĞ TIK → o saha için "Rapora Giriş Ekle" formu açılır
    // (tablodaki saha adına sağ tık ile aynı akış: omcEntryForSite).
    // Kayıt başarıyla yazılırsa bu potansiyel giriş listeden düşürülür.
    function potentialCtxRoute(ev, i) {
      const e = (_potential.entries || [])[parseInt(i, 10)];
      if (!e) return false;
      if (ev) {
        ev.preventDefault();
        if (ev.stopPropagation) ev.stopPropagation();
      }
      _potential.pendingSave = { id: e.id || '', teamKey: e.teamKey || '', siteKey: e.siteKey || '', site: e.site || '', team: e.team || '' };
      omcEntryForSite(e.site, e.team);
      return false;
    }

    // Potansiyel satırdan açılan form kaydedildiyse o kaydı listeden düşürür.
    // (Kayıt id'si yoksa ekip+saha çifti eşleşmesiyle bulunur.)
    function _potentialDropAfterSave() {
      const p = _potential.pendingSave;
      _potential.pendingSave = null;
      if (!p) return false;
      const before = (_potential.entries || []).length;
      _potential.entries = (_potential.entries || []).filter(e => {
        if (p.id && e.id) return e.id !== p.id;
        return !(p.teamKey && p.siteKey && e.teamKey === p.teamKey && e.siteKey === p.siteKey);
      });
      if (_potential.entries.length === before) return false;
      _potentialSave();
      _potentialRender();
      return true;
    }

    function potentialClearEntries() {
      if (!(_potential.entries || []).length) return;
      if (!confirm('Potansiyel giriş kayıtları temizlensin mi?')) return;
      _potential.entries = [];
      _potentialSave();
      _potentialRender();
      _potentialStatus('Liste temizlendi.', '');
    }

    async function _potentialNotify(entry) {
      try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.notify_potential_entry) {
          await window.pywebview.api.notify_potential_entry(
            entry.team || '', entry.site || '', entry.duration_min || 5, entry.distance_m || 0);
        }
      } catch (e) {}
    }

    function _potentialAddEntry(entry) {
      const id = String(entry.teamKey || '') + '|' + String(entry.siteKey || '') + '|' +
        Math.round(Number(entry.since || Date.now()) / 1000);
      if ((_potential.entries || []).some(e => e.id === id)) return;
      const rec = Object.assign({}, entry, { id, detectedAt: Number(entry.detectedAt) || Date.now() });
      _potential.entries.unshift(rec);
      _potential.entries = _potential.entries.slice(0, POTENTIAL_MAX_ENTRIES);
      _potentialSave();
      _potentialRender();
      showToast('🚪 Potansiyel giriş: ' + rec.team + ' — ' + rec.site + ' · ' + rec.duration_min + ' dk', 'info', 9000);
      _potentialNotify(rec);
    }

    function _potentialProcess(vehicles, now) {
      const sites = _potentialSites();
      const active = _potential.active || (_potential.active = {});
      const seen = new Set();
      (Array.isArray(vehicles) ? vehicles : []).forEach(v => {
        const lat = parseFloat(v && v.lat);
        const lon = parseFloat(v && v.lon);
        if (!isFinite(lat) || !isFinite(lon) || (lat === 0 && lon === 0)) return;
        const teamKey = _haritaVehicleKey(v);
        if (!teamKey) return;
        const speed = parseFloat(v && v.hiz);
        if (isFinite(speed) && speed > POTENTIAL_MAX_SPEED) {
          Object.keys(active).forEach(k => {
            if (active[k].teamKey === teamKey) delete active[k];
          });
          return;
        }
        const near = _potentialNearestSite(lat, lon, sites);
        if (!near) return;
        const siteKey = normalizeTr(near.site.saha) + '|' +
          near.site.lat.toFixed(4) + ',' + near.site.lon.toFixed(4);
        if (_potentialIsIgnored(teamKey, siteKey, near.site.saha)) return;
        const key = teamKey + '|' + siteKey;
        seen.add(key);
        let st = active[key];
        if (!st) {
          st = active[key] = {
            key, teamKey, team: _haritaVehicleLabel(v), site: near.site.saha, siteKey,
            since: now, lastSeen: now, notified: false
          };
        } else if (now - (st.lastSeen || now) > POTENTIAL_STALE_MS) {
          st.since = now;
          st.notified = false;
        }
        st.lastSeen = now;
        st.team = _haritaVehicleLabel(v);
        st.site = near.site.saha;
        st.distance = near.distance;
        st.speed = isFinite(speed) ? speed : 0;
        if (!st.notified && (now - st.since) >= POTENTIAL_MIN_MS) {
          st.notified = true;
          _potentialAddEntry({
            teamKey: teamKey, siteKey: siteKey, team: st.team, site: st.site,
            since: st.since, detectedAt: now,
            distance_m: Math.round(near.distance),
            duration_min: Math.max(5, Math.round((now - st.since) / 60000)),
            speed: st.speed, lat: lat, lon: lon
          });
        }
      });
      Object.keys(active).forEach(k => {
        if (!seen.has(k) && now - (active[k].lastSeen || now) > POTENTIAL_STALE_MS) {
          delete active[k];
        }
      });
    }

    async function potentialScanNow(manual) {
      if (_potential.busy) return;
      if (!allStations || !allStations.length) {
        _potentialStatus('⚠️ Saha listesi yüklenmedi; koordinatlı sahalar bekleniyor.', 'warn');
        return;
      }
      if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.map_vehicles) {
        _potentialStatus('⚠️ Arvento köprüsü yok (pencere hazır değil).', 'warn');
        return;
      }
      _potential.busy = true;
      const btn = document.getElementById('potansiyel-refresh-btn');
      if (manual && btn) { btn.disabled = true; btn.textContent = '⏳ Taranıyor...'; }
      _potentialStatus('⏳ Arvento ekipleri taranıyor…', 'warn');
      try {
        const res = await _mapVehiclesShared();
        const now = Date.now();
        if (!res || !res.success) {
          _potentialStatus('❌ ' + ((res && res.error) || 'Arvento okunamadı.'), 'error');
        } else if (!_potentialSites().length) {
          _potentialStatus('⚠️ Koordinatlı saha yok; saha listesini kontrol edin.', 'warn');
        } else {
          _potentialProcess(res.vehicles || [], now);
          _potentialStatus('✅ ' + (res.count || (res.vehicles || []).length) + ' ekip tarandı · ' + _potential.entries.length + ' potansiyel giriş', 'ok');
        }
      } catch (e) {
        _potentialStatus('❌ ' + (e && e.message ? e.message : e), 'error');
      } finally {
        _potential.lastScanAt = Date.now();
        _potential.busy = false;
        const stamp = document.getElementById('potansiyel-last-scan');
        if (stamp) stamp.textContent = 'Son tarama: ' + _potentialStamp(_potential.lastScanAt);
        if (manual && btn) { btn.disabled = false; btn.textContent = '🔄 Şimdi Tara'; }
      }
    }

    function potentialStartMonitor() {
      _potentialLoad();
      if (_potential.timer) clearInterval(_potential.timer);
      _potential.timer = setInterval(() => {
        if (!_potential.busy) potentialScanNow(false);
      }, POTENTIAL_SCAN_MS);
      setTimeout(() => { if (!_potential.busy) potentialScanNow(false); }, 2500);
    }

    function _girislerApplySub() {
      const acik = document.getElementById('girisler-acik-panel');
      const pot = document.getElementById('potansiyel-girisler-panel');
      const tabAcik = document.getElementById('girisler-sub-acik');
      const tabPot = document.getElementById('girisler-sub-potansiyel');
      if (acik) acik.style.display = _girislerSub === 'acik' ? '' : 'none';
      if (pot) pot.style.display = _girislerSub === 'potansiyel' ? '' : 'none';
      if (tabAcik) tabAcik.classList.toggle('active', _girislerSub === 'acik');
      if (tabPot) tabPot.classList.toggle('active', _girislerSub === 'potansiyel');
      const results = document.getElementById('results-section');
      if (results) results.style.display = _girislerSub === 'acik' ? '' : 'none';
      if (_girislerSub === 'potansiyel') {
        _potentialLoad();
        _potentialRender();
      }
    }

    function selectGirislerSub(key) {
      _girislerSub = key === 'potansiyel' ? 'potansiyel' : 'acik';
      _girislerApplySub();
      if (_girislerSub === 'potansiyel') potentialScanNow(false);
      else renderTable();
    }

    // ===== SEKME AYARLARI (sıra + göster/gizle + açılış sekmesi) =====
    const TAB_DEFS = [
      { key: 'tedas',     label: '⚡ TEDAŞ' },
      { key: 'takip',     label: '⭐ Takip' },
      { key: 'sahalar',   label: '📋 Tüm Sahalar' },
      { key: 'kapi',      label: '🚪 Kapı Açık' },
      { key: 'ows',       label: '⚡ Mains' },
      { key: 'tumalarm',  label: '🚨 Tüm Alarmlar' },
      { key: 'jenerator', label: '⚡ Jeneratörler' },
      { key: 'girisler',  label: '🚪 Girişler' },
      { key: 'mml',       label: '🛠️ MML' },
      { key: 'saha',      label: '🔍 Saha' }
    ];
    const TAB_KEYS = TAB_DEFS.map(t => t.key);
    const DEFAULT_TAB_SETTINGS = { order: TAB_KEYS.slice(), hidden: {}, defaultTab: 'sahalar' };
    let _tabSettings = JSON.parse(JSON.stringify(DEFAULT_TAB_SETTINGS));

    function tabLabel(key) {
      const d = TAB_DEFS.find(t => t.key === key);
      return d ? d.label : key;
    }

    function loadTabSettings() {
      try {
        const saved = localStorage.getItem('userTabSettings');
        const s = saved ? JSON.parse(saved) : null;
        // Eski planli/ariza sekmeleri TEDAŞ altında birleşti; eski kilitli → Saha.
        let order = (s && Array.isArray(s.order))
          ? s.order.map(k => {
              if (k === 'planli' || k === 'ariza') return 'tedas';
              if (k === 'board') return 'saha';
              return k;
            }).filter(k => TAB_KEYS.includes(k))
          : [];
        order = [...new Set(order)];
        TAB_KEYS.forEach(k => { if (!order.includes(k)) order.push(k); });   // yeni sekmeler sona
        const hidden = (s && s.hidden && typeof s.hidden === 'object') ? { ...s.hidden } : {};
        if (hidden.planli || hidden.ariza) hidden.tedas = true;
        if (hidden.board) hidden.saha = true;
        delete hidden.planli; delete hidden.ariza; delete hidden.kilitli; delete hidden.board;
        const rawDefault = s && s.defaultTab;
        if (rawDefault === 'planli' || rawDefault === 'ariza') lastTedasCat = rawDefault;
        const defaultTab = (rawDefault === 'planli' || rawDefault === 'ariza') ? 'tedas'
          : ((rawDefault === 'kilitli' || rawDefault === 'board') ? 'saha'
            : (TAB_KEYS.includes(rawDefault) ? rawDefault : 'sahalar'));
        _tabSettings = { order, hidden, defaultTab };
      } catch (e) {
        _tabSettings = JSON.parse(JSON.stringify(DEFAULT_TAB_SETTINGS));
      }
      applyTabSettings();
    }

    function saveTabSettings() {
      try { localStorage.setItem('userTabSettings', JSON.stringify(_tabSettings)); } catch (e) {}
    }

    // Sekme çubuğunun DOM sırasını ve görünürlüğünü ayarlara göre uygular
    function applyTabSettings() {
      const bar = document.querySelector('.category-tabs');
      if (!bar) return;
      _tabSettings.order.forEach(key => {
        const el = document.getElementById('tab-' + key);
        if (!el) return;
        bar.appendChild(el);
        el.style.display = _tabSettings.hidden[key] ? 'none' : '';
      });
      // Seçili sekme gizlendiyse ilk görünür sekmeye geç
      const selTab = (selectedCategory === 'planli' || selectedCategory === 'ariza') ? 'tedas'
        : (selectedCategory === 'kilitli' ? 'saha' : selectedCategory);
      if (_tabSettings.hidden[selTab]) {
        const first = _tabSettings.order.find(k => !_tabSettings.hidden[k]);
        if (first) selectCategory(first);
      }
    }

    function moveTab(key, dir) {
      const i = _tabSettings.order.indexOf(key);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= _tabSettings.order.length) return;
      _tabSettings.order.splice(i, 1);
      _tabSettings.order.splice(j, 0, key);
      saveTabSettings();
      applyTabSettings();
      renderTabSettingsUI();
    }

    function toggleTabVisible(key, isVisible) {
      // Tüm sekmeler gizlenemez: en az bir sekme görünür kalmalı
      if (!isVisible) {
        const remaining = _tabSettings.order.filter(k => k !== key && !_tabSettings.hidden[k]);
        if (!remaining.length) {
          showToast('⚠️ En az bir sekme görünür kalmalı.', 'error', 3000);
          renderTabSettingsUI();
          return;
        }
      }
      _tabSettings.hidden[key] = !isVisible;
      saveTabSettings();
      applyTabSettings();
      renderTabSettingsUI();
    }

    function setDefaultTab(key) {
      if (!TAB_KEYS.includes(key)) return;
      _tabSettings.defaultTab = key;
      saveTabSettings();
    }

    function resetTabSettings() {
      _tabSettings = JSON.parse(JSON.stringify(DEFAULT_TAB_SETTINGS));
      saveTabSettings();
      applyTabSettings();
      renderTabSettingsUI();
      selectCategory(_tabSettings.defaultTab);   // varsayılan sekmeye dön
    }

    function renderTabSettingsUI() {
      const box = document.getElementById('settings-tabs-container');
      const sel = document.getElementById('settings-default-tab');
      if (sel) {
        sel.innerHTML = '';
        _tabSettings.order.filter(k => !_tabSettings.hidden[k]).forEach(key => {
          const opt = document.createElement('option');
          opt.value = key;
          opt.textContent = tabLabel(key);
          if (key === _tabSettings.defaultTab) opt.selected = true;
          sel.appendChild(opt);
        });
        if (!_tabSettings.hidden[_tabSettings.defaultTab]) sel.value = _tabSettings.defaultTab;
      }
      if (!box) return;
      box.innerHTML = '';
      _tabSettings.order.forEach((key, idx) => {
        const row = document.createElement('div');
        row.className = 'settings-checkbox-item';
        row.style.cssText = 'justify-content:flex-start; gap:0.45rem; padding:0.35rem 0.55rem;';

        const up = document.createElement('button');
        up.type = 'button';
        up.textContent = '▲';
        up.title = 'Yukarı taşı';
        up.className = 'btn secondary btn-sm';
        up.style.cssText = 'padding:0.05rem 0.4rem; font-size:0.7rem;';
        up.disabled = idx === 0;
        up.addEventListener('click', () => moveTab(key, -1));

        const down = document.createElement('button');
        down.type = 'button';
        down.textContent = '▼';
        down.title = 'Aşağı taşı';
        down.className = 'btn secondary btn-sm';
        down.style.cssText = 'padding:0.05rem 0.4rem; font-size:0.7rem;';
        down.disabled = idx === _tabSettings.order.length - 1;
        down.addEventListener('click', () => moveTab(key, 1));

        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = !_tabSettings.hidden[key];
        cb.title = 'Sekmeyi göster/gizle';
        cb.addEventListener('change', () => toggleTabVisible(key, cb.checked));

        const span = document.createElement('span');
        span.textContent = tabLabel(key);
        span.style.flex = '1 1 auto';

        row.appendChild(up);
        row.appendChild(down);
        row.appendChild(cb);
        row.appendChild(span);
        box.appendChild(row);
      });
    }

    function resetColumnWidths() {
      try { localStorage.removeItem('omc_table_col_widths'); } catch (e) {}
      const table = document.getElementById('results-table');
      if (table) table.querySelectorAll('th').forEach(th => { th.style.width = ''; });
      showToast('↔ Sütun genişlikleri sıfırlandı.', 'info', 2500);
    }

    function syncSettingsModalCheckboxes() {
      for (const [key, isVisible] of Object.entries(_columnSettings)) {
        const cb = document.getElementById(`set-col-${key}`);
        if (cb) cb.checked = !!isVisible;
      }
    }

    function toggleColumnSetting(key, isChecked) {
      _columnSettings[key] = !!isChecked;
      try {
        localStorage.setItem('userColumnSettings', JSON.stringify(_columnSettings));
      } catch (e) {}
      applyColumnSettings();
    }

    function resetColumnSettings() {
      _columnSettings = { ...DEFAULT_COLUMN_SETTINGS };
      try {
        localStorage.setItem('userColumnSettings', JSON.stringify(_columnSettings));
      } catch (e) {}
      syncSettingsModalCheckboxes();
      applyColumnSettings();
    }

    function openSettingsModal() {
      if (typeof themeRenderSettingsUI === 'function') themeRenderSettingsUI();   // 🎨 src/theme.js
      syncSettingsModalCheckboxes();
      renderExtraColumnSettingsUI();
      renderColumnOrderUI();
      renderTabSettingsUI();
      loadTelegramSettings();
      loadOssCredentials();
      loadOssLoginStatus();
      const modal = document.getElementById('settings-modal');
      if (modal) modal.style.display = 'flex';
    }

    // ===== OSSFACE GİRİŞ BİLGİLERİ =====
    // Şifre arayüze hiç geri gelmez; yalnız "kayıtlı mı" bilgisi gösterilir.

    function renderOssCredStatus(st) {
      const el = document.getElementById('oss-cred-status');
      if (!el) return;
      st = st || {};
      const lines = [];
      if (st.username) {
        lines.push(`👤 Kayıtlı kullanıcı: ${st.username} · şifre: ${st.has_password ? 'kayıtlı ✅' : 'kayıtlı değil ⚠️'}`);
        if (st.saved_at) lines.push('Son değişiklik: ' + st.saved_at);
      } else {
        lines.push('Kayıtlı giriş bilgisi yok.');
      }
      if (st.secure_storage === false) lines.push('⚠️ Güvenli saklama (Windows DPAPI) kullanılamıyor — şifre kaydedilemez.');
      el.textContent = lines.join('\n');
    }

    async function loadOssCredentials() {
      const el = document.getElementById('oss-cred-status');
      if (!(window.pywebview && window.pywebview.api && window.pywebview.api.oss_get_credentials)) {
        if (el) el.textContent = 'Giriş ayarı yüklenemedi (uygulamayı yeniden başlatın).';
        return;
      }
      try {
        const st = await window.pywebview.api.oss_get_credentials();
        const userEl = document.getElementById('oss-username');
        if (userEl) userEl.value = (st && st.username) || '';
        const passEl = document.getElementById('oss-password');
        if (passEl) {
          passEl.value = '';
          passEl.placeholder = (st && st.has_password)
            ? 'Şifre kayıtlı — değiştirmek için yenisini yazın'
            : 'Şifre';
        }
        renderOssCredStatus(st);
      } catch (e) {
        if (el) el.textContent = 'Giriş bilgisi okunamadı: ' + e.message;
      }
    }

    async function saveOssCredentials() {
      const btn = document.getElementById('oss-save-btn');
      const userEl = document.getElementById('oss-username');
      const passEl = document.getElementById('oss-password');
      const username = userEl ? userEl.value.trim() : '';
      if (!username) { showToast('Kullanıcı adı boş olamaz.', 'error', 3000); return; }
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Kaydediliyor...'; }
      try {
        const res = await window.pywebview.api.oss_save_credentials({
          username: username,
          password: passEl ? passEl.value : ''
        });
        if (passEl) passEl.value = '';
        if (res && res.success) {
          showToast('🔐 OSSFace giriş bilgisi kaydedildi.', 'success', 3000);
        } else {
          showToast('Kaydedilemedi: ' + ((res && res.error) || 'bilinmeyen hata'), 'error', 5000);
        }
        await loadOssCredentials();
      } catch (e) {
        showToast('Kaydedilemedi: ' + e.message, 'error', 4000);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '💾 Kaydet'; }
      }
    }

    // ===== OSSFACE TARAYICISIZ GİRİŞ =====
    function _ossLoginEl(id){ return document.getElementById(id); }
    function renderOssLoginStatus(st) {
      const el = _ossLoginEl('oss-login-status');
      const smsBox = _ossLoginEl('oss-sms-code');
      const verifyBtn = _ossLoginEl('oss-sms-verify-btn');
      const resendBtn = _ossLoginEl('oss-sms-resend-btn');
      const loginBtn = _ossLoginEl('oss-login-btn');
      const logoutBtn = _ossLoginEl('oss-logout-btn');
      st = st || {};
      const awaiting = !!st.awaiting_code, loggedIn = !!st.logged_in;
      if (smsBox) smsBox.style.display = awaiting ? '' : 'none';
      if (verifyBtn) verifyBtn.style.display = awaiting ? '' : 'none';
      if (resendBtn) resendBtn.style.display = awaiting ? '' : 'none';
      if (logoutBtn) logoutBtn.style.display = loggedIn ? '' : 'none';
      if (loginBtn) loginBtn.style.display = (awaiting || loggedIn) ? 'none' : '';
      if (el) {
        if (loggedIn) el.textContent = '✅ Tarayıcısız oturum açık.';
        else if (awaiting) el.textContent = '📲 SMS kodu ' + (st.entity ? st.entity + ' ' : '') + 'numarasına gönderildi — kodu girip Doğrula\'ya basın.';
        else el.textContent = '—';
      }
    }

    async function loadOssLoginStatus() {
      if (!(window.pywebview && window.pywebview.api && window.pywebview.api.oss_login_status)) return;
      try { renderOssLoginStatus(await window.pywebview.api.oss_login_status()); } catch (e) {}
    }

    async function ossLoginBegin() {
      const btn = _ossLoginEl('oss-login-btn');
      const el = _ossLoginEl('oss-login-status');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Bağlanılıyor...'; }
      if (el) el.textContent = '⏳ Oturum başlatılıyor...';
      try {
        const res = await window.pywebview.api.oss_login_begin();
        if (!res.success) { if (el) el.textContent = '❌ ' + (res.error || 'giriş başarısız'); return; }
        if (res.logged_in) { renderOssLoginStatus({logged_in: true}); showToast('✅ Tarayıcısız oturum açıldı.', 'success', 3000); return; }
        renderOssLoginStatus({awaiting_code: true, entity: res.entity});
        if (res.sms === false && el) el.textContent += '\n⚠️ SMS gönderilemedi: ' + (res.sms_error || '') + ' — "Kodu tekrar gönder" deneyin.';
        const box = _ossLoginEl('oss-sms-code'); if (box) box.focus();
      } catch (e) { if (el) el.textContent = '❌ ' + e.message; }
      finally { if (btn) { btn.disabled = false; btn.textContent = '🔓 Giriş yap'; } }
    }

    async function ossLoginVerify() {
      const box = _ossLoginEl('oss-sms-code');
      const btn = _ossLoginEl('oss-sms-verify-btn');
      const el = _ossLoginEl('oss-login-status');
      const code = box ? box.value.trim() : '';
      if (!code) { showToast('SMS kodunu girin.', 'error', 2500); return; }
      if (btn) { btn.disabled = true; btn.textContent = '⏳...'; }
      try {
        const res = await window.pywebview.api.oss_login_verify(code);
        if (res.success && res.logged_in) {
          if (box) box.value = '';
          renderOssLoginStatus({logged_in: true});
          showToast('✅ Tarayıcısız oturum açıldı.', 'success', 3000);
        } else if (el) {
          el.textContent = '❌ ' + (res.error || 'kod doğrulanamadı');
        }
      } catch (e) { if (el) el.textContent = '❌ ' + e.message; }
      finally { if (btn) { btn.disabled = false; btn.textContent = 'Doğrula'; } }
    }

    async function ossLoginResend() {
      const el = _ossLoginEl('oss-login-status');
      try {
        const res = await window.pywebview.api.oss_login_resend_code();
        if (res.success) showToast('📲 SMS tekrar gönderildi.', 'success', 2500);
        else if (el) el.textContent = '❌ ' + (res.error || 'gönderilemedi');
      } catch (e) { if (el) el.textContent = '❌ ' + e.message; }
    }

    async function ossLogout() {
      try { await window.pywebview.api.oss_logout(); } catch (e) {}
      renderOssLoginStatus({logged_in: false});
      showToast('Tarayıcısız oturum kapatıldı.', 'info', 2500);
    }

    async function clearOssCredentials() {
      try {
        await window.pywebview.api.oss_clear_credentials();
        showToast('🗑️ Kayıtlı OSSFace giriş bilgisi silindi.', 'success', 3000);
        await loadOssCredentials();
      } catch (e) {
        showToast('Silinemedi: ' + e.message, 'error', 4000);
      }
    }

    // ===== TELEGRAM BOT AYARLARI =====

    function renderTelegramStatus(st) {
      const el = document.getElementById('tg-status');
      if (!el) return;
      st = st || {};
      const parts = [];
      parts.push(st.running
        ? `✅ Bot çalışıyor${st.username ? ' (@' + st.username + ')' : ''}`
        : '⏹️ Bot kapalı');
      if (st.info) parts.push(st.info);
      parts.push(`Komut: ${st.handled || 0} işlendi · ${st.ignored || 0} yok sayıldı · ${st.errors || 0} hata`);
      if ((st.seen_chat_ids || []).length) parts.push('Görülen sohbetler: ' + st.seen_chat_ids.join(', '));
      parts.push('Saha listesi: ' + (st.station_file || 'seçilmemiş'));
      if (st.voice) parts.push(`Sesli not: ${st.voice.received || 0} alındı · ${st.voice.written || 0} yazıldı · ${st.voice.pending || 0} onay bekliyor`);
      if (st.last_error) parts.push('Son hata: ' + st.last_error);
      el.textContent = parts.join('\n');
    }

    function renderVoiceStatus(v) {
      v = v || {};
      const stt = v.stt || {};
      const modelsEl = document.getElementById('tg-voice-models');
      if (modelsEl && stt.models_root) modelsEl.textContent = stt.models_root;
      const el = document.getElementById('tg-voice-status');
      if (!el) return;
      const lines = [];
      lines.push(stt.available
        ? `✅ faster-whisper hazır${stt.version ? ' (v' + stt.version + ')' : ''} · model: ${v.model || 'small'} · dil: ${v.language || 'tr'}`
        : `⚠️ faster-whisper kurulu değil — ${stt.hint || 'python -m pip install faster-whisper'}`);
      lines.push(`Sesli not: ${v.received || 0} alındı · ${v.written || 0} rapora yazıldı · ${v.cancelled || 0} iptal · ${v.pending || 0} onay bekliyor`);
      if (v.notes_dir) lines.push('Klasör: ' + v.notes_dir);
      el.textContent = lines.join('\n');
    }

    async function loadTelegramSettings() {
      const statusEl = document.getElementById('tg-status');
      if (!(window.pywebview && window.pywebview.api && window.pywebview.api.get_telegram_config)) {
        if (statusEl) statusEl.textContent = 'Telegram API yüklenmedi (uygulamayı yeniden başlatın).';
        return;
      }
      try {
        const cfg = await window.pywebview.api.get_telegram_config();
        const enabledEl = document.getElementById('tg-enabled');
        if (enabledEl) enabledEl.checked = !!cfg.enabled;
        const allowedEl = document.getElementById('tg-allowed');
        if (allowedEl) allowedEl.value = (cfg.allowed_chat_ids || []).join(', ');
        const tokenEl = document.getElementById('tg-token');
        if (tokenEl) {
          tokenEl.value = '';
          tokenEl.placeholder = cfg.token_set
            ? `Kayıtlı token: ${cfg.token_hint} — değiştirmek için yenisini yazın`
            : "Bot token — BotFather'dan alınır: 123456789:AA...";
        }
        const sttEl = document.getElementById('tg-stt-enabled');
        if (sttEl) sttEl.checked = cfg.stt_enabled !== false;
        const modelEl = document.getElementById('tg-stt-model');
        if (modelEl && cfg.stt_model) {
          modelEl.value = cfg.stt_model;
          if (modelEl.value !== cfg.stt_model) modelEl.value = 'small';
        }
        const langEl = document.getElementById('tg-stt-language');
        if (langEl) langEl.value = cfg.stt_language || 'tr';
        const dirEl = document.getElementById('tg-voice-dir');
        if (dirEl) dirEl.value = cfg.voice_notes_dir || '';
        const confEl = document.getElementById('tg-voice-confirm');
        if (confEl) confEl.checked = cfg.voice_confirm !== false;
        renderTelegramStatus(cfg.status || {});
        renderVoiceStatus(cfg.voice || (cfg.status && cfg.status.voice) || {});
      } catch (e) {
        if (statusEl) statusEl.textContent = 'Durum alınamadı: ' + e.message;
      }
    }

    async function saveTelegramSettings() {
      const btn = document.getElementById('tg-save-btn');
      const enabledEl = document.getElementById('tg-enabled');
      const tokenEl = document.getElementById('tg-token');
      const allowedEl = document.getElementById('tg-allowed');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Kaydediliyor...'; }
      try {
        const sttEl = document.getElementById('tg-stt-enabled');
        const modelEl = document.getElementById('tg-stt-model');
        const langEl = document.getElementById('tg-stt-language');
        const dirEl = document.getElementById('tg-voice-dir');
        const confEl = document.getElementById('tg-voice-confirm');
        const res = await window.pywebview.api.save_telegram_config({
          enabled: !!(enabledEl && enabledEl.checked),
          bot_token: tokenEl ? tokenEl.value.trim() : '',
          allowed_chat_ids: allowedEl ? allowedEl.value : '',
          stt_enabled: !!(sttEl && sttEl.checked),
          stt_model: (modelEl && modelEl.value) || 'small',
          stt_language: (langEl && langEl.value.trim()) || 'tr',
          voice_confirm: !!(confEl && confEl.checked),
          voice_notes_dir: dirEl ? dirEl.value.trim() : ''
        });
        if (tokenEl) tokenEl.value = '';
        renderTelegramStatus((res && res.status) || {});
        renderVoiceStatus((res && res.voice) || ((res && res.status && res.status.voice) || {}));
        showToast((res && res.status && res.status.running) ? '✅ Telegram botu çalışıyor!' : '💾 Telegram ayarları kaydedildi.', 'success', 3000);
        await loadTelegramSettings();
      } catch (e) {
        showToast('Telegram ayarı kaydedilemedi: ' + e.message, 'error', 4000);
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = '💾 Kaydet & Başlat'; }
      }
    }

    async function testTelegramMessage() {
      try {
        const res = await window.pywebview.api.send_telegram_test_message();
        if (res && res.success) {
          showToast('📤 Test mesajı gönderildi: ' + (res.message || ''), 'success', 3500);
        } else {
          showToast('⚠️ ' + ((res && res.error) || 'Test mesajı gönderilemedi'), 'error', 5000);
        }
        await loadTelegramSettings();
      } catch (e) {
        showToast('Test mesajı hatası: ' + e.message, 'error', 4000);
      }
    }

    async function refreshTelegramStatus() {
      await loadTelegramSettings();
      showToast('🔄 Telegram durumu güncellendi.', 'info', 1500);
    }

    function closeSettingsModal() {
      const modal = document.getElementById('settings-modal');
      if (modal) modal.style.display = 'none';
    }

    // ===== FONT SIZE ADJUSTER FUNCTIONS =====

    let _currentFontScale = parseFloat(localStorage.getItem('userTableFontScale')) || 1.0;

    function applyTableFontScale() {
      const baseRem = 0.78;
      const newSize = (baseRem * _currentFontScale).toFixed(3) + 'rem';
      document.documentElement.style.setProperty('--table-font-size', newSize);
      const displayEl = document.getElementById('font-size-display');
      if (displayEl) {
        displayEl.textContent = Math.round(_currentFontScale * 100) + '%';
      }
      localStorage.setItem('userTableFontScale', _currentFontScale);
    }

    function adjustTableFontSize(delta) {
      _currentFontScale = Math.max(0.65, Math.min(1.40, _currentFontScale + delta));
      applyTableFontScale();
    }

    function resetTableFontSize() {
      _currentFontScale = 1.0;
      applyTableFontScale();
    }

    // Initialize font scale on startup & sync OMC inputs
    // ===== AYARLARIN KALICI SAKLANMASI (localStorage + disk yedeği) =====
    // localStorage tek başına yeterli değildir: WebView önbelleği temizlenirse veya
    // uygulama başka bir klasörden çalıştırılırsa tüm tercihler kaybolur. Bu yüzden
    // "user*" / "omc_*" anahtarları sessizce diske de yazılır ve açılışta geri yüklenir.
    const USER_SETTINGS_KEY_RE = /^(user|omc_)/;
    const _lsSetItem = localStorage.setItem.bind(localStorage);
    const _lsRemoveItem = localStorage.removeItem.bind(localStorage);
    let _settingsPushTimer = null;

    function collectUserSettings() {
      const out = {};
      try {
        for (let i = 0; i < localStorage.length; i++) {
          const k = localStorage.key(i);
          if (k && USER_SETTINGS_KEY_RE.test(k)) out[k] = localStorage.getItem(k);
        }
      } catch (e) {}
      return out;
    }

    function scheduleUserSettingsPersist() {
      clearTimeout(_settingsPushTimer);
      _settingsPushTimer = setTimeout(pushUserSettingsToDisk, 500);
    }

    async function pushUserSettingsToDisk() {
      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.set_user_settings) return;
        await window.pywebview.api.set_user_settings(JSON.stringify(collectUserSettings()));
      } catch (e) {}
    }

    // localStorage'ı sarmala: kaydedilen/silinen her ayar diske de yansısın.
    // (saveX() fonksiyonlarının hiçbirini değiştirmeye gerek kalmaz.)
    try {
      localStorage.setItem = function(k, v) {
        _lsSetItem(k, v);
        if (USER_SETTINGS_KEY_RE.test(String(k))) scheduleUserSettingsPersist();
      };
      localStorage.removeItem = function(k) {
        _lsRemoveItem(k);
        if (USER_SETTINGS_KEY_RE.test(String(k))) scheduleUserSettingsPersist();
      };
    } catch (e) {}

    // Açılışta diskteki ayarları geri yükle. Yalnızca localStorage'da KARŞILIĞI OLMAYAN
    // anahtarlar yazılır; böylece daha yeni bir yerel değer ezilmez.
    async function restoreUserSettingsFromDisk() {
      try {
        if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_user_settings) return false;
        const raw = await window.pywebview.api.get_user_settings();
        if (!raw || raw === '{}') return false;
        const obj = typeof raw === 'string' ? JSON.parse(raw) : raw;
        if (!obj || typeof obj !== 'object') return false;
        let restored = 0;
        Object.keys(obj).forEach(k => {
          if (USER_SETTINGS_KEY_RE.test(k) && typeof obj[k] === 'string' && localStorage.getItem(k) === null) {
            _lsSetItem(k, obj[k]);
            restored++;
          }
        });
        return restored > 0;
      } catch (e) { return false; }
    }

    // Geri yüklemeden sonra tüm tercihleri yeniden uygula (load* fonksiyonları idempotent).
    function reapplyUserSettings() {
      loadExtraColSettings();
      initColumnSettings();
      loadColumnOrder();
      loadTabSettings();
      _currentFontScale = parseFloat(localStorage.getItem('userTableFontScale')) || 1.0;
      applyTableFontScale();
      applyLiveRefreshSec();
      loadKilitli();          // 🔒 Kilitli Sahalar kaydı (disk yedeğinden gelmiş olabilir)
      sahaCellLoadLayout();   // 📶 hücre tablosu sütun genişliği / satır yüksekliği
      applySahaRefreshSec();
      applyKapiGraceSec();    // 🟢 Kapı: temizlenenleri listede tutma süresi
      renderKilitli();
      if (typeof themeApplyFromStorage === 'function') themeApplyFromStorage();   // 🎨 diskten gelen görünüm
    }

    document.addEventListener('DOMContentLoaded', async () => {
      await restoreUserSettingsFromDisk();   // varsa disk yedeği, yerel ayarlardan ÖNCE
      loadExtraColSettings();   // sütun gizleme kararları okunmadan applyColumnSettings çalışmasın
      initColumnSettings();
      loadColumnOrder();
      loadTabSettings();
      applyTableFontScale();
      applyLiveRefreshSec();   // canlı yenileme aralığını seçim kutularına yansıt
      loadKilitli();           // 🔒 Kilitli Sahalar kaydı
      sahaCellLoadLayout();    // 📶 hücre tablosu sütun genişliği / satır yüksekliği
      applySahaRefreshSec();   // saha alarm oto-yenileme aralığını seçim kutusuna yansıt
      applyKapiGraceSec();     // 🟢 Kapı: temizlenenleri listede tutma süresi
      renderKilitli();

      // Köprü (pywebview) henüz gelmemiş olsa BİLE bilgi ver: dosya alanı sonsuza kadar
      // "Dosyalar taranıyor..." yazısında kalmasın. loadExcelList köprüyü bekler ve
      // yöntem gelince listeyi kendiliğinden yükler (kullanıcı pencereyi kapatıp açmaz).
      setStatus('📁 Başlamak için bir saha listesi seçin (Excel .xlsx/.xls veya Google Earth .kmz) — 📂 Dosya Seç ya da sürükle-bırak.', '');
      setTimeout(potentialStartMonitor, 12000);
      loadExcelList();

      // Ensure E=G and F=H: When Alarm date/time changes, auto-sync Bildirim date/time
      const aTar = document.getElementById('omc-form-alarm-tar');
      const bTar = document.getElementById('omc-form-bildirim-tar');
      const aSaat = document.getElementById('omc-form-alarm-saat');
      const bSaat = document.getElementById('omc-form-bildirim-saat');

      if (aTar && bTar) {
        aTar.addEventListener('input', () => { bTar.value = aTar.value; });
      }
      if (aSaat && bSaat) {
        aSaat.addEventListener('input', () => { bSaat.value = aSaat.value; });
      }

      // Tab key autocomplete for OMC form inputs
      function setupOmcTabCompletion(inputId, datalistId, getListFn, onSelect) {
        const input = document.getElementById(inputId);
        if (!input) return;

        input.addEventListener('keydown', function(e) {
          if (e.key === 'Tab') {
            const val = this.value.trim();
            if (!val) return;

            let list = getListFn ? getListFn() : null;
            if (!list || !list.length) {
              const dl = document.getElementById(datalistId);
              if (dl) {
                list = Array.from(dl.options).map(o => o.value).filter(Boolean);
              }
            }
            if (!list || !list.length) return;

            const q = val.toLocaleLowerCase('tr-TR');
            const qNorm = typeof normalizeTr === 'function' ? normalizeTr(val) : val.toLowerCase();

            let match = list.find(item => item && item.trim().toLocaleLowerCase('tr-TR').startsWith(q));
            if (!match) {
              match = list.find(item => {
                if (!item) return false;
                const iNorm = typeof normalizeTr === 'function' ? normalizeTr(item) : item.toLowerCase();
                return iNorm.startsWith(qNorm);
              });
            }
            if (!match) {
              match = list.find(item => item && item.trim().toLocaleLowerCase('tr-TR').includes(q));
            }

            if (match) {
              this.value = match;
              if (typeof onSelect === 'function') {
                onSelect(match);
              }
            }
          }
        });
      }

      setupOmcTabCompletion('omc-form-personel', 'omc-personnel-datalist', () => _omcReportInfo?.personnel_list);
      setupOmcTabCompletion('omc-form-nobetci', 'omc-guard-datalist', () => _omcReportInfo?.guard_list);
      setupOmcTabCompletion('omc-form-aciklama', 'omc-action-datalist', () => _omcReportInfo?.action_list, (selectedVal) => {
        if (typeof onOmcAciklamaChange === 'function') {
          onOmcAciklamaChange(selectedVal);
        }
      });
    });


  // ===================== BOARD & SAHA ENVANTER ANALİZİ =====================
    // Modüler yapı: BoardParser (state) · BBUView · RRUCard · BoardLinks · BoardEnvanterModal

    // Kapsam ('section' = Saha altındaki Board paneli, 'present' = tam ekran sunum) id çözümleyicisi.
    const BoardUi = {
      ids: {
        section: { root: 'board-canvas', chassis: 'bbu-chassis', rru: 'rru-groups', links: 'board-links', showLinks: 'board-show-links', search: 'board-search' },
        present: { root: 'board-pres-body', chassis: 'board-pres-chassis', rru: 'board-pres-rru-groups', links: 'board-pres-links', showLinks: 'board-pres-show-links', search: 'board-pres-search' }
      },
      map(scope) { return this.ids[scope] || this.ids.section; },
      rootId(scope) { return this.map(scope).root; },
      chassisId(scope) { return this.map(scope).chassis; },
      rruId(scope) { return this.map(scope).rru; },
      linksId(scope) { return this.map(scope).links; },
      showLinksId(scope) { return this.map(scope).showLinks; },
      searchId(scope) { return this.map(scope).search; },
      allLinkPaths() { return document.querySelectorAll('.board-links .link-path'); }
    };

    const BoardTypeMeta = {
      UBBP: { cls: 'ubbp', label: 'UBBP', icon: '🧮', color: '#10b981', desc: 'Baseband Kart' },
      WBBP: { cls: 'ubbp', label: 'WBBP', icon: '🧮', color: '#10b981', desc: 'WCDMA Baseband Kart' },
      UMPT: { cls: 'umpt', label: 'UMPT', icon: '🎛️', color: '#3b82f6', desc: 'Ana İşlem & Transmisyon' },
      WMPT: { cls: 'umpt', label: 'WMPT', icon: '🎛️', color: '#3b82f6', desc: 'WCDMA Ana İşlem & Transmisyon' },
      GTMU: { cls: 'umpt', label: 'GTMU', icon: '🎛️', color: '#3b82f6', desc: 'GBTS Ana İşlem & Transmisyon' },
      UPEU: { cls: 'upeu', label: 'UPEU', icon: '⚡', color: '#ef4444', desc: 'Güç & Ortam Ünitesi (-48V)' },
      UEIU: { cls: 'upeu', label: 'UEIU', icon: '⚡', color: '#ef4444', desc: 'Universal Environment Interface' },
      PSU:  { cls: 'upeu', label: 'PSU',  icon: '🔌', color: '#f97316', desc: 'Güç Kaynağı Ünitesi' },
      PMU:  { cls: 'upeu', label: 'PMU',  icon: '🔌', color: '#f97316', desc: 'Power Monitor Unit' },
      PMI:  { cls: 'upeu', label: 'PMI',  icon: '🔌', color: '#f97316', desc: 'Power Monitor Interface' },
      FAN:  { cls: 'fan',  label: 'FAN',  icon: '🌀', color: '#94a3b8', desc: 'Fan Ünitesi' },
      TCU:  { cls: 'fan',  label: 'TCU',  icon: '🌡️', color: '#94a3b8', desc: 'Sıcaklık Kontrol Ünitesi' },
      FMU:  { cls: 'fan',  label: 'FMU',  icon: '🌀', color: '#94a3b8', desc: 'Fan Modül Ünitesi' },
      PFCU: { cls: 'fan',  label: 'PFCU', icon: '🌀', color: '#94a3b8', desc: 'Fan Box Kontrol Ünitesi' }
    };

    const BoardParser = {
      model: null,          // aktif saha icin build_board_model ciktisi
      site: '',
      sites: [],
      filename: '',
      search: '',
      ready: false,

      setModel(model, site, filename) {
        this.model = model || null;
        this.site = site || (model ? model.site : '');
        this.sites = model ? (model.sites || []) : [];
        if (filename !== undefined) this.filename = filename;
        this.ready = !!(this.model && this.model.bbu_slots);
      },
      clear() { this.model = null; this.site = ''; this.sites = []; this.filename = ''; this.ready = false; },

      // Arama filtresi: seri no / slot / frame / model / tip
      matchSlot(entry) {
        const q = this.search.trim().toLowerCase();
        if (!q) return true;
        const card = entry.card || {};
        const hay = [
          'slot' + entry.slot, 'slot ' + entry.slot,
          card.model, card.type, card.serial, card.l2_serial, card.software, card.description,
          entry.sfps.map(s => (s.speed_class || '') + ' ' + (s.serial || '')).join(' ')
        ].join(' ').toLowerCase();
        return q.split(/\s+/).every(t => hay.indexOf(t) !== -1);
      },
      matchRru(r) {
        const q = this.search.trim().toLowerCase();
        if (!q) return true;
        const hay = [
          'frame' + r.frame, 'frame ' + r.frame,
          r.rru_name, r.model, r.serial, r.l2_serial, r.type,
          r.band_label, r.power, r.antenna, r.bandwidth,
          r.freq_labels ? r.freq_labels.join(' ') : ''
        ].join(' ').toLowerCase();
        return q.split(/\s+/).every(t => hay.indexOf(t) !== -1);
      }
    };

    // ---------- BBU KASASI (Slot 0..19) ----------
    const BBUView = {
      render(scope) {
        const host = document.getElementById(BoardUi.chassisId(scope));
        if (!host) return;
        const model = BoardParser.model;
        if (!model) { host.innerHTML = ''; return; }

        const cells = model.bbu_slots.map(entry => {
          const q = BoardParser.search.trim().toLowerCase();
          const visible = !q || BoardParser.matchSlot(entry) ||
            (entry.links || []).some(l => {
              const r = (model.rrus || []).find(x => x.frame === l.frame);
              return r && BoardParser.matchRru(r);
            });
          const dim = q && !visible ? ' dimmed' : '';
          if (!entry.occupied) {
            const sfpCount = (entry.sfps || []).length;
            return `<div class="bbu-slot empty${dim}${sfpCount ? ' has-sfp' : ''}"
                         data-slot="${entry.slot}"
                         title="Slot ${entry.slot} boş${sfpCount ? ' — ' + sfpCount + ' optik modül takılı' : ''}">
                      <span class="slot-no">${entry.slot}</span>
                      <span class="slot-tag">BOŞ</span>
                      ${sfpCount ? `<span class="slot-sfp-dot" title="Optik modül">${sfpCount}</span>` : ''}
                    </div>`;
          }
          const card = entry.card;
          const meta = BoardTypeMeta[card.type] || { cls: 'other', label: card.type || 'CARD', icon: '🔧', color: '#a78bfa', desc: '' };
          const sfps = (entry.sfps || []).length;
          const links = (entry.links || []).length;
          return `<div class="bbu-slot ${meta.cls}${dim}" data-slot="${entry.slot}"
                       onmouseenter="BoardLinks.highlightSlot(${entry.slot})"
                       onmouseleave="BoardLinks.clearHighlight()"
                       onclick="BoardEnvanterModal.openSlot(${entry.slot})"
                       title="Slot ${entry.slot} · ${meta.desc}">
                    <span class="slot-no">${entry.slot}</span>
                    <span class="slot-badge" style="--badge:${meta.color}">${meta.icon} ${meta.label}</span>
                    <span class="slot-model">${card.model || '-'}</span>
                    <span class="slot-meta">
                      ${sfps ? `<span class="slot-sfp-dot" title="${sfps} SFP">🔌 ${sfps}</span>` : ''}
                      ${links ? `<span class="slot-link-dot" title="${links} fiber">🔗 ${links}</span>` : ''}
                    </span>
                  </div>`;
        }).join('');

        host.innerHTML = cells;
        BoardLinks.render(scope);
      },

      slotRect(slot, scope) {
        const root = document.getElementById(BoardUi.rootId(scope)) || document;
        const el = root.querySelector(`.bbu-slot[data-slot="${slot}"]`);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        const p = document.getElementById(BoardUi.linksId(scope));
        if (!p) return null;
        const b = p.getBoundingClientRect();
        return { x: r.left - b.left + r.width / 2, y: r.top - b.top + r.height };
      }
    };

    // ---------- RRU KARTLARI ----------
    const RRUCard = {
      render(scope) {
        const host = document.getElementById(BoardUi.rruId(scope));
        if (!host) return;
        const model = BoardParser.model;
        if (!model) { host.innerHTML = ''; return; }

        const groups = model.rru_groups || [];
        const q = BoardParser.search.trim().toLowerCase();
        let html = '';
        let shown = 0;

        groups.forEach(g => {
          const cards = g.rrus;
          // Arama varken grup bosalmiyorsa tum kartlari goster, eslesmeyenler soluklasir
          const matches = cards.filter(r => BoardParser.matchRru(r));
          shown += matches.length;
          html += `<div class="rru-group group-${g.key}">
                    <div class="rru-group-head">
                      <span class="rru-group-title">${g.title}</span>
                      <span class="rru-group-badge">${g.badge || ''}</span>
                      <span class="rru-group-count">${q ? matches.length + '/' + cards.length + ' eşleşme' : cards.length + ' adet'}</span>
                    </div>
                    <div class="rru-group-cards">` + cards.map(r => this.cardHtml(r)).join('') + `</div>
                  </div>`;
        });

        if (!shown) {
          html = `<div class="board-empty" style="padding:1.5rem;">
                    <p><strong>Aramanla eşleşen RRU yok.</strong></p>
                    <p class="board-empty-hint">Filtre metnini değiştirmeyi deneyin.</p>
                  </div>`;
        }
        host.innerHTML = html;
      },

      cardHtml(r) {
        const sfp = (r.sfps || [])[0] || {};
        const speedClass = sfp.speed_class || '—';
        const links = r.links || [];
        const dim = BoardParser.search.trim() && !BoardParser.matchRru(r) ? ' dimmed' : '';
        return `<div class="rru-card group-${r.band_key}${dim}"
                     data-frame="${r.frame}"
                     onmouseenter="BoardLinks.highlightFrame(${r.frame})"
                     onmouseleave="BoardLinks.clearHighlight()"
                     onclick="BoardEnvanterModal.openFrame(${r.frame})">
                  <div class="rru-card-top">
                    <span class="rru-frame">FRAME ${r.frame}</span>
                    <span class="rru-sfp-chip">${speedClass} SFP</span>
                  </div>
                  <div class="rru-model">${r.rru_name || r.model || '-'}</div>
                  <div class="rru-specs">
                    <span title="Frekans">📶 ${(r.freq_labels || []).join(', ') || '-'}</span>
                    <span title="Güç">🔌 ${r.power || '-'}</span>
                    <span title="Anten">📡 ${r.antenna || '-'}</span>
                    <span title="Bant genişliği">⚡ ${r.bandwidth || '-'}</span>
                  </div>
                  <div class="rru-serial">SN: ${r.serial || r.l2_serial || '-'}</div>
                  <div class="rru-sync">🕒 ${BoardParser.fmtSync(r.sync_time)}</div>
                  <div class="rru-links">${links.length
                    ? links.map(l => `<span class="rru-link-tag" title="Slot ${l.slot} port ${l.port} → Frame ${l.frame}">🔗 Slot ${l.slot}.${l.port}</span>`).join('')
                    : '<span class="rru-link-tag none">link yok</span>'}</div>
                </div>`;
      }
    };

    BoardParser.fmtSync = function (iso) {
      if (!iso) return '-';
      const m = String(iso).match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
      return m ? m[1] + ' ' + m[2] : String(iso).slice(0, 16);
    };

    // ---------- CPRI / FIBER HATLARI ----------
    const BoardLinks = {
      render(scope) {
        const host = document.getElementById(BoardUi.linksId(scope));
        if (!host) return;
        const model = BoardParser.model;
        const show = document.getElementById(BoardUi.showLinksId(scope));
        if (!model || (show && !show.checked)) { host.innerHTML = ''; host.classList.add('off'); return; }
        host.classList.remove('off');

        requestAnimationFrame(() => {
          const wrap = document.getElementById(BoardUi.rruId(scope));
          const layer = host;                       // slotRect ile ayni referans: board-links
          if (!wrap || !BoardParser.model || !layer) return;
          const lb = layer.getBoundingClientRect();
          const base = wrap.getBoundingClientRect();
          const w = Math.max(lb.width, base.right - lb.left, 320);
          const h = Math.max(lb.height, base.bottom - lb.top, 160);
          const parts = [];

          (BoardParser.model.links || []).forEach(l => {
            if (!l.matched || l.frame == null) return;
            const sr = BBUView.slotRect(l.slot, scope);
            if (!sr) return;
            const card = wrap.querySelector(`.rru-card[data-frame="${l.frame}"]`);
            if (!card) return;
            const cr = card.getBoundingClientRect();
            const tx = cr.left - lb.left + 8;
            const ty = cr.top - lb.top + cr.height / 2;
            const mx = (sr.x + tx) / 2;
            parts.push(`<path class="link-path speed-${l.speed_class}"
                        d="M ${sr.x} ${sr.y} C ${mx} ${sr.y}, ${mx} ${ty}, ${tx} ${ty}"
                        data-slot="${l.slot}" data-frame="${l.frame}"
                        marker-end="url(#board-arrow)">
                        <title>Slot ${l.slot} port ${l.port} → Frame ${l.frame} (${l.speed_class} optik link)</title>
                      </path>`);
          });
          host.innerHTML = parts.length
            ? `<svg class="link-svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">
                 <defs>
                   <marker id="board-arrow" viewBox="0 0 10 10" refX="9" refY="5"
                           markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                     <path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor" />
                   </marker>
                 </defs>
                 ${parts.join('')}
               </svg>`
            : '';
        });
      },

      highlightFrame(frame) {
        BoardUi.allLinkPaths().forEach(p => {
          p.classList.toggle('link-active', String(p.dataset.frame) === String(frame));
        });
      },
      highlightSlot(slot) {
        BoardUi.allLinkPaths().forEach(p => {
          p.classList.toggle('link-active', String(p.dataset.slot) === String(slot));
        });
      },
      clearHighlight() {
        BoardUi.allLinkPaths().forEach(p => p.classList.remove('link-active'));
      }
    };

    // ---------- ENVANTER MODALI (slot / frame detay) ----------
    const BoardEnvanterModal = {
      openSlot(slot) {
        const entry = (BoardParser.model.bbu_slots || []).find(s => s.slot === slot);
        if (!entry) return;
        const card = entry.card;
        const meta = card ? (BoardTypeMeta[card.type] || { icon: '🔧', label: card.type, desc: '', color: '#a78bfa' }) : null;
        const links = entry.links || [];
        document.getElementById('board-inv-title').innerHTML =
          card
            ? `${meta.icon} Slot ${entry.slot} — ${meta.label} · ${card.model || ''}`
            : `Slot ${entry.slot} — Boş Slot`;

        const rows = [];
        if (card) {
          rows.push(['Kart Tipi', meta.label + ' · ' + meta.desc]);
          rows.push(['Model', card.model || '-']);
          rows.push(['Vendor', card.vendor || '-']);
          rows.push(['Seri No', card.serial || '-']);
          rows.push(['L2 Seri No', card.l2_serial || '-']);
          rows.push(['Yazılım / Sürüm', card.software || '-']);
          rows.push(['Kurulum', card.install_date || '-']);
          rows.push(['Son Senkronizasyon', BoardParser.fmtSync(card.sync_time)]);
          rows.push(['Donanım Açıklaması', card.description || '-']);
        } else {
          rows.push(['Durum', 'Bu slotta kart bulunmuyor']);
        }

        let body = `<table class="inv-table"><tbody>` +
          rows.map(r => `<tr><th>${r[0]}</th><td>${BoardEnvanterModal.esc(r[1])}</td></tr>`).join('') +
          `</tbody></table>`;

        body += `<h4 class="inv-sub">🔌 Bu Slota Bağlı Optik Modüller (SFP)</h4>`;
        const sfps = entry.sfps || [];
        body += sfps.length
          ? `<div class="sfp-list">` + sfps.map(s => `
                <div class="sfp-item">
                  <span class="sfp-chip">${s.speed_class}</span>
                  <div class="sfp-info">
                    <div>Port ${s.port} · ${s.wavelength || '-'}</div>
                    <div class="sfp-sn">SN: ${s.serial || '-'}</div>
                    <div class="sfp-spec">${BoardEnvanterModal.esc(s.spec || '')}</div>
                  </div>
                  ${s.speed_class ? `<span class="sfp-class">${s.speed_class} optik link</span>` : ''}
                </div>`).join('') + `</div>`
          : `<p class="inv-empty">Bu slotta SFP modülü yok.</p>`;

        body += `<h4 class="inv-sub">🔗 CPRI / Fiber Bağlantıları</h4>`;
        body += links.length
          ? `<div class="inv-links">` + links.map(l =>
              `<span class="inv-link-pill${l.matched ? ' ok' : ''}"
                     onmouseenter="BoardLinks.highlightFrame(${l.frame})" onmouseleave="BoardLinks.clearHighlight()">
                 Slot ${l.slot}.${l.port} → Frame ${l.frame == null ? '?' : l.frame} · ${l.speed_class}
               </span>`).join('') + `</div>`
          : `<p class="inv-empty">Bu slottan CPRI çıkışı bulunmuyor (uplink / boş port olabilir).</p>`;

        document.getElementById('board-inv-body').innerHTML = body;
        document.getElementById('board-inv-modal').style.display = '';
      },

      openFrame(frame) {
        const r = (BoardParser.model.rrus || []).find(x => x.frame === frame);
        if (!r) return;
        document.getElementById('board-inv-title').innerHTML =
          `📡 Frame ${frame} — ${r.rru_name || r.model || 'RRU'}`;

        const rows = [
          ['Çerçeve (Frame)', r.frame],
          ['Model Adı', r.rru_name || '-'],
          ['Donanım Modeli', r.model || '-'],
          ['Seri No', r.serial || '-'],
          ['L2 Seri No', r.l2_serial || '-'],
          ['Yazılım / Sürüm', r.software || '-'],
          ['Kurulum', r.install_date || '-'],
          ['Son Senkronizasyon', BoardParser.fmtSync(r.sync_time)],
          ['Bant', r.band_label || '-'],
          ['Anten Düzeni', r.antenna || '-'],
          ['Güç', r.power || '-'],
          ['Bant Genişliği', r.bandwidth || '-'],
          ['Donanım Açıklaması', r.description || '-']
        ];

        let body = `<table class="inv-table"><tbody>` +
          rows.map(x => `<tr><th>${x[0]}</th><td>${BoardEnvanterModal.esc(x[1] == null ? '-' : x[1])}</td></tr>`).join('') +
          `</tbody></table>`;

        const sfps = r.sfps || [];
        body += `<h4 class="inv-sub">🔌 Frame ${frame} Optik Modülleri</h4>`;
        body += sfps.length
          ? `<div class="sfp-list">` + sfps.map(s => `
                <div class="sfp-item">
                  <span class="sfp-chip">${s.speed_class}</span>
                  <div class="sfp-info">
                    <div>${s.wavelength || '-'}</div>
                    <div class="sfp-sn">SN: ${s.serial || '-'}</div>
                    <div class="sfp-spec">${BoardEnvanterModal.esc(s.spec || '')}</div>
                  </div>
                </div>`).join('') + `</div>`
          : `<p class="inv-empty">Bu frame üzerinde SFP kaydı yok.</p>`;

        const links = r.links || [];
        body += `<h4 class="inv-sub">🔗 Hangi BBU Slotundan Geliyor?</h4>`;
        body += links.length
          ? `<div class="inv-links">` + links.map(l =>
              `<span class="inv-link-pill ok" onmouseenter="BoardLinks.highlightSlot(${l.slot})" onmouseleave="BoardLinks.clearHighlight()">
                 Slot ${l.slot}.${l.port} · ${l.speed_class}
               </span>`).join('') + `</div>`
          : `<p class="inv-empty">Eşleşen bir BBU slotu bulunamadı.</p>`;

        document.getElementById('board-inv-body').innerHTML = body;
        document.getElementById('board-inv-modal').style.display = '';
      },

      esc(s) {
        return String(s == null ? '' : s)
          .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;');
      },

      close() { document.getElementById('board-inv-modal').style.display = 'none'; }
    };

    // ---------- TAM EKRAN SUNUM MODALI ----------
    const BoardPresentation = {
      isOpen() {
        const el = document.getElementById('board-presentation');
        return !!el && getComputedStyle(el).display !== 'none';
      },
      open(siteName) {
        const el = document.getElementById('board-presentation');
        if (!el || !BoardParser.model) return;
        const m = BoardParser.model;
        document.getElementById('board-pres-site').textContent = m.site || siteName || '-';
        const ne = String(m.ne || '').replace(/^NE\s*=\s*/i, '').trim();
        document.getElementById('board-pres-ne').textContent = ne ? ('NE: ' + ne) : '';
        const st = m.stats || {};
        const set = (id, v) => { const n = document.getElementById(id); if (n) n.textContent = v; };
        set('board-pres-rru', st.rru_total || 0);
        set('board-pres-bbu', st.bbu_cards || 0);
        set('board-pres-sfp', st.sfp_total || 0);
        set('board-pres-link-count', st.matched_links || 0);
        const search = document.getElementById('board-pres-search');
        if (search) { search.value = BoardParser.search || ''; }
        el.style.display = '';
        document.body.style.overflow = 'hidden';
        this.render();
      },
      render() {
        if (!this.isOpen()) return;
        BBUView.render('present');
        RRUCard.render('present');
        BoardLinks.render('present');
      },
      close() {
        const el = document.getElementById('board-presentation');
        if (el) el.style.display = 'none';
        document.body.style.overflow = '';
        BoardLinks.clearHighlight();
      }
    };
    window.BoardPresentation = BoardPresentation;

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && BoardPresentation.isOpen()) BoardPresentation.close();
    });

    // ===================== BOARD UI AKIŞI =====================
    function boardApiReady() {
      return !!(window.pywebview && window.pywebview.api && window.pywebview.api.load_board_report);
    }

    function boardSetStatus(text, isError) {
      const el = document.getElementById('board-status');
      if (!el) return;
      el.textContent = text || '';
      el.style.color = isError ? '#f87171' : 'var(--text-secondary)';
    }

    function boardSetFileLabel(name) {
      const el = document.getElementById('board-file-name');
      if (el) el.textContent = name ? ('📄 ' + name) : 'Rapor yüklenmedi';
    }

    const BoardSites = {
      all: [], active: '', shown: 200, timer: null,
      byNorm: {}, byLoose: {}, ips: {}, ipTried: {}
    };

    const _BOARD_IP_STORE = 'boardSiteIps';

    function _boardNormKey(s) {
      return normalizeTr(s).replace(/[^A-Z0-9]/g, '');
    }

    function _boardLoadIps() {
      try {
        const obj = JSON.parse(localStorage.getItem(_BOARD_IP_STORE) || '{}');
        if (obj && typeof obj === 'object') BoardSites.ips = obj;
      } catch (e) {}
    }

    function _boardSaveIps() {
      try {
        const keys = Object.keys(BoardSites.ips);
        if (keys.length > 1000) {
          const keep = {};
          keys.slice(-1000).forEach(k => { keep[k] = BoardSites.ips[k]; });
          BoardSites.ips = keep;
        }
        localStorage.setItem(_BOARD_IP_STORE, JSON.stringify(BoardSites.ips));
      } catch (e) {}
    }

    // Board raporunda IP sütunu yok: Excel saha listesindeki IP sütunu (varsa) kullanılır.
    function _boardStationIp(name) {
      const st = (typeof stationBySaha !== 'undefined' && stationBySaha && stationBySaha[name])
        || (typeof stationBySahaNorm !== 'undefined' && stationBySahaNorm && stationBySahaNorm[normalizeTr(name)]);
      const extra = (st && st.extra) || {};
      for (const k of Object.keys(extra)) {
        if (/(^|[^A-Z])IP([^A-Z]|$)|IPADDR|IPADRES|IPADDRESS/.test(normalizeTr(k))) {
          const v = String(extra[k] || '').trim();
          if (v) return v;
        }
      }
      return '';
    }

    // Saha sekmesinde yapılan aramada NE için IP geldiyse Board'da da göster.
    function _boardSahaResultIp(name) {
      const n = normalizeTr(name);
      const r = (_sahaResults || []).find(x => _sahaIsNe(x.name) && normalizeTr(x.name) === n);
      return (r && String(r.ipAddr || '').trim()) || '';
    }

    function boardIpFor(name) {
      if (!name) return '';
      const key = _boardNormKey(name);
      return BoardSites.ips[key] || _boardStationIp(name) || _boardSahaResultIp(name) || '';
    }

    function _boardMatchTopoName(name) {
      const direct = BoardSites.byNorm[normalizeTr(name)] || BoardSites.byLoose[_boardNormKey(name)];
      if (direct) return direct;
      const keys = siteIdKeys(name);
      if (!keys.size) return '';
      const hits = BoardSites.all.filter(s => {
        const sk = siteIdKeys(s);
        for (const k of keys) if (sk.has(k)) return true;
        return false;
      });
      return hits.length === 1 ? hits[0] : '';
    }

    // Main Topology arama sonuçlarındaki NE IP'lerini Board sahalarına bağlar.
    function _boardMergeTopoResults(results) {
      let added = 0;
      (results || []).forEach(r => {
        const ip = String(r.ipAddr || '').trim();
        if (!ip || !_sahaIsNe(r.name)) return;
        const site = _boardMatchTopoName(r.name);
        if (!site) return;
        const key = _boardNormKey(site);
        if (BoardSites.ips[key] !== ip) { BoardSites.ips[key] = ip; added++; }
      });
      if (added) _boardSaveIps();
      return added;
    }

    async function _boardLookupTopo(term) {
      const api = _sahaApi();
      if (!api || !api.topo_search || !term) return 0;
      try {
        const res = await api.topo_search(term);
        if (!res || !res.success) return 0;
        return _boardMergeTopoResults(res.results || []);
      } catch (e) { return 0; }
    }

    // Saha kodunu (ör. M6331) tam ada tercih et: Topology araması daha isabetli olur.
    // N0796 gibi önekleri değil, addaki son güçlü kodu (M6331) kullan.
    function _boardTopoTerm(name) {
      const keys = Array.from(siteIdKeys(name));
      const alpha = keys.filter(k => /^[A-Z]\d{3,5}$/.test(k)
        && !/^(?:EN|B|GL|SR|TN)\d{2}$/.test(k));
      const nonN = alpha.filter(k => !/^N\d{3,5}$/.test(k));
      if (nonN.length) return nonN[nonN.length - 1];
      const nums = keys.filter(k => /^\d{5}$/.test(k));
      if (nums.length) return nums[nums.length - 1];
      return alpha.length ? alpha[alpha.length - 1] : name;
    }

    function _boardIpCandidate(list) {
      return (list || []).find(s => boardIpFor(s)) || '';
    }

    async function _boardEnsureIp(site) {
      if (!site || boardIpFor(site)) { if (site) boardSetActiveSite(site); return; }
      const key = _boardNormKey(site);
      // Aynı saha için 1 dk içinde tekrar tekrar Topology'yi yorma; süre dolunca yeniden dene.
      if (Date.now() - (BoardSites.ipTried[key] || 0) < 60000) return;
      BoardSites.ipTried[key] = Date.now();
      const added = await _boardLookupTopo(_boardTopoTerm(site));
      if (!added || !BoardSites.active) return;
      boardSetActiveSite(BoardSites.active);
      const list = document.getElementById('board-site-list');
      if (list && !list.hidden) {
        const box = document.getElementById('board-site-search');
        boardFilterSites(box ? box.value : '');
      }
    }

    function boardApplyResult(res, filename) {
      if (!res || !res.success) {
        boardSetStatus((res && res.error) || 'Board raporu okunamadı.', true);
        return false;
      }
      boardFillSites(res.sites || [], res.active_site || '');
      if (filename) boardSetFileLabel(filename);
      const total = (res.sites || []).length;
      if (res.active_site) return boardLoadSite(res.active_site);
      // Rapor yüklendi ama saha seçilmedi: ilk saha (SUSESIINDOOR) kendiliğinden açılmaz.
      BoardParser.clear();
      boardRender();
      boardSetStatus(total + ' saha okundu. Aramadan bir saha seçin.');
      return true;
    }

    // Board raporunda hangi sahanın açık olduğunu net göster (başlıktaki 📍 etiketi + arama kutusu).
    function boardSetActiveSite(site) {
      const el = document.getElementById('board-active-site');
      const ip = site ? boardIpFor(site) : '';
      if (el) el.textContent = site
        ? ('📍 ' + site + (ip ? ' · 🌐 ' + ip : ' · 🌐 IP —'))
        : '📍 Saha seçilmedi';
      const search = document.getElementById('board-site-search');
      if (search) search.value = site || '';
    }

    // Binlerce saha icin <select> yerine aramalı liste kullanilir.
    function boardFillSites(sites, active) {
      BoardSites.all = sites || [];
      BoardSites.active = active || '';
      BoardSites.byNorm = {};
      BoardSites.byLoose = {};
      BoardSites.ipTried = {};
      _boardLoadIps();
      BoardSites.all.forEach(s => {
        const nk = normalizeTr(s);
        const lk = _boardNormKey(s);
        if (!(nk in BoardSites.byNorm)) BoardSites.byNorm[nk] = s;
        if (!(lk in BoardSites.byLoose)) BoardSites.byLoose[lk] = s;
      });
      // Yalnız bu rapordaki sahaların IP önbelleği kalsın.
      const valid = {};
      BoardSites.all.forEach(s => {
        const k = _boardNormKey(s);
        if (BoardSites.ips[k]) valid[k] = BoardSites.ips[k];
      });
      BoardSites.ips = valid;
      boardSetActiveSite(BoardSites.active);
      const hidden = document.getElementById('board-site-select');
      const search = document.getElementById('board-site-search');
      const count = document.getElementById('board-site-count');
      if (hidden) hidden.value = BoardSites.active;
      if (count) count.textContent = BoardSites.all.length ? '(' + BoardSites.all.length + ')' : '';
      if (!search) return;
      search.disabled = !BoardSites.all.length;
      search.placeholder = BoardSites.all.length
        ? '🔎 ' + BoardSites.all.length + ' saha içinde ara...'
        : '— rapor yok —';
      boardFilterSites(BoardSites.active || '');
      // Dolgu sonrası liste kapalı kalsın; kullanıcı kutuya odaklanınca açılır.
      const list = document.getElementById('board-site-list');
      if (list) list.hidden = true;
    }

    function boardSiteRowHtml(name) {
      if (!name) return '';
      const ip = boardIpFor(name);
      return `<div class="board-site-row${name === BoardSites.active ? ' active' : ''}"
                   data-site="${_esc(name)}"
                   onclick="boardSelectSite(this.dataset.site)">
                <span class="board-site-name">${_esc(name)}</span>
                <span class="board-site-ip${ip ? '' : ' none'}">${ip ? '🌐 ' + _esc(ip) : 'IP —'}</span>
              </div>`;
    }

    function boardFilterSites(q) {
      const list = document.getElementById('board-site-list');
      if (!list) return;
      const raw = (q || '').trim();
      const query = normalizeTr(raw);
      // 1) Anında yerel metin filtresi (Türkçe harf duyarlı)
      const local = (query
        ? BoardSites.all.filter(s => normalizeTr(s).indexOf(query) !== -1)
        : BoardSites.all);
      if (local.length || query.length < 2) { boardRenderSiteHits(local, raw); return; }
      // 2) Yerel bulunamadı → bölge-önek duyarlı (GL07 ↔ B07) API araması
      list.innerHTML = '<div class="board-site-row empty">aranıyor…</div>';
      list.hidden = false;
      clearTimeout(BoardSites.timer);
      BoardSites.timer = setTimeout(async () => {
        try {
          const res = await window.pywebview.api.board_search_sites(raw, 200);
          boardRenderSiteHits((res && res.success && res.sites) ? res.sites : [], raw);
        } catch (e) { boardRenderSiteHits([], raw); }
      }, 180);
    }

    function boardRenderSiteHits(hits, query) {
      const list = document.getElementById('board-site-list');
      if (!list) return;
      BoardSites.shown = Math.min(hits.length, 200);
      if (!hits.length) {
        list.innerHTML = '<div class="board-site-row empty">eşleşen saha yok'
          + (query ? ' — farklı yazım deneyin' : '') + '</div>';
        list.hidden = false;
        return;
      }
      list.innerHTML = hits.slice(0, BoardSites.shown).map(boardSiteRowHtml).join('') +
        (hits.length > BoardSites.shown
          ? `<div class="board-site-more">… ${hits.length - BoardSites.shown} saha daha (arama daraltın)</div>`
          : '');
      list.hidden = false;
    }

    async function boardBrowse() {
      if (!boardApiReady()) { boardSetStatus('Uygulama penceresi henüz hazır değil.', true); return; }
      boardSetStatus('Board raporu okunuyor...');
      try {
        const res = await window.pywebview.api.browse_board_report();
        if (!res || !res.success) {
          if (res && res.error && res.error.indexOf('secilmedi') === -1) boardSetStatus(res.error, true);
          else boardSetStatus('');
          return;
        }
        boardApplyResult(res, res.filename);
      } catch (e) {
        boardSetStatus(String(e), true);
      }
    }

    async function boardSelectSite(site) {
      if (!site) return;
      BoardSites.active = site;
      const hidden = document.getElementById('board-site-select');
      if (hidden) hidden.value = site;
      const list = document.getElementById('board-site-list');
      if (list) list.hidden = true;
      boardSetActiveSite(site);
      await boardLoadSite(site);
      _boardEnsureIp(site);   // IP varsa başlıkta/satırlarda göster (arka planda)
    }

    function boardToggleSiteList(show) {
      const list = document.getElementById('board-site-list');
      if (!list) return;
      if (show === undefined) { list.hidden = !list.hidden; return; }
      list.hidden = !show;
    }
    document.addEventListener('click', function (e) {
      const box = document.querySelector('.board-site-box');
      if (box && !box.contains(e.target)) boardToggleSiteList(false);
    });

    async function boardLoadSite(site) {
      if (!boardApiReady()) { boardSetStatus('Uygulama penceresi henüz hazır değil.', true); return; }
      try {
        const res = await window.pywebview.api.get_board_view(site || null);
        if (!res || !res.success) {
          boardSetStatus((res && res.error) || 'Saha verisi alınamadı.', true);
          return;
        }
        BoardParser.setModel(res.model, res.site, BoardParser.filename);
        boardSetActiveSite(res.site || site || '');
        boardRender();
        boardSetStatus(res.site + ' görüntülendi.');
      } catch (e) {
        boardSetStatus(String(e), true);
      }
    }

    function boardRender() {
      const m = BoardParser.model;
      const emptyEl = document.getElementById('board-empty');
      const canvas = document.getElementById('board-canvas');
      if (!m) {
        if (emptyEl) emptyEl.style.display = '';
        if (canvas) canvas.style.display = 'none';
        ['board-stat-rru', 'board-stat-bbu', 'board-stat-sfp'].forEach(id => {
          const el = document.getElementById(id); if (el) el.textContent = '0';
        });
        const search = document.getElementById('board-search');
        if (search) search.disabled = true;
        const presBtn = document.getElementById('board-open-presentation-btn');
        if (presBtn) presBtn.style.display = 'none';
        BoardPresentation.close();
        return;
      }
      if (emptyEl) emptyEl.style.display = 'none';
      if (canvas) canvas.style.display = '';

      const st = m.stats || {};
      const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      set('board-stat-rru', st.rru_total || 0);
      set('board-stat-bbu', st.bbu_cards || 0);
      set('board-stat-sfp', st.sfp_total || 0);

      BBUView.render('section');
      RRUCard.render('section');
      BoardLinks.render('section');
      // Sunum modalı açıksa aynı modeli orada da tazele
      BoardPresentation.render();

      const search = document.getElementById('board-search');
      if (search) search.disabled = false;
      const presBtn = document.getElementById('board-open-presentation-btn');
      if (presBtn) presBtn.style.display = '';
    }    function boardFilter(q) {
      BoardParser.search = q || '';
      if (!BoardParser.model) return;
      // Arama kutusu hangi kapsamdaysa orayı, her iki kapsamı da tazele
      const target = document.activeElement && document.activeElement.id;
      BBUView.render('section');
      RRUCard.render('section');
      BoardLinks.render('section');
      BoardPresentation.render();
      const mirror = document.getElementById(target);
      if (mirror && target === 'board-pres-search') {
        const box = document.getElementById('board-search');
        if (box && box !== mirror) box.value = BoardParser.search;
      }
    }
    function boardRenderLinks() {
      if (!BoardParser.model) return;
      RRUCard.render('section');
      BoardLinks.render('section');
      BoardPresentation.render();
    }

    function boardRefresh() {
      if (!BoardParser.model) { boardBrowse(); return; }
      boardLoadSite(BoardParser.site);
    }

    // Board paneli Saha altında ilk açıldığında BOŞ gelir: eski rapor/aktif saha
    // otomatik yüklenmez. Kullanıcı Board Raporu Seç veya saha araması yapınca dolar.
    function boardResetView() {
      BoardParser.clear();
      BoardSites.all = [];
      BoardSites.active = '';
      BoardSites.shown = 200;
      BoardSites.byNorm = {};
      BoardSites.byLoose = {};
      BoardSites.ips = {};
      BoardSites.ipTried = {};
      clearTimeout(BoardSites.timer);
      boardSetActiveSite('');
      boardSetFileLabel('');
      boardSetStatus('');
      const search = document.getElementById('board-site-search');
      if (search) {
        search.value = '';
        search.disabled = true;
        search.placeholder = '— rapor yok —';
      }
      const count = document.getElementById('board-site-count');
      if (count) count.textContent = '';
      const hidden = document.getElementById('board-site-select');
      if (hidden) hidden.value = '';
      const list = document.getElementById('board-site-list');
      if (list) { list.innerHTML = ''; list.hidden = true; }
      const boardSearch = document.getElementById('board-search');
      if (boardSearch) { boardSearch.value = ''; boardSearch.disabled = true; }
      const empty = document.getElementById('board-empty');
      if (empty) empty.style.display = '';
      const canvas = document.getElementById('board-canvas');
      if (canvas) canvas.style.display = 'none';
      ['board-stat-rru', 'board-stat-bbu', 'board-stat-sfp'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.textContent = '0';
      });
      const pres = document.getElementById('board-open-presentation-btn');
      if (pres) pres.style.display = 'none';
      try { BoardPresentation.close(); } catch (e) {}
    }

    function boardInitTab() {
      if (!boardApiReady()) return;
      // Drawer'dan Board Sunumu açıldıysa yüklenen modeli silme; yalnız boş panoyu temizle.
      if (BoardParser.model || BoardSites.all.length) return;
      boardResetView();
    }

    function boardOpenPaste() {
      const m = document.getElementById('board-paste-modal');
      if (m) m.style.display = '';
    }
    function boardClosePaste() {
      const m = document.getElementById('board-paste-modal');
      if (m) m.style.display = 'none';
    }

    async function boardDoPaste() {
      const ta = document.getElementById('board-paste-text');
      const text = ta ? ta.value : '';
      if (!text.trim()) { boardSetStatus('Yapıştırılacak metin yok.', true); return; }
      boardClosePaste();
      boardSetStatus('Yapıştırılan metin analiz ediliyor...');
      try {
        const res = await window.pywebview.api.parse_board_text(text);
        boardApplyResult(res, '(yapıştırılan metin)');
      } catch (e) {
        boardSetStatus(String(e), true);
      }
    }

    async function boardFetchForSite(sahaName) {
      // Saha listesinden "Board Raporunu Getir"
      if (!boardApiReady()) { boardSetStatus('Uygulama penceresi henüz hazır değil.', true); return; }
      boardSetStatus('Board raporunda ' + sahaName + ' aranıyor...');
      try {
        const res = await window.pywebview.api.fetch_board_for_site(sahaName);
        if (!res || !res.success) {
          if (res && res.needs_file) {
            boardSetStatus('Bu saha için önce 📂 Board Raporu Seç kullanın.', true);
            return;
          }
          boardSetStatus((res && res.error) || 'Saha board raporunda bulunamadı.', true);
          if (res && res.sites && res.sites.length) boardFillSites(res.sites, BoardParser.site);
          return;
        }
        if (res.filename) boardSetFileLabel(res.filename);
        BoardParser.setModel(res.model, res.site, res.filename);
        boardFillSites(res.sites || [res.site], res.site);
        boardSetActiveSite(res.site);
        boardRender();
        boardSetStatus(res.site + ' board raporundan görüntülendi.');
        _boardEnsureIp(res.site);
        // "Sahaya tiklayinca gorsel sunum" — tam ekran sunumu ac
        BoardPresentation.open(res.site);
      } catch (e) {
        boardSetStatus(String(e), true);
      }
    }
    // --- Saha eslesme (kapsam) raporu: board sahalari <-> saha listesi ---
    async function boardCoverage() {
      if (!boardApiReady()) { boardSetStatus('Uygulama penceresi henüz hazır değil.', true); return; }
      const names = (allStations || []).map(s => s.saha).filter(Boolean);
      if (!names.length) { boardSetStatus('Önce saha listesi yükleyin.', true); return; }
      boardSetStatus('Saha eşleşmesi hesaplanıyor...');
      try {
        const res = await window.pywebview.api.board_site_coverage(names);
        if (!res || !res.success) {
          if (res && (res.error || '').indexOf('board raporu') !== -1) { boardSetStatus('Önce 📂 Board Raporu Seç kullanın.', true); return; }
          boardSetStatus((res && res.error) || 'Kapsam hesaplanamadı.', true);
          return;
        }
        boardRenderCoverage(res);
        const modal = document.getElementById('board-coverage-modal');
        if (modal) modal.style.display = '';
        boardSetStatus('');
      } catch (e) { boardSetStatus(String(e), true); }
    }

    function _boardCovList(el, rows, isPair) {
      if (!el) return;
      if (!rows || !rows.length) { el.innerHTML = '<div class="board-cov-empty">— yok —</div>'; return; }
      el.innerHTML = rows.map(r => isPair
        ? `<div class="board-cov-row"><span class="cov-b">${r[0]}</span><span class="cov-arrow">↔</span><span class="cov-s">${r[1]}</span></div>`
        : `<div class="board-cov-row single">${r}</div>`).join('');
    }

    function boardRenderCoverage(res) {
      const st = document.getElementById('board-cov-stats');
      if (st) st.innerHTML =
        `<div class="board-cov-stat ok"><b>${res.matched_count}</b><span>eşleşen saha</span></div>` +
        `<div class="board-cov-stat warn"><b>${res.board_only_count}</b><span>board’da var, listede yok</span></div>` +
        `<div class="board-cov-stat warn"><b>${res.list_only_count}</b><span>listede var, board’da yok</span></div>` +
        `<div class="board-cov-stat"><b>${res.board_total}</b><span>board sahası · ${res.list_total} liste sahası</span></div>`;
      _boardCovList(document.getElementById('board-cov-matched'), res.matched_examples || [], true);
      _boardCovList(document.getElementById('board-cov-boardonly'), res.board_only || [], false);
      _boardCovList(document.getElementById('board-cov-listonly'), res.list_only || [], false);
    }

    // Saha kutusunda Enter: önce yerel adaylar; IP'si olan aday varsa onu aç.
    async function boardSubmitSearch(raw) {
      const q = (raw || '').trim();
      if (!q) return;
      boardToggleSiteList(false);
      const nq = normalizeTr(q);
      const exact = BoardSites.all.filter(s => normalizeTr(s) === nq);
      const cands = exact.length
        ? exact
        : BoardSites.all.filter(s => normalizeTr(s).indexOf(nq) !== -1);
      if (!cands.length) { boardResolveAndLoad(q); return; }
      let pick = _boardIpCandidate(cands);
      if (!pick && cands.length > 1) {
        boardSetStatus('IP bilgisi aranıyor...');
        await _boardLookupTopo(_boardTopoTerm(q));
        pick = _boardIpCandidate(cands);
      }
      if (pick) { boardSelectSite(pick); return; }
      if (cands.length === 1) { boardSelectSite(cands[0]); return; }
      // Birden çok aday ve IP yok: yanlış sahayı açmamak için listeyi göster.
      boardRenderSiteHits(cands, q);
      boardToggleSiteList(true);
      boardSetStatus('IP bilgisi bulunamadı — birden çok saha var, listeden seçin.');
    }

    (function boardSiteSearchKeyboard() {
      function attach() {
        const box = document.getElementById('board-site-search');
        if (!box || box.dataset.enterBound) return;
        box.dataset.enterBound = '1';
        box.addEventListener('keydown', function (e) {
          if (e.key !== 'Enter') return;
          e.preventDefault();
          const q = (box.value || '').trim();
          if (!q) return;
          boardSubmitSearch(q);
        });
      }
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', attach);
      else attach();
    })();

    async function boardResolveAndLoad(query) {
      if (!boardApiReady()) { boardSetStatus('Uygulama penceresi henüz hazır değil.', true); return; }
      boardSetStatus('Board raporunda "' + query + '" aranıyor...');
      try {
        let target = query;
        // Board adı farklı yazılmış olabilir: Main Topology'de IP'li NE'yi bul,
        // Board listesindeki karşılığını hedefle.
        if (BoardSites.all.length && siteIdKeys(query).size) {
          boardSetStatus('IP bilgisi aranıyor...');
          const added = await _boardLookupTopo(_boardTopoTerm(query));
          if (added) {
            const qk = siteIdKeys(query);
            const hit = BoardSites.all.find(s => boardIpFor(s)
              && Array.from(siteIdKeys(s)).some(k => qk.has(k)));
            if (hit) target = hit;
          }
        }
        const res = await window.pywebview.api.fetch_board_for_site(target);
        if (!res || !res.success) {
          if (res && res.needs_file) { boardSetStatus('Bu saha için önce 📂 Board Raporu Seç kullanın.', true); return; }
          boardSetStatus((res && res.error) || 'Saha board raporunda bulunamadı.', true);
          return;
        }
        if (res.filename) boardSetFileLabel(res.filename);
        BoardParser.setModel(res.model, res.site, res.filename);
        boardFillSites(res.sites || [res.site], res.site);
        boardSetActiveSite(res.site);
        boardRender();
        boardSetStatus(res.site + ' board raporundan görüntülendi.');
        _boardEnsureIp(res.site);
      } catch (e) {
        boardSetStatus(String(e), true);
      }
    }

