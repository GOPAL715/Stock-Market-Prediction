"use strict";
async function load() {
  const unread = document.querySelector("#unreadOnly").checked ? "&unread=1" : "";
  const d = await (await fetch(`/api/notifications?limit=100${unread}`)).json();
  document.querySelector("#count").textContent =
    `${d.unread_count} unread · showing ${d.notifications.length} of ${d.total}`;
  const rows = document.querySelector("#rows");
  rows.innerHTML = d.notifications.length ? "" : "<tr><td colspan='5'>No notifications.</td></tr>";
  for (const n of d.notifications) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${new Date(n.created_at).toLocaleString()}</td><td>${n.kind}</td>
      <td>${n.link ? `<a href="${n.link}" data-open="${n.id}">${n.title}</a>` : n.title}
          <div class="muted">${n.body}</div></td>
      <td>${n.read_at ? "Read" : "<strong>Unread</strong>"}</td>
      <td>${n.read_at ? "" : `<button data-read="${n.id}">Mark read</button>`}</td>`;
    rows.appendChild(tr);
  }
}
document.querySelector("#rows").addEventListener("click", async (e) => {
  const open = e.target.closest("[data-open]");
  const btn = e.target.closest("[data-read]");
  const id = (open && open.dataset.open) || (btn && btn.dataset.read);
  if (!id) return;
  await fetch(`/api/notifications/${id}/read`, { method: "POST" });
  if (!open) load();
});
document.querySelector("#markAllBtn").addEventListener("click", async () => {
  await fetch("/api/notifications/read-all", { method: "POST" });
  load();
});
document.querySelector("#unreadOnly").addEventListener("change", load);
load();
setInterval(load, 15000);
