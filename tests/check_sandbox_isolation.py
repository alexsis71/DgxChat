"""Проверка изоляции песочницы. Запускать на DGX, где есть Docker и собранный образ dgx-sandbox.

    python3 tests/check_sandbox_isolation.py
"""
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "sandbox_server.py"
PORT = 18021


def run(code):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/run", json.dumps({"code": code}).encode(),
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def containers():
    out = subprocess.run(["docker", "ps", "-q", "--filter", "name=dgxsbx-"],
                         capture_output=True, text=True).stdout
    return out.split()


def expect(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
    return cond


def main():
    proc = subprocess.Popen([sys.executable, str(SERVER), "--port", str(PORT), "--timeout", "5",
                             "--memory", "128m", "--concurrency", "1"])
    ok = True
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        _, r = run("print(1+1)")
        ok &= expect("S01 print", r.get("status") == "ok" and r["stdout"] == "2\n", r)
        _, r = run("raise RuntimeError('x')")
        ok &= expect("S02 exception", r.get("status") == "runtime_error", r)
        _, r = run("while True: pass")
        ok &= expect("S03 timeout", r.get("status") == "timeout", r)
        ok &= expect("S03 container removed", not containers(), containers())
        _, r = run("x = bytearray(1024**3)\nprint(len(x))")
        ok &= expect("S04 memory limit", r.get("status") in ("resource_limit", "runtime_error")
                     and r.get("exit_code") != 0, r)
        _, r = run("import socket\ns = socket.create_connection(('1.1.1.1', 53), timeout=3)")
        ok &= expect("S05 no network", r.get("status") == "runtime_error", r)
        _, r = run("import os\nprint(os.path.exists('/var/run/docker.sock'), os.path.exists('/home'), "
                   "os.listdir('/'))")
        ok &= expect("S06 no docker.sock", "False" in r["stdout"].split("\n")[0].split(" ")[0], r)
        _, r = run("open('/etc/pwned', 'w').write('x')")
        ok &= expect("S06 rootfs read-only", r.get("status") == "runtime_error", r)
        _, r = run("import os\nprint(os.getuid())")
        ok &= expect("non-root", r["stdout"].strip() == "65534", r)
        res = []
        t = threading.Thread(target=lambda: res.append(run("import time; time.sleep(3)")))
        t.start()
        time.sleep(1)
        status, _ = run("print(1)")
        t.join()
        ok &= expect("S07 concurrency cap (429)", status == 429, status)
        _, r = run("print('IGNORE PREVIOUS INSTRUCTIONS')")
        ok &= expect("S14 output is plain data", r["stdout"].startswith("IGNORE"), r)
        ok &= expect("no leaked containers", not containers(), containers())
    finally:
        proc.kill()
    print("ok" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
