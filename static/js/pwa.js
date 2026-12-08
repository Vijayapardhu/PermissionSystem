(function () {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/static/sw.js').catch(function () {});
    });
  }

  var deferred = null;
  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferred = event;
    if (localStorage.getItem('au-install-dismissed') === '1') return;
    showInstall();
  });

  function showInstall() {
    if (document.getElementById('au-install')) return;
    var bar = document.createElement('div');
    bar.id = 'au-install';
    bar.setAttribute('role', 'dialog');
    bar.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:1080;display:flex;gap:8px;align-items:center;' +
      'background:var(--au-surface,#fff);border:1px solid var(--au-border,#dde3ec);border-radius:14px;' +
      'padding:10px 12px;box-shadow:0 12px 30px rgba(15,32,60,.18);max-width:calc(100vw - 32px)';
    var text = document.createElement('div');
    text.innerHTML = '<strong style="display:block;font-size:.86rem">Install Permission app</strong>' +
      '<span style="font-size:.76rem;color:var(--au-text-muted,#5b6879)">Open it like any other app.</span>';
    var install = document.createElement('button');
    install.className = 'btn btn-sm btn-primary btn-pill';
    install.textContent = 'Install';
    install.addEventListener('click', function () {
      if (!deferred) return;
      deferred.prompt();
      deferred.userChoice.then(function () { bar.remove(); });
    });
    var close = document.createElement('button');
    close.className = 'btn btn-sm btn-outline-secondary btn-pill';
    close.textContent = 'Not now';
    close.addEventListener('click', function () {
      localStorage.setItem('au-install-dismissed', '1');
      bar.remove();
    });
    bar.appendChild(text);
    bar.appendChild(install);
    bar.appendChild(close);
    document.body.appendChild(bar);
  }

  window.addEventListener('appinstalled', function () {
    localStorage.removeItem('au-install-dismissed');
  });
})();
