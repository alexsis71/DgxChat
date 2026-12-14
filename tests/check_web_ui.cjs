// Real browser checks against the production static client and a deterministic API substitute.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const { test } = require('node:test');
const { chromium } = require('playwright');

const web = path.join(__dirname, '..', 'web');
const screenshotDir = process.env.DGXCHAT_UI_SCREENSHOTS;
const fixturePath = path.join(__dirname, 'fixtures', 'generated-transparent.png');
const models = [
  { id: 'flash', name: 'Qwen Flash Next' },
  { id: 'mistral', name: 'Mistral Small' },
  { id: 'qwen', name: 'Qwen 27B' },
];
const now = Math.floor(Date.now() / 1000);
const sample = [
  '# Результаты анализа', '',
  'По сводке видно, какие таблицы стоит проверить в первую очередь. Ниже запрос для чтения метаданных PostgreSQL.', '',
  '~~~sql',
  'SELECT table_schema, table_name',
  'FROM information_schema.tables',
  "WHERE table_schema NOT IN ('pg_catalog', 'information_schema');",
  '~~~', '',
  '| Схема | Таблица | Строки |', '| --- | --- | --- |', '| public | invoices | 1240 |', '| public | clients | 290 |', '',
  '> Запрос только читает каталог.', '',
  '1. Сверить число записей.', '2. Проверить качество данных.', '',
  '<img src=x onerror=alert(1)>', '',
  '[Небезопасная ссылка](javascript:alert(1))',
].join('\n').replaceAll('~~~', String.fromCharCode(96).repeat(3));
const longText = '# План ревизии запросов\n\n' + Array.from({ length: 28 }, (_, i) =>
  '### Проверка ' + (i + 1) + '\n\nПроверьте план запроса и количество строк на каждом шаге. Сравните результаты на нескольких наборах данных.').join('\n\n');

async function app(t, options = {}) {
  const sources = new Map(await Promise.all(['index.html', 'style.css', 'app.js'].map(async file =>
    [file, await fs.readFile(path.join(web, file))])));
  const server = http.createServer((request, response) => {
    const file = { '/': 'index.html', '/style.css': 'style.css', '/app.js': 'app.js' }[new URL(request.url, 'http://localhost').pathname];
    if (!file) return response.writeHead(404).end();
    const type = { 'index.html': 'text/html', 'style.css': 'text/css', 'app.js': 'text/javascript' }[file];
    response.writeHead(200, { 'Content-Type': type + '; charset=utf-8' }).end(sources.get(file));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  const url = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch({ channel: 'msedge' });
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, ...options });
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => {
    if (message.text().includes('Content Security Policy')) errors.push(message.text());
  });
  page.setDefaultTimeout(7500);
  const api = await mockApi(context);
  const goto = async (tail = '/') => {
    await page.goto(url + tail);
    await page.waitForFunction(() => document.getElementById('activeModel').textContent === 'Qwen Flash Next');
  };
  return { page, context, errors, api, goto };
}

const row = (role, content, extra = {}) => ({ role, content, ...extra });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function mockApi(context) {
  const image = await fs.readFile(fixturePath);
  const b64 = image.toString('base64');
  const chats = [
    { id: 1, title: 'Анализ PostgreSQL', updated_at: now },
    { id: 2, title: 'Ревизия запросов', updated_at: now - 86400 },
    { id: 3, title: 'Обработка Excel', updated_at: now - 4 * 86400 },
    { id: 4, title: 'Сравнение моделей', updated_at: now - 13 * 86400 },
    { id: 5, title: 'Отчёт за квартал', updated_at: now - 40 * 86400 },
  ];
  const messages = new Map([
    [1, [row(1, 'Проанализируй структуру базы данных PostgreSQL'), row(2, sample)]],
    [2, [row(1, 'Как провести ревизию запросов?'), row(2, longText)]],
  ]);
  let prompt = { text: 'Отвечай по-русски.', revision: 1 };
  let activeModel = 'flash';
  const jobs = new Map(), requests = [], uploads = [], pip = [], cancels = [], eventReads = [];
  let disconnected = false;
  function complete(job, state, text, { truncated = false, extra = {} } = {}) {
    const rows = messages.get(job.body.chat_id) || [];
    if ((job.body.retry || job.body.continue) && rows.at(-1)?.role === 2) rows.pop();
    rows.push(row(2, text, { seq: rows.length + 1, ...extra }));
    messages.set(job.body.chat_id, rows);
    job.events.push({ t: 'done', state, text, truncated, stats: { first_ms: 930, total_ms: 8430, tool_ms: 2000, tokens: 280 } });
    job.done = true;
  }
  await context.route('**/llm/**', async route => {
    const req = route.request(), url = new URL(req.url()), method = req.method();
    const pathname = url.pathname.replace(/^\/llm(?:\/sandbox)?/, '');
    const fulfill = (json, status = 200) => route.fulfill({ json, status });
    if (pathname === '/v1/model-switch') {
      if (method === 'POST') activeModel = req.postDataJSON().model;
      return fulfill({ models, status: 'ready', active_model: activeModel });
    }
    if (pathname === '/shared/settings/system-prompt') {
      if (method === 'POST') {
        const { text, expected_revision } = req.postDataJSON();
        assert.equal(expected_revision, prompt.revision);
        if (text !== prompt.text) prompt = { text, revision: prompt.revision + 1 };
      }
      return fulfill(prompt);
    }
    if (pathname === '/shared/chats' && method === 'POST') {
      const chat = { id: 10 + chats.length, title: req.postDataJSON().title, updated_at: now };
      chats.unshift(chat);
      return fulfill(chat);
    }
    if (pathname === '/shared/chats') return fulfill({ chats });
    const chatRoute = pathname.match(/^\/shared\/chats\/(\d+)(?:\/([^/]+))?$/);
    if (chatRoute) {
      const id = Number(chatRoute[1]);
      switch (chatRoute[2]) {
        case 'messages': return fulfill({ messages: messages.get(id) || [] });
        case 'job': return fulfill({ job_id: [...jobs.values()].find(job => !job.done && job.body.chat_id === id)?.id || '' });
        case 'files':
          uploads.push({ id, name: url.searchParams.get('name'), content: req.postDataBuffer().toString() });
          return fulfill({ id: String(100 + uploads.length) });
        case 'delete':
          chats.splice(chats.findIndex(chat => chat.id === id), 1);
          return fulfill({ deleted: true });
        default: return fulfill(chats.find(chat => chat.id === id) || {});
      }
    }
    if (pathname === '/shared/jobs') {
      const body = req.postDataJSON();
      requests.push(body);
      const id = 'job-' + requests.length;
      const job = { id, body, events: [], done: false };
      jobs.set(id, job);
      if (body.text) messages.set(body.chat_id, [
        ...(messages.get(body.chat_id) || []), row(1, body.text, { seq: 1, files: [{ id: '101', name: 'dataset.csv', size: 12 }] }),
      ]);
      if (body.text?.startsWith('/image ')) {
        job.events.push({ t: 'preview', step: 4, total: 9, b64 }, { t: 'image', b64 });
        complete(job, 'complete', 'Изображение готово.', { extra: { image_base64: b64 } });
      } else if (body.retry) {
        complete(job, 'complete', 'Повторный ответ до лимита.', { truncated: true });
      } else if (body.continue) {
        complete(job, 'complete', 'Ответ дописан. График и таблица готовы.',
          { extra: { files: [{ id: 'plot', name: 'chart.png', size: image.length }, { id: 'csv', name: 'report.csv', size: 12 }] } });
      } else {
        job.events.push(
          { t: 'status', text: 'Выполняю анализ данных…' },
          { t: 'think', text: 'Сначала проверю формат CSV.' },
          { t: 'delta', text: 'Промежуточный результат.' },
          { t: 'pip_approval', plan: { id: 'review', session: 'session', pins: ['pandas==2.3.2'], download_bytes: 4096,
            installed_bytes_estimate: 16384, expires: now + 240 } },
        );
      }
      return fulfill({ job_id: id });
    }
    const jobRoute = pathname.match(/^\/shared\/jobs\/([^/]+)\/(events|cancel)$/);
    if (jobRoute) {
      const job = jobs.get(jobRoute[1]);
      if (jobRoute[2] === 'cancel') {
        cancels.push(job.id);
        complete(job, 'stopped', 'Промежуточный результат.');
        return fulfill({ cancelled: true });
      }
      const after = Number(url.searchParams.get('after'));
      eventReads.push({ job: job.id, after });
      if (job.id === 'job-1' && after === 4 && !disconnected) {
        disconnected = true;
        return route.abort('connectionreset');
      }
      if (!job.done && after >= job.events.length) await pause(120);
      return fulfill({ events: job.events.slice(after), next: job.events.length, elapsed_ms: 2350, done: job.done });
    }
    if (pathname === '/shared/pip/review/approve') {
      pip.push(req.postDataJSON());
      jobs.get('job-1').events.push({ t: 'pip_state', id: 'review', state: 'installing' });
      return fulfill({ state: 'approved' });
    }
    if (pathname === '/shared/files/plot') return route.fulfill({ contentType: 'image/png', body: image });
    if (pathname.startsWith('/shared/files/')) return route.fulfill({ contentType: 'text/csv', body: 'day,value\n1,42' });
    return fulfill({ error: 'Unexpected request ' + method + ' ' + pathname }, 404);
  });
  return {
    requests, uploads, pip, cancels, eventReads, chats,
    append: (id, text) => jobs.get(id).events.push({ t: 'delta', text }),
  };
}

async function shot(page, name) {
  if (!screenshotDir) return;
  await fs.mkdir(screenshotDir, { recursive: true });
  await page.screenshot({ path: path.join(screenshotDir, name + '.png') });
}
async function sizeCheck(page) {
  const dimensions = await page.evaluate(() => {
    const root = document.documentElement;
    const input = document.getElementById('composerCard').getBoundingClientRect();
    return { width: root.clientWidth, overflow: root.scrollWidth, viewport: innerHeight, left: input.left, right: input.right, bottom: input.bottom };
  });
  assert.equal(dimensions.overflow, dimensions.width);
  assert.ok(dimensions.left >= 0 && dimensions.right <= dimensions.width && dimensions.bottom <= dimensions.viewport);
}
async function locateChat(page, title) {
  const menu = page.locator('#btnMenu');
  if (await page.locator('#drawer').isHidden()) await menu.click();
  const chat = page.getByRole('button', { name: title, exact: true });
  await chat.click();
}
async function openSettings(page) {
  if (await page.locator('#drawer').isHidden()) await page.locator('#btnMenu').click();
  await page.locator('#btnSettings').click();
}
async function useClipboard(page, expected) {
  await page.waitForFunction(text => navigator.clipboard.readText().then(value => value === text), expected);
}

test('responsive workspace, safe Markdown, history, model panel and appearance', async t => {
  const { page, errors, api, goto } = await app(t);
  await goto();
  const welcome = page.locator('#welcome');
  const cards = welcome.locator('[data-scenario]');
  assert.equal(await welcome.isVisible(), true);
  assert.equal(await cards.count(), 6);
  assert.equal(api.requests.length, 0);
  const sizes = [[1920, 1080], [1366, 768], [768, 1024], [390, 844], [360, 800], [800, 390]];
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height });
    await page.locator('#drawer').waitFor({ state: width > 840 ? 'visible' : 'hidden' });
    await sizeCheck(page);
    assert.equal(await page.locator('#drawer').isVisible(), width > 840);
    assert.ok(await cards.last().isEnabled());
    if (width === 1920) await shot(page, '01-desktop-start');
    if (width === 390) await shot(page, '08-mobile-start');
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.locator('#btnCloseDrawer').click();
  await page.reload();
  await page.locator('#btnMenu').waitFor();
  assert.equal(await page.locator('#drawer').isHidden(), true);
  await page.keyboard.press('Control+k');
  assert.equal(await page.locator('#chatSearch').evaluate(node => node === document.activeElement), true);
  await page.locator('#chatSearch').fill('EXCEL');
  assert.deepEqual(await page.locator('.chat-name').allTextContents(), ['Обработка Excel']);
  await page.locator('#chatSearch').fill('что-то другое');
  assert.equal(await page.locator('#convEmpty').textContent(), 'Чаты не найдены');
  await page.locator('#chatSearch').clear();
  assert.deepEqual(await page.locator('.history-heading').allTextContents(), ['Сегодня', 'Вчера', 'Предыдущие 7 дней', 'Предыдущие 30 дней', 'Более ранние']);

  const tools = page.locator('#toolsMenu summary');
  await tools.click();
  await shot(page, '04-tools');
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#toolsMenu').evaluate(node => node.open), false);
  await cards.filter({ hasText: 'Исследование' }).click();
  assert.match(await page.locator('#input').inputValue(), /Найди в интернете/);
  assert.equal(api.requests.length, 0);
  await page.locator('#input').fill('Первая строка');
  await page.locator('#input').press('Shift+Enter');
  await page.locator('#input').press('End');
  await page.keyboard.type('second');
  assert.equal(await page.locator('#input').inputValue(), 'Первая строка\nsecond');

  await page.locator('#input').clear();
  await page.setViewportSize({ width: 1440, height: 900 });
  await locateChat(page, 'Анализ PostgreSQL');
  await page.getByRole('heading', { name: 'Результаты анализа' }).waitFor();
  await page.locator('#messages').evaluate(node => node.scrollTop = 0);
  await shot(page, '03-code-table');
  assert.equal(await page.locator('#messages img').count(), 0);
  assert.equal(await page.locator('#messages a').count(), 0);
  await page.getByRole('button', { name: 'Копировать код' }).click();
  await useClipboard(page, "SELECT table_schema, table_name\nFROM information_schema.tables\nWHERE table_schema NOT IN ('pg_catalog', 'information_schema');");
  await page.getByRole('button', { name: 'Копировать TSV' }).click();
  await useClipboard(page, 'Схема\tТаблица\tСтроки\npublic\tinvoices\t1240\npublic\tclients\t290');
  await page.getByRole('button', { name: 'Копировать запрос' }).click();
  await useClipboard(page, 'Проанализируй структуру базы данных PostgreSQL');
  await page.getByRole('button', { name: 'Копировать исходный Markdown' }).click();
  await useClipboard(page, sample);
  await page.getByRole('button', { name: 'Копировать текст', exact: true }).click();
  const plain = await page.evaluate(() => navigator.clipboard.readText());
  assert.ok(plain.includes('public\tinvoices\t1240') && !plain.includes('Копировать TSV'));
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Сохранить .md' }).click();
  const file = await download;
  assert.equal(file.suggestedFilename(), 'dgxchat-answer.md');
  assert.equal(await fs.readFile(await file.path(), 'utf8'), sample);

  await locateChat(page, 'Ревизия запросов');
  await page.getByRole('heading', { name: 'План ревизии запросов' }).waitFor();
  await page.locator('#messages').evaluate(node => node.scrollTop = 0);
  await page.locator('#jumpLatest').waitFor();
  await shot(page, '02-long-answer');
  await page.locator('#jumpLatest').click();
  assert.equal(await page.locator('#jumpLatest').isHidden(), true);

  const dialog = page.locator('#settings');
  await page.locator('#btnActiveModel').click();
  await dialog.getByText('Переключение модели изменит активную модель DGX для всех подключённых клиентов.').waitFor();
  await page.locator('#setModel input[value=flash]:checked').waitFor();
  assert.equal(await page.locator('#switchModel').isDisabled(), true);
  await page.locator('#setModel input[value=mistral]').check();
  await shot(page, '05-models');
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#btnActiveModel').evaluate(node => document.activeElement === node), true);

  await openSettings(page);
  await page.locator('[data-category=connection]').click();
  await page.locator('#setCheck').click();
  await page.getByText('DGX подключён. История доступна.').waitFor();
  await page.locator('[data-category=interface]').click();
  await shot(page, '06-settings');
  await page.locator('#setTheme').selectOption('light');
  await page.locator('#setCancel').click();
  assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark');
  await openSettings(page);
  await page.locator('#setTheme').selectOption('light');
  await page.locator('#setFont').selectOption('large');
  await page.locator('#setWidth').selectOption('narrow');
  await page.locator('#setSave').click();
  await dialog.waitFor({ state: 'hidden' });
  await page.locator('#btnNew').click();
  await shot(page, '10-light');
  await page.reload();
  assert.equal(await page.locator('html').getAttribute('data-theme'), 'light');
  assert.equal(await page.locator('html').getAttribute('data-font'), 'large');
  assert.equal(await page.locator('html').getAttribute('data-width'), 'narrow');
  await openSettings(page);
  await page.locator('#setTheme').selectOption('system');
  await page.locator('#setSave').click();
  await dialog.waitFor({ state: 'hidden' });
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  assert.equal(await page.locator('html').evaluate(node => getComputedStyle(node).colorScheme), 'dark');
  await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
  assert.equal(await page.locator('html').evaluate(node => getComputedStyle(node).colorScheme), 'light');
  await page.emulateMedia({ colorScheme: 'dark' });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('#drawer').waitFor({ state: 'hidden' });
  await locateChat(page, 'Анализ PostgreSQL');
  await page.getByRole('heading', { name: 'Результаты анализа' }).waitFor();
  await page.locator('#messages').evaluate(node => node.scrollTop = 0);
  await shot(page, '09-mobile-dialog');
  await sizeCheck(page);
  await page.locator('#btnMenu').click();
  await page.getByRole('button', { name: 'Действия чата «Отчёт за квартал»' }).click();
  await page.keyboard.press('Escape');
  assert.equal(await page.getByRole('button', { name: 'Удалить чат' }).isHidden(), true);
  await page.getByRole('button', { name: 'Действия чата «Отчёт за квартал»' }).click();
  page.once('dialog', async confirmation => { assert.match(confirmation.message(), /Отчёт за квартал/); await confirmation.dismiss(); });
  await page.getByRole('button', { name: 'Удалить чат' }).click();
  assert.ok(api.chats.some(chat => chat.id === 5));
  page.once('dialog', confirmation => confirmation.accept());
  await page.getByRole('button', { name: 'Удалить чат' }).click();
  await page.getByRole('button', { name: 'Отчёт за квартал', exact: true }).waitFor({ state: 'detached' });
  assert.ok(!api.chats.some(chat => chat.id === 5));
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('#drawer').isHidden(), true);

  await page.locator('#btnMenu').click();
  await page.getByRole('button', { name: 'Действия чата «Анализ PostgreSQL»' }).click();
  page.once('dialog', confirmation => confirmation.accept());
  await page.getByRole('button', { name: 'Удалить чат' }).click();
  await page.waitForFunction(() => document.activeElement === document.getElementById('input'));
  await openSettings(page);
  await page.locator('[data-category=connection]').click();
  await page.locator('#setKey').fill('mock-account');
  await page.locator('#setSave').click();
  await page.locator('#setPromptStatus').filter({ hasText: /Проверьте текст/ }).waitFor();
  await page.locator('#setSave').click();
  await page.waitForFunction(() => document.activeElement === document.getElementById('input'));

  await goto('/?models');
  await page.getByRole('heading', { name: 'Модели DGX' }).waitFor();
  assert.equal(await page.locator('#workspace').isHidden(), true);
  await page.locator('#setModel input[value=flash]:checked').waitFor();
  assert.equal(await page.getByRole('link', { name: 'Открыть чат' }).isVisible(), true);
  assert.deepEqual(errors, []);
});

test('server job reconnect, explicit cancellation, retry, continuation and tool results', async t => {
  const { page, errors, api, goto } = await app(t, { viewport: { width: 1440, height: 900 } });
  await goto();
  const input = page.locator('#input'), send = page.locator('#btnSend');
  const attachment = page.locator('#file');
  const image = await fs.readFile(fixturePath);
  await attachment.setInputFiles({ name: 'dataset.csv', mimeType: 'text/csv', buffer: Buffer.from('day,value\n1,42') });
  await page.evaluate(data => {
    const transfer = new DataTransfer();
    transfer.items.add(new File([Uint8Array.from(data)], 'pasted.png', { type: 'image/png' }));
    document.dispatchEvent(new ClipboardEvent('paste', { clipboardData: transfer, bubbles: true }));
  }, Array.from(image));
  await page.locator('#attach img').waitFor();
  await page.getByRole('button', { name: 'Убрать изображение 1' }).click();
  await page.evaluate(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(['drop file'], 'drag.txt', { type: 'text/plain' }));
    document.getElementById('composer').dispatchEvent(new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }));
  });
  await page.getByText(/drag\.txt/).waitFor();
  await page.getByRole('button', { name: 'Убрать файл drag.txt' }).click();
  await input.fill('Проанализируй тестовые данные');
  await send.click();
  await page.getByText('Связь прервалась. Задача может продолжать работу на сервере.').waitFor();
  const approval = page.locator('.pip-approval');
  await approval.waitFor();
  await page.getByText('Связь прервалась. Задача может продолжать работу на сервере.').waitFor({ state: 'hidden' });
  await page.locator('.think summary').click();
  assert.match(await page.locator('.live').textContent(), /Ожидаю подтверждения/);
  assert.equal(await page.getByText('Сначала проверю формат CSV.').isVisible(), true);
  await shot(page, '07-generating');
  assert.equal(api.requests.length, 1);
  assert.equal(api.requests[0].model, 'flash');
  assert.deepEqual(api.requests[0].files, ['101']);
  assert.deepEqual(api.uploads.map(upload => upload.name), ['dataset.csv']);
  assert.ok(api.eventReads.filter(read => read.after === 4).length >= 2);
  assert.equal(api.pip.length, 0);
  await approval.getByRole('button', { name: 'Установить один раз' }).click();
  await approval.getByText('Установка согласована.').waitFor();
  assert.deepEqual(api.pip, [{ session: 'session', remember: false }]);
  api.append('job-1', '\n\n' + longText);
  const liveText = page.locator('.live-text');
  await liveText.filter({ hasText: 'Проверка 28' }).waitFor();
  await liveText.evaluate(node => { window.liveReplyNode = node.firstChild; });
  const messages = page.locator('#messages');
  assert.ok(await messages.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop < 80));
  await messages.evaluate(node => { node.scrollTop = 42; });
  await page.locator('#jumpLatest').waitFor();
  api.append('job-1', '\n\nПродолжаю расчёт.');
  await liveText.filter({ hasText: 'Продолжаю расчёт.' }).waitFor();
  assert.equal(await liveText.evaluate(node => node.firstChild === window.liveReplyNode), true);
  assert.equal(await messages.evaluate(node => node.scrollTop), 42);

  const title = api.chats[0].title;
  await page.getByRole('button', { name: title, exact: true }).waitFor();
  await locateChat(page, 'Анализ PostgreSQL');
  await page.getByRole('heading', { name: 'Результаты анализа' }).waitFor();
  assert.deepEqual(api.cancels, []);
  await page.reload();
  await locateChat(page, title);
  await approval.waitFor();
  assert.equal(api.requests.length, 1);
  assert.ok(api.eventReads.filter(read => read.job === 'job-1' && read.after === 0).length >= 2);
  assert.equal(await send.getAttribute('aria-label'), 'Остановить генерацию');
  await send.click();
  await page.getByText('Генерация остановлена.').waitFor();
  assert.deepEqual(api.cancels, ['job-1']);

  await page.getByRole('button', { name: 'Повторить', exact: true }).click();
  await page.getByText('Повторный ответ до лимита.').waitFor();
  await page.getByRole('button', { name: 'Дописать', exact: true }).click();
  await page.getByText('Ответ дописан. График и таблица готовы.').waitFor();
  assert.equal(api.requests[1].retry, true);
  assert.equal(api.requests[2].continue, true);
  const chart = page.getByRole('button', { name: 'Открыть chart.png' });
  await chart.waitFor();
  await chart.click();
  await page.locator('#viewer').waitFor();
  const imageDownload = page.waitForEvent('download');
  await page.locator('#viewerSave').click();
  assert.equal((await imageDownload).suggestedFilename(), 'image.png');
  await page.locator('#viewerZoom').click();
  assert.equal(await page.locator('#viewerZoom').getAttribute('aria-pressed'), 'true');
  await page.keyboard.press('Escape');
  await page.locator('#viewer').waitFor({ state: 'hidden' });
  const result = page.waitForEvent('download');
  await page.locator('.fchip').filter({ hasText: 'report.csv' }).click();
  assert.match(await fs.readFile(await (await result).path(), 'utf8'), /day,value/);

  await page.locator('#btnNew').click();
  await page.locator('[data-scenario=image]').first().click();
  assert.equal(await input.inputValue(), '/image ');
  await input.fill('/image Тестовый рисунок');
  await send.click();
  await page.getByText('Изображение готово.').waitFor();
  assert.equal(api.requests[3].model, undefined);
  const picture = page.getByRole('button', { name: 'Открыть изображение', exact: true });
  await picture.focus();
  await picture.press('Enter');
  await page.locator('#viewerEdit').click();
  assert.equal(await input.inputValue(), '/image ');
  assert.equal(await page.locator('#attach img').count(), 1);
  await input.fill('/image Измени цвет');
  await send.click();
  await page.getByText('Изображение готово.').last().waitFor();
  assert.equal(api.requests[4].images.length, 1);
  assert.match(api.requests[4].text, /^\/image Измени/);
  assert.deepEqual(errors, []);
});

test('touch landscape keeps the composer, drawer and file actions available', async t => {
  const { page, errors, api, goto } = await app(t, {
    viewport: { width: 844, height: 390 }, isMobile: true, hasTouch: true, deviceScaleFactor: 1,
  });
  await goto();
  const drawer = page.locator('#drawer');
  assert.equal(await drawer.isHidden(), true);
  await sizeCheck(page);
  await page.locator('#btnMenu').tap();
  assert.equal(await drawer.isVisible(), true);
  assert.equal(await page.locator('#chatWorkspace').evaluate(node => node.inert), true);
  await page.keyboard.press('Escape');
  assert.equal(await drawer.isHidden(), true);
  const input = page.locator('#input');
  await input.fill('Первая строка');
  await input.press('Enter');
  assert.ok((await input.inputValue()).endsWith('\n'));
  assert.equal(api.requests.length, 0);
  await input.clear();
  const chooser = page.waitForEvent('filechooser');
  await page.locator('#welcome [data-scenario=audio]').tap();
  await (await chooser).setFiles({ name: 'sample.wav', mimeType: 'audio/wav', buffer: Buffer.from('mock audio') });
  assert.equal(await input.inputValue(), '/transcribe ');
  await page.getByText('sample.wav', { exact: false }).waitFor();
  assert.equal(api.requests.length, 0);
  await page.locator('#welcome').evaluate(node => { node.scrollTop = 0; });
  assert.equal(await page.locator('#welcome [data-scenario=audio]').evaluate(card =>
    card.getBoundingClientRect().bottom <= document.getElementById('welcome').getBoundingClientRect().bottom), true);
  await shot(page, '11-mobile-landscape');
  assert.deepEqual(errors, []);
});
