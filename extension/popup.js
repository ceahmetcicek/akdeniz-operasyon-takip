const ALLOWED = [/^https:\/\/192\.0\.2\.10(:\d+)?\//, /^https:\/\/192\.0\.2\.20(:\d+)?\//,
                 /^https:\/\/192\.0\.2\.30(:\d+)?\//, /^https:\/\/([a-z0-9-]+\.)*arvento\.com(:\d+)?\//i];
const LABEL = u => /0\.2\.10/.test(u) ? 'OSSFace' : /0\.2\.20/.test(u) ? 'RTN' : /0\.2\.30/.test(u) ? 'ATN' : 'Arvento';

async function render() {
  const s = await chrome.runtime.sendMessage({ type: 'status' }).catch(() => null);
  const st = document.getElementById('st');
  const ok = !!(s && s.connected);
  st.className = 'st ' + (ok ? 'ok' : 'bad');
  document.getElementById('st-text').textContent = ok ? 'Uygulamaya bağlı' : 'Uygulama bulunamadı';
  const ago = s && s.lastOk ? Math.round((Date.now() - s.lastOk) / 1000) + ' sn önce' : '—';
  document.getElementById('detail').textContent = ok
    ? 'Son temas: ' + ago + ' · yürütülen iş: ' + (s.jobs || 0) +
      (s.debuggerTabs && s.debuggerTabs.length ? ' · ' + s.debuggerTabs.length + ' sekmede yedek (debugger) yol' : '')
    : 'Akdeniz Operasyon Takip uygulamasını açın (köprü 127.0.0.1:9223).';
  const tabs = (await chrome.tabs.query({})).filter(t => ALLOWED.some(re => re.test(t.url || '')));
  const ul = document.getElementById('tabs');
  ul.textContent = '';
  if (!tabs.length) {
    const li = document.createElement('li'); li.textContent = 'İzinli sitelerde açık sekme yok.'; ul.appendChild(li);
  }
  tabs.slice(0, 12).forEach(t => {
    const li = document.createElement('li');
    li.textContent = LABEL(t.url) + ' — ' + (t.title || t.url).slice(0, 48);
    ul.appendChild(li);
  });
}

document.getElementById('reconnect').addEventListener('click', async () => {
  await chrome.runtime.sendMessage({ type: 'reconnect' }).catch(() => null);
  setTimeout(render, 600);
});
render();
setInterval(render, 2000);
