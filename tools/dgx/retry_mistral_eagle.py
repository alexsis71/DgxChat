"""Retry the two saved EAGLE experiments with isolated loader/API backports."""
import fcntl
import json
from pathlib import Path
import signal
import time

import benchmark_mistral_spec as bench
from patch_mistral_eagle_loader import MODULE


def main():
    signal.signal(signal.SIGTERM, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with (Path.home() / 'model-switch/switch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        outcomes = json.loads((bench.ROOT / 'summary.json').read_text())
        profiles = Path.home() / 'model-switch/profiles.json'
        before = profiles.read_bytes()
        try:
            bench.ensure_idle(expect_api=False)
            # Original container may still be loading after the first pass.
            try:
                bench.api('/v1/models', timeout=3)
            except OSError:
                pass
            else:
                bench.ensure_idle()
            assert not bench.inspect('qwen-image-sd')['State']['Running']
            original = bench.ROOT / 'eagle-original.py'
            for name in [bench.NAMES[0], bench.NAMES[2]]:
                assert not bench.inspect(name)['State']['Running']
                bench.run('docker', 'cp', str(original), name + ':' + MODULE)
                bench.run('/usr/bin/python3', str(Path(__file__).with_name('patch_mistral_eagle_loader.py')),
                          name, '--artifacts', str(bench.ROOT / 'patch-v2' / name))
            if bench.inspect(bench.ORIGINAL)['State']['Running']:
                bench.run('docker', 'stop', '--time', '60', bench.ORIGINAL, timeout=75)
            for label, name in [('eagle_eager_v2', bench.NAMES[0]), ('eagle_graphs_v2', bench.NAMES[2])]:
                bench.state('starting', profile=label, container=name)
                started = time.monotonic()
                try:
                    bench.run('docker', 'start', name)
                    bench.wait_ready(name)
                    ready_s = time.monotonic() - started
                    result = bench.benchmark(label)
                    result['startup_s'] = ready_s
                    result['tool_check'] = bench.verify_tools()
                    outcomes[label] = result
                except Exception as error:
                    outcomes[label] = {'error': str(error)}
                finally:
                    (bench.ROOT / (label + '-container.log')).write_text(bench.run('docker', 'logs', name))
                    if bench.inspect(name)['State']['Running']:
                        bench.run('docker', 'stop', '--time', '30', name, timeout=45)
                    bench.save('summary.json', outcomes)
        finally:
            bench.state('restoring_baseline', summary=outcomes)
            bench.rollback()
            bench.wait_ready(bench.ORIGINAL)
            assert profiles.read_bytes() == before
            bench.state('finished', summary=outcomes, baseline_restored=True)


if __name__ == '__main__':
    main()
