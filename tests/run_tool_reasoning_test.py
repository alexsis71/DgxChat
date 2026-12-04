"""Drive the Delphi SSE client through cold start and two tool rounds without DGX."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import sys
import threading


class Model(BaseHTTPRequestHandler):
    requests = 0
    errors = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        type(self).requests += 1
        turn = self.requests
        history = [m for m in body['messages'] if m['role'] == 'assistant']
        try:
            assert [m.get('reasoning_content') for m in history] == ['thought-' + str(i) for i in range(1, turn)]
            if history:
                assert history[0]['content'] == 'plan'
                assert body['messages'][-1]['role'] == 'tool'
                assert body['messages'][-1]['tool_call_id'] == history[-1]['tool_calls'][0]['id']
        except AssertionError:
            self.errors.append('Assistant reasoning/text/tool association was not preserved')
            self.send_error(400, self.errors[-1])
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        def send(chunk):
            self.wfile.write(b'data: ' + json.dumps(chunk).encode() + b'\n\n')
            self.wfile.flush()
        def emit(delta, finish=None):
            send({'choices':[{'index':0,'delta':delta,'finish_reason':finish}]})
        if turn == 1:
            notice = '━━━━━\nllama-swap loading model: fake-model\n...\nDone! (1.00s)\n━━━━━\n '
            for i in range(0, len(notice), 5):
                send({'choices': [{'delta': {'reasoning_content': notice[i:i + 5]}}]})
        if turn < 3:
            emit({'reasoning': 'thought-'})
            emit({'reasoning_content': str(turn)})
            if turn == 1:
                emit({'content': 'plan'})
            emit({'tool_calls':[{'index':0,'id':'call0000'+str(turn),'type':'function',
                                 'function':{'name':'run_python','arguments':'{"code":'}}]})
            emit({'tool_calls':[{'index':0,'function':{'arguments':'"print(42)"}'}}]})
            emit({}, 'tool_calls')
        else:
            emit({'content':'done'})
            emit({}, 'stop')
        self.wfile.write(b'data: [DONE]\n\n')

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python tests/run_tool_reasoning_test.py <compiled-ToolReasoningTests.exe>')
    server = ThreadingHTTPServer(('127.0.0.1',0), Model)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = subprocess.run([sys.argv[1], 'http://127.0.0.1:%d' % server.server_port], timeout=30)
        assert result.returncode == 0 and Model.requests == 3 and not Model.errors, (result.returncode, Model.errors)
        print('Delphi reasoning SSE round-trip: OK')
    finally:
        server.shutdown()
        thread.join(3)
        server.server_close()
