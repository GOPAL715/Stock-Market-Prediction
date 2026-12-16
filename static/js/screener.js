"use strict";
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);
const fmtCompact = (n, cur) => n == null ? "—" :
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD",
    notation: "compact", maximumFractionDigits: 2 }).format(n);

async function run() {
  const params = new URLSearchParams(new FormData(document.querySelector("#screenerForm")));
  for (const [k, v] of [...params.entries()]) if (v === "") params.delete(k);
  history.replaceState(null, "", params.toString() ? `?${params}` : location.pathname);
  const csvParams = new URLSearchParams(params); csvParams.set("format", "csv");
  document.querySelector("#csvExport").href = `/api/screener?${csvParams}`;
  const data = await (await fetch(`/api/screener?${params}`)).json();
  if (data.error) {
    document.querySelector("#count").textContent = data.error;
    document.querySelector("#rows").innerHTML = "";
    return;
  }
  if (data.fast) {
    document.querySelector("#count").textContent =
      `${data.count} match${data.count === 1 ? "" : "es"} · fast quotes-only mode`;
    const rows = document.querySelector("#rows");
    rows.innerHTML = data.results.length ? "" : "<tr><td colspan='18'>No stocks match these filters.</td></tr>";
    for (const r of data.results) {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td><td>${r.sector}</td>
        <td>${r.country === "IN" ? "India" : r.country || "—"}</td><td>${fmt(r.price, r.currency)}</td>
        <td class="${r.change_pct >= 0 ? "up" : "down"}">${sign(r.change_pct)}%</td>
        <td colspan="12" class="muted">fast mode — open the stock page for the forecast</td>`;
      rows.appendChild(tr);
    }
    return;
  }
  document.querySelector("#count").textContent =
    `${data.count} match${data.count === 1 ? "" : "es"} · ${data.horizon_days}d horizon`;
  const rows = document.querySelector("#rows");
  rows.innerHTML = data.results.length ? "" : "<tr><td colspan='18'>No stocks match these filters.</td></tr>";
  for (const r of data.results) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td><td>${r.sector}</td>
      <td>${r.country === "IN" ? "India" : "US"}</td><td>${fmt(r.price, r.currency)} → ${fmt(r.predicted_price, r.currency)}</td>
      <td class="${r.day_change_pct >= 0 ? "up" : "down"}">${sign(r.day_change_pct)}%</td>
      <td class="${r.change_pct >= 0 ? "up" : "down"}">${sign(r.change_pct)}%</td>
      <td class="${r.signal === "Bullish" ? "up" : r.signal === "Bearish" ? "down" : ""}">${r.signal}</td>
      <td>${r.rsi_14}</td><td>${r.trend}</td><td>${r.confidence}</td>
      <td>${fmtCompact(r.market_cap, r.currency)}</td><td>${r.pe_ratio ?? "—"}</td>
      <td>${r.sector_relative_signal ? `${sign(r.sector_relative_change_pct)}%` : "—"}</td>
      <td>${r.days_to_earnings == null ? "—" : `${r.days_to_earnings}d (${r.next_earnings_date})`}</td>
      <td>${r.atm_iv_pct == null ? "—" : `${r.atm_iv_pct}%${r.iv_percentile_pct != null ? ` (${r.iv_percentile_pct}p)` : ""}`}</td>
      <td>${r.earnings_avg_abs_reaction_pct == null ? "—" : `${r.earnings_avg_abs_reaction_pct}%${r.eps_surprise_streak >= 2 ? ` (×${r.eps_surprise_streak} beats)` : r.eps_surprise_streak <= -2 ? ` (×${-r.eps_surprise_streak} misses)` : ""}`}</td>
      <td>${r.recommendation_mean == null ? "—" : `${r.recommendation_mean}${r.analyst_count != null ? ` (${r.analyst_count})` : ""}`}</td>`;
    rows.appendChild(tr);
  }
}
document.querySelector("#screenerForm").addEventListener("submit", (e) => {
  e.preventDefault(); run();
});

let presets = [];
async function loadPresets() {
  try {
    presets = await (await fetch("/api/screener/presets")).json();
  } catch { presets = []; }
  const sel = document.querySelector("#presetSelect");
  sel.innerHTML = `<option value="">Saved presets…</option>` +
    presets.map((p) => `<option value="${p.id}">${p.name}</option>`).join("");
}
document.querySelector("#presetSave").addEventListener("click", async () => {
  const name = document.querySelector("#presetName").value.trim();
  const msg = document.querySelector("#presetMsg");
  if (!name) { msg.textContent = "Enter a preset name first."; return; }
  const params = Object.fromEntries(new FormData(document.querySelector("#screenerForm")));
  for (const k of Object.keys(params)) if (params[k] === "") delete params[k];
  const res = await fetch("/api/screener/presets", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, params }) });
  msg.textContent = res.ok ? `Saved “${name}”.` : (await res.json()).error;
  loadPresets();
});
document.querySelector("#presetSelect").addEventListener("change", (e) => {
  const preset = presets.find((p) => String(p.id) === e.target.value);
  if (!preset) return;
  const form = document.querySelector("#screenerForm");
  for (const [k, v] of Object.entries(preset.params)) {
    const el = form.elements[k];
    if (el) el.value = v;
  }
  document.querySelector("#presetMsg").textContent = `Applied “${preset.name}”.`;
  run();
});
document.querySelector("#presetDelete").addEventListener("click", async () => {
  const id = document.querySelector("#presetSelect").value;
  const msg = document.querySelector("#presetMsg");
  if (!id) { msg.textContent = "Select a preset first."; return; }
  await fetch(`/api/screener/presets/${id}`, { method: "DELETE" });
  msg.textContent = "Preset deleted.";
  loadPresets();
});
let warmTimer = null;
async function pollWarm() {
  const msg = document.querySelector("#warmMsg");
  try {
    const st = await (await fetch("/api/screener/warm/status")).json();
    msg.textContent = st.running
      ? `Warming forecasts… ${st.done}/${st.total} (${st.market})`
      : st.total ? `Forecasts warm: ${st.done}/${st.total} (${st.market}) — screener will be fast now.` : "";
    if (!st.running && warmTimer) { clearInterval(warmTimer); warmTimer = null; }
  } catch { /* best-effort */ }
}
document.querySelector("#warmBtn").addEventListener("click", async () => {
  const mf = document.querySelector("#screenerForm [name=market]")?.value || "ALL";
  const res = await fetch(`/api/screener/warm?market=${mf}`, { method: "POST" });
  const d = await res.json();
  document.querySelector("#warmMsg").textContent = d.error || "";
  if (!warmTimer) warmTimer = setInterval(pollWarm, 2000);
  pollWarm();
});
pollWarm();

loadPresets();
// Deep-link: initialize the form from ?params=... when present.
(function initFromUrl() {
  const form = document.querySelector("#screenerForm");
  for (const [k, v] of new URLSearchParams(location.search).entries()) {
    const el = form.elements[k];
    if (el) el.value = v;
  }
})();
run();
