"use strict";
const fmtN = (n) => n == null ? "—" : Number(n).toLocaleString("en", { maximumFractionDigits: 2 });

function renderChain(d) {
  const chain = d.chain || {};
  const expirySel = document.querySelector("#idxExpiry");
  const expiries = chain.expiries || (chain.expiry ? [chain.expiry] : []);
  expirySel.replaceChildren(...expiries.map((e) => new Option(e, e, false, e === chain.expiry)));
  document.querySelector("#idxSummary").textContent =
    `${d.name || d.symbol} · spot ${fmtN(chain.current_price)} · expiry ${chain.expiry || "—"}`
    + (chain.max_pain_strike != null ? ` · max pain ${fmtN(chain.max_pain_strike)}` : "")
    + (chain.pcr != null ? ` · PCR ${fmtN(chain.pcr)}` : "")
    + ` · ${d.provider === "upstox" ? "Upstox" : "Yahoo Finance"}`
    + (chain.fetched_at ? ` · fetched ${chain.fetched_at}` : "");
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
    return `<tr><td>${fmtN(c.last_price)}</td><td>${fmtN(c.open_interest)}</td>
      <td>${fmtN(c.oi_change)}</td><td>${fmtN(c.implied_volatility_pct)}</td><td><b>${fmtN(strike)}</b></td>
      <td>${fmtN(p.implied_volatility_pct)}</td><td>${fmtN(p.oi_change)}</td><td>${fmtN(p.open_interest)}</td>
      <td>${fmtN(p.last_price)}</td></tr>`;
  }).join("");
  document.querySelector("#idxChain").innerHTML =
    `<table class="stocks"><thead><tr><th>Call last</th><th>Call OI</th><th>Call ΔOI</th><th>Call IV%</th>
     <th>Strike</th><th>Put IV%</th><th>Put ΔOI</th><th>Put OI</th><th>Put last</th></tr></thead>
     <tbody>${rows}</tbody></table>`;
}

let latestRequest = 0;
async function loadIndexOptions(refresh) {
  const requestId = ++latestRequest;
  const name = document.querySelector("#idxSelect").value;
  const expiry = document.querySelector("#idxExpiry").value;
  const provider = document.querySelector("#idxProvider").value;
  const msg = document.querySelector("#idxMsg");
  msg.textContent = "Loading…";
  document.querySelector("#idxSummary").textContent = "";
  document.querySelector("#idxChain").textContent = "";
  try {
    const params = new URLSearchParams({provider});
    if (expiry) params.set("expiry", expiry);
    const url = `/api/indices/${name}/options/chain?${params}`;
    const res = await fetch(refresh ? url.replace("/chain", "/chain/refresh") : url,
      { method: refresh ? "POST" : "GET" });
    const d = await res.json();
    if (requestId !== latestRequest) return;
    if (d.error) { msg.textContent = d.error; return; }
    msg.textContent = "";
    renderChain(d);
  } catch { if (requestId === latestRequest) msg.textContent = "Failed to load chain."; }
}

function changeSource() {
  document.querySelector("#idxExpiry").replaceChildren();
  loadIndexOptions(false);
}
document.querySelector("#idxSelect").addEventListener("change", changeSource);
document.querySelector("#idxProvider").addEventListener("change", changeSource);
document.querySelector("#idxExpiry").addEventListener("change", () => loadIndexOptions(false));
document.querySelector("#idxRefresh").addEventListener("click", () => loadIndexOptions(true));
loadIndexOptions(false);
