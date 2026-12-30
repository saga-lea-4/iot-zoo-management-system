/* Shared by every signed-in page: helpers, theme switch, tooltip, snackbar. */
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function icon(name) { return '<svg class="ico" aria-hidden="true"><use href="#i-' + name + '"/></svg>'; }

/* ---------- theme (applied at once so the page does not flash) ---------- */
function currentTheme() {
  return document.documentElement.getAttribute('data-theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
}
function applyTheme(t) {
  if (t) document.documentElement.setAttribute('data-theme', t); else document.documentElement.removeAttribute('data-theme');
  const dark = currentTheme() === 'dark';
  $$('[data-theme-label]').forEach(el => { el.textContent = dark ? 'Light theme' : 'Dark theme'; });
  if (typeof onTheme === 'function') onTheme();
}
function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  try { localStorage.setItem('zoo-theme', next); } catch (e) { /* storage may be blocked */ }
  applyTheme(next);
}
try { const saved = localStorage.getItem('zoo-theme'); if (saved) document.documentElement.setAttribute('data-theme', saved); } catch (e) { /* ignore */ }
document.addEventListener('DOMContentLoaded', () => {
  $$('[data-theme-toggle]').forEach(b => b.addEventListener('click', toggleTheme));
  $$('[data-theme-label]').forEach(el => { el.textContent = currentTheme() === 'dark' ? 'Light theme' : 'Dark theme'; });
});

/* ---------- messages and requests ---------- */
function snack(html, ms) {
  const el = $('#snack'); el.innerHTML = html; el.style.display = 'block';
  clearTimeout(snack.t); snack.t = setTimeout(() => { el.style.display = 'none'; }, ms || 6000);
}
async function api(url, opts) {
  const r = await fetch(url, opts);
  if (r.status === 401) { location = '/login'; throw new Error('login'); }
  let body = null;
  try { body = await r.json(); } catch (e) { /* not JSON, e.g. a server error page */ }
  if (!r.ok) throw new Error((body && body.error) || ('Server error ' + r.status));
  return body;
}
function sendJson(method, url, data) {
  return api(url, {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data || {})});
}
function post(url, data) { return sendJson('POST', url, data); }

/* ---------- tooltip: one element, always filled with textContent ---------- */
function showTip(ev, value, label) {
  const t = $('#tip');
  t.textContent = '';
  const b = document.createElement('b'); b.textContent = value;
  const s = document.createElement('span'); s.textContent = label;
  t.append(b, s);
  t.style.display = 'block';
  const r = ev.currentTarget.getBoundingClientRect();
  const x = ev.clientX || (r.left + r.width / 2), y = ev.clientY || r.top;
  const w = t.offsetWidth;
  t.style.left = Math.max(8, Math.min(innerWidth - w - 8, x - w / 2)) + 'px';
  t.style.top = Math.max(8, y - t.offsetHeight - 14) + 'px';
}
function hideTip() { $('#tip').style.display = 'none'; }
