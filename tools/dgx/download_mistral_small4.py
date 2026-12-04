import json
import os
from pathlib import Path
import time
import urllib.request

os.environ['HF_HUB_DISABLE_XET'] = '1'
os.environ['HF_HUB_DOWNLOAD_TIMEOUT'] = '120'
from huggingface_hub import snapshot_download

REPO = 'mistralai/Mistral-Small-4-119B-2603-NVFP4'
REVISION = '45331841b631f4e281df8e959ea3cc9beb84298a'
target = Path.home() / 'models/Mistral-Small-4-119B-2603-NVFP4'
state = Path.home() / 'model-switch/mistral-download.json'
state.parent.mkdir(parents=True, exist_ok=True)
def save(value):
    temp = state.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2))
    os.replace(temp, state)

save({'state': 'downloading', 'repo': REPO, 'revision': REVISION, 'directory': str(target), 'started': time.time()})
try:
    snapshot_download(REPO, revision=REVISION, local_dir=str(target), max_workers=4)
    manifest = json.load(urllib.request.urlopen('https://huggingface.co/api/models/' + REPO + '/revision/' + REVISION + '?blobs=true', timeout=30))
    assert manifest['sha'] == REVISION, 'Repository revision changed'
    files = []
    for entry in manifest['siblings']:
        path = target / entry['rfilename']
        assert path.is_file() and path.stat().st_size == entry['size'], str(path)
        files.append({'name': entry['rfilename'], 'size': entry['size'], 'sha256': entry.get('lfs', {}).get('sha256')})
    (target / 'download-manifest.json').write_text(json.dumps({'repo': REPO, 'revision': REVISION, 'files': files}, indent=2))
    save({'state': 'complete', 'repo': REPO, 'revision': REVISION, 'directory': str(target),
          'files': len(files), 'bytes': sum(f['size'] for f in files), 'finished': time.time()})
except BaseException as error:
    save({'state': 'failed', 'error': str(error), 'directory': str(target)})
    raise
