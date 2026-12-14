"use strict";
const fmt = (n, cur) =>
  new Intl.NumberFormat("en", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(n);
const sign = (n) => (n >= 0 ? "+" : "") + Number(n).toFixed(2);
const card = (k, v) => `<div class="card"><h3>${k}</h3><div class="value">${v}</div></div>`;

async function load() {
  const horizon = document.querySelector("#horizonSelect").value;
  const d = await (await fetch(`/api/digest?horizon=${horizon}`)).json();
  if (d.error) { document.querySelector("#generated").textContent = d.error; return; }
  document.querySelector("#generated").textContent =
    `Generated ${new Date(d.generated_at).toLocaleString()} · horizon ${d.horizon_days}d`;

  document.querySelector("#watchlist").innerHTML = d.watchlist.length
    ? d.watchlist.map((r) => `<div class="card">
        <h3>${r.symbol} · ${r.country === "IN" ? "India" : "US"}</h3>
        <div class="value">${fmt(r.price, r.currency)}</div>
        <div class="${r.day_change_pct >= 0 ? "up" : "down"}">${sign(r.day_change_pct)}% today</div>
        <div class="${r.change_pct_30d >= 0 ? "up" : "down"}">30d ${r.change_pct_30d == null ? "—" : sign(r.change_pct_30d) + "%"} (${r.signal ?? "—"})</div>
        ${r.mtf_alignment ? `<div class="muted">MTF ${r.mtf_alignment} (${r.mtf_score})</div>` : ""}
        ${r.news_sentiment != null ? `<div class="${r.news_sentiment > 0.2 ? "up" : r.news_sentiment < -0.2 ? "down" : "muted"}">News sentiment ${r.news_sentiment} (${r.news_headlines} headline${r.news_headlines === 1 ? "" : "s"})</div>` : ""}
        ${r.atm_iv_pct != null ? `<div class="muted">ATM IV ${r.atm_iv_pct}%${r.iv_percentile_pct != null ? ` (${r.iv_percentile_pct}th percentile)` : ""}</div>` : ""}
        ${r.earnings_avg_abs_reaction_pct != null ? `<div class="muted">Earnings |move| avg ${r.earnings_avg_abs_reaction_pct}%${r.earnings_avg_drift5_pct != null ? ` · 5d drift ${sign(r.earnings_avg_drift5_pct)}%` : ""}</div>` : ""}
        ${r.last_eps_surprise_pct != null ? `<div class="${r.last_eps_surprise_pct >= 0 ? "up" : "down"}">Last EPS surprise ${sign(r.last_eps_surprise_pct)}%${r.eps_surprise_streak >= 2 ? ` · beat streak ×${r.eps_surprise_streak}` : r.eps_surprise_streak <= -2 ? ` · miss streak ×${-r.eps_surprise_streak}` : ""}</div>` : ""}
        ${r.analyst_recommendation != null ? `<div class="muted">Analyst rec ${r.analyst_recommendation}${r.analyst_count != null ? ` (${r.analyst_count} analysts)` : ""}${r.target_upside_pct != null ? ` · upside ${sign(r.target_upside_pct)}%` : ""}</div>` : ""}
        ${r.dividend_yield != null ? `<div class="muted">Dividend yield ${r.dividend_yield}%${r.pe_ratio != null ? ` · P/E ${r.pe_ratio}` : ""}</div>` : r.pe_ratio != null ? `<div class="muted">P/E ${r.pe_ratio}</div>` : ""}
        ${r.nearest_alert ? `<div class="muted">Alert ${r.nearest_alert.condition} ${fmt(r.nearest_alert.target_price, r.currency)} (${sign(r.nearest_alert.distance_pct)}%)</div>` : ""}
      </div>`).join("")
    : `<p class="muted">No watchlist stocks yet.</p>`;

  const fc = d.portfolio_forecast;
  document.querySelector("#forecastSummary").innerHTML = Object.values(fc.by_currency || {})
    .map((b) => card(`${b.currency} forecast`,
      `${fmt(b.predicted_value, b.currency)} <small class="${b.change_pct >= 0 ? "up" : "down"}">${sign(b.change_pct)}%</small>`))
    .join("");
  document.querySelector("#forecastRows").innerHTML = fc.holdings?.length
    ? fc.holdings.map((h) => `<tr><td>${h.symbol}</td><td>${h.qty}</td>
        <td>${fmt(h.price, h.currency)}</td><td>${fmt(h.predicted_price, h.currency)}</td>
        <td class="${h.change_pct >= 0 ? "up" : "down"}">${sign(h.change_pct)}%</td>
        <td>${fmt(h.predicted_value, h.currency)}</td><td>${h.signal}</td></tr>`).join("")
    : "<tr><td colspan='7'>No holdings.</td></tr>";

  document.querySelector("#leaderRows").innerHTML = (d.sector_leaders || []).length
    ? d.sector_leaders.map((r) => `<tr><td>${r.sector}</td>
        <td>${r.country === "IN" ? "India" : "US"}</td>
        <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
        <td class="${r.relative_change_pct >= 0 ? "up" : "down"}">${sign(r.relative_change_pct)}%</td>
        <td class="${r.change_pct >= 0 ? "up" : "down"}">${sign(r.change_pct)}%</td>
        <td>${r.signal}</td></tr>`).join("")
    : "<tr><td colspan='7'>No sector groups with enough peers.</td></tr>";

  const a = d.accuracy;
  document.querySelector("#accuracySummary").innerHTML = [
    card("Predictions logged", a.total),
    card("Matured (scored)", a.matured),
    card("Directional accuracy", a.directional_accuracy_pct == null ? "—" : a.directional_accuracy_pct + "%"),
    card("MAPE", a.mape_pct == null ? "—" : a.mape_pct + "%"),
  ].join("");
}
async function loadCompare() {
  try {
    const d = await (await fetch("/api/digests/compare")).json();
    const rows = document.querySelector("#compareRows");
    const summary = document.querySelector("#compareSummary");
    if (!d.current) {
      summary.innerHTML = "<p class='muted'>No snapshots yet — take one above; the next snapshot will enable week-over-week comparison.</p>";
      rows.innerHTML = "<tr><td colspan='7'>No snapshots yet.</td></tr>";
      return;
    }
    if (!d.previous) {
      summary.innerHTML = card("Snapshots", "1 — take another next week to compare");
      rows.innerHTML = "<tr><td colspan='7'>Only one snapshot so far.</td></tr>";
      return;
    }
    const c = d.comparison, a = c.accuracy;
    summary.innerHTML = [
      card("Accuracy now", a.curr_directional_accuracy_pct == null ? "—" : a.curr_directional_accuracy_pct + "%"),
      card("Accuracy change", a.delta_pct_points == null ? "—" : sign(a.delta_pct_points) + " pts"),
      card("Added to watchlist", c.added.join(", ") || "—"),
      card("Removed", c.removed.join(", ") || "—"),
      card("Sector leader changes",
        (c.sector_leaders || []).filter((l) => l.prev_symbol !== l.curr_symbol).length),
      card("MTF alignment changes",
        (c.mtf_changes || []).map((m) => `${m.symbol}: ${m.prev_alignment} → ${m.curr_alignment}`).join("; ") || "—"),
      card("News sentiment swings (≥0.3)",
        (c.sentiment_changes || []).map((s) => `${s.symbol}: ${s.prev_sentiment} → ${s.curr_sentiment}`).join("; ") || "—"),
      card("IV percentile jumps (≥30pts)",
        (c.iv_changes || []).map((s) => `${s.symbol}: ${s.prev_percentile} → ${s.curr_percentile}`).join("; ") || "—"),
      card("Analyst recommendation swings (≥0.5)",
        (c.rec_changes || []).map((s) => `${s.symbol}: ${s.prev_recommendation} → ${s.curr_recommendation}`).join("; ") || "—"),
      card("Analyst upside swings (≥10pts)",
        (c.upside_changes || []).map((s) => `${s.symbol}: ${sign(s.prev_upside_pct)}% → ${sign(s.curr_upside_pct)}%`).join("; ") || "—"),
    ].join("");
    rows.innerHTML = c.watchlist.length
      ? c.watchlist.map((r) => `<tr><td>${r.symbol}</td>
          <td>${r.prev_change_pct_30d == null ? "—" : sign(r.prev_change_pct_30d) + "%"}</td>
          <td>${r.curr_change_pct_30d == null ? "—" : sign(r.curr_change_pct_30d) + "%"}</td>
          <td class="${r.delta_pct_points >= 0 ? "up" : "down"}">${r.delta_pct_points == null ? "—" : sign(r.delta_pct_points)}</td>
          <td>${r.prev_signal ?? "—"} → ${r.curr_signal ?? "—"}</td><td>${r.prev_iv_percentile_pct == null && r.curr_iv_percentile_pct == null ? "—" : `${r.prev_iv_percentile_pct ?? "—"} → ${r.curr_iv_percentile_pct ?? "—"}`}</td><td>${r.prev_news_sentiment == null && r.curr_news_sentiment == null ? "—" : `${r.prev_news_sentiment ?? "—"} → ${r.curr_news_sentiment ?? "—"}`}</td></tr>`).join("")
      : "<tr><td colspan='7'>No common watchlist symbols between snapshots.</td></tr>";
  } catch { /* comparison is best-effort on the digest page */ }
}
document.querySelector("#snapshotBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#snapshotMsg");
  msg.textContent = "Saving snapshot…";
  const res = await fetch("/api/digests/snapshot", { method: "POST" });
  msg.textContent = res.ok ? "Snapshot saved." : "Could not save snapshot.";
  loadCompare();
});
async function loadEarningsUpcoming() {
  try {
    const d = await (await fetch("/api/earnings/upcoming?days=30")).json();
    document.querySelector("#earnUpcomingRows").innerHTML = (d.upcoming || []).length
      ? d.upcoming.map((r) => `<tr>
          <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
          <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.next_date}</td>
          <td>${r.days_to}d</td><td>${r.eps_estimate ?? "—"}</td>
          <td>${r.eps_surprise_streak > 0 ? `×${r.eps_surprise_streak}` : r.eps_surprise_streak < 0 ? `×${-r.eps_surprise_streak}` : "—"}</td></tr>`).join("")
      : "<tr><td colspan='7'>No earnings in the next 30 days (from cache).</td></tr>";
  } catch { /* section is best-effort */ }
}
async function loadDivUpcoming() {
  try {
    const d = await (await fetch("/api/dividends/upcoming?days=30")).json();
    document.querySelector("#divUpcomingRows").innerHTML = (d.upcoming || []).length
      ? d.upcoming.map((r) => `<tr>
          <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
          <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.ex_date}</td>
          <td>${r.days_to_ex}d</td><td>${r.dividend_rate ?? "—"}</td></tr>`).join("")
      : "<tr><td colspan='6'>No ex-dates in the next 30 days (from cache).</td></tr>";
  } catch { /* section is best-effort */ }
}
document.querySelector("#horizonSelect").addEventListener("change", load);
document.querySelector("#printBtn").addEventListener("click", () => window.print());
load();
loadCompare();
loadEarningsUpcoming();
loadDivUpcoming();
