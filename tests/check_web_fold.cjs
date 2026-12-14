// Большие листинги и вывод свёрнуты по умолчанию и открываются как рассуждения; малые блоки видны сразу.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const { test } = require('node:test');
const { chromium } = require('playwright');

const web = path.join(__dirname, '..', 'web');
const longCode = Array.from({ length: 40 }, (_, i) => `line_${i} = ${i}`).join('\n');
const longOutput = Array.from({ length: 30 }, (_, i) => `output row ${i}`).join('\n');
const answer = ['# Ответ', '', '```python', longCode, '```', '', 'Короткий пример:', '', '```js', 'let a = 1;', 'let b = 2;', '```', '', '```', longOutput, '```'].join('\n');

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
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await context.route('**/llm/**', async route => {
    const p = new URL(route.request().url()).pathname.replace(/^\/llm(?:\/sandbox)?/, '');
    const fulfill = (json, status = 200) => route.fulfill({ json, status });
    if (p === '/v1/model-switch') return fulfill({ models: [{ id: 'flash', name: 'Qwen Flash Next' }], status: 'ready', active_model: 'flash' });
    if (p === '/shared/settings/system-prompt') return fulfill({ text: '', revision: 1 });
    if (p === '/shared/chats') return fulfill({ chats: [{ id: 1, title: 'fold', updated_at: Math.floor(Date.now() / 1000) }] });
    if (/^\/shared\/chats\/\d+\/messages$/.test(p)) return fulfill({ messages: [
      { role: 1, content: 'Покажи код', seq: 1 },
      { role: 2, content: answer, seq: 2 },
    ] });
    if (/^\/shared\/chats\/\d+\/job$/.test(p)) return fulfill({ job_id: '' });
    if (/^\/shared\/chats\/\d+$/.test(p)) return fulfill({ id: 1, title: 'fold' });
    return fulfill({ error: 'unexpected ' + p }, 404);
  });
  await page.goto(url + '/');
  await page.waitForFunction(() => document.getElementById('activeModel').textContent === 'Qwen Flash Next');
  return { page, errors };
}

test('large code and output fold by default, small stays visible, copy works', async t => {
  const { page, errors } = await app(t);
  if (await page.locator('#drawer').isHidden()) await page.locator('#btnMenu').click();
  await page.getByRole('button', { name: 'fold', exact: true }).click();
  await page.getByRole('heading', { name: 'Ответ' }).waitFor();

  const folds = page.locator('.code-fold');
  assert.equal(await folds.count(), 2);
  assert.equal(await folds.nth(0).evaluate(n => n.open), false);
  assert.equal(await folds.nth(1).evaluate(n => n.open), false);
  assert.match(await folds.nth(0).locator('summary').textContent(), /Код · python · строк: 40/);
  assert.match(await folds.nth(1).locator('summary').textContent(), /Вывод · строк: 30/);
  assert.equal(await page.locator('.code-fold pre').first().isVisible(), false);
  assert.equal(await page.evaluate(() => document.querySelectorAll('.code-block:not(.code-fold *)').length), 1,
    'малый блок виден без сворачивания');
  assert.equal(await page.locator('.code-block:not(.code-fold *)').first().isVisible(), true);

  await folds.nth(0).locator('summary').click();
  assert.equal(await folds.nth(0).evaluate(n => n.open), true);
  assert.equal(await folds.nth(0).locator('pre').isVisible(), true);
  await folds.nth(0).getByRole('button', { name: 'Копировать код' }).click();
  await page.waitForFunction(text => navigator.clipboard.readText().then(v => v === text), longCode);

  // копирование текста ответа включает содержимое свёрнутого блока
  await folds.nth(0).locator('summary').click();
  assert.equal(await folds.nth(0).evaluate(n => n.open), false);
  await page.getByRole('button', { name: 'Копировать текст', exact: true }).click();
  const plain = await page.evaluate(() => navigator.clipboard.readText());
  assert.ok(plain.includes('line_39 = 39') && plain.includes('output row 29'), plain.slice(0, 200));
  assert.ok(!plain.includes('строк: 40'), 'подпись сворачивания не попадает в текст');
  assert.deepEqual(errors, []);
  console.log('PASS fold: defaults, open, copy, plain text');
});
