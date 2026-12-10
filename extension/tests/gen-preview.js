// Renders helper.js in jsdom and writes the shadow content out as a standalone
// page, so the real CSS can be screenshotted with headless Chrome.
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'helper.js'), 'utf8');
const ROSTER = fs.readFileSync(
  path.join(__dirname, 'fixtures', 'facultyattendance.html'), 'utf8');
const SHELL = `<!DOCTYPE html><html><head></head><body>
<iframe id="capIframeId" src="about:blank"></iframe></body></html>`;

const OUT = process.argv[2] || __dirname;

function build() {
  const dom = new JSDOM(SHELL, {
    runScripts: 'dangerously',
    url: 'https://info.aec.edu.in/attendance/main.aspx',
  });
  const { window } = dom;
  const frame = window.document.getElementById('capIframeId');
  frame.contentDocument.open();
  frame.contentDocument.write(ROSTER);
  frame.contentDocument.close();
  const script = window.document.createElement('script');
  script.textContent = SRC;
  window.document.head.appendChild(script);
  return { window, root: window.document.getElementById('au-helper-host').shadowRoot };
}

function click(window, root, selector) {
  root.querySelector(selector)
    .dispatchEvent(new window.Event('click', { bubbles: true }));
}

function extract(root) {
  const style = root.querySelector('style').textContent
    .replace(':host{all:initial;color-scheme:dark}', ':root{color-scheme:dark}');
  const app = root.querySelector('.app').outerHTML;
  return '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">' +
    '<style>html,body{margin:0;background:#1F1E1D}' + style +
    '</style></head><body>' + app + '</body></html>';
}

// Marking, two answered: the aside shows one absentee.
{
  const { window, root } = build();
  click(window, root, '[data-present]');
  click(window, root, '[data-absent]');
  fs.writeFileSync(path.join(OUT, 'preview-marking.html'), extract(root));
}

// Review, everything answered.
{
  const { window, root } = build();
  ['P', 'A', 'P', 'A', 'P', 'P', 'P', 'P'].forEach(function (kind) {
    click(window, root, kind === 'A' ? '[data-absent]' : '[data-present]');
  });
  fs.writeFileSync(path.join(OUT, 'preview-review.html'), extract(root));
}

console.log('wrote preview-marking.html and preview-review.html to ' + OUT);