const $ = id => document.getElementById(id);
const REACTION_MS = 190;   // typical time from hearing a click to pressing a key
const TAP_CLICKS = 6;

let ctx = null;
let delay = 2000;
chrome.storage.local.get({ delay: 2000 }).then(v => setDelay(v.delay, false));

function setDelay(d, store = true) {
  delay = Math.max(0, Math.min(5000, Math.round(d)));
  $('delay').value = delay;
  $('value').textContent = delay + ' ms';
  if (store) chrome.storage.local.set({ delay });
}

async function audio() {
  ctx ??= new AudioContext({ latencyHint: 'interactive' });
  await ctx.resume();
  return ctx;
}

// Converts an AudioContext time to the page clock at the moment that sample
// actually leaves Chrome's audio output (the same clock videos sync to).
function toPerf(t) {
  const ts = ctx.getOutputTimestamp?.();
  if (ts && ts.contextTime > 0 && ts.performanceTime > 0)
    return ts.performanceTime + (t - ts.contextTime) * 1000;
  return performance.now() + (t - ctx.currentTime - (ctx.outputLatency || 0)) * 1000;
}

function click(at) {
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.setValueAtTime(1100, at);
  o.frequency.exponentialRampToValueAtTime(520, at + .05);
  g.gain.setValueAtTime(0, at);
  g.gain.linearRampToValueAtTime(.35, at + .002);
  g.gain.exponentialRampToValueAtTime(.00001, at + .07);
  o.connect(g).connect(ctx.destination);
  o.start(at); o.stop(at + .08);
  return o;
}

const rand = (a, b) => a + Math.random() * (b - a);

/* ---------- Step 1: tap along ---------- */
let tapClicks = [], taps = [], tapNodes = [], tapping = false, tapEnd = 0;

$('start').onclick = async () => {
  await audio();
  stopTap();
  tapClicks = []; taps = []; tapping = true;
  let t = ctx.currentTime + 1.2;
  for (let i = 0; i < TAP_CLICKS; i++) {
    tapNodes.push(click(t));
    tapClicks.push(t);
    t += rand(3.2, 4.6);      // longer than any likely delay, so taps can't be mixed up
  }
  tapEnd = t + 2;
  $('start').textContent = 'Restart';
  $('dots').textContent = '';
  watchTap();
};

function watchTap() {
  if (!tapping) return;
  if (ctx.currentTime > tapEnd + 3 || taps.length >= TAP_CLICKS) return finishTap();
  requestAnimationFrame(watchTap);
}

function tap(ev) {
  if (!tapping) return;
  taps.push(ev.timeStamp || performance.now());
  $('dots').textContent = '●'.repeat(taps.length) + '○'.repeat(Math.max(0, TAP_CLICKS - taps.length));
  const pad = $('pad1');
  pad.classList.add('flash'); setTimeout(() => pad.classList.remove('flash'), 90);
  if (taps.length >= TAP_CLICKS) setTimeout(finishTap, 300);
}
$('pad1').onpointerdown = tap;
addEventListener('keydown', e => {
  if (e.code === 'Space' && !e.repeat && !$('s1').classList.contains('hide')) { e.preventDefault(); tap(e); }
});

function stopTap() {
  tapping = false;
  tapNodes.forEach(n => { try { n.stop(); } catch {} });
  tapNodes = [];
}

function finishTap() {
  if (!tapping) return;
  stopTap();
  const gaps = taps.map((t, i) => i < tapClicks.length ? t - toPerf(tapClicks[i]) - REACTION_MS : NaN)
                  .filter(g => g > -200 && g < 5000).sort((a, b) => a - b);
  if (gaps.length >= 3) setDelay(gaps[Math.floor(gaps.length / 2)]);
  else $('dots').textContent = 'Not enough taps. Try again or skip.';
  if (gaps.length >= 3) showFine();
}

$('skip').onclick = () => { stopTap(); showFine(); };

/* ---------- Step 2: flash vs click ---------- */
let fineOn = false, queue = [], nextAt = 0, fineNodes = [];

async function showFine() {
  $('s1').classList.add('hide');
  $('s2').classList.remove('hide');
  await audio();
  fineOn = true; queue = []; nextAt = ctx.currentTime + 1;
  fineLoop();
}

function fineLoop() {
  if (!fineOn) return;
  // keep clicks scheduled a few seconds ahead, at uneven gaps so the flash can't line up with the wrong click
  while (nextAt < ctx.currentTime + 3) {
    fineNodes.push(click(nextAt));
    queue.push({ at: nextAt });
    nextAt += rand(1.4, 2.8);
  }
  const now = performance.now();
  let lit = false;
  for (const q of queue) {
    const flashAt = toPerf(q.at) + delay;
    if (now >= flashAt && now < flashAt + 90) lit = true;
  }
  queue = queue.filter(q => toPerf(q.at) + delay + 200 > now);
  fineNodes = fineNodes.slice(-8);
  $('pad').classList.toggle('flash', lit);
  requestAnimationFrame(fineLoop);
}

function stopFine() {
  fineOn = false;
  fineNodes.forEach(n => { try { n.stop(); } catch {} });
  fineNodes = [];
  $('pad').classList.remove('flash');
}

$('delay').oninput = e => setDelay(+e.target.value);
document.querySelectorAll('[data-n]').forEach(b => b.onclick = () => setDelay(delay + +b.dataset.n));
$('again').onclick = () => {
  stopFine();
  $('s2').classList.add('hide');
  $('s1').classList.remove('hide');
  $('dots').textContent = '';
  $('start').textContent = 'Start';
};
$('done').onclick = () => { stopFine(); window.close(); };
document.addEventListener('visibilitychange', () => { if (document.hidden) { stopTap(); stopFine(); } });
