"""Migrate the existing Mistral eager container to a preserved rollback profile."""
from datetime import datetime
import fcntl
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import model_switch as switch
import prepare_mistral_small4 as prepare


def main():
    signal.signal(signal.SIGTERM, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    bundle = switch.BUNDLE
    backup = bundle / ('before-cuda-graphs-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(mode=0o700)
    original = switch.inspect(prepare.NAME)
    if '--enforce-eager' not in original['Config']['Cmd']:
        raise RuntimeError('Migration expects the original eager container; do not repeat it')
    if subprocess.run(['docker', 'inspect', prepare.EAGER_NAME], capture_output=True).returncode == 0:
        raise RuntimeError('Rollback container already exists; inspect it before migrating')
    experiment = switch.docker('ps', '--filter', 'name=mistral-small4-exp-', '--format', '{{.Names}}')
    if experiment:
        raise RuntimeError('Stop the model experiments before migrating')
    renamed = False
    files = ['model_switch.py', 'prepare_mistral_small4.py', 'profiles.json', 'mistral-container-spec.json']
    with (bundle / 'switch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if original['State']['Running'] and switch.inspect('qwen38-fp4local')['State']['Running']:
            raise RuntimeError('Both text models are running')
        if original['State']['Running'] or switch.inspect('qwen38-fp4local')['State']['Running']:
            if switch.active_requests():
                raise RuntimeError('Wait for active requests before migrating')
        switch.stop_image_server()
        for name in files:
            shutil.copy2(bundle / name, backup / name)
        snapshot = backup / 'mistral-container-before.json'
        snapshot.write_text(json.dumps(original, indent=2))
        snapshot.chmod(0o600)
        try:
            switch.docker('rename', prepare.NAME, prepare.EAGER_NAME)
            renamed = True
            prepare.main()
            current = switch.inspect(prepare.NAME)
            # Preserve the runtime image, mounts, and environment; only execution args differ.
            assert current['Image'] == original['Image']
            assert sorted(current['Config']['Env']) == sorted(original['Config']['Env'])
            mounts = lambda data: sorted((m['Source'], m['Destination'], m['RW']) for m in data['Mounts'])
            assert mounts(current) == mounts(original)
            for key in ['NetworkMode', 'IpcMode', 'SecurityOpt', 'DeviceRequests', 'ShmSize', 'Ulimits']:
                assert current['HostConfig'][key] == original['HostConfig'][key], key
            for name in ['model_switch.py', 'prepare_mistral_small4.py']:
                temporary = bundle / (name + '.cuda-next')
                shutil.copy2(Path(__file__).with_name(name), temporary)
                temporary.replace(bundle / name)
        except BaseException:
            if renamed:
                found = subprocess.run(['docker', 'inspect', prepare.NAME], capture_output=True, text=True)
                if found.returncode == 0:
                    assert not json.loads(found.stdout)[0]['State']['Running']
                    switch.docker('rm', prepare.NAME)
                switch.docker('rename', prepare.EAGER_NAME, prepare.NAME)
            for name in files:
                if (backup / name).exists():
                    shutil.copy2(backup / name, bundle / name)
            raise
    (backup / 'rollback-eager.sh').write_text(
        '#!/bin/sh\nset -eu\nexec python3 "$HOME/model-switch/model_switch.py" mistral-eager "$@"\n')
    print(json.dumps({'backup': str(backup), 'phase': 'prepared', 'eager_id': original['Id']}), flush=True)
    sys.argv = [str(bundle / 'model_switch.py'), 'mistral']
    switch.main()
    eager = switch.inspect(prepare.EAGER_NAME)
    assert eager['Id'] == original['Id'] and not eager['State']['Running']
    assert eager['Config']['Cmd'] == original['Config']['Cmd']
    switch.docker('update', '--restart', 'no', prepare.EAGER_NAME)
    result = {'backup': str(backup), 'active': prepare.NAME, 'rollback': prepare.EAGER_NAME,
              'eager_container_preserved': True, 'execution': 'cuda-graphs', 'context': 262144}
    (bundle / 'cuda-graphs-deployment.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
