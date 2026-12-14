// Knock Service Worker
// Requirement: No service-worker caching of authenticated pages or API responses.

const CACHE_NAME = 'knock-pwa-v1';
const STATIC_ASSETS = ['/manifest.json', '/icons/icon-192.png', '/icons/icon-512.png'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      )
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // NEVER cache authenticated pages, dynamic app routes, or API calls
  if (
    url.pathname.startsWith('/auth') ||
    url.pathname.startsWith('/candidates') ||
    url.pathname.startsWith('/sessions') ||
    url.pathname.startsWith('/startups') ||
    url.pathname.startsWith('/proof') ||
    url.pathname.startsWith('/app') ||
    event.request.method !== 'GET'
  ) {
    return; // Pass through directly to network
  }

  // Network-first for everything else
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
