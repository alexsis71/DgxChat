// Regression checks of the actual app.js state machine with delayed, abort-ignoring API replies.
// No browser dependencies or requests to the DGX: node --test tests/check_web_state.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
function element() {
  return {
    value: '', textContent: '', style: {}, dataset: {}, children: [], listeners: {},
    hidden: false, disabled: false, classList: { toggle() {} },
    addEventListener(name, fn) { this.listeners[name] = fn; },
    appendChild(child) { this.children.push(child); return child; },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; this.value = children[0]?.value || ''; },
    focus() {}, setAttribute() {},
    showModal() { this.open = true; },
    close(value) { this.open = false; this.returnValue = value; if (this.listeners.close) this.listeners.close(); },
  };
}
function app(route = () => ({}), modelRoute) {
  const nodes = new Map(), calls = [], modelCalls = [], timers = new Set();
  const el = (id) => {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  };
  let timerId = 0;
  const context = {
    AbortController, AbortSignal, DOMException, URL, URLSearchParams, Blob, console,
    location: { search: '' },
    Option: function(text, value) { this.text = text; this.value = value; },
    localStorage: { getItem: () => null, setItem() {} },
    document: {
      documentElement: element(), getElementById: el, createElement: element, createElementNS: element,
      createTextNode: (textContent) => ({ textContent }), querySelectorAll: () => [], addEventListener() {},
    },
    window: { innerHeight: 800, matchMedia: () => ({ matches: false, addEventListener() {} }), confirm: () => true },
    setTimeout: () => { timers.add(++timerId); return timerId; },
    setInterval: () => { timers.add(++timerId); return timerId; },
    clearTimeout: (id) => timers.delete(id), clearInterval: (id) => timers.delete(id),
    fetch: async (url, options) => {
      const call = { url, ...options };
      if (url.endsWith('/v1/model-switch')) {
        modelCalls.push(call);
        if (!modelRoute) return { status: 404, ok: false, json: async () => ({}) };
        return { status: 200, ok: true, json: async () => modelRoute(call) };
      }
      calls.push(call);
      return { status: 200, ok: true, json: async () => route(call) };
    },
  };
  const filename = path.join(__dirname, '..', 'web', 'app.js');
  let source = fs.readFileSync(filename, 'utf8').replace(/\r\n/g, '\n');
  const anchor = '  init();\n})();';
  assert.ok(source.includes(anchor), 'test entry point must match the real startup call');
  source = source.replace(anchor, `
    renderAll = () => {};
    renderAttach = () => {};
    liveBubble = () => ({ errors: [], done: null, paint() {}, updateHead() {},
      timer: setTimeout(() => {}, 60), tick: setInterval(() => {}, 1000) });
    globalThis.appTest = {
      init, openChat, newChat, send, finishJob, runJob, showPipApproval, stopLive,
      openSettings, loadPromptIntoForm, saveSettingsForm,
      settings: () => ({ ...settings }),
      active: (live) => { activeLive = live; },
      state: () => ({ conv, messages, busy, loading, preparing, jobId, notice, viewToken }),
      set: (s) => {
        if ('conv' in s) conv = s.conv;
        if ('messages' in s) messages = s.messages;
        if ('files' in s) pendingFiles = s.files;
        if ('images' in s) pendingImages = s.images;
      }
    };
  })();`);
  vm.runInNewContext(source, context, { filename });
  return { api: context.appTest, el, calls, modelCalls, timers };
}
const row = (text) => ({ seq: 1, role: 1, content: text });
const flush = () => new Promise((resolve) => setImmediate(resolve));

test('model settings read the shared state and apply one explicit switch', async () => {
  const models = [{ id: 'flash', name: 'Flash' }, { id: 'hy4', name: 'Hy4' }];
  const a = app(() => ({ text: '', revision: 1 }), (call) => call.method === 'POST'
    ? { models, status: 'switching', active_model: null, target_model: 'hy4', phase: 'starting' }
    : { models, status: 'ready', active_model: 'flash' });
  a.api.openSettings(); await flush();
  assert.equal(a.el('setModel').children[0].children[0].checked, true);
  assert.equal(a.el('switchModel').disabled, true);
  a.el('setModel').listeners.change({ target: a.el('setModel').children[1].children[0] });
  assert.equal(a.el('switchModel').disabled, false);
  await a.el('switchModel').listeners.click();
  assert.deepEqual(JSON.parse(a.modelCalls.find(c => c.method === 'POST').body), { model: 'hy4' });
  assert.match(a.el('modelSwitchStatus').textContent, /Hy4/);
  assert.equal(a.el('setModel').disabled, true);
  assert.equal(a.api.settings().model, undefined);
});

test('text draft stays in the composer while the active model switches', async () => {
  const a = app(undefined, () => ({
    models: [{ id: 'hy4', name: 'Hy4' }], status: 'switching', target_model: 'hy4', phase: 'starting',
  }));
  a.el('input').value = 'Draft';
  await a.api.send();
  assert.equal(a.el('input').value, 'Draft');
  assert.equal(a.calls.some(c => c.method === 'POST'), false);
  assert.match(a.el('status').textContent, /Hy4/);
});

test('settings loads server prompt, saves revision and keeps blank chat', async () => {
  let prompt = { text: 'SERVER', revision: 4 };
  const a = app((c) => {
    if (c.url.endsWith('/settings/system-prompt')) {
      if (c.method === 'POST') {
        const body = JSON.parse(c.body);
        assert.equal(body.expected_revision, 4);
        prompt = { text: body.text, revision: 5 };
      }
      return prompt;
    }
    return { chats: [] };
  });
  a.api.openSettings(); await flush();
  assert.equal(a.el('setSystem').value, 'SERVER');
  a.el('setSystem').value = 'NEW';
  await a.api.saveSettingsForm({ preventDefault() {} });
  assert.equal(prompt.text, 'NEW');
  assert.equal(a.api.settings().system, 'NEW');
  assert.equal(a.api.state().conv, null);
  assert.equal(a.el('settings').open, false);
});

test('prompt save failure preserves unsaved text and keeps settings open', async () => {
  const a = app((c) => {
    if (c.method === 'POST') throw new Error('409 changed by another client');
    return { text: 'SERVER', revision: 7 };
  });
  a.api.openSettings(); await flush();
  a.el('setSystem').value = 'MY DRAFT';
  await a.api.saveSettingsForm({ preventDefault() {} });
  assert.equal(a.el('setSystem').value, 'MY DRAFT');
  assert.equal(a.el('settings').open, true);
  assert.match(a.el('setPromptStatus').textContent, /409/);
  assert.equal(a.el('setSave').disabled, false);
  assert.equal(a.api.settings().system, 'SERVER');
});

test('switching server loads its prompt before allowing any upload', async () => {
  const a = app((c) => ({ text: c.url.startsWith('/other/') ? 'OTHER' : 'FIRST', revision: 2 }));
  a.api.openSettings(); await flush();
  a.el('setBase').value = '/other';
  a.el('setSystem').value = 'STALE';
  await a.api.saveSettingsForm({ preventDefault() {} });
  assert.equal(a.el('setSystem').value, 'OTHER');
  assert.equal(a.calls.filter((c) => c.method === 'POST').length, 0);
  assert.equal(a.el('settings').open, true);
});

test('late prompt from closed dialog cannot overwrite reopened settings', async () => {
  const late = deferred(); let count = 0;
  const a = app(() => ++count === 1 ? late.promise : { text: 'FRESH', revision: 3 });
  a.api.openSettings();
  a.el('settings').close('cancel');
  a.api.openSettings(); await flush();
  late.resolve({ text: 'OLD', revision: 1 }); await flush();
  assert.equal(a.el('setSystem').value, 'FRESH');
});

test('startup and saving settings keep a blank chat even when history exists', async () => {
  const a = app(() => ({ chats: [{ id: 7, title: 'Old chat', updated_at: 1 }] }));
  await a.api.init();
  assert.equal(a.api.state().conv, null);
  assert.equal(a.api.state().messages.length, 0);
  assert.equal(a.calls.length, 2);
  assert.ok(a.calls[0].url.endsWith('/shared/chats'));
  const view = a.api.state().viewToken;
  a.el('settings').returnValue = 'ok';
  a.el('settings').listeners.close();
  await flush();
  assert.equal(a.api.state().conv, null);
  assert.equal(a.api.state().viewToken, view, 'saving settings must not reinitialize the screen');
  assert.equal(a.calls.length, 2);
});

test('late history A cannot overwrite B, including navigation back to the same chat', async () => {
  const old = deferred();
  let count = 0;
  const a = app((c) => {
    if (c.url.endsWith('/1/messages') && count++ === 0) return old.promise;
    return c.url.endsWith('/messages') ? { messages: [row('current')] } : { job_id: null };
  });
  const first = a.api.openChat({ id: 1, title: 'A' });
  await a.api.openChat({ id: 2, title: 'B' });
  await a.api.openChat({ id: 1, title: 'A again' });
  old.resolve({ messages: [row('obsolete')] });
  await first;
  assert.equal(a.api.state().conv.title, 'A again');
  assert.equal(a.api.state().messages[0].content, 'current');
});

test('New invalidates pending history and ignores its late error', async () => {
  const old = deferred();
  const a = app(() => old.promise);
  const opening = a.api.openChat({ id: 1, title: 'A' });
  a.api.newChat();
  old.reject(new Error('old request failed'));
  await opening;
  assert.equal(a.api.state().conv, null);
  assert.equal(a.api.state().messages.length, 0);
  assert.equal(a.api.state().notice, '');
  assert.equal(a.el('btnSend').disabled, false);
});

test('sending waits until history and active-job lookup finish', async () => {
  const lookup = deferred();
  const a = app((c) => c.url.endsWith('/messages') ? { messages: [] } : lookup.promise);
  const opening = a.api.openChat({ id: 1, title: 'A' });
  await flush();
  a.el('input').value = 'wait for history';
  await a.api.send();
  assert.equal(a.calls.some((c) => c.method === 'POST'), false);
  assert.equal(a.el('btnSend').disabled, true);
  lookup.resolve({ job_id: null });
  await opening;
  assert.equal(a.el('btnSend').disabled, false);
});

test('late final history does not overwrite a new chat', async () => {
  const old = deferred();
  const a = app(() => old.promise);
  a.api.set({ conv: { id: 1, title: 'A' } });
  const ending = a.api.finishJob({ errors: [], paint() {} }, a.api.state().viewToken);
  a.api.newChat();
  old.resolve({ messages: [row('old finished answer')] });
  await ending;
  assert.equal(a.api.state().conv, null);
  assert.equal(a.api.state().messages.length, 0);
});

test('New during chat creation cancels preparation without starting a job', async () => {
  const created = deferred();
  const a = app(() => created.promise);
  a.el('input').value = 'first question';
  const sending = a.api.send();
  assert.equal(a.api.state().busy, true);
  await flush();
  a.api.newChat();
  created.resolve({ id: 99, title: 'late creation' });
  await sending;
  assert.equal(a.api.state().conv, null);
  assert.equal(a.api.state().busy, false);
  assert.equal(a.calls.length, 1);
  assert.equal(a.calls[0].signal.aborted, true);
});

test('second click during preparation stops it instead of creating another chat', async () => {
  const created = deferred();
  const a = app(() => created.promise);
  a.el('input').value = 'first question';
  const sending = a.api.send();
  await flush();
  await a.api.send();
  created.resolve({ id: 99, title: 'late creation' });
  await sending;
  assert.equal(a.calls.length, 1);
  assert.equal(a.api.state().busy, false);
  assert.equal(a.el('input').value, 'first question');
});

test('switch during upload cannot upload remaining files or submit a job to another chat', async () => {
  const uploaded = deferred();
  const a = app((c) => c.method === 'PUT' ? uploaded.promise :
    c.url.endsWith('/messages') ? { messages: [row('B')] } : { job_id: null });
  a.api.set({ conv: { id: 1, title: 'A' }, files: [{ name: 'one.csv', size: 1 }, { name: 'two.csv', size: 1 }] });
  a.el('input').value = 'analyze A';
  const sending = a.api.send();
  await flush();
  await a.api.openChat({ id: 2, title: 'B' });
  uploaded.resolve({ id: 77 });
  await sending;
  assert.equal(a.api.state().conv.id, 2);
  assert.equal(a.api.state().messages[0].content, 'B');
  assert.equal(a.calls.filter((c) => c.method === 'PUT').length, 1);
  assert.equal(a.calls.some((c) => c.method === 'POST'), false);
});

test('late job creation cannot adopt a job or leave repaint timers after navigation', async () => {
  const created = deferred();
  const a = app(() => created.promise);
  a.api.set({ conv: { id: 1, title: 'A' } });
  const running = a.api.runJob({ text: 'question' }, '');
  assert.equal(a.timers.size, 2);
  a.api.newChat();
  assert.equal(a.timers.size, 0);
  created.resolve({ job_id: 'old-job' });
  await running;
  assert.equal(a.api.state().jobId, '');
  assert.equal(a.calls.length, 1);
});

test('normal first send creates one chat, uploads the snapshot and finishes with server history', async () => {
  const a = app((c) => {
    if (c.url.endsWith('/shared/chats') && c.method === 'POST') return { id: 5, title: 'New' };
    if (c.method === 'PUT') return { id: 12 };
    if (c.url.endsWith('/shared/jobs')) return { job_id: 'job-5' };
    if (c.url.includes('/events?')) return { events: [{ t: 'done', state: 'complete' }], next: 1, done: true };
    if (c.url.endsWith('/messages')) return { messages: [row('question'), { seq: 2, role: 2, content: 'answer' }] };
    return { chats: [] };
  });
  a.api.set({ files: [{ name: 'data.csv', size: 10 }] });
  a.el('input').value = 'question';
  await a.api.send();
  const job = a.calls.find((c) => c.url.endsWith('/shared/jobs'));
  const body = JSON.parse(job.body);
  assert.equal(body.chat_id, 5);
  assert.deepEqual(body.files, [12]);
  assert.equal(body.text, 'question');
  assert.equal(a.api.state().busy, false);
  assert.equal(a.api.state().messages[1].content, 'answer');
  assert.equal(a.el('input').value, '');
  assert.equal(a.calls.filter((c) => c.method === 'POST').length, 2);
});

test('explicit history selection still resumes an active server job', async () => {
  const a = app((c) => {
    if (c.url.endsWith('/messages')) return { messages: [row('question')] };
    if (c.url.endsWith('/job')) return { job_id: 'running' };
    if (c.url.includes('/events?')) return { events: [{ t: 'done', state: 'complete' }], next: 1, done: true };
    return { chats: [] };
  });
  await a.api.openChat({ id: 3, title: 'Running chat' });
  assert.ok(a.calls.some((c) => c.url.includes('/jobs/running/events?')));
  assert.equal(a.api.state().conv.id, 3);
  assert.equal(a.api.state().busy, false);
  assert.equal(a.api.state().loading, false);
  assert.equal(a.calls.some((c) => c.method === 'POST'), false);
});

test('failed upload restores send controls and keeps the unsent question', async () => {
  const a = app(() => { throw new Error('upload failed'); });
  a.api.set({ conv: { id: 1, title: 'A' }, files: [{ name: 'data.csv', size: 10 }] });
  a.el('input').value = 'unsent question';
  await a.api.send();
  assert.equal(a.api.state().busy, false);
  assert.equal(a.api.state().preparing, false);
  assert.equal(a.el('btnAttach').disabled, false);
  assert.equal(a.el('input').value, 'unsent question');
  assert.match(a.el('status').textContent, /upload failed/);
});

test('pip approval displays every exact pin and sends only a human decision', async () => {
  const a = app(() => ({}));
  const live = { b: { el: element() }, done: null };
  a.api.active(live);
  const plan = { id: 'pip_test', session: 's12-0', pins: Array.from({ length: 64 }, (_, n) => `pkg${n}==1.2`),
    download_bytes: 200, installed_bytes_estimate: 400, expires: Date.now() / 1000 + 120 };
  a.api.showPipApproval(plan, live);
  assert.equal(a.calls.length, 0, 'rendering a request cannot approve it');
  const box = live.b.el.children[0];
  assert.equal(box.children[1].textContent.split('\n').length, 64);
  assert.match(box.children[1].textContent, /pkg63==1.2/);
  await live.pipButtons[1].listeners.click();
  assert.equal(a.calls.length, 1);
  assert.ok(a.calls[0].url.endsWith('/shared/pip/pip_test/approve'));
  assert.deepEqual(JSON.parse(a.calls[0].body), { session: 's12-0', remember: true });
  assert.ok(live.pipButtons.every((button) => button.disabled));
  a.api.stopLive(live);
  assert.equal(a.timers.size, 0);
});

test('navigation closes pip controls and ignores a late approval click', async () => {
  const a = app();
  const live = { b: { el: element() }, done: null };
  a.api.active(live);
  a.api.showPipApproval({ id: 'pip_cancel', session: 's12-0', pins: ['demo==1'],
    download_bytes: 1, installed_bytes_estimate: 2, expires: Date.now() / 1000 + 120 }, live);
  a.api.newChat();
  await live.pipButtons[1].listeners.click();
  assert.ok(live.pipButtons.every((button) => button.disabled));
  assert.equal(a.calls.length, 0);
  assert.equal(a.timers.size, 0);
});
