#!/usr/bin/env python3
"""HTTP-песочница для DGX Chat.

  POST /run          {"code": "..."}                -> результат выполнения Python
  POST /pdf/extract  {"pdf_base64": "..."}          -> {"pages", "text", "truncated"}
  POST /pdf/create   {"title": "...", "content": ""} -> {"pdf_base64", "pages"}
  GET  /health

Всё исполняется в одноразовом Docker-контейнере: без сети, с лимитами памяти/CPU/процессов,
read-only корнем и маленьким tmpfs. Разбор и создание PDF — тоже в контейнере (без сети всегда).
Флаг --allow-network (по умолчанию выключен) даёт ТОЛЬКО /run исходящий интернет через отдельную
docker-сеть, LAN и localhost для которой закрывает setup_network.sh.
Режим --unsafe-local выполняет всё без Docker и БЕЗ изоляции — только для отладки.

Сервер слушает только то, что указано в --host (по умолчанию 127.0.0.1); публикуется через Caddy
с проверкой Bearer-ключа (см. docs/CODE_SANDBOX.md).
"""
import argparse
import base64
import binascii
import json
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_CODE_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 16 * 1024
MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_PDF_TEXT_BYTES = 256 * 1024
MAX_PDF_RESULT_BYTES = 24 * 1024 * 1024
MAX_CONTENT_BYTES = 200 * 1024
PDF_TIMEOUT = 30.0
WORKER_DIR = Path(__file__).resolve().parent / "worker"
IMAGE_WORKER_DIR = "/opt/sandbox"


def clip(data: bytes) -> str:
    text = data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
    if len(data) > MAX_OUTPUT_BYTES:
        text += f"\n...[вывод обрезан, всего {len(data)} байт]"
    return text


def classify(exit_code: int, timed_out: bool) -> str:
    """ok | runtime_error | timeout | resource_limit (137 = SIGKILL, обычно OOM-killer)."""
    if timed_out:
        return "timeout"
    if exit_code == 0:
        return "ok"
    if exit_code == 137:
        return "resource_limit"
    return "runtime_error"


class Runner:
    def __init__(self, args):
        self.args = args
        self.slots = threading.BoundedSemaphore(args.concurrency)

    # ---- низкий уровень -------------------------------------------------------------------
    def _exec(self, cmd, stdin: bytes, timeout, on_timeout=None, cwd=None):
        started = time.monotonic()
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=cwd)
        timed_out = False
        try:
            out, err = proc.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if on_timeout:
                on_timeout()
            proc.kill()
            out, err = proc.communicate()
        return out, err, timed_out, proc.returncode, started

    def _docker_cmd(self, tail, network):
        a = self.args
        name = "dgxsbx-" + uuid.uuid4().hex[:12]
        cmd = ["docker", "run", "--rm", "-i", "--name", name,
               "--network", network, "--memory", a.memory, "--memory-swap", a.memory,
               "--cpus", str(a.cpus), "--pids-limit", "64", "--read-only",
               "--tmpfs", "/work:rw,size=64m,mode=1777", "--workdir", "/work",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", "65534:65534", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/work",
               a.image] + tail
        kill = lambda: subprocess.run(["docker", "kill", name], capture_output=True)
        return cmd, kill

    def _run_isolated(self, tail, local_tail, stdin, timeout, network):
        """tail — команда внутри образа; local_tail — её аналог для --unsafe-local."""
        if self.args.unsafe_local:
            with tempfile.TemporaryDirectory() as cwd:
                return self._exec([sys.executable, "-I"] + local_tail, stdin, timeout, cwd=cwd)
        cmd, kill = self._docker_cmd(tail, network)
        return self._exec(cmd, stdin, timeout, kill)

    def _acquire(self):
        return self.slots.acquire(blocking=False)

    # ---- операции ---------------------------------------------------------------------------
    def run(self, code: str) -> dict:
        if not self._acquire():
            return {"error": "busy"}
        try:
            network = self.args.network_name if self.args.allow_network else "none"
            out, err, timed_out, rc, started = self._run_isolated(
                ["python", "-I", "-"], ["-"], code.encode("utf-8"), self.args.timeout, network)
            exit_code = -1 if timed_out else rc
            return {
                "status": classify(exit_code, timed_out),
                "stdout": clip(out), "stderr": clip(err),
                "exit_code": exit_code, "timed_out": timed_out,
                "truncated": len(out) > MAX_OUTPUT_BYTES or len(err) > MAX_OUTPUT_BYTES,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        finally:
            self.slots.release()

    def worker(self, script: str, stdin: bytes, limit: int) -> dict:
        """Запуск worker-скрипта (PDF); сеть всегда выключена."""
        if not self._acquire():
            return {"error": "busy"}
        try:
            out, err, timed_out, rc, _ = self._run_isolated(
                ["python", "-I", f"{IMAGE_WORKER_DIR}/{script}"], [str(WORKER_DIR / script)],
                stdin, PDF_TIMEOUT, "none")
            if timed_out:
                return {"error": "timeout"}
            if len(out) > limit:
                return {"error": "result too large"}
            try:
                data = json.loads(out)
            except ValueError:
                return {"error": err.decode("utf-8", "replace")[:300] or "worker failed"}
            return data
        finally:
            self.slots.release()


def make_handler(runner: Runner):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        def _send(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self, limit):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send(400, {"error": "bad length"})
                return None
            if length <= 0 or length > limit:
                self._send(413, {"error": "body too large"})
                return None
            try:
                data = json.loads(self.rfile.read(length))
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self._send(400, {"error": "bad json"})
                return None
            return data

        def _worker_reply(self, result):
            if result.get("error") == "busy":
                return self._send(429, result)
            if "error" in result:
                return self._send(422, result)
            self._send(200, result)

        def do_GET(self):
            if self.path == "/health":
                self._send(200, {"ok": True, "isolated": not runner.args.unsafe_local,
                                 "network": runner.args.allow_network,
                                 "pdf": True, "timeout_s": runner.args.timeout})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path == "/run":
                data = self._read_json(MAX_CODE_BYTES * 2)
                if data is None:
                    return
                code = data.get("code")
                if not isinstance(code, str) or not code.strip():
                    return self._send(400, {"error": "code is required"})
                if len(code.encode("utf-8")) > MAX_CODE_BYTES:
                    return self._send(413, {"error": "code too large"})
                result = runner.run(code)
                return self._send(429 if result.get("error") == "busy" else 200, result)

            if self.path == "/pdf/extract":
                data = self._read_json(MAX_PDF_BYTES * 4 // 3 + 1024)
                if data is None:
                    return
                try:
                    pdf = base64.b64decode(data.get("pdf_base64") or "", validate=True)
                except (binascii.Error, ValueError, TypeError):
                    return self._send(400, {"error": "bad base64"})
                if not pdf.startswith(b"%PDF-"):
                    return self._send(400, {"error": "not a pdf"})
                if len(pdf) > MAX_PDF_BYTES:
                    return self._send(413, {"error": "pdf too large"})
                return self._worker_reply(runner.worker("extract_pdf.py", pdf, MAX_PDF_TEXT_BYTES))

            if self.path == "/pdf/create":
                data = self._read_json(MAX_CONTENT_BYTES + 4096)
                if data is None:
                    return
                content = data.get("content")
                if not isinstance(content, str) or not content.strip():
                    return self._send(400, {"error": "content is required"})
                if len(content.encode("utf-8")) > MAX_CONTENT_BYTES:
                    return self._send(413, {"error": "content too large"})
                payload = json.dumps({"title": data.get("title") or "", "content": content}).encode()
                return self._worker_reply(runner.worker("render_pdf.py", payload, MAX_PDF_RESULT_BYTES))

            self._send(404, {"error": "not found"})

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument("--image", default="dgx-sandbox:latest")
    p.add_argument("--timeout", type=float, default=20.0)
    p.add_argument("--memory", default="512m")
    p.add_argument("--cpus", type=float, default=1.0)
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--allow-network", action="store_true",
                   help="дать /run исходящий интернет через сеть --network-name "
                        "(сначала выполните setup_network.sh: он закрывает LAN и localhost)")
    p.add_argument("--network-name", default="dgx-sandbox-net")
    p.add_argument("--unsafe-local", action="store_true",
                   help="выполнять без Docker (только для отладки, НЕТ изоляции)")
    args = p.parse_args()
    if args.allow_network and not args.unsafe_local:
        found = subprocess.run(["docker", "network", "inspect", args.network_name],
                               capture_output=True)
        if found.returncode != 0:
            sys.exit(f"сеть {args.network_name} не найдена: выполните sudo tools/sandbox/setup_network.sh")
    server = ThreadingHTTPServer((args.host, args.port), make_handler(Runner(args)))
    print(f"sandbox on {args.host}:{args.port} isolated={not args.unsafe_local} "
          f"network={args.allow_network}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
