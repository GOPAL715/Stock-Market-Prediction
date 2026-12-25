"use strict";
const symbol = location.pathname.split("/").pop();
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + n.toFixed(2);
let range = "1M", quote = null, forecastPath = [], fanData = [], earnDaysTo = null, divDaysTo = null, earnDates = [], earnTickColors = {}, replayIdx = null, customExpr = null;
let chartType = "line";
let drawings = [];
try { drawings = JSON.parse(localStorage.getItem(`drawings:${symbol}`) || "[]"); } catch { drawings = []; }
let drawTool = null, pendingPt = null, mousePt = null;
let curSeries = [], lastChartArgs = null;
let lastChain = null, sbLegs = [];

function smaValues(closes, period) {
  return closes.map((_, i) => {
    if (i + 1 < period) return null;
    let s = 0;
    for (let j = i - period + 1; j <= i; j++) s += closes[j];
    return s / period;
  });
}

function emaSeries(vals, period) {
  const k = 2 / (period + 1);
  const out = new Array(vals.length).fill(null);
  let seed = null, seedCount = 0, sum = 0;
  vals.forEach((v, i) => {
    if (v == null) return;
    if (seed === null) {
      sum += v; seedCount++;
      if (seedCount === period) { seed = sum / period; out[i] = seed; }
    } else {
      seed = v * k + seed * (1 - k);
      out[i] = seed;
    }
  });
  return out;
}

function bbValues(closes, period = 20, mult = 2) {
  const mid = smaValues(closes, period);
  const upper = new Array(closes.length).fill(null), lower = new Array(closes.length).fill(null);
  for (let i = period - 1; i < closes.length; i++) {
    let s = 0;
    for (let j = i - period + 1; j <= i; j++) s += closes[j];
    const m = s / period;
    let v = 0;
    for (let j = i - period + 1; j <= i; j++) v += (closes[j] - m) ** 2;
    const sd = Math.sqrt(v / period);
    upper[i] = m + mult * sd; lower[i] = m - mult * sd;
  }
  return { mid, upper, lower };
}

function vwapValues(series) {
  let cumPV = 0, cumV = 0;
  return series.map((p) => {
    const tp = ((p.high ?? p.close) + (p.low ?? p.close) + p.close) / 3;
    const vol = p.volume || 0;
    cumPV += tp * vol; cumV += vol;
    return cumV > 0 ? cumPV / cumV : null;
  });
}

function stochSeries(series, kPeriod = 14, dPeriod = 3) {
  const k = new Array(series.length).fill(null);
  for (let i = kPeriod - 1; i < series.length; i++) {
    let hh = -Infinity, ll = Infinity;
    for (let j = i - kPeriod + 1; j <= i; j++) {
      hh = Math.max(hh, series[j].high ?? series[j].close);
      ll = Math.min(ll, series[j].low ?? series[j].close);
    }
    k[i] = hh === ll ? 50 : ((series[i].close - ll) / (hh - ll)) * 100;
  }
  const d = new Array(series.length).fill(null);
  for (let i = dPeriod - 1; i < series.length; i++) {
    let s = 0, ok = true;
    for (let j = i - dPeriod + 1; j <= i; j++) { if (k[j] == null) { ok = false; break; } s += k[j]; }
    if (ok) d[i] = s / dPeriod;
  }
  return { k, d };
}

function atrSeries(series, period = 14) {
  const trs = series.map((p, i) => {
    const h = p.high ?? p.close, l = p.low ?? p.close;
    if (i === 0) return h - l;
    const pc = series[i - 1].close;
    return Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc));
  });
  return emaSeries(trs, period);
}

function rsiSeries(closes, period = 14) {
  const out = new Array(closes.length).fill(null);
  if (closes.length <= period) return out;
  let g = 0, l = 0;
  for (let i = 1; i <= period; i++) {
    const d = closes[i] - closes[i - 1];
    g += Math.max(d, 0); l += Math.max(-d, 0);
  }
  g /= period; l /= period;
  out[period] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
  for (let i = period + 1; i < closes.length; i++) {
    const d = closes[i] - closes[i - 1];
    g = (g * (period - 1) + Math.max(d, 0)) / period;
    l = (l * (period - 1) + Math.max(-d, 0)) / period;
    out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
  }
  return out;
}

function drawIndicator(canvas, lines, range) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const [min, max] = range;
  const X = (i) => 8 + (i / (lines[0].data.length - 1)) * (W - 72);
  const Y = (v) => 8 + (1 - (v - min) / (max - min || 1)) * (H - 20);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "11px system-ui";
  [min, (min + max) / 2, max].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0), W - 56, Y(v) + 4);
  });
  for (const line of lines) {
    if (line.bars) {
      const slot = (W - 72) / Math.max(1, line.data.length - 1);
      line.data.forEach((v, i) => {
        if (v == null) return;
        ctx.fillStyle = v >= 0 ? "rgba(46,160,67,.7)" : "rgba(218,54,51,.7)";
        const h = Math.abs(Y(v) - Y(0));
        ctx.fillRect(X(i) - Math.max(1, slot * 0.3), v >= 0 ? Y(v) : Y(0), Math.max(1, slot * 0.6), Math.max(1, h));
      });
      continue;
    }
    ctx.beginPath();
    let started = false;
    line.data.forEach((v, i) => {
      if (v == null) return;
      started ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v));
      started = true;
    });
    ctx.strokeStyle = line.color; ctx.lineWidth = 1.5;
    ctx.setLineDash(line.dashed ? [5, 4] : []);
    ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = line.color;
    ctx.fillText(line.label, 12, 12 + lines.indexOf(line) * 13);
  }
}

async function loadChart() {
  // Always OHLC: line mode uses closes (+volume subplot), candles use full bars.
  const agg = range === "1D" ? "day" : document.querySelector("#aggSelect").value;
  let { series } = await (await fetch(`/api/stocks/${symbol}/history?range=${range}&format=ohlc&agg=${agg}`)).json();
  const replayOn = document.querySelector("#replayToggle")?.checked;
  const fullLen = series.length;
  let replayActive = false;
  if (replayOn && fullLen > 1) {
    if (replayIdx == null || replayIdx >= fullLen) replayIdx = fullLen - 1;
    replayActive = replayIdx < fullLen - 1;
    series = series.slice(0, replayIdx + 1);
  } else {
    replayIdx = null;
  }
  const slider = document.querySelector("#replayRange");
  slider.max = Math.max(0, fullLen - 1);
  slider.value = replayIdx ?? fullLen - 1;
  document.querySelector("#replayLabel").textContent = replayOn && series.length
    ? series[series.length - 1].date : "";
  const closes = series.map((p) => p.close);
  const smaLines = [];
  if (document.querySelector("#sma50Toggle")?.checked)
    smaLines.push({ values: smaValues(closes, 50), color: "#388bfd", label: "SMA50" });
  if (document.querySelector("#sma200Toggle")?.checked)
    smaLines.push({ values: smaValues(closes, 200), color: "#d29922", label: "SMA200" });
  if (document.querySelector("#emaToggle")?.checked)
    smaLines.push({ values: emaSeries(closes, 20), color: "#bc8cff", label: "EMA20" });
  if (document.querySelector("#bbToggle")?.checked) {
    const bb = bbValues(closes, 20, 2);
    smaLines.push({ values: bb.upper, color: "#8b98a5", label: "BB upper" });
    smaLines.push({ values: bb.lower, color: "#8b98a5", label: "BB lower" });
  }
  if (document.querySelector("#vwapToggle")?.checked)
    smaLines.push({ values: vwapValues(series), color: "#f778ba", label: "VWAP" });
  if (customExpr) {
    try {
      smaLines.push({ values: evalFormula(customExpr, series), color: "#f778ba", label: customExpr.slice(0, 22) });
    } catch { /* error already reported at plot time */ }
  }
  const logScale = !!document.querySelector("#logToggle")?.checked;
  const hover = (p) => { document.querySelector("#tooltip").textContent = !p ? "" :
    p.open !== undefined
      ? `${p.date} — O ${fmt(p.open, quote.currency)} H ${fmt(p.high, quote.currency)} L ${fmt(p.low, quote.currency)} C ${fmt(p.close, quote.currency)}`
      : `${p.date} — ${fmt(p.close, quote.currency)}`; };
  const canvas = document.querySelector("#chart");
  const dateIdx = new Map(series.map((p, i) => [p.date, i]));
  const pastTicks = earnDates.filter((d) => dateIdx.has(d))
    .map((d) => ({ index: dateIdx.get(d), tick: true, color: earnTickColors[d] || "#f85149" }));
  curSeries = series;
  if (chartType === "candles") {
    lastChartArgs = { kind: "candles", series, hover, smaLines, pastTicks, logScale };
    canvas._drawings = resolvedDrawings(series);
    drawCandles(canvas, series, hover, smaLines, pastTicks, logScale, canvas._drawings);
  } else {
    const fc = (range === "1D" || replayActive) ? null : forecastPath.slice(0, 30);
    const fan = (range !== "1D" && !replayActive && document.querySelector("#fanToggle")?.checked)
      ? fanData.slice(0, 30) : null;
    const markers = [...pastTicks];
    if (fc && earnDaysTo != null && earnDaysTo >= 0)
      markers.push({ index: series.length + Math.min(earnDaysTo, fc.length), label: `earnings ${earnDaysTo}d`, color: "#f85149" });
    if (fc && divDaysTo != null && divDaysTo >= 0)
      markers.push({ index: series.length + Math.min(divDaysTo, fc.length), label: `ex-div ${divDaysTo}d`, color: "#58a6ff" });
    lastChartArgs = { kind: "line", series, hover, fc, smaLines, fan, markers, logScale };
    canvas._drawings = resolvedDrawings(series);
    drawChart(canvas, series, hover, fc, smaLines, fan, markers, logScale, canvas._drawings);
  }
  const rsiCanvas = document.querySelector("#rsiChart");
  const showRsi = document.querySelector("#indRsiToggle")?.checked;
  rsiCanvas.hidden = !showRsi;
  if (showRsi) {
    drawIndicator(rsiCanvas,
      [{ data: rsiSeries(closes), color: "#d29922", label: "RSI14" }], [0, 100]);
  }
  const macdCanvas = document.querySelector("#macdChart");
  const showMacd = document.querySelector("#indMacdToggle")?.checked;
  macdCanvas.hidden = !showMacd;
  if (showMacd) {
    const emaF = emaSeries(closes, 12), emaS = emaSeries(closes, 26);
    const macd = closes.map((_, i) => (emaF[i] != null && emaS[i] != null ? emaF[i] - emaS[i] : null));
    const signal = emaSeries(macd, 9);
    const hist = macd.map((v, i) => (v != null && signal[i] != null ? v - signal[i] : null));
    const all = [...macd, ...signal, ...hist].filter((v) => v != null);
    const lo = Math.min(0, ...all), hi = Math.max(0, ...all);
    drawIndicator(macdCanvas, [
      { data: hist, color: "#8b98a5", label: "Hist", bars: true },
      { data: macd, color: "#388bfd", label: "MACD" },
      { data: signal, color: "#d29922", label: "Signal", dashed: true },
    ], [lo, hi]);
  }
  const stochCanvas = document.querySelector("#stochChart");
  const showStoch = document.querySelector("#indStochToggle")?.checked;
  stochCanvas.hidden = !showStoch;
  if (showStoch) {
    const st = stochSeries(series);
    drawIndicator(stochCanvas, [
      { data: st.k, color: "#388bfd", label: "%K" },
      { data: st.d, color: "#d29922", label: "%D", dashed: true },
    ], [0, 100]);
  }
  const atrCanvas = document.querySelector("#atrChart");
  const showAtr = document.querySelector("#indAtrToggle")?.checked;
  atrCanvas.hidden = !showAtr;
  if (showAtr) {
    const atr = atrSeries(series);
    const vals = atr.filter((v) => v != null);
    if (vals.length) drawIndicator(atrCanvas,
      [{ data: atr, color: "#bc8cff", label: "ATR14" }],
      [Math.min(0, ...vals), Math.max(...vals)]);
  }
}
function resolvedDrawings(series, extra) {
  const idx = new Map(series.map((p, i) => [p.date, i]));
  const out = drawings.filter((d) => idx.has(d.d1)).map((d) => ({
    type: d.type, i1: idx.get(d.d1), v1: d.v1,
    i2: d.d2 && idx.has(d.d2) ? idx.get(d.d2) : series.length - 1,
    v2: d.v2, label: d.label,
  }));
  if (extra) out.push(extra);
  return out;
}

function previewDrawing() {
  if (!pendingPt) return null;
  if (mousePt) return { type: drawTool, i1: pendingPt.i, v1: pendingPt.v, i2: mousePt.i, v2: mousePt.v };
  return { type: "pending", i1: pendingPt.i, v1: pendingPt.v };
}

function redrawChart() {
  if (!lastChartArgs || !curSeries.length) return;
  const canvas = document.querySelector("#chart");
  canvas._drawings = resolvedDrawings(curSeries, previewDrawing());
  const a = lastChartArgs;
  if (a.kind === "candles") drawCandles(canvas, a.series, a.hover, a.smaLines, a.pastTicks, a.logScale, canvas._drawings);
  else drawChart(canvas, a.series, a.hover, a.fc, a.smaLines, a.fan, a.markers, a.logScale, canvas._drawings);
}

function saveDrawings() {
  try { localStorage.setItem(`drawings:${symbol}`, JSON.stringify(drawings)); } catch { /* private mode */ }
  const el = document.querySelector("#drawMsg");
  if (el && !drawTool) el.textContent = drawings.length ? `${drawings.length} drawing(s) saved on this device.` : "";
}

function eventToPoint(e) {
  const canvas = document.querySelector("#chart");
  const sc = canvas._chartScale;
  if (!sc || !curSeries.length) return null;
  const r = canvas.getBoundingClientRect();
  const sx = (e.clientX - r.left) * (canvas.width / r.width);
  const sy = (e.clientY - r.top) * (canvas.height / r.height);
  const i = Math.max(0, Math.min(curSeries.length - 1, Math.round(sc.invertX(sx))));
  let v = sc.invertY(sy);
  if (document.querySelector("#magnetToggle")?.checked) {
    const bar = curSeries[i];
    const cands = [bar.open ?? bar.close, bar.high ?? bar.close,
                   bar.low ?? bar.close, bar.close];
    v = cands.reduce((best, c) => (Math.abs(c - v) < Math.abs(best - v) ? c : best), cands[0]);
  }
  return { i, date: curSeries[i].date, v };
}

document.querySelectorAll("[data-draw]").forEach((b) => b.addEventListener("click", () => {
  drawTool = drawTool === b.dataset.draw ? null : b.dataset.draw;
  pendingPt = null; mousePt = null;
  document.querySelectorAll("[data-draw]").forEach((x) =>
    x.classList.toggle("active", x.dataset.draw === drawTool));
  const msg = document.querySelector("#drawMsg");
  const two = ["trend", "fib", "rect", "measure"].includes(drawTool);
  msg.textContent = drawTool
    ? (two ? `${drawTool}: click two points on the chart.` : `${drawTool}: click on the chart.`)
    : "";
  redrawChart();
}));
document.querySelector("#drawUndo")?.addEventListener("click", () => {
  drawings.pop(); pendingPt = null; saveDrawings(); redrawChart();
});
document.querySelector("#drawClear")?.addEventListener("click", () => {
  drawings = []; pendingPt = null; saveDrawings(); redrawChart();
});
document.querySelector("#drawAlert")?.addEventListener("click", async () => {
  const msg = document.querySelector("#drawMsg");
  const line = [...drawings].reverse().find((d) => d.v1 != null);
  if (!line || !quote) { msg.textContent = "Draw a horizontal/trend line first."; return; }
  const condition = quote.price < line.v1 ? "above" : "below";
  const res = await fetch("/api/alerts", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, condition, target_price: line.v1 }) });
  const body = await res.json();
  msg.textContent = res.ok
    ? `Alert created: ${condition} ${fmt(line.v1, quote.currency)}.`
    : (body.error || "Could not create alert.");
});
const _chartCanvas = document.querySelector("#chart");
_chartCanvas.addEventListener("pointerdown", (e) => {
  if (!drawTool) return;
  const pt = eventToPoint(e);
  if (!pt) return;
  if (drawTool === "hline") {
    drawings.push({ type: "hline", d1: pt.date, v1: pt.v });
    saveDrawings(); redrawChart();
  } else if (drawTool === "text") {
    const label = prompt("Label text:");
    if (label) drawings.push({ type: "text", d1: pt.date, v1: pt.v, label });
    saveDrawings(); redrawChart();
  } else if (!pendingPt) {
    pendingPt = pt; mousePt = null; redrawChart();
  } else {
    drawings.push({ type: drawTool, d1: pendingPt.date, v1: pendingPt.v, d2: pt.date, v2: pt.v });
    pendingPt = null; mousePt = null;
    saveDrawings(); redrawChart();
  }
});
_chartCanvas.addEventListener("pointermove", (e) => {
  if (!pendingPt) return;
  mousePt = eventToPoint(e);
  if (mousePt) redrawChart();
});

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
document.querySelector("#indRsiToggle").addEventListener("change", loadChart);
document.querySelector("#indMacdToggle").addEventListener("change", loadChart);
["emaToggle", "bbToggle", "vwapToggle", "logToggle", "indStochToggle", "indAtrToggle"]
  .forEach((id) => document.querySelector("#" + id).addEventListener("change", loadChart));
document.querySelector("#replayToggle").addEventListener("change", loadChart);
document.querySelector("#replayRange").addEventListener("input", (e) => {
  replayIdx = parseInt(e.target.value, 10);
  document.querySelector("#replayToggle").checked = true;
  loadChart();
});
const replayStep = (d) => {
  const slider = document.querySelector("#replayRange");
  const max = parseInt(slider.max, 10) || 0;
  const cur = replayIdx ?? max;
  replayIdx = Math.min(max, Math.max(0, cur + d));
  document.querySelector("#replayToggle").checked = true;
  loadChart();
};
document.querySelector("#replayPrev").addEventListener("click", () => replayStep(-1));
document.querySelector("#replayNext").addEventListener("click", () => replayStep(1));
document.querySelector("#cstmPlot").addEventListener("click", async () => {
  const msg = document.querySelector("#cstmMsg");
  const expr = document.querySelector("#cstmFormula").value.trim();
  if (!expr) { customExpr = null; msg.textContent = ""; loadChart(); return; }
  try {
    const { series } = await (await fetch(`/api/stocks/${symbol}/history?range=${range}&format=ohlc`)).json();
    evalFormula(expr, series);  // validate before plotting
    customExpr = expr;
    msg.textContent = "";
  } catch (err) {
    customExpr = null;
    msg.textContent = err.message;
  }
  loadChart();
});
async function loadPrediction() {
  const p = await (await fetch(`/api/stocks/${symbol}/prediction?refresh=1`)).json();
  forecastPath = p.forecast_path || [];
  fanData = p.monte_carlo_fan || [];
  earnDaysTo = p.earnings?.days_to ?? null;
  divDaysTo = p.dividend?.days_to_ex ?? null;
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
       Trend: ${ind.trend} (strength ${ind.trend_strength} — ${ind.trend_strength_label}) · Vol regime: ${ind.volatility_regime} (${ind.volatility_percentile}th pctile)
       · 52w range ${fmt(ind.low_52w, p.currency)}…${fmt(ind.high_52w, p.currency)} (${sign(ind.pct_from_52w_high)}% from high)${p.beta_vs_country ? ` · β ${p.beta_vs_country.beta} vs ${p.beta_vs_country.correlation != null ? "basket (corr " + p.beta_vs_country.correlation + ")" : "basket"}` : ""}${p.multi_timeframe ? ` · MT: ${p.multi_timeframe.alignment} (${p.multi_timeframe.score})` : ""}</p>
    ${p.sector_relative ? `<p class="muted">Vs ${p.sector_relative.sector} peers (30d): <strong class="${p.sector_relative.by_horizon["30"].relative_change_pct >= 0 ? "up" : "down"}">${sign(p.sector_relative.by_horizon["30"].relative_change_pct)}%</strong> (${p.sector_relative.signal_30d} vs basket of ${p.sector_relative.peers.length})</p>` : ""}
    ${p.earnings?.post_earnings_window ? `<p class="down">Post-earnings window: reported ${p.earnings.last_date} (${p.earnings.days_since}d ago${p.earnings.last_surprise_pct != null ? ", surprise " + sign(p.earnings.last_surprise_pct) + "%" : ""}) — intervals widened ${p.earnings.widening_factor}× for earnings risk</p>` : ""}
    ${p.earnings?.next_date ? `<p class="${p.earnings.days_to <= 30 ? "down" : "muted"}">Next earnings ${p.earnings.next_date} (in ${p.earnings.days_to}d${p.earnings.eps_estimate != null ? ", EPS est " + p.earnings.eps_estimate : ""})${p.earnings.avg_abs_surprise_pct != null ? ` · hist. avg surprise ±${p.earnings.avg_abs_surprise_pct}%` : ""}${p.earnings.crosses_horizon["30"] ? " — inside the 30d horizon, intervals widened" : ""}</p>` : ""}
    ${p.earnings_move ? `<p class="muted">Expected earnings-day move ±${fmt(p.earnings_move.expected_move, p.currency)} (hist. avg reaction ${p.earnings_move.avg_abs_reaction_pct}%, ${p.earnings_move.events} events) — range ${fmt(p.earnings_move.range_low, p.currency)}…${fmt(p.earnings_move.range_high, p.currency)}${p.options_implied ? ` · options price ±${p.options_implied.implied_move_pct}% (${p.options_implied.implied_move_pct > p.earnings_move.avg_abs_reaction_pct ? "above" : "below"} historical avg)` : ""}</p>` : ""}
    ${p.dividend?.ex_date ? `<p class="muted">Ex-dividend ${p.dividend.ex_date} (in ${p.dividend.days_to_ex}d)${p.dividend.dividend_rate != null ? ` · rate ${fmt(p.dividend.dividend_rate, p.currency)}${p.current_price ? ` (~${(p.dividend.dividend_rate / p.current_price * 100).toFixed(2)}% yield)` : ""}` : ""}${p.dividend.payment_date ? ` · pays ${p.dividend.payment_date}` : ""}</p>` : ""}
    ${p.options_implied ? `<p class="muted">Options-implied move ±${p.options_implied.implied_move_pct}% (straddle $${p.options_implied.straddle_mid} @ strike ${p.options_implied.atm_strike}, expiry ${p.options_implied.expiry}${p.options_implied.atm_iv_pct != null ? ", ATM IV " + p.options_implied.atm_iv_pct + "%" : ""}${p.options_implied.iv_rv_ratio != null ? ", vs RV " + p.options_implied.realized_vol_30d_pct + "% (" + p.options_implied.iv_rv_ratio + "×)" : ""}${p.options_implied.iv_percentile_pct != null ? ", IV percentile " + p.options_implied.iv_percentile_pct + "%" : ""}${p.options_implied.put_call_oi_ratio != null ? ", P/C OI " + p.options_implied.put_call_oi_ratio : ""})</p>${p.options_implied.term_structure?.length > 1 ? `<p class="muted">IV term: ${p.options_implied.term_structure.map((t) => `${t.days}d ${t.atm_iv_pct}%`).join(" · ")}</p>` : ""}` : ""}
    <p class="muted">${p.method} ${p.disclaimer}</p>`;
  renderDriverBars(p.drivers);
}
function renderDriverBars(drivers) {
  const el = document.querySelector("#driverBars");
  if (!el) return;
  const items = drivers?.items || [];
  el.replaceChildren();
  if (!items.length) return;
  const maxAbs = Math.max(...items.map((d) => Math.abs(d.contribution_pct || 0)), 0.01);
  const heading = document.createElement("h3");
  heading.textContent =
    `Forecast drivers (${drivers.horizon_days}d, total ${sign(drivers.total_change_pct)}%)`;
  el.appendChild(heading);
  const side = (cls, pct) => {
    const wrap = document.createElement("span");
    wrap.className = `driver-side ${cls}`;
    const fill = document.createElement("span");
    fill.className = `driver-fill ${cls}`;
    fill.style.width = `${pct}%`;
    wrap.appendChild(fill);
    return wrap;
  };
  for (const d of items) {
    const v = d.contribution_pct || 0;
    const pct = Math.min(100, Math.abs(v) / maxAbs * 50);
    const row = document.createElement("div");
    row.className = "driver-row";
    const name = document.createElement("span");
    name.className = "driver-name";
    name.textContent = d.name == null ? "" : String(d.name);
    const bars = document.createElement("span");
    bars.className = "driver-bars";
    bars.append(side("neg", v < 0 ? pct : 0), side("pos", v >= 0 ? pct : 0));
    const pctEl = document.createElement("span");
    pctEl.className = `driver-pct ${v >= 0 ? "up" : "down"}`;
    pctEl.textContent = `${sign(v)}%`;
    const valEl = document.createElement("span");
    valEl.className = "muted driver-val";
    valEl.textContent = d.value == null ? "-" : String(d.value);
    row.append(name, bars, pctEl, valEl);
    el.appendChild(row);
  }
  const note = document.createElement("p");
  note.className = "muted";
  note.textContent =
    "Driver attributions sum to the predicted change; descriptive, not a separate model.";
  el.appendChild(note);
}
async function loadQuote() {
  quote = await (await fetch(`/api/stocks/${symbol}`)).json();
  document.querySelector("#price").textContent = fmt(quote.price, quote.currency);
  const el = document.querySelector("#changeLine");
  el.innerHTML = `<span class="${quote.change >= 0 ? "up" : "down"}">${sign(quote.change)} (${sign(quote.change_pct)}%) today</span> · ${quote.sector}`;
  const banner = document.querySelector("#staleBanner");
  const p = quote.provenance || {};
  const ageH = p.age_seconds == null ? null : p.age_seconds / 3600;
  if (p.freshness_state && p.freshness_state !== "live") {
    banner.hidden = false;
    const age = ageH == null ? "unknown age" : `${Math.round(ageH)}h ago`;
    banner.textContent = `Data state: ${p.freshness_state} - ${age} (${p.source || quote.data_source || "unknown source"}).`;
  } else {
    banner.hidden = true;
  }
  document.querySelector("#stats").innerHTML = [
    ["Open", fmt(quote.open, quote.currency)], ["Prev close", fmt(quote.prev_close, quote.currency)],
    ["Day high", fmt(quote.high, quote.currency)], ["Day low", fmt(quote.low, quote.currency)],
    ["Volume", quote.volume.toLocaleString()], ["Updated", new Date(quote.updated_at).toLocaleTimeString()],
    ["Data source", `${quote.data_source || p.source || "unknown"} (${p.freshness_state || "unknown"})`],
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

function drawMonthlyReturns(canvas, equity) {
  const byMonth = new Map(), byMonthBh = new Map();
  for (const p of equity || []) {
    if (p.date && p.value != null) byMonth.set(p.date.slice(0, 7), p.value);
    if (p.date && p.buyhold != null) byMonthBh.set(p.date.slice(0, 7), p.buyhold);
  }
  const months = [...byMonth.keys()];
  canvas.hidden = months.length < 2;
  if (months.length < 2) return;
  const vals = months.map((m) => byMonth.get(m));
  const rets = vals.map((v, i) => (v / (i ? vals[i - 1] : 100) - 1) * 100);
  const bhVals = months.map((m) => byMonthBh.get(m));
  const bhRets = bhVals.map((v, i) => (v == null || (i && bhVals[i - 1] == null)) ? null
    : (v / (i ? bhVals[i - 1] : 100) - 1) * 100);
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

function renderBtStats(bt) {
  const stats = document.querySelector("#backtestStats");
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  stats.innerHTML = [
    card("Final value (from 100)", bt.final_value),
    card("Strategy return", `<span class="${bt.total_return_pct >= 0 ? "up" : "down"}">${sign(bt.total_return_pct)}%</span>${bt.cagr_pct != null ? ` <small>(CAGR ${sign(bt.cagr_pct)}%)</small>` : ""}`),
    card("Buy & hold", `<span class="${bt.buyhold_return_pct >= 0 ? "up" : "down"}">${sign(bt.buyhold_return_pct)}%</span>`),
    card("Max drawdown", `${bt.max_drawdown_pct}% <small>(${bt.max_dd_duration_bars} bars peak→trough)</small>`),
    card("Trades", `${bt.n_trades} <small>(${bt.exposure_pct}% time in market)</small>`),
    ...(bt.closed_trades ? [card("Win rate",
      `${bt.win_rate_pct}% <small>(${bt.closed_trades} closed · avg win ${bt.avg_win_pct ?? "—"}% / avg loss ${bt.avg_loss_pct ?? "—"}%)</small>`)] : []),
    ...(bt.mc_final_p50 != null ? [card("Trade Monte Carlo",
      `${bt.mc_final_p50} <small>(p5 ${bt.mc_final_p5} – p95 ${bt.mc_final_p95}, shuffled closed trades)</small>`)] : []),
    ...(bt.margin_used != null ? [card("Peak margin used",
      `${bt.margin_used}${bt.margin_blocked ? ` <small>(${bt.margin_blocked} entries blocked by margin)</small>` : ""}`)] : []),
    ...(bt.borrow_cost != null && bt.borrow_cost > 0 ? [card("Borrow cost", bt.borrow_cost)] : []),
    ...(bt.sharpe_ratio != null ? [card("Sharpe / Sortino",
      `${bt.sharpe_ratio}${bt.sortino_ratio != null ? ` / ${bt.sortino_ratio}` : ""}${bt.cagr_pct != null && bt.max_drawdown_pct < 0 ? ` <small>(Calmar ${(bt.cagr_pct / Math.abs(bt.max_drawdown_pct)).toFixed(2)})</small>` : ""}`)] : []),
  ].join("");
}

async function loadBacktest() {
  const data = Object.fromEntries(new FormData(document.querySelector("#backtestForm")));
  const res = await fetch(`/api/stocks/${symbol}/backtest?fast=${data.fast}&slow=${data.slow}&fee=${data.fee}&strategy=${data.strategy || "sma"}&slippage=${data.slippage ?? 0}&entry=${encodeURIComponent(data.entry || "")}&exit=${encodeURIComponent(data.exit || "")}&short=${data.short ? 1 : 0}&pyramid=${data.pyramid ? 1 : 0}&exec=${data.exec || "close"}&sl=${data.sl || 0}&tp=${data.tp || 0}&trail=${data.trail || 0}&limit=${data.limit || 0}&cps=${data.cps || 0}&margin=${data.margin || 100}&borrow=${data.borrow || 0}`);
  const bt = await res.json();
  if (!res.ok) { document.querySelector("#backtestStats").innerHTML = `<p class="down">${bt.error}</p>`; return; }
  renderBtStats(bt);
  drawEquity(document.querySelector("#btChart"), bt.equity);
  drawMonthlyReturns(document.querySelector("#btMonthly"), bt.equity);
}
document.querySelector("#intraBtBtn").addEventListener("click", async () => {
  const data = Object.fromEntries(new FormData(document.querySelector("#backtestForm")));
  const interval = document.querySelector("#intraInterval").value;
  const res = await fetch(`/api/stocks/${symbol}/backtest/intraday?interval=${interval}&days=5&fast=${data.fast}&slow=${data.slow}&fee=${data.fee}&strategy=${data.strategy || "sma"}&slippage=${data.slippage ?? 0}&entry=${encodeURIComponent(data.entry || "")}&exit=${encodeURIComponent(data.exit || "")}&short=${data.short ? 1 : 0}&pyramid=${data.pyramid ? 1 : 0}&exec=${data.exec || "close"}&sl=${data.sl || 0}&tp=${data.tp || 0}&trail=${data.trail || 0}&limit=${data.limit || 0}&cps=${data.cps || 0}&margin=${data.margin || 100}&borrow=${data.borrow || 0}`);
  const bt = await res.json();
  const stats = document.querySelector("#backtestStats");
  if (!res.ok) { stats.innerHTML = `<p class="down">${bt.error}</p>`; return; }
  renderBtStats(bt);
  drawEquity(document.querySelector("#btChart"), bt.equity);
  drawMonthlyReturns(document.querySelector("#btMonthly"), bt.equity);
});
document.querySelector("#backtestForm").addEventListener("submit", (e) => {
  e.preventDefault(); loadBacktest();
});
{  // Initialize backtest form from share-link URL params (bt_strategy etc.)
  const sp = new URLSearchParams(location.search);
  const form = document.querySelector("#backtestForm");
  for (const [param, field] of [["bt_strategy", "strategy"], ["bt_fast", "fast"],
                                ["bt_slow", "slow"], ["bt_fee", "fee"],
                                ["bt_slippage", "slippage"], ["bt_sort", "optSort"]]) {
    const v = sp.get(param);
    if (v != null && form.elements[field]) form.elements[field].value = v;
  }
}
document.querySelector("#btShareBtn").addEventListener("click", async () => {
  const data = Object.fromEntries(new FormData(document.querySelector("#backtestForm")));
  const params = new URLSearchParams({
    bt_strategy: data.strategy || "sma", bt_fast: data.fast, bt_slow: data.slow,
    bt_fee: data.fee, bt_slippage: data.slippage ?? 0, bt_sort: data.optSort || "return",
  });
  const url = `${location.pathname}?${params}`;
  history.replaceState(null, "", url);
  const msg = document.querySelector("#btShareMsg");
  try {
    await navigator.clipboard.writeText(new URL(url, location.origin).href);
    msg.textContent = "Share link copied.";
  } catch {
    msg.textContent = "Link in address bar — copy it from there.";
  }
});
async function loadSavedBacktests() {
  try {
    const rows = await (await fetch("/api/backtests")).json();
    const mine = (Array.isArray(rows) ? rows : []).filter((b) => b.symbol === symbol);
    document.querySelector("#savedBacktests").innerHTML = mine.length
      ? `<strong>Saved runs:</strong> ` + mine.map((b) => {
          const strat = b.strategy || "sma";
          const label = strat === "sma" ? `${b.fast}/${b.slow} SMA`
            : strat === "macd" ? `${b.fast}/${b.slow} MACD`
            : strat === "rsi" ? `RSI${b.fast}` : strat === "custom" ? "Custom" : `BB${b.fast}`;
          return `${label} → ${sign(b.total_return_pct)}%` +
            `${b.win_rate_pct != null ? ` (win ${b.win_rate_pct}%)` : ""}${b.sharpe_ratio != null ? ` · Sharpe ${b.sharpe_ratio}` : ""} ` +
            `(<button data-btexport="${b.id}">export</button> <button data-delbt="${b.id}">delete</button>)`;
        }).join(" · ")
      : "";
  } catch { /* saved list is best-effort */ }
}
document.querySelector("#saveBacktestBtn").addEventListener("click", async () => {
  const data = Object.fromEntries(new FormData(document.querySelector("#backtestForm")));
  await fetch(`/api/stocks/${symbol}/backtest/save`, { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  loadSavedBacktests();
});
document.querySelector("#savedBacktests").addEventListener("click", async (e) => {
  const exp = e.target.closest("[data-btexport]");
  if (exp) {
    const d = await (await fetch(`/api/backtests/${exp.dataset.btexport}/export`)).json();
    const blob = new Blob([JSON.stringify(d, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `backtest-${d.symbol || symbol}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
    return;
  }
  const b = e.target.closest("[data-delbt]");
  if (!b) return;
  await fetch(`/api/backtests/${b.dataset.delbt}`, { method: "DELETE" });
  loadSavedBacktests();
});
document.querySelector("#btImportFile").addEventListener("change", async (e) => {
  const msg = document.querySelector("#btImportMsg");
  const file = e.target.files[0];
  if (!file) return;
  try {
    const payload = JSON.parse(await file.text());
    const res = await fetch("/api/backtests/import", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const out = await res.json();
    msg.textContent = res.ok ? "Run imported and saved." : out.error;
    if (res.ok) loadSavedBacktests();
  } catch {
    msg.textContent = "Could not parse that JSON file.";
  }
});
document.querySelector("#stratExportBtn")?.addEventListener("click", async () => {
  const form = document.querySelector("#backtestForm");
  const data = Object.fromEntries(new FormData(form));
  const msg = document.querySelector("#stratMsg");
  try {
    const res = await fetch("/api/strategies/export", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: `${symbol}-${data.strategy || "custom"}`,
        entry: data.entry || "", exit: data.exit || "",
        params: { fast: Number(data.fast) || undefined, slow: Number(data.slow) || undefined },
        config: {
          fee_pct: Number(data.fee) || 0, slippage_pct: Number(data.slippage) || 0,
          exec: data.exec || "close", allow_short: !!data.short,
          pyramiding: !!data.pyramid,
        },
      }),
    });
    const doc = await res.json();
    if (!res.ok) { msg.textContent = doc.error || "Export failed"; return; }
    const blob = new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `strategy-${symbol}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
    msg.textContent = "Strategy exported.";
  } catch { msg.textContent = "Export failed."; }
});
document.querySelector("#stratImportBtn")?.addEventListener("click", () =>
  document.querySelector("#stratImportFile").click());
document.querySelector("#stratImportFile")?.addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const msg = document.querySelector("#stratMsg");
  try {
    const payload = JSON.parse(await file.text());
    const res = await fetch("/api/strategies/import", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const doc = await res.json();
    if (!res.ok) { msg.textContent = doc.error || "Import failed"; return; }
    const form = document.querySelector("#backtestForm");
    form.elements.strategy.value = "custom";
    form.elements.entry.value = doc.entry || "";
    form.elements.exit.value = doc.exit || "";
    const params = doc.params || {};
    if (params.fast != null) form.elements.fast.value = params.fast;
    if (params.slow != null) form.elements.slow.value = params.slow;
    const cfg = doc.config || {};
    if (cfg.fee_pct != null) form.elements.fee.value = cfg.fee_pct;
    if (cfg.slippage_pct != null) form.elements.slippage.value = cfg.slippage_pct;
    if (cfg.exec) form.elements.exec.value = cfg.exec;
    form.elements.short.checked = !!cfg.allow_short;
    form.elements.pyramid.checked = !!cfg.pyramiding;
    msg.textContent = "Strategy imported into the form.";
  } catch { msg.textContent = "Could not parse that JSON file."; }
});
document.querySelector("#chartPngBtn").addEventListener("click", () => {
  const a = document.createElement("a");
  a.href = document.querySelector("#chart").toDataURL("image/png");
  a.download = `${symbol}-chart.png`;
  a.click();
});
document.querySelector("#optimizeBtn").addEventListener("click", async () => {
  const form = document.querySelector("#backtestForm");
  const fee = form.querySelector("[name=fee]").value;
  const slip = form.querySelector("[name=slippage]").value;
  const strategy = form.querySelector("[name=strategy]").value || "sma";
  const out = document.querySelector("#optResults");
  out.innerHTML = `<p class="muted">Searching parameter grid…</p>`;
  const sortBy = form.querySelector("[name=optSort]").value;
  const d = await (await fetch(`/api/stocks/${symbol}/backtest/optimize?fee=${fee}&strategy=${strategy}&slippage=${slip}&sort=${sortBy}`)).json();
  if (d.error) { out.innerHTML = `<p class="down">${d.error}</p>`; return; }
  const label = (r) => r.period != null && r.oversold != null ? `RSI${r.period} ${r.oversold}/${r.overbought}`
    : r.period != null && r.mult != null ? `BB${r.period} ${r.mult}σ`
    : r.signal != null ? `${r.fast}/${r.slow}/${r.signal}`
    : `${r.fast}/${r.slow}`;
  out.innerHTML = `<p class="muted">Top ${strategy.toUpperCase()} parameters by ${d.sort === "robust" ? "worse of train/test halves (robust)" : `first-half (train) ${d.sort === "sharpe" ? "Sharpe" : d.sort === "sortino" ? "Sortino" : d.sort === "calmar" ? "Calmar" : "return"}`} — trust only those that also held up on the second half (test). ${d.warning}</p>
    <table class="stocks"><thead><tr><th>Params</th><th>Train ${d.sort === "sortino" ? "Sortino" : d.sort === "calmar" ? "Calmar" : "Sharpe"}</th><th>Train %</th><th>Test %</th><th>Full %</th><th>Max DD %</th></tr></thead>
    <tbody>${d.top.map((r) => `<tr><td>${label(r)}</td><td>${d.sort === "sortino" ? (r.train_sortino ?? "—") : d.sort === "calmar" ? (r.train_calmar ?? "—") : (r.train_sharpe ?? "—")}</td>
      <td class="${r.train_return_pct >= 0 ? "up" : "down"}">${sign(r.train_return_pct)}%</td>
      <td class="${r.test_return_pct >= 0 ? "up" : "down"}">${sign(r.test_return_pct)}%</td>
      <td class="${r.full_return_pct >= 0 ? "up" : "down"}">${sign(r.full_return_pct)}%</td>
      <td>${r.max_drawdown_pct}%</td></tr>`).join("")}</tbody></table>`;
});

document.querySelector("#wfBtn").addEventListener("click", async () => {
  const form = document.querySelector("#backtestForm");
  const fee = form.querySelector("[name=fee]").value;
  const slip = form.querySelector("[name=slippage]").value;
  const strategy = form.querySelector("[name=strategy]").value || "sma";
  const out = document.querySelector("#wfResults");
  out.innerHTML = `<p class="muted">Running walk-forward (${strategy.toUpperCase()}, 5 windows)…</p>`;
  const d = await (await fetch(`/api/stocks/${symbol}/backtest/walkforward?fee=${fee}&strategy=${strategy}&slippage=${slip}&windows=5`)).json();
  if (d.error) { out.innerHTML = `<p class="down">${d.error}</p>`; return; }
  const label = (r) => r.period != null && r.oversold != null ? `RSI${r.period} ${r.oversold}/${r.overbought}`
    : r.period != null && r.mult != null ? `BB${r.period} ${r.mult}σ`
    : r.signal != null ? `${r.fast}/${r.slow}/${r.signal}`
    : `${r.fast}/${r.slow}`;
  const s = d.adaptive_summary || {};
  out.innerHTML = `<p class="muted">Walk-forward (${d.windows_evaluated} expanding windows, ${d.evaluated} parameter sets). Adaptive re-pick: mean test ${sign(s.mean_test_return_pct ?? 0)}% · median ${sign(s.median_test_return_pct ?? 0)}% · worst ${sign(s.worst_test_return_pct ?? 0)}% · positive ${s.positive_windows ?? 0}/${d.windows_evaluated}. ${d.warning || ""}</p>
    <table class="stocks"><thead><tr><th>Window</th><th>Test period</th><th>Chosen params</th><th>Train %</th><th>Test %</th><th>Test Sharpe</th></tr></thead>
    <tbody>${(d.adaptive_windows || []).map((w) => `<tr><td>${w.window}</td><td>${w.test_start_date} → ${w.test_end_date}</td><td>${label(w.chosen)}</td>
      <td class="${w.train_return_pct >= 0 ? "up" : "down"}">${sign(w.train_return_pct)}%</td>
      <td class="${w.test_return_pct >= 0 ? "up" : "down"}">${sign(w.test_return_pct)}%</td>
      <td>${w.test_sharpe ?? "—"}</td></tr>`).join("")}</tbody></table>
    <p class="muted">Best fixed parameters by mean out-of-sample return:</p>
    <table class="stocks"><thead><tr><th>Params</th><th>Mean test %</th><th>Median %</th><th>Worst %</th><th>Positive windows</th></tr></thead>
    <tbody>${(d.fixed_top || []).map((r) => `<tr><td>${label(r)}</td>
      <td class="${r.mean_test_return_pct >= 0 ? "up" : "down"}">${sign(r.mean_test_return_pct)}%</td>
      <td class="${r.median_test_return_pct >= 0 ? "up" : "down"}">${sign(r.median_test_return_pct)}%</td>
      <td class="${r.worst_test_return_pct >= 0 ? "up" : "down"}">${sign(r.worst_test_return_pct)}%</td>
      <td>${r.positive_windows}/${d.windows_evaluated}</td></tr>`).join("")}</tbody></table>`;
});

document.querySelector("#alertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = symbol; data.target_price = parseFloat(data.target_price);
  data.trailing_pct = parseFloat(data.trailing_pct);
  if (Number.isNaN(data.trailing_pct)) delete data.trailing_pct;
  if (Number.isNaN(data.target_price)) delete data.target_price;
  const res = await fetch("/api/alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  const body = await res.json();
  document.querySelector("#alertMsg").textContent = res.ok
    ? `Alert created: ${body.condition} ${fmt(body.target_price, body.currency)} — now ${body.status}.`
    : body.error;
});
document.querySelector("#stratAlertFormStock")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  if (!data.entry) {
    const bt = Object.fromEntries(new FormData(document.querySelector("#backtestForm")));
    data.entry = bt.entry || ""; data.exit = data.exit || bt.exit || "";
  }
  const res = await fetch("/api/strategy-alerts", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, entry: data.entry, exit: data.exit || "" }) });
  const body = await res.json();
  document.querySelector("#stratAlertMsgStock").textContent = res.ok
    ? `Strategy alert watching ${symbol} (last signal: ${body.last_signal ?? "none"}${body.last_trade_date ? ` on ${body.last_trade_date}` : ""}).`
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
      <div><dt>P/E ratio</dt><dd>${f.pe_ratio ?? "—"}${f.pe_percentile != null ? ` (${f.pe_percentile}th pctile)` : ""}</dd></div>
      <div><dt>Dividend yield</dt><dd>${f.dividend_yield == null ? "—" : f.dividend_yield + "%"}</dd></div>
      <div><dt>Data</dt><dd>${f.cached ? "Cached " + new Date(f.fetched_at).toLocaleString() : "Not fetched yet"}</dd></div>
      <div><dt>Next ex-dividend</dt><dd>${div.ex_date ? `${div.ex_date} (in ${div.days_to_ex}d)` : "—"}</dd></div>
      <div><dt>Analyst target</dt><dd>${f.target_mean != null ? fmt(f.target_mean, cur) + (f.target_upside_pct != null ? ` (${sign(f.target_upside_pct)}%)` : "") : "—"}</dd></div>
      <div><dt>Recommendation</dt><dd>${f.recommendation_mean != null ? f.recommendation_mean + " / 5" : "—"}${f.analyst_count ? ` (${f.analyst_count} analysts)` : ""}</dd></div>
      ${f.return_on_equity_pct != null ? `<div><dt>ROE</dt><dd>${f.return_on_equity_pct}%</dd></div>` : ""}
      ${f.debt_to_equity != null ? `<div><dt>Debt/Equity</dt><dd>${f.debt_to_equity}</dd></div>` : ""}
      ${f.revenue_growth_pct != null ? `<div><dt>Revenue growth</dt><dd>${sign(f.revenue_growth_pct)}%</dd></div>` : ""}
      ${f.gross_margin_pct != null ? `<div><dt>Gross margin</dt><dd>${f.gross_margin_pct}%</dd></div>` : ""}
      ${f.operating_margin_pct != null ? `<div><dt>Operating margin</dt><dd>${f.operating_margin_pct}%</dd></div>` : ""}
      ${f.profit_margin_pct != null ? `<div><dt>Profit margin</dt><dd>${f.profit_margin_pct}%</dd></div>` : ""}
      ${f.industry ? `<div><dt>Industry</dt><dd>${f.industry}</dd></div>` : ""}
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
function drawRatioTrend(canvas, finRows) {
  const series = [
    { label: "ROE %", color: "#388bfd", values: finRows.map((r) => r.equity ? (r.net_income ?? 0) / r.equity * 100 : null) },
    { label: "Debt/Equity %", color: "#d29922", values: finRows.map((r) => r.equity ? (r.total_debt ?? 0) / r.equity * 100 : null) },
  ];
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  ctx.font = "11px system-ui";
  series.forEach((s, si) => {
    const vals = s.values.filter((v) => v != null);
    if (vals.length < 2) return;
    const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
    const X = (i) => 8 + (i / (s.values.length - 1)) * (W - 90);
    const Y = (v) => 10 + (1 - (v - lo) / span) * (H - 30);
    ctx.beginPath();
    s.values.forEach((v, i) => { if (v != null) (i === 0 ? ctx.moveTo(X(i), Y(v)) : ctx.lineTo(X(i), Y(v))); });
    ctx.strokeStyle = s.color; ctx.lineWidth = 1.5; ctx.stroke();
    ctx.fillStyle = s.color;
    ctx.fillText(`${s.label} ${lo.toFixed(1)}–${hi.toFixed(1)}`, 10, 14 + si * 13);
  });
}

async function loadFinancials() {
  const panel = document.querySelector("#financialsPanel");
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/financials`)).json();
    const qd = await (await fetch(`/api/stocks/${symbol}/quarterly`)).json().catch(() => ({}));
    const qrows = (qd.quarterly || []).slice(-6).reverse();
    const rows = (d.financials || []).slice(-5).reverse();
    const cfmt = (v) => v == null ? "—" : new Intl.NumberFormat("en",
      { style: "currency", currency: quote?.currency || "USD", notation: "compact", maximumFractionDigits: 2 }).format(v);
    const sh = (d.shareholding || []).slice(-1)[0];
    panel.innerHTML = `
      <h3>Financial statements</h3>
      ${rows.length ? `<table class="stocks"><thead><tr><th>Fiscal date</th><th>Revenue</th><th>Net income</th><th>Total debt</th><th>Cash</th><th>Equity</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${r.date}</td><td>${cfmt(r.revenue)}</td><td>${cfmt(r.net_income)}</td><td>${cfmt(r.total_debt)}</td><td>${cfmt(r.cash)}</td><td>${cfmt(r.equity)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No statements cached yet.</p>`}
      ${sh ? `<p class="muted">Shareholding ${sh.quarter}: Promoter ${sh.promoter_pct ?? "—"}% · FII ${sh.fii_pct ?? "—"}% · DII ${sh.dii_pct ?? "—"}% · Public ${sh.public_pct ?? "—"}%</p>` : ""}
      ${(d.financials || []).length >= 2 ? `<canvas id="ratioTrend" width="1000" height="140" role="img" aria-label="ROE and debt-to-equity trend"></canvas>
      <p class="muted">Annual ROE % (blue) and Debt/Equity % (orange), each auto-scaled.</p>` : ""}
      <h3>Quarterly statements</h3>
      ${qrows.length ? `<table class="stocks"><thead><tr><th>Quarter date</th><th>Revenue</th><th>Net income</th><th>Total debt</th><th>Cash</th><th>Equity</th></tr></thead>
      <tbody>${qrows.map((r) => `<tr><td>${r.date}</td><td>${cfmt(r.revenue)}</td><td>${cfmt(r.net_income)}</td><td>${cfmt(r.total_debt)}</td><td>${cfmt(r.cash)}</td><td>${cfmt(r.equity)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No quarterly statements from provider.</p>`}
      <p><button id="finRefreshBtn" type="button">Refresh statements</button>
      <span id="finMsg" class="muted"></span></p>`;
    const trendCanvas = document.querySelector("#ratioTrend");
    if (trendCanvas) drawRatioTrend(trendCanvas, d.financials || []);
  } catch { panel.innerHTML = `<p class="muted">Statements unavailable.</p>`; }
}

async function loadInsiderHolders() {
  const panel = document.querySelector("#insiderPanel");
  if (!panel) return;
  try {
    const [ins, hold] = await Promise.all([
      (await fetch(`/api/stocks/${symbol}/insider`)).json().catch(() => ({})),
      (await fetch(`/api/stocks/${symbol}/holders`)).json().catch(() => ({})),
    ]);
    const txns = (ins.transactions || []).slice(0, 10);
    const holders = (hold.holders || []).slice(0, 10);
    const fmtBig = (v) => v == null ? "—" : new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(v);
    panel.innerHTML = `
      <h3>Insider transactions &amp; institutional holders</h3>
      ${txns.length ? `<table class="stocks"><thead><tr><th>Date</th><th>Insider</th><th>Transaction</th><th>Shares</th><th>Value</th></tr></thead>
      <tbody>${txns.map((r) => `<tr><td>${r.date ?? "—"}</td><td>${r.insider ?? "—"}</td><td>${r.transaction ?? "—"}</td><td>${fmtBig(r.shares)}</td><td>${fmtBig(r.value)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No insider transactions from provider.</p>`}
      ${holders.length ? `<table class="stocks"><thead><tr><th>Holder</th><th>Shares</th><th>% out</th><th>Value</th><th>Reported</th></tr></thead>
      <tbody>${holders.map((r) => `<tr><td>${r.holder}</td><td>${fmtBig(r.shares)}</td><td>${r.pct_out ?? "—"}</td><td>${fmtBig(r.value)}</td><td>${r.date_reported ?? "—"}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No institutional holders from provider.</p>`}
      <p><button id="ihRefreshBtn" type="button">Refresh insider/holders</button>
      <span id="ihMsg" class="muted"></span></p>`;
  } catch { panel.innerHTML = `<p class="muted">Insider/holder data unavailable.</p>`; }
}
document.querySelector("#insiderPanel")?.addEventListener("click", async (e) => {
  if (!e.target.closest("#ihRefreshBtn")) return;
  const msg = document.querySelector("#ihMsg");
  msg.textContent = "Fetching…";
  await fetch(`/api/stocks/${symbol}/insider/refresh`, { method: "POST" });
  await fetch(`/api/stocks/${symbol}/holders/refresh`, { method: "POST" });
  loadInsiderHolders();
});
document.querySelector("#financialsPanel").addEventListener("click", async (e) => {
  if (!e.target.closest("#finRefreshBtn")) return;
  const msg = document.querySelector("#finMsg");
  msg.textContent = "Fetching statements…";
  await fetch(`/api/stocks/${symbol}/financials/refresh`, { method: "POST" });
  loadFundamentals();
  loadFinancials();
});
async function loadBrokerQuote() {
  const el = document.querySelector("#brokerQuote");
  if (!el) return;
  try {
    const d = await (await fetch(`/api/broker-quote?symbol=${encodeURIComponent(symbol)}`)).json();
    if (d.configured && d.price != null) {
      el.textContent = `Your broker (${d.provider}): ${fmt(d.price, quote?.currency)}`
        + (d.timestamp ? ` · quote timestamp ${d.timestamp}` : "");
    } else if (d.error) {
      el.textContent = "Broker quote unavailable: " + d.error;
    }
  } catch { /* BYOK is optional */ }
}

async function loadCorpActions() {
  const panel = document.querySelector("#corpActionsPanel");
  if (!panel) return;
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/corporate-actions`)).json();
    const cur = quote?.currency || "USD";
    const divs = (d.dividends || []).slice(-8).reverse();
    const splits = (d.splits || []).slice(-8).reverse();
    panel.innerHTML = `
      <h3>Dividends &amp; splits history</h3>
      ${divs.length ? `<table class="stocks"><thead><tr><th>Ex-date</th><th>Amount</th></tr></thead>
      <tbody>${divs.map((r) => `<tr><td>${r.date}</td><td>${fmt(r.amount, cur)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No dividend history from provider.</p>`}
      ${splits.length ? `<table class="stocks"><thead><tr><th>Split date</th><th>Ratio</th></tr></thead>
      <tbody>${splits.map((r) => `<tr><td>${r.date}</td><td>${r.ratio}:1</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted">No split history from provider.</p>`}
      <p><button id="corpRefreshBtn" type="button">Refresh history</button>
      <span id="corpMsg" class="muted"></span></p>`;
  } catch { panel.innerHTML = `<p class="muted">Dividend/split history unavailable.</p>`; }
}
document.querySelector("#corpActionsPanel")?.addEventListener("click", async (e) => {
  if (!e.target.closest("#corpRefreshBtn")) return;
  const msg = document.querySelector("#corpMsg");
  msg.textContent = "Fetching history…";
  await fetch(`/api/stocks/${symbol}/corporate-actions/refresh`, { method: "POST" });
  loadCorpActions();
});
function drawSentiment(canvas, points) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const X = (i) => 8 + (i / Math.max(1, points.length - 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v + 1) / 2) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  [1, 0, -1].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v > 0 ? "+" + v : "" + v, W - 56, Y(v) + 4);
  });
  ctx.beginPath();
  points.forEach((p, i) => (i ? ctx.lineTo(X(i), Y(p.sentiment)) : ctx.moveTo(X(i), Y(p.sentiment))));
  ctx.strokeStyle = "#388bfd"; ctx.lineWidth = 2; ctx.stroke();
  points.forEach((p, i) => {
    ctx.beginPath(); ctx.arc(X(i), Y(p.sentiment), 3, 0, Math.PI * 2);
    ctx.fillStyle = p.sentiment > 0.2 ? "#2ea043" : p.sentiment < -0.2 ? "#f85149" : "#8b98a5";
    ctx.fill();
  });
}

async function loadNews() {
  const panel = document.querySelector("#newsPanel");
  try {
    let d = await (await fetch(`/api/stocks/${symbol}/news`)).json();
    if (!d.items || !d.items.length) {
      await fetch(`/api/stocks/${symbol}/news/refresh`, { method: "POST" });
      d = await (await fetch(`/api/stocks/${symbol}/news`)).json();
    }
    panel.innerHTML = "";
    if (!d.items || !d.items.length) {
      panel.innerHTML = `<p class="muted">No recent headlines cached.</p>`;
      return;
    }
    const sentPoints = d.items.filter((i) => i.sentiment != null)
      .slice().sort((a, b) => String(a.published_at || "").localeCompare(String(b.published_at || "")));
    const wrap = document.querySelector("#sentimentWrap");
    wrap.hidden = sentPoints.length < 2;
    if (sentPoints.length > 1) drawSentiment(document.querySelector("#sentimentChart"), sentPoints);
    const ul = document.createElement("ul");
    for (const item of d.items) {
      const li = document.createElement("li");
      const dot = document.createElement("span");
      dot.textContent = item.sentiment > 0.2 ? "● " : item.sentiment < -0.2 ? "● " : "○ ";
      dot.className = item.sentiment > 0.2 ? "up" : item.sentiment < -0.2 ? "down" : "muted";
      li.appendChild(dot);
      const a = document.createElement("a");
      a.textContent = item.title;
      if (item.link) { a.href = item.link; a.target = "_blank"; a.rel = "noopener noreferrer"; }
      li.appendChild(a);
      const meta = document.createElement("span");
      meta.className = "muted";
      meta.textContent = ` — ${item.publisher || ""} ${item.published_at ? new Date(item.published_at).toLocaleString() : ""}`;
      li.appendChild(meta);
      if (item.summary) {
        const s = document.createElement("div");
        s.className = "muted";
        s.textContent = item.summary;
        li.appendChild(s);
      }
      ul.appendChild(li);
    }
    panel.appendChild(ul);
  } catch { panel.innerHTML = `<p class="muted">News unavailable.</p>`; }
}

async function loadNarrative() {
  const panel = document.querySelector("#narrativePanel");
  if (!panel) return;
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/narrative`)).json();
    if (d.error) { panel.innerHTML = `<p class="muted">${d.error}</p>`; return; }
    const badge = d.llm_enabled ? (d.grounded ? "local LLM (grounded)" : "local LLM (fallback)")
      : "template (LLM off)";
    panel.innerHTML = `<p>${d.narrative}</p><p class="muted">Source: ${badge}${d.fallback_reason ? ` &middot; ${d.fallback_reason}` : ""}</p>`;
  } catch { panel.innerHTML = `<p class="muted">Narrative unavailable.</p>`; }
}

async function loadPeers() {
  const panel = document.querySelector("#peersPanel");
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/correlated-peers`)).json();
    panel.innerHTML = "";
    if (!d.peers || !d.peers.length) {
      panel.innerHTML = `<p class="muted">No peer data.</p>`;
      return;
    }
    const ul = document.createElement("ul");
    for (const p of d.peers) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = `/stock/${p.symbol}`;
      a.textContent = `${p.symbol} (${p.correlation ?? "—"})`;
      li.appendChild(a);
      const meta = document.createElement("span");
      meta.className = "muted";
      meta.textContent = ` — ${p.name} · ${p.sector}`;
      li.appendChild(meta);
      ul.appendChild(li);
    }
    panel.appendChild(ul);
  } catch { panel.innerHTML = `<p class="muted">Peer data unavailable.</p>`; }
}

async function loadPeerCompare() {
  const panel = document.querySelector("#peerComparePanel");
  if (!panel) return;
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/peer-comparison`)).json();
    if (d.error) { panel.innerHTML = `<p class="muted">${d.error}</p>`; return; }
    const fields = d.fields || [];
    const cell = (v) => (v == null ? "&mdash;" : v);
    panel.innerHTML = `<p class="muted">Sector ${d.sector || "&mdash;"} &middot; market-cap band ${d.market_cap_band}</p>
      <table class="stocks"><thead><tr><th>Symbol</th>${fields.map((f) => `<th>${f.label}</th>`).join("")}</tr></thead>
      <tbody>${(d.peers || []).map((r) => `<tr><td>${r.is_target ? `<strong>${r.symbol}</strong>` : `<a href="/stock/${r.symbol}">${r.symbol}</a>`}</td>${fields.map((f) => `<td>${cell(r[f.key])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  } catch { panel.innerHTML = `<p class="muted">Peer comparison unavailable.</p>`; }
}

async function loadSegments() {
  const panel = document.querySelector("#segmentsPanel");
  if (!panel) return;
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/segments`)).json();
    if (d.error) { panel.innerHTML = `<p class="muted">${d.error}</p>`; return; }
    if (!d.segments || !d.segments.length) {
      panel.innerHTML = `<p class="muted">${d.message || "No segment revenue breakdown available for this symbol."}</p>`;
      return;
    }
    panel.innerHTML = `<table class="stocks"><thead><tr><th>Segment</th><th>Revenue</th><th>Share</th></tr></thead>
      <tbody>${d.segments.map((s) => `<tr><td>${s.name}</td><td>${s.revenue ?? "&mdash;"}</td><td>${s.share_pct != null ? s.share_pct + "%" : "&mdash;"}</td></tr>`).join("")}</tbody></table>
      <p class="muted">Cached ${d.fetched_at || "&mdash;"} (24h TTL).</p>`;
  } catch { panel.innerHTML = `<p class="muted">Segment data unavailable.</p>`; }
}

function drawPredHistory(canvas, points) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const vals = points.map((p) => p.change_pct);
  const min = Math.min(0, ...vals), max = Math.max(0, ...vals), span = max - min || 1;
  const X = (i) => 8 + (i / Math.max(1, points.length - 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - min) / span) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  [min, 0, max].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(1) + "%", W - 56, Y(v) + 4);
  });
  ctx.beginPath();
  points.forEach((p, i) => (i ? ctx.lineTo(X(i), Y(p.change_pct)) : ctx.moveTo(X(i), Y(p.change_pct))));
  ctx.strokeStyle = "#388bfd"; ctx.lineWidth = 2; ctx.stroke();
  points.forEach((p, i) => {
    ctx.beginPath(); ctx.arc(X(i), Y(p.change_pct), 3, 0, Math.PI * 2);
    ctx.fillStyle = p.source === "live" ? "#2ea043" : "#8b98a5";
    ctx.fill();
  });
}

async function loadPredHistory() {
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/prediction-history?horizon=30`)).json();
    if (d.history && d.history.length > 1) {
      drawPredHistory(document.querySelector("#predHistChart"), d.history);
    }
  } catch { /* history chart is best-effort */ }
}

async function loadModelAcc() {
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/model-accuracy`)).json();
    const rows = Object.entries(d.models || {})
      .map(([name, m]) => ({ name, overall: m.overall?.directional_accuracy_pct,
        h30: m.by_horizon?.["30"]?.directional_accuracy_pct }))
      .filter((r) => r.overall != null).sort((a, b) => b.overall - a.overall);
    let text = rows.length
      ? `Per-model walk-forward accuracy on ${symbol}: best ${rows[0].name} ${rows[0].overall}% directional (30d ${rows[0].h30 ?? "—"}%) · weakest ${rows[rows.length - 1].name} ${rows[rows.length - 1].overall}%`
      : "";
    try {
      const cal = await (await fetch(`/api/stocks/${symbol}/interval-calibration`)).json();
      const cov30 = cal.by_horizon?.["30"]?.coverage_pct;
      const n30 = cal.by_horizon?.["30"]?.n;
      if (cov30 != null) {
        text += `${text ? " · " : ""}80% intervals covered the actual close ${cov30}% at 30d (n=${n30} origins, target 80%)`;
      }
    } catch { /* calibration is best-effort */ }
    document.querySelector("#modelAcc").textContent = text;
  } catch { /* best-effort */ }
}

function drawIvHistory(canvas, history) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const ivs = history.map((p) => p.iv_pct);
  const rvs = history.map((p) => p.rv_pct).filter((v) => v != null);
  const min = Math.min(...ivs, ...rvs), max = Math.max(...ivs, ...rvs), span = max - min || 1;
  const X = (i) => 8 + (i / Math.max(1, history.length - 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - min) / span) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  [min, (min + max) / 2, max].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0) + "%", W - 56, Y(v) + 4);
  });
  const line = (key, color, dash) => {
    ctx.beginPath(); ctx.setLineDash(dash || []);
    history.forEach((p, i) => {
      if (p[key] == null) return;
      if (i === 0 || history[i - 1][key] == null) ctx.moveTo(X(i), Y(p[key]));
      else ctx.lineTo(X(i), Y(p[key]));
    });
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke(); ctx.setLineDash([]);
  };
  line("rv_pct", "#8b98a5", [5, 4]);
  line("iv_pct", "#388bfd", null);
  ctx.fillStyle = "#388bfd"; ctx.fillText("ATM IV", 12, 20);
  ctx.fillStyle = "#8b98a5"; ctx.fillText("realized vol 30d", 12, 36);
}

async function loadIvHistory() {
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/options/iv-history`)).json();
    const hist = d.history || [];
    const wrap = document.querySelector("#ivHistoryWrap");
    wrap.hidden = hist.length < 2;
    if (hist.length > 1) drawIvHistory(document.querySelector("#ivChart"), hist);
  } catch { /* best-effort */ }
}

function drawIvSurface(canvas, surface) {
  const usable = (surface || []).filter((s) => (s.points || []).length >= 2);
  canvas.hidden = !usable.length;
  document.querySelector("#ivSurfaceWrap").hidden = !usable.length;
  if (!usable.length) return;
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const strikes = usable.flatMap((s) => s.points.map((p) => p.strike));
  const ivs = usable.flatMap((s) => s.points.flatMap((p) => [p.call_iv_pct, p.put_iv_pct]).filter((v) => v != null));
  if (!ivs.length) { canvas.hidden = true; document.querySelector("#ivSurfaceWrap").hidden = true; return; }
  const minX = Math.min(...strikes), maxX = Math.max(...strikes);
  let minY = Math.min(...ivs), maxY = Math.max(...ivs);
  const pad = (maxY - minY) * 0.15 || 1;
  minY -= pad; maxY += pad;
  const X = (v) => 8 + ((v - minX) / (maxX - minX || 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - minY) / (maxY - minY)) * (H - 36);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  [minY, (minY + maxY) / 2, maxY].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0) + "%", W - 56, Y(v) + 4);
  });
  const colors = ["#388bfd", "#d29922", "#2ea043", "#bc8cff"];
  usable.forEach((s, ei) => {
    const color = colors[ei % colors.length];
    const line = (key, dashed) => {
      ctx.beginPath(); ctx.setLineDash(dashed ? [5, 4] : []);
      let started = false;
      for (const p of s.points) {
        if (p[key] == null) { started = false; continue; }
        started ? ctx.lineTo(X(p.strike), Y(p[key])) : ctx.moveTo(X(p.strike), Y(p[key]));
        started = true;
      }
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke(); ctx.setLineDash([]);
    };
    line("call_iv_pct", false);
    line("put_iv_pct", true);
    ctx.fillStyle = color;
    ctx.fillText(`${s.expiry} (${s.days_to_expiry ?? "?"}d)`, 12, 20 + ei * 16);
  });
}

async function loadOiHistory(expiry) {
  const wrap = document.querySelector("#oiHistoryWrap");
  if (!wrap) return;
  try {
    const q = new URLSearchParams({ symbol, days: "90" });
    if (expiry) q.set("expiry", expiry);
    const res = await fetch(`/api/options/oi-history?${q.toString()}`);
    if (!res.ok) { wrap.hidden = true; return; }
    const d = await res.json();
    const snaps = d.snapshots || [];
    if (!snaps.length) { wrap.hidden = true; return; }
    wrap.hidden = false;
    const last = snaps[snaps.length - 1];
    document.querySelector("#oiHistoryMeta").textContent =
      `${snaps.length} snapshot(s) - expiry ${d.expiry || "?"} - latest PCR ${last.pcr ?? "-"} - max pain ${last.max_pain ?? "-"}`;
    const strikes = d.strikes || [];
    const cell = (s, k) => (s.by_strike?.[String(k)]?.[k] ?? 0).toLocaleString();
    const head = `<thead><tr><th>Strike</th>${snaps.map((s) =>
      `<th>${String(s.fetched_at || "").slice(0, 16)}<br>P/C ${s.pcr ?? "-"}</th>`).join("")}</tr></thead>`;
    const rows = strikes.map((k) =>
      `<tr><td><strong>${k}</strong></td>${snaps.map((s) =>
        `<td>C ${cell(s, "call")} / P ${cell(s, "put")}</td>`).join("")}</tr>`).join("");
    document.querySelector("#oiHistoryTable").innerHTML = `${head}<tbody>${rows}</tbody>`;
  } catch { wrap.hidden = true; }
}

async function loadIvSurface() {
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/options/iv-surface?expiries=3`)).json();
    if (!d.surface) return;
    drawIvSurface(document.querySelector("#ivSurfaceChart"), d.surface);
  } catch { /* surface is best-effort */ }
}

function drawIvSkew(chain) {
  const canvas = document.querySelector("#ivSkew");
  if (!canvas) return;
  const pts = (rows) => (rows || []).filter((r) => r.implied_volatility_pct != null)
    .map((r) => [r.strike, r.implied_volatility_pct]);
  const callPts = pts(chain.calls), putPts = pts(chain.puts);
  if (callPts.length < 2 && putPts.length < 2) return;  // canvas stays hidden
  canvas.hidden = false;
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const all = [...callPts, ...putPts];
  const xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys), spanY = maxY - minY || 1;
  const X = (v) => 8 + ((v - minX) / (maxX - minX || 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - minY) / spanY) * (H - 30);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  [minY, maxY].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v.toFixed(0) + "%", W - 56, Y(v) + 4);
  });
  // Spot marker.
  if (chain.current_price >= minX && chain.current_price <= maxX) {
    ctx.strokeStyle = "#d29922"; ctx.beginPath();
    ctx.moveTo(X(chain.current_price), 6); ctx.lineTo(X(chain.current_price), H - 16); ctx.stroke();
    ctx.fillStyle = "#d29922"; ctx.fillText("spot", X(chain.current_price) + 4, 16);
  }
  const line = (points, color) => {
    ctx.beginPath();
    points.forEach((p, i) => (i ? ctx.lineTo(X(p[0]), Y(p[1])) : ctx.moveTo(X(p[0]), Y(p[1]))));
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke();
  };
  line(putPts, "#f85149");
  line(callPts, "#2ea043");
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#2ea043"; ctx.fillText("call IV", 12, 20);
  ctx.fillStyle = "#f85149"; ctx.fillText("put IV", 70, 20);
}

async function loadGreeksAnalytics(expiry) {
  const panel = document.querySelector("#greeksPanel");
  if (!panel) return;
  try {
    const kind = document.querySelector("#gaKind")?.value || "call";
    const q = new URLSearchParams({ kind });
    if (expiry) q.set("expiry", expiry);
    const d = await (await fetch(`/api/stocks/${symbol}/options/analytics?${q}`)).json();
    if (d.error) { panel.innerHTML = `<p class="muted">${d.error}</p>`; return; }
    const num = (v) => (v == null ? "&mdash;" : v);
    document.querySelector("#gaSummary").textContent =
      `ATM IV ${num(d.atm_iv_pct)}% - skew/10% ${num(d.skew_10pct)} - IV rank ${num(d.iv_rank)} - percentile ${num(d.iv_percentile)} (${d.iv_history_count} obs) - ${d.liquid_strikes}/${(d.rows || []).length} liquid strikes`;
    panel.innerHTML = `<table class="stocks"><thead><tr><th>Strike</th><th>Mid</th><th>IV %</th><th>Delta</th><th>Gamma</th><th>Theta</th><th>Vega</th></tr></thead><tbody>${
      (d.rows || []).map((r) => `<tr><td><strong>${r.strike}</strong></td><td>${num(r.mid_price)}</td><td>${num(r.iv_pct)}</td><td>${num(r.delta)}</td><td>${num(r.gamma)}</td><td>${num(r.theta)}</td><td>${num(r.vega)}</td></tr>`).join("")
    }</tbody></table>`;
  } catch { panel.innerHTML = `<p class="muted">Analytics unavailable.</p>`; }
}
document.querySelector("#gaKind")?.addEventListener("change", () =>
  loadGreeksAnalytics(document.querySelector("#optExpiry")?.value));

async function loadOptionsChain(expiry) {
  const panel = document.querySelector("#optionsPanel");
  try {
    const q = expiry ? `?expiry=${encodeURIComponent(expiry)}` : "";
    const d = await (await fetch(`/api/stocks/${symbol}/options/chain${q}`)).json();
    if (d.error || !d.chain) {
      panel.innerHTML = `<p class="muted">${d.error || "No chain available."}</p>`;
      return;
    }
    const chain = d.chain;
    lastChain = chain;
    const sbStrikes = [...new Set([...(chain.calls || []), ...(chain.puts || [])].map((r) => r.strike))].sort((a, b) => a - b);
    document.querySelector("#sbStrike").innerHTML = sbStrikes.map((s) => `<option>${s}</option>`).join("");
    const atmK = sbStrikes.find((s) => s >= chain.current_price) ?? sbStrikes[sbStrikes.length - 1];
    if (atmK != null) document.querySelector("#sbStrike").value = String(atmK);
    drawPayoff();
    const sel = document.querySelector("#optExpiry");
    const cur = sel.value;
    sel.innerHTML = (chain.expiries || []).map((e) =>
      `<option ${e === chain.expiry ? "selected" : ""}>${e}</option>`).join("");
    if (cur && chain.expiries.includes(cur)) sel.value = cur;
    const puts = new Map((chain.puts || []).map((p) => [p.strike, p]));
    const calls = new Map((chain.calls || []).map((c) => [c.strike, c]));
    const strikes = [...new Set([...calls.keys(), ...puts.keys()])].sort((a, b) => a - b);
    const atmIdx = strikes.findIndex((s) => s >= chain.current_price);
    const shown = strikes.slice(Math.max(0, atmIdx - 8), atmIdx + 8);
    const daysToExpiry = Math.round((new Date(chain.expiry) - new Date()) / 864e5);
    const earnInside = earnDaysTo != null && earnDaysTo >= 0 && daysToExpiry >= earnDaysTo;
    const dataState = d.provenance || {};
    panel.innerHTML = `<p class="muted">Data: ${dataState.freshness_state || "unknown"} · ${dataState.source || "unknown source"}${dataState.age_seconds != null ? ` · ${Math.round(dataState.age_seconds / 60)}m old` : ""}</p><table class="stocks"><thead><tr>
      <th>Put OI</th><th>Put Bid/Ask</th><th>Put Δ</th><th>Strike</th><th>Call Bid/Ask</th><th>Call OI</th><th>Call Δ</th></tr></thead>
      <tbody>${shown.map((s) => {
        const p = puts.get(s), c = calls.get(s);
        const gt = (o) => o ? `γ ${o.gamma ?? "—"} · θ ${o.theta ?? "—"} · vega ${o.vega ?? "—"} · IV ${o.implied_volatility_pct ?? "—"}%` : "";
        return `<tr><td>${p ? p.open_interest : "—"}</td>
          <td>${p ? `${p.bid}/${p.ask}` : "—"}</td><td title="${gt(p)}">${p?.delta ?? "—"}</td><td><strong>${s}</strong></td>
          <td>${c ? `${c.bid}/${c.ask}` : "—"}</td><td>${c ? c.open_interest : "—"}</td><td title="${gt(c)}">${c?.delta ?? "—"}</td></tr>`;
      }).join("")}</tbody></table>
      <p class="muted">Spot ${chain.current_price} · expiry ${chain.expiry}${chain.max_pain_strike != null ? ` · max pain ${chain.max_pain_strike}` : ""}${earnInside ? ` · <strong>earnings inside this expiry</strong>` : ""} · OI calls ${(chain.calls || []).reduce((s, r) => s + (r.open_interest || 0), 0).toLocaleString()} / puts ${(chain.puts || []).reduce((s, r) => s + (r.open_interest || 0), 0).toLocaleString()}${(chain.calls || []).reduce((s, r) => s + (r.open_interest || 0), 0) ? ` (P/C ${((chain.puts || []).reduce((s, r) => s + (r.open_interest || 0), 0) / (chain.calls || []).reduce((s, r) => s + (r.open_interest || 0), 0)).toFixed(2)})` : ""} · Δ at r=0 from each contract's IV — hover a Δ for γ/θ/vega/IV</p>
      <canvas id="ivSkew" width="1000" height="160" role="img" aria-label="IV skew chart" hidden></canvas>`;
    drawIvSkew(chain);
    loadIvSurface();
    loadOiHistory(chain.expiry);
  } catch { panel.innerHTML = `<p class="muted">Options chain unavailable.</p>`; }
}
document.querySelector("#ivRefreshBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#optMsg");
  msg.textContent = "Refreshing IV…";
  const res = await fetch(`/api/stocks/${symbol}/options/refresh`, { method: "POST" });
  msg.textContent = res.ok ? "IV summary refreshed." : "IV summary unavailable from provider.";
  if (res.ok) { loadPrediction(); loadIvHistory(); }
});
function sbMid(row) {
  if (!row) return null;
  if (row.bid > 0 && row.ask > 0) return (row.bid + row.ask) / 2;
  return row.last_price || null;
}

function sbRow(type, strike) {
  const rows = (type === "call" ? lastChain?.calls : lastChain?.puts) || [];
  return rows.find((r) => r.strike === strike) || null;
}

function sbRenderLegs() {
  const el = document.querySelector("#sbLegs");
  el.innerHTML = sbLegs.length
    ? sbLegs.map((l, i) => `${l.side > 0 ? "Buy" : "Sell"} ${l.qty} ${l.type} ${l.strike} @ ${l.premium} <button type="button" data-sbdel="${i}">×</button>`).join(" · ")
    : "No legs yet — add from the chain above (premiums lock when a leg is added).";
}

function drawPayoff() {
  const canvas = document.querySelector("#payoffChart");
  const stats = document.querySelector("#sbStats");
  sbRenderLegs();
  if (!sbLegs.length || !lastChain) { canvas.hidden = true; stats.textContent = ""; return; }
  const strikes = sbLegs.map((l) => l.strike);
  const spot = lastChain.current_price;
  const lo = Math.max(0, Math.min(...strikes, spot) * 0.7);
  const hi = Math.max(...strikes, spot) * 1.3;
  const N = 200;
  const pts = [];
  for (let i = 0; i <= N; i++) {
    const s = lo + ((hi - lo) * i) / N;
    pts.push([s, payoffAt(sbLegs, s)]);
  }
  // Time-decay curves: BS-reprice the same legs at today's marks.
  const expiryMs = Date.parse(lastChain.expiry || "");
  const daysLeft = Number.isFinite(expiryMs)
    ? Math.max(0, Math.round((expiryMs - Date.now()) / 86400000)) : 30;
  let atmIv = null;
  for (const c of lastChain.calls || []) {
    if (c.implied_volatility_pct != null &&
        (atmIv == null || Math.abs(c.strike - spot) < Math.abs(atmIv.strike - spot)))
      atmIv = c;
  }
  const iv = atmIv ? atmIv.implied_volatility_pct : 20;
  const ptsNow = pts.map(([s]) => [s, payoffAtTime(sbLegs, s, daysLeft, iv)]);
  const ptsMid = pts.map(([s]) => [s, payoffAtTime(sbLegs, s, Math.round(daysLeft / 2), iv)]);
  const vals = [...pts, ...ptsNow, ...ptsMid].map((p) => p[1]);
  const maxP = Math.max(...vals), minP = Math.min(...vals);
  const slopeR = sbLegs.filter((l) => l.type === "call").reduce((sum, l) => sum + l.side * l.qty, 0);
  const netDebit = sbLegs.reduce((sum, l) => sum + l.side * l.qty * l.premium, 0);
  const bes = payoffBreakevens(sbLegs, lo, hi);
  stats.innerHTML =
    `Net ${netDebit >= 0 ? "debit" : "credit"} ${fmt(Math.abs(netDebit), quote?.currency)} · ` +
    `Max profit ${slopeR < 0 ? "unbounded between strikes (sampled max " + fmt(maxP, quote?.currency) + ")" : fmt(maxP, quote?.currency)} · ` +
    `Max loss ${fmt(minP, quote?.currency)} · Breakeven${bes.length === 1 ? "" : "s"}: ${bes.length ? bes.map((b) => fmt(b, quote?.currency)).join(", ") : "—"} · ` +
    `Now at spot (BS, ${daysLeft}d left): ${fmt(payoffAtTime(sbLegs, spot, daysLeft, iv), quote?.currency)}`;
  canvas.hidden = false;
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const min = Math.min(0, minP), max = Math.max(0, maxP), span = max - min || 1;
  const X = (s) => 8 + ((s - lo) / (hi - lo || 1)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - min) / span) * (H - 36);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  ctx.beginPath(); ctx.moveTo(8, Y(0)); ctx.lineTo(W - 64, Y(0)); ctx.stroke();
  ctx.fillText(lo.toFixed(0), 8, H - 6);
  ctx.fillText(hi.toFixed(0), W - 64, H - 6);
  if (spot >= lo && spot <= hi) {
    ctx.strokeStyle = "#d29922"; ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(X(spot), 10); ctx.lineTo(X(spot), H - 26); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#d29922"; ctx.fillText("spot", X(spot) + 4, 20);
  }
  const drawCurve = (arr, color, dash) => {
    ctx.beginPath();
    arr.forEach(([s, v], i) => (i ? ctx.lineTo(X(s), Y(v)) : ctx.moveTo(X(s), Y(v))));
    ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.setLineDash(dash || []); ctx.stroke();
    ctx.setLineDash([]);
  };
  drawCurve(ptsMid, "#f778ba", [2, 3]);
  drawCurve(ptsNow, "#bc8cff", [6, 4]);
  drawCurve(pts, "#388bfd", []);
  ctx.fillStyle = "#f85149";
  for (const b of bes) {
    ctx.beginPath(); ctx.arc(X(b), Y(0), 4, 0, Math.PI * 2); ctx.fill();
  }
  ctx.fillStyle = "#8b98a5";
  ctx.fillText("— at expiry   - - now (BS)   · · mid-life (BS, spot held, decay only)", 12, 20);
}

function sbAddLeg(side, type, strike, qty) {
  const row = sbRow(type, strike);
  const premium = sbMid(row);
  if (premium == null) return false;
  sbLegs.push({ side, type, strike, qty, premium: Math.round(premium * 100) / 100 });
  return true;
}

document.querySelector("#sbAdd").addEventListener("click", () => {
  const side = parseInt(document.querySelector("#sbSide").value, 10);
  const type = document.querySelector("#sbType").value;
  const strike = parseFloat(document.querySelector("#sbStrike").value);
  const qty = Math.max(1, parseInt(document.querySelector("#sbQty").value, 10) || 1);
  if (!sbAddLeg(side, type, strike, qty))
    document.querySelector("#sbStats").textContent = "No chain price for that strike/type.";
  drawPayoff();
});
document.querySelector("#sbClear").addEventListener("click", () => { sbLegs = []; drawPayoff(); });
document.querySelector("#sbLegs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-sbdel]");
  if (!b) return;
  sbLegs.splice(parseInt(b.dataset.sbdel, 10), 1);
  drawPayoff();
});
document.querySelectorAll("[data-sbpreset]").forEach((btn) =>
  btn.addEventListener("click", () => {
    if (!lastChain) return;
    const strikes = [...new Set([...(lastChain.calls || []), ...(lastChain.puts || [])]
      .map((r) => r.strike))].sort((a, b) => a - b);
    const ai = strikes.findIndex((s) => s >= lastChain.current_price);
    if (ai < 0) return;
    const at = (off) => strikes[Math.min(strikes.length - 1, Math.max(0, ai + off))];
    sbLegs = [];
    const kind = btn.dataset.sbpreset;
    if (kind === "longcall") sbAddLeg(1, "call", at(0), 1);
    else if (kind === "bullspread") { sbAddLeg(1, "call", at(0), 1); sbAddLeg(-1, "call", at(2), 1); }
    else if (kind === "straddle") { sbAddLeg(1, "call", at(0), 1); sbAddLeg(1, "put", at(0), 1); }
    else if (kind === "ironcondor") {
      sbAddLeg(1, "put", at(-3), 1); sbAddLeg(-1, "put", at(-1), 1);
      sbAddLeg(-1, "call", at(1), 1); sbAddLeg(1, "call", at(3), 1);
    }
    drawPayoff();
  }));

document.querySelector("#optExpiry").addEventListener("change", (e) => loadOptionsChain(e.target.value));
document.querySelector("#optRefreshBtn").addEventListener("click", async () => {
  const expiry = document.querySelector("#optExpiry").value;
  await fetch(`/api/stocks/${symbol}/options/chain/refresh${expiry ? `?expiry=${encodeURIComponent(expiry)}` : ""}`,
    { method: "POST" });
  loadOptionsChain(expiry || undefined);
  loadIvHistory();
});

async function loadEarnEvents() {
  try {
    const d = await (await fetch(`/api/stocks/${symbol}/earnings-events`)).json();
    earnDates = (d.events || []).map((e) => e.trading_date || e.date).filter(Boolean);
    const surMap = {};
    let streakTxt = "";
    try {
      const sd = await (await fetch(`/api/stocks/${symbol}/earnings-surprises`)).json();
      for (const s of sd.surprises || []) surMap[s.date] = s.surprise_pct;
      const vals = (sd.surprises || []).map((s) => s.surprise_pct).filter((v) => v);
      if (vals.length) {
        const lastSign = vals[vals.length - 1] > 0 ? 1 : -1;
        let n = 0;
        for (let i = vals.length - 1; i >= 0; i--) {
          if ((vals[i] > 0 ? 1 : -1) !== lastSign) break;
          n++;
        }
        if (n >= 2) streakTxt = ` · ${lastSign > 0 ? "beat" : "miss"} streak ×${n}`;
      }
    } catch { /* surprises are best-effort */ }
    earnTickColors = {};
    for (const e of d.events || []) {
      const td = e.trading_date || e.date;
      if (td) earnTickColors[td] = surMap[e.date] == null ? "#f85149"
        : surMap[e.date] >= 0 ? "#2ea043" : "#f85149";
    }
    const rows = (d.events || []).slice(-8).reverse();
    const st = d.stats;
    const pairs = (d.events || []).filter((e) => surMap[e.date] != null)
      .map((e) => [surMap[e.date], e.reaction_pct]);
    let corrTxt = "";
    if (pairs.length >= 4) {
      const mx = pairs.reduce((s, p) => s + p[0], 0) / pairs.length;
      const my = pairs.reduce((s, p) => s + p[1], 0) / pairs.length;
      let cov = 0, vx = 0, vy = 0;
      for (const [x, y] of pairs) { cov += (x - mx) * (y - my); vx += (x - mx) ** 2; vy += (y - my) ** 2; }
      if (vx > 0 && vy > 0) corrTxt = ` · surprise→reaction corr ${(cov / Math.sqrt(vx * vy)).toFixed(2)} (n=${pairs.length})`;
    }
    const driftOf = (rows_) => rows_.length
      ? (rows_.reduce((s, e) => s + e.drift5_pct, 0) / rows_.length).toFixed(2) : null;
    const posDrift = driftOf((d.events || []).filter((e) => surMap[e.date] > 0 && e.drift5_pct != null));
    const negDrift = driftOf((d.events || []).filter((e) => surMap[e.date] < 0 && e.drift5_pct != null));
    if (posDrift != null && negDrift != null) corrTxt += ` · post-earnings drift after beats ${sign(+posDrift)}% vs misses ${sign(+negDrift)}%`;
    corrTxt += streakTxt;
    document.querySelector("#earnEvents").innerHTML = rows.length ? `
      <h3>Earnings reactions (last ${rows.length})</h3>
      ${st?.count ? `<p class="muted">Avg reaction ${sign(st.avg_reaction_pct)}% · avg |reaction| ${st.avg_abs_reaction_pct}% · avg 5d drift ${st.avg_drift5_pct == null ? "—" : sign(st.avg_drift5_pct) + "%"} · positive ${st.positive_rate_pct}% of ${st.count}${corrTxt}</p>` : ""}
      <table class="stocks"><thead><tr><th>Earnings date</th><th>EPS surprise %</th><th>Reaction %</th><th>5d drift %</th></tr></thead>
      <tbody>${rows.map((e) => `<tr><td>${e.date}</td>
        <td>${surMap[e.date] == null ? "—" : `<span class="${surMap[e.date] >= 0 ? "up" : "down"}">${sign(surMap[e.date])}%</span>`}</td>
        <td class="${e.reaction_pct >= 0 ? "up" : "down"}">${sign(e.reaction_pct)}%</td>
        <td>${e.drift5_pct == null ? "—" : sign(e.drift5_pct) + "%"}</td></tr>`).join("")}</tbody></table>` : "";
  } catch { /* best-effort */ }
}

Promise.all([loadQuote(), loadPrediction()]).then(() => Promise.all([loadChart(), loadFundamentals(), loadBacktest(), loadNews(), loadPeers(), loadPeerCompare(), loadSegments(), loadPredHistory(), loadSavedBacktests(), loadOptionsChain(), loadEarnEvents(), loadModelAcc(), loadIvHistory(), loadFinancials(), loadCorpActions(), loadInsiderHolders(), loadBrokerQuote()]));
Promise.all([loadQuote(), loadPrediction()]).then(() => Promise.all([loadChart(), loadFundamentals(), loadBacktest(), loadNews(), loadPeers(), loadNarrative(), loadPredHistory(), loadSavedBacktests(), loadOptionsChain(), loadGreeksAnalytics(), loadEarnEvents(), loadModelAcc(), loadIvHistory(), loadFinancials(), loadCorpActions(), loadInsiderHolders(), loadBrokerQuote()]));
setInterval(loadQuote, 5000);
