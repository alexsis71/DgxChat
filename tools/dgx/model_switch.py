"""Switch prepared model profiles on port 8002; failed starts restore the previous container."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import time
import urllib.request

BUNDLE = Path.home() / 'model-switch'
BASE = 'http://127.0.0.1:8002'
IMAGE_CONTAINER = 'qwen-image-sd'


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, stderr=subprocess.STDOUT).strip()


def inspect(name):
    return json.loads(docker('inspect', name))[0]


def request(url, token=None):
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as response:
        return json.load(response)


def active_requests():
    # Check both web jobs and inference requests, including Qwen Code/Delphi.
    token_path = Path.home() / '.config/dgx-sandbox/token'
    token = token_path.read_text().strip()
    api = 'http://10.8.0.10:8020/shared'
    chats = request(api + '/chats', token)['chats']
    for chat in chats:
        if request(api + '/chats/%d/job' % chat['id'], token).get('job_id'):
            return True
    with urllib.request.urlopen(BASE + '/metrics', timeout=5) as response:
        metrics = response.read(4 * 1024**2).decode()
    seen = False
    for line in metrics.splitlines():
        if line.startswith(('vllm:num_requests_running{', 'vllm:num_requests_waiting{',
                            'tensorfold:num_requests_running ', 'tensorfold:num_requests_waiting ')):
            seen = True
            if float(line.rsplit(' ', 1)[1]) > 0:
                return True
    if not seen:
        raise RuntimeError('Inference activity metrics unavailable')
    return False


def stop_image_server():
    if not inspect(IMAGE_CONTAINER)['State']['Running']:
        return
    print('Stopping image server to release GPU memory...', flush=True)
    token = (Path.home() / '.config/dgx-sandbox/token').read_text().strip()
    req = urllib.request.Request('http://10.8.0.10:8020/services/images/stop', data=b'{}',
                                 headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=40) as response:
        result = json.load(response)
    if result.get('status') != 'stopped' or inspect(IMAGE_CONTAINER)['State']['Running']:
        raise RuntimeError('Image server could not be stopped safely: ' + str(result))
    print('Image server stopped.', flush=True)


def validate_download(profile):
    folder = Path(profile['directory'])
    manifest = json.loads((folder / 'download-manifest.json').read_text())
    if manifest['revision'] != profile['revision']:
        raise RuntimeError('Mistral revision does not match the prepared profile')
    if manifest.get('sha256_verified') is not True:
        raise RuntimeError('Mistral weight checksums have not been verified yet')
    for entry in manifest['files']:
        path = folder / entry['name']
        if not path.is_file() or path.stat().st_size != entry['size']:
            raise RuntimeError('Download is incomplete: ' + str(path))


def available_memory_gib():
    mem = dict(line.split(':', 1) for line in Path('/proc/meminfo').read_text().splitlines())
    return int(mem['MemAvailable'].split()[0]) / 1024**2


def wait_ready(name, model, timeout, max_model_len=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not inspect(name)['State']['Running']:
            raise RuntimeError('Container stopped; inspect docker logs ' + name)
        try:
            models = request(BASE + '/v1/models')['data']
        except (OSError, ValueError, KeyError):
            pass
        else:
            matching = next((m for m in models if m['id'] == model), None)
            if matching:
                if max_model_len is not None and matching.get('max_model_len') != max_model_len:
                    raise RuntimeError('API context differs from the profile: expected %d, got %r' %
                                       (max_model_len, matching.get('max_model_len')))
                return
        time.sleep(2)
    raise TimeoutError('API did not become ready within %d seconds' % timeout)


def smoke_generate(model):
    body = {'model': model, 'messages': [{'role': 'user', 'content': 'Reply with the word OK.'}],
            'max_tokens': 32, 'temperature': 0, 'chat_template_kwargs': {'enable_thinking': False}}
    req = urllib.request.Request(BASE + '/v1/chat/completions', data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=180) as response:
        result = json.load(response)
    if not result.get('choices') or not result['choices'][0].get('message', {}).get('content'):
        raise RuntimeError('The new model returned no text in its generation check')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    profiles = json.loads((BUNDLE / 'profiles.json').read_text())
    parser.add_argument('model', choices=['status', *profiles])
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--force', action='store_true', help='allow stopping active requests or unavailable idle checks')
    parser.add_argument('--timeout', type=int, default=1800)
    args = parser.parse_args()
    if args.model == 'status':
        print(json.dumps({k: inspect(v['container'])['State']['Status'] for k, v in profiles.items()}, indent=2))
        return
    with (BUNDLE / 'switch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = profiles[args.model]
        name = target['container']
        target_info = inspect(name)
        others = [v for k, v in profiles.items() if k != args.model]
        running = [v for v in others if inspect(v['container'])['State']['Running']]
        if len(running) > 1:
            raise RuntimeError('Multiple model containers are running; resolve the conflict manually')
        if target_info['State']['Running']:
            if running:
                raise RuntimeError('Both model containers are running; resolve the conflict manually')
            wait_ready(name, target['model'], args.timeout, target.get('max_model_len'))
            print('Already active: ' + args.model)
            return
        if target.get('family', args.model) == 'mistral':
            validate_download(target)
        if running and not args.force:
            if active_requests():
                raise RuntimeError('Active requests found; wait for completion or use --force explicitly')
        if args.dry_run:
            print(json.dumps({'stop': [v['container'] for v in running], 'start': name,
                              'stop_image_server': inspect(IMAGE_CONTAINER)['State']['Running'],
                              'execution': target.get('execution'), 'max_model_len': target.get('max_model_len'),
                              'port': 8002, 'rollback_on_error': True}))
            return
        # A busy/unknown generation must leave the current text model untouched, including with --force.
        stop_image_server()
        previous = running[0] if running else None
        prior_restart = target_info['HostConfig']['RestartPolicy']['Name']
        try:
            if previous:
                print('Stopping ' + previous['container'] + '...', flush=True)
                docker('stop', '--time', '60', previous['container'])
            # This is measured after releasing the other model's memory.
            available_gib = available_memory_gib()
            print('Available memory: %.1f GiB' % available_gib, flush=True)
            if available_gib < target['min_available_gib']:
                raise RuntimeError('Only %.1f GiB available; profile requires %d GiB. Other GPU workloads were left intact.' %
                                   (available_gib, target['min_available_gib']))
            print('Starting ' + name + '; waiting for API readiness...', flush=True)
            docker('start', name)
            wait_ready(name, target['model'], args.timeout, target.get('max_model_len'))
            smoke_generate(target['model'])
            docker('update', '--restart', 'no' if target.get('experimental') else 'unless-stopped', name)
            print(json.dumps({'active': args.model, 'api': BASE + '/v1', 'model': target['model'],
                              'execution': target.get('execution'), 'max_model_len': target.get('max_model_len')}))
        except BaseException:
            if inspect(name)['State']['Running']:
                docker('stop', '--time', '30', name)
            docker('update', '--restart', prior_restart, name)
            if previous:
                docker('start', previous['container'])
                wait_ready(previous['container'], previous['model'], args.timeout, previous.get('max_model_len'))
                print('Restored previous model: ' + previous['container'], flush=True)
            raise


if __name__ == '__main__':
    main()
