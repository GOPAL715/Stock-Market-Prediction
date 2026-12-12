"use strict";
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + n.toFixed(2);

async function load() {
  const p = await (await fetch("/api/portfolio")).json();
  const cur = p.holdings[0]?.currency;
  document.querySelector("#summary").innerHTML = [
    ["Total value", fmt(p.total_value, cur)], ["Total cost", fmt(p.total_cost, cur)],
    ["P&L", `<span class="${p.total_pnl >= 0 ? "up" : "down"}">${sign(p.total_pnl)} (${sign(p.total_pnl_pct)}%)</span>`],
    ...(p.total_value_inr != null ? [["Combined (INR)", fmt(p.total_value_inr, "INR")],
                                    ["Combined (USD)", fmt(p.total_value_usd, "USD")]] : []),
  ].map(([k, v]) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`).join("");
  const rows = document.querySelector("#rows");
  rows.innerHTML = p.holdings.length ? "" : "<tr><td colspan='8'>No holdings yet — add one below.</td></tr>";
  for (const h of p.holdings) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><a href="/stock/${h.symbol}">${h.symbol}</a></td><td>${h.qty}</td>
      <td>${fmt(h.avg_buy_price, h.currency)}</td><td>${fmt(h.price, h.currency)}</td>
      <td>${fmt(h.value, h.currency)}</td>
      <td class="${h.pnl >= 0 ? "up" : "down"}">${sign(h.pnl)} (${sign(h.pnl_pct)}%)</td>
      <td>${h.weight_pct}%</td>
      <td><button data-sym="${h.symbol}">Remove</button></td>`;
    rows.appendChild(tr);
  }
}
const DONUT_COLORS = ["#388bfd", "#2ea043", "#d29922", "#da3633", "#8957e5", "#39c5cf", "#db6d28", "#a371f7"];

function drawDonut(canvas, entries) {
  const ctx = canvas.getContext("2d");
  const cx = canvas.width / 2, cy = canvas.height / 2, r = Math.min(cx, cy) - 8;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const total = entries.reduce((s, e) => s + e.value, 0) || 1;
  let angle = -Math.PI / 2;
  entries.forEach((e, i) => {
    const slice = (e.value / total) * Math.PI * 2;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.arc(cx, cy, r, angle, angle + slice);
    ctx.closePath();
    ctx.fillStyle = DONUT_COLORS[i % DONUT_COLORS.length];
    ctx.fill();
    angle += slice;
  });
  ctx.beginPath();
  ctx.arc(cx, cy, r * 0.55, 0, Math.PI * 2);
  ctx.fillStyle = "#1a2129";
  ctx.fill();
}

async function loadSectorAllocation() {
  try {
    const d = await (await fetch("/api/portfolio/sector-allocation")).json();
    let entries = d.combined_usd;
    let label = "combined (USD)";
    if (!entries || !entries.length) {
      const first = Object.values(d.by_currency || {})[0];
      entries = first ? Object.values(first).sort((a, b) => b.value - a.value) : [];
      label = first ? `first currency group` : "";
    }
    const canvas = document.querySelector("#sectorDonut");
    if (!entries || !entries.length) {
      document.querySelector("#sectorLegend").textContent = "No holdings yet.";
      return;
    }
    drawDonut(canvas, entries);
    document.querySelector("#sectorLegend").textContent =
      `${label}: ` + entries.map((e) => `${e.sector} ${e.weight_pct}%`).join(" · ");
  } catch { /* allocation is best-effort */ }
}

async function loadDrift() {
  try {
    const d = await (await fetch("/api/portfolio/drift")).json();
    const rows = Object.values(d.by_currency || {}).flatMap((g) => g.holdings);
    document.querySelector("#driftRows").innerHTML = rows.length
      ? rows.map((r) => `<tr><td><a href="/stock/${r.symbol}">${r.symbol}</a></td>
          <td>${r.currency}</td><td>${fmt(r.value, r.currency)}</td>
          <td>${fmt(r.target_value, r.currency)}</td>
          <td class="${r.drift_pct >= 0 ? "up" : "down"}">${sign(r.drift_pct)}%</td>
          <td class="${r.suggested_trade >= 0 ? "up" : "down"}">${r.suggested_trade >= 0 ? "Buy " : "Sell "}${fmt(Math.abs(r.suggested_trade), r.currency)}</td></tr>`).join("")
      : "<tr><td colspan='6'>No holdings.</td></tr>";
  } catch { /* drift is best-effort */ }
}

async function loadForecast() {
  const horizon = document.querySelector("#forecastHorizon").value;
  const f = await (await fetch(`/api/portfolio/forecast?horizon=${horizon}`)).json();
  const byCur = Object.values(f.by_currency || {});
  document.querySelector("#forecastSummary").innerHTML = byCur.length
    ? byCur.map((b) => `<div class="card"><h3>${b.currency} forecast (${horizon}d)</h3>
        <div class="value">${fmt(b.predicted_value, b.currency)}</div>
        <div class="${b.change_pct >= 0 ? "up" : "down"}">${sign(b.change_pct)}% · ${sign(b.forecast_change)} · range ${fmt(b.low_value, b.currency)}–${fmt(b.high_value, b.currency)}</div>
        <div class="muted">Confidence-weighted: ${sign(b.confidence_weighted_change_pct)}%</div></div>`).join("")
    : "";
  const rows = document.querySelector("#forecastRows");
  rows.innerHTML = f.holdings?.length ? "" : "<tr><td colspan='8'>No holdings to forecast yet.</td></tr>";
  for (const h of f.holdings || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><a href="/stock/${h.symbol}">${h.symbol}</a></td><td>${h.qty}</td>
      <td>${fmt(h.price, h.currency)}</td><td>${fmt(h.predicted_price, h.currency)}</td>
      <td class="${h.change_pct >= 0 ? "up" : "down"}">${sign(h.change_pct)}%</td>
      <td>${fmt(h.predicted_value, h.currency)}</td>
      <td>${fmt(h.low_value, h.currency)} – ${fmt(h.high_value, h.currency)}</td>
      <td>${h.signal} (${h.confidence})</td>`;
    rows.appendChild(tr);
  }
  document.querySelector("#forecastNote").textContent = f.disclaimer || "";
}
document.querySelector("#forecastHorizon").addEventListener("change", loadForecast);

document.querySelector("#rows").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-sym]"); if (!b) return;
  await fetch(`/api/portfolio/${b.dataset.sym}`, { method: "DELETE" }); load();
});
document.querySelector("#holdingForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.qty = parseFloat(data.qty); data.buy_price = parseFloat(data.buy_price) || null;
  const res = await fetch("/api/portfolio", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#formMsg").textContent =
    res.ok ? "Holding added." : (await res.json()).error;
  if (res.ok) load();
});
document.querySelector("#importBtn").addEventListener("click", async () => {
  const file = document.querySelector("#importFile").files[0];
  const msg = document.querySelector("#importMsg");
  if (!file) { msg.textContent = "Choose an export file first."; return; }
  try {
    const data = JSON.parse(await file.text());
    const res = await fetch("/api/import", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
    const out = await res.json();
    msg.textContent = res.ok
      ? `Imported: ${out.watchlist_added} watchlist, ${out.holdings_imported} holdings, ${out.alerts_imported} alerts, ${out.presets_imported} presets (${out.skipped} skipped).`
      : out.error;
    if (res.ok) { load(); loadForecast(); loadDrift(); loadSectorAllocation(); }
  } catch { msg.textContent = "That file is not valid JSON."; }
});

function drawRiskCurve(canvas, curve) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const vals = curve.flatMap((p) => (p.buyhold != null ? [p.value, p.buyhold] : [p.value]));
  const min = Math.min(...vals), max = Math.max(...vals), span = max - min || 1;
  const X = (i) => 8 + (i / (curve.length - 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - min) / span) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  for (let g = 0; g <= 4; g++) {
    const v = min + (span * g) / 4;
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0), W - 56, Y(v) + 4);
  }
  ctx.beginPath();
  curve.forEach((p, i) => (i ? ctx.lineTo(X(i), Y(p.value)) : ctx.moveTo(X(i), Y(p.value))));
  ctx.strokeStyle = "#388bfd"; ctx.lineWidth = 2; ctx.stroke();
  if (curve[0] && curve[0].buyhold != null) {
    ctx.beginPath();
    curve.forEach((p, i) => (i ? ctx.lineTo(X(i), Y(p.buyhold)) : ctx.moveTo(X(i), Y(p.buyhold))));
    ctx.strokeStyle = "#8b98a5"; ctx.setLineDash([6, 5]); ctx.stroke(); ctx.setLineDash([]);
  }
}

async function loadPortBacktest() {
  const data = Object.fromEntries(new FormData(document.querySelector("#portBacktestForm")));
  const res = await fetch(`/api/portfolio/backtest?fast=${data.fast}&slow=${data.slow}&fee=${data.fee}`);
  const d = await res.json();
  const stats = document.querySelector("#portBacktestStats");
  if (!res.ok) { stats.innerHTML = `<p class="down">${d.error}</p>`; return; }
  const groups = Object.entries(d.by_currency || {});
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  stats.innerHTML = groups.length
    ? groups.map(([cur, g]) => card(`${cur} strategy`,
        `${sign(g.total_return_pct)}% (B&H ${sign(g.buyhold_return_pct)}%, ${g.n_trades} trades)`)).join("")
    : `<p class="muted">No holdings long enough to backtest.</p>`;
  if (groups.length) drawRiskCurve(document.querySelector("#portBacktestChart"), groups[0][1].equity);
}
document.querySelector("#portBacktestForm").addEventListener("submit", (e) => {
  e.preventDefault(); loadPortBacktest();
});
document.querySelector("#portOptBtn").addEventListener("click", async () => {
  const fee = document.querySelector("#portBacktestForm [name=fee]").value;
  const out = document.querySelector("#portOptResults");
  out.innerHTML = `<p class="muted">Searching grid…</p>`;
  const d = await (await fetch(`/api/portfolio/backtest/optimize?fee=${fee}`)).json();
  if (d.error) { out.innerHTML = `<p class="down">${d.error}</p>`; return; }
  out.innerHTML = Object.entries(d.by_currency || {}).map(([cur, g]) => `
    <h3>${cur} — top by train half</h3>
    <table class="stocks"><thead><tr><th>Fast</th><th>Slow</th><th>Train %</th><th>Test %</th><th>Full %</th></tr></thead>
    <tbody>${(g.top || []).map((r) => `<tr><td>${r.fast}</td><td>${r.slow}</td>
      <td class="${r.train_return_pct >= 0 ? "up" : "down"}">${sign(r.train_return_pct)}%</td>
      <td class="${r.test_return_pct >= 0 ? "up" : "down"}">${sign(r.test_return_pct)}%</td>
      <td class="${r.full_return_pct >= 0 ? "up" : "down"}">${sign(r.full_return_pct)}%</td></tr>`).join("")}</tbody></table>
    <p class="muted">${g.warning}</p>`).join("") || "<p class='muted'>No holdings long enough to optimize.</p>";
});

async function loadRisk() {
  try {
    const d = await (await fetch("/api/portfolio/risk")).json();
    const groups = Object.entries(d.by_currency || {});
    const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
    document.querySelector("#riskCards").innerHTML = groups.length
      ? groups.map(([cur, g]) => card(`${cur} risk`,
          `${g.ann_vol_pct}% vol · ${g.max_drawdown_pct}% DD · β ${g.beta_vs_country_basket ?? "—"}`)).join("")
      : `<p class="muted">No holdings to analyse.</p>`;
    if (groups.length) drawRiskCurve(document.querySelector("#riskChart"), groups[0][1].curve);
  } catch { /* risk is best-effort */ }
}

async function loadTax() {
  try {
    const d = await (await fetch("/api/portfolio/tax-buckets")).json();
    document.querySelector("#taxRows").innerHTML = (d.holdings || []).length
      ? d.holdings.map((r) => `<tr><td><a href="/stock/${r.symbol}">${r.symbol}</a></td>
          <td>${r.bucket}</td><td>${r.bought_at ?? "unknown"}</td>
          <td>${fmt(r.cost, r.currency)}</td><td>${fmt(r.value, r.currency)}</td>
          <td class="${r.gain >= 0 ? "up" : "down"}">${sign(r.gain)}</td></tr>`).join("")
      : "<tr><td colspan='6'>No holdings.</td></tr>";
  } catch { /* tax table is best-effort */ }
}

async function loadHealth() {
  try {
    const d = await (await fetch("/api/portfolio/health")).json();
    const groups = Object.entries(d.by_currency || {});
    document.querySelector("#healthCards").innerHTML = groups.length
      ? groups.map(([cur, g]) => `<div class="card"><h3>${cur} health</h3>
          <div class="value">${g.label}</div>
          <div class="muted">HHI ${g.hhi} · ${g.effective_positions} effective positions ·
          top ${g.top_holding.symbol} ${g.top_holding.weight_pct}%</div></div>`).join("")
      : `<p class="muted">No holdings.</p>`;
  } catch { /* health is best-effort */ }
}

async function loadDividendIncome() {
  try {
    const d = await (await fetch("/api/portfolio/dividend-income")).json();
    const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
    document.querySelector("#divIncomeCards").innerHTML =
      Object.entries(d.by_currency || {}).map(([cur, g]) =>
        card(`${cur} est. annual income`, fmt(g.annual_income, cur))).join("")
      || `<p class="muted">No holdings.</p>`;
    const upcoming = Object.entries(d.by_currency || {})
      .flatMap(([cur, g]) => g.upcoming.map((u) => ({ ...u, currency: cur })));
    document.querySelector("#divUpcomingRows").innerHTML = upcoming.length
      ? upcoming.map((u) => `<tr><td><a href="/stock/${u.symbol}">${u.symbol}</a></td>
          <td>${u.currency}</td><td>${u.ex_date}</td><td>${u.days_to}d</td>
          <td>${u.next_income != null ? fmt(u.next_income, u.currency) : "—"}</td></tr>`).join("")
      : "<tr><td colspan='5'>No upcoming ex-dividends for holdings.</td></tr>";
  } catch { /* dividend income is best-effort */ }
}

async function loadDiversification() {
  try {
    const d = await (await fetch("/api/portfolio/diversification")).json();
    document.querySelector("#divCards").innerHTML = Object.entries(d.by_currency || {})
      .map(([cur, g]) => `<div class="card"><h3>${cur} diversification</h3>
        <div class="value">${g.diversification_benefit_pct ?? "—"}%</div>
        <div class="muted">avg corr ${g.avg_pairwise_correlation ?? "—"} ·
        vol ${g.portfolio_vol_pct ?? "—"}% vs weighted ${g.weighted_avg_vol_pct ?? "—"}%</div></div>`).join("");
  } catch { /* best-effort */ }
}

loadRisk();
loadTax();
loadDividendIncome();
loadDiversification();
loadHealth();
loadPortBacktest();
load();
loadDrift();
loadSectorAllocation();
setInterval(load, 5000);
setInterval(loadForecast, 60000);
setInterval(loadDrift, 60000);
setInterval(loadSectorAllocation, 60000);
