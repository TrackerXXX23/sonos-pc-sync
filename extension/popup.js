const $ = id => document.getElementById(id);
const defaults = { enabled: true, mode: 'auto', delay: 2000 };

function show(delay) { $('delay').value = delay; $('value').textContent = delay + ' ms'; }
function save(patch) { chrome.storage.local.set(patch); }

chrome.storage.local.get(defaults).then(cfg => {
  $('enabled').checked = cfg.enabled;
  $('mode').value = cfg.mode;
  show(cfg.delay);
});

$('enabled').onchange = e => save({ enabled: e.target.checked });
$('mode').onchange = e => save({ mode: e.target.value });
$('delay').oninput = e => { show(+e.target.value); save({ delay: +e.target.value }); };
document.querySelectorAll('[data-n]').forEach(b => b.onclick = () => {
  const d = Math.max(0, Math.min(5000, +$('delay').value + +b.dataset.n));
  show(d); save({ delay: d });
});
$('calibrate').onclick = () => chrome.tabs.create({ url: chrome.runtime.getURL('calibrate.html') });

Promise.all([chrome.runtime.sendMessage('state'), chrome.storage.local.get(defaults)]).then(([s, cfg]) => {
  const el = $('status');
  if (!cfg.enabled) {
    el.innerHTML = '<b>Off</b>: videos play normally';
  } else if (cfg.mode === 'always') {
    el.innerHTML = 'Always on: <b>videos delayed</b>';
  } else if (!s || !s.bridge) {
    el.className = 'warn';
    el.innerHTML = '<b>Sonos bridge not found.</b> Auto mode stays off until the bridge is running.';
  } else if (s.sonos) {
    el.innerHTML = 'Sound is going to the Sonos: <b>videos delayed</b>';
  } else {
    el.innerHTML = 'Sound is not on the Sonos: <b>videos play normally</b>';
  }
});
