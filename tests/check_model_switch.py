"""Request normalization, streaming preservation, and safe model switch failure paths."""
import asyncio
import importlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/dgx'))
from dgx_mistral_compat import normalize_request, ReasoningCompatibility


class CompatibilityTests(unittest.TestCase):
    def test_controls(self):
        for effort in ['low', 'medium', 'high', 'xhigh']:
            self.assertEqual(normalize_request({'reasoning_effort': effort})['reasoning_effort'], 'high')
        self.assertEqual(normalize_request({'reasoning_effort': 'high', 'chat_template_kwargs': {'enable_thinking': False}}),
                         {'reasoning_effort': 'none'})
        self.assertEqual(normalize_request({'chat_template_kwargs': {'enable_thinking': True}}), {'reasoning_effort': 'high'})
        self.assertEqual(normalize_request({'chat_template_kwargs': {'unknown': True}}),
                         {'chat_template_kwargs': {'unknown': True}})
        self.assertEqual(normalize_request({'reasoning_effort': 'bogus'}), {'reasoning_effort': 'bogus'})

    def test_chunked_request_and_unbuffered_sse(self):
        captured, sent = {}, []
        async def backend(scope, receive, send):
            message = await receive()
            captured['body'] = json.loads(message['body'])
            captured['headers'] = dict(scope['headers'])
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'data: first\n\n', 'more_body': True})
            self.assertEqual(sent[-1]['body'], b'data: first\n\n')
            await send({'type': 'http.response.body', 'body': b'data: [DONE]\n\n'})
        chunks = iter([{'type': 'http.request', 'body': b'{"chat_template_kwargs":', 'more_body': True},
                       {'type': 'http.request', 'body': b'{"enable_thinking":false},"stream":true}', 'more_body': False}])
        async def receive():
            return next(chunks)
        async def send(message):
            sent.append(message)
        scope = {'type': 'http', 'method': 'POST', 'path': '/v1/chat/completions', 'headers': [(b'content-length', b'1')]}
        asyncio.run(ReasoningCompatibility(backend)(scope, receive, send))
        self.assertEqual(captured['body'], {'reasoning_effort': 'none', 'stream': True})
        self.assertEqual(len([m for m in sent if m['type'] == 'http.response.body']), 2)


@unittest.skipUnless(os.name == 'posix', 'Linux flock required')
class ImageStopTests(unittest.TestCase):
    def test_safe_stop_uses_authenticated_api_and_verifies_docker_state(self):
        module = importlib.import_module('model_switch')
        with tempfile.TemporaryDirectory() as root:
            token = Path(root) / '.config/dgx-sandbox/token'
            token.parent.mkdir(parents=True)
            token.write_text('test-token')
            with patch.object(Path, 'home', return_value=Path(root)), patch.object(module, 'inspect', side_effect=[
                    {'State': {'Running': True}}, {'State': {'Running': False}}]), patch.object(
                    module.urllib.request, 'urlopen', return_value=io.BytesIO(b'{"status":"stopped"}')) as post:
                module.stop_image_server()
                req = post.call_args.args[0]
                self.assertEqual(req.get_method(), 'POST')
                self.assertTrue(req.full_url.endswith('/services/images/stop'))
                self.assertEqual(req.get_header('Authorization'), 'Bearer test-token')

    def test_stopped_image_server_does_not_need_api(self):
        module = importlib.import_module('model_switch')
        with patch.object(module, 'inspect', return_value={'State': {'Running': False}}), patch.object(
                module.urllib.request, 'urlopen') as post:
            module.stop_image_server()
            post.assert_not_called()

    def test_busy_response_is_not_treated_as_a_stopped_server(self):
        module = importlib.import_module('model_switch')
        with tempfile.TemporaryDirectory() as root:
            token = Path(root) / '.config/dgx-sandbox/token'
            token.parent.mkdir(parents=True)
            token.write_text('test-token')
            with patch.object(Path, 'home', return_value=Path(root)), patch.object(module, 'inspect', return_value={
                    'State': {'Running': True}}), patch.object(module.urllib.request, 'urlopen', return_value=io.BytesIO(
                    b'{"status":"busy","reason":"Remote job state is unknown"}')), self.assertRaises(RuntimeError):
                module.stop_image_server()


@unittest.skipUnless(os.name == 'posix', 'Linux flock required')
class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('model_switch')
        self.temp = tempfile.TemporaryDirectory()
        folder = Path(self.temp.name)
        (folder / 'profiles.json').write_text(json.dumps({
            'qwen': {'container': 'qwen', 'model': 'qwen', 'min_available_gib': 86},
            'mistral': {'container': 'mistral', 'model': 'mistral', 'min_available_gib': 82}}))
        self.running = {'qwen': True, 'mistral': False}
        self.operations = []
        self.patches = [patch.object(self.module, 'BUNDLE', folder),
                        patch.object(self.module, 'validate_download'),
                        patch.object(self.module, 'active_requests', return_value=False),
                        patch.object(self.module, 'available_memory_gib', return_value=100),
                        patch.object(self.module, 'wait_ready'),
                        patch.object(self.module, 'smoke_generate'),
                        patch.object(self.module, 'stop_image_server'),
                        patch.object(self.module, 'inspect', side_effect=lambda name: {
                            'State': {'Running': self.running[name]}, 'HostConfig': {'RestartPolicy': {'Name': 'no'}}}),
                        patch.object(self.module, 'docker', side_effect=self.docker),
                        patch.object(sys, 'argv', ['model_switch.py', 'mistral'])]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def docker(self, *args):
        self.operations.append(args)
        if args[0] == 'start':
            self.running[args[-1]] = True
        elif args[0] == 'stop':
            self.running[args[-1]] = False
        return ''

    def test_successful_switch(self):
        self.module.main()
        self.assertEqual(self.running, {'qwen': False, 'mistral': True})

    def test_busy_leaves_qwen_running(self):
        self.module.active_requests.return_value = True
        with self.assertRaises(RuntimeError):
            self.module.main()
        self.assertEqual(self.operations, [])

    def test_incomplete_download_leaves_qwen_running(self):
        self.module.validate_download.side_effect = RuntimeError('incomplete')
        with self.assertRaises(RuntimeError):
            self.module.main()
        self.assertEqual(self.operations, [])

    def test_failed_start_restores_qwen(self):
        self.module.wait_ready.side_effect = [TimeoutError('startup failed'), None]
        with self.assertRaises(TimeoutError):
            self.module.main()
        self.assertEqual(self.running, {'qwen': True, 'mistral': False})

    def test_insufficient_memory_restores_qwen_without_starting_mistral(self):
        self.module.available_memory_gib.return_value = 70
        with self.assertRaises(RuntimeError):
            self.module.main()
        self.assertEqual(self.running, {'qwen': True, 'mistral': False})
        self.assertNotIn(('start', 'mistral'), self.operations)

    def test_failed_generation_restores_qwen(self):
        self.module.smoke_generate.side_effect = RuntimeError('kernel failure')
        with self.assertRaises(RuntimeError):
            self.module.main()
        self.assertEqual(self.running, {'qwen': True, 'mistral': False})

    def test_busy_image_server_preserves_current_model_even_with_force(self):
        self.module.stop_image_server.side_effect = RuntimeError('image generation busy')
        with patch.object(sys, 'argv', ['model_switch.py', 'mistral', '--force']), self.assertRaises(RuntimeError):
            self.module.main()
        self.assertEqual(self.operations, [])
        self.assertTrue(self.running['qwen'])

    def test_image_server_stops_before_qwen(self):
        self.module.stop_image_server.side_effect = lambda: self.operations.append(('image_stop',))
        self.module.main()
        self.assertEqual(self.operations[0], ('image_stop',))
        self.assertEqual(self.operations[1], ('stop', '--time', '60', 'qwen'))

    def add_eager_profile(self):
        path = self.module.BUNDLE / 'profiles.json'
        profiles = json.loads(path.read_text())
        profiles['mistral']['max_model_len'] = 262144
        profiles['mistral-eager'] = dict(profiles['mistral'], container='eager', family='mistral', execution='eager')
        path.write_text(json.dumps(profiles))
        self.running['eager'] = False

    def test_failed_graph_start_restores_eager(self):
        self.add_eager_profile()
        self.running.update(qwen=False, eager=True)
        self.module.wait_ready.side_effect = [TimeoutError('graph startup failed'), None]
        with self.assertRaises(TimeoutError):
            self.module.main()
        self.assertEqual(self.running, {'qwen': False, 'mistral': False, 'eager': True})
        self.module.wait_ready.assert_called_with('eager', 'mistral', 1800, 262144)

    def test_explicit_eager_rollback_validates_weights_and_context(self):
        self.add_eager_profile()
        self.running.update(qwen=False, mistral=True)
        with patch.object(sys, 'argv', ['model_switch.py', 'mistral-eager']):
            self.module.main()
        self.assertEqual(self.running, {'qwen': False, 'mistral': False, 'eager': True})
        self.module.validate_download.assert_called_once()
        self.module.wait_ready.assert_called_with('eager', 'mistral', 1800, 262144)

    def test_conflicting_previous_profiles_leave_everything_running(self):
        self.add_eager_profile()
        self.running['eager'] = True
        with self.assertRaisesRegex(RuntimeError, 'Multiple model'):
            self.module.main()
        self.assertEqual(self.operations, [])


@unittest.skipUnless(os.name == 'posix', 'Linux flock required')
class ReadyTests(unittest.TestCase):
    def test_context_mismatch_is_rejected_instead_of_waiting(self):
        module = importlib.import_module('model_switch')
        with patch.object(module, 'inspect', return_value={'State': {'Running': True}}), patch.object(
                module, 'request', return_value={'data': [{'id': 'mistral', 'max_model_len': 131072}]}):
            with self.assertRaisesRegex(RuntimeError, 'API context differs'):
                module.wait_ready('graphs', 'mistral', 10, 262144)

    def test_expected_context_is_ready(self):
        module = importlib.import_module('model_switch')
        with patch.object(module, 'inspect', return_value={'State': {'Running': True}}), patch.object(
                module, 'request', return_value={'data': [{'id': 'mistral', 'max_model_len': 262144}]}):
            module.wait_ready('graphs', 'mistral', 10, 262144)


if __name__ == '__main__':
    unittest.main()
