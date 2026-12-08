(function () {
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) return;
  function urlBase64ToUint8Array(base64String) {
    var padding = '='.repeat((4 - base64String.length % 4) % 4);
    var base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
    var raw = atob(base64);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }
  function subscribe() {
    if (!('Notification' in window)) return;
    if (Notification.permission === 'denied') return;
    var ask = Notification.permission === 'granted'
      ? Promise.resolve('granted')
      : Notification.requestPermission();
    ask.then(function (perm) {
      if (perm !== 'granted') return;
      navigator.serviceWorker.register('/sw.js').then(function (reg) {
        return reg.pushManager.getSubscription().then(function (existing) {
          if (existing) return existing;
          return fetch('/push/vapid-public-key').then(function (r) { return r.json(); })
            .then(function (j) {
              return reg.pushManager.subscribe({
                userVisibleOnly: true,
                applicationServerKey: urlBase64ToUint8Array(j.key)
              });
            });
        });
      }).then(function (sub) {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return fetch('/push/subscribe', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': meta ? meta.getAttribute('content') : ''
          },
          body: JSON.stringify(sub)
        });
      }).catch(function () {});
    });
  }
  var once = function () {
    document.removeEventListener('click', once);
    subscribe();
  };
  document.addEventListener('click', once);
})();
