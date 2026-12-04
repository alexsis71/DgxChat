"""Real Playwright in the browser image, offline fixtures; run with its venv Python."""
import base64
import json
import socket
import sys
import time
from unittest.mock import patch

sys.path.insert(0, '/opt/sandbox')
import browser_playwright as worker
from playwright.sync_api import BrowserContext

HTML = '''<html><body><input id="query"><select id="kind"><option value="csv">CSV</option></select>
<button id="go" onclick="document.getElementById('result').textContent=document.getElementById('query').value">Go</button>
<p id="result">empty</p><a id="download" href="/report.csv">Download</a>
<img src="http://127.0.0.1:8020/private"><iframe src="http://10.0.0.231/private"></iframe></body></html>'''
original_route = BrowserContext.route


def fixture_route(context, pattern, handler, **kwargs):
    def fixture(route):
        if route.request.url.endswith('/report.csv'):
            route.fulfill(status=200, content_type='text/csv', body='name,value\nDGX,42\n',
                          headers={'Content-Disposition':'attachment; filename="report.csv"'})
        else:
            route.fulfill(status=200, content_type='text/html', body=HTML)
    original_route(context, 'https://example.com/**', fixture)
    return original_route(context, pattern, handler, **kwargs)


real_lookup = socket.getaddrinfo
def lookup(host, port, *args, **kwargs):
    if host == 'example.com':
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', ('93.184.216.34', port))]
    return real_lookup(host, port, *args, **kwargs)


with patch.object(BrowserContext, 'route', fixture_route), patch.object(socket, 'getaddrinfo', lookup):
    request = {'url':'https://example.com/start', 'network':True, 'timeout':20, 'actions':[
        {'action':'fill','selector':'#query','value':'DGX_READY'},
        {'action':'select','selector':'#kind','value':'csv'},
        {'action':'press','selector':'#query','value':'Tab'},
        {'action':'click','selector':'#go'},
        {'action':'wait','selector':'#result'},
        {'action':'download','selector':'#download'}]}
    result = worker.execute(request)
    assert result['status']=='ok', result
    page = json.loads(result['stdout'])
    assert 'DGX_READY' in page['text'] and len(page['completed_actions'])==6, page
    assert any(c['selector']=='#query' for c in page['controls']), page
    assert len(page['blocked_requests'])>=2, page
    assert len(result['files'])==2 and result['vision_b64'], result
    downloaded = next(f for f in result['files'] if f['name'].endswith('.csv'))
    assert b'DGX,42' in base64.b64decode(downloaded['b64'])
    assert base64.b64decode(result['vision_b64']).startswith(b'\xff\xd8')
    print('PASS fill, select, press, click, wait, download, screenshot/vision, blocked localhost/LAN subresources')
    started = time.monotonic()
    timeout = worker.execute({'url':'https://example.com/start','network':True,'timeout':2,
                              'actions':[{'action':'wait','selector':'#never'}], 'screenshot':False})
    assert timeout['status']=='timeout' and timeout['timed_out'], timeout
    assert time.monotonic()-started < 8
    print('PASS total timeout')
    denied = worker.execute({'url':'http://127.0.0.1/','network':True})
    assert denied['status']=='runtime_error' and 'публич' in denied['stderr'], denied
    print('PASS private initial URL')
