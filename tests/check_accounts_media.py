"""Regression coverage for accounts, audio transcription and image profiles."""
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from unittest.mock import patch
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "sandbox"))
import audio_asr
import image_service
import orchestrator
import sandbox_server
from shared_chats import ApiError, SharedStore


@contextlib.contextmanager
def http_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def call(base, method, path, token="", body=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    try:
        response = urlopen(Request(base + path, method=method, data=data, headers=headers), timeout=5)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        return response.code, json.loads(raw) if response.headers.get("Content-Type", "").startswith("application/json") else raw


class IntegrationTests(unittest.TestCase):
    def test_accounts_keep_chats_and_files_private(self):
        with tempfile.TemporaryDirectory() as root:
            args = SimpleNamespace(concurrency=2, cache_dir=str(Path(root) / "cache"),
                                   cache_max_gb=0.01, shared_dir=str(Path(root) / "shared"),
                                   account="owner", unsafe_local=False)
            runner = sandbox_server.Runner(args)
            first, second = "a" * 30, "b" * 30
            accounts = sandbox_server.AccountRunners(runner, {"owner": first, "guest": second}, "owner")
            with http_server(sandbox_server.make_handler(runner, "old-proxy", accounts)) as base:
                self.assertEqual(call(base, "GET", "/shared/chats", "old-proxy")[0], 401)
                _, chat = call(base, "POST", "/shared/chats", first, {"title": "private"})
                self.assertEqual(call(base, "GET", "/shared/chats", second)[1]["chats"], [])
                _, file = call(base, "PUT", f"/shared/chats/{chat['id']}/files?name=secret.txt", first, b"private")
                self.assertEqual(call(base, "GET", f"/shared/chats/{chat['id']}", second)[0], 404)
                self.assertEqual(call(base, "GET", f"/shared/files/{file['id']}", second)[0], 404)
                tenant = accounts.resolve(("Bearer " + second).encode())
                self.assertIsNone(tenant.shared.blob_bytes(file["sha256"], file["size"]))
            for tenant in accounts.runners.values():
                tenant.shared.db.close()

    def test_transcription_uses_multipart_and_private_job_store(self):
        class ASR(BaseHTTPRequestHandler):
            def do_POST(self):
                assert self.path == "/v1/transcribe" and self.headers["X-API-Key"] == "backend-key"
                body = self.rfile.read(int(self.headers["Content-Length"]))
                assert b'name="language"\r\n\r\nru' in body and b"test PCM" in body
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"text": "Проверка речи", "language": "ru"}).encode())

        with http_server(ASR) as upstream, tempfile.TemporaryDirectory() as root:
            args = SimpleNamespace(concurrency=2, cache_dir=str(Path(root) / "cache"),
                                   cache_max_gb=0.01, shared_dir=str(Path(root) / "shared"),
                                   account="owner", unsafe_local=False)
            runner = sandbox_server.Runner(args)
            runner.transcriber = audio_asr.Transcriber(upstream, key="backend-key")
            runner.asr_jobs = audio_asr.Jobs(runner.transcriber)
            first, second = "a" * 30, "b" * 30
            accounts = sandbox_server.AccountRunners(runner, {"owner": first, "guest": second}, "owner")
            with http_server(sandbox_server.make_handler(runner, accounts=accounts)) as base:
                content = b"test PCM"
                sha = hashlib.sha256(content).hexdigest()
                route = "/shared/asr/jobs"
                _, _ = call(base, "PUT", f"/files/{sha}", first, content)
                body = {"name": "sample.wav", "sha256": sha, "size": len(content), "language": "ru"}
                self.assertEqual(call(base, "POST", route, second, body)[0], 404)
                status, job = call(base, "POST", route, first, body)
                self.assertEqual(status, 202)
                url = route + "/" + job["id"]
                self.assertEqual(call(base, "GET", url, second)[0], 404)
                for _ in range(100):
                    _, result = call(base, "GET", url, first)
                    if result["status"] != "running":
                        break
                    time.sleep(.02)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["text"], "Проверка речи")
            for tenant in accounts.runners.values():
                tenant.shared.db.close()

    def test_orchestrator_transcribes_current_attachment_without_text_call(self):
        class Stub:
            def run(self, name, data, language):
                assert (name, data, language) == ("sample.wav", b"audio", "ru")
                return {"text": "Проба микрофона", "truncated": False}

        with tempfile.TemporaryDirectory() as root:
            store = SharedStore(root)
            owner = store.create_chat("audio")["id"]
            foreign = store.create_chat("other")["id"]
            file = store.put_file(owner, "sample.wav", b"audio")
            service = orchestrator.Orchestrator(store, "http://127.0.0.1:1", transcriber=Stub())
            with patch.object(service, "_stream", side_effect=AssertionError("unexpected LLM call")):
                ids = [service.start({"chat_id": id, "text": "/transcribe ru", "files": [file["id"]]})["job_id"]
                       for id in (foreign, owner)]
                for _ in range(100):
                    if all(service.get(job_id).done for job_id in ids):
                        break
                    time.sleep(.02)
            self.assertEqual(service.get(ids[0]).state, "error")
            self.assertEqual(service.get(ids[1]).state, "complete")
            self.assertEqual(store.messages(owner)["messages"][-1]["content"], "Проба микрофона")
            store.db.close()

    def test_image_switch_holds_other_profile_while_leased(self):
        class Upstream:
            backend = "comfyui"

            def json(self, method, path, body=None, **kwargs):
                return {"limits": {"min_width": 64}, "backend": self.backend}

        upstream = Upstream()
        service = image_service.ImageService("image", upstream, switch_script="/fixed/script.py")
        service._docker = lambda *args: "running"
        started = threading.Event()
        release = threading.Event()

        def switch(command, **kwargs):
            self.assertEqual(command[-1], "q8")
            started.set()
            self.assertTrue(release.wait(2))
            upstream.backend = "sdcpp"

        with patch.object(image_service.subprocess, "run", side_effect=switch):
            self.assertEqual(service.action("start", "q8")["status"], "starting")
            self.assertTrue(started.wait(2))
            with self.assertRaises(ApiError):
                service.action("start", "comfy")
            self.assertEqual(service.action("stop")["status"], "busy")
            release.set()
            for _ in range(100):
                if service.action("status")["status"] == "ready":
                    break
                time.sleep(.02)
            self.assertEqual(service.action("status")["profile"], "q8")
            job = SimpleNamespace(cancelled=False, emit=lambda *args, **kwargs: None)
            with service.generation(job, "q8"):
                with self.assertRaises(ApiError):
                    service.action("start", "comfy")
            self.assertEqual(service.active, 0)

    def test_image_order_and_ownership(self):
        opts = orchestrator.parse_image_command("/image --backend=q8 --png 512x512 poster")
        self.assertEqual((opts["backend"], opts["size"], opts["prompt"]), ("q8", "512x512", "poster"))
        with self.assertRaises(ApiError):
            orchestrator.parse_image_command("/image --backend=other poster")

        class Upstream:
            def json(self, method, path, body=None, **kwargs):
                if path.endswith("capabilities"):
                    return {"limits": {"min_width": 64}, "backend": "comfyui"}
                if method == "POST":
                    assert "image_backend" not in body
                    return {"id": "job_one", "status": "queued"}
                return {"status": "completed"}

        with tempfile.TemporaryDirectory() as root:
            lease = Path(root) / "image-service.json"
            service = image_service.ImageService("image", Upstream(), state_file=lease, switch_script="fixed")
            service._docker = lambda *args: "running"
            self.assertEqual(service.action("start", "comfy")["profile"], "comfy")
            submit = "/sdcpp/v1/img_gen"
            with self.assertRaises(ApiError) as rejected:
                service.api("POST", submit, {"image_backend": "q8"}, owner="owner")
            self.assertEqual(rejected.exception.status, 409)
            service.api("POST", submit, {"image_backend": "comfy"}, owner="owner")
            with self.assertRaises(ApiError):
                service.action("start", "q8")
            reloaded = image_service.ImageService("image", Upstream(), state_file=lease)
            with self.assertRaises(ApiError) as private:
                reloaded.api("GET", "/sdcpp/v1/jobs/job_one", owner="guest")
            self.assertEqual(private.exception.status, 404)
            self.assertEqual(reloaded.api("GET", "/sdcpp/v1/jobs/job_one", owner="owner")["status"], "completed")


if __name__ == "__main__":
    unittest.main()
