"""Exercise the branch's exact Caddy route against a disposable loopback upstream."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]


class Upstream(BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer()

    def do_POST(self):
        self.answer()

    def answer(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        result = json.dumps({'path': self.path, 'method': self.command,
                             'authorization': self.headers.get('Authorization'),
                             'body': body.decode()}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def log_message(self, *_):
        pass


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class ProxyTests(unittest.TestCase):
    base = ''

    def request(self, path, method='GET', key='loopback-test-only', data=None):
        headers = {} if key is None else {'Authorization': 'Bearer ' + key}
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.code, response.read()

    def test_auth(self):
        for key in (None, 'wrong-key'):
            self.assertEqual(self.request('/sdcpp/v1/capabilities', key=key)[0], 401)

    def test_read_submit_poll_cancel(self):
        for path, method, data in (
            ('/sdcpp/v1/capabilities', 'GET', None),
            ('/sdcpp/v1/img_gen', 'POST', b'{"prompt":"cat"}'),
            ('/sdcpp/v1/jobs/job_123', 'GET', None),
            ('/sdcpp/v1/jobs/job_123/cancel', 'POST', b'{}'),
        ):
            with self.subTest(path=path):
                code, body = self.request(path, method, data=data)
                self.assertEqual(code, 200)
                result = json.loads(body)
                self.assertEqual(result['path'], path)
                self.assertEqual(result['method'], method)
                self.assertIsNone(result['authorization'])

    def test_other_paths_and_methods_are_closed(self):
        for path, method in (
            ('/sdcpp/v1/img_gen', 'GET'), ('/sdcpp/v1/capabilities', 'POST'),
            ('/sdcpp/v1/jobs/job_123', 'DELETE'), ('/sdcpp/v1/jobs/', 'GET'),
            ('/v1/models', 'GET'), ('/sdcpp/v1/jobs/job_1/other', 'GET'),
        ):
            with self.subTest(path=path, method=method):
                self.assertEqual(self.request(path, method)[0], 404)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--caddy', required=True, type=Path)
    args = parser.parse_args()
    upstream = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    port = free_port()
    ProxyTests.base = f'http://127.0.0.1:{port}/llm/images'
    snippet = (ROOT / 'docs/images/Caddy-snippet.txt').read_text(encoding='utf-8-sig')
    snippet = snippet.replace('10.0.0.231:8010', f'127.0.0.1:{upstream.server_port}')
    env = dict(os.environ, DGX_MODEL_API_KEY='loopback-test-only')
    try:
        with tempfile.TemporaryDirectory(prefix='dgx-images-caddy-') as temp:
            config = Path(temp) / 'Caddyfile'
            config.write_text('{\n admin off\n auto_https off\n}\n'
                              f'http://127.0.0.1:{port} {{\n' + snippet + '\n}\n', encoding='utf-8')
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            subprocess.run([str(args.caddy), 'validate', '--config', str(config), '--adapter', 'caddyfile'],
                           env=env, check=True, creationflags=flags)
            with (Path(temp) / 'caddy.log').open('w') as log:
                process = subprocess.Popen([str(args.caddy), 'run', '--config', str(config), '--adapter', 'caddyfile'],
                                           env=env, stdout=log, stderr=log, creationflags=flags)
                try:
                    for _ in range(50):
                        try:
                            with socket.create_connection(('127.0.0.1', port), timeout=.1):
                                break
                        except OSError:
                            if process.poll() is not None:
                                raise RuntimeError('Caddy exited: ' + (Path(temp) / 'caddy.log').read_text())
                            time.sleep(.1)
                    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ProxyTests))
                    return 0 if result.wasSuccessful() else 1
                finally:
                    process.terminate()
                    process.wait(timeout=10)
    finally:
        upstream.shutdown()
        upstream.server_close()


if __name__ == '__main__':
    raise SystemExit(main())
