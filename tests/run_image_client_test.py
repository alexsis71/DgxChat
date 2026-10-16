"""Run the actual Delphi client test executable against a disposable sd-server double.

Build ImageGenerationTests.dpr in the IDE first. This script does not compile Delphi.
"""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
IMAGE = base64.b64encode((ROOT / 'tests/fixtures/vision-shapes.jpg').read_bytes()).decode()


class Handler(BaseHTTPRequestHandler):
    def reply(self, value, code=200):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/sdcpp/v1/capabilities':
            return self.reply({'limits': {'min_width': 32, 'min_height': 32,
                                         'max_width': 2048, 'max_height': 2048},
                               'preview_modes': ['none', 'proj'],
                               'output_formats_by_mode': {'img_gen': ['png', 'jpeg']}})
        job = self.server.jobs[self.path.rsplit('/', 1)[-1]]
        job['polls'] += 1
        if job['prompt'] == 'reconnect' and job['polls'] == 2:
            return self.reply({'error': 'temporary outage'}, 503)
        if job['prompt'] == 'failed':
            return self.reply({'status': 'failed', 'error': {'message': 'mock generation failed'}})
        if job['polls'] == 1:
            return self.reply({'status': 'generating', 'preview': {'step': 1, 'total_steps': 8, 'b64_json': IMAGE}})
        self.reply({'status': 'completed', 'result': {'output_format': 'jpeg', 'images': [{'b64_json': IMAGE}]}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.endswith('/cancel'):
            self.server.jobs[self.path.split('/')[-2]]['cancelled'] = True
            return self.reply({'status': 'cancelled'})
        if self.path != '/sdcpp/v1/img_gen':
            return self.reply({}, 404)
        assert 'sample_params' not in body, 'Client must not override Turbo sampling'
        assert body['output_format'] == 'jpeg'
        assert body['width'] % 32 == body['height'] % 32 == 0
        job_id = 'job_' + str(len(self.server.jobs) + 1)
        self.server.jobs[job_id] = dict(body, polls=0, cancelled=False)
        self.reply({'id': job_id, 'status': 'queued'}, 202)

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('executable', type=Path)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.jobs = {}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = subprocess.run([str(args.executable.resolve()), f'http://127.0.0.1:{server.server_port}'],
                                cwd=ROOT, timeout=60)
        if result.returncode:
            return result.returncode
        assert len(server.jobs) == 4, 'Exactly one submission per scenario, including network recovery'
        assert next(j for j in server.jobs.values() if j['prompt'] == 'cancel')['cancelled']
        print('PASS: actual Delphi client submits once, polls/reconnects and cancels the server job')
        return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    raise SystemExit(main())
