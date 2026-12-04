#!/usr/bin/env python3
"""Проверки оркестратора ответов (tools/sandbox/orchestrator.py) на подмене модели и sd-server: Docker и GPU не нужны.

Запуск: python tests/check_orchestrator.py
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
import orchestrator  # noqa: E402
import shared_chats  # noqa: E402
from shared_chats import ApiError  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 40 + b"\xff\xd9"
JPEG_B64 = base64.b64encode(JPEG).decode()
STATE = {"llm_requests": [], "sd_bodies": [], "sd_cancels": 0, "sd_polls": 0}


def sse(handler, chunk):
    handler.wfile.write(b"data: " + (chunk if isinstance(chunk, bytes) else json.dumps(chunk).encode()) + b"\n\n")
    handler.wfile.flush()


def delta(**fields):
    return {"choices": [{"index": 0, "delta": fields, "finish_reason": None}]}


def last_user_text(messages):
    for message in reversed(messages):
        if message["role"] == "user":
            content = message["content"]
            return content if isinstance(content, str) else content[0]["text"]
    return ""


class FakeLlm(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "fake-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["llm_requests"].append(request)
        messages = request["messages"]
        text = last_user_text(messages)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if messages[-1]["role"] == "tool":
            if text == "recover image args" and "Ошибка генерации изображения" in messages[-1]["content"]:
                sse(self, delta(tool_calls=[{"index": 0, "id": "fixed1", "function": {"name": "generate_image",
                    "arguments": json.dumps({"prompt": "test", "size": "768x512"})}}]))
                sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                sse(self, b"[DONE]")
                return
            sse(self, delta(content="Готово!"))
        elif text.startswith("bad image args:") or text == "recover image args":
            args = json.loads(text.split(":", 1)[1]) if ":" in text else {"prompt": "test", "size": "1024"}
            sse(self, delta(content="prefix saved ", tool_calls=[{"index": 0, "id": "bad1", "function": {
                "name": "generate_image", "arguments": json.dumps(args)}}]))
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
            sse(self, b"[DONE]")
            return
        elif "draw" in text:
            sse(self, delta(tool_calls=[{"index": 0, "id": "c1", "function": {"name": "generate_image", "arguments": '{"prompt": "a '}}]))
            sse(self, delta(tool_calls=[{"index": 0, "function": {"arguments": 'cat"}'}}]))
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
            sse(self, b"[DONE]")
            return
        elif "partial" in text:
            sse(self, delta(content="abc"))
            return                                    # поток обрывается без [DONE] и finish_reason
        elif text in ("cold start", "failed start"):
            notice = "━━━━━\nllama-swap loading model: %s\n...\nDone! (0.25s)\n━━━━━\n " % request["model"]
            for index in range(0, len(notice), 5):
                sse(self, {"choices": [{"delta": {"reasoning_content": notice[index:index + 5]}}]})
            if text == "failed start":
                sse(self, {"error": {"message": "model did not start"}})
                sse(self, b"[DONE]")
                return
            sse(self, delta(reasoning_content="real reasoning"))
            sse(self, delta(content="ready"))
        elif "slow" in text:
            for index in range(30):
                sse(self, delta(content="w%d " % index))
                time.sleep(0.1)
        elif "images" in text:
            pictures = [p for p in messages[-1]["content"] if isinstance(p, dict) and p.get("type") == "image_url"] \
                if isinstance(messages[-1]["content"], list) else []
            skill = "yes" if "SKILLBODY" in messages[0]["content"] else "no"
            sse(self, delta(content="images=%d skill=%s model=%s" % (len(pictures), skill, request["model"])))
        elif "save" in text:
            sse(self, delta(tool_calls=[{"index": 0, "id": "s1", "function": {"name": "save_skill", "arguments": json.dumps(
                {"name": "mine", "description": "d", "instructions": "do things"})}}]))
            sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
            sse(self, b"[DONE]")
            return
        else:
            sse(self, delta(reasoning="think "))
            sse(self, delta(reasoning_content="more "))
            for piece in ("Hel", "lo ", "world"):
                sse(self, delta(content=piece))
        sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        sse(self, {"choices": [], "usage": {"completion_tokens": 3}})
        sse(self, b"[DONE]")


class FakeSd(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/sdcpp/v1/capabilities":
            return self._json({"output_formats": ["jpeg", "png"], "preview_modes": ["proj"],
                               "limits": {"min_width": 64, "max_width": 2048, "min_height": 64, "max_height": 2048}})
        if self.path == "/sdcpp/v1/jobs/j1":
            STATE["sd_polls"] += 1
            if STATE["sd_polls"] % 2 == 1:
                return self._json({"status": "generating", "preview": {"step": 1, "total_steps": 2, "b64_json": JPEG_B64}})
            return self._json({"status": "completed", "result": {"images": [{"b64_json": JPEG_B64}]}})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path == "/sdcpp/v1/img_gen":
            STATE["sd_bodies"].append(body)
            STATE["sd_polls"] = 0
            return self._json({"id": "j1"}, 202)
        if self.path.endswith("/cancel"):
            STATE["sd_cancels"] += 1
            return self._json({})
        self._json({"error": "not found"}, 404)


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, "http://127.0.0.1:%d" % server.server_address[1]


def collect(job, timeout=40):
    """Читает события так же, как клиент: короткими опросами с возобновлением."""
    events, after = [], 0
    deadline = time.time() + timeout
    while time.time() < deadline:
        reply = job.poll(after, 1.0)
        events.extend(reply["events"])
        after = reply["next"]
        if reply["done"]:
            return events
    raise AssertionError("job did not finish: %r" % events[-3:])


def end_to_end(llm_url, sd_url):
    """Настоящий sandbox_server с оркестратором: маршруты /shared/jobs через HTTP."""
    import subprocess
    import urllib.error
    import urllib.request
    port = 18041
    workdir = tempfile.mkdtemp(prefix="orch-e2e-")
    server = os.path.join(HERE, "..", "tools", "sandbox", "sandbox_server.py")
    proc = subprocess.Popen([sys.executable, server, "--unsafe-local", "--port", str(port), "--cache-dir", os.path.join(workdir, "c"),
                             "--shared-dir", os.path.join(workdir, "s"), "--llm-url", llm_url, "--sd-url", sd_url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port

    def call(method, path, body=None):
        request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method)
        try:
            with urllib.request.urlopen(request, timeout=40) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        status, health = call("GET", "/health")
        assert status == 200 and health["orchestrator"] is True, health
        status, chat = call("POST", "/shared/chats", {"title": "e2e"})
        status, job = call("POST", "/shared/jobs", {"chat_id": chat["id"], "text": "hello"})
        assert status == 200, job
        text, after, done = "", 0, False
        for _ in range(30):
            status, reply = call("GET", "/shared/jobs/%s/events?after=%d&wait=5" % (job["job_id"], after))
            assert status == 200, reply
            text += "".join(e["text"] for e in reply["events"] if e["t"] == "delta")
            after = reply["next"]
            if reply["done"]:
                done = True
                break
        assert done and text == "Hello world", (done, text)
        status, got = call("GET", "/shared/chats/%d/messages" % chat["id"])
        assert [m["role"] for m in got["messages"]] == [1, 2] and got["messages"][1]["content"] == "Hello world", got
        assert call("GET", "/shared/chats/%d/job" % chat["id"]) == (200, {"job_id": None})
        assert call("POST", "/shared/jobs", {"chat_id": 99999, "text": "x"})[0] == 404
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(workdir, ignore_errors=True)


def main():
    llm, llm_url = serve(FakeLlm)
    sd, sd_url = serve(FakeSd)
    tmp = tempfile.mkdtemp(prefix="orch-test-")
    try:
        store = shared_chats.SharedStore(tmp)
        orch = orchestrator.Orchestrator(store, llm_url, sd_url, system_prompt="SYS")
        api = orchestrator.OrchApi(orch)
        chat = store.create_chat("t")["id"]

        def ask(text, **extra):
            data = dict({"chat_id": chat, "text": text}, **extra)
            job = orch.get(orch.start(data)["job_id"])
            return job, collect(job)

        def rows():
            return store.messages(chat)["messages"]

        # --- обычный ответ: размышления и текст склеиваются в пачки, номера событий подряд
        job, events = ask("hello")
        kinds = [e["t"] for e in events]
        assert kinds[0] == "user" and kinds[-1] == "done", kinds
        assert [e["i"] for e in events] == list(range(1, len(events) + 1)), "номера событий подряд"
        assert "".join(e["text"] for e in events if e["t"] == "think") == "think more "
        assert "".join(e["text"] for e in events if e["t"] == "delta") == "Hello world"
        assert events[-1]["state"] == "complete" and events[-1]["text"] == "Hello world", events[-1]
        assert [r["role"] for r in rows()] == [1, 2] and rows()[1]["content"] == "Hello world", rows()
        assert STATE["llm_requests"][0]["model"] == "fake-model" and STATE["llm_requests"][0]["messages"][0]["role"] == "system"
        assert "SYS" in STATE["llm_requests"][0]["messages"][0]["content"]
        assert any(t["function"]["name"] == "generate_image" for t in STATE["llm_requests"][0]["tools"])

        # --- возобновление: чтение с середины журнала не повторяет прочитанное
        middle = events[2]["i"]
        again = job.poll(middle, 0)
        assert [e["i"] for e in again["events"]] == [e["i"] for e in events if e["i"] > middle] and again["done"]
        empty = job.poll(len(events), 0)
        assert empty.pop("elapsed_ms") >= 0 and empty == {"events": [], "next": len(events), "done": True, "state": "complete"}
        stats = events[-1]["stats"]
        assert stats["tokens"] == 3 and stats["first_ms"] >= 0 and stats["total_ms"] >= stats["first_ms"] and stats["tool_ms"] == 0, stats

        # --- повтор ответа: прежний ответ заменяется, вопрос не дублируется
        job, events = ask("", retry=True)
        assert events[-1]["state"] == "complete" and [r["role"] for r in rows()] == [1, 2], rows()

        # --- статус холодного старта не попадает в рассуждение или историю ответа
        _, events = ask("cold start", model="mistral-small-4")
        assert [e["text"] for e in events if e["t"] == "status"] == [
            "Загружается модель «mistral-small-4»…", "Модель «mistral-small-4» готова. Жду ответ…"]
        assert "".join(e["text"] for e in events if e["t"] == "think") == "real reasoning"
        assert events[-1]["text"] == "ready" and events[-1]["state"] == "complete"
        _, events = ask("failed start", model="qwen3.8-flash-next")
        assert [e["text"] for e in events if e["t"] == "status"] == ["Загружается модель «qwen3.8-flash-next»…"]
        assert any(e["t"] == "error" and "model did not start" in e["text"] for e in events)

        # --- изображения в вопросе: все идут в модель, в следующем вопросе без изображений — только пометка
        job, events = ask("images", images=["data:image/jpeg;base64," + JPEG_B64, JPEG_B64])
        assert events[-1]["text"] == "images=2 skill=no model=fake-model", events[-1]
        assert rows()[-2]["image_base64"].count("\n") == 1
        job, events = ask("images again")
        assert events[-1]["text"].startswith("images=0"), events[-1]
        # изображения прежнего вопроса остаются у модели, пока нет более нового вопроса с изображениями
        assert sum(1 for m in STATE["llm_requests"][-1]["messages"] if isinstance(m["content"], list)) == 1
        job, events = ask("images newer", images=[JPEG_B64])
        assert events[-1]["text"].startswith("images=1"), events[-1]
        old = STATE["llm_requests"][-1]["messages"]
        assert sum(1 for m in old if isinstance(m["content"], list)) == 1
        assert any("Прежние изображения не включены" in m["content"] for m in old if m["role"] == "user" and isinstance(m["content"], str))

        # --- скилл /имя попадает в системное сообщение
        store.put_skill("demo", "d", "SKILLBODY do it")
        job, events = ask("/demo images")
        assert "skill=yes" in events[-1]["text"], events[-1]
        job, events = ask("/nosuch images")
        assert "skill=yes" in events[-1]["text"], "скилл прежнего вызова действует и на следующие сообщения"
        assert "не найден" in STATE["llm_requests"][-1]["messages"][0]["content"]

        # --- save_skill
        job, events = ask("save my way")
        assert events[-1]["state"] == "complete"
        assert store.get_skill("mine")["body"] == "do things"
        assert any(m["role"] == "tool" and "/mine" in m["content"] for m in STATE["llm_requests"][-1]["messages"])

        # --- генерация инструментом: превью, итоговая картинка, сохранение в сообщении
        before = len(STATE["llm_requests"])
        job, events = ask("draw a cat")
        kinds = [e["t"] for e in events]
        assert "preview" in kinds and "image" in kinds, kinds
        last = rows()[-1]
        assert last["image_base64"] == JPEG_B64 and last["content"] == "Готово!", last
        assert STATE["sd_bodies"][-1]["prompt"] == "a cat" and STATE["sd_bodies"][-1]["width"] == 1024
        assert len(STATE["llm_requests"]) == before + 2, "запрос и продолжение после инструмента"

        # Ошибка аргументов инструмента возвращается модели, не обрывает задачу и не отправляет SD-запрос.
        for bad in ("1024", "1024x", "1024x768x512", 1024, False, [], {}, "100x100", "8192x8192", "4096x4096"):
            before_sd = len(STATE["sd_bodies"])
            job, events = ask("bad image args:" + json.dumps({"prompt": "test", "size": bad}))
            assert events[-1]["state"] == "complete", events[-1]
            assert "prefix saved " in rows()[-1]["content"], rows()[-1]
            assert len(STATE["sd_bodies"]) == before_sd
            replies = [m for m in STATE["llm_requests"][-1]["messages"] if m["role"] == "tool"]
            assert "Ошибка генерации изображения" in replies[-1]["content"], replies
        for bad_args in ([], 42, "text", None):
            job, events = ask("bad image args:" + json.dumps(bad_args))
            assert events[-1]["state"] == "complete", events[-1]
        for valid_size in ("768 × 512", "768x512", ""):
            job, events = ask("bad image args:" + json.dumps({"prompt": "test", "size": valid_size}))
            assert events[-1]["state"] == "complete", events[-1]
            expected = (768, 512) if valid_size else (1024, 1024)
            assert (STATE["sd_bodies"][-1]["width"], STATE["sd_bodies"][-1]["height"]) == expected
        before_sd = len(STATE["sd_bodies"])
        job, events = ask("recover image args")
        assert events[-1]["state"] == "complete", events[-1]
        assert len(STATE["sd_bodies"]) == before_sd + 1, "validation error must not consume the image attempt"

        # --- команда /image: напрямую в sd-server, без модели; размер и образец
        before = len(STATE["llm_requests"])
        job, events = ask("/image 512x256 a robot", images=[JPEG_B64])
        assert len(STATE["llm_requests"]) == before, "модель не вызывается"
        body = STATE["sd_bodies"][-1]
        assert (body["width"], body["height"], body["prompt"]) == (512, 256, "a robot") and body["ref_images"] == [JPEG_B64]
        assert rows()[-1]["content"] == "Изображение создано." and rows()[-1]["image_base64"] == JPEG_B64
        job, events = ask("/image 100x100 bad size")
        assert not any("Внутренняя ошибка" in e.get("text", "") for e in events), events
        assert events[-1]["state"] == "error" and any(e["t"] == "error" and "кратен 32" in e["text"] for e in events)

        # --- размер по умолчанию (настройка клиента): без размера в команде и без образца; размер в команде и образец главнее
        job, events = ask("/image a green apple", image_size="768 × 512")
        body = STATE["sd_bodies"][-1]
        assert (body["width"], body["height"]) == (768, 512), body
        job, events = ask("/image 256x256 a green apple", image_size="768x512")
        assert (STATE["sd_bodies"][-1]["width"], STATE["sd_bodies"][-1]["height"]) == (256, 256)
        job, events = ask("draw a cat", image_size="640x384")
        assert (STATE["sd_bodies"][-1]["width"], STATE["sd_bodies"][-1]["height"]) == (640, 384), "инструмент тоже берёт размер по умолчанию"
        job, events = ask("/image a green apple")
        assert (STATE["sd_bodies"][-1]["width"], STATE["sd_bodies"][-1]["height"]) == (1024, 1024)
        for bad_size in ("100x100", "1000x1000", "abc", "8192x8192", "1024"):
            try:
                orch.start({"chat_id": chat, "text": "x", "image_size": bad_size})
                raise AssertionError("ожидалась ошибка для размера %r" % bad_size)
            except ApiError as error:
                assert error.status == 400, bad_size

        # --- обрыв потока модели: начало ответа сохраняется, ошибка в событиях
        job, events = ask("partial")
        assert events[-1]["state"] == "error" and events[-1]["text"] == "abc", events[-1]
        assert any(e["t"] == "error" and "оборвалось" in e["text"] for e in events)
        assert rows()[-1]["role"] == 2 and rows()[-1]["content"] == "abc"

        # --- «Стоп» и занятый чат
        data = {"chat_id": chat, "text": "slow"}
        job = orch.get(orch.start(data)["job_id"])
        time.sleep(0.6)
        try:
            orch.start({"chat_id": chat, "text": "second"})
            raise AssertionError("занятый чат должен отвечать 409")
        except ApiError as error:
            assert error.status == 409
        assert orch.active_job(chat) is job
        orch.cancel(job.id)
        events = collect(job)
        assert events[-1]["state"] == "stopped" and events[-1]["text"].startswith("w0 "), events[-1]
        assert orch.active_job(chat) is None
        assert rows()[-1]["content"].startswith("w0 "), "частичный ответ сохранён"

        # --- «Стоп» во время генерации изображения отменяет задачу sd-server
        STATE["sd_cancels"] = 0
        orig_sleep = orchestrator.time.sleep
        job = orch.get(orch.start({"chat_id": chat, "text": "/image a slow thing"})["job_id"])
        deadline = time.time() + 10
        while not any(e["t"] == "status" for e in job.events) and time.time() < deadline:
            orig_sleep(0.05)
        job.cancel()
        events = collect(job)
        assert events[-1]["state"] in ("stopped", "complete"), events[-1]

        # --- слой API: опрос с ожиданием, проверки входных данных
        status, reply = api.post("/shared/jobs", {"chat_id": chat, "text": "hello"})
        job_id = reply["job_id"]
        status, got = api.get("/shared/jobs/%s/events" % job_id, {"after": "0", "wait": "10"})
        assert status == 200 and got["events"], got
        assert api.handles("GET", "/shared/chats/%d/job" % chat) and not api.handles("GET", "/shared/chats/%d/messages" % chat)
        deadline = time.time() + 20
        while orch.active_job(chat) and time.time() < deadline:
            time.sleep(0.05)
        assert api.get("/shared/chats/%d/job" % chat, {})[1] == {"job_id": None}
        for bad, code in (({"text": "x"}, 400), ({"chat_id": 99999, "text": "x"}, 404), ({"chat_id": chat}, 400),
                          ({"chat_id": chat, "text": "x", "images": ["!!"]}, 400),
                          ({"chat_id": chat, "text": "x", "images": [JPEG_B64] * 7}, 400),
                          ({"chat_id": chat, "text": "x", "thinking": "max"}, 400),
                          ({"chat_id": chat, "text": "x", "images": ["A" * (orchestrator.MAX_IMAGE_B64 + 4)]}, 413)):
            try:
                api.post("/shared/jobs", bad)
                raise AssertionError("ожидалась ошибка %d для %r" % (code, bad))
            except ApiError as error:
                assert error.status == code, (error.status, code, bad)
        try:
            api.get("/shared/jobs/nope/events", {})
            raise AssertionError("неизвестная задача")
        except ApiError as error:
            assert error.status == 404
        end_to_end(llm_url, sd_url)
        print("ok")
    finally:
        llm.shutdown()
        sd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
