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
async function loadBrokers() {
  try {
    const rows = await (await fetch("/api/broker-credentials")).json();
    document.querySelector("#brokerList").textContent = (rows || [])
      .map((r) => r.configured ? `${r.provider}: ${r.api_key_masked || "configured"}` : null)
      .filter(Boolean).join(" · ") || "No broker connected.";
  } catch { /* best-effort */ }
}
function brokerPayload() {
  const data = Object.fromEntries(new FormData(document.querySelector("#brokerForm")));
  let secIds = null;
  if ((data.security_ids || "").trim()) {
    try { secIds = JSON.parse(data.security_ids); }
    catch { return { error: "Security ids must be valid JSON." }; }
  }
  return { provider: data.provider, api_key: data.api_key, access_token: data.access_token,
           client_id: data.client_id, security_ids: secIds,
           test_symbol: (data.test_symbol || "").toUpperCase() };
}
document.querySelector("#brokerForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = document.querySelector("#brokerMsg");
  const payload = brokerPayload();
  if (payload.error) { msg.textContent = payload.error; return; }
  const res = await fetch("/api/broker-credentials", { method: "PUT",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  msg.textContent = res.ok ? "Broker credentials saved (encrypted)." : (await res.json()).error;
  if (res.ok) {
    e.target.elements.api_key.value = "";
    e.target.elements.access_token.value = "";
    loadBrokers();
    loadUpstox();
  }
});
document.querySelector("#brokerTestBtn").addEventListener("click", async () => {
  const msg = document.querySelector("#brokerMsg");
  const payload = brokerPayload();
  if (payload.error) { msg.textContent = payload.error; return; }
  const res = await fetch("/api/broker-credentials/test", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider: payload.provider, symbol: payload.test_symbol }) });
  const d = await res.json();
  msg.textContent = res.ok ? `Connected — ${d.symbol}: ${d.price} via ${d.provider}` : d.error;
});
async function loadUpstox() {
  const status = document.querySelector("#upstoxStatus");
  try {
    const res = await fetch("/api/brokers/upstox/status", {cache: "no-store"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error);
    document.querySelector("#upstoxConnect").disabled = !data.oauth_available;
    document.querySelector("#upstoxDisconnect").disabled = !data.configured;
    status.textContent = data.expired ? "Token expired — reconnect." :
      data.connected ? "Token saved. Test connection to verify broker access." :
      "Not connected.";
    if (!data.oauth_available) status.textContent += " OAuth not configured; manual token entry above is available.";
    if (data.expires_at) status.textContent += " Expiry: " + data.expires_at;
    const result = new URLSearchParams(location.search).get("upstox");
    if (result) {
      const messages = {connected: "Upstox connected.", cancelled: "Login cancelled.", failed: "Connection failed; try again."};
      status.textContent = (messages[result] || "") + " " + status.textContent;
      history.replaceState(null, "", location.pathname);
    }
  } catch { status.textContent = "Could not check Upstox status."; }
}
document.querySelector("#upstoxConnect").addEventListener("click", async () => {
  const status = document.querySelector("#upstoxStatus");
  try {
    const res = await fetch("/api/brokers/upstox/connect", {cache: "no-store"});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Connection unavailable");
    const url = new URL(data.url);
    if (url.origin !== "https://api.upstox.com") throw new Error("Invalid login URL");
    location.assign(url.href);
  } catch (err) { status.textContent = err.message; }
});
document.querySelector("#upstoxDisconnect").addEventListener("click", async () => {
  try {
    const res = await fetch("/api/brokers/upstox/disconnect", {method: "POST"});
    if (!res.ok) throw new Error("Disconnect failed");
    loadBrokers();
    loadUpstox();
  } catch (err) { document.querySelector("#upstoxStatus").textContent = err.message; }
});
loadBrokers();
loadUpstox();
load();
