"use strict";
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);

async function loadSymbols() {
  const rows = await (await fetch("/api/stocks")).json();
  document.querySelector("#symbols").innerHTML =
    rows.map((r) => `<option value="${r.symbol}">${r.name} (${r.country === "IN" ? "India" : "US"})</option>`).join("");
}

async function load() {
  const alerts = await (await fetch("/api/alerts")).json();
  const rows = document.querySelector("#rows");
  rows.innerHTML = alerts.length ? "" : "<tr><td colspan='7'>No alerts yet — create one above.</td></tr>";
  for (const a of alerts) {
    const tr = document.createElement("tr");
    const status = a.status === "triggered"
      ? `<span class="down">Triggered${a.triggered_price ? " @ " + fmt(a.triggered_price, a.currency) : ""}</span>`
      : a.status === "watching" ? `<span class="up">Watching</span>` : a.status;
    tr.innerHTML = `
      <td><a href="/stock/${a.symbol}">${a.symbol}</a></td>
      <td>${a.condition === "trailing"
        ? `Trailing −${a.trailing_pct}% (peak ${fmt(a.peak_price, a.currency)})`
        : `${a.condition === "above" ? "Above" : "Below"} ${fmt(a.target_price, a.currency)}`}</td>
      <td>${fmt(a.current_price, a.currency)}</td>
      <td class="${a.distance_pct >= 0 ? "up" : "down"}">${sign(a.distance_pct)}%</td>
      <td>${status}</td><td>${a.note || ""}</td>
      <td>${a.status === "triggered" ? `<button data-reactivate="${a.id}">Reactivate</button> ` : ""}
          <button data-delete="${a.id}">Delete</button></td>`;
    rows.appendChild(tr);
  }
}
document.querySelector("#rows").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-delete]"), re = e.target.closest("[data-reactivate]");
  if (del) await fetch(`/api/alerts/${del.dataset.delete}`, { method: "DELETE" });
  else if (re) await fetch(`/api/alerts/${re.dataset.reactivate}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active: true }) });
  else return;
  load();
});
document.querySelector("#alertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = data.symbol.toUpperCase();
  data.target_price = parseFloat(data.target_price);
  data.trailing_pct = parseFloat(data.trailing_pct);
  if (Number.isNaN(data.trailing_pct)) delete data.trailing_pct;
  if (Number.isNaN(data.target_price)) delete data.target_price;
  const res = await fetch("/api/alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  const body = await res.json();
  document.querySelector("#formMsg").textContent = res.ok
    ? `Alert created for ${body.symbol}: ${body.condition} ${fmt(body.target_price, body.currency)} (${body.status}).`
    : body.error;
  if (res.ok) load();
});
loadSymbols();
load();
setInterval(load, 10000);
