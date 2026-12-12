"use strict";
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);

function table(title, rows) {
  return `<h2>${title}</h2><table class="stocks">
    <thead><tr><th>#</th><th>Symbol</th><th>Company</th><th>Market</th><th>Sector</th><th>Price</th><th>Return</th></tr></thead>
    <tbody>${rows.map((r, i) => `<tr><td>${i + 1}</td>
      <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
      <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.sector}</td><td>${r.price}</td>
      <td class="${r.return_pct >= 0 ? "up" : "down"}">${sign(r.return_pct)}%</td></tr>`).join("")}
    </tbody></table>`;
}

async function load() {
  const m = document.querySelector("#marketFilter").value;
  const d = await (await fetch(`/api/leaderboards?market=${m}`)).json();
  if (d.error) { document.querySelector("#boards").innerHTML = `<p class="down">${d.error}</p>`; return; }
  document.querySelector("#boards").innerHTML =
    Object.entries(d.by_horizon).map(([h, b]) =>
      table(`Top movers — ${h}d`, b.top) +
      table(`Biggest laggards — ${h}d`, b.bottom)).join("");
}
document.querySelector("#marketFilter").addEventListener("change", load);
load();
