// Caches only the static shell so the app opens instantly. API calls are never cached.
const C = "scooby-v1", SHELL = ["/", "/app.js", "/style.css"];
self.addEventListener("install", e => e.waitUntil(caches.open(C).then(c => c.addAll(SHELL))));
self.addEventListener("activate", e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== C).map(k => caches.delete(k))))));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.startsWith("/api") || u.pathname === "/ws") return;
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
