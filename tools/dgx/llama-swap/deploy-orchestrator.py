"""Install the orchestrator change after active Web jobs finish."""
import json
from pathlib import Path
import shutil
import subprocess
import time
import urllib.request

stage = Path(__file__).resolve().parent
home = Path.home()
live = home / 'dgx-sandbox/tools/sandbox/orchestrator.py'
candidate = stage / 'orchestrator.next.py'
backup = stage / 'orchestrator.py.before'
token = (home / '.config/dgx-sandbox/token').read_text().strip()
service = 'dgx-sandbox.service'
base = 'http://10.8.0.10:8020'


def read(path):
    req = urllib.request.Request(base + path, headers={'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


def reload_service():
    subprocess.run(['systemctl', '--user', 'restart', service], check=True)
    for _ in range(20):
        try:
            if read('/health')['orchestrator']:
                return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError('Web orchestrator is unavailable after restart')


if live.read_bytes() == candidate.read_bytes():
    raise SystemExit(0)
assert not backup.exists()
for chat in read('/shared/chats')['chats']:
    if read(f"/shared/chats/{chat['id']}/job").get('job_id'):
        raise RuntimeError('A Web job is active')
for name in ('dgxsbx-', 'dgxpip-'):
    if subprocess.check_output(['docker', 'ps', '-q', '--filter', 'name=' + name]).strip():
        raise RuntimeError('A sandbox worker is active')
compile(candidate.read_bytes(), str(candidate), 'exec')
shutil.copy2(live, backup)
next_file = live.with_suffix('.llama-swap-next')
shutil.copy2(candidate, next_file)
next_file.replace(live)
try:
    reload_service()
except BaseException:
    shutil.copy2(backup, next_file)
    next_file.replace(live)
    reload_service()
    raise
print('Web orchestrator deployed and healthy')
