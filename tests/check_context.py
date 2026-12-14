#!/usr/bin/env python3
"""Лимит контекста: предупреждение, автоматическое сжатие и команда /compact. Подмена LLM, Docker и GPU не нужны.
Запуск: python tests/check_context.py
"""
import json
import os
import shutil
import sys
import tempfile
from http.server import BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "tools", "sandbox"))
import check_orchestrator as harness  # noqa: E402
import orchestrator  # noqa: E402
import shared_chats  # noqa: E402

STATE = {"limit": 10000, "requests": [], "summaries": []}


class ContextLlm(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_GET(self):
        row = {"id": "fake-model"}
        if STATE["limit"]:
            row["max_model_len"] = STATE["limit"]
        body = json.dumps({"data": [row]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["requests"].append(request)
        text = harness.last_user_text(request["messages"])
        if "Сожми историю" in text:
            STATE["summaries"].append(text)
            summary = "СВОДКА2" if "Предыдущая сводка" in text else "СВОДКА1"
            body = json.dumps({"choices": [{"message": {"content": summary}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ("Hel", "lo ", "world"):
            harness.sse(self, harness.delta(content=piece))
        harness.sse(self, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        harness.sse(self, b"[DONE]")


def fill(store, chat, pairs, size, marker):
    for i in range(pairs):
        store.add_message(chat, {"role": 1, "content": "%s-ВОПРОС-%d " % (marker, i) + "ы" * size})
        store.add_message(chat, {"role": 2, "content": "%s-ОТВЕТ-%d " % (marker, i) + "ь" * size})


def main():
    llm, llm_url = harness.serve(ContextLlm)
    tmp = tempfile.mkdtemp(prefix="ctx-test-")
    try:
        store = shared_chats.SharedStore(tmp)

        def new_orch():
            return orchestrator.Orchestrator(store, llm_url, system_prompt="SYS")

        def ask(orch, chat, text):
            job = orch.get(orch.start({"chat_id": chat, "text": text})["job_id"])
            return harness.collect(job)

        # 1. предупреждение без сжатия: заполнение между 80% и 90%
        STATE["limit"] = 100000
        chat = store.create_chat("warn")["id"]
        fill(store, chat, 15, 9800, "СТАРЫЙ")  # ~294k символов ≈ 84k токенов + система
        events = ask(new_orch(), chat, "hello")
        contexts = [e for e in events if e["t"] == "context"]
        assert contexts and 0.8 <= contexts[0]["used"] / contexts[0]["limit"] < 0.9, contexts
        assert not any(e["t"] == "compacted" for e in events), events
        assert store.compaction(chat) is None
        print("PASS предупреждение о лимите без сжатия (80-90%)")

        # 2. автоматическое сжатие при >90%: сводка в истории, старые сообщения не идут в запрос
        STATE["limit"] = 10000
        STATE["requests"].clear()
        chat = store.create_chat("auto")["id"]
        fill(store, chat, 20, 1000, "СТАРЫЙ")
        events = ask(new_orch(), chat, "hello")
        assert any(e["t"] == "compacted" for e in events), [e["t"] for e in events]
        compaction = store.compaction(chat)
        assert compaction and compaction["summary"] == "СВОДКА1", compaction
        rows = store.messages(chat)["messages"]
        assert compaction["through_seq"] == rows[-8]["seq"], (compaction, len(rows))
        stream = [r for r in STATE["requests"] if r.get("stream")]
        system = stream[-1]["messages"][0]["content"]
        assert "СВОДКА1" not in system
        assert any(m["role"] == "user" and "СВОДКА1" in str(m["content"]) for m in stream[-1]["messages"])
        joined = json.dumps(stream[-1]["messages"], ensure_ascii=False)
        assert "СТАРЫЙ-ОТВЕТ-0" not in joined, "старые сообщения не должны идти в запрос"
        assert "СТАРЫЙ-ОТВЕТ-19" in joined, "недавние сообщения сохраняются"
        after = [e for e in events if e["t"] == "context"][-1]
        assert after["used"] < 10000 * 0.9, after
        print("PASS автоматическое сжатие при >90%, состав запроса после сжатия")

        # 3. /compact на короткой истории — вежливый отказ
        chat = store.create_chat("short")["id"]
        events = ask(new_orch(), chat, "/compact")
        assert events[-1]["state"] == "complete" and "короткая" in events[-1]["text"], events[-1]
        assert store.compaction(chat) is None
        print("PASS /compact на короткой истории")

        # 4. /compact принудительно ниже порога + повторное сжатие с предыдущей сводкой
        STATE["limit"] = 100000
        chat = store.create_chat("manual")["id"]
        fill(store, chat, 8, 500, "РУЧНОЙ")
        orch = new_orch()
        events = ask(orch, chat, "/compact")
        assert any(e["t"] == "compacted" for e in events), [e["t"] for e in events]
        assert "История сжата" in events[-1]["text"], events[-1]
        first = store.compaction(chat)
        fill(store, chat, 8, 500, "НОВЫЙ")
        events = ask(orch, chat, "/compact")
        second = store.compaction(chat)
        assert second["through_seq"] > first["through_seq"], (first, second)
        assert second["summary"] == "СВОДКА2", second
        assert "Предыдущая сводка" in STATE["summaries"][-1]
        print("PASS /compact принудительно и повторное сжатие поверх сводки")
        info = store.chat_info(chat)
        assert not store.set_compaction(chat, "устарело", second["through_seq"], info["revision"] - 1)
        store.delete_last(chat, info["last_seq"] - second["through_seq"] + 1)
        assert store.compaction(chat) is None


        # 5. сервер не сообщил лимит: автоконтроль молчит, /compact работает
        STATE["limit"] = 0
        chat = store.create_chat("nolimit")["id"]
        fill(store, chat, 20, 1000, "БЕЗЛИМИТ")
        orch = new_orch()
        events = ask(orch, chat, "hello")
        assert not any(e["t"] in ("context", "compacted") for e in events), [e["t"] for e in events]
        events = ask(orch, chat, "/compact")
        assert any(e["t"] == "compacted" for e in events), [e["t"] for e in events]
        print("PASS неизвестный лимит: без автоконтроля, /compact работает")
        print("5/5 PASS")
    finally:
        llm.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
