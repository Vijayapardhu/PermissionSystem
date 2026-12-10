// Two jobs, one file.
//
//   * Inject ecap.js when a college attendance sheet (info.aec.edu.in) finishes
//     loading. That site is fixed and named in the manifest, so no per-site
//     grant is needed for it.
//
//   * Answer the panel's question -- which of these roll numbers are excused on
//     a date -- by calling the portal's read-only lookup
//     (/faculty/api/permissions-on). That endpoint carries no session, so this
//     can call it directly; all it needs is permission to reach the portal's
//     origin, which the lecturer grants once from the popup.

var ECAP_SHEET = /^https:\/\/info\.aec\.edu\.in\/attendance\//i;

// ------------------------------------------------------------- the panel

chrome.tabs.onUpdated.addListener(function (tabId, info, tab) {
  if (info.status !== 'complete' || !tab || !tab.url) return;
  if (!ECAP_SHEET.test(tab.url)) return;

  chrome.scripting.insertCSS({
    target: { tabId: tabId },
    files: ['panel.css']
  }, function () {
    // Styling failing must not stop the panel; it works without it.
  });

  chrome.scripting.executeScript({
    target: { tabId: tabId },
    files: ['ecap.js']
  }, function () {
    // ecap.js bails on any page without a roster, so a failure here is quiet.
  });
});

// ----------------------------------------------------------- the question

chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  if (!message || message.type !== 'au:permissions-for-date') return;
  permissionsForDate(message.date, message.rolls).then(sendResponse,
    function (error) {
      sendResponse({ error: 'failed',
        message: String((error && error.message) || error) });
    });
  return true; // keep the channel open for the async reply
});

function storedPortal() {
  return new Promise(function (resolve) {
    chrome.storage.local.get({ portal: '' }, function (items) {
      resolve(String(items.portal || '').replace(/\/+$/, ''));
    });
  });
}

function hasOrigin(origin) {
  return new Promise(function (resolve) {
    chrome.permissions.contains({ origins: [origin + '/*'] }, function (ok) {
      resolve(!!ok);
    });
  });
}

async function permissionsForDate(date, rolls) {
  var portal = await storedPortal();
  if (!portal) return { error: 'no-portal' };
  if (!(await hasOrigin(portal))) return { error: 'no-permission', portal: portal };
  if (!rolls || !rolls.length) return { rolls: [], students: [] };

  var url = portal + '/faculty/api/permissions-on?date=' +
    encodeURIComponent(date) + '&rolls=' +
    encodeURIComponent(rolls.join(','));

  var response;
  try {
    response = await fetch(url, { headers: { Accept: 'application/json' } });
  } catch (error) {
    return { error: 'unreachable', portal: portal };
  }

  var text = await response.text();
  try {
    var data = JSON.parse(text);
    return {
      rolls: (data.students || []).map(function (s) { return s.roll; }),
      students: data.students || []
    };
  } catch (error) {
    // Anything that is not JSON is a page the app served instead: a 404 when
    // the portal has not been updated to this endpoint, or an error page.
    if (response.status === 404) return { error: 'no-endpoint', portal: portal };
    return { error: 'bad-response', portal: portal, status: response.status };
  }
}
