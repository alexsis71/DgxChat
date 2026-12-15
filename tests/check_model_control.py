"""Exercise the shared model API without starting or stopping Docker containers."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/dgx/llama-swap'))
import model_control as control
import pass_through


class ModelSwitchTests(unittest.TestCase):
    qwen = control.PROFILES['qwen4']
    hy4 = control.PROFILES['hy4']

    def setUp(self):
        self.active = self.qwen
        self.allow_load = threading.Event()
        self.loading = threading.Event()
        self.fail_load = False
        self.busy = False
        self.images = False
        prepare = patch.object(control.ModelControl, '_prepare')
        self.prepare = prepare.start()
        self.addCleanup(prepare.stop)
        for name, effect in (('docker', self.docker), ('running_containers', self.running), ('fetch', self.fetch)):
            patcher = patch.object(control, name, side_effect=effect)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = pass_through.serve('127.0.0.1:0', 'http://swap', 'http://main', managed=True)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.allow_load.set)
        self.base = 'http://127.0.0.1:%d' % self.server.server_port

    def running(self):
        names = {self.active.container} if self.active else set()
        if self.images:
            names.add(control.IMAGE_CONTAINER)
        return names

    def docker(self, *args):
        if args[0] == 'stop':
            assert args[-1] == self.active.container
            self.active = None
        else:
            assert args[:2] == ('container', 'inspect')
        return ''

    def fetch(self, base, path, **kwargs):
        if path == '/metrics':
            return f'vllm:num_requests_running{{engine="0"}} {int(self.busy)}\n'.encode()
        if path == '/v1/models':
            models = control.BY_MODEL.keys() if base == 'http://swap' else [self.active.model] if self.active else []
            return json.dumps({'data': [{'id': model} for model in models]}).encode()
        if path.startswith('/upstream/'):
            target = control.BY_MODEL[path.split('/')[2]]
            if target == self.hy4:
                self.loading.set()
                assert self.allow_load.wait(3)
                if self.fail_load:
                    raise OSError('simulated startup failure')
            self.active = target
            return self.fetch(target.url, '/v1/models')
        assert path.startswith('/api/models/')
        return b'{}'

    def request(self, model=None, path=control.CONTROL_PATH):
        data = json.dumps({'model': model}).encode() if model is not None else None
        request = Request(self.base + path, data=data, headers={'Content-Type': 'application/json'})
        try:
            reply = urlopen(request, timeout=4)
        except HTTPError as error:
            reply = error
        with reply:
            return reply.status, json.load(reply)

    def finished(self):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            _, state = self.request()
            if state['status'] != 'switching':
                return state
            time.sleep(.025)
        self.fail('model switch did not finish')

    def test_api_status_switch_and_conflicting_selection(self):
        status, current = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(current['active_model'], self.qwen.model)
        self.assertEqual({row['id'] for row in current['models']}, set(control.BY_MODEL))
        self.assertEqual(self.request(self.qwen.model)[0], 200)
        self.assertEqual(self.request('ghost')[0], 400)
        status, pending = self.request(self.hy4.model)
        self.assertEqual(status, 202)
        self.assertEqual(pending['target_model'], self.hy4.model)
        self.assertIsNone(pending['active_model'])
        self.assertTrue(self.loading.wait(3))
        self.assertEqual(self.request(self.hy4.model)[0], 202)
        self.assertEqual(self.request(self.qwen.model)[0], 409)
        self.assertEqual(self.request(self.qwen.model, '/v1/chat/completions')[0], 503)
        self.allow_load.set()
        self.assertEqual(self.finished()['active_model'], self.hy4.model)
        self.assertEqual(self.request(path='/v1/models')[1]['data'][0]['id'], self.hy4.model)
        self.assertEqual(self.request(self.qwen.model, '/v1/chat/completions')[0], 409)

    def test_failed_switch_restores_previous_model(self):
        self.fail_load = True
        self.allow_load.set()
        self.assertEqual(self.request(self.hy4.model)[0], 202)
        state = self.finished()
        self.assertEqual(state['status'], 'failed')
        self.assertEqual(state['active_model'], self.qwen.model)
        self.assertIn(self.qwen.title, state['error'])

    def test_active_requests_prevent_switch(self):
        self.busy = True
        self.assertEqual(self.request(self.hy4.model)[0], 409)
        self.busy = False
        with self.server.RequestHandlerClass.control.inference(self.qwen.model):
            self.assertEqual(self.request(self.hy4.model)[0], 409)
        self.assertEqual(self.request()[1]['active_model'], self.qwen.model)

    def test_image_service_refusal_leaves_text_model_in_place(self):
        self.prepare.side_effect = control.SwitchError(409, 'Image generation is busy')
        self.assertEqual(self.request(self.hy4.model)[0], 202)
        state = self.finished()
        self.assertEqual(state['active_model'], self.qwen.model)
        self.assertIn('Image generation is busy', state['error'])
        self.assertFalse(self.loading.is_set())

    def test_cold_start_frees_image_memory_before_loading_and_restores_after(self):
        self.images = True
        flash = control.PROFILES['qwen']

        def prepare(target):
            self.assertEqual(self.active, self.qwen)
            self.assertEqual(target, flash)
            self.images = False

        def restore(action, target):
            self.assertEqual(action, 'restore-images')
            self.assertEqual(target, self.active)
            self.assertEqual(target, flash)
            self.images = True

        self.prepare.side_effect = prepare
        with patch.object(control.ModelControl, '_lifecycle', side_effect=restore) as lifecycle:
            self.assertEqual(self.request(flash.model)[0], 202)
            self.assertEqual(self.finished()['active_model'], flash.model)
            lifecycle.assert_called_once()
            self.assertTrue(self.images)


class ThinkingMapTests(unittest.TestCase):
    INKLING = control.PROFILES['inkling'].model

    def handler(self, thinking_map=None, inkling_map=None):
        h = pass_through.PassThrough.__new__(pass_through.PassThrough)
        h.thinking_map = thinking_map or {}
        h.inkling_thinking_map = inkling_map or {}
        return h

    def managed_forward(self, h, payload):
        captured = {}

        class FakeControl:
            def inference(self, model):
                @contextmanager
                def cm():
                    yield 'http://upstream'
                return cm()

        h.control = FakeControl()
        h.forward = lambda target, body=None: captured.update(target=target, body=body)
        h.forward_managed(json.dumps(payload).encode())
        return captured

    def test_inkling_off_becomes_reasoning_effort_none(self):
        h = self.handler(inkling_map={'off': 'none'})
        captured = self.managed_forward(h, {'model': self.INKLING,
                                            'chat_template_kwargs': {'enable_thinking': False}})
        self.assertEqual(json.loads(captured['body'])['reasoning_effort'], 'none')

    def test_inkling_explicit_off_and_valid_levels(self):
        h = self.handler(inkling_map={'off': 'none'})
        captured = self.managed_forward(h, {'model': self.INKLING, 'reasoning_effort': 'off'})
        self.assertEqual(json.loads(captured['body'])['reasoning_effort'], 'none')
        captured = self.managed_forward(h, {'model': self.INKLING, 'reasoning_effort': 'xhigh'})
        self.assertEqual(json.loads(captured['body'])['reasoning_effort'], 'xhigh')

    def test_inkling_without_map_is_untouched(self):
        h = self.handler()
        payload = {'model': self.INKLING, 'chat_template_kwargs': {'enable_thinking': False}}
        captured = self.managed_forward(h, payload)
        self.assertEqual(json.loads(captured['body']), payload)

    def test_hy4_map_still_applies(self):
        h = self.handler(thinking_map={'off': 'no_think', 'medium': 'high'})
        captured = self.managed_forward(h, {'model': 'hy4-flash',
                                            'chat_template_kwargs': {'enable_thinking': False}})
        self.assertEqual(json.loads(captured['body'])['reasoning_effort'], 'no_think')


if __name__ == '__main__':
    unittest.main()
