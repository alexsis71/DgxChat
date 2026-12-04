"""Contract, consent, HTTP routing, budgets, and Delphi/Web declaration parity. No browser/downloads required."""
import base64
import copy
import json
from pathlib import Path
import re
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools/sandbox'))
import browser_request as contract
import sandbox_server as server
import orch_tools

REQUEST = {'url': 'https://example.com/', 'network': True}


class ContractTests(unittest.TestCase):
    def test_rejects_code_and_invalid_actions_or_budgets(self):
        for extra in ({'code': 'print(1)'}, {'actions': [{'action': 'evaluate', 'selector': 'x'}]},
                      {'actions': [{}] * 11}, {'timeout': 61}, {'timeout': True}, {'timeout': float('nan')},
                      {'screenshot': 'yes'}, {'actions': [{'action':'fill','selector':'input'}]},
                      {'url':'file:///etc/passwd'}, {'url':'https://user:password@example.com/'}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                contract.validate_request(dict(REQUEST, **extra))

    def test_network_is_explicit_and_default_time_is_preserved(self):
        for value in (None, False, 1, 'true'):
            with self.assertRaises(ValueError):
                contract.validate_request(dict(REQUEST, network=value))
        self.assertEqual(contract.validate_request(REQUEST)['timeout'], 20)

    def test_delphi_and_web_publish_the_same_tool(self):
        text = (ROOT / 'src/repository/uOpenAiChatClient.pas').read_text(encoding='utf-8-sig')
        declaration = text.split('  BROWSER_TOOL_JSON =', 1)[1].split('  BASH_TOOL_JSON =', 1)[0]
        raw = ''.join(piece.replace("''", "'") for piece in re.findall(r"'((?:[^']|'')*)'", declaration))
        self.assertEqual(json.loads(raw), contract.BROWSER_TOOL)
        self.assertEqual(orch_tools.TOOL_DECLARATIONS['browser_playwright'], contract.BROWSER_TOOL)


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.runner = server.Runner.__new__(server.Runner)
        self.runner.args = SimpleNamespace(browser_image='browser:fixed', unsafe_local=False, timeout=20,
            allow_network=False, network_on_request=True, network_name='approved-net', image='code:unchanged', cpus=1, memory='1g')
        self.runner.worker = Mock(return_value={'status':'ok','stdout':'{}','files':[]})
        self.backend = server.RunnerBackend(self.runner)

    def test_no_consent_no_launch(self):
        self.assertIn('error', self.backend.browser(REQUEST, False))
        self.runner.worker.assert_not_called()

    def test_server_network_off_cannot_be_bypassed(self):
        self.runner.args.network_on_request = False
        self.assertIn('error', self.backend.browser(REQUEST, True))
        self.runner.worker.assert_not_called()

    def test_fixed_separate_image_and_existing_limits(self):
        result = self.backend.browser(dict(REQUEST, timeout=60), True)
        args, kwargs = self.runner.worker.call_args
        self.assertEqual(args[0], 'browser_playwright.py')
        self.assertEqual(json.loads(args[1])['timeout'], 58)
        self.assertEqual(kwargs['timeout'], 60)
        self.assertEqual(kwargs['image'], 'browser:fixed')
        self.assertEqual(kwargs['network'], 'approved-net')
        self.assertEqual((kwargs['memory'], kwargs['pids']), (server.SHOT_MEMORY, server.SHOT_PIDS))
        self.assertTrue(result['network'])
        cmd, _ = self.runner._docker_cmd(['browser'], 'approved-net', image='browser:fixed')
        self.assertEqual(cmd[-2], 'browser:fixed')
        self.assertNotIn('/repos:ro', ' '.join(cmd))

    def test_outer_timeout_is_a_normal_tool_result(self):
        self.runner.worker.return_value = {'error':'timeout'}
        result = self.backend.browser(REQUEST, True)
        self.assertEqual(result['status'], 'timeout')
        self.assertTrue(result['timed_out'])

    def test_http_run_keeps_auth_and_rejects_mixed_modes(self):
        http = ThreadingHTTPServer(('127.0.0.1', 0), server.make_handler(self.runner, 'test-token'))
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            def post(data, token='test-token'):
                req = urllib.request.Request('http://127.0.0.1:%d/run' % http.server_port,
                    data=json.dumps(data).encode(), headers={'Authorization':'Bearer '+token})
                try:
                    response = urllib.request.urlopen(req, timeout=3)
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    return response.status, json.load(response)
            self.assertEqual(post({'browser':REQUEST,'network':True}, 'bad')[0], 401)
            self.assertEqual(post({'browser':REQUEST,'network':True,'code':'print(1)'})[0], 400)
            self.assertEqual(post({'browser':REQUEST,'network':False})[0], 422)
            self.runner.worker.assert_not_called()
            self.assertEqual(post({'browser':REQUEST,'network':True})[1]['status'], 'ok')
        finally:
            http.shutdown(); thread.join(3); http.server_close()


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.backend = SimpleNamespace(can_browser=lambda:True, can_network=lambda:True,
            browser=Mock(return_value={'status':'ok','exit_code':0,'stdout':'{"url":"https://example.com/","text":"42"}',
                'files':[{'name':'browser.jpg','b64':base64.b64encode(b'image').decode()}], 'vision_b64':'aW1hZ2U='}))
        self.box = orch_tools.ToolBox(Mock(), self.backend)
        self.box._keep_file = Mock(return_value=[])
        self.job = SimpleNamespace(emit=Mock())
        self.state = orch_tools.ToolState(1, ['code'], [], False)

    def test_web_job_denial_never_calls_browser(self):
        result = self.box.execute(None, self.job, {'name':'browser_playwright','args':json.dumps(REQUEST)}, self.state)
        self.assertEqual(result, orch_tools.NETWORK_DENIED)
        self.backend.browser.assert_not_called()

    def test_disabled_code_group_cannot_call_browser(self):
        self.state.enabled = []
        self.state.network = True
        result = self.box.execute(None, self.job, {'name':'browser_playwright','args':json.dumps(REQUEST)}, self.state)
        self.assertIn('выключен', result)
        self.backend.browser.assert_not_called()

    def test_disabled_browser_is_not_advertised(self):
        self.backend.can_browser = lambda: False
        names = [tool['function']['name'] for tool in self.box.declarations(self.state)]
        self.assertNotIn('browser_playwright', names)

    def test_files_and_vision_are_kept_and_browser_budget_is_shared(self):
        self.state.network = True
        for _ in range(3):
            self.box.execute(None, self.job, {'name':'browser_playwright','args':json.dumps(REQUEST)}, self.state)
        self.assertEqual(self.state.counts['code'], 3)
        self.assertEqual(len(self.state.vision), 3)
        self.assertEqual(self.box._keep_file.call_count, 3)
        result = self.box.execute(None, self.job, {'name':'browser_playwright','args':json.dumps(REQUEST)}, self.state)
        self.assertIn('Лимит', result)
        self.assertEqual(self.backend.browser.call_count, 3)


if __name__ == '__main__':
    unittest.main()
