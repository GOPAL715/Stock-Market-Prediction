"use strict";
async function load() {
  const s = await (await fetch("/api/account/settings")).json();
  const form = document.querySelector("#settingsForm");
  for (const [k, v] of Object.entries(s)) {
    const el = form.elements[k];
    if (el) el.value = v;
  }
}
function urlB64ToUint8Array(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}
document.querySelector("#pushEnableBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#pushMsg");
  try {
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      msg.textContent = "Web push is not supported in this browser.";
      return;
    }
    const perm = await Notification.requestPermission();
    if (perm !== "granted") { msg.textContent = "Notification permission denied."; return; }
    const { public_key, configured } =
      await (await fetch("/api/push/vapid-public-key")).json();
    await navigator.serviceWorker.ready;
    const sub = await navigator.serviceWorker.ready.then((reg) =>
      reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlB64ToUint8Array(public_key),
      }));
    const res = await fetch("/api/push/subscribe", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subscription: sub.toJSON() }) });
    msg.textContent = res.ok
      ? `Push enabled${configured ? "" : " (dev key — set WEBPUSH_PRIVATE_KEY/WEBPUSH_PUBLIC_KEY in production)"}.`
      : "Subscription could not be saved.";
  } catch (err) {
    msg.textContent = `Push failed: ${err.message}`;
  }
});
document.querySelector("#settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  const res = await fetch("/api/account/settings", { method: "PUT",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  document.querySelector("#msg").textContent = res.ok ? "Saved." : (await res.json()).error;
});
load();
