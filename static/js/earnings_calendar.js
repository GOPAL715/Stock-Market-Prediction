"use strict";
async function load() {
  const days = document.querySelector("#daysInput").value || 90;
  const d = await (await fetch(`/api/earnings/upcoming?days=${days}`)).json();
  document.querySelector("#rows").innerHTML = (d.upcoming || []).length
    ? d.upcoming.map((r) => `<tr>
        <td><a href="/stock/${r.symbol}">${r.symbol}</a></td><td>${r.name}</td>
        <td>${r.country === "IN" ? "India" : "US"}</td><td>${r.next_date}</td>
        <td>${r.days_to}d</td><td>${r.eps_estimate ?? "—"}</td>
        <td>${r.eps_surprise_streak > 0 ? `×${r.eps_surprise_streak} beats` : r.eps_surprise_streak < 0 ? `×${-r.eps_surprise_streak} misses` : "—"}</td></tr>`).join("")
    : "<tr><td colspan='7'>No earnings in this window (refresh to fetch).</td></tr>";
}
document.querySelector("#daysInput").addEventListener("change", load);
document.querySelector("#refreshBtn").addEventListener("click", async () => {
  const st = document.querySelector("#status");
  st.textContent = "Refreshing from Yahoo…";
  await fetch("/api/earnings/refresh?market=ALL", { method: "POST" });
  st.textContent = "Refreshed.";
  load();
});
load();
