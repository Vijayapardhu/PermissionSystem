// The popup: set the portal up, read the lecturer's classes off the page they
// are already on, and reach the inspector. Everything runs through `activeTab`
// + `scripting` on the tab the lecturer is looking at, so the extension cannot
// read a tab it has not been pointed at.

var portalInput = document.getElementById('portal');
var list = document.getElementById('classes');
var empty = document.getElementById('empty');
var emptyText = document.getElementById('empty-text');
var listTitle = document.getElementById('list-title');
var setupHint = document.getElementById('setup-hint');
var setupHost = document.getElementById('setup-host');
var statusLine = document.getElementById('status');
var statusText = document.getElementById('status-text');
var stateDot = document.getElementById('state');

var lastClasses = [];

// Where the portal lives unless the lecturer says otherwise. Set once, not
// adopted from whatever tab happens to be open: the college's own sheet is
// exactly the tab someone is likely sitting on, and adopting it would send
// every permission lookup to the sheet instead of the portal.
var DEFAULT_PORTAL = 'https://permission.vijayapardhu.tech';

// ---------------------------------------------------------------- helpers

function say(text, tone) {
  setupHint.textContent = text || '';
  setupHint.className = 'hint' + (tone ? ' is-' + tone : '');
}

function tell(text, tone) {
  statusText.textContent = text || '';
  statusLine.className = 'status' + (tone ? ' is-' + tone : '');
}

function hostOf(url) {
  try {
    return new URL(url).host;
  } catch (error) {
    return '';
  }
}

function stored(key, fallback) {
  return new Promise(function (resolve) {
    chrome.storage.local.get({ [key]: fallback }, function (items) {
      resolve(items[key]);
    });
  });
}

function remember(key, value) {
  var patch = {};
  patch[key] = value;
  chrome.storage.local.set(patch);
}

function portal() {
  return portalInput.value.trim().replace(/\/+$/, '');
}

function onPortal(url) {
  var base = portal();
  return !!base && url.indexOf(base) === 0;
}

function activeTab() {
  return new Promise(function (resolve) {
    chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
      resolve(tabs && tabs[0]);
    });
  });
}

function inject(tabId, files) {
  return chrome.scripting.executeScript({
    target: { tabId: tabId }, files: files
  });
}

// ------------------------------------------------------------------ grant

function granted() {
  var base = portal();
  if (!base) return Promise.resolve(false);
  return new Promise(function (resolve) {
    chrome.permissions.contains({ origins: [base + '/*'] },
      function (ok) { resolve(ok); });
  });
}

async function paintReady() {
  var base = portal();
  setupHost.textContent = hostOf(base) || 'set up';

  if (!base) {
    stateDot.dataset.state = 'off';
    stateDot.title = 'Portal not set up';
    tell('Set your portal address, then open the college\'s attendance sheet.');
    return;
  }

  // The college's own site is the sheet the extension fills, not the portal it
  // reads permissions from. Pointing the portal at it sends every lookup to a
  // page that has no such route, which reads as "not deployed" and is wrong.
  if (/aec\.edu\.in/i.test(base)) {
    stateDot.dataset.state = 'off';
    stateDot.title = 'That is the college site';
    tell('That addresses the college site, not the portal. Set the address of ' +
      'the permission portal you sign in to.', 'warn');
    return;
  }

  var ok = await granted();
  var button = document.getElementById('grant');
  button.innerHTML = ok
    ? '<i class="bi bi-shield-check"></i> Allowed on this site'
    : '<i class="bi bi-shield-check"></i> Allow on this site';
  button.disabled = ok;
  button.classList.toggle('btn-quiet', !ok);

  if (ok) {
    stateDot.dataset.state = 'ready';
    stateDot.title = 'Ready on ' + hostOf(base);
    tell('Ready on ' + hostOf(base) + '. Open a college attendance sheet.');
  } else {
    stateDot.dataset.state = 'off';
    stateDot.title = 'Not allowed on ' + hostOf(base);
    tell('Allowed needed: press Allow on site so the portal can be read.',
      'warn');
  }
}

// ------------------------------------------------------------------- load

async function loadClasses() {
  var tab = await activeTab();
  if (!tab || !tab.url) return say('Open the portal in this tab first.', 'warn');
  if (!/^https?:/.test(tab.url)) return say('This tab is not a web page.', 'warn');
  if (!portal()) return say('Set the portal address first.', 'warn');
  if (!onPortal(tab.url)) {
    return say('This tab is not on ' + portal() + '.', 'warn');
  }
  if (tab.url.indexOf('/faculty/classes') === -1) {
    return say('Open My Classes in the portal, then press the refresh button.',
      'warn');
  }

  try {
    var results = await inject(tab.id, ['classes.js']);
    var classes = (results && results[0] && results[0].result) || [];
    lastClasses = classes;
    render(classes);
    if (!classes.length) {
      emptyText.innerHTML = 'Nothing on that page looks like a class list.';
    }
  } catch (error) {
    say('Could not read the page: ' + error.message, 'error');
  }
}

function render(classes) {
  list.innerHTML = '';
  empty.hidden = classes.length > 0;
  listTitle.textContent = classes.length
    ? classes.length + ' class' + (classes.length === 1 ? '' : 'es')
    : 'Your classes';

  classes.forEach(function (item) {
    var li = document.createElement('li');
    var button = document.createElement('button');
    button.type = 'button';

    var left = document.createElement('span');
    var name = document.createElement('span');
    name.className = 'name';
    name.textContent = item.name || ('Class ' + item.id);
    left.appendChild(name);

    var bits = [item.section, item.year].filter(Boolean).join(' · ');
    if (bits) {
      var meta = document.createElement('span');
      meta.className = 'meta';
      meta.textContent = bits;
      left.appendChild(meta);
    }

    var count = document.createElement('span');
    count.className = 'count';
    count.textContent = item.students || '';

    button.appendChild(left);
    button.appendChild(count);
    button.title = 'Open attendance for ' + (item.name || '');
    button.addEventListener('click', function () {
      var base = portal().replace(/\/+$/, '');
      chrome.tabs.create({
        url: base + '/faculty/classes/' + item.id + '/attendance'
      });
    });

    li.appendChild(button);
    list.appendChild(li);
  });
}

// ---------------------------------------------------------------- wiring

document.addEventListener('DOMContentLoaded', async function () {
  var saved = await stored('portal', '');
  // A portal saved as the college's own site -- an earlier first run adopted
  // the open tab -- is not a portal at all. Put the default back, so the panel
  // stops asking a page that has no such route and reads as "not deployed".
  if (!saved || /aec\.edu\.in/i.test(saved)) {
    saved = DEFAULT_PORTAL;
    remember('portal', saved);
  }
  portalInput.value = saved;

  var tab = await activeTab();
  await paintReady();

  // If the lecturer is already on their classes page, show the list without
  // making them press reload for it.
  if (tab && tab.url && onPortal(tab.url) &&
      tab.url.indexOf('/faculty/classes') !== -1) {
    loadClasses();
  }
});

document.getElementById('save-portal').addEventListener('click', async function () {
  var value = portalInput.value.trim().replace(/\/+$/, '');
  if (!/^https?:\/\//.test(value)) {
    return say('That does not look like an address.', 'error');
  }
  portalInput.value = value;
  remember('portal', value);
  await paintReady();
  say('Saved.', 'ok');
});

document.getElementById('detect').addEventListener('click', async function () {
  var tab = await activeTab();
  if (!tab || !tab.url || !/^https?:/.test(tab.url)) {
    return say('This tab is not a web page.', 'warn');
  }
  var origin = new URL(tab.url).origin;
  if (/aec\.edu\.in/i.test(origin)) {
    return say('That is the college site, not the portal. Open the portal in ' +
      'this tab first, or set the address above.', 'warn');
  }
  portalInput.value = origin;
  remember('portal', origin);
  await paintReady();
  say('Portal set from this tab.', 'ok');
});

document.getElementById('grant').addEventListener('click', function () {
  var base = portal();
  if (!/^https?:\/\//.test(base)) return say('Set the portal address first.', 'error');
  chrome.permissions.request({ origins: [base + '/*'] }, function (ok) {
    if (!ok) say('Permission was declined.', 'warn');
    paintReady();
  });
});

document.getElementById('login').addEventListener('click', function () {
  var base = portal();
  if (!base) return say('Set the portal address first.', 'warn');
  // The portal's landing redirects to its sign-in when there is no session, so
  // this works whether or not the exact login path ever changes.
  chrome.tabs.create({ url: base });
  say('Opening the portal to sign in.', 'ok');
});

document.getElementById('reload').addEventListener('click', loadClasses);

document.getElementById('open-classes').addEventListener('click', function () {
  var base = portal();
  if (!base) return say('Set the portal address first.', 'warn');
  chrome.tabs.create({ url: base + '/faculty/classes' });
});

portalInput.addEventListener('keydown', function (event) {
  if (event.key === 'Enter') document.getElementById('save-portal').click();
});

// ------------------------------------------------------------- the helper

// Opens the full-screen attendance helper on the college's sheet: a photo, a
// name and Present/Absent, one student at a time. It reads nothing but the page
// it is put on and calls the portal for nothing.
document.getElementById('helper').addEventListener('click', async function () {
  var tab = await activeTab();
  if (!tab || !tab.url || !/^https?:/.test(tab.url)) {
    return say('Open a class attendance sheet in this tab first.', 'warn');
  }
  if (!/info\.aec\.edu\.in\/attendance\//i.test(tab.url)) {
    return say('Open a class attendance sheet on info.aec.edu.in first.', 'warn');
  }
  try {
    await inject(tab.id, ['helper.js']);
    window.close();
  } catch (error) {
    say('Could not open the helper: ' + error.message, 'error');
  }
});

// ------------------------------------------------------------- the inspector

// Runs on whatever the active tab is, including the college's own attendance
// system. Read-only, and it reports back on the page rather than acting.
document.getElementById('inspect').addEventListener('click', async function () {
  var tab = await activeTab();
  if (!tab || !tab.url || !/^https?:/.test(tab.url)) {
    return say('Open the page you want inspected in this tab.', 'warn');
  }
  try {
    await inject(tab.id, ['inspect.js']);
    window.close();
  } catch (error) {
    say('Could not read the page: ' + error.message, 'error');
  }
});
