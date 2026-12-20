// Sonos Sync: shows each playing <video> a fixed delay late so the picture
// lines up with Sonos audio. Frames are copied as they are presented and drawn
// on a canvas placed exactly over the (now invisible) video element.
(() => {
  if (window.__sonosSync) return;
  window.__sonosSync = true;

  const BUDGET_BYTES = 640 * 1024 * 1024; // per video, frame copies held in memory
  const MAX_AREA = 1920 * 1080;           // frames are stored no larger than this
  const MIN_W = 200, MIN_H = 100;         // ignore thumbnails and tiny previews

  let cfg = { enabled: true, mode: 'auto', delay: 2000 };
  let sonos = false;
  const active = new Map(); // video -> Delayer

  const ext = () => { try { return !!chrome.runtime?.id; } catch { return false; } };

  chrome.storage.local.get(cfg).then(v => { cfg = v; scan(); }).catch(() => {});
  chrome.storage.onChanged.addListener(changes => {
    for (const k in changes) cfg[k] = changes[k].newValue;
    scan();
  });

  function poll() {
    if (!ext()) return shutdown();
    if (!document.querySelector('video')) return;
    try {
      chrome.runtime.sendMessage('state').then(s => {
        if (s && s.sonos !== sonos) { sonos = s.sonos; scan(); }
      }).catch(() => {});
    } catch { shutdown(); }
  }

  function wanted(v) {
    if (!cfg.enabled || cfg.delay <= 0) return false;
    if (cfg.mode !== 'always' && !sonos) return false;
    if (!v.isConnected || !v.parentNode) return false;
    if (v.muted || v.volume === 0) return false;           // no sound, nothing to sync
    if (v.mediaKeys) return false;                          // DRM video (Netflix etc.): frames can't be copied
    if (document.fullscreenElement === v) return false;     // can't overlay a fullscreen <video>
    if (active.has(v)) return true;
    return !v.paused && v.offsetWidth >= MIN_W && v.offsetHeight >= MIN_H;
  }

  function scan() {
    for (const [v, d] of active) if (!wanted(v)) { d.destroy(); active.delete(v); }
    for (const v of document.querySelectorAll('video'))
      if (!active.has(v) && wanted(v)) active.set(v, new Delayer(v));
  }

  function shutdown() {
    clearInterval(pollTimer); clearInterval(scanTimer);
    for (const d of active.values()) d.destroy();
    active.clear();
  }

  const pollTimer = setInterval(poll, 1500);
  const scanTimer = setInterval(scan, 1000);
  for (const e of ['play', 'playing', 'volumechange', 'loadeddata', 'emptied'])
    document.addEventListener(e, scan, true);
  document.addEventListener('fullscreenchange', () => setTimeout(scan, 50), true);
  poll();

  function fit(vw, vh, cw, ch, mode) {
    if (mode === 'fill' || !vw || !vh) return { x: 0, y: 0, w: cw, h: ch };
    let s = mode === 'cover' ? Math.max(cw / vw, ch / vh) : Math.min(cw / vw, ch / vh);
    if (mode === 'none') s = 1;
    if (mode === 'scale-down') s = Math.min(1, Math.min(cw / vw, ch / vh));
    const w = vw * s, h = vh * s;
    return { x: (cw - w) / 2, y: (ch - h) / 2, w, h };
  }

  class Delayer {
    constructor(v) {
      this.v = v;
      this.q = [];          // {t, bmp, dead}
      this.shown = null;    // frame currently on the canvas
      this.drawn = null;
      this.lastKeep = -1e9;
      this.alive = true;

      const c = this.c = document.createElement('canvas');
      c.setAttribute('data-sonos-sync', '');
      c.style.cssText = 'position:absolute;pointer-events:none;margin:0;padding:0;border:0;display:block;';
      this.ctx = c.getContext('2d');
      v.after(c);

      this.prevOpacity = v.style.getPropertyValue('opacity');
      this.prevPriority = v.style.getPropertyPriority('opacity');
      v.style.setProperty('opacity', '0', 'important');

      this.ro = new ResizeObserver(() => this.place());
      this.ro.observe(v);
      this.place();

      this.onFrame = () => {
        if (!this.alive) return;
        this.capture();
        this.cb = v.requestVideoFrameCallback(this.onFrame);
      };
      this.cb = v.requestVideoFrameCallback(this.onFrame);
      this.capture();

      this.tick = () => {
        if (!this.alive) return;
        this.place();
        this.render();
        this.raf = requestAnimationFrame(this.tick);
      };
      this.raf = requestAnimationFrame(this.tick);
    }

    place() {
      const v = this.v, c = this.c, s = c.style;
      const left = v.offsetLeft + 'px', top = v.offsetTop + 'px';
      const w = v.offsetWidth, h = v.offsetHeight;
      if (s.left !== left) s.left = left;
      if (s.top !== top) s.top = top;
      if (s.width !== w + 'px') s.width = w + 'px';
      if (s.height !== h + 'px') s.height = h + 'px';
      const z = getComputedStyle(v).zIndex;
      if (z !== 'auto' && s.zIndex !== z) s.zIndex = z;
      let pw = Math.round(w * devicePixelRatio), ph = Math.round(h * devicePixelRatio);
      const k = Math.sqrt(Math.min(1, MAX_AREA / Math.max(1, pw * ph)));
      pw = Math.max(1, Math.round(pw * k)); ph = Math.max(1, Math.round(ph * k));
      if (c.width !== pw || c.height !== ph) { c.width = pw; c.height = ph; this.drawn = null; }
    }

    rect() {
      return fit(this.v.videoWidth, this.v.videoHeight, this.c.width, this.c.height,
                 getComputedStyle(this.v).objectFit || 'contain');
    }

    capture() {
      const v = this.v;
      if (v.readyState < 2 || !v.videoWidth) return;
      const now = performance.now();
      const r = this.rect();
      let w = Math.round(r.w), h = Math.round(r.h);
      const k = Math.sqrt(Math.min(1, MAX_AREA / Math.max(1, w * h)));
      w = Math.max(1, Math.round(w * k)); h = Math.max(1, Math.round(h * k));
      // Keep enough frames to cover the delay within the memory budget.
      const maxFrames = Math.max(12, Math.floor(BUDGET_BYTES / (w * h * 4)));
      if (now - this.lastKeep < cfg.delay / maxFrames - 1) return;
      this.lastKeep = now;
      const item = { t: now, bmp: null, dead: false };
      this.q.push(item);
      while (this.q.length > maxFrames * 1.5) this.drop(this.q.shift());
      createImageBitmap(v, { resizeWidth: w, resizeHeight: h, resizeQuality: 'medium' })
        .then(b => { if (!this.alive || item.dead) b.close(); else item.bmp = b; })
        .catch(() => { item.dead = true; });
    }

    drop(item) {
      if (!item) return;
      item.dead = true;
      if (item.bmp) { item.bmp.close(); item.bmp = null; }
    }

    render() {
      const target = performance.now() - cfg.delay;
      this.q = this.q.filter(i => !i.dead);
      let idx = -1;
      for (let i = 0; i < this.q.length && this.q[i].t <= target; i++) if (this.q[i].bmp) idx = i;
      if (idx >= 0) {
        const older = this.q.splice(0, idx + 1);
        const next = older.pop();
        older.forEach(i => this.drop(i));
        if (this.shown !== next) this.drop(this.shown);
        this.shown = next;
      }
      // While the buffer first fills, hold the first frame instead of a blank.
      const pick = this.shown || this.q.find(i => i.bmp);
      if (pick && pick !== this.drawn) this.draw(pick);
    }

    draw(item) {
      const r = this.rect();
      this.ctx.clearRect(0, 0, this.c.width, this.c.height);
      this.ctx.drawImage(item.bmp, r.x, r.y, r.w, r.h);
      this.drawn = item;
    }

    destroy() {
      this.alive = false;
      cancelAnimationFrame(this.raf);
      try { this.v.cancelVideoFrameCallback(this.cb); } catch {}
      this.ro.disconnect();
      this.c.remove();
      this.v.style.removeProperty('opacity');
      if (this.prevOpacity) this.v.style.setProperty('opacity', this.prevOpacity, this.prevPriority);
      this.q.forEach(i => this.drop(i));
      this.drop(this.shown);
      this.q = []; this.shown = this.drawn = null;
    }
  }
})();
