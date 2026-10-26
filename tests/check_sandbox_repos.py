#!/usr/bin/env python3
"""Репозитории пользователя в песочнице (--repos-dir): запускать НА DGX с Docker и образом dgx-sandbox.

Проверяет на настоящих контейнерах: репозитории видны в /repos и читаются git (log, show, diff, grep, status, blame);
оригиналы изменить нельзя (запись, коммит, удаление, хук); окружение git безопасное; правки через клон в скрытой папке
возвращаются патч-файлом; без --repos-dir каталога /repos нет.

    python3 tests/check_sandbox_repos.py
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "sandbox_server.py"
PORT = 18030


def call(port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/run", data=json.dumps(body).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        return {"http": error.code, "body": error.read().decode()}


def sh(port, command, **extra):
    return call(port, dict({"code": command, "shell": True}, **extra))


def git(path, *args):
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


def start(port, *extra):
    proc = subprocess.Popen([sys.executable, str(SERVER), "--port", str(port), "--timeout", "30", *extra],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            return proc
        except OSError:
            time.sleep(0.25)
    proc.kill()
    raise SystemExit("сервер не стартовал")


def main():
    if not shutil.which("docker"):
        print("пропущено: нет Docker (запускайте на DGX)")
        return
    root = Path(tempfile.mkdtemp(prefix="repos-test-"))
    root.chmod(0o755)
    repo = root / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "hello.txt").write_text("привет\nмир\n", encoding="utf-8")
    (repo / "notes.md").write_text("# заметки\nTODO: проверить\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "первый коммит")
    (repo / "hello.txt").write_text("привет\nмир\nещё строка\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "добавил строку")
    for path in [root, *root.rglob("*")]:  # читать должен любой пользователь контейнера
        path.chmod(path.stat().st_mode | 0o444 | (0o111 if path.is_dir() else 0))

    server = start(PORT, "--repos-dir", str(root))
    plain = start(PORT + 1)
    try:
        health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=5).read())
        assert health["repos"] is True, health
        assert json.loads(urllib.request.urlopen(f"http://127.0.0.1:{PORT + 1}/health", timeout=5).read())["repos"] is False

        # чтение
        r = sh(PORT, "ls /repos; git -C /repos/proj log --oneline; git -C /repos/proj status --short; "
                     "echo BRANCH=$(git -C /repos/proj branch --show-current)")
        assert r["status"] == "ok" and "proj" in r["stdout"] and "первый коммит" in r["stdout"] and "добавил строку" in r["stdout"], r
        assert "BRANCH=main" in r["stdout"] and "fatal" not in r["stderr"] and "dubious" not in r["stderr"], r
        r = sh(PORT, "cd /repos/proj && git show HEAD~1:hello.txt && git diff HEAD~1 --stat && git grep -n TODO && git blame -L1,1 hello.txt | cut -c1-12")
        assert "привет" in r["stdout"] and "hello.txt" in r["stdout"] and "TODO" in r["stdout"], r

        # оригинал изменить нельзя
        for command in ("echo x > /repos/proj/new.txt", "rm /repos/proj/hello.txt", "echo x >> /repos/proj/hello.txt",
                        "git -C /repos/proj commit --allow-empty -m x", "git -C /repos/proj checkout -b side",
                        "git -C /repos/proj reset --hard HEAD~1"):
            r = sh(PORT, command + "; echo CODE=$?")
            assert "CODE=0" not in r["stdout"], (command, r)
        git(repo, "status", "--short")
        assert subprocess.run(["git", "-C", str(repo), "log", "--oneline"], capture_output=True, text=True).stdout.count("\n") == 2
        assert (repo / "hello.txt").read_text(encoding="utf-8").endswith("ещё строка\n")
        assert not (repo / "new.txt").exists()

        # безопасное окружение git
        r = sh(PORT, "git config --get core.hooksPath; echo $GIT_PAGER $GIT_OPTIONAL_LOCKS; git config --global --list 2>&1 | head -2")
        assert "/dev/null" in r["stdout"] and "cat 0" in r["stdout"], r

        # правка через клон в скрытой папке: наружу уходит только патч
        r = sh(PORT, "git clone -q /repos/proj /work/.w/proj && cd /work/.w/proj && echo 'новая правка' >> notes.md && "
                     "git -c user.name=m -c user.email=m@m commit -qam 'правка' && git diff HEAD~1 > /work/proj.patch && "
                     "wc -l < /work/proj.patch")
        assert r["status"] == "ok", r
        names = [f["name"] for f in r["files"]]
        assert names == ["proj.patch"], (names, r.get("files_skipped"))
        assert not (repo / "notes.md").read_text(encoding="utf-8").endswith("правка\n")

        # без --repos-dir каталога нет
        r = sh(PORT + 1, "ls /repos 2>&1; echo CODE=$?")
        assert "No such file" in r["stdout"] or "cannot access" in r["stdout"], r

        # Python тоже видит репозиторий (read-only)
        r = call(PORT, {"code": "import os, subprocess\nprint(sorted(os.listdir('/repos')))\n"
                                "print(subprocess.run(['git','-C','/repos/proj','log','-1','--format=%s'],capture_output=True,text=True).stdout.strip())"})
        assert "proj" in r["stdout"] and "добавил строку" in r["stdout"], r
        print("ok")
    finally:
        for proc in (server, plain):
            proc.kill()
            proc.wait()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
