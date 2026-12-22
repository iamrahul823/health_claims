// The dark side of the desk: the real pages of the claim as sheets of paper in 3D.
// Sheets move only when they show something: how many pages there are, or where a number came from.
import { h, calm } from './lib.js';
import { visiting } from './divider.js';

const BASE = 1000; // width of a sheet before scaling, so a page stays sharp when it is read
const $ = s => document.querySelector(s);
const root = $('#bench'), stage = $('#bench .stage'), world = $('#bench .world');
const thread = $('#thread');
let sheets = [], mode = 'stack', open = null, view = { x: 0, y: 0, k: 1 }, lifted = null, anchor = null, until = 0, last = null, shownDays = null;

export const bench = { set, stack, read, lift, link, zoom, top, foot, bars, get mode() { return mode; }, get open() { return open; }, onpick: null };

function top(...children) { $('#bench .bench-top').replaceChildren(...children); }
function foot(...children) { $('#bench .bench-foot').replaceChildren(...children); }

function place(s, { x = 0, y = 0, z = 0, rx = 0, rz = 0, k = 1, o = 1 }) {
  s.el.style.transform = `translate(-50%,-50%) translate3d(${x}px,${y}px,0) rotateX(${rx}deg) rotateZ(${rz}deg) translateZ(${z}px) scale(${k})`;
  s.el.style.opacity = o;
  s.el.inert = o === 0;
}

// sheets: [{key, label, ratio, img (promise of a url), full (function), draw (element)}]
function set(list, { enter = true } = {}) {
  const old = new Map(sheets.map(s => [s.key, s]));
  open = null; lifted = null; shownDays = null; link(null);
  sheets = list.map(item => {
    const known = old.get(item.key);
    if (known) { old.delete(item.key); known.el.classList.toggle('now', !!item.now); return Object.assign(known, item, { el: known.el }); }
    const paper = h('div.paper');
    const el = h('div.sheet', { 'data-label': item.label }, paper);
    el.style.width = BASE + 'px';
    el.style.height = BASE * (item.ratio || 1.414) + 'px';
    el.classList.toggle('now', !!item.now);
    if (item.draw) paper.append(item.draw);
    const s = { ...item, el, paper };
    if (item.img) load(s, item.img);
    el.addEventListener('click', () => { if (mode === 'stack' && bench.onpick) bench.onpick(s.key); });
    s.fresh = true;
    return s;
  });
  for (const s of old.values()) s.el.remove();
  world.querySelectorAll('.bar').forEach(b => b.remove());
  for (const s of sheets) if (!s.el.isConnected) { if (enter && !calm()) place(s, { ...spot(s, sheets.indexOf(s)), z: 900, o: 0 }); world.append(s.el); }
  world.offsetWidth; // the start position must be drawn before the sheets move
  stack();
}

function load(s, job) {
  job.then(url => {
    const img = h('img', { alt: s.label, src: url, draggable: false });
    img.decode().catch(() => {}).then(() => {
      s.paper.querySelector('img')?.remove();
      s.paper.prepend(img);
      if (img.naturalWidth) { s.ratio = img.naturalHeight / img.naturalWidth; s.el.style.height = BASE * s.ratio + 'px'; if (mode === 'stack') stack(); }
    });
  }, () => s.paper.append(h('p.no-page', {}, 'This page could not be loaded')));
}

function spot(s, i) {
  const n = Math.min(sheets.length, 12), W = stage.clientWidth, H = stage.clientHeight;
  const k = Math.min(W * 0.5, H * 0.44) / BASE;
  const gap = Math.min(96, H * 0.46 / Math.max(n, 1));
  const up = lifted === s.key ? { x: W * 0.09, y: -H * 0.015 } : { x: 0, y: 0 };
  return { x: up.x, y: -H * 0.015 + up.y, z: ((n - 1) / 2 - Math.min(i, n - 1)) * gap, rx: 57, rz: -36, k, o: i < 12 ? 1 : 0 };
}

function stack() {
  visiting(false);
  mode = 'stack'; open = null; root.dataset.mode = 'stack';
  link(null);
  sheets.forEach((s, i) => {
    s.el.style.transitionDelay = s.fresh && !calm() ? `${(sheets.length - i) * 35}ms` : '0ms';
    s.fresh = false;
    s.paper.querySelectorAll('.mark,.band').forEach(m => m.remove());
    place(s, spot(s, i));
  });
}

function lift(key) { if (mode === 'stack' && lifted !== key) { lifted = key; sheets.forEach((s, i) => { s.el.style.transitionDelay = '0ms'; s.el.classList.toggle('up', s.key === key); place(s, spot(s, i)); }); } }

// Bring one page to the front, flat. box: four corners in pixels of the page image; size: [width, height] of that image.
function read(key, box, size, { quick = false, row = false, tilt = 0 } = {}) {
  const s = sheets.find(x => x.key === key);
  if (!s) return;
  visiting(true);
  last = [key, box, size, { row, tilt }];
  world.style.transform = '';
  mode = 'read'; open = key; root.dataset.mode = 'read';
  if (s.full) { const job = s.full(); s.full = null; load(s, job); }
  const W = stage.clientWidth, H = stage.clientHeight, fit = Math.min((W - 40) / BASE, 1.25);
  s.paper.querySelectorAll('.mark,.band').forEach(m => m.remove());
  view = { x: 0, y: Math.max(0, (BASE * s.ratio * fit - H) / 2 + 20), k: fit };
  if (box && size?.[0]) {
    const xs = box.map(p => p[0] / size[0]), ys = box.map(p => p[1] / size[1]);
    const l = Math.min(...xs), r = Math.max(...xs), t = Math.min(...ys), b = Math.max(...ys);
    const mark = h('div.mark');
    Object.assign(mark.style, { left: `calc(${l * 100}% - 9px)`, top: `calc(${t * 100}% - 7px)`, width: `calc(${(r - l) * 100}% + 18px)`, height: `calc(${(b - t) * 100}% + 14px)` });
    if (row) { const band = h('div.band'); band.style.top = mark.style.top; band.style.height = mark.style.height; band.style.transformOrigin = `${((l + r) / 2 - 0.04) / 0.92 * 100}% 50%`; band.style.rotate = `${tilt}rad`; s.paper.append(band); }
    s.paper.append(mark);
    view.k = row ? fit : Math.min(Math.max(fit, 0.3 * W / ((r - l) * BASE)), fit * 1.4); // a bill line is shown whole, with its name
    view.x = (0.5 - (l + r) / 2) * BASE * view.k;
    view.y = (0.5 - (t + b) / 2) * BASE * s.ratio * view.k;
  }
  hold(s);
  root.classList.toggle('quick', quick);
  sheets.forEach((o, i) => {
    o.el.style.transitionDelay = '0ms';
    o.el.classList.remove('up');
    if (o !== s) place(o, { ...spot(o, i), y: H * 0.75, z: -400, o: 0 });
  });
  place(s, { ...view });
  s.el.style.zIndex = 1;
  sheets.forEach(o => { if (o !== s) o.el.style.zIndex = 0; });
  follow(700);
  root.dispatchEvent(new CustomEvent('page', { detail: key }));
}

function hold(s) { // the page cannot leave the bench
  const W = stage.clientWidth, H = stage.clientHeight, w = BASE * view.k, t = BASE * s.ratio * view.k;
  const mx = Math.max(0, (w - W) / 2 + 20), my = Math.max(0, (t - H) / 2 + 60);
  view.x = Math.max(-mx, Math.min(mx, view.x));
  view.y = Math.max(-my, Math.min(my, view.y));
}
function move(change) {
  const s = sheets.find(x => x.key === open);
  if (!s) return;
  change(view); hold(s); place(s, { ...view }); draw();
}
function zoom(by) {
  root.classList.remove('quick');
  move(v => { const k = Math.max(0.25, Math.min(2.6, v.k * by)); v.x *= k / v.k; v.y *= k / v.k; v.k = k; });
  follow(500);
}

stage.addEventListener('wheel', e => {
  if (mode !== 'read') return;
  e.preventDefault();
  root.classList.add('quick');
  move(v => {
    if (e.ctrlKey || e.metaKey) { const k = Math.max(0.25, Math.min(2.6, v.k * Math.exp(-e.deltaY / 300))); v.x *= k / v.k; v.y *= k / v.k; v.k = k; }
    else { v.x -= e.deltaX; v.y -= e.deltaY; }
  });
}, { passive: false });

let drag = null;
stage.addEventListener('pointerdown', e => { if (mode === 'read') { drag = [e.clientX, e.clientY]; stage.setPointerCapture(e.pointerId); root.classList.add('quick'); } });
stage.addEventListener('pointermove', e => {
  if (drag) { const [x, y] = drag; drag = [e.clientX, e.clientY]; move(v => { v.x += e.clientX - x; v.y += e.clientY - y; }); return; }
  if (mode === 'stack' && e.pointerType === 'mouse' && !calm()) {
    const r = stage.getBoundingClientRect();
    world.style.transform = `rotateY(${((e.clientX - r.left) / r.width - 0.5) * 9}deg) rotateX(${(0.5 - (e.clientY - r.top) / r.height) * 7}deg)`;
  }
});
for (const name of ['pointerup', 'pointercancel']) stage.addEventListener(name, () => { drag = null; });
stage.addEventListener('pointerleave', () => { if (mode === 'stack') world.style.transform = ''; });

// ---------- the line from a number to its place on the paper ----------
function link(el) { anchor = el; if (!el) thread.classList.remove('on'); else follow(700); }
function follow(ms) { const running = until > performance.now(); until = performance.now() + ms; if (!running) requestAnimationFrame(tick); }
function tick(now) { draw(); if (now < until) requestAnimationFrame(tick); }
function draw() {
  const mark = open && world.querySelector('.mark');
  if (!anchor?.isConnected || !mark || innerWidth < 900) { thread.classList.remove('on'); return; }
  const a = anchor.getBoundingClientRect(), m = mark.getBoundingClientRect(), b = stage.getBoundingClientRect(), d = $('#desk').getBoundingClientRect();
  const y1 = a.top + a.height / 2, x2 = Math.min(m.right, b.right - 6), y2 = m.top + m.height / 2, x1 = a.left - 4;
  if (y1 < d.top + 50 || y1 > d.bottom - 20 || y2 < b.top || y2 > b.bottom || m.left > b.right) { thread.classList.remove('on'); return; }
  const mid = Math.max(40, (x1 - x2) / 2), path = `M${x1} ${y1}C${x1 - mid} ${y1} ${x2 + mid} ${y2} ${x2} ${y2}`;
  thread.querySelectorAll('path').forEach(p => p.setAttribute('d', path));
  const dot = thread.querySelector('circle'); dot.setAttribute('cx', x1); dot.setAttribute('cy', y1);
  thread.classList.add('on');
}
$('#desk').addEventListener('scroll', draw, { passive: true });
new ResizeObserver(() => { // the window or the edge moved
  if (!stage.clientWidth) return;
  if (shownDays) bars(shownDays);
  else if (mode === 'stack') sheets.forEach((s, i) => place(s, spot(s, i)));
  else if (last) { const a = anchor; read(last[0], last[1], last[2], { ...last[3], quick: true }); link(a); }
}).observe(stage);
document.addEventListener('visibilitychange', () => { if (document.hidden) document.getAnimations().forEach(a => { try { a.finish(); } catch { /* endless animations cannot finish */ } }); });

// ---------- blocks of paper, one for each day ----------
function bars(days) {
  set([], { enter: false });
  shownDays = days;
  const H = stage.clientHeight, W = stage.clientWidth, n = days.length, w = Math.min(W * 0.72, H * 0.9) / n, most = Math.max(1, ...days.map(d => d.value));
  days.forEach((d, i) => {
    const tall = Math.max(3, d.value / most * H * 0.42);
    const bar = h('div.bar', { title: `${d.label}: ${d.value}` }, h('i.side'), h('i.front'), h('i.lid', {}, d.value ? h('b', {}, String(d.value)) : null));
    bar.style.setProperty('--w', w * 0.78 + 'px'); bar.style.setProperty('--d', Math.min(w * 2.4, 90) + 'px'); bar.style.setProperty('--h', tall + 'px');
    bar.style.setProperty('--x', (i - (n - 1) / 2) * w + 'px'); bar.style.setProperty('--n', i);
    world.append(bar);
  });
}
