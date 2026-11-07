"""DGX-only integration: a generated fixture wheel, offline pip, read-only per-chat imports. No PyPI downloads."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/sandbox'))
import pip_environments as pip
import sandbox_server as server


def main():
    with tempfile.TemporaryDirectory(prefix='dgx-pip-test-') as folder:
        args = argparse.Namespace(cache_dir=folder + '/files', cache_max_gb=1, concurrency=1,
                                  image='dgx-sandbox:latest', unsafe_local=False, memory='1g', cpus=1,
                                  timeout=20, allow_network=False, network_on_request=False, network_name='none')
        runner = server.Runner(args)
        manager = runner.pip
        manager.enabled = True  # Test harness only: the fixture resolver below never accesses a network.
        real_worker = manager._run_worker

        def worker(job, phase, hosts=None):
            if phase != 'resolve':
                return real_worker(job, phase, hosts)
            wheels = manager._job_dir(job) / 'resolve/wheels'
            wheels.mkdir(parents=True)
            wheel = wheels / 'dgx_pip_fixture-1.0-py3-none-any.whl'
            with zipfile.ZipFile(wheel, 'w') as archive:
                archive.writestr('dgx_pip_fixture.py', 'VALUE = 42\n')
                archive.writestr('dgx_pip_fixture-1.0.dist-info/METADATA',
                                 'Metadata-Version: 2.1\nName: dgx-pip-fixture\nVersion: 1.0\n')
                archive.writestr('dgx_pip_fixture-1.0.dist-info/WHEEL',
                                 'Wheel-Version: 1.0\nGenerator: DgxChat-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
                archive.writestr('dgx_pip_fixture-1.0.dist-info/RECORD', '')
            return {'packages': [{'name': 'dgx-pip-fixture', 'version': '1.0', 'file': wheel.name,
                                  'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest(), 'bytes': wheel.stat().st_size}],
                    'download_bytes': wheel.stat().st_size, 'installed_bytes_estimate': 1000}

        manager._run_worker = worker
        with patch.object(pip, 'network_policy', return_value={}):
            plan = manager.create(['dgx-pip-fixture==1.0'], 's987654321-0')
        def wait(state):
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                value = manager.get(plan['id'], 's987654321-0')
                if value['state'] == state:
                    return value
                assert value['state'] not in pip.TERMINAL, value
                time.sleep(.1)
            raise AssertionError(value)
        wait('approval_required')
        assert manager.environment('s987654321-0') is None
        manager.decide(plan['id'], 's987654321-0', True)
        wait('installed')
        code = "import dgx_pip_fixture; print('FIXTURE', dgx_pip_fixture.VALUE)\n"
        code += "try:\n open('/work/_site/change.txt', 'w').write('bad')\nexcept OSError:\n print('READ_ONLY')\n"
        result = runner.run(code, session='s987654321-0')
        assert result['status'] == 'ok' and 'FIXTURE 42' in result['stdout'] and 'READ_ONLY' in result['stdout'], result
        assert result['files'] == [] and not runner.sessions.load('s987654321-0'), result
        other = runner.run('import dgx_pip_fixture', session='s987654322-0')
        assert other['status'] == 'runtime_error' and 'ModuleNotFoundError' in other['stderr'], other
        print(json.dumps({'offline_install': True, 'python_import': True, 'read_only': True,
                          'no_export': True, 'isolated_conversations': True}))


if __name__ == '__main__':
    main()
