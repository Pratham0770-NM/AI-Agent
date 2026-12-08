const CACHE_PREFIX = "bearx-shell-";
const CACHE_NAME = `${CACHE_PREFIX}v4`;
const PRECACHE_URLS = [
  "./",
  "./index.html",
  "./offline.html",
  "./manifest.webmanifest",
  "./assets/voice-orb.png",
  "./assets/icons/bearx-192.png",
  "./assets/icons/bearx-512.png",
  "./assets/icons/bearx-maskable-512.png",
  "./assets/icons/apple-touch-icon.png"
];
const STATIC_PATHS = new Set(
  PRECACHE_URLS.map((path) => new URL(path, self.location.href).pathname)
);
const PRIVATE_API_PATH = /^\/(?:auth(?:\/|$)|chat(?:\/|$)|pdf(?:\/|$)|conversations(?:\/|$)|reset(?:\/|$)|health(?:\/|$)|api(?:\/|$)|images?(?:\/|$)|image-generation(?:\/|$))/i;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (
    url.origin !== self.location.origin
    || PRIVATE_API_PATH.test(url.pathname)
    || request.headers.has("authorization")
  ) {
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request, { cache: "no-store" }).catch(async () => {
        if (self.navigator.onLine !== false) return Response.error();
        const cache = await caches.open(CACHE_NAME);
        return (
          await cache.match(new URL("./offline.html", self.location.href).href)
          || await cache.match(request)
          || await cache.match(new URL("./index.html", self.location.href).href)
          || Response.error()
        );
      })
    );
    return;
  }

  if (!STATIC_PATHS.has(url.pathname) || url.search) return;
  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => {
      try {
        const response = await fetch(request, { cache: "no-store" });
        const cacheControl = response.headers.get("cache-control") || "";
        if (
          response.ok
          && !request.headers.has("authorization")
          && !request.headers.has("cookie")
          && !/\b(?:private|no-store)\b/i.test(cacheControl)
          && !response.headers.has("set-cookie")
        ) {
          await cache.put(request, response.clone());
        }
        return response;
      } catch {
        return await cache.match(request) || Response.error();
      }
    })
  );
});
