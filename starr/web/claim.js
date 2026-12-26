// One claim: what the system read, what it proposes, and the officer's decision.
import { h, api, money, day, clock, span, plural, KIND, say, picture, planName } from './lib.js';
import { bench } from './bench.js';
import { askView } from './ask.js';
import { letterView } from './letter.js';
import { correct, addReply } from './correct.js';
import { state, frame, onKeys, typing, mark, place, shown, DECISION, FLAG } from './app.js';

const FIELDS = [['patient', 'Patient'], ['age', 'Age'], ['sex', 'Sex'], ['date_of_birth', 'Date of birth'], ['policy', 'Policy number'], ['admission', 'Admitted'], ['discharge', 'Discharged'],
  ['diagnosis', 'Diagnosis'], ['icd', 'Disease code'], ['procedure', 'Treatment'], ['room_rate', 'Room rent a day'], ['room_days', 'Room days'], ['hospital', 'Hospital'], ['bill_no', 'Bill number'], ['page_date', 'Date on the page'], ['printed_total', 'Printed total']];
const same = v => String(v).toLowerCase().replace(/[^a-z0-9\u0900-\u097f]/g, '').replace(/[il1]/g, '1').replace(/[o0]/g, '0');

export async function claimView(number, { every }) {
  let c = await api(`/claims/${number}`);
  if (c.status !== 'ready') return waiting(c, number, every);
  const r = c.result, pages = new Map(r.pages.map(p => [p.file, p])), key = f => `${number}/${f}`;
  const checked = new Set(), decided = c.decision, zero = ['query', 'reject'].includes(r.decision);
  const canFix = !decided && !!r.work, fresh = () => claimView(number, { every }), fix = what => correct(c, number, state.me, what, fresh, (file, field, line) => { const p = pages.get(file); show(line != null ? p.lines[line].page : file, line != null ? p.lines[line].box : p.boxes[field] || null, null, false, line != null); });
  let current = null;

  // ---------- the bench ----------
  bench.top(h('b', {}, c.claim_id), h('span', {}, plural(r.pages.length, 'page')));
  const tabs = [h('button', { 'data-page': '', onclick: () => spread() }, 'All pages'), ...r.pages.map(p => h('button', { 'data-page': p.file, onclick: () => show(p.file), onmouseenter: () => bench.lift(key(p.file)) }, KIND[p.kind] || p.kind))];
  bench.foot(h('div.pages', { onmouseleave: () => bench.lift(null) }, tabs), h('div.zoom', {}, h('button', { 'aria-label': 'Smaller', onclick: () => bench.zoom(0.8) }, '−'), h('button', { 'aria-label': 'Larger', onclick: () => bench.zoom(1.25) }, '+')));
  bench.onpick = k => show(k.slice(String(number).length + 1));
  bench.set(r.pages.map(p => ({ key: key(p.file), label: KIND[p.kind], ratio: p.width ? p.height / p.width : 1.414, img: picture(number, p.file, 'thumb'), full: () => picture(number, p.file, 'full') })));
  const active = f => tabs.forEach(t => t.setAttribute('aria-pressed', String(t.dataset.page === f)));
  active('');

  function select(el) { current?.classList.remove('on'); current = el; el?.classList.add('on'); }
  function show(file, box, el, quick, row) {
    const p = pages.get(file);
    if (!p) return;
    select(el || null); active(file);
    bench.read(key(file), box, [p.width, p.height], { quick, row, tilt: row ? tilt(p) : 0 });
    bench.link(box ? el : null);
    say(`${KIND[p.kind]} is open`);
  }
  function spread() { select(null); active(''); bench.stack(); }

  // ---------- warnings ----------
  const warnings = c.to_check.map(text => {
    const s = r.signals.find(x => x.message === text), id = 'w' + Math.random().toString(36).slice(2);
    const files = s?.files.filter(f => pages.has(f)) || [];
    const box = h('input', { type: 'checkbox', id, disabled: !!decided, checked: !!decided, onchange: e => { e.target.checked ? checked.add(text) : checked.delete(text); refresh(); } });
    return h('li.warning', { class: 'warning' + (s?.level === 'red' ? ' red' : '') }, h('div', {}, s?.flag ? h('b', {}, FLAG[s.flag]) : h('b', {}, 'Please check'), h('p', {}, nice(text)),
      files.map(f => { const b = h('button.source', { onclick: () => show(f, boxFor(s, pages.get(f)), b) }, `See ${KIND[pages.get(f).kind].toLowerCase()}`); return b; })),
      h('label', { for: id }, box, 'I looked at this'));
  });
  const hints = r.signals.filter(s => s.level !== 'red' && !c.to_check.includes(s.message));

  function nice(text) { return text.replace(/\d{4}-\d{2}-\d{2}/g, d => day(d)); }
  function boxFor(s, p) {
    const m = s.message, names = [[/name is/, 'patient'], [/age is/, 'age'], [/date of birth/, 'date_of_birth'], [/sex is/, 'sex'], [/policy number/, 'policy'], [/total/i, 'printed_total'], [/Bill /, 'bill_no'], [/[Dd]ischarge/, 'discharge'], [/[Aa]dmission/, 'admission'], [/room/i, 'room']];
    return p.boxes[names.find(([test, name]) => test.test(m) && p.boxes[name])?.[1]];
  }

  // ---------- bill ----------
  function clauseButton(row, number) {
    if (!number) return null;
    const text = c.clauses[number];
    const b = h('button.clause', { 'aria-expanded': 'false', disabled: !text, onclick: e => {
      e.stopPropagation();
      const next = row.nextElementSibling;
      if (next?.classList.contains('quote')) { next.remove(); b.setAttribute('aria-expanded', 'false'); return; }
      const label = row.querySelector('.name').textContent;
      row.after(h('blockquote.quote', {}, h('p', {}, text), h('cite', {}, number.startsWith('2027') ? `Clause ${number}, approved change for admissions from 1 January 2027` : `Clause ${number}, ${planName(r.policy?.plan)} policy wording`),
        c.meanings[number] ? h('p.meaning', {}, h('b', {}, 'The AI read: '), c.meanings[number]) : null,
        state.me.assistant ? h('button.explain', { onclick: () => { turn('ask'); talk.send(`Explain why clause ${number} changes "${label}" in this claim.`); } }, 'Explain this for this claim') : null));
      b.setAttribute('aria-expanded', 'true');
    } }, `Clause ${number}`);
    return b;
  }
  const taken = new Set();
  const lines = r.lines.map(l => {
    const cut = Number(l.payable) !== Number(l.billed);
    const bill = r.pages.find(p => p.kind === 'bill' && p.lines.length), at = bill ? bill.lines.findIndex((x, i) => !taken.has(i) && x.page === l.page && x.label === l.label && Number(x.amount) === Number(l.billed)) : -1;
    taken.add(at);
    const source = bill?.lines[at]?.box ? bill.lines[at] : null;
    const why = h('span.why', {}, nice(l.reason)), row = h('div.line', { class: 'line' + (cut ? ' cut' : '') });
    const press = quick => source && show(source.page, source.box, row, quick, true);
    row.append(h('button.name', { onclick: () => press(false), disabled: !source, title: source ? 'Show on the bill' : null }, l.label), why, h('span.num.was', {}, cut ? h('s', {}, money(l.billed)) : ''), h('span.num', {}, money(l.payable)));
    why.append(' ', clauseButton(row, l.clause) || '');
    if (canFix && at >= 0) why.append(' ', h('button.fix', { 'aria-label': `Correct ${l.label}`, onclick: () => fix({ line: { page: bill.file, number: at, label: l.label, amount: l.billed } }) }, 'Correct'));
    row.press = press;
    row.addEventListener('click', e => { if (!e.target.closest('button')) press(false); });
    return row;
  });
  const afterLines = r.steps.map(s => { const row = h('div.line.cut'), why = h('span.why', {}, 'On the whole claim '); why.append(clauseButton(row, s.clause) || ''); row.append(h('span.name', {}, s.reason), why, h('span'), h('span.num', {}, '−' + money(s.deducted))); return row; });

  // ---------- facts with every page that shows them ----------
  const core = r.policy ? { patient: r.policy.name, date_of_birth: r.policy.date_of_birth, sex: r.policy.sex } : {};
  const final = { patient: r.fields.patient_name, admission: r.fields.admission_date, discharge: r.fields.discharge_date, diagnosis: r.fields.diagnosis, policy: c.policy_number };
  const text = (name, v, p) => name === 'printed_total' ? money(v) : name === 'room_rate' ? money(v) : /^\d{4}-\d\d-\d\d$/.test(v) ? day(v) : name === 'sex' ? ({ M: 'Male', F: 'Female' })[v] || v : String(v);
  const note = name => { const x = r.work?.corrections.findLast(x => x.field === name); return x ? h('small', {}, `Corrected by ${x.officer}. It was ${/^\d{4}-\d\d-\d\d$/.test(x.old) ? day(x.old) : x.old || 'empty'}`) : null; };
  const facts = FIELDS.map(([name, label]) => {
    const on = r.pages.filter(p => p.fields[name] != null && p.fields[name] !== '' && (p.boxes[name] || ['room_rate', 'room_days', 'icd'].includes(name) && (p.boxes.room || p.boxes.diagnosis) || r.work?.corrections.some(x => x.page === p.file && x.field === name)));
    const main = final[name] ?? core[name] ?? on[0]?.fields[name];
    if (main == null || main === '') return canFix && ['admission', 'discharge', 'diagnosis', 'room_rate', 'printed_total'].includes(name) ? h('div.known', {}, h('dt', {}, label), h('dd', {}, h('b', {}, 'Not found'), h('span.from', {}, h('button.fix', { 'aria-label': `Add ${label.toLowerCase()}`, onclick: () => fix({ field: name, label, on: r.pages.filter(p => name === 'room_rate' || name === 'printed_total' ? p.kind === 'bill' : ['bill', 'discharge'].includes(p.kind)) }) }, 'Add it')))) : null;
    return h('div.known', {}, h('dt', {}, label), h('dd', {}, h('b', {}, text(name, main, on[0]), note(name)), h('span.from', {}, on.map(p => {
      const differs = name !== 'page_date' && same(p.fields[name]) !== same(main) && !(name === 'age' && Math.abs(p.fields[name] - main) <= 1);
      const b = h('button.source', { class: 'source' + (differs ? ' differs' : ''), onclick: () => show(p.file, p.boxes[name] || (name === 'icd' ? p.boxes.diagnosis : ['room_rate', 'room_days'].includes(name) ? p.boxes.room : null), b) }, KIND[p.kind], differs ? h('em', {}, text(name, p.fields[name], p)) : null);
      return b;
    }), core[name] != null ? h('span.source.fixed', {}, 'Core system') : null, canFix ? h('button.fix', { 'aria-label': `Correct ${label.toLowerCase()}`, onclick: () => fix({ field: name, label, on: on.length ? on : [] }) }, 'Correct') : null)));
  });

  // ---------- decision ----------
  const panel = h('section.decide', { 'aria-label': 'Decision' });
  const billed = r.fields.total_billed, proposedPay = zero ? 0 : r.payable_amount;
  const WORDS = { approve: `Approve ${money(proposedPay)}`, partial: `Approve ${money(proposedPay)} of ${money(billed)}`, query: 'Send a query', reject: state.me.role === 'supervisor' ? 'Reject the claim' : 'Recommend rejection' };
  let change = false;

  function refresh() {
    const left = c.to_check.length - checked.size;
    if (decided) return panel.replaceChildren(...outcome());
    if (change) return;
    panel.replaceChildren(
      h('div.sum', {}, h('span', {}, 'Proposal'), h('b', {}, WORDS[r.decision])),
      h('div.acts', {}, h('button', { onclick: () => { change = true; form(); } }, 'Change'),
        h('button.main', { disabled: left > 0, onclick: () => confirm({ decision: r.decision, payable: proposedPay }) }, left > 0 ? `${plural(left, 'warning')} to check` : WORDS[r.decision])));
  }

  function confirm(body) {
    const problem = h('p.problem', { role: 'alert' });
    const yes = h('button.main', {}, 'Yes, save the decision');
    yes.addEventListener('click', async () => {
      yes.disabled = true; yes.textContent = 'Saving';
      try { await api(`/claims/${number}/decision`, { round: c.round, checked: [...checked], ...body }); dialog.close(); await claimView(number, { every }); say('The decision is saved'); }
      catch (error) { problem.textContent = `${error.message} Your changes are still here.`; yes.disabled = false; yes.textContent = 'Try again'; }
    });
    const next = state.me.role !== 'supervisor' && (body.decision === 'reject' || body.decision !== 'query' && c.second_person) ? `${body.decision === 'reject' ? '' : c.second_person + '. '}A supervisor must confirm this. The core system is told only after that.`
      : body.decision === 'query' ? 'Nothing is paid until the query is answered. The time limit keeps running. You can print the letter in the next step.' : 'This goes to the core system.';
    const dialog = h('dialog.ask', { onclose: () => dialog.remove() }, h('h2', {}, { approve: `Approve ${money(body.payable)}?`, partial: `Approve ${money(body.payable)} of ${money(billed)}?`, query: 'Save this query?', reject: state.me.role === 'supervisor' ? 'Reject this claim?' : 'Recommend rejection?' }[body.decision]),
      h('p', {}, `${r.fields.patient_name || c.claim_id}. ${next}`), problem, h('div.acts', {}, h('button', { onclick: () => dialog.close() }, 'Go back'), yes));
    document.body.append(dialog); dialog.showModal(); yes.focus();
  }

  function form() {
    const problem = h('p.problem', { role: 'alert' });
    const choice = h('select', { id: 'd-what', onchange: fit }, ['approve', 'partial', 'query', 'reject'].map(d => h('option', { value: d, selected: d === r.decision }, d === 'approve' ? 'Approve the full amount' : d === 'partial' ? 'Approve a part' : d === 'query' ? 'Send a query' : WORDS.reject)));
    const amount = h('input', { id: 'd-pay', inputmode: 'numeric', value: String(proposedPay || r.payable_amount), oninput: fit });
    const why = h('select', { id: 'd-why' }, h('option', { value: '' }, 'Choose'), Object.entries(state.me.reasons).map(([k, v]) => h('option', { value: k }, v)));
    const clause = h('select', { id: 'd-clause' }, h('option', { value: '' }, 'None'), Object.entries(c.clauses).map(([k, v]) => h('option', { value: k }, `${k}  ${v.slice(0, 46)}…`)));
    const note = h('textarea', { id: 'd-note', rows: 2, maxlength: 1000 });
    const payBox = h('div', {}, h('label', { for: 'd-pay' }, 'Amount to pay'), amount), clauseBox = h('div', {}, h('label', { for: 'd-clause' }, 'Policy clause'), clause);
    const value = () => ['query', 'reject'].includes(choice.value) ? 0 : Number(amount.value.replace(/[₹,\s]/g, ''));
    function fit() { payBox.hidden = ['query', 'reject'].includes(choice.value); clauseBox.hidden = choice.value === 'query' || !(value() < proposedPay); }
    panel.replaceChildren(h('form.change', { onsubmit: e => {
      e.preventDefault(); problem.textContent = '';
      const left = c.to_check.length - checked.size, pay = value();
      if (!Number.isInteger(pay)) problem.textContent = 'Write the amount in whole rupees.';
      else if (left > 0) problem.textContent = `First check ${plural(left, 'warning')} above.`;
      else if (!why.value) problem.textContent = 'Choose a reason.';
      else if (note.value.trim().length < 10) problem.textContent = 'Explain the change in at least 10 characters.';
      else if (!clauseBox.hidden && !clause.value && Object.keys(c.clauses).length) problem.textContent = 'Add a policy clause. You cannot pay less without one.';
      else confirm({ decision: choice.value, payable: pay, reason_code: why.value, reason: note.value, clause: clauseBox.hidden ? '' : clause.value });
    } }, h('div.pair', {}, h('div', {}, h('label', { for: 'd-what' }, 'Decision'), choice), payBox), h('div.pair', {}, h('div', {}, h('label', { for: 'd-why' }, 'Reason'), why), clauseBox),
      h('label', { for: 'd-note' }, 'Explain the change'), note, problem, h('div.acts', {}, h('button', { type: 'button', onclick: () => { change = false; refresh(); } }, 'Keep the proposal'), h('button.main', {}, 'Continue'))));
    fit(); choice.focus();
  }

  function outcome() {
    const committee = decided.sent === 'committee', boss = state.me.role === 'supervisor';
    const stamp = h('div.stamp', { class: `stamp ${decided.decision}` }, h('b', {}, committee ? decided.decision === 'reject' ? 'Rejection recommended' : 'Payment recommended' : { approve: 'Approved', partial: 'Approved in part', reject: 'Rejected', query: 'Query sent' }[decided.decision]),
      h('span', {}, `${money(decided.payable)}, ${decided.officer}, ${clock(decided.at)}`));
    const sent = committee ? (decided.decision === 'reject' ? '' : c.second_person + '. ') + (boss ? 'Check it, then confirm or open the claim again.' : 'Waiting for a supervisor.') : decided.sent === 'confirmed' ? `The core system has it: ${decided.reference}`
      : decided.sent === 'problem' ? `Not sent: ${decided.problem}` : decided.tries ? 'The core system does not answer. We keep trying. You do not need to send it again.' : 'On its way to the core system.';
    const problem = h('p.problem', { role: 'alert' });
    const act = async (path, body) => { try { await api(`/claims/${number}/${path}`, { round: c.round, ...body }); await claimView(number, { every }); } catch (e) { problem.textContent = e.message; } };
    const again = () => { const why = h('input', { id: 'again', maxlength: 1000 }); panel.append(h('form.change', { onsubmit: e => { e.preventDefault(); act('reopen', { reason: why.value }); } }, h('label', { for: 'again' }, 'Why do you open it again?'), why, h('button', {}, 'Open the claim again'))); why.focus(); };
    const next = shown().find(x => x.number !== number && x.status === 'ready' && !x.final);
    return [stamp, h('p.sent', {}, sent), decided.reason ? h('p.small', {}, `${state.me.reasons[decided.reason_code] || ''}: ${decided.reason}`) : null, problem,
      h('div.acts', {}, boss && decided.sent !== 'waiting' ? h('button', { onclick: again }, 'Open again') : null, decided.sent === 'problem' ? h('button', { onclick: () => act('resend', {}) }, 'Send again') : null,
        committee ? null : h('button', { onclick: () => turn('letter') }, 'Letter'), decided.decision === 'query' && r.work && decided.sent !== 'waiting' ? h('button.main', { onclick: () => addReply(c, number, fresh) }, 'Add the reply') : null, committee && boss ? h('button.main', { onclick: () => act('confirm', {}) }, decided.decision === 'reject' ? 'Confirm the rejection' : 'Confirm the payment') : null,
        next && !(committee && boss) ? h('a.button', { class: decided.decision === 'query' ? 'button' : 'button main', href: `#/claim/${next.number}` }, 'Next claim') : h('a.button', { href: '#/claims' }, 'Back to the list'))].filter(Boolean);
  }

  // ---------- the page ----------
  const named = f => f === 'line' ? 'Bill line' : { network: 'Network hospital', claim_type: 'Claim type' }[f] || FIELDS.find(x => x[0] === f)?.[1] || f;
  const history = h('details.history', {}, h('summary', {}, `History, ${plural(c.events.length, 'record')}`), c.events.map(e => h('div.entry', {}, h('time', {}, clock(e.at)), h('span', {}, h('b', {}, e.action[0].toUpperCase() + e.action.slice(1)), h('small', {}, [e.actor, e.action === 'value corrected' && `${named(e.detail.field)}: ${e.detail.old || 'empty'} is now ${e.detail.new || 'empty'}. ${e.detail.reason}`, e.detail.reason_code && `${state.me.reasons[e.detail.reason_code]}: ${e.detail.reason}`].filter(Boolean).join('. '))), h('code', {}, e.hash))),
    r.versions ? h('p.small', {}, 'Rules used: ' + Object.entries(r.versions).map(([k, v]) => `${k.replace('_', ' ')} ${v}`).join(', ')) : null);
  const talk = askView(c, number, { show: (file, box, el) => show(file, box, el, false, true), quote: planName(r.policy?.plan) });
  const review = h('div.review'), letter = letterView(c, number), views = { review, letter: letter.el, ask: talk.el };
  const tabsOf = [['review', 'Review'], ['letter', 'Letter'], ['ask', 'Ask the assistant']].map(([k, name]) => h('button', { 'data-view': k, onclick: () => turn(k) }, name));
  function turn(k) {
    for (const [name, el] of Object.entries(views)) el.hidden = name !== k;
    tabsOf.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === k)));
    if (k === 'ask') talk.open();
    if (k === 'letter') letter.open();
  }
  frame('', h('div.head.of-claim', {}, h('div', {}, h('a.back', { href: '#/claims' }, 'Claims'), h('h1', {}, r.fields.patient_name || c.claim_id),
      h('p.lead', {}, [c.claim_id, r.policy && `${planName(r.policy.plan)}, sum insured ${money(r.policy.sum_insured)}`, r.fields.admission_date && `${day(r.fields.admission_date)} to ${day(r.fields.discharge_date)}`].filter(Boolean).join('. ')))),
    h('div.verdict', {}, h('div', {}, h('span', {}, 'Billed'), h('b', {}, money(billed))), h('div', {}, h('span', {}, 'Not payable'), h('b', {}, money(billed - (r.payable_amount || 0)))), h('div.pay', {}, h('span', {}, zero && r.decision === 'query' ? 'Payable if the query is resolved' : 'To pay'), h('b', {}, money(r.payable_amount)))),
    h('div.tabs.views', {}, tabsOf), review, letter.el, talk.el, panel);
  const type = { daycare: 'Day care', inpatient: 'Hospital stay' }[r.claim_type], chosen = r.work && r.work.facts.claim_type !== 'hospitalisation';
  const whose = r.work?.facts.network_from, remembered = whose && whose !== 'this claim' ? `Answered before for this hospital by ${whose}` : null;
  review.append(...[
    r.reason ? h('section', {}, h('h2', {}, 'Why this proposal'), h('p.reason', {}, nice(r.reason))) : null,
    warnings.length ? h('section', {}, h('h2', {}, warnings.length === 1 ? 'Check one thing first' : `Check ${warnings.length} things first`), h('ul.warnings', {}, warnings)) : null,
    h('section', {}, h('h2', {}, 'Bill'), h('p.small', {}, 'Choose a line to see it on the paper.'), h('div.bill', {}, lines, afterLines, h('div.line.total', {}, h('span.name', {}, 'To pay'), h('span'), h('span'), h('span.num', {}, money(r.payable_amount)))), canFix && r.pages.some(p => p.kind === 'bill') ? h('button.fix.add', { onclick: () => fix({ newLine: (r.pages.find(p => p.kind === 'bill' && p.lines.length) || r.pages.find(p => p.kind === 'bill')).file }) }, 'Add a line that was missed') : null),
    h('section', {}, h('h2', {}, 'What the pages say'), h('dl.knowns', {}, facts)),
    r.work ? h('section', {}, h('h2', {}, 'Papers and facts'), h('dl.knowns', {},
      h('div.known', {}, h('dt', {}, 'Papers'), h('dd', {}, h('b', {}, r.missing.length ? r.missing.map(m => `${KIND[m.kind]} ${m.sure ? 'is missing' : 'is not here'}`).join('. ') : 'All papers of clause 7.1 are here'), h('span.from', {}, decided ? null : h('button.fix', { onclick: () => addReply(c, number, fresh) }, 'Add pages')))),
      [['network', 'Network hospital', { true: 'Yes', false: 'No' }[r.work.facts.network] || 'Not known', remembered], ['claim_type', 'Claim type', type || state.me.claim_types[r.work.facts.claim_type], type && (chosen ? 'Chosen by a person' : 'Found from the pages')]].map(([f, label, v, from]) =>
        h('div.known', {}, h('dt', {}, label), h('dd', {}, h('b', {}, v, from ? h('small', {}, from) : null), h('span.from', {}, canFix ? h('button.fix', { 'aria-label': `Correct ${label.toLowerCase()}`, onclick: () => fix({ field: f, label, on: [] }) }, 'Correct') : null)))))) : null,
    hints.length ? h('section', {}, h('h2', {}, 'Good to know'), h('ul.hints', {}, hints.map(s => h('li', {}, nice(s.message), ' ', s.files.filter(f => pages.has(f)).slice(0, 2).map(f => { const b = h('button.source', { onclick: () => show(f, boxFor(s, pages.get(f)), b) }, KIND[pages.get(f).kind]); return b; }))))) : null,
    history].filter(Boolean));
  turn('review');
  refresh();

  if (decided?.sent === 'waiting') every(2500, async () => { const fresh = await api(`/claims/${number}`); if (fresh.decision?.sent !== decided.sent || fresh.decision?.tries !== decided.tries) { Object.assign(decided, fresh.decision); refresh(); } });
  onKeys(e => {
    if (typing(e)) return;
    const rows = lines.filter(l => !l.querySelector('.name').disabled), i = rows.indexOf(current);
    if (e.key === 'j' || e.key === 'k') { e.preventDefault(); const row = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === 'j' ? 1 : -1)))]; if (row) { row.scrollIntoView({ block: 'nearest' }); row.press(true); } }
    if (e.key === 'Escape') spread();
    if (e.key === 'a') { e.preventDefault(); turn('ask'); }
    if (e.key === 'r') turn('review');
    if (e.key === 'l') turn('letter');
    if (/^[1-9]$/.test(e.key) && r.pages[e.key - 1]) show(r.pages[e.key - 1].file, null, null, true);
    if (e.key === 'n') { const next = shown().find(x => x.number !== number && x.status === 'ready' && !x.final); if (next) location.hash = `#/claim/${next.number}`; }
  });
}

// How much the paper was turned in the scanner: the middle value of all text boxes on the page.
function tilt(p) {
  const all = [...Object.values(p.boxes), ...p.lines.map(l => l.box)].filter(b => b?.length === 4).map(b => Math.atan2(b[1][1] - b[0][1], b[1][0] - b[0][0])).sort((a, b) => a - b);
  return all[all.length >> 1] || 0;
}


// ---------- the claim is still being read ----------
function waiting(c, number, every) {
  const title = h('h1', {}, c.claim_id), lead = h('p.lead'), steps = h('ol.stages'), begun = new Date(c.received_at);
  const NAMES = [[/queue|^$/, 'Waiting in the queue'], [/files/, 'Getting the files'], [/reading page/, 'Reading the pages'], [/core/, 'Asking the core system'], [/check|again/, 'Checking and calculating']];
  frame('', h('div.head', {}, h('div', {}, h('a.back', { href: '#/claims' }, 'Claims'), title, h('p.lead', {}, `Policy ${c.policy_number}`), lead)), steps,
    h('p.small', {}, 'You can leave or close this page. The work goes on, and the claim stays in the list of claims.'),
    h('div.acts.left', {}, h('a.button.main', { href: '#/new' }, 'Add another claim'), h('a.button', { href: '#/claims' }, 'See all claims')));
  bench.top(h('b', {}, c.claim_id), h('span', {}, 'Reading')); bench.foot(); bench.onpick = null;
  let count = -1;
  function draw() {
    if (c.status === 'failed') { lead.textContent = 'This claim could not be processed after three tries. Check the files and add the claim again.'; steps.replaceChildren(); return; }
    const at = c.status === 'queued' ? 0 : Math.max(1, NAMES.findIndex(([t]) => c.step && t.test(c.step)));
    lead.textContent = `${c.step ? c.step[0].toUpperCase() + c.step.slice(1) : c.status === 'queued' ? place(c.ahead) : NAMES[at][1]}. ${span((Date.now() - begun) / 1000)} so far.`;
    steps.replaceChildren(...NAMES.map(([, name], i) => h('li', { class: i < at ? 'done' : i === at ? 'now' : '' }, name)));
    const m = /page (\d+) of (\d+)/.exec(c.step || ''), n = m ? Number(m[2]) : 0;
    if (m && (count !== n || true)) { bench.set(Array.from({ length: n }, (_, i) => ({ key: 'blank' + i, label: `Page ${i + 1}`, now: i === m[1] - 1, draw: count === n ? null : h('div.sample.blank') })), { enter: count !== n }); count = n; bench.lift('blank' + (m[1] - 1)); }
  }
  bench.set([]); draw();
  every(900, async () => { try { c = await api(`/claims/${number}`); } catch { return; } if (c.status === 'ready') { state.leave.splice(0).forEach(f => f()); await claimView(number, { every }); } else draw(); });
}
