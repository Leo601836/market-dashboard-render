self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const {kind, id} = event.notification.data || {};
  event.waitUntil((async () => {
    const tabs = await clients.matchAll({type: "window", includeUncontrolled: true});
    const tab = tabs.find((item) => new URL(item.url).origin === self.location.origin);
    if (tab) {
      tab.postMessage({kind, id});
      await tab.focus();
    } else {
      const query = id ? new URLSearchParams({kind, id}) : new URLSearchParams({page: "alerts"});
      await clients.openWindow("/?" + query);
    }
  })());
});
