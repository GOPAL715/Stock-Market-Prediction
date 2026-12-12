"use strict";
async function load() {
  const s = await (await fetch("/api/account/settings")).json();
  const form = document.querySelector("#settingsForm");
  for (const [k, v] of Object.entries(s)) {
    const el = form.elements[k];
    if (el) el.value = v;
  }
}
document.querySelector("#settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const res = await fetch("/api/account/settings", { method: "PUT",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#msg").textContent = res.ok ? "Saved." : (await res.json()).error;
});
load();
