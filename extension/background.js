// Asks the sonos_bridge.py helper whether PC audio is currently going to the Sonos.
const BRIDGE = 'http://127.0.0.1:47123/';
let cache = { at: 0, value: null };

async function bridgeState() {
  if (cache.value && Date.now() - cache.at < 1000) return cache.value;
  let value;
  try {
    const res = await fetch(BRIDGE, { cache: 'no-store', signal: AbortSignal.timeout(800) });
    const s = await res.json();
    value = { bridge: true, sonos: !!(s.selected || s.streaming) };
  } catch {
    value = { bridge: false, sonos: false };
  }
  cache = { at: Date.now(), value };
  return value;
}

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg === 'state') {
    bridgeState().then(reply);
    return true;
  }
});
