"use strict";
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);
const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;

async function load() {
  const horizon = document.querySelector("#horizonSelect").value;
  const d = await (await fetch(`/api/digest?horizon=${horizon}`)).json();
  if (d.error) { document.querySelector("#generated").textContent = d.error; return; }
  document.querySelector("#generated").textContent =
    `Generated ${new Date(d.generated_at).toLocaleString()} · horizon ${d.horizon_days}d`;

  document.querySelector("#watchlist").innerHTML = d.watchlist.length
    ? d.watchlist.map((r) => `<div class="card">
        <h3>${r.symbol} · ${r.country === "IN" ? "India" : "US"}</h3>
        <div class="value">${fmt(r.price, r.currency)}</div>
        <div class="${r.day_change_pct >= 0 ? "up" : "down"}">${sign(r.day_change_pct)}% today</div>
        <div class="${r.change_pct_30d >= 0 ? "up" : "down"}">30d ${r.change_pct_30d == null ? "—" : sign(r.change_pct_30d) + "%"} (${r.signal ?? "—"})</div>
        ${r.nearest_alert ? `<div class="muted">Alert ${r.nearest_alert.condition} ${fmt(r.nearest_alert.target_price, r.currency)} (${sign(r.nearest_alert.distance_pct)}%)</div>` : ""}
      </div>`).join("")
    : `<p class="muted">No watchlist stocks yet.</p>`;

  const fc = d.portfolio_forecast;
  document.querySelector("#forecastSummary").innerHTML = Object.values(fc.by_currency || {})
    .map((b) => card(`${b.currency} forecast`,
      `${fmt(b.predicted_value, b.currency)} <small class="${b.change_pct >= 0 ? "up" : "down"}">${sign(b.change_pct)}%</small>`))
    .join("");
  document.querySelector("#forecastRows").innerHTML = fc.holdings?.length
    ? fc.holdings.map((h) => `<tr><td>${h.symbol}</td><td>${h.qty}</td>
        <td>${fmt(h.price, h.currency)}</td><td>${fmt(h.predicted_price, h.currency)}</td>
        <td class="${h.change_pct >= 0 ? "up" : "down"}">${sign(h.change_pct)}%</td>
        <td>${fmt(h.predicted_value, h.currency)}</td><td>${h.signal}</td></tr>`).join("")
    : "<tr><td colspan='7'>No holdings.</td></tr>";

  const a = d.accuracy;
  document.querySelector("#accuracySummary").innerHTML = [
    card("Predictions logged", a.total),
    card("Matured (scored)", a.matured),
    card("Directional accuracy", a.directional_accuracy_pct == null ? "—" : a.directional_accuracy_pct + "%"),
    card("MAPE", a.mape_pct == null ? "—" : a.mape_pct + "%"),
  ].join("");
}
document.querySelector("#horizonSelect").addEventListener("change", load);
document.querySelector("#printBtn").addEventListener("click", () => window.print());
load();
