"use strict";
/* Multi-panel synced layouts: one range/type/replay for all panels,
   crosshair + OHLC legend sync by DATE across panels, and per-symbol
   drawings (created on the stock page) rendered read-only here. */
const PANELS = 4;
let layoutRange = "1M", layoutType = "line";
const panelState = [];       // {sym, series, dateIdx} per panel
const seriesCache = new Map(); // `${sym}|${range}` -> raw series

function sma50(closes) {
  return closes.map((_, i) => {
    if (i + 1 < 50) return null;
    let s = 0;
    for (let j = i - 49; j <= i; j++) s += closes[j];
    return s / 50;
  });
}

function panelEls(i) {
  return {
    input: document.querySelector(`#sym${i}`),
    canvas: document.querySelector(`#chart${i}`),
    label: document.querySelector(`#label${i}`),
  };
}

const fmtP = (n) => Number(n).toLocaleString("en", { maximumFractionDigits: 2 });

function legendText(i, bar) {
  const st = panelState[i];
  const sym = st ? st.sym : "";
  return bar.open !== undefined
    ? `${sym} · ${bar.date} — O ${fmtP(bar.open)} H ${fmtP(bar.high)} L ${fmtP(bar.low)} C ${fmtP(bar.close)}`
    : `${sym} · ${bar.date} — ${fmtP(bar.close)}`;
}

function defaultLabel(i) {
  const st = panelState[i];
  return st && st.series ? `${st.sym} · ${st.series.length} bars` : "";
}

function syncLegend(date) {
  for (let j = 0; j < PANELS; j++) {
    const st = panelState[j];
    if (!st || !st.series) continue;
    const { label } = panelEls(j);
    if (date == null) { label.textContent = defaultLabel(j); continue; }
    const idx = st.dateIdx.get(date);
    if (idx != null) label.textContent = legendText(j, st.series[idx]);
  }
}

function syncCrosshair(src, date) {
  for (let j = 0; j < PANELS; j++) {
    if (j === src || !panelState[j] || !panelState[j].series) continue;
    drawPanel(j, date);
  }
}

async function fetchSeries(sym) {
  const key = `${sym}|${layoutRange}`;
  if (seriesCache.has(key)) return seriesCache.get(key);
  const res = await fetch(`/api/stocks/${encodeURIComponent(sym)}/history?range=${layoutRange}&format=ohlc&agg=day`);
  const data = await res.json();
  if (data.error || !data.series || !data.series.length) return null;
  seriesCache.set(key, data.series);
  return data.series;
}

function applyReplay(series) {
  if (!document.querySelector("#replayToggle")?.checked) return series;
  const frac = Number(document.querySelector("#replayRange").value || 1000) / 1000;
  const cut = Math.max(2, Math.ceil(series.length * frac));
  return series.slice(0, cut);
}

function resolvedDrawingsFor(sym, series) {
  let stored = [];
  try { stored = JSON.parse(localStorage.getItem(`drawings:${sym}`) || "[]"); } catch { stored = []; }
  const idx = new Map(series.map((p, i) => [p.date, i]));
  return stored.filter((d) => idx.has(d.d1)).map((d) => ({
    type: d.type, i1: idx.get(d.d1), v1: d.v1,
    i2: d.d2 && idx.has(d.d2) ? idx.get(d.d2) : series.length - 1,
    v2: d.v2, label: d.label,
  }));
}

async function drawPanel(i, focusDate = null) {
  const { input, canvas, label } = panelEls(i);
  const sym = (input.value || "").trim().toUpperCase();
  if (!sym) { label.textContent = "Enter a symbol…"; panelState[i] = null; return; }
  let raw;
  try {
    raw = await fetchSeries(sym);
  } catch {
    label.textContent = `Failed to load ${sym}`;
    return;
  }
  if (!raw) {
    label.textContent = `No data for ${sym}`;
    panelState[i] = null;
    return;
  }
  const series = applyReplay(raw);
  const dateIdx = new Map(series.map((p, j) => [p.date, j]));
  panelState[i] = { sym, series, dateIdx };
  const closes = series.map((p) => p.close);
  const smaLines = document.querySelector("#smaToggle").checked
    ? [{ values: sma50(closes), color: "#388bfd", label: "SMA50" }] : [];
  const hover = (p) => {
    if (p) { syncLegend(p.date); syncCrosshair(i, p.date); }
    else { syncLegend(null); syncCrosshair(i, null); }
  };
  const draws = resolvedDrawingsFor(sym, series);
  canvas._drawings = draws;
  const focusIdx = focusDate && dateIdx.has(focusDate) ? dateIdx.get(focusDate) : null;
  panelState[i].drawArgs = { series, smaLines, hover, focusIdx };
  if (layoutType === "candles") drawCandles(canvas, series, hover, smaLines, [], false, draws, focusIdx);
  else drawChart(canvas, series, hover, null, smaLines, null, [], false, draws, focusIdx);
  const replayOn = document.querySelector("#replayToggle")?.checked;
  document.querySelector("#replayLabel").textContent = replayOn && series.length
    ? `${sym} → ${series[series.length - 1].date}` : "";
  if (focusIdx != null) label.textContent = legendText(i, series[focusIdx]);
  else if (!focusDate) label.textContent = defaultLabel(i);
}

function drawAll() { for (let i = 0; i < PANELS; i++) drawPanel(i); }

function layoutParams() {
  const p = new URLSearchParams();
  for (let i = 0; i < PANELS; i++) {
    const v = panelEls(i).input.value.trim().toUpperCase();
    if (v) p.set(`s${i + 1}`, v);
  }
  p.set("range", layoutRange);
  p.set("type", layoutType);
  return p;
}

/* ---- drawing creation inside layouts (saved per symbol, shared with
   the stock page) ---- */
let layoutDrawTool = null;
const drawPending = {}; // panel -> {i, v, date}
let lastDrawSave = null; // {panel, sym} of the most recent saved drawing

function layoutEventPoint(i, e) {
  const { canvas } = panelEls(i);
  const st = panelState[i];
  const sc = canvas._chartScale;
  if (!sc || !st || !st.series || !st.series.length) return null;
  const r = canvas.getBoundingClientRect();
  const sx = (e.clientX - r.left) * (canvas.width / r.width);
  const sy = (e.clientY - r.top) * (canvas.height / r.height);
  const idx = Math.max(0, Math.min(st.series.length - 1, Math.round(sc.invertX(sx))));
  let v = sc.invertY(sy);
  if (document.querySelector("#layoutMagnet")?.checked) {
    const bar = st.series[idx];
    const cands = [bar.open ?? bar.close, bar.high ?? bar.close, bar.low ?? bar.close, bar.close];
    v = cands.reduce((best, c) => (Math.abs(c - v) < Math.abs(best - v) ? c : best), cands[0]);
  }
  return { i: idx, date: st.series[idx].date, v };
}

function loadStoredDrawings(sym) {
  try { return JSON.parse(localStorage.getItem(`drawings:${sym}`) || "[]"); } catch { return []; }
}

function saveStoredDrawings(sym, arr) {
  try { localStorage.setItem(`drawings:${sym}`, JSON.stringify(arr)); } catch { /* private mode */ }
}

function redrawPanelWithPreview(i, preview) {
  const st = panelState[i];
  const { canvas } = panelEls(i);
  if (!st || !st.drawArgs) { drawPanel(i); return; }
  const a = st.drawArgs;
  const draws = resolvedDrawingsFor(st.sym, a.series);
  if (preview) draws.push(preview);
  canvas._drawings = draws;
  if (layoutType === "candles") drawCandles(canvas, a.series, a.hover, a.smaLines, [], false, draws, a.focusIdx);
  else drawChart(canvas, a.series, a.hover, null, a.smaLines, null, [], false, draws, a.focusIdx);
}

function layoutDrawDown(i, e) {
  if (!layoutDrawTool) return;
  const st = panelState[i];
  const pt = layoutEventPoint(i, e);
  if (!pt || !st) return;
  const stored = loadStoredDrawings(st.sym);
  if (layoutDrawTool === "hline") {
    stored.push({ type: "hline", d1: pt.date, v1: pt.v });
    saveStoredDrawings(st.sym, stored); lastDrawSave = { panel: i, sym: st.sym }; drawPanel(i);
  } else if (layoutDrawTool === "text") {
    const label = prompt("Label text:");
    if (label) { stored.push({ type: "text", d1: pt.date, v1: pt.v, label }); saveStoredDrawings(st.sym, stored); lastDrawSave = { panel: i, sym: st.sym }; }
    drawPanel(i);
  } else if (!drawPending[i]) {
    drawPending[i] = pt;
    redrawPanelWithPreview(i, { type: "pending", i1: pt.i, v1: pt.v });
  } else {
    const p1 = drawPending[i];
    stored.push({ type: layoutDrawTool, d1: p1.date, v1: p1.v, d2: pt.date, v2: pt.v });
    saveStoredDrawings(st.sym, stored); lastDrawSave = { panel: i, sym: st.sym };
    drawPending[i] = null;
    drawPanel(i);
  }
}

function layoutDrawMove(i, e) {
  if (!drawPending[i]) return;
  const pt = layoutEventPoint(i, e);
  if (!pt) return;
  const p1 = drawPending[i];
  redrawPanelWithPreview(i, { type: layoutDrawTool, i1: p1.i, v1: p1.v, i2: pt.i, v2: pt.v });
}

document.querySelectorAll("[data-ldraw]").forEach((b) => b.addEventListener("click", () => {
  layoutDrawTool = layoutDrawTool === b.dataset.ldraw ? null : b.dataset.ldraw;
  for (const k of Object.keys(drawPending)) drawPending[k] = null;
  document.querySelectorAll("[data-ldraw]").forEach((x) =>
    x.classList.toggle("active", x.dataset.ldraw === layoutDrawTool));
  document.querySelector("#layoutMsg").textContent = layoutDrawTool
    ? `${layoutDrawTool}: click panel(s) on the chart.`
    : "";
}));
document.querySelector("#layoutDrawUndo").addEventListener("click", () => {
  if (Object.values(drawPending).some(Boolean)) {
    for (const k of Object.keys(drawPending)) drawPending[k] = null;
    drawAll();
    return;
  }
  if (!lastDrawSave) return;
  const stored = loadStoredDrawings(lastDrawSave.sym);
  if (stored.length) {
    stored.pop();
    saveStoredDrawings(lastDrawSave.sym, stored);
  }
  const panel = lastDrawSave.panel;
  lastDrawSave = stored.length ? lastDrawSave : null;
  drawPanel(panel);
});

/* ---- server-saved layouts ---- */
let savedLayoutRows = [];
async function loadSavedLayouts() {
  try {
    savedLayoutRows = await (await fetch("/api/layouts")).json();
  } catch { savedLayoutRows = []; }
  const sel = document.querySelector("#layoutSelect");
  sel.innerHTML = `<option value="">Saved layouts…</option>` + (Array.isArray(savedLayoutRows)
    ? savedLayoutRows.map((l) => `<option value="${l.id}">${l.name}</option>`).join("") : "");
}

function applyLayoutParams(params) {
  if (!params) return;
  for (let i = 0; i < PANELS; i++) {
    const v = params[`s${i + 1}`];
    if (v) panelEls(i).input.value = v;
  }
  const r = params.range;
  if (r && panelState !== undefined) {
    layoutRange = r;
    document.querySelectorAll("[data-range]").forEach((x) =>
      x.classList.toggle("active", x.dataset.range === r));
  }
  const t = params.type;
  if (t === "candles" || t === "line") {
    layoutType = t;
    document.querySelectorAll("[data-chart]").forEach((x) =>
      x.classList.toggle("active", x.dataset.chart === t));
  }
  syncUrl(false);
  drawAll();
}

document.querySelector("#layoutSave").addEventListener("click", async () => {
  const name = document.querySelector("#layoutName").value.trim();
  const msg = document.querySelector("#layoutMsg");
  if (!name) { msg.textContent = "Name the layout first."; return; }
  const params = Object.fromEntries(layoutParams());
  const res = await fetch("/api/layouts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, params }) });
  msg.textContent = res.ok ? `Saved layout “${name}”.` : (await res.json()).error;
  if (res.ok) loadSavedLayouts();
});
document.querySelector("#layoutSelect").addEventListener("change", (e) => {
  const row = savedLayoutRows.find((l) => String(l.id) === e.target.value);
  if (row) applyLayoutParams(row.params);
});
document.querySelector("#layoutDelete").addEventListener("click", async () => {
  const sel = document.querySelector("#layoutSelect");
  const msg = document.querySelector("#layoutMsg");
  if (!sel.value) { msg.textContent = "Select a saved layout first."; return; }
  await fetch(`/api/layouts/${sel.value}`, { method: "DELETE" });
  msg.textContent = "Layout deleted.";
  loadSavedLayouts();
});

function buildPanels(defaults) {
  const grid = document.querySelector("#layoutGrid");
  grid.innerHTML = "";
  for (let i = 0; i < PANELS; i++) {
    const div = document.createElement("div");
    div.innerHTML = `
      <div class="toolbar">
        <input id="sym${i}" value="${defaults[i] || ""}" size="10"
               aria-label="Symbol panel ${i + 1}" placeholder="AAPL">
        <button type="button" data-load="${i}">Load</button>
        <a href="#" data-stock="${i}">Open stock page</a>
      </div>
      <canvas id="chart${i}" width="1000" height="300" role="img" aria-label="Chart panel ${i + 1}"></canvas>
      <p id="label${i}" class="muted"></p>`;
    grid.appendChild(div);
  }
  for (let i = 0; i < PANELS; i++) {
    const { input } = panelEls(i);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); drawPanel(i); syncUrl(false); } });
    input.addEventListener("change", () => syncUrl(false));
    panelEls(i).canvas.addEventListener("pointerdown", (e) => layoutDrawDown(i, e));
    panelEls(i).canvas.addEventListener("pointermove", (e) => layoutDrawMove(i, e));
    panelEls(i).canvas.parentElement.addEventListener("click", (e) => {
      if (e.target.closest(`[data-load="${i}"]`)) { drawPanel(i); syncUrl(false); }
      const link = e.target.closest(`[data-stock="${i}"]`);
      if (link) {
        const sym = (input.value || "").trim().toUpperCase();
        link.href = sym ? `/stock/${encodeURIComponent(sym)}` : "#";
      }
    });
  }
}

function syncUrl(push) {
  const p = layoutParams();
  const url = `${location.pathname}?${p}`;
  if (push) history.pushState(null, "", url); else history.replaceState(null, "", url);
}

document.querySelectorAll("[data-range]").forEach((b) => b.addEventListener("click", () => {
  layoutRange = b.dataset.range;
  document.querySelectorAll("[data-range]").forEach((x) => x.classList.toggle("active", x === b));
  syncUrl(false); drawAll();
}));
document.querySelectorAll("[data-chart]").forEach((b) => b.addEventListener("click", () => {
  layoutType = b.dataset.chart;
  document.querySelectorAll("[data-chart]").forEach((x) => x.classList.toggle("active", x === b));
  syncUrl(false); drawAll();
}));
document.querySelector("#smaToggle").addEventListener("change", drawAll);
document.querySelector("#replayToggle").addEventListener("change", drawAll);
document.querySelector("#replayRange").addEventListener("input", () => {
  if (document.querySelector("#replayToggle").checked) drawAll();
});
document.querySelector("#layoutShare").addEventListener("click", async () => {
  syncUrl(false);
  const msg = document.querySelector("#layoutMsg");
  try {
    await navigator.clipboard.writeText(location.href);
    msg.textContent = "Share link copied.";
  } catch { msg.textContent = "Copy the link from the address bar."; }
});

{
  const sp = new URLSearchParams(location.search);
  const defaults = [];
  for (let i = 0; i < PANELS; i++) defaults.push(sp.get(`s${i + 1}`));
  if (!defaults.some(Boolean)) defaults.splice(0, PANELS, "AAPL", "RELIANCE", "BTCUSD", "NIFTY");
  const r = sp.get("range");
  if (r && ["1D", "1W", "1M", "6M", "1Y", "5Y"].includes(r)) {
    layoutRange = r;
    document.querySelectorAll("[data-range]").forEach((x) =>
      x.classList.toggle("active", x.dataset.range === r));
  }
  const t = sp.get("type");
  if (t === "candles" || t === "line") {
    layoutType = t;
    document.querySelectorAll("[data-chart]").forEach((x) =>
      x.classList.toggle("active", x.dataset.chart === t));
  }
  buildPanels(defaults);
  drawAll();
  loadSavedLayouts();
}
