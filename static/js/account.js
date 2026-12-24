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
document.querySelector("#backupRows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-restore]");
  if (!b) return;
  if (!confirm(`Restore ${b.dataset.restore}? A safety backup of the current DB is taken first. You will need to log in again.`)) return;
  const res = await fetch("/api/backups/restore", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: b.dataset.restore }) });
  if (res.ok) location.href = "/login";
  else document.querySelector("#backupMsg").textContent = (await res.json()).error;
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
async function loadMfa() {
  const status = document.querySelector("#mfaStatus");
  if (!status) return;
  try {
    const d = await (await fetch("/api/account/mfa")).json();
    status.textContent = d.enabled
      ? "MFA is enabled for this account."
      : (d.pending ? "MFA setup started — enter a code to finish enabling."
                   : "MFA is not enabled.");
    document.querySelector("#mfaSetupBtn").hidden = !!d.enabled;
    document.querySelector("#mfaDisable").hidden = !d.enabled;
    if (d.enabled) document.querySelector("#mfaSetup").hidden = true;
  } catch { status.textContent = "MFA status unavailable."; }
}
document.querySelector("#mfaSetupBtn")?.addEventListener("click", async () => {
  const res = await fetch("/api/account/mfa/setup", { method: "POST" });
  const d = await res.json();
  if (!res.ok) {
    document.querySelector("#mfaMsg").textContent = d.error || "MFA setup failed";
    return;
  }
  document.querySelector("#mfaSecret").textContent = d.secret;
  document.querySelector("#mfaUri").textContent = d.otpauth_uri;
  document.querySelector("#mfaSetup").hidden = false;
  document.querySelector("#mfaMsg").textContent = "Setup started.";
});
document.querySelector("#mfaEnableForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const code = new FormData(e.target).get("code");
  const res = await fetch("/api/account/mfa/enable", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  const d = await res.json();
  document.querySelector("#mfaMsg").textContent =
    res.ok ? "MFA enabled." : (d.error || "Could not enable MFA");
  if (res.ok) loadMfa();
});
document.querySelector("#mfaDisableForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const res = await fetch("/api/account/mfa/disable", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const d = await res.json();
  document.querySelector("#mfaMsg").textContent =
    res.ok ? "MFA disabled." : (d.error || "Could not disable MFA");
  if (res.ok) loadMfa();
});
async function loadBackups() {
  try {
    const rows = await (await fetch("/api/backups")).json();
    document.querySelector("#backupRows").innerHTML = Array.isArray(rows) && rows.length
      ? rows.map((b) => `<tr><td>${b.name}</td><td>${(b.size_bytes / 1024).toFixed(0)} KB</td>
          <td>${new Date(b.created_at).toLocaleString()}</td>
          <td><a href="/api/backups/${b.name}">Download</a>
          <button data-restore="${b.name}">Restore</button></td></tr>`).join("")
      : "<tr><td colspan='4'>No backups yet.</td></tr>";
  } catch { document.querySelector("#backupRows").innerHTML =
    "<tr><td colspan='4'>Backup list unavailable.</td></tr>"; }
}
document.querySelector("#backupNowBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#backupMsg");
  msg.textContent = "Backing up…";
  const res = await fetch("/api/backups", { method: "POST" });
  const out = await res.json();
  msg.textContent = res.ok ? `Saved ${out.name}` : (out.error || "Backup failed");
  loadBackups();
});
document.querySelector("#restoreUploadForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!confirm("Restore from this file? A safety backup of the current DB is taken first.")) return;
  const res = await fetch("/api/backups/restore/upload", {
    method: "POST", body: new FormData(e.target) });
  if (res.ok) location.href = "/login";
  else document.querySelector("#backupMsg").textContent = (await res.json()).error;
});
const wsEsc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function loadWorkspaces() {
  const rows = document.querySelector("#wsRows");
  if (!rows) return;
  try {
    const d = await (await fetch("/api/workspaces")).json();
    const out = [];
    for (const w of d.workspaces || []) {
      let members = [];
      try {
        members = (await (await fetch(`/api/workspaces/${w.id}`)).json()).members || [];
      } catch { /* detail stays optional */ }
      out.push(`<tr><td>${wsEsc(w.name)}</td><td>${wsEsc(w.role)}</td>
        <td>${members.map((m) => `${wsEsc(m.username || m.user_id)}:${wsEsc(m.role)}`).join(", ")}</td>
        <td><button type="button" data-invite="${w.id}">Invite</button></td></tr>`);
    }
    rows.innerHTML = out.join("") ||
      `<tr><td colspan="4" class="muted">No workspaces.</td></tr>`;
  } catch { rows.innerHTML = `<tr><td colspan="4" class="muted">Workspaces unavailable.</td></tr>`; }
}

document.querySelector("#wsCreate")?.addEventListener("click", async () => {
  const name = document.querySelector("#wsName").value.trim();
  if (!name) return;
  const res = await fetch("/api/workspaces", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  document.querySelector("#wsMsg").textContent =
    res.ok ? `Created ${name}` : (await res.json()).error;
  loadWorkspaces();
});

document.querySelector("#wsRefresh")?.addEventListener("click", loadWorkspaces);

document.querySelector("#wsRows")?.addEventListener("click", async (e) => {
  const wsId = e.target?.dataset?.invite;
  if (!wsId) return;
  const role = prompt("Role for the invite (viewer/editor/admin)", "viewer");
  if (!role) return;
  const res = await fetch(`/api/workspaces/${wsId}/invites`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role }),
  });
  const d = await res.json();
  document.querySelector("#wsMsg").textContent = res.ok
    ? `Invite token: ${d.invite.token}` : (d.error || "Invite failed");
});

document.querySelector("#wsAccept")?.addEventListener("click", async () => {
  const token = document.querySelector("#wsInviteToken").value.trim();
  if (!token) return;
  const res = await fetch("/api/workspaces/accept", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token }),
  });
  document.querySelector("#wsMsg").textContent =
    res.ok ? "Joined workspace." : (await res.json()).error;
  loadWorkspaces();
});

load();
loadAudit();
loadMfa();
loadBackups();
loadWorkspaces();
