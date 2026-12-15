// Service worker for the installable AI Lab PWA.
// Security rules: never cache /api responses (they carry private data and session state),
// never serve a cached response for anything outside this origin, and drop old caches on update.
const CACHE = "hal-shell-v1";
const SHELL = ["/", "/assets/css/app.css", "/assets/js/app.js", "/assets/js/api.js", "/assets/js/dom.js",
  "/assets/js/passkey.js", "/assets/favicon.svg", "/assets/icons/icon-192.png", "/manifest.json"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return; // always network, never cached
  // Network first so a deployed update shows at once; the cached shell is only an offline fallback.
  event.respondWith(fetch(event.request).then((res) => {
    if (res.ok && (url.pathname === "/" || url.pathname.startsWith("/assets/"))) {
      const copy = res.clone();
      caches.open(CACHE).then((c) => c.put(event.request, copy));
    }
    return res;
  }).catch(() => caches.match(event.request).then((hit) => hit || caches.match("/"))));
});
