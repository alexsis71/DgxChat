"""Lifecycle hooks for the two allowlisted llama-swap text models."""
import argparse
from contextlib import ExitStack
import fcntl
import json
from pathlib import Path
import sys
import time
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from model_switch import available_memory_gib, validate_download
from benchmark_mistral_spec import run
import benchmark_mistral_spec

benchmark_mistral_spec.ROOT = HERE
NAMES = {'qwen': 'qwen38-fp4local', 'mistral': 'mistral-small4-llama-swap'}
PORTS = {'qwen': 8002, 'mistral': 18003}
OTHER_MODELS = {'mistral-small4-nvfp4', 'mistral-small4-nvfp4-eager', 'qwen38-tensorfold-experimental'}


def running():
    return set(run('docker', 'ps', '--format', '{{.Names}}').splitlines())


def drain(profile):
    url = f'http://127.0.0.1:{PORTS[profile]}/metrics'
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with urllib.request.urlopen(url, timeout=3) as reply:
            lines = reply.read().decode().splitlines()
        samples = [float(line.rsplit(' ', 1)[1]) for line in lines
                   if line.startswith(('vllm:num_requests_running{', 'vllm:num_requests_waiting{'))]
        if samples and not any(samples):
            return
        time.sleep(1)
    raise RuntimeError('Active inference remains on ' + profile)


def start(profile, name):
    live = running()
    conflicts = live & ((set(NAMES.values()) - {name}) | OTHER_MODELS)
    if conflicts:
        raise RuntimeError('Another text model is still running: ' + ', '.join(sorted(conflicts)))
    if name in live:
        return
    spec = json.loads((HERE.parent / 'profiles.json').read_text())[profile]
    if profile == 'mistral':
        validate_download(spec)
        benchmark_mistral_spec.stop_images()
    if available_memory_gib() < spec['min_available_gib']:
        raise RuntimeError('Insufficient available memory for ' + profile)
    run('docker', 'start', name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'stop'])
    parser.add_argument('profile', choices=NAMES)
    args = parser.parse_args()
    name = NAMES[args.profile]
    with ExitStack() as held:
        if args.action == 'start' and args.profile == 'mistral':
            image_lock = held.enter_context((HERE / 'image-memory.lock').open('a'))
            fcntl.flock(image_lock, fcntl.LOCK_EX)
        with (HERE / 'lifecycle.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == 'start':
                start(args.profile, name)
            elif name in running():
                try:
                    drain(args.profile)
                except OSError:
                    # A failed cold start has no API and can be stopped by llama-swap.
                    pass
                run('docker', 'stop', '--time', '30', name, timeout=45)
        if args.action == 'start':
            # Keeping the process attached lets llama-swap observe an upstream exit.
            code = run('docker', 'wait', name, timeout=None)
            raise SystemExit(int(code))


if __name__ == '__main__':
    main()
