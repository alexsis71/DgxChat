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
        hook = STATE.pop("hook", None)
        if hook:
            hook()
        if not request.get("stream"):
            title_hook = STATE.pop("title_hook", None)
            if title_hook:
                title_hook()
            body = json.dumps({"choices": [{"message": {"content": STATE.get("title", "Название чата")}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        script = STATE["script"]
        if script and script[0] == "loop":
            turn = ("calls", [("web_search", {"query": "again %d" % len(STATE["requests"])})]) if request.get("tools") else ("text", "end")
        else:
            turn = script.pop(0) if script else ("text", "ok")
        if turn[0] == "reasoning_calls":
            thought = turn[2]
            sse(self, {"choices": [{"delta": {"reasoning": thought[:3]}}]})
            sse(self, {"choices": [{"delta": {"reasoning_content": thought[3:]}}]})
            sse(self, {"choices": [{"delta": {"content": "I will use a tool."}}]})
        if turn[0] in ("calls", "reasoning_calls"):
            for index, (name, args) in enumerate(turn[1]):
                sse(self, {"choices": [{"index": 0, "delta": {"tool_calls": [
                    {"index": index, "id": "c%d" % index, "function": {"name": name, "arguments": json.dumps(args)}}]},
                    "finish_reason": None}]})
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
        elif turn[0] == "slow":
            for index in range(60):
                sse(self, {"choices": [{"index": 0, "delta": {"content": "w%d " % index}, "finish_reason": None}]})
                time.sleep(0.1)
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        else:
            sse(self, {"choices": [{"index": 0, "delta": {"content": turn[1]}, "finish_reason": None}]})
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "length" if turn[0] == "length" else "stop"}]})
        sse(self, {"choices": [], "usage": {"completion_tokens": 7}})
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

    def run(self, code, network, files, session, shell, timeout, skills=None):
        self.runs.append({"code": code, "network": network, "files": [dict(f) for f in files], "session": session,
                          "shell": shell, "timeout": timeout, "skills": list(skills or [])})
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

    def pdf_extract(self, data):
        self.extracts = getattr(self, "extracts", 0) + 1
        if b"EMPTY" in data:
            return {"pages": 1, "chars": 3, "text": "abc", "truncated": False}
        return {"pages": 2, "chars": 40, "text": "Текст документа из PDF, достаточно длинный", "truncated": b"LONG" in data}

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

        # Host status goes through the fixed provider, independently of code/network permissions.
        snapshot = {"scope": "dgx_host", "memory": {"ok": True, "total_bytes": 123}}
        orch.status_provider = lambda: snapshot
        events, requests = ask("DGX status", [("calls", [("dgx_status", {})]), ("text", "status checked")], tools=[], network=False)
        assert any(t["function"]["name"] == "dgx_status" for t in requests[0]["tools"])
        assert json.loads(tool_texts(requests[-1])[-1]) == snapshot
        assert events[-1]["state"] == "complete"
        orch.status_provider = None

        # --- состав инструментов и подсказки в системном сообщении
        events, requests = ask("reasoning round-trip", [
            ("reasoning_calls", [("run_python", {"code": "print(42)"})], "first thought"),
            ("reasoning_calls", [("run_python", {"code": "print(43)"})], "second thought"),
            ("text", "finished")], tools=["code"], thinking="low")
        assert events[-1]["state"] == "complete"
        turns = [m for m in requests[-1]["messages"] if m["role"] == "assistant" and m.get("tool_calls")]
        assert [m.get("reasoning_content") for m in turns] == ["first thought", "second thought"], turns
        assert [m["content"] for m in turns] == ["I will use a tool.", "I will use a tool."]
        assert len([m for m in requests[-1]["messages"] if m["role"] == "tool"]) == 2
        assert requests[-1]["messages"][-1]["tool_call_id"] == turns[-1]["tool_calls"][0]["id"]
        events, requests = ask("next question", [("text", "ok")])
        assert not any(m.get("reasoning_content") for m in requests[0]["messages"]), "reasoning stays in the current tool cycle"

        events, requests = ask("hi", [("text", "привет")])
        names = [t["function"]["name"] for t in requests[0]["tools"]]
        for name in ("web_search", "fetch_url", "show_image", "screenshot_url", "run_python", "run_bash", "create_pdf", "save_skill"):
            assert name in names, (name, names)
        system = requests[0]["messages"][0]["content"]
        assert "web_search" in system and "run_python" in system and "SYS" in system, system[:300]

        # --- статистика ответа: токены по usage модели за все круги, время до текста и на инструменты
        assert events[-1]["stats"]["tokens"] == 7 and events[-1]["stats"]["first_ms"] >= 0, events[-1]["stats"]
        events, requests = ask("ищи", [("calls", [("web_search", {"query": "x"})]), ("text", "итог")])
        stats = events[-1]["stats"]
        assert stats["tokens"] == 14 and stats["total_ms"] >= stats["tool_ms"] >= 0 and stats["first_ms"] >= 0, stats
        searx.queries.clear()

        # --- поиск и чтение страницы: источники в событии и в сохранённом ответе, лимит поисков
        events, requests = ask("что нового", [
            ("calls", [("web_search", {"query": "новости"})]),
            ("calls", [("fetch_url", {"url": "https://c.example/p"}), ("web_search", {"query": "второй"})]),
            ("calls", [("web_search", {"query": str(i)}) for i in range(3, 8)]),
            ("text", "Итог")])
        assert events[-1]["state"] == "complete" and searx.queries[-6:] == ["новости", "второй", "3", "4", "5", "6"], searx.queries
        assert backend.fetches == ["https://c.example/p"]
        assert [e["text"] for e in events if e["t"] == "status"] == [
            "Ищу: новости", "Читаю страницу: https://c.example/p", "Ищу: второй", "Ищу: 3", "Ищу: 4", "Ищу: 5", "Ищу: 6"], events
        last_tools = tool_texts(requests[-1])
        assert "1. Первая\nhttps://a.example/1\nпро новости" in last_tools[0]
        assert "Страница: https://c.example/p" in last_tools[1] and "show_image с адресом" in last_tools[1]
        assert "Лимит поисковых запросов исчерпан" in last_tools[7]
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
        assert "Статус: ok, код возврата: 0" in first_tool and "- out.csv (4 Б)" in first_tool and "Запуск кода 1 из 30" in first_tool, first_tool
        assert [e["name"] for e in events if e["t"] == "file"] == ["out.csv"]
        # следующий вопрос: файл диалога лежит в рабочем каталоге с самого начала
        events, requests = ask("ещё", [("calls", [("run_python", {"code": "print(1)"})]), ("text", "ok")])
        assert [f["name"] for f in backend.runs[-1]["files"]] == ["out.csv"]
        assert "out.csv (4 Б)" in requests[0]["messages"][0]["content"], "модель знает файлы рабочего каталога"

        # --- интернет коду: по умолчанию разрешён (сервер сам решает, есть ли сеть); клиент может запретить network=False
        runs_before = len(backend.runs)
        events, requests = ask("сеть", [("calls", [("run_python", {"code": "print(1)", "network": True, "timeout": 500})]), ("text", "ok")])
        assert len(backend.runs) == runs_before + 1 and backend.runs[-1]["network"] is True and backend.runs[-1]["timeout"] == 180.0
        assert "Код выполнялся с доступом в интернет" in tool_texts(requests[-1])[0]
        events, requests = ask("сеть", [("calls", [("run_python", {"code": "print(1)", "network": True})]), ("text", "ok")], network=False)
        assert "не разрешил коду доступ в интернет" in tool_texts(requests[-1])[0] and len(backend.runs) == runs_before + 1
        backend.network_ok = False
        runs_before = len(backend.runs)
        events, requests = ask("сеть", [("calls", [("run_python", {"code": "x", "network": True})]), ("text", "ok")])
        assert len(backend.runs) == runs_before, "сервер не даёт сеть — код не запускается"
        backend.network_ok = True
        # занятая песочница и пустой код
        events, requests = ask("занято", [("calls", [("run_python", {"code": "BUSY"}), ("run_python", {"code": "  "})]), ("text", "ok")])
        texts = tool_texts(requests[-1])
        assert texts[0].startswith("Песочница занята") and texts[1] == "Не указан код.", texts
        # лимит запусков кода
        events, requests = ask("много", [("calls", [("run_python", {"code": "print(%d)" % i}) for i in range(32)]), ("text", "ok")])
        texts = tool_texts(requests[-1])
        assert texts[29].startswith("Статус: ok") and "Запуск кода 30 из 30" in texts[29], texts[29]
        assert texts[30].startswith("Лимит запусков кода исчерпан") and "Запуск кода" not in texts[31]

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

        # --- документы в вопросе: PDF читается сервером, текстовый файл берётся как есть; документ идёт в запрос у самого нового
        pdf_file = store.put_file(chat, "report.pdf", b"%PDF-1.4 body")
        events, requests = ask("о чём документ", [("text", "про отчёт")], files=[pdf_file["id"]], tools=[])
        user_row = [r for r in rows() if r["role"] == 1][-1]
        assert user_row["doc_name"] == "report.pdf" and user_row["doc_text"].startswith("Текст документа"), user_row
        assert [e["text"] for e in events if e["t"] == "status"] == ["Читаю документ: report.pdf"], events
        prompt = [m for m in requests[0]["messages"] if m["role"] == "user"][-1]["content"]
        assert prompt.startswith("[Вложенный документ: report.pdf]\nТекст документа") and prompt.endswith("\n\nо чём документ"), prompt
        note = store.put_file(chat, "notes.md", "# Заметки\nпривет".encode("utf-8"))
        events, requests = ask("а это", [("text", "ok")], files=[note["id"]], tools=[])
        users = [m["content"] for m in requests[0]["messages"] if m["role"] == "user"]
        assert users[-1].startswith("[Вложенный документ: notes.md]\n# Заметки\nпривет\n[Конец документа"), users[-1]
        assert any(u.startswith("[Ранее прикреплённый документ «report.pdf» не включён в запрос") for u in users), users
        before = backend.extracts
        scan = store.put_file(chat, "scan.pdf", b"%PDF-1.4 EMPTY")
        events, requests = ask("скан", [("text", "ok")], files=[scan["id"]], tools=[])
        assert backend.extracts == before + 1 and any("не нашлось текста" in e.get("text", "") for e in events if e["t"] == "status")
        assert [r for r in rows() if r["role"] == 1][-1]["doc_text"] == "", "без текста документа нет, файл остаётся в чате"
        binary = store.put_file(chat, "data.bin", b"\x00\x01\x02")
        events, requests = ask("бинарный", [("text", "ok")], files=[binary["id"]], tools=[])
        assert [r for r in rows() if r["role"] == 1][-1]["doc_name"] == ""

        # --- продолжение оборванного ответа: дописывается к сохранённому началу, вопрос не добавляется
        events, requests = ask("partial question", [("text", "начало ответа и ")])
        count = len(rows())
        events, requests = ask("", [("text", "конец")], **{"continue": True})
        body = requests[0]
        assert body["continue_final_message"] is True and body["add_generation_prompt"] is False and "tools" not in body, body.keys()
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        assert body["messages"][-1] == {"role": "assistant", "content": "начало ответа и "}, body["messages"][-1]
        assert "".join(e["text"] for e in events if e["t"] == "delta") == "конец", "в событиях только дописанное"
        assert events[-1]["state"] == "complete" and events[-1]["text"] == "начало ответа и конец"
        assert len(rows()) == count and rows()[-1]["content"] == "начало ответа и конец" and rows()[-1]["role"] == 2
        # нечего продолжать: последним идёт вопрос или ответ с файлами
        store.add_message(chat, {"role": 1, "content": "новый вопрос"})
        events, requests = ask("", [("text", "x")], **{"continue": True})
        assert events[-1]["state"] == "error" and any(e["t"] == "error" and e["text"] == "nothing to continue" for e in events), events
        store.delete_last(chat, 1)
        store.delete_last(chat, 1)
        store.add_message(chat, {"role": 1, "content": "q"})
        store.add_message(chat, {"role": 2, "content": "ответ с файлом", "files": [store.put_file(chat, "x.txt", b"x")["id"]]})
        events, requests = ask("", [("text", "x")], **{"continue": True})
        assert events[-1]["state"] == "error" and any(e["text"] == "nothing to continue" for e in events if e["t"] == "error"), events
        for bad in ({"continue": True, "text": "x"}, {"continue": True, "retry": True}):
            try:
                orch.start(dict({"chat_id": chat}, **bad))
                raise AssertionError("ожидалась ошибка для %r" % bad)
            except shared_chats.ApiError as error:
                assert error.status == 400

        # --- название чата: после ответа, по просьбе клиента; вручную переименованный чат не трогаем
        def title_requests():
            return [r for r in STATE["requests"] if not r.get("stream")]

        def wait_title(chat_id, old):
            for _ in range(100):
                if store.chat_info(chat_id)["title"] != old:
                    break
                time.sleep(0.05)
            return store.chat_info(chat_id)["title"]

        first = "Что такое квантовая запутанность и как её измеряют?"
        initial = first[:40] + "…"        # так клиент называет новый чат
        chat2 = store.create_chat(initial)["id"]
        STATE["title"] = "«Квантовая запутанность». "
        STATE["script"] = [("text", "Это корреляция состояний.")]
        collect(orch.get(orch.start({"chat_id": chat2, "text": first, "auto_title": True})["job_id"]))
        assert wait_title(chat2, initial) == "Квантовая запутанность"
        assert title_requests()[-1]["chat_template_kwargs"] == {"enable_thinking": False}
        assert "Начало разговора: Что такое квантовая" in title_requests()[-1]["messages"][0]["content"]
        assert "Текущее название" not in title_requests()[-1]["messages"][0]["content"]
        STATE["title"] = "Квантовая запутанность. Измерение"
        STATE["script"] = [("text", "Через тест Белла.")]
        collect(orch.get(orch.start({"chat_id": chat2, "text": "а как проверить?", "auto_title": True})["job_id"]))
        assert wait_title(chat2, "Квантовая запутанность") == "Квантовая запутанность. Измерение"
        assert "Текущее название: «Квантовая запутанность»" in title_requests()[-1]["messages"][0]["content"]
        store.rename(chat2, "Моё название")
        STATE["title"] = "Другое"
        STATE["script"] = [("text", "ещё")]
        before = len(title_requests())
        collect(orch.get(orch.start({"chat_id": chat2, "text": "и ещё", "auto_title": True})["job_id"]))
        time.sleep(0.4)
        assert store.chat_info(chat2)["title"] == "Моё название" and len(title_requests()) == before, "ручное название не трогаем"
        chat3 = store.create_chat("Привет, как дела")["id"]
        STATE["script"] = [("text", "норм")]
        collect(orch.get(orch.start({"chat_id": chat3, "text": "Привет, как дела"})["job_id"]))
        time.sleep(0.3)
        assert store.chat_info(chat3)["title"] == "Привет, как дела" and len(title_requests()) == before, "без auto_title названия не меняются"

        # --- замечания ревью: images не список — 400, а не обрыв соединения
        for bad in ({"images": 1}, {"images": "x"}, {"images": {"a": 1}}):
            try:
                orch.start(dict({"chat_id": chat, "text": "x"}, **bad))
                raise AssertionError("ожидалась ошибка для %r" % bad)
            except shared_chats.ApiError as error:
                assert error.status == 400

        # --- повтор уже обработанного вопроса (тот же client_msg_id) не вызывает модель второй раз
        events, requests = ask("один раз", [("text", "ответ")], client_msg_id="same-1")
        count, calls = len(rows()), len(STATE["requests"])
        events, requests = ask("один раз", [("text", "второй ответ")], client_msg_id="same-1")
        assert len(STATE["requests"]) == calls and len(rows()) == count, "модель не вызывалась, сообщений не прибавилось"
        assert events[-1]["state"] == "complete" and events[-1]["text"] == "ответ" and events[-1]["seq"] == rows()[-1]["seq"], events[-1]
        # вопрос сохранён, а ответа нет (прежняя задача погибла): тот же client_msg_id достраивает ответ
        store.add_message(chat, {"role": 1, "content": "без ответа", "client_msg_id": "same-2"})
        events, requests = ask("без ответа", [("text", "достроено")], client_msg_id="same-2")
        assert rows()[-1]["content"] == "достроено" and [r["role"] for r in rows()[-2:]] == [1, 2]

        # --- обрыв по лимиту токенов виден клиенту
        events, requests = ask("длинный", [("length", "обрезано")])
        assert events[-1]["state"] == "complete" and events[-1]["truncated"] is True, events[-1]
        events, requests = ask("короткий", [("text", "целиком")])
        assert events[-1]["truncated"] is False

        # --- новая версия файла с тем же именем заменяет прежнюю в этом ответе
        events, requests = ask("перезапиши", [("calls", [("run_python", {"code": "print(1) # WRITE"})]),
                                              ("calls", [("run_python", {"code": "print(2) # WRITE"})]), ("text", "готово")])
        assert [f["name"] for f in rows()[-1]["files"]] == ["out.csv"], rows()[-1]["files"]
        assert [e["name"] for e in events if e["t"] == "file"] == ["out.csv", "out.csv"]
        assert store.delete_unlinked(chat, None, 0)["deleted"] == 0, "заменённая версия не осталась висеть без сообщения"

        # --- продолжение: пока шла генерация, пришло сообщение с другого устройства — оно не удаляется
        events, requests = ask("чужое сообщение", [("text", "начало и ")])
        STATE["hook"] = lambda: store.add_message(chat, {"role": 1, "content": "с другого устройства"})
        events, requests = ask("", [("text", "конец")], **{"continue": True})
        assert events[-1]["state"] == "error" and any("changed on another device" in e.get("text", "") for e in events if e["t"] == "error"), events
        assert [r["content"] for r in rows()[-2:]] == ["начало и ", "с другого устройства"], "ни одно сообщение не потеряно"
        store.delete_last(chat, 1)

        # --- название: ручное переименование во время ответа модели побеждает; признак автоназвания хранится в чате
        question4 = "Вопрос про погоду в Москве завтра утром и вечером?"
        chat4 = store.create_chat(question4[:40] + "…")["id"]
        STATE["title"] = "Погода в Москве"
        STATE["script"] = [("text", "Тепло.")]
        title_requests_start = len(STATE["requests"])
        job = orch.get(orch.start({"chat_id": chat4, "text": question4, "auto_title": True,
                                   "model": "model-selected-in-web"})["job_id"])
        collect(job)
        for _ in range(100):
            if store.is_auto_title(chat4):
                break
            time.sleep(0.05)
        assert store.chat_info(chat4)["title"] == "Погода в Москве" and store.is_auto_title(chat4)
        title_requests = [request for request in STATE["requests"][title_requests_start:] if not request["stream"]]
        assert [request["model"] for request in title_requests] == ["model-selected-in-web"]
        orch2 = orchestrator.Orchestrator(store, llm_url, system_prompt="SYS", toolbox=orch_tools.ToolBox(store, backend, searx))
        STATE["title"] = "Погода завтра"
        STATE["script"] = [("text", "Дождь.")]
        collect(orch2.get(orch2.start({"chat_id": chat4, "text": "а завтра?", "auto_title": True})["job_id"]))
        for _ in range(100):
            if store.chat_info(chat4)["title"] != "Погода в Москве":
                break
            time.sleep(0.05)
        assert store.chat_info(chat4)["title"] == "Погода завтра", "после перезапуска автоназвание по-прежнему обновляется"
        STATE["title"] = "Модель придумала"
        STATE["script"] = [("text", "Ясно.")]
        STATE["title_hook"] = lambda: store.rename(chat4, "Моё имя")      # ручное переименование, пока модель готовит название
        collect(orch2.get(orch2.start({"chat_id": chat4, "text": "и потом?", "auto_title": True})["job_id"]))
        time.sleep(0.6)
        assert store.chat_info(chat4)["title"] == "Моё имя" and not store.is_auto_title(chat4), (store.chat_info(chat4)["title"], store.is_auto_title(chat4))

        # --- сборка мусора идёт сама: брошенную задачу отменяют, не дожидаясь новой
        old_interval, old_abandon = orchestrator.GC_INTERVAL_S, orchestrator.ABANDON_S
        orchestrator.GC_INTERVAL_S, orchestrator.ABANDON_S = 0.2, 0.5
        try:
            orch3 = orchestrator.Orchestrator(store, llm_url, toolbox=None)
            STATE["script"] = [("slow", "")]
            lost = orch3.get(orch3.start({"chat_id": chat, "text": "брошенная"})["job_id"])
            deadline = time.time() + 10
            while not lost.done and time.time() < deadline:
                time.sleep(0.1)
            assert lost.done and lost.state == "stopped", "брошенная задача отменена сборщиком"
        finally:
            orchestrator.GC_INTERVAL_S, orchestrator.ABANDON_S = old_interval, old_abandon

        # --- «Стоп» в разные моменты потока: задача всегда заканчивается как stopped, а не внутренней ошибкой чтения закрытого соединения
        for delay in (0.05, 0.15, 0.3, 0.45, 0.6, 0.8):
            STATE["script"] = [("slow", "")]
            job = orch.get(orch.start({"chat_id": chat, "text": "стоп %s" % delay})["job_id"])
            time.sleep(delay)
            job.cancel()
            events = collect(job)
            assert events[-1]["state"] == "stopped" and not any(e["t"] == "error" for e in events), (delay, events[-2:])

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
        # Directory instructions and activation reach the executor, including following messages.
        package = store.directory / "skills" / "package-test"
        package.mkdir(parents=True)
        (package / "SKILL.md").write_text("---\ndescription: Package test\n---\nUse references/guide.md", encoding="utf-8")
        (package / "references").mkdir()
        (package / "references/guide.md").write_text("PACKAGE_REFERENCE", encoding="utf-8")
        events, requests = ask("/package-test check", [("calls", [("run_python", {"code": "print(1)"})]), ("text", "ok")])
        assert "/work/.skills/package-test" in requests[0]["messages"][0]["content"]
        assert backend.runs[-1]["skills"] == ["package-test"]
        events, requests = ask("continue", [("calls", [("run_bash", {"command": "echo ok"})]), ("text", "ok")])
        assert backend.runs[-1]["skills"] == ["package-test"]
        print("orch_tools: ok")
    finally:
        llm.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
