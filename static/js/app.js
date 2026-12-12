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

async function loadIndices() {
  try {
    const d = await (await fetch("/api/indices")).json();
    $("#indexStrip").innerHTML = (d.indices || []).map((r) => `
      <div class="card"><h3>${r.name}</h3>
      <div class="value">${Number(r.price).toLocaleString()}</div>
      <div class="${r.change_pct >= 0 ? "up" : "down"}">${sign(r.change_pct)}%</div></div>`).join("");
  } catch { /* strip is best-effort */ }
}

async function loadBreadth() {
  try {
    const d = await (await fetch(`/api/market-breadth?market=${$("#marketFilter").value}`)).json();
    if (d.error) return;
    const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
    $("#breadthCards").innerHTML = [
      card("% above SMA50", d.pct_above_sma50 + "%"),
      card("% above SMA200", d.pct_above_sma200 + "%"),
      card("Advancers today", d.pct_advancers_today + "%"),
      card("Avg RSI(14)", d.avg_rsi_14 ?? "—"),
    ].join("");
  } catch { /* breadth is best-effort */ }
}

async function loadDigest() {
  try {
    const rows = await (await fetch("/api/watchlist/digest")).json();
    if (!Array.isArray(rows)) return;
    $("#digest").innerHTML = rows.length ? rows.map((r) => `
      <div class="card">
        <h3><a href="/stock/${r.symbol}">${r.symbol}</a> · ${r.country === "IN" ? "India" : "US"}</h3>
        <div class="value">${fmt(r.price, r.currency)}</div>
        <div class="${cls(r.day_change_pct)}">${sign(r.day_change_pct)}% today</div>
        <div class="${r.change_pct_30d >= 0 ? "up" : "down"}">30d forecast ${r.change_pct_30d == null ? "—" : sign(r.change_pct_30d) + "%"}</div>
        <div class="muted">${r.signal ?? ""}${r.nearest_alert
          ? ` · alert ${r.nearest_alert.condition} ${fmt(r.nearest_alert.target_price, r.currency)} (${sign(r.nearest_alert.distance_pct)}%)`
          : ""}</div>
      </div>`).join("")
      : `<p class="muted">Star stocks above to pin a digest card here.</p>`;
  } catch { /* digest is decorative; table still works */ }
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
$("#marketFilter").addEventListener("change", () => { load(); loadBreadth(); });
$("#watchedOnly").addEventListener("change", (e) => { watchedOnly = e.target.checked; load(); });
const _q = new URLSearchParams(location.search).get("q");
if (_q) $("#search").value = _q;
load();
loadDigest();
loadBreadth();
loadIndices();
setInterval(load, 5000);
setInterval(loadDigest, 60000);
setInterval(loadBreadth, 300000);
setInterval(loadIndices, 300000);
