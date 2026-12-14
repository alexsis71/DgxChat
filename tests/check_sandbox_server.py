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
import tempfile as _tempfile
CACHE = _tempfile.mkdtemp(prefix="sbx-cache-")  # кэш файлов тестовых серверов, а не домашний каталог


def call(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data,
                                 method="GET" if data is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def put_file(sha, body, encoding=None, port=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port or PORT}/files/{sha}", data=body, method="PUT")
    if encoding:
        req.add_header("Content-Encoding", encoding)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def call_deflate(path, payload):
    """POST с Accept-Encoding: deflate: возвращает (статус, ответ, был ли ответ сжат)."""
    import zlib
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(payload).encode(), method="POST")
    req.add_header("Accept-Encoding", "deflate")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, packed = r.read(), r.headers.get("Content-Encoding") == "deflate"
            return r.status, json.loads(zlib.decompress(raw) if packed else raw), packed
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), False


def check_sessions():
    """Служебные файлы (имя с «_») живут на сервере в сессии диалога и клиенту не возвращаются."""
    sess = "7-1000"
    write = ("open('_cache_a.pkl','wb').write(b'cached-bytes')\n"
             "open('_helpers.py','w').write('VALUE = 42\\n')\n"
             "open('result.txt','w').write('visible')\n"
             "print('written')")
    status, r = call("/run", {"code": write, "session": sess})
    assert status == 200 and [f["name"] for f in r["files"]] == ["result.txt"], r

    # следующий запуск той же сессии видит служебные файлы, но не возвращает их, пока они не менялись
    read = ("import _helpers\nprint(_helpers.VALUE, open('_cache_a.pkl','rb').read())")
    status, r = call("/run", {"code": read, "session": sess})
    assert status == 200 and "42 b'cached-bytes'" in r["stdout"] and r["files"] == [], r

    # изменение служебного файла остаётся на сервере
    status, r = call("/run", {"code": "open('_cache_a.pkl','ab').write(b'+more')", "session": sess})
    assert status == 200 and r["files"] == [], r
    status, r = call("/run", {"code": "print(open('_cache_a.pkl','rb').read())", "session": sess})
    assert "cached-bytes+more" in r["stdout"], r

    # другая сессия и запрос без сессии их не видят
    status, r = call("/run", {"code": "import os; print(sorted(f for f in os.listdir('.') if f.startswith('_')))",
                              "session": "8-1000"})
    assert status == 200 and r["stdout"].strip() == "[]", r
    status, r = call("/run", {"code": "import os; print(sorted(f for f in os.listdir('.') if f.startswith('_')))"})
    assert r["stdout"].strip() == "[]", r

    # без сессии служебные файлы возвращаются как обычные (клиент без сессии ничего не теряет)
    status, r = call("/run", {"code": "open('_x.txt','w').write('x')"})
    assert [f["name"] for f in r["files"]] == ["_x.txt"], r

    # удаление кодом убирает файл и из сессии
    status, r = call("/run", {"code": "import os; os.remove('_helpers.py')", "session": sess})
    assert status == 200, r
    status, r = call("/run", {"code": "import os; print(sorted(f for f in os.listdir('.') if f.startswith('_')))",
                              "session": sess})
    assert r["stdout"].strip() == "['_cache_a.pkl']", r

    # папка «_…» целиком служебная: файлы внутри живут между запусками, клиенту не отдаются, удаление кодом доходит до сервера
    sess5 = "77-7777"
    status, r = call("/run", {"code": "import os; os.makedirs('_tiles/z15', exist_ok=True); "
                                      "open('_tiles/z15/1_2.png','wb').write(b'tile'); open('map.png','w').write('shown')",
                              "session": sess5})
    assert status == 200 and [f["name"] for f in r["files"]] == ["map.png"], r
    status, r = call("/run", {"code": "print(open('_tiles/z15/1_2.png','rb').read())", "session": sess5})
    assert status == 200 and "b'tile'" in r["stdout"] and r["files"] == [], r
    status, r = call("/run", {"code": "open('_tiles/z15/3_4.png','wb').write(b'more')", "session": sess5})
    status, r = call("/run", {"code": "import os; print(sorted(os.listdir('_tiles/z15')))", "session": sess5})
    assert "['1_2.png', '3_4.png']" in r["stdout"], r
    status, r = call("/run", {"code": "import shutil; shutil.rmtree('_tiles')", "session": sess5})
    status, r = call("/run", {"code": "import os; print(os.path.exists('_tiles'))", "session": sess5})
    assert r["stdout"].strip() == "False", r
    # скрытая папка — временная: между запусками не живёт
    call("/run", {"code": "import os; os.makedirs('.tmp'); open('.tmp/a','w').write('x'); open('_k','w').write('k')", "session": sess5})
    status, r = call("/run", {"code": "import os; print(os.path.exists('.tmp/a'))", "session": sess5})
    assert r["stdout"].strip() == "False", r
    # Скрытые подпапки/файлы внутри служебного корня сохраняются; клиенту не выдаются.
    status, r = call("/run", {"code": "import os; os.makedirs('_cache/.meta'); open('_cache/.meta/state.json','w').write('s'); "
                                      "open('_cache/.state','w').write('hidden'); "
                                      "open('_cache/normal.txt','w').write('n')", "session": sess5})
    assert status == 200 and r["files"] == [], r
    status, r = call("/run", {"code": "import os; print(sorted(os.listdir('_cache')))", "session": sess5})
    assert "['.meta', '.state', 'normal.txt']" in r["stdout"] and r["files"] == [], r
    status, r = call("/run", {"code": "print(open('_cache/.meta/state.json').read(), open('_cache/.state').read()); "
                                      "open('_cache/.meta/state.json','w').write('updated')", "session": sess5})
    assert status == 200 and r["stdout"].strip() == "s hidden" and r["files"] == [], r
    status, r = call("/run", {"code": "print(open('_cache/.meta/state.json').read())", "session": sess5})
    assert r["stdout"].strip() == "updated" and r["files"] == [], r
    status, r = call("/run", {"code": "import os; print(os.path.exists('_cache/.meta/state.json'))", "session": "88-8888"})
    assert r["stdout"].strip() == "False", r
    # без сессии файлы папки «_…» возвращаются как обычные
    status, r = call("/run", {"code": "import os; os.makedirs('_d'); open('_d/x.txt','w').write('x')"})
    assert [f["name"] for f in r["files"]] == ["_d/x.txt"], r

    # обход каталога ограничен 300 файлами, но служебные файлы от этого не теряются
    sess2 = "9-2000"
    call("/run", {"code": "open('_helpers.py','w').write('X = 1\\n')", "session": sess2})
    status, r = call("/run", {"code": "for i in range(350): open('f%d.txt' % i, 'w').write('x')", "session": sess2})
    assert status == 200, r
    status, r = call("/run", {"code": "import _helpers; print(_helpers.X)", "session": sess2})
    assert r["stdout"].strip() == "1", r

    # лимит служебных файлов считается по всему набору сессии, а не по изменениям одного запуска
    sess3 = "10-3000"
    chunk = "open('%s','wb').write(b'0' * (12 * 1024 * 1024))"
    for name in ("_a.bin", "_b.bin", "_c.bin"):
        call("/run", {"code": chunk % name, "session": sess3})
    status, r = call("/run", {"code": "import os; print(sorted(f for f in os.listdir('.') if f.startswith('_')))",
                              "session": sess3})
    assert r["stdout"].strip() == "['_a.bin', '_b.bin']", r
    status, r = call("/run", {"code": chunk % "_c.bin", "session": sess3})
    assert any(f["name"] == "_c.bin" for f in r["files_skipped"]), r

    # перекрывающиеся запросы одной сессии идут по очереди и не теряют файлы друг друга
    import threading
    sess4 = "11-4000"
    results = {}

    def slow():
        results["slow"] = call("/run", {"code": "import time; time.sleep(1.5)", "session": sess4})

    thread = threading.Thread(target=slow)
    thread.start()
    time.sleep(0.4)
    call("/run", {"code": "open('_late.py','w').write('V = 7\\n')", "session": sess4})
    thread.join()
    status, r = call("/run", {"code": "import _late; print(_late.V)", "session": sess4})
    assert r["stdout"].strip() == "7", r

    # плохой ключ сессии
    for bad in ("../x", "7", "a-b", 5, ""):
        assert call("/run", {"code": "1", "session": bad})[0] == 400, bad

    # вытеснение: сессия старше срока жизни удаляется
    import importlib.util
    import os
    import tempfile
    spec = importlib.util.spec_from_file_location("sandbox_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with tempfile.TemporaryDirectory() as tmp:
        store = mod.SessionStore(tmp, max_bytes=10**9, ttl=3600)
        store.apply("1-1", [{"name": "_a", "b64": "AA=="}], ["_a"])
        store.apply("2-2", [{"name": "_b", "b64": "AA=="}], ["_b"])
        old = time.time() - 7200
        os.utime(os.path.join(tmp, "1-1"), (old, old))
        store.evict()
        assert not os.path.exists(os.path.join(tmp, "1-1")) and os.path.exists(os.path.join(tmp, "2-2"))

    import argparse
    import threading
    # занятая сессия: ожидание ограничено, вместо долгого ожидания запрос получает busy
    busy_args = argparse.Namespace(concurrency=2, unsafe_local=True, timeout=5.0, cache_dir=CACHE, cache_max_gb=1.0,
                                   session_wait=0.2, allow_network=False, network_on_request=False,
                                   network_name="dgx-sandbox-net")
    busy_runner = mod.Runner(busy_args)
    holder = threading.Thread(target=lambda: busy_runner.run("import time; time.sleep(1.5)", session="12-5000"))
    holder.start()
    time.sleep(0.4)
    waited = time.monotonic()
    answer = busy_runner.run("print(1)", session="12-5000")
    assert answer == {"error": "busy"} and time.monotonic() - waited < 1.0, answer
    holder.join()
    answer = busy_runner.run("print(2)", session="12-5000")
    assert answer["stdout"].strip() == "2", answer


def check_shell():
    """run_bash: команда выполняется bash в том же рабочем каталоге; stdin закрыт, код выхода передаётся."""
    import shutil
    if not shutil.which("bash"):
        print("пропущено: проверки bash (на хосте нет bash)")
        return
    status, r = call("/run", {"code": "echo hi; echo err >&2; exit 3", "shell": True})
    assert status == 200 and r["stdout"].strip() == "hi" and "err" in r["stderr"] and r["exit_code"] == 3, r
    # файлы диалога видны команде, созданное возвращается
    import base64
    data = base64.b64encode(b"a,b\n1,2\n3,4\n").decode()
    status, r = call("/run", {"code": "wc -l < t.csv > lines.txt; cat lines.txt", "shell": True,
                              "files": [{"name": "t.csv", "b64": data}]})
    assert status == 200 and r["stdout"].strip() == "3" and [f["name"] for f in r["files"]] == ["lines.txt"], r
    # временные файлы доступны (patch, mktemp) и в результат не попадают (в Git Bash на Windows путь TMPDIR другой)
    if sys.platform != "win32":
        status, r = call("/run", {"code": "t=$(mktemp) && echo x > \"$t\" && echo ok; case \"$TMPDIR\" in */.tmp) echo tmp;; esac",
                                  "shell": True})
        assert status == 200 and r["stdout"].split() == ["ok", "tmp"] and r["files"] == [], r
    # stdin закрыт: чтение не зависает
    status, r = call("/run", {"code": "cat; echo done", "shell": True})
    assert status == 200 and r["stdout"].strip() == "done", r
    # просьба о времени: по умолчанию 20 с (в тестах короче), запрос может увеличить лимит, но не выше MAX_RUN_TIMEOUT
    status, r = call("/run", {"code": "sleep 3; echo ok", "shell": True, "timeout": 10})
    assert status == 200 and r["stdout"].strip() == "ok" and not r["timed_out"], r
    for bad in ("5", True, 0, -3):
        assert call("/run", {"code": "echo 1", "shell": True, "timeout": bad})[0] == 400, bad
    # без shell то же самое выполняется как Python и падает синтаксической ошибкой
    status, r = call("/run", {"code": "echo hi"})
    assert status == 200 and r["status"] != "ok", r


def check_screenshot_events():
    """Ожидание загрузки страницы принимает только load своего документа (сессия, кадр, loaderId навигации)."""
    import importlib.util
    worker = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "worker"
    sys.path.insert(0, str(worker))
    try:
        spec = importlib.util.spec_from_file_location("screenshot_url", worker / "screenshot_url.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except ImportError as error:
        print("пропущено: проверки событий снимка (нет зависимостей воркера: %s)" % error)
        return
    finally:
        sys.path.remove(str(worker))

    def load(session="S1", frame="F1", loader="L1", name="load"):
        return {"method": "Page.lifecycleEvent", "sessionId": session,
                "params": {"name": name, "frameId": frame, "loaderId": loader}}

    ok = mod.is_load_of
    assert ok(load(), "S1", "F1", "L1")
    assert not ok(load(loader="L0"), "S1", "F1", "L1"), "старый load от about:blank"
    assert not ok(load(frame="F2"), "S1", "F1", "L1"), "load вложенного iframe"
    assert not ok(load(session="S2"), "S1", "F1", "L1"), "событие другой сессии"
    assert ok(load(name="networkAlmostIdle"), "S1", "F1", "L1"), "сеть почти затихла: страницу можно снимать"
    assert not ok(load(name="networkAlmostIdle", loader="L0"), "S1", "F1", "L1"), "затихание сети старого документа"
    assert not ok(load(name="DOMContentLoaded"), "S1", "F1", "L1"), "ещё не загружено"
    assert not ok(load(name="firstPaint"), "S1", "F1", "L1"), "ещё не загружено"
    assert not ok(load(name="firstContentfulPaint"), "S1", "F1", "L1"), "первая отрисовка — ещё не конец загрузки"
    assert ok(load(name="firstContentfulPaint"), "S1", "F1", "L1", names=("firstContentfulPaint",))
    assert not ok(load(name="firstContentfulPaint", loader="L0"), "S1", "F1", "L1", names=("firstContentfulPaint",))
    assert not ok({"method": "Page.loadEventFired", "sessionId": "S1", "params": {}}, "S1", "F1", "L1")
    assert ok(load(loader="X"), "S1", "F1", None), "навигация внутри документа без loaderId"
    # wait_event пропускает посторонние события и ловит нужное
    cdp = mod.Cdp.__new__(mod.Cdp)
    cdp.events = mod.queue.Queue()
    for event in (load(loader="L0"), load(frame="F2"), load(session="S2"), load()):
        cdp.events.put(event)
    assert cdp.wait_event(lambda e: ok(e, "S1", "F1", "L1"), 1.0)
    # без нужного события ожидание кончается по таймауту, а не от постороннего
    for event in (load(loader="L0"), load(frame="F2")):
        cdp.events.put(event)
    started = time.monotonic()
    assert not cdp.wait_event(lambda e: ok(e, "S1", "F1", "L1"), 0.3)
    assert time.monotonic() - started >= 0.25


def check_cache():
    """Кэш файлов: загрузка по хешу (в том числе сжатая), запуск по ссылкам, 412 с недостающими, вытеснение."""
    import hashlib
    import zlib
    data = ("a,b\n" + "1,один\n" * 5000).encode()
    sha = hashlib.sha256(data).hexdigest()
    ref = {"name": "table.csv", "sha256": sha, "size": len(data)}
    code = "print(len(open('table.csv', encoding='utf-8').read()))"

    # файла нет в кэше: 412 и список недостающих хешей, код не запускался
    status, r = call("/run", {"code": code, "files": [ref]})
    assert status == 412 and r["missing"] == [sha], (status, r)

    # хеш не совпадает с телом, битое сжатие, чужой путь и лишний размер
    assert put_file(sha, b"other")[0] == 400
    assert put_file(sha, b"not zlib", encoding="deflate")[0] == 400
    assert put_file("zz" * 32, data)[0] == 404
    assert put_file(sha, b"x" * (100 * 1024 * 1024 + 1))[0] == 413

    # сжатая загрузка (zlib): ужимается и распаковывается на сервере
    packed = zlib.compress(data, 1)
    assert len(packed) < len(data) // 10
    status, r = put_file(sha, packed, encoding="deflate")
    assert status == 200 and r["size"] == len(data), (status, r)

    # теперь запуск по ссылке работает и видит файл
    status, r = call("/run", {"code": code, "files": [ref]})
    assert status == 200 and r["stdout"].strip() == str(len(data.decode())), (status, r)
    # то же с неверным размером в ссылке считается отсутствующим файлом
    status, r = call("/run", {"code": code, "files": [dict(ref, size=len(data) + 1)]})
    assert status == 412, (status, r)
    # плохие ссылки
    assert call("/run", {"code": code, "files": [{"name": "a", "sha256": "xyz", "size": 1}]})[0] == 400
    assert call("/run", {"code": code, "files": [{"name": "a", "sha256": sha}]})[0] == 400
    assert call("/run", {"code": code, "files": [dict(ref, size=100 * 1024 * 1024 + 1)]})[0] == 400

    # крупный ответ сжимается, если клиент принимает deflate; без заголовка приходит как раньше
    big = "open('out.csv','w').write('x,y\\n' + '1,2\\n' * 100000)"
    status, r, packed_reply = call_deflate("/run", {"code": big})
    assert status == 200 and packed_reply and r["files"][0]["name"] == "out.csv", (status, packed_reply)
    status, r = call("/run", {"code": big})
    assert status == 200 and r["files"][0]["name"] == "out.csv"

    # вытеснение: сначала старые файлы, лимит размера и срок жизни
    import importlib.util
    spec = importlib.util.spec_from_file_location("sandbox_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    import os
    import tempfile
    import time
    with tempfile.TemporaryDirectory() as tmp:
        cache = mod.FileCache(tmp, max_bytes=250, ttl=3600)
        hashes = []
        for i in range(4):
            blob = bytes([i]) * 100
            h = hashlib.sha256(blob).hexdigest()
            cache.store(h, blob)
            os.utime(cache.path(h), (time.time() - 100 + i, time.time() - 100 + i))
            hashes.append(h)
        cache.evict()
        assert not cache.has(hashes[0]) and not cache.has(hashes[1]) and cache.has(hashes[3]), "самые старые уходят первыми"
        os.utime(cache.path(hashes[3]), (time.time() - 7200, time.time() - 7200))
        cache.evict()
        assert not cache.has(hashes[3]), "старше срока жизни удаляется"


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
    refused = subprocess.run([sys.executable, str(SERVER), "--unsafe-local", "--cache-dir", CACHE, "--host", "0.0.0.0", "--port", str(PORT + 2)],
                             capture_output=True, text=True, timeout=20)
    assert refused.returncode != 0 and "token" in refused.stderr.lower(), refused.stderr
    with tempfile.TemporaryDirectory() as tmp:
        tfile = Path(tmp) / "token"
        tfile.write_text(token + "\n", encoding="utf-8")
        short = Path(tmp) / "short"
        short.write_text("abc", encoding="utf-8")
        bad = subprocess.run([sys.executable, str(SERVER), "--unsafe-local", "--cache-dir", CACHE, "--token-file", str(short), "--port", str(PORT + 2)],
                             capture_output=True, text=True, timeout=20)
        assert bad.returncode != 0, "короткий токен должен отвергаться"
        proc = subprocess.Popen([sys.executable, str(SERVER), "--unsafe-local", "--cache-dir", CACHE, "--port", str(PORT + 1),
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
                    allow_network=False, network_on_request=False, cache_dir=CACHE, cache_max_gb=1.0)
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
    runner = mod.Runner(argparse.Namespace(concurrency=2, unsafe_local=True, timeout=20.0, cache_dir=CACHE,
                                           cache_max_gb=1.0))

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
    code = "open('big.bin', 'wb').truncate(100 * 1024 * 1024 + 1)\nopen('small.txt', 'w').write('ok')\nprint('done')"
    status, r = call("/run", {"code": code})
    assert r["stdout"].strip() == "done" and [f["name"] for f in r["files"]] == ["small.txt"], r
    assert [f["name"] for f in r["files_skipped"]] == ["big.bin"], r

    # Размер результата выше прежней границы 16 МиБ проходит через API.
    size = 17 * 1024 * 1024
    status, r = call("/run", {"code": "open('result.bin', 'wb').truncate(%d)" % size})
    assert status == 200 and r["status"] == "ok"
    assert [(f["name"], f["size"]) for f in r["files"]] == [("result.bin", size)]
    assert len(base64.b64decode(r["files"][0]["b64"])) == size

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
    assert call("/run", {"code": "1", "files": [{"name": "a%d" % i, "b64": ""} for i in range(65)]})[0] == 413
    # суммарный размер ссылок на кэш: три файла по 100 МиБ больше 200 МиБ на запуск
    refs = [{"name": n, "sha256": ("%d" % k) * 64, "size": 100 * 1024 * 1024} for k, n in enumerate("abc")]
    assert call("/run", {"code": "1", "files": refs})[0] == 413

    # /fetch без сети отвечает 503, плохие адреса — 400
    assert call("/fetch", {"url": "https://example.com/"})[0] == 503
    assert call("/fetch", {"url": "file:///etc/passwd"})[0] == 400
    # снимок страницы: те же проверки адреса и сети, что у /fetch
    assert call("/screenshot", {"url": "https://example.com/"})[0] == 503
    assert call("/screenshot", {"url": "file:///etc/passwd"})[0] == 400
    assert call("/fetch", {"url": "http://a b/"})[0] == 400
    assert call("/fetch", {})[0] == 400
    assert call("/image", {"url": "https://example.com/a.png"})[0] == 503
    assert call("/image", {"url": "ftp://example.com/a.png"})[0] == 400
    assert call("/image", {})[0] == 400


def main():
    check_token()
    check_network_modes()
    check_output_limits()
    proc = subprocess.Popen([sys.executable, str(SERVER), "--unsafe-local", "--cache-dir", CACHE, "--port", str(PORT),
                             "--timeout", "2"])
    try:
        for _ in range(50):
            try:
                call("/health")
                break
            except OSError:
                time.sleep(0.1)
        assert call('/health')[1]['pip'] is False
        assert call('/health')[1]['tmpfs_mb'] == 512
        assert call('/shared/pip/plan', {'session': 's1-0', 'packages': ['demo==1']})[0] == 403
        assert call('/run', {'code': 'print(1)', 'pip': ['demo==1']})[0] == 400
        assert 'reserved' in call('/run', {'code': 'print(1)', 'files': [
            {'name': '_site/evil.py', 'b64': 'eA=='}]})[1]['error']
        status, r = call("/run", {"code": "print(sum(range(10)))"})
        assert status == 200 and r["stdout"].replace("\r\n", "\n") == "45\n" and r["status"] == "ok" and not r["truncated"], r
        status, r = call('/run', {'code': "import tempfile, os\n"
            "print(os.path.samefile(tempfile.gettempdir(), os.path.join(os.getcwd(), '.tmp')))\n"
            "open(os.path.join(tempfile.gettempdir(), 'scratch'), 'w').write('private temporary data')"})
        assert status == 200 and r['stdout'].strip() == 'True' and not r['files'], r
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
        check_cache()
        check_sessions()
        check_shell()
        check_screenshot_events()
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
