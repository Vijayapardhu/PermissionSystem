// Drives helper.js against the saved sheet: walk the class, mark present/absent,
// review, then fill and check the table in both modes.
//
//   node helper.test.js
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'helper.js'), 'utf8');
const ROSTER = fs.readFileSync(
  path.join(__dirname, 'fixtures', 'facultyattendance.html'), 'utf8');

const SHELL = `<!DOCTYPE html><html><head><title>ADITYA UNIVERSITY</title></head>
<body>
  <iframe id="capIframeId" name="capIframe" src="about:blank"></iframe>
</body></html>`;

let failures = 0;
function check(name, ok, extra) {
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (extra ? '  ' + extra : ''));
  if (!ok) failures++;
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

function page(mode, rosterHtml, wireHeader) {
  const dom = new JSDOM(SHELL, {
    runScripts: 'dangerously',
    url: 'https://info.aec.edu.in/attendance/main.aspx',
  });
  const { window } = dom;
  const frame = window.document.getElementById('capIframeId');
  let html = rosterHtml || ROSTER;
  if (mode === 'P') {
    html = html.replace('value="P"', 'value="P" checked="checked"')
               .replace('value="A" checked="checked"', 'value="A"');
  }
  frame.contentDocument.open();
  frame.contentDocument.write(html);
  frame.contentDocument.close();

  if (wireHeader !== false) {
    const rosterDoc = frame.contentDocument;
    const header = rosterDoc.querySelector(
      'table input[type="checkbox"]:not([data-name])');
    if (header) {
      header.addEventListener('click', function () {
        rosterDoc.querySelectorAll('input[data-name="student_period"]')
          .forEach(function (box) { box.disabled = !header.checked; });
      });
    }
  }
  return { window, frame };
}

// Two time-slot columns: duplicate the period header and every row's period
// cell. Nothing here wires the header up, so enabling the columns is left to
// the panel's own fallback -- the case that produced "N of N did not take".
function withTwoPeriods(html) {
  html = html.replace(
    /(<td align="center"><b>03:00 PM-03:50 PM<\/b><br>\s*<input type="checkbox"><\/td>)/,
    '$1<td align="center"><b>04:00 PM-04:50 PM</b><br><input type="checkbox"></td>');
  return html.replace(
    /<td align="center"><input type="checkbox" data-name="student_period" data-info="(\d+)\|6\|15:00:00\|15:50:00" disabled="disabled"><\/td>/g,
    '<td align="center"><input type="checkbox" data-name="student_period" data-info="$1|6|15:00:00|15:50:00" disabled="disabled"></td>' +
    '<td align="center"><input type="checkbox" data-name="student_period" data-info="$1|7|16:00:00|16:50:00" disabled="disabled"></td>');
}

function start(window) {
  const script = window.document.createElement('script');
  script.textContent = SRC;
  window.document.head.appendChild(script);
  const host = window.document.getElementById('au-helper-host');
  return host && host.shadowRoot ? host.shadowRoot : null;
}

function click(window, root, selector) {
  root.querySelector(selector)
    .dispatchEvent(new window.Event('click', { bubbles: true }));
}

function text(root, selector) {
  const node = root.querySelector(selector);
  return node ? node.textContent.replace(/\s+/g, ' ').trim() : '';
}

function tickedByRoll(frame) {
  const out = {};
  frame.contentDocument.querySelectorAll('input[data-name="student_period"]')
    .forEach((box) => {
      const roll = box.closest('tr').querySelectorAll('td')[2].textContent.trim();
      out[roll] = box.checked;
    });
  return out;
}

function answerSequence(window, root, sequence) {
  sequence.forEach((kind) => {
    click(window, root, kind === 'A' ? '[data-absent]' : '[data-present]');
  });
}

async function run() {
  // ---- walk, mark two absent, review, fill in Absentees mode --------------
  {
    const { window, frame } = page('A');
    const root = start(window);
    check('helper: overlay opened', !!root);

    check('helper: first student shown',
      text(root, '[data-roll]') === '25B11CS113', text(root, '[data-roll]'));
    check('helper: counter starts at 0 of 8',
      text(root, '[data-count]') === '0 of 8 marked', text(root, '[data-count]'));
    check('helper: photo url for the first roll',
      (root.querySelector('[data-photo] img') || {}).src ===
        'https://backend.digitalservices.adityauniversity.in/api/proxy/student-photo/25B11CS113',
      (root.querySelector('[data-photo] img') || {}).src);
    check('helper: name is shown',
      /BODDAPATI/.test(text(root, '[data-name]')));

    // One present, then one absent: the live aside should follow.
    click(window, root, '[data-present]');
    check('helper: counter follows the walk',
      text(root, '[data-count]') === '1 of 8 marked', text(root, '[data-count]'));
    click(window, root, '[data-absent]');
    check('helper: aside counts 1 absent',
      text(root, '[data-absent-count]') === '1 absent',
      text(root, '[data-absent-count]'));
    check('helper: aside lists the absentee',
      root.querySelectorAll('[data-absentees] li').length === 1);

    answerSequence(window, root, ['P', 'A', 'P', 'P', 'P', 'P']);
    await wait(10);

    check('helper: marking screen hidden at the end',
      root.querySelector('[data-mark]').hidden === true);
    check('helper: review screen shown',
      root.querySelector('[data-review]').hidden === false);
    check('helper: review counts 2 absent',
      /2 absent/.test(text(root, '[data-summary-title]')),
      text(root, '[data-summary-title]'));
    const listed = Array.from(root.querySelectorAll('[data-review-list] li'))
      .map((li) => li.textContent.replace(/\s+/g, ' ').trim());
    check('helper: review lists exactly the two absentees',
      listed.length === 2 && /25B11CS334/.test(listed[0]) &&
        /25B11CS596/.test(listed[1]), JSON.stringify(listed));
    check('helper: progress is 100%',
      root.querySelector('[data-bar]').style.width === '100%');

    // Search narrows the list by roll or name, partial or full.
    const search = root.querySelector('[data-search]');
    const setSearch = (value) => {
      search.value = value;
      search.dispatchEvent(new window.Event('input', { bubbles: true }));
    };
    setSearch('596');
    check('search: a partial roll finds the row',
      root.querySelectorAll('[data-review-list] li').length === 1,
      String(root.querySelectorAll('[data-review-list] li').length));
    setSearch('25b11cs334');
    check('search: a full roll matches regardless of case',
      root.querySelectorAll('[data-review-list] li').length === 1);
    setSearch('divya');
    check('search: a name fragment finds the row',
      root.querySelectorAll('[data-review-list] li').length === 1);
    setSearch('zzz');
    check('search: no match shows the empty line',
      root.querySelector('[data-list-empty]').hidden === false);
    setSearch('');
    check('search: clearing shows every absentee',
      root.querySelectorAll('[data-review-list] li').length === 2);

    // Back returns to the marking screen.
    click(window, root, '[data-back]');
    check('helper: back returns to marking',
      root.querySelector('[data-mark]').hidden === false);
    click(window, root, '[data-review-open]');
    check('helper: the aside Fill opens the review',
      root.querySelector('[data-review]').hidden === false);

    click(window, root, '[data-fill]');
    await wait(10);

    const state = tickedByRoll(frame);
    check('A fill: absent 334 ticked', state['25B11CS334'] === true);
    check('A fill: absent 596 ticked', state['25B11CS596'] === true);
    check('A fill: present 113 unticked', state['25B11CS113'] === false);
    check('A fill: exactly the 2 absentees ticked',
      Object.values(state).filter(Boolean).length === 2);
    check('A fill: period header ticked',
      frame.contentDocument.querySelector(
        'table input[type="checkbox"]:not([data-name])').checked === true);
    check('A fill: reports it filled',
      /Filled 8 students/.test(text(root, '[data-result]')),
      text(root, '[data-result]'));
    check('A fill: fill button disabled after',
      root.querySelector('[data-fill]').disabled === true);

    await wait(800);
    check('A fill: overlay closed after filling',
      window.document.getElementById('au-helper-host') === null);
  }

  // ---- same walk, fill in Presentees mode ---------------------------------
  {
    const { window, frame } = page('P');
    const root = start(window);
    answerSequence(window, root, ['P', 'A', 'P', 'A', 'P', 'P', 'P', 'P']);
    await wait(10);
    click(window, root, '[data-fill]');
    await wait(10);

    const state = tickedByRoll(frame);
    check('P fill: absent 334 unticked', state['25B11CS334'] === false);
    check('P fill: present 113 ticked', state['25B11CS113'] === true);
    check('P fill: exactly 6 present ticked',
      Object.values(state).filter(Boolean).length === 6);
  }

  // ---- all present --------------------------------------------------------
  {
    const { window } = page('A');
    const root = start(window);
    answerSequence(window, root, ['P', 'P', 'P', 'P', 'P', 'P', 'P', 'P']);
    await wait(10);
    check('all present: review says 0 absent',
      /0 absent/.test(text(root, '[data-summary-title]')),
      text(root, '[data-summary-title]'));
    check('all present: review list hidden',
      root.querySelector('[data-review-list]').hidden === true);
    check('all present: count reads 8 of 8',
      text(root, '[data-count]') === '8 of 8 marked', text(root, '[data-count]'));
  }

  // ---- marking an absentee present, on the review itself ------------------
  {
    const { window, frame } = page('A');
    const root = start(window);
    answerSequence(window, root, ['P', 'A', 'P', 'A', 'P', 'P', 'P', 'P']);
    await wait(10);
    check('review present: two absentees listed',
      root.querySelectorAll('[data-review-list] li').length === 2);
    check('review present: every row offers Present',
      root.querySelectorAll('[data-present-roll]').length === 2);
    check('review present: summary says 2 absent',
      /2 absent/.test(text(root, '[data-summary-title]')),
      text(root, '[data-summary-title]'));

    // Put the first absentee back to present.
    root.querySelector('[data-present-roll]')
      .dispatchEvent(new window.Event('click', { bubbles: true }));
    check('review present: the row left the list',
      root.querySelectorAll('[data-review-list] li').length === 1);
    check('review present: summary now says 1 absent',
      /1 absent/.test(text(root, '[data-summary-title]')),
      text(root, '[data-summary-title]'));

    click(window, root, '[data-fill]');
    await wait(10);
    const state = tickedByRoll(frame);
    check('review present: only the one still absent is ticked',
      Object.values(state).filter(Boolean).length === 1, JSON.stringify(state));
    check('review present: the flipped student is not an absentee',
      state['25B11CS334'] === false, JSON.stringify(state));
    check('review present: the other one still is',
      state['25B11CS596'] === true, JSON.stringify(state));
  }

  // ---- two time-slot columns, with no header wiring (the real failure) ----
  // Nothing enables the columns, so only the panel's own fallback can make the
  // marks land. This is the "N of N did not take" case.
  {
    const { window, frame } = page('A', withTwoPeriods(ROSTER), false);
    const root = start(window);
    answerSequence(window, root, ['P', 'A', 'P', 'A', 'P', 'P', 'P', 'P']);
    await wait(10);
    check('two slots: the walk finished at 8 of 8',
      text(root, '[data-count]') === '8 of 8 marked', text(root, '[data-count]'));

    click(window, root, '[data-fill]');
    await wait(10);

    const boxes = Array.from(frame.contentDocument
      .querySelectorAll('input[data-name="student_period"]'));
    check('two slots: 16 period boxes', boxes.length === 16, String(boxes.length));
    check('two slots: every header ticked',
      Array.from(frame.contentDocument.querySelectorAll(
        'table input[type="checkbox"]:not([data-name])'))
        .every((h) => h.checked === true));
    check('two slots: no box left disabled',
      boxes.every((b) => b.disabled === false));
    check('two slots: exactly 4 ticked (2 absent x 2 slots)',
      boxes.filter((b) => b.checked).length === 4,
      String(boxes.filter((b) => b.checked).length));

    const perRoll = {};
    boxes.forEach((box) => {
      const roll = box.closest('tr').querySelectorAll('td')[2].textContent.trim();
      (perRoll[roll] = perRoll[roll] || []).push(box.checked);
    });
    check('two slots: 334 ticked in both',
      JSON.stringify(perRoll['25B11CS334']) === '[true,true]',
      JSON.stringify(perRoll['25B11CS334']));
    check('two slots: 113 clear in both',
      JSON.stringify(perRoll['25B11CS113']) === '[false,false]',
      JSON.stringify(perRoll['25B11CS113']));
    check('two slots: reports what it filled',
      /Filled 8 students/.test(text(root, '[data-result]')),
      text(root, '[data-result]'));
  }

  console.log('\n' + (failures ? failures + ' FAILURE(S)' : 'ALL PASSED'));
  process.exit(failures ? 1 : 0);
}

run();