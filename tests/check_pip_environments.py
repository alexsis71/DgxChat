"""Approval, session, cancellation and resource invariants. No downloads or Docker required."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/sandbox'))
import pip_environments as pip
import orch_tools
import sandbox_server
from shared_chats import ApiError

HOSTS = {'pypi.org': ['151.101.0.223'], 'files.pythonhosted.org': ['151.101.0.223']}


class PipStartupTests(unittest.TestCase):
    def test_bad_policy_keeps_http_and_python_alive_and_recovers_without_restart(self):
        for initial_state in ('missing', 'stale'):
            with self.subTest(policy=initial_state), tempfile.TemporaryDirectory() as root:
                state = {'value': initial_state}
                def policy_stat():
                    if state['value'] == 'missing':
                        raise FileNotFoundError('policy not published')
                    return SimpleNamespace(st_uid=0, st_mode=0o100644,
                                           st_mtime=time.time() - (120 if state['value'] == 'stale' else 0))
                policy = SimpleNamespace(stat=policy_stat, read_text=lambda: json.dumps({'network': pip.NETWORK, 'hosts': HOSTS}))
                # Default: local BOOT execution for portable tests. DGX_PIP_STARTUP_DOCKER=1 uses real Docker.
                # The production CLI still requires Docker for --allow-pip.
                args = SimpleNamespace(concurrency=1, cache_dir=root + '/files', cache_max_gb=1,
                                       allow_pip=True, unsafe_local=os.environ.get('DGX_PIP_STARTUP_DOCKER') != '1',
                                       image='dgx-sandbox:latest', memory='1g', cpus=1, allow_network=False,
                                       network_on_request=False, network_name='none', timeout=5)
                with patch.object(pip, 'POLICY_FILE', policy), patch.object(pip.PipEnvironments, '_maintenance'):
                    with self.assertLogs('pip_environments', level='WARNING') as logs:
                        runner = sandbox_server.Runner(args)
                    self.assertIn('network policy unavailable at startup', logs.output[0])
                    resolved = threading.Event()
                    with patch.object(runner.pip, '_image_id', return_value='sha256:test'), patch.object(
                            runner.pip, '_resolve', side_effect=lambda *a: resolved.set()) as resolve:
                        server = ThreadingHTTPServer(('127.0.0.1', 0), sandbox_server.make_handler(runner, 'test-token'))
                        thread = threading.Thread(target=server.serve_forever, daemon=True)
                        thread.start()
                        def call(path, payload=None):
                            request = urllib.request.Request('http://127.0.0.1:%d%s' % (server.server_port, path),
                                data=None if payload is None else json.dumps(payload).encode(),
                                headers={'Authorization': 'Bearer test-token', 'Content-Type': 'application/json'})
                            try:
                                response = urllib.request.urlopen(request, timeout=10)
                            except urllib.error.HTTPError as error:
                                response = error
                            with response:
                                return response.status, json.load(response)
                        try:
                            self.assertEqual(call('/health')[0], 200)
                            self.assertTrue(call('/health')[1]['pip'])
                            status, result = call('/run', {'code': 'print(6*7)'})
                            self.assertEqual(status, 200)
                            self.assertEqual(result['status'], 'ok')
                            self.assertEqual(result['stdout'].strip(), '42')
                            plan = {'packages': ['packaging==24.2'], 'session': 's12-0'}
                            self.assertEqual(call('/shared/pip/plan', plan)[0], 503)
                            resolve.assert_not_called()
                            self.assertFalse(list(Path(root).glob('files-python/plans/*')))
                            state['value'] = 'fresh'
                            status, result = call('/shared/pip/plan', plan)
                            self.assertEqual(status, 200)
                            self.assertEqual(result['state'], 'resolving')
                            self.assertTrue(resolved.wait(3))
                            self.assertEqual(resolve.call_count, 1)
                            self.assertTrue(runner.pip.enabled)
                        finally:
                            server.shutdown()
                            thread.join(3)
                            server.server_close()
                            runner.shared.db.close()


class FakeManager(pip.PipEnvironments):
    def __init__(self, root):
        super().__init__(root, 'image', None)
        self.enabled = True
        self.phases = []
        self.installs = 0
        self.pause = None

    def _image_id(self):
        return 'sha256:abc'

    def _kill(self, job):
        pass

    def _run_worker(self, job, phase, hosts=None):
        self.phases.append(phase)
        if phase == 'resolve':
            if self.pause:
                self.pause.wait(3)
            return {'packages': [{'name': 'Demo', 'version': '1.2', 'file': 'demo.whl', 'sha256': 'abc'}],
                    'download_bytes': 100, 'installed_bytes_estimate': 200}
        self.installs += 1
        site = self._job_dir(job) / 'install/site'
        site.mkdir(parents=True)
        (site / 'demo.py').write_text('VALUE = 42')
        return {'installed': True}


class PipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.m = FakeManager(self.temp.name)
        self.policy = patch.object(pip, 'network_policy', return_value=HOSTS)
        self.policy.start()

    def tearDown(self):
        self.policy.stop()
        self.temp.cleanup()

    def wait(self, plan, state):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            value = self.m.get(plan['id'], 's12-0')
            if value['state'] == state:
                return value
            time.sleep(.01)
        self.fail(value)

    def plan(self):
        plan = self.m.create(['demo>=1'], 's12-999')
        return self.wait(plan, 'approval_required')

    def test_requirements_reject_sources_and_options(self):
        for value in (['x @ https://a/x.whl'], ['git+https://a/x'], ['../x'], ['--index-url=x'],
                      ['x\ny'], ['x', 'X'], [], ['x'] * 17, [42], 'x', ['x==1; broken']):
            with self.subTest(value=value), self.assertRaises(ApiError):
                pip.validate_packages(value)
        self.assertEqual(pip.validate_packages(['demo[extra]>=1; python_version>="3"']),
                         ['demo[extra]>=1; python_version >= "3"'])

    def test_disabled_gate(self):
        self.m.enabled = False
        with self.assertRaises(ApiError):
            self.m.create(['demo'], 's12-0')
        self.assertEqual(self.m.phases, [])

    def test_no_install_before_approval_and_immutable_commit(self):
        plan = self.plan()
        self.assertEqual(plan['pins'], ['demo==1.2'])
        self.assertNotIn('packages', plan)
        self.assertEqual(self.m.installs, 0)
        self.assertIsNone(self.m.environment('s12-0'))
        self.m.decide(plan['id'], 's12-1', True)
        self.wait(plan, 'installed')
        env = self.m.environment('s12-543')
        self.assertEqual((Path(env['directory']) / 'demo.py').read_text(), 'VALUE = 42')
        self.assertEqual(env['image'], 'sha256:abc')
        self.m.decide(plan['id'], 's12-0', True)
        self.assertEqual(self.m.installs, 1)
        self.assertIsNone(self.m.environment('s13-0'))

    def test_denial_and_late_approval(self):
        plan = self.plan()
        self.m.decide(plan['id'], 's12-0', False)
        with self.assertRaises(ApiError):
            self.m.decide(plan['id'], 's12-0', True, True)
        self.assertEqual(self.m.installs, 0)
        self.assertFalse((self.m._session_dir('s12-0') / 'grants.json').exists())

    def test_expiry_and_wrong_session(self):
        plan = self.plan()
        with self.assertRaises(ApiError):
            self.m.decide(plan['id'], 's13-0', True)
        with self.m.lock:
            job = self.m._load(plan['id'], 's12-0')
            job['expires'] = time.time() - 1
            self.m._save(job)
        self.wait(plan, 'expired')
        with self.assertRaises(ApiError):
            self.m.decide(plan['id'], 's12-0', True)
        self.assertEqual(self.m.installs, 0)

    def test_remember_is_exact_and_scoped(self):
        plan = self.plan()
        self.m.decide(plan['id'], 's12-0', True, True)
        self.wait(plan, 'installed')
        again = self.m.create(['demo==1.2'], 's12-123')
        self.wait(again, 'installed')
        other = self.m.create(['demo'], 's13-0')
        deadline = time.monotonic() + 3
        while self.m.get(other['id'], 's13-0')['state'] == 'resolving' and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.m.get(other['id'], 's13-0')['state'], 'approval_required')
        grant_path = self.m._session_dir('s12-0') / 'grants.json'
        pip.atomic_json(grant_path, {'image': 'sha256:abc', 'pins': ['demo==1.1']})
        changed = self.m.create(['demo'], 's12-0')
        self.wait(changed, 'approval_required')

    def test_cancel_resolver_cannot_publish_approval_or_install(self):
        self.m.pause = threading.Event()
        plan = self.m.create(['demo'], 's12-0')
        self.m.cancel(plan['id'], 's12-0')
        self.m.pause.set()
        self.wait(plan, 'cancelled')
        deadline = time.monotonic() + 3
        while not self.m.slots.acquire(timeout=.01) and time.monotonic() < deadline:
            pass
        self.m.slots.release()
        self.assertEqual(self.m.get(plan['id'], 's12-0')['state'], 'cancelled')
        self.assertEqual(self.m.installs, 0)

    def test_pending_session_and_cache_budget(self):
        self.plan()
        with self.assertRaises(ApiError):
            self.m.create(['other'], 's12-99')
        with patch.object(self.m, '_cache_size', return_value=pip.MAX_CACHE_BYTES):
            with self.assertRaises(ApiError) as result:
                self.m.create(['other'], 's13-0')
        self.assertEqual(result.exception.status, 507)

    def test_docker_isolation_network_and_phase_timeout(self):
        seen = []
        def execute(cmd, body, timeout, kill, **kw):
            seen.append((cmd, json.loads(body), timeout))
            return SimpleNamespace(returncode=0, timed_out=False, overflow=False, out=b'{}')
        manager = pip.PipEnvironments(self.temp.name, 'image', execute)
        job = {'id': 'pip_' + 'a' * 32, 'container': 'dgxpip-test', 'session': 's12-0',
               'image': 'sha256:pinned', 'requirements': ['demo==1.2'], 'packages': [], 'state': 'resolving'}
        manager._save(job)
        manager._run_worker(job, 'resolve', HOSTS)
        manager._run_worker(job, 'install')
        for (cmd, body, seconds), network, expected in zip(seen, [pip.NETWORK, 'none'], [90, 120]):
            self.assertEqual(cmd[cmd.index('--network') + 1], network)
            self.assertIn('--read-only', cmd)
            self.assertEqual(cmd[cmd.index('--memory') + 1], '1g')
            self.assertIn('sha256:pinned', cmd)
            self.assertEqual(seconds, expected)

    def test_web_wait_emits_approval_and_respects_cancel_and_budget(self):
        plan = {'id': 'pip_x', 'state': 'approval_required', 'pins': ['demo==1.2']}
        manager = SimpleNamespace(create=lambda *a: plan, get=lambda *a: plan, cancel=lambda *a: cancelled.append(a))
        backend = SimpleNamespace(can_pip=lambda: True, runner=SimpleNamespace(pip=manager))
        tools = orch_tools.ToolBox(None, backend, None)
        state = orch_tools.ToolState(12, ['code'], [], False)
        cancelled, events = [], []
        job = SimpleNamespace(cancelled=False)
        def emit(kind, **data):
            events.append((kind, data))
            if kind == 'pip_approval':
                job.cancelled = True
        job.emit = emit
        with patch.object(orch_tools.time, 'sleep'):
            self.assertIn('отменена', tools._pip(job, {'packages': ['demo']}, state))
        self.assertEqual(len([e for e in events if e[0] == 'pip_approval']), 1)
        self.assertEqual(cancelled, [('pip_x', 's12-0')])
        state.counts['pip'] = 2
        self.assertIn('Лимит', tools._pip(job, {}, state))


if __name__ == '__main__':
    unittest.main()
