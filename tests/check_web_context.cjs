// Предупреждение о лимите контекста, отметка о сжатии и пункт меню /compact в веб-клиенте.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const { test } = require('node:test');
const { chromium } = require('playwright');

const web = path.join(__dirname, '..', 'web');

async function app(t) {
  const sources = new Map(await Promise.all(['index.html', 'style.css', 'app.js'].map(async f =>
    [f, await fs.readFile(path.join(web, f))])));
  const server = http.createServer((req, res) => {
    const file = { '/': 'index.html', '/style.css': 'style.css', '/app.js': 'app.js' }[new URL(req.url, 'http://x').pathname];
    if (!file) return res.writeHead(404).end();
    res.writeHead(200, { 'Content-Type': { 'index.html': 'text/html', 'style.css': 'text/css', 'app.js': 'text/javascript' }[file] + '; charset=utf-8' }).end(sources.get(file));
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  t.after(() => new Promise(r => server.close(r)));
  const url = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch({ channel: 'msedge' });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const requests = [];
  let rows = [];
  await context.route('**/llm/**', async route => {
    const req = route.request();
    const p = new URL(req.url()).pathname.replace(/^\/llm(?:\/sandbox)?/, '');
    const fulfill = (json, status = 200) => route.fulfill({ json, status });
    if (p === '/v1/model-switch') return fulfill({ models: [{ id: 'flash', name: 'Qwen Flash Next' }], status: 'ready', active_model: 'flash' });
    if (p === '/shared/settings/system-prompt') return fulfill({ text: '', revision: 1 });
    if (p === '/shared/chats' && req.method() === 'POST') return fulfill({ id: 1, title: 'ctx', updated_at: Math.floor(Date.now() / 1000) });
    if (p === '/shared/chats') return fulfill({ chats: [] });
    if (/^\/shared\/chats\/\d+\/messages$/.test(p)) return fulfill({ messages: rows });
    if (/^\/shared\/chats\/\d+\/job$/.test(p)) return fulfill({ job_id: '' });
    if (/^\/shared\/chats\/\d+$/.test(p)) return fulfill({ id: 1, title: 'ctx' });
    if (p === '/shared/jobs' && req.method() === 'POST') {
      const body = req.postDataJSON();
      requests.push(body);
      rows = [{ role: 1, content: body.text, seq: 1 }, { role: 2, content: 'Готово.', seq: 2 }];
      return fulfill({ job_id: 'job-' + requests.length });
    }
    if (/^\/shared\/jobs\/[^/]+\/events$/.test(p)) {
      return fulfill({ events: [
        { t: 'context', used: 8500, limit: 10000 },
        { t: 'compacted', through_seq: 10 },
        { t: 'delta', text: 'Готово.' },
        { t: 'done', state: 'complete', text: 'Готово.', stats: {} },
      ], next: 4, elapsed_ms: 100, done: true });
    }
    return fulfill({ error: 'unexpected ' + p }, 404);
  });
  await page.goto(url + '/');
  await page.waitForFunction(() => document.getElementById('activeModel').textContent === 'Qwen Flash Next');
  return { page, errors, requests };
}

test('context warning, compaction notice and /compact menu item', async t => {
  const { page, errors, requests } = await app(t);
  await page.locator('#input').fill('проверка контекста');
  await page.locator('#btnSend').click();
  await page.locator('#contextWarn').waitFor();
  assert.match(await page.locator('#contextWarn').textContent(), /85%/);
  assert.match(await page.locator('#contextWarn').textContent(), /8[\s ]500|8500/);
  await page.getByText('Готово.').waitFor();
  assert.equal(await page.locator('#contextWarn').isVisible(), true, 'предупреждение сохраняется после ответа');

  await page.locator('#toolsMenu summary').click();
  await page.getByRole('button', { name: 'Сжать историю (/compact)' }).click();
  assert.equal(await page.locator('#input').inputValue(), '/compact');
  await page.locator('#btnSend').click();
  await page.getByText('Готово.').last().waitFor();
  assert.equal(requests[1].text, '/compact');

  await page.locator('#btnNew').click();
  assert.equal(await page.locator('#contextWarn').isHidden(), true, 'новый чат сбрасывает предупреждение');
  assert.deepEqual(errors, []);
  console.log('PASS context UI: warning, /compact menu, reset');
});
