const CACHE_PREFIX = "bearx-shell-";
const CACHE_NAME = `${CACHE_PREFIX}v6`;
const PRECACHE_URLS = [
  "./offline.html",
  "./manifest.webmanifest",
  "./assets/branding/bearx-icon.svg",
  "./assets/branding/bearx-logo.svg",
  "./assets/branding/bearx-logo-dark.svg",
  "./assets/branding/bearx-logo-light.svg",
  "./assets/branding/favicon.svg",
  "./assets/voice-orb.png",
  "./assets/icons/bearx-192.png",
  "./assets/icons/bearx-512.png",
  "./assets/icons/bearx-maskable-512.png",
  "./assets/icons/apple-touch-icon.png"
].map((path) => new URL(path, self.registration.scope).href);
const STATIC_PATHS = new Set(PRECACHE_URLS.map((url) => new URL(url).pathname));
const API_PATH = /^\/(?:auth(?:\/|$)|chat(?:\/|$)|pdf(?:\/|$)|conversations(?:\/|$)|reset(?:\/|$)|health(?:\/|$)|strategies(?:\/|$)|docs(?:\/|$)|openapi\.json$|api(?:\/|$)|images?(?:\/|$)|image-generation(?:\/|$))/i;
const OFFLINE_URL = new URL("./offline.html", self.registration.scope).href;

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    try {
      await Promise.all(PRECACHE_URLS.map(async (url) => {
        const request = new Request(url, { cache: "reload" });
        const response = await fetch(request);
        if (!response.ok) {
          throw new Error(`Could not precache ${new URL(url).pathname} (${response.status}).`);
        }
        await cache.put(request, response);
      }));
      await self.skipWaiting();
    } catch (error) {
      await caches.delete(CACHE_NAME);
      throw error;
    }
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const cacheNames = await caches.keys();
    await Promise.all(cacheNames
      .filter((name) => name.startsWith(CACHE_PREFIX) && name !== CACHE_NAME)
      .map((name) => caches.delete(name)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (
    url.origin !== self.location.origin
    || API_PATH.test(url.pathname)
    || request.headers.has("authorization")
  ) {
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request, { cache: "no-store" }).catch(async (error) => {
        if (!(error instanceof TypeError)) return Response.error();
        const cache = await caches.open(CACHE_NAME);
        return await cache.match(OFFLINE_URL) || Response.error();
      })
    );
    return;
  }

  if (!STATIC_PATHS.has(url.pathname) || url.search) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE_NAME);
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
  })());
});
