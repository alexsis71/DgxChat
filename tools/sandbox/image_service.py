"""Fixed-container lifecycle. Generation holds a lease until its remote job is terminal."""
import contextlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time

from shared_chats import ApiError


TOOLS = [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}
    for name, description in (
        ("start_image_server", "Start the configured image server on DGX. Returns starting or ready. Poll image_server_status for readiness."),
        ("stop_image_server", "Stop the image server to release memory, only when the user asks. Returns busy during generation."),
        ("image_server_status", "Check whether the DGX image server is stopped, starting, ready or unavailable."))]
ACTIONS = {"start_image_server": "start", "stop_image_server": "stop", "image_server_status": "status"}


class ImageService:
    def __init__(self, container, upstream, startup_timeout=240, state_file=None):
        self.container = container
        self.upstream = upstream
        self.startup_timeout = startup_timeout
        self.lock = threading.RLock()
        self.active = 0
        self.uncertain = False
        self.jobs = set()
        self.state_file = Path(state_file) if state_file else None
        if self.state_file and self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                self.jobs = set(data["jobs"])
                if any(not isinstance(j, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", j) for j in self.jobs):
                    raise ValueError("Invalid job id")
                self.uncertain = bool(data["uncertain"])
            except (OSError, ValueError, KeyError, TypeError):
                self.jobs = set()
                self.uncertain = True

    def _save(self):
        if self.state_file is None:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.state_file.parent,
                                             delete=False) as handle:
                path = handle.name
                json.dump({"jobs": sorted(self.jobs), "uncertain": self.uncertain}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(path, self.state_file)
        finally:
            if path and os.path.exists(path):
                os.unlink(path)

    def _docker(self, *args):
        try:
            result = subprocess.run(["docker", *args, self.container], capture_output=True, text=True, timeout=35)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ApiError(503, "Image container control unavailable") from error
        if result.returncode:
            raise ApiError(503, "Image container operation failed: " + result.stderr.strip()[:500])
        return result.stdout.strip()

    def _status(self):
        state = self._docker("inspect", "--format", "{{.State.Status}}")
        status = "stopped" if state in ("exited", "created") else "unavailable"
        if state == "running":
            try:
                caps = self.upstream.json("GET", "/sdcpp/v1/capabilities", timeout=3)
                if not isinstance(caps.get("limits"), dict) or not caps["limits"]:
                    raise ValueError("Capabilities are not ready")
                status = "ready"
            except Exception:
                status = "starting"
        return {"status": status, "active_requests": self.active, "pending_jobs": len(self.jobs),
                "uncertain_job": self.uncertain}

    def action(self, action):
        with self.lock:
            if action == "start":
                state = self._status()
                if state["status"] == "stopped":
                    self._docker("start")
                return self._status()
            if action == "stop":
                for job_id in list(self.jobs):
                    try:
                        result = self.upstream.json("GET", "/sdcpp/v1/jobs/" + job_id, timeout=3)
                        if result.get("status") in ("completed", "failed", "cancelled"):
                            self.jobs.discard(job_id)
                            self._save()
                    except Exception:
                        return {"status": "busy", "reason": "Remote job state is unknown"}
                if self.active or self.uncertain or self.jobs:
                    return {"status": "busy", "active_requests": self.active, "uncertain_job": self.uncertain}
                self._docker("stop", "--time", "20")
                return self._status()
            if action == "status":
                return self._status()
            raise ApiError(400, "Unknown image service action")

    def api(self, method, path, body=None):
        if not ((method == "GET" and path == "/sdcpp/v1/capabilities") or
                (method == "POST" and path == "/sdcpp/v1/img_gen") or
                (method in ("GET", "POST") and re.fullmatch(
                    r"/sdcpp/v1/jobs/[A-Za-z0-9_-]+" + ("/cancel" if method == "POST" else ""), path))):
            raise ApiError(404, "Unknown image API route")
        with self.lock:
            submitting = method == "POST" and path == "/sdcpp/v1/img_gen"
            was_uncertain = self.uncertain
            if submitting:
                self.uncertain = True
                self._save()  # A process crash after submission must not permit stop on restart.
            result = self.upstream.json(method, path, body)
            if not isinstance(result, dict):
                raise ApiError(502, "Image server returned invalid JSON data")
            if submitting:
                job_id = result.get("id")
                if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
                    self.uncertain = True
                    raise ApiError(502, "Image server returned an invalid job id")
                self.jobs.add(job_id)
                self.uncertain = was_uncertain
                self._save()
            if method == "GET" and "/jobs/" in path and result.get("status") in ("completed", "failed", "cancelled"):
                self.jobs.discard(path.rsplit("/", 1)[1])
                self._save()
            return result

    @contextlib.contextmanager
    def generation(self, job):
        # Reserve before starting. stop cannot race with startup or queued requests.
        with self.lock:
            self.active += 1
        try:
            deadline = time.monotonic() + self.startup_timeout
            state = self.action("start")
            while state["status"] != "ready":
                if job.cancelled:
                    from orchestrator import Cancelled
                    raise Cancelled()
                if time.monotonic() >= deadline:
                    raise ApiError(503, "Image server startup timed out")
                job.emit("status", text="Загрузка модели изображений…")
                time.sleep(1)
                state = self.action("status")
            yield
        finally:
            with self.lock:
                self.active -= 1

