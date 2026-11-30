/* arrhub service worker: makes the app installable and shows a small offline page.
   It never caches API responses; everything live always comes from the server. */
const SHELL = 'arrhub-shell-v2';
const OFFLINE = new Response(
  '<!doctype html><meta name="viewport" content="width=device-width"><title>arrhub</title>' +
  '<body style="background:#101010;color:#fff;font-family:sans-serif;display:grid;place-items:center;height:100vh;margin:0">' +
  '<div style="text-align:center"><h1>arrhub is offline</h1><p>The NAS or the connection to it is not reachable right now.</p></div>',
  { headers: { 'Content-Type': 'text/html; charset=utf-8' } });

self.addEventListener('install', (e) => { self.skipWaiting(); e.waitUntil(caches.open(SHELL)); });
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (e) => {
  if (e.request.mode !== 'navigate') return;  // only page loads get the offline fallback
  if (new URL(e.request.url).pathname.startsWith('/auth/')) return;  // sign-in requests go straight to the network
  e.respondWith(fetch(e.request).catch(() => OFFLINE.clone()));
});
