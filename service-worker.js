// Kontrollera senaste sidan och nyhetsfilen när nät finns; behåll endast
// senast lyckade svar för användning offline.
const CACHE_NAME = 'nflbriefen-cache-v3';
const APP_SCOPE = new URL(self.registration.scope);
const HOME = new URL('index.html', APP_SCOPE);
const NEWS = new URL('news.json', APP_SCOPE);
const CORE_ASSETS = [HOME.href, new URL('app-icon.svg', APP_SCOPE).href, new URL('manifest.json', APP_SCOPE).href];

self.addEventListener('install', event => {
    event.waitUntil(caches.open(CACHE_NAME)
        .then(cache => cache.addAll(CORE_ASSETS))
        .then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
    event.waitUntil((async () => {
        const keys = await caches.keys();
        await Promise.all(keys.filter(key => key.startsWith('nflbriefen-cache-') && key !== CACHE_NAME)
            .map(key => caches.delete(key)));
        await self.clients.claim();
    })());
});

self.addEventListener('fetch', event => {
    const url = new URL(event.request.url);
    if (event.request.method !== 'GET' || url.origin !== APP_SCOPE.origin ||
        !url.pathname.startsWith(APP_SCOPE.pathname)) return;
    const isHome = event.request.mode === 'navigate' &&
        (url.pathname === APP_SCOPE.pathname || url.pathname === HOME.pathname);
    const isNews = url.pathname === NEWS.pathname;
    const stable = isHome ? HOME.href : isNews ? NEWS.href : CORE_ASSETS.includes(url.href) ? url.href : null;
    if (!stable) return;
    event.respondWith((async () => {
        const cache = await caches.open(CACHE_NAME);
        try {
            const response = await fetch(event.request, {cache: 'no-store'});
            if (response.ok && response.type !== 'opaque') {
                try { await cache.put(stable, response.clone()); }
                catch (err) { console.warn('NFL-cache:', err); }
                return response;
            }
            if (response.status < 500) return response;
            return (await cache.match(stable)) || response;
        } catch (err) {
            return (await cache.match(stable)) || Response.error();
        }
    })());
});
