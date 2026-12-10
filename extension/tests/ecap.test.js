// Runs the extension's page code against a saved copy of the real ECAP sheet.
//
//   node ecap.test.js
//
// Needs jsdom (npm install). Two things are checked:
//
//   * inspect.js reaches into the same-origin roster frame, which the shell
//     page does not contain -- the fix that made the college's sheet legible.
//   * ecap.js reads the roster and fills it per the sheet's mode, touching only
//     the attendance boxes.
//
// The fixture is the roster frame from a live facultyattendance.aspx; the shell
// around it (main.aspx) is built here.

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const EXT = path.join(__dirname, '..');
const SRC = {
  inspect: fs.readFileSync(path.join(EXT, 'inspect.js'), 'utf8'),
  ecap: fs.readFileSync(path.join(EXT, 'ecap.js'), 'utf8'),
};
const ROSTER = fs.readFileSync(
  path.join(__dirname, 'fixtures', 'facultyattendance.html'), 'utf8');

const SHELL = `<!DOCTYPE html><html><head><title>ADITYA UNIVERSITY</title></head>
<body>
  <input type="checkbox" id="toggleButton" checked>
  <img src="title_head.jpg" id="imgHead">
  <iframe id="capIframeId" name="capIframe" src="about:blank" width="100%" height="691"></iframe>
</body></html>`;

let failures = 0;
function check(name, ok, extra) {
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (extra ? '  ' + extra : ''));
  if (!ok) failures++;
}

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// Build the shell + roster frame. `mode` flips the radtype radio to 'P' for the
// Presentees run; `permissionRolls` is what the background is stubbed to answer.
function page(mode, permissionRolls) {
  const dom = new JSDOM(SHELL, {
    runScripts: 'dangerously',
    url: 'https://info.aec.edu.in/attendance/main.aspx',
  });
  const { window } = dom;

  const frame = window.document.getElementById('capIframeId');
  let html = ROSTER;
  if (mode === 'P') html = html.replace('value="P"', 'value="P" checked="checked"')
                               .replace('value="A" checked="checked"', 'value="A"');
  frame.contentDocument.open();
  frame.contentDocument.write(html);
  frame.contentDocument.close();

  // The real sheet only enables the period column once its header box is ticked.
  // Reproduce that here, so a mark that forgets the header fails in the suite
  // rather than in a lecture.
  const rosterDoc = frame.contentDocument;
  const header = rosterDoc.querySelector(
    'table input[type="checkbox"]:not([data-name])');
  if (header) {
    header.addEventListener('click', function () {
      rosterDoc.querySelectorAll('input[data-name="student_period"]')
        .forEach(function (box) { box.disabled = !header.checked; });
    });
  }

  window.chrome = {
    runtime: {
      lastError: null,
      sendMessage: function (msg, cb) { cb({ rolls: permissionRolls || [] }); },
    },
  };
  return { window, frame };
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

async function inspectSection() {
  console.log('# inspect.js -- reaching the roster frame');
  const { window, frame } = page('A', []);
  const script = window.document.createElement('script');
  script.textContent = SRC.inspect;
  window.document.head.appendChild(script);

  const analyse = window.__auInspect;
  check('inspect: exposed', typeof analyse === 'function');

  const top = analyse(window.document);
  check('inspect: shell has only its toggle', top.controls.checkbox === 1,
    JSON.stringify(top.controls));

  const inner = analyse(frame.contentDocument);
  check('inspect: roster frame has 8 rolls', inner.rows.withRoll === 8,
    'withRoll=' + inner.rows.withRoll);
  check('inspect: 2 radtype radios', inner.controls.radio === 2,
    JSON.stringify(inner.controls));
  check('inspect: roll format matched',
    inner.rollNumbers.pattern === '25B11CS003 (session-batch-dept-number)',
    inner.rollNumbers.pattern);
  check('inspect: names the frame', inner.frame === 'capIframeId', inner.frame);
}

async function ecapSection() {
  console.log('\n# ecap.js -- filling the sheet');

  // Presentees mode: everyone but the permission holders is ticked.
  {
    const { window, frame } = page('P', ['25B11CS113', '25B11CS596']);
    const script = window.document.createElement('script');
    script.textContent = SRC.ecap;
    window.document.head.appendChild(script);
    await wait(20);

    const panel = window.document.getElementById('au-assistant-panel');
    check('P: panel built in the top document', !!panel);
    if (panel) {
      check('P: panel sits before the sheet',
        panel.nextElementSibling && panel.nextElementSibling.id === 'capIframeId');
      panel.querySelector('[data-au-fill]')
        .dispatchEvent(new window.Event('click', { bubbles: true }));
      await wait(10);
      const state = tickedByRoll(frame);
      check('P: permission holder ticked', state['25B11CS113'] === true);
      check('P: non-permission left unticked', state['25B11CS334'] === false);
      check('P: exactly 2 ticked',
        Object.values(state).filter(Boolean).length === 2);
    }
  }

  // Absentees mode: only the permission holders are ticked.
  {
    const { window, frame } = page('A', ['25B11CS113', '25B11CS596']);
    const script = window.document.createElement('script');
    script.textContent = SRC.ecap;
    window.document.head.appendChild(script);
    await wait(20);

    const panel = window.document.getElementById('au-assistant-panel');
    check('A: panel built', !!panel);
    if (panel) {
      const lede = panel.querySelector('[data-au-lede]').textContent.replace(/\s+/g, ' ');
      check('A: lede counts 2 of 8', /2\b.*8 students/.test(lede), lede.trim());
      panel.querySelector('[data-au-fill]')
        .dispatchEvent(new window.Event('click', { bubbles: true }));
      await wait(10);
      const state = tickedByRoll(frame);
      check('A: permission holder unticked', state['25B11CS113'] === false);
      check('A: non-permission left unticked', state['25B11CS334'] === false);
      check('A: nothing ticked',
        Object.values(state).filter(Boolean).length === 0);
      check('A: the period header box is ticked',
        frame.contentDocument.querySelector(
          'table input[type="checkbox"]:not([data-name])').checked === true);
      check('A: the period boxes are enabled',
        Array.from(frame.contentDocument
          .querySelectorAll('input[data-name="student_period"]'))
          .every((b) => b.disabled === false));
      check('A: the row-selection boxes are left alone',
        Array.from(frame.contentDocument
          .querySelectorAll('input[data-name="student"]'))
          .every((b) => b.checked === true));
    }
  }

  // Nobody on permission: the button stays disabled.
  {
    const { window } = page('A', []);
    const script = window.document.createElement('script');
    script.textContent = SRC.ecap;
    window.document.head.appendChild(script);
    await wait(20);
    const panel = window.document.getElementById('au-assistant-panel');
    check('empty: button disabled',
      !!panel && panel.querySelector('[data-au-fill]').disabled);
    const outcome = panel.querySelector('[data-au-outcome]').textContent;
    check('empty: says nobody in the portal has a permission',
      /Nobody in your portal classes/.test(outcome), outcome.trim());
  }

  // The portal has permissions, but none of them are on this sheet.
  {
    const { window } = page('A', ['99B99XX999']);
    const script = window.document.createElement('script');
    script.textContent = SRC.ecap;
    window.document.head.appendChild(script);
    await wait(20);
    const panel = window.document.getElementById('au-assistant-panel');
    const outcome = panel.querySelector('[data-au-outcome]').textContent;
    check('mismatch: says the permissions are elsewhere',
      /none of them are on this sheet/.test(outcome), outcome.trim());
    check('mismatch: button still disabled',
      panel.querySelector('[data-au-fill]').disabled);
  }

  // Switching the sheet's mode after marking re-marks, with no reload.
  {
    const { window, frame } = page('A', ['25B11CS113', '25B11CS596']);
    const script = window.document.createElement('script');
    script.textContent = SRC.ecap;
    window.document.head.appendChild(script);
    await wait(20);
    const panel = window.document.getElementById('au-assistant-panel');
    panel.querySelector('[data-au-fill]')
      .dispatchEvent(new window.Event('click', { bubbles: true }));
    await wait(10);

    let state = tickedByRoll(frame);
    check('switch: after A-mark, permission holder unticked',
      state['25B11CS113'] === false);

    // Flip the sheet to Presentees, the way a click on the radio would.
    const doc = frame.contentDocument;
    doc.getElementById('radabsent').checked = false;
    const present = doc.getElementById('radpresent');
    present.checked = true;
    present.dispatchEvent(new frame.contentWindow.Event('change', { bubbles: true }));
    await wait(90);

    state = tickedByRoll(frame);
    check('switch: permission holder ticked after flip',
      state['25B11CS113'] === true);
    check('switch: non-permission left unticked after flip',
      state['25B11CS334'] === false);
    check('switch: exactly 2 ticked after flip',
      Object.values(state).filter(Boolean).length === 2);
    check('switch: header label updated',
      /Presentees/.test(panel.querySelector('[data-au-mode]').textContent));
  }

  // Retry is offered after a mark, and re-applies when the sheet moved a box.
  {
    const { window, frame } = page('P', ['25B11CS113', '25B11CS596']);
    const script = window.document.createElement('script');
    script.textContent = SRC.ecap;
    window.document.head.appendChild(script);
    await wait(20);

    const panel = window.document.getElementById('au-assistant-panel');
    const fill = panel.querySelector('[data-au-fill]');
    const retry = panel.querySelector('[data-au-retry]');
    check('retry: hidden before anything is marked', retry.hidden === true);

    fill.dispatchEvent(new window.Event('click', { bubbles: true }));
    await wait(20);
    check('retry: shown after marking', retry.hidden === false);
    check('retry: primary reads Marked and is disabled',
      fill.disabled && /Marked/.test(fill.textContent));

    // The sheet's own handler moves one box back out from under the panel.
    const boxes = frame.contentDocument
      .querySelectorAll('input[data-name="student_period"]');
    boxes[0].checked = false;
    check('retry: a box was moved back', boxes[0].checked === false);

    retry.dispatchEvent(new window.Event('click', { bubbles: true }));
    await wait(20);
    check('retry: the box is corrected', boxes[0].checked === true);
    const state = tickedByRoll(frame);
    check('retry: exactly 2 ticked again',
      Object.values(state).filter(Boolean).length === 2);
  }
}

(async function () {
  await inspectSection();
  await ecapSection();
  console.log('\n' + (failures ? failures + ' FAILURE(S)' : 'ALL PASSED'));
  process.exit(failures ? 1 : 0);
})();
