// The letter to the patient. The server chooses and fills fixed sentences; nothing here is written by AI.
import { h, api, clock, say } from './lib.js';

const NAME = { en: 'English', hi: 'Hindi' }, KINDS = { query: 'Query', approve: 'Approval', partial: 'Part approval', reject: 'Rejection' };

export function paper(l) {
  const part = p => p.text ? h('p', {}, p.text) : p.list ? h('ol', {}, p.list.map(x => h('li', {}, x)))
    : p.quote ? h('blockquote', { lang: 'en' }, h('p', {}, p.quote), h('cite', { lang: l.language }, p.source))
    : p.table ? h('table', {}, h('thead', {}, h('tr', {}, p.table.head.map(x => h('th', {}, x)))), h('tbody', {}, p.table.rows.map(r => h('tr', {}, r.map(x => h('td', {}, x))))), h('tfoot', {}, h('tr', {}, p.table.total.map(x => h('td', {}, x))))) : null;
  return h('article.letter', { lang: l.language }, h('h3', {}, l.title), h('dl', {}, l.about.map(([a, b]) => h('div', {}, h('dt', {}, a), h('dd', {}, b)))), l.parts.map(part));
}
const plain = l => [l.title, l.about.map(x => x.join(': ')).join('\n'), ...l.parts.map(p => p.text || (p.list && p.list.map((x, i) => `${i + 1}. ${x}`).join('\n')) || (p.quote && `${p.source}: ${p.quote}`)
  || [p.table.head, ...p.table.rows, p.table.total].map(r => r.join(' | ')).join('\n'))].join('\n\n');

export function letterView(c, number) {
  const el = h('section.writing', { hidden: true }), holder = h('div'), problem = h('p.problem', { role: 'alert' });
  let language = 'en', choice = null, last = 0, wait;
  const extra = h('textarea', { id: 'l-extra', rows: 2, maxlength: 600, oninput: () => { clearTimeout(wait); wait = setTimeout(draw, 350); } });
  const picked = new Set();
  const body = more => ({ round: c.round, language, asks: [...picked], extra: extra.value, ...more });

  async function draw() {
    const mine = ++last;
    try { const l = await api(`/claims/${number}/letter`, body()); if (mine === last) { holder.replaceChildren(paper(l)); problem.textContent = ''; } }
    catch (e) { problem.textContent = e.message; }
  }
  async function finish(use) {
    problem.textContent = '';
    try { const l = await api(`/claims/${number}/letter`, body({ save: true })); holder.replaceChildren(paper(l)); await use(l); }
    catch (e) { problem.textContent = e.message; }
  }
  const print = () => { document.body.classList.add('printing'); window.print(); document.body.classList.remove('printing'); };
  const copy = async l => { await navigator.clipboard.writeText(plain(l)); say('The letter is copied'); done.textContent = 'Copied'; setTimeout(() => { done.textContent = 'Copy the text'; }, 2000); };
  const done = h('button', { onclick: () => finish(copy) }, 'Copy the text');

  async function open() {
    if (choice) return;
    try { choice = await api(`/claims/${number}/letter`); } catch (e) { problem.textContent = e.message; el.replaceChildren(problem); return; }
    choice.asks.filter(a => a.on).forEach(a => picked.add(a.id));
    const languages = Object.entries(NAME).map(([k, name]) => h('button', { 'data-l': k, 'aria-pressed': String(k === language), onclick: () => { language = k; languages.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.l === k))); draw(); } }, name));
    el.replaceChildren(...[
      h('p.small', {}, `${KINDS[choice.kind]} letter. ${choice.final ? 'Check it, then print or copy it. This site does not send it for you.' : 'This is a draft. You can print or copy it after the decision.'}`),
      h('div.acts.left', { role: 'group', 'aria-label': 'Language' }, languages),
      choice.asks.length ? h('fieldset.asks', {}, h('legend', {}, 'Ask for'), choice.asks.map(a => h('label', {}, h('input', { type: 'checkbox', checked: a.on, onchange: e => { e.target.checked ? picked.add(a.id) : picked.delete(a.id); draw(); } }), a.en))) : null,
      choice.left.length ? h('div', {}, h('p.small', {}, 'These warnings are not in the letter. Add a sentence if the patient or the hospital can help:'), h('ul.hints', {}, choice.left.map(x => h('li', {}, x)))) : null,
      h('div', {}, h('label', { for: 'l-extra' }, choice.needs_words ? 'Explain your change to the patient' : 'Add a sentence, if you need one'), extra, h('p.small', {}, 'It appears as you write it, so use the language of the letter.')),
      problem, choice.final ? h('div.acts.left', {}, h('button.main', { onclick: () => finish(print) }, 'Print or save as PDF'), done) : null, holder,
      c.letters.length ? h('p.small', {}, 'Made before: ' + c.letters.map(l => `${KINDS[l.kind]}, ${NAME[l.language]}, ${l.officer}, ${clock(l.at)}`).join('; ')) : null].filter(Boolean));
    draw();
  }
  return { el, open };
}
