"use strict";
/* SSE live stream: notification events raise a toast/browser notification;
   tick events dispatch window "stocktick" for pages that listen. */
(function () {
  if (!window.EventSource) return;
  const es = new EventSource("/api/stream");

  function toast(title, body, link) {
    let box = document.querySelector("#toasts");
    if (!box) {
      box = document.createElement("div");
      box.id = "toasts";
      document.body.appendChild(box);
    }
    const el = document.createElement("div");
    el.className = "toast";
    const strong = document.createElement("strong");
    strong.textContent = title;
    const div = document.createElement("div");
    div.textContent = body;
    el.append(strong, div);
    el.addEventListener("click", () => { location.href = link || "/notifications"; });
    box.appendChild(el);
    setTimeout(() => el.remove(), 9000);
  }

  es.addEventListener("notification", (e) => {
    try {
      const d = JSON.parse(e.data);
      if (window.Notification && Notification.permission === "granted") {
        const n = new Notification(d.title, { body: d.body });
        n.onclick = () => { window.focus(); location.href = d.link || "/notifications"; };
      } else {
        toast(d.title, d.body, d.link);
      }
    } catch { /* ignore malformed events */ }
  });
  es.addEventListener("tick", () => {
    window.dispatchEvent(new Event("stocktick"));
  });

  function showFeedStatus(message) {
    let banner = document.querySelector("#feed-status");
    if (!banner) {
      banner = document.createElement("div");
      banner.id = "feed-status";
      banner.className = "banner warn";
      banner.setAttribute("role", "status");
      document.body.prepend(banner);
    }
    if (message) {
      banner.textContent = message;
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }
  }

  es.addEventListener("feed_status", (e) => {
    try {
      const d = JSON.parse(e.data);
      const status = d.data || d;
      const provider = status.provider || "Live feed";
      const message = status.stale
        ? `${provider}: stale or disconnected — reconnecting automatically`
        : status.reconnecting
          ? `${provider}: reconnecting (attempt ${status.attempts || 1})`
          : "";
      showFeedStatus(message);
      window.dispatchEvent(new CustomEvent("stockfeedstatus", { detail: status }));
    } catch { /* ignore malformed events */ }
  });
  es.onerror = () => {
    showFeedStatus("Live stream interrupted — reconnecting automatically");
  };
  es.onopen = () => {
    showFeedStatus("");
  };
})();
