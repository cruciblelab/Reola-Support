// Admin panel service worker — installability + "still loads when offline"
// for the app shell only. Deliberately narrow in scope:
//
// - Registered with {scope:"/admin/"}, but that scope only controls which
//   *navigations* this worker sees; once a page under /admin/ is
//   controlled, EVERY fetch() that page makes (including calls to
//   /api/admin/... for conversations, tokens, etc.) also passes through
//   this fetch handler regardless of the target URL's own path. So the
//   allow-list below is the real boundary, not the registration scope:
//   only same-origin GETs whose path is the admin shell itself
//   (/admin, /admin/, /admin/*.html, *.js, *.css, manifest.json, icons)
//   are ever cached. Everything else — most importantly anything under
//   /api/ or /ws — is left completely untouched (no respondWith call at
//   all), so conversation content, tokens, and any other admin data can
//   never end up sitting in a cache on the device.
// - Network-first for the shell: prefer a live copy whenever the network is
//   reachable (so an updated JS file is never masked by a stale cache), and
//   only fall back to the cached copy when the fetch itself fails, i.e.
//   when the connection actually drops.
"use strict";

var CACHE_NAME = "admin-shell-v1";

var SHELL_PATH_RE = /^\/admin(\/(index\.html|login\.html|manifest\.json|icon-192\.png|icon-512\.png|[\w.-]+\.(?:js|css))?)?$/;

self.addEventListener("install", function (event) {
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (names) {
      return Promise.all(
        names.filter(function (n) { return n !== CACHE_NAME; }).map(function (n) { return caches.delete(n); })
      );
    }).then(function () { return self.clients.claim(); })
  );
});

// Web Push (Faz 5.4): payload is the plain JSON server/web_push.py encrypts
// and sends -- {title, body, url}. Kept to those three fields deliberately;
// this worker has no other state (no IndexedDB, no admin session) to enrich
// it with.
self.addEventListener("push", function (event) {
  var data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) {}
  var title = data.title || "Reola Support";
  var body = data.body || "";
  var url = data.url || "/admin/";
  event.waitUntil(
    self.registration.showNotification(title, {
      body: body,
      icon: "/admin/icon-192.png",
      badge: "/admin/icon-192.png",
      data: { url: url },
      tag: url, // a second push for the same conversation replaces, not stacks
    })
  );
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var url = (event.notification.data && event.notification.data.url) || "/admin/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (clients) {
      for (var i = 0; i < clients.length; i++) {
        if (clients[i].url.indexOf("/admin") !== -1 && "focus" in clients[i]) {
          return clients[i].focus();
        }
      }
      if (self.clients.openWindow) return self.clients.openWindow(url);
    })
  );
});

self.addEventListener("fetch", function (event) {
  var req = event.request;
  if (req.method !== "GET") return;

  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (!SHELL_PATH_RE.test(url.pathname)) return; // includes every /api/* and /ws call — left alone

  event.respondWith(
    fetch(req).then(function (resp) {
      if (resp && resp.ok) {
        var copy = resp.clone();
        caches.open(CACHE_NAME).then(function (cache) { cache.put(req, copy); });
      }
      return resp;
    }).catch(function () {
      return caches.match(req).then(function (cached) {
        return cached || Response.error();
      });
    })
  );
});
