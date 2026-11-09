"""Shared server prompt: persistence, CAS, API and effective model messages (no GPU)."""
import concurrent.futures
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'sandbox'))
from shared_chats import ApiError, SharedApi, SharedStore
from orchestrator import Orchestrator


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SharedStore(self.tmp.name)
        self.api = SharedApi(self.store)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_api_persistent_empty_and_normalization(self):
        path = '/shared/settings/system-prompt'
        self.assertEqual(self.api.get(path, {})[1]['revision'], 0)
        value = self.api.post(path, {'text': '  Привет\r\n世界\r\n', 'expected_revision': 0})[1]
        self.assertEqual(value['text'], '  Привет\n世界\n')
        self.assertEqual(value['revision'], 1)
        self.assertEqual(self.store.set_system_prompt(value['text'], 0), value)  # retry
        self.store.set_system_prompt('', 1)
        self.store.db.close()
        self.store = SharedStore(self.tmp.name)
        self.store.initialize_system_prompt('old startup config')
        self.assertEqual(self.store.system_prompt()['text'], '')
        self.assertEqual(self.store.system_prompt()['revision'], 2)

    def test_stale_write_preserves_value(self):
        self.store.set_system_prompt('first', 0)
        with self.assertRaises(ApiError) as error:
            self.store.set_system_prompt('stale', 0)
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.store.system_prompt()['text'], 'first')

    def test_validation_and_unicode_size(self):
        for text, revision in [(None, 0), ('a', True), ('a', -1), ('a', '0'), ('\0', 0), ('я' * 32769, 0)]:
            with self.subTest(text_type=type(text), revision=revision):
                with self.assertRaises(ApiError):
                    self.store.set_system_prompt(text, revision)
        for body in [{}, {'text': 'a'}, {'text': 'a', 'expected_revision': 0, 'extra': 1}]:
            with self.assertRaises(ApiError):
                self.api.post('/shared/settings/system-prompt', body)
        self.assertEqual(self.store.system_prompt()['revision'], 0)

    def test_concurrent_clients_only_one_wins(self):
        def write(index):
            try:
                self.store.set_system_prompt(str(index), 0)
                return 200
            except ApiError as error:
                return error.status
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(write, range(8)))
        self.assertEqual(results.count(200), 1)
        self.assertEqual(results.count(409), 7)

    def test_model_ignores_client_override_and_keeps_snapshot(self):
        orch = Orchestrator(self.store, 'http://127.0.0.1:1/v1', system_prompt='initial')
        request = {'system': 'CLIENT OVERRIDE'}
        self.assertIn('initial', orch._api_messages([], request)[0]['content'])
        self.assertNotIn('CLIENT OVERRIDE', orch._api_messages([], request)[0]['content'])
        chat = self.store.create_chat('snapshot test')
        with patch('orchestrator.threading.Thread') as thread:
            orch.start({'chat_id': chat['id'], 'text': 'hello', 'tools': [], 'system': 'CLIENT OVERRIDE'})
            request = thread.call_args.kwargs['args'][1]
        self.store.set_system_prompt('updated', 0)
        self.assertIn('initial', orch._api_messages([], request)[0]['content'])
        self.assertIn('updated', orch._api_messages([], {'system': 'stale'})[0]['content'])
        Orchestrator(self.store, 'http://127.0.0.1:1/v1', system_prompt='old file')
        self.assertEqual(self.store.system_prompt()['text'], 'updated')


if __name__ == '__main__':
    unittest.main()
