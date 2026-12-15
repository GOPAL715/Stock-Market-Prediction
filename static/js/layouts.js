"use strict";
const PANELS = 4;
let layoutRange = "1M", layoutType = "line";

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

async function drawPanel(i) {
  const { input, canvas, label } = panelEls(i);
  const sym = (input.value || "").trim().toUpperCase();
  if (!sym) { label.textContent = "Enter a symbol…"; return; }
  label.textContent = `Loading ${sym}…`;
  try {
    const agg = layoutRange === "1D" ? "day" : "day";
    const res = await fetch(`/api/stocks/${encodeURIComponent(sym)}/history?range=${layoutRange}&format=ohlc&agg=${agg}`);
    const data = await res.json();
    if (data.error || !data.series || !data.series.length) {
      label.textContent = data.error || `No data for ${sym}`;
      return;
    }
    const series = data.series;
    const closes = series.map((p) => p.close);
    const smaLines = document.querySelector("#smaToggle").checked
      ? [{ values: sma50(closes), color: "#388bfd", label: "SMA50" }] : [];
    const hover = (p) => {
      label.textContent = p ? `${sym} · ${p.date} — ${Number(p.close).toLocaleString("en", { maximumFractionDigits: 2 })}`
        : `${sym} · ${series.length} bars`;
    };
    if (layoutType === "candles") drawCandles(canvas, series, hover, smaLines, [], false);
    else drawChart(canvas, series, hover, null, smaLines, null, [], false);
    label.textContent = `${sym} · ${series.length} bars`;
  } catch {
    label.textContent = `Failed to load ${sym}`;
  }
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
    div_query(i).addEventListener("click", (e) => {
      if (e.target.closest(`[data-load="${i}"]`)) { drawPanel(i); syncUrl(false); }
      const link = e.target.closest(`[data-stock="${i}"]`);
      if (link) {
        const sym = (input.value || "").trim().toUpperCase();
        link.href = sym ? `/stock/${encodeURIComponent(sym)}` : "#";
      }
    });
  }
  function div_query(i) { return panelEls(i).canvas.parentElement; }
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
}
