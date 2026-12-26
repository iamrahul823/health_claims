// The rules in use, for officers and supervisors: the policy's words, what the program does, and what the AI read.
import { h, api, day, plural, planName } from './lib.js';
import { bench } from './bench.js';
import { frame } from './app.js';

const TITLES = { 1: 'Definitions', 2: 'What is covered', 3: 'Waiting periods', 4: 'Limits', 5: 'Not covered', 6: 'Co-pay', 7: 'Claims and documents', 2027: 'Changes for 2027' };
const CHECK = { agrees: 'Agrees with the program', differs: 'Look at this', no_rule: 'Changes no amount', refused: 'AI reading held back', unread: 'Not read by the AI yet' };

function clause(row) {
  const part = (name, ...what) => h('div', {}, h('dt', {}, name), h('dd', {}, ...what));
  return h('article.rule', {},
    h('header', {}, h('h3', {}, `Clause ${row.number}`), h('span.check', { class: 'check ' + row.check.state }, CHECK[row.check.state])),
    h('blockquote', {}, row.text),
    h('dl', {},
      part('The program', row.rule || 'No amount depends on this clause.'),
      row.reading && row.check.state !== 'refused' ? part('The AI read', row.reading.words, h('small', {}, `Its proof: “${row.reading.quote}”`)) : null,
      row.check.notes.length ? part('To check', 'The policy words above decide.', h('ul', {}, row.check.notes.map(n => h('li', {}, n)))) : null));
}

export async function rulesPage() {
  frame('#/rules', h('div.head', {}, h('h1', {}, 'Rules')));
  const book = await api('/rules');
  const name = s => s.until ? `Admitted until ${day(s.until)}` : `Admitted from ${day(s.from)}`;
  let set = book.sets.find(s => s.in_use), plan = 'SMART';

  bench.top(h('b', {}, 'The admission date chooses the rules'), h('span', {}, 'Not the day the claim arrives')); bench.foot(); bench.onpick = null;
  bench.set(book.sets.map((s, n) => ({ key: 's' + n, label: name(s), ratio: 0.8, draw: h('div.sample', {}, h('b', {}, s.in_use ? 'In use today' : s.from > book.today ? 'Starts later' : 'Earlier rules'), h('i'),
    h('p', {}, h('span', {}, s.from ? 'From' : 'Until'), h('span', {}, day(s.from || s.until))),
    Object.entries(s.versions).filter(([k]) => k.startsWith('policy')).map(([k, v]) => h('p', {}, h('span', {}, k.endsWith('2027') ? 'Changes' : 'Policy rules'), h('span', {}, v.split(' ')[0])))) })));

  const body = h('div.rules');
  const choose = (label, options, get, put) => { // one row of buttons
    const row = h('div.tabs', { role: 'group', 'aria-label': label }, options.map(([value, text]) => {
      const b = h('button', { onclick: () => { put(value); for (const x of row.children) x.setAttribute('aria-pressed', String(x === b)); draw(); } }, text);
      b.setAttribute('aria-pressed', String(value === get()));
      return b;
    }));
    return row;
  };
  function draw() {
    const rows = set.plans[plan], differ = rows.filter(r => ['differs', 'refused'].includes(r.check.state)), agree = rows.filter(r => r.check.state === 'agrees').length, none = rows.filter(r => r.check.state === 'no_rule').length, unread = rows.filter(r => r.check.state === 'unread').length;
    const sections = Object.groupBy ? Object.groupBy(rows, r => r.number.split('.')[0]) : rows.reduce((o, r) => { (o[r.number.split('.')[0]] ??= []).push(r); return o; }, {});
    const order = Object.keys(sections).sort((a, b) => (b === '2027') - (a === '2027') || a - b); // the changes come first
    body.replaceChildren(
      h('p.lead', {}, !rows.length ? 'The policy document is not on this server.'
        : unread === rows.length ? 'The AI has not read this policy yet. The rules below are in use.'
          : `The AI read ${plural(rows.length - unread, 'clause')} without seeing our rules. Agree with the program: ${agree}. Change no amount: ${none}. To look at: ${differ.length ? differ.map(r => r.number).join(', ') : 'none'}.`),
      ...order.map(k => h('section', {}, h('h2', {}, TITLES[k] || `Section ${k}`), sections[k].map(clause))),
      h('p.small.seal-line', {}, 'Rule files: ', Object.entries(set.versions).map(([k, v]) => `${k.replaceAll('_', ' ')} ${v}`).join(', '), '. The same versions are saved with every claim.'));
  }
  frame('#/rules',
    h('div.head', {}, h('div', {}, h('h1', {}, 'Rules'), h('p.lead', {}, 'The program calculates with these rules. The AI reading is a second opinion and never changes an amount.'))),
    choose('Admission date', book.sets.map(s => [s, s.in_use ? [name(s), h('small', {}, ' in use today')] : name(s)]), () => set, v => { set = v; }),
    choose('Policy', Object.keys(set.plans).map(p => [p, planName(p)]), () => plan, v => { plan = v; }), body);
  draw();
}
