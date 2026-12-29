// No cache, no background sync and no substitute for an authentication error.
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))
self.addEventListener('fetch', event => {
  if (event.request.mode !== 'navigate' || event.request.method !== 'GET') return
  event.respondWith(fetch(event.request).catch(() => new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Disconnected · ServerByte</title>'+
    '<style>body{font:17px/1.6 system-ui;background:#f4f7fa;color:#172f40;margin:20vh auto;width:min(86%,26rem)}a{display:inline-block;background:#245ee1;color:white;padding:.7rem 1.3rem;border-radius:1rem;text-decoration:none}</style>'+
    '<main><b>ServerByte</b><h1>Disconnected</h1><p>Check your private network connection. Readings are hidden until you reconnect.</p><a href="/">Try again</a></main></html>',
    {status:503, headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store',
      'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"}})))
})
self.addEventListener('push', event => {
  event.waitUntil(self.registration.showNotification('ServerByte', {
    body:'A health update is available. Open Monitor to review it.', tag:'serverbyte-health'
  }))
})
self.addEventListener('notificationclick', event => {
  event.notification.close()
  event.waitUntil(self.clients.openWindow('/#monitor'))
})
