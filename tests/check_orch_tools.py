#!/usr/bin/env python3
"""Проверки инструментов оркестратора (tools/sandbox/orch_tools.py): поиск, чтение страниц, картинки страниц, код и PDF
на подмене модели, поиска и песочницы. Docker и GPU не нужны.

Запуск: python tests/check_orch_tools.py
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools", "sandbox"))
import orch_tools  # noqa: E402
import orchestrator  # noqa: E402
import shared_chats  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 40 + b"\xff\xd9"
JPEG_B64 = base64.b64encode(JPEG).decode()
STATE = {"requests": [], "script": []}


def sse(handler, chunk):
    handler.wfile.write(b"data: " + (chunk if isinstance(chunk, bytes) else json.dumps(chunk).encode()) + b"\n\n")
    handler.wfile.flush()


class ScriptedLlm(BaseHTTPRequestHandler):
    """Отвечает по сценарию STATE["script"]: ("text", "...") или ("calls", [(имя, аргументы), ...]); без сценария — текст.
    Если сценарий «loop», на каждый запрос с инструментами отвечает вызовом поиска."""
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "fake-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["requests"].append(request)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        script = STATE["script"]
        if script and script[0] == "loop":
            turn = ("calls", [("web_search", {"query": "again %d" % len(STATE["requests"])})]) if request.get("tools") else ("text", "end")
        else:
            turn = script.pop(0) if script else ("text", "ok")
        if turn[0] == "calls":
            for index, (name, args) in enumerate(turn[1]):
                sse(self, {"choices": [{"index": 0, "delta": {"tool_calls": [
                    {"index": index, "id": "c%d" % index, "function": {"name": name, "arguments": json.dumps(args)}}]},
                    "finish_reason": None}]})
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
        else:
            sse(self, {"choices": [{"index": 0, "delta": {"content": turn[1]}, "finish_reason": None}]})
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        sse(self, b"[DONE]")


class FakeSearx:
    def __init__(self):
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        if query == "boom":
            raise orchestrator.LlmError("поиск лежит")
        return [{"title": "Первая", "url": "https://a.example/1", "snippet": "про " + query},
                {"title": "Вторая", "url": "https://b.example/2", "snippet": "ещё"}]


class FakeBackend:
    def __init__(self):
        self.runs = []
        self.fetches = []
        self.network_ok = True
        self.fetch_ok = True

    def can_fetch(self):
        return self.fetch_ok

    def can_network(self):
        return self.network_ok

    def run(self, code, network, files, session, shell, timeout):
        self.runs.append({"code": code, "network": network, "files": [dict(f) for f in files], "session": session,
                          "shell": shell, "timeout": timeout})
        if "BUSY" in code:
            return {"error": "busy"}
        out = {"status": "ok", "stdout": "42\n", "stderr": "", "exit_code": 0, "timed_out": False, "network": network,
               "truncated": False, "files": [], "files_skipped": [], "duration_ms": 12}
        if "WRITE" in code:
            out["files"] = [{"name": "out.csv", "size": 4, "b64": base64.b64encode(b"a,b\n").decode()}]
        return out

    def fetch(self, url):
        self.fetches.append(url)
        if "bad" in url:
            return {"error": "нет страницы"}
        return {"url": url, "title": "Страница", "text": "Текст страницы", "truncated": False,
                "images": [{"url": "https://a.example/pic.jpg", "alt": "картинка"}]}

    def image(self, url):
        return {"url": url, "name": "pic.jpg", "mime": "image/jpeg", "width": 10, "height": 20, "b64": JPEG_B64, "vision_b64": JPEG_B64}

    def screenshot(self, url, part):
        return {"url": url, "name": "shot%d.png" % part, "mime": "image/png", "width": 1280, "height": 1600, "b64": JPEG_B64,
                "vision_b64": "", "part": part, "parts": 3, "page_height": 4000}

    def pdf(self, title, content):
        return {"pdf_base64": base64.b64encode(b"%PDF-1.4 fake").decode(), "pages": 1}


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


def collect(job, timeout=30):
    events, after = [], 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        reply = job.poll(after, 1.0)
        events.extend(reply["events"])
        after = reply["next"]
        if reply["done"]:
            return events
    raise AssertionError("job did not finish: %r" % events[-3:])


def tool_texts(request):
    return [m["content"] for m in request["messages"] if m["role"] == "tool"]


def main():
    llm, llm_url = serve(ScriptedLlm)
    tmp = tempfile.mkdtemp(prefix="orch-tools-")
    try:
        store = shared_chats.SharedStore(tmp)
        searx, backend = FakeSearx(), FakeBackend()
        orch = orchestrator.Orchestrator(store, llm_url, system_prompt="SYS", toolbox=orch_tools.ToolBox(store, backend, searx))
        chat = store.create_chat("t")["id"]

        def ask(text, script, **extra):
            STATE["script"] = list(script) if script != "loop" else ["loop"]
            before = len(STATE["requests"])
            job = orch.get(orch.start(dict({"chat_id": chat, "text": text}, **extra))["job_id"])
            events = collect(job)
            return events, STATE["requests"][before:]

        def rows():
            return store.messages(chat)["messages"]

        # --- состав инструментов и подсказки в системном сообщении
        events, requests = ask("hi", [("text", "привет")])
        names = [t["function"]["name"] for t in requests[0]["tools"]]
        for name in ("web_search", "fetch_url", "show_image", "screenshot_url", "run_python", "run_bash", "create_pdf", "save_skill"):
            assert name in names, (name, names)
        system = requests[0]["messages"][0]["content"]
        assert "web_search" in system and "run_python" in system and "SYS" in system, system[:300]

        # --- поиск и чтение страницы: источники в событии и в сохранённом ответе, лимит поисков
        events, requests = ask("что нового", [
            ("calls", [("web_search", {"query": "новости"})]),
            ("calls", [("fetch_url", {"url": "https://c.example/p"}), ("web_search", {"query": "второй"})]),
            ("calls", [("web_search", {"query": "третий"})]),
            ("text", "Итог")])
        assert events[-1]["state"] == "complete" and searx.queries[-3:] == ["новости", "второй"], searx.queries
        assert backend.fetches == ["https://c.example/p"]
        assert [e["text"] for e in events if e["t"] == "status"] == [
            "Ищу: новости", "Читаю страницу: https://c.example/p", "Ищу: второй"], events
        last_tools = tool_texts(requests[-1])
        assert "1. Первая\nhttps://a.example/1\nпро новости" in last_tools[0]
        assert "Страница: https://c.example/p" in last_tools[1] and "show_image с адресом" in last_tools[1]
        assert "Лимит поисковых запросов исчерпан" in last_tools[3]
        sources = [e for e in events if e["t"] == "sources"][0]["items"]
        assert [s["url"] for s in sources] == ["https://a.example/1", "https://b.example/2", "https://c.example/p"], sources
        saved = rows()[-1]["content"]
        assert saved.startswith("Итог\n\nИсточники:\n[1] Первая — https://a.example/1\n"), saved
        assert events[-1]["text"] == saved, "итог события done совпадает с сохранённым ответом"
        # источники прежнего ответа не повторяются модели
        events, requests = ask("а ещё?", [("text", "ok")])
        history = [m["content"] for m in requests[0]["messages"] if m["role"] == "assistant"]
        assert history[-1] == "Итог", history

        # --- ошибки поиска и чтения страницы уходят модели текстом
        events, requests = ask("сбой", [("calls", [("web_search", {"query": "boom"}), ("fetch_url", {"url": "https://bad.example"}),
                                                   ("fetch_url", {"url": ""})]), ("text", "не вышло")])
        texts = tool_texts(requests[-1])
        assert texts[0] == "Ошибка поиска: поиск лежит" and texts[1] == "Ошибка чтения страницы: нет страницы", texts
        assert texts[2] == "Не указан адрес страницы."
        assert rows()[-1]["content"] == "не вышло", "без найденного источников нет"

        # --- код: блок кода в ответе, файл привязан к ответу, следующий запуск видит файл, бюджет запусков
        events, requests = ask("посчитай", [
            ("calls", [("run_python", {"code": "print(42) # WRITE"})]),
            ("calls", [("run_bash", {"command": "cat out.csv"})]),
            ("text", "Готово")])
        assert events[-1]["state"] == "complete"
        reply = rows()[-1]
        assert "```\nprint(42) # WRITE\n```" in reply["content"] and "Результат:\n```\n42\n```" in reply["content"], reply["content"]
        assert "```bash\ncat out.csv\n```" in reply["content"] and reply["content"].endswith("Готово")
        assert [f["name"] for f in reply["files"]] == ["out.csv"], reply
        assert backend.runs[-2]["files"] == [] and backend.runs[-1]["shell"] is True
        assert [f["name"] for f in backend.runs[-1]["files"]] == ["out.csv"], "второй запуск видит файл первого"
        assert backend.runs[-1]["session"] == "s%d-0" % chat
        first_tool = tool_texts(requests[1])[0]
        assert "Статус: ok, код возврата: 0" in first_tool and "- out.csv (4 Б)" in first_tool and "Запуск кода 1 из 12" in first_tool, first_tool
        assert [e["name"] for e in events if e["t"] == "file"] == ["out.csv"]
        # следующий вопрос: файл диалога лежит в рабочем каталоге с самого начала
        events, requests = ask("ещё", [("calls", [("run_python", {"code": "print(1)"})]), ("text", "ok")])
        assert [f["name"] for f in backend.runs[-1]["files"]] == ["out.csv"]
        assert "out.csv (4 Б)" in requests[0]["messages"][0]["content"], "модель знает файлы рабочего каталога"

        # --- интернет коду: только если клиент разрешил
        runs_before = len(backend.runs)
        events, requests = ask("сеть", [("calls", [("run_python", {"code": "print(1)", "network": True})]), ("text", "ok")])
        assert "не разрешил коду доступ в интернет" in tool_texts(requests[-1])[0] and len(backend.runs) == runs_before
        events, requests = ask("сеть", [("calls", [("run_python", {"code": "print(1)", "network": True, "timeout": 500})]), ("text", "ok")],
                               network=True)
        assert len(backend.runs) == runs_before + 1 and backend.runs[-1]["network"] is True and backend.runs[-1]["timeout"] == 60.0
        assert "Код выполнялся с доступом в интернет" in tool_texts(requests[-1])[0]
        backend.network_ok = False
        runs_before = len(backend.runs)
        events, requests = ask("сеть", [("calls", [("run_python", {"code": "x", "network": True})]), ("text", "ok")], network=True)
        assert len(backend.runs) == runs_before, "сервер не даёт сеть — код не запускается"
        backend.network_ok = True
        # занятая песочница и пустой код
        events, requests = ask("занято", [("calls", [("run_python", {"code": "BUSY"}), ("run_python", {"code": "  "})]), ("text", "ok")])
        texts = tool_texts(requests[-1])
        assert texts[0].startswith("Песочница занята") and texts[1] == "Не указан код.", texts
        # лимит запусков кода
        events, requests = ask("много", [("calls", [("run_python", {"code": "print(%d)" % i}) for i in range(14)]), ("text", "ok")])
        texts = tool_texts(requests[-1])
        assert texts[11].startswith("Статус: ok") and "Запуск кода 12 из 12" in texts[11], texts[11]
        assert texts[12].startswith("Лимит запусков кода исчерпан") and "Запуск кода" not in texts[13]

        # --- картинка и снимок страницы: файл в диалоге, модель получает картинку после всех ответов круга
        events, requests = ask("покажи", [("calls", [("show_image", {"url": "https://a.example/pic.jpg"}),
                                                     ("screenshot_url", {"url": "https://a.example/", "part": 2})]),
                                          ("text", "Вот")])
        messages = requests[-1]["messages"]
        tail = [m["role"] for m in messages[-4:]]
        assert tail == ["assistant", "tool", "tool", "user"], tail
        assert isinstance(messages[-1]["content"], list) and messages[-1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert "часть 2 из 3" in tool_texts(requests[-1])[1] and "part=3" in tool_texts(requests[-1])[1]
        assert sorted(f["name"] for f in rows()[-1]["files"]) == ["pic.jpg", "shot2.png"], rows()[-1]
        # лимит картинок
        events, requests = ask("много картинок", [("calls", [("show_image", {"url": "https://a.example/%d.jpg" % i}) for i in range(5)]),
                                                  ("text", "ok")])
        assert tool_texts(requests[-1])[4].startswith("Лимит показанных картинок исчерпан")

        # --- PDF: файл ответа, второй вызов не создаёт второй документ
        events, requests = ask("в pdf", [("calls", [("create_pdf", {"title": "Мой отчёт 1", "content": "# Привет"}),
                                                    ("create_pdf", {"title": "Ещё", "content": "x"})]), ("text", "PDF готов")])
        assert rows()[-1]["file_name"] == "Мой_отчёт_1.pdf" and base64.b64decode(rows()[-1]["file_base64"]).startswith(b"%PDF"), rows()[-1]
        texts = tool_texts(requests[-1])
        assert "создан и показан" in texts[0] and texts[1].startswith("PDF уже создан")

        # --- файл пользователя в вопросе: попадает в рабочий каталог
        attached = store.put_file(chat, "data.txt", b"hello")
        events, requests = ask("прочитай файл", [("calls", [("run_python", {"code": "print(open('data.txt').read())"})]), ("text", "ok")],
                               files=[attached["id"]])
        assert any(f["name"] == "data.txt" for f in backend.runs[-1]["files"]), backend.runs[-1]["files"]
        user_row = [r for r in rows() if r["role"] == 1][-1]
        assert [f["name"] for f in user_row["files"]] == ["data.txt"] and user_row["content"] == "прочитай файл"
        events, requests = ask("", [("text", "вижу")], files=[store.put_file(chat, "b.txt", b"b")["id"]])
        assert [r for r in rows() if r["role"] == 1][-1]["content"] == "Посмотри приложенные файлы."

        # --- группы инструментов: выключенные не объявляются и не выполняются
        events, requests = ask("без инструментов", [("calls", [("run_python", {"code": "print(1)"})]), ("text", "ok")], tools=["pdf"])
        names = [t["function"]["name"] for t in requests[0]["tools"]]
        assert "run_python" not in names and "web_search" not in names and "create_pdf" in names, names
        assert "выключен" in tool_texts(requests[-1])[0]
        assert "web_search" not in requests[0]["messages"][0]["content"]
        for bad in ({"tools": ["nope"]}, {"tools": "code"}, {"files": ["x"]}):
            try:
                orch.start(dict({"chat_id": chat, "text": "x"}, **bad))
                raise AssertionError("ожидалась ошибка для %r" % bad)
            except shared_chats.ApiError as error:
                assert error.status == 400

        # --- чтение страниц выключено на сервере: инструменты страниц не объявляются
        backend.fetch_ok = False
        events, requests = ask("hi", [("text", "ok")], tools=["search"])
        names = [t["function"]["name"] for t in requests[0]["tools"]]
        assert "web_search" in names and "fetch_url" not in names and "screenshot_url" not in names, names
        backend.fetch_ok = True

        # --- бесконечные вызовы инструментов: цикл кончается, последний круг идёт без инструментов
        events, requests = ask("зациклись", "loop")
        assert len(requests) == orchestrator.MAX_ROUNDS and "tools" not in requests[-1], len(requests)
        assert events[-1]["state"] == "complete" and rows()[-1]["content"].startswith("end")

        # --- «Стоп» во время цепочки инструментов: ответ не теряется
        STATE["script"] = [("calls", [("run_python", {"code": "print(1) # WRITE"})]), ("text", "long " * 10)]
        job = orch.get(orch.start({"chat_id": chat, "text": "стоп"})["job_id"])
        job.cancel()
        events = collect(job)
        assert events[-1]["state"] == "stopped", events[-1]
        assert orch.active_job(chat) is None
        print("orch_tools: ok")
    finally:
        llm.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
