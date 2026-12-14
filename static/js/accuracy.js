"use strict";
const pct = (v) => (v === null || v === undefined ? "—" : v + "%");

async function load() {
  const m = document.querySelector("#marketFilter").value;
  const s = document.querySelector("#sourceFilter").value;
  document.querySelector("#csvLink").href = `/api/reports/accuracy.csv?market=${m}&source=${s}`;
  document.querySelector("#status").textContent = "Scoring forecasts…";
  const d = await (await fetch(`/api/prediction-accuracy?market=${m}&source=${s}`)).json();
  document.querySelector("#status").textContent = "";
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  document.querySelector("#summary").innerHTML = [
    card("Predictions logged", d.total),
    card("Matured (scored)", d.matured),
    card("Pending", d.pending),
    card("Directional accuracy", pct(d.directional_accuracy_pct)),
    card("MAPE", pct(d.mape_pct)),
  ].join("");

  document.querySelector("#byHorizon").innerHTML = Object.entries(d.by_horizon || {})
    .map(([h, a]) => `<tr><td>${h}d</td><td>${a.matured}</td><td>${pct(a.directional_accuracy_pct)}</td><td>${pct(a.mape_pct)}</td><td>${a.rmse_pct ?? "—"}</td></tr>`)
    .join("") || "<tr><td colspan='5'>No matured forecasts yet.</td></tr>";

  document.querySelector("#byMarket").innerHTML = Object.entries(d.by_market || {})
    .map(([c, a]) => card(c === "IN" ? "India" : c === "US" ? "United States" : c,
      `${pct(a.directional_accuracy_pct)} <small>(${a.matured} scored)</small>`))
    .join("");

  document.querySelector("#bySymbol").innerHTML = (d.by_symbol || [])
    .map((r) => `<tr><td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name || ""}</td>
      <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.matured}</td>
      <td>${pct(r.directional_accuracy_pct)}</td><td>${pct(r.mape_pct)}</td><td>${r.rmse_pct ?? "—"}</td></tr>`)
    .join("") || "<tr><td colspan='7'>No matured forecasts yet.</td></tr>";
}
function renderModels(sel, models) {
  document.querySelector(sel).innerHTML = Object.entries(models || {})
    .map(([name, md]) => `<tr><td>${name}</td>
      <td>${pct(md.by_horizon["1"].directional_accuracy_pct)}</td>
      <td>${pct(md.by_horizon["7"].directional_accuracy_pct)}</td>
      <td>${pct(md.by_horizon["30"].directional_accuracy_pct)}</td>
      <td>${pct(md.by_horizon["90"].directional_accuracy_pct)}</td>
      <td>${pct(md.overall.directional_accuracy_pct)}</td>
      <td>${pct(md.overall.mape_pct)}</td></tr>`)
    .join("") || "<tr><td colspan='7'>No data.</td></tr>";
}
async function loadModels() {
  const m = document.querySelector("#marketFilter").value;
  try {
    const d = await (await fetch(`/api/model-accuracy?market=${m}`)).json();
    renderModels("#modelRows", d.models);
  } catch { /* table stays on its loading message */ }
}
async function loadSymModels() {
  const sym = document.querySelector("#symModelInput").value.trim().toUpperCase();
  const status = document.querySelector("#symModelStatus");
  if (!sym) { status.textContent = "Enter a symbol first."; return; }
  status.textContent = "Scoring…";
  try {
    const res = await fetch(`/api/stocks/${sym}/model-accuracy`);
    const d = await res.json();
    if (!res.ok) { status.textContent = d.error || "Unknown symbol."; return; }
    status.textContent = `${sym} · ${d.origins_per_symbol} origins`;
    renderModels("#symModelRows", d.models);
  } catch { status.textContent = "Could not load."; }
}
document.querySelector("#symModelBtn").addEventListener("click", loadSymModels);
document.querySelector("#symModelInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") loadSymModels();
});
async function loadRelative() {
  const m = document.querySelector("#marketFilter").value;
  try {
    const d = await (await fetch(`/api/relative-accuracy?market=${m}`)).json();
    document.querySelector("#relativeRows").innerHTML = Object.entries(d.by_horizon || {})
      .map(([h, a]) => `<tr><td>${h}d</td><td>${a.matured}</td>
        <td>${pct(a.directional_accuracy_pct)}</td><td>${a.mae_pp ?? "—"}</td></tr>`)
      .join("") || "<tr><td colspan='4'>No data.</td></tr>";
  } catch { /* relative table is best-effort */ }
}
async function loadEarnCov() {
  const m = document.querySelector("#marketFilter").value;
  try {
    const d = await (await fetch(`/api/earnings-coverage?market=${m}`)).json();
    const buckets = d.by_surprise_bucket || {};
    document.querySelector("#earnBucketSummary").textContent =
      "By avg surprise: " + Object.entries(buckets)
        .map(([k, a]) => `${k} widened ${a.coverage_widened_pct ?? "—"}% (n=${a.n})`).join(" · ");
    document.querySelector("#earnCovRows").innerHTML = Object.entries(d.by_horizon || {})
      .map(([h, a]) => `<tr><td>${h}d</td><td>${a.n}</td>
        <td>${pct(a.coverage_raw_pct)}</td><td>${pct(a.coverage_widened_pct)}</td></tr>`)
      .join("") || "<tr><td colspan='4'>No data.</td></tr>";
  } catch { /* best-effort */ }
}
function drawCalChart(canvas, byHorizon) {
  const entries = Object.entries(byHorizon || {})
    .filter(([, a]) => a.coverage_pct != null)
    .sort((a, b) => parseInt(a[0], 10) - parseInt(b[0], 10));
  canvas.hidden = !entries.length;
  if (!entries.length) return;
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const slot = (W - 72) / entries.length;
  const Y = (v) => 14 + (1 - v / 100) * (H - 44);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  [0, 50, 80, 100].forEach((v) => {
    ctx.beginPath(); ctx.moveTo(8, Y(v)); ctx.lineTo(W - 64, Y(v)); ctx.stroke();
    ctx.fillText(v + "%", W - 56, Y(v) + 4);
  });
  ctx.strokeStyle = "#d29922"; ctx.setLineDash([5, 4]);
  ctx.beginPath(); ctx.moveTo(8, Y(80)); ctx.lineTo(W - 64, Y(80)); ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "#d29922"; ctx.fillText("target 80%", 12, Y(80) - 6);
  entries.forEach(([h, a], i) => {
    const x = 8 + i * slot;
    ctx.fillStyle = a.coverage_pct >= 70 && a.coverage_pct <= 90
      ? "rgba(46,160,67,.8)" : "rgba(248,81,73,.8)";
    ctx.fillRect(x + 2, Y(a.coverage_pct), Math.max(1, slot - 4), Y(0) - Y(a.coverage_pct));
    ctx.fillStyle = "#8b98a5";
    ctx.fillText(`${h}d`, x + 2, H - 4);
  });
}

async function loadCal() {
  const m = document.querySelector("#marketFilter").value;
  try {
    const d = await (await fetch(`/api/interval-calibration?market=${m}`)).json();
    document.querySelector("#calRows").innerHTML = Object.entries(d.by_horizon || {})
      .map(([h, a]) => `<tr><td>${h}d</td><td>${a.n}</td><td>${pct(a.coverage_pct)}</td></tr>`)
      .join("") || "<tr><td colspan='3'>No data.</td></tr>";
    drawCalChart(document.querySelector("#calChart"), d.by_horizon || {});
    const conf = d.by_confidence || {};
    document.querySelector("#calConf").textContent = Object.entries(conf)
      .map(([k, a]) => `${k}: ${pct(a.coverage_pct)} (n=${a.n})`).join(" · ");
  } catch { /* best-effort */ }
}
async function loadBuckets() {
  const m = document.querySelector("#marketFilter").value;
  try {
    const d = await (await fetch(`/api/relative-buckets?market=${m}`)).json();
    document.querySelector("#bucketRows").innerHTML = Object.entries(d.buckets || {})
      .map(([name, a]) => `<tr><td>${name}</td><td>${a.n}</td>
        <td>${a.avg_actual_relative_pct ?? "—"}</td><td>${pct(a.hit_pct)}</td></tr>`)
      .join("") || "<tr><td colspan='4'>No data.</td></tr>";
  } catch { /* best-effort */ }
}
async function loadEarnReact() {
  const m = document.querySelector("#marketFilter").value;
  try {
    const d = await (await fetch(`/api/earnings-reactions?market=${m}`)).json();
    const o = d.overall || {};
    document.querySelector("#earnReactSummary").textContent = o.n
      ? `Earnings-day reactions (n=${o.n}): avg |move| ${o.avg_abs_reaction_pct}%, median ${o.median_abs_reaction_pct}%, avg 5d drift after ${d.avg_5d_drift_pct}% (n=${d.drift_events}).`
      : "No earnings-reaction data yet.";
  } catch { /* best-effort */ }
}
async function loadMaturing() {
  try {
    const d = await (await fetch("/api/prediction-accuracy/maturing?days=30")).json();
    document.querySelector("#matureRows").textContent = d.total_pending
      ? `${d.total_pending} pending · next: ` + d.by_date.slice(0, 5)
          .map((g) => `${g.date}: ${g.count} (${g.symbols.slice(0, 3).join(", ")})`).join(" · ")
      : "No live predictions maturing in the next 30 days.";
  } catch { /* best-effort */ }
}
document.querySelector("#marketFilter").addEventListener("change", () => { load(); loadModels(); loadRelative(); loadEarnCov(); loadCal(); loadBuckets(); loadEarnReact(); });
document.querySelector("#sourceFilter").addEventListener("change", load);
document.querySelector("#backfillBtn").addEventListener("click", async () => {
  document.querySelector("#status").textContent = "Backfilling from history…";
  const res = await (await fetch("/api/prediction-accuracy/backfill", { method: "POST" })).json();
  document.querySelector("#status").textContent =
    `Backfill done: ${res.inserted} new forecast(s), ${res.total} total.`;
  load();
});
load();
loadModels();
loadRelative();
loadEarnCov();
loadCal();
loadBuckets();
loadEarnReact();
loadMaturing();
