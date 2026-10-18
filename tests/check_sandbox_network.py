"""Проверка сетевой изоляции. Запускать на DGX после `sudo tools/sandbox/setup_network.sh`.

    python3 tests/check_sandbox_network.py [--lan-ip 10.0.0.231]

Проверяет, что код в песочнице с --allow-network ходит в интернет, но не достаёт до хоста,
шлюза docker-сети и адресов LAN.
"""
import argparse
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "sandbox_server.py"
PORT = 18022


def run(code):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/run", json.dumps({"code": code}).encode(),
                                 method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def connect_code(host, port):
    return (f"import socket\ntry:\n    socket.create_connection(('{host}', {port}), timeout=4)\n"
            f"    print('CONNECTED')\nexcept OSError as e:\n    print('BLOCKED', e)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lan-ip", help="LAN-адрес этого хоста (по умолчанию определяется)")
    args = ap.parse_args()
    lan_ip = args.lan_ip
    if not lan_ip:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        lan_ip = s.getsockname()[0]
        s.close()

    # слушатель на хосте: достижим ли он из контейнера
    listener = socket.socket()
    listener.bind(("0.0.0.0", 0))
    listener.listen(8)
    host_port = listener.getsockname()[1]
    threading.Thread(target=lambda: [listener.accept() for _ in range(8)], daemon=True).start()

    proc = subprocess.Popen([sys.executable, str(SERVER), "--port", str(PORT), "--allow-network",
                             "--timeout", "15"])
    ok = True

    def expect(name, cond, detail=""):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
        ok &= cond

    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        r = run(connect_code("1.1.1.1", 443))
        expect("интернет доступен (1.1.1.1:443)", "CONNECTED" in r["stdout"], r)
        r = run("import socket; print(socket.gethostbyname('example.com'))")
        expect("DNS работает", r["status"] == "ok", r)
        r = run(connect_code(lan_ip, host_port))
        expect(f"хост по LAN-адресу {lan_ip} закрыт", "BLOCKED" in r["stdout"], r)
        r = run(connect_code("172.30.99.1", host_port))
        expect("шлюз docker-сети (хост) закрыт", "BLOCKED" in r["stdout"], r)
        r = run(connect_code("127.0.0.1", host_port))
        expect("localhost контейнера не ведёт на хост", "BLOCKED" in r["stdout"], r)
        r = run(connect_code("169.254.169.254", 80))
        expect("link-local/metadata закрыт", "BLOCKED" in r["stdout"], r)
        r = run(connect_code("10.0.0.231", 8010))
        expect("sd-server в LAN закрыт", "BLOCKED" in r["stdout"], r)
    finally:
        proc.kill()
    print("ok" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
