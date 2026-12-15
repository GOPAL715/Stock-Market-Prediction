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
async function loadTemplates() {
  try {
    const rows = await (await fetch("/api/alert-templates")).json();
    document.querySelector("#tplSelect").innerHTML =
      `<option value="">Templates…</option>` +
      (Array.isArray(rows) ? rows.map((t) =>
        `<option value="${t.id}">${t.name} (${t.condition}${t.trailing_pct ? " −" + t.trailing_pct + "%" : ""})</option>`).join("") : "");
  } catch { /* templates are best-effort */ }
}
function formAlertData() {
  const data = Object.fromEntries(new FormData(document.querySelector("#alertForm")));
  data.symbol = (data.symbol || "").toUpperCase();
  data.target_price = parseFloat(data.target_price);
  data.trailing_pct = parseFloat(data.trailing_pct);
  if (Number.isNaN(data.trailing_pct)) delete data.trailing_pct;
  if (Number.isNaN(data.target_price)) delete data.target_price;
  return data;
}
document.querySelector("#tplSave").addEventListener("click", async () => {
  const msg = document.querySelector("#tplMsg");
  const name = document.querySelector("#tplName").value.trim();
  if (!name) { msg.textContent = "Enter a template name first."; return; }
  const d = formAlertData();
  const res = await fetch("/api/alert-templates", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, condition: d.condition, trailing_pct: d.trailing_pct, note: d.note || "" }) });
  msg.textContent = res.ok ? `Template “${name}” saved.` : (await res.json()).error;
  loadTemplates();
});
document.querySelector("#tplApply").addEventListener("click", async () => {
  const id = document.querySelector("#tplSelect").value;
  const msg = document.querySelector("#tplMsg");
  if (!id) { msg.textContent = "Select a template first."; return; }
  const d = formAlertData();
  const res = await fetch(`/api/alert-templates/${id}/apply`, { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol: d.symbol, target_price: d.target_price }) });
  msg.textContent = res.ok ? `Alert created for ${d.symbol}.` : (await res.json()).error;
  if (res.ok) load();
});
document.querySelector("#tplDelete").addEventListener("click", async () => {
  const id = document.querySelector("#tplSelect").value;
  const msg = document.querySelector("#tplMsg");
  if (!id) { msg.textContent = "Select a template first."; return; }
  await fetch(`/api/alert-templates/${id}`, { method: "DELETE" });
  msg.textContent = "Template deleted.";
  loadTemplates();
});
async function loadFundAlerts() {
  try {
    const rows = await (await fetch("/api/fundamental-alerts")).json();
    const labels = { pe: "P/E", target_upside: "Analyst upside %",
                     recommendation: "Analyst recommendation", rsi: "RSI(14)",
                     mtf_score: "MTF score", news_sentiment: "News sentiment",
                     iv_percentile: "IV percentile" };
    document.querySelector("#fundAlertRows").innerHTML = Array.isArray(rows) && rows.length
      ? rows.map((a) => `<tr><td><a href="/stock/${a.symbol}">${a.symbol}</a></td>
          <td>${labels[a.metric] || a.metric}</td><td>${a.direction} ${a.threshold}</td>
          <td>${a.last_value ?? "—"}</td>
          <td>${a.triggered_at ? "Triggered" : a.active ? "Watching" : "Inactive"}</td>
          <td><button data-funddel="${a.id}">Delete</button></td></tr>`).join("")
      : "<tr><td colspan='6'>No fundamental alerts.</td></tr>";
  } catch { /* best-effort */ }
}
document.querySelector("#fundAlertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = (data.symbol || "").toUpperCase();
  data.threshold = parseFloat(data.threshold);
  const res = await fetch("/api/fundamental-alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#fundAlertMsg").textContent =
    res.ok ? "Fundamental alert created." : (await res.json()).error;
  if (res.ok) loadFundAlerts();
});
document.querySelector("#fundAlertRows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-funddel]");
  if (!b) return;
  await fetch(`/api/fundamental-alerts/${b.dataset.funddel}`, { method: "DELETE" });
  loadFundAlerts();
});
async function loadFormulaAlerts() {
  try {
    const rows = await (await fetch("/api/formula-alerts")).json();
    document.querySelector("#formulaAlertRows").innerHTML = Array.isArray(rows) && rows.length
      ? rows.map((a) => `<tr><td><a href="/stock/${a.symbol}">${a.symbol}</a></td>
          <td><code>${a.formula}</code></td>
          <td>${a.last_value == null ? "—" : Number(a.last_value).toFixed(4)}</td>
          <td>${a.triggered_at ? "Triggered" : a.active ? "Watching" : "Inactive"}</td>
          <td><button data-formuladel="${a.id}">Delete</button></td></tr>`).join("")
      : "<tr><td colspan='5'>No formula alerts.</td></tr>";
  } catch { /* best-effort */ }
}
document.querySelector("#formulaAlertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = (data.symbol || "").toUpperCase();
  const res = await fetch("/api/formula-alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#formulaAlertMsg").textContent =
    res.ok ? "Formula alert created." : (await res.json()).error;
  if (res.ok) loadFormulaAlerts();
});
document.querySelector("#formulaAlertRows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-formuladel]");
  if (!b) return;
  await fetch(`/api/formula-alerts/${b.dataset.formuladel}`, { method: "DELETE" });
  loadFormulaAlerts();
});

async function loadStratAlerts() {
  try {
    const rows = await (await fetch("/api/strategy-alerts")).json();
    document.querySelector("#stratAlertRows").innerHTML = Array.isArray(rows) && rows.length
      ? rows.map((a) => `<tr><td><a href="/stock/${a.symbol}">${a.symbol}</a></td>
          <td><code>${a.entry_expr}</code>${a.exit_expr ? `<br><code>exit: ${a.exit_expr}</code>` : ""}</td>
          <td>${a.last_signal ?? "—"}${a.last_trade_date ? ` (${a.last_trade_date})` : ""}</td>
          <td>${a.triggered_at ? `Fired ${a.triggered_at}` : a.active ? "Watching" : "Inactive"}</td>
          <td><button data-stratdel="${a.id}">Delete</button></td></tr>`).join("")
      : "<tr><td colspan='5'>No strategy alerts.</td></tr>";
  } catch { /* best-effort */ }
}
document.querySelector("#stratAlertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = (data.symbol || "").toUpperCase();
  const res = await fetch("/api/strategy-alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#stratAlertMsg").textContent =
    res.ok ? "Strategy alert created (seeded with the latest historical trade)." : (await res.json()).error;
  if (res.ok) loadStratAlerts();
});
document.querySelector("#stratAlertRows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-stratdel]");
  if (!b) return;
  await fetch(`/api/strategy-alerts/${b.dataset.stratdel}`, { method: "DELETE" });
  loadStratAlerts();
});

async function loadOIAlerts() {
  try {
    const rows = await (await fetch("/api/oi-alerts")).json();
    document.querySelector("#oiAlertRows").innerHTML = Array.isArray(rows) && rows.length
      ? rows.map((a) => `<tr><td><a href="/stock/${a.symbol}">${a.symbol}</a></td>
          <td>${a.strike ?? "any strike"} · ${a.kind}</td>
          <td>${a.direction} ${a.threshold_pct}%</td>
          <td>${a.triggered_at ? `Fired ${a.triggered_at}` : a.active ? "Watching" : "Inactive"}</td>
          <td><button data-oidel="${a.id}">Delete</button></td></tr>`).join("")
      : "<tr><td colspan='5'>No OI alerts.</td></tr>";
  } catch { /* best-effort */ }
}
document.querySelector("#oiAlertForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  data.symbol = (data.symbol || "").toUpperCase();
  data.threshold_pct = parseFloat(data.threshold_pct);
  if (data.strike === "") data.strike = null;
  else data.strike = parseFloat(data.strike);
  const res = await fetch("/api/oi-alerts", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#oiAlertMsg").textContent =
    res.ok ? "OI alert created." : (await res.json()).error;
  if (res.ok) loadOIAlerts();
});
document.querySelector("#oiAlertRows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-oidel]");
  if (!b) return;
  await fetch(`/api/oi-alerts/${b.dataset.oidel}`, { method: "DELETE" });
  loadOIAlerts();
});

loadSymbols();
loadTemplates();
loadFundAlerts();
loadFormulaAlerts();
loadStratAlerts();
loadOIAlerts();
load();
setInterval(load, 10000);
