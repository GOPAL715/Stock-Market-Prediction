"use strict";
/* Offline-first service worker (issue #32).
   Versioned caches are split by route type so shell updates can be rolled
   independently and old versions are cleaned up on activate. */
const VERSION = "v3";
const CACHE_PREFIX = "stock-tracker-";
const SHELL_CACHE = `${CACHE_PREFIX}${VERSION}-shell`;
const DATA_CACHE = `${CACHE_PREFIX}${VERSION}-data`;
const IMAGE_CACHE = `${CACHE_PREFIX}${VERSION}-images`;
const CURRENT_CACHES = [SHELL_CACHE, DATA_CACHE, IMAGE_CACHE];

const SHELL_ASSETS = [
  "/offline",
  "/static/css/style.css",
  "/static/manifest.webmanifest",
  "/static/icons/icon.svg",
  "/static/js/theme.js",
  "/static/js/app.js",
  "/static/js/notifications.js",
  "/static/js/search.js",
  "/static/js/stream.js",
];

const DATA_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const DATA_MAX_ENTRIES = 200;
const IMAGE_MAX_ENTRIES = 80;
const SENSITIVE_API = /^\/api\/(?:v1\/)?(account|backups|broker-credentials|broker-quote|brokers|stream|push|login|logout|register|export)(\/|$)/i;
const IMAGE_RE = /\.(png|jpe?g|gif|svg|ico|webp|avif)$/i;

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches.open(SHELL_CACHE)
      .then((c) => Promise.all(SHELL_ASSETS.map((u) => c.add(u).catch(() => {}))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((k) => k.startsWith(CACHE_PREFIX) && !CURRENT_CACHES.includes(k))
          .map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("message", (e) => {
  const data = e.data || {};
  if (data.type === "SKIP_WAITING") {
    self.skipWaiting();
    return;
  }
  if (data.type === "FLUSH_OUTBOX") {
    e.waitUntil(
      self.clients.matchAll({ type: "window" }).then((wins) =>
        wins.forEach((c) => c.postMessage({ type: "outbox-flush" }))
      )
    );
  }
});

self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data ? e.data.json() : {}; } catch { data = {}; }
  const title = data.title || "Stock Tracker";
  e.waitUntil(self.registration.showNotification(title, {
    body: data.body || "",
    icon: "/static/icons/icon.svg",
    data: { url: data.link || "/notifications" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || "/";
  e.waitUntil(clients.matchAll({ type: "window" }).then((wins) => {
    for (const w of wins) {
      if ("focus" in w) { w.navigate(url); return w.focus(); }
    }
    return clients.openWindow(url);
  }));
});

async function trimCache(cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length <= maxEntries) return;
  await Promise.all(keys.slice(0, keys.length - maxEntries).map((k) => cache.delete(k)));
}

async function putInCache(cacheName, request, response, maxEntries) {
  if (!response || !response.ok) return;
  const cache = await caches.open(cacheName);
  await cache.put(request, response);
  if (maxEntries) await trimCache(cacheName, maxEntries);
}

async function cacheFirst(request, cacheName, maxEntries) {
  const cached = await caches.match(request, { cacheName });
  if (cached) return cached;
  const res = await fetch(request);
  if (res && res.ok) await putInCache(cacheName, request, res.clone(), maxEntries);
  return res;
}

async function staleWhileRevalidate(request, cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  const network = fetch(request).then(async (res) => {
    if (res && res.ok) await putInCache(cacheName, request, res.clone(), maxEntries);
    return res;
  }).catch(() => null);
  if (cached) {
    // Refresh in the background; return the cached copy immediately.
    return cached;
  }
  const res = await network;
  if (res) return res;
  throw new TypeError("offline and not cached");
}

async function networkFirstData(request) {
  try {
    const res = await fetch(request);
    if (res && res.ok && !/no-store/i.test(res.headers.get("Cache-Control") || "")) {
      const headers = new Headers(res.headers);
      headers.set("X-SW-Cached-At", String(Date.now()));
      const copy = new Response(await res.clone().blob(), {
        status: res.status,
        statusText: res.statusText,
        headers,
      });
      await putInCache(DATA_CACHE, request, copy, DATA_MAX_ENTRIES);
    }
    return res;
  } catch (_) {
    const cached = await caches.match(request, { cacheName: DATA_CACHE });
    if (cached) {
      const cachedAt = Number(cached.headers.get("X-SW-Cached-At") || 0);
      if (cachedAt && Date.now() - cachedAt > DATA_TTL_MS) {
        const cache = await caches.open(DATA_CACHE);
        await cache.delete(request);
      } else {
        return cached;
      }
    }
    return new Response(JSON.stringify({
      error: "Offline: this data has not been cached yet.",
      offline: true,
    }), {
      status: 503,
      headers: { "Content-Type": "application/json", "X-Offline-Cache": "miss" },
    });
  }
}

async function handleNavigation(request) {
  // App-shell cache-first: previously visited pages stay available offline;
  // successful online navigations refresh the shell cache in the background.
  const cache = await caches.open(SHELL_CACHE);
  const cached = await cache.match(request);
  if (cached) {
    fetch(request).then((res) => {
      if (res && res.ok) return putInCache(SHELL_CACHE, request, res.clone());
    }).catch(() => {});
    return cached;
  }
  try {
    const res = await fetch(request);
    if (res && res.ok && res.headers.get("content-type")?.includes("text/html")) {
      await putInCache(SHELL_CACHE, request, res.clone());
    }
    return res;
  } catch (_) {
    const offline = await caches.match("/offline", { cacheName: SHELL_CACHE })
      || await caches.match("/offline");
    if (offline) return offline;
    return new Response("Offline", { status: 503, headers: { "Content-Type": "text/plain" } });
  }
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  // Never cache mutations; the client outbox queues and replays them.
  if (req.method !== "GET") return;

  // Never store OAuth callbacks, user-specific broker payloads or live SSE.
  if (SENSITIVE_API.test(url.pathname) || url.searchParams.get("provider") === "upstox") return;

  if (req.mode === "navigate") {
    e.respondWith(handleNavigation(req));
    return;
  }

  if (req.destination === "image" || url.pathname.startsWith("/static/icons/") || IMAGE_RE.test(url.pathname)) {
    e.respondWith(cacheFirst(req, IMAGE_CACHE, IMAGE_MAX_ENTRIES));
    return;
  }

  if (url.pathname.startsWith("/static/")) {
    e.respondWith(staleWhileRevalidate(req, SHELL_CACHE, DATA_MAX_ENTRIES));
    return;
  }

  if (url.pathname.startsWith("/api/")) {
    // Never cache sensitive auth/credential endpoints, even on GET.
    if (SENSITIVE_API.test(url.pathname)) return;
    e.respondWith(networkFirstData(req));
    return;
  }
});
