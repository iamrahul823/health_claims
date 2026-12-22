// Questions about one claim. Every answer shows the real lines it came from, and a line opens its place on the paper.
import { h, api, clock, span, say } from './lib.js';
import { state } from './app.js';

const kinds = s => s.kind === 'clause' ? `Policy clause ${s.clause}` : s.kind === 'page' ? s.title : 'Our calculation';

export function askView(c, number, { show, quote }) {
  const r = c.result, cut = r.lines.find(l => Number(l.payable) !== Number(l.billed) && Number(l.payable) > 0) || r.lines.find(l => Number(l.payable) !== Number(l.billed));
  const ideas = [r.signals.some(s => s.level === 'red') ? 'Is there a problem with this claim?' : 'Do all pages show the same patient?', cut && `Why was "${cut.label}" cut?`, 'Which medicines were prescribed?', 'What is the diagnosis and the treatment?'].filter(Boolean);
  const talk = h('ol.talk', {}, c.questions.map(entry)), problem = h('p.problem', { role: 'alert' });
  const field = h('textarea', { id: 'question', rows: 2, maxlength: 400, placeholder: 'For example: why was the nursing charge cut?', onkeydown: e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(field.value); } } });
  const button = h('button.main', {}, 'Ask');
  const off = !state.me.assistant;
  const el = h('section.asking', { hidden: true },
    h('p.small', {}, off ? 'The assistant is not installed on this server.' : 'The assistant reads only this claim and its policy. It cannot change an amount or a decision. It can be wrong, so look at the lines under each answer.'),
    talk, off ? null : h('div.ideas', {}, ideas.map(q => h('button', { onclick: () => send(q) }, q))),
    off ? null : h('form.question', { onsubmit: e => { e.preventDefault(); send(field.value); } }, h('label', { for: 'question' }, 'Your question, in English or Hindi'), field, button), problem);
  let busy = false;

  function entry(q) {
    const lines = q.sources.map(s => {
      if (s.kind === 'page') { const b = h('button.proof', { onclick: () => show(s.page, s.box, b) }, h('small', {}, kinds(s)), h('span', {}, s.text)); return b; }
      return h('div.proof', { class: `proof from-${s.kind}` }, h('small', {}, kinds(s) + (s.kind === 'clause' ? `, ${quote}` : '')), h('span', {}, s.text));
    });
    return h('li.turn', {}, h('p.asked', {}, q.question), h('p.answer', { class: 'answer' + (q.found ? '' : ' none') }, q.answer),
      lines.length ? h('div.proofs', {}, h('span.small', {}, q.found ? 'It is based on:' : 'The closest lines:'), lines) : null, h('p.small', {}, `${q.officer}, ${clock(q.at)}, answered in ${span(q.seconds)}`));
  }

  async function send(text) {
    text = text.trim();
    if (busy || text.length < 3) { if (!busy) field.focus(); return; }
    busy = true; button.disabled = true; problem.textContent = '';
    const begun = Date.now(), note = h('span'), wait = h('li.turn', {}, h('p.asked', {}, text), h('p.thinking', {}, note));
    const tell = () => { const s = Math.round((Date.now() - begun) / 1000); note.textContent = s < 6 ? 'Reading the claim' : `Reading the claim, ${s} s. The first question takes longer, because the model must load.`; };
    tell(); const clockwork = setInterval(tell, 1000);
    talk.append(wait); wait.scrollIntoView({ block: 'nearest' });
    try {
      const answer = await api(`/claims/${number}/ask`, { question: text });
      const done = entry(answer);
      wait.replaceWith(done); done.scrollIntoView({ block: 'nearest' }); say(answer.answer);
      if (field.value.trim() === text) field.value = '';
    } catch (error) { wait.remove(); field.value = text; problem.textContent = error.message; }
    finally { clearInterval(clockwork); busy = false; button.disabled = false; }
  }
  let warm = false;
  return { el, send, open: () => { if (!off && !warm) { warm = true; api(`/claims/${number}/ask/prepare`, {}).catch(() => {}); } if (!off) field.focus({ preventScroll: true }); talk.lastElementChild?.scrollIntoView({ block: 'nearest' }); } };
}
