// helper.js — the attendance helper.
//
// Step through a class one student at a time: portrait photo, roll number and
// name, and two buttons, Absent or Present. The absentees build up beside the
// card as you go. After the last student, a review screen shows only the
// absentees and one Fill button writes the class onto the sheet.
//
// Deliberately separate from the permission flow. This asks nothing of the
// portal: who is present is the lecturer's judgement, made here, student by
// student.
//
// The roster and the table live in a same-origin frame (main.aspx is the shell,
// facultyattendance.aspx is the table), so this runs in the top frame -- the
// overlay fills the window -- and reaches into that frame for the rows.
//
// Design: dark only (color-scheme: dark), the tokens below, Source Serif 4 for
// headings and Inter for body, both falling back if the page's CSP blocks the
// font request. No gradients, no shadows.

(function () {
  var HOST_ID = 'au-helper-host';
  var PHOTO_BASE =
    'https://backend.digitalservices.adityauniversity.in/api/proxy/student-photo/';
  var ROLL_RE = /\b\d{2}[A-Z]\d{2}[A-Z]{2,3}\d{3}\b/;
  var FONT_LINK = 'https://fonts.googleapis.com/css2' +
    '?family=Inter:wght@400;600;700&family=Source+Serif+4:opsz,wght@8..60,500;8..60,600' +
    '&display=swap';

  // A second run re-opens rather than stacking overlays.
  var previous = document.getElementById(HOST_ID);
  if (previous) previous.remove();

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

  function initials(name) {
    var parts = tidy(name).split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : ''))
      .toUpperCase();
  }

  function safeClick(element) {
    try { element.click(); } catch (error) { /* the caller forces it after */ }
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

  function periodBoxes(doc) {
    try {
      return doc.querySelectorAll(
        'input[type="checkbox"][data-name="student_period"]');
    } catch (error) {
      return [];
    }
  }

  function rosterDoc() {
    var best = null;
    var bestCount = 0;
    frames().forEach(function (doc) {
      var count = periodBoxes(doc).length;
      if (count > bestCount) { bestCount = count; best = doc; }
    });
    return bestCount ? best : null;
  }

  function rosterTable(doc) {
    var sample = periodBoxes(doc)[0];
    return sample ? sample.closest('table') : null;
  }

  function periodHeaders(doc) {
    var table = rosterTable(doc);
    if (!table) return [];
    return Array.prototype.filter.call(
      table.querySelectorAll('input[type="checkbox"]'),
      function (box) { return !box.getAttribute('data-name'); });
  }

  // Tick every time-slot column's own header box, then make sure the columns
  // actually opened. The sheet's handler can decline the click and leave a
  // header unticked -- which is exactly what "N of N did not take" means on
  // Fill -- so any period box still disabled after the header tick is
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

  // One entry per student row, holding every time-slot box on it. A sheet can
  // carry two or three period columns, and a student is marked in all of them,
  // so the boxes are collected per row rather than one row per box.
  function readRows(doc) {
    var out = [];
    var byRow = new Map();

    Array.prototype.forEach.call(periodBoxes(doc), function (box) {
      var row = box.closest('tr');
      if (!row) return;

      var entry = byRow.get(row);
      if (!entry) {
        entry = { boxes: [], roll: '', name: '' };
        Array.prototype.forEach.call(row.querySelectorAll('td'), function (cell) {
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

  // ------------------------------------------------------------------ style

  var STYLE = [
    ':host{all:initial;color-scheme:dark}',
    '.app{--bg:#1F1E1D;--surface:#262624;--text:#FAF9F5;--muted:#B0AEA5;',
    '--border:#3D3D3A;--outline:#57564F;--photo:#30302E;--accent:#D97757;',
    '--roll:#E8916F;--absent:#A8472A;--ink:#1F1E1D;',
    'position:fixed;inset:0;z-index:2147483647;background:var(--bg);',
    'color:var(--text);font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;',
    'display:flex;flex-direction:column;overflow:hidden;box-sizing:border-box}',
    '.app *{box-sizing:border-box}',
    '.app [hidden]{display:none !important}',
    '.top{display:flex;justify-content:space-between;align-items:center;',
    'gap:24px;padding:20px 40px;border-bottom:1px solid var(--border)}',
    '.brand{font-family:"Source Serif 4",Georgia,serif;font-size:24px;',
    'font-weight:500}',
    '.count{font-size:15px;color:var(--muted);font-variant-numeric:tabular-nums}',
    '.bar{height:4px;background:var(--border);flex:0 0 auto}',
    '.bar > i{display:block;height:4px;width:0;background:var(--accent);',
    'transition:width .18s ease}',
    '.main{flex:1;display:flex;flex-wrap:wrap;gap:32px;padding:32px;',
    'max-width:1200px;width:100%;margin:0 auto;align-content:flex-start;',
    'min-height:0;overflow:hidden}',
    '.card{background:var(--surface);border:1px solid var(--border);',
    'border-radius:20px;padding:28px}',
    // ---- marking ----
    '.mark{flex:1 1 420px;display:flex;flex-direction:column;',
    'align-items:center;gap:14px;min-height:0}',
    '.photo{width:min(400px,78vw,37vh);aspect-ratio:4/5;border-radius:16px;',
    'background:var(--photo);overflow:hidden;display:flex;',
    'align-items:center;justify-content:center;color:var(--muted);',
    'font-size:15px;position:relative}',
    '.photo img{width:100%;height:100%;object-fit:cover;',
    'object-position:center top;display:none}',
    '.photo.has-photo img{display:block}',
    '.photo.has-photo .ph{display:none}',
    '.roll{font-size:clamp(34px,6vw,44px);color:var(--roll);font-weight:600;',
    'font-variant-numeric:tabular-nums;letter-spacing:.01em;line-height:1.1;',
    'text-align:center}',
    '.name{margin:0;font-size:20px;color:var(--muted);font-weight:400;',
    'text-align:center;line-height:1.35}',
    '.buttons{display:grid;grid-template-columns:1fr 1fr;gap:12px;',
    'width:100%;max-width:420px}',
    'button{font:inherit;cursor:pointer}',
    '.btn{min-height:56px;border-radius:12px;font-weight:600;font-size:17px;',
    'border:0;transition:filter .12s ease}',
    '.btn:hover:not(:disabled){filter:brightness(1.1)}',
    '.btn:disabled{opacity:.45;cursor:default}',
    '.btn.absent{background:var(--absent);color:#FFFFFF}',
    '.btn.present{background:var(--text);color:var(--ink)}',
    '.btn.outline{background:var(--surface);color:var(--text);',
    'border:1px solid var(--outline)}',
    '.btn.light{background:var(--text);color:var(--ink)}',
    '.exit{min-height:44px;padding:0 20px;font-size:17px}',
    // ---- aside ----
    '.side{flex:1 1 380px;display:flex;flex-direction:column;gap:16px;min-height:0}',
    '.side h2{margin:0;font-family:"Source Serif 4",Georgia,serif;',
    'font-weight:500;font-size:26px}',
    '.side-body{flex:1;min-height:120px;border:1px dashed var(--outline);',
    'border-radius:12px;display:flex;align-items:center;',
    'justify-content:center;color:var(--muted);font-size:15px;padding:8px;',
    'overflow:auto}',
    '.side-body.has-list{border-style:solid;border-color:var(--border);',
    'align-items:stretch;justify-content:flex-start}',
    '.absentees{list-style:none;margin:0;padding:0;width:100%}',
    '.absentees li{display:flex;align-items:center;gap:12px;',
    'padding:9px 12px;border-top:1px solid var(--border)}',
    '.absentees li:first-child{border-top:0}',
    '.absentees .r{color:var(--roll);font-weight:600;font-size:22px;',
    'font-variant-numeric:tabular-nums;line-height:1.2;flex:0 0 auto}',
    '.absentees .n{color:var(--muted);font-size:15px;line-height:1.3;',
    'flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;',
    'white-space:nowrap}',
    // A small action on a review row -- marking a student back to present.
    '.mini{flex:0 0 auto;background:var(--surface);color:var(--text);',
    'border:1px solid var(--outline);border-radius:10px;min-height:34px;',
    'padding:0 14px;font:inherit;font-size:14px;font-weight:600;',
    'cursor:pointer}',
    '.mini:hover{filter:brightness(1.12)}',
    // ---- review ----
    '.review-main{max-width:520px;min-height:0;overflow:hidden}',
    '.review{width:100%;display:flex;flex-direction:column;gap:12px;',
    'min-height:0;max-height:100%;padding:22px 24px}',
    '.review h1{margin:0;font-family:"Source Serif 4",Georgia,serif;',
    'font-weight:500;font-size:clamp(20px,2.4vw,24px)}',
    '.review .summary{font-size:14px;color:var(--muted)}',
    '.review-list{border-top:0}',
    '.review-list li{padding:9px 0;border-top:1px solid var(--border)}',
    '.review-list li:first-child{border-top:0}',
    '.review-actions{display:flex;flex-wrap:wrap;gap:12px;',
    'justify-content:flex-end}',
    '.review-actions .btn{padding:0 28px}',
    '.review-actions .btn.light{padding:0 32px}',
    '.search{width:100%;height:40px;padding:0 14px;border-radius:10px;',
    'background:var(--bg);color:var(--text);border:1px solid var(--outline);',
    'font:inherit;font-size:15px;outline:none}',
    '.search::placeholder{color:var(--muted)}',
    '.search:focus{border-color:var(--accent)}',
    '.listbox{flex:1;min-height:0;overflow:auto}',
    '.empty{margin:0;padding:14px 12px;color:var(--muted);font-size:15px}',
    '.result{margin:0;font-size:14px;color:var(--accent);min-height:1.2em}',
    '@media (max-width:720px){.top{padding:14px 20px}.main{padding:20px}',
    '.card{padding:20px}}'
  ].join('');

  // ------------------------------------------------------------------- view

  function render(doc, rows) {
    var host = document.createElement('div');
    host.id = HOST_ID;
    var root = host.attachShadow({ mode: 'open' });

    // The fonts are a request the page's CSP may refuse; the stacks below
    // already name the fallbacks, so a refusal changes the look, not the
    // working. No CSP is touched.
    var link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = FONT_LINK;
    root.appendChild(link);

    var style = document.createElement('style');
    style.textContent = STYLE;
    root.appendChild(style);

    var app = document.createElement('div');
    app.className = 'app';
    app.setAttribute('data-app', '');
    app.innerHTML =
      '<header class="top">' +
      '  <div class="brand">Attendance</div>' +
      '  <div class="count" data-count></div>' +
      '  <button class="btn outline exit" data-exit type="button">Exit</button>' +
      '</header>' +
      '<div class="bar" role="progressbar" aria-label="Students marked">' +
      '  <i data-bar></i></div>' +
      '<main class="main" data-mark>' +
      '  <section class="card mark">' +
      '    <div class="photo" data-photo><span class="ph" data-ph>Student photo</span></div>' +
      '    <div class="roll" data-roll></div>' +
      '    <div class="name" data-name></div>' +
      '    <div class="buttons">' +
      '      <button class="btn absent" data-absent type="button">Absent</button>' +
      '      <button class="btn present" data-present type="button">Present</button>' +
      '    </div>' +
      '  </section>' +
      '  <aside class="card side">' +
      '    <h2 data-absent-count>0 absent</h2>' +
      '    <div class="side-body" data-side-body>' +
      '      <span data-side-empty>Absent students will appear here</span>' +
      '      <ul class="absentees" data-absentees hidden></ul>' +
      '    </div>' +
      '    <button class="btn outline" data-review-open type="button">Fill attendance</button>' +
      '  </aside>' +
      '</main>' +
      '<main class="main review-main" data-review hidden>' +
      '  <section class="card review">' +
      '    <h1>Review before filling</h1>' +
      '    <div class="summary" data-summary-title></div>' +
      '    <input class="search" data-search type="search" autocomplete="off"' +
      '      spellcheck="false" placeholder="Search roll or name">' +
      '    <div class="listbox">' +
      '      <ul class="absentees review-list" data-review-list></ul>' +
      '      <p class="empty" data-list-empty hidden>No match.</p>' +
      '    </div>' +
      '    <p class="result" data-result></p>' +
      '    <div class="review-actions">' +
      '      <button class="btn outline" data-back type="button">Back</button>' +
      '      <button class="btn light" data-fill type="button">Fill attendance</button>' +
      '    </div>' +
      '  </section>' +
      '</main>';

    root.appendChild(app);

    var el = function (selector) { return app.querySelector(selector); };
    var markMain = el('[data-mark]');
    var reviewMain = el('[data-review]');
    var countEl = el('[data-count]');
    var barEl = el('[data-bar]');
    var photoBox = el('[data-photo]');
    var rollEl = el('[data-roll]');
    var nameEl = el('[data-name]');
    var absentCountEl = el('[data-absent-count]');
    var sideBody = el('[data-side-body]');
    var sideEmpty = el('[data-side-empty]');
    var absenteesEl = el('[data-absentees]');
    var summaryEl = el('[data-summary-title]');
    var reviewList = el('[data-review-list]');
    var resultEl = el('[data-result]');
    var fillButton = el('[data-fill]');
    var searchEl = el('[data-search]');
    var listEmpty = el('[data-list-empty]');

    var decisions = {};
    var index = 0;
    var finished = false;
    var reviewAbsent = [];

    function absentRows() {
      return rows.filter(function (row) { return decisions[row.roll] === 'A'; });
    }

    function markedCount() {
      return rows.filter(function (row) {
        return decisions[row.roll] === 'P' || decisions[row.roll] === 'A';
      }).length;
    }

    function paintChrome() {
      var marked = markedCount();
      countEl.textContent = marked + ' of ' + rows.length + ' marked';
      barEl.style.width = (rows.length ? marked / rows.length * 100 : 0) + '%';

      var absent = absentRows();
      absentCountEl.textContent = absent.length + ' absent';
      if (absent.length) {
        sideBody.classList.add('has-list');
        sideEmpty.hidden = true;
        absenteesEl.hidden = false;
        absenteesEl.innerHTML = absent.map(function (row) {
          return '<li><span class="r">' + esc(row.roll) + '</span>' +
            '<span class="n">' + esc(row.name || '') + '</span></li>';
        }).join('');
      } else {
        sideBody.classList.remove('has-list');
        sideEmpty.hidden = false;
        absenteesEl.hidden = true;
        absenteesEl.innerHTML = '';
      }
    }

    function showPhoto(row) {
      // A previous image is replaced, not mutated, so a slow load cannot land on
      // the next student's card.
      var old = photoBox.querySelector('img');
      if (old) old.remove();
      photoBox.classList.remove('has-photo');

      if (!row.roll) return;
      var img = document.createElement('img');
      img.alt = '';
      img.addEventListener('load', function () {
        photoBox.classList.add('has-photo');
      });
      img.addEventListener('error', function () {
        img.remove();
        photoBox.classList.remove('has-photo');
      });
      img.src = PHOTO_BASE + encodeURIComponent(row.roll);
      photoBox.appendChild(img);
    }

    function show(at) {
      index = at;
      finished = false;
      markMain.hidden = false;
      reviewMain.hidden = true;
      var row = rows[at];
      rollEl.textContent = row.roll;
      nameEl.textContent = row.name || '—';
      showPhoto(row);
      paintChrome();
    }

    function answer(kind) {
      decisions[rows[index].roll] = kind;
      paintChrome();
      if (index + 1 < rows.length) return show(index + 1);
      openReview();
    }

    // The absent list is filtered, not rebuilt: typing "058", a full roll, or
    // part of a name narrows what is shown without changing what will be
    // filled. Case does not matter.
    function renderReviewList() {
      var query = (searchEl.value || '').trim().toUpperCase();
      var shown = reviewAbsent.filter(function (row) {
        if (!query) return true;
        return row.roll.toUpperCase().indexOf(query) !== -1 ||
          (row.name || '').toUpperCase().indexOf(query) !== -1;
      });

      reviewList.innerHTML = shown.map(function (row) {
        return '<li><span class="r">' + esc(row.roll) + '</span>' +
          '<span class="n" title="' + esc(row.name || '') + '">' +
          esc(row.name || '') + '</span>' +
          '<button class="mini" type="button" data-present-roll="' +
          esc(row.roll) + '">Present</button></li>';
      }).join('');
      reviewList.hidden = shown.length === 0;
      // Two different empties: nothing absent at all, or nothing matching the
      // search.
      if (!reviewAbsent.length) {
        listEmpty.textContent = 'Nobody absent.';
        listEmpty.hidden = false;
      } else {
        listEmpty.textContent = 'No match.';
        listEmpty.hidden = shown.length > 0;
      }
    }

    // Re-read the decisions into the review. Marking a student present on the
    // review leaves them off the absent list and into the present count.
    function refreshReview() {
      reviewAbsent = absentRows();
      var present = rows.length - reviewAbsent.length;
      summaryEl.textContent = present + ' present · ' +
        reviewAbsent.length + ' absent';
      renderReviewList();
    }

    function openReview() {
      finished = true;
      markMain.hidden = true;
      reviewMain.hidden = false;
      paintChrome();

      reviewAbsent = absentRows();
      searchEl.value = '';
      refreshReview();

      resultEl.textContent = '';
      resultEl.classList.remove('ok');
      fillButton.disabled = false;
      fillButton.textContent = 'Fill attendance';
    }

    function setBox(docRef, box, want) {
      if (box.checked === want) return;
      safeClick(box);
      if (box.checked !== want) {
        box.checked = want;
        try {
          box.dispatchEvent(new (docRef.defaultView || window)
            .Event('change', { bubbles: true }));
        } catch (error) { /* a page that ignores change is fine */ }
      }
    }

    function fill() {
      enablePeriods(doc);

      var mode = readMode(doc);
      var wrong = 0;
      var decided = 0;
      var boxTotal = 0;
      rows.forEach(function (row) {
        var decision = decisions[row.roll];
        if (!decision) return;
        decided += 1;
        // Absentees mode ticks the absentees; Presentees mode ticks the
        // presentees. Every time-slot box on the row is written.
        var want = (mode === 'A') ? (decision === 'A') : (decision === 'P');
        row.boxes.forEach(function (box) {
          boxTotal += 1;
          setBox(doc, box, want);
          if (box.disabled || box.checked !== want) wrong += 1;
        });
      });

      if (wrong) {
        resultEl.textContent = wrong + ' of ' + boxTotal +
          ' boxes did not take. Press Fill again.';
        resultEl.classList.remove('ok');
        return;
      }

      var absent = absentRows().length;
      resultEl.textContent = 'Filled ' + decided + ' students — ' +
        (decided - absent) + ' present, ' + absent + ' absent, in ' +
        (mode === 'A' ? 'Absentees' : 'Presentees') +
        ' mode. Press Save Attendance on the sheet to keep it.';
      resultEl.classList.add('ok');
      fillButton.disabled = true;
      fillButton.textContent = 'Filled';
      // Done: close the overlay so the sheet is in front of the lecturer
      // straight away. The brief beat lets the confirmation be seen.
      setTimeout(close, 700);
    }

    function close() {
      document.removeEventListener('keydown', onKey, true);
      host.remove();
    }

    function onKey(event) {
      if (event.key === 'Escape') { event.preventDefault(); return close(); }
      // Never answer while the search box has the caret: "a" and "p" are
      // letters someone types into it.
      var node = event.target;
      if (node && (node.tagName === 'INPUT' || node.tagName === 'TEXTAREA')) return;
      if (markMain.hidden) return;
      if (event.key === 'a' || event.key === 'A') {
        event.preventDefault(); answer('A');
      } else if (event.key === 'p' || event.key === 'P') {
        event.preventDefault(); answer('P');
      }
    }

    searchEl.addEventListener('input', renderReviewList);

    root.addEventListener('click', function (event) {
      var target = event.target;
      if (!target || !target.closest) return;
      if (target.closest('[data-exit]')) return close();
      if (target.closest('[data-absent]')) return answer('A');
      if (target.closest('[data-present]')) return answer('P');
      // Put an absentee back to present, straight from the review.
      var presentBtn = target.closest('[data-present-roll]');
      if (presentBtn) {
        decisions[presentBtn.getAttribute('data-present-roll')] = 'P';
        refreshReview();
        return;
      }
      if (target.closest('[data-review-open]')) return openReview();
      if (target.closest('[data-back]')) return show(Math.max(0, index));
      if (target.closest('[data-fill]')) return fill();
    });

    document.addEventListener('keydown', onKey, true);
    document.documentElement.appendChild(host);
    show(0);
  }

  // ------------------------------------------------------------------- boot

  var doc = rosterDoc();
  if (!doc) {
    alert('Open a class attendance sheet first, then start the helper.');
    return;
  }

  var rows = readRows(doc);
  if (!rows.length) {
    alert('No students with a readable roll number on this sheet.');
    return;
  }

  render(doc, rows);
}());