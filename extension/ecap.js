// ecap.js — the ECAP attendance sheet panel.
//
// The college's sheet (info.aec.edu.in/.../facultyattendance.aspx) is a system of
// record that knows nothing about the permission portal. This reads the sheet,
// asks the portal who on it has an approved permission today, and sets the
// sheet's own checkboxes to match.
//
// It deliberately does not submit. Marking the boxes is the mechanical part;
// deciding a student was there is the lecturer's, and nothing is written to the
// college record until they press Save Attendance themselves.
//
// Two things about this page shape the code:
//
//   * The roster is in a child frame. main.aspx is only the shell; the table
//     lives in facultyattendance.aspx inside it. This runs in the top frame
//     (so the panel is visible above the sheet rather than inside its fixed
//     691px box) and reaches into the same-origin child frame for the rows.
//
//   * A student's tick means different things per mode. The sheet carries a
//     radtype radio: value "A" (Absentees) or "P" (Presentees). In Absentees
//     mode a ticked box is an absentee; in Presentees mode a ticked box is a
//     presentee. The intended state is always the same -- permission holders
//     are absent, everyone else present -- and this expresses it whichever way
//     the sheet is currently asking for it.

(function () {
  if (window.__auEcapLoaded) return;
  window.__auEcapLoaded = true;

  var PANEL_ID = 'au-assistant-panel';
  var ROLL_RE = /\b\d{2}[A-Z]\d{2}[A-Z]{2,3}\d{3}\b/;

  // ---------------------------------------------------------------- helpers

  function tidy(v) {
    return String(v == null ? '' : v).replace(/\s+/g, ' ').trim();
  }

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
        "'": '&#39;' }[c];
    });
  }

  function todayIso() {
    var d = new Date();
    return d.getFullYear() + '-' +
      String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0');
  }

  // ------------------------------------------------------- the roster frame

  function frames() {
    var out = [document];
    Array.prototype.forEach.call(document.querySelectorAll('iframe, frame'),
      function (node) {
        var child = null;
        try { child = node.contentDocument; } catch (error) { child = null; }
        if (child) out.push(child);
      });
    return out;
  }

  // The marker is the per-student box in the period column -- the sheet's
  // "time slot" box -- not the box on the left, which only selects the row.
  // Two boxes sit on every row and they are not interchangeable: the left one
  // is selection, the right one is the mark. The right one is disabled until
  // the period's own header box is ticked, which apply() does first.
  function periodBoxes(doc) {
    try {
      return doc.querySelectorAll(
        'input[type="checkbox"][data-name="student_period"]');
    } catch (error) {
      return [];
    }
  }

  // The table the roster is in -- the one holding the period boxes.
  function rosterTable(doc) {
    var sample = periodBoxes(doc)[0];
    return sample ? sample.closest('table') : null;
  }

  // The period's own header box: the one checkbox in the roster table that
  // carries no data-name. Ticking it selects the time slot and enables the
  // column; an unticked one is why a mark cannot be made.
  function periodHeaders(doc) {
    var table = rosterTable(doc);
    if (!table) return [];
    return Array.prototype.filter.call(
      table.querySelectorAll('input[type="checkbox"]'),
      function (box) { return !box.getAttribute('data-name'); });
  }

  function safeClick(element) {
    try { element.click(); } catch (error) { /* the caller forces it after */ }
  }

  // The frame with the most student boxes -- the shell has none, the roster
  // frame has one per student.
  function rosterDoc() {
    var best = null;
    var bestCount = 0;
    frames().forEach(function (doc) {
      var count = periodBoxes(doc).length;
      if (count > bestCount) { bestCount = count; best = doc; }
    });
    return bestCount ? best : null;
  }

  function frameElementFor(doc) {
    var found = null;
    Array.prototype.forEach.call(document.querySelectorAll('iframe, frame'),
      function (node) {
        var child = null;
        try { child = node.contentDocument; } catch (error) { child = null; }
        if (child === doc && !found) found = node;
      });
    return found;
  }

  // ---------------------------------------------------------------- reading

  // One entry per student row, holding every time-slot box on it. A sheet can
  // carry two or three period columns, and the permission student is marked in
  // all of them, so the boxes are collected per row.
  function readRows(doc) {
    var out = [];
    var byRow = new Map();

    Array.prototype.forEach.call(periodBoxes(doc), function (box) {
      var row = box.closest('tr');
      if (!row) return;

      var entry = byRow.get(row);
      if (!entry) {
        entry = { boxes: [], roll: '', name: '' };
        Array.prototype.forEach.call(row.querySelectorAll('td'),
          function (cell) {
            if (cell.querySelector('input')) return;
            var text = tidy(cell.textContent);
            if (!text) return;
            if (!entry.roll) {
              var hit = text.match(ROLL_RE);
              if (hit) { entry.roll = hit[0]; return; }
            }
            if (!entry.name && /[A-Za-z]/.test(text) &&
                text.replace(/[^A-Za-z]/g, '').length >= 3) {
              entry.name = text;
            }
          });
        byRow.set(row, entry);
        out.push(entry);
      }
      entry.boxes.push(box);
    });

    return out.filter(function (entry) { return entry.roll; });
  }

  // Tick every time-slot column's own header box, then make sure the columns
  // actually opened. The sheet's handler can decline the click and leave a
  // header unticked, so any period box still disabled after the header tick is
  // un-disabled directly, so the mark can be written at all.
  function enablePeriods(doc) {
    var win = doc.defaultView || window;

    periodHeaders(doc).forEach(function (header) {
      if (header.checked) return;
      safeClick(header);
      if (!header.checked) {
        header.checked = true;
        try { header.dispatchEvent(new win.Event('change', { bubbles: true })); }
        catch (error) { /* a page that ignores change is fine */ }
      }
    });

    Array.prototype.forEach.call(periodBoxes(doc), function (box) {
      if (!box.disabled) return;
      box.disabled = false;
      try { box.dispatchEvent(new win.Event('change', { bubbles: true })); }
      catch (error) { /* a page that ignores change is fine */ }
    });
  }

  // "A" (Absentees) or "P" (Presentees). The page ships Absentees ticked, and
  // an unreadable mode is treated as Absentees so the worst case is the
  // definition the page itself uses by default.
  function readMode(doc) {
    var checked = doc.querySelector('input[name="radtype"]:checked');
    if (checked) {
      var id = (checked.id || '').toLowerCase();
      var value = (checked.value || '').toUpperCase();
      if (value === 'P' || id === 'radpresent') return 'P';
      if (value === 'A' || id === 'radabsent') return 'A';
    }
    return 'A';
  }

  function modeName(mode) {
    return mode === 'P' ? 'Presentees' : 'Absentees';
  }

  // The sheet's own heading. A subject line ("... SEMESTER, 2501MA09-...
  // ATTENDANCE") names the class better than the page's bare "CLASS ATTENDANCE"
  // heading, so that wins; otherwise the shortest mention is the most specific,
  // because the ancestors repeat the whole page's text.
  function sheetTitle(doc) {
    var best = '';
    var bestRank = -Infinity;
    var nodes = doc.querySelectorAll('td, th, div, span, b, h1, h2, h3, font');
    Array.prototype.forEach.call(nodes, function (node) {
      var text = tidy(node.textContent);
      if (text.length < 10 || text.length > 160) return;
      if (!/ATTENDANCE/i.test(text)) return;
      if (node.querySelector('*')) return;
      var rank = /SEMESTER/i.test(text) ? 1000 - text.length : -text.length;
      if (rank > bestRank) { bestRank = rank; best = text; }
    });
    return best;
  }

  // --------------------------------------------------------------- applying

  // A student on permission is present -- excused, not absent. The sheet's tick
  // means the opposite in each mode, so the same truth is a tick in Presentees
  // and no tick in Absentees. Only the permission students are ever touched:
  // deciding the rest is the lecturer's, and this panel has no idea who else
  // was there.
  function apply(doc, permissionRolls) {
    var permitted = {};
    permissionRolls.forEach(function (roll) {
      permitted[String(roll).toUpperCase()] = true;
    });

    // Every time-slot column takes no mark until its own header box is ticked,
    // and a sheet may carry two or three of them.
    enablePeriods(doc);

    var mode = readMode(doc);
    var rows = readRows(doc);
    var win = doc.defaultView || window;
    var onPermission = 0;

    function setBox(box, want) {
      if (box.checked === want) return;
      // A real click does what setting `.checked` alone does not: it runs the
      // sheet's own handler, which is what its Save reads, and it moves the box
      // the way a person would. If a handler cancels it so the box does not
      // move, the property is forced and a change is fired instead.
      safeClick(box);
      if (box.checked !== want) {
        box.checked = want;
        try {
          box.dispatchEvent(new win.Event('change', { bubbles: true }));
        } catch (error) { /* a page that ignores change is still fine */ }
      }
    }

    rows.forEach(function (row) {
      if (!row.roll || !permitted[row.roll.toUpperCase()]) return;
      onPermission += 1;
      // Presentees: a tick is a presentee, so the permission student is ticked.
      // Absentees: a tick is an absentee, so the permission student is not.
      // Every time-slot box on the row is written.
      row.boxes.forEach(function (box) { setBox(box, mode === 'P'); });
    });

    return { total: rows.length, onPermission: onPermission, mode: mode };
  }

  // ----------------------------------------------------------------- asking

  function askPermissions(date, rolls) {
    return new Promise(function (resolve) {
      try {
        chrome.runtime.sendMessage(
          { type: 'au:permissions-for-date', date: date, rolls: rolls },
          function (response) {
            if (chrome.runtime.lastError) {
              return resolve({ error: 'no-background' });
            }
            resolve(response || { error: 'no-response' });
          });
      } catch (error) {
        resolve({ error: 'no-runtime' });
      }
    });
  }

  function explain(response) {
    var error = response && response.error;
    if (error === 'no-portal') {
      return 'Set your portal address in the extension first.';
    }
    if (error === 'no-permission') {
      return 'Allow the extension on your portal site (open the extension, ' +
        'press Allow on this site).';
    }
    if (error === 'login' || error === 'not-logged-in') {
      return 'Log in to the permission portal in this browser, then reopen ' +
        'this panel.';
    }
    if (error === 'no-background') {
      return 'The extension was reloaded. Refresh this page.';
    }
    if (error === 'unreachable') {
      return 'Could not reach the portal at ' +
        ((response && response.portal) || 'the address you set') + '.';
    }
    if (error === 'no-endpoint') {
      return 'The portal at ' + ((response && response.portal) ||
        'the address you set') + ' has no lookup yet ' +
        '(/faculty/api/permissions-on). Check the address is the permission ' +
        'portal, not the college site.';
    }
    return 'Could not read permissions from the portal.';
  }

  // ------------------------------------------------------------------ panel

  function mount(doc) {
    if (modeCleanup) { modeCleanup(); modeCleanup = null; }

    var rows = readRows(doc);
    if (!rows.length) return;

    var unnamed = rows.filter(function (r) { return !r.roll; }).length;

    var panel = document.createElement('section');
    panel.id = PANEL_ID;
    panel.innerHTML =
      '<div class="au-a__bar">' +
      '  <span class="au-a__title">' +
      '    <i class="bi bi-lightning-charge-fill" aria-hidden="true"></i> ' +
           esc(sheetTitle(doc) || 'Class attendance') +
      '  </span>' +
      '  <span class="au-a__meta">' + rows.length + ' on the sheet &middot; ' +
         'sheet in <strong data-au-mode>' + modeName(readMode(doc)) +
         '</strong> mode</span>' +
      '</div>' +
      '<div class="au-a__grid">' +
      '  <div class="au-a__facts">' +
      '    <p class="au-a__lede" data-au-lede>' +
      '      <span class="au-a__pill au-a__pill--quiet">&hellip;</span> ' +
             'Reading permissions from the portal&hellip;</p>' +
      '    <p class="au-a__outcome" data-au-outcome></p>' +
      '  </div>' +
      '  <div class="au-a__actions">' +
      '    <button type="button" class="au-a__btn au-a__btn--primary" ' +
             'data-au-fill disabled>Mark the permission students</button>' +
      '    <button type="button" class="au-a__btn" data-au-retry hidden>' +
             'Retry</button>' +
      '  </div>' +
      '</div>' +
      '<details class="au-a__list" data-au-list hidden>' +
      '  <summary data-au-list-summary></summary>' +
      '  <div data-au-list-body></div>' +
      '</details>' +
      '<p class="au-a__foot">' +
      '  <i class="bi bi-info-circle" aria-hidden="true"></i> ' +
      '  This sets the <strong>time-slot</strong> box on the permission ' +
      '  students only, so they read present &mdash; everyone else is left as ' +
      '  it is. Nothing is saved until you press <strong>Save Attendance' +
      '  </strong> on the sheet.</p>';

    var anchor = frameElementFor(doc);
    if (anchor && anchor.parentNode) {
      anchor.parentNode.insertBefore(panel, anchor);
    } else {
      document.body.insertBefore(panel, document.body.firstChild);
    }

    paint(panel, doc, unnamed);
  }

  // Watch the sheet's mode radios. A switch after the marks are on re-marks: the
  // same truth (permission holders absent, everyone else present) written the
  // way the sheet now asks for it, with no reload. The re-mark runs a beat later
  // because the page's own change handler may yet move the boxes, and the last
  // word should be this one.
  function watchMode(doc, onChange) {
    var radios = doc.querySelectorAll('input[name="radtype"]');
    if (!radios.length) return function () {};
    var last = readMode(doc);
    var handler = function () {
      var mode = readMode(doc);
      if (mode === last) return;
      last = mode;
      setTimeout(function () { onChange(readMode(doc)); }, 40);
    };
    Array.prototype.forEach.call(radios, function (radio) {
      radio.addEventListener('change', handler);
      radio.addEventListener('click', handler);
    });
    return function () {
      Array.prototype.forEach.call(radios, function (radio) {
        radio.removeEventListener('change', handler);
        radio.removeEventListener('click', handler);
      });
    };
  }

  function paint(panel, doc, unnamed) {
    var lede = panel.querySelector('[data-au-lede]');
    var outcome = panel.querySelector('[data-au-outcome]');
    var button = panel.querySelector('[data-au-fill]');
    var retry = panel.querySelector('[data-au-retry]');
    var list = panel.querySelector('[data-au-list]');
    var listSummary = panel.querySelector('[data-au-list-summary]');
    var listBody = panel.querySelector('[data-au-list-body]');
    var modeEl = panel.querySelector('[data-au-mode]');
    var date = todayIso();

    var state = { rolls: [], onPermission: 0, total: 0, applied: false };

    // The roll numbers the sheet is actually showing -- exactly what the portal
    // is asked about. A row whose roll cannot be read is not sent.
    function wanted() {
      return readRows(doc).map(function (row) { return row.roll; })
        .filter(Boolean);
    }

    function permittedSet() {
      var set = {};
      state.rolls.forEach(function (roll) {
        set[String(roll).toUpperCase()] = true;
      });
      return set;
    }

    // How many boxes are not where they should be -- read back off the page, so
    // "it did not stick" is seen rather than assumed away. The sheet has its
    // own handlers, and a tick this panel set can be moved out from under it.
    function verify() {
      var permitted = permittedSet();
      var mode = readMode(doc);
      var rows = readRows(doc);
      var wrong = 0;
      rows.forEach(function (row) {
        if (!row.roll || !permitted[row.roll.toUpperCase()]) return;
        // Presentees mode ticks the permission students; Absentees leaves them
        // unticked. Nobody else is this panel's to set.
        var want = (mode === 'P');
        row.boxes.forEach(function (box) {
          // A box still disabled is one its period header never enabled, which
          // is as much a miss as a box in the wrong state.
          if (box.disabled || box.checked !== want) wrong += 1;
        });
      });
      return { total: rows.length, wrong: wrong };
    }

    function showError(response) {
      lede.innerHTML = '<span class="au-a__pill au-a__pill--quiet">?</span> ' +
        esc(explain(response));
      outcome.textContent = '';
      list.hidden = true;
      button.disabled = true;
      button.textContent = 'Mark the permission students';
      // Whatever went wrong, Retry is the way out of it -- a failed lookup, a
      // portal that was not reachable, or a mark that never landed.
      retry.hidden = false;
    }

    function showReady(matched, rows, rolls) {
      state.rolls = rolls;
      state.onPermission = matched.length;
      state.total = rows.length;

      var pillClass = matched.length ? 'au-a__pill--warn' : 'au-a__pill--quiet';
      lede.innerHTML = '<span class="au-a__pill ' + pillClass + '">' +
        matched.length + '</span> of ' + rows.length + ' students have an ' +
        'approved permission on ' + esc(date) + '.';
      if (unnamed) {
        lede.innerHTML += ' <span class="au-a__pill au-a__pill--quiet">' +
          unnamed + '</span> row(s) had no readable roll and are left alone.';
      }

      // A fresh read resets the offer, so a Retry after an errored lookup comes
      // back to a Mark button rather than leaving a stale "Marked".
      outcome.classList.remove('is-done');
      outcome.innerHTML = matched.length
        ? 'Will leave the <strong>' + matched.length + '</strong> permission ' +
          'student' + (matched.length === 1 ? '' : 's') + ' present ' +
          '(<strong>' + (readMode(doc) === 'P' ? 'ticked' : 'unticked') +
          '</strong> in this mode). Everyone else is left as it is.'
        : (rolls.length
          ? 'The portal shows <strong>' + rolls.length + '</strong> ' +
            'student' + (rolls.length === 1 ? '' : 's') + ' on permission ' +
            'today, but none of them are on this sheet.'
          : 'Nobody in your portal classes has a permission today, so there ' +
            'is nothing to mark.');

      button.disabled = !matched.length;
      button.textContent = 'Mark the permission students';
      retry.hidden = !state.applied;

      if (matched.length) {
        list.hidden = false;
        listSummary.textContent = 'Show the ' + matched.length +
          ' permission student' + (matched.length === 1 ? '' : 's');
        listBody.innerHTML = matched.map(function (r) {
          return '<div class="au-a__student"><code>' + esc(r.roll) +
            '</code> <span>' + esc(r.name || '') + '</span></div>';
        }).join('');
      } else {
        list.hidden = true;
      }
    }

    function load() {
      return askPermissions(date, wanted()).then(function (response) {
        if (!response || response.error) { showError(response); return false; }

        var rolls = response.rolls || [];
        var permitted = {};
        rolls.forEach(function (r) { permitted[String(r).toUpperCase()] = true; });
        var rows = readRows(doc);
        var matched = rows.filter(function (r) {
          return r.roll && permitted[r.roll.toUpperCase()];
        });
        showReady(matched, rows, rolls);
        return true;
      });
    }

    function finish(check) {
      if (check.wrong) {
        outcome.classList.remove('is-done');
        outcome.innerHTML = '<strong>' + check.wrong + '</strong> of ' +
          check.total + ' box' + (check.wrong === 1 ? '' : 'es') +
          ' did not take. Press <strong>Retry</strong>.';
        button.disabled = false;
        button.textContent = 'Mark again';
      } else {
        outcome.innerHTML = resultLine(readMode(doc));
        outcome.classList.add('is-done');
        button.disabled = true;
        button.textContent = 'Marked';
      }
      retry.hidden = false;
    }

    function runApply() {
      apply(doc, state.rolls);
      var check = verify();
      if (!check.wrong) return finish(check);
      // The sheet's own handler ran after ours and moved the boxes back. One
      // more pass a beat later, once it has settled, then say what stuck.
      setTimeout(function () {
        apply(doc, state.rolls);
        finish(verify());
      }, 200);
    }

    function resultLine(mode) {
      return 'Left the <strong>' + state.onPermission + '</strong> permission ' +
        'student' + (state.onPermission === 1 ? '' : 's') + ' present (' +
        esc(modeName(mode)) + ' mode). Everyone else is untouched. Press ' +
        '<strong>Save Attendance</strong> on the sheet to keep it.';
    }

    button.addEventListener('click', function (event) {
      event.preventDefault();
      state.applied = true;
      runApply();
    });

    retry.addEventListener('click', function (event) {
      event.preventDefault();
      // The marks are known, so retry the marking itself. When the lookup is
      // what failed there are no rolls yet, so read them again first.
      if (state.rolls.length) {
        state.applied = true;
        runApply();
      } else {
        load().then(function (ok) {
          if (ok && state.onPermission) {
            state.applied = true;
            runApply();
          }
        });
      }
    });

    modeCleanup = watchMode(doc, function (mode) {
      modeEl.textContent = modeName(mode);
      if (!state.applied) return;
      apply(doc, state.rolls);
      finish(verify());
    });

    load();
  }

  // ------------------------------------------------------------------ sweep

  // The roster frame loads after this one, and switching class reloads it, so
  // the sheet is watched rather than read once. The panel is rebuilt only when
  // the roster actually changes -- a new class or a reload -- so a fill already
  // done is not thrown away by a poll that found nothing new.
  var lastSignature = null;
  var modeCleanup = null;

  function currentSignature() {
    var doc = rosterDoc();
    if (!doc) return null;
    var rows = readRows(doc);
    return { doc: doc, sig: rows.length + '|' + (rows[0] ? rows[0].roll : '') };
  }

  function sweep() {
    var state = currentSignature();
    if (!state) return;
    if (state.sig === lastSignature) return;
    lastSignature = state.sig;
    var existing = document.getElementById(PANEL_ID);
    if (existing) existing.remove();
    mount(state.doc);
  }

  sweep();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', sweep);
  }

  // A child frame finishing its load is the roster arriving, or a class being
  // switched. Capture phase, because load on an iframe does not bubble.
  document.addEventListener('load', function (event) {
    var node = event.target;
    if (node && node.tagName === 'IFRAME') setTimeout(sweep, 250);
  }, true);

  var tries = 0;
  var timer = setInterval(function () {
    tries += 1;
    sweep();
    if (lastSignature !== null && tries >= 30) clearInterval(timer);
    if (tries >= 90) clearInterval(timer);
  }, 1000);
}());
