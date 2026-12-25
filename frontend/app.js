window.__errors = [];
function reportErr(msg) {
  window.__errors.push(String(msg));
  var el = document.getElementById('errbox');
  if (el) { el.classList.remove('hidden'); el.textContent = 'Lỗi trang: ' + window.__errors.join(' | '); }
}
window.addEventListener('error', function (e) { reportErr(e.message || e.error || 'script error'); });
window.addEventListener('unhandledrejection', function (e) {
  var r = e.reason;
  reportErr(r && r.message ? r.message : r);
});
function apiHeaders(extra) {
  var h = Object.assign({}, extra || {});
  var meta = document.querySelector('meta[name="api-key"]');
  if (meta && meta.content) h['X-Api-Key'] = meta.content;
  return h;
}
async function apiGet(url) {
  const r = await fetch(url, { headers: apiHeaders() });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
  return data;
}
async function apiPost(url, body) {
  const r = await fetch(url, { method: 'POST', headers: apiHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
  return data;
}
function esc(v) {
  return String(v === null || v === undefined ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
function fmtTime(iso) {
  if (!iso) return '—';
  var d = new Date(iso);
  if (isNaN(d.getTime())) return esc(iso);
  return d.toLocaleString('vi-VN', { hour12: false, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
function shortHash(h) {
  if (!h) return '—';
  h = String(h);
  return h.length > 20 ? h.slice(0, 10) + '…' + h.slice(-6) : h;
}
function bizStepLabel(s) {
  var map = { commissioning: 'Đóng gói ban đầu', packing: 'Đóng thùng', shipping: 'Xuất kho',
    receiving: 'Nhập kho', unpacking: 'Mở thùng', dispensing: 'Bán hàng', destroying: 'Tiêu hủy',
    aggression: 'Gộp thùng', disaggregation: 'Tách thùng' };
  return map[s] || s || '—';
}
