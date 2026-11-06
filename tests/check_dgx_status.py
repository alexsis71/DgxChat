"""Host telemetry contract, unavailable counters and authenticated HTTP access."""
import json
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/sandbox"))
import dgx_status
import sandbox_server


class StatusTests(unittest.TestCase):
    def test_gpu_unavailable_memory_is_null(self):
        with patch.object(dgx_status, "run_command", return_value="0, NVIDIA GB10, 580.178.04, 71, 93, [N/A], [N/A]\n"):
            gpu = dgx_status.gpu_status()["devices"][0]
        self.assertEqual(gpu["utilization_percent"], 93)
        self.assertEqual(gpu["temperature_c"], 71)
        self.assertIsNone(gpu["memory_total_bytes"])
        self.assertIsNone(gpu["memory_used_bytes"])

    def test_gpu_memory_units(self):
        with patch.object(dgx_status, "run_command", return_value="0, GPU, 1, 40, 50, 1024, 512\n"):
            gpu = dgx_status.gpu_status()["devices"][0]
        self.assertEqual(gpu["memory_total_bytes"], 1024 ** 3)
        self.assertEqual(gpu["memory_used_bytes"], 512 * 1024 ** 2)

    def test_memory_uses_available_and_reports_swap(self):
        text = "MemTotal: 100 kB\nMemAvailable: 40 kB\nSwapTotal: 20 kB\nSwapFree: 5 kB\n"
        with patch.object(Path, "read_text", return_value=text):
            memory = dgx_status.memory_status()
        self.assertEqual(memory["used_bytes"], 60 * 1024)
        self.assertEqual(memory["swap_used_bytes"], 15 * 1024)

    def test_cpu_guest_ticks_not_counted_twice(self):
        with patch.object(Path, "read_text", return_value="cpu 10 20 30 40 5 6 7 8 9 10\n"):
            self.assertEqual(dgx_status.cpu_ticks(), (126, 45))

    def test_container_states_include_stopped_containers(self):
        with patch.object(dgx_status, "run_command", return_value="model\trunning\tUp 1 day\timage:1\nbackup\texited\tExited (0)\timage:2\n") as run:
            containers = dgx_status.container_status()
        self.assertEqual(containers["items"][1]["state"], "exited")
        self.assertIn("--all", run.call_args.args[0])
        self.assertEqual(set(containers["items"][0]), {"name", "state", "status", "image"})

    def test_partial_failure_keeps_other_sections(self):
        with patch.object(dgx_status, "gpu_status", side_effect=subprocess.TimeoutExpired("nvidia-smi", 5)), \
             patch.object(dgx_status, "memory_status", return_value={"total_bytes": 100}), \
             patch.object(dgx_status, "cpu_status", return_value={"logical_cpus": 20}), \
             patch.object(dgx_status, "container_status", return_value={"items": []}):
            result = dgx_status.collect()
        self.assertFalse(result["gpu"]["ok"])
        self.assertTrue(result["memory"]["ok"])
        self.assertEqual(result["cpu"]["logical_cpus"], 20)
        self.assertEqual(result["scope"], "dgx_host")

    def test_http_auth_and_fixed_arguments(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), sandbox_server.make_handler(SimpleNamespace(), "test-token"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)

        def call(method, payload=None, token="test-token"):
            data = json.dumps(payload).encode() if payload is not None else None
            req = urllib.request.Request("http://127.0.0.1:%d/dgx/status" % server.server_port,
                                         data=data, method=method, headers={"Authorization": "Bearer " + token})
            try:
                response = urllib.request.urlopen(req, timeout=3)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return response.status, json.loads(response.read())

        with patch.object(dgx_status, "collect", return_value={"scope": "dgx_host"}) as collect:
            self.assertEqual(call("GET", token="bad")[0], 401)
            self.assertEqual(call("POST", {"command": "id"})[0], 400)
            collect.assert_not_called()
            self.assertEqual(call("GET"), (200, {"scope": "dgx_host"}))
            self.assertEqual(call("POST", {}), (200, {"scope": "dgx_host"}))
            self.assertEqual(collect.call_count, 2)


if __name__ == "__main__":
    unittest.main()
