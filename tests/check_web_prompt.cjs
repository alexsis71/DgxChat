// Full browser settings workflow with two independent clients and a mocked shared API.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const root = path.join(__dirname, '..', 'web');
  let prompt = { text: 'Начальный серверный промпт\n', revision: 1 };
  let failSave = false;
  const models = [{ id: 'flash', name: 'Qwen Flash Next' }, { id: 'mistral', name: 'Mistral Small' }];
  let activeModel = 'flash';
  const switches = [];
  const server = http.createServer(async (req, res) => {
    const respond = (status, value) => { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(value)); };
    if (req.url === '/llm/v1/model-switch') {
      if (req.method === 'POST') {
        let raw = ''; for await (const chunk of req) raw += chunk;
        activeModel = JSON.parse(raw).model;
        switches.push(activeModel);
      }
      return respond(200, { models, status: 'ready', active_model: activeModel });
    }
    if (req.url === '/llm/sandbox/shared/settings/system-prompt') {
      if (req.method === 'GET') return respond(200, prompt);
      if (failSave) return respond(503, { error: 'SERVER_UNAVAILABLE' });
      let raw = ''; for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      if (body.expected_revision !== prompt.revision && body.text !== prompt.text) return respond(409, { error: 'PROMPT_CONFLICT' });
      if (body.text !== prompt.text) prompt = { text: body.text, revision: prompt.revision + 1 };
      return respond(200, prompt);
    }
    if (req.url === '/llm/sandbox/shared/chats') return respond(200, { chats: [] });
    const file = req.url === '/app.js' ? 'app.js' : req.url === '/style.css' ? 'style.css' : 'index.html';
    res.setHeader('Content-Type', file.endsWith('.js') ? 'text/javascript; charset=utf-8' : file.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(fs.readFileSync(path.join(root, file)));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let browser;
  try {
    browser = await chromium.launch({ channel: 'msedge', headless: true });
    const errors = [];
    const contexts = await Promise.all([browser.newContext(), browser.newContext({ viewport: { width: 390, height: 844 } })]);
    const pages = await Promise.all(contexts.map(c => c.newPage()));
    for (const page of pages) { page.on('pageerror', e => errors.push(e.message)); await page.goto(`http://127.0.0.1:${server.address().port}/`); }
    async function open(page, expected) {
      if (await page.locator('#btnMenu').isVisible()) await page.locator('#btnMenu').click();
      await page.locator('#btnSettings').click();
      await category(page, 'assistant');
      await page.waitForFunction(() => !document.getElementById('setSave').disabled);
      assert.equal(await page.locator('#setSystem').inputValue(), expected);
    }
    const category = (page, name) => page.locator('[data-category="' + name + '"]').click();
    const [a, b] = pages;
    await open(a, prompt.text); await open(b, prompt.text);
    await a.locator('#setSystem').fill('Общий промпт 2');
    await category(a, 'models');
    assert.equal(await a.locator('#setModel input:checked').inputValue(), 'flash');
    await a.locator('#setModel input[value=mistral]').check();
    assert.deepEqual(switches, []);
    await a.locator('#switchModel').click();
    await a.waitForFunction(() => document.getElementById('modelSwitchStatus').textContent.includes('Mistral'));
    assert.deepEqual(switches, ['mistral']);
    await category(a, 'tools');
    await a.locator('#setImageBackend').selectOption('comfy');
    // Enter submits the same controlled save path as the Save button.
    await a.locator('#setImageSize').press('Enter');
    await a.waitForFunction(() => !document.getElementById('settings').open);
    assert.equal(prompt.text, 'Общий промпт 2');
    await b.locator('#setSystem').fill('Несохранённый черновик');
    await b.locator('#setSave').click();
    await b.waitForFunction(() => document.getElementById('setPromptStatus').textContent.includes('PROMPT_CONFLICT'));
    assert.equal(await b.locator('#setSystem').inputValue(), 'Несохранённый черновик');
    assert.equal(prompt.text, 'Общий промпт 2');
    b.on('dialog', dialog => dialog.accept());
    await b.locator('#setPromptReload').click();
    await b.waitForFunction(() => document.getElementById('setSystem').value === 'Общий промпт 2');
    await b.locator('#setSystem').fill('');
    await b.locator('#setSave').click();
    await b.waitForFunction(() => !document.getElementById('settings').open);
    assert.equal(prompt.text, '');
    await open(a, '');
    await category(a, 'models');
    assert.equal(await a.locator('#setModel input:checked').inputValue(), 'mistral');
    assert.equal(await a.locator('#switchModel').isDisabled(), true);
    await category(a, 'tools');
    assert.equal(await a.locator('#setImageBackend').inputValue(), 'comfy');
    await category(a, 'assistant');
    failSave = true;
    await a.locator('#setSystem').fill('Сохранить позже');
    await a.locator('#setSave').click();
    await a.waitForFunction(() => document.getElementById('setPromptStatus').textContent.includes('SERVER_UNAVAILABLE'));
    assert.equal(await a.locator('#setSystem').inputValue(), 'Сохранить позже');
    assert.equal(prompt.text, '');
    assert.deepEqual(switches, ['mistral']);
    assert.deepEqual(errors, []);
    console.log('PASS Edge desktop/mobile: shared prompt, Enter submit, conflict, reload, empty, 503 draft preservation');
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
