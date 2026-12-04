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


PROFILES = {"q8", "comfy"}


def image_profile(value):
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or value not in PROFILES:
        raise ApiError(400, "Генератор изображений: q8 или comfy")
    return value


class ImageService:
    def __init__(self, container, upstream, startup_timeout=240, state_file=None, switch_script=None):
        self.container = container
        self.upstream = upstream
        self.startup_timeout = startup_timeout
        self.lock = threading.RLock()
        self.active = 0
        self.uncertain = False
        self.jobs = set()
        self.owners = {}
        self.switch_script = switch_script
        self.before_start = None
        self.switching = ""
        self.switch_error = ""
        self.state_file = Path(state_file) if state_file else None
        if self.state_file and self.state_file.exists():
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                self.jobs = set(data["jobs"])
                if any(not isinstance(j, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", j) for j in self.jobs):
                    raise ValueError("Invalid job id")
                self.uncertain = bool(data["uncertain"])
                owners = data.get("owners", {})
                if not isinstance(owners, dict) or not all(
                    re.fullmatch(r"[A-Za-z0-9_-]+", job_id) and isinstance(owner, str)
                    for job_id, owner in owners.items()
                ):
                    raise ValueError("Invalid image job ownership")
                self.owners = owners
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
                json.dump({"jobs": sorted(self.jobs), "uncertain": self.uncertain, "owners": self.owners}, handle)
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
        if self.switching:
            return {"status": "starting", "profile": self.switching, "profiles": sorted(PROFILES)}
        profile = ""
        state = self._docker("inspect", "--format", "{{.State.Status}}")
        status = "stopped" if state in ("exited", "created") else "unavailable"
        if state == "running":
            try:
                caps = self.upstream.json("GET", "/sdcpp/v1/capabilities", timeout=3)
                if not isinstance(caps.get("limits"), dict) or not caps["limits"]:
                    raise ValueError("Capabilities are not ready")
                status = "ready"
                profile = "comfy" if caps.get("backend") == "comfyui" else "q8"
            except Exception:
                status = "starting"
        return {"status": status, "active_requests": self.active, "pending_jobs": len(self.jobs),
                "uncertain_job": self.uncertain, "profile": profile,
                "profiles": sorted(PROFILES) if self.switch_script else [], "switch_error": self.switch_error}

    def _active_jobs(self):
        for job_id in list(self.jobs):
            try:
                result = self.upstream.json("GET", "/sdcpp/v1/jobs/" + job_id, timeout=3)
            except Exception:
                return True
            if result.get("status") in ("completed", "failed", "cancelled"):
                self.jobs.discard(job_id)
                self._save()
        return bool(self.jobs)

    def _switch(self, profile):
        error = ""
        try:
            subprocess.run([os.environ.get("DGX_IMAGE_SWITCH_PYTHON", "/usr/bin/python3"),
                            self.switch_script, profile], check=True, timeout=200, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            error = "Не удалось переключить генератор изображений. Проверьте память и состояние DGX."
        with self.lock:
            self.switch_error = error
            self.switching = ""

    def _prepare(self, profile, reserving=False):
        if self.switching:
            if profile and profile != self.switching:
                raise ApiError(409, "Другой профиль генерации переключается. Повторите через несколько секунд.")
            return self._status()
        self.switch_error = ""
        if not profile:
            return self._start()
        status = self._status()
        if status.get("profile") == profile and status["status"] == "ready":
            return status
        if not self.switch_script:
            raise ApiError(503, "На DGX не настроено переключение профилей изображений.")
        if self.active > int(reserving) or self.uncertain or self.jobs:
            raise ApiError(409, "Дождитесь завершения текущей генерации перед переключением профиля.")
        if self.before_start:
            self.before_start()
        self.switching = profile
        threading.Thread(target=self._switch, args=(profile,), daemon=True, name="image-profile").start()
        return self._status()

    def action(self, action, profile=""):
        with self.lock:
            if action == "start":
                return self._prepare(image_profile(profile))
            if action == "stop":
                if self.switching or self.active or self.uncertain or self._active_jobs():
                    return {"status": "busy", "active_requests": self.active, "uncertain_job": self.uncertain}
                self._docker("stop", "--time", "20")
                return self._status()
            if action == "status":
                return self._status()
            raise ApiError(400, "Unknown image service action")

    def _start(self):
        guard = os.environ.get("DGX_SANDBOX_IMAGE_MEMORY_LOCK")
        if not guard:
            return self._start_container()
        import fcntl
        with open(guard, "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ApiError(409, "Mistral использует память DGX. Выберите Qwen перед запуском сервера изображений.") from error
            return self._start_container()

    def _start_container(self):
        state = self._status()
        if state["status"] == "stopped":
            if self.before_start:
                self.before_start()
            self._docker("start")
        return self._status()

    def api(self, method, path, body=None, owner=""):
        if not ((method == "GET" and path == "/sdcpp/v1/capabilities") or
                (method == "POST" and path == "/sdcpp/v1/img_gen") or
                (method in ("GET", "POST") and re.fullmatch(
                    r"/sdcpp/v1/jobs/[A-Za-z0-9_-]+" + ("/cancel" if method == "POST" else ""), path))):
            raise ApiError(404, "Unknown image API route")
        with self.lock:
            submitting = method == "POST" and path == "/sdcpp/v1/img_gen"
            if "/jobs/" in path and owner:
                job_id = path.split("/")[4]
                if self.owners.get(job_id) != owner:
                    raise ApiError(404, "Image job not found")
            was_uncertain = self.uncertain
            if submitting:
                body = dict(body or {})
                profile = image_profile(body.pop("image_backend", ""))
                if self.switching or (profile and self._status().get("profile") != profile):
                    raise ApiError(409, "Профиль генерации изменился. Повторите запрос.")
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
                if owner:
                    self.owners[job_id] = owner
                    # Retain completed result ownership for reconnects, without growing indefinitely.
                    if len(self.owners) > 1024:
                        old = next((item for item in self.owners if item not in self.jobs), None)
                        if old:
                            self.owners.pop(old)
                self.uncertain = was_uncertain
                self._save()
            if method == "GET" and "/jobs/" in path and result.get("status") in ("completed", "failed", "cancelled"):
                self.jobs.discard(path.rsplit("/", 1)[1])
                self._save()
            return result

    @contextlib.contextmanager
    def generation(self, job, profile=''):
        # Reserve before starting. stop cannot race with startup or queued requests.
        reserved = False
        try:
            deadline = time.monotonic() + self.startup_timeout
            with self.lock:
                self.active += 1
                reserved = True
                state = self._prepare(profile, reserving=True) if profile else self.action("start")
            while state["status"] != "ready" or (profile and state.get("profile") != profile):
                if state.get("switch_error"):
                    raise ApiError(503, state["switch_error"])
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
            if reserved:
                with self.lock:
                    self.active -= 1
