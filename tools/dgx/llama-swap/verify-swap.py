"""Exercise a cold switch to Inkling and restore Qwen and image service."""
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'qwen-b12x-20261113'))
from compare import IMAGE_SERVER, api, ensure_idle, restore_image, running

INGRESS = 'http://127.0.0.1:8002'
MODELS = [('inkling-2-mini-uncensored-nvfp4', 'inkling2-mini-uncensored-nvfp4', 18046),
          ('qwen3.8-flash-next', 'qwen38-fp4local-sglang-parallel', 18038)]


def activate(model):
    path = '/v1/model-switch'
    try:
        state = api(path, base=INGRESS)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return  # The old ingress switches at the first inference request.
        raise
    if state['active_model'] == model:
        return
    api(path, {'model': model}, base=INGRESS)
    deadline = time.monotonic() + 2500  # Cold start plus a possible rollback.
    while time.monotonic() < deadline:
        state = api(path, base=INGRESS)
        if state['active_model'] == model:
            return
        if state['status'] != 'switching':
            raise RuntimeError(state['error'] or str(state))
        time.sleep(2)
    raise TimeoutError('Model switch did not finish: ' + model)


def generate(model):
    body = {'model': model, 'messages': [{'role': 'user', 'content': 'Reply with the single word READY.'}],
            'stream': True, 'temperature': 0, 'max_tokens': 64,
            'chat_template_kwargs': {'enable_thinking': False}}
    request = urllib.request.Request(INGRESS + '/v1/chat/completions', data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
    text, done = '', False
    start = time.monotonic()
    with urllib.request.urlopen(request, timeout=1260) as response:
        for raw in response:
            if not raw.startswith(b'data:'):
                continue
            line = raw[5:].strip()
            if line == b'[DONE]':
                done = True
                break
            event = json.loads(line)
            if event.get('error'):
                raise RuntimeError(str(event['error']))
            for choice in event.get('choices', []):
                text += choice.get('delta', {}).get('content') or ''
    assert done and 'READY' in text.upper(), text
    return {'answer': text.strip(), 'seconds': round(time.monotonic() - start, 2)}


def check(model, name, port):
    print('Requesting ' + model, flush=True)
    activate(model)
    report = generate(model)
    current = api('/v1/models', base=f'http://127.0.0.1:{port}')
    assert any(row['id'] == model and row['max_model_len'] == 262144 for row in current['data'])
    assert running(name)
    assert all(not running(other) for _, other, _ in MODELS if other != name)
    report.update(model=model, port=port, context=262144)
    print(json.dumps(report), flush=True)
    return report


if __name__ == '__main__':
    ensure_idle()
    images = running(IMAGE_SERVER)
    reports = []
    try:
        reports.append(check(*MODELS[0]))
    finally:
        reports.append(check(*MODELS[1]))
        if images:
            restore_image()
    Path(__file__).with_name('live-test.json').write_text(json.dumps(reports, indent=2))
