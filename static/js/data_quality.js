"use strict";
async function load() {
  const d = await (await fetch("/api/data-quality")).json();
  document.querySelector("#generated").textContent =
    `Mode: ${d.mode} · generated ${new Date(d.generated_at).toLocaleString()}`;
  const s = d.summary;
  const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;
  document.querySelector("#summary").innerHTML = [
    card("Symbols", s.symbols),
    card("Real / Simulated", `${s.real} / ${s.simulated}`),
    card("With fundamentals", s.with_fundamentals),
    card("With earnings", s.with_earnings),
    card("With price cache", s.with_price_cache),
    card("Avg history (days)", s.avg_history_days),
    card("Stale prices", s.stale_prices),
    card("Absurd jumps", s.absurd_jumps),
    card("Missing bhavcopy days", s.missing_bhavcopy_days),
  ].join("");
  document.querySelector("#rows").innerHTML = d.rows.map((r) => `<tr class="${r.quality_flags.length ? "quality-warning" : ""}">
    <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
    <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.sector}</td>
    <td>${r.real ? "Yahoo" : "Simulated"}</td><td>${r.history_days}</td>
    <td>${r.last_date ?? "—"}</td>
    <td>${r.price_cached ? `${r.source_age_hours}h old` : "—"}</td>
    <td>${r.quality_flags.length ? r.quality_flags.join(", ") : "—"}</td>
    <td>${r.fundamentals_cached ? "✓" : "—"}</td>
    <td>${r.earnings_cached ? "✓" : "—"}</td></tr>`).join("");
}
load();
