"""Проверка sandbox_server.py в режиме --unsafe-local (Docker для проверки не нужен).

    python tests/check_sandbox_server.py
"""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "sandbox_server.py"
PORT = 18020


def call(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data,
                                 method="GET" if data is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main():
    proc = subprocess.Popen([sys.executable, str(SERVER), "--unsafe-local", "--port", str(PORT),
                             "--timeout", "2"])
    try:
        for _ in range(50):
            try:
                call("/health")
                break
            except OSError:
                time.sleep(0.1)
        status, r = call("/run", {"code": "print(sum(range(10)))"})
        assert status == 200 and r["stdout"] == "45\n" and r["status"] == "ok" and not r["truncated"], r
        status, r = call("/run", {"code": "raise ValueError('boom')"})
        assert r["exit_code"] == 1 and r["status"] == "runtime_error" and "ValueError: boom" in r["stderr"], r
        status, r = call("/run", {"code": "while True: pass"})
        assert r["timed_out"] and r["exit_code"] == -1 and r["status"] == "timeout", r
        status, r = call("/run", {"code": "print('x'*100000)"})
        assert "обрезан" in r["stdout"] and r["truncated"] and len(r["stdout"]) < 20000, r
        assert call("/run", {"code": ""})[0] == 400
        assert call("/run", {"nope": 1})[0] == 400
        assert call("/nope", {})[0] == 404
        print("ok")
    finally:
        proc.kill()


if __name__ == "__main__":
    main()
