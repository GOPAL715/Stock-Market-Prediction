"use strict";
const fmtN = (n) => n == null ? "—" : Number(n).toLocaleString("en", { maximumFractionDigits: 2 });

function renderChain(d) {
  const chain = d.chain || {};
  const expirySel = document.querySelector("#idxExpiry");
  const expiries = chain.expiries || (chain.expiry ? [chain.expiry] : []);
  const cur = expirySel.value;
  expirySel.innerHTML = expiries.map((e) =>
    `<option value="${e}" ${e === (cur || chain.expiry) ? "selected" : ""}>${e}</option>`).join("");
  document.querySelector("#idxSummary").textContent =
    `${d.name || d.symbol} · spot ${fmtN(chain.current_price)} · expiry ${chain.expiry || "—"}`
    + (chain.max_pain_strike != null ? ` · max pain ${fmtN(chain.max_pain_strike)}` : "");
  const calls = chain.calls || [], puts = chain.puts || [];
  if (!calls.length && !puts.length) {
    document.querySelector("#idxChain").innerHTML =
      "<p class='muted'>No chain rows returned by the provider for this expiry.</p>";
    return;
  }
  const byStrike = new Map();
  for (const c of calls) byStrike.set(c.strike, { call: c });
  for (const p of puts) {
    const e = byStrike.get(p.strike) || {};
    e.put = p; byStrike.set(p.strike, e);
  }
  const rows = [...byStrike.entries()].sort((a, b) => a[0] - b[0]).map(([strike, e]) => {
    const c = e.call || {}, p = e.put || {};
    return `<tr><td>${fmtN(c.last_price ?? p.last_price)}</td><td>${c.open_interest ?? "—"}</td>
      <td>${c.implied_volatility_pct ?? "—"}</td><td><b>${fmtN(strike)}</b></td>
      <td>${p.implied_volatility_pct ?? "—"}</td><td>${p.open_interest ?? "—"}</td>
      <td>${fmtN(p.last_price ?? c.last_price)}</td></tr>`;
  }).join("");
  document.querySelector("#idxChain").innerHTML =
    `<table class="stocks"><thead><tr><th>Call last</th><th>Call OI</th><th>Call IV%</th>
     <th>Strike</th><th>Put IV%</th><th>Put OI</th><th>Put last</th></tr></thead>
     <tbody>${rows}</tbody></table>`;
}

async function loadIndexOptions(refresh) {
  const name = document.querySelector("#idxSelect").value;
  const expiry = document.querySelector("#idxExpiry").value;
  const msg = document.querySelector("#idxMsg");
  msg.textContent = "Loading…";
  try {
    const url = `/api/indices/${name}/options/chain` + (expiry ? `?expiry=${expiry}` : "");
    const res = await fetch(refresh ? url.replace("/chain", "/chain/refresh") : url,
      { method: refresh ? "POST" : "GET" });
    const d = await res.json();
    if (d.error) { msg.textContent = d.error; return; }
    msg.textContent = "";
    renderChain(d);
  } catch { msg.textContent = "Failed to load chain."; }
}

document.querySelector("#idxSelect").addEventListener("change", () => loadIndexOptions(false));
document.querySelector("#idxExpiry").addEventListener("change", () => loadIndexOptions(false));
document.querySelector("#idxRefresh").addEventListener("click", () => loadIndexOptions(true));
loadIndexOptions(false);
