"use strict";
/* Global alert notifications: polls /api/alerts, updates the nav badge,
   and fires a browser Notification (or an on-page toast fallback) the
   first time each triggered alert is seen on this device. */
(function () {
  const KEY = "triggeredAlertsSeen";
  const firstRun = !localStorage.getItem(KEY);
  const seen = new Set(JSON.parse(localStorage.getItem(KEY) || "[]"));

  function saveSeen() { localStorage.setItem(KEY, JSON.stringify([...seen])); }

  function toast(title, body) {
    let box = document.querySelector("#toasts");
    if (!box) {
      box = document.createElement("div");
      box.id = "toasts";
      document.body.appendChild(box);
    }
    const el = document.createElement("div");
    el.className = "toast";
    el.innerHTML = `<strong></strong><div></div>`;
    el.querySelector("strong").textContent = title;
    el.querySelector("div").textContent = body;
    el.title = "Open alerts";
    el.addEventListener("click", () => { location.href = "/alerts"; });
    box.appendChild(el);
    setTimeout(() => el.remove(), 9000);
  }

  function notify(alert) {
    const title = `Price alert: ${alert.symbol}`;
    const body = `${alert.condition === "above" ? "Above" : "Below"} ${alert.target_price} ` +
      `— now ${alert.current_price} (${alert.status})`;
    if (window.Notification && Notification.permission === "granted") {
      const n = new Notification(title, { body });
      n.onclick = () => { window.focus(); location.href = "/alerts"; };
    } else {
      toast(title, body);
    }
  }

  async function poll() {
    let alerts;
    try {
      const res = await fetch("/api/alerts");
      if (!res.ok) return; // e.g. logged out — badge clears via reload anyway
      alerts = await res.json();
    } catch { return; }
    if (!Array.isArray(alerts)) return;

    const watching = alerts.filter((a) => a.status === "watching").length;
    const badge = document.querySelector("#alertBadge");
    if (badge) { badge.hidden = !watching; badge.textContent = watching || ""; }

    const nbadge = document.querySelector("#notifBadge");
    if (nbadge) {
      try {
        const nd = await (await fetch("/api/notifications?unread=1&limit=1")).json();
        const unread = nd.unread_count || 0;
        nbadge.hidden = !unread;
        nbadge.textContent = unread || "";
      } catch { /* badge is best-effort */ }
    }

    let changed = false;
    for (const a of alerts) {
      if (a.status !== "triggered" || seen.has(a.id)) continue;
      seen.add(a.id); changed = true;
      if (!firstRun) notify(a); // don't toast the whole backlog on first visit
    }
    if (changed || firstRun) saveSeen();
  }

  function wireEnableButton() {
    const btn = document.querySelector("#enableNotifications");
    if (!btn) return;
    if (!window.Notification) { btn.textContent = "Notifications not supported here"; btn.disabled = true; return; }
    if (Notification.permission === "granted") { btn.hidden = true; return; }
    btn.addEventListener("click", async () => {
      const perm = await Notification.requestPermission();
      btn.textContent = perm === "granted" ? "Notifications enabled" : "Notifications blocked by browser";
      if (perm === "granted") {
        new Notification("Stock Tracker", { body: "You'll be notified when a price alert fires." });
        setTimeout(() => { btn.hidden = true; }, 1500);
      }
    });
  }

  wireEnableButton();
  poll();
  setInterval(poll, 10000);
})();
