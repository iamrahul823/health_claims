// Two small windows: correct a value that was read wrongly, and add the hospital's reply.
import { h, api, KIND, plural, say } from './lib.js';

const DATES = ['admission', 'discharge', 'page_date', 'date_of_birth'];

function dialog(title, content, action, run) {
  const problem = h('p.problem', { role: 'alert' }), yes = h('button.main', {}, action);
  const box = h('dialog.ask', { onclose: () => box.remove() }, h('form', { onsubmit: async e => {
    e.preventDefault(); problem.textContent = ''; yes.disabled = true;
    try { await run(); box.close(); } catch (error) { problem.textContent = error.message; yes.disabled = false; }
  } }, h('h2', {}, title), content, problem, h('div.acts', {}, h('button', { type: 'button', onclick: () => box.close() }, 'Go back'), yes)));
  document.body.append(box); box.showModal();
  return box;
}

// what: { field, label, on: pages that show it }, or { line: {page, number, label, amount} }, or { newLine: page }
export function correct(c, number, me, what, after, look) {
  const pages = c.result.pages, reason = h('input', { id: 'c-why', required: true, minlength: 5, maxlength: 500, placeholder: 'For example: the page shows 47' });
  let send, fields;
  if (what.line || what.newLine) {
    const l = what.line || { page: what.newLine, number: null, label: '', amount: '' };
    const name = h('input', { id: 'c-name', value: l.label, maxlength: 120 }), amount = h('input', { id: 'c-value', inputmode: 'decimal', value: String(l.amount) });
    fields = [h('label', { for: 'c-name' }, 'Name of the bill line'), name, h('label', { for: 'c-value' }, 'Amount'), amount,
      what.line ? h('p.small', {}, 'Leave both empty to remove a line that is not on the paper.') : null];
    look(l.page, 'line', l.number);
    send = () => ({ page: l.page, field: 'line', line: l.number, label: name.value, value: amount.value });
  } else {
    const f = what.field, facts = f === 'network' || f === 'claim_type';
    const page = h('select', { id: 'c-page', onchange: () => { fill(); look(page.value, f); } }, (what.on.length ? what.on : pages).map(p => h('option', { value: p.file }, `${KIND[p.kind] || p.kind} (${p.file})`)));
    const list = { sex: [['', 'Not on the page'], ['F', 'Female'], ['M', 'Male']], network: [['', 'Not known'], ['yes', 'Yes'], ['no', 'No']], claim_type: Object.entries(me.claim_types) }[f];
    const value = list ? h('select', { id: 'c-value' }, list.map(([k, v]) => h('option', { value: k }, v))) : h('input', { id: 'c-value', type: DATES.includes(f) ? 'date' : 'text', maxlength: 200 });
    const fill = () => { value.value = facts ? { true: 'yes', false: 'no', null: '' }[String(c.result.work.facts[f])] ?? c.result.work.facts[f] : pages.find(p => p.file === page.value)?.fields[f] ?? ''; };
    fill();
    if (!facts) look(page.value, f);
    fields = [facts ? null : [h('label', { for: 'c-page' }, 'Page'), page], h('label', { for: 'c-value' }, what.label), value];
    send = () => ({ page: facts ? '' : page.value, field: f, value: value.value });
  }
  const box = dialog('Correct what was read', [h('p.small', {}, 'Write what the paper shows. The claim is calculated again at once, and your name stays with the change.'), fields, h('label', { for: 'c-why' }, 'Why?'), reason], 'Save and calculate again',
    async () => { await api(`/claims/${number}/correct`, { round: c.round, reason: reason.value, ...send() }); await after(); say('The claim is calculated again'); });
  box.classList.add('beside'); // the paper stays visible on the left
  box.querySelector('#c-value').focus();
}

export function addReply(c, number, after) {
  const files = h('input', { id: 'r-files', type: 'file', multiple: true, required: true, accept: '.pdf,.jpg,.jpeg,.png', onchange: () => { count.textContent = files.files.length ? plural(files.files.length, 'file') + ' chosen' : ''; } }), count = h('p.small');
  dialog('Add new pages', [h('p.small', {}, 'The new pages join this claim. The pages that were read before are not read again, and everything is checked and calculated again.'), h('label', { for: 'r-files' }, 'Files from the hospital or the patient'), files, count], 'Read the new pages',
    async () => { const form = new FormData(); form.append('round', c.round); for (const f of files.files) form.append('files', f); await api(`/claims/${number}/reply`, form); await after(); });
}
