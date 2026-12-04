"""Wait for the bounded downloader, then verify every weight shard against its Hugging Face SHA-256."""
import hashlib
import json
import os
from pathlib import Path
import time

BUNDLE = Path.home() / 'model-switch'
STATE = BUNDLE / 'mistral-verification.json'


def save(value):
    temp = STATE.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2))
    os.replace(temp, STATE)


def main():
    save({'state': 'waiting_for_download'})
    while True:
        status = json.loads((BUNDLE / 'mistral-download.json').read_text())
        if status['state'] == 'failed':
            raise RuntimeError('Downloader failed: ' + status.get('error', ''))
        if status['state'] == 'complete':
            break
        time.sleep(10)
    folder = Path(status['directory'])
    path = folder / 'download-manifest.json'
    manifest = json.loads(path.read_text())
    shards = [f for f in manifest['files'] if f['name'].endswith('.safetensors')]
    assert len(shards) == 13
    checked = []
    for entry in shards:
        if not entry.get('sha256'):
            raise RuntimeError('No trusted SHA-256 for ' + entry['name'])
        save({'state': 'verifying', 'checked': len(checked), 'total': len(shards), 'file': entry['name']})
        with (folder / entry['name']).open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if hasattr(os, 'posix_fadvise'):
                os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        if actual != entry['sha256']:
            raise RuntimeError('SHA-256 mismatch: ' + entry['name'])
        checked.append(entry['name'])
    manifest['sha256_verified'] = True
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(manifest, indent=2))
    os.replace(temp, path)
    save({'state': 'complete', 'revision': manifest['revision'], 'verified_shards': len(checked), 'finished': time.time()})
    print('All 13 Mistral weight shards match Hugging Face SHA-256', flush=True)


if __name__ == '__main__':
    try:
        main()
    except BaseException as error:
        save({'state': 'failed', 'error': str(error)})
        raise
