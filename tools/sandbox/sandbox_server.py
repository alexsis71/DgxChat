#!/usr/bin/env python3
"""HTTP-песочница для DGX Chat: POST /run {"code": "..."} -> результат выполнения Python.

Код выполняется в одноразовом Docker-контейнере: без сети, с лимитами памяти/CPU/процессов,
read-only корнем и маленьким tmpfs. Флаг --allow-network (по умолчанию выключен) даёт контейнерам исходящий интернет через
отдельную docker-сеть, LAN и localhost для которой закрывает setup_network.sh.
Режим --unsafe-local (без Docker) нужен только для
отладки: там НЕТ изоляции.

Сервер слушает только то, что указано в --host (по умолчанию 127.0.0.1); публикуется через Caddy
с проверкой Bearer-ключа (см. docs/CODE_SANDBOX.md).
"""
import argparse
import json
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_CODE_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 16 * 1024
MAX_BODY_BYTES = MAX_CODE_BYTES * 2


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

    def run(self, code: str, timeout: float) -> dict:
        if not self.slots.acquire(blocking=False):
            return {"error": "busy"}
        try:
            return self._run_docker(code, timeout) if not self.args.unsafe_local \
                else self._run_local(code, timeout)
        finally:
            self.slots.release()

    def _exec(self, cmd, code, timeout, on_timeout=None, cwd=None) -> dict:
        started = time.monotonic()
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=cwd)
        timed_out = False
        try:
            out, err = proc.communicate(code.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if on_timeout:
                on_timeout()
            proc.kill()
            out, err = proc.communicate()
        return self._result(out, err, timed_out, proc.returncode, started)

    @staticmethod
    def _result(out, err, timed_out, returncode, started) -> dict:
        exit_code = -1 if timed_out else returncode
        return {
            "status": classify(exit_code, timed_out),
            "stdout": clip(out), "stderr": clip(err),
            "exit_code": exit_code, "timed_out": timed_out,
            "truncated": len(out) > MAX_OUTPUT_BYTES or len(err) > MAX_OUTPUT_BYTES,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def _run_docker(self, code, timeout):
        a = self.args
        name = "dgxsbx-" + uuid.uuid4().hex[:12]
        network = a.network_name if a.allow_network else "none"
        cmd = ["docker", "run", "--rm", "-i", "--name", name,
               "--network", network, "--memory", a.memory, "--memory-swap", a.memory,
               "--cpus", str(a.cpus), "--pids-limit", "64", "--read-only",
               "--tmpfs", "/work:rw,size=64m,mode=1777", "--workdir", "/work",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", "65534:65534", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "HOME=/work",
               a.image, "python", "-I", "-"]
        kill = lambda: subprocess.run(["docker", "kill", name], capture_output=True)
        return self._exec(cmd, code, timeout, kill)

    def _run_local(self, code, timeout):
        with tempfile.TemporaryDirectory() as cwd:
            return self._exec([sys.executable, "-I", "-"], code, timeout, cwd=cwd)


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

        def do_GET(self):
            if self.path == "/health":
                self._send(200, {"ok": True, "isolated": not runner.args.unsafe_local,
                                 "network": runner.args.allow_network,
                                 "timeout_s": runner.args.timeout})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/run":
                return self._send(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, {"error": "bad length"})
            if length <= 0 or length > MAX_BODY_BYTES:
                return self._send(413, {"error": "body too large"})
            try:
                code = json.loads(self.rfile.read(length)).get("code")
            except (ValueError, AttributeError):
                return self._send(400, {"error": "bad json"})
            if not isinstance(code, str) or not code.strip():
                return self._send(400, {"error": "code is required"})
            if len(code.encode("utf-8")) > MAX_CODE_BYTES:
                return self._send(413, {"error": "code too large"})
            result = runner.run(code, runner.args.timeout)
            if result.get("error") == "busy":
                return self._send(429, result)
            self._send(200, result)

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
                   help="дать контейнерам исходящий интернет через сеть --network-name "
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
