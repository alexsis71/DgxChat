"""One bounded, fresh Playwright context. stdin: validated declarative browser request."""
import base64
import hashlib
import json
import os
import re
import sys
import time
import uuid
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from browser_request import validate_request
import fetch_image
import fetch_url

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TEXT = 12000


def allowed_url(url):
    parts = urlsplit(url)
    if parts.username or parts.password:
        raise ValueError('Embedded credentials are not supported')
    fetch_url.check_public(url)


def execute(request):
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    request = validate_request(request)
    started = time.monotonic()
    deadline = started + request['timeout']
    files, blocked, completed = [], [], []
    output = {'url': request['url'], 'completed_actions': completed, 'text': '', 'links': [], 'controls': []}
    result = {'status': 'ok', 'stdout': '', 'stderr': '', 'exit_code': 0, 'timed_out': False,
              'truncated': False, 'files': files, 'files_skipped': [], 'vision_b64': ''}

    def ms(limit=5000):
        left = int((deadline - time.monotonic()) * 1000)
        if left <= 0:
            raise TimeoutError('Total browser time budget exhausted')
        return min(limit, left)

    def route(request_route):
        try:
            allowed_url(request_route.request.url)
        except (ValueError, OSError) as error:
            if len(blocked) < 20:
                blocked.append(str(error)[:160])
            request_route.abort()
        else:
            request_route.fallback()

    try:
        allowed_url(request['url'])
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, timeout=ms(10000),
                args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'])
            try:
                context = browser.new_context(viewport={'width': 1280, 'height': 900},
                    accept_downloads=True, service_workers='block')
                context.route('**/*', route)
                # WebSocket frames bypass HTTP routing. Keep this first tool single-page/HTTP-only.
                context.route_web_socket('**/*', lambda websocket: websocket.close())
                page = context.new_page()
                page.on('dialog', lambda dialog: dialog.dismiss())
                context.on('page', lambda popup: popup.close() if popup != page else None)
                page.goto(request['url'], wait_until='domcontentloaded', timeout=ms(12000))
                for index, action in enumerate(request['actions']):
                    locator = page.locator(action['selector'])
                    kind = action['action']
                    if kind == 'click':
                        locator.click(timeout=ms())
                    elif kind == 'fill':
                        if (locator.get_attribute('type', timeout=ms()) or '').lower() == 'password':
                            raise ValueError('Login/password fields are not supported')
                        locator.fill(action['value'], timeout=ms())
                    elif kind == 'select':
                        locator.select_option(value=action['value'], timeout=ms())
                    elif kind == 'press':
                        if (locator.get_attribute('type', timeout=ms()) or '').lower() == 'password':
                            raise ValueError('Login/password fields are not supported')
                        locator.press(action['value'], timeout=ms())
                    elif kind == 'wait':
                        locator.wait_for(state='visible', timeout=ms())
                    elif kind == 'download':
                        if len(files) >= 7:
                            raise ValueError('At most 7 downloaded files plus a screenshot')
                        with page.expect_download(timeout=ms()) as waiting:
                            locator.click(timeout=ms())
                        download = waiting.value
                        path = download.path()  # Outer container deadline also bounds transfer completion.
                        size = path.stat().st_size
                        if size > MAX_FILE_BYTES or sum(f['size'] for f in files) + size > MAX_FILE_BYTES:
                            download.cancel()
                            result['files_skipped'].append({'name': 'download', 'size': size})
                        else:
                            name = re.sub(r'[^\w. -]', '_', download.suggested_filename)[:100].strip('. ')
                            name = 'download-%d-%s' % (index + 1, name or 'file.bin')
                            files.append({'name': name, 'size': size, 'b64': base64.b64encode(path.read_bytes()).decode()})
                    completed.append({'index': index + 1, 'action': kind})
                    allowed_url(page.url)
                output['url'] = page.url
                page.wait_for_timeout(ms(300))  # Allow short JS updates; longer SPA waits should use an explicit selector.
                output['title'] = page.title()[:300]
                text = page.locator('body').inner_text(timeout=ms())
                output['text'] = text[:MAX_TEXT]
                result['truncated'] = len(text) > MAX_TEXT
                ms()
                output['links'] = page.locator('a[href]').evaluate_all(
                    "els => els.slice(0,40).map(a=>({text:(a.innerText||'').slice(0,160),url:a.href.slice(0,2048)})).filter(a=>/^https?:/.test(a.url))")
                ms()
                output['controls'] = page.locator('input,button,select,textarea,[role=button]').evaluate_all("""els =>
                    els.filter(e=>e.getClientRects().length).slice(0,40).map(e=>{
                      const tag=e.tagName.toLowerCase();
                      let selector=e.id?'#'+CSS.escape(e.id):e.name?tag+'[name='+JSON.stringify(e.name)+']':'';
                      if(!selector||selector.length>512) selector=tag+' >> nth='+Array.from(document.querySelectorAll(tag)).indexOf(e);
                      return {selector,type:(e.getAttribute('type')||tag).slice(0,30),
                        label:(e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.labels?.[0]?.innerText||'').slice(0,100),
                        text:(e.innerText||'').slice(0,100)};
                    })""")
                if request['screenshot']:
                    raw = page.screenshot(type='jpeg', quality=80, full_page=False, timeout=ms())
                    data, mime, dimensions, vision = fetch_image.normalize(raw)
                    name = 'browser-%s-%s.jpg' % (hashlib.sha256(page.url.encode()).hexdigest()[:10], uuid.uuid4().hex[:8])
                    if sum(f['size'] for f in files) + len(data) <= MAX_FILE_BYTES:
                        files.append({'name': name, 'size': len(data), 'b64': base64.b64encode(data).decode()})
                        result['vision_b64'] = base64.b64encode(vision).decode()
                        output['screenshot'] = {'name': name, 'width': dimensions[0], 'height': dimensions[1]}
                    else:
                        result['files_skipped'].append({'name': name, 'size': len(data)})
            finally:
                browser.close()
    except (PlaywrightTimeout, TimeoutError) as error:
        result.update(status='timeout', exit_code=-1, timed_out=True, stderr=str(error)[:1200])
    except Exception as error:
        result.update(status='runtime_error', exit_code=1, stderr=str(error)[:1200])
    if blocked:
        output['blocked_requests'] = blocked
    while len(json.dumps(output, ensure_ascii=False)) > 16000:
        result['truncated'] = True
        if output['links']:
            output['links'].pop()
        elif output['controls']:
            output['controls'].pop()
        else:
            output['text'] = output['text'][:-1000]
    result['stdout'] = json.dumps(output, ensure_ascii=False)
    result['duration_ms'] = round((time.monotonic() - started) * 1000)
    return result


if __name__ == '__main__':
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError('Browser request too large')
        json.dump(execute(json.loads(raw)), sys.stdout, ensure_ascii=False)
    except (ValueError, TypeError) as error:
        json.dump({'error': str(error)}, sys.stdout)
