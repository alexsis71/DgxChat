/* DgxChat web pilot: chat with streaming, local history (IndexedDB), image attachment and image generation.
   No dependencies and no innerHTML: model output is rendered through DOM nodes only. */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const MAX_IMAGE_SIDE = 1280;
  const TITLE_MAX = 40;
  const MAX_IMAGES = 6;

  // ----------------------------------------------------------------------------------------------- settings
  const DEFAULTS = { base: '/llm', imageBase: '', key: '', model: '', system: '', thinking: 'medium' };
  let settings = Object.assign({}, DEFAULTS);
  try {
    Object.assign(settings, JSON.parse(localStorage.getItem('dgxchat.settings') || '{}'));
  } catch (e) { /* без хранилища работаем с настройками по умолчанию */ }
  function saveSettings() {
    try { localStorage.setItem('dgxchat.settings', JSON.stringify(settings)); } catch (e) { /* не страшно */ }
  }
  const apiBase = () => (settings.base || '/llm').replace(/\/+$/, '');
  const imageBase = () => (settings.imageBase || apiBase() + '/images').replace(/\/+$/, '');
  function authHeaders(json) {
    const h = {};
    if (json) h['Content-Type'] = 'application/json';
    if (settings.key) h['Authorization'] = 'Bearer ' + settings.key;
    return h;
  }

  // ----------------------------------------------------------------------------------------------- storage
  let db = null;
  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open('dgxchat-pilot', 1);
      req.onupgradeneeded = () => {
        const d = req.result;
        d.createObjectStore('convs', { keyPath: 'id', autoIncrement: true });
        d.createObjectStore('msgs', { keyPath: 'id', autoIncrement: true }).createIndex('conv', 'convId');
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }
  function run(stores, mode, fn) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction(stores, mode);
      let result;
      tx.oncomplete = () => resolve(result);
      tx.onerror = tx.onabort = () => reject(tx.error);
      result = fn(tx);
    });
  }
  const wrap = (req) => new Promise((res, rej) => { req.onsuccess = () => res(req.result); req.onerror = () => rej(req.error); });
  const store = {
    async listConvs() {
      const all = await run(['convs'], 'readonly', (tx) => wrap(tx.objectStore('convs').getAll()));
      const items = await all;
      return items.sort((a, b) => b.updated - a.updated);
    },
    async createConv(title) {
      const item = { title, updated: Date.now() };
      item.id = await new Promise((res, rej) => {
        const tx = db.transaction(['convs'], 'readwrite');
        const r = tx.objectStore('convs').add(item);
        r.onsuccess = () => res(r.result);
        tx.onerror = () => rej(tx.error);
      });
      return item;
    },
    touchConv(conv) {
      conv.updated = Date.now();
      return run(['convs'], 'readwrite', (tx) => tx.objectStore('convs').put(conv));
    },
    async loadMsgs(convId) {
      const items = await new Promise((res, rej) => {
        const tx = db.transaction(['msgs'], 'readonly');
        const r = tx.objectStore('msgs').index('conv').getAll(convId);
        r.onsuccess = () => res(r.result);
        tx.onerror = () => rej(tx.error);
      });
      return items.sort((a, b) => a.id - b.id);
    },
    addMsg(msg) {
      return new Promise((res, rej) => {
        const tx = db.transaction(['msgs'], 'readwrite');
        const r = tx.objectStore('msgs').add(msg);
        r.onsuccess = () => { msg.id = r.result; res(msg); };
        tx.onerror = () => rej(tx.error);
      });
    },
    deleteMsg(id) {
      return run(['msgs'], 'readwrite', (tx) => tx.objectStore('msgs').delete(id));
    },
    deleteConv(id) {
      return new Promise((res, rej) => {
        const tx = db.transaction(['convs', 'msgs'], 'readwrite');
        tx.objectStore('convs').delete(id);
        const cur = tx.objectStore('msgs').index('conv').openKeyCursor(IDBKeyRange.only(id));
        cur.onsuccess = () => {
          const c = cur.result;
          if (c) { tx.objectStore('msgs').delete(c.primaryKey); c.continue(); }
        };
        tx.oncomplete = () => res();
        tx.onerror = () => rej(tx.error);
      });
    },
  };

  // ----------------------------------------------------------------------------------------------- markdown (DOM only)
  function inline(parent, text) {
    const re = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\*[^*\s][^*\n]*\*)|(\[[^\]\n]+\]\((https?:\/\/[^\s)]+)\))/g;
    let last = 0, m;
    while ((m = re.exec(text)) !== null) {
      if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      let node;
      if (m[1]) { node = document.createElement('code'); node.textContent = m[1].slice(1, -1); }
      else if (m[2]) { node = document.createElement('strong'); inline(node, m[2].slice(2, -2)); }
      else if (m[3]) { node = document.createElement('em'); inline(node, m[3].slice(1, -1)); }
      else {
        node = document.createElement('a');
        node.href = m[5]; node.target = '_blank'; node.rel = 'noopener noreferrer nofollow';
        node.textContent = m[4].slice(1, m[4].indexOf(']('));
      }
      parent.appendChild(node);
      last = re.lastIndex;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  function renderMarkdown(el, src) {
    el.textContent = '';
    const lines = String(src || '').replace(/\r\n/g, '\n').split('\n');
    const isList = (l) => /^\s*([-*+]|\d+[.)])\s+/.test(l);
    const isTableSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l || '');
    const blockStart = (l, next) => /^```/.test(l) || /^#{1,4}\s/.test(l) || isList(l) || /^>\s?/.test(l) ||
      /^(-{3,}|\*{3,})\s*$/.test(l) || (l.includes('|') && isTableSep(next));
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (/^```/.test(line)) {
        const code = [];
        i++;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) { code.push(lines[i]); i++; }
        i++;
        const pre = document.createElement('pre'), c = document.createElement('code');
        c.textContent = code.join('\n');
        pre.appendChild(c); el.appendChild(pre);
        continue;
      }
      if (/^\s*$/.test(line)) { i++; continue; }
      let m = line.match(/^(#{1,4})\s+(.*)$/);
      if (m) {
        const h = document.createElement('h' + (m[1].length + 2));
        inline(h, m[2]); el.appendChild(h); i++;
        continue;
      }
      if (/^(-{3,}|\*{3,})\s*$/.test(line)) { el.appendChild(document.createElement('hr')); i++; continue; }
      if (isList(line)) {
        const ordered = /^\s*\d/.test(line);
        const list = document.createElement(ordered ? 'ol' : 'ul');
        while (i < lines.length && isList(lines[i])) {
          const li = document.createElement('li');
          inline(li, lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, ''));
          list.appendChild(li); i++;
        }
        el.appendChild(list);
        continue;
      }
      if (/^>\s?/.test(line)) {
        const q = document.createElement('blockquote'), parts = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) { parts.push(lines[i].replace(/^>\s?/, '')); i++; }
        inline(q, parts.join('\n')); el.appendChild(q);
        continue;
      }
      if (line.includes('|') && isTableSep(lines[i + 1])) {
        const cells = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((s) => s.trim());
        const table = document.createElement('table'), head = document.createElement('tr');
        cells(line).forEach((t) => { const th = document.createElement('th'); inline(th, t); head.appendChild(th); });
        table.appendChild(head);
        i += 2;
        while (i < lines.length && lines[i].includes('|') && !/^\s*$/.test(lines[i])) {
          const tr = document.createElement('tr');
          cells(lines[i]).forEach((t) => { const td = document.createElement('td'); inline(td, t); tr.appendChild(td); });
          table.appendChild(tr); i++;
        }
        el.appendChild(table);
        continue;
      }
      const para = [];
      while (i < lines.length && !/^\s*$/.test(lines[i]) && (para.length === 0 || !blockStart(lines[i], lines[i + 1]))) {
        para.push(lines[i]); i++;
      }
      const p = document.createElement('p');
      para.forEach((t, k) => { if (k) p.appendChild(document.createElement('br')); inline(p, t); });
      el.appendChild(p);
    }
  }

  // ----------------------------------------------------------------------------------------------- images
  function mimeOf(b64) {
    return b64.startsWith('iVBOR') ? 'image/png' : 'image/jpeg';
  }
  const dataUrl = (b64) => 'data:' + mimeOf(b64) + ';base64,' + b64;

  async function prepareImage(file) {
    const bmp = await createImageBitmap(file);
    const scale = Math.min(1, MAX_IMAGE_SIDE / Math.max(bmp.width, bmp.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bmp.width * scale));
    canvas.height = Math.max(1, Math.round(bmp.height * scale));
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.85);
  }
  function imageSize(url) {
    return new Promise((res, rej) => {
      const img = new Image();
      img.onload = () => res({ w: img.naturalWidth, h: img.naturalHeight });
      img.onerror = () => rej(new Error('Не удалось прочитать изображение'));
      img.src = url;
    });
  }
  const rawB64 = (url) => url.slice(url.indexOf(',') + 1);

  async function jfetch(url, opts) {
    let res;
    try { res = await fetch(url, opts); } catch (e) { if (e.name === 'AbortError') throw e; throw new Error('Нет связи с сервером: ' + e.message); }
    if (res.status === 401) throw new Error('Сервер отклонил ключ (401). Укажите ключ в настройках.');
    if (!res.ok) throw new Error('Ошибка сервера ' + res.status + ': ' + (await res.text()).slice(0, 300));
    return res.json();
  }

  // Параметры команды: /image [--png] [WxH] описание
  function parseImageCommand(text) {
    let rest = text.trim().replace(/^\/image\s*/i, '');
    const opts = { png: false, size: '', prompt: '' };
    if (rest.startsWith('--png ')) { opts.png = true; rest = rest.slice(6).trim(); }
    const first = rest.split(/\s+/)[0] || '';
    if (/^\d+\s*[x×х*]\s*\d+$/i.test(first)) { opts.size = first.toLowerCase().replace(/[×х*]/g, 'x'); rest = rest.slice(first.length).trim(); }
    opts.prompt = rest;
    if (!opts.prompt) throw new Error('После /image укажите описание изображения.');
    return opts;
  }

  // Задача на sd-server: capabilities → img_gen → опрос jobs/<id> с превью; отмена и ошибки как в приложении
  async function generateImage(opts, ref, onProgress, signal) {
    const base = imageBase();
    onProgress('Изображение: подключаюсь к серверу…', 0, 0);
    const caps = await jfetch(base + '/sdcpp/v1/capabilities', { headers: authHeaders(false), signal });
    const format = opts.png ? 'png' : 'jpeg';
    const formats = (caps.output_formats_by_mode && caps.output_formats_by_mode.img_gen) || caps.output_formats;
    if (Array.isArray(formats) && !formats.includes(format)) throw new Error('sd-server не поддерживает формат ' + format + '.');
    const lim = caps.limits || {};
    if (!('min_width' in lim && 'max_width' in lim && 'min_height' in lim && 'max_height' in lim)) throw new Error('sd-server не сообщил допустимые размеры.');
    let w = 1024, h = 1024;
    if (opts.size) {
      const p = opts.size.toLowerCase().split('x');
      w = parseInt(p[0], 10); h = parseInt(p[1], 10);
    } else if (ref) {
      const s = await imageSize(ref);
      w = Math.round(s.w / 32) * 32; h = Math.round(s.h / 32) * 32;
    }
    if (!(w >= lim.min_width && w <= lim.max_width && h >= lim.min_height && h <= lim.max_height && w % 32 === 0 && h % 32 === 0)) {
      throw new Error('Размер должен быть кратен 32: ширина ' + lim.min_width + '–' + lim.max_width + ', высота ' + lim.min_height + '–' + lim.max_height + '.');
    }
    const body = {
      prompt: opts.prompt, width: w, height: h, batch_count: 1, output_format: format, output_compression: 85,
      preview: Array.isArray(caps.preview_modes) && caps.preview_modes.includes('proj') ? 'proj' : 'none', preview_interval: 1,
    };
    if (ref) body.ref_images = [rawB64(ref)];
    // отправку не повторяем: таймаут мог значить, что сервер уже принял задачу
    const job = await jfetch(base + '/sdcpp/v1/img_gen', { method: 'POST', headers: authHeaders(true), body: JSON.stringify(body), signal });
    const id = job.id;
    if (!id || !/^[A-Za-z0-9_-]+$/.test(id)) throw new Error('sd-server не вернул корректный id задачи.');
    let finished = false, failures = 0;
    const started = Date.now();
    try {
      while (true) {
        if (signal.aborted) throw new DOMException('aborted', 'AbortError');
        if (Date.now() - started > 15 * 60 * 1000) throw new Error('Истекло время ожидания изображения (15 минут).');
        let j;
        try {
          j = await jfetch(base + '/sdcpp/v1/jobs/' + id, { headers: authHeaders(false), signal });
          failures = 0;
        } catch (e) {
          if (e.name === 'AbortError') throw e;
          if (++failures >= 6) throw e;
          onProgress('Связь потеряна, восстанавливаю задачу…', 0, 0);
          await sleep(1000, signal);
          continue;
        }
        if (j.status === 'completed') {
          const img = j.result && j.result.images && j.result.images[0];
          if (!img || !img.b64_json) throw new Error('В завершённой задаче нет изображения.');
          finished = true;
          return dataUrl(img.b64_json);
        }
        if (j.status === 'failed' || j.status === 'cancelled') {
          finished = true;
          throw new Error('Генерация: ' + ((j.error && j.error.message) || j.status));
        }
        const pv = j.preview || {};
        if (pv.total_steps > 0) onProgress('Рисую: шаг ' + (pv.step || 0) + ' из ' + pv.total_steps, pv.step || 0, pv.total_steps, pv.b64_json ? dataUrl(pv.b64_json) : '');
        else onProgress(j.status === 'generating' ? 'Изображение: генерация…' : 'Изображение в очереди…', 0, 0);
        await sleep(1000, signal);
      }
    } finally {
      if (!finished) {
        // «Стоп» или ошибка связи: просим сервер отменить задачу, сбой отмены не важен
        fetch(base + '/sdcpp/v1/jobs/' + id + '/cancel', { method: 'POST', headers: authHeaders(true), body: '{}' }).catch(() => {});
      }
    }
  }
  function sleep(ms, signal) {
    return new Promise((res, rej) => {
      const t = setTimeout(res, ms);
      signal.addEventListener('abort', () => { clearTimeout(t); rej(new DOMException('aborted', 'AbortError')); }, { once: true });
    });
  }

  // ----------------------------------------------------------------------------------------------- chat API
  const IMAGE_TOOL = {
    type: 'function',
    function: {
      name: 'generate_image',
      description: 'Create an image or edit the photo attached to the current user message. Use only when the user asks to create or edit an image. ' +
        'Write a detailed prompt in English or Chinese; put exact text to appear in the picture in quotation marks. One image per user request.',
      parameters: {
        type: 'object',
        properties: {
          prompt: { type: 'string' },
          size: { type: 'string', description: 'Optional WIDTHxHEIGHT, multiples of 32; default 1024x1024, or reference dimensions for editing' },
          transparent: { type: 'boolean', description: 'True for transparent PNG background' },
        },
        required: ['prompt'],
      },
    },
  };

  let modelCache = '';
  async function resolveModel() {
    if (settings.model) return settings.model;
    if (modelCache) return modelCache;
    const data = await jfetch(apiBase() + '/v1/models', { headers: authHeaders(false) });
    if (!data.data || !data.data.length) throw new Error('Сервер не вернул ни одной модели. Укажите модель в настройках.');
    modelCache = data.data[0].id;
    return modelCache;
  }

  // Поток SSE: куски ответа и размышлений уходят в обработчики, вызовы инструментов собираются по индексу
  async function streamChat(messages, useTools, handlers, signal) {
    const body = { model: await resolveModel(), messages, stream: true, stream_options: { include_usage: true } };
    if (settings.thinking === 'off') body.chat_template_kwargs = { enable_thinking: false };
    else if (settings.thinking) body.reasoning_effort = settings.thinking;
    if (useTools) body.tools = [IMAGE_TOOL];
    let res;
    try {
      res = await fetch(apiBase() + '/v1/chat/completions', { method: 'POST', headers: authHeaders(true), body: JSON.stringify(body), signal });
    } catch (e) {
      if (e.name === 'AbortError') throw e;
      throw new Error('Нет связи с сервером: ' + e.message);
    }
    if (res.status === 401) throw new Error('Сервер отклонил ключ (401). Укажите ключ в настройках.');
    if (!res.ok) {
      const t = (await res.text()).slice(0, 300);
      if ([400, 415, 422].includes(res.status) && messages.some((m) => Array.isArray(m.content))) {
        throw new Error('Сервер не принял запрос с фото. Проверьте поддержку изображений моделью. ' + t);
      }
      throw new Error('Ошибка сервера ' + res.status + ': ' + t);
    }
    const out = { calls: [], finish: '', done: false, text: '' };
    const dec = new TextDecoder();
    const reader = res.body.getReader();
    let buf = '';
    const handle = (line) => {
      if (!line.startsWith('data:')) return;
      const payload = line.slice(5).trim();
      if (payload === '[DONE]') { out.done = true; return; }
      if (!payload) return;
      let j;
      try { j = JSON.parse(payload); } catch (e) { return; }
      if (j.error && j.error.message) throw new Error('Сервер прервал ответ: ' + j.error.message);
      const ch = j.choices && j.choices[0];
      if (!ch) return;
      const d = ch.delta || {};
      const think = d.reasoning || d.reasoning_content;
      if (think) handlers.onThink(think);
      if (d.content) { out.text += d.content; handlers.onText(d.content); }
      (d.tool_calls || []).forEach((c) => {
        const k = c.index || 0;
        out.calls[k] = out.calls[k] || { id: '', name: '', args: '' };
        if (c.id) out.calls[k].id = c.id;
        if (c.function && c.function.name) out.calls[k].name = c.function.name;
        if (c.function && c.function.arguments) out.calls[k].args += c.function.arguments;
      });
      if (ch.finish_reason) out.finish = ch.finish_reason;
    };
    try {
      while (true) {
        const r = await reader.read();
        if (r.done) break;
        buf += dec.decode(r.value, { stream: true });
        let nl;
        while ((nl = buf.indexOf('\n')) >= 0) { handle(buf.slice(0, nl).replace(/\r$/, '')); buf = buf.slice(nl + 1); }
      }
      if (buf) handle(buf);
    } catch (e) {
      if (e.name === 'AbortError') throw e;
      const err = new Error(e.message.startsWith('Сервер') ? e.message : 'Соединение оборвалось: ' + e.message);
      err.partial = out.text;
      throw err;
    }
    if (!out.done && !out.finish) { const err = new Error('Соединение оборвалось до конца ответа'); err.partial = out.text; throw err; }
    out.calls = out.calls.filter((c) => c && c.name);
    return out;
  }

  // ----------------------------------------------------------------------------------------------- state and UI
  let conv = null;          // текущий диалог {id, title, updated}
  let messages = [];        // сообщения диалога {id, role, content, image}
  let busy = false;
  let controller = null;
  let pendingImages = [];   // прикреплённые, но ещё не отправленные изображения (dataURL)
  let viewerImage = '';

  const elMessages = $('messages'), elInput = $('input'), elSend = $('btnSend');

  function setStatus(t) { $('status').textContent = t || ''; }
  function nearBottom() { return elMessages.scrollHeight - elMessages.scrollTop - elMessages.clientHeight < 80; }
  function scrollDown(force) { if (force || nearBottom()) elMessages.scrollTop = elMessages.scrollHeight; }

  function makeBubble(role) {
    const el = document.createElement('div');
    el.className = 'msg ' + role;
    const body = document.createElement('div');
    el.appendChild(body);
    elMessages.appendChild(el);
    return { el, body, pic: null, think: null, thinkBody: null, prog: null, err: null, meta: null };
  }
  function setPicture(b, url, preview) {
    if (!b.pic) {
      b.pic = document.createElement('img');
      b.pic.className = 'pic';
      b.pic.addEventListener('click', () => openViewer(b.pic.src));
      b.el.insertBefore(b.pic, b.body);
    }
    b.pic.src = url;
    b.pic.classList.toggle('preview', !!preview);
  }
  function renderMessage(msg) {
    const b = makeBubble(msg.role);
    const imgs = imagesOf(msg);
    if (imgs.length) {
      if (msg.role === 'user') addUserPics(b, imgs);
      else setPicture(b, imgs[0], false);
    }
    if (msg.role === 'assistant') renderMarkdown(b.body, msg.content);
    else b.body.textContent = msg.content;
    return b;
  }
  function renderAll() {
    elMessages.textContent = '';
    messages.forEach(renderMessage);
    showRetry();
    $('title').textContent = conv ? conv.title : 'DgxChat';
    scrollDown(true);
  }
  function showRetry() {
    document.querySelectorAll('.retry').forEach((n) => n.remove());
    if (busy || !messages.length) return;
    const last = messages[messages.length - 1];
    const btn = document.createElement('button');
    btn.className = 'retry';
    btn.textContent = '↻ Повторить';
    btn.addEventListener('click', () => retryLast());
    if (last.role === 'user') elMessages.appendChild(btn);
    else if (last.role === 'assistant') elMessages.appendChild(btn);
  }
  function setBusy(v) {
    busy = v;
    elSend.textContent = v ? 'Стоп' : 'Отправить';
    $('btnAttach').disabled = v;
    if (!v) { setStatus(''); showRetry(); } else document.querySelectorAll('.retry').forEach((n) => n.remove());
  }
  function autoGrow() { elInput.style.height = 'auto'; elInput.style.height = Math.min(elInput.scrollHeight, window.innerHeight * 0.4) + 'px'; }

  // Сообщение хранит список изображений (images); старые записи с одним полем image читаются как список из одного
  const imagesOf = (m) => (m.images && m.images.length ? m.images : (m.image ? [m.image] : []));
  function makePic(url) {
    const img = document.createElement('img');
    img.className = 'pic';
    img.src = url;
    img.addEventListener('click', () => openViewer(url));
    return img;
  }
  function addUserPics(b, urls) {
    const box = document.createElement('div');
    box.className = 'pics';
    urls.forEach((u) => box.appendChild(makePic(u)));
    b.el.insertBefore(box, b.body);
  }
  function renderAttach() {
    const box = $('attach');
    box.textContent = '';
    box.hidden = pendingImages.length === 0;
    pendingImages.forEach((url, i) => {
      const t = document.createElement('div');
      t.className = 'thumb';
      const img = document.createElement('img');
      img.src = url; img.alt = 'Изображение ' + (i + 1);
      img.addEventListener('click', () => openViewer(url));
      const x = document.createElement('button');
      x.textContent = '✕'; x.setAttribute('aria-label', 'Убрать изображение ' + (i + 1));
      x.addEventListener('click', () => { pendingImages.splice(i, 1); renderAttach(); });
      t.appendChild(img); t.appendChild(x);
      box.appendChild(t);
    });
    if (pendingImages.length > 1) {
      const c = document.createElement('span');
      c.className = 'count';
      c.textContent = pendingImages.length + ' из ' + MAX_IMAGES;
      box.appendChild(c);
    }
  }
  function setPending(urls) { pendingImages = urls.slice(0, MAX_IMAGES); renderAttach(); }
  function addPending(url) {
    if (pendingImages.length >= MAX_IMAGES) { setStatus('Не больше ' + MAX_IMAGES + ' изображений в сообщении'); return false; }
    pendingImages.push(url); renderAttach();
    return true;
  }
  // Несколько файлов подряд (вставка, выбор, перетаскивание): по порядку, до предела
  async function attachFiles(files) {
    const list = Array.from(files || []).filter((f) => f && f.type.startsWith('image/'));
    for (const f of list) {
      if (pendingImages.length >= MAX_IMAGES) { setStatus('Не больше ' + MAX_IMAGES + ' изображений в сообщении'); break; }
      try { addPending(await prepareImage(f)); } catch (e) { setStatus('Не удалось прочитать изображение'); }
    }
  }

  // Кэш размышлений и запросов к серверу строит история: старые фото не повторяем, каждый кадр — сотни КБ в каждом запросе
  function buildApiMessages(upTo) {
    const out = [];
    if (settings.system.trim()) out.push({ role: 'system', content: settings.system.trim() });
    // Изображения идут только из последнего сообщения с изображениями (все его картинки): остальные не повторяем
    let lastImg = -1;
    messages.forEach((m, i) => { if (i < upTo && m.role === 'user' && imagesOf(m).length) lastImg = i; });
    messages.slice(0, upTo).forEach((m, i) => {
      const imgs = imagesOf(m);
      if (m.role === 'user') {
        if (imgs.length && i === lastImg) {
          out.push({ role: 'user', content: [{ type: 'text', text: m.content }].concat(imgs.map((u) => ({ type: 'image_url', image_url: { url: u } }))) });
        } else {
          out.push({ role: 'user', content: imgs.length ? '[Прежние изображения не включены в запрос: передаются только изображения последнего сообщения с ними.] ' + m.content : m.content });
        }
      } else {
        out.push({ role: 'assistant', content: m.content || (imgs.length ? 'Изображение создано.' : '') });
      }
    });
    return out;
  }

  async function ensureConv(firstText) {
    if (conv) return;
    const title = firstText.replace(/\s+/g, ' ').trim().slice(0, TITLE_MAX) || 'Новый чат';
    conv = await store.createConv(title);
    $('title').textContent = conv.title;
  }

  async function send() {
    if (busy) { if (controller) controller.abort(); return; }
    let text = elInput.value.trim();
    if (!text && !pendingImages.length) return;
    if (!text) text = pendingImages.length > 1 ? 'Что на этих изображениях?' : 'Что на фото?';
    let cmd = null;
    if (/^\/image(\s|$)/i.test(text)) {
      try { cmd = parseImageCommand(text); } catch (e) { setStatus(e.message); return; }
    }
    const userMsg = { role: 'user', content: text, images: pendingImages.slice(), convId: 0, created: Date.now() };
    try {
      await ensureConv(text);
      userMsg.convId = conv.id;
      await store.addMsg(userMsg);
    } catch (e) { setStatus('Не удалось сохранить: ' + e.message); return; }
    messages.push(userMsg);
    elInput.value = '';
    autoGrow();
    setPending([]);
    renderMessage(userMsg);
    await answer(cmd);
  }

  async function retryLast() {
    if (busy || !messages.length) return;
    if (messages[messages.length - 1].role === 'assistant') {
      const last = messages.pop();
      try { await store.deleteMsg(last.id); } catch (e) { /* не страшно */ }
      renderAll();
    }
    const lastUser = messages[messages.length - 1];
    const cmd = /^\/image(\s|$)/i.test(lastUser.content) ? (() => { try { return parseImageCommand(lastUser.content); } catch (e) { return null; } })() : null;
    await answer(cmd);
  }

  // Ответ на последний вопрос: команда /image — напрямую в sd-server, иначе чат с потоком и инструментом generate_image
  async function answer(cmd) {
    const userMsg = messages[messages.length - 1];
    controller = new AbortController();
    const signal = controller.signal;
    setBusy(true);
    const b = makeBubble('assistant');
    b.body.textContent = 'Думаю…';
    scrollDown(true);
    const result = { content: '', image: '' };
    let renderTimer = 0, thought = '';
    const paint = () => {
      renderTimer = 0;
      if (result.content) renderMarkdown(b.body, result.content);
      else if (thought) b.body.textContent = '';
      if (b.thinkBody) b.thinkBody.textContent = thought;
      scrollDown(false);
    };
    const schedule = () => { if (!renderTimer) renderTimer = setTimeout(paint, 60); };
    const onProgress = (status, step, total, preview) => {
      setStatus(status);
      if (!b.prog) {
        b.prog = document.createElement('div'); b.prog.className = 'prog'; b.prog.appendChild(document.createElement('i'));
        b.el.appendChild(b.prog);
      }
      b.prog.firstChild.style.width = total ? Math.round((step / total) * 100) + '%' : '0';
      if (preview) setPicture(b, preview, true);
      if (!result.content) b.body.textContent = status;
    };
    try {
      if (cmd) {
        // образцом для правки служит первое изображение сообщения (sd-server принимает один образец)
        const img = await generateImage(cmd, imagesOf(userMsg)[0] || '', onProgress, signal);
        result.image = img;
        result.content = 'Изображение создано.';
      } else {
        const apiMessages = buildApiMessages(messages.length);
        let imageDone = false;
        for (let round = 0; round < 3; round++) {
          const base = result.content;
          const handlers = {
            onText: (t) => { result.content += t; setStatus(''); schedule(); },
            onThink: (t) => {
              thought += t;
              if (!b.think) {
                b.think = document.createElement('details'); b.think.className = 'think';
                const s = document.createElement('summary'); s.textContent = 'Размышления';
                b.thinkBody = document.createElement('div');
                b.think.appendChild(s); b.think.appendChild(b.thinkBody);
                b.el.insertBefore(b.think, b.body);
              }
              schedule();
            },
          };
          const r = await streamChat(apiMessages, !imageDone && round < 2, handlers, signal).catch((e) => {
            if (e.partial) result.content = base + e.partial;
            throw e;
          });
          if (!r.calls.length) break;
          // вызов инструмента: generate_image, одна картинка на вопрос
          apiMessages.push({
            role: 'assistant', content: r.text || null,
            tool_calls: r.calls.map((c) => ({ id: c.id, type: 'function', function: { name: c.name, arguments: c.args } })),
          });
          for (const c of r.calls) {
            let toolText;
            if (c.name !== 'generate_image') toolText = 'Неизвестный инструмент: ' + c.name;
            else if (imageDone) toolText = 'Изображение уже создано в этом запросе. Не вызывай инструмент повторно.';
            else {
              try {
                const a = JSON.parse(c.args || '{}');
                if (!String(a.prompt || '').trim()) throw new Error('Нужно описание изображения.');
                const o = { png: !!a.transparent, size: a.size || '', prompt: a.prompt };
                if (a.transparent) o.prompt = 'This is an RGBA image with transparency. ' + o.prompt + ' The background is transparent.';
                imageDone = true;
                result.image = await generateImage(o, imagesOf(userMsg)[0] || '', onProgress, signal);
                setPicture(b, result.image, false);
                toolText = 'Изображение создано и показано пользователю в чате. Кратко подтверди результат; не придумывай URL.';
              } catch (e) {
                if (e.name === 'AbortError') throw e;
                toolText = 'Ошибка генерации изображения: ' + e.message;
              }
            }
            apiMessages.push({ role: 'tool', tool_call_id: c.id, content: toolText });
          }
        }
      }
    } catch (e) {
      if (e.name !== 'AbortError') {
        b.err = document.createElement('div'); b.err.className = 'err';
        b.err.textContent = 'Ошибка: ' + e.message;
        b.el.appendChild(b.err);
      } else if (!result.content && !result.image) {
        b.body.textContent = 'Остановлено.';
      }
    } finally {
      if (renderTimer) clearTimeout(renderTimer);
      paint();
      if (result.image) setPicture(b, result.image, false);
      if (b.prog) b.prog.remove();
      if (result.content || result.image) {
        const msg = { role: 'assistant', content: result.content, image: result.image, convId: conv.id, created: Date.now() };
        try { await store.addMsg(msg); await store.touchConv(conv); } catch (e) { /* ответ уже на экране */ }
        messages.push(msg);
      } else if (!b.err) {
        b.el.remove();
      } else if (!result.content) {
        b.body.textContent = '';
      }
      controller = null;
      setBusy(false);
      refreshList();
    }
  }

  // ----------------------------------------------------------------------------------------------- history drawer
  async function refreshList() {
    const items = await store.listConvs();
    const ul = $('convList');
    ul.textContent = '';
    $('convEmpty').hidden = items.length > 0;
    items.forEach((c) => {
      const li = document.createElement('li');
      if (conv && conv.id === c.id) li.className = 'active';
      const name = document.createElement('div');
      name.className = 'name';
      const b = document.createElement('b'); b.textContent = c.title;
      const s = document.createElement('span'); s.textContent = new Date(c.updated).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
      name.appendChild(b); name.appendChild(s);
      const del = document.createElement('button');
      del.className = 'del'; del.textContent = '✕'; del.setAttribute('aria-label', 'Удалить');
      del.addEventListener('click', async (ev) => {
        ev.stopPropagation();
        if (del.dataset.armed !== '1') { del.dataset.armed = '1'; del.textContent = 'Удалить?'; return; }
        await store.deleteConv(c.id);
        if (conv && conv.id === c.id) { conv = null; messages = []; renderAll(); }
        refreshList();
      });
      li.appendChild(name); li.appendChild(del);
      li.addEventListener('click', async () => {
        if (busy) return;
        conv = c;
        messages = await store.loadMsgs(c.id);
        renderAll();
        toggleDrawer(false);
        refreshList();
      });
      ul.appendChild(li);
    });
  }
  function toggleDrawer(open) {
    $('drawer').hidden = !open;
    $('scrim').hidden = !open;
    if (open) refreshList();
  }
  function newChat() {
    if (busy) return;
    conv = null; messages = []; renderAll(); setPending([]);
    elInput.focus();
  }

  // ----------------------------------------------------------------------------------------------- dialogs
  function openViewer(url) {
    viewerImage = url;
    $('viewerImg').src = url;
    $('viewer').showModal();
  }
  $('viewerClose').addEventListener('click', () => $('viewer').close());
  $('viewerUse').addEventListener('click', () => { addPending(viewerImage); $('viewer').close(); elInput.focus(); });
  $('viewerEdit').addEventListener('click', () => {
    setPending([viewerImage]);
    if (!/^\/image\s/i.test(elInput.value)) elInput.value = '/image ' + elInput.value;
    autoGrow();
    $('viewer').close(); elInput.focus();
  });
  $('viewerSave').addEventListener('click', () => {
    const a = document.createElement('a');
    a.href = viewerImage;
    a.download = 'image' + (viewerImage.startsWith('data:image/png') ? '.png' : '.jpg');
    document.body.appendChild(a); a.click(); a.remove();
  });
  function openSettings() {
    $('setBase').value = settings.base; $('setImageBase').value = settings.imageBase; $('setKey').value = settings.key;
    $('setModel').value = settings.model; $('setSystem').value = settings.system;
    $('settings').showModal();
  }
  $('settings').addEventListener('close', () => {
    if ($('settings').returnValue !== 'ok') return;
    settings.base = $('setBase').value.trim() || '/llm';
    settings.imageBase = $('setImageBase').value.trim();
    settings.key = $('setKey').value.trim();
    settings.model = $('setModel').value.trim();
    settings.system = $('setSystem').value;
    modelCache = '';
    saveSettings();
  });

  // ----------------------------------------------------------------------------------------------- wiring
  elSend.addEventListener('click', send);
  elInput.addEventListener('input', autoGrow);
  elInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && window.matchMedia('(pointer: fine)').matches) { e.preventDefault(); send(); }
  });
  // Вставка из буфера работает на всей странице и принимает несколько изображений подряд (каждая вставка добавляет)
  document.addEventListener('paste', (e) => {
    const files = [];
    const cd = e.clipboardData;
    if (cd) {
      Array.from(cd.files || []).forEach((f) => files.push(f));
      if (!files.length) Array.from(cd.items || []).forEach((it) => { if (it.kind === 'file') { const f = it.getAsFile(); if (f) files.push(f); } });
    }
    if (files.some((f) => f.type.startsWith('image/'))) { e.preventDefault(); attachFiles(files); }
  });
  document.addEventListener('dragover', (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault(); });
  document.addEventListener('drop', (e) => {
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) { e.preventDefault(); attachFiles(e.dataTransfer.files); }
  });
  $('btnAttach').addEventListener('click', () => $('file').click());
  $('file').addEventListener('change', () => { attachFiles($('file').files); $('file').value = ''; });
  $('btnMenu').addEventListener('click', () => toggleDrawer(true));
  $('btnCloseDrawer').addEventListener('click', () => toggleDrawer(false));
  $('scrim').addEventListener('click', () => toggleDrawer(false));
  $('btnNew').addEventListener('click', newChat);
  $('btnSettings').addEventListener('click', openSettings);
  $('thinking').value = settings.thinking;
  $('thinking').addEventListener('change', () => { settings.thinking = $('thinking').value; saveSettings(); });

  (async function init() {
    try {
      db = await openDb();
    } catch (e) {
      setStatus('История недоступна: ' + e.message);
      return;
    }
    const items = await store.listConvs();
    if (items.length) { conv = items[0]; messages = await store.loadMsgs(conv.id); }
    renderAll();
    refreshList();
  })();
})();
