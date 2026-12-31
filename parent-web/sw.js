// Greenlight parent app service worker: push notifications + an offline app
// shell. Static files are served network-first so a deploy shows up on the
// next open, with the cached copy as the fallback when the server is
// unreachable (phone off the home network). API calls are never cached.
const SHELL_CACHE = "greenlight-parent-shell-v2";
const SHELL = ["./", "./index.html", "./app.js?v=2", "./styles.css?v=2", "./manifest.webmanifest", "./icons/icon-192.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL.map((url) => new Request(url, { cache: "reload" }))))
      .catch(() => {})
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== SHELL_CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (!url.pathname.startsWith("/parent/")) return;

  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(SHELL_CACHE).then((cache) => cache.put(request, copy)).catch(() => {});
        }
        return response;
      })
      .catch(() => caches.match(request).then((cached) => cached || caches.match("./index.html")))
  );
});

self.addEventListener("push", (event) => {
  let payload = { title: "Greenlight", body: "", data: {} };
  try {
    payload = event.data.json();
  } catch {
    payload.body = event.data ? event.data.text() : "";
  }
  event.waitUntil(
    self.registration.showNotification(payload.title || "Greenlight", {
      body: payload.body || "",
      data: payload.data || {},
      icon: "./icons/icon-192.png",
      badge: "./icons/icon-192.png",
      tag: payload.data && payload.data.type === "review_reminder" ? "review-reminder" : undefined,
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url.includes("/parent/") && "focus" in client) {
          client.postMessage({ type: "open-review" });
          return client.focus();
        }
      }
      return self.clients.openWindow("/parent/");
    })
  );
});
