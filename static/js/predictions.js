"use strict";
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);
let horizon = 30;

async function load() {
  const market = document.querySelector("#marketFilter").value;
  document.querySelector("#csvLink").href = `/api/reports/predictions.csv?market=${market}&horizon=${horizon}`;
  const data = await (await fetch(`/api/predictions?market=${market}&horizon=${horizon}`)).json();
  const rows = document.querySelector("#rows");
  rows.innerHTML = data.predictions.length ? "" : "<tr><td colspan='11'>No stocks.</td></tr>";
  for (const r of data.predictions) {
    const tr = document.createElement("tr");
    const sigCls = r.signal === "Bullish" ? "up" : r.signal === "Bearish" ? "down" : "";
    tr.innerHTML = `
      <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
      <td>${r.country === "IN" ? "India" : "US"}</td><td>${fmt(r.price, r.currency)}</td>
      <td>${fmt(r.predicted_price, r.currency)}</td>
      <td class="${r.change_pct >= 0 ? "up" : "down"}">${sign(r.change_pct)}%</td>
      <td>${fmt(r.low, r.currency)} – ${fmt(r.high, r.currency)}</td>
      <td class="${sigCls}">${r.signal}</td><td>${r.confidence}</td>
      <td>${r.directional_accuracy_pct}%</td>
      <td>${r.real ? "Yahoo" : "Simulated"}</td>`;
    rows.appendChild(tr);
  }
  document.querySelector("#updated").textContent = `Forecasts for ${horizon}d horizon`;
}
document.querySelector("#marketFilter").addEventListener("change", load);
document.querySelector("#horizons").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-horizon]"); if (!b) return;
  document.querySelectorAll("#horizons button").forEach((x) => x.classList.toggle("active", x === b));
  horizon = parseInt(b.dataset.horizon, 10); load();
});
load();
