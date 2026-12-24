/**
 * Loads the page again, with what the server has now. A plain reload() would still
 * get the last build out of the service worker's cache.
 */
export default async function freshReload() {
  try {
    if ("serviceWorker" in navigator) {
      const regs = await navigator.serviceWorker.getRegistrations();
      await Promise.all(regs.map((r) => r.unregister()));
    }
    if ("caches" in window) {
      const keys = await caches.keys();
      await Promise.all(keys.map((k) => caches.delete(k)));
    }
  } catch (e) {
    console.warn("SW/cache cleanup failed before reload:", e);
  }
  window.location.reload();
}
