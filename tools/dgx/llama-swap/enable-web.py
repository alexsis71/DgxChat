"""Point the server orchestrator at the same catalog and router as other clients."""
import json
from pathlib import Path
import shutil
import subprocess
import time
import urllib.request


home = Path.home()
route = home / '.config/systemd/user/dgx-sandbox.service.d/zz-llama-swap.conf'
token = (home / '.config/dgx-sandbox/token').read_text().strip()
service_url = 'http://10.8.0.10:8020'


def read(origin, path, key=None):
    headers = {'Authorization': 'Bearer ' + key} if key else {}
    with urllib.request.urlopen(urllib.request.Request(origin + path, headers=headers), timeout=4) as response:
        return json.load(response)


def systemctl(*args):
    subprocess.run(['systemctl', '--user', *args], check=True)


def reload_service():
    systemctl('daemon-reload')
    systemctl('restart', 'dgx-sandbox.service')
    for _ in range(15):
        try:
            if read(service_url, '/health', token)['orchestrator']:
                return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError('DgxChat orchestrator did not become ready')


catalog = read('http://127.0.0.1:8033', '/v1/models')
assert {'qwen3.8-flash-next', 'mistral-small-4'} <= {model['id'] for model in catalog['data']}
for chat in read(service_url, '/shared/chats', token)['chats']:
    if read(service_url, f"/shared/chats/{chat['id']}/job", token).get('job_id'):
        raise RuntimeError('A Web job is still running')
previous = route.read_bytes() if route.exists() else None
data = (b'[Service]\nEnvironment=DGX_SANDBOX_LLM_URL=http://127.0.0.1:8033\n'
        b'Environment=DGX_SANDBOX_IMAGE_MEMORY_LOCK=%h/model-switch/llama-swap-v273/image-memory.lock\n')
stage = Path(__file__).resolve().parent
image_source = home / 'dgx-sandbox/tools/sandbox/image_service.py'
candidate = stage / 'image_service.next.py'
backup = stage / 'image_service.py.before'
new_source = candidate.exists() and candidate.read_bytes() != image_source.read_bytes()
if previous != data or new_source:
    for name in ('dgxsbx-', 'dgxpip-'):
        if subprocess.check_output(['docker', 'ps', '-q', '--filter', 'name=' + name]).strip():
            raise RuntimeError('A sandbox worker is active')
    if new_source:
        compile(candidate.read_bytes(), str(candidate), 'exec')
        assert not backup.exists()
        shutil.copy2(image_source, backup)
        shutil.copy2(candidate, image_source)
    route.write_bytes(data)
    try:
        reload_service()
    except BaseException:
        if new_source:
            shutil.copy2(backup, image_source)
        if previous is None:
            route.unlink()
        else:
            route.write_bytes(previous)
        reload_service()
        raise
print('DgxChat Web orchestrator configured for llama-swap on port 8033.')
