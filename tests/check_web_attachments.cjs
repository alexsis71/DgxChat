// Real Chromium layout: history/live attachments stay below a long answer at phone and desktop widths.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const root = path.join(__dirname, '..', 'web');
  const source = fs.readFileSync(path.join(root, 'app.js'), 'utf8').replace(/\r\n/g, '\n');
  assert.ok(source.includes('  init();\n})();'));
  const instrumented = source.replace('  init();\n})();',
    '  window.attachmentTest = {renderMessage, liveBubble, setPicture, stopLive};\n})();');
  const server = http.createServer((req, res) => {
    if (req.url === '/app.js') { res.setHeader('Content-Type', 'text/javascript; charset=utf-8'); return res.end(instrumented); }
    const file = req.url === '/style.css' ? 'style.css' : 'index.html';
    res.setHeader('Content-Type', file.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(fs.readFileSync(path.join(root, file)));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let browser;
  try {
    browser = await chromium.launch({ channel: 'msedge', headless: true });
    for (const width of [390, 1100]) {
      const page = await browser.newPage({ viewport: { width, height: 844 } });
      await page.goto(`http://127.0.0.1:${server.address().port}/`);
      const result = await page.evaluate(() => {
        const api = window.attachmentTest;
        const image = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100" fill="teal"/></svg>');
        const text = ('Подробный ответ и пояснения.\n\n').repeat(50) + '\n```python\n' + 'print(42)\n'.repeat(30) + '```';
        const history = api.renderMessage({ role: 'assistant', content: text, images: [image],
          files: [{ id: 1, name: 'result.csv', size: 42 }], pdfName: 'report.pdf', pdfB64: 'eA==' });
        const live = api.liveBubble('');
        live.think('Длинное рассуждение.\n'.repeat(50));
        live.content = text;
        live.paint();
        live.b.think.open = true;
        api.setPicture(live.b, image, false);
        api.stopLive(live);
        const after = b => b.attachments.getBoundingClientRect().top >= b.body.getBoundingClientRect().bottom - 1;
        return { history: after(history), live: after(live.b),
          fileButtons: history.attachments.querySelectorAll('.fchip').length,
          paperclip: document.querySelector('#btnAttach use').getAttribute('href'),
          attachLabel: document.getElementById('btnAttach').getAttribute('aria-label') };
      });
      assert.equal(result.history, true, 'history attachments must follow all text/code');
      assert.equal(result.live, true, 'live picture must follow reasoning and answer');
      assert.equal(result.fileButtons, 2);
      assert.equal(result.paperclip, '#i-clip');
      assert.match(result.attachLabel, /Прикрепить/);
      console.log(`PASS ${width}px: history, live, file buttons, paperclip`);
      await page.close();
    }
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
