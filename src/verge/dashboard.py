"""Status dashboard — single HTML page showing platform health and analytics.

Served at GET /dashboard (no auth required for status; analytics require
token). Auto-refreshes every 10 seconds.
"""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>VERGE Platform — Status</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
       background: #0d1117; color: #c9d1d9; padding: 2rem; }
h1 { color: #58a6ff; margin-bottom: 0.5rem; font-size: 1.5rem; }
.subtitle { color: #8b949e; margin-bottom: 2rem; font-size: 0.9rem; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
        gap: 1rem; margin-bottom: 2rem; }
.card { background: #161b22; border: 1px solid #30363d; border-radius: 8px;
        padding: 1.5rem; }
.card h2 { color: #58a6ff; font-size: 1rem; margin-bottom: 1rem; }
.metric { display: flex; justify-content: space-between; margin-bottom: 0.5rem; }
.metric-label { color: #8b949e; font-size: 0.85rem; }
.metric-value { font-weight: 600; font-size: 0.95rem; }
.green { color: #3fb950; } .amber { color: #d29922; } .red { color: #f85149; }
table { width: 100%; border-collapse: collapse; margin-top: 1rem; }
th, td { text-align: left; padding: 0.5rem; border-bottom: 1px solid #21262d;
         font-size: 0.85rem; }
th { color: #8b949e; font-weight: 600; }
.badge { display: inline-block; padding: 0.15rem 0.5rem; border-radius: 12px;
         font-size: 0.75rem; font-weight: 600; }
.badge-green { background: #1a3a2a; color: #3fb950; }
.badge-amber { background: #3a301a; color: #d29922; }
.badge-red { background: #3a1a1a; color: #f85149; }
.footer { color: #484f58; font-size: 0.75rem; margin-top: 2rem; text-align: center; }
#analytics-section { display: none; }
</style>
</head>
<body>
<h1>⚡ VERGE Platform</h1>
<p class="subtitle">Governed AI Agent Platform — real-time status and analytics</p>

<div class="grid">
  <div class="card">
    <h2>System Health</h2>
    <div id="health"></div>
  </div>
  <div class="card">
    <h2>Registry</h2>
    <div id="registry"></div>
  </div>
  <div class="card" id="analytics-section">
    <h2>Tenant Analytics</h2>
    <div id="analytics"></div>
  </div>
</div>

<div class="card">
  <h2>Capabilities</h2>
  <table id="capabilities-table">
    <thead><tr><th>Capability</th><th>Family</th><th>Status</th><th>Executions</th></tr></thead>
    <tbody id="capabilities-body"></tbody>
  </table>
</div>

<div class="footer">
  VERGE — Verified Execution & Recursive Graph Evolution<br>
  <span id="last-updated"></span>
</div>

<script>
const ENDPOINT = window.location.origin;
const TOKEN = new URLSearchParams(window.location.search).get('token');

async function fetchHealth() {
  try {
    const r = await fetch(`${ENDPOINT}/health`);
    const data = await r.json();
    const el = document.getElementById('health');
    const components = [
      ['Gateway', data.gateway], ['VERGE', data.verge],
      ['Cascade', data.cascade], ['eval-cards', data.eval_cards],
      ['ARE', data.are], ['Guardian', data.guardian],
    ];
    el.innerHTML = components.map(([name, status]) => {
      const cls = status === 'ok' ? 'green' : status === 'unreachable' ? 'amber' : 'red';
      return `<div class="metric"><span class="metric-label">${name}</span>
              <span class="metric-value ${cls}">${status}</span></div>`;
    }).join('');
  } catch (e) {
    document.getElementById('health').innerHTML = '<span class="red">Unable to reach platform</span>';
  }
}

async function fetchStats() {
  if (!TOKEN) return;
  try {
    const body = {jsonrpc: "2.0", id: 1, method: "tools/call",
                  params: {name: "verge_stats", arguments: {}}};
    const r = await fetch(`${ENDPOINT}/mcp`, {
      method: 'POST',
      headers: {'Authorization': `Bearer ${TOKEN}`, 'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const data = await r.json();
    const stats = JSON.parse(data.result.content[0].text);
    const el = document.getElementById('registry');
    el.innerHTML = `
      <div class="metric"><span class="metric-label">Capabilities</span>
        <span class="metric-value">${stats.capabilities}</span></div>
      <div class="metric"><span class="metric-label">Task Families</span>
        <span class="metric-value">${stats.families}</span></div>
      <div class="metric"><span class="metric-label">Total LLM Calls</span>
        <span class="metric-value">${stats.cost.llm_calls}</span></div>`;
  } catch (e) {}
}

async function fetchAnalytics() {
  if (!TOKEN) return;
  try {
    const tenant = new URLSearchParams(window.location.search).get('tenant') || 'default';
    const body = {jsonrpc: "2.0", id: 2, method: "tools/call",
                  params: {name: "tenant_analytics", arguments: {tenant: tenant}}};
    const r = await fetch(`${ENDPOINT}/mcp`, {
      method: 'POST',
      headers: {'Authorization': `Bearer ${TOKEN}`, 'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const data = await r.json();
    const stats = JSON.parse(data.result.content[0].text);
    document.getElementById('analytics-section').style.display = 'block';
    const el = document.getElementById('analytics');
    const hitRate = (stats.cache_hit_rate * 100).toFixed(1);
    el.innerHTML = `
      <div class="metric"><span class="metric-label">Total Executions</span>
        <span class="metric-value">${stats.total_executions}</span></div>
      <div class="metric"><span class="metric-label">Cache Hit Rate</span>
        <span class="metric-value ${hitRate > 90 ? 'green' : hitRate > 50 ? 'amber' : 'red'}">${hitRate}%</span></div>
      <div class="metric"><span class="metric-label">LLM Calls Avoided</span>
        <span class="metric-value green">${stats.llm_calls_avoided}</span></div>`;
  } catch (e) {}
}

async function fetchCapabilities() {
  if (!TOKEN) return;
  try {
    const body = {jsonrpc: "2.0", id: 3, method: "tools/call",
                  params: {name: "list_capabilities", arguments: {}}};
    const r = await fetch(`${ENDPOINT}/mcp`, {
      method: 'POST',
      headers: {'Authorization': `Bearer ${TOKEN}`, 'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const data = await r.json();
    const result = JSON.parse(data.result.content[0].text);
    const tbody = document.getElementById('capabilities-body');
    tbody.innerHTML = result.capabilities.slice(0, 20).map(c => {
      const badge = c.status === 'authorized' ? 'badge-green' :
                    c.status === 'candidate' ? 'badge-amber' : 'badge-red';
      return `<tr>
        <td>${c.capability_id.substring(0, 16)}...</td>
        <td>${c.task_type}</td>
        <td><span class="badge ${badge}">${c.status}</span></td>
        <td>—</td>
      </tr>`;
    }).join('');
  } catch (e) {}
}

function update() {
  fetchHealth(); fetchStats(); fetchAnalytics(); fetchCapabilities();
  document.getElementById('last-updated').textContent =
    `Last updated: ${new Date().toLocaleString()}`;
}

update();
setInterval(update, 10000);
</script>
</body>
</html>"""
