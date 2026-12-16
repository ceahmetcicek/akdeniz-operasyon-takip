// Akdeniz Operasyon Köprüsü — arka plan (Manifest V3 service worker).
//
// Uygulama (ext_bridge.py, 127.0.0.1:9223) Chrome'un hata ayıklama portunu taklit eder;
// buradaki döngü işleri uzun yoklamayla alır ve normal Chrome'da yürütür:
//   eval     → izinli sekmede sayfa bağlamında (MAIN) JS çalıştır, değeri döndür
//   newTab   → yeni sekme aç        activate → sekmeyi öne getir
// Uygulamaya yalnız İZİNLİ sitelerin (manifest host_permissions) sekmeleri bildirilir;
// başka hiçbir sekme görülmez. Şifre/çerez okunmaz: sayfanın açık oturumu kullanılır.

const BRIDGE = 'http://127.0.0.1:9223';
const ALLOWED = [/^https:\/\/192\.0\.2\.10(:\d+)?\//, /^https:\/\/192\.0\.2\.20(:\d+)?\//,
                 /^https:\/\/192\.0\.2\.30(:\d+)?\//, /^https:\/\/([a-z0-9-]+\.)*arvento\.com(:\d+)?\//i];
const isAllowed = url => ALLOWED.some(re => re.test(String(url || '')));

const state = { running: false, connected: false, lastOk: 0, lastErr: '', jobs: 0, debuggerTabs: new Set() };

async function setBadge() {
  try {
    await chrome.action.setBadgeText({ text: state.connected ? '' : '!' });
    await chrome.action.setBadgeBackgroundColor({ color: state.connected ? '#16a34a' : '#dc2626' });
    await chrome.storage.session.set({ bridge: { connected: state.connected, lastOk: state.lastOk, lastErr: state.lastErr, jobs: state.jobs } });
  } catch (e) {}
}

async function post(path, body) {
  const r = await fetch(BRIDGE + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return r.ok ? r.json() : null;
}

// ---- sekme listesi ----
let _tabsTimer = 0;
async function pushTabs() {
  try {
    const all = await chrome.tabs.query({});
    const tabs = all.filter(t => isAllowed(t.url)).map(t => ({ id: t.id, url: t.url, title: t.title || '', active: !!t.active, windowId: t.windowId }));
    const r = await post('/bridge/tabs', { tabs, info: { version: chrome.runtime.getManifest().version, ua: (globalThis.navigator && navigator.userAgent) || '' } });
    return !!(r && r.ok);
  } catch (e) { return false; }
}
function schedulePushTabs() {
  clearTimeout(_tabsTimer);
  _tabsTimer = setTimeout(pushTabs, 150);
}
chrome.tabs.onCreated.addListener(schedulePushTabs);
chrome.tabs.onRemoved.addListener(schedulePushTabs);
chrome.tabs.onUpdated.addListener((id, info) => { if (info.url || info.title || info.status === 'complete') schedulePushTabs(); });
chrome.tabs.onActivated.addListener(schedulePushTabs);

// ---- işler ----
// Sayfa bağlamında çalışır (world: MAIN): sayfanın kendi değişkenlerine (GlobalDeviceManager, XHR
// kancaları) erişir — CDP Runtime.evaluate ile aynı davranış.
function pageEval(code, awaitP) {
  try {
    const v = (0, eval)(code);
    if (awaitP && v && typeof v.then === 'function') {
      return v.then(x => ({ ok: true, value: x === undefined ? null : x }),
                    e => ({ ok: false, error: String((e && e.message) || e) }));
    }
    return { ok: true, value: v === undefined ? null : v };
  } catch (e) {
    const msg = String((e && e.message) || e);
    return { ok: false, error: msg, csp: (e instanceof EvalError) || /Content Security Policy|unsafe-eval/i.test(msg) };
  }
}

async function evalViaScripting(tabId, expression, awaitPromise) {
  const [res] = await chrome.scripting.executeScript({
    target: { tabId }, world: 'MAIN', func: pageEval, args: [expression, !!awaitPromise]
  });
  return res ? res.result : { ok: false, error: 'sonuç yok' };
}

// Yedek yol: sayfanın güvenlik politikası eval'i engellerse CDP (chrome.debugger) — Chrome bu
// sırada "hata ayıklanıyor" şeridi gösterir; yalnız gerektiğinde ve o sekmede kullanılır.
async function evalViaDebugger(tabId, expression, awaitPromise) {
  const target = { tabId };
  if (!state.debuggerTabs.has(tabId)) {
    await chrome.debugger.attach(target, '1.3');
    state.debuggerTabs.add(tabId);
  }
  const r = await chrome.debugger.sendCommand(target, 'Runtime.evaluate',
    { expression, returnByValue: true, awaitPromise: !!awaitPromise });
  if (r && r.exceptionDetails) return { ok: false, error: (r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text };
  const v = r && r.result ? r.result.value : undefined;
  return { ok: true, value: v === undefined ? null : v };
}
chrome.debugger.onDetach.addListener(src => { if (src.tabId) state.debuggerTabs.delete(src.tabId); });

async function runJob(job) {
  try {
    if (job.type === 'eval') {
      const tabId = parseInt(job.tabId, 10);
      const tab = await chrome.tabs.get(tabId);
      if (!isAllowed(tab.url)) return { ok: false, error: 'Sekme izinli sitelerden değil' };
      if (state.debuggerTabs.has(tabId)) return await evalViaDebugger(tabId, job.expression, job.awaitPromise);
      const r = await evalViaScripting(tabId, job.expression, job.awaitPromise);
      if (r && !r.ok && r.csp) return await evalViaDebugger(tabId, job.expression, job.awaitPromise);
      return r;
    }
    if (job.type === 'newTab') {
      const url = String(job.url || '');
      if (!/^https?:\/\//i.test(url)) return { ok: false, error: 'geçersiz adres' };
      const t = await chrome.tabs.create({ url, active: false });
      return { ok: true, tab: { id: t.id, url: t.pendingUrl || t.url || url, title: t.title || '', active: false } };
    }
    if (job.type === 'activate') {
      const t = await chrome.tabs.update(parseInt(job.tabId, 10), { active: true });
      if (t && t.windowId !== undefined) await chrome.windows.update(t.windowId, { focused: true });
      return { ok: true };
    }
    return { ok: false, error: 'bilinmeyen iş: ' + job.type };
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) };
  }
}

async function handle(job) {
  const res = await runJob(job);
  state.jobs++;
  try { await post('/bridge/result', Object.assign({ id: job.id }, res)); } catch (e) {}
}

// ---- ana döngü (uzun yoklama) ----
async function loop() {
  if (state.running) return;
  state.running = true;
  let backoff = 1000;
  while (true) {
    try {
      await chrome.runtime.getPlatformInfo();      // uzantı API çağrısı: service worker'ı uyanık tutar
      if (!state.connected) {
        // Bağlanır bağlanmaz sekme listesi: ilk uzun yoklamanın (≤ 20 sn) dönmesi beklenmez
        if (!(await pushTabs())) throw new Error('köprü yok');
        state.connected = true; state.lastErr = ''; setBadge();
      }
      const r = await fetch(BRIDGE + '/bridge/poll', { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const data = await r.json();
      state.lastOk = Date.now();
      backoff = 1000;
      (data.jobs || []).forEach(job => { handle(job); });   // paralel: uzun tarama diğerlerini bekletmez
      setBadge();
    } catch (e) {
      // Uygulama kapalı: kısa aralıklarla tekrar dene (alarm da döngüyü canlandırır)
      if (state.connected) { state.connected = false; }
      state.lastErr = 'Uygulama kapalı ya da köprü yanıt vermiyor (127.0.0.1:9223)';
      setBadge();
      await new Promise(res => setTimeout(res, backoff));
      backoff = Math.min(10000, backoff * 2);
    }
  }
}

// Bağlıyken sekme listesini düzenli tazele (adres/başlık değişimi kaçmasın)
setInterval(() => { if (state.connected) pushTabs(); }, 5000);

// Service worker uykudan uyanınca / tarayıcı açılınca / alarmla döngüyü (yeniden) başlat
chrome.alarms.create('akdeniz-bridge-keepalive', { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(a => { if (a.name === 'akdeniz-bridge-keepalive') loop(); });
chrome.runtime.onStartup.addListener(loop);
chrome.runtime.onInstalled.addListener(loop);
chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg && msg.type === 'status') {
    reply({ connected: state.connected, lastOk: state.lastOk, lastErr: state.lastErr, jobs: state.jobs,
            debuggerTabs: [...state.debuggerTabs] });
  } else if (msg && msg.type === 'reconnect') {
    pushTabs(); loop(); reply({ ok: true });
  }
  return true;
});
loop();
