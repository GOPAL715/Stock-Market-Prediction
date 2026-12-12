"use strict";
const $ = (s) => document.querySelector(s);
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const cls = (n) => (n >= 0 ? "up" : "down");
const sign = (n) => (n >= 0 ? "+" : "") + n.toFixed(2);

function sparkline(canvas, data, up) {
  const ctx = canvas.getContext("2d"), w = canvas.width, h = canvas.height;
  const min = Math.min(...data), max = Math.max(...data), range = max - min || 1;
  ctx.clearRect(0, 0, w, h);
  ctx.beginPath();
  data.forEach((v, i) => {
    const x = (i / (data.length - 1)) * w, y = h - ((v - min) / range) * (h - 4) - 2;
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.strokeStyle = up ? "#2ea043" : "#da3633";
  ctx.lineWidth = 1.5; ctx.stroke();
}

let watchedOnly = false;

async function load() {
  const [q, sort, mkt] = [$("#search").value, $("#sort").value, $("#marketFilter").value];
  const url = watchedOnly ? "/api/watchlist"
    : `/api/stocks?q=${encodeURIComponent(q)}&sort=${sort}&market=${mkt}`;
  let rows = await (await fetch(url)).json();
  if (watchedOnly && mkt !== "ALL") rows = rows.filter((r) => r.country === mkt);
  $("#rows").innerHTML = rows.length ? "" : "<tr><td colspan='8'>No stocks found.</td></tr>";
  for (const r of rows) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><button class="star ${r.watched ? "on" : ""}" data-sym="${r.symbol}" title="Toggle watchlist">${r.watched ? "★" : "☆"}</button></td>
      <td><a href="/stock/${r.symbol}">${r.symbol}</a></td>
      <td>${r.name}</td><td>${r.country === "IN" ? "India" : "US"}</td><td>${fmt(r.price, r.currency)}</td>
      <td class="${cls(r.change)}">${sign(r.change)}</td>
      <td class="${cls(r.change_pct)}">${sign(r.change_pct)}%</td>
      <td><canvas width="110" height="28"></canvas></td>`;
    $("#rows").appendChild(tr);
    sparkline(tr.querySelector("canvas"), r.sparkline, r.change >= 0);
  }
  $("#updated").textContent = "Updated " + new Date().toLocaleTimeString();
}

$("#rows").addEventListener("click", async (e) => {
  const btn = e.target.closest(".star"); if (!btn) return;
  const sym = btn.dataset.sym, on = btn.classList.toggle("on");
  btn.textContent = on ? "★" : "☆";
  await fetch(on ? "/api/watchlist" : `/api/watchlist/${sym}`, {
    method: on ? "POST" : "DELETE",
    headers: { "Content-Type": "application/json" },
    body: on ? JSON.stringify({ symbol: sym }) : undefined,
  });
  if (watchedOnly) load();
});
$("#search").addEventListener("input", load);
$("#sort").addEventListener("change", load);
$("#marketFilter").addEventListener("change", load);
$("#watchedOnly").addEventListener("change", (e) => { watchedOnly = e.target.checked; load(); });
load();
setInterval(load, 5000);
