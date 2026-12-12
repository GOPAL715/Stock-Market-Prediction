"use strict";
async function load() {
  const days = document.querySelector("#daysInput").value || 90;
  const d = await (await fetch(`/api/dividends/upcoming?days=${days}`)).json();
  document.querySelector("#rows").innerHTML = (d.upcoming || []).length
    ? d.upcoming.map((r) => `<tr>
        <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
        <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.ex_date}</td>
        <td>${r.payment_date ?? "—"}</td><td>${r.dividend_rate ?? "—"}</td>
        <td>${r.days_to_ex}d</td></tr>`).join("")
    : "<tr><td colspan='7'>No upcoming ex-dates in this window (refresh to fetch).</td></tr>";
}
document.querySelector("#daysInput").addEventListener("change", load);
document.querySelector("#refreshBtn").addEventListener("click", async () => {
  const st = document.querySelector("#status");
  st.textContent = "Refreshing from Yahoo (may take ~20s)…";
  const r = await (await fetch("/api/dividends/refresh", { method: "POST" })).json();
  st.textContent = r.error || `Updated ${r.updated} symbols.`;
  load();
});
load();
