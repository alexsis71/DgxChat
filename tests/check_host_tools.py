"""Regression checks for host command routing and image lifecycle, without Docker/GPU."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "sandbox"))
import host_bash
import image_service
import orchestrator
import sandbox_server
from shared_chats import ApiError


class FakeSd:
    def __init__(self):
        self.status = "queued"
        self.fail_submit = False

    def json(self, method, path, body=None, **kwargs):
        if path.endswith("capabilities"):
            return {"limits": {"min_width": 256, "min_height": 256, "max_width": 2048, "max_height": 2048}}
        if path.endswith("img_gen"):
            if self.fail_submit:
                raise orchestrator.LlmError("Connection lost after submission")
            return {"id": "job_1", "status": "queued"}
        if path.endswith("cancel"):
            return {"status": "cancelling"}
        return {"status": self.status, "result": {"images": [{"b64_json": "aW1hZ2U="}]}}


class HostToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "image-state.json"
        self.sd = FakeSd()
        self.service = image_service.ImageService("qwen-image-sd", self.sd, state_file=self.path)
        self.container_state = "exited"
        self.calls = []

        def docker(*args):
            self.calls.append(args)
            if args[0] == "start":
                self.container_state = "running"
            if args[0] == "stop":
                self.container_state = "exited"
            return self.container_state

        self.service._docker = docker

    def test_start_is_idempotent_under_concurrent_requests(self):
        threads = [threading.Thread(target=self.service.action, args=("start",)) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(self.calls.count(("start",)), 1)
        self.assertEqual(self.service.action("status")["status"], "ready")

    def test_generation_reservation_blocks_stop(self):
        job = SimpleNamespace(cancelled=False, emit=Mock())
        with self.service.generation(job):
            self.assertEqual(self.service.action("stop")["status"], "busy")
        self.assertEqual(self.service.active, 0)
        self.assertEqual(self.service.action("stop")["status"], "stopped")

    def test_pending_job_survives_controller_restart(self):
        self.service.api("POST", "/sdcpp/v1/img_gen", {"prompt": "test"})
        fresh = image_service.ImageService("qwen-image-sd", self.sd, state_file=self.path)
        fresh._docker = self.service._docker
        self.assertEqual(fresh.action("stop")["status"], "busy")
        self.sd.status = "completed"
        self.assertEqual(fresh.action("stop")["status"], "stopped")

    def test_cancel_is_not_terminal_until_remote_confirms(self):
        self.service.api("POST", "/sdcpp/v1/img_gen", {})
        self.service.api("POST", "/sdcpp/v1/jobs/job_1/cancel", {})
        self.assertEqual(self.service.action("stop")["status"], "busy")
        self.sd.status = "cancelled"
        self.assertEqual(self.service.action("stop")["status"], "stopped")

    def test_uncertain_submission_persists(self):
        self.sd.fail_submit = True
        with self.assertRaises(orchestrator.LlmError):
            self.service.api("POST", "/sdcpp/v1/img_gen", {})
        fresh = image_service.ImageService("qwen-image-sd", self.sd, state_file=self.path)
        fresh._docker = self.service._docker
        self.assertEqual(fresh.action("stop")["status"], "busy")

    def test_corrupt_state_refuses_stop(self):
        self.path.write_text("broken")
        fresh = image_service.ImageService("qwen-image-sd", self.sd, state_file=self.path)
        fresh._docker = self.service._docker
        self.assertEqual(fresh.action("stop")["status"], "busy")

    def test_image_proxy_rejects_other_paths(self):
        for path in ("/v1/chat/completions", "/sdcpp/v1/jobs/../cancel", "/sdcpp/v1/vid_gen"):
            with self.assertRaises(ApiError):
                self.service.api("POST", path, {})

    def test_orchestrator_starts_generates_and_releases(self):
        orch = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        orch.sd = self.sd
        orch.account = ""
        orch.image_service = self.service
        job = SimpleNamespace(cancelled=False, emit=Mock(), image_size="", image="", reply="")
        self.sd.status = "completed"
        job.image_backend = ""
        orch._generate_image(job, {"prompt": "test", "size": "", "png": False}, "")
        self.assertEqual(job.image, "aW1hZ2U=")
        self.assertEqual(self.service.active, 0)
        self.assertFalse(self.service.jobs)
        self.assertEqual(self.service.action("stop")["status"], "stopped")

    def test_startup_failure_releases_reservation(self):
        self.sd.json = Mock(side_effect=orchestrator.LlmError("Loading"))
        self.service.startup_timeout = 0
        with self.assertRaises(ApiError):
            with self.service.generation(SimpleNamespace(cancelled=False, emit=Mock())):
                self.fail("Must not generate before readiness")
        self.assertEqual(self.service.active, 0)

    def test_lifecycle_http_requires_token_and_tracks_native_jobs(self):
        runner = self.runner()
        runner.image_service = self.service
        server = ThreadingHTTPServer(("127.0.0.1", 0), sandbox_server.make_handler(runner, "test-token"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)

        def post(path, body, token="test-token"):
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (server.server_port, path),
                                         data=json.dumps(body).encode(),
                                         headers={"Authorization": "Bearer " + token})
            try:
                response = urllib.request.urlopen(req, timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return response.status, json.loads(response.read())

        self.assertEqual(post("/services/images/start", {}, "bad-token")[0], 401)
        self.assertFalse(self.calls)
        self.assertEqual(post("/services/images/start", {"container": "qwen38-fp4local"})[1]["status"], "ready")
        self.assertEqual(self.service.container, "qwen-image-sd")
        self.assertEqual(post("/services/images/api/sdcpp/v1/img_gen", {"prompt": "test"})[0], 200)
        self.assertEqual(post("/services/images/stop", {})[0], 409)
        self.sd.status = "completed"
        self.assertEqual(post("/services/images/stop", {})[1]["status"], "stopped")

    def test_host_profile_is_fixed(self):
        cmd = host_bash.command("dgx-bash-" + "a" * 32, "BOOT")
        for prop in ("DynamicUser=yes", "PrivateNetwork=yes", "ProtectHome=yes", "TasksMax=64",
                     "MemoryMax=1G", "KillMode=control-group", "ProtectSystem=strict"):
            self.assertIn("--property=" + prop, cmd)
        self.assertEqual(cmd[-4:], ["/usr/bin/python3", "-I", "-c", "BOOT"])
        mounts = next(arg for arg in cmd if arg.startswith('--property=TemporaryFileSystem='))
        self.assertIn('/work:rw,size=512M,mode=1777', mounts)
        self.assertIn('--property=ProcSubset=pid', cmd)
        for bad in ("qwen38-fp4local", "dgx-bash-../foo", "dgx-bash-" + "a" * 32 + ";id"):
            with self.assertRaises(ValueError):
                host_bash.unit_name(bad)

    def runner(self):
        args = SimpleNamespace(concurrency=2, cache_dir=self.tmp.name + "/cache", cache_max_gb=1,
                               shared_dir=self.tmp.name + "/shared", timeout=20, host_bash=True,
                               allow_network=True, network_on_request=False, network_name="net", unsafe_local=False)
        runner = sandbox_server.Runner(args)
        self.addCleanup(runner.shared.db.close)
        return runner

    def test_host_route_preserves_file_protocol_and_denies_network(self):
        runner = self.runner()
        result = SimpleNamespace(timed_out=False, returncode=0, seen_out=3, seen_err=0, out=b"42\n",
                                 err=b"", overflow=False, tail=b"", started=0)
        with patch.object(runner, "_exec", return_value=result) as execute:
            response = runner.run("echo 42", shell=True)
            self.assertEqual(response["execution"], "host")
            cmd, request, timeout, stop = execute.call_args.args
            self.assertEqual(cmd[:3], ["sudo", "-n", "/usr/local/lib/dgx-sandbox/host_bash.py"])
            self.assertTrue(json.loads(request)["shell"])
            self.assertEqual(response["stdout"], "42\n")
            self.assertFalse(response["network"])
            self.assertIn("no network", runner.run("curl example.com", shell=True, network=True)["error"])
            self.assertEqual(execute.call_count, 1)


if __name__ == "__main__":
    unittest.main()
