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
  const data = await (await fetch(`/api/screener?${params}`)).json();
  if (data.error) {
    document.querySelector("#count").textContent = data.error;
    document.querySelector("#rows").innerHTML = "";
    return;
  }
  document.querySelector("#count").textContent =
    `${data.count} match${data.count === 1 ? "" : "es"} · ${data.horizon_days}d horizon`;
  const rows = document.querySelector("#rows");
  rows.innerHTML = data.results.length ? "" : "<tr><td colspan='15'>No stocks match these filters.</td></tr>";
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
      <td>${r.days_to_earnings == null ? "—" : `${r.days_to_earnings}d (${r.next_earnings_date})`}</td>`;
    rows.appendChild(tr);
  }
}
document.querySelector("#screenerForm").addEventListener("submit", (e) => {
  e.preventDefault(); run();
});
run();
