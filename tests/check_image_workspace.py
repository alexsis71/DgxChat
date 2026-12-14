#!/usr/bin/env python3
"""Сгенерированные изображения доступны коду в том же чате (и не видны другим чатам), но файлами ленты не становятся.
Настоящий sandbox_server --unsafe-local + оркестратор, подмена только LLM и sd-server: Docker и GPU не нужны.

Запуск: python tests/check_image_workspace.py
"""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tools", "sandbox"))
import check_orchestrator as harness  # noqa: E402
import orch_tools  # noqa: E402

LIST_CODE = "import os; print(sorted(os.listdir('.')))"


class GoalLlm(BaseHTTPRequestHandler):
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
        messages = request["messages"]
        text = harness.last_user_text(messages)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def call(name, arguments, call_id):
            harness.sse(self, harness.delta(tool_calls=[{"index": 0, "id": call_id, "function": {
                "name": name, "arguments": json.dumps(arguments)}}]))
            harness.sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
            harness.sse(self, b"[DONE]")

        if messages[-1]["role"] == "tool":
            tool_text = messages[-1]["content"] if isinstance(messages[-1]["content"], str) else ""
            if "Изображение создано" in tool_text:
                if "blocked" in harness.last_user_text(messages):
                    assert "Коду оно доступно" not in tool_text, "имя не должно объявляться, если картинка не проходит отбор"
                else:
                    assert "generated-2.jpg" in tool_text, "модель должна получить имя файла изображения"
                return call("run_python", {"code": LIST_CODE}, "p1")
            harness.sse(self, harness.delta(content="listed"))
        elif "draw then list" in text:
            return call("generate_image", {"prompt": "a robot"}, "g1")
        elif "list files bash" in text:
            return call("run_bash", {"command": "ls generated-2.jpg"}, "b1")
        elif "write result" in text:
            return call("run_python", {"code": "open('result.csv','w').write('a,b\\n1,2\\n'); "
                                               "import os; print(sorted(os.listdir('.')))"}, "w1")
        elif "list files" in text:
            return call("run_python", {"code": LIST_CODE}, "p1")
        else:
            harness.sse(self, harness.delta(content="ok"))
        harness.sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        harness.sse(self, b"[DONE]")


def user_entries(events):
    text = "".join(e.get("text", "") for e in events if e["t"] == "delta")
    match = re.search(r"\[.*?\]", text, re.S)
    entries = ast.literal_eval(match.group(0)) if match else []
    return [e for e in entries if not e.startswith("_") and e != ".tmp"]


def main():
    llm, llm_url = harness.serve(GoalLlm)
    sd, sd_url = harness.serve(harness.FakeSd)
    workdir = tempfile.mkdtemp(prefix="img-ws-")
    port = 18045
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "tools", "sandbox", "sandbox_server.py"),
                             "--unsafe-local", "--port", str(port),
                             "--cache-dir", os.path.join(workdir, "c"), "--shared-dir", os.path.join(workdir, "s"),
                             "--llm-url", llm_url, "--sd-url", sd_url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port

    def call(method, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(base + path, data=data, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def run_job(payload):
        status, job = call("POST", "/shared/jobs", payload)
        assert status == 200, job
        events, after = [], 0
        for _ in range(60):
            status, reply = call("GET", "/shared/jobs/%s/events?after=%d&wait=5" % (job["job_id"], after))
            assert status == 200, reply
            events.extend(reply["events"])
            after = reply["next"]
            if reply["done"]:
                return events
        raise AssertionError("job did not finish")

    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        status, chat = call("POST", "/shared/chats", {"title": "image-workspace"})
        cid = chat["id"]

        events = run_job({"chat_id": cid, "text": "/image 512x256 a robot"})
        kinds = [e["t"] for e in events]
        assert "image" in kinds and "file" not in kinds, kinds
        status, ws = call("GET", "/shared/chats/%d/workspace" % cid)
        assert status == 200 and ws["files"] == [], ws

        entries = user_entries(run_job({"chat_id": cid, "text": "list files"}))
        assert entries == ["generated-2.jpg"], entries
        entries = user_entries(run_job({"chat_id": cid, "text": "list files"}))
        assert entries == ["generated-2.jpg"], "повторный запуск кода сохраняет доступ"

        events = run_job({"chat_id": cid, "text": "list files bash"})
        text = "".join(e.get("text", "") for e in events if e["t"] == "delta")
        assert "generated-2.jpg" in text and "No such file" not in text, "run_bash видит изображение"

        status, other = call("POST", "/shared/chats", {"title": "image-workspace-other"})
        entries = user_entries(run_job({"chat_id": other["id"], "text": "draw then list"}))
        assert entries == ["generated-2.jpg"], "та же задача: генерация -> код"
        entries = user_entries(run_job({"chat_id": other["id"], "text": "list files"}))
        assert entries == ["generated-2.jpg"], entries

        status, empty = call("POST", "/shared/chats", {"title": "image-workspace-empty"})
        entries = user_entries(run_job({"chat_id": empty["id"], "text": "list files"}))
        assert entries == [], "изоляция: чужие изображения не видны"

        request = urllib.request.Request(base + "/shared/chats/%d/files?name=data.csv" % cid,
                                         data=b"day,value\n1,42", method="PUT")
        with urllib.request.urlopen(request, timeout=30) as reply:
            fid = json.loads(reply.read())["id"]
        entries = user_entries(run_job({"chat_id": cid, "text": "list files", "files": [fid]}))
        assert entries == ["data.csv", "generated-2.jpg"], entries

        # P1-1: изображения не вытесняют пользовательские файлы при переполнении каталога файлами кода
        status, evict = call("POST", "/shared/chats", {"title": "image-workspace-evict"})
        eid = evict["id"]
        for i in range(15):
            run_job({"chat_id": eid, "text": "/image 512x256 robot %d" % i})
        request = urllib.request.Request(base + "/shared/chats/%d/files?name=user.csv" % eid,
                                         data=b"u,v\n3,4\n", method="PUT")
        with urllib.request.urlopen(request, timeout=30) as reply:
            uid = json.loads(reply.read())["id"]
        entries = user_entries(run_job({"chat_id": eid, "text": "write result", "files": [uid]}))
        assert "user.csv" in entries and "result.csv" in entries, entries
        events = run_job({"chat_id": eid, "text": "list files"})
        entries = user_entries(events)
        assert "user.csv" in entries and "result.csv" in entries, entries
        print("ok")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        llm.shutdown()
        sd.shutdown()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
