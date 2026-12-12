"use strict";
async function load() {
  const keys = await (await fetch("/api/account/api-keys")).json();
  const rows = document.querySelector("#rows");
  rows.innerHTML = keys.length ? "" : "<tr><td colspan='5'>No API keys yet.</td></tr>";
  for (const k of keys) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${k.name}</td><td>${k.prefix}…</td>
      <td>${new Date(k.created_at).toLocaleString()}</td>
      <td>${k.last_used_at ? new Date(k.last_used_at).toLocaleString() : "never"}</td>
      <td><button data-del="${k.id}">Revoke</button></td>`;
    rows.appendChild(tr);
  }
}
document.querySelector("#keyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = new FormData(e.target).get("name");
  const res = await fetch("/api/account/api-keys", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }) });
  const key = await res.json();
  document.querySelector("#newKey").textContent = res.ok
    ? `New key (copy it now, shown once): ${key.key}` : key.error;
  load();
});
document.querySelector("#rows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-del]");
  if (!b) return;
  await fetch(`/api/account/api-keys/${b.dataset.del}`, { method: "DELETE" });
  load();
});
async function loadAudit() {
  try {
    const rows = await (await fetch("/api/account/audit-log?limit=50")).json();
    document.querySelector("#auditRows").innerHTML = Array.isArray(rows) && rows.length
      ? rows.map((r) => `<tr><td>${r.action}</td><td>${r.detail || ""}</td>
          <td>${new Date(r.created_at).toLocaleString()}</td></tr>`).join("")
      : "<tr><td colspan='3'>No audit events yet.</td></tr>";
  } catch { /* best-effort */ }
}
document.querySelector("#passwordForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const res = await fetch("/api/account/password", { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#secMsg").textContent =
    res.ok ? "Password changed; other sessions revoked." : (await res.json()).error;
  if (res.ok) loadAudit();
});
document.querySelector("#revokeBtn").addEventListener("click", async () => {
  const res = await fetch("/api/account/revoke-sessions", { method: "POST" });
  document.querySelector("#secMsg").textContent =
    res.ok ? "All other sessions revoked." : "Could not revoke sessions.";
  if (res.ok) loadAudit();
});
document.querySelector("#deleteForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!confirm("Delete your account and ALL its data? This cannot be undone.")) return;
  const data = Object.fromEntries(new FormData(e.target));
  const res = await fetch("/api/account", { method: "DELETE",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  if (res.ok) location.href = "/login";
  else document.querySelector("#secMsg").textContent = (await res.json()).error;
});
load();
loadAudit();
