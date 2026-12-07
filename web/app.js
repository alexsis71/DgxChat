/* DgxChat web pilot: a thin client of the server orchestrator on the DGX (tools/sandbox/orchestrator.py).
   History lives in shared chats on the server; an answer is a job whose events are read with resumable long polling,
   so a dropped connection, a locked phone or a closed tab does not interrupt it. No dependencies and no innerHTML:
   model output is rendered through DOM nodes only. */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const modelsPage = new URLSearchParams(location.search).has('models');
  const MAX_IMAGE_SIDE = 1280;
  const TITLE_MAX = 40;
  const MAX_IMAGES = 6;
  const MAX_FILES = 5;
  const MAX_FILE_BYTES = 16 * 1024 * 1024;
  const SOURCES_MARK = '\n\nИсточники:\n';

  // ----------------------------------------------------------------------------------------------- settings
  const DEFAULTS = { base: '/llm', key: '', system: '', thinking: 'medium', imageSize: '', imageBackend: '' };
  let settings = Object.assign({}, DEFAULTS);
  try {
    Object.assign(settings, JSON.parse(localStorage.getItem('dgxchat.settings') || '{}'));
  } catch (e) { /* без хранилища работаем с настройками по умолчанию */ }
  delete settings.model;
  function saveSettings() {
    try { localStorage.setItem('dgxchat.settings', JSON.stringify(settings)); } catch (e) { /* не страшно */ }
  }
  const serverBase = (target) => (target.base || '/llm').replace(/\/+$/, '');
  function authHeaders(json, target = settings) {
    const h = {};
    if (json) h['Content-Type'] = 'application/json';
    if (target.key) h['Authorization'] = 'Bearer ' + target.key;
    return h;
  }

  // ----------------------------------------------------------------------------------------------- server API
  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }
  async function request(method, path, body, signal, raw, target = settings, prefix = '/sandbox') {
    const opts = { method, headers: authHeaders(body !== undefined && !raw, target), signal };
    if (body !== undefined) opts.body = raw ? body : JSON.stringify(body);
    let res;
    try { res = await fetch(serverBase(target) + prefix + path, opts); } catch (e) {
      if (e.name === 'AbortError') throw e;
      throw new ApiError(0, 'Нет связи с сервером: ' + e.message);
    }
    if (res.status === 401) throw new ApiError(401, 'Сервер отклонил ключ (401). Укажите ключ в настройках.');
    if (!res.ok) {
      let msg = '';
      try {
        const error = (await res.json()).error;
        msg = typeof error === 'string' ? error : error?.message || '';
      } catch (e) { /* не JSON */ }
      throw new ApiError(res.status, msg || ('Ошибка сервера ' + res.status));
    }
    return res;
  }
  const api = async (method, path, body, signal) => (await request(method, path, body, signal)).json();
  const sleep = (ms, signal) => new Promise((res, rej) => {
    const t = setTimeout(res, ms);
    if (signal) signal.addEventListener('abort', () => { clearTimeout(t); rej(new DOMException('aborted', 'AbortError')); }, { once: true });
  });

  // Файлы чата (результаты кода, снимки страниц) качаются с заголовком ключа, поэтому <img src> не годится: берём blob
  const blobUrls = new Map();
  async function fileUrl(id) {
    if (blobUrls.has(id)) return blobUrls.get(id);
    const target = settings;
    const res = await request('GET', '/shared/files/' + id, undefined, undefined, true, target);
    const blob = await res.blob();
    if (!sameTarget(settings, target)) throw new DOMException('Account changed', 'AbortError');
    const url = URL.createObjectURL(blob);
    blobUrls.set(id, url);
    return url;
  }
  function b64Blob(b64, type) {
    const bin = atob(b64);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new Blob([arr], { type });
  }
  function saveUrl(url, name) {
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
  }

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

  // Сохранённый ответ может оканчиваться блоком «Источники:» (его добавляет сервер): тело и список ссылок показываются отдельно
  function splitSources(text) {
    const at = text.lastIndexOf(SOURCES_MARK);
    if (at < 0) return { body: text, sources: [] };
    const sources = [];
    text.slice(at + SOURCES_MARK.length).split('\n').forEach((line) => {
      const m = line.match(/^\[\d+\]\s+(.*)\s+—\s+(https?:\/\/\S+)\s*$/);
      if (m) sources.push({ title: m[1], url: m[2] });
    });
    return sources.length ? { body: text.slice(0, at), sources } : { body: text, sources: [] };
  }
  function renderSources(parent, sources) {
    const d = document.createElement('details');
    d.className = 'sources';
    const s = document.createElement('summary');
    s.textContent = 'Источники (' + sources.length + ')';
    d.appendChild(s);
    const ol = document.createElement('ol');
    sources.forEach((src) => {
      const li = document.createElement('li'), a = document.createElement('a');
      a.href = src.url; a.target = '_blank'; a.rel = 'noopener noreferrer nofollow'; a.textContent = src.title || src.url;
      li.appendChild(a); ol.appendChild(li);
    });
    d.appendChild(ol);
    parent.appendChild(d);
  }

  // ----------------------------------------------------------------------------------------------- images
  const mimeOf = (b64) => (b64.startsWith('iVBOR') ? 'image/png' : 'image/jpeg');
  const dataUrl = (b64) => 'data:' + mimeOf(b64) + ';base64,' + b64;
  const IMAGE_NAME = /\.(png|jpe?g|gif|webp|bmp)$/i;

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
  function normalizeImageSize(text) {
    const t = String(text || '').trim().toLowerCase().replace(/[×х*]/g, 'x').replace(/\s+/g, '');
    if (!t) return '';
    const m = t.match(/^(\d{1,5})x(\d{1,5})$/);
    if (!m) return null;
    const w = +m[1], h = +m[2];
    return w >= 64 && w <= 4096 && h >= 64 && h <= 4096 && w % 32 === 0 && h % 32 === 0 ? w + 'x' + h : null;
  }
  const formatSize = (n) => (n < 1024 ? n + ' Б' : n < 1048576 ? Math.round(n / 1024) + ' КБ' : (n / 1048576).toFixed(1).replace('.', ',') + ' МБ');

  // ----------------------------------------------------------------------------------------------- state
  let conv = null;            // текущий чат {id, title}
  let messages = [];          // сообщения чата с сервера {seq, role, content, images, files, docName, pdfName, pdfB64}
  let busy = false;
  let preparing = false;      // создание чата и загрузка вложений до запуска задачи
  let loading = false;        // открываем историю: отправка ждёт её загрузки
  let activeLive = null;
  let controller = null;      // отмена подготовки/чтения на странице (не отмена задачи на сервере)
  let jobId = '';
  let viewToken = 0;          // растёт при смене чата: старое чтение событий больше не трогает страницу
  let interrupted = 0;        // чат, ответ которого оборван: для него предлагается «Дописать»
  let notice = '';            // последняя ошибка задачи (показывается под сообщениями до следующей отправки)
  let lastStats = null;       // итоги последнего ответа {chatId, stats}: подпись «до текста · всего · токены · ток/с»
  let pendingImages = [];     // прикреплённые, но ещё не отправленные изображения (dataURL)
  let pendingFiles = [];      // и файлы (File)
  let viewerImage = '';

  const elMessages = $('messages'), elInput = $('input'), elSend = $('btnSend');

  function setStatus(t) { $('status').textContent = t || ''; }
  function nearBottom() { return elMessages.scrollHeight - elMessages.scrollTop - elMessages.clientHeight < 80; }
  function scrollDown(force) { if (force || nearBottom()) elMessages.scrollTop = elMessages.scrollHeight; }

  function fromRow(r) {
    return {
      seq: r.seq, role: r.role === 1 ? 'user' : 'assistant', content: r.content || '',
      images: (r.image_base64 || '').split('\n').filter(Boolean).map(dataUrl),
      files: r.files || [], docName: r.doc_name || '', pdfName: r.file_name || '', pdfB64: r.file_base64 || '',
    };
  }
  async function loadMessages(chatId, signal) {
    const data = await api('GET', '/shared/chats/' + chatId + '/messages', undefined, signal);
    return data.messages.filter((m) => m.role === 1 || m.role === 2).map(fromRow);
  }

  // ----------------------------------------------------------------------------------------------- rendering
  function makeBubble(role) {
    const el = document.createElement('div');
    el.className = 'msg ' + role;
    const body = document.createElement('div');
    el.appendChild(body);
    const attachments = document.createElement('div');
    attachments.className = 'attachments';
    el.appendChild(attachments);
    elMessages.appendChild(el);
    return { el, body, attachments, pic: null, think: null, thinkBody: null, prog: null, err: null };
  }
  function setPicture(b, url, preview) {
    if (!b.pic) {
      b.pic = document.createElement('img');
      b.pic.className = 'pic';
      b.pic.addEventListener('click', () => openViewer(b.pic.src));
      b.attachments.appendChild(b.pic);
    }
    b.pic.src = url;
    b.pic.classList.toggle('preview', !!preview);
  }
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
    b.attachments.appendChild(box);
  }
  function fileChip(name, size, onClick) {
    const btn = document.createElement('button');
    btn.className = 'fchip';
    btn.textContent = '📎 ' + name + (size ? ' · ' + formatSize(size) : '');
    btn.addEventListener('click', onClick);
    return btn;
  }
  // Файлы сообщения: картинки показываются превью, остальное — кнопки «скачать»
  function addFiles(b, msg) {
    const box = document.createElement('div');
    box.className = 'files';
    msg.files.forEach((f) => {
      if (IMAGE_NAME.test(f.name)) {
        const img = makePic('');
        img.removeAttribute('src');
        img.alt = f.name;
        box.appendChild(img);
        fileUrl(f.id).then((url) => { img.src = url; img.onclick = () => openViewer(url); }).catch(() => {
          img.replaceWith(fileChip(f.name, f.size, async () => saveUrl(await fileUrl(f.id), f.name)));
        });
      } else {
        box.appendChild(fileChip(f.name, f.size, async () => { try { saveUrl(await fileUrl(f.id), f.name); } catch (e) { setStatus(e.message); } }));
      }
    });
    if (msg.pdfName && msg.pdfB64) {
      box.appendChild(fileChip(msg.pdfName, 0, () => saveUrl(URL.createObjectURL(b64Blob(msg.pdfB64, 'application/pdf')), msg.pdfName)));
    }
    if (box.childNodes.length) b.attachments.appendChild(box);
  }
  function renderMessage(msg) {
    const b = makeBubble(msg.role);
    if (msg.images.length) {
      if (msg.role === 'user') addUserPics(b, msg.images);
      else setPicture(b, msg.images[0], false);
    }
    if (msg.role === 'user' && msg.docName) {
      const d = document.createElement('div');
      d.className = 'doc'; d.textContent = '📄 ' + msg.docName;
      b.attachments.appendChild(d);
    }
    if (msg.role === 'assistant') {
      const parts = splitSources(msg.content);
      renderMarkdown(b.body, parts.body);
      if (parts.sources.length) renderSources(b.el, parts.sources);
    } else {
      b.body.textContent = msg.content;
    }
    if (msg.files.length || msg.pdfName) addFiles(b, msg);
    return b;
  }
  // Подпись под последним ответом: как в приложении («до текста X с · всего Y с»), плюс число токенов и скорость, если модель прислала usage
  function footerText(st) {
    const sec = (ms) => (ms / 1000).toFixed(1).replace('.', ',') + ' с';
    const parts = [];
    if (st.first_ms >= 0) parts.push('до текста ' + sec(st.first_ms));
    parts.push('всего ' + sec(st.total_ms));
    if (st.tokens > 0) parts.push(st.tokens.toLocaleString('ru-RU') + ' ток.');
    const gen = st.total_ms - st.tool_ms;
    if (st.tokens > 0 && gen > 500) parts.push('~' + Math.round(st.tokens * 1000 / gen) + ' ток/с');
    return parts.join(' · ');
  }
  function renderAll() {
    elMessages.textContent = '';
    const bubbles = messages.map(renderMessage);
    const lastMsg = messages[messages.length - 1];
    if (lastStats && conv && lastStats.chatId === conv.id && lastMsg && lastMsg.role === 'assistant') {
      const f = document.createElement('div');
      f.className = 'meta';
      f.textContent = footerText(lastStats.stats);
      bubbles[bubbles.length - 1].el.appendChild(f);
    }
    if (notice) {
      const n = document.createElement('div');
      n.className = 'notice';
      n.textContent = notice;
      elMessages.appendChild(n);
    }
    showActions();
    $('title').textContent = conv ? conv.title : 'DgxChat';
    scrollDown(true);
  }
  // Кнопки под последним сообщением: «Повторить» и, если ответ оборван, «Дописать»
  function showActions() {
    document.querySelectorAll('.retry').forEach((n) => n.remove());
    if (busy || loading || !conv || !messages.length) return;
    const last = messages[messages.length - 1];
    const add = (text, fn) => {
      const btn = document.createElement('button');
      btn.className = 'retry';
      btn.textContent = text;
      btn.addEventListener('click', fn);
      elMessages.appendChild(btn);
    };
    add('↻ Повторить', retryLast);
    if (last.role === 'assistant' && interrupted === conv.id && !last.files.length && !last.images.length && !last.pdfName) {
      add('↪ Дописать', continueLast);
    }
  }
  function setBusy(v) {
    busy = v;
    elSend.textContent = v ? 'Стоп' : 'Отправить';
    $('btnAttach').disabled = v;
    if (!v) { setStatus(''); showActions(); } else document.querySelectorAll('.retry').forEach((n) => n.remove());
  }
  function stopLive(live) {
    if (!live) return;
    clearTimeout(live.timer);
    clearInterval(live.tick);
    clearTimeout(live.pipTimer);
    if (live.pipButtons) live.pipButtons.forEach((button) => { button.disabled = true; });
    if (activeLive === live) activeLive = null;
  }
  // Любой переход инвалидирует старые загрузки, даже если задача ещё не успела начаться.
  function leaveView() {
    const view = ++viewToken;
    if (controller) controller.abort();
    controller = null; jobId = '';
    stopLive(activeLive);
    preparing = false; loading = false;
    elSend.disabled = false;
    setBusy(false);
    return view;
  }
  function autoGrow() { elInput.style.height = 'auto'; elInput.style.height = Math.min(elInput.scrollHeight, window.innerHeight * 0.4) + 'px'; }

  // ----------------------------------------------------------------------------------------------- attachments
  function renderAttach() {
    const box = $('attach');
    box.textContent = '';
    box.hidden = pendingImages.length === 0 && pendingFiles.length === 0;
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
    pendingFiles.forEach((f, i) => {
      const t = document.createElement('div');
      t.className = 'thumb file';
      const label = document.createElement('span');
      label.textContent = '📎 ' + f.name + ' · ' + formatSize(f.size);
      const x = document.createElement('button');
      x.textContent = '✕'; x.setAttribute('aria-label', 'Убрать файл ' + f.name);
      x.addEventListener('click', () => { pendingFiles.splice(i, 1); renderAttach(); });
      t.appendChild(label); t.appendChild(x);
      box.appendChild(t);
    });
  }
  function setPending(urls) { pendingImages = urls.slice(0, MAX_IMAGES); renderAttach(); }
  function addPending(url) {
    if (pendingImages.length >= MAX_IMAGES) { setStatus('Не больше ' + MAX_IMAGES + ' изображений в сообщении'); return false; }
    pendingImages.push(url); renderAttach();
    return true;
  }
  // Несколько файлов подряд (вставка, выбор, перетаскивание): изображения уменьшаются и идут в модель, остальное — файлы чата
  async function attachFiles(files) {
    for (const f of Array.from(files || [])) {
      if (!f) continue;
      if (f.type.startsWith('image/')) {
        if (pendingImages.length >= MAX_IMAGES) { setStatus('Не больше ' + MAX_IMAGES + ' изображений в сообщении'); continue; }
        try { addPending(await prepareImage(f)); } catch (e) { setStatus('Не удалось прочитать изображение'); }
      } else if (pendingFiles.length >= MAX_FILES) {
        setStatus('Не больше ' + MAX_FILES + ' файлов в сообщении');
      } else if (f.size > MAX_FILE_BYTES) {
        setStatus('Файл ' + f.name + ' больше 16 МБ');
      } else if (f.size === 0) {
        setStatus('Файл ' + f.name + ' пустой');
      } else {
        pendingFiles.push(f); renderAttach();
      }
    }
  }

  // ----------------------------------------------------------------------------------------------- jobs
  async function ensureConv(firstText, chat, signal) {
    if (chat) return chat;
    // как сервер называет новый чат: начало первого вопроса; по такому названию он потом даёт чату название по смыслу
    const text = firstText.replace(/\s+/g, ' ').trim();
    const title = (text.slice(0, TITLE_MAX) + (text.length > TITLE_MAX ? '…' : '')) || 'Новый чат';
    return api('POST', '/shared/chats', { title }, signal);
  }

  async function send() {
    if (busy) { stopJob(); return; }
    if (loading) return;
    let text = elInput.value.trim();
    if (!text && !pendingImages.length && !pendingFiles.length) return;
    if (!text) text = pendingImages.length > 1 ? 'Что на этих изображениях?' : pendingImages.length ? 'Что на фото?' : 'Посмотри приложенные файлы.';
    const images = pendingImages.slice(), files = pendingFiles.slice();
    const chat = conv;
    const view = leaveView(), ctl = new AbortController();
    controller = ctl;
    const current = () => view === viewToken && !ctl.signal.aborted;
    preparing = true;
    setBusy(true);
    const ids = [];
    let model;
    try {
      model = await chatModel(text, ctl.signal);
      if (!current()) return;
      const target = await ensureConv(text, chat, ctl.signal);
      if (!current()) return;
      conv = target;
      $('title').textContent = target.title;
      if (files.length) setStatus('Загружаю файлы…');
      for (const f of files) {
        const saved = await (await request('PUT', '/shared/chats/' + target.id + '/files?name=' + encodeURIComponent(f.name), f, ctl.signal, true)).json();
        if (!current()) return;
        ids.push(saved.id);
      }
    } catch (e) {
      if (current()) {
        preparing = false; controller = null;
        setBusy(false);
        if (e.name !== 'AbortError') setStatus(e.message);
      }
      return;
    }
    if (!current()) return;
    const userMsg = {
      seq: 0, role: 'user', content: text, images, docName: '', pdfName: '', pdfB64: '',
      files: files.map((f, i) => ({ id: ids[i], name: f.name, size: f.size })),
    };
    const body = { text, images: userMsg.images, files: ids };
    messages.push(userMsg);
    elInput.value = '';
    autoGrow();
    setPending([]);
    pendingFiles = []; renderAttach();
    notice = '';
    renderAll();
    preparing = false;
    await runJob(body, '', model);
  }

  async function retryLast() {
    if (busy || loading || !conv || !messages.length) return;
    if (messages[messages.length - 1].role === 'assistant') messages.pop();
    notice = '';
    renderAll();
    await runJob({ retry: true }, '');
  }

  async function continueLast() {
    if (busy || loading || !conv || !messages.length) return;
    const last = messages[messages.length - 1];
    if (last.role !== 'assistant') return;
    messages.pop();
    notice = '';
    renderAll();
    await runJob({ continue: true }, splitSources(last.content).body);
  }

  async function stopJob() {
    if (preparing) { leaveView(); setStatus('Отправка отменена.'); return; }
    if (!jobId) return;
    setStatus('Останавливаю…');
    try { await api('POST', '/shared/jobs/' + jobId + '/cancel', {}); } catch (e) { if (controller) controller.abort(); }
  }

  // Пузырь идущего ответа: куски текста и размышлений рисуются с задержкой, чтобы не перерисовывать на каждый токен
  function liveBubble(base) {
    const b = makeBubble('assistant');
    const live = { b, content: base || '', thought: '', timer: 0, image: '', done: null, errors: [], status: '', startedAt: Date.now(),
      synced: false, tick: 0, baseLen: (base || '').length };
    // Строка состояния над текстом (как в приложении): крутилка, что делает модель, время и примерное число токенов
    b.head = document.createElement('div');
    b.head.className = 'live';
    const spin = document.createElement('span');
    spin.className = 'spin';
    b.headText = document.createElement('span');
    b.head.appendChild(spin); b.head.appendChild(b.headText);
    b.el.insertBefore(b.head, b.body);
    live.updateHead = () => {
      const sec = Math.max(0, Math.floor((Date.now() - live.startedAt) / 1000));
      const label = live.status || (live.content.length > live.baseLen ? 'Пишу' : live.thought ? 'Размышляю' : 'Жду ответ');
      let text = label + ' ' + Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0');
      // usage приходит в конце, на лету токены оцениваем по длине (размышления ~2,5 символа на токен, русский текст ~3,5) и округляем, чтобы число не мелькало
      let tokens = Math.round(live.thought.length / 2.5 + Math.max(0, live.content.length - live.baseLen) / 3.5);
      if (!live.status && tokens > 0) {
        tokens = tokens >= 1000 ? Math.round(tokens / 100) * 100 : Math.round(tokens / 10) * 10;
        text += ' · ~' + tokens.toLocaleString('ru-RU') + ' ток.';
      }
      b.headText.textContent = text;
    };
    live.updateHead();
    live.tick = setInterval(live.updateHead, 1000);
    const paint = () => {
      live.timer = 0;
      if (live.content) renderMarkdown(b.body, live.content);
      else if (live.thought) b.body.textContent = '';
      if (b.thinkBody) b.thinkBody.textContent = live.thought;
      live.updateHead();
      scrollDown(false);
    };
    live.paint = paint;
    live.schedule = () => { if (!live.timer) live.timer = setTimeout(paint, 60); };
    if (live.content) paint();
    live.progress = (status, step, total, preview) => {
      live.status = status;
      live.updateHead();
      setStatus(status);
      if (!b.prog) {
        b.prog = document.createElement('div'); b.prog.className = 'prog'; b.prog.appendChild(document.createElement('i'));
        b.el.appendChild(b.prog);
      }
      b.prog.firstChild.style.width = total ? Math.round((step / total) * 100) + '%' : '0';
      if (preview) setPicture(b, preview, true);
    };
    live.think = (text) => {
      live.thought += text;
      live.status = '';
      if (!b.think) {
        b.think = document.createElement('details'); b.think.className = 'think';
        const s = document.createElement('summary'); s.textContent = 'Размышления';
        b.thinkBody = document.createElement('div');
        b.think.appendChild(s); b.think.appendChild(b.thinkBody);
        b.el.insertBefore(b.think, b.body);
      }
      live.schedule();
    };
    return live;
  }

  function showPipApproval(plan, live) {
    if (live.pipId === plan.id) return;
    live.pipId = plan.id;
    const box = document.createElement('section');
    box.className = 'pip-approval';
    const title = document.createElement('strong');
    title.textContent = 'Разрешить установку Python-пакетов в этом диалоге?';
    const list = document.createElement('pre');
    list.textContent = plan.pins.join('\n');
    const detail = document.createElement('p');
    detail.textContent = 'PyPI · скачано ' + Math.ceil(plan.download_bytes / 1048576) + ' MiB · после установки около ' +
      Math.ceil(plan.installed_bytes_estimate / 1048576) + ' MiB. На ответ отведено 120 секунд.';
    box.append(title, list, detail);
    const buttons = [];
    const decide = async (action, remember) => {
      if (activeLive !== live || live.done || Date.now() >= plan.expires * 1000 || buttons.some((button) => button.disabled)) return;
      buttons.forEach((button) => { button.disabled = true; });
      try {
        await api('POST', '/shared/pip/' + plan.id + '/' + action, { session: plan.session, remember });
        detail.textContent = action === 'approve' ? 'Установка согласована.' : 'Установка отклонена.';
        clearTimeout(live.pipTimer);
      } catch (error) {
        detail.textContent = error.message;
        if ((!error.status || error.status >= 500 || error.status === 429) &&
            !live.done && activeLive === live && Date.now() < plan.expires * 1000) {
          buttons.forEach((button) => { button.disabled = false; });
        }
      }
    };
    [['Установить один раз', 'approve', false], ['Эти версии на диалог', 'approve', true], ['Отказать', 'deny', false]]
      .forEach(([label, action, remember]) => {
        const button = document.createElement('button');
        button.textContent = label;
        button.addEventListener('click', () => decide(action, remember));
        buttons.push(button);
        box.appendChild(button);
      });
    live.pipButtons = buttons;
    live.pipTimer = setTimeout(() => {
      buttons.forEach((button) => { button.disabled = true; });
      detail.textContent = 'Время подтверждения истекло.';
    }, Math.max(0, plan.expires * 1000 - Date.now()));
    live.b.el.appendChild(box);
    scrollDown(false);
  }

  function handleEvent(ev, live) {
    switch (ev.t) {
      case 'status': live.progress(ev.text, 0, 0); break;
      case 'think': live.think(ev.text); break;
      case 'delta': live.content += ev.text; live.status = ''; setStatus(''); live.schedule(); break;
      case 'preview': if (ev.b64) live.progress('Рисую: шаг ' + ev.step + ' из ' + ev.total, ev.step, ev.total, dataUrl(ev.b64)); break;
      case 'image': live.image = dataUrl(ev.b64); setPicture(live.b, live.image, false); break;
      case 'file': setStatus('Файл: ' + ev.name); break;
      case 'pip_approval': showPipApproval(ev.plan, live); break;
      case 'pip_state':
        if (live.pipId === ev.id && ev.state !== 'approval_required') {
          clearTimeout(live.pipTimer);
          live.pipButtons.forEach((button) => { button.disabled = true; });
        }
        break;
      case 'error': live.errors.push(ev.text); break;
      case 'done': live.done = ev; break;
      default: break;
    }
  }

  // Читает события задачи, пока она не закончится. Обрыв связи не страшен: задача идёт на сервере, чтение возобновляется с того же места
  async function follow(id, live, view, signal) {
    let after = 0, fails = 0;
    while (true) {
      if (view !== viewToken) return false;
      let r;
      try {
        r = await api('GET', '/shared/jobs/' + id + '/events?after=' + after + '&wait=20', undefined, signal);
        fails = 0;
      } catch (e) {
        if (e.name === 'AbortError' || view !== viewToken) return false;
        if (e.status === 404) { live.errors.push('Задача потеряна: сервер перезапускался. Ответ мог не сохраниться.'); return true; }
        if (e.status === 401) { live.errors.push(e.message); return true; }
        fails++;
        setStatus('Связь потеряна, восстанавливаю…');
        try { await sleep(Math.min(1000 * fails, 5000), signal); } catch (x) { return false; }
        continue;
      }
      if (view !== viewToken || signal.aborted) return false;
      if (!live.synced && typeof r.elapsed_ms === 'number') { live.startedAt = Date.now() - r.elapsed_ms; live.synced = true; }
      r.events.forEach((ev) => handleEvent(ev, live));
      after = r.next;
      if (r.done) return true;
    }
  }

  async function runJob(extra, base, resolvedModel) {
    const chatId = conv.id;
    const view = leaveView(), ctl = new AbortController();
    controller = ctl;
    lastStats = null;
    setBusy(true);
    const live = liveBubble(base);
    activeLive = live;
    scrollDown(true);
    try {
      const body = Object.assign({ chat_id: chatId, thinking: settings.thinking, auto_title: true }, extra);
      if (settings.imageSize) body.image_size = settings.imageSize;
      if (settings.imageBackend) body.image_backend = settings.imageBackend;
      let created;
      try {
        const model = resolvedModel ?? await chatModel(messages.findLast(m => m.role === 'user')?.content, ctl.signal);
        if (model) body.model = model;
        created = await api('POST', '/shared/jobs', body, ctl.signal);
      } catch (e) {
        if (e.name === 'AbortError') return;
        live.errors.push(e.status === 409 ? 'В этом чате уже идёт ответ (возможно, с другого устройства). Откройте чат заново.' : e.message);
        created = null;
      }
      if (view !== viewToken || ctl.signal.aborted) return;
      if (created) {
        jobId = created.job_id;
        await follow(jobId, live, view, ctl.signal);
      }
    } finally {
      await finishJob(live, view);
    }
  }

  // Подключение к ответу, который уже идёт на сервере (страницу перезагрузили, открыли чат с другого устройства)
  async function resume(id) {
    const view = leaveView(), ctl = new AbortController();
    controller = ctl;
    jobId = id;
    setBusy(true);
    const live = liveBubble('');
    activeLive = live;
    scrollDown(true);
    try {
      await follow(id, live, view, ctl.signal);
    } finally {
      await finishJob(live, view);
    }
  }

  // Конец задачи: канонический вид берём с сервера (код и вывод, источники, файлы, название), а не собираем из событий
  async function finishJob(live, view) {
    stopLive(live);
    if (view !== viewToken) return;
    live.paint();
    const done = live.done;
    const chatId = conv && conv.id;
    let loaded = messages, error = live.errors.join('\n');
    if (done && done.truncated && !error) error = 'Ответ обрезан: достигнут лимит токенов. Нажмите «Дописать».';
    try {
      if (chatId) loaded = await loadMessages(chatId, controller && controller.signal);
    } catch (e) { error = error || e.message; }
    if (view !== viewToken || !conv || conv.id !== chatId) return;
    messages = loaded;
    notice = error;
    lastStats = done && done.stats ? { chatId, stats: done.stats } : null;
    if (done && (done.truncated || (done.state === 'error' && done.text))) interrupted = chatId; else if (interrupted === chatId) interrupted = 0;
    jobId = ''; controller = null;
    setBusy(false);
    setStatus('');
    renderAll();
    refreshList();
    // автоназвание сервер даёт отдельно после ответа
    [4000, 10000].forEach((ms) => setTimeout(() => refreshTitle(chatId), ms));
  }

  async function refreshTitle(chatId) {
    if (!conv || conv.id !== chatId) return;
    try {
      const info = await api('GET', '/shared/chats/' + chatId);
      if (conv && conv.id === chatId && info.title !== conv.title) {
        conv.title = info.title;
        $('title').textContent = info.title;
        refreshList();
      }
    } catch (e) { /* название необязательно */ }
  }

  // ----------------------------------------------------------------------------------------------- history drawer
  async function openChat(chat) {
    const view = leaveView(), ctl = new AbortController();
    controller = ctl;
    const current = () => view === viewToken && !ctl.signal.aborted;
    loading = true;
    elSend.disabled = true; $('btnAttach').disabled = true;
    setStatus('Загружаю чат…');
    conv = { id: chat.id, title: chat.title };
    messages = []; notice = '';
    renderAll();
    let activeJob = '';
    try {
      const loaded = await loadMessages(chat.id, ctl.signal);
      if (!current()) return;
      messages = loaded;
      renderAll();
      try {
        const j = await api('GET', '/shared/chats/' + chat.id + '/job', undefined, ctl.signal);
        if (!current()) return;
        activeJob = j.job_id;
      } catch (e) { /* без активной задачи */ }
    } catch (e) {
      if (current()) { notice = e.message; renderAll(); }
    } finally {
      if (current()) {
        loading = false; controller = null;
        elSend.disabled = false; $('btnAttach').disabled = false;
        setStatus(''); showActions();
      }
    }
    if (current() && activeJob) await resume(activeJob);
  }
  async function refreshList() {
    let items = [];
    const target = settings;
    try { items = (await (await request('GET', '/shared/chats', undefined, undefined, false, target)).json()).chats || []; }
    catch (e) { if (sameTarget(settings, target)) setStatus(e.message); }
    if (!sameTarget(settings, target)) return;
    const ul = $('convList');
    ul.textContent = '';
    $('convEmpty').hidden = items.length > 0;
    items.forEach((c) => {
      const li = document.createElement('li');
      if (conv && conv.id === c.id) li.className = 'active';
      const name = document.createElement('div');
      name.className = 'name';
      const b = document.createElement('b'); b.textContent = c.title;
      const s = document.createElement('span'); s.textContent = new Date(c.updated_at * 1000).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
      name.appendChild(b); name.appendChild(s);
      const del = document.createElement('button');
      del.className = 'del'; del.textContent = '✕'; del.setAttribute('aria-label', 'Удалить');
      del.addEventListener('click', async (ev) => {
        ev.stopPropagation();
        if (del.dataset.armed !== '1') { del.dataset.armed = '1'; del.textContent = 'Удалить?'; return; }
        try { await api('POST', '/shared/chats/' + c.id + '/delete', {}); } catch (e) { setStatus(e.message); return; }
        if (conv && conv.id === c.id) newChat();
        refreshList();
      });
      li.appendChild(name); li.appendChild(del);
      li.addEventListener('click', async () => {
        toggleDrawer(false);
        await openChat(c);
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
    // Ответ идёт на сервере и не пропадёт; прекращаем только подготовку и чтение событий на этом экране.
    leaveView();
    conv = null; messages = []; notice = ''; setStatus(''); renderAll(); setPending([]); pendingFiles = []; renderAttach();
    elInput.focus();
  }

  // ----------------------------------------------------------------------------------------------- dialogs
  function openViewer(url) {
    viewerImage = url;
    $('viewerImg').src = url;
    $('viewer').showModal();
  }
  $('viewerClose').addEventListener('click', () => $('viewer').close());
  $('viewerUse').addEventListener('click', () => {
    // blob-адрес (файл чата) в запрос не годится: изображение сначала превращается в маленький JPEG
    if (viewerImage.startsWith('blob:')) {
      fetch(viewerImage).then((r) => r.blob()).then((blob) => prepareImage(blob)).then((u) => addPending(u)).catch(() => setStatus('Не удалось прочитать изображение'));
    } else addPending(viewerImage);
    $('viewer').close(); elInput.focus();
  });
  $('viewerEdit').addEventListener('click', () => {
    const put = (u) => {
      setPending([u]);
      if (!/^\/image\s/i.test(elInput.value)) elInput.value = '/image ' + elInput.value;
      autoGrow();
    };
    if (viewerImage.startsWith('blob:')) {
      fetch(viewerImage).then((r) => r.blob()).then((blob) => prepareImage(blob)).then(put).catch(() => setStatus('Не удалось прочитать изображение'));
    } else put(viewerImage);
    $('viewer').close(); elInput.focus();
  });
  $('viewerSave').addEventListener('click', () => {
    saveUrl(viewerImage, 'image' + (viewerImage.startsWith('data:image/png') ? '.png' : '.jpg'));
  });
  const PROMPT_PATH = '/shared/settings/system-prompt';
  let promptVersion = null, promptTarget = null, promptGeneration = 0;
  const sameTarget = (a, b) => a && b && a.base === b.base && a.key === b.key;
  const formTarget = () => ({ base: $('setBase').value.trim() || '/llm', key: $('setKey').value.trim() });
  async function promptRequest(target, body) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
      const value = await (await request(body === undefined ? 'GET' : 'POST', PROMPT_PATH,
        body, controller.signal, false, target)).json();
      if (typeof value.text !== 'string' || !Number.isSafeInteger(value.revision) || value.revision < 0)
        throw new Error('Некорректный ответ сервера системного промпта.');
      return value;
    } finally { clearTimeout(timer); }
  }
  async function loadPromptIntoForm() {
    const generation = ++promptGeneration, target = formTarget();
    promptVersion = null; promptTarget = null;
    $('setSystem').disabled = true; $('setSave').disabled = true;
    $('setPromptStatus').textContent = 'Загрузка с сервера…';
    try {
      const value = await promptRequest(target);
      if (generation !== promptGeneration || !$('settings').open) return;
      if (!sameTarget(target, formTarget())) throw new Error('Адрес или ключ изменены. Загрузите промпт выбранного сервера.');
      $('setSystem').value = value.text;
      promptVersion = value.revision; promptTarget = target;
      $('setPromptStatus').textContent = 'Общий для всех клиентов · версия ' + value.revision;
      if (sameTarget(target, settings)) { settings.system = value.text; saveSettings(); }
    } catch (e) {
      if (generation === promptGeneration) $('setPromptStatus').textContent = e.message;
    } finally {
      if (generation === promptGeneration) { $('setSystem').disabled = false; $('setSave').disabled = false; }
    }
  }
  function openSettings() {
    $('setBase').value = settings.base; $('setKey').value = settings.key;
    $('setImageSize').value = settings.imageSize; $('setSystem').value = settings.system;
    $('setImageBackend').value = settings.imageBackend;
    $('settings').showModal();
    resetModelForm();
    if (!modelsPage) loadPromptIntoForm();
  }
  async function saveSettingsForm(e) {
    e.preventDefault();
    if (modelsPage) { resetModelForm(); return; }
    if ($('setSave').disabled) return;
    const size = normalizeImageSize($('setImageSize').value);
    if (size === null) { $('setPromptStatus').textContent = 'Размер картинки: кратно 32, от 64 до 4096, например 1024x768.'; return; }
    const target = formTarget();
    if (promptVersion === null || !sameTarget(target, promptTarget)) {
      await loadPromptIntoForm();
      if (promptVersion !== null) $('setPromptStatus').textContent += '. Проверьте текст и нажмите «Сохранить» ещё раз.';
      return;
    }
    const generation = promptGeneration;
    const imageBackend = $('setImageBackend').value;
    $('setSave').disabled = true;
    try {
      const value = await promptRequest(target, { text: $('setSystem').value, expected_revision: promptVersion });
      if (generation !== promptGeneration || !$('settings').open) return;
      const changedAccount = !sameTarget(settings, target);
      settings = { ...settings, ...target, imageSize: size, imageBackend, system: value.text };
      if (changedAccount) {
        elInput.value = '';
        if ($('viewer').open) $('viewer').close();
        viewerImage = '';
        $('viewerImg').removeAttribute('src');
        for (const url of blobUrls.values()) URL.revokeObjectURL(url);
        blobUrls.clear();
        lastStats = null;
        interrupted = 0;
        newChat();
        $('convList').textContent = '';
        $('convEmpty').hidden = false;
      }
      saveSettings();
      $('settings').close('saved');
      refreshList();
      refreshModel();
    } catch (error) {
      if (generation === promptGeneration) $('setPromptStatus').textContent = error.message;
    } finally { if (generation === promptGeneration) $('setSave').disabled = false; }
  }
  $('settingsForm').addEventListener('submit', saveSettingsForm);
  $('setCancel').addEventListener('click', () => $('settings').close('cancel'));
  $('setPromptReload').addEventListener('click', () => {
    if (window.confirm('Заменить текст в поле серверной версией?')) loadPromptIntoForm();
  });
  $('settings').addEventListener('close', () => { ++promptGeneration; });
  async function refreshPromptCache() {
    const target = { base: settings.base, key: settings.key };
    try {
      const value = await promptRequest(target);
      if (sameTarget(target, settings)) { settings.system = value.text; saveSettings(); }
    } catch (e) { /* при открытии настроек покажем ошибку; модель использует серверный промпт */ }
  }

  // The text model is shared across clients, independently of local settings.
  let modelState = null, modelGeneration = 0, modelTimer = 0, modelSubmitting = false;
  const modelSelect = $('setModel'), modelStatus = $('modelSwitchStatus'), switchButton = $('switchModel');
  async function modelRequest(target, model, signal = AbortSignal.timeout(10000)) {
    const body = model === undefined ? undefined : { model };
    return (await request(body ? 'POST' : 'GET', '/v1/model-switch', body,
      signal, false, target, '')).json();
  }
  async function chatModel(text, signal) {
    if (/^\s*\/(image|transcribe)(\s|$)/i.test(text || '')) return '';
    const target = settings;
    try {
      const state = await modelRequest(target, undefined, AbortSignal.any([signal, AbortSignal.timeout(10000)]));
      if (target !== settings) throw new DOMException('Account changed', 'AbortError');
      $('activeModel').textContent = modelMessage(state);
      if (!state.active_model) throw new Error(modelMessage(state));
      return state.active_model;
    } catch (error) {
      if (error.status === 404) return '';
      throw error;
    }
  }
  function modelLabel(state, id) { return state.models.find((m) => m.id === id)?.name || id; }
  function modelMessage(state) {
    if (state.status === 'switching') {
      if (state.phase === 'rollback') return 'Восстанавливается прежняя модель…';
      if (state.phase === 'stopping') return 'Останавливается текущая модель…';
      return 'Загружается ' + modelLabel(state, state.target_model) + '…';
    }
    if (state.error) return state.error;
    if (state.active_model) return 'Активна ' + modelLabel(state, state.active_model);
    if (state.status === 'loading') return 'Модель загружается…';
    return 'Активной модели нет.';
  }
  function updateSwitchButton() {
    switchButton.disabled = modelSelect.disabled || !modelSelect.value || modelSelect.value === modelState?.active_model;
  }
  function renderModelForm(state) {
    const changed = modelSelect.value && modelSelect.value !== modelState?.active_model;
    const selection = state.target_model || (changed ? modelSelect.value : state.active_model);
    if (!modelState || state.models.length !== modelState.models.length ||
        state.models.some((m, i) => m.id !== modelState.models[i].id || m.name !== modelState.models[i].name)) {
      modelSelect.replaceChildren(new Option('Выберите модель', ''),
        ...state.models.map(m => new Option(m.name, m.id)));
    }
    modelState = state;
    if (modelSelect.value !== (selection || '')) modelSelect.value = selection || '';
    const message = modelMessage(state);
    if (modelStatus.textContent !== message) modelStatus.textContent = message;
    modelSelect.disabled = modelSubmitting || ['switching', 'loading', 'unavailable'].includes(state.status);
    updateSwitchButton();
  }
  async function refreshModel() {
    const open = $('settings').open, target = open ? formTarget() : settings;
    const generation = ++modelGeneration;
    clearTimeout(modelTimer);
    try {
      const state = await modelRequest(target);
      if (generation !== modelGeneration) return;
      if (sameTarget(target, settings)) $('activeModel').textContent = modelMessage(state);
      if (open && $('settings').open && sameTarget(target, formTarget())) renderModelForm(state);
    } catch (error) {
      if (generation !== modelGeneration) return;
      if (sameTarget(target, settings)) $('activeModel').textContent = '';
      if (open && $('settings').open) {
        modelSelect.disabled = true;
        updateSwitchButton();
        modelStatus.textContent = error.status === 404 ? 'На сервере нет API переключения моделей.' : error.message;
      }
    } finally {
      if (generation === modelGeneration) {
        modelTimer = setTimeout(() => { if (!document.hidden && !modelSubmitting) refreshModel(); }, open ? 2000 : 10000);
      }
    }
  }
  function resetModelForm() {
    modelState = null;
    modelSelect.replaceChildren();
    modelSelect.disabled = true;
    switchButton.disabled = true;
    modelStatus.textContent = 'Проверяю состояние DGX…';
    refreshModel();
  }
  modelSelect.addEventListener('change', updateSwitchButton);
  switchButton.addEventListener('click', async () => {
    const target = formTarget(), model = modelSelect.value;
    modelSubmitting = true;
    ++modelGeneration;
    modelSelect.disabled = switchButton.disabled = true;
    modelStatus.textContent = 'Отправляю запрос на переключение…';
    try {
      const state = await modelRequest(target, model);
      if ($('settings').open && sameTarget(target, formTarget())) renderModelForm(state);
    } catch (error) {
      if ($('settings').open && sameTarget(target, formTarget())) modelStatus.textContent = error.message;
    } finally {
      modelSubmitting = false;
      if ($('settings').open && sameTarget(target, formTarget())) {
        modelSelect.disabled = !modelState || ['switching', 'loading', 'unavailable'].includes(modelState.status);
        updateSwitchButton();
      }
      clearTimeout(modelTimer);
      modelTimer = setTimeout(refreshModel, 3500);
    }
  });
  for (const id of ['setBase', 'setKey']) $(id).addEventListener('change', resetModelForm);
  $('settings').addEventListener('close', refreshModel);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !modelSubmitting) refreshModel(); });

  // ----------------------------------------------------------------------------------------------- wiring
  elSend.addEventListener('click', send);
  elInput.addEventListener('input', autoGrow);
  elInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && window.matchMedia('(pointer: fine)').matches) { e.preventDefault(); send(); }
  });
  // Вставка из буфера работает на всей странице и принимает несколько файлов подряд (каждая вставка добавляет)
  document.addEventListener('paste', (e) => {
    const files = [];
    const cd = e.clipboardData;
    if (cd) {
      Array.from(cd.files || []).forEach((f) => files.push(f));
      if (!files.length) Array.from(cd.items || []).forEach((it) => { if (it.kind === 'file') { const f = it.getAsFile(); if (f) files.push(f); } });
    }
    if (files.length) { e.preventDefault(); attachFiles(files); }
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
  $('btnNew').addEventListener('click', () => newChat());
  $('btnSettings').addEventListener('click', openSettings);
  $('thinking').value = settings.thinking;
  $('thinking').addEventListener('change', () => { settings.thinking = $('thinking').value; saveSettings(); });

  async function init() {
    if (modelsPage) {
      document.title = $('settingsTitle').textContent = 'Модели DGX';
      document.body.classList.add('models-page');
      $('backToChat').hidden = false;
      $('setSave').textContent = 'Обновить статус';
      $('settings').addEventListener('cancel', (event) => event.preventDefault());
      openSettings();
      return;
    }
    newChat();
    await Promise.all([refreshList(), refreshPromptCache(), refreshModel()]);
  }
  init();
})();
