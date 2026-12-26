import { h, api, setSecret, money, day, clock, span, plural, KIND, calm, say, picture, forgetPictures } from './lib.js';
import { bench } from './bench.js';
import { claimView } from './claim.js';
import { rulesPage } from './rules.js';

const desk = document.querySelector('#desk');
export const state = { me: null, claims: [], filter: 'todo', search: '', focus: null, leave: [] };
const LIMIT = 96; // hours: four days
const go = path => { location.hash = path; };

// ---------- frame around every page ----------
export function frame(current, ...content) {
  const nav = [['#/claims', 'Claims'], ['#/new', 'New claim'], ['#/numbers', 'Turnaround'], ['#/rules', 'Rules'], state.me.role === 'supervisor' && ['#/audit', 'Audit trail']].filter(Boolean);
  desk.replaceChildren(
    h('header.bar-top', {},
      h('a.brand', { href: '#/claims', 'aria-label': 'Starr claims desk, list of claims' }, h('img', { src: '/icon.svg', alt: '', width: 26, height: 26 }), 'Starr'),
      h('nav', { 'aria-label': 'Pages' }, nav.map(([href, name]) => h('a', { href, 'aria-current': href === current ? 'page' : null }, name))),
      h('div.me', {}, h('span', {}, state.me.full_name, h('small', {}, state.me.role === 'supervisor' ? 'Supervisor' : 'Officer')),
        h('button.quiet', { onclick: leave }, 'Log out'))),
    h('div.sheet-of-work', {}, ...content));
  desk.scrollTop = 0;
}

async function leave() {
  try { await api('/logout', {}); } catch { /* the session is gone already */ }
  signedOut();
}
function signedOut() { state.me = null; setSecret(''); state.claims = []; forgetPictures(); route(); }
addEventListener('login-needed', () => { if (state.me) { signedOut(); say('Your session has ended. Log in again.'); } });

function every(ms, job) { // repeats until the next page opens
  let stop = false;
  const run = async () => { if (stop) return; if (!document.hidden) await job(); if (!stop) setTimeout(run, ms); };
  setTimeout(run, ms);
  state.leave.push(() => { stop = true; });
}
export function onKeys(job) { document.addEventListener('keydown', job); state.leave.push(() => document.removeEventListener('keydown', job)); }
export const typing = e => e.target.closest('input,textarea,select') || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]');

// ---------- login ----------
function samplePage(title, rows, last) { // drawn, because no real page is shown before login
  return h('div.sample', {}, h('b', {}, title), h('i'), rows.map(([a, b]) => h('p', {}, h('span', {}, a), h('span', {}, b))), last ? h('p.last', {}, h('span', {}, last[0]), h('span', {}, last[1])) : null);
}
function login() {
  const problem = h('p.problem', { role: 'alert' });
  const name = h('input', { id: 'name', name: 'username', autocomplete: 'username', required: true, autocapitalize: 'none', spellcheck: false });
  const word = h('input', { id: 'word', name: 'password', type: 'password', autocomplete: 'current-password', required: true });
  const button = h('button.main', {}, 'Log in');
  desk.replaceChildren(h('form.login', { onsubmit: async e => {
    e.preventDefault(); problem.textContent = ''; button.disabled = true; button.textContent = 'Checking';
    try { const user = await api('/login', { name: name.value, password: word.value }); setSecret(user.csrf); await start(); }
    catch (error) { problem.textContent = error.message; button.disabled = false; button.textContent = 'Log in'; word.select(); }
  } }, h('img', { src: '/icon.svg', alt: '', width: 44, height: 44 }), h('h1', {}, 'Starr claims desk'),
    h('p.lead', {}, 'Every amount leads back to the paper it came from.'),
    h('label', { for: 'name' }, 'Name'), name, h('label', { for: 'word' }, 'Password'), word, problem, button,
    h('p.small', {}, 'Every action here is recorded with your name and the time.')));
  bench.top(); bench.foot();
  bench.set([
    { key: 'a', label: 'Hospital bill', ratio: 1.36, draw: samplePage('Final bill', [['Room rent, 4 days', '24,000'], ['Nursing charges', '3,200'], ['Doctor visits', '4,800'], ['Pharmacy', '6,140'], ['Diagnostics', '2,860'], ['Gloves', '250']], ['Total', '41,250']) },
    { key: 'b', label: 'Discharge summary', ratio: 1.36, draw: samplePage('Discharge summary', [['Admitted', '4 November'], ['Discharged', '8 November'], ['Diagnosis', 'Dengue fever'], ['Treatment', 'Medical']]) },
    { key: 'c', label: 'Prescription', ratio: 1.36, draw: samplePage('Prescription', [['Tab', '1-0-1'], ['Cap', '1-0-0'], ['Syrup', '0-0-1']]) },
    { key: 'd', label: 'Member ID card', ratio: 1.36, draw: samplePage('Member ID', [['Plan', 'Family'], ['Valid', 'Yes']]) },
  ]);
  name.focus();
}

// ---------- list of claims ----------
const sample = c => c.source === 'sample'; // see starr/samples.py
const FILTERS = {
  todo: ['To decide', c => c.status === 'ready' && !c.final && !sample(c)],
  warn: ['Warnings', c => c.status === 'ready' && !c.final && c.flags.length && !sample(c)],
  committee: ['To confirm', c => c.sent === 'committee'],
  work: ['Being read', c => ['queued', 'processing', 'failed'].includes(c.status) && !sample(c)],
  done: ['Decided', c => c.final && c.sent !== 'committee'],
  samples: ['Test claims', sample],
  all: ['All', () => true],
};
export const DECISION = { approve: 'Approve', partial: 'Approve part', reject: 'Reject', query: 'Query' };
export const FLAG = { duplicate_bill: 'Bill used before', impossible_dates: 'Impossible dates', total_mismatch: 'Total does not match', name_age_mismatch: 'Different person' };
export const place = ahead => ahead ? `In the queue, ${plural(ahead, 'claim')} before it` : 'In the queue, next';
export const mark = decision => h(`span.word.${decision}`, {}, DECISION[decision]);
const hours = c => (Date.now() - new Date(c.received_at)) / 36e5;

export function shown() {
  const words = state.search.toLowerCase().split(/\s+/).filter(Boolean);
  const list = state.claims.filter(FILTERS[state.filter][1]).filter(c => { const t = `${c.claim_id} ${c.patient} ${c.diagnosis} ${c.policy_number}`.toLowerCase(); return words.every(w => t.includes(w)); });
  if (state.filter === 'samples') return list.sort((a, b) => a.claim_id < b.claim_id ? -1 : 1);
  return state.filter === 'done' || state.filter === 'all' ? list : list.sort((a, b) => a.received_at < b.received_at ? -1 : 1);
}

function statusOf(c) {
  if (c.status === 'failed') return h('span.word.query', {}, 'Could not be read');
  if (c.status !== 'ready') return h('span.reading', {}, c.status === 'queued' ? 'In the queue' : c.step || 'Starting');
  if (c.sent === 'committee') return h('span', {}, c.final === 'reject' ? 'Rejection to confirm' : 'Payment to confirm');
  if (c.final) return h('span', {}, mark(c.final), h('small', {}, c.sent === 'confirmed' ? `${c.officer}, sent` : c.sent === 'problem' ? 'Not sent' : 'Sending'));
  return mark(c.proposed);
}

async function claims() {
  const head = h('h1'), sub = h('p.lead'), tabs = h('div.tabs', { role: 'group', 'aria-label': 'Filter' });
  const body = h('div.list'), working = h('section.working', { 'aria-label': 'Claims being read' });
  const find = h('input', { type: 'search', id: 'find', placeholder: 'Name, claim or policy', 'aria-label': 'Search claims', value: state.search, oninput: e => { state.search = e.target.value; draw(); } });
  frame('#/claims', h('div.head', {}, h('div', {}, head, sub), find), working, tabs, body,
    h('p.keys', {}, h('kbd', {}, 'J'), h('kbd', {}, 'K'), ' move   ', h('kbd', {}, 'Enter'), ' open   ', h('kbd', {}, '/'), ' search   ', h('kbd', {}, 'H'), ' hide or show the pages'));
  let last = '';

  function focus(c, scroll) {
    if (!c) { bench.set([]); bench.top(); bench.foot(); state.focus = null; return; }
    if (state.focus !== c.number || !bench.shown) {
      state.focus = c.number;
      bench.top(h('b', {}, c.patient || c.claim_id), h('span', {}, c.pages.length ? plural(c.pages.length, 'page') : 'No pages yet'));
      bench.foot(...c.pages.slice(0, 12).map(p => h('span', {}, KIND[p.kind] || p.kind)));
      bench.set(c.pages.map(p => ({ key: `${c.number}/${p.file}`, label: KIND[p.kind], img: picture(c.number, p.file, 'thumb') })));
      bench.onpick = () => go(`#/claim/${c.number}`);
      bench.shown = true;
    }
    body.querySelectorAll('.row').forEach(r => { const on = r.dataset.n === String(c.number); r.classList.toggle('on', on); if (on && scroll) r.scrollIntoView({ block: 'nearest' }); });
  }

  function draw() {
    const all = state.claims, todo = all.filter(FILTERS.todo[1]), list = shown();
    const oldest = Math.max(0, ...todo.map(hours));
    head.textContent = state.filter === 'samples' ? plural(all.filter(sample).length, 'test claim') : todo.length ? plural(todo.length, 'claim') + ' to decide' : 'Nothing is waiting for you';
    sub.textContent = state.filter === 'samples' ? 'The sample claims of the challenge, and claims made to test the program. They are compared only with each other.' : !todo.length ? 'New claims appear here when their pages have been read.'
      : oldest > LIMIT ? `The oldest has waited ${span(oldest * 3600)}. That is over the 4-day limit.` : `The oldest came ${span(oldest * 3600)} ago. The limit is 4 days.`;
    tabs.replaceChildren(...Object.entries(FILTERS).map(([key, [name, test]]) => {
      const n = all.filter(test).length;
      return h('button', { 'aria-pressed': String(state.filter === key), onclick: () => { state.filter = key; state.focus = null; bench.shown = false; draw(); } }, name, h('small', {}, String(n)));
    }));
    drawWorking(all.filter(FILTERS.work[1]).sort((a, b) => a.number - b.number));
    if (!list.length) {
      body.replaceChildren(h('div.empty', {}, h('b', {}, state.search || state.filter !== 'todo' ? 'No claims match.' : 'No claims are waiting for you.'),
        state.search || state.filter !== 'todo' ? h('button', { onclick: () => { state.search = find.value = ''; state.filter = 'all'; draw(); } }, 'Show all claims') : h('a.button', { href: '#/new' }, 'Add a claim')));
      return focus(null);
    }
    body.replaceChildren(h('div.row.names', { 'aria-hidden': true }, ['Patient', 'Proposal', 'Bill', 'To pay', 'Waiting'].map(t => h('span', {}, t))),
      ...list.slice(0, 300).map(c => h('a.row', { href: `#/claim/${c.number}`, 'data-n': c.number, onmouseenter: () => { clearTimeout(state.hover); state.hover = setTimeout(() => focus(c), 140); }, onfocus: () => focus(c) },
        h('span.who', {}, h('b', {}, c.patient || c.claim_id), h('small', {}, [c.claim_id, c.claim_type === 'daycare' && 'Day care', c.diagnosis].filter(Boolean).join(', '))),
        h('span.state', {}, statusOf(c), c.flags.length && !c.final ? h('small.flag', {}, FLAG[c.flags[0]] + (c.flags.length > 1 ? ` and ${c.flags.length - 1} more` : '')) : null),
        h('span.num', {}, c.billed ? money(c.billed) : ''),
        h('span.num.pay', {}, c.final ? money(c.final_payable) : c.payable != null ? money(['query', 'reject'].includes(c.proposed) ? 0 : c.payable) : ''),
        h('span.age', {}, c.final ? 'Done' : span(hours(c) * 3600), c.final ? null : age(c)))));
    focus(list.find(c => c.number === state.focus) || list[0]);
  }
  // Claims that are not ready yet. They stand above every tab, so nobody has to remember what was uploaded.
  function drawWorking(list) {
    working.hidden = !list.length;
    const line = list.filter(c => c.status !== 'failed');
    working.replaceChildren(h('h2', {}, line.length ? `${plural(line.length, 'claim')} being read` : 'Could not be read'),
      ...list.map(c => h('a', { href: `#/claim/${c.number}` }, h('b', {}, `Policy ${c.policy_number}`), h('small', {}, c.claim_id),
        h('span', {}, c.status === 'failed' ? 'Could not be read' : c.status === 'queued' ? place(line.indexOf(c)) : c.step ? c.step[0].toUpperCase() + c.step.slice(1) : 'Starting'))));
  }
  function age(c) { const i = h('i'), box = h('span.track', { 'aria-hidden': true }, i); i.style.width = Math.min(100, Math.max(3, hours(c) / LIMIT * 100)) + '%'; box.classList.toggle('late', hours(c) > LIMIT * 0.75); return box; }

  async function load() {
    const data = await api('/claims'), text = JSON.stringify(data.claims);
    if (text !== last) { last = text; state.claims = data.claims; draw(); }
  }
  bench.shown = false;
  if (state.claims.length) draw(); else body.replaceChildren(...Array.from({ length: 7 }, () => h('div.row.ghost')));
  await load();
  every(3000, () => load().catch(() => {}));
  onKeys(e => {
    if (typing(e)) { if (e.key === 'Escape' && e.target === find) find.blur(); return; }
    const list = shown(), i = list.findIndex(c => c.number === state.focus);
    if (e.key === 'j' || e.key === 'ArrowDown') { e.preventDefault(); focus(list[Math.min(i + 1, list.length - 1)], true); }
    if (e.key === 'k' || e.key === 'ArrowUp') { e.preventDefault(); focus(list[Math.max(i - 1, 0)], true); }
    if (e.key === 'Enter' && i >= 0 && !e.target.closest('a,button')) go(`#/claim/${state.focus}`);
    if (e.key === '/') { e.preventDefault(); find.focus(); }
  });
}

// ---------- new claim ----------
function upload() {
  let files = [];
  const list = h('ul.files'), problem = h('p.problem', { role: 'alert' });
  const pick = h('input', { type: 'file', id: 'files', multiple: true, accept: '.pdf,.jpg,.jpeg,.png', onchange: e => { add(e.target.files); e.target.value = ''; } });
  const policy = h('input', { id: 'policy', required: true, autocomplete: 'off', placeholder: 'STH2400074', spellcheck: false });
  const number = h('input', { id: 'number', autocomplete: 'off', spellcheck: false });
  const network = h('select', { id: 'network' }, [['', 'Not known'], ['yes', 'Yes'], ['no', 'No']].map(([k, v]) => h('option', { value: k }, v)));
  const types = Object.entries(state.me.claim_types), type = h('select', { id: 'type' }, types.map(([k, v]) => h('option', { value: k }, v)));
  const send = h('button.main', { disabled: true }, 'Read this claim');
  const drop = h('label.drop', { for: 'files', ondragover: e => { e.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'),
    ondrop: e => { e.preventDefault(); drop.classList.remove('over'); add(e.dataTransfer.files); } }, h('b', {}, 'Drop all files of the claim here'), h('span', {}, 'or choose them. PDF, JPG or PNG, 50 MB for each file.'), pick);
  frame('#/new', h('div.head', {}, h('div', {}, h('h1', {}, 'New claim'), h('p.lead', {}, 'Add the files in any order. The type of each page is found for you.'))),
    h('form.new', { onsubmit: submit }, drop, list,
      h('div.pair', {}, h('div', {}, h('label', { for: 'policy' }, 'Policy number'), policy), h('div', {}, h('label', { for: 'number' }, 'Claim number, if there is one'), number)),
      h('div.pair', {}, h('div', {}, h('label', { for: 'network' }, 'Network hospital'), network), types.length > 1 ? h('div', {}, h('label', { for: 'type' }, 'Claim type'), type) : null), problem, send));
  bench.top(h('b', {}, 'New claim')); bench.foot(); bench.onpick = null; bench.set([]);

  function add(more) {
    problem.textContent = '';
    for (const f of more) {
      if (!/\.(pdf|jpe?g|png)$/i.test(f.name)) { problem.textContent = `${f.name} is not a PDF, JPG or PNG file.`; continue; }
      if (f.size > 5e7) { problem.textContent = `${f.name} is larger than 50 MB.`; continue; }
      if (!files.some(x => x.file.name === f.name && x.file.size === f.size)) files.push({ file: f, url: f.type.startsWith('image/') ? URL.createObjectURL(f) : null, key: `${f.name}/${f.size}` });
    }
    draw();
  }
  function draw() {
    list.replaceChildren(...files.map(x => h('li', {}, h('span', {}, x.file.name), h('small', {}, `${(x.file.size / 1e6).toFixed(1)} MB`),
      h('button.quiet', { type: 'button', 'aria-label': `Remove ${x.file.name}`, onclick: () => { files = files.filter(y => y !== x); draw(); } }, 'Remove'))));
    send.disabled = !files.length;
    send.textContent = files.length ? `Read ${plural(files.length, 'file')}` : 'Read this claim';
    bench.set(files.map(x => ({ key: x.key, label: x.file.name, img: x.url ? Promise.resolve(x.url) : null, draw: x.url ? null : h('div.sample', {}, h('b', {}, 'PDF'), h('i'), h('p', {}, h('span', {}, x.file.name))) })));
  }
  async function submit(e) {
    e.preventDefault(); problem.textContent = ''; send.disabled = true; send.textContent = 'Sending the files';
    const form = new FormData();
    form.append('policy_number', policy.value); form.append('claim_id', number.value); form.append('network', network.value); form.append('claim_type', type.value);
    files.forEach(x => form.append('files', x.file));
    try { const made = await api('/claims', form); go(`#/claim/${made.number}`); }
    catch (error) { problem.textContent = error.message; draw(); }
  }
  state.leave.push(() => files.forEach(x => x.url && URL.revokeObjectURL(x.url)));
}

// ---------- turnaround ----------
async function numbers() {
  frame('#/numbers', h('div.head', {}, h('h1', {}, 'Turnaround')));
  const m = await api('/metrics'), me = state.me;
  const days = Object.entries(m.days).map(([d, v]) => ({ label: day(d), value: v.received, decided: v.decided }));
  bench.top(h('b', {}, 'Claims received each day'), h('span', {}, 'Last 14 days')); bench.onpick = null;
  bench.foot(h('span', {}, days[0].label), h('span', {}, days[13].label));
  bench.bars(days);
  const share = m.decided ? Math.round(m.changed / m.decided * 100) : null;
  const line = (name, value, note) => h('div.fact', {}, h('dt', {}, name), h('dd', {}, h('b', {}, value ?? 'No data yet'), note ? h('small', {}, note) : null));
  const bar = (name, value, most, text) => { const i = h('i'); i.style.width = Math.max(1, value / Math.max(most, 1e-9) * 100) + '%'; return h('div.measure', {}, h('span', {}, name), h('span.rail', {}, i), h('b', {}, text)); };
  const steps = Object.entries(m.steps), slowest = Math.max(...steps.map(s => s[1]), 0.1), proposals = Object.entries(m.proposals);
  const title = m.seconds_to_decision != null ? `Half of the claims are decided within ${span(m.seconds_to_decision)}` : m.seconds_to_proposal != null ? `A proposal is ready ${span(m.seconds_to_proposal)} after the files arrive` : 'No claims yet';
  frame('#/numbers', h('div.head', {}, h('div', {}, h('h1', {}, title), h('p.lead', {}, 'Middle values (medians), measured from the moment the files arrive. The target is 4 days.'))),
    h('dl.facts', {},
      line('Files to proposal', span(m.seconds_to_proposal) || null, 'done by the system'),
      line('Files to decision', span(m.seconds_to_decision) || null, m.slow_seconds_to_decision != null ? `9 of 10 within ${span(m.slow_seconds_to_decision)}` : null),
      line('With the officer', span(m.seconds_with_officer) || null, 'from opening a claim to the decision'),
      line('Waiting now', String(m.waiting), m.oldest_hours != null ? `oldest ${span(m.oldest_hours * 3600)}, ${m.over_4_days} over 4 days` : null),
      line('Decided', String(m.decided), `${money(m.paid)} to pay`),
      line('Proposals changed', share == null ? null : share + '%', m.decided ? `${m.changed} of ${m.decided}` : null)),
    h('div.pair.wide', {},
      h('section', {}, h('h2', {}, 'Time for each step'), steps.map(([k, v]) => bar(k[0].toUpperCase() + k.slice(1), v, slowest, `${v} s`))),
      h('section', {}, h('h2', {}, 'What the system proposed'), proposals.map(([k, v]) => bar(DECISION[k], v, Math.max(...proposals.map(p => p[1])), String(v))))),
    h('div.pair.wide', {},
      h('section', {}, h('h2', {}, 'Why officers changed a proposal'), Object.keys(m.reasons).length ? Object.entries(m.reasons).map(([k, v]) => bar(me.reasons[k] || k, v, Math.max(...Object.values(m.reasons)), String(v))) : h('p.small', {}, 'No proposal was changed yet.')),
      h('section', {}, h('h2', {}, 'Core system'), h('p', {}, `${m.core.confirmed} decisions confirmed, ${m.core.waiting} on the way, ${m.core.problem} with a problem.`),
        h('p.small', {}, 'A low share of changed proposals can mean that they are right, or that nobody looks. Check a sample.'))));
}

// ---------- audit trail ----------
async function audit() {
  frame('#/audit', h('div.head', {}, h('h1', {}, 'Audit trail')));
  const a = await api('/audit');
  bench.top(h('b', {}, 'Each record seals the one before it'), h('span', {}, 'Change one, and every later seal is wrong')); bench.foot(); bench.onpick = null;
  bench.set(a.events.slice(0, 9).map(e => ({ key: 'e' + e.id, label: `Record ${e.id}`, ratio: 0.5, draw: h('div.sample.seal', {}, h('b', {}, e.action), h('i'), h('p', {}, h('span', {}, e.actor), h('span', {}, clock(e.at))), h('p.last', {}, h('span', {}, 'Seal'), h('span', {}, e.hash))) })));
  frame('#/audit', h('div.head', {}, h('div', {}, h('h1', {}, a.broken ? `Record ${a.broken} was changed` : `${a.total.toLocaleString('en-IN')} records, none changed`),
    h('p.lead', {}, a.broken ? 'The seals do not fit from this record on. Tell your security team.' : 'All seals were checked just now.'))),
    h('div.log', {}, a.events.map(e => h('div.entry', {}, h('time', {}, clock(e.at)), h('span', {}, h('b', {}, e.action[0].toUpperCase() + e.action.slice(1)), h('small', {}, [e.actor, e.claim_id].filter(Boolean).join(', '))), h('code', {}, e.hash)))));
}

// ---------- which page ----------
const PAGES = { claims, new: upload, numbers, rules: rulesPage, audit };
async function route() {
  state.leave.splice(0).forEach(f => f());
  bench.shown = false;
  if (!state.me) return login();
  const [, name, id] = location.hash.split('/');
  try {
    if (name === 'claim' && /^\d+$/.test(id)) await claimView(Number(id), { every });
    else await (PAGES[name] || claims)();
  } catch (error) {
    if (error.status === 401) return;
    if (!error.status && !(error.message || '').startsWith('The server')) console.error(error);
    frame('', h('div.empty', {}, h('b', {}, error.message), h('button', { onclick: route }, 'Try again')));
  }
}
async function start() { state.me = await api('/me'); setSecret(state.me.csrf); if (location.hash.length > 2) route(); else go('#/claims'); }
addEventListener('hashchange', route);
start().catch(() => route());
