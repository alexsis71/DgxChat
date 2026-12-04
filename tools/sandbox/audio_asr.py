"""Transcription through the lecture-pipeline compatible ASR HTTP API."""

import json
import logging
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from shared_chats import ApiError

AUDIO = frozenset(".mp3 .m4a .mp4 .wav .ogg .oga .opus .flac .aac .webm .mkv .mov "
                  ".wma .amr .3gp .aiff .aif".split())
MAX_TRANSCRIPT = 160000
MAX_RESULT = 8 * 1024 * 1024
TOOL = {"type": "function", "function": {
    "name": "transcribe_audio",
    "description": "Transcribe an audio/video file attached to the current message. "
                   "Use the exact attachment name if there are several audio files.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string"}, "language": {"type": "string", "description": "Use ru or omit for the Russian GigaAM profile."}},
        "additionalProperties": False}}}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def is_audio(name):
    return Path(name).suffix.lower() in AUDIO


def available_memory_kib():
    try:
        with open("/proc/meminfo", encoding="ascii") as info:
            return next(int(line.split()[1]) for line in info if line.startswith("MemAvailable:"))
    except (OSError, StopIteration, ValueError) as exc:
        raise ApiError(503, "Не удалось проверить доступную память DGX") from exc


class Transcriber:
    def __init__(self, url, container="", idle=600, min_gib=5, key="", timeout=900):
        self.url = url.rstrip("/")
        self.container = container
        self.idle = idle
        self.min_gib = min_gib
        self.timeout = timeout
        self.key = key
        self.lock = threading.RLock()
        self.slots = threading.BoundedSemaphore(1)
        self.busy = False
        self.last_used = time.monotonic()
        self.managed = bool(container)
        self.http = build_opener(NoRedirect())
        if self.container and self.idle > 0:
            threading.Thread(target=self._reap, daemon=True, name="asr-idle").start()

    def _docker(self, *command):
        try:
            return subprocess.check_output(["docker", *command, self.container], text=True,
                                           stderr=subprocess.PIPE, timeout=25).strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ApiError(503, "Не удалось управлять контейнером распознавания") from exc

    def _request(self, path, body=None, content_type=None, timeout=5):
        headers = {"X-API-Key": self.key} if self.key else {}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            with self.http.open(Request(self.url + path, data=body, headers=headers),
                                timeout=timeout) as response:
                raw = response.read(MAX_RESULT + 1)
            if len(raw) > MAX_RESULT:
                raise ValueError("response too large")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("expected a JSON object")
            return result
        except HTTPError as exc:
            if exc.code == 400:
                detail = ""
                try:
                    detail = json.loads(exc.read(4096)).get("detail", "")
                except (AttributeError, ValueError):
                    pass
                if isinstance(detail, str) and detail:
                    raise ApiError(400, detail[:300]) from exc
            if exc.code == 409:
                raise ApiError(409, "Уже идёт распознавание.") from exc
            if exc.code == 413:
                raise ApiError(413, "Аудиофайл больше 16 МиБ.") from exc
            if exc.code == 422:
                raise ApiError(422, "ASR не смог прочитать дорожку. Проверьте формат и кодек.") from exc
            raise ApiError(502, "Ошибка сервиса распознавания (HTTP %d)" % exc.code) from exc
        except (OSError, ValueError) as exc:
            raise ApiError(503, "Сервис распознавания недоступен или вернул неверный ответ") from exc

    def _start(self):
        if not self.container:
            return
        with self.lock:
            if available_memory_kib() < self.min_gib * 1024 ** 2:
                raise ApiError(503, "Недостаточно доступной памяти для запуска ASR")
            running = self._docker("inspect", "--format", "{{.State.Running}}") == "true"
            if not running:
                self._docker("start")
            self.managed = True
        deadline = time.monotonic() + 45
        while True:
            try:
                if self._request("/health").get("status") == "ok":
                    return
            except ApiError:
                pass
            if time.monotonic() >= deadline:
                raise ApiError(503, "Сервис распознавания не запустился")
            time.sleep(1)

    def stop_idle(self):
        with self.lock:
            if not self.managed or self.busy:
                return False
            self._docker("stop", "--time", "10")
            self.managed = False
            return True

    def _reap(self):
        while True:
            time.sleep(min(self.idle, 15))
            with self.lock:
                if self.managed and time.monotonic() - self.last_used >= self.idle:
                    try:
                        self.stop_idle()
                    except ApiError:
                        logging.warning("Unable to stop idle DgxChat ASR container")

    def run(self, name, data, language=""):
        if not is_audio(name) or not data:
            raise ApiError(400, "Прикрепите аудиофайл или видео с аудиодорожкой.")
        if not isinstance(language, str) or not re.fullmatch(r"(?:[a-z]{2,3})?", language):
            raise ApiError(400, "Язык задаётся кодом, например ru или en.")
        if not self.slots.acquire(blocking=False):
            raise ApiError(409, "Уже идёт распознавание. Повторите после его завершения.")
        try:
            with self.lock:
                self.busy = True
            self._start()
            boundary = secrets.token_hex(24)
            prefix = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="language"\r\n\r\n{language}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="vad"\r\n\r\n1\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="audio{Path(name).suffix.lower()}"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode()
            body = prefix + data + f"\r\n--{boundary}--\r\n".encode()
            result = self._request("/v1/transcribe", body, f"multipart/form-data; boundary={boundary}", self.timeout)
            text = result.get("text")
            if not isinstance(text, str):
                raise ApiError(502, "Сервис распознавания вернул неверный формат")
            return {"text": text[:MAX_TRANSCRIPT], "truncated": len(text) > MAX_TRANSCRIPT,
                    "language": result.get("language") or "", "name": name}
        finally:
            with self.lock:
                self.busy = False
                self.last_used = time.monotonic()
            self.slots.release()


class Jobs:
    """Account-local IDs; one pending request per account."""
    def __init__(self, transcriber):
        self.transcriber = transcriber
        self.lock = threading.Lock()
        self.entries = {}

    def start(self, name, data, language):
        if not is_audio(name) or not data:
            raise ApiError(400, "Прикрепите аудиофайл или видео с аудиодорожкой.")
        with self.lock:
            now = time.monotonic()
            self.entries = {k: j for k, j in self.entries.items()
                            if j["status"] == "running" or now - j["updated"] < 900}
            if any(j["status"] == "running" for j in self.entries.values()) or len(self.entries) >= 32:
                raise ApiError(409, "Слишком много задач распознавания")
            job_id = secrets.token_hex(16)
            self.entries[job_id] = {"status": "running", "updated": now}
        thread = threading.Thread(target=self._run, args=(job_id, name, data, language), daemon=True)
        thread.start()
        return {"id": job_id, "status": "running"}

    def _run(self, job_id, name, data, language):
        try:
            reply = dict(self.transcriber.run(name, data, language), status="completed")
        except ApiError as exc:
            reply = {"status": "failed", "error": exc.message}
        except Exception:
            logging.exception("Audio transcription failed")
            reply = {"status": "failed", "error": "Ошибка распознавания"}
        with self.lock:
            self.entries[job_id] = dict(reply, updated=time.monotonic())

    def get(self, job_id):
        with self.lock:
            entry = self.entries.get(job_id)
            if entry is None:
                raise ApiError(404, "Задача распознавания не найдена")
            return {k: v for k, v in entry.items() if k != "updated"}
