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
let groupFilter = null; // Set of symbols when a group is selected

async function load() {
  const [q, sort, mkt] = [$("#search").value, $("#sort").value, $("#marketFilter").value];
  const url = watchedOnly ? "/api/watchlist"
    : `/api/stocks?q=${encodeURIComponent(q)}&sort=${sort}&market=${mkt}`;
  let rows = await (await fetch(url)).json();
  if (watchedOnly && mkt !== "ALL") rows = rows.filter((r) => r.country === mkt);
  if (groupFilter) rows = rows.filter((r) => groupFilter.has(r.symbol));
  $("#rows").innerHTML = rows.length ? "" : "<tr><td colspan='9'>No stocks found.</td></tr>";
  for (const r of rows) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><button class="star ${r.watched ? "on" : ""}" data-sym="${r.symbol}" title="Toggle watchlist" aria-label="Toggle ${r.symbol} watchlist" aria-pressed="${r.watched}">${r.watched ? "★" : "☆"}</button></td>
      <td><a href="/stock/${r.symbol}">${r.symbol}</a>${r.real && (Date.now() - new Date(r.updated_at).getTime()) > 24 * 36e5 ? ' <span class="chip">stale</span>' : ""}</td>
      <td>${r.name}</td><td>${r.country === "IN" ? "India" : "US"}</td><td>${fmt(r.price, r.currency)}</td>
      <td class="${cls(r.change)}">${sign(r.change)}</td>
      <td class="${cls(r.change_pct)}">${sign(r.change_pct)}%</td>
      <td>${r.atm_iv_pct == null ? "—" : r.atm_iv_pct + "%"}</td>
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

async function loadEarningsStrip() {
  try {
    const d = await (await fetch("/api/earnings/upcoming?days=30")).json();
    const rows = (d.upcoming || []).slice(0, 8);
    $("#earningsStrip").innerHTML = rows.length
      ? rows.map((r) => `<div class="card"><h3>${r.symbol} · in ${r.days_to}d</h3>
          <div class="value">${r.next_date}</div>
          <div class="muted">${r.name}${r.eps_estimate != null ? " · EPS est " + r.eps_estimate : ""}${r.eps_surprise_streak > 0 ? ` · ×${r.eps_surprise_streak} beats` : r.eps_surprise_streak < 0 ? ` · ×${-r.eps_surprise_streak} misses` : ""}</div></div>`).join("")
      : `<p class="muted">No earnings in the next 30 days (from cache).</p>`;
  } catch { /* strip is best-effort */ }
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function loadTrending() {
  try {
    const d = await (await fetch("/api/trending-news?days=7")).json();
    const rows = d.trending || [];
    $("#trendingStrip").innerHTML = rows.length
      ? rows.slice(0, 6).map((r) => `<div class="card">
          <h3>${esc(r.symbol)} · ${r.mentions} headline${r.mentions === 1 ? "" : "s"}</h3>
          <div class="${r.avg_sentiment > 0.2 ? "up" : r.avg_sentiment < -0.2 ? "down" : "muted"}">sentiment ${r.avg_sentiment ?? "—"}${r.atm_iv_pct != null ? ` · IV ${r.atm_iv_pct}%${r.iv_percentile_pct != null ? ` (${r.iv_percentile_pct}p)` : ""}` : ""}</div>
          <div class="muted">${esc(r.latest_title)}</div></div>`).join("")
      : `<p class="muted">No recent headlines cached yet.</p>`;
  } catch { /* trending is best-effort */ }
}

async function loadFlows() {
  try {
    const d = await (await fetch("/api/market-flows?days=30")).json();
    const rows = d.flows || [];
    if (!rows.length) {
      $("#flowsStrip").innerHTML = `<p class="muted">FII/DII flows unavailable (NSE feed).</p>`;
      return;
    }
    const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
    const amt = (v) => v == null ? "—" : `${sign(v)} cr`;
    const last = rows[rows.length - 1];
    $("#flowsStrip").innerHTML = [
      card("FII net (30d)", `<span class="${d.fii_net_total >= 0 ? "up" : "down"}">${amt(d.fii_net_total)}</span>`),
      card("DII net (30d)", `<span class="${d.dii_net_total >= 0 ? "up" : "down"}">${amt(d.dii_net_total)}</span>`),
      card(`Latest ${last.date}`, `FII ${amt(last.fii_net)} · DII ${amt(last.dii_net)}`),
    ].join("");
  } catch { /* flows strip is best-effort */ }
}

function drawRRG(canvas, sectors) {
  const wrap = document.querySelector("#rrgWrap");
  wrap.hidden = !sectors.length;
  if (!sectors.length) return;
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height;
  const xs = sectors.map((s) => s.rs_ratio), ys = sectors.map((s) => s.rs_momentum);
  let minX = Math.min(100, ...xs), maxX = Math.max(100, ...xs);
  let minY = Math.min(100, ...ys), maxY = Math.max(100, ...ys);
  const padX = (maxX - minX) * 0.12 || 1, padY = (maxY - minY) * 0.12 || 1;
  minX -= padX; maxX += padX; minY -= padY; maxY += padY;
  const X = (v) => 8 + ((v - minX) / (maxX - minX)) * (W - 72);
  const Y = (v) => 10 + (1 - (v - minY) / (maxY - minY)) * (H - 36);
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#2a343f"; ctx.fillStyle = "#8b98a5"; ctx.font = "12px system-ui";
  ctx.beginPath(); ctx.moveTo(X(100), Y(minY)); ctx.lineTo(X(100), Y(maxY)); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(X(minX), Y(100)); ctx.lineTo(X(maxX), Y(100)); ctx.stroke();
  ctx.fillText("Leading", X(100) + 6, Y(maxY) + 12);
  ctx.fillText("Weakening", X(100) + 6, Y(minY) - 6);
  ctx.fillText("Lagging", X(minX) + 6, Y(minY) - 6);
  ctx.fillText("Improving", X(minX) + 6, Y(maxY) + 12);
  ctx.fillText("RS-Ratio →", W - 120, H - 4);
  const colors = { Leading: "#2ea043", Weakening: "#d29922", Lagging: "#f85149", Improving: "#58a6ff" };
  for (const s of sectors) {
    ctx.beginPath(); ctx.arc(X(s.rs_ratio), Y(s.rs_momentum), 5, 0, Math.PI * 2);
    ctx.fillStyle = colors[s.quadrant] || "#8b98a5"; ctx.fill();
    ctx.fillStyle = "#e6edf3";
    ctx.fillText(s.sector, X(s.rs_ratio) + 8, Y(s.rs_momentum) + 4);
  }
}

async function loadRRG() {
  try {
    const sel = document.querySelector("#marketFilter")?.value;
    const mkt = sel === "US" ? "US" : "IN";
    const d = await (await fetch(`/api/sector-rotation?market=${mkt}`)).json();
    drawRRG(document.querySelector("#rrgChart"), d.sectors || []);
  } catch { /* RRG is best-effort */ }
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
    const gid = $("#digestGroupSelect")?.value;
    const rows = await (await fetch(`/api/watchlist/digest${gid ? `?group_id=${gid}` : ""}`)).json();
    if (!Array.isArray(rows)) return;
    if (rows.length) {
      const adv = rows.filter((r) => r.day_change_pct > 0).length;
      const avg = rows.reduce((s, r) => s + (r.day_change_pct || 0), 0) / rows.length;
      const best = rows.reduce((m, r) => (r.day_change_pct > m.day_change_pct ? r : m));
      const worst = rows.reduce((m, r) => (r.day_change_pct < m.day_change_pct ? r : m));
      $("#digestSummary").textContent =
        `${rows.length} watched · ${adv} advancing · avg ${sign(avg)}% today · ` +
        `best ${best.symbol} ${sign(best.day_change_pct)}% · worst ${worst.symbol} ${sign(worst.day_change_pct)}%`;
    } else {
      $("#digestSummary").textContent = "";
    }
    $("#digest").innerHTML = rows.length ? rows.map((r) => `
      <div class="card">
        <h3><a href="/stock/${r.symbol}">${r.symbol}</a> · ${r.country === "IN" ? "India" : "US"}</h3>
        <div class="value">${fmt(r.price, r.currency)}</div>
        <div class="${cls(r.day_change_pct)}">${sign(r.day_change_pct)}% today</div>
        <div class="${r.change_pct_30d >= 0 ? "up" : "down"}">30d forecast ${r.change_pct_30d == null ? "—" : sign(r.change_pct_30d) + "%"}</div>
        <div class="muted">${r.signal ?? ""}${r.mtf_alignment ? ` · MTF ${r.mtf_alignment} (${r.mtf_score})` : ""}${r.news_sentiment != null ? ` · news ${r.news_sentiment}` : ""}${r.atm_iv_pct != null ? ` · IV ${r.atm_iv_pct}%${r.iv_percentile_pct != null ? ` (${r.iv_percentile_pct}p)` : ""}` : ""}${r.earnings_avg_abs_reaction_pct != null ? ` · earn |move| ${r.earnings_avg_abs_reaction_pct}%` : ""}${r.analyst_recommendation != null ? ` · rec ${r.analyst_recommendation}` : ""}${r.target_upside_pct != null ? ` · upside ${sign(r.target_upside_pct)}%` : ""}${r.nearest_alert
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
$("#marketFilter").addEventListener("change", () => { load(); loadBreadth(); loadRRG(); });
$("#watchedOnly").addEventListener("change", (e) => { watchedOnly = e.target.checked; load(); });
$("#wlImportBtn").addEventListener("click", async () => {
  const file = $("#wlImportFile").files[0];
  const msg = $("#groupMsg");
  if (!file) { msg.textContent = "Choose a CSV file first."; return; }
  const res = await fetch("/api/watchlist/import", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ csv: await file.text() }) });
  const out = await res.json();
  msg.textContent = res.ok
    ? `Imported ${out.added} symbol(s)${out.unknown.length ? `; unknown: ${out.unknown.join(", ")}` : ""}.`
    : out.error;
  if (res.ok) { load(); loadDigest(); }
});

const _q = new URLSearchParams(location.search).get("q");
if (_q) $("#search").value = _q;
async function loadGroups() {
  try {
    const groups = await (await fetch("/api/watchlist/groups")).json();
    if (!Array.isArray(groups)) return;
    const sel = $("#groupSelect");
    const current = sel.value;
    sel.innerHTML = `<option value="">All stocks</option>` +
      groups.map((g) => `<option value="${g.id}">${g.name} (${g.symbols.length})</option>`).join("");
    if (current) sel.value = current;
    const dsel = $("#digestGroupSelect");
    if (dsel) {
      const dcur = dsel.value;
      dsel.innerHTML = `<option value="">All watchlist</option>` +
        groups.map((g) => `<option value="${g.id}">${g.name}</option>`).join("");
      if (dcur) dsel.value = dcur;
    }
    if (sel.value) {
      const g = groups.find((x) => String(x.id) === sel.value);
      groupFilter = g ? new Set(g.symbols) : null;
    }
  } catch { /* groups are best-effort */ }
}
$("#groupCreate").addEventListener("click", async () => {
  const name = $("#groupName").value.trim();
  const msg = $("#groupMsg");
  if (!name) { msg.textContent = "Enter a group name first."; return; }
  const res = await fetch("/api/watchlist/groups", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
  msg.textContent = res.ok ? `Group “${name}” created — select it, then add symbols below.` : (await res.json()).error;
  $("#groupName").value = "";
  loadGroups();
});
$("#digestGroupSelect").addEventListener("change", loadDigest);
$("#groupAdd").addEventListener("click", async () => {
  const gid = $("#groupSelect").value;
  const sym = $("#groupSymbol").value.trim().toUpperCase();
  const msg = $("#groupMsg");
  if (!gid) { msg.textContent = "Select a group first."; return; }
  if (!sym) { msg.textContent = "Enter a symbol first."; return; }
  const res = await fetch(`/api/watchlist/groups/${gid}/members`, { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol: sym }) });
  msg.textContent = res.ok ? `Added ${sym} to group.` : (await res.json()).error;
  await loadGroups();
  load();
});
$("#groupSelect").addEventListener("change", async (e) => {
  if (!e.target.value) { groupFilter = null; load(); return; }
  await loadGroups();
  load();
});

async function loadMarketStatus() {
  try {
    const d = await (await fetch("/api/market-status")).json();
    const parts = Object.entries(d.markets || {}).map(([code, s]) =>
      `${code === "US" ? "US" : "India"} ${s.open ? "open" : `closed (${s.reason})`}`);
    const banner = $("#marketBanner");
    if (parts.some((p) => p.includes("closed"))) {
      banner.hidden = false;
      banner.textContent = "Market status: " + parts.join(" · ");
    }
  } catch { /* banner is best-effort */ }
}

load();
loadMarketStatus();
loadDigest();
loadGroups();
loadBreadth();
loadFlows();
loadRRG();
document.querySelector("#newsRefreshAllBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#newsRefreshMsg");
  msg.textContent = "Refreshing headlines…";
  try {
    const d = await (await fetch("/api/news/refresh-all", { method: "POST" })).json();
    msg.textContent = d.error || `Headlines refreshed for ${d.updated_symbols} symbol(s).`;
    loadTrending();
  } catch { msg.textContent = "Refresh failed."; }
});
document.querySelector("#optRefreshAllBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#optRefreshMsg");
  const mkt = document.querySelector("#marketFilter").value;
  msg.textContent = "Refreshing options…";
  try {
    const d = await (await fetch(`/api/options/refresh-all?market=${mkt}`, { method: "POST" })).json();
    msg.textContent = d.error || `Options refreshed for ${d.updated_symbols} symbol(s).`;
  } catch { msg.textContent = "Refresh failed."; }
});

loadIndices();
loadEarningsStrip();
loadTrending();
setInterval(load, 5000);
window.addEventListener("stocktick", load);
setInterval(loadDigest, 60000);
setInterval(loadBreadth, 300000);
setInterval(loadIndices, 300000);

// Offline-first mutation outbox (6.3). Conflict policy is REJECT + NOTIFY:
// a queued write is only replayed when the server snapshot it was queued
// against is unchanged. Divergent writes are never silently overwritten.
window.offlineQueue = {
  key: "st_offline_queue_v1",
  conflictKey: "st_offline_conflicts_v1",
  enqueue(op) {
    const q = JSON.parse(localStorage.getItem(this.key) || "[]");
    q.push({ ...op, ts: Date.now() });
    localStorage.setItem(this.key, JSON.stringify(q));
    window.dispatchEvent(new CustomEvent("offline-queued", { detail: op }));
  },
  conflicts() {
    return JSON.parse(localStorage.getItem(this.conflictKey) || "[]");
  },
  _notifyConflict(item, reason) {
    const conflicts = this.conflicts();
    conflicts.push({ ...item, reason, ts: Date.now() });
    localStorage.setItem(this.conflictKey, JSON.stringify(conflicts));
    window.dispatchEvent(new CustomEvent("offline-conflict", { detail: { item, reason } }));
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification("Change not replayed", {
        body: `${item.method || "POST"} ${item.url} was not sent: ${reason}. Review it in the app.`,
      });
    }
  },
  async flush(fetchFn) {
    const f = fetchFn || fetch;
    const q = JSON.parse(localStorage.getItem(this.key) || "[]");
    const remaining = [];
    for (const item of q) {
      if (item.snapshotUrl) {
        // Verify the resource has not diverged since the write was queued.
        let current;
        try {
          const res = await f(item.snapshotUrl, { headers: { Accept: "application/json" } });
          current = await res.json();
        } catch (_) {
          remaining.push(item);  // cannot verify -> keep, never overwrite blindly
          continue;
        }
        if (item.snapshot !== undefined &&
            JSON.stringify(current) !== JSON.stringify(item.snapshot)) {
          this._notifyConflict(item, "server state changed while offline");
          continue;
        }
      }
      try {
        const res = await f(item.url, {
          method: item.method || "POST",
          headers: { "Content-Type": "application/json" },
          body: item.body === undefined ? undefined : JSON.stringify(item.body),
        });
        if (res.ok || (res.status >= 400 && res.status < 500)) {
          if (!res.ok && res.status !== 409) {
            this._notifyConflict(item, `server rejected the change (${res.status})`);
          }
          continue;  // accepted, or permanently rejected and reported
        }
        remaining.push(item);  // 5xx / 429: retry later
      } catch (_) {
        remaining.push(item);  // still offline
      }
    }
    localStorage.setItem(this.key, JSON.stringify(remaining));
    return remaining.length;
  },
};
window.addEventListener("online", () => { window.offlineQueue.flush(); });

// Any form marked data-offline-queue is queued instead of lost when offline.
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (!(form instanceof HTMLFormElement) || !form.matches("form[data-offline-queue]")) return;
  if (navigator.onLine) return;
  e.preventDefault();
  window.offlineQueue.enqueue({
    url: form.action || location.href,
    method: (form.method || "post").toUpperCase(),
    body: Object.fromEntries(new FormData(form)),
  });
  form.dispatchEvent(new CustomEvent("offline-queued", { bubbles: true }));
});
// Bottom-sheet toggle and the PWA install prompt live in templates/base.html
// so every page gets the same implementation (3.1).
