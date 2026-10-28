"""Общие чаты на DGX: хранилище для вкладки «Общие» приложения.

У каждого устройства своя локальная история (SQLite на телефоне и на ПК); общие чаты лежат здесь и одинаковы для всех устройств
одного владельца (один и тот же ключ API). Модель данных повторяет локальную базу приложения: чаты, сообщения (журнал только на
добавление с номерами seq), файлы чата. Файлы хранятся на диске по sha256 (одинаковое содержимое — один файл), в таблице — только
ссылки. Модуль не знает про HTTP: sandbox_server.py вызывает SharedApi.get/post/put_file и отдаёт результат.

Файлы общих чатов видны песочнице напрямую: /run со ссылкой {name, sha256, size} берёт их из этого хранилища (FileCache.fallback),
поэтому рабочий каталог кода в общем чате не нужно гонять с устройства на сервер при каждом запуске.
"""
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
import zlib
from pathlib import Path

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TITLE = 200
MAX_NAME = 200
MAX_TEXT = 8 * 1024 * 1024          # поле сообщения: текст, документ
MAX_BLOB_FIELD = 40 * 1024 * 1024   # картинка или PDF в base64 внутри сообщения
MAX_MESSAGE_ID = 64
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_SKILL_BODY = 20000
MAX_SKILL_DESCRIPTION = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    client_msg_id TEXT,
    role INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    image_base64 TEXT NOT NULL DEFAULT '',
    doc_name TEXT NOT NULL DEFAULT '',
    doc_text TEXT NOT NULL DEFAULT '',
    file_name TEXT NOT NULL DEFAULT '',
    file_base64 TEXT NOT NULL DEFAULT '',
    ref_base64 TEXT NOT NULL DEFAULT '',
    UNIQUE (chat_id, seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS messages_client ON messages (chat_id, client_msg_id) WHERE client_msg_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS files_chat ON files (chat_id, message_id);
CREATE INDEX IF NOT EXISTS files_sha ON files (sha256);
"""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def format_size(size):
    """«512 Б», «12 КБ», «3,4 МБ» — как FormatFileSize в приложении (для списка файлов, не поместившихся в лимит)."""
    if size < 1024:
        return "%d Б" % size
    if size < 1024 * 1024:
        return "%d КБ" % round(size / 1024)
    return ("%.1f МБ" % (size / (1024 * 1024))).replace(".", ",")


def clean_name(name):
    if not isinstance(name, str):
        raise ApiError(400, "bad name")
    name = name.replace("\\", "/").split("/")[-1].replace("\0", "").strip()[:MAX_NAME]
    if not name or name in (".", ".."):
        raise ApiError(400, "bad name")
    return name


class SharedStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.blobs = self.directory / "blobs"
        self.blobs.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.directory / "shared.db"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        # ревизия чата: растёт при каждом изменении журнала (число сообщений не годится: после удаления и добавления оно совпадает)
        if "revision" not in [row["name"] for row in self.db.execute("PRAGMA table_info(chats)")]:
            self.db.execute("ALTER TABLE chats ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
        # ревизия, которую дало добавление этого сообщения: повтор отправки возвращает её, а не текущую
        if "revision" not in [row["name"] for row in self.db.execute("PRAGMA table_info(messages)")]:
            self.db.execute("ALTER TABLE messages ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
        # название дал сервер (автоназвание): его можно обновлять; ручное переименование признак снимает
        if "auto_title" not in [row["name"] for row in self.db.execute("PRAGMA table_info(chats)")]:
            self.db.execute("ALTER TABLE chats ADD COLUMN auto_title INTEGER NOT NULL DEFAULT 0")

    # ------------------------------------------------------------------------------------------------ вспомогательное
    @staticmethod
    def _now():
        return int(time.time())

    def _chat(self, chat_id):
        row = self.db.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if row is None:
            raise ApiError(404, "chat not found")
        return row

    def _last_seq(self, chat_id):
        return self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM messages WHERE chat_id = ?", (chat_id,)).fetchone()[0]

    def _blob_path(self, sha):
        return self.blobs / sha[:2] / sha

    def _drop_unused_blobs(self, shas):
        for sha in set(shas):
            if self.db.execute("SELECT 1 FROM files WHERE sha256 = ? LIMIT 1", (sha,)).fetchone() is None:
                try:
                    self._blob_path(sha).unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------------------------------------------------ чаты
    def list_chats(self):
        with self.lock:
            rows = self.db.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id) AS messages "
                "FROM chats c ORDER BY c.updated_at DESC, c.id DESC").fetchall()
        return [dict(row) for row in rows]

    def create_chat(self, title):
        if not isinstance(title, str) or not title.strip():
            raise ApiError(400, "title is required")
        now = self._now()
        with self.lock:
            cursor = self.db.execute("INSERT INTO chats (title, created_at, updated_at) VALUES (?, ?, ?)",
                                     (title.strip()[:MAX_TITLE], now, now))
            return self.chat_info(cursor.lastrowid)

    def chat_info(self, chat_id):
        with self.lock:
            row = self._chat(chat_id)
            # key — ключ сессии песочницы: id и время создания, с префиксом «s», чтобы не пересекаться с локальными диалогами
            return {"id": row["id"], "title": row["title"], "created_at": row["created_at"],
                    "updated_at": row["updated_at"], "last_seq": self._last_seq(chat_id), "revision": row["revision"],
                    "key": "s%d-%d" % (row["id"], row["created_at"])}

    def rename(self, chat_id, title, auto=False):
        if not isinstance(title, str) or not title.strip():
            raise ApiError(400, "title is required")
        with self.lock:
            self._chat(chat_id)
            self.db.execute("UPDATE chats SET title = ?, auto_title = ? WHERE id = ?",
                            (title.strip()[:MAX_TITLE], 1 if auto else 0, chat_id))
        return {"ok": True}

    def is_auto_title(self, chat_id):
        with self.lock:
            return bool(self._chat(chat_id)["auto_title"])

    def delete_chat(self, chat_id):
        with self.lock:
            self._chat(chat_id)
            shas = [row[0] for row in self.db.execute("SELECT sha256 FROM files WHERE chat_id = ?", (chat_id,))]
            self.db.execute("DELETE FROM chats WHERE id = ?", (chat_id,))  # сообщения и файлы уходят каскадом
            self._drop_unused_blobs(shas)
        return {"ok": True}

    # -------------------------------------------------------------------------------------------------- сообщения
    def _message_files(self, message_ids):
        files = {}
        if message_ids:
            marks = ",".join("?" * len(message_ids))
            for row in self.db.execute(
                    "SELECT id, message_id, name, size FROM files WHERE message_id IN (%s) ORDER BY id" % marks, message_ids):
                files.setdefault(row["message_id"], []).append({"id": row["id"], "name": row["name"], "size": row["size"]})
        return files

    def messages(self, chat_id, after=0):
        with self.lock:
            info = self.chat_info(chat_id)
            rows = self.db.execute("SELECT * FROM messages WHERE chat_id = ? AND seq > ? ORDER BY seq", (chat_id, after)).fetchall()
            files = self._message_files([row["id"] for row in rows])
        items = []
        for row in rows:
            items.append({"seq": row["seq"], "role": row["role"], "content": row["content"], "created_at": row["created_at"],
                          "image_base64": row["image_base64"], "doc_name": row["doc_name"], "doc_text": row["doc_text"],
                          "file_name": row["file_name"], "file_base64": row["file_base64"], "ref_base64": row["ref_base64"],
                          "files": files.get(row["id"], [])})
        return {"title": info["title"], "last_seq": info["last_seq"], "revision": info["revision"], "messages": items}

    @staticmethod
    def _text(data, key, limit):
        value = data.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > limit:
            raise ApiError(413 if isinstance(value, str) else 400, "bad " + key)
        return value

    def add_message(self, chat_id, data):
        role = data.get("role")
        if isinstance(role, bool) or not isinstance(role, int) or role not in (0, 1, 2, 3):
            raise ApiError(400, "bad role")
        content = self._text(data, "content", MAX_TEXT)
        fields = {"image_base64": self._text(data, "image_base64", MAX_BLOB_FIELD),
                  "doc_name": self._text(data, "doc_name", MAX_NAME), "doc_text": self._text(data, "doc_text", MAX_TEXT),
                  "file_name": self._text(data, "file_name", MAX_NAME),
                  "file_base64": self._text(data, "file_base64", MAX_BLOB_FIELD),
                  "ref_base64": self._text(data, "ref_base64", MAX_BLOB_FIELD)}
        expected = data.get("expected_revision")
        client_id = data.get("client_msg_id")
        if client_id is not None and (not isinstance(client_id, str) or not 0 < len(client_id) <= MAX_MESSAGE_ID):
            raise ApiError(400, "bad client_msg_id")
        file_ids = data.get("files") or []
        if not isinstance(file_ids, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in file_ids):
            raise ApiError(400, "bad files")
        now = self._now()
        with self.lock:
            self._chat(chat_id)
            if client_id is not None:
                # повторная отправка того же сообщения (обрыв ответа) не создаёт дубль
                row = self.db.execute("SELECT seq, revision FROM messages WHERE chat_id = ? AND client_msg_id = ?",
                                      (chat_id, client_id)).fetchone()
                if row is not None:
                    # ревизия самой операции, а не чата: чужие изменения после неё клиент не читал
                    return {"seq": row["seq"], "revision": row["revision"], "duplicate": True}
            self._check_expected(chat_id, expected)
            for file_id in file_ids:
                row = self.db.execute("SELECT 1 FROM files WHERE id = ? AND chat_id = ? AND message_id IS NULL",
                                      (file_id, chat_id)).fetchone()
                if row is None:
                    raise ApiError(404, "file %d not found or already used" % file_id)
            self.db.execute("BEGIN")
            try:
                seq = self._last_seq(chat_id) + 1
                new_revision = self._chat(chat_id)["revision"] + 1
                cursor = self.db.execute(
                    "INSERT INTO messages (chat_id, seq, client_msg_id, role, content, created_at, image_base64, doc_name, doc_text, "
                    "file_name, file_base64, ref_base64, revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (chat_id, seq, client_id, role, content, now, fields["image_base64"], fields["doc_name"], fields["doc_text"],
                     fields["file_name"], fields["file_base64"], fields["ref_base64"], new_revision))
                for file_id in file_ids:
                    self.db.execute("UPDATE files SET message_id = ? WHERE id = ?", (cursor.lastrowid, file_id))
                self.db.execute("UPDATE chats SET updated_at = ?, revision = ? WHERE id = ?", (now, new_revision, chat_id))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            return {"seq": seq, "revision": new_revision}

    def _check_expected(self, chat_id, expected):
        if expected is not None:
            if isinstance(expected, bool) or not isinstance(expected, int):
                raise ApiError(400, "bad expected_revision")
            if self._chat(chat_id)["revision"] != expected:
                raise ApiError(409, "chat changed on another device")

    def _delete_messages(self, chat_id, count):
        rows = self.db.execute("SELECT id FROM messages WHERE chat_id = ? ORDER BY seq DESC LIMIT ?", (chat_id, count)).fetchall()
        ids = [row["id"] for row in rows]
        if ids:
            marks = ",".join("?" * len(ids))
            shas = [row[0] for row in self.db.execute("SELECT sha256 FROM files WHERE message_id IN (%s)" % marks, ids)]
            self.db.execute("DELETE FROM messages WHERE id IN (%s)" % marks, ids)  # файлы сообщений уходят каскадом
            self._drop_unused_blobs(shas)

    def _touch(self, chat_id):
        self.db.execute("UPDATE chats SET updated_at = ?, revision = revision + 1 WHERE id = ?", (self._now(), chat_id))
        return {"last_seq": self._last_seq(chat_id), "revision": self._chat(chat_id)["revision"]}

    def delete_last(self, chat_id, count, expected_revision=None):
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ApiError(400, "bad count")
        with self.lock:
            self._chat(chat_id)
            self._check_expected(chat_id, expected_revision)
            self._delete_messages(chat_id, count)
            return self._touch(chat_id)

    def update_last_user(self, chat_id, content, expected_revision=None, drop_after=0):
        """Правка последнего вопроса и удаление ответов после него — одна операция (drop_after — сколько сообщений идёт после вопроса)."""
        if not isinstance(content, str) or len(content) > MAX_TEXT:
            raise ApiError(400, "bad content")
        if isinstance(drop_after, bool) or not isinstance(drop_after, int) or drop_after < 0:
            raise ApiError(400, "bad drop_after")
        with self.lock:
            self._chat(chat_id)
            self._check_expected(chat_id, expected_revision)
            row = self.db.execute("SELECT id, seq FROM messages WHERE chat_id = ? AND role = 1 ORDER BY seq DESC LIMIT 1",
                                  (chat_id,)).fetchone()
            if row is None:
                raise ApiError(404, "no user message")
            if self._last_seq(chat_id) - row["seq"] != drop_after:
                raise ApiError(409, "chat changed on another device")
            self.db.execute("BEGIN")
            try:
                self.db.execute("UPDATE messages SET content = ? WHERE id = ?", (content, row["id"]))
                self._delete_messages(chat_id, drop_after)
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            return self._touch(chat_id)

    # ----------------------------------------------------------------------------------------------------- файлы
    def put_file(self, chat_id, name, data):
        name = clean_name(name)
        if len(data) > MAX_FILE_BYTES:
            raise ApiError(413, "file too large")
        sha = hashlib.sha256(data).hexdigest()
        path = self._blob_path(sha)
        with self.lock:
            self._chat(chat_id)
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(sha + "." + uuid.uuid4().hex[:8] + ".part")
                tmp.write_bytes(data)
                os.replace(tmp, path)
            cursor = self.db.execute("INSERT INTO files (chat_id, message_id, name, size, sha256, created_at) VALUES (?, NULL, ?, ?, ?, ?)",
                                     (chat_id, name, len(data), sha, self._now()))
        return {"id": cursor.lastrowid, "name": name, "size": len(data), "sha256": sha}

    def read_file(self, file_id):
        with self.lock:
            row = self.db.execute("SELECT name, sha256 FROM files WHERE id = ?", (file_id,)).fetchone()
        if row is None:
            raise ApiError(404, "file not found")
        try:
            return row["name"], self._blob_path(row["sha256"]).read_bytes()
        except OSError:
            raise ApiError(404, "file content is missing")

    def delete_unlinked(self, chat_id, file_id=None, min_age=0):
        """Файл, не привязанный к сообщению (вытесненная версия, остаток оборванного запроса); без file_id — все такие файлы чата,
        но только старше min_age секунд: свежие могут принадлежать ответу, который сейчас идёт на другом устройстве."""
        if isinstance(min_age, bool) or not isinstance(min_age, int) or min_age < 0:
            raise ApiError(400, "bad min_age")
        with self.lock:
            self._chat(chat_id)
            if file_id is None:
                rows = self.db.execute("SELECT id, sha256 FROM files WHERE chat_id = ? AND message_id IS NULL AND created_at <= ?",
                                       (chat_id, self._now() - min_age)).fetchall()
            else:
                rows = self.db.execute("SELECT id, sha256 FROM files WHERE id = ? AND chat_id = ? AND message_id IS NULL",
                                       (file_id, chat_id)).fetchall()
            for row in rows:
                self.db.execute("DELETE FROM files WHERE id = ?", (row["id"],))
            self._drop_unused_blobs([row["sha256"] for row in rows])
        return {"deleted": len(rows)}

    def delete_unlinked_file(self, file_id):
        """То же по номеру файла (клиент знает только его): удаляется, только если файл не привязан к сообщению."""
        with self.lock:
            row = self.db.execute("SELECT id, chat_id FROM files WHERE id = ? AND message_id IS NULL", (file_id,)).fetchone()
        if row is None:
            return {"deleted": 0}
        return self.delete_unlinked(row["chat_id"], file_id)

    def workspace(self, chat_id, max_bytes, max_files):
        """Рабочий каталог кода: последняя версия каждого имени среди файлов сохранённых сообщений; сначала файлы пользователя
        (данные, ради которых идёт разговор), потом созданные ответами, внутри группы самые новые; пока влезают в лимиты."""
        with self.lock:
            self._chat(chat_id)
            rows = self.db.execute(
                "SELECT f.id, f.name, f.size, f.sha256 FROM files f JOIN messages m ON m.id = f.message_id "
                "WHERE f.chat_id = ? AND f.message_id IS NOT NULL AND f.id = ("
                "SELECT MAX(g.id) FROM files g WHERE g.chat_id = f.chat_id AND g.name = f.name AND g.message_id IS NOT NULL) "
                "ORDER BY (m.role = 1) DESC, f.id DESC", (chat_id,)).fetchall()
        files, skipped, total = [], [], 0
        for row in rows:
            if total + row["size"] > max_bytes or len(files) >= max_files:
                skipped.append("%s (%s)" % (row["name"], format_size(row["size"])))
            else:
                total += row["size"]
                files.append({"id": row["id"], "name": row["name"], "size": row["size"], "sha256": row["sha256"]})
        files.reverse()  # старые первыми: так их увидит код, а MergeWorkspace вытесняет с начала
        return {"files": files, "skipped": skipped}

    # ---------------------------------------------------------------------------------------------------- скиллы
    # Скилл — короткие инструкции, которые пользователь вызывает словом /имя; файл skills/<имя>.md с описанием в первой строке.
    def _skill_path(self, name):
        if not isinstance(name, str) or not SKILL_NAME_RE.match(name):
            raise ApiError(400, "bad skill name (a-z, 0-9, _ and -, up to 32 characters)")
        return self.directory / "skills" / (name + ".md")

    @staticmethod
    def _read_skill(path):
        text = path.read_text(encoding="utf-8")
        description, _, body = text.partition("\n")
        return description.strip(), body.strip()

    def list_skills(self):
        folder = self.directory / "skills"
        items = []
        with self.lock:
            for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
                if SKILL_NAME_RE.match(path.stem):
                    items.append({"name": path.stem, "description": self._read_skill(path)[0]})
        return {"skills": items}

    def get_skill(self, name):
        path = self._skill_path(name)
        with self.lock:
            if not path.is_file():
                raise ApiError(404, "skill not found")
            description, body = self._read_skill(path)
        return {"name": name, "description": description, "body": body}

    def put_skill(self, name, description, body, overwrite=False):
        path = self._skill_path(name)
        if not isinstance(description, str) or not description.strip() or "\n" in description.strip():
            raise ApiError(400, "description is required (one line)")
        if len(description.strip()) > MAX_SKILL_DESCRIPTION:
            raise ApiError(413, "description too long")
        if not isinstance(body, str) or not body.strip():
            raise ApiError(400, "body is required")
        if len(body) > MAX_SKILL_BODY:
            raise ApiError(413, "skill too long (up to %d characters)" % MAX_SKILL_BODY)
        with self.lock:
            existed = path.is_file()
            if existed and not overwrite:
                raise ApiError(409, "skill already exists")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + "." + uuid.uuid4().hex[:8] + ".part")
            tmp.write_text(description.strip() + "\n" + body.strip() + "\n", encoding="utf-8")
            os.replace(tmp, path)
        return {"name": name, "replaced": existed}

    def delete_skill(self, name):
        path = self._skill_path(name)
        with self.lock:
            if not path.is_file():
                raise ApiError(404, "skill not found")
            path.unlink()
        return {"deleted": 1}

    # --------------------------------------------------- доступ песочницы к файлам общих чатов (по sha256 и размеру)
    def blob_bytes(self, sha, size):
        if not SHA256_RE.match(sha or ""):
            return None
        path = self._blob_path(sha)
        try:
            if path.stat().st_size != size:
                return None
            return path.read_bytes()
        except OSError:
            return None


def _int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class SharedApi:
    """Разбор путей /shared/...: возвращает (статус, словарь) или (200, (имя, байты)) для скачивания файла."""

    def __init__(self, store):
        self.store = store

    @staticmethod
    def _parts(path):
        parts = [p for p in path.split("/") if p]
        if not parts or parts[0] != "shared":
            raise ApiError(404, "not found")
        return parts[1:]

    def get(self, path, query):
        parts = self._parts(path)
        if parts == ["skills"]:
            return 200, self.store.list_skills()
        if len(parts) == 2 and parts[0] == "skills":
            return 200, self.store.get_skill(parts[1])
        if parts == ["chats"]:
            return 200, {"chats": self.store.list_chats()}
        if len(parts) >= 2 and parts[0] == "chats":
            chat_id = _int(parts[1])
            if chat_id is None:
                raise ApiError(404, "not found")
            if len(parts) == 2:
                return 200, self.store.chat_info(chat_id)
            if parts[2:] == ["messages"]:
                return 200, self.store.messages(chat_id, max(0, _int(query.get("after"), 0)))
            if parts[2:] == ["workspace"]:
                return 200, self.store.workspace(chat_id, _int(query.get("max_bytes"), 32 * 1024 * 1024),
                                                 _int(query.get("max_files"), 16))
        if len(parts) == 2 and parts[0] == "files":
            file_id = _int(parts[1])
            if file_id is None:
                raise ApiError(404, "not found")
            return 200, self.store.read_file(file_id)
        raise ApiError(404, "not found")

    def post(self, path, data):
        parts = self._parts(path)
        if not isinstance(data, dict):
            raise ApiError(400, "bad body")
        if len(parts) == 2 and parts[0] == "skills":
            return 200, self.store.put_skill(parts[1], data.get("description"), data.get("body"), data.get("overwrite") is True)
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "delete":
            return 200, self.store.delete_skill(parts[1])
        if parts == ["chats"]:
            return 200, self.store.create_chat(data.get("title"))
        if len(parts) == 3 and parts[0] == "files" and parts[2] == "delete_unlinked":
            file_id = _int(parts[1])
            if file_id is None:
                raise ApiError(404, "not found")
            return 200, self.store.delete_unlinked_file(file_id)
        if len(parts) == 3 and parts[0] == "chats":
            chat_id = _int(parts[1])
            action = parts[2]
            if chat_id is None:
                raise ApiError(404, "not found")
            if action == "messages":
                return 200, self.store.add_message(chat_id, data)
            if action == "rename":
                return 200, self.store.rename(chat_id, data.get("title"))
            if action == "delete":
                return 200, self.store.delete_chat(chat_id)
            if action == "delete_last":
                return 200, self.store.delete_last(chat_id, data.get("count"), data.get("expected_revision"))
            if action == "update_last_user":
                return 200, self.store.update_last_user(chat_id, data.get("content"), data.get("expected_revision"),
                                                       data.get("drop_after", 0))
            if action == "delete_unlinked":
                return 200, self.store.delete_unlinked(chat_id, data.get("file_id"), data.get("min_age", 0))
        raise ApiError(404, "not found")

    def put_file(self, path, query, body, deflated):
        parts = self._parts(path)
        if len(parts) == 3 and parts[0] == "chats" and parts[2] == "files":
            chat_id = _int(parts[1])
            if chat_id is None:
                raise ApiError(404, "not found")
            if deflated:
                try:
                    decoder = zlib.decompressobj()
                    body = decoder.decompress(body, MAX_FILE_BYTES + 1)
                    if decoder.unconsumed_tail:
                        raise ApiError(413, "file too large")
                except zlib.error:
                    raise ApiError(400, "bad compressed body")
            return 200, self.store.put_file(chat_id, query.get("name"), body)
        raise ApiError(404, "not found")


def to_json(payload):
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")
