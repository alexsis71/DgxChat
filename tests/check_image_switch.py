#!/usr/bin/env python3
"""Динамическое определение активного LLM-контейнера в switch_image_backend.py: реестр model_control,
ровно один запущенный контейнер, проверка неизменности LLM до/после переключения. Docker не нужен.

Запуск: python tests/check_image_switch.py
"""
import builtins
import importlib.util
import io
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "tools", "dgx", "comfyui", "switch_image_backend.py")
try:
    import fcntl  # noqa: F401
except ModuleNotFoundError:
    # Windows: fcntl используется только в main() под flock, здесь не тестируется
    sys.modules["fcntl"] = SimpleNamespace(flock=lambda *args: None, LOCK_EX=2, LOCK_NB=4)
spec = importlib.util.spec_from_file_location("switch_image_backend", SCRIPT)
switcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(switcher)

LLM_STATE = {"Running": True, "StartedAt": "2026-12-14T00:00:00Z", "Pid": 100}
ACTIVE_INSPECT = {"State": {"Running": True}, "Config": {"Labels": {"dgx.image.backend": "q8"}}}
MEMINFO = "MemAvailable:       16000000 kB\n"


def profile(container):
    return SimpleNamespace(container=container)


class SelectTests(unittest.TestCase):
    def test_single_running(self):
        names = {"llm-a", "qwen-image-sd"}
        self.assertEqual(switcher.select_llm([profile("llm-a"), profile("llm-b")], names), "llm-a")

    def test_none_running(self):
        with self.assertRaisesRegex(RuntimeError, "found 0"):
            switcher.select_llm([profile("llm-a")], {"qwen-image-sd"})

    def test_two_running(self):
        with self.assertRaisesRegex(RuntimeError, "found 2"):
            switcher.select_llm([profile("llm-a"), profile("llm-b")], {"llm-a", "llm-b"})


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.docker_calls = []
        self.inspect_calls = []
        self.llm_state = dict(LLM_STATE)

        def fake_open(path, *args, **kwargs):
            if str(path) == "/proc/meminfo":
                return io.StringIO(MEMINFO)
            return real_open(path, *args, **kwargs)

        real_open = builtins.open
        self.patches = [
            mock.patch.object(switcher, "load_model_control", lambda: SimpleNamespace(
                PROFILES={"qwen": profile("llm-a"), "hy4": profile("llm-b")},
                running_containers=lambda: {"llm-a", "qwen-image-sd"})),
            mock.patch.object(switcher, "inspect", self.inspect),
            mock.patch.object(switcher, "docker", self.docker),
            mock.patch.object(switcher, "present", lambda name: name != switcher.PROFILES["q8"]),
            mock.patch.object(switcher, "create", lambda: None),
            mock.patch.object(switcher, "ensure_drained", lambda: []),
            mock.patch.object(switcher, "ready", lambda target: None),
            mock.patch.object(builtins, "open", fake_open),
        ]
        for patch in self.patches:
            patch.start()
        self.addCleanup(lambda: [patch.stop() for patch in self.patches])

    def inspect(self, name):
        self.inspect_calls.append(name)
        if name == switcher.ACTIVE:
            return ACTIVE_INSPECT
        return {"State": dict(self.llm_state)}

    def docker(self, *args):
        self.docker_calls.append(args)
        return ""

    def test_uses_detected_container_before_and_after(self):
        switcher.switch("comfy")
        self.assertEqual(self.inspect_calls[0], "llm-a")
        self.assertEqual(self.inspect_calls[-1], "llm-a")
        self.assertIn(("rename", switcher.ACTIVE, switcher.PROFILES["q8"]), self.docker_calls)
        self.assertIn(("rename", switcher.PROFILES["comfy"], switcher.ACTIVE), self.docker_calls)
        self.assertIn(("start", switcher.ACTIVE), self.docker_calls)

    def test_no_llm_running_blocks_before_any_mutation(self):
        with mock.patch.object(switcher, "load_model_control", lambda: SimpleNamespace(
                PROFILES={"qwen": profile("llm-a")}, running_containers=lambda: {"qwen-image-sd"})):
            with self.assertRaisesRegex(RuntimeError, "found 0"):
                switcher.switch("comfy")
        self.assertEqual(self.docker_calls, [])

    def test_llm_change_during_switch_is_rejected_and_rolled_back(self):
        original = self.inspect
        ready_calls = []

        def changing(name):
            result = original(name)
            if name == "llm-a" and self.inspect_calls.count("llm-a") == 1:
                self.llm_state["Pid"] = 200
            return result

        with mock.patch.object(switcher, "inspect", changing), \
                mock.patch.object(switcher, "ready", lambda target: ready_calls.append(target)):
            with self.assertRaisesRegex(RuntimeError, "LLM state changed"):
                switcher.switch("comfy")
        # итоговое состояние: прежний профиль восстановлен откатом
        self.assertIn(("stop", "--time", "10", switcher.ACTIVE), self.docker_calls)
        self.assertIn(("rename", switcher.ACTIVE, switcher.PROFILES["comfy"]), self.docker_calls)
        self.assertIn(("rename", switcher.PROFILES["q8"], switcher.ACTIVE), self.docker_calls)
        self.assertEqual(self.docker_calls[-1], ("start", switcher.ACTIVE))
        self.assertEqual(ready_calls, ["comfy", "q8"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
