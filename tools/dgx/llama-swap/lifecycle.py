"""Lifecycle hooks for the registered llama-swap text containers."""
import argparse
from contextlib import ExitStack
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, urlopen

from model_control import IMAGE_CONTAINER, PROFILES, docker, fetch, idle, model_ids, running_containers

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from model_switch import available_memory_gib, stop_image_server, validate_download

OTHER_MODELS = {'mistral-small4-nvfp4', 'mistral-small4-nvfp4-eager',
                'qwen38-tensorfold-experimental', 'hy4-flash-512k-f16'}


def drain(profile):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if idle(PROFILES[profile]):
            return
        time.sleep(1)
    raise RuntimeError('Active inference remains on ' + profile)


def prepare(profile):
    if profile == 'mistral':
        spec = json.loads((HERE.parent / 'profiles.json').read_text())[profile]
        validate_download(spec)
    if IMAGE_CONTAINER in running_containers():
        stop_image_server()


def start(profile, name):
    live = running_containers()
    conflicts = live & (({item.container for item in PROFILES.values()} - {name}) | OTHER_MODELS)
    if conflicts:
        raise RuntimeError('Another text model is still running: ' + ', '.join(sorted(conflicts)))
    if name in live:
        return
    prepare(profile)
    if available_memory_gib() < PROFILES[profile].min_memory:
        raise RuntimeError('Insufficient available memory for ' + profile)
    docker('start', name)


def restore_images():
    if IMAGE_CONTAINER in running_containers():
        return
    if available_memory_gib() < 20:
        raise RuntimeError('Less than 20 GiB available for restarting image generation')
    token = (Path.home() / '.config/dgx-sandbox/token').read_text().strip()
    request = Request('http://10.8.0.10:8020/services/images/start', data=b'{}',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urlopen(request, timeout=45) as reply:
        if json.load(reply).get('status') not in ('ready', 'starting'):
            raise RuntimeError('Image server did not start')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'start', 'stop', 'restore-images'])
    parser.add_argument('profile', choices=PROFILES)
    args = parser.parse_args()
    name = PROFILES[args.profile].container
    if args.action == 'prepare':
        prepare(args.profile)
        return
    if args.action == 'restore-images':
        # A compatible profile drops the lock once its API responds.
        with (HERE / 'image-memory.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            restore_images()
        return
    with ExitStack() as held:
        if args.action == 'start':
            image_lock = held.enter_context((HERE / 'image-memory.lock').open('a'))
            fcntl.flock(image_lock, fcntl.LOCK_EX)
        with (HERE / 'lifecycle.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == 'start':
                start(args.profile, name)
            elif name in running_containers():
                try:
                    drain(args.profile)
                except OSError:
                    # A failed cold start has no API and can be stopped by llama-swap.
                    pass
                docker('stop', '--time', '30', name)
        if args.action == 'start':
            profile = PROFILES[args.profile]
            if not profile.exclusive_image:
                deadline = time.monotonic() + 1200
                while time.monotonic() < deadline:
                    if name not in running_containers():
                        raise RuntimeError('Model container stopped: ' + name)
                    try:
                        if profile.model in model_ids(fetch(profile.url, '/v1/models')):
                            break
                    except (OSError, ValueError, KeyError):
                        pass
                    time.sleep(2)
                else:
                    raise TimeoutError('Model API did not become ready: ' + name)
                held.close()
            # Keeping the process attached lets llama-swap observe an upstream exit.
            code = subprocess.check_output(['docker', 'wait', name], text=True)
            raise SystemExit(int(code))


if __name__ == '__main__':
    main()
