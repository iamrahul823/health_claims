// The edge between the pages and the desk. Drag it to change the width, or hide the pages side. The choice is kept in this browser.
import { say } from './lib.js';

const LEAST = 25, MOST = 58, USUAL = 47;
const divider = document.querySelector('#divider'), grip = divider.querySelector('.grip'), button = divider.querySelector('button');
const saved = (() => { try { return JSON.parse(localStorage.getItem('starr-pages')) || {}; } catch { return {}; } })();
let width = saved.width >= LEAST && saved.width <= MOST ? saved.width : USUAL, hidden = saved.hidden === true, visit = false;

function draw() {
  const away = hidden && !visit, side = away ? 0 : width;
  document.body.classList.toggle('alone', away);
  document.body.style.gridTemplateColumns = `${side}% minmax(0,1fr)`;
  divider.style.left = side + '%';
  button.title = away ? 'Click to show the pages, or drag (H)' : 'Drag to change the width. Click to hide the pages (H)';
  button.setAttribute('aria-label', away ? 'Show the pages' : 'Hide the pages');
  button.setAttribute('aria-expanded', String(!away));
  grip.setAttribute('aria-valuenow', Math.round(width));
}
function keep() { try { localStorage.setItem('starr-pages', JSON.stringify({ width, hidden })); } catch { /* private window: the choice is not kept */ } }
export function toggle() {
  hidden = !(hidden && !visit); visit = false;
  draw(); keep(); say(hidden ? 'The pages are hidden' : 'The pages are shown');
}
// A number was chosen: the officer must see its place on the paper, also when the pages are hidden. They hide again afterwards.
export function visiting(yes) { if (hidden && visit !== yes) { visit = yes; draw(); } }

// The line and the button can both be dragged. A press on the button without a movement is a click.
let from = null, moved = false;
for (const part of [grip, button]) {
  part.addEventListener('pointerdown', e => { if (e.button === 0 && innerWidth >= 900) { from = e.clientX; moved = false; part.setPointerCapture(e.pointerId); if (part === grip) e.preventDefault(); } });
  part.addEventListener('pointermove', e => {
    if (from === null || !moved && Math.abs(e.clientX - from) < 5) return;
    moved = true;
    document.body.classList.add('sliding');
    const at = e.clientX / innerWidth * 100;
    hidden = at < LEAST / 2; visit = false;
    if (!hidden) width = Math.max(LEAST, Math.min(MOST, at));
    draw();
  });
  for (const name of ['pointerup', 'pointercancel']) part.addEventListener(name, () => { from = null; document.body.classList.remove('sliding'); if (moved) keep(); });
}
// The claims in the list are links. Without this the browser drags the link that is next to the edge, and our drag stops.
document.addEventListener('dragstart', e => { if (from !== null) e.preventDefault(); }, true);
divider.addEventListener('mousedown', e => e.preventDefault());
button.addEventListener('click', () => { if (moved) moved = false; else toggle(); });
grip.addEventListener('dblclick', () => { width = USUAL; draw(); keep(); });
grip.addEventListener('keydown', e => {
  const by = { ArrowLeft: -2, ArrowRight: 2 }[e.key];
  if (by) { e.preventDefault(); e.stopPropagation(); width = Math.max(LEAST, Math.min(MOST, width + by)); draw(); keep(); }
});
document.addEventListener('keydown', e => {
  if (e.key.toLowerCase() === 'h' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.target.closest('input,textarea,select,dialog') && !document.querySelector('.login')) toggle();
});
draw();
