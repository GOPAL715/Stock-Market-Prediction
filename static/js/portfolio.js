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

function drawMonthlyReturns(canvas, equity) {
  const byMonth = new Map(), byMonthBh = new Map();
  for (const p of equity || []) {
    if (p.date && p.value != null) byMonth.set(p.date.slice(0, 7), p.value);
    if (p.date && p.buyhold != null) byMonthBh.set(p.date.slice(0, 7), p.buyhold);
  }
  const months = [...byMonth.keys()];
  canvas.hidden = months.length < 2;
  if (months.length < 2 || !equity.length) return;
  const vals = months.map((m) => byMonth.get(m));
  const rets = vals.map((v, i) => (v / (i ? vals[i - 1] : equity[0].value) - 1) * 100);
  const bhVals = months.map((m) => byMonthBh.get(m));
  const bhBase = bhVals.find((v) => v != null) ?? equity[0].value;
  const bhRets = bhVals.map((v, i) => (v == null || (i && bhVals[i - 1] == null)) ? null
    : (v / (i ? bhVals[i - 1] : bhBase) - 1) * 100);
  const hasBh = bhRets.some((v) => v != null);
  const bi = rets.indexOf(Math.max(...rets)), wi = rets.indexOf(Math.min(...rets));
  canvas.title = `Best ${months[bi]} ${rets[bi].toFixed(1)}% · Worst ${months[wi]} ${rets[wi].toFixed(1)}%`;
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const maxAbs = Math.max(...rets.map(Math.abs), ...bhRets.filter((v) => v != null).map(Math.abs), 0.01);
  const slot = (W - 72) / rets.length;
  const y0 = 14 + (H - 44) / 2;
  const Y = (v) => y0 - (v / maxAbs) * ((H - 44) / 2);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  ctx.beginPath(); ctx.moveTo(8, y0); ctx.lineTo(W - 64, y0); ctx.stroke();
  ctx.fillText(hasBh ? "monthly returns % (dots = buy & hold)" : "monthly returns %", 8, 12);
  rets.forEach((v, i) => {
    const x = 8 + i * slot;
    ctx.fillStyle = v >= 0 ? "rgba(46,160,67,.8)" : "rgba(248,81,73,.8)";
    ctx.fillRect(x + 1, Math.min(y0, Y(v)), Math.max(1, slot - 2), Math.abs(Y(v) - y0));
    if (i === 0 || i === rets.length - 1 || rets.length <= 24) {
      ctx.fillStyle = "#8b98a5";
      ctx.fillText(months[i], x + 1, H - 6);
    }
  });
  if (hasBh) {
    ctx.fillStyle = "#e6edf3";
    bhRets.forEach((v, i) => {
      if (v == null) return;
      ctx.beginPath(); ctx.arc(8 + i * slot + slot / 2, Y(v), 2.5, 0, Math.PI * 2); ctx.fill();
    });
  }
}

async function loadPortBacktest() {
  const data = Object.fromEntries(new FormData(document.querySelector("#portBacktestForm")));
  const res = await fetch(`/api/portfolio/backtest?fast=${data.fast}&slow=${data.slow}&fee=${data.fee}&strategy=${data.strategy || "sma"}&slippage=${data.slippage ?? 0}&entry=${encodeURIComponent(data.entry || "")}&exit=${encodeURIComponent(data.exit || "")}&short=${data.short ? 1 : 0}&pyramid=${data.pyramid ? 1 : 0}&exec=${data.exec || "close"}&sl=${data.sl || 0}&tp=${data.tp || 0}`);
  const d = await res.json();
  const stats = document.querySelector("#portBacktestStats");
  if (!res.ok) { stats.innerHTML = `<p class="down">${d.error}</p>`; return; }
  const groups = Object.entries(d.by_currency || {});
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  stats.innerHTML = groups.length
    ? groups.map(([cur, g]) => card(`${cur} strategy`,
        `${sign(g.total_return_pct)}% (B&H ${sign(g.buyhold_return_pct)}%, ${g.n_trades} trades${g.win_rate_pct != null ? `, win ${g.win_rate_pct}%` : ""}, DD ${g.max_drawdown_pct}%/${g.max_dd_duration_bars}b, exp ${g.exposure_pct}%${g.sharpe_ratio != null ? `, Sharpe ${g.sharpe_ratio}${g.sortino_ratio != null ? `/${g.sortino_ratio}` : ""}` : ""})`)).join("")
    : `<p class="muted">No holdings long enough to backtest.</p>`;
  if (groups.length) {
    drawRiskCurve(document.querySelector("#portBacktestChart"), groups[0][1].equity);
    drawMonthlyReturns(document.querySelector("#portBtMonthly"), groups[0][1].equity);
  }
}
document.querySelector("#portBacktestForm").addEventListener("submit", (e) => {
  e.preventDefault(); loadPortBacktest();
});
document.querySelector("#portRebalBtn").addEventListener("click", async () => {
  const form = document.querySelector("#portBacktestForm");
  const fee = form.querySelector("[name=fee]").value;
  const slip = form.querySelector("[name=slippage]").value;
  const freq = document.querySelector("#rebalFreq").value;
  const out = document.querySelector("#portOptResults");
  out.innerHTML = `<p class="muted">Running rebalance backtest…</p>`;
  const d = await (await fetch(`/api/portfolio/rebalance-backtest?freq=${freq}&fee=${fee}&slippage=${slip}`)).json();
  if (d.error) { out.innerHTML = `<p class="down">${d.error}</p>`; return; }
  const stats = document.querySelector("#portBacktestStats");
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  const groups = Object.entries(d.by_currency || {});
  stats.innerHTML = groups.length
    ? groups.map(([cur, g]) => card(`${cur} rebalance (${freq})`,
        `${sign(g.total_return_pct)}% (B&H ${sign(g.buyhold_return_pct)}%, ${g.n_rebalances} rebalances)`)).join("")
    : `<p class="muted">No currency group with 2+ holdings long enough to rebalance-test.</p>`;
  out.innerHTML = "";
  if (groups.length) {
    drawRiskCurve(document.querySelector("#portBacktestChart"), groups[0][1].equity);
    drawMonthlyReturns(document.querySelector("#portBtMonthly"), groups[0][1].equity);
  }
});
document.querySelector("#portOptBtn").addEventListener("click", async () => {
  const form = document.querySelector("#portBacktestForm");
  const fee = form.querySelector("[name=fee]").value;
  const slip = form.querySelector("[name=slippage]").value;
  const strategy = form.querySelector("[name=strategy]").value || "sma";
  const out = document.querySelector("#portOptResults");
  out.innerHTML = `<p class="muted">Searching grid…</p>`;
  const sortBy = form.querySelector("[name=optSort]").value;
  const d = await (await fetch(`/api/portfolio/backtest/optimize?fee=${fee}&strategy=${strategy}&slippage=${slip}&sort=${sortBy}`)).json();
  if (d.error) { out.innerHTML = `<p class="down">${d.error}</p>`; return; }
  const label = (r) => r.period != null && r.oversold != null ? `RSI${r.period} ${r.oversold}/${r.overbought}`
    : r.period != null && r.mult != null ? `BB${r.period} ${r.mult}σ`
    : r.signal != null ? `${r.fast}/${r.slow}/${r.signal}`
    : `${r.fast}/${r.slow}`;
  const rankLabel = d.sort === "robust" ? "worse of train/test (robust)"
    : `train ${d.sort === "sortino" ? "Sortino" : d.sort === "calmar" ? "Calmar" : d.sort === "sharpe" ? "Sharpe" : "return"}`;
  out.innerHTML = Object.entries(d.by_currency || {}).map(([cur, g]) => `
    <h3>${cur} — top by ${rankLabel}</h3>
    <table class="stocks"><thead><tr><th>Params</th><th>Train ${d.sort === "sortino" ? "Sortino" : d.sort === "calmar" ? "Calmar" : "Sharpe"}</th><th>Train %</th><th>Test %</th><th>Full %</th></tr></thead>
    <tbody>${(g.top || []).map((r) => `<tr><td>${label(r)}</td><td>${d.sort === "sortino" ? (r.train_sortino ?? "—") : d.sort === "calmar" ? (r.train_calmar ?? "—") : (r.train_sharpe ?? "—")}</td>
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
    if (groups.length) {
      drawRiskCurve(document.querySelector("#riskChart"), groups[0][1].curve);
      drawMonthlyReturns(document.querySelector("#riskMonthly"), groups[0][1].curve);
    }
  } catch { /* risk is best-effort */ }
}

async function loadTaxReport() {
  const panel = document.querySelector("#taxReportPanel");
  if (!panel) return;
  const jur = document.querySelector("#taxJurisdiction")?.value || "IN";
  try {
    const d = await (await fetch(`/api/paper-trades/tax?jurisdiction=${jur}`)).json();
    if (d.error) { panel.innerHTML = `<p class="muted">${d.error}</p>`; return; }
    const rows = Object.entries(d.by_period || {}).map(([period, b]) =>
      `<tr><td>${period}</td><td>${jur === "IN" ? b.stcg : b.short_term}</td>
       <td>${jur === "IN" ? b.ltcg : b.long_term}</td><td>${b.total_gain}</td></tr>`).join("");
    panel.innerHTML = `<table class="stocks"><thead><tr>
      <th>${d.period_label}</th><th>${jur === "IN" ? "STCG" : "Short-term"}</th>
      <th>${jur === "IN" ? "LTCG" : "Long-term"}</th><th>Total</th></tr></thead>
      <tbody>${rows || `<tr><td colspan="4" class="muted">No realized trades yet.</td></tr>`}</tbody></table>
      ${(d.wash_sale_flagged || []).length ? `<p class="muted">Wash-sale flags: ${d.wash_sale_flagged.length} loss(es) repurchased within 30 days.</p>` : ""}
      <p class="muted">${d.disclaimer}</p>`;
  } catch { panel.innerHTML = `<p class="muted">Tax report unavailable.</p>`; }
}
document.querySelector("#taxJurisdiction")?.addEventListener("change", loadTaxReport);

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

function drawFrontier(canvas, frontier, current, optimized) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const pts = [...frontier.map((f) => [f.vol_pct, f.return_pct]), [current.vol_pct, current.expected_return_pct], [optimized.vol_pct, optimized.expected_return_pct]];
  const minX = Math.min(...pts.map((p) => p[0])) * 0.9, maxX = Math.max(...pts.map((p) => p[0])) * 1.05 || 1;
  const minY = Math.min(...pts.map((p) => p[1])), maxY = Math.max(...pts.map((p) => p[1]));
  const X = (v) => 44 + ((v - minX) / (maxX - minX || 1)) * (W - 60);
  const Y = (v) => H - 26 - ((v - minY) / (maxY - minY || 1)) * (H - 40);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "11px system-ui";
  ctx.strokeRect(44, 8, W - 60, H - 34);
  ctx.fillText("volatility % →", W - 120, H - 8);
  ctx.fillText("return % ↑", 4, 14);
  ctx.beginPath();
  frontier.forEach((f, i) => (i ? ctx.lineTo(X(f.vol_pct), Y(f.return_pct)) : ctx.moveTo(X(f.vol_pct), Y(f.return_pct))));
  ctx.strokeStyle = "#388bfd"; ctx.lineWidth = 2; ctx.stroke();
  const dot = (m, color, label) => {
    ctx.beginPath(); ctx.arc(X(m.vol_pct), Y(m.expected_return_pct), 5, 0, Math.PI * 2);
    ctx.fillStyle = color; ctx.fill();
    ctx.fillText(label, X(m.vol_pct) + 8, Y(m.expected_return_pct) - 6);
  };
  dot(current, "#da3633", "current");
  dot(optimized, "#2ea043", "optimized");
}

async function loadOptimize() {
  const out = document.querySelector("#optResults");
  try {
    const d = await (await fetch("/api/portfolio/optimize")).json();
    const groups = Object.entries(d.by_currency || {});
    if (!groups.length) { out.innerHTML = "<p class='muted'>No holdings.</p>"; return; }
    out.innerHTML = groups.map(([cur, g]) => `
      <h3>${cur}: optimized return ${g.optimized.expected_return_pct}% @ vol ${g.optimized.vol_pct}% (Sharpe ${g.optimized.sharpe}) vs current ${g.current.expected_return_pct}% @ ${g.current.vol_pct}% (Sharpe ${g.current.sharpe})</h3>
      <table class="stocks"><thead><tr><th>Symbol</th><th>Current %</th><th>Optimized %</th></tr></thead>
      <tbody>${g.symbols.map((s) => `<tr><td>${s}</td><td>${(g.current.weights[s] * 100).toFixed(1)}</td><td>${(g.optimized.weights[s] * 100).toFixed(1)}</td></tr>`).join("")}</tbody></table>`).join("");
    const first = groups[0][1];
    drawFrontier(document.querySelector("#optChart"), first.frontier, first.current, first.optimized);
  } catch { out.innerHTML = "<p class='muted'>Optimizer unavailable.</p>"; }
}
document.querySelector("#optAllocBtn").addEventListener("click", loadOptimize);

document.querySelector("#brokerImportBtn").addEventListener("click", async () => {
  const file = document.querySelector("#brokerCsvFile").files[0];
  const msg = document.querySelector("#brokerMsg");
  if (!file) { msg.textContent = "Choose a CSV or Excel file first."; return; }
  let res;
  if (/\.xlsx$/i.test(file.name)) {
    const fd = new FormData();
    fd.append("file", file);
    res = await fetch("/api/portfolio/import-csv", { method: "POST", body: fd });
  } else {
    res = await fetch("/api/portfolio/import-csv", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ csv: await file.text() }) });
  }
  const out = await res.json();
  msg.textContent = res.ok
    ? `Imported ${out.imported} holding(s), skipped ${out.skipped}${out.unknown.length ? `, unknown: ${out.unknown.join(", ")}` : ""}.`
    : out.error;
  if (res.ok) { load(); loadForecast(); loadDrift(); loadSectorAllocation(); loadPortBacktest(); }
});

async function loadPaperRisk() {
  try {
    const d = await (await fetch("/api/paper-trades/risk?confidence=0.95")).json();
    const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
    const pct = (v) => (v == null ? "—" : `${v}%`);
    const cards = [
      card("Paper 1d VaR (hist)", pct(d.var_1d_hist_pct)),
      card("Paper 10d VaR (hist)", pct(d.var_10d_hist_pct)),
      card("Paper 1d VaR (param)", pct(d.var_1d_param_pct)),
      card("VaR coverage", pct(d.var_coverage_pct)),
    ];
    const warns = (d.concentration_warnings || [])
      .map((w) => `${w.symbol} ${w.weight_pct}%`).join(", ");
    if (warns) cards.push(card("Concentration warnings", warns));
    const betas = Object.entries(d.betas || {})
      .map(([s, b]) => `${s} ${b}`).join(", ");
    if (betas) cards.push(card("Beta vs benchmark", betas));
    document.querySelector("#paperRisk").innerHTML = cards.join("");
  } catch { /* risk panel is best-effort */ }
}

async function loadPaper() {
  try {
    const d = await (await fetch("/api/paper-trades")).json();
    const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
    const posCards = (d.positions || []).filter((p) => p.qty !== 0)
      .map((p) => card(`${p.symbol} × ${p.qty}`,
        `${fmt(p.current_price ?? p.avg_price, p.currency)} <small class="${p.unrealized_pnl >= 0 ? "up" : "down"}">(${sign(p.unrealized_pnl)})</small>`));
    const totCards = [
      ...Object.entries(d.realized_by_currency || {}).map(([c, v]) =>
        card(`${c} realized P&L`, `<span class="${v >= 0 ? "up" : "down"}">${sign(v)}</span>`)),
      ...Object.entries(d.unrealized_by_currency || {}).map(([c, v]) =>
        card(`${c} unrealized P&L`, `<span class="${v >= 0 ? "up" : "down"}">${sign(v)}</span>`)),
      ...Object.entries(d.fifo_realized_by_currency || {}).map(([c, v]) =>
        card(`${c} FIFO realized P&L`, `<span class="${v >= 0 ? "up" : "down"}">${sign(v)}</span>`)),
    ];
    document.querySelector("#paperSummary").innerHTML = [...posCards, ...totCards].join("")
      || `<p class="muted">No paper positions yet.</p>`;
    const trades = [...(d.trades || [])].reverse();
    document.querySelector("#paperRows").innerHTML = trades.length
      ? trades.map((t) => `<tr><td>${t.created_at ? new Date(t.created_at).toLocaleString() : "—"}</td>
          <td><a href="/stock/${t.symbol}">${t.symbol}</a></td>
          <td class="${t.side === "buy" ? "up" : "down"}">${t.side}</td><td>${t.qty}</td>
          <td>${Number(t.price).toFixed(2)}</td><td>${t.source}</td><td>${t.note || ""}</td>
          <td><button type="button" data-paperdel="${t.id}">Delete</button></td></tr>`).join("")
      : "<tr><td colspan='8'>No paper trades yet.</td></tr>";
  } catch { /* paper journal is best-effort */ }
}
document.querySelector("#paperForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const body = { symbol: (data.symbol || "").toUpperCase(), side: data.side,
    qty: parseFloat(data.qty), note: data.note || "" };
  if (data.price) body.price = parseFloat(data.price);
  const res = await fetch("/api/paper-trades", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  document.querySelector("#paperMsg").textContent = res.ok ? "Paper trade recorded." : out.error;
  if (res.ok) loadPaper();
});
document.querySelector("#paperFollowBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#paperMsg");
  const sym = document.querySelector("#paperForm [name=symbol]").value.trim().toUpperCase();
  const bt = Object.fromEntries(new FormData(document.querySelector("#portBacktestForm")));
  const qtyVal = document.querySelector("#paperForm [name=qty]").value;
  const body = { symbol: sym, strategy: bt.strategy || "sma", fast: bt.fast,
    slow: bt.slow, fee: bt.fee, slippage: bt.slippage, qty: qtyVal || 1 };
  const res = await fetch("/api/paper-trades/from-backtest", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const out = await res.json();
  msg.textContent = !res.ok ? out.error
    : out.action === "none" ? `No paper trade needed (strategy stance already matched).`
    : `Paper ${out.action} recorded following ${out.strategy} stance.`;
  loadPaper();
});
document.querySelector("#paperRows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-paperdel]");
  if (!b) return;
  await fetch(`/api/paper-trades/${b.dataset.paperdel}`, { method: "DELETE" });
  loadPaper();
});

loadPaper();
loadPaperRisk();
loadRisk();
loadTax();
loadTaxReport();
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

async function loadStress() {
  const panel = document.querySelector("#stressPanel");
  if (!panel) return;
  try {
    const d = await (await fetch("/api/paper-trades/stress")).json();
    const rows = Object.entries(d.scenarios || {}).map(([key, s]) => {
      const worst = s.worst_position
        ? `${s.worst_position.symbol} (${s.worst_position.pnl})` : "&mdash;";
      return `<tr><td><strong>${s.scenario?.label || key}</strong><br>
        <small class="muted">${s.scenario?.rationale || ""}</small></td>
        <td class="${s.portfolio_impact_pct >= 0 ? "up" : "down"}">${s.portfolio_impact_pct}%</td>
        <td>${s.total_pnl}</td><td>${worst}</td></tr>`;
    }).join("");
    panel.innerHTML = `<table class="stocks"><thead><tr><th>Scenario</th>
      <th>Portfolio impact</th><th>P&amp;L</th><th>Worst position</th></tr></thead>
      <tbody>${rows || `<tr><td colspan="4" class="muted">Add paper trades to run a stress test.</td></tr>`}</tbody></table>`;
  } catch { panel.innerHTML = `<p class="muted">Stress test unavailable.</p>`; }
}
loadStress();
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function loadShares() {
  const el = document.querySelector("#shareList");
  if (!el) return;
  try {
    const d = await (await fetch("/api/share")).json();
    const items = (d.links || []).map((l) =>
      `<li>${esc(l.kind)} - created ${esc(l.created_at)} - expires ${esc(l.expires_at)} ${l.revoked
        ? "(revoked)" : `<button type="button" data-revoke="${esc(l.token_id)}">Revoke</button>`}</li>`);
    el.innerHTML = items.join("") || "<li>No share links yet.</li>";
  } catch { el.innerHTML = "<li>Share links unavailable.</li>"; }
}

document.querySelector("#shareCreateBtn")?.addEventListener("click", async () => {
  const msg = document.querySelector("#shareMsg");
  msg.textContent = "Creating...";
  try {
    const snapshot = await (await fetch("/api/paper-trades")).json();
    const res = await fetch("/api/share", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "paper-portfolio", payload: { portfolio: snapshot }, ttl_hours: 24 }),
    });
    const d = await res.json();
    msg.textContent = res.ok ? `Created: ${location.origin}${d.url}` : (d.error || "Could not create link");
    if (res.ok) loadShares();
  } catch { msg.textContent = "Could not create link"; }
});

document.querySelector("#shareList")?.addEventListener("click", async (e) => {
  const id = e.target?.dataset?.revoke;
  if (!id) return;
  await fetch(`/api/share/${encodeURIComponent(id)}`, { method: "DELETE" });
  loadShares();
});

loadShares();
