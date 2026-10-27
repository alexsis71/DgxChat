#!/usr/bin/env python3
"""Общие чаты на DGX (хранилище вкладки «Общие»): жизненный цикл, файлы, рабочий каталог, идемпотентность, конфликты,
доступ песочницы к файлам общего чата по хешу. Режим --unsafe-local, Docker не нужен.

    python3 tests/check_shared_chats.py
"""
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "tools" / "sandbox" / "sandbox_server.py"
PORT = 18040
BASE = f"http://127.0.0.1:{PORT}"


def call(method, path, body=None, raw=None, headers=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(BASE + path, data=data, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = response.read()
            kind = response.headers.get("Content-Type", "")
            return response.status, (json.loads(payload) if kind.startswith("application/json") else payload)
    except urllib.error.HTTPError as error:
        payload = error.read()
        try:
            return error.code, json.loads(payload)
        except ValueError:
            return error.code, payload


def message(role, content, **extra):
    return dict({"role": role, "content": content}, **extra)


def main():
    workdir = Path(tempfile.mkdtemp(prefix="shared-test-"))
    proc = subprocess.Popen([sys.executable, str(SERVER), "--unsafe-local", "--port", str(PORT), "--cache-dir",
                             str(workdir / "cache"), "--shared-dir", str(workdir / "shared"), "--timeout", "20"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(BASE + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        status, health = call("GET", "/health")
        assert status == 200 and health["shared_chats"] is True, health

        # создание, список, сведения
        status, chat = call("POST", "/shared/chats", {"title": "Анализ ГРО"})
        assert status == 200 and chat["title"] == "Анализ ГРО" and chat["last_seq"] == 0, chat
        chat_id = chat["id"]
        assert chat["key"] == f"s{chat_id}-{chat['created_at']}", chat
        assert call("POST", "/shared/chats", {"title": "  "})[0] == 400
        status, listing = call("GET", "/shared/chats")
        assert [c["id"] for c in listing["chats"]] == [chat_id] and listing["chats"][0]["messages"] == 0, listing
        assert call("GET", "/shared/chats/999")[0] == 404 and call("GET", "/shared/nope")[0] == 404

        # файлы чата: загрузка (в том числе сжатая), скачивание, привязка к сообщению
        csv = ("город,значение\nМосква,5\nСаратов,3\n" * 200).encode()
        status, f1 = call("PUT", f"/shared/chats/{chat_id}/files?name=data.csv", raw=csv)
        assert status == 200 and f1["size"] == len(csv) and f1["sha256"] == hashlib.sha256(csv).hexdigest(), f1
        packed = zlib.compress(csv, 1)
        status, f1b = call("PUT", f"/shared/chats/{chat_id}/files?name=copy.csv", raw=packed, headers={"Content-Encoding": "deflate"})
        assert status == 200 and f1b["sha256"] == f1["sha256"] and f1b["id"] != f1["id"], f1b
        assert call("PUT", f"/shared/chats/{chat_id}/files?name=..", raw=b"x")[0] == 400
        assert call("PUT", f"/shared/chats/{chat_id}/files?name=big.bin", raw=b"x" * (16 * 1024 * 1024 + 1))[0] == 413
        assert call("PUT", "/shared/chats/999/files?name=a", raw=b"x")[0] == 404
        status, blob = call("GET", f"/shared/files/{f1['id']}")
        assert status == 200 and blob == csv

        # сообщения: журнал с номерами, картинка и PDF внутри, файлы, идемпотентность
        photo = base64.b64encode(b"\xff\xd8\xff photo bytes").decode()
        status, r = call("POST", f"/shared/chats/{chat_id}/messages",
                         message(1, "Проанализируй файл", image_base64=photo, doc_name="doc.pdf", doc_text="текст документа",
                                 files=[f1["id"]], client_msg_id="m1"))
        assert status == 200 and r["seq"] == 1, r
        status, again = call("POST", f"/shared/chats/{chat_id}/messages", message(1, "дубль", client_msg_id="m1"))
        assert status == 200 and again["seq"] == 1 and again.get("duplicate") is True, again
        assert call("POST", f"/shared/chats/{chat_id}/messages", message(1, "x", files=[f1["id"]]))[0] == 404, "файл уже занят"
        assert call("POST", f"/shared/chats/{chat_id}/messages", message(9, "x"))[0] == 400
        status, r = call("POST", f"/shared/chats/{chat_id}/messages",
                         message(2, "Готово", file_name="report.pdf", file_base64="UERG", ref_base64="UkVG", client_msg_id="m2"))
        assert r["seq"] == 2, r
        status, got = call("GET", f"/shared/chats/{chat_id}/messages")
        assert [m["seq"] for m in got["messages"]] == [1, 2] and got["last_seq"] == 2 and got["title"] == "Анализ ГРО", got
        first = got["messages"][0]
        assert first["image_base64"] == photo and first["doc_text"] == "текст документа" and first["role"] == 1, first
        assert [(f["name"], f["size"]) for f in first["files"]] == [("data.csv", len(csv))], first
        assert got["messages"][1]["file_name"] == "report.pdf" and got["messages"][1]["ref_base64"] == "UkVG"
        status, after = call("GET", f"/shared/chats/{chat_id}/messages?after=1")
        assert [m["seq"] for m in after["messages"]] == [2], after

        # результат кода (файл ассистента) и рабочий каталог: файлы пользователя первыми, последняя версия имени
        status, f2 = call("PUT", f"/shared/chats/{chat_id}/files?name=chart.png", raw=b"PNGDATA" * 100)
        status, f3 = call("PUT", f"/shared/chats/{chat_id}/files?name=data.csv", raw=csv + b"extra\n")
        call("POST", f"/shared/chats/{chat_id}/messages", message(2, "График", files=[f2["id"], f3["id"]]))
        status, ws = call("GET", f"/shared/chats/{chat_id}/workspace")
        names = {f["name"]: f for f in ws["files"]}
        assert set(names) == {"data.csv", "chart.png"} and names["data.csv"]["id"] == f3["id"], ws
        assert ws["skipped"] == [], ws
        status, small = call("GET", f"/shared/chats/{chat_id}/workspace?max_bytes=1000&max_files=1")
        assert len(small["files"]) == 1 and small["skipped"], small   # не помещается: пользовательский файл идёт первым, но он большой

        # изменение последних сообщений: проверка номера (конфликт с другим устройством)
        status, last = call("GET", f"/shared/chats/{chat_id}")
        assert last["last_seq"] == 3, last
        rev = last["revision"]
        assert call("POST", f"/shared/chats/{chat_id}/update_last_user",
                    {"content": "правка", "expected_revision": rev - 1, "drop_after": 2})[0] == 409
        assert call("POST", f"/shared/chats/{chat_id}/update_last_user",
                    {"content": "правка", "expected_revision": rev, "drop_after": 1})[0] == 409, "число сообщений после вопроса не совпало"
        status, got = call("GET", f"/shared/chats/{chat_id}/messages")
        assert got["messages"][0]["content"] != "правка" and len(got["messages"]) == 3, "409 ничего не меняет"
        status, upd = call("POST", f"/shared/chats/{chat_id}/update_last_user",
                           {"content": "правка", "expected_revision": rev, "drop_after": 2})
        assert status == 200 and upd["last_seq"] == 1 and upd["revision"] == rev + 1, upd
        # откат к трём сообщениям для проверок ниже
        status, r = call("POST", f"/shared/chats/{chat_id}/messages", message(2, "ответ", files=[f2["id"]]) if False else message(2, "ответ"))
        assert status == 200 and r["revision"] == rev + 2, r
        status, r = call("POST", f"/shared/chats/{chat_id}/messages", message(2, "ещё"))
        # устаревшая запись: добавление с чужой ревизией отклоняется
        assert call("POST", f"/shared/chats/{chat_id}/messages", dict(message(2, "x"), expected_revision=rev))[0] == 409
        assert call("POST", f"/shared/chats/{chat_id}/messages", dict(message(2, "y"), expected_revision=r["revision"]))[0] == 200
        assert call("POST", f"/shared/chats/{chat_id}/delete_last", {"count": 1})[0] == 200
        status, got = call("GET", f"/shared/chats/{chat_id}/messages")
        assert got["messages"][0]["content"] == "правка", got
        assert call("GET", f"/shared/files/{f2['id']}")[0] == 404, "файл удалённого сообщения исчез"
        status, ws = call("GET", f"/shared/chats/{chat_id}/workspace")
        assert [f["name"] for f in ws["files"]] == ["data.csv"] and ws["files"][0]["id"] == f1["id"], ws
        status, info = call("GET", f"/shared/chats/{chat_id}")
        assert call("POST", f"/shared/chats/{chat_id}/delete_last", {"count": 1, "expected_revision": info["revision"] - 1})[0] == 409
        status, r = call("POST", f"/shared/chats/{chat_id}/delete_last", {"count": 1, "expected_revision": info["revision"]})
        assert status == 200 and r["last_seq"] == info["last_seq"] - 1, r

        # непривязанные файлы
        status, tmp = call("PUT", f"/shared/chats/{chat_id}/files?name=tmp.txt", raw=b"tmp")
        assert call("POST", f"/shared/chats/{chat_id}/delete_unlinked", {"file_id": tmp["id"]})[1]["deleted"] == 1
        assert call("GET", f"/shared/files/{tmp['id']}")[0] == 404
        status, fresh = call("PUT", f"/shared/chats/{chat_id}/files?name=fresh.txt", raw=b"fresh")
        assert call("POST", f"/shared/chats/{chat_id}/delete_unlinked", {"min_age": 3600})[1]["deleted"] == 0, "свежий файл идущего ответа цел"
        assert call("GET", f"/shared/files/{fresh['id']}")[0] == 200
        assert call("POST", f"/shared/chats/{chat_id}/delete_unlinked", {"min_age": 0})[1]["deleted"] >= 1
        assert call("GET", f"/shared/files/{fresh['id']}")[0] == 404
        status, tmp2 = call("PUT", f"/shared/chats/{chat_id}/files?name=tmp2.txt", raw=b"tmp2")
        assert call("POST", f"/shared/files/{tmp2['id']}/delete_unlinked", {})[1]["deleted"] == 1
        assert call("GET", f"/shared/files/{tmp2['id']}")[0] == 404
        assert call("POST", f"/shared/files/{f1['id']}/delete_unlinked", {})[1]["deleted"] == 0, "привязанный файл не удаляется"
        assert call("GET", f"/shared/files/{f1['id']}")[0] == 200

        # потерянное подтверждение: повтор получает ревизию своей операции, а не чата
        status, cur = call("GET", f"/shared/chats/{chat_id}")
        dup = dict(message(1, "вопрос A"), client_msg_id="retry-1", expected_revision=cur["revision"])
        status, first = call("POST", f"/shared/chats/{chat_id}/messages", dup)
        assert status == 200 and first["revision"] == cur["revision"] + 1, first
        assert call("POST", f"/shared/chats/{chat_id}/update_last_user",
                    {"content": "правка B", "expected_revision": first["revision"], "drop_after": 0})[0] == 200
        status, again = call("POST", f"/shared/chats/{chat_id}/messages", dup)
        assert status == 200 and again.get("duplicate") and again["revision"] == first["revision"], again
        assert call("POST", f"/shared/chats/{chat_id}/messages",
                    dict(message(2, "ответ на старый"), expected_revision=again["revision"]))[0] == 409

        # скиллы
        assert call("GET", "/shared/skills")[1]["skills"] == []
        status, r = call("POST", "/shared/skills/route", {"description": "Маршрут между городами", "body": "1. Возьми расстояние с сайта А.\n2. Сверь с сайтом Б."})
        assert status == 200 and r["replaced"] is False, r
        assert call("POST", "/shared/skills/route", {"description": "x", "body": "y"})[0] == 409, "перезапись только с overwrite"
        status, r = call("POST", "/shared/skills/route", {"description": "Маршрут", "body": "новый текст", "overwrite": True})
        assert status == 200 and r["replaced"] is True, r
        status, r = call("GET", "/shared/skills/route")
        assert r["description"] == "Маршрут" and r["body"] == "новый текст", r
        assert call("GET", "/shared/skills")[1]["skills"] == [{"name": "route", "description": "Маршрут"}]
        for bad in ("Route", "../x", "a b", ""):
            assert call("POST", "/shared/skills/" + bad.replace(" ", "%20"), {"description": "d", "body": "b"})[0] in (400, 404), bad
        assert call("POST", "/shared/skills/big", {"description": "d", "body": "x" * 20001})[0] == 413
        assert call("POST", "/shared/skills/empty", {"description": "d", "body": "  "})[0] == 400
        assert call("POST", "/shared/skills/route/delete", {})[0] == 200
        assert call("GET", "/shared/skills/route")[0] == 404

        # переименование
        assert call("POST", f"/shared/chats/{chat_id}/rename", {"title": "Новое имя"})[0] == 200
        assert call("GET", "/shared/chats")[1]["chats"][0]["title"] == "Новое имя"

        # песочница видит файл общего чата по хешу (без загрузки): код читает его по имени
        ref = [{"name": "data.csv", "sha256": f1["sha256"], "size": f1["size"]}]
        status, run = call("POST", "/run", {"code": "print(len(open('data.csv', encoding='utf-8').read()))", "files": ref,
                                            "session": chat["key"]})
        assert status == 200 and run["stdout"].strip() == str(len(csv.decode())), run
        # неверный размер или чужой хеш — как раньше, 412
        assert call("POST", "/run", {"code": "1", "files": [{"name": "a", "sha256": f1["sha256"], "size": f1["size"] + 1}]})[0] == 412
        assert call("POST", "/run", {"code": "1", "files": [{"name": "a", "sha256": "0" * 64, "size": 1}]})[0] == 412
        # ключ сессии общего чата принимается
        assert call("POST", "/run", {"code": "1", "session": "s12-1700000000"})[0] == 200
        assert call("POST", "/run", {"code": "1", "session": "x12-1"})[0] == 400

        # второй чат; удаление первого стирает его файлы, но не общие по содержимому
        status, other = call("POST", "/shared/chats", {"title": "Второй"})
        status, f4 = call("PUT", f"/shared/chats/{other['id']}/files?name=same.csv", raw=csv)
        assert f4["sha256"] == f1["sha256"]
        call("POST", f"/shared/chats/{other['id']}/messages", message(1, "тот же файл", files=[f4["id"]]))
        assert call("POST", f"/shared/chats/{chat_id}/delete", {})[0] == 200
        assert call("GET", f"/shared/chats/{chat_id}")[0] == 404 and call("GET", f"/shared/files/{f1['id']}")[0] == 404
        assert call("GET", f"/shared/files/{f4['id']}")[1] == csv, "файл второго чата с тем же содержимым цел"
        assert [c["id"] for c in call("GET", "/shared/chats")[1]["chats"]] == [other["id"]]
        # блоб удаляется, когда на него не осталось ссылок
        assert call("POST", f"/shared/chats/{other['id']}/delete", {})[0] == 200
        blobs = [p for p in (workdir / "shared" / "blobs").rglob("*") if p.is_file()]
        assert blobs == [], blobs
        print("ok")
    finally:
        proc.kill()
        proc.wait()
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
