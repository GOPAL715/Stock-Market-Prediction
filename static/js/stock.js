"use strict";
const symbol = location.pathname.split("/").pop();
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + n.toFixed(2);
let range = "1M", quote = null, forecastPath = [];

async function loadChart() {
  const { series } = await (await fetch(`/api/stocks/${symbol}/history?range=${range}`)).json();
  const fc = range === "1D" ? null : forecastPath.slice(0, 30);
  drawChart(document.querySelector("#chart"), series,
    (p) => { document.querySelector("#tooltip").textContent =
      p ? `${p.date} — ${fmt(p.close, quote.currency)}` : ""; }, fc);
}
async function loadPrediction() {
  const p = await (await fetch(`/api/stocks/${symbol}/prediction`)).json();
  forecastPath = p.forecast_path || [];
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
       Trend: ${ind.trend}</p>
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
Promise.all([loadQuote(), loadPrediction()]).then(() => Promise.all([loadChart(), loadFundamentals()]));
setInterval(loadQuote, 5000);
