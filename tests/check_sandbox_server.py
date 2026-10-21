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


def call_auth(token, path="/health", payload=None, port=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 method="GET" if data is None else "POST")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def check_token():
    import tempfile
    token = "t" * 40
    # не-loopback без токена: сервер обязан отказаться стартовать
    refused = subprocess.run([sys.executable, str(SERVER), "--unsafe-local", "--host", "0.0.0.0", "--port", str(PORT + 2)],
                             capture_output=True, text=True, timeout=20)
    assert refused.returncode != 0 and "token" in refused.stderr.lower(), refused.stderr
    with tempfile.TemporaryDirectory() as tmp:
        tfile = Path(tmp) / "token"
        tfile.write_text(token + "\n", encoding="utf-8")
        short = Path(tmp) / "short"
        short.write_text("abc", encoding="utf-8")
        bad = subprocess.run([sys.executable, str(SERVER), "--unsafe-local", "--token-file", str(short), "--port", str(PORT + 2)],
                             capture_output=True, text=True, timeout=20)
        assert bad.returncode != 0, "короткий токен должен отвергаться"
        proc = subprocess.Popen([sys.executable, str(SERVER), "--unsafe-local", "--port", str(PORT + 1),
                                 "--token-file", str(tfile), "--timeout", "2"])
        try:
            for _ in range(100):
                try:
                    if call_auth(token, port=PORT + 1) == 200:
                        break
                except OSError:  # сервер ещё поднимается
                    pass
                time.sleep(0.1)
            assert call_auth(None, port=PORT + 1) == 401, "без токена должно быть 401"
            assert call_auth("x" * 40, port=PORT + 1) == 401, "чужой токен — 401"
            assert call_auth(None, "/run", {"code": "print(1)"}, PORT + 1) == 401, "код без токена не выполняется"
            assert call_auth(token, "/run", {"code": "print(1)"}, PORT + 1) == 200
        finally:
            proc.kill()


def check_network_modes():
    """Сеть контейнеру даётся только по режиму сервера и (в режиме on-request) по запросу клиента."""
    import argparse
    import importlib.util

    spec = importlib.util.spec_from_file_location("sandbox_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def runner(**kw):
        base = dict(concurrency=1, unsafe_local=True, network_name="dgx-sandbox-net",
                    allow_network=False, network_on_request=False)
        base.update(kw)
        return mod.Runner(argparse.Namespace(**base))

    off, always, on_request = runner(), runner(allow_network=True), runner(network_on_request=True)
    assert off.network_for(False) == "none" and off.network_for(True) == "none", "без флагов сети нет, даже по запросу"
    assert always.network_for(False) == "dgx-sandbox-net" and always.network_for(True) == "dgx-sandbox-net"
    assert on_request.network_for(False) == "none", "on-request без запроса — без сети"
    assert on_request.network_for(True) == "dgx-sandbox-net", "on-request с запросом — сеть"


def check_output_limits():
    """Вывод читается порциями и не копится в памяти сервера (раньше communicate() держал его целиком)."""
    import argparse
    import importlib.util
    import tracemalloc

    spec = importlib.util.spec_from_file_location("sandbox_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    runner = mod.Runner(argparse.Namespace(concurrency=2, unsafe_local=True, timeout=20.0))

    def child(code):
        return [sys.executable, "-I", "-c", code]

    # 8 МБ в stdout при лимите ответа 16 КБ: читаем всё, хранится только начало, память не растёт
    tracemalloc.start()
    res = runner._exec(child("import sys; sys.stdout.write('x' * 8388608)"), b"", 30,
                       keep_out=mod.MAX_OUTPUT_BYTES, keep_err=mod.MAX_OUTPUT_BYTES, kill_after=1 << 30)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(res.out) == mod.MAX_OUTPUT_BYTES and res.seen_out == 8388608 and not res.overflow, (len(res.out), res.seen_out)
    assert peak < 4 * 1024 * 1024, f"пик памяти {peak} байт: вывод копится"

    # большой stderr
    res = runner._exec(child("import sys; sys.stderr.write('e' * 3000000)"), b"", 30, kill_after=1 << 30)
    assert len(res.err) == mod.MAX_OUTPUT_BYTES and res.seen_err == 3000000 and len(res.out) == 0, (len(res.err), res.seen_err)

    # одновременно в оба потока: оба читаются, взаимной блокировки нет
    res = runner._exec(child("import sys\nfor _ in range(200):\n    sys.stdout.write('o' * 10000); sys.stderr.write('e' * 10000)"),
                       b"", 30, kill_after=1 << 30)
    assert res.seen_out == 2000000 and res.seen_err == 2000000 and res.returncode == 0, (res.seen_out, res.seen_err)

    # бесконечный вывод: процесс убивается по лимиту, зависаний нет
    started = time.monotonic()
    res = runner._exec(child("while True:\n    print('x' * 1000)"), b"", 30)
    assert res.overflow and not res.timed_out and time.monotonic() - started < 20, (res.overflow, res.timed_out)
    assert len(res.out) <= mod.MAX_OUTPUT_BYTES

    # молчащий бесконечный процесс: срабатывает таймаут
    res = runner._exec(child("import time\nwhile True: time.sleep(0.1)"), b"", 1.5)
    assert res.timed_out and not res.overflow

    # ввод читается параллельно: процесс, который сразу выводит много и не читает stdin, не вешает сервер
    res = runner._exec(child("import sys; sys.stdout.write('x' * 1000000)"), b"y" * 5000000, 30, kill_after=1 << 30)
    assert res.seen_out == 1000000


def check_files():
    """Файлы в песочнице: вход (в рабочий каталог), выход (новые и изменённые), безопасные имена и лимиты."""
    import base64
    b64 = lambda data: base64.b64encode(data).decode()
    unb64 = lambda text: base64.b64decode(text)

    # вход читается кодом; изменённый и новый файл возвращаются, нетронутый — нет
    code = ("print(open('data.csv', encoding='utf-8').read().strip())\n"
            "open('data.csv', 'a', encoding='utf-8').write('3,три\\n')\n"
            "open('report.txt', 'w', encoding='utf-8').write('готово')\n")
    status, r = call("/run", {"code": code, "files": [
        {"name": "data.csv", "b64": b64("a,b\n1,один\n2,два\n".encode())},
        {"name": "untouched.bin", "b64": b64(b"\x00\x01")}]})
    assert status == 200 and r["status"] == "ok" and "1,один" in r["stdout"], r
    assert "@@DGX-FILES" not in r["stdout"], r
    got = {f["name"]: unb64(f["b64"]) for f in r["files"]}
    assert set(got) == {"data.csv", "report.txt"}, got
    assert got["data.csv"].decode().replace("\r\n", "\n").endswith("3,три\n") and got["report.txt"].decode() == "готово", got
    assert r["files_skipped"] == []

    # путь с «..» не выходит из рабочего каталога; подкаталоги разрешены; скрытые файлы не возвращаются
    code = ("import os\nos.makedirs('out', exist_ok=True)\nopen('out/a.txt', 'w').write('1')\n"
            "open('.hidden', 'w').write('x')\nos.makedirs('.cache', exist_ok=True)\nopen('.cache/f', 'w').write('x')\n"
            "print(sorted(os.listdir('.')))")
    status, r = call("/run", {"code": code, "files": [{"name": "../../etc/in.txt", "b64": b64(b"z")}]})
    assert status == 200 and "etc" in r["stdout"], r
    names = sorted(f["name"] for f in r["files"])
    assert names == ["out/a.txt"], names

    # крупный выходной файл пропускается с пометкой, остальные доходят; вывод кода цел
    code = "open('big.bin', 'wb').write(b'x' * (17 * 1024 * 1024))\nopen('small.txt', 'w').write('ok')\nprint('done')"
    status, r = call("/run", {"code": code})
    assert r["stdout"].strip() == "done" and [f["name"] for f in r["files"]] == ["small.txt"], r
    assert [f["name"] for f in r["files_skipped"]] == ["big.bin"], r

    # ошибка кода: код возврата и stderr сохраняются, файлы, созданные до ошибки, возвращаются
    status, r = call("/run", {"code": "open('partial.txt', 'w').write('p')\nraise RuntimeError('x')"})
    assert r["status"] == "runtime_error" and "RuntimeError" in r["stderr"], r
    assert [f["name"] for f in r["files"]] == ["partial.txt"], r

    # поддельный маркер в выводе программы без нонса ничего не ломает
    status, r = call("/run", {"code": "print('\\n@@DGX-FILES:fake@@\\n{}')"})
    assert status == 200 and r["status"] == "ok" and "fake" in r["stdout"] and r["files"] == [], r

    # плохие входные файлы
    assert call("/run", {"code": "1", "files": "x"})[0] == 413
    assert call("/run", {"code": "1", "files": [{"name": "a", "b64": "!!"}]})[0] == 400
    assert call("/run", {"code": "1", "files": [{"name": "..", "b64": ""}]})[0] == 400
    assert call("/run", {"code": "1", "files": [{"name": "a%d" % i, "b64": ""} for i in range(9)]})[0] == 413
    big = b64(b"\0" * (8 * 1024 * 1024 + 512 * 1024))
    assert call("/run", {"code": "1", "files": [{"name": "a", "b64": big}, {"name": "b", "b64": big}]})[0] == 413

    # /fetch без сети отвечает 503, плохие адреса — 400
    assert call("/fetch", {"url": "https://example.com/"})[0] == 503
    assert call("/fetch", {"url": "file:///etc/passwd"})[0] == 400
    assert call("/fetch", {"url": "http://a b/"})[0] == 400
    assert call("/fetch", {})[0] == 400
    assert call("/image", {"url": "https://example.com/a.png"})[0] == 503
    assert call("/image", {"url": "ftp://example.com/a.png"})[0] == 400
    assert call("/image", {})[0] == 400


def main():
    check_token()
    check_network_modes()
    check_output_limits()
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
        assert status == 200 and r["stdout"].replace("\r\n", "\n") == "45\n" and r["status"] == "ok" and not r["truncated"], r
        status, r = call("/run", {"code": "raise ValueError('boom')"})
        assert r["exit_code"] == 1 and r["status"] == "runtime_error" and "ValueError: boom" in r["stderr"], r
        status, r = call("/run", {"code": "while True: pass"})
        assert r["timed_out"] and r["exit_code"] == -1 and r["status"] == "timeout", r
        status, r = call("/run", {"code": "print('x'*100000)"})
        assert "обрезан" in r["stdout"] and r["truncated"] and len(r["stdout"]) < 20000, r
        status, r = call("/run", {"code": "import sys; sys.stdout.write('x' * 8388608)"})
        assert status == 200 and r["truncated"] and r["status"] == "resource_limit" and len(r["stdout"]) < 20000, r
        status, r = call("/run", {"code": "import sys; sys.stderr.write('e' * 100000)"})
        assert r["truncated"] and r["status"] == "ok" and len(r["stderr"]) < 20000, r
        status, r = call("/run", {"code": "while True: print('x' * 1000)"})
        assert r["truncated"] and r["status"] in ("resource_limit", "timeout") and len(r["stdout"]) < 20000, r
        assert call("/run", {"code": ""})[0] == 400
        assert call("/run", {"nope": 1})[0] == 400
        assert call("/nope", {})[0] == 404
        check_files()
        try:
            import pypdf  # noqa: F401
            import reportlab  # noqa: F401
            have_pdf = True
        except ImportError:
            have_pdf = False
            print("пропущено: проверки PDF (на хосте нет pypdf/reportlab; в Docker-образе они есть)")
        if have_pdf:
            import base64
            status, r = call("/pdf/create", {"title": "Тест", "content": "# Привет\n\n- пункт **один**\n- пункт два"})
            assert status == 200 and r["pages"] == 1, r
            pdf = base64.b64decode(r["pdf_base64"])
            assert pdf.startswith(b"%PDF-")
            status, r = call("/pdf/extract", {"pdf_base64": base64.b64encode(pdf).decode()})
            assert status == 200 and "Привет" in r["text"] and "пункт два" in r["text"] and r["pages"] == 1 and r["chars"] > 10, r
            assert call("/pdf/extract", {"pdf_base64": base64.b64encode(b"%PDF-broken").decode()})[0] == 422
            assert call("/pdf/extract", {"pdf_base64": base64.b64encode(b"not pdf").decode()})[0] == 400
            assert call("/pdf/extract", {"pdf_base64": "!!!"})[0] == 400
            assert call("/pdf/create", {"title": "x", "content": ""})[0] == 400
        print("ok")
    finally:
        proc.kill()


if __name__ == "__main__":
    main()
