/* Service worker, Web Push notifications. vite.config.js puts the app's name in. */

function sendAck(nid, shown) {
  if (!nid) return Promise.resolve();
  const endpointPromise = self.registration.pushManager
    .getSubscription()
    .then((sub) => (sub && sub.endpoint) || "", () => "");
  return endpointPromise.then((endpoint) =>
    fetch("/api/push/ack", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        nid,
        shown,
        ts: Date.now(),
        ua: (self.navigator && self.navigator.userAgent) || "",
        endpoint,
      }),
      keepalive: true,
    }).catch(() => {}),
  );
}

self.addEventListener("push", (event) => {
  let data = { title: "__APP_NAME__", body: "An agent finished.", url: "/" };
  try {
    data = Object.assign(data, event.data.json());
  } catch {
    // use defaults
  }

  // Admin reset: clear all caches + unregister this SW. Sent by
  // tools/push_reset.py to recover devices stuck on a stale SW.
  // iOS Web Push requires a visible notification per push, so we show
  // a brief "reset done" toast — user manually closes & reopens the PWA
  // afterwards for a clean fetch (no SW left to intercept).
  if (data.type === "reset") {
    const shownPromise = self.registration
      .showNotification("__APP_NAME__", {
        body: "Reset done. Please open the app again.",
        icon: "/icon-192.png",
        badge: "/icon-192.png",
        data: { nid: data.nid },
      })
      .then(() => true, () => false);

    event.waitUntil(
      shownPromise.then(async (shown) => {
        try {
          const names = await caches.keys();
          await Promise.all(names.map((n) => caches.delete(n)));
        } catch { /* best-effort */ }
        try {
          await self.registration.unregister();
        } catch { /* best-effort */ }
        return sendAck(data.nid, shown);
      }),
    );
    return;
  }

  const shownPromise = self.registration
    .showNotification(data.title, {
      body: data.body,
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      vibrate: [100, 50, 100],
      data: { url: data.url, nid: data.nid },
    })
    .then(() => true, () => false);

  event.waitUntil(
    shownPromise.then((ok) => sendAck(data.nid, ok)),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();

  const url = event.notification.data?.url || "/";

  event.waitUntil(
    clients.matchAll({ type: "window", includeUncontrolled: true }).then((windowClients) => {
      // Focus the app if it is open. A tab with a file (/api/files/...) has no app in it.
      const app = windowClients.find(({ url }) =>
        url.startsWith(`${self.location.origin}/`) && !url.startsWith(`${self.location.origin}/api/`));
      if (!app) return clients.openWindow(url);
      app.focus();
      // Let the app decide how to navigate (split-screen aware)
      app.postMessage({ type: "notification-navigate", url });
    }),
  );
});
