#!/usr/bin/env python3
"""Бюджетная выборка сгенерированных изображений и отбор входов кода: новые первыми, лимиты, кэш на задачу.
Запуск: python tests/check_image_inputs.py
"""
import base64
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools", "sandbox"))
import orch_tools  # noqa: E402
import shared_chats  # noqa: E402

BLOB = base64.b64encode(b"\xff\xd8" + b"\x00" * 100_000).decode()
SIZE = 100_002


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="img-inputs-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.store = shared_chats.SharedStore(self.tmp)
        self.chat = self.store.create_chat("inputs")["id"]

    def add_image(self, role=2, b64=BLOB):
        self.store.add_message(self.chat, {"role": role, "content": "x", "image_base64": b64})

    def test_budget_stops_fetch_newest_first(self):
        for _ in range(30):
            self.add_image()
        self.add_image(role=1)  # пользовательские изображения не входят
        items = self.store.generated_images(self.chat, 4 * SIZE, 16)
        self.assertEqual(len(items), 4)
        seqs = [row["seq"] for row in items]
        self.assertEqual(seqs, sorted(seqs, reverse=True))
        self.assertEqual(seqs[0], 30)

    def test_file_limit(self):
        for _ in range(10):
            self.add_image()
        items = self.store.generated_images(self.chat, 100 * SIZE, 3)
        self.assertEqual(len(items), 3)

    def test_empty_chat(self):
        self.assertEqual(self.store.generated_images(self.chat, 1000, 16), [])


class SelectionTests(unittest.TestCase):
    def item(self, name, size=10):
        return {"name": name, "b64": "eA==", "size": size}

    def test_priority_and_budget(self):
        taken = orch_tools.select_image_inputs([], [self.item("new"), self.item("old1"), self.item("old2")])
        self.assertEqual([t["name"] for t in taken], ["new", "old1", "old2"])
        taken = orch_tools.select_image_inputs([self.item("user.csv")] * (orch_tools.MAX_WORKSPACE_FILES - 1),
                                               [self.item("new"), self.item("old1")])
        self.assertEqual([t["name"] for t in taken], ["new"])

    def test_occupied_name_skipped(self):
        taken = orch_tools.select_image_inputs([self.item("generated-5.jpg")],
                                               [self.item("generated-5.jpg"), self.item("generated-3.jpg")])
        self.assertEqual([t["name"] for t in taken], ["generated-3.jpg"])

    def test_full_workspace_takes_nothing(self):
        taken = orch_tools.select_image_inputs([self.item("f%d.csv" % i) for i in range(orch_tools.MAX_WORKSPACE_FILES)], [self.item("new")])
        self.assertEqual(taken, [])

    def test_byte_budget(self):
        big = self.item("big", orch_tools.MAX_WORKSPACE_BYTES)
        taken = orch_tools.select_image_inputs([big], [self.item("new")])
        self.assertEqual(taken, [])


class CacheTests(unittest.TestCase):
    def test_candidates_cached_per_state_and_live_first(self):
        calls = []

        def generated_images(chat_id, max_bytes, max_files):
            calls.append(chat_id)
            return [{"seq": 2, "index": 0, "b64": BLOB, "size": SIZE}]

        store = SimpleNamespace(generated_images=generated_images,
                                chat_info=lambda chat_id: {"last_seq": 3})
        box = orch_tools.ToolBox(store, backend=None)
        state = orch_tools.ToolState(1, ["code"], [], False)
        first = box._image_candidates(state, None)
        second = box._image_candidates(state, None)
        self.assertEqual(len(calls), 1, "выборка кэшируется на задачу")
        self.assertEqual(first, second)
        self.assertEqual(first[0]["name"], "generated-2.jpg")
        job = SimpleNamespace(image=BLOB)
        with_live = box._image_candidates(state, job)
        self.assertEqual(with_live[0]["name"], "generated-4.jpg", "текущая генерация первая, имя по будущему seq")
        self.assertEqual(len(with_live), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
