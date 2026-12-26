// Small helpers. Text from pages, files and people is always added as text, never as HTML.

export function h(tag, props = {}, ...children) {
  const [name, ...classes] = tag.split('.');
  const el = document.createElement(name || 'div');
  if (classes.length) el.className = classes.join(' ');
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...children.flat(9).filter(c => c != null && c !== false));
  return el;
}

let csrf = '';
export const setSecret = value => { csrf = value || ''; };

export class Problem extends Error { constructor(message, status) { super(message); this.status = status; } }

export async function api(path, body) {
  const options = { headers: {}, cache: 'no-store' };
  if (body !== undefined) {
    options.method = 'POST';
    options.headers['X-CSRF-Token'] = csrf;
    if (body instanceof FormData) options.body = body;
    else { options.body = JSON.stringify(body); options.headers['Content-Type'] = 'application/json'; }
  }
  let reply;
  try { reply = await fetch('/api' + path, options); }
  catch { throw new Problem('The server did not answer. Check the connection and try again.', 0); }
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) {
    const text = typeof data.detail === 'string' ? data.detail : 'The server did not accept this. Check the fields.';
    if (reply.status === 401 && path !== '/login') dispatchEvent(new CustomEvent('login-needed'));
    throw new Problem(text, reply.status);
  }
  return data;
}

const pictures = new Map(); // page images stay in memory only, and only the last 120
export function picture(number, file, size) {
  const key = `${number}/${file}/${size}`;
  if (!pictures.has(key)) {
    const job = fetch(`/api/claims/${number}/pages/${encodeURIComponent(file)}?size=${size}`, { cache: 'no-store' })
      .then(r => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then(b => URL.createObjectURL(b));
    job.catch(() => pictures.delete(key));
    pictures.set(key, job);
    if (pictures.size > 120) {
      const [old, gone] = pictures.entries().next().value;
      pictures.delete(old);
      gone.then(URL.revokeObjectURL, () => {});
    }
  }
  return pictures.get(key);
}
export function forgetPictures() { for (const job of pictures.values()) job.then(URL.revokeObjectURL, () => {}); pictures.clear(); }

const rupee = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
export const money = v => v == null || v === '' ? '' : '₹' + rupee.format(Number(v)).replace(/(\.\d)$/, '$10');
export const day = v => v ? new Date(v.length === 10 ? v + 'T00:00:00' : v).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '';
export const clock = v => new Date(v).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
export function span(seconds) {
  if (seconds == null) return '';
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h`;
  return `${Math.floor(seconds / 86400)} days`;
}
export const planName = p => ({ SMART: 'Smart Health', FAMILY: 'Family Floater', SENIOR: 'Senior Care' })[p] || 'Unknown plan';
export const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
export const KIND = { bill: 'Hospital bill', bill_continued: 'Bill, next page', bill_part: 'Separate bill, already in the main bill', discharge: 'Discharge summary', id: 'Member ID card', prescription: 'Prescription', lab: 'Lab report', other: 'Other page' };
export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.classList.contains('calm');
export const say = text => { document.querySelector('#say').textContent = text; };
