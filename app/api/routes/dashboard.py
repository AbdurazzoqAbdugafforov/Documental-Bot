"""Built-in Web Admin Dashboard served by FastAPI."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["Admin Dashboard"])

_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>DocuAI Admin Panel</title>
  <style>
    :root { --bg: #0f172a; --card: #1e293b; --text: #f8fafc; --muted: #94a3b8; --accent: #38bdf8; --danger: #f87171; --ok: #4ade80; }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding: 24px; }
    .container { max-width: 1200px; margin: 0 auto; }
    header { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 24px; }
    h1 { margin: 0; font-size: 1.6rem; }
    .auth-bar { display: flex; gap: 8px; }
    input, select, textarea, button { background: #0b1220; color: var(--text); border: 1px solid #334155; border-radius: 8px; padding: 8px 12px; font-size: 0.9rem; }
    button { background: var(--accent); color: #0f172a; font-weight: 600; cursor: pointer; border: none; }
    button.danger { background: var(--danger); color: #0f172a; }
    button.secondary { background: #334155; color: var(--text); }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 14px; margin-bottom: 24px; }
    .card { background: var(--card); border-radius: 12px; padding: 16px; border: 1px solid #334155; }
    .stat-label { color: var(--muted); font-size: 0.8rem; text-transform: uppercase; }
    .stat-val { font-size: 1.8rem; font-weight: 700; margin-top: 6px; }
    .section { margin-bottom: 24px; }
    table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 0.88rem; }
    th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid #334155; }
    th { color: var(--muted); font-weight: 600; }
    .badge { padding: 3px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }
    .badge.ok { background: rgba(74,222,128,0.18); color: var(--ok); }
    .badge.err { background: rgba(248,113,113,0.18); color: var(--danger); }
    .row-actions { display: flex; gap: 6px; flex-wrap: wrap; }
    .msg { margin-top: 8px; color: var(--accent); font-size: 0.9rem; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>🛡️ DocuAI Admin Panel</h1>
      <div class="auth-bar">
        <input id="apiKey" type="password" placeholder="Admin API Key" />
        <button onclick="loadAll()">Connect & Refresh</button>
      </div>
    </header>

    <div id="statusMsg" class="msg"></div>

    <div class="grid" id="statsGrid"></div>

    <div class="card section">
      <h2>👥 Users Management</h2>
      <div class="auth-bar">
        <input id="userSearch" placeholder="Search by username, name, or Telegram ID..." style="flex:1" />
        <button onclick="loadUsers()">Search</button>
      </div>
      <table>
        <thead>
          <tr><th>Telegram ID</th><th>User</th><th>Lang</th><th>Plan</th><th>Status</th><th>Actions</th></tr>
        </thead>
        <tbody id="usersBody"></tbody>
      </table>
    </div>

    <div class="card section">
      <h2>💎 Subscription Plans & Limits</h2>
      <table>
        <thead>
          <tr><th>Plan</th><th>Price / mo</th><th>Daily AI</th><th>Daily Docs</th><th>Max File (MB)</th><th>Max Pages</th><th>Save</th></tr>
        </thead>
        <tbody id="plansBody"></tbody>
      </table>
    </div>

    <div class="card section">
      <h2>📢 Create Announcement</h2>
      <div style="display:grid; gap:8px; max-width:600px;">
        <input id="annTitle" placeholder="Title" />
        <textarea id="annMsg" rows="3" placeholder="Announcement message..."></textarea>
        <button onclick="createAnnouncement()">Save Announcement</button>
      </div>
    </div>

    <div class="card section">
      <h2>⚠️ Recent Errors & System Health</h2>
      <pre id="healthBox" style="background:#0b1220;padding:12px;border-radius:8px;overflow:auto;"></pre>
      <table>
        <thead><tr><th>Time</th><th>Service</th><th>Error</th></tr></thead>
        <tbody id="errorsBody"></tbody>
      </table>
    </div>
  </div>

<script>
  const keyInput = document.getElementById('apiKey');
  keyInput.value = sessionStorage.getItem('docuai_admin_key') || '';
  try { localStorage.removeItem('docuai_admin_key'); } catch (e) {}
  const PLANS = ['FREE', 'PRO'];
  function esc(v) {
    return String(v ?? '').replace(/[&<>"'`]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','`':'&#96;'}[c]));
  }
  function safeId(v) { return /^[0-9a-fA-F-]{36}$/.test(String(v)) ? String(v) : ''; }
  function safePlan(v) { return PLANS.includes(v) ? v : ''; }

  async function api(path, options = {}) {
    const key = keyInput.value.trim();
    sessionStorage.setItem('docuai_admin_key', key);
    const headers = { 'X-Admin-Key': key, 'Content-Type': 'application/json', ...(options.headers || {}) };
    const res = await fetch(path, { ...options, headers });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  function setMsg(text) { document.getElementById('statusMsg').textContent = text; }

  async function loadAll() {
    try {
      setMsg('Loading...');
      await Promise.all([loadStats(), loadUsers(), loadPlans(), loadHealthAndErrors()]);
      setMsg('✅ Dashboard synced.');
    } catch (e) { setMsg('❌ ' + e.message); }
  }

  async function loadStats() {
    const s = await api('/api/admin/stats');
    const items = [
      ['Total Users', s.total_users],
      ['Active (24h)', s.active_users_24h],
      ['New Today', s.daily_registrations],
      ['Processed Files', s.total_processed_files],
      ['AI Requests', s.total_ai_requests],
      ['Errors (24h)', s.errors_last_24h],
    ];
    document.getElementById('statsGrid').innerHTML = items.map(([l, v]) =>
      `<div class="card"><div class="stat-label">${esc(l)}</div><div class="stat-val">${esc(v)}</div></div>`
    ).join('');
  }

  async function loadUsers() {
    const q = encodeURIComponent(document.getElementById('userSearch').value.trim());
    const users = await api('/api/admin/users?q=' + q);
    document.getElementById('usersBody').innerHTML = users.map(u => { const id = safeId(u.id); const blocked = u.is_blocked === true; return `
      <tr>
        <td>${esc(u.telegram_id)}</td>
        <td>${esc(u.display_name)}</td>
        <td>${esc(u.language)}</td>
        <td>
          <select onchange="changePlan('${id}', this.value)">
            ${PLANS.map(p => `<option value="${p}" ${u.plan===p?'selected':''}>${p}</option>`).join('')}
          </select>
        </td>
        <td><span class="badge ${blocked?'err':'ok'}">${blocked?'Blocked':'Active'}</span></td>
        <td class="row-actions">
          <button class="${blocked?'secondary':'danger'}" onclick="toggleBlock('${id}', ${blocked})">
            ${blocked?'Unblock':'Block'}
          </button>
        </td>
      </tr>`; }).join('');
  }

  async function toggleBlock(id, isBlocked) {
    await api(`/api/admin/users/${id}/${isBlocked ? 'unblock' : 'block'}`, { method: 'POST' });
    await loadUsers();
  }

  async function changePlan(id, planCode) {
    await api(`/api/admin/users/${id}/plan`, { method: 'POST', body: JSON.stringify({ plan_code: planCode }) });
    setMsg(`✅ Updated plan to ${planCode}`);
    await loadStats();
  }

  async function loadPlans() {
    const plans = await api('/api/admin/plans');
    document.getElementById('plansBody').innerHTML = plans.filter(p => safePlan(p.code)).map(p => {
      const priceHtml = p.discount_percent > 0
        ? `<s>$${Number(p.original_price_monthly_usd).toFixed(2)}</s> <b>$${Number(p.price_monthly_usd).toFixed(2)}</b> <span class="badge ok">-${Number(p.discount_percent)}%</span>`
        : `<b>$${Number(p.price_monthly_usd).toFixed(2)}</b>`;
      return `
      <tr>
        <td><b>${p.code}</b></td>
        <td>${priceHtml}</td>
        <td><input id="ai_${p.code}" type="number" value="${Number(p.daily_ai_limit)}" style="width:85px" /></td>
        <td><input id="doc_${p.code}" type="number" value="${Number(p.daily_doc_limit)}" style="width:85px" /></td>
        <td><input id="mb_${p.code}" type="number" value="${Number(p.max_file_size_mb)}" style="width:85px" /></td>
        <td><input id="pg_${p.code}" type="number" value="${Number(p.max_pages_per_doc)}" style="width:85px" /></td>
        <td><button onclick="savePlan('${p.code}')">Save</button></td>
      </tr>`;
    }).join('');
  }

  async function savePlan(code) {
    await api(`/api/admin/plans/${code}`, {
      method: 'PATCH',
      body: JSON.stringify({
        daily_ai_limit: Number(document.getElementById('ai_' + code).value),
        daily_doc_limit: Number(document.getElementById('doc_' + code).value),
        max_file_size_mb: Number(document.getElementById('mb_' + code).value),
        max_pages_per_doc: Number(document.getElementById('pg_' + code).value),
      }),
    });
    setMsg(`✅ Saved limits for ${code}`);
  }

  async function createAnnouncement() {
    const title = document.getElementById('annTitle').value.trim();
    const message = document.getElementById('annMsg').value.trim();
    if (!title || !message) return;
    await api('/api/admin/announcements', { method: 'POST', body: JSON.stringify({ title, message }) });
    document.getElementById('annTitle').value = '';
    document.getElementById('annMsg').value = '';
    setMsg('✅ Announcement saved.');
  }

  async function loadHealthAndErrors() {
    const h = await api('/api/admin/health');
    document.getElementById('healthBox').textContent = JSON.stringify(h, null, 2);
    const errs = await api('/api/admin/errors?limit=15');
    document.getElementById('errorsBody').innerHTML = errs.map(e =>
      `<tr><td>${esc(e.created_at)}</td><td>${esc(e.service_name)}</td><td>${esc(e.error_message)}</td></tr>`
    ).join('') || '<tr><td colspan="3">No recent errors 🎉</td></tr>';
  }
</script>
</body>
</html>
"""


_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


@router.get("/admin", response_class=HTMLResponse)
async def admin_dashboard() -> HTMLResponse:
    return HTMLResponse(
        content=_DASHBOARD_HTML,
        headers={"Content-Security-Policy": _CSP, "Cache-Control": "no-store"},
    )
