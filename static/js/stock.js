"use strict";
const symbol = location.pathname.split("/").pop();
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + n.toFixed(2);
let range = "1M", quote = null, forecastPath = [], fanData = [];
let chartType = "line";

function smaValues(closes, period) {
  return closes.map((_, i) => {
    if (i + 1 < period) return null;
    let s = 0;
    for (let j = i - period + 1; j <= i; j++) s += closes[j];
    return s / period;
  });
}

async function loadChart() {
  // Always OHLC: line mode uses closes (+volume subplot), candles use full bars.
  const agg = range === "1D" ? "day" : document.querySelector("#aggSelect").value;
  const { series } = await (await fetch(`/api/stocks/${symbol}/history?range=${range}&format=ohlc&agg=${agg}`)).json();
  const closes = series.map((p) => p.close);
  const smaLines = [];
  if (document.querySelector("#sma50Toggle")?.checked)
    smaLines.push({ values: smaValues(closes, 50), color: "#388bfd", label: "SMA50" });
  if (document.querySelector("#sma200Toggle")?.checked)
    smaLines.push({ values: smaValues(closes, 200), color: "#d29922", label: "SMA200" });
  const hover = (p) => { document.querySelector("#tooltip").textContent = !p ? "" :
    p.open !== undefined
      ? `${p.date} — O ${fmt(p.open, quote.currency)} H ${fmt(p.high, quote.currency)} L ${fmt(p.low, quote.currency)} C ${fmt(p.close, quote.currency)}`
      : `${p.date} — ${fmt(p.close, quote.currency)}`; };
  const canvas = document.querySelector("#chart");
  if (chartType === "candles") {
    drawCandles(canvas, series, hover, smaLines);
  } else {
    const fc = range === "1D" ? null : forecastPath.slice(0, 30);
    const fan = (range !== "1D" && document.querySelector("#fanToggle")?.checked)
      ? fanData.slice(0, 30) : null;
    drawChart(canvas, series, hover, fc, smaLines, fan);
  }
}
document.querySelectorAll("[data-chart]").forEach((b) => b.addEventListener("click", () => {
  chartType = b.dataset.chart;
  document.querySelectorAll("[data-chart]").forEach((x) =>
    x.classList.toggle("active", x === b));
  loadChart();
}));
document.querySelector("#sma50Toggle").addEventListener("change", loadChart);
document.querySelector("#sma200Toggle").addEventListener("change", loadChart);
document.querySelector("#aggSelect").addEventListener("change", loadChart);
document.querySelector("#fanToggle").addEventListener("change", loadChart);
async function loadPrediction() {
  const p = await (await fetch(`/api/stocks/${symbol}/prediction`)).json();
  forecastPath = p.forecast_path || [];
  fanData = p.monte_carlo_fan || [];
  const sigCls = p.signal === "Bullish" ? "up" : p.signal === "Bearish" ? "down" : "";
  const ind = p.indicators, bt = p.backtest.ensemble;
  document.querySelector("#prediction").innerHTML = `
    <p>Signal (30d): <strong class="${sigCls}">${p.signal}</strong> ·
       Confidence: <strong>${p.confidence}</strong> ·
       Backtest directional accuracy: ${bt.directional_accuracy_pct}% (RMSE ${bt.rmse_pct}%) ·
       Model agreement: ${p.model_agreement_pct}%</p>
    <table class="stocks"><thead><tr><th>Horizon</th><th>Predicted</th><th>Change %</th><th>80% range</th><th>Signal</th></tr></thead>
    <tbody>${p.predictions.map((r) => `<tr>
      <td>${r.horizon_days}d</td><td>${fmt(r.predicted_price, p.currency)}</td>
      <td class="${r.change_pct >= 0 ? "up" : "down"}">${sign(r.change_pct)}%</td>
      <td>${fmt(r.low, p.currency)} – ${fmt(r.high, p.currency)}</td>
      <td>${p.signals[String(r.horizon_days)]}</td></tr>`).join("")}</tbody></table>
    <p class="muted">RSI(14): ${ind.rsi_14} · SMA50: ${fmt(ind.sma_50, p.currency)} ·
       SMA200: ${fmt(ind.sma_200, p.currency)} · Volatility (ann.): ${ind.volatility_30d_annualized_pct}% ·
       Trend: ${ind.trend} (strength ${ind.trend_strength} — ${ind.trend_strength_label}) · Vol regime: ${ind.volatility_regime} (${ind.volatility_percentile}th pctile)</p>
    ${p.sector_relative ? `<p class="muted">Vs ${p.sector_relative.sector} peers (30d): <strong class="${p.sector_relative.by_horizon["30"].relative_change_pct >= 0 ? "up" : "down"}">${sign(p.sector_relative.by_horizon["30"].relative_change_pct)}%</strong> (${p.sector_relative.signal_30d} vs basket of ${p.sector_relative.peers.length})</p>` : ""}
    ${p.earnings?.post_earnings_window ? `<p class="down">Post-earnings window: reported ${p.earnings.last_date} (${p.earnings.days_since}d ago${p.earnings.last_surprise_pct != null ? ", surprise " + sign(p.earnings.last_surprise_pct) + "%" : ""}) — intervals widened ${p.earnings.widening_factor}× for earnings risk</p>` : ""}
    ${p.earnings?.next_date ? `<p class="${p.earnings.days_to <= 30 ? "down" : "muted"}">Next earnings ${p.earnings.next_date} (in ${p.earnings.days_to}d${p.earnings.eps_estimate != null ? ", EPS est " + p.earnings.eps_estimate : ""})${p.earnings.avg_abs_surprise_pct != null ? ` · hist. avg surprise ±${p.earnings.avg_abs_surprise_pct}%` : ""}${p.earnings.crosses_horizon["30"] ? " — inside the 30d horizon, intervals widened" : ""}</p>` : ""}
    <p class="muted">${p.method} ${p.disclaimer}</p>`;
}
async function loadQuote() {
  quote = await (await fetch(`/api/stocks/${symbol}`)).json();
  document.querySelector("#price").textContent = fmt(quote.price, quote.currency);
  const el = document.querySelector("#changeLine");
  el.innerHTML = `<span class="${quote.change >= 0 ? "up" : "down"}">${sign(quote.change)} (${sign(quote.change_pct)}%) today</span> · ${quote.sector}`;
  document.querySelector("#stats").innerHTML = [
    ["Open", fmt(quote.open, quote.currency)], ["Prev close", fmt(quote.prev_close, quote.currency)],
    ["Day high", fmt(quote.high, quote.currency)], ["Day low", fmt(quote.low, quote.currency)],
    ["Volume", quote.volume.toLocaleString()], ["Updated", new Date(quote.updated_at).toLocaleTimeString()],
    ["Data source", quote.data_source + (quote.real ? "" : " (fallback)")],
  ].map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
}
document.querySelector("#ranges").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-range]"); if (!b) return;
  document.querySelectorAll("#ranges button").forEach((x) => x.classList.toggle("active", x === b));
  range = b.dataset.range; loadChart();
});
function drawEquity(canvas, equity) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const vals = equity.flatMap((p) => [p.value, p.buyhold]);
  const min = Math.min(...vals), max = Math.max(...vals), span = max - min || 1;
  const x = (i) => 8 + (i / (equity.length - 1)) * (W - 72);
  const y = (v) => 10 + (1 - (v - min) / span) * (H - 36);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  for (let g = 0; g <= 4; g++) {
    const v = min + (span * g) / 4;
    ctx.beginPath(); ctx.moveTo(8, y(v)); ctx.lineTo(W - 64, y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0), W - 56, y(v) + 4);
  }
  const line = (key, color, dashed) => {
    ctx.beginPath();
    equity.forEach((p, i) => (i ? ctx.lineTo(x(i), y(p[key])) : ctx.moveTo(x(i), y(p[key]))));
    ctx.strokeStyle = color; ctx.lineWidth = 2;
    ctx.setLineDash(dashed ? [6, 5] : []);
    ctx.stroke(); ctx.setLineDash([]);
  };
  line("buyhold", "#8b98a5", true);
  line("value", "#2ea043", false);
  ctx.fillStyle = "#2ea043"; ctx.fillText("strategy", 12, 20);
  ctx.fillStyle = "#8b98a5"; ctx.fillText("buy & hold", 12, 36);
}

async function loadBacktest() {
  const data = Object.fromEntries(new FormData(document.querySelector("#backtestForm")));
  const res = await fetch(`/api/stocks/${symbol}/backtest?fast=${data.fast}&slow=${data.slow}&fee=${data.fee}`);
  const bt = await res.json();
  const stats = document.querySelector("#backtestStats");
  if (!res.ok) { stats.innerHTML = `<p class="down">${bt.error}</p>`; return; }
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  stats.innerHTML = [
    card("Final value (from 100)", bt.final_value),
    card("Strategy return", `<span class="${bt.total_return_pct >= 0 ? "up" : "down"}">${sign(bt.total_return_pct)}%</span>`),
    card("Buy & hold", `<span class="${bt.buyhold_return_pct >= 0 ? "up" : "down"}">${sign(bt.buyhold_return_pct)}%</span>`),
    card("Max drawdown", bt.max_drawdown_pct + "%"),
    card("Trades", bt.n_trades),
  ].join("");
  drawEquity(document.querySelector("#btChart"), bt.equity);
}
document.querySelector("#backtestForm").addEventListener("submit", (e) => {
  e.preventDefault(); loadBacktest();
});
document.querySelector("#optimizeBtn").addEventListener("click", async () => {
  const fee = document.querySelector("#backtestForm [name=fee]").value;
  const out = document.querySelector("#optResults");
  out.innerHTML = `<p class="muted">Searching parameter grid…</p>`;
  const d = await (await fetch(`/api/stocks/${symbol}/backtest/optimize?fee=${fee}`)).json();
  if (d.error) { out.innerHTML = `<p class="down">${d.error}</p>`; return; }
  out.innerHTML = `<p class="muted">Top parameters by first-half (train) return — trust only those that also held up on the second half (test). ${d.warning}</p>
    <table class="stocks"><thead><tr><th>Fast</th><th>Slow</th><th>Train %</th><th>Test %</th><th>Full %</th><th>Max DD %</th></tr></thead>
    <tbody>${d.top.map((r) => `<tr><td>${r.fast}</td><td>${r.slow}</td>
      <td class="${r.train_return_pct >= 0 ? "up" : "down"}">${sign(r.train_return_pct)}%</td>
      <td class="${r.test_return_pct >= 0 ? "up" : "down"}">${sign(r.test_return_pct)}%</td>
      <td class="${r.full_return_pct >= 0 ? "up" : "down"}">${sign(r.full_return_pct)}%</td>
      <td>${r.max_drawdown_pct}%</td></tr>`).join("")}</tbody></table>`;
});

document.querySelector("#alertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = symbol; data.target_price = parseFloat(data.target_price);
  const res = await fetch("/api/alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  const body = await res.json();
  document.querySelector("#alertMsg").textContent = res.ok
    ? `Alert created: ${body.condition} ${fmt(body.target_price, body.currency)} — now ${body.status}.`
    : body.error;
});
document.querySelector("#holdingForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.qty = parseFloat(data.qty); data.buy_price = parseFloat(data.buy_price) || null;
  const res = await fetch("/api/portfolio", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#formMsg").textContent =
    res.ok ? `Added ${data.qty} × ${symbol} to your portfolio.` : (await res.json()).error;
});
async function loadFundamentals() {
  const f = await (await fetch(`/api/stocks/${symbol}/fundamentals`)).json();
  const div = await (await fetch(`/api/stocks/${symbol}/dividend`)).json().catch(() => ({}));
  const cur = quote?.currency || "USD";
  const cap = f.market_cap == null ? "—" :
    new Intl.NumberFormat("en", { style: "currency", currency: cur,
      notation: "compact", maximumFractionDigits: 2 }).format(f.market_cap);
  document.querySelector("#fundamentals").innerHTML = `
    <dl class="stats">
      <div><dt>Market cap</dt><dd>${cap}</dd></div>
      <div><dt>P/E ratio</dt><dd>${f.pe_ratio ?? "—"}</dd></div>
      <div><dt>Dividend yield</dt><dd>${f.dividend_yield == null ? "—" : f.dividend_yield + "%"}</dd></div>
      <div><dt>Data</dt><dd>${f.cached ? "Cached " + new Date(f.fetched_at).toLocaleString() : "Not fetched yet"}</dd></div>
      <div><dt>Next ex-dividend</dt><dd>${div.ex_date ? `${div.ex_date} (in ${div.days_to_ex}d)` : "—"}</dd></div>
    </dl>
    <p><button id="fundRefreshBtn" type="button">Refresh fundamentals</button>
    <span id="fundMsg" class="muted"></span></p>`;
}
document.querySelector("#fundamentals").addEventListener("click", async (e) => {
  if (!e.target.closest("#fundRefreshBtn")) return;
  const msg = document.querySelector("#fundMsg");
  msg.textContent = "Fetching from Yahoo Finance…";
  await fetch(`/api/stocks/${symbol}/fundamentals/refresh`, { method: "POST" });
  loadFundamentals();
});
Promise.all([loadQuote(), loadPrediction()]).then(() => Promise.all([loadChart(), loadFundamentals(), loadBacktest()]));
setInterval(loadQuote, 5000);
