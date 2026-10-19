#!/usr/bin/env python3
"""HTTP-песочница для DGX Chat.

  POST /run          {"code": "..."}                -> результат выполнения Python
  POST /pdf/extract  {"pdf_base64": "..."}          -> {"pages", "text", "truncated"}
  POST /pdf/create   {"title": "...", "content": ""} -> {"pdf_base64", "pages"}
  GET  /health

Всё исполняется в одноразовом Docker-контейнере: без сети, с лимитами памяти/CPU/процессов,
read-only корнем и маленьким tmpfs. Разбор и создание PDF — тоже в контейнере (без сети всегда).
Флаг --allow-network (по умолчанию выключен) даёт ТОЛЬКО /run исходящий интернет через отдельную
docker-сеть, LAN и localhost для которой закрывает setup_network.sh. Флаг --network-on-request даёт сеть
только запросам с {"network": true} (приложение посылает его после согласия пользователя), остальным — нет.
Режим --unsafe-local выполняет всё без Docker и БЕЗ изоляции — только для отладки.

Сервер слушает только то, что указано в --host (по умолчанию 127.0.0.1); публикуется через Caddy
с проверкой Bearer-ключа (см. docs/CODE_SANDBOX.md).

Авторизация самого сервера: --token-file (или переменная DGX_SANDBOX_TOKEN) включает проверку
«Authorization: Bearer <токен>» на всех путях. Для любого --host, кроме loopback, токен обязателен:
иначе любой узел сети или VPN выполнял бы код без ключа. Caddy подставляет этот токен сам.
"""
import argparse
import base64
import binascii
import collections
import hmac
import json
import os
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
# Сколько байт вывода одного потока читаем вообще: дальше процесс считается «убегающим» и убивается.
# Память хоста держит только первые MAX_OUTPUT_BYTES, остальное читается и выбрасывается.
MAX_STREAM_BYTES = 2 * 1024 * 1024
READ_CHUNK = 64 * 1024
MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_PDF_TEXT_BYTES = 256 * 1024
MAX_PDF_RESULT_BYTES = 24 * 1024 * 1024
MAX_CONTENT_BYTES = 200 * 1024
PDF_TIMEOUT = 30.0
WORKER_DIR = Path(__file__).resolve().parent / "worker"
IMAGE_WORKER_DIR = "/opt/sandbox"


def clip(data: bytes, seen: int = -1, overflow: bool = False) -> str:
    """data — сохранённое начало вывода (не больше MAX_OUTPUT_BYTES), seen — сколько байт программа вывела всего."""
    total = len(data) if seen < 0 else seen
    text = data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
    if overflow:
        text += "\n...[вывод обрезан, выполнение прервано: превышен лимит вывода]"
    elif total > MAX_OUTPUT_BYTES:
        text += f"\n...[вывод обрезан, всего {total} байт]"
    return text


ExecResult = collections.namedtuple(
    "ExecResult", "out err timed_out returncode started seen_out seen_err overflow")


def classify(exit_code: int, timed_out: bool, overflow: bool = False) -> str:
    """ok | runtime_error | timeout | resource_limit (137 = SIGKILL, обычно OOM-killer)."""
    if timed_out:
        return "timeout"
    if overflow:
        return "resource_limit"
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
    def _exec(self, cmd, stdin: bytes, timeout, on_timeout=None, cwd=None,
              keep_out=MAX_OUTPUT_BYTES, keep_err=MAX_OUTPUT_BYTES, kill_after=MAX_STREAM_BYTES):
        """Запускает процесс и читает stdout/stderr параллельно порциями.

        В памяти остаётся не больше keep_out/keep_err байт, остальное читается и выбрасывается (иначе
        communicate() копил бы весь вывод в процессе сервера, а лимит памяти контейнера буфер хоста не ограничивает).
        Если один из потоков превысил kill_after байт, процесс (и контейнер) убивается: overflow=True.
        """
        started = time.monotonic()
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=cwd)
        kill_lock = threading.Lock()
        killed = []

        def terminate():
            with kill_lock:
                if killed:
                    return
                killed.append(True)
            if on_timeout:
                on_timeout()
            try:
                proc.kill()
            except OSError:
                pass

        sinks = {"out": {"chunks": [], "kept": 0, "seen": 0, "over": False},
                 "err": {"chunks": [], "kept": 0, "seen": 0, "over": False}}

        def pump(stream, keep, sink):
            while True:
                data = stream.read1(READ_CHUNK)
                if not data:
                    break
                sink["seen"] += len(data)
                if sink["kept"] < keep:
                    part = data[:keep - sink["kept"]]
                    sink["chunks"].append(part)
                    sink["kept"] += len(part)
                if sink["seen"] > kill_after and not sink["over"]:
                    sink["over"] = True
                    # Убиваем из отдельного потока, а сами продолжаем вычитывать и выбрасывать вывод: пока поток
                    # не вычитан, Docker не может остановить контейнер (docker kill в этом потоке повис бы).
                    threading.Thread(target=terminate, daemon=True).start()

        def feed():
            try:
                proc.stdin.write(stdin)
            except (BrokenPipeError, OSError, ValueError):
                pass  # процесс закончил или упал, не дочитав ввод
            finally:
                try:
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

        threads = [
            threading.Thread(target=pump, args=(proc.stdout, keep_out, sinks["out"]), daemon=True),
            threading.Thread(target=pump, args=(proc.stderr, keep_err, sinks["err"]), daemon=True),
            threading.Thread(target=feed, daemon=True),
        ]
        for t in threads:
            t.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate()
            proc.wait()
        # после завершения (или kill) каналы закрываются, читатели заканчивают сами
        for t in threads:
            t.join(timeout=10)
        overflow = sinks["out"]["over"] or sinks["err"]["over"]
        return ExecResult(b"".join(sinks["out"]["chunks"]), b"".join(sinks["err"]["chunks"]), timed_out,
                          proc.returncode, started, sinks["out"]["seen"], sinks["err"]["seen"], overflow)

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

        def kill():
            try:
                subprocess.run(["docker", "kill", name], capture_output=True, timeout=15)
            except (subprocess.TimeoutExpired, OSError):
                # kill не успел: принудительно удаляем контейнер
                try:
                    subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        return cmd, kill

    def _run_isolated(self, tail, local_tail, stdin, timeout, network, **limits):
        """tail — команда внутри образа; local_tail — её аналог для --unsafe-local."""
        if self.args.unsafe_local:
            with tempfile.TemporaryDirectory() as cwd:
                return self._exec([sys.executable, "-I"] + local_tail, stdin, timeout, cwd=cwd, **limits)
        cmd, kill = self._docker_cmd(tail, network)
        return self._exec(cmd, stdin, timeout, kill, **limits)

    def network_for(self, requested: bool) -> str:
        """Docker-сеть для запуска: общая при --allow-network, по запросу при --network-on-request, иначе none."""
        a = self.args
        if a.allow_network or (getattr(a, "network_on_request", False) and requested):
            return a.network_name
        return "none"

    def _acquire(self):
        return self.slots.acquire(blocking=False)

    # ---- операции ---------------------------------------------------------------------------
    def run(self, code: str, network: bool = False) -> dict:
        if not self._acquire():
            return {"error": "busy"}
        try:
            network = self.network_for(network)
            res = self._run_isolated(
                ["python", "-I", "-"], ["-"], code.encode("utf-8"), self.args.timeout, network)
            exit_code = -1 if res.timed_out else res.returncode
            return {
                "status": classify(exit_code, res.timed_out, res.overflow),
                "stdout": clip(res.out, res.seen_out, res.overflow and res.seen_out > MAX_STREAM_BYTES),
                "stderr": clip(res.err, res.seen_err, res.overflow and res.seen_err > MAX_STREAM_BYTES),
                "exit_code": exit_code, "timed_out": res.timed_out,
                # была ли у контейнера сеть: клиент и модель должны знать, дали ли им интернет
                "network": network != "none",
                "truncated": res.seen_out > MAX_OUTPUT_BYTES or res.seen_err > MAX_OUTPUT_BYTES,
                "duration_ms": int((time.monotonic() - res.started) * 1000),
            }
        finally:
            self.slots.release()

    def worker(self, script: str, stdin: bytes, limit: int) -> dict:
        """Запуск worker-скрипта (PDF); сеть всегда выключена."""
        if not self._acquire():
            return {"error": "busy"}
        try:
            # stdout держим до limit+1 байт (чтобы заметить превышение), остальное убивает процесс
            res = self._run_isolated(
                ["python", "-I", f"{IMAGE_WORKER_DIR}/{script}"], [str(WORKER_DIR / script)],
                stdin, PDF_TIMEOUT, "none", keep_out=limit + 1, keep_err=MAX_OUTPUT_BYTES,
                kill_after=limit + 1)
            if res.timed_out:
                return {"error": "timeout"}
            if res.overflow or res.seen_out > limit:
                return {"error": "result too large"}
            try:
                data = json.loads(res.out)
            except ValueError:
                return {"error": res.err.decode("utf-8", "replace")[:300] or "worker failed"}
            return data
        finally:
            self.slots.release()


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def load_token(token_file):
    """Токен из файла или из DGX_SANDBOX_TOKEN; пустая строка — без авторизации (только для loopback)."""
    if token_file:
        token = Path(token_file).read_text(encoding="utf-8").strip()
        if len(token) < 24:
            sys.exit(f"токен в {token_file} слишком короткий (нужно не меньше 24 символов)")
        return token
    return os.environ.get("DGX_SANDBOX_TOKEN", "").strip()


def make_handler(runner: Runner, token: str = ""):
    expected = ("Bearer " + token).encode("utf-8") if token else b""

    class Handler(BaseHTTPRequestHandler):
        def _authorized(self):
            """Постоянное по времени сравнение; без настроенного токена пускаем только loopback-запуск."""
            if not expected:
                return True
            given = (self.headers.get("Authorization") or "").encode("utf-8")
            if hmac.compare_digest(given, expected):
                return True
            self._send(401, {"error": "unauthorized"})
            return False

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
            if not self._authorized():
                return
            if self.path == "/health":
                self._send(200, {"ok": True, "isolated": not runner.args.unsafe_local,
                                 "network": runner.args.allow_network or runner.args.network_on_request,
                                 "network_mode": ("always" if runner.args.allow_network else
                                                  "on_request" if runner.args.network_on_request else "off"),
                                 "pdf": True, "timeout_s": runner.args.timeout})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorized():
                return
            if self.path == "/run":
                data = self._read_json(MAX_CODE_BYTES * 2)
                if data is None:
                    return
                code = data.get("code")
                if not isinstance(code, str) or not code.strip():
                    return self._send(400, {"error": "code is required"})
                if len(code.encode("utf-8")) > MAX_CODE_BYTES:
                    return self._send(413, {"error": "code too large"})
                result = runner.run(code, data.get("network") is True)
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
    p.add_argument("--network-on-request", action="store_true",
                   help="давать сеть --network-name только запросам /run с {\"network\": true} (клиент спрашивает "
                        "пользователя); остальным запускам — без сети. Нужен тот же setup_network.sh")
    p.add_argument("--network-name", default="dgx-sandbox-net")
    p.add_argument("--token-file", default="",
                   help="файл с токеном: все запросы должны нести «Authorization: Bearer <токен>» "
                        "(обязателен, если --host не loopback)")
    p.add_argument("--unsafe-local", action="store_true",
                   help="выполнять без Docker (только для отладки, НЕТ изоляции)")
    args = p.parse_args()
    token = load_token(args.token_file)
    if not token and args.host not in LOOPBACK_HOSTS:
        sys.exit(f"--host {args.host} не loopback: задайте --token-file (или DGX_SANDBOX_TOKEN), "
                 "иначе код сможет выполнить любой узел сети")
    if (args.allow_network or args.network_on_request) and not args.unsafe_local:
        found = subprocess.run(["docker", "network", "inspect", args.network_name],
                               capture_output=True)
        if found.returncode != 0:
            sys.exit(f"сеть {args.network_name} не найдена: выполните sudo tools/sandbox/setup_network.sh")
    server = ThreadingHTTPServer((args.host, args.port), make_handler(Runner(args), token))
    print(f"sandbox on {args.host}:{args.port} isolated={not args.unsafe_local} "
          f"network={'always' if args.allow_network else 'on_request' if args.network_on_request else 'off'} "
          f"auth={'token' if token else 'none'}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
